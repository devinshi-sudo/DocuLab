"""
DocuLab v4.1 — Layer 4: Manuscript Storage, Live Citations (with Ibid./Short Note),
Cross-Manuscript Material Tracking, Local Font Enumeration, Source Trace, and Quote Verification.
Zero third-party dependencies.
"""

import difflib
import json
import os
import platform
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import citation_formatter, storage

_FN_SPAN_RE = re.compile(
    r'<span\b[^>]*\bdata-fn-id=["\']([^"\']+)["\'][^>]*>.*?</span>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
_EN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
_PUNCT_WS_RE = re.compile(r'[\s\u3000，。、；：？！“”‘’（）《》〈〉【】—…\-,.;:?!\'"()\[\]{}]+')

_SYSTEM_FONTS_CACHE: Optional[Dict[str, List[str]]] = None

DEFAULT_TYPOGRAPHY: Dict[str, Any] = {
    "font_cn": "",
    "font_en": "",
    "font_size_pt": 12,
    "line_height": 1.85,
    "auto_ibid": True,
    "first_line_indent": True,
}


def _now() -> float:
    return time.time()


def count_academic_words(html_or_text: str) -> int:
    """Count CJK characters + Latin/numeric words (standard Chinese academic word count)."""
    if not html_or_text:
        return 0
    cleaned = _FN_SPAN_RE.sub("", html_or_text)
    plain = _TAG_STRIP_RE.sub(" ", cleaned)
    cjk = len(_CJK_CHAR_RE.findall(plain))
    en = len(_EN_WORD_RE.findall(plain))
    return cjk + en


def normalize_typography(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    out = dict(DEFAULT_TYPOGRAPHY)
    if not isinstance(raw, dict):
        return out
    if "font_cn" in raw:
        out["font_cn"] = str(raw.get("font_cn") or "").strip()[:80]
    if "font_en" in raw:
        out["font_en"] = str(raw.get("font_en") or "").strip()[:80]
    if "font_size_pt" in raw:
        try:
            pt = float(raw["font_size_pt"])
            out["font_size_pt"] = max(9.0, min(20.0, round(pt * 2) / 2))
        except Exception:
            pass
    if "line_height" in raw:
        try:
            lh = float(raw["line_height"])
            out["line_height"] = max(1.2, min(2.6, round(lh, 2)))
        except Exception:
            pass
    if "auto_ibid" in raw:
        out["auto_ibid"] = bool(raw["auto_ibid"])
    if "first_line_indent" in raw:
        out["first_line_indent"] = bool(raw["first_line_indent"])
    return out


def list_system_fonts() -> Dict[str, List[str]]:
    """Enumerate locally installed system fonts on Windows, macOS, or Linux (stdlib only)."""
    global _SYSTEM_FONTS_CACHE
    if _SYSTEM_FONTS_CACHE is not None:
        return _SYSTEM_FONTS_CACHE

    curated_cjk = [
        "宋体", "仿宋", "楷体", "黑体", "微软雅黑", "华文中宋", "华文仿宋", "华文楷体",
        "方正书宋_GBK", "方正仿宋_GBK", "思源宋体 CN", "Noto Serif SC", "Songti SC", "Kaiti SC", "STSong", "PingFang SC",
    ]
    curated_latin = [
        "Times New Roman", "Georgia", "Garamond", "Palatino Linotype", "Palatino",
        "Baskerville", "Cambria", "Calibri", "Arial", "Helvetica Neue",
    ]

    detected_cjk: List[str] = []
    detected_latin: List[str] = []
    seen = set()

    def _add_font(name: str) -> None:
        clean = re.sub(r"\s*\((?:TrueType|OpenType|All res|Type 1)\)\s*$", "", name, flags=re.I).strip()
        if not clean or clean.startswith("@") or len(clean) > 64:
            return
        # Handle Windows combined font entries like "SimSun & NSimSun"
        for part in re.split(r"\s*&\s*", clean):
            p = part.strip()
            if not p or p in seen:
                continue
            seen.add(p)
            if _CJK_CHAR_RE.search(p) or any(
                k in p.lower() for k in ("song", "kai", "fang", "hei", "yahei", "simsun", "simkai", "simhei", "pingfang", "noto serif sc", "noto sans sc", "source han")
            ):
                detected_cjk.append(p)
            else:
                detected_latin.append(p)

    sys_name = platform.system()
    if sys_name == "Windows":
        try:
            import winreg  # type: ignore

            for root_hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(root_hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                        idx = 0
                        while True:
                            try:
                                val_name, _, _ = winreg.EnumValue(key, idx)
                                _add_font(str(val_name))
                                idx += 1
                            except OSError:
                                break
                except OSError:
                    continue
        except Exception:
            pass
    else:
        font_dirs = [
            Path("/System/Library/Fonts"),
            Path("/System/Library/Fonts/Supplemental"),
            Path("/Library/Fonts"),
            Path.home() / "Library" / "Fonts",
            Path("/usr/share/fonts"),
            Path.home() / ".local" / "share" / "fonts",
        ]
        for fd in font_dirs:
            if not fd.is_dir():
                continue
            try:
                for fp in fd.rglob("*"):
                    if fp.suffix.lower() in (".ttf", ".otf", ".ttc"):
                        stem = re.sub(r"[-_](Regular|Bold|Italic|Medium|Light|Semibold)$", "", fp.stem, flags=re.I)
                        _add_font(stem)
            except Exception:
                continue

    # Merge curated defaults at top (preserving order), followed by detected system fonts
    cjk_final: List[str] = []
    latin_final: List[str] = []
    for f in curated_cjk + sorted(detected_cjk):
        if f not in cjk_final:
            cjk_final.append(f)
    for f in curated_latin + sorted(detected_latin):
        if f not in latin_final:
            latin_final.append(f)

    _SYSTEM_FONTS_CACHE = {
        "cjk_fonts": cjk_final[:120],
        "latin_fonts": latin_final[:120],
        "platform": sys_name,
    }
    return _SYSTEM_FONTS_CACHE


def init_manuscript_tables(conn: Optional[sqlite3.Connection] = None) -> None:
    """Idempotently create Layer 4 manuscript tables, indexes, and additive columns."""
    own_conn = conn is None
    if own_conn:
        conn = storage.get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS manuscripts (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                subtitle TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL DEFAULT '',
                abstract TEXT NOT NULL DEFAULT '',
                keywords TEXT NOT NULL DEFAULT '',
                citation_style TEXT NOT NULL DEFAULT 'auto',
                docx_preset TEXT NOT NULL DEFAULT 'lishi_journal',
                footnotes_json TEXT NOT NULL DEFAULT '{}',
                typography_json TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS manuscript_sections (
                id TEXT PRIMARY KEY,
                manuscript_id TEXT NOT NULL,
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                sort_order INTEGER NOT NULL DEFAULT 0,
                content_html TEXT NOT NULL DEFAULT '',
                word_count INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                FOREIGN KEY(manuscript_id) REFERENCES manuscripts(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_manuscripts_project
                ON manuscripts(project_id, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_sections_manuscript
                ON manuscript_sections(manuscript_id, sort_order ASC);

            CREATE TABLE IF NOT EXISTS academic_phrases (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'analysis',
                lang TEXT NOT NULL DEFAULT 'en',
                text TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                source_doc_id TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_phrases_project
                ON academic_phrases(project_id, created_at DESC);
            """
        )
        cols = {r[1] for r in conn.execute("PRAGMA table_info(manuscripts)").fetchall()}
        if "typography_json" not in cols:
            conn.execute("ALTER TABLE manuscripts ADD COLUMN typography_json TEXT NOT NULL DEFAULT '{}'")
        # Lossless v4.1 migration: decouple manuscripts from projects (remove ON DELETE CASCADE FK)
        row_ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='manuscripts'"
        ).fetchone()
        if row_ddl and row_ddl["sql"] and "FOREIGN KEY" in row_ddl["sql"].upper():
            conn.execute("PRAGMA foreign_keys = OFF")
            try:
                conn.executescript(
                    """
                    CREATE TABLE manuscripts_v41_tmp (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL DEFAULT '',
                        title TEXT NOT NULL,
                        subtitle TEXT NOT NULL DEFAULT '',
                        author TEXT NOT NULL DEFAULT '',
                        abstract TEXT NOT NULL DEFAULT '',
                        keywords TEXT NOT NULL DEFAULT '',
                        citation_style TEXT NOT NULL DEFAULT 'auto',
                        docx_preset TEXT NOT NULL DEFAULT 'lishi_journal',
                        footnotes_json TEXT NOT NULL DEFAULT '{}',
                        typography_json TEXT NOT NULL DEFAULT '{}',
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    INSERT INTO manuscripts_v41_tmp (
                        id, project_id, title, subtitle, author, abstract, keywords,
                        citation_style, docx_preset, footnotes_json, typography_json,
                        created_at, updated_at
                    )
                    SELECT
                        id, COALESCE(project_id, ''), title, COALESCE(subtitle, ''), COALESCE(author, ''),
                        COALESCE(abstract, ''), COALESCE(keywords, ''), COALESCE(citation_style, 'auto'),
                        COALESCE(docx_preset, 'lishi_journal'), COALESCE(footnotes_json, '{}'),
                        COALESCE(typography_json, '{}'), created_at, updated_at
                    FROM manuscripts;
                    DROP TABLE manuscripts;
                    ALTER TABLE manuscripts_v41_tmp RENAME TO manuscripts;
                    CREATE INDEX IF NOT EXISTS idx_manuscripts_project
                        ON manuscripts(project_id, updated_at DESC);
                    """
                )
            finally:
                conn.execute("PRAGMA foreign_keys = ON")
        conn.commit()
    finally:
        if own_conn:
            conn.close()


def _short_title(title: str, is_zh: bool) -> str:
    t = (title or "").strip()
    if not t:
        return "Untitled" if not is_zh else "未命名文献"
    for sep in ("：", ":", "——", "—"):
        if sep in t:
            head = t.split(sep, 1)[0].strip()
            if len(head) >= (3 if is_zh else 4):
                t = head
                break
    if is_zh:
        return t[:20]
    words = t.split()
    return " ".join(words[:4]) if len(words) > 4 else t


def _first_author_last_name(authors: str) -> str:
    raw = (authors or "").strip()
    if not raw:
        return ""
    first = re.split(r"\s*(?:;|、| and | & )\s*", raw, maxsplit=1)[0].strip()
    if "," in first:
        return first.split(",", 1)[0].strip()
    parts = first.split()
    return parts[-1] if parts else first


def _format_repeat_footnote(
    bib: Dict[str, Any],
    page_str: str,
    style: str,
    is_consecutive: bool,
    same_page: bool,
) -> Tuple[str, str]:
    """Return (formatted_text, cite_form) for consecutive Ibid./同前引 or non-consecutive short note."""
    is_zh = (style == "lishi") or (style == "auto" and citation_formatter.is_chinese_bib(bib))
    pg = (page_str or "").strip()

    if is_consecutive and is_zh:
        if same_page or not pg:
            return "同前引。", "ibid"
        return f"同前引，第{pg}页。", "ibid"
    # CMOS 18th (13.34 / 13.37): Shortened notes replace "Ibid." for all repeat foreign citations.

    # Non-consecutive repeat -> Short Note
    stitle = _short_title(bib.get("title") or "", is_zh)
    cat = bib.get("category") or "book"
    if is_zh:
        auth = (bib.get("authors") or bib.get("author") or "").strip()
        prefix = f"{auth}：" if auth else ""
        if cat == "article":
            body = f"{prefix}《{stitle}》"
        else:
            body = f"{prefix}《{stitle}》"
        if pg:
            return f"{body}，第{pg}页。", "short"
        return f"{body}。", "short"
    else:
        short_auth = citation_formatter.format_chicago_short_authors(bib.get("authors") or bib.get("author") or "")
        prefix = f"{short_auth}, " if short_auth else ""
        pg_norm = citation_formatter.normalize_page_range_display(pg, is_cjk=False) if pg else ""
        if cat in ("article", "archive"):
            if pg_norm:
                q_part = f'"{stitle}"' if (stitle and stitle[-1] in "?!") else f'"{stitle},"'
                return f"{prefix}{q_part} {pg_norm}.", "short"
            q_part = f'"{stitle}"' if (stitle and stitle[-1] in "?!") else f'"{stitle}."'
            return f"{prefix}{q_part}", "short"
        tpart = f"*{stitle}*"
        if pg_norm:
            return f"{prefix}{tpart}, {pg_norm}.", "short"
        return f"{prefix}{tpart}.", "short"


def _format_footnote_text(
    fn_meta: Dict[str, Any],
    style: str,
    doc_cache: Dict[str, Optional[Dict[str, Any]]],
    auto_ibid: bool = True,
    prev_doc_id: Optional[str] = None,
    prev_page: str = "",
    seen_doc_ids: Optional[set] = None,
) -> Tuple[str, Optional[Dict[str, Any]], str]:
    """Resolve a live footnote entry into (formatted_text, normalized_bib, cite_form)."""
    custom = (fn_meta.get("custom_text") or "").strip()
    doc_id = (fn_meta.get("doc_id") or "").strip()
    page_str = str(fn_meta.get("page_number") or "").strip()

    fn_override = str(fn_meta.get("style_override") or "").strip().lower()
    eff_style = fn_override if fn_override in ("lishi", "chicago", "auto") else style

    bib: Optional[Dict[str, Any]] = None
    if doc_id:
        if doc_id not in doc_cache:
            doc_cache[doc_id] = storage.get_document(doc_id)
        doc = doc_cache[doc_id]
        if doc:
            bib = citation_formatter.normalize_bib(doc.get("bib") or doc.get("bib_json"), doc)
            if not custom:
                if auto_ibid and seen_doc_ids is not None and doc_id in seen_doc_ids:
                    is_consec = (prev_doc_id == doc_id)
                    same_pg = is_consec and (prev_page == page_str)
                    rep_text, rep_form = _format_repeat_footnote(bib, page_str, eff_style, is_consec, same_pg)
                    return rep_text, bib, rep_form
                if eff_style == "chicago":
                    formatted = citation_formatter.format_chicago_footnote(bib, page_str)
                elif eff_style == "auto":
                    formatted = citation_formatter.format_auto_footnote(bib, page_str)
                else:
                    formatted = citation_formatter.format_lishi_footnote(bib, page_str)
                return formatted, bib, "full"

    if custom:
        return custom, bib, "custom"
    fallback_title = (fn_meta.get("doc_title") or "未命名文献").strip()
    if page_str:
        return f"{fallback_title}，第{page_str}页。", bib, "custom"
    return f"{fallback_title}。", bib, "custom"


def resolve_manuscript_citations(manuscript: Dict[str, Any]) -> Dict[str, Any]:
    """
    Scan all sections in reading order for live footnote anchors (`data-fn-id`),
    assign sequential numbers 1..N, format dynamically (supporting Ibid./同前引 & short notes),
    and assemble a deduplicated bibliography list.
    """
    style = manuscript.get("citation_style") or "auto"
    typo = normalize_typography(manuscript.get("typography"))
    auto_ibid = bool(typo.get("auto_ibid", True))
    footnotes_map: Dict[str, Any] = manuscript.get("footnotes") or {}
    sections: List[Dict[str, Any]] = manuscript.get("sections") or []

    doc_cache: Dict[str, Optional[Dict[str, Any]]] = {}
    rendered_footnotes: List[Dict[str, Any]] = []
    fn_num_map: Dict[str, int] = {}
    cited_doc_ids: List[str] = []
    seen_doc_ids = set()

    prev_doc_id: Optional[str] = None
    prev_page: str = ""

    for sec in sections:
        html = sec.get("content_html") or ""
        for m in _FN_SPAN_RE.finditer(html):
            fn_id = m.group(1)
            if fn_id in fn_num_map:
                continue
            num = len(rendered_footnotes) + 1
            fn_num_map[fn_id] = num
            meta = footnotes_map.get(fn_id) or {"id": fn_id}
            doc_id = (meta.get("doc_id") or "").strip()
            page_str = str(meta.get("page_number") or "").strip()

            text, bib, cite_form = _format_footnote_text(
                meta,
                style,
                doc_cache,
                auto_ibid=auto_ibid,
                prev_doc_id=prev_doc_id,
                prev_page=prev_page,
                seen_doc_ids=seen_doc_ids,
            )

            sources = meta.get("sources") if isinstance(meta.get("sources"), list) else []
            if sources:
                # Composite footnote: track all library doc_ids & manual bibliography entries
                for src_item in sources:
                    if not isinstance(src_item, dict):
                        continue
                    if src_item.get("kind") == "library":
                        s_did = (src_item.get("doc_id") or "").strip()
                        if s_did:
                            if s_did not in doc_cache:
                                doc_cache[s_did] = storage.get_document(s_did)
                            if s_did not in seen_doc_ids:
                                seen_doc_ids.add(s_did)
                                cited_doc_ids.append(s_did)
                if not text:
                    parts = [str(s.get("formatted_cite") or "").strip() for s in sources if isinstance(s, dict) and (s.get("formatted_cite") or "").strip()]
                    text = "；".join(parts) if parts else text
                prev_doc_id = None
                prev_page = ""
            elif doc_id and bib is not None:
                if doc_id not in seen_doc_ids:
                    seen_doc_ids.add(doc_id)
                    cited_doc_ids.append(doc_id)
                prev_doc_id = doc_id
                prev_page = page_str
            else:
                prev_doc_id = None
                prev_page = ""

            rendered_footnotes.append(
                {
                    "id": fn_id,
                    "number": num,
                    "section_id": sec.get("id", ""),
                    "section_title": sec.get("title", ""),
                    "doc_id": doc_id,
                    "doc_title": (meta.get("doc_title") or (bib.get("title") if bib else "")),
                    "page_number": page_str,
                    "segment_id": str(meta.get("segment_id") or ""),
                    "custom_text": str(meta.get("custom_text") or ""),
                    "style_override": str(meta.get("style_override") or ""),
                    "sources_count": len(sources) if sources else (1 if doc_id else 0),
                    "cite_form": "composite" if len(sources) > 1 else cite_form,
                    "formatted_text": text,
                }
            )

    zh_bib_entries: List[Dict[str, Any]] = []
    en_bib_entries: List[Dict[str, Any]] = []
    seen_bib_texts = set()

    for did in cited_doc_ids:
        doc = doc_cache.get(did)
        if not doc:
            continue
        bib = citation_formatter.normalize_bib(doc.get("bib") or doc.get("bib_json"), doc)
        is_zh = citation_formatter.is_chinese_bib(bib)
        entry = (
            citation_formatter.format_lishi_bibliography(bib)
            if is_zh
            else citation_formatter.format_chicago_bibliography(bib)
        )
        if entry in seen_bib_texts:
            continue
        seen_bib_texts.add(entry)
        rec = {
            "doc_id": did,
            "title": bib.get("title") or doc.get("title") or "",
            "lang_group": "zh" if is_zh else "en",
            "formatted_text": entry,
        }
        (zh_bib_entries if is_zh else en_bib_entries).append(rec)

    # Include manual external sources marked include_in_bib=True from any active footnote
    for fn_id in fn_num_map:
        meta = footnotes_map.get(fn_id) or {}
        for src_item in (meta.get("sources") or []):
            if not isinstance(src_item, dict) or src_item.get("kind") != "manual":
                continue
            if not src_item.get("include_in_bib", True):
                continue
            m_bib = citation_formatter.normalize_bib(src_item)
            is_zh = citation_formatter.is_chinese_bib(m_bib)
            entry = (src_item.get("bib_entry") or "").strip() or (
                citation_formatter.format_lishi_bibliography(m_bib)
                if is_zh
                else citation_formatter.format_chicago_bibliography(m_bib)
            )
            if not entry or entry in seen_bib_texts:
                continue
            seen_bib_texts.add(entry)
            rec = {
                "doc_id": "",
                "title": m_bib.get("title") or "",
                "lang_group": "zh" if is_zh else "en",
                "formatted_text": entry,
                "is_manual": True,
            }
            (zh_bib_entries if is_zh else en_bib_entries).append(rec)

    en_bib_entries.sort(key=lambda x: x["formatted_text"].lstrip('*"“‘ ').lower())
    bibliography: List[Dict[str, Any]] = zh_bib_entries + en_bib_entries

    manuscript["typography"] = typo
    manuscript["rendered_footnotes"] = rendered_footnotes
    manuscript["footnote_numbers"] = fn_num_map
    manuscript["bibliography"] = bibliography
    return manuscript


def list_manuscripts(project_id: str = "") -> List[Dict[str, Any]]:
    init_manuscript_tables()
    conn = storage.get_conn()
    try:
        pid = (project_id or "").strip()
        if not pid or pid == "__ALL__":
            rows = conn.execute(
                """
                SELECT m.*,
                       COALESCE(p.name, '') AS project_name,
                       COUNT(s.id) AS section_count,
                       COALESCE(SUM(s.word_count), 0) AS total_words
                FROM manuscripts m
                LEFT JOIN projects p ON p.id = m.project_id
                LEFT JOIN manuscript_sections s ON s.manuscript_id = m.id
                GROUP BY m.id
                ORDER BY m.updated_at DESC
                """
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT m.*,
                       COALESCE(p.name, '') AS project_name,
                       COUNT(s.id) AS section_count,
                       COALESCE(SUM(s.word_count), 0) AS total_words
                FROM manuscripts m
                LEFT JOIN projects p ON p.id = m.project_id
                LEFT JOIN manuscript_sections s ON s.manuscript_id = m.id
                WHERE m.project_id = ?
                GROUP BY m.id
                ORDER BY m.updated_at DESC
                """,
                (pid,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["footnotes"] = json.loads(d.pop("footnotes_json", "{}") or "{}")
            except Exception:
                d["footnotes"] = {}
            try:
                d["typography"] = normalize_typography(json.loads(d.pop("typography_json", "{}") or "{}"))
            except Exception:
                d["typography"] = dict(DEFAULT_TYPOGRAPHY)
            out.append(d)
        return out
    finally:
        conn.close()


def create_manuscript(
    project_id: str = "",
    title: str = "未命名论文草稿",
    author: str = "",
    citation_style: str = "auto",
    docx_preset: str = "lishi_journal",
) -> Dict[str, Any]:
    init_manuscript_tables()
    mid = "ms_" + uuid.uuid4().hex[:12]
    now = _now()
    clean_title = (title or "").strip() or "未命名论文草稿"
    style = citation_style if citation_style in ("lishi", "chicago", "auto") else "auto"
    preset = docx_preset if docx_preset in ("lishi_journal", "chicago_en", "thesis_cn") else "lishi_journal"

    conn = storage.get_conn()
    try:
        conn.execute(
            """
            INSERT INTO manuscripts (
                id, project_id, title, subtitle, author, abstract, keywords,
                citation_style, docx_preset, footnotes_json, typography_json, created_at, updated_at
            ) VALUES (?, ?, ?, '', ?, '', '', ?, ?, '{}', ?, ?, ?)
            """,
            (
                mid,
                project_id,
                clean_title,
                (author or "").strip(),
                style,
                preset,
                json.dumps(DEFAULT_TYPOGRAPHY, ensure_ascii=False),
                now,
                now,
            ),
        )
        starter_sections = [
            ("引言", "outline", "<p></p>"),
            ("一、史料梳理与问题提出", "draft", "<p></p>"),
            ("结语", "outline", "<p></p>"),
        ]
        for idx, (sec_title, status, html) in enumerate(starter_sections):
            sid = "sec_" + uuid.uuid4().hex[:12]
            conn.execute(
                """
                INSERT INTO manuscript_sections (
                    id, manuscript_id, title, status, sort_order, content_html,
                    word_count, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (sid, mid, sec_title, status, idx, html, now, now),
            )
        conn.commit()
    finally:
        conn.close()
    return get_manuscript(mid) or {}


def get_manuscript(manuscript_id: str) -> Optional[Dict[str, Any]]:
    init_manuscript_tables()
    conn = storage.get_conn()
    try:
        row = conn.execute("SELECT * FROM manuscripts WHERE id = ?", (manuscript_id,)).fetchone()
        if not row:
            return None
        ms = dict(row)
        try:
            ms["footnotes"] = json.loads(ms.pop("footnotes_json", "{}") or "{}")
        except Exception:
            ms["footnotes"] = {}
        try:
            ms["typography"] = normalize_typography(json.loads(ms.pop("typography_json", "{}") or "{}"))
        except Exception:
            ms["typography"] = dict(DEFAULT_TYPOGRAPHY)
        sec_rows = conn.execute(
            """
            SELECT * FROM manuscript_sections
            WHERE manuscript_id = ?
            ORDER BY sort_order ASC, created_at ASC
            """,
            (manuscript_id,),
        ).fetchall()
        sections = [dict(sr) for sr in sec_rows]
        ms["sections"] = sections
        ms["total_words"] = sum(int(s.get("word_count") or 0) for s in sections)
    finally:
        conn.close()
    return resolve_manuscript_citations(ms)


def update_manuscript(manuscript_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    init_manuscript_tables()
    conn = storage.get_conn()
    try:
        row = conn.execute("SELECT * FROM manuscripts WHERE id = ?", (manuscript_id,)).fetchone()
        if not row:
            return None
        cur = dict(row)
        title = (data.get("title") if "title" in data else cur["title"]) or "未命名论文草稿"
        subtitle = data.get("subtitle") if "subtitle" in data else cur["subtitle"]
        author = data.get("author") if "author" in data else cur["author"]
        abstract = data.get("abstract") if "abstract" in data else cur["abstract"]
        keywords = data.get("keywords") if "keywords" in data else cur["keywords"]
        style = data.get("citation_style", cur["citation_style"])
        if style not in ("lishi", "chicago", "auto"):
            style = cur["citation_style"]
        preset = data.get("docx_preset", cur["docx_preset"])
        if preset not in ("lishi_journal", "chicago_en", "thesis_cn"):
            preset = cur["docx_preset"]

        if "footnotes" in data and isinstance(data["footnotes"], dict):
            fn_json = json.dumps(data["footnotes"], ensure_ascii=False)
        else:
            fn_json = cur["footnotes_json"]

        if "typography" in data and isinstance(data["typography"], dict):
            try:
                cur_typo = json.loads(cur.get("typography_json") or "{}")
            except Exception:
                cur_typo = {}
            merged = {**cur_typo, **data["typography"]}
            typo_json = json.dumps(normalize_typography(merged), ensure_ascii=False)
        else:
            typo_json = cur.get("typography_json") or "{}"

        now = _now()
        conn.execute(
            """
            UPDATE manuscripts
            SET title = ?, subtitle = ?, author = ?, abstract = ?, keywords = ?,
                citation_style = ?, docx_preset = ?, footnotes_json = ?, typography_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                str(title).strip() or "未命名论文草稿",
                str(subtitle or "").strip(),
                str(author or "").strip(),
                str(abstract or "").strip(),
                str(keywords or "").strip(),
                style,
                preset,
                fn_json,
                typo_json,
                now,
                manuscript_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return get_manuscript(manuscript_id)


def delete_manuscript(manuscript_id: str) -> bool:
    init_manuscript_tables()
    conn = storage.get_conn()
    try:
        cur = conn.execute("DELETE FROM manuscripts WHERE id = ?", (manuscript_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def create_section(manuscript_id: str, title: str, status: str = "draft") -> Optional[Dict[str, Any]]:
    init_manuscript_tables()
    conn = storage.get_conn()
    try:
        exists = conn.execute("SELECT id FROM manuscripts WHERE id = ?", (manuscript_id,)).fetchone()
        if not exists:
            return None
        max_row = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS mx FROM manuscript_sections WHERE manuscript_id = ?",
            (manuscript_id,),
        ).fetchone()
        next_order = int(max_row["mx"]) + 1
        sid = "sec_" + uuid.uuid4().hex[:12]
        now = _now()
        clean_title = (title or "").strip() or f"第 {next_order + 1} 节"
        clean_status = status if status in ("outline", "draft", "review", "final") else "draft"
        conn.execute(
            """
            INSERT INTO manuscript_sections (
                id, manuscript_id, title, status, sort_order, content_html,
                word_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, '<p></p>', 0, ?, ?)
            """,
            (sid, manuscript_id, clean_title, clean_status, next_order, now, now),
        )
        conn.execute("UPDATE manuscripts SET updated_at = ? WHERE id = ?", (now, manuscript_id))
        conn.commit()
        sec_row = conn.execute("SELECT * FROM manuscript_sections WHERE id = ?", (sid,)).fetchone()
        return dict(sec_row) if sec_row else None
    finally:
        conn.close()


def update_section(section_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    init_manuscript_tables()
    conn = storage.get_conn()
    try:
        row = conn.execute("SELECT * FROM manuscript_sections WHERE id = ?", (section_id,)).fetchone()
        if not row:
            return None
        cur = dict(row)
        title = (str(data["title"]).strip() if "title" in data else cur["title"]) or cur["title"]
        status = data.get("status", cur["status"])
        if status not in ("outline", "draft", "review", "final"):
            status = cur["status"]
        content_html = data["content_html"] if "content_html" in data else cur["content_html"]
        word_count = count_academic_words(content_html)
        now = _now()

        conn.execute(
            """
            UPDATE manuscript_sections
            SET title = ?, status = ?, content_html = ?, word_count = ?, updated_at = ?
            WHERE id = ?
            """,
            (title, status, content_html, word_count, now, section_id),
        )
        if "footnotes" in data and isinstance(data["footnotes"], dict):
            conn.execute(
                "UPDATE manuscripts SET footnotes_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(data["footnotes"], ensure_ascii=False), now, cur["manuscript_id"]),
            )
        else:
            conn.execute("UPDATE manuscripts SET updated_at = ? WHERE id = ?", (now, cur["manuscript_id"]))
        conn.commit()
        updated = conn.execute("SELECT * FROM manuscript_sections WHERE id = ?", (section_id,)).fetchone()
        result = dict(updated) if updated else None
        if result and (content_html or "") != (cur.get("content_html") or ""):
            try:
                from core.routes import revisions as _rev_mod
                _rev_mod.create_revision(
                    manuscript_id=cur["manuscript_id"],
                    section_id=section_id,
                    section_title=title,
                    content_html=content_html or "",
                    label="自动快照",
                    is_milestone=False,
                    min_interval_sec=300,
                )
            except Exception:
                pass
        return result
    finally:
        conn.close()


def reorder_sections(manuscript_id: str, section_ids: List[str]) -> bool:
    init_manuscript_tables()
    conn = storage.get_conn()
    try:
        now = _now()
        for idx, sid in enumerate(section_ids):
            conn.execute(
                "UPDATE manuscript_sections SET sort_order = ? WHERE id = ? AND manuscript_id = ?",
                (idx, sid, manuscript_id),
            )
        conn.execute("UPDATE manuscripts SET updated_at = ? WHERE id = ?", (now, manuscript_id))
        conn.commit()
        return True
    finally:
        conn.close()


def delete_section(section_id: str) -> bool:
    init_manuscript_tables()
    conn = storage.get_conn()
    try:
        row = conn.execute("SELECT manuscript_id FROM manuscript_sections WHERE id = ?", (section_id,)).fetchone()
        if not row:
            return False
        mid = row["manuscript_id"]
        cur = conn.execute("DELETE FROM manuscript_sections WHERE id = ?", (section_id,))
        conn.execute("UPDATE manuscripts SET updated_at = ? WHERE id = ?", (_now(), mid))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def _build_citation_usage_index(
    conn: sqlite3.Connection,
    project_id: str,
) -> Tuple[Dict[str, List[Dict[str, str]]], Dict[Tuple[str, str], List[Dict[str, str]]], Dict[str, List[Dict[str, str]]]]:
    """
    Build reverse index of active citations present in section HTML:
      - mat_usage[material_id] -> exact per-item usage (annotations, notes, excerpts)
      - seg_usage[(doc_id, segment_id)] -> fallback for legacy footnotes saved without material_id
      - doc_usage[doc_id] -> whole-document usage (strictly for the '规范书目' bibliography tab)
    """
    mat_usage: Dict[str, List[Dict[str, str]]] = {}
    seg_usage: Dict[Tuple[str, str], List[Dict[str, str]]] = {}
    doc_usage: Dict[str, List[Dict[str, str]]] = {}

    def _add_rec(bucket: List[Dict[str, str]], rec: Dict[str, str]) -> None:
        if not any(x["manuscript_id"] == rec["manuscript_id"] and x["section_title"] == rec["section_title"] for x in bucket):
            bucket.append(rec)

    ms_rows = conn.execute(
        "SELECT id, title, footnotes_json FROM manuscripts"
    ).fetchall()

    for mr in ms_rows:
        mid = mr["id"]
        mtitle = mr["title"] or "未命名论文"
        try:
            fn_map = json.loads(mr["footnotes_json"] or "{}")
        except Exception:
            fn_map = {}
        if not fn_map:
            continue
        sec_rows = conn.execute(
            "SELECT id, title, content_html FROM manuscript_sections WHERE manuscript_id = ?",
            (mid,),
        ).fetchall()
        for sr in sec_rows:
            stitle = sr["title"] or ""
            html = sr["content_html"] or ""
            for m in _FN_SPAN_RE.finditer(html):
                fid = m.group(1)
                meta = fn_map.get(fid)
                if not isinstance(meta, dict):
                    continue
                rec = {"manuscript_id": mid, "manuscript_title": mtitle, "section_title": stitle}
                mat_id = str(meta.get("material_id") or "").strip()
                if mat_id:
                    _add_rec(mat_usage.setdefault(mat_id, []), rec)

                entries: List[Tuple[str, str, str]] = []
                did = (meta.get("doc_id") or "").strip()
                sid = str(meta.get("segment_id") or "").strip()
                if did:
                    entries.append((did, sid, mat_id))
                for s_item in (meta.get("sources") or []):
                    if isinstance(s_item, dict) and s_item.get("kind") == "library":
                        s_did = (s_item.get("doc_id") or "").strip()
                        s_sid = str(s_item.get("segment_id") or "").strip()
                        s_mid = str(s_item.get("material_id") or "").strip()
                        if s_mid:
                            _add_rec(mat_usage.setdefault(s_mid, []), rec)
                        if s_did:
                            entries.append((s_did, s_sid, s_mid))

                for t_did, t_sid, t_mid in entries:
                    _add_rec(doc_usage.setdefault(t_did, []), rec)
                    if t_sid and not t_mid:
                        _add_rec(seg_usage.setdefault((t_did, t_sid), []), rec)
    return mat_usage, seg_usage, doc_usage


def _resolve_seg_pages(seg: Dict[str, Any], idx: int, bib: Optional[Dict[str, Any]] = None) -> Tuple[str, Optional[int]]:
    """Return (citation_page_str, physical_pdf_page) for a document segment (supports Roman front-matter + Arabic body)."""
    pdf_pg = storage._extract_pdf_page_num(seg)
    if pdf_pg is None:
        raw_pg = seg.get("page_number") or seg.get("page")
        if raw_pg is not None and str(raw_pg).strip().isdigit():
            pdf_pg = int(str(raw_pg).strip())
    if pdf_pg is not None:
        cite_pg = citation_formatter.pdf_page_to_citation_page(pdf_pg, bib)
        return (cite_pg or str(pdf_pg)), pdf_pg
    fallback = str(seg.get("page_number") or seg.get("page") or (idx + 1)).strip()
    return fallback, (int(fallback) if fallback.isdigit() else None)


_ATTR_LINE_RE = re.compile(r"^(?:>\s*)?(?:——|—{1,2}|--+)\s*(.+)$")
_PAGE_EXTRACT_PATTERNS = (
    re.compile(r"第\s*([ivxlcdmIVXLCDM]+|\d+(?:\s*[-–—]\s*(?:[ivxlcdmIVXLCDM]+|\d+))?)\s*页"),
    re.compile(r"\bpp?\.\s*([ivxlcdmIVXLCDM]+|\d+(?:\s*[-–—]\s*(?:[ivxlcdmIVXLCDM]+|\d+))?)", re.I),
    re.compile(r"[,，:：]\s*([ivxlcdmIVXLCDM]+|\d+(?:\s*[-–—]\s*(?:[ivxlcdmIVXLCDM]+|\d+))?)\s*[.。]?\s*$"),
)


def _extract_page_from_text(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return ""
    for pat in _PAGE_EXTRACT_PATTERNS:
        m = pat.search(s)
        if m:
            return m.group(1).strip()
    return ""


def _parse_note_quote_and_page(raw_note: str) -> Tuple[str, str]:
    """Strip Layer-1 blockquote/attribution wrappers so body gets pure quote & footnote gets page."""
    raw = (raw_note or "").strip()
    if not raw:
        return "", ""
    lines = raw.splitlines()
    body_lines: List[str] = []
    extracted_page = ""
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        m_attr = _ATTR_LINE_RE.match(s)
        if m_attr:
            if not extracted_page:
                extracted_page = _extract_page_from_text(m_attr.group(1))
            continue
        # Handle inline attribution on the same line: 「...」 > ——*Title*, 33
        inline_attr = re.search(r"\s*(?:>\s*)?(?:——|—{2}|--+)\s*(.+)$", s)
        if inline_attr:
            if not extracted_page:
                extracted_page = _extract_page_from_text(inline_attr.group(1))
            s = s[: inline_attr.start()].strip()
        s = re.sub(r"^(?:>\s*)+", "", s).strip()
        if s:
            body_lines.append(s)

    cleaned = "\n".join(body_lines).strip()
    # Strip outer quote brackets so inline insertion doesn't double-wrap (“「...」”)
    for op, cl in (("「", "」"), ("『", "』"), ("“", "”"), ('"', '"')):
        if len(cleaned) >= 2 and cleaned.startswith(op) and cleaned.endswith(cl):
            cleaned = cleaned[1:-1].strip()
            break
    return cleaned or raw, extracted_page


def _split_doc_note_blocks(doc_note: str) -> List[str]:
    """Split multi-excerpt document notes (separated by blank lines) into individual note cards."""
    raw = (doc_note or "").strip()
    if not raw:
        return []
    blocks = [b.strip() for b in re.split(r"\n\s*\n+", raw) if b.strip()]
    return blocks if blocks else [raw]


_IMAGE_ARCHIVE_EXTS = {
    ".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".gif", ".heic", ".heif",
}


def _is_image_document(mime_type: str, filename: str) -> bool:
    """Strictly identify true image files (never misclassifying single-page PDFs)."""
    mt = (mime_type or "").strip().lower()
    ext = os.path.splitext((filename or "").strip())[1].lower()
    if mt == "application/pdf" or ext == ".pdf":
        return False
    if mt.startswith("image/"):
        return True
    return ext in _IMAGE_ARCHIVE_EXTS


def _resolve_doc_folder(custom_folder: str, filename: str) -> str:
    """Mirror Layer 1 getDocFolderName(): custom_folder ('__ROOT__' -> '') else directory part of filename."""
    cf = (custom_folder or "").strip()
    if cf == "__ROOT__":
        return ""
    if cf:
        return cf
    raw = (filename or "").replace("\\", "/").strip()
    if not raw or "/" not in raw:
        return ""
    parts = [p for p in raw.split("/") if p]
    if len(parts) < 2:
        return ""
    return "/".join(parts[:-1])


def _norm_dedup_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def get_project_materials(
    project_id: str,
    query: str = "",
    citation_style: str = "auto",
    current_manuscript_id: str = "",
) -> Dict[str, Any]:
    """
    Aggregate the project's '史料仓库' with cross-manuscript citation badges:
      - annotations, notes, excerpts, bibliography
      - each item carries `cited_in` (list of {manuscript_id, manuscript_title, section_title})
        and `cited_in_current` (bool), plus grouping metadata (book/article vs image-archive folder).
    """
    init_manuscript_tables()
    q = (query or "").strip().lower()
    style = citation_style if citation_style in ("lishi", "chicago", "auto") else "auto"
    cur_mid = (current_manuscript_id or "").strip()

    scope_pid = (project_id or "").strip()
    is_all_projects = scope_pid in ("__ALL__", "all", "*")

    conn = storage.get_conn()
    try:
        mat_usage, seg_usage, doc_usage = _build_citation_usage_index(conn, scope_pid)
        if is_all_projects:
            doc_rows = conn.execute(
                """
                SELECT d.id, d.project_id, COALESCE(p.name, '') AS project_name,
                       d.title, d.filename, d.mime_type, d.bib_json, d.segments_json, d.notes, d.custom_folder
                FROM documents d
                LEFT JOIN projects p ON p.id = d.project_id
                ORDER BY d.updated_at DESC
                """
            ).fetchall()
            ann_rows = conn.execute(
                """
                SELECT a.*, d.title AS doc_title, d.project_id AS doc_project_id,
                       COALESCE(p.name, '') AS project_name
                FROM text_annotations a
                INNER JOIN documents d ON d.id = a.document_id
                LEFT JOIN projects p ON p.id = d.project_id
                ORDER BY a.created_at DESC
                LIMIT 600
                """
            ).fetchall()
        else:
            doc_rows = conn.execute(
                """
                SELECT d.id, d.project_id, COALESCE(p.name, '') AS project_name,
                       d.title, d.filename, d.mime_type, d.bib_json, d.segments_json, d.notes, d.custom_folder
                FROM documents d
                LEFT JOIN projects p ON p.id = d.project_id
                WHERE d.project_id = ?
                ORDER BY d.updated_at DESC
                """,
                (scope_pid,),
            ).fetchall()
            ann_rows = conn.execute(
                """
                SELECT a.*, d.title AS doc_title, d.project_id AS doc_project_id,
                       COALESCE(p.name, '') AS project_name
                FROM text_annotations a
                INNER JOIN documents d ON d.id = a.document_id
                LEFT JOIN projects p ON p.id = d.project_id
                WHERE d.project_id = ?
                ORDER BY a.created_at DESC
                LIMIT 400
                """,
                (scope_pid,),
            ).fetchall()
    finally:
        conn.close()

    doc_bib_map: Dict[str, Dict[str, Any]] = {}
    doc_meta_map: Dict[str, Dict[str, Any]] = {}
    seg_page_map: Dict[Tuple[str, str], str] = {}
    seg_pdf_map: Dict[Tuple[str, str], Optional[int]] = {}

    notes_list: List[Dict[str, Any]] = []
    seen_note_keys: set = set()
    seen_note_doc_texts: set = set()
    excerpts_list: List[Dict[str, Any]] = []
    bib_list: List[Dict[str, Any]] = []

    def _fmt_fn(bib: Dict[str, Any], pg: str) -> str:
        if style == "chicago":
            return citation_formatter.format_chicago_footnote(bib, pg)
        if style == "auto":
            return citation_formatter.format_auto_footnote(bib, pg)
        return citation_formatter.format_lishi_footnote(bib, pg)

    def _doc_usage_meta(did: str) -> Tuple[List[Dict[str, str]], bool]:
        usages = doc_usage.get(did, [])
        in_cur = bool(cur_mid and any(u["manuscript_id"] == cur_mid for u in usages))
        return usages, in_cur

    def _item_usage_meta(mat_id: str, did: str, sid: str = "") -> Tuple[List[Dict[str, str]], bool]:
        usages = mat_usage.get(mat_id, [])
        if not usages and sid:
            usages = seg_usage.get((did, sid), [])
        in_cur = bool(cur_mid and any(u["manuscript_id"] == cur_mid for u in usages))
        return usages, in_cur

    for dr in doc_rows:
        doc = dict(dr)
        did = doc["id"]
        try:
            raw_bib = json.loads(doc.get("bib_json") or "{}")
        except Exception:
            raw_bib = {}
        bib = citation_formatter.normalize_bib(raw_bib, doc)
        doc_bib_map[did] = bib

        doc_pid = (doc.get("project_id") or "").strip()
        doc_pname = (doc.get("project_name") or "").strip()
        doc_title = bib.get("title") or doc.get("title") or doc.get("filename") or "未命名文献"
        doc_filename = (doc.get("filename") or "").strip()
        doc_mime = (doc.get("mime_type") or "").strip()
        doc_folder = _resolve_doc_folder(doc.get("custom_folder") or "", doc_filename)
        doc_is_image = _is_image_document(doc_mime, doc_filename)
        grp_type = "folder" if (doc_is_image and doc_folder) else "document"
        grp_key = f"folder::{doc_pid}::{doc_folder}" if grp_type == "folder" else f"doc::{did}"
        grp_title = doc_folder if grp_type == "folder" else doc_title
        doc_meta_map[did] = {
            "project_id": doc_pid,
            "project_name": doc_pname,
            "doc_title": doc_title,
            "filename": doc_filename,
            "mime_type": doc_mime,
            "custom_folder": doc_folder,
            "is_image": doc_is_image,
            "group_type": grp_type,
            "group_key": grp_key,
            "group_title": grp_title,
        }
        fn_preview = _fmt_fn(bib, "")
        bib_preview = citation_formatter.format_auto_bibliography(bib)
        d_usages, d_in_cur = _doc_usage_meta(did)

        if (not doc_is_image) and (
            not q
            or q in doc_title.lower()
            or q in bib_preview.lower()
            or q in (bib.get("authors") or "").lower()
            or q in doc_pname.lower()
            or q in doc_folder.lower()
        ):
            bib_list.append(
                {
                    "doc_id": did,
                    "project_id": doc_pid,
                    "project_name": doc_pname,
                    "doc_title": doc_title,
                    "authors": bib.get("authors") or "",
                    "year": bib.get("year") or "",
                    "category": bib.get("category") or "book",
                    "footnote_preview": bib_preview,
                    "custom_folder": doc_folder,
                    "cited_in": d_usages,
                    "cited_in_current": d_in_cur,
                }
            )

        try:
            segs = json.loads(doc.get("segments_json") or "[]")
        except Exception:
            segs = []

        # Pre-index segments by page_number and pdf_page for accurate doc-note linking
        page_to_seg: Dict[str, Tuple[str, Optional[int]]] = {}
        for idx, seg in enumerate(segs):
            if not isinstance(seg, dict):
                continue
            sid = str(seg.get("id") or f"seg_{idx}")
            pg, pdf_pg = _resolve_seg_pages(seg, idx, bib)
            seg_page_map[(did, sid)] = pg
            seg_pdf_map[(did, sid)] = pdf_pg
            if pg:
                page_to_seg.setdefault(pg, (sid, pdf_pg))
            if pdf_pg is not None:
                page_to_seg.setdefault(str(pdf_pg), (sid, pdf_pg))

            ocr_text = (seg.get("original") or seg.get("ocr_text") or "").strip()
            trans_text = (seg.get("translation") or "").strip()
            seg_note = (seg.get("user_note") or "").strip()
            if seg_note:
                clean_q, note_pg = _parse_note_quote_and_page(seg_note)
                eff_pg = pg or note_pg
                eff_pdf = pdf_pg if pdf_pg is not None else (int(note_pg) if note_pg.isdigit() else None)
                sn_id = f"segnote_{did}_{sid}"
                sn_usages, sn_in_cur = _item_usage_meta(sn_id, did, sid)
                note_dedup_key = (did, (eff_pg or "").strip(), _norm_dedup_text(clean_q))
                if note_dedup_key not in seen_note_keys and (
                    not q
                    or q in seg_note.lower()
                    or q in clean_q.lower()
                    or q in doc_title.lower()
                    or q in doc_folder.lower()
                    or q in doc_filename.lower()
                    or q in ocr_text.lower()
                    or q in trans_text.lower()
                ):
                    seen_note_keys.add(note_dedup_key)
                    seen_note_doc_texts.add((did, _norm_dedup_text(clean_q)))
                    notes_list.append(
                        {
                            "id": sn_id,
                            "item_type": "note",
                            "project_id": doc_pid,
                            "project_name": doc_pname,
                            "doc_id": did,
                            "doc_title": doc_title,
                            "filename": doc_filename,
                            "custom_folder": doc_folder,
                            "is_image": doc_is_image,
                            "group_type": grp_type,
                            "group_key": grp_key,
                            "group_title": grp_title,
                            "page_number": eff_pg,
                            "pdf_page": eff_pdf,
                            "segment_id": sid,
                            "note": clean_q,
                            "raw_note": seg_note,
                            "excerpt": (trans_text or ocr_text)[:180],
                            "footnote_preview": _fmt_fn(bib, eff_pg),
                            "cited_in": sn_usages,
                            "cited_in_current": sn_in_cur,
                        }
                    )

            if (ocr_text or trans_text) and len(excerpts_list) < 160:
                exc_id = f"exc_{did}_{sid}"
                ex_usages, ex_in_cur = _item_usage_meta(exc_id, did, sid)
                if not q or q in ocr_text.lower() or q in trans_text.lower() or q in doc_title.lower():
                    excerpts_list.append(
                        {
                            "id": exc_id,
                            "project_id": doc_pid,
                            "project_name": doc_pname,
                            "doc_id": did,
                            "doc_title": doc_title,
                            "page_number": pg,
                            "pdf_page": pdf_pg,
                            "segment_id": sid,
                            "ocr_text": ocr_text[:500],
                            "translation": trans_text[:500],
                            "footnote_preview": _fmt_fn(bib, pg),
                            "cited_in": ex_usages,
                            "cited_in_current": ex_in_cur,
                        }
                    )

        doc_note = (doc.get("notes") or "").strip()
        if doc_note:
            for b_idx, blk in enumerate(_split_doc_note_blocks(doc_note)):
                clean_q, note_pg = _parse_note_quote_and_page(blk)
                if (
                    q
                    and q not in blk.lower()
                    and q not in clean_q.lower()
                    and q not in doc_title.lower()
                    and q not in doc_folder.lower()
                    and q not in doc_filename.lower()
                ):
                    continue
                norm_clean = _norm_dedup_text(clean_q)
                note_dedup_key = (did, (note_pg or "").strip(), norm_clean)
                if note_dedup_key in seen_note_keys or (not note_pg and (did, norm_clean) in seen_note_doc_texts):
                    continue
                seen_note_keys.add(note_dedup_key)
                seen_note_doc_texts.add((did, norm_clean))
                matched_sid, matched_pdf = page_to_seg.get(note_pg, ("", None)) if note_pg else ("", None)
                if matched_pdf is None and note_pg:
                    matched_pdf = citation_formatter.citation_page_to_pdf_page(note_pg, bib)
                dn_id = f"docnote_{did}_{b_idx}"
                n_usages, n_in_cur = _item_usage_meta(dn_id, did, matched_sid)
                notes_list.append(
                    {
                        "id": dn_id,
                        "item_type": "note",
                        "project_id": doc_pid,
                        "project_name": doc_pname,
                        "doc_id": did,
                        "doc_title": doc_title,
                        "filename": doc_filename,
                        "custom_folder": doc_folder,
                        "is_image": doc_is_image,
                        "group_type": grp_type,
                        "group_key": grp_key,
                        "group_title": grp_title,
                        "page_number": note_pg,
                        "pdf_page": matched_pdf,
                        "segment_id": matched_sid,
                        "note": clean_q,
                        "raw_note": blk,
                        "excerpt": "",
                        "footnote_preview": _fmt_fn(bib, note_pg),
                        "cited_in": n_usages,
                        "cited_in_current": n_in_cur,
                    }
                )

    annotations_list: List[Dict[str, Any]] = []
    seen_ann_keys: set = set()
    for ar in ann_rows:
        a = dict(ar)
        did = a["document_id"]
        sid = str(a.get("segment_id") or "")
        pg = seg_page_map.get((did, sid), "")
        bib = doc_bib_map.get(did) or {"title": a.get("doc_title") or "未命名文献"}
        dmeta = doc_meta_map.get(did) or {}
        a_pid = dmeta.get("project_id") or (a.get("doc_project_id") or "")
        a_pname = dmeta.get("project_name") or (a.get("project_name") or "")
        doc_title = dmeta.get("doc_title") or bib.get("title") or a.get("doc_title") or "未命名文献"
        doc_filename = dmeta.get("filename") or ""
        doc_folder = dmeta.get("custom_folder") or ""
        doc_is_image = bool(dmeta.get("is_image", False))
        grp_type = dmeta.get("group_type") or ("folder" if (doc_is_image and doc_folder) else "document")
        grp_key = dmeta.get("group_key") or (f"folder::{a_pid}::{doc_folder}" if grp_type == "folder" else f"doc::{did}")
        grp_title = dmeta.get("group_title") or (doc_folder if grp_type == "folder" else doc_title)
        anchor = (a.get("anchor_text") or "").strip()
        comment = (a.get("comment") or "").strip()
        if not anchor and not comment:
            continue
        if (
            q
            and q not in anchor.lower()
            and q not in comment.lower()
            and q not in doc_title.lower()
            and q not in doc_folder.lower()
            and q not in doc_filename.lower()
        ):
            continue
        ann_dedup_key = (did, (pg or "").strip(), _norm_dedup_text(anchor), _norm_dedup_text(comment))
        if ann_dedup_key in seen_ann_keys:
            continue
        seen_ann_keys.add(ann_dedup_key)
        a_usages, a_in_cur = _item_usage_meta(str(a["id"]), did, sid)
        annotations_list.append(
            {
                "id": a["id"],
                "item_type": "annotation",
                "project_id": a_pid,
                "project_name": a_pname,
                "doc_id": did,
                "doc_title": doc_title,
                "filename": doc_filename,
                "custom_folder": doc_folder,
                "is_image": doc_is_image,
                "group_type": grp_type,
                "group_key": grp_key,
                "group_title": grp_title,
                "page_number": pg,
                "pdf_page": seg_pdf_map.get((did, sid)),
                "segment_id": sid,
                "field": a.get("field") or "translation",
                "anchor_text": anchor,
                "comment": comment,
                "highlight_color": a.get("highlight_color") or "",
                "is_bold": bool(a.get("is_bold")),
                "footnote_preview": _fmt_fn(bib, pg),
                "cited_in": a_usages,
                "cited_in_current": a_in_cur,
            }
        )

    return {
        "annotations": annotations_list[:150],
        "notes": notes_list[:150],
        "excerpts": excerpts_list[:150],
        "bibliography": bib_list[:200],
    }


def _find_matching_segment(
    doc: Dict[str, Any],
    segment_id: str,
    page_number: str,
    pdf_page: Optional[int] = None,
) -> Tuple[Optional[Dict[str, Any]], int]:
    segs = doc.get("segments") or []
    bib = citation_formatter.normalize_bib(doc.get("bib"), doc)
    # 1. When target physical PDF page is known, strictly align OCR segment to that physical PDF page
    if pdf_page is not None:
        if segment_id:
            for idx, s in enumerate(segs):
                if str(s.get("id") or "") == segment_id:
                    _, s_pdf = _resolve_seg_pages(s, idx, bib)
                    if s_pdf == pdf_page:
                        return s, idx
        for idx, s in enumerate(segs):
            _, s_pdf = _resolve_seg_pages(s, idx, bib)
            if s_pdf == pdf_page:
                return s, idx
        # Requested physical PDF page has not been OCR'd yet — do NOT return a wrong page's OCR
        return None, -1
    # 2. Match explicit segment_id when no explicit target pdf_page overrides it
    if segment_id:
        for idx, s in enumerate(segs):
            if str(s.get("id") or "") == segment_id:
                return s, idx
    # 3. Match by calibrated citation page first (strictly separated from raw physical pdf_page)
    if page_number:
        pg_clean = page_number.strip()
        for idx, s in enumerate(segs):
            s_pg, _ = _resolve_seg_pages(s, idx, bib)
            if s_pg == pg_clean:
                return s, idx
        has_cal = bool(
            bib.get("body_start_pdf")
            or bib.get("roman_start_pdf")
            or int(bib.get("page_offset") or 0) != 0
        )
        if not has_cal:
            p_first = re.match(r"(\d+)", pg_clean)
            p_num = int(p_first.group(1)) if p_first else None
            if p_num is not None:
                for idx, s in enumerate(segs):
                    _, s_pdf = _resolve_seg_pages(s, idx, bib)
                    if s_pdf == p_num:
                        return s, idx
        return None, -1
    return (segs[0], 0) if segs else (None, 0)


def _resolve_single_source_entry(src_item: Dict[str, Any]) -> Dict[str, Any]:
    """Resolve one source entry (library or manual) for the trace modal."""
    kind = src_item.get("kind") or ("library" if (src_item.get("doc_id") or "").strip() else "manual")
    if kind == "manual":
        return {
            "kind": "manual",
            "has_source": False,
            "doc_id": "",
            "doc_title": (src_item.get("title") or src_item.get("doc_title") or "库外手工文献").strip(),
            "page_number": str(src_item.get("page_number") or "").strip(),
            "pdf_page": None,
            "formatted_cite": (src_item.get("formatted_cite") or "").strip(),
            "original": "",
            "translation": "",
            "user_note": "",
            "file_url": "",
            "is_pdf": False,
            "is_image": False,
        }
    did = (src_item.get("doc_id") or "").strip()
    pg = str(src_item.get("page_number") or "").strip()
    sid = str(src_item.get("segment_id") or "").strip()
    meta_pdf = int(str(src_item["pdf_page"]).strip()) if (src_item.get("pdf_page") is not None and str(src_item.get("pdf_page")).strip().isdigit()) else None
    doc = storage.get_document(did) if did else None
    if not doc:
        return {
            "kind": "library",
            "has_source": False,
            "doc_id": did,
            "doc_title": (src_item.get("doc_title") or "未找到文献").strip(),
            "page_number": pg,
            "pdf_page": meta_pdf,
            "formatted_cite": (src_item.get("formatted_cite") or "").strip(),
            "original": "",
            "translation": "",
            "user_note": "",
            "file_url": "",
            "is_pdf": False,
            "is_image": False,
        }
    bib = citation_formatter.normalize_bib(doc.get("bib"), doc)
    if pg:
        calc_pdf = citation_formatter.citation_page_to_pdf_page(pg, bib)
        if calc_pdf is not None:
            meta_pdf = calc_pdf
    seg, seg_idx = _find_matching_segment(doc, sid, pg, meta_pdf)
    mime = (doc.get("mime_type") or "").lower()
    fname = (doc.get("filename") or "").lower()
    has_file = bool(doc.get("file_path") and os.path.exists(doc["file_path"]))
    is_pdf = ("pdf" in mime) or fname.endswith(".pdf")
    is_image = mime.startswith("image/") or fname.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"))
    seg_pg, seg_pdf = _resolve_seg_pages(seg, seg_idx, bib) if seg else ("", None)
    eff_pdf = meta_pdf or seg_pdf
    eff_pg = pg or seg_pg
    return {
        "kind": "library",
        "has_source": True,
        "doc_id": did,
        "doc_title": bib.get("title") or doc.get("title") or doc.get("filename") or "",
        "page_number": eff_pg,
        "pdf_page": eff_pdf,
        "segment_id": str(seg.get("id") or "") if seg else sid,
        "formatted_cite": (src_item.get("formatted_cite") or "").strip(),
        "original": ((seg.get("original") or seg.get("ocr_text") or "").strip()) if seg else "",
        "translation": ((seg.get("translation") or "").strip()) if seg else "",
        "user_note": ((seg.get("user_note") or "").strip()) if seg else "",
        "file_url": f"/api/documents/{did}/file" if has_file else "",
        "is_pdf": bool(has_file and is_pdf),
        "is_image": bool(has_file and is_image),
    }


def get_document_page_context(doc_id: str, pdf_page: int) -> Dict[str, Any]:
    """Return bilingual OCR/translation/note for a specific physical PDF page (used by trace modal stepper)."""
    doc = storage.get_document(doc_id)
    if not doc:
        return {"found": False, "pdf_page": pdf_page, "page_number": str(pdf_page), "original": "", "translation": "", "user_note": ""}
    bib = citation_formatter.normalize_bib(doc.get("bib"), doc)
    cite_pg = citation_formatter.pdf_page_to_citation_page(pdf_page, bib) or str(pdf_page)
    for idx, seg in enumerate(doc.get("segments") or []):
        _, s_pdf = _resolve_seg_pages(seg, idx, bib)
        if s_pdf == pdf_page:
            return {
                "found": True,
                "pdf_page": pdf_page,
                "page_number": cite_pg,
                "original": (seg.get("original") or seg.get("ocr_text") or "").strip(),
                "translation": (seg.get("translation") or "").strip(),
                "user_note": (seg.get("user_note") or "").strip(),
            }
    return {"found": False, "pdf_page": pdf_page, "page_number": cite_pg, "original": "", "translation": "", "user_note": ""}


def format_citation_preview(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Format a library or manual citation for insertion into a composite footnote."""
    style = (payload.get("style") or "auto").strip().lower()
    page_str = str(payload.get("page_number") or "").strip()
    doc_id = (payload.get("doc_id") or "").strip()
    if doc_id:
        doc = storage.get_document(doc_id)
        if not doc:
            raise ValueError("未找到指定的书库文献")
        bib = citation_formatter.normalize_bib(doc.get("bib"), doc)
        pdf_page = citation_formatter.citation_page_to_pdf_page(page_str, bib) if page_str else None
    else:
        raw_manual = payload.get("manual_bib") if isinstance(payload.get("manual_bib"), dict) else payload
        if not (raw_manual.get("title") or "").strip():
            raise ValueError("请填写文献题名或档案名称")
        bib = citation_formatter.normalize_bib(raw_manual)
        pdf_page = None

    if style == "chicago":
        fn_text = citation_formatter.format_chicago_footnote(bib, page_str)
    elif style == "auto":
        fn_text = citation_formatter.format_auto_footnote(bib, page_str)
    else:
        fn_text = citation_formatter.format_lishi_footnote(bib, page_str)
    bib_entry = citation_formatter.format_auto_bibliography(bib)
    return {
        "formatted_cite": fn_text,
        "bib_entry": bib_entry,
        "pdf_page": pdf_page,
        "doc_title": bib.get("title") or "",
        "is_chinese": citation_formatter.is_chinese_bib(bib),
    }


def get_footnote_source(manuscript_id: str, fn_id: str) -> Optional[Dict[str, Any]]:
    """Return full source scan metadata + bilingual original/translation for 1-second footnote tracing (single or composite)."""
    ms = get_manuscript(manuscript_id)
    if not ms:
        return None
    meta = (ms.get("footnotes") or {}).get(fn_id) or {}
    rendered = next((f for f in (ms.get("rendered_footnotes") or []) if f["id"] == fn_id), None)

    raw_sources = meta.get("sources") if isinstance(meta.get("sources"), list) else []
    if raw_sources:
        resolved_list = [_resolve_single_source_entry(s) for s in raw_sources if isinstance(s, dict)]
        # Prefer first source with a real library file as default active view
        primary = next((s for s in resolved_list if s.get("has_source")), resolved_list[0] if resolved_list else None)
        base = {
            "fn_id": fn_id,
            "number": rendered["number"] if rendered else 0,
            "formatted_text": rendered["formatted_text"] if rendered else (meta.get("custom_text") or ""),
            "custom_text": meta.get("custom_text") or "",
            "cite_form": rendered.get("cite_form", "composite") if rendered else "composite",
            "quote_excerpt": meta.get("quote_excerpt") or "",
            "sources": resolved_list,
        }
        if primary:
            base.update({
                "has_source": primary["has_source"],
                "doc_id": primary["doc_id"],
                "doc_title": primary["doc_title"],
                "page_number": primary["page_number"],
                "pdf_page": primary["pdf_page"],
                "original": primary["original"],
                "translation": primary["translation"],
                "user_note": primary["user_note"],
                "file_url": primary["file_url"],
                "is_pdf": primary["is_pdf"],
                "is_image": primary["is_image"],
            })
        else:
            base.update({"has_source": False, "doc_id": "", "doc_title": "", "page_number": "", "pdf_page": None, "original": "", "translation": "", "user_note": "", "file_url": "", "is_pdf": False, "is_image": False})
        return base

    doc_id = (meta.get("doc_id") or "").strip()
    page_number = str(meta.get("page_number") or "").strip()
    segment_id = str(meta.get("segment_id") or "").strip()
    meta_pdf_page: Optional[int] = None
    if meta.get("pdf_page") is not None and str(meta.get("pdf_page")).strip().isdigit():
        meta_pdf_page = int(str(meta.get("pdf_page")).strip())

    # Backfill page_number from quote_excerpt or formatted_text if missing on older footnotes
    if not page_number:
        page_number = _extract_page_from_text(meta.get("quote_excerpt") or "") or _extract_page_from_text(
            rendered["formatted_text"] if rendered else ""
        )

    result: Dict[str, Any] = {
        "fn_id": fn_id,
        "number": rendered["number"] if rendered else 0,
        "formatted_text": rendered["formatted_text"] if rendered else (meta.get("custom_text") or ""),
        "custom_text": meta.get("custom_text") or "",
        "cite_form": rendered.get("cite_form", "custom") if rendered else "custom",
        "quote_excerpt": meta.get("quote_excerpt") or "",
        "has_source": False,
        "doc_id": doc_id,
        "doc_title": meta.get("doc_title") or "",
        "page_number": page_number,
        "pdf_page": meta_pdf_page,
        "segment_id": segment_id,
        "original": "",
        "translation": "",
        "user_note": "",
        "file_url": "",
        "is_pdf": False,
        "is_image": False,
    }

    if not doc_id:
        return result

    doc = storage.get_document(doc_id)
    if not doc:
        return result

    bib = citation_formatter.normalize_bib(doc.get("bib"), doc)
    target_pdf = meta_pdf_page
    if page_number:
        calc_pdf = citation_formatter.citation_page_to_pdf_page(page_number, bib)
        if calc_pdf is not None:
            target_pdf = calc_pdf

    seg, seg_idx = _find_matching_segment(doc, segment_id, page_number, target_pdf)
    mime = (doc.get("mime_type") or "").lower()
    fname = (doc.get("filename") or "").lower()
    has_file = bool(doc.get("file_path") and os.path.exists(doc["file_path"]))
    is_pdf = ("pdf" in mime) or fname.endswith(".pdf")
    is_image = mime.startswith("image/") or fname.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"))

    result["has_source"] = True
    result["doc_title"] = bib.get("title") or doc.get("title") or doc.get("filename") or ""
    result["filename"] = doc.get("filename") or ""
    result["file_url"] = f"/api/documents/{doc_id}/file" if has_file else ""
    result["is_pdf"] = bool(has_file and is_pdf)
    result["is_image"] = bool(has_file and is_image)
    result["segment_index"] = seg_idx

    seg_pg, seg_pdf = ("", None)
    if seg:
        seg_pg, seg_pdf = _resolve_seg_pages(seg, seg_idx, bib)
        result["original"] = (seg.get("original") or seg.get("ocr_text") or "").strip()
        result["translation"] = (seg.get("translation") or "").strip()
        result["user_note"] = (seg.get("user_note") or "").strip()

    eff_pg = page_number or seg_pg
    eff_pdf = target_pdf or seg_pdf
    if eff_pdf is None and eff_pg:
        eff_pdf = citation_formatter.citation_page_to_pdf_page(eff_pg, bib)

    result["page_number"] = eff_pg
    result["pdf_page"] = eff_pdf
    return result


def _extract_quote_before_fn(html: str, fn_id: str) -> str:
    """Extract the quoted passage immediately preceding a footnote anchor in HTML."""
    pat = re.compile(
        r'<span\b[^>]*\bdata-fn-id=["\']' + re.escape(fn_id) + r'["\'][^>]*>.*?</span>',
        re.IGNORECASE | re.DOTALL,
    )
    m = pat.search(html)
    if not m:
        return ""
    before = html[: m.start()]
    # Check if inside a <blockquote>
    bq_open = before.rfind("<blockquote")
    bq_close = before.rfind("</blockquote>")
    if bq_open > bq_close:
        inner = before[before.find(">", bq_open) + 1 :]
        return _TAG_STRIP_RE.sub("", inner).strip()

    plain_before = _TAG_STRIP_RE.sub("", before).strip()
    # Look for Chinese or English quotes right before footnote
    for q_pat in (r"“([^”]{2,400})”\s*$", r"「([^」]{2,400})」\s*$", r'"([^"]{4,400})"\s*$'):
        qm = re.search(q_pat, plain_before)
        if qm:
            return qm.group(1).strip()
    return ""


def _best_substring_similarity(needle: str, haystack: str) -> Tuple[float, str]:
    """Compute best matching substring similarity (0..1) and return matched snippet."""
    if not needle or not haystack:
        return 0.0, ""
    if needle in haystack:
        return 1.0, needle
    n_norm = _PUNCT_WS_RE.sub("", needle).lower()
    h_norm = _PUNCT_WS_RE.sub("", haystack).lower()
    if n_norm and n_norm in h_norm:
        return 0.99, needle

    # Sliding window via SequenceMatcher on best matching block
    sm = difflib.SequenceMatcher(None, needle, haystack)
    match = sm.find_longest_match(0, len(needle), 0, len(haystack))
    if match.size == 0:
        return 0.0, ""
    start = max(0, match.b - match.a)
    end = min(len(haystack), start + len(needle) + 12)
    window = haystack[start:end].strip()
    ratio = difflib.SequenceMatcher(None, needle, window).ratio()
    return round(ratio, 3), window


def verify_manuscript_quotes(manuscript_id: str) -> Optional[Dict[str, Any]]:
    """
    Deterministic, zero-hallucination verbatim quote verification across the entire manuscript.
    Compares each footnote's quoted text against Layer 1 original OCR & translation.
    """
    ms = get_manuscript(manuscript_id)
    if not ms:
        return None

    sections_map = {s["id"]: s for s in (ms.get("sections") or [])}
    footnotes_map = ms.get("footnotes") or {}
    doc_cache: Dict[str, Optional[Dict[str, Any]]] = {}

    items: List[Dict[str, Any]] = []
    counts = {"total": 0, "exact": 0, "minor_diff": 0, "mismatch": 0, "no_source": 0}

    for fn in ms.get("rendered_footnotes") or []:
        counts["total"] += 1
        fid = fn["id"]
        sec = sections_map.get(fn.get("section_id") or "")
        html = (sec.get("content_html") or "") if sec else ""
        meta = footnotes_map.get(fid) or {}
        doc_id = (fn.get("doc_id") or "").strip()

        quoted = _extract_quote_before_fn(html, fid) or (meta.get("quote_excerpt") or "").strip()

        if not doc_id:
            counts["no_source"] += 1
            items.append(
                {
                    "number": fn["number"],
                    "fn_id": fid,
                    "section_title": fn.get("section_title") or "",
                    "doc_title": fn.get("doc_title") or "自定义脚注",
                    "page_number": fn.get("page_number") or "",
                    "status": "no_source",
                    "quoted_text": quoted,
                    "source_snippet": "",
                    "similarity": 0.0,
                    "note": "未绑定库内文献（自定义脚注）",
                }
            )
            continue

        if doc_id not in doc_cache:
            doc_cache[doc_id] = storage.get_document(doc_id)
        doc = doc_cache[doc_id]
        if not doc:
            counts["no_source"] += 1
            items.append(
                {
                    "number": fn["number"],
                    "fn_id": fid,
                    "section_title": fn.get("section_title") or "",
                    "doc_title": fn.get("doc_title") or "",
                    "page_number": fn.get("page_number") or "",
                    "status": "no_source",
                    "quoted_text": quoted,
                    "source_snippet": "",
                    "similarity": 0.0,
                    "note": "关联文献已不存在",
                }
            )
            continue

        seg, _ = _find_matching_segment(doc, fn.get("segment_id") or "", fn.get("page_number") or "")
        orig = (seg.get("original") or seg.get("ocr_text") or "").strip() if seg else ""
        trans = (seg.get("translation") or "").strip() if seg else ""

        if not quoted:
            counts["no_source"] += 1
            items.append(
                {
                    "number": fn["number"],
                    "fn_id": fid,
                    "section_title": fn.get("section_title") or "",
                    "doc_title": fn.get("doc_title") or doc.get("title") or "",
                    "page_number": fn.get("page_number") or "",
                    "status": "no_source",
                    "quoted_text": "",
                    "source_snippet": (trans or orig)[:120],
                    "similarity": 0.0,
                    "note": "仅引用文献（脚注前未检测到直接引号或块级引文）",
                }
            )
            continue

        sim_o, snip_o = _best_substring_similarity(quoted, orig)
        sim_t, snip_t = _best_substring_similarity(quoted, trans)
        if sim_o >= sim_t:
            best_sim, best_snip, matched_field = sim_o, snip_o, "原文"
        else:
            best_sim, best_snip, matched_field = sim_t, snip_t, "译文"

        if best_sim >= 1.0:
            status = "exact"
            note = f"与{matched_field}逐字完全一致"
            counts["exact"] += 1
        elif best_sim >= 0.85:
            status = "minor_diff"
            note = f"与{matched_field}存在细微字词或标点差异（相似度 {int(best_sim * 100)}%）"
            counts["minor_diff"] += 1
        else:
            status = "mismatch"
            note = f"与该页原文/译文差异较大（相似度 {int(best_sim * 100)}%），请点击脚注核对原件"
            counts["mismatch"] += 1

        items.append(
            {
                "number": fn["number"],
                "fn_id": fid,
                "section_title": fn.get("section_title") or "",
                "doc_title": fn.get("doc_title") or doc.get("title") or "",
                "page_number": fn.get("page_number") or "",
                "status": status,
                "quoted_text": quoted,
                "source_snippet": best_snip or (trans or orig)[:160],
                "similarity": best_sim,
                "note": note,
            }
        )

    return {"summary": counts, "items": items}


# ---------------- Academic Phrasebank (表达语料库) ----------------
PHRASE_CATEGORIES = {
    "intro": "引言与立意",
    "review": "文献评述",
    "analysis": "史料分析",
    "transition": "转折与限定",
    "conclusion": "结论与延伸",
}


def list_phrases(project_id: str = "", category: str = "", query: str = "") -> List[Dict[str, Any]]:
    init_manuscript_tables()
    scope_pid = (project_id or "").strip()
    is_all = scope_pid in ("__ALL__", "all", "*")
    conn = storage.get_conn()
    try:
        if is_all:
            sql = """
                SELECT ap.*, COALESCE(p.name, '') AS project_name
                FROM academic_phrases ap
                LEFT JOIN projects p ON p.id = ap.project_id
                WHERE 1=1
            """
            params: List[Any] = []
        else:
            sql = """
                SELECT ap.*, COALESCE(p.name, '') AS project_name
                FROM academic_phrases ap
                LEFT JOIN projects p ON p.id = ap.project_id
                WHERE (ap.project_id = '' OR ap.project_id = ?)
            """
            params = [scope_pid]
        if category and category in PHRASE_CATEGORIES:
            sql += " AND ap.category = ?"
            params.append(category)
        sql += " ORDER BY ap.created_at DESC LIMIT 300"
        rows = conn.execute(sql, tuple(params)).fetchall()
        out = [dict(r) for r in rows]
    finally:
        conn.close()
    q = (query or "").strip().lower()
    if q:
        out = [
            p for p in out
            if q in (p.get("text") or "").lower() or q in (p.get("note") or "").lower()
        ]
    return out


def create_phrase(
    text: str,
    project_id: str = "",
    category: str = "analysis",
    lang: str = "",
    note: str = "",
    source_doc_id: str = "",
) -> Dict[str, Any]:
    init_manuscript_tables()
    clean_text = (text or "").strip()
    if not clean_text:
        raise ValueError("语料内容不能为空")
    pid = "phr_" + uuid.uuid4().hex[:12]
    cat = category if category in PHRASE_CATEGORIES else "analysis"
    detected_lang = (lang or "").strip().lower()
    if detected_lang not in ("zh", "en", "other"):
        detected_lang = "zh" if _CJK_CHAR_RE.search(clean_text) else "en"
    now = _now()
    conn = storage.get_conn()
    try:
        conn.execute(
            """
            INSERT INTO academic_phrases (id, project_id, category, lang, text, note, source_doc_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (pid, (project_id or "").strip(), cat, detected_lang, clean_text, (note or "").strip(), (source_doc_id or "").strip(), now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM academic_phrases WHERE id = ?", (pid,)).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


def delete_phrase(phrase_id: str) -> bool:
    init_manuscript_tables()
    conn = storage.get_conn()
    try:
        cur = conn.execute("DELETE FROM academic_phrases WHERE id = ?", (phrase_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()
