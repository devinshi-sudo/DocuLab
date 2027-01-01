"""System foundation routes: strict offline mode, local LLM & OCR probe, cold backups/restore, encrypted backup, JSON export, rollback, diagnostics."""

from __future__ import annotations

import base64
import json
import sqlite3
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

from core import backup_crypto, logging_utils, manuscripts, offline_ocr, storage, updater

_LOG = logging_utils.get_logger("routes.system_ops")


def probe_local_ai_runtimes(timeout: float = 0.8) -> Dict[str, Any]:
    """Probe local Ollama (11434) and LM Studio (1234) on 127.0.0.1 only."""
    ollama_models: List[str] = []
    lmstudio_models: List[str] = []
    ollama_ok = False
    lmstudio_ok = False

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    try:
        req = urllib.request.Request("http://127.0.0.1:11434/api/tags", method="GET")
        with opener.open(req, timeout=timeout) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                ollama_models = [str(m.get("name", "")) for m in (data.get("models") or []) if m.get("name")]
                ollama_ok = True
    except Exception:
        pass

    try:
        req = urllib.request.Request("http://127.0.0.1:1234/v1/models", method="GET")
        with opener.open(req, timeout=timeout) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                lmstudio_models = [str(m.get("id", "")) for m in (data.get("data") or []) if m.get("id")]
                lmstudio_ok = True
    except Exception:
        pass

    return {
        "ollama": {"available": ollama_ok, "endpoint": "http://127.0.0.1:11434", "models": ollama_models},
        "lmstudio": {"available": lmstudio_ok, "endpoint": "http://127.0.0.1:1234", "models": lmstudio_models},
        "offline_ocr": offline_ocr.detect_offline_ocr_engines(),
    }


def list_backups_info() -> Dict[str, Any]:
    backups_dir = storage.DATA_DIR / "backups"
    db_snapshots: List[Dict[str, Any]] = []
    code_backups: List[Dict[str, Any]] = []
    if backups_dir.is_dir():
        for p in sorted(backups_dir.glob("*.db"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                st = p.stat()
                db_snapshots.append({
                    "name": p.name,
                    "size_bytes": st.st_size,
                    "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                })
            except OSError:
                continue
        for p in sorted(backups_dir.glob("code_backup_*.zip"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                st = p.stat()
                code_backups.append({
                    "name": p.name,
                    "size_bytes": st.st_size,
                    "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                })
            except OSError:
                continue
    return {
        "backups_dir": str(backups_dir),
        "db_snapshots": db_snapshots,
        "code_backups": code_backups,
    }


def restore_cold_backup(snapshot_name: str) -> Dict[str, Any]:
    """Safely restore a SQLite cold backup snapshot using SQLite backup() API."""
    safe_name = Path(snapshot_name).name
    if not safe_name or safe_name != snapshot_name or not safe_name.endswith(".db") or "/" in snapshot_name or "\\" in snapshot_name:
        raise ValueError("无效的备份文件名")
    backups_dir = (storage.DATA_DIR / "backups").resolve()
    snap_path = (backups_dir / safe_name).resolve()
    if snap_path.parent != backups_dir or not snap_path.is_file():
        raise FileNotFoundError(f"找不到备份文件：{safe_name}")

    # Verify snapshot integrity before touching live DB
    src_conn = sqlite3.connect(str(snap_path))
    try:
        chk = src_conn.execute("PRAGMA integrity_check").fetchone()
        if not chk or str(chk[0]).lower() != "ok":
            raise ValueError(f"备份文件完整性校验失败：{chk}")
    finally:
        src_conn.close()

    # Always snapshot current live DB first
    safety = storage.create_db_snapshot("pre_restore")

    # Restore via SQLite native online backup API
    src_conn = sqlite3.connect(str(snap_path))
    dst_conn = sqlite3.connect(str(storage.DB_PATH))
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    return {
        "ok": True,
        "restored": safe_name,
        "safety_backup": safety.name if safety else "",
        "message": f"已恢复冷备份 {safe_name}（恢复前已自动备份当前库）",
    }


def build_structured_json_export() -> Dict[str, Any]:
    """Export all user research data as clean structured JSON (strictly excluding API keys)."""
    from core import server as srv_mod

    projects = storage.list_projects()
    all_docs: List[Dict[str, Any]] = []
    all_manuscripts: List[Dict[str, Any]] = []
    for p in projects:
        pid = p["id"]
        for d_sum in storage.list_documents(pid):
            full_doc = storage.get_document(d_sum["id"])
            if full_doc:
                all_docs.append(full_doc)
    # v4.1 manuscripts may have no project, including after their project is deleted.
    for m_sum in manuscripts.list_manuscripts():
        full_ms = manuscripts.get_manuscript(m_sum["id"])
        if full_ms:
            all_manuscripts.append(full_ms)

    phrases = manuscripts.list_phrases(project_id="__ALL__") if hasattr(manuscripts, "list_phrases") else []
    return {
        "schema": "doculab.export.v1",
        "app_version": srv_mod.APP_VERSION,
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "API Key 与凭据已自动排除，本文件仅包含研究项目、文献、标注笔记、论文草稿与表达语料库。",
        "projects": projects,
        "documents": all_docs,
        "manuscripts": all_manuscripts,
        "phrases": phrases,
    }


def handle_get(handler: Any, path: str, query: Dict[str, Any]) -> bool:
    if path == "/api/system/offline-status":
        settings = storage.get_settings()
        enabled = settings.get("strict_offline_mode", "0") == "1"
        do_probe = (query.get("probe", ["1"])[0] if isinstance(query.get("probe"), list) else "1") != "0"
        runtimes = probe_local_ai_runtimes() if do_probe else {"offline_ocr": offline_ocr.detect_offline_ocr_engines()}
        handler._send_json({
            "ok": True,
            "strict_offline_mode": enabled,
            "local_runtimes": runtimes,
        })
        return True

    if path == "/api/system/backups":
        handler._send_json({"ok": True, **list_backups_info()})
        return True

    if path == "/api/system/export-json":
        payload = build_structured_json_export()
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        fname = f"DocuLab_XMU_export_{time.strftime('%Y%m%d_%H%M')}.json"
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Disposition", f'attachment; filename="{fname}"')
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header("Cache-Control", "no-store")
        handler._send_security_headers()
        handler.end_headers()
        handler.wfile.write(raw)
        return True

    if path == "/api/system/diagnostic-log":
        from core import server as srv_mod
        settings = storage.get_settings()
        report = logging_utils.build_diagnostic_report(
            app_version=srv_mod.APP_VERSION,
            release_date=srv_mod.RELEASE_DATE,
            data_dir=storage.DATA_DIR,
            db_path=storage.DB_PATH,
            strict_offline=settings.get("strict_offline_mode", "0") == "1",
        )
        fname = f"doculab_diagnostic_{time.strftime('%Y%m%d_%H%M%S')}.txt"
        data = report.encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "text/plain; charset=utf-8")
        handler.send_header("Content-Disposition", f'attachment; filename="{fname}"')
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "no-store")
        handler._send_security_headers()
        handler.end_headers()
        handler.wfile.write(data)
        return True

    return False


def handle_post(handler: Any, path: str, body: Dict[str, Any]) -> bool:
    if path == "/api/system/offline-mode":
        enabled = bool(body.get("enabled", False))
        storage.update_settings({"strict_offline_mode": "1" if enabled else "0"})
        _LOG.info("Strict offline mode set to %s", enabled)
        runtimes = probe_local_ai_runtimes()
        handler._send_json({
            "ok": True,
            "strict_offline_mode": enabled,
            "local_runtimes": runtimes,
            "message": "已开启严格本地离线模式（仅放行本机 127.0.0.1 服务与离线 OCR）" if enabled else "已关闭严格本地离线模式，恢复正常联网访问",
        })
        return True

    if path == "/api/system/backups":
        label = str(body.get("label") or "manual").strip()
        safe_label = "".join(c for c in label if c.isalnum() or c in ("_", "-"))[:32] or "manual"
        snap = storage.create_db_snapshot(safe_label)
        if not snap:
            handler._send_json({"error": "当前数据库不存在或完整性检查未通过，无法创建快照"}, 400)
            return True
        _LOG.info("Manual DB cold snapshot created: %s", snap.name)
        handler._send_json({
            "ok": True,
            "snapshot": snap.name,
            "path": str(snap),
            **list_backups_info(),
        })
        return True

    if path == "/api/system/backups/restore":
        snap_name = str(body.get("snapshot") or "").strip()
        try:
            res = restore_cold_backup(snap_name)
            _LOG.info("Cold backup restored: %s", snap_name)
            handler._send_json({**res, **list_backups_info()})
        except Exception as e:
            _LOG.warning("Cold backup restore failed: %s", e)
            handler._send_json({"error": str(e)}, 400)
        return True

    if path == "/api/system/backup-encrypted":
        password = str(body.get("password") or "")
        include_uploads = bool(body.get("include_uploads", False))
        try:
            zbytes = storage.create_backup_zip_bytes(include_uploads=include_uploads)
            enc_bytes = backup_crypto.encrypt_backup_bytes(zbytes, password)
            fname = f"DocuLab_XMU_backup_{time.strftime('%Y%m%d_%H%M')}.dlbak"
            handler.send_response(200)
            handler.send_header("Content-Type", "application/octet-stream")
            handler.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            handler.send_header("Content-Length", str(len(enc_bytes)))
            handler.send_header("Cache-Control", "no-store")
            handler._send_security_headers()
            handler.end_headers()
            handler.wfile.write(enc_bytes)
        except Exception as e:
            handler._send_json({"error": str(e)}, 400)
        return True

    if path == "/api/system/backup-decrypt":
        password = str(body.get("password") or "")
        data_b64 = str(body.get("data_b64") or "")
        try:
            raw = base64.b64decode(data_b64)
            plain_zip = backup_crypto.decrypt_backup_bytes(raw, password)
            fname = f"DocuLab_XMU_decrypted_{time.strftime('%Y%m%d_%H%M')}.zip"
            handler.send_response(200)
            handler.send_header("Content-Type", "application/zip")
            handler.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            handler.send_header("Content-Length", str(len(plain_zip)))
            handler.send_header("Cache-Control", "no-store")
            handler._send_security_headers()
            handler.end_headers()
            handler.wfile.write(plain_zip)
        except Exception as e:
            handler._send_json({"error": str(e)}, 400)
        return True

    if path == "/api/system/rollback-update":
        try:
            result = updater.rollback_latest_code_backup()
            _LOG.info("Code rollback completed: %s", result.get("backup_used"))
            handler._send_json(result)
        except Exception as e:
            _LOG.warning("Code rollback failed: %s", e)
            handler._send_json({"error": str(e)}, 400)
        return True

    return False
