"""External bibliography unified importers (100% stdlib, read-only safe):
- Zotero local SQLite read-only direct reader (~/Zotero/zotero.sqlite)
- EndNote XML (.xml)
- EndNote Tagged (.enw)
- RIS (.ris) — compatible with EndNote, NoteExpress, CNKI, VIP, JSTOR, WoS
- BibTeX (.bib)
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tempfile
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import storage

_MAX_IMPORT_TEXT_BYTES = 15 * 1024 * 1024  # 15 MB safety guard


def _clean_space(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def _extract_year(raw: str) -> str:
    m = re.search(r"(1[0-9]{3}|20[0-9]{2})", str(raw or ""))
    return m.group(1) if m else ""


def _map_category(raw_type: str) -> str:
    t = (raw_type or "").strip().lower()
    if any(k in t for k in ("journal", "jour", "article", "periodical", "magazine", "news")):
        return "article"
    if any(k in t for k in ("chapter", "chap", "incollection", "inproceedings", "booksection", "conference")):
        return "chapter"
    if any(k in t for k in ("thesis", "diss", "phd", "master")):
        return "thesis"
    if any(k in t for k in ("manuscript", "archive", "arch", "letter", "document", "unpb", "pamphlet")):
        return "archive"
    if any(k in t for k in ("web", "elec", "blog", "online")):
        return "web"
    return "book"


def _normalize_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    title = _clean_space(str(rec.get("title") or ""))
    authors = _clean_space(str(rec.get("authors") or ""))
    year = _extract_year(rec.get("year") or "")
    cat = _map_category(str(rec.get("category") or rec.get("raw_type") or "book"))
    tags = [t.strip() for t in (rec.get("tags") or []) if str(t).strip()]
    return {
        "title": title or "未命名文献",
        "authors": authors,
        "category": cat,
        "container_title": _clean_space(str(rec.get("container_title") or "")),
        "publisher": _clean_space(str(rec.get("publisher") or "")),
        "place": _clean_space(str(rec.get("place") or "")),
        "year": year,
        "volume": _clean_space(str(rec.get("volume") or "")),
        "issue": _clean_space(str(rec.get("issue") or "")),
        "pages": _clean_space(str(rec.get("pages") or "")),
        "isbn": _clean_space(str(rec.get("isbn") or "")),
        "doi": _clean_space(str(rec.get("doi") or "")),
        "url": _clean_space(str(rec.get("url") or "")),
        "abstract": (rec.get("abstract") or "").strip()[:5000],
        "tags": tags[:20],
        "pdf_path": _clean_space(str(rec.get("pdf_path") or "")),
        "source_format": str(rec.get("source_format") or ""),
    }


# ── 1. RIS Parser (.ris) ─────────────────────────────────────────────────────
def parse_ris(text: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    cur: Dict[str, Any] = {}
    authors: List[str] = []
    tags: List[str] = []
    sp = ""
    ep = ""

    def _flush() -> None:
        nonlocal cur, authors, tags, sp, ep
        if cur.get("title") or authors:
            if authors:
                cur["authors"] = "; ".join(authors)
            if tags:
                cur["tags"] = tags
            if sp and ep and not cur.get("pages"):
                cur["pages"] = f"{sp}-{ep}"
            elif sp and not cur.get("pages"):
                cur["pages"] = sp
            cur["source_format"] = "ris"
            records.append(_normalize_record(cur))
        cur, authors, tags, sp, ep = {}, [], [], "", ""

    for line in text.splitlines():
        m = re.match(r"^([A-Z0-9]{2})\s{1,2}-\s?(.*)$", line)
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            _flush()
            cur["raw_type"] = val
        elif tag == "ER":
            _flush()
        elif tag in ("TI", "T1"):
            if not cur.get("title"):
                cur["title"] = val
        elif tag in ("AU", "A1", "A2"):
            if val:
                authors.append(val)
        elif tag in ("JO", "JF", "T2", "JA", "BT"):
            if not cur.get("container_title"):
                cur["container_title"] = val
        elif tag in ("PY", "Y1", "DA"):
            if not cur.get("year"):
                cur["year"] = val
        elif tag == "PB":
            cur["publisher"] = val
        elif tag in ("CY", "PP"):
            cur["place"] = val
        elif tag == "VL":
            cur["volume"] = val
        elif tag in ("IS", "NV"):
            cur["issue"] = val
        elif tag == "SP":
            sp = val
        elif tag == "EP":
            ep = val
        elif tag == "SN":
            cur["isbn"] = val
        elif tag == "DO":
            cur["doi"] = val
        elif tag in ("UR", "L1"):
            if tag == "L1" and val.lower().endswith(".pdf"):
                cur["pdf_path"] = val
            elif not cur.get("url"):
                cur["url"] = val
        elif tag == "KW":
            if val:
                tags.append(val)
        elif tag in ("AB", "N1", "N2"):
            if val and not cur.get("abstract"):
                cur["abstract"] = val
    _flush()
    return records


# ── 2. EndNote Tagged Parser (.enw) ──────────────────────────────────────────
def parse_enw(text: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    cur: Dict[str, Any] = {}
    authors: List[str] = []
    tags: List[str] = []

    def _flush() -> None:
        nonlocal cur, authors, tags
        if cur.get("title") or authors:
            if authors:
                cur["authors"] = "; ".join(authors)
            if tags:
                cur["tags"] = tags
            cur["source_format"] = "enw"
            records.append(_normalize_record(cur))
        cur, authors, tags = {}, [], []

    for line in text.splitlines():
        s = line.strip()
        if not s:
            if cur:
                _flush()
            continue
        m = re.match(r"^%([A-Za-z0-9@>])\s+(.*)$", s)
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "0":
            if cur:
                _flush()
            cur["raw_type"] = val
        elif tag == "T":
            cur["title"] = val
        elif tag == "A":
            authors.append(val)
        elif tag in ("J", "B"):
            if not cur.get("container_title"):
                cur["container_title"] = val
        elif tag == "D":
            cur["year"] = val
        elif tag == "I":
            cur["publisher"] = val
        elif tag == "C":
            cur["place"] = val
        elif tag == "V":
            cur["volume"] = val
        elif tag == "N":
            cur["issue"] = val
        elif tag == "P":
            cur["pages"] = val
        elif tag == "@":
            cur["isbn"] = val
        elif tag == "R":
            cur["doi"] = val
        elif tag == "U":
            cur["url"] = val
        elif tag == ">":
            cur["pdf_path"] = val
        elif tag == "K":
            tags.extend([x.strip() for x in re.split(r"[;,；，]", val) if x.strip()])
        elif tag == "X":
            cur["abstract"] = val
    _flush()
    return records


# ── 3. EndNote XML Parser (.xml) ─────────────────────────────────────────────
def _xml_text(el: Optional[ET.Element]) -> str:
    if el is None:
        return ""
    return _clean_space("".join(el.itertext()))


def parse_endnote_xml(text: str) -> List[Dict[str, Any]]:
    if "<!ENTITY" in text.upper():
        raise ValueError("出于安全限制，拒绝解析包含外部实体声明（<!ENTITY>）的 XML 文件")
    root = ET.fromstring(text)
    records: List[Dict[str, Any]] = []
    for rec_el in root.findall(".//record"):
        raw_type = ""
        rt = rec_el.find("ref-type")
        if rt is not None:
            raw_type = rt.attrib.get("name", "") or _xml_text(rt)
        title = _xml_text(rec_el.find(".//titles/title"))
        container = _xml_text(rec_el.find(".//titles/secondary-title")) or _xml_text(rec_el.find(".//periodical/full-title"))
        authors = [_xml_text(a) for a in rec_el.findall(".//contributors/authors/author") if _xml_text(a)]
        year = _xml_text(rec_el.find(".//dates/year"))
        publisher = _xml_text(rec_el.find("publisher"))
        place = _xml_text(rec_el.find("pub-location"))
        volume = _xml_text(rec_el.find("volume"))
        issue = _xml_text(rec_el.find("number"))
        pages = _xml_text(rec_el.find("pages"))
        isbn = _xml_text(rec_el.find("isbn"))
        doi = _xml_text(rec_el.find("electronic-resource-num"))
        abstract = _xml_text(rec_el.find("abstract"))
        tags = [_xml_text(k) for k in rec_el.findall(".//keywords/keyword") if _xml_text(k)]
        pdf_url = _xml_text(rec_el.find(".//urls/pdf-urls/url"))
        web_url = _xml_text(rec_el.find(".//urls/web-urls/url"))
        if title or authors:
            records.append(
                _normalize_record({
                    "raw_type": raw_type,
                    "title": title,
                    "authors": "; ".join(authors),
                    "container_title": container,
                    "publisher": publisher,
                    "place": place,
                    "year": year,
                    "volume": volume,
                    "issue": issue,
                    "pages": pages,
                    "isbn": isbn,
                    "doi": doi,
                    "url": web_url,
                    "pdf_path": pdf_url,
                    "abstract": abstract,
                    "tags": tags,
                    "source_format": "endnote_xml",
                })
            )
    return records


# ── 4. BibTeX Parser (.bib) ──────────────────────────────────────────────────
def _strip_bibtex_braces(val: str) -> str:
    s = val.strip().rstrip(",").strip()
    if (s.startswith("{") and s.endswith("}")) or (s.startswith('"') and s.endswith('"')):
        s = s[1:-1]
    s = re.sub(r"[{}]", "", s)
    return _clean_space(s)


def parse_bibtex(text: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    i = 0
    n = len(text)
    while i < n:
        at = text.find("@", i)
        if at == -1:
            break
        m = re.match(r"@([A-Za-z]+)\s*[\{\(]", text[at:])
        if not m:
            i = at + 1
            continue
        entry_type = m.group(1).lower()
        open_idx = at + m.end() - 1
        open_ch = text[open_idx]
        close_ch = "}" if open_ch == "{" else ")"
        depth = 1
        j = open_idx + 1
        while j < n and depth > 0:
            if text[j] == open_ch:
                depth += 1
            elif text[j] == close_ch:
                depth -= 1
            j += 1
        body = text[open_idx + 1 : j - 1]
        i = j
        if entry_type in ("comment", "preamble", "string"):
            continue
        # Strip citation key up to first comma
        comma = body.find(",")
        if comma == -1:
            continue
        fields_str = body[comma + 1 :]
        fields: Dict[str, str] = {}
        pos = 0
        fn = len(fields_str)
        while pos < fn:
            fm = re.match(r"\s*([A-Za-z0-9_-]+)\s*=\s*", fields_str[pos:])
            if not fm:
                pos += 1
                continue
            key = fm.group(1).lower()
            vpos = pos + fm.end()
            if vpos >= fn:
                break
            if fields_str[vpos] == "{":
                d = 1
                k = vpos + 1
                while k < fn and d > 0:
                    if fields_str[k] == "{":
                        d += 1
                    elif fields_str[k] == "}":
                        d -= 1
                    k += 1
                val = fields_str[vpos:k]
                pos = k
            elif fields_str[vpos] == '"':
                k = vpos + 1
                while k < fn and not (fields_str[k] == '"' and fields_str[k - 1] != "\\"):
                    k += 1
                val = fields_str[vpos : k + 1]
                pos = k + 1
            else:
                k = fields_str.find(",", vpos)
                if k == -1:
                    k = fn
                val = fields_str[vpos:k]
                pos = k
            fields[key] = _strip_bibtex_braces(val)
            while pos < fn and fields_str[pos] in " ,\r\n\t":
                pos += 1

        if fields.get("title") or fields.get("author"):
            raw_authors = fields.get("author", "")
            authors = "; ".join([a.strip() for a in re.split(r"\s+and\s+", raw_authors) if a.strip()])
            kws = [k.strip() for k in re.split(r"[;,；，]", fields.get("keywords", "")) if k.strip()]
            records.append(
                _normalize_record({
                    "raw_type": entry_type,
                    "title": fields.get("title", ""),
                    "authors": authors,
                    "container_title": fields.get("journal") or fields.get("booktitle") or "",
                    "publisher": fields.get("publisher") or fields.get("school") or "",
                    "place": fields.get("address") or "",
                    "year": fields.get("year") or "",
                    "volume": fields.get("volume") or "",
                    "issue": fields.get("number") or "",
                    "pages": fields.get("pages") or "",
                    "isbn": fields.get("isbn") or fields.get("issn") or "",
                    "doi": fields.get("doi") or "",
                    "url": fields.get("url") or "",
                    "abstract": fields.get("abstract") or "",
                    "tags": kws,
                    "source_format": "bibtex",
                })
            )
    return records


def parse_bib_text(text: str, filename: str = "") -> Tuple[str, List[Dict[str, Any]]]:
    """Auto-detect format (.xml / .enw / .ris / .bib) and parse into normalized records."""
    if len(text.encode("utf-8", errors="ignore")) > _MAX_IMPORT_TEXT_BYTES:
        raise ValueError("导入文件超过 15 MB 上限")
    ext = Path(filename).suffix.lower() if filename else ""
    sample = text.lstrip()[:400]

    if ext == ".xml" or sample.startswith("<?xml") or "<xml>" in sample.lower() or "<records>" in sample.lower():
        return "endnote_xml", parse_endnote_xml(text)
    if ext == ".bib" or re.search(r"@(?:book|article|incollection|inproceedings|phdthesis|misc|mastersthesis)\s*[\{\(]", sample, re.I):
        return "bibtex", parse_bibtex(text)
    if ext == ".enw" or re.search(r"^%0\s+", sample, re.M):
        return "enw", parse_enw(text)
    if ext == ".ris" or re.search(r"^TY\s{1,2}-\s*", sample, re.M):
        return "ris", parse_ris(text)

    # Fallback heuristic across all parsers
    for fmt, fn in (("ris", parse_ris), ("bibtex", parse_bibtex), ("enw", parse_enw)):
        recs = fn(text)
        if recs:
            return fmt, recs
    raise ValueError("未能识别题录格式，请确认文件为 EndNote XML (.xml)、.enw、RIS (.ris) 或 BibTeX (.bib)")


# ── 5. Zotero Local SQLite Read-Only Direct Reader ───────────────────────────
def detect_zotero_db(custom_path: str = "") -> Optional[Path]:
    if custom_path:
        p = Path(custom_path).expanduser().resolve()
        if p.is_file() and p.suffix.lower() in (".sqlite", ".db"):
            return p
        return None
    candidates = [
        Path.home() / "Zotero" / "zotero.sqlite",
        Path.home() / "Documents" / "Zotero" / "zotero.sqlite",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _open_zotero_readonly_copy(db_path: Path) -> Tuple[sqlite3.Connection, Path]:
    """Copy zotero.sqlite to a temp file and open strictly read-only so Zotero desktop is never locked or modified."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="doculab_zot_"))
    snap = tmp_dir / "zotero_ro.sqlite"
    shutil.copy2(db_path, snap)
    for sidecar in ("-wal", "-shm"):
        sc = Path(str(db_path) + sidecar)
        if sc.is_file():
            try:
                shutil.copy2(sc, Path(str(snap) + sidecar))
            except OSError:
                pass
    uri = f"file:{urllib.parse.quote(str(snap))}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn, tmp_dir


def probe_zotero(custom_path: str = "") -> Dict[str, Any]:
    db_path = detect_zotero_db(custom_path)
    if not db_path:
        return {
            "found": False,
            "db_path": custom_path or str(Path.home() / "Zotero" / "zotero.sqlite"),
            "collections": [],
            "total_items": 0,
        }
    conn, tmp_dir = _open_zotero_readonly_copy(db_path)
    try:
        total_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM items i
            JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
            WHERE it.typeName NOT IN ('attachment', 'note', 'annotation')
              AND i.itemID NOT IN (SELECT itemID FROM deletedItems)
            """
        ).fetchone()
        col_rows = conn.execute(
            """
            SELECT c.collectionID, c.collectionName, c.parentCollectionID,
                   COUNT(ci.itemID) AS item_count
            FROM collections c
            LEFT JOIN collectionItems ci ON ci.collectionID = c.collectionID
            GROUP BY c.collectionID
            ORDER BY c.collectionName COLLATE NOCASE ASC
            """
        ).fetchall()
        collections = [
            {
                "id": int(r["collectionID"]),
                "name": str(r["collectionName"] or ""),
                "parent_id": r["parentCollectionID"],
                "item_count": int(r["item_count"] or 0),
            }
            for r in col_rows
        ]
        return {
            "found": True,
            "db_path": str(db_path),
            "total_items": int(total_row["cnt"] if total_row else 0),
            "collections": collections,
        }
    finally:
        conn.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def read_zotero_items(
    custom_path: str = "",
    collection_id: Optional[int] = None,
    limit: int = 500,
) -> List[Dict[str, Any]]:
    db_path = detect_zotero_db(custom_path)
    if not db_path:
        raise FileNotFoundError("未找到本机 Zotero 数据库（zotero.sqlite）")
    zotero_storage_dir = db_path.parent / "storage"
    conn, tmp_dir = _open_zotero_readonly_copy(db_path)
    try:
        if collection_id is not None:
            rows = conn.execute(
                """
                SELECT i.itemID, it.typeName
                FROM items i
                JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
                JOIN collectionItems ci ON ci.itemID = i.itemID
                WHERE ci.collectionID = ?
                  AND it.typeName NOT IN ('attachment', 'note', 'annotation')
                  AND i.itemID NOT IN (SELECT itemID FROM deletedItems)
                ORDER BY i.dateModified DESC
                LIMIT ?
                """,
                (int(collection_id), int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT i.itemID, it.typeName
                FROM items i
                JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
                WHERE it.typeName NOT IN ('attachment', 'note', 'annotation')
                  AND i.itemID NOT IN (SELECT itemID FROM deletedItems)
                ORDER BY i.dateModified DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()

        out: List[Dict[str, Any]] = []
        for r in rows:
            iid = int(r["itemID"])
            f_rows = conn.execute(
                """
                SELECT f.fieldName, v.value
                FROM itemData d
                JOIN fields f ON f.fieldID = d.fieldID
                JOIN itemDataValues v ON v.valueID = d.valueID
                WHERE d.itemID = ?
                """,
                (iid,),
            ).fetchall()
            fmap = {str(fr["fieldName"]): str(fr["value"] or "") for fr in f_rows}

            c_rows = conn.execute(
                """
                SELECT c.firstName, c.lastName
                FROM itemCreators ic
                JOIN creators c ON c.creatorID = ic.creatorID
                WHERE ic.itemID = ?
                ORDER BY ic.orderIndex ASC
                """,
                (iid,),
            ).fetchall()
            authors = []
            for cr in c_rows:
                fn = (cr["firstName"] or "").strip()
                ln = (cr["lastName"] or "").strip()
                if fn and ln:
                    authors.append(f"{ln}, {fn}")
                elif ln or fn:
                    authors.append(ln or fn)

            t_rows = conn.execute(
                """
                SELECT t.name FROM itemTags itg
                JOIN tags t ON t.tagID = itg.tagID
                WHERE itg.itemID = ?
                """,
                (iid,),
            ).fetchall()
            tags = [str(tr["name"]) for tr in t_rows if tr["name"]]

            # Resolve local PDF attachment if available
            pdf_path = ""
            try:
                att = conn.execute(
                    """
                    SELECT ai.path, i2.key
                    FROM itemAttachments ai
                    JOIN items i2 ON i2.itemID = ai.itemID
                    WHERE ai.parentItemID = ? AND (ai.contentType = 'application/pdf' OR LOWER(COALESCE(ai.path, '')) LIKE '%.pdf')
                    LIMIT 1
                    """,
                    (iid,),
                ).fetchone()
                if att and att["path"]:
                    raw_p = str(att["path"])
                    if raw_p.startswith("storage:") and att["key"]:
                        cand = zotero_storage_dir / str(att["key"]) / raw_p[len("storage:") :]
                        pdf_path = str(cand)
                    else:
                        pdf_path = raw_p
            except Exception:
                pass

            out.append(
                _normalize_record({
                    "raw_type": r["typeName"],
                    "title": fmap.get("title", ""),
                    "authors": "; ".join(authors),
                    "container_title": fmap.get("publicationTitle") or fmap.get("bookTitle") or "",
                    "publisher": fmap.get("publisher") or fmap.get("university") or "",
                    "place": fmap.get("place") or "",
                    "year": fmap.get("date") or "",
                    "volume": fmap.get("volume") or "",
                    "issue": fmap.get("issue") or "",
                    "pages": fmap.get("pages") or "",
                    "isbn": fmap.get("ISBN") or fmap.get("ISSN") or "",
                    "doi": fmap.get("DOI") or "",
                    "url": fmap.get("url") or "",
                    "abstract": fmap.get("abstractNote") or "",
                    "tags": tags,
                    "pdf_path": pdf_path,
                    "source_format": "zotero",
                })
            )
        return out
    finally:
        conn.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


_MAX_PDF_IMPORT_BYTES = 250 * 1024 * 1024  # 250 MB safety cap per PDF


def _resolve_local_pdf_path(raw_path: str) -> Optional[Path]:
    """Resolve a local PDF path from Zotero/EndNote/RIS metadata safely without touching non-PDF files."""
    s = (raw_path or "").strip()
    if not s:
        return None
    if s.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(s)
        s = urllib.parse.unquote(parsed.path or "")
        # Handle Windows file:///C:/... form
        if len(s) >= 3 and s[0] == "/" and s[2] == ":":
            s = s[1:]
    try:
        p = Path(s).expanduser().resolve()
        if not p.is_file() or p.suffix.lower() != ".pdf":
            return None
        size = p.stat().st_size
        if size <= 0 or size > _MAX_PDF_IMPORT_BYTES:
            return None
        return p
    except OSError:
        return None


def _copy_pdf_to_uploads(src_pdf: Path) -> Tuple[str, str]:
    """Copy an existing local PDF into DocuLab's isolated UPLOADS_DIR (read-only on source)."""
    storage.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    orig_name = src_pdf.name
    safe_stem = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", src_pdf.stem).strip(" ._")[:80] or "imported"
    rel_name = f"{uuid.uuid4().hex[:8]}_{safe_stem}.pdf"
    dst = storage.UPLOADS_DIR / rel_name
    shutil.copy2(src_pdf, dst)
    return rel_name, orig_name


# ── 6. Deduplicated Import into DocuLab Project ──────────────────────────────
def import_bib_records(
    project_id: str,
    records: List[Dict[str, Any]],
    folder_name: str = "",
    import_pdfs: bool = False,
) -> Dict[str, Any]:
    if not storage.get_project(project_id):
        raise ValueError("目标项目不存在")

    existing_docs = storage.list_documents(project_id)
    seen_keys = set()
    for d in existing_docs:
        bib = d.get("bib") if isinstance(d.get("bib"), dict) else {}
        t_norm = _clean_space(d.get("title") or bib.get("title") or "").lower()
        y_norm = _extract_year(bib.get("year") or "")
        if t_norm:
            seen_keys.add((t_norm, y_norm))
        doi_norm = _clean_space(bib.get("doi") or "").lower()
        if doi_norm:
            seen_keys.add(("doi", doi_norm))

    imported = 0
    skipped = 0
    pdfs_imported = 0
    pdfs_missing = 0
    created_ids: List[str] = []
    clean_folder = folder_name.strip().strip("/")
    if clean_folder:
        try:
            storage.create_project_folder(project_id, clean_folder)
        except Exception:
            pass

    for raw in records:
        rec = _normalize_record(raw)
        t_key = (rec["title"].lower(), rec["year"])
        d_key = ("doi", rec["doi"].lower()) if rec["doi"] else None
        if t_key in seen_keys or (d_key and d_key in seen_keys):
            skipped += 1
            continue

        bib_obj = {
            "category": rec["category"],
            "title": rec["title"],
            "authors": rec["authors"],
            "container_title": rec["container_title"],
            "publisher": rec["publisher"],
            "place": rec["place"],
            "year": rec["year"],
            "volume": rec["volume"],
            "issue": rec["issue"],
            "pages": rec["pages"],
            "isbn": rec["isbn"],
            "doi": rec["doi"],
            "url": rec["url"],
        }
        notes_parts = []
        if rec["abstract"]:
            notes_parts.append(rec["abstract"])

        file_relpath = ""
        filename = f"{rec['title'][:60]}.bib"
        mime_type = ""
        doc_type = "bib_entry"

        if import_pdfs and rec["pdf_path"]:
            resolved_pdf = _resolve_local_pdf_path(rec["pdf_path"])
            if resolved_pdf is not None:
                try:
                    file_relpath, filename = _copy_pdf_to_uploads(resolved_pdf)
                    mime_type = "application/pdf"
                    doc_type = "pdf"
                    pdfs_imported += 1
                except OSError:
                    pdfs_missing += 1
                    notes_parts.append(f"本地附件路径：{rec['pdf_path']}")
            else:
                pdfs_missing += 1
                notes_parts.append(f"本地附件路径（未找到或超限）：{rec['pdf_path']}")
        elif rec["pdf_path"]:
            notes_parts.append(f"本地附件路径：{rec['pdf_path']}")

        doc = storage.create_document({
            "project_id": project_id,
            "title": rec["title"],
            "filename": filename,
            "file_relpath": file_relpath,
            "mime_type": mime_type,
            "doc_type": doc_type,
            "notes": "\n\n".join(notes_parts),
            "bib": bib_obj,
        })
        if clean_folder:
            storage.update_document(doc["id"], {"custom_folder": clean_folder})
        created_ids.append(doc["id"])
        seen_keys.add(t_key)
        if d_key:
            seen_keys.add(d_key)
        imported += 1

    return {
        "ok": True,
        "imported": imported,
        "skipped_duplicates": skipped,
        "pdfs_imported": pdfs_imported,
        "pdfs_missing": pdfs_missing,
        "total_input": len(records),
        "created_ids": created_ids,
    }
