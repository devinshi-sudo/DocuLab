"""
DocuLab v2.7 — Portable SQLite Storage Engine (macOS & Windows).
All data lives inside ./data/ next to DocuLab.py so the entire folder
can be copied across Mac and Windows computers seamlessly.
"""

import json
import os
import sqlite3
import time
import io
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DOCULAB_DATA_DIR") or (BASE_DIR / "data"))
UPLOADS_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "doculab.db"
_LEGACY_DB_NAME = "historia" + "_studio.db"
PRESETS_PATH = Path(__file__).resolve().parent / "presets.json"

_PRESETS = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
DEFAULT_PROVIDERS = _PRESETS["providers"]
DEFAULT_SETTINGS = _PRESETS["settings"]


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
    return conn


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
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );
            """
        )

        # v3.2.0 seamless schema migration: add bib_json if upgrading from <= v3.1.x
        doc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
        if "bib_json" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN bib_json TEXT NOT NULL DEFAULT '{}'")
        if "source_prompt" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN source_prompt TEXT NOT NULL DEFAULT ''")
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
                    "先在左侧「模型服务设置」配置任意 API Key 并测试通过，即可上传自己的手写档案或古籍扫描件。",
                    "[]",
                    now,
                    now,
                ),
            )
        conn.commit()
    finally:
        conn.close()


def resolve_upload_path(file_relpath: str) -> Optional[Path]:
    if not file_relpath:
        return None
    p = UPLOADS_DIR / Path(file_relpath).name
    if p.exists():
        return p
    alt = Path(file_relpath)
    return alt if alt.exists() else None


# ---------------- Providers & Settings ----------------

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
            out.append(item)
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
        return item
    finally:
        conn.close()


def save_provider(data: Dict[str, Any]) -> Dict[str, Any]:
    conn = get_conn()
    try:
        pid = data.get("id") or f"custom_{uuid.uuid4().hex[:8]}"
        existing = conn.execute("SELECT * FROM providers WHERE id = ?", (pid,)).fetchone()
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
                    data.get("api_key", existing["api_key"]).strip(),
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


def update_settings(updates: Dict[str, Any]) -> Dict[str, str]:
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


def delete_project(project_id: str) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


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
    return item


def list_documents(project_id: Optional[str] = None) -> List[Dict[str, Any]]:
    conn = get_conn()
    try:
        if project_id:
            rows = conn.execute("SELECT * FROM documents WHERE project_id = ? ORDER BY created_at ASC, id ASC", (project_id,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM documents ORDER BY created_at ASC, id ASC").fetchall()
        return [_row_to_doc(r) for r in rows]
    finally:
        conn.close()


def get_document(doc_id: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    try:
        r = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        return _row_to_doc(r) if r else None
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
                segments_json=?, entities_json=?, summary=?, notes=?, chat_history_json=?, bib_json=?, source_prompt=?, updated_at=?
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
                time.time(),
                doc_id,
            ),
        )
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
    docs = list_documents(project_id if (project_id and project_id != "all") else None)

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
        merged_map[pn] = {
            "id": f"page_{pn}",
            "original": orig,
            "translation": prev.get("translation", "") if not overwrite else _safe_str(p.get("translation"), ""),
            "note": _safe_str(p.get("note"), prev.get("note", "")),
            "user_note": prev.get("user_note", ""),
            "confidence": p.get("confidence", "high"),
            "pdf_page": pn,
            "source_ref": p.get("source_ref") or f"{fname} · 第 {pn}/{total_pages} 页",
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
    docs = list_documents(project_id)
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
    import time
    with get_conn() as conn:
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
