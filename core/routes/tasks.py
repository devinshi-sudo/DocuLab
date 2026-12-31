"""Background cancellable task queue & local offline OCR routes."""

from __future__ import annotations

import base64
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

from core import logging_utils, offline_ocr, storage, task_queue

_LOG = logging_utils.get_logger("routes.tasks")
_RE_TASK_CANCEL = re.compile(r"^/api/tasks/([^/]+)/cancel$")


def handle_get(handler: Any, path: str, query: Dict[str, Any]) -> bool:
    if path == "/api/tasks":
        handler._send_json({"ok": True, "tasks": task_queue.list_tasks(limit=25)})
        return True
    return False


def handle_post(handler: Any, path: str, body: Dict[str, Any]) -> bool:
    m_cancel = _RE_TASK_CANCEL.match(path)
    if m_cancel:
        tid = m_cancel.group(1)
        res = task_queue.cancel_task(tid)
        if not res:
            handler._send_json({"error": "任务不存在"}, 404)
            return True
        handler._send_json({"ok": True, "task": res})
        return True

    if path == "/api/ai/offline-ocr":
        doc_id = str(body.get("doc_id") or "").strip()
        engine = str(body.get("engine") or "auto").strip()
        lang = str(body.get("lang") or "auto").strip()
        image_b64 = str(body.get("image_b64") or "").strip()
        tmp_path: Path | None = None
        try:
            if image_b64:
                if "," in image_b64 and image_b64.startswith("data:"):
                    image_b64 = image_b64.split(",", 1)[1]
                raw = base64.b64decode(image_b64)
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                    tf.write(raw)
                    tmp_path = Path(tf.name)
                target = tmp_path
            elif doc_id:
                doc = storage.get_document(doc_id)
                if not doc:
                    handler._send_json({"error": "文献不存在"}, 404)
                    return True
                stored = str(doc.get("stored_filename") or "").strip()
                if not stored:
                    handler._send_json({"error": "该文献未关联本地图片文件"}, 400)
                    return True
                target = storage.UPLOADS_DIR / stored
            else:
                handler._send_json({"error": "请提供 doc_id 或 image_b64"}, 400)
                return True

            res = offline_ocr.run_offline_ocr(target, engine=engine, lang=lang)
            handler._send_json(res)
        except Exception as exc:
            _LOG.warning("Offline OCR failed: %s", exc)
            handler._send_json({"error": str(exc)}, 400)
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        return True

    if path == "/api/tasks/offline-ocr-batch":
        doc_ids = body.get("doc_ids")
        engine = str(body.get("engine") or "auto").strip()
        if not isinstance(doc_ids, list) or not doc_ids:
            handler._send_json({"error": "请提供待处理的 doc_ids 列表"}, 400)
            return True
        clean_ids = [str(d).strip() for d in doc_ids if str(d).strip()][:500]

        def _worker(tid: str, report: Any, is_cancelled: Any) -> Dict[str, Any]:
            done_n = 0
            ok_ids: List[str] = []
            failed: List[Dict[str, str]] = []
            total = len(clean_ids)
            for idx, did in enumerate(clean_ids, start=1):
                if is_cancelled():
                    break
                doc = storage.get_document(did)
                title = (doc or {}).get("title") or did
                report(idx - 1, total, f"离线识图 ({idx}/{total})：{title[:28]}")
                if not doc or not doc.get("stored_filename"):
                    failed.append({"doc_id": did, "error": "缺少本地文件"})
                    continue
                fpath = storage.UPLOADS_DIR / str(doc["stored_filename"])
                try:
                    res = offline_ocr.run_offline_ocr(fpath, engine=engine)
                    segs = list(doc.get("segments") or [])
                    if not segs:
                        segs = [{"id": f"seg_{int(time.time() * 1000)}", "original": res["text"], "translation": ""}]
                    else:
                        segs[0]["original"] = res["text"]
                    storage.update_document(did, {"segments": segs})
                    ok_ids.append(did)
                except Exception as exc:
                    failed.append({"doc_id": did, "error": str(exc)[:120]})
                done_n = idx
                report(done_n, total, f"已完成 {done_n}/{total}")
            return {"succeeded": len(ok_ids), "failed": failed}

        task = task_queue.submit_task(
            title=f"批量离线 OCR（{len(clean_ids)} 份）",
            kind="offline_ocr_batch",
            worker_fn=_worker,
            total=len(clean_ids),
        )
        handler._send_json({"ok": True, "task": task})
        return True

    return False
