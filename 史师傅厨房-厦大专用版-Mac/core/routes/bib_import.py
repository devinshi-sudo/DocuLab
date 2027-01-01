"""HTTP routes for unified external bibliography import (Zotero read-only + EndNote/RIS/BibTeX)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from core import bib_importers, logging_utils, storage

_LOG = logging_utils.get_logger("routes.bib_import")


def _resolve_or_create_target_project(
    body: Dict[str, Any], default_name: str
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Return (project_id, created_project_or_None). Supports importing into existing or newly created project."""
    project_id = str(body.get("project_id") or "").strip()
    create_name = str(body.get("create_project_name") or "").strip()
    if project_id == "__NEW__" or (not project_id and create_name):
        final_name = (create_name or default_name or "外部导入书库").strip()[:80]
        created = storage.create_project({"name": final_name})
        return created["id"], {"id": created["id"], "name": created["name"]}
    return project_id, None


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
        custom_path = str(body.get("db_path") or "").strip()
        col_id = body.get("collection_id")
        folder_name = str(body.get("folder_name") or "").strip()
        import_pdfs = bool(body.get("import_pdfs"))
        try:
            col_int = int(col_id) if col_id not in (None, "", "all") else None
            items = bib_importers.read_zotero_items(custom_path=custom_path, collection_id=col_int, limit=1000)
            project_id, created_proj = _resolve_or_create_target_project(body, "Zotero 导入书库")
            if not project_id:
                handler._send_json({"error": "请选择目标研究项目，或选择新建研究项目并导入"}, 400)
                return True
            res = bib_importers.import_bib_records(
                project_id, items, folder_name=folder_name, import_pdfs=import_pdfs
            )
            res["project_id"] = project_id
            if created_proj:
                res["created_project"] = created_proj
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
        text = str(body.get("text") or "")
        filename = str(body.get("filename") or "")
        folder_name = str(body.get("folder_name") or "").strip()
        import_pdfs = bool(body.get("import_pdfs"))
        if not text.strip():
            handler._send_json({"error": "请上传或粘贴题录文件内容"}, 400)
            return True
        try:
            fmt, items = bib_importers.parse_bib_text(text, filename=filename)
            stem = Path(filename).stem.strip() if filename else ""
            project_id, created_proj = _resolve_or_create_target_project(body, stem or "外部书目研究项目")
            if not project_id:
                handler._send_json({"error": "请选择目标研究项目，或选择新建研究项目并导入"}, 400)
                return True
            res = bib_importers.import_bib_records(
                project_id, items, folder_name=folder_name, import_pdfs=import_pdfs
            )
            res["format"] = fmt
            res["project_id"] = project_id
            if created_proj:
                res["created_project"] = created_proj
            _LOG.info("Bib import (%s): %s imported, %s skipped into %s", fmt, res["imported"], res["skipped_duplicates"], project_id)
            handler._send_json(res)
        except Exception as exc:
            handler._send_json({"error": str(exc)}, 400)
        return True

    return False
