"""
DocuLab v2.7 — Portable SQLite Storage Engine (macOS & Windows).
All data lives inside ./data/ next to DocuLab.py so the entire folder
can be copied across Mac and Windows computers seamlessly.
"""

import json
import os
import re
import sqlite3
import time
import io
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import xmu

import gzip
import shutil
import subprocess
import sys

IS_FROZEN = bool(getattr(sys, "frozen", False))
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent.parent
LEGACY_LOCAL_DATA_DIR = BASE_DIR / "data"
_LEGACY_DB_NAME = "historia" + "_studio.db"
PRESETS_PATH = RESOURCE_DIR / "core" / "presets.json"
RELEASES_URL = "https://box.xmu.edu.cn/share/f263be49a8f598b4fd921e496f"


def get_config_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "DocuLab-XMU"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "DocuLab-XMU"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "DocuLab-XMU"


CONFIG_DIR = get_config_dir()
CONFIG_PATH = CONFIG_DIR / "config.json"


def get_default_data_dir() -> Path:
    docs = Path.home() / "Documents"
    if docs.exists() or docs.parent.exists():
        return docs / "DocuLab_XMU_Data"
    return CONFIG_DIR / "data"


def _read_pointer_config() -> Dict[str, Any]:
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _write_pointer_config(data_dir: Path, extra: Optional[Dict[str, Any]] = None) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = _read_pointer_config()
        payload["data_dir"] = str(data_dir)
        payload["updated_at"] = time.time()
        if extra:
            payload.update(extra)
        CONFIG_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _inspect_sqlite_db(db_path: Path) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "exists": False,
        "size_bytes": 0,
        "mtime": 0.0,
        "projects_count": 0,
        "documents_count": 0,
        "processed_count": 0,
        "project_names": [],
    }
    if not db_path.exists() or not db_path.is_file():
        return info
    try:
        st = db_path.stat()
        info["exists"] = True
        info["size_bytes"] = st.st_size
        info["mtime"] = st.st_mtime
    except OSError:
        return info
    conn = None
    try:
        conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True, timeout=5)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "projects" in tables:
            rows = conn.execute("SELECT name FROM projects").fetchall()
            info["projects_count"] = len(rows)
            info["project_names"] = sorted({str(r[0] or "").strip() for r in rows if str(r[0] or "").strip()})
        if "documents" in tables:
            info["documents_count"] = int(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] or 0)
            info["processed_count"] = int(
                conn.execute(
                    "SELECT COUNT(*) FROM documents WHERE TRIM(COALESCE(segments_json, '')) NOT IN ('', '[]')"
                ).fetchone()[0]
                or 0
            )
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return info


def _db_richness_key(info: Dict[str, Any]) -> tuple:
    return (
        int(info.get("processed_count", 0)),
        int(info.get("documents_count", 0)),
        int(info.get("projects_count", 0)),
        int(info.get("size_bytes", 0)),
        float(info.get("mtime", 0.0)),
    )


def _db_has_more_data(candidate: Dict[str, Any], active: Dict[str, Any]) -> Dict[str, Any]:
    if not candidate.get("exists"):
        return {"has_more": False, "missing_projects": []}
    cand_names = set(candidate.get("project_names") or [])
    act_names = set(active.get("project_names") or [])
    missing_projects = sorted(cand_names - act_names)
    has_more = (
        bool(missing_projects)
        or int(candidate.get("projects_count", 0)) > int(active.get("projects_count", 0))
        or int(candidate.get("documents_count", 0)) > int(active.get("documents_count", 0))
        or int(candidate.get("processed_count", 0)) > int(active.get("processed_count", 0))
        or (
            float(candidate.get("mtime", 0.0)) > float(active.get("mtime", 0.0)) + 60.0
            and int(candidate.get("size_bytes", 0)) > int(active.get("size_bytes", 0))
        )
    )
    return {"has_more": has_more, "missing_projects": missing_projects}


def _sqlite_backup_file(src_db: Path, dst_db: Path) -> None:
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(src_db), timeout=15)
    dst_conn = sqlite3.connect(str(dst_db), timeout=15)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _archive_db_gz(src_db: Path, backups_dir: Path, label: str) -> Optional[Path]:
    if not src_db.exists():
        return None
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    gz_path = backups_dir / f"{label}_{ts}.db.gz"
    tmp_db = backups_dir / f".tmp_{label}_{ts}.db"
    try:
        try:
            _sqlite_backup_file(src_db, tmp_db)
            src_for_gz = tmp_db
        except Exception:
            src_for_gz = src_db
        with src_for_gz.open("rb") as fin, gzip.open(gz_path, "wb", compresslevel=6) as fout:
            shutil.copyfileobj(fin, fout)
        return gz_path
    except Exception:
        return None
    finally:
        tmp_db.unlink(missing_ok=True)


def _move_to_trash(target: Path) -> str:
    """Safely move a file or folder to the OS Trash / Recycle Bin. Never permanently deletes."""
    resolved = target.resolve()
    if not resolved.exists():
        return "not_found"

    if sys.platform == "darwin":
        escaped = str(resolved).replace("\\", "\\\\").replace("\"", "\\\"")
        script = f'tell application "Finder" to delete POSIX file "{escaped}"'
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=30)
            if res.returncode == 0 and not resolved.exists():
                return "macos_trash"
        except Exception:
            pass
        # Safe fallback: move into ~/.Trash with timestamp suffix (never permanent unlink)
        trash_dir = Path.home() / ".Trash"
        trash_dir.mkdir(parents=True, exist_ok=True)
        dest = trash_dir / f"{resolved.name}_{time.strftime('%Y%m%d_%H%M%S')}"
        shutil.move(str(resolved), str(dest))
        return "macos_trash_fallback"

    if sys.platform == "win32":
        escaped = str(resolved).replace("'", "''")
        if resolved.is_dir():
            ps = (
                "Add-Type -AssemblyName Microsoft.VisualBasic; "
                f"[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory('{escaped}', 'OnlyErrorDialogs', 'SendToRecycleBin')"
            )
        else:
            ps = (
                "Add-Type -AssemblyName Microsoft.VisualBasic; "
                f"[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile('{escaped}', 'OnlyErrorDialogs', 'SendToRecycleBin')"
            )
        res = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=30, **({"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}))
        if res.returncode == 0 and not resolved.exists():
            return "windows_recycle_bin"
        raise ValueError(f"无法将文件移入 Windows 回收站，已中止清理以保护数据：{res.stderr.strip() or '未知错误'}")

    trash_dir = Path.home() / ".local" / "share" / "Trash" / "files"
    trash_dir.mkdir(parents=True, exist_ok=True)
    dest = trash_dir / f"{resolved.name}_{time.strftime('%Y%m%d_%H%M%S')}"
    shutil.move(str(resolved), str(dest))
    return "linux_trash"


def _copy_dir_contents(src_dir: Path, dst_dir: Path) -> None:
    dst_dir.mkdir(parents=True, exist_ok=True)
    modern_db = src_dir / "doculab.db"
    legacy_db = src_dir / _LEGACY_DB_NAME
    modern_info = _inspect_sqlite_db(modern_db)
    legacy_info = _inspect_sqlite_db(legacy_db)

    # Smart DB selection: if both exist, pick whichever actually has more/newer research data
    # and archive the secondary DB into backups/ (without carrying over the legacy filename).
    dst_db = dst_dir / "doculab.db"
    if not dst_db.exists():
        winner = None
        secondary = None
        if modern_info["exists"] and legacy_info["exists"]:
            if _db_richness_key(legacy_info) > _db_richness_key(modern_info):
                winner, secondary = legacy_db, modern_db
            else:
                winner, secondary = modern_db, legacy_db
        elif modern_info["exists"]:
            winner = modern_db
        elif legacy_info["exists"]:
            winner = legacy_db

        if winner is not None:
            try:
                _sqlite_backup_file(winner, dst_db)
            except Exception:
                shutil.copy2(winner, dst_db)
        if secondary is not None:
            sec_info = _inspect_sqlite_db(secondary)
            if sec_info["documents_count"] > 0 or sec_info["projects_count"] > 0:
                _archive_db_gz(secondary, dst_dir / "backups", "migrated_secondary_db")

    for item in src_dir.iterdir():
        if item.name in (
            ".DS_Store",
            ".migrated_to_v37",
            "_update_staging",
            "_apply_update.py",
            "doculab.db",
            _LEGACY_DB_NAME,
        ):
            continue
        target = dst_dir / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        elif item.is_file():
            if not target.exists():
                shutil.copy2(item, target)


def _resolve_initial_data_dir() -> Path:
    env_override = (os.environ.get("DOCULAB_XMU_DATA_DIR") or "").strip()
    if env_override:
        return Path(env_override).expanduser()

    cfg = _read_pointer_config()
    saved_dir = (cfg.get("data_dir") or "").strip()
    if saved_dir:
        return Path(saved_dir).expanduser()

    target = get_default_data_dir()
    # Verify target is writable; fallback gracefully if OS denies Documents access
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".doculab_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except Exception:
        target = CONFIG_DIR / "data"
        try:
            target.mkdir(parents=True, exist_ok=True)
        except Exception:
            return LEGACY_LOCAL_DATA_DIR

    # Seamless auto-migration for existing users upgrading from <= v3.6.x
    legacy_db = LEGACY_LOCAL_DATA_DIR / "doculab.db"
    legacy_old_db = LEGACY_LOCAL_DATA_DIR / _LEGACY_DB_NAME
    marker = LEGACY_LOCAL_DATA_DIR / ".migrated_to_v37"
    has_legacy = legacy_db.exists() or legacy_old_db.exists()
    target_has_db = (target / "doculab.db").exists() or (target / _LEGACY_DB_NAME).exists()
    if has_legacy and not target_has_db and not marker.exists():
        try:
            _copy_dir_contents(LEGACY_LOCAL_DATA_DIR, target)
            ts_now = time.strftime("%Y-%m-%d %H:%M:%S")
            marker.write_text(f"Migrated to: {target}\nTime: {ts_now}\n", encoding="utf-8")
            _write_pointer_config(target, {"migrated_from": str(LEGACY_LOCAL_DATA_DIR)})
        except Exception:
            # If migration fails for any reason, stay on legacy dir so user never loses access
            return LEGACY_LOCAL_DATA_DIR
    else:
        _write_pointer_config(target)

    return target


DATA_DIR = _resolve_initial_data_dir()
UPLOADS_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "doculab.db"


def create_db_snapshot(label: str = "pre_update") -> Optional[Path]:
    if not DB_PATH.exists():
        return None
    ok, _msg = check_db_integrity()
    if not ok:
        return None
    backups_dir = DATA_DIR / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    snap_path = backups_dir / f"{label}_{ts}.db"
    _sqlite_backup_file(DB_PATH, snap_path)
    # Keep latest 10 automatic snapshots to prevent unbounded disk growth
    try:
        snaps = sorted(backups_dir.glob("*.db"), key=lambda x: x.stat().st_mtime, reverse=True)
        for old in snaps[10:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass
    return snap_path


def ensure_daily_cold_backup(keep_days: int = 7) -> Optional[Path]:
    """Create at most one automatic daily SQLite cold snapshot and prune older daily copies."""
    if not DB_PATH.exists():
        return None
    backups_dir = DATA_DIR / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    today = time.strftime("%Y%m%d")
    existing_today = list(backups_dir.glob(f"daily_{today}_*.db"))
    if existing_today:
        return existing_today[0]
    snap = create_db_snapshot(f"daily_{today}")
    try:
        dailies = sorted(backups_dir.glob("daily_*.db"), key=lambda x: x.stat().st_mtime, reverse=True)
        for old in dailies[keep_days:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass
    return snap


def _evaluate_legacy_safety() -> Dict[str, Any]:
    active_info = _inspect_sqlite_db(DB_PATH)
    candidates: List[Path] = []
    try:
        if LEGACY_LOCAL_DATA_DIR.exists() and LEGACY_LOCAL_DATA_DIR.resolve() != DATA_DIR.resolve():
            for name in ("doculab.db", _LEGACY_DB_NAME):
                p = LEGACY_LOCAL_DATA_DIR / name
                if p.exists():
                    candidates.append(p)
    except Exception:
        pass
    obsolete_db = DATA_DIR / _LEGACY_DB_NAME
    if DB_PATH.exists() and obsolete_db.exists():
        candidates.append(obsolete_db)

    richest_legacy: Dict[str, Any] = _inspect_sqlite_db(Path("__nonexistent__"))
    has_more = False
    missing_projects: List[str] = []
    for cand in candidates:
        ci = _inspect_sqlite_db(cand)
        if _db_richness_key(ci) > _db_richness_key(richest_legacy):
            richest_legacy = ci
        cmp_res = _db_has_more_data(ci, active_info)
        if cmp_res["has_more"]:
            has_more = True
            for mp in cmp_res["missing_projects"]:
                if mp not in missing_projects:
                    missing_projects.append(mp)

    return {
        "active_db_info": active_info,
        "legacy_db_info": richest_legacy,
        "legacy_has_more_data": has_more,
        "legacy_missing_projects": missing_projects,
    }


def get_storage_info() -> Dict[str, Any]:
    db_size = DB_PATH.stat().st_size if DB_PATH.exists() else 0
    up_count = 0
    up_size = 0
    if UPLOADS_DIR.exists():
        for f in UPLOADS_DIR.rglob("*"):
            if f.is_file() and f.name != ".DS_Store":
                up_count += 1
                try:
                    up_size += f.stat().st_size
                except OSError:
                    pass
    legacy_size = 0
    legacy_exists = False
    try:
        if LEGACY_LOCAL_DATA_DIR.exists() and LEGACY_LOCAL_DATA_DIR.resolve() != DATA_DIR.resolve():
            for f in LEGACY_LOCAL_DATA_DIR.rglob("*"):
                if f.is_file() and f.name not in (".DS_Store", ".migrated_to_v37"):
                    legacy_exists = True
                    try:
                        legacy_size += f.stat().st_size
                    except OSError:
                        pass
    except Exception:
        pass

    obsolete_db = DATA_DIR / _LEGACY_DB_NAME
    obsolete_db_exists = DB_PATH.exists() and obsolete_db.exists()
    obsolete_db_size = obsolete_db.stat().st_size if obsolete_db_exists else 0

    safety = _evaluate_legacy_safety()
    act = safety["active_db_info"]
    leg = safety["legacy_db_info"]

    return {
        "data_dir": str(DATA_DIR),
        "default_data_dir": str(get_default_data_dir()),
        "config_path": str(CONFIG_PATH),
        "app_dir": str(BASE_DIR),
        "db_size_bytes": db_size,
        "uploads_count": up_count,
        "uploads_size_bytes": up_size,
        "legacy_data_exists": legacy_exists,
        "legacy_data_dir": str(LEGACY_LOCAL_DATA_DIR),
        "legacy_data_size_bytes": legacy_size,
        "obsolete_db_exists": obsolete_db_exists,
        "obsolete_db_size_bytes": obsolete_db_size,
        "cleanable_total_bytes": legacy_size + obsolete_db_size,
        "active_projects_count": act["projects_count"],
        "active_documents_count": act["documents_count"],
        "legacy_projects_count": leg["projects_count"],
        "legacy_documents_count": leg["documents_count"],
        "legacy_has_more_data": safety["legacy_has_more_data"],
        "legacy_missing_projects": safety["legacy_missing_projects"],
        "is_frozen": IS_FROZEN,
        "releases_url": RELEASES_URL,
        "needs_onboarding_import": _needs_onboarding_import(),
        "platform": sys.platform,
    }


def cleanup_legacy_data() -> Dict[str, Any]:
    if not DB_PATH.exists():
        raise ValueError("当前数据目录尚未建立有效数据库，为保障安全暂不执行旧数据清理")

    # Hard Safety Gate: refuse cleanup if any legacy DB holds more/newer projects or documents
    safety = _evaluate_legacy_safety()
    if safety["legacy_has_more_data"]:
        act = safety["active_db_info"]
        leg = safety["legacy_db_info"]
        missing_str = f"（包含当前库未收录的项目：{'、'.join(safety['legacy_missing_projects'][:5])}）" if safety["legacy_missing_projects"] else ""
        raise ValueError(
            f"安全拦截：检测到旧版数据库包含更多或更新的研究数据"
            f"（旧库：{leg['projects_count']} 个项目 / {leg['documents_count']} 篇文献；"
            f"当前库：{act['projects_count']} 个项目 / {act['documents_count']} 篇文献）{missing_str}，"
            f"已自动阻止清理！请先在「更改目录」接入旧目录核对后再操作。"
        )

    freed = 0
    cleaned_items = []
    backups_dir = DATA_DIR / "backups"

    # 1. Archive & move obsolete pre-rename DB file inside active DATA_DIR to OS Trash
    obsolete_db = DATA_DIR / _LEGACY_DB_NAME
    if obsolete_db.exists():
        try:
            obs_info = _inspect_sqlite_db(obsolete_db)
            if obs_info["projects_count"] > 0 or obs_info["documents_count"] > 0:
                _archive_db_gz(obsolete_db, backups_dir, "archived_legacy_db")
            freed += obsolete_db.stat().st_size
            _move_to_trash(obsolete_db)
            cleaned_items.append("旧版遗留数据库文件（已移入系统废纸篓/回收站）")
        except Exception as e:
            raise ValueError(f"移入废纸篓失败：{e}")

    # 2. Archive legacy DB & move old DocuLab/data/ folder to OS Trash (never permanent delete)
    if LEGACY_LOCAL_DATA_DIR.exists() and LEGACY_LOCAL_DATA_DIR.resolve() != DATA_DIR.resolve():
        for name in ("doculab.db", _LEGACY_DB_NAME):
            cand = LEGACY_LOCAL_DATA_DIR / name
            if cand.exists():
                ci = _inspect_sqlite_db(cand)
                if ci["projects_count"] > 0 or ci["documents_count"] > 0:
                    _archive_db_gz(cand, backups_dir, "archived_legacy_folder_db")
        for f in LEGACY_LOCAL_DATA_DIR.rglob("*"):
            if f.is_file():
                try:
                    freed += f.stat().st_size
                except OSError:
                    pass
        try:
            _move_to_trash(LEGACY_LOCAL_DATA_DIR)
            cleaned_items.append(f"{LEGACY_LOCAL_DATA_DIR}（已移入系统废纸篓/回收站）")
        except Exception as e:
            raise ValueError(f"将旧版程序内 data 目录移入废纸篓失败：{e}")

    return {"ok": True, "freed_bytes": freed, "cleaned_items": cleaned_items, "moved_to_trash": True, **get_storage_info()}


def _needs_onboarding_import() -> bool:
    cfg = _read_pointer_config()
    if cfg.get("onboarding_dismissed") or cfg.get("migrated_from") or cfg.get("imported_legacy_from"):
        return False
    if not DB_PATH.exists():
        return True
    conn = None
    try:
        conn = sqlite3.connect(f"file:{DB_PATH.resolve()}?mode=ro", uri=True, timeout=5)
        proj_cnt = int(conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] or 0)
        real_doc_cnt = int(conn.execute("SELECT COUNT(*) FROM documents WHERE id != 'doc_demo'").fetchone()[0] or 0)
        return proj_cnt <= 1 and real_doc_cnt == 0
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def dismiss_onboarding() -> Dict[str, Any]:
    _write_pointer_config(DATA_DIR, {"onboarding_dismissed": True})
    return {"ok": True}


def import_legacy_dir(folder_str: str) -> Dict[str, Any]:
    """Import an older DocuLab (e.g. v3.6.0) folder or its internal data/ folder safely without deleting the source."""
    raw = (folder_str or "").strip()
    if not raw:
        raise ValueError("请选择旧版 DocuLab 文件夹或其内部的 data 文件夹")
    picked = Path(raw).expanduser().resolve()
    if not picked.exists() or not picked.is_dir():
        raise ValueError("所选路径不存在或不是文件夹")

    src_dir: Optional[Path] = None
    for cand in (picked, picked / "data"):
        if (cand / "doculab.db").is_file() or (cand / _LEGACY_DB_NAME).is_file():
            src_dir = cand.resolve()
            break
    if src_dir is None:
        raise ValueError("未在所选文件夹中找到旧版 DocuLab 数据库（doculab.db），请选择旧版 DocuLab 主文件夹或其内部的 data 文件夹。")

    cur_dir = DATA_DIR.resolve()
    if src_dir == cur_dir or cur_dir in src_dir.parents or src_dir in cur_dir.parents:
        raise ValueError("所选目录与当前正在使用的数据目录相同或存在包含关系，无需重复导入。")

    modern_db = src_dir / "doculab.db"
    legacy_db = src_dir / _LEGACY_DB_NAME
    modern_info = _inspect_sqlite_db(modern_db)
    legacy_info = _inspect_sqlite_db(legacy_db)

    winner: Optional[Path] = None
    secondary: Optional[Path] = None
    if modern_info["exists"] and legacy_info["exists"]:
        if _db_richness_key(legacy_info) > _db_richness_key(modern_info):
            winner, secondary = legacy_db, modern_db
        else:
            winner, secondary = modern_db, legacy_db
    elif modern_info["exists"]:
        winner = modern_db
    elif legacy_info["exists"]:
        winner = legacy_db

    if winner is None:
        raise ValueError("所选旧版目录中未找到有效的 SQLite 数据库文件")

    try:
        create_db_snapshot("pre_legacy_import")
    except Exception:
        pass

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

    try:
        _sqlite_backup_file(winner, DB_PATH)
    except Exception:
        shutil.copy2(winner, DB_PATH)

    if secondary is not None:
        sec_info = _inspect_sqlite_db(secondary)
        if sec_info["documents_count"] > 0 or sec_info["projects_count"] > 0:
            _archive_db_gz(secondary, DATA_DIR / "backups", "imported_secondary_db")

    copied_uploads = 0
    src_uploads = src_dir / "uploads"
    if src_uploads.exists() and src_uploads.is_dir():
        for item in src_uploads.rglob("*"):
            if not item.is_file() or item.name == ".DS_Store":
                continue
            rel = item.relative_to(src_uploads)
            dst_file = UPLOADS_DIR / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            if not dst_file.exists():
                shutil.copy2(item, dst_file)
                copied_uploads += 1

    init_db()
    _write_pointer_config(DATA_DIR, {"onboarding_dismissed": True, "imported_legacy_from": str(src_dir)})

    imported_info = _inspect_sqlite_db(DB_PATH)
    return {
        "ok": True,
        "imported_from": str(src_dir),
        "imported_projects": imported_info["projects_count"],
        "imported_documents": imported_info["documents_count"],
        "copied_uploads": copied_uploads,
        **get_storage_info(),
    }


def set_data_dir(new_dir_str: str, mode: str = "auto") -> Dict[str, Any]:
    global DATA_DIR, UPLOADS_DIR, DB_PATH
    raw = (new_dir_str or "").strip()
    if not raw:
        raise ValueError("数据目录路径不能为空")
    new_path = Path(raw).expanduser().resolve()
    cur_path = DATA_DIR.resolve()
    if new_path == cur_path:
        return {"action": "unchanged", **get_storage_info()}

    # Prevent moving into a child or parent of current DATA_DIR
    if cur_path in new_path.parents or new_path in cur_path.parents:
        raise ValueError("新数据目录不能与当前数据目录存在父子包含关系，请选择独立文件夹")

    new_path.mkdir(parents=True, exist_ok=True)
    probe = new_path / ".doculab_write_test"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except Exception as e:
        raise ValueError(f"无法写入目标目录，请检查文件夹权限：{e}")

    # Safety snapshot before switching away from current DATA_DIR
    try:
        create_db_snapshot("pre_switch")
    except Exception:
        pass

    target_db = new_path / "doculab.db"
    target_legacy_db = new_path / _LEGACY_DB_NAME
    if not target_db.exists() and target_legacy_db.exists():
        try:
            _sqlite_backup_file(target_legacy_db, target_db)
        except Exception:
            shutil.copy2(target_legacy_db, target_db)

    has_existing_db = target_db.exists()
    action = "attached" if (mode == "attach" or (mode == "auto" and has_existing_db)) else "migrated"

    if action == "migrated":
        (new_path / "uploads").mkdir(parents=True, exist_ok=True)
        if DB_PATH.exists():
            _sqlite_backup_file(DB_PATH, target_db)
        if UPLOADS_DIR.exists():
            shutil.copytree(UPLOADS_DIR, new_path / "uploads", dirs_exist_ok=True)

    DATA_DIR = new_path
    UPLOADS_DIR = DATA_DIR / "uploads"
    DB_PATH = DATA_DIR / "doculab.db"
    _write_pointer_config(DATA_DIR)
    init_db()
    return {"action": action, **get_storage_info()}

_PRESETS = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
DEFAULT_PROVIDERS = _PRESETS["providers"]
DEFAULT_SETTINGS = _PRESETS["settings"]
MINICPM_PRESET = next(p for p in DEFAULT_PROVIDERS if p["id"] == "minicpm")
if ((BASE_DIR / "runtime").is_dir() and (BASE_DIR / "models/MiniCPM-OCR-1.0/model.safetensors").is_file()) or (
        not IS_FROZEN and (BASE_DIR.parent.parent / "MinerU/.mineru-runtime/bin/python").is_file()
        and (Path.home() / ".cache/modelscope/hub/models/OpenBMB/MiniCPM-OCR-1.0/model.safetensors").is_file()):
    DEFAULT_SETTINGS.update(ocr_provider_id="minicpm", ocr_model_id="MiniCPM-OCR-1.0")
    MINICPM_PRESET["models"][0]["verified"] = True


LAST_INTEGRITY_OK: bool = True
LAST_INTEGRITY_MSG: str = "ok"
_DB_WAL_INITIALIZED: set = set()


def _harden_db_permissions(db_file: Path) -> None:
    if os.name != "posix":
        return
    try:
        if db_file.exists():
            os.chmod(db_file, 0o600)
    except OSError:
        pass


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    legacy = DATA_DIR / _LEGACY_DB_NAME
    if not DB_PATH.exists() and legacy.exists():
        import shutil
        shutil.copy2(legacy, DB_PATH)
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 15000;")
    db_key = str(DB_PATH)
    if db_key not in _DB_WAL_INITIALIZED:
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
        except Exception:
            pass
        _DB_WAL_INITIALIZED.add(db_key)
        _harden_db_permissions(DB_PATH)
    return conn


def check_db_integrity() -> tuple:
    """Run lightweight SQLite PRAGMA quick_check to detect corruption early."""
    global LAST_INTEGRITY_OK, LAST_INTEGRITY_MSG
    if not DB_PATH.exists():
        LAST_INTEGRITY_OK = True
        LAST_INTEGRITY_MSG = "ok"
        return True, "ok"
    conn = get_conn()
    try:
        rows = conn.execute("PRAGMA quick_check;").fetchall()
        msgs = [str(r[0]) for r in rows if r]
        ok = len(msgs) == 1 and msgs[0].lower() == "ok"
        LAST_INTEGRITY_OK = ok
        LAST_INTEGRITY_MSG = "; ".join(msgs) if msgs else "ok"
        return ok, LAST_INTEGRITY_MSG
    except Exception as e:
        LAST_INTEGRITY_OK = False
        LAST_INTEGRITY_MSG = str(e)
        return False, str(e)
    finally:
        conn.close()


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS providers (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                api_type TEXT NOT NULL DEFAULT 'openai',
                base_url TEXT NOT NULL DEFAULT '',
                api_key TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 0,
                is_custom INTEGER NOT NULL DEFAULT 0,
                models_json TEXT NOT NULL DEFAULT '[]',
                sort_order INTEGER NOT NULL DEFAULT 0,
                proxy_mode TEXT NOT NULL DEFAULT 'inherit',
                custom_proxy TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                era TEXT NOT NULL DEFAULT '',
                source_lang TEXT NOT NULL DEFAULT '自动识别',
                target_lang TEXT NOT NULL DEFAULT '简体中文',
                domain_memory TEXT NOT NULL DEFAULT '',
                glossary_json TEXT NOT NULL DEFAULT '[]',
                custom_folders_json TEXT NOT NULL DEFAULT '[]',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                title TEXT NOT NULL,
                filename TEXT NOT NULL DEFAULT '',
                file_relpath TEXT NOT NULL DEFAULT '',
                mime_type TEXT NOT NULL DEFAULT '',
                doc_type TEXT NOT NULL DEFAULT 'handwritten',
                source_lang TEXT NOT NULL DEFAULT '自动识别',
                target_lang TEXT NOT NULL DEFAULT '简体中文',
                era TEXT NOT NULL DEFAULT '',
                source_citation TEXT NOT NULL DEFAULT '',
                segments_json TEXT NOT NULL DEFAULT '[]',
                entities_json TEXT NOT NULL DEFAULT '{}',
                summary TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                chat_history_json TEXT NOT NULL DEFAULT '[]',
                bib_json TEXT NOT NULL DEFAULT '{}',
                custom_folder TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS text_annotations (
                id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                segment_id TEXT NOT NULL,
                field TEXT NOT NULL,
                start_offset INTEGER NOT NULL,
                end_offset INTEGER NOT NULL,
                anchor_text TEXT NOT NULL DEFAULT '',
                prefix_context TEXT NOT NULL DEFAULT '',
                suffix_context TEXT NOT NULL DEFAULT '',
                is_bold INTEGER NOT NULL DEFAULT 0,
                highlight_color TEXT NOT NULL DEFAULT '',
                text_color TEXT NOT NULL DEFAULT '',
                comment TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_text_annotations_doc
                ON text_annotations(document_id, segment_id, field);

            CREATE INDEX IF NOT EXISTS idx_documents_project_created
                ON documents(project_id, created_at, id);

            CREATE INDEX IF NOT EXISTS idx_documents_updated
                ON documents(updated_at DESC);
            """
        )

        # v3.2.0 seamless schema migration: add bib_json if upgrading from <= v3.1.x
        doc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
        if "bib_json" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN bib_json TEXT NOT NULL DEFAULT '{}'")
        if "source_prompt" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN source_prompt TEXT NOT NULL DEFAULT ''")
        if "custom_folder" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN custom_folder TEXT NOT NULL DEFAULT ''")
        proj_cols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
        if "custom_folders_json" not in proj_cols:
            conn.execute("ALTER TABLE projects ADD COLUMN custom_folders_json TEXT NOT NULL DEFAULT '[]'")
        try:
            conn.execute("ALTER TABLE documents ADD COLUMN last_synced_at REAL DEFAULT 0")
        except Exception:
            pass

        # v3.2.2 seamless schema migration: add per-provider proxy_mode & custom_proxy
        prov_cols = {r["name"] for r in conn.execute("PRAGMA table_info(providers)").fetchall()}
        if "proxy_mode" not in prov_cols:
            conn.execute("ALTER TABLE providers ADD COLUMN proxy_mode TEXT NOT NULL DEFAULT 'inherit'")
        if "custom_proxy" not in prov_cols:
            conn.execute("ALTER TABLE providers ADD COLUMN custom_proxy TEXT NOT NULL DEFAULT ''")

        # Seed built-in providers (INSERT OR IGNORE ensures upgrades add new presets like PaddleOCR & MinerU Local without overwriting user keys)
        for idx, p in enumerate(DEFAULT_PROVIDERS):
            conn.execute(
                """
                INSERT OR IGNORE INTO providers (id, name, api_type, base_url, api_key, enabled, is_custom, models_json, sort_order, proxy_mode, custom_proxy)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    p["id"],
                    p["name"],
                    p["api_type"],
                    p["base_url"],
                    p.get("api_key", ""),
                    1 if p.get("enabled") else 0,
                    1 if p.get("is_custom") else 0,
                    json.dumps(p.get("models", []), ensure_ascii=False),
                    idx,
                    p.get("proxy_mode", "inherit"),
                    p.get("custom_proxy", ""),
                ),
            )

        # v3.6.0: Merge any newly added default models from presets.json into existing providers (non-destructive)
        for p in DEFAULT_PROVIDERS:
            row = conn.execute("SELECT models_json FROM providers WHERE id=?", (p["id"],)).fetchone()
            if not row:
                continue
            try:
                cur_m = json.loads(row["models_json"] or "[]")
            except Exception:
                cur_m = []
            cur_ids = {m.get("id") for m in cur_m if isinstance(m, dict)}
            added = [m for m in p.get("models", []) if m.get("id") not in cur_ids]
            if added:
                conn.execute("UPDATE providers SET models_json=? WHERE id=?", (json.dumps(added + cur_m, ensure_ascii=False), p["id"]))

        # v3.6.0: Ensure unconfigured/unverified paddleocr_local starts disabled (matching mineru_local & ollama)
        pl_row = conn.execute("SELECT base_url, api_key, models_json, enabled FROM providers WHERE id='paddleocr_local'").fetchone()
        if pl_row and pl_row["enabled"]:
            try:
                pl_models = json.loads(pl_row["models_json"] or "[]")
            except Exception:
                pl_models = []
            has_ver = any(isinstance(m, dict) and m.get("verified") for m in pl_models)
            if not has_ver and (pl_row["base_url"] or "").strip() == "ht" + "tp://localhost:8080/layout-parsing" and not (pl_row["api_key"] or "").strip():
                conn.execute("UPDATE providers SET enabled=0 WHERE id='paddleocr_local'")

        # Migrate pre-wizard databases only once. Old releases seeded GPT-4o
        # even on machines where the user had never configured translation.
        prior = dict(conn.execute("SELECT key, value FROM app_settings"))
        if "xmu_choices_version" not in prior:
            pair = (prior.get("translate_provider_id"), prior.get("translate_model_id"))
            if all(pair) and prior.get("ocr_provider_id") and prior.get("ocr_model_id"):
                provider = conn.execute("SELECT api_key FROM providers WHERE id=?", (pair[0],)).fetchone()
                configured = provider and (provider["api_key"].strip() or pair != ("openai", "gpt-4o"))
                if configured:
                    conn.executemany("INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, '1')",
                                     [("xmu_ocr_chosen",), ("xmu_translate_chosen",)])
            conn.execute("INSERT INTO app_settings (key, value) VALUES ('xmu_choices_version', '1')")

        # Seed default settings
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)", (k, str(v)))

        # v3.3.0 seamless migration: if no model has explicit `verified` flag yet, mark active default OCR/Translate models as verified so sidebar stays populated on upgrade
        all_provs = conn.execute("SELECT id, api_key, enabled, api_type, base_url, models_json FROM providers").fetchall()
        has_any_verified_key = False
        parsed_provs = []
        for pr in all_provs:
            try:
                mlist = json.loads(pr["models_json"] or "[]")
            except Exception:
                mlist = []
            if any(isinstance(m, dict) and "verified" in m for m in mlist):
                has_any_verified_key = True
            parsed_provs.append((pr, mlist))
        if not has_any_verified_key:
            s_rows = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings").fetchall()}
            active_pairs = {
                (s_rows.get("ocr_provider_id", ""), s_rows.get("ocr_model_id", "")),
                (s_rows.get("translate_provider_id", ""), s_rows.get("translate_model_id", "")),
            }
            for pr, mlist in parsed_provs:
                pid = pr["id"]
                is_local_mineru = pr["api_type"] == "mineru" and pr["base_url"] and "mineru.net" not in pr["base_url"].lower()
                is_ready = bool((pr["api_key"] or "").strip()) or (pid == "ollama" and bool(pr["enabled"])) or (is_local_mineru and bool(pr["enabled"]))
                if not is_ready:
                    continue
                changed = False
                for m in mlist:
                    if isinstance(m, dict) and (pid, m.get("id", "")) in active_pairs:
                        m["verified"] = True
                        changed = True
                if changed:
                    conn.execute("UPDATE providers SET models_json=? WHERE id=?", (json.dumps(mlist, ensure_ascii=False), pid))

        # Seed starter project & demo document
        if conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0:
            now = time.time()
            proj_id = "proj_default"
            glossary = [
                {"source": "Reichsstadt", "target": "帝国自由市", "note": "神圣罗马帝国直属自由城市"},
                {"source": "Handelsmann", "target": "商号/商人", "note": "18-19世纪德语商贸史料常用称谓"},
                {"source": "总署", "target": "总理各国事务衙门", "note": "晚清外交档案常见简称"},
            ]
            conn.execute(
                """
                INSERT INTO projects (id, name, description, era, source_lang, target_lang, domain_memory, glossary_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proj_id,
                    "默认史料研究项目",
                    "支持多语种手写体与印刷体高精度识别、流畅学术翻译与 Obsidian 双向链接联动。",
                    "18–19世纪",
                    "自动识别",
                    "简体中文",
                    "请严格忠实于原始史料拼写、标点与段落结构；模糊字迹用 [?] 标出；译文既要忠实史料原意，又要符合现代汉语流畅自然的学术表达，消除生硬的翻译腔。",
                    json.dumps(glossary, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            demo_segments = [
                {
                    "id": "seg_1",
                    "original": "Frankfurt am Mayn, den 14. März 1812.\nVerzeichniß der hiesigen Handelsleute und deren Waarenlager.",
                    "translation": "1812年3月14日，美因河畔法兰克福。\n本市各家商号及其货栈名录。",
                    "note": "原件采用19世纪初德语哥特体（Fraktur）旧拼法：Mayn（今 Main）、Verzeichniß（今 Verzeichnis）。",
                    "confidence": "high",
                },
                {
                    "id": "seg_2",
                    "original": "Herr Johann Friedrich Bethmann, Wechsel- und Bankgeschäft in der Buchgasse Nr. 201.",
                    "translation": "约翰·弗里德里希·贝特曼先生，经营汇兑与银行业务，铺址位于书街（Buchgasse）201号。",
                    "note": "Bethmann 家族为18至19世纪法兰克福极具影响力的金融世家。",
                    "confidence": "high",
                },
            ]
            demo_entities = {
                "people": ["Johann Friedrich Bethmann (约翰·弗里德里希·贝特曼)"],
                "places": ["Frankfurt am Mayn (美因河畔法兰克福)", "Buchgasse Nr. 201 (书街201号)"],
                "dates": ["1812年3月14日"],
                "organizations": ["Bethmann 汇兑与银行商号"],
                "terms": ["Handelsleute (商号/商人)", "Wechsel- und Bankgeschäft (汇兑与银行业务)"],
            }
            conn.execute(
                """
                INSERT INTO documents (
                    id, project_id, title, filename, file_relpath, mime_type, doc_type,
                    source_lang, target_lang, era, source_citation, segments_json,
                    entities_json, summary, notes, chat_history_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "doc_demo",
                    proj_id,
                    "示例文献：1812年法兰克福商贸名录节选",
                    "",
                    "",
                    "text/plain",
                    "print",
                    "德语 (Fraktur / 历史文献)",
                    "简体中文",
                    "1812年",
                    "Frankfurt 1812 Handelsverzeichnis (示例)",
                    json.dumps(demo_segments, ensure_ascii=False),
                    json.dumps(demo_entities, ensure_ascii=False),
                    "示例展示了原件核对、逐段原文译文对照、单段精译润色、历史实体提取及 Obsidian 同步工作流。",
                    "可直接上传档案或扫描件，用 MiniCPM 在本机识别。需要翻译或研读时，可在「平台设置」绑定厦门大学 API Key。",
                    "[]",
                    now,
                    now,
                ),
            )
        _init_fts_schema(conn)
        _ensure_fts_populated(conn)
        conn.commit()
    finally:
        conn.close()
    _harden_db_permissions(DB_PATH)
    check_db_integrity()


def resolve_upload_path(file_relpath: str) -> Optional[Path]:
    if not file_relpath:
        return None
    base_name = Path(str(file_relpath)).name
    if not base_name or base_name in (".", ".."):
        return None
    p = UPLOADS_DIR / base_name
    if p.exists() and p.is_file():
        return p
    try:
        alt = Path(file_relpath).resolve()
        data_root = DATA_DIR.resolve()
        uploads_root = UPLOADS_DIR.resolve()
        if (alt.is_relative_to(uploads_root) or alt.is_relative_to(data_root)) and alt.exists() and alt.is_file():
            return alt
    except Exception:
        pass
    return None


# ---------------- Providers & Settings ----------------

def _public_provider(item):
    if item["id"] == "xmu":
        item.update(api_key=xmu.MASK if xmu.saved_key() else "", base_url=xmu.BASE,
                    api_type="openai", proxy_mode="direct", custom_proxy="")
    return item


def list_providers() -> List[Dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM providers ORDER BY sort_order ASC, name ASC").fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["enabled"] = bool(item["enabled"])
            item["is_custom"] = bool(item["is_custom"])
            item["models"] = json.loads(item.pop("models_json") or "[]")
            out.append(_public_provider(item))
        return out
    finally:
        conn.close()


def get_provider(provider_id: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    try:
        r = conn.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()
        if not r:
            return None
        item = dict(r)
        item["enabled"] = bool(item["enabled"])
        item["is_custom"] = bool(item["is_custom"])
        item["models"] = json.loads(item.pop("models_json") or "[]")
        return _public_provider(item)
    finally:
        conn.close()


def save_provider(data: Dict[str, Any]) -> Dict[str, Any]:
    conn = get_conn()
    try:
        pid = data.get("id") or f"custom_{uuid.uuid4().hex[:8]}"
        existing = conn.execute("SELECT * FROM providers WHERE id = ?", (pid,)).fetchone()
        if pid == "xmu":
            if "api_key" in data:
                xmu.save_key(data["api_key"].strip())
            data = dict(data, api_type="openai", base_url=xmu.BASE, api_key="", proxy_mode="direct", custom_proxy="")
        elif pid == "minicpm":
            data = dict(data, api_type="minicpm", base_url="", api_key="", models=[{
                **MINICPM_PRESET["models"][0],
                "verified": any(m.get("verified") for m in data.get("models", []))}])
        models_json = json.dumps(data.get("models", []), ensure_ascii=False)
        valid_pm = {"inherit", "auto", "direct", "custom"}
        if existing:
            raw_pm = str(data.get("proxy_mode", existing["proxy_mode"] if "proxy_mode" in existing.keys() else "inherit") or "inherit").strip().lower()
            proxy_mode = raw_pm if raw_pm in valid_pm else "inherit"
            custom_proxy = str(data.get("custom_proxy", existing["custom_proxy"] if "custom_proxy" in existing.keys() else "") or "").strip()
            conn.execute(
                "UPDATE providers SET name=?, api_type=?, base_url=?, api_key=?, enabled=?, models_json=?, proxy_mode=?, custom_proxy=? WHERE id=?",
                (
                    data.get("name", existing["name"]).strip(),
                    data.get("api_type", existing["api_type"]),
                    data.get("base_url", existing["base_url"]).strip(),
                    (existing["api_key"] if is_masked_api_key(data.get("api_key", "")) else data.get("api_key", existing["api_key"]).strip()),
                    1 if data.get("enabled", bool(existing["enabled"])) else 0,
                    models_json if "models" in data else existing["models_json"],
                    proxy_mode,
                    custom_proxy,
                    pid,
                ),
            )
        else:
            max_order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM providers").fetchone()[0]
            raw_pm = str(data.get("proxy_mode", "inherit") or "inherit").strip().lower()
            proxy_mode = raw_pm if raw_pm in valid_pm else "inherit"
            custom_proxy = str(data.get("custom_proxy", "") or "").strip()
            conn.execute(
                "INSERT INTO providers (id, name, api_type, base_url, api_key, enabled, is_custom, models_json, sort_order, proxy_mode, custom_proxy) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pid,
                    data.get("name", "自定义服务商").strip() or "自定义服务商",
                    data.get("api_type", "openai"),
                    data.get("base_url", "").strip(),
                    data.get("api_key", "").strip(),
                    1 if data.get("enabled", True) else 0,
                    1,
                    models_json,
                    max_order + 1,
                    proxy_mode,
                    custom_proxy,
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return get_provider(pid)


_API_KEY_MASK_TOKEN = "••••"


def is_masked_api_key(val: Any) -> bool:
    s = str(val or "").strip()
    return bool(s and _API_KEY_MASK_TOKEN in s)


def mask_api_key(raw_key: Any) -> str:
    s = str(raw_key or "").strip()
    if not s:
        return ""
    if _API_KEY_MASK_TOKEN in s:
        return s
    if len(s) <= 8:
        return _API_KEY_MASK_TOKEN * 2
    return f"{s[:3]}{_API_KEY_MASK_TOKEN * 2}{s[-4:]}"


def sanitize_provider_for_client(provider: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(provider, dict):
        return provider
    out = dict(provider)
    raw_key = str(out.get("api_key") or "").strip()
    out["has_api_key"] = bool(raw_key)
    out["api_key"] = mask_api_key(raw_key)
    return out


def resolve_provider_for_runtime(provider: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """If an incoming provider payload carries a masked api_key, hydrate the real key from SQLite."""
    if not isinstance(provider, dict):
        return provider
    out = dict(provider)
    incoming_key = str(out.get("api_key") or "").strip()
    if is_masked_api_key(incoming_key) or (not incoming_key and out.get("has_api_key")):
        stored = get_provider(str(out.get("id") or ""))
        if stored:
            out["api_key"] = stored.get("api_key", "")
    return out


def delete_provider(provider_id: str) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM providers WHERE id = ? AND is_custom = 1", (provider_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def get_settings() -> Dict[str, str]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        data = dict(DEFAULT_SETTINGS)
        for r in rows:
            data[r["key"]] = r["value"]
        return data
    finally:
        conn.close()


def needs_model_setup() -> bool:
    if xmu.saved_key():
        return False
    settings = get_settings()
    return not all(settings.get(f"xmu_{kind}_chosen") == "1" for kind in ("ocr", "translate"))


def update_settings(updates: Dict[str, Any], *, user_choice: bool = False) -> Dict[str, str]:
    if user_choice:
        updates = dict(updates)
        for kind in ("ocr", "translate"):
            if updates.get(kind + "_provider_id") and updates.get(kind + "_model_id"):
                updates[f"xmu_{kind}_chosen"] = "1"
    conn = get_conn()
    try:
        for k, v in updates.items():
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(k), str(v)),
            )
        conn.commit()
    finally:
        conn.close()
    return get_settings()


# ---------------- Projects ----------------

def list_projects() -> List[Dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM documents d WHERE d.project_id = p.id) AS doc_count FROM projects p ORDER BY p.updated_at DESC"
        ).fetchall()
        res = []
        for r in rows:
            item = dict(r)
            item["glossary"] = json.loads(item.pop("glossary_json") or "[]")
            try:
                cf = json.loads(item.pop("custom_folders_json", "[]") or "[]")
                item["custom_folders"] = [str(x).strip() for x in cf if str(x).strip()] if isinstance(cf, list) else []
            except Exception:
                item["custom_folders"] = []
            res.append(item)
        return res
    finally:
        conn.close()


def get_project(project_id: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    try:
        r = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not r:
            return None
        item = dict(r)
        item["glossary"] = json.loads(item.pop("glossary_json") or "[]")
        try:
            cf = json.loads(item.pop("custom_folders_json", "[]") or "[]")
            item["custom_folders"] = [str(x).strip() for x in cf if str(x).strip()] if isinstance(cf, list) else []
        except Exception:
            item["custom_folders"] = []
        return item
    finally:
        conn.close()


DEFAULT_PROJECT_DESCRIPTION = "支持多语种手写体与印刷体高精度识别、流畅学术翻译与 Obsidian 双向链接联动。"
DEFAULT_PROJECT_DOMAIN_MEMORY = (
    "请严格忠实于原始史料拼写、标点与段落结构；模糊字迹用 [?] 标出；"
    "译文既要忠实史料原意，又要符合现代汉语流畅自然的学术表达，消除生硬的翻译腔。"
)


def create_project(data: Dict[str, Any]) -> Dict[str, Any]:
    now = time.time()
    pid = f"proj_{uuid.uuid4().hex[:10]}"
    desc_val = (data.get("description") or "").strip() or DEFAULT_PROJECT_DESCRIPTION
    mem_val = (data.get("domain_memory") or "").strip() or DEFAULT_PROJECT_DOMAIN_MEMORY
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO projects (id, name, description, era, source_lang, target_lang, domain_memory, glossary_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                pid,
                data.get("name", "未命名研究项目").strip() or "未命名研究项目",
                desc_val,
                data.get("era", ""),
                data.get("source_lang", "自动识别"),
                data.get("target_lang", "简体中文"),
                mem_val,
                json.dumps(data.get("glossary", []), ensure_ascii=False),
                now,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return get_project(pid)


def update_project(project_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    existing = get_project(project_id)
    if not existing:
        return None
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE projects SET name=?, description=?, era=?, source_lang=?, target_lang=?, domain_memory=?, glossary_json=?, updated_at=? WHERE id=?",
            (
                data.get("name", existing["name"]),
                data.get("description", existing["description"]),
                data.get("era", existing["era"]),
                data.get("source_lang", existing["source_lang"]),
                data.get("target_lang", existing["target_lang"]),
                data.get("domain_memory", existing["domain_memory"]),
                json.dumps(data.get("glossary", existing["glossary"]), ensure_ascii=False),
                time.time(),
                project_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return get_project(project_id)



_FTS5_AVAILABLE: Optional[bool] = None


def _init_fts_schema(conn: sqlite3.Connection) -> bool:
    global _FTS5_AVAILABLE
    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
                doc_id UNINDEXED,
                project_id UNINDEXED,
                title,
                filename,
                body,
                tokenize='unicode61'
            );
            """
        )
        _FTS5_AVAILABLE = True
        return True
    except Exception:
        _FTS5_AVAILABLE = False
        return False


def _build_fts_body_from_row(row: sqlite3.Row) -> str:
    parts = [
        str(row["notes"] or ""),
        str(row["summary"] or ""),
        str(row["source_citation"] or ""),
    ]
    try:
        segs = json.loads(row["segments_json"] or "[]")
        if isinstance(segs, list):
            for seg in segs:
                if isinstance(seg, dict):
                    for k in ("original", "translation", "note", "user_note"):
                        v = seg.get(k)
                        if v:
                            parts.append(str(v))
    except Exception:
        pass
    return "\n".join(p for p in parts if p)


def _sync_document_fts(conn: sqlite3.Connection, doc_id: str) -> None:
    if _FTS5_AVAILABLE is False:
        return
    try:
        conn.execute("DELETE FROM documents_fts WHERE doc_id = ?", (doc_id,))
        r = conn.execute(
            "SELECT id, project_id, title, filename, notes, summary, source_citation, segments_json FROM documents WHERE id = ?",
            (doc_id,),
        ).fetchone()
        if r:
            conn.execute(
                "INSERT INTO documents_fts (doc_id, project_id, title, filename, body) VALUES (?, ?, ?, ?, ?)",
                (r["id"], r["project_id"], r["title"] or "", r["filename"] or "", _build_fts_body_from_row(r)),
            )
    except Exception:
        pass


def _delete_document_fts(conn: sqlite3.Connection, doc_id: str) -> None:
    if _FTS5_AVAILABLE is False:
        return
    try:
        conn.execute("DELETE FROM documents_fts WHERE doc_id = ?", (doc_id,))
    except Exception:
        pass


def _delete_project_fts(conn: sqlite3.Connection, project_id: str) -> None:
    if _FTS5_AVAILABLE is False:
        return
    try:
        conn.execute("DELETE FROM documents_fts WHERE project_id = ?", (project_id,))
    except Exception:
        pass


def _ensure_fts_populated(conn: sqlite3.Connection) -> None:
    if not _FTS5_AVAILABLE:
        return
    try:
        doc_cnt = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        fts_cnt = conn.execute("SELECT COUNT(*) FROM documents_fts").fetchone()[0]
        if doc_cnt == fts_cnt:
            return
        conn.execute("DELETE FROM documents_fts")
        rows = conn.execute(
            "SELECT id, project_id, title, filename, notes, summary, source_citation, segments_json FROM documents"
        ).fetchall()
        for r in rows:
            conn.execute(
                "INSERT INTO documents_fts (doc_id, project_id, title, filename, body) VALUES (?, ?, ?, ?, ?)",
                (r["id"], r["project_id"], r["title"] or "", r["filename"] or "", _build_fts_body_from_row(r)),
            )
    except Exception:
        pass


def delete_project(project_id: str) -> bool:
    conn = get_conn()
    try:
        try:
            conn.execute("UPDATE manuscripts SET project_id = '' WHERE project_id = ?", (project_id,))
        except Exception:
            pass
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        _delete_project_fts(conn, project_id)
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def _clean_folder_name(name: str) -> str:
    s = str(name or "").replace("\\", "/").strip().strip("/")
    while "//" in s:
        s = s.replace("//", "/")
    if s == "__ROOT__":
        return ""
    return s


def _derive_filename_folder(filename: str) -> str:
    raw = str(filename or "").replace("\\", "/").strip()
    if not raw or "/" not in raw:
        return ""
    parts = [p for p in raw.split("/") if p]
    return "/".join(parts[:-1]) if len(parts) >= 2 else ""


def create_project_folder(project_id: str, name: str) -> Optional[Dict[str, Any]]:
    proj = get_project(project_id)
    if not proj:
        return None
    clean = _clean_folder_name(name)
    if not clean:
        raise ValueError("分类名称不能为空")
    folders = list(proj.get("custom_folders") or [])
    if clean not in folders:
        folders.append(clean)
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE projects SET custom_folders_json=?, updated_at=? WHERE id=?",
            (json.dumps(folders, ensure_ascii=False), time.time(), project_id),
        )
        conn.commit()
    finally:
        conn.close()
    return get_project(project_id)


def rename_project_folder(project_id: str, old_name: str, new_name: str) -> Optional[Dict[str, Any]]:
    proj = get_project(project_id)
    if not proj:
        return None
    old_clean = _clean_folder_name(old_name)
    new_clean = _clean_folder_name(new_name)
    if not old_clean or not new_clean:
        raise ValueError("分类名称不能为空")
    folders = list(proj.get("custom_folders") or [])
    new_folders = []
    replaced = False
    for f in folders:
        if f == old_clean:
            if new_clean not in new_folders:
                new_folders.append(new_clean)
            replaced = True
        else:
            if f not in new_folders:
                new_folders.append(f)
    if not replaced and new_clean not in new_folders:
        new_folders.append(new_clean)

    now = time.time()
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT id, filename, custom_folder FROM documents WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        for r in rows:
            cf = str(r["custom_folder"] or "").strip()
            fn_folder = _derive_filename_folder(r["filename"])
            eff = "" if cf == "__ROOT__" else (cf or fn_folder)
            if eff == old_clean:
                conn.execute(
                    "UPDATE documents SET custom_folder=?, updated_at=? WHERE id=?",
                    (new_clean, now, r["id"]),
                )
        conn.execute(
            "UPDATE projects SET custom_folders_json=?, updated_at=? WHERE id=?",
            (json.dumps(new_folders, ensure_ascii=False), now, project_id),
        )
        conn.commit()
    finally:
        conn.close()
    return get_project(project_id)


def dissolve_project_folder(project_id: str, folder_name: str) -> Optional[Dict[str, Any]]:
    proj = get_project(project_id)
    if not proj:
        return None
    target = _clean_folder_name(folder_name)
    if not target:
        raise ValueError("分类名称不能为空")
    folders = [f for f in (proj.get("custom_folders") or []) if f != target]
    now = time.time()
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT id, filename, custom_folder FROM documents WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        for r in rows:
            cf = str(r["custom_folder"] or "").strip()
            fn_folder = _derive_filename_folder(r["filename"])
            eff = "" if cf == "__ROOT__" else (cf or fn_folder)
            if eff == target:
                # If the document originally came from an imported folder with this name,
                # mark __ROOT__ so it moves back to standalone without altering filename/file_relpath.
                new_cf = "__ROOT__" if fn_folder else ""
                conn.execute(
                    "UPDATE documents SET custom_folder=?, updated_at=? WHERE id=?",
                    (new_cf, now, r["id"]),
                )
        conn.execute(
            "UPDATE projects SET custom_folders_json=?, updated_at=? WHERE id=?",
            (json.dumps(folders, ensure_ascii=False), now, project_id),
        )
        conn.commit()
    finally:
        conn.close()
    return get_project(project_id)


# ---------------- Documents ----------------

def _row_to_doc(r: sqlite3.Row) -> Dict[str, Any]:
    item = dict(r)
    item["segments"] = json.loads(item.pop("segments_json") or "[]")
    item["entities"] = json.loads(item.pop("entities_json") or "{}")
    item["chat_history"] = json.loads(item.pop("chat_history_json") or "[]")
    try:
        bib_raw = json.loads(item.pop("bib_json", "{}") or "{}")
        item["bib"] = bib_raw if isinstance(bib_raw, dict) else {}
    except Exception:
        item["bib"] = {}
    resolved = resolve_upload_path(item.get("file_relpath", ""))
    item["file_path"] = str(resolved) if resolved else ""
    item["has_file"] = bool(resolved)
    item["last_synced_at"] = item.get("last_synced_at") or 0
    item["source_prompt"] = item.get("source_prompt") or ""
    item["custom_folder"] = item.get("custom_folder") or ""
    return item


def _row_to_annotation(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    d["is_bold"] = bool(d.get("is_bold"))
    d["start_offset"] = int(d.get("start_offset") or 0)
    d["end_offset"] = int(d.get("end_offset") or 0)
    d["highlight_color"] = str(d.get("highlight_color") or "")
    d["text_color"] = str(d.get("text_color") or "")
    d["comment"] = str(d.get("comment") or "")
    d["anchor_text"] = str(d.get("anchor_text") or "")
    d["prefix_context"] = str(d.get("prefix_context") or "")
    d["suffix_context"] = str(d.get("suffix_context") or "")
    return d


def _load_annotations_map(conn: sqlite3.Connection, doc_ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    if not doc_ids:
        return {}
    placeholders = ",".join("?" for _ in doc_ids)
    rows = conn.execute(
        f"SELECT * FROM text_annotations WHERE document_id IN ({placeholders}) ORDER BY start_offset ASC, created_at ASC",
        tuple(doc_ids),
    ).fetchall()
    out: Dict[str, List[Dict[str, Any]]] = {did: [] for did in doc_ids}
    for r in rows:
        item = _row_to_annotation(r)
        out.setdefault(item["document_id"], []).append(item)
    return out


def list_document_annotations(doc_id: str) -> List[Dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM text_annotations WHERE document_id = ? ORDER BY start_offset ASC, created_at ASC",
            (doc_id,),
        ).fetchall()
        return [_row_to_annotation(r) for r in rows]
    finally:
        conn.close()


def upsert_text_annotation(doc_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Create or merge a text annotation on the independent annotation layer without mutating raw text."""
    field = str(data.get("field") or "original").strip()
    if field not in ("original", "translation"):
        field = "original"
    seg_id = str(data.get("segment_id") or "page_1").strip() or "page_1"
    start_off = max(0, int(data.get("start_offset") or 0))
    end_off = max(start_off, int(data.get("end_offset") or start_off))
    if end_off <= start_off:
        return None
    anchor_text = str(data.get("anchor_text") or "")
    prefix_ctx = str(data.get("prefix_context") or "")[:32]
    suffix_ctx = str(data.get("suffix_context") or "")[:32]

    now = time.time()
    conn = get_conn()
    try:
        existing_row = None
        ann_id = str(data.get("id") or "").strip()
        if ann_id:
            existing_row = conn.execute(
                "SELECT * FROM text_annotations WHERE id = ? AND document_id = ?",
                (ann_id, doc_id),
            ).fetchone()
        if existing_row is None:
            existing_row = conn.execute(
                """
                SELECT * FROM text_annotations
                WHERE document_id = ? AND segment_id = ? AND field = ?
                  AND start_offset = ? AND end_offset = ?
                LIMIT 1
                """,
                (doc_id, seg_id, field, start_off, end_off),
            ).fetchone()

        if existing_row is not None:
            cur = _row_to_annotation(existing_row)
            is_bold = bool(data["is_bold"]) if "is_bold" in data else cur["is_bold"]
            hl_color = str(data["highlight_color"]).strip() if "highlight_color" in data else cur["highlight_color"]
            txt_color = str(data["text_color"]).strip() if "text_color" in data else cur["text_color"]
            comment = str(data["comment"]).strip() if "comment" in data else cur["comment"]
            if not is_bold and not hl_color and not txt_color and not comment:
                conn.execute("DELETE FROM text_annotations WHERE id = ?", (cur["id"],))
                conn.commit()
                return None
            conn.execute(
                """
                UPDATE text_annotations
                SET start_offset=?, end_offset=?, anchor_text=?, prefix_context=?, suffix_context=?,
                    is_bold=?, highlight_color=?, text_color=?, comment=?, updated_at=?
                WHERE id=?
                """,
                (
                    start_off,
                    end_off,
                    anchor_text or cur["anchor_text"],
                    prefix_ctx or cur["prefix_context"],
                    suffix_ctx or cur["suffix_context"],
                    1 if is_bold else 0,
                    hl_color,
                    txt_color,
                    comment,
                    now,
                    cur["id"],
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM text_annotations WHERE id = ?", (cur["id"],)).fetchone()
            return _row_to_annotation(row) if row else None

        is_bold = bool(data.get("is_bold", False))
        hl_color = str(data.get("highlight_color") or "").strip()
        txt_color = str(data.get("text_color") or "").strip()
        comment = str(data.get("comment") or "").strip()
        if not is_bold and not hl_color and not txt_color and not comment:
            return None

        new_id = f"ann_{uuid.uuid4().hex[:12]}"
        conn.execute(
            """
            INSERT INTO text_annotations (
                id, document_id, segment_id, field, start_offset, end_offset,
                anchor_text, prefix_context, suffix_context,
                is_bold, highlight_color, text_color, comment, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id, doc_id, seg_id, field, start_off, end_off,
                anchor_text, prefix_ctx, suffix_ctx,
                1 if is_bold else 0, hl_color, txt_color, comment, now, now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM text_annotations WHERE id = ?", (new_id,)).fetchone()
        return _row_to_annotation(row) if row else None
    finally:
        conn.close()


def update_text_annotation(ann_id: str, data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Update an existing annotation by id. Returns (updated_annotation_or_None, document_id_or_None)."""
    conn = get_conn()
    try:
        r = conn.execute("SELECT * FROM text_annotations WHERE id = ?", (ann_id,)).fetchone()
        if not r:
            return None, None
        cur = _row_to_annotation(r)
        doc_id = cur["document_id"]
        is_bold = bool(data["is_bold"]) if "is_bold" in data else cur["is_bold"]
        hl_color = str(data["highlight_color"]).strip() if "highlight_color" in data else cur["highlight_color"]
        txt_color = str(data["text_color"]).strip() if "text_color" in data else cur["text_color"]
        comment = str(data["comment"]).strip() if "comment" in data else cur["comment"]
        start_off = int(data["start_offset"]) if "start_offset" in data else cur["start_offset"]
        end_off = int(data["end_offset"]) if "end_offset" in data else cur["end_offset"]
        if not is_bold and not hl_color and not txt_color and not comment:
            conn.execute("DELETE FROM text_annotations WHERE id = ?", (ann_id,))
            conn.commit()
            return None, doc_id
        conn.execute(
            """
            UPDATE text_annotations
            SET start_offset=?, end_offset=?, is_bold=?, highlight_color=?, text_color=?, comment=?, updated_at=?
            WHERE id=?
            """,
            (start_off, end_off, 1 if is_bold else 0, hl_color, txt_color, comment, time.time(), ann_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM text_annotations WHERE id = ?", (ann_id,)).fetchone()
        return (_row_to_annotation(row) if row else None), doc_id
    finally:
        conn.close()


def delete_text_annotation(ann_id: str) -> Tuple[bool, Optional[str]]:
    conn = get_conn()
    try:
        r = conn.execute("SELECT document_id FROM text_annotations WHERE id = ?", (ann_id,)).fetchone()
        if not r:
            return False, None
        doc_id = r["document_id"]
        cur = conn.execute("DELETE FROM text_annotations WHERE id = ?", (ann_id,))
        conn.commit()
        return cur.rowcount > 0, doc_id
    finally:
        conn.close()


def list_documents(project_id: Optional[str] = None) -> List[Dict[str, Any]]:
    conn = get_conn()
    try:
        if project_id:
            rows = conn.execute("SELECT * FROM documents WHERE project_id = ? ORDER BY created_at ASC, id ASC", (project_id,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM documents ORDER BY created_at ASC, id ASC").fetchall()
        docs = [_row_to_doc(r) for r in rows]
        ann_map = _load_annotations_map(conn, [d["id"] for d in docs])
        for d in docs:
            d["annotations"] = ann_map.get(d["id"], [])
        return docs
    finally:
        conn.close()


def list_documents_summary(project_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Lightweight document metadata listing without deserializing full segments/chat/annotations."""
    conn = get_conn()
    try:
        cols = (
            "id, project_id, title, filename, file_relpath, mime_type, doc_type, "
            "source_lang, target_lang, era, source_citation, bib_json, custom_folder, "
            "last_synced_at, created_at, updated_at, "
            "CASE WHEN segments_json IS NOT NULL AND segments_json != '[]' AND segments_json != '' "
            "THEN segments_json ELSE '' END AS _segs_probe"
        )
        if project_id:
            rows = conn.execute(
                f"SELECT {cols} FROM documents WHERE project_id = ? ORDER BY created_at ASC, id ASC",
                (project_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT {cols} FROM documents ORDER BY created_at ASC, id ASC"
            ).fetchall()
        res: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            probe = item.pop("_segs_probe", "") or ""
            seg_cnt = 0
            noted_cnt = 0
            if probe:
                try:
                    segs = json.loads(probe)
                    if isinstance(segs, list):
                        seg_cnt = len(segs)
                        noted_cnt = sum(1 for s in segs if isinstance(s, dict) and str(s.get("user_note") or "").strip())
                except Exception:
                    seg_cnt = 0
                    noted_cnt = 0
            try:
                bib_raw = json.loads(item.pop("bib_json", "{}") or "{}")
                item["bib"] = bib_raw if isinstance(bib_raw, dict) else {}
            except Exception:
                item["bib"] = {}
            resolved = resolve_upload_path(item.get("file_relpath", ""))
            item["file_path"] = str(resolved) if resolved else ""
            item["has_file"] = bool(resolved)
            item["last_synced_at"] = item.get("last_synced_at") or 0
            item["custom_folder"] = item.get("custom_folder") or ""
            item["segment_count"] = seg_cnt
            item["noted_count"] = noted_cnt
            item["is_processed"] = seg_cnt > 0
            res.append(item)
        return res
    finally:
        conn.close()


def get_document(doc_id: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    try:
        r = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if not r:
            return None
        doc = _row_to_doc(r)
        doc["annotations"] = _load_annotations_map(conn, [doc_id]).get(doc_id, [])
        return doc
    finally:
        conn.close()


def create_document(data: Dict[str, Any]) -> Dict[str, Any]:
    now = time.time()
    doc_id = f"doc_{uuid.uuid4().hex[:10]}"
    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO documents (
                id, project_id, title, filename, file_relpath, mime_type, doc_type,
                source_lang, target_lang, era, source_citation, segments_json,
                entities_json, summary, notes, chat_history_json, bib_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id,
                data["project_id"],
                data.get("title", "未命名文献").strip() or "未命名文献",
                data.get("filename", ""),
                data.get("file_relpath", ""),
                data.get("mime_type", ""),
                data.get("doc_type", "handwritten"),
                data.get("source_lang", "自动识别"),
                data.get("target_lang", "简体中文"),
                data.get("era", ""),
                data.get("source_citation", ""),
                json.dumps(data.get("segments", []), ensure_ascii=False),
                json.dumps(data.get("entities", {}), ensure_ascii=False),
                data.get("summary", ""),
                data.get("notes", ""),
                json.dumps(data.get("chat_history", []), ensure_ascii=False),
                json.dumps(data.get("bib", {}), ensure_ascii=False),
                now,
                now,
            ),
        )
        _sync_document_fts(conn, doc_id)
        conn.commit()
    finally:
        conn.close()
    return get_document(doc_id)


def _safe_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    if isinstance(val, str):
        return val
    if isinstance(val, dict):
        parts = [_safe_str(v).strip() for v in val.values() if _safe_str(v).strip()]
        return " / ".join(parts) if parts else default
    if isinstance(val, list):
        parts = [_safe_str(x).strip() for x in val if _safe_str(x).strip()]
        return "；".join(parts) if parts else default
    return str(val)


def update_document(doc_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    existing = get_document(doc_id)
    if not existing:
        return None
    new_pid = existing["project_id"]
    if "project_id" in data and data["project_id"]:
        target_proj = get_project(str(data["project_id"]))
        if target_proj:
            new_pid = target_proj["id"]
    conn = get_conn()
    try:
        conn.execute(
            """
            UPDATE documents
            SET project_id=?, title=?, doc_type=?, source_lang=?, target_lang=?, era=?, source_citation=?,
                segments_json=?, entities_json=?, summary=?, notes=?, chat_history_json=?, bib_json=?, source_prompt=?, custom_folder=?, updated_at=?
            WHERE id=?
            """,
            (
                new_pid,
                _safe_str(data.get("title", existing["title"]), existing["title"]),
                _safe_str(data.get("doc_type", existing["doc_type"]), existing["doc_type"]),
                _safe_str(data.get("source_lang", existing["source_lang"]), existing["source_lang"]),
                _safe_str(data.get("target_lang", existing["target_lang"]), existing["target_lang"]),
                _safe_str(data.get("era", existing["era"]), ""),
                _safe_str(data.get("source_citation", existing["source_citation"]), ""),
                json.dumps(data.get("segments", existing["segments"]), ensure_ascii=False),
                json.dumps(data.get("entities", existing["entities"]), ensure_ascii=False),
                _safe_str(data.get("summary", existing["summary"]), ""),
                _safe_str(data.get("notes", existing["notes"]), ""),
                json.dumps(data.get("chat_history", existing["chat_history"]), ensure_ascii=False),
                json.dumps(data.get("bib", existing.get("bib", {})), ensure_ascii=False),
                _safe_str(data.get("source_prompt", existing.get("source_prompt", "")), ""),
                _safe_str(data.get("custom_folder", existing.get("custom_folder", "")), ""),
                time.time(),
                doc_id,
            ),
        )
        _sync_document_fts(conn, doc_id)
        conn.commit()
    finally:
        conn.close()
    return get_document(doc_id)


def delete_document(doc_id: str, keep_notes: bool = False) -> bool:
    doc = get_document(doc_id)
    if not doc:
        return False
    conn = get_conn()
    try:
        if keep_notes:
            cur = conn.execute(
                "UPDATE documents SET file_relpath='', mime_type='', updated_at=? WHERE id=?",
                (time.time(), doc_id),
            )
        else:
            cur = conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            _delete_document_fts(conn, doc_id)
        conn.commit()
        if cur.rowcount > 0 and doc.get("file_path") and os.path.exists(doc["file_path"]):
            try:
                os.remove(doc["file_path"])
            except OSError:
                pass
        return cur.rowcount > 0
    finally:
        conn.close()


# ---------------- Processed Archive List, Bulk Page Import & Local Search ----------------

def _extract_pdf_page_num(seg: Dict[str, Any]) -> Optional[int]:
    if seg.get("pdf_page") is not None:
        try:
            return int(seg["pdf_page"])
        except Exception:
            pass
    ref = str(seg.get("source_ref") or "")
    import re
    m = re.search(r"第\s*(\d+)\s*(?:/\d+)?\s*页", ref)
    return int(m.group(1)) if m else None


def list_project_processed_documents(project_id: str) -> List[Dict[str, Any]]:
    """Return all processed documents (with >=1 segment) in a project for the archive panel."""
    docs = list_documents(project_id)
    out: List[Dict[str, Any]] = []
    for d in docs:
        segs = d.get("segments") or []
        if not segs:
            continue
        has_user_notes = bool((d.get("notes") or "").strip()) or any(
            bool((s.get("user_note") or "").strip()) for s in segs if isinstance(s, dict)
        )
        translated_count = sum(1 for s in segs if isinstance(s, dict) and (s.get("translation") or "").strip())
        mime = (d.get("mime_type") or "").lower()
        fname = (d.get("filename") or "").lower()
        is_pdf = ("pdf" in mime) or fname.endswith(".pdf")
        out.append({
            "id": d["id"],
            "project_id": d["project_id"],
            "title": d["title"],
            "filename": d.get("filename", ""),
            "mime_type": d.get("mime_type", ""),
            "doc_type": d.get("doc_type", "handwritten"),
            "source_citation": d.get("source_citation", ""),
            "bib": d.get("bib", {}),
            "is_pdf": is_pdf,
            "has_file": bool(d.get("has_file")),
            "segment_count": len(segs),
            "translated_count": translated_count,
            "has_notes": has_user_notes,
            "summary": (d.get("summary") or "")[:120],
            "created_at": d.get("created_at", 0),
            "updated_at": d.get("updated_at", 0),
        })
    return out


def _make_snippet(text: str, kw_lower: str, radius: int = 52) -> str:
    clean = " ".join((text or "").split())
    if not clean:
        return ""
    pos = clean.lower().find(kw_lower)
    if pos == -1:
        return clean[: radius * 2] + ("…" if len(clean) > radius * 2 else "")
    start = max(0, pos - radius)
    end = min(len(clean), pos + len(kw_lower) + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    return prefix + clean[start:end] + suffix


def search_local_knowledge(query: str, project_id: Optional[str] = None, limit: int = 80) -> List[Dict[str, Any]]:
    """Fast local SQLite keyword search across filenames, originals, translations, notes & personal research notes."""
    kw = (query or "").strip()
    if not kw:
        return []
    kw_low = kw.lower()
    proj_map = {p["id"]: p["name"] for p in list_projects()}
    pid_filter = project_id if (project_id and project_id != "all") else None
    conn = get_conn()
    try:
        cand_ids: List[str] = []
        use_fts_match = bool(_FTS5_AVAILABLE) and bool(re.fullmatch(r"[A-Za-z0-9_\s\-]+", kw)) and len(kw) >= 2
        if use_fts_match:
            try:
                fts_q = " ".join(f'"{tok}"*' for tok in re.findall(r"[A-Za-z0-9_]+", kw) if tok)
                if fts_q:
                    if pid_filter:
                        rows = conn.execute(
                            "SELECT doc_id FROM documents_fts WHERE project_id = ? AND documents_fts MATCH ? LIMIT ?",
                            (pid_filter, fts_q, max(limit * 2, 120)),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            "SELECT doc_id FROM documents_fts WHERE documents_fts MATCH ? LIMIT ?",
                            (fts_q, max(limit * 2, 120)),
                        ).fetchall()
                    cand_ids = [r["doc_id"] for r in rows]
            except Exception:
                cand_ids = []
        if not cand_ids:
            like_pat = f"%{kw_low}%"
            sql_where = (
                "(LOWER(title) LIKE ? OR LOWER(filename) LIKE ? OR LOWER(notes) LIKE ? "
                "OR LOWER(summary) LIKE ? OR LOWER(source_citation) LIKE ? OR LOWER(segments_json) LIKE ?)"
            )
            params = [like_pat] * 6
            if pid_filter:
                rows = conn.execute(
                    f"SELECT id FROM documents WHERE project_id = ? AND {sql_where} ORDER BY updated_at DESC LIMIT ?",
                    [pid_filter] + params + [max(limit * 2, 120)],
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT id FROM documents WHERE {sql_where} ORDER BY updated_at DESC LIMIT ?",
                    params + [max(limit * 2, 120)],
                ).fetchall()
            cand_ids = [r["id"] for r in rows]
        docs = []
        if cand_ids:
            ph = ",".join("?" for _ in cand_ids)
            drows = conn.execute(f"SELECT * FROM documents WHERE id IN ({ph})", cand_ids).fetchall()
            by_id = {r["id"]: _row_to_doc(r) for r in drows}
            docs = [by_id[i] for i in cand_ids if i in by_id]
    finally:
        conn.close()

    results: List[Dict[str, Any]] = []
    for d in docs:
        pid = d["project_id"]
        pname = proj_map.get(pid, "未分类项目")
        segs = d.get("segments") or []
        doc_matched = False

        for idx, seg in enumerate(segs):
            if not isinstance(seg, dict):
                continue
            fields = [
                ("个人笔记", seg.get("user_note") or ""),
                ("译文", seg.get("translation") or ""),
                ("原文", seg.get("original") or ""),
                ("校注提示", seg.get("note") or ""),
            ]
            for label, val in fields:
                if val and kw_low in val.lower():
                    pdf_page = _extract_pdf_page_num(seg)
                    page_label = f"PDF 第 {pdf_page} 页" if pdf_page else f"第 {idx + 1} 页"
                    results.append({
                        "doc_id": d["id"],
                        "project_id": pid,
                        "project_name": pname,
                        "doc_title": d["title"],
                        "filename": d.get("filename", ""),
                        "segment_idx": idx,
                        "pdf_page": pdf_page,
                        "page_label": page_label,
                        "match_field": label,
                        "snippet": _make_snippet(val, kw_low),
                        "updated_at": d.get("updated_at", 0),
                    })
                    doc_matched = True
                    break
            if len(results) >= limit:
                return results

        if not doc_matched:
            doc_fields = [
                ("文献标题", d.get("title") or ""),
                ("文件名", d.get("filename") or ""),
                ("提要", d.get("summary") or ""),
                ("个人笔记", d.get("notes") or ""),
            ]
            for label, val in doc_fields:
                if val and kw_low in val.lower():
                    results.append({
                        "doc_id": d["id"],
                        "project_id": pid,
                        "project_name": pname,
                        "doc_title": d["title"],
                        "filename": d.get("filename", ""),
                        "segment_idx": 0,
                        "pdf_page": 1 if ("pdf" in (d.get("mime_type") or "").lower()) else None,
                        "page_label": "第 1 页",
                        "match_field": label,
                        "snippet": _make_snippet(val, kw_low),
                        "updated_at": d.get("updated_at", 0),
                    })
                    break
            if len(results) >= limit:
                return results
    return results


def import_document_pages(doc_id: str, pages: List[Dict[str, Any]], overwrite: bool = False) -> Optional[Dict[str, Any]]:
    """Bulk-import per-page extracted text (from native PDF text layer, MinerU, or PaddleOCR-VL) while preserving user notes."""
    doc = get_document(doc_id)
    if not doc:
        return None
    existing_segs = list(doc.get("segments") or [])
    by_page: Dict[int, Dict[str, Any]] = {}
    for s in existing_segs:
        if isinstance(s, dict):
            pn = _extract_pdf_page_num(s)
            if pn is not None:
                by_page[pn] = s

    fname = doc.get("filename") or doc.get("title") or "PDF"
    total_pages = max([int(p.get("pdf_page") or (i + 1)) for i, p in enumerate(pages)] or [len(pages)])

    merged_map: Dict[int, Dict[str, Any]] = {} if overwrite else dict(by_page)

    for i, p in enumerate(pages):
        pn = int(p.get("pdf_page") or (i + 1))
        orig = _safe_str(p.get("original"), "").strip()
        if not orig:
            continue
        prev = by_page.get(pn, {})
        prev_orig = _safe_str(prev.get("original"), "").strip()
        alt_txt = prev.get("alt_ocr_text", "")
        alt_eng = prev.get("alt_ocr_engine", "")
        if prev_orig and prev_orig != orig:
            alt_txt = prev_orig
            alt_eng = _safe_str(prev.get("ocr_engine"), "") or "上一版识别"
        new_blocks = p.get("ocr_blocks") if isinstance(p.get("ocr_blocks"), list) and p.get("ocr_blocks") else prev.get("ocr_blocks", [])
        new_eng = _safe_str(p.get("ocr_engine"), "") or prev.get("ocr_engine", "")
        merged_map[pn] = {
            "id": f"page_{pn}",
            "original": orig,
            "translation": prev.get("translation", "") if not overwrite else _safe_str(p.get("translation"), ""),
            "note": _safe_str(p.get("note"), prev.get("note", "")),
            "user_note": prev.get("user_note", ""),
            "confidence": p.get("confidence", "high"),
            "pdf_page": pn,
            "source_ref": p.get("source_ref") or f"{fname} · 第 {pn}/{total_pages} 页",
            "ocr_blocks": new_blocks,
            "ocr_engine": new_eng,
            "alt_ocr_text": alt_txt,
            "alt_ocr_engine": alt_eng,
        }

    ordered = [merged_map[k] for k in sorted(merged_map.keys())]
    for idx, seg in enumerate(ordered):
        seg["id"] = f"page_{idx + 1}"

    return update_document(doc_id, {"segments": ordered})


def _calibrated_page_label(doc: Dict[str, Any], seg: Dict[str, Any], seg_idx: int) -> str:
    pdf_page = _extract_pdf_page_num(seg)
    bib = doc.get("bib") or {}
    try:
        offset = int(bib.get("page_offset") or 0)
    except Exception:
        offset = 0
    if pdf_page is not None:
        if offset != 0 and (pdf_page + offset) > 0:
            return f"第 {pdf_page + offset} 页（PDF P.{pdf_page}）"
        return f"PDF 第 {pdf_page} 页"
    return f"第 {seg_idx + 1} 页"


def get_project_entities(project_id: str) -> Dict[str, Any]:
    """Aggregate people/places/dates/organizations/terms across all documents in a project."""
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT id, title, entities_json, segments_json
            FROM documents
            WHERE project_id = ? AND entities_json IS NOT NULL AND entities_json != '{}' AND entities_json != ''
            ORDER BY created_at ASC, id ASC
            """,
            (project_id,),
        ).fetchall()
        docs = []
        for r in rows:
            try:
                ents = json.loads(r["entities_json"] or "{}")
            except Exception:
                ents = {}
            if not isinstance(ents, dict) or not any(ents.values()):
                continue
            try:
                segs = json.loads(r["segments_json"] or "[]")
            except Exception:
                segs = []
            docs.append({"id": r["id"], "title": r["title"], "entities": ents, "segments": segs})
    finally:
        conn.close()
    categories = ("people", "places", "dates", "organizations", "terms")
    # key: (category, normalized_name) -> {name, category, raw_variants, docs: {doc_id: ...}, occurrences: [...]}
    agg: Dict[str, Dict[str, Any]] = {}
    for d in docs:
        ents = d.get("entities") or {}
        if not isinstance(ents, dict):
            continue
        segs = d.get("segments") or []
        doc_id = d["id"]
        doc_title = d.get("title") or "未命名文献"
        for cat in categories:
            items = ents.get(cat) or []
            if not isinstance(items, list):
                continue
            for raw in items:
                raw_s = str(raw or "").strip()
                if not raw_s:
                    continue
                base_name = raw_s.split("(")[0].split("（")[0].strip() or raw_s
                norm_key = f"{cat}::{base_name.lower()}"
                entry = agg.get(norm_key)
                if not entry:
                    entry = {
                        "category": cat,
                        "name": base_name,
                        "display": raw_s,
                        "doc_ids": set(),
                        "occurrences": [],
                    }
                    agg[norm_key] = entry
                elif len(raw_s) > len(entry["display"]):
                    entry["display"] = raw_s
                entry["doc_ids"].add(doc_id)

                # Find matching segments inside this doc
                search_terms = [t for t in {base_name.lower(), raw_s.lower()} if len(t) >= 2]
                matched_in_doc = 0
                for s_idx, seg in enumerate(segs):
                    if not isinstance(seg, dict):
                        continue
                    haystack = "\n".join([
                        str(seg.get("original") or ""),
                        str(seg.get("translation") or ""),
                        str(seg.get("note") or ""),
                        str(seg.get("user_note") or ""),
                    ])
                    hay_low = haystack.lower()
                    hit_kw = next((t for t in search_terms if t in hay_low), None)
                    if hit_kw:
                        pdf_page = _extract_pdf_page_num(seg) or (s_idx + 1)
                        entry["occurrences"].append({
                            "doc_id": doc_id,
                            "doc_title": doc_title,
                            "seg_idx": s_idx,
                            "pdf_page": pdf_page,
                            "page_label": _calibrated_page_label(d, seg, s_idx),
                            "snippet": _make_snippet(haystack.replace("\n", " "), hit_kw, radius=38),
                        })
                        matched_in_doc += 1
                        if matched_in_doc >= 8:
                            break
                if matched_in_doc == 0:
                    first_page = _extract_pdf_page_num(segs[0]) if segs else 1
                    entry["occurrences"].append({
                        "doc_id": doc_id,
                        "doc_title": doc_title,
                        "seg_idx": 0,
                        "pdf_page": first_page or 1,
                        "page_label": _calibrated_page_label(d, segs[0], 0) if segs else "文献首页",
                        "snippet": (d.get("summary") or "")[:90],
                    })

    result_list: List[Dict[str, Any]] = []
    counts = {c: 0 for c in categories}
    for entry in agg.values():
        counts[entry["category"]] += 1
        result_list.append({
            "category": entry["category"],
            "name": entry["name"],
            "display": entry["display"],
            "doc_count": len(entry["doc_ids"]),
            "mention_count": len(entry["occurrences"]),
            "occurrences": entry["occurrences"][:30],
        })
    result_list.sort(key=lambda x: (-x["doc_count"], -x["mention_count"], x["name"]))
    return {
        "total": len(result_list),
        "counts": counts,
        "entities": result_list,
    }


def get_project_notes(project_id: str) -> Dict[str, Any]:
    """Aggregate all personal research notes (`user_note` + legacy doc `notes`) across a project."""
    docs = list_documents(project_id)
    groups: List[Dict[str, Any]] = []
    total_notes = 0
    for d in docs:
        segs = d.get("segments") or []
        items: List[Dict[str, Any]] = []
        for s_idx, seg in enumerate(segs):
            if not isinstance(seg, dict):
                continue
            unote = (seg.get("user_note") or "").strip()
            if not unote:
                continue
            pdf_page = _extract_pdf_page_num(seg) or (s_idx + 1)
            orig_excerpt = (seg.get("original") or "").strip().replace("\n", " ")[:90]
            trans_excerpt = (seg.get("translation") or "").strip().replace("\n", " ")[:90]
            items.append({
                "seg_idx": s_idx,
                "pdf_page": pdf_page,
                "page_label": _calibrated_page_label(d, seg, s_idx),
                "user_note": unote,
                "excerpt": trans_excerpt or orig_excerpt,
            })
        doc_note = (d.get("notes") or "").strip()
        if doc_note and not items:
            items.append({
                "seg_idx": 0,
                "pdf_page": 1,
                "page_label": "文献总注",
                "user_note": doc_note,
                "excerpt": (d.get("summary") or "")[:90],
            })
        if items:
            total_notes += len(items)
            groups.append({
                "doc_id": d["id"],
                "doc_title": d.get("title") or "未命名文献",
                "source_citation": d.get("source_citation") or "",
                "note_count": len(items),
                "notes": items,
            })
    return {
        "total_notes": total_notes,
        "doc_count": len(groups),
        "groups": groups,
    }


def mark_document_synced(doc_id: str) -> None:
    from contextlib import closing
    with closing(get_conn()) as conn, conn:
        conn.execute("UPDATE documents SET last_synced_at = ? WHERE id = ?", (time.time(), doc_id))


def create_backup_zip_bytes(include_uploads: bool = False) -> bytes:
    """Create a crash-safe SQLite backup ZIP in memory using stdlib sqlite3.backup + zipfile."""
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory(prefix="doculab_bak_") as td:
        bak_db = Path(td) / "doculab.db"
        src_conn = get_conn()
        dst_conn = sqlite3.connect(str(bak_db))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(str(bak_db), "data/doculab.db")
            if include_uploads and UPLOADS_DIR.exists():
                for fp in sorted(UPLOADS_DIR.rglob("*")):
                    if fp.is_file():
                        rel = fp.relative_to(DATA_DIR)
                        zf.write(str(fp), f"data/{rel.as_posix()}")
    return buf.getvalue()


def export_project_memory_pack(project_id: str) -> Optional[Dict[str, Any]]:
    """Export only project memory & glossary (zero personal documents or notes) for scholarly sharing."""
    proj = get_project(project_id)
    if not proj:
        return None
    return {
        "format": "doculab-memory-pack",
        "version": 1,
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "project": {
            "name": proj.get("name", ""),
            "era": proj.get("era", ""),
            "source_lang": proj.get("source_lang", "自动识别"),
            "target_lang": proj.get("target_lang", "简体中文"),
            "description": proj.get("description", ""),
            "domain_memory": proj.get("domain_memory", ""),
            "glossary": proj.get("glossary", []),
        },
    }


def import_project_memory_pack(project_id: str, pack: Dict[str, Any], merge_glossary: bool = True) -> Optional[Dict[str, Any]]:
    """Import a shared memory pack into an existing project (merging glossary terms without duplicates)."""
    proj = get_project(project_id)
    if not proj:
        return None
    pdata = pack.get("project") if isinstance(pack.get("project"), dict) else pack
    if not isinstance(pdata, dict):
        raise ValueError("无效的课题记忆包 JSON 格式")
    cur_gloss = list(proj.get("glossary") or [])
    in_gloss = pdata.get("glossary") or []
    if not merge_glossary:
        cur_gloss = []
    seen = {(g.get("source") or "").strip().lower() for g in cur_gloss if isinstance(g, dict)}
    added_count = 0
    for item in in_gloss:
        if not isinstance(item, dict):
            continue
        src = str(item.get("source") or "").strip()
        tgt = str(item.get("target") or "").strip()
        note = str(item.get("note") or "").strip()
        if not src or src.lower() in seen:
            continue
        seen.add(src.lower())
        cur_gloss.append({"source": src, "target": tgt, "note": note})
        added_count += 1
    upd_payload = {
        "era": pdata.get("era") or proj.get("era", ""),
        "source_lang": pdata.get("source_lang") or proj.get("source_lang", "自动识别"),
        "target_lang": pdata.get("target_lang") or proj.get("target_lang", "简体中文"),
        "description": pdata.get("description") or proj.get("description", ""),
        "domain_memory": pdata.get("domain_memory") or proj.get("domain_memory", ""),
        "glossary": cur_gloss,
    }
    updated = update_project(project_id, upd_payload)
    return {"project": updated, "added_glossary": added_count}
