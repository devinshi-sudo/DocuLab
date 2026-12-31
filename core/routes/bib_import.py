"""HTTP routes for unified external bibliography import (Zotero read-only + EndNote/RIS/BibTeX)."""

from __future__ import annotations

from typing import Any, Dict

from core import bib_importers, logging_utils

_LOG = logging_utils.get_logger("routes.bib_import")


def handle_get(handler: Any, path: str, query: Dict[str, Any]) -> bool:
    if path == "/api/import/zotero/probe":
        custom_path = (query.get("db_path", [""])[0] if isinstance(query.get("db_path"), list) else "").strip()
        try:
            res = bib_importers.probe_zotero(custom_path)
            handler._send_json({"ok": True, **res})
        except Exception as exc:
            _LOG.warning("Zotero probe failed: %s", exc)
            handler._send_json({"error": str(exc)}, 400)
        return True
    return False


def handle_post(handler: Any, path: str, body: Dict[str, Any]) -> bool:
    if path == "/api/import/zotero/preview":
        custom_path = str(body.get("db_path") or "").strip()
        col_id = body.get("collection_id")
        try:
            col_int = int(col_id) if col_id not in (None, "", "all") else None
            items = bib_importers.read_zotero_items(custom_path=custom_path, collection_id=col_int, limit=500)
            handler._send_json({"ok": True, "count": len(items), "items": items})
        except Exception as exc:
            _LOG.warning("Zotero preview failed: %s", exc)
            handler._send_json({"error": str(exc)}, 400)
        return True

    if path == "/api/import/zotero/import":
        project_id = str(body.get("project_id") or "").strip()
        custom_path = str(body.get("db_path") or "").strip()
        col_id = body.get("collection_id")
        folder_name = str(body.get("folder_name") or "").strip()
        import_pdfs = bool(body.get("import_pdfs"))
        if not project_id:
            handler._send_json({"error": "请选择要导入的目标项目书库"}, 400)
            return True
        try:
            col_int = int(col_id) if col_id not in (None, "", "all") else None
            items = bib_importers.read_zotero_items(custom_path=custom_path, collection_id=col_int, limit=1000)
            res = bib_importers.import_bib_records(project_id, items, folder_name=folder_name, import_pdfs=import_pdfs)
            _LOG.info("Zotero imported %s items (skipped %s) into %s", res["imported"], res["skipped_duplicates"], project_id)
            handler._send_json(res)
        except Exception as exc:
            _LOG.warning("Zotero import failed: %s", exc)
            handler._send_json({"error": str(exc)}, 400)
        return True

    if path == "/api/import/bib/preview":
        text = str(body.get("text") or "")
        filename = str(body.get("filename") or "")
        if not text.strip():
            handler._send_json({"error": "请上传或粘贴题录文件内容"}, 400)
            return True
        try:
            fmt, items = bib_importers.parse_bib_text(text, filename=filename)
            handler._send_json({"ok": True, "format": fmt, "count": len(items), "items": items[:500]})
        except Exception as exc:
            handler._send_json({"error": str(exc)}, 400)
        return True

    if path == "/api/import/bib/import":
        project_id = str(body.get("project_id") or "").strip()
        text = str(body.get("text") or "")
        filename = str(body.get("filename") or "")
        folder_name = str(body.get("folder_name") or "").strip()
        import_pdfs = bool(body.get("import_pdfs"))
        if not project_id:
            handler._send_json({"error": "请选择要导入的目标项目书库"}, 400)
            return True
        if not text.strip():
            handler._send_json({"error": "请上传或粘贴题录文件内容"}, 400)
            return True
        try:
            fmt, items = bib_importers.parse_bib_text(text, filename=filename)
            res = bib_importers.import_bib_records(project_id, items, folder_name=folder_name, import_pdfs=import_pdfs)
            res["format"] = fmt
            _LOG.info("Bib import (%s): %s imported, %s skipped into %s", fmt, res["imported"], res["skipped_duplicates"], project_id)
            handler._send_json(res)
        except Exception as exc:
            handler._send_json({"error": str(exc)}, 400)
        return True

    return False
