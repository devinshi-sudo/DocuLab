"""
DocuLab v3.2 — Zero-Plugin Academic Bibliography Lookup & Citation Formatter.
- Free open bibliographic lookup via Crossref (DOI / articles / books) & Open Library (ISBN / books)
- Deterministic formatting for:
    1. 《历史研究》中文注释体 (lishi): Footnote & Bibliography
    2. Chicago Manual of Style, 17th Edition (chicago): Notes & Bibliography
"""

import json
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from core import llm_client


def _clean(val: Any) -> str:
    return str(val or "").strip()


def _is_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


_WESTERN_PARTICLES = {
    "von", "van", "de", "del", "della", "di", "da", "du", "la", "le", "les",
    "des", "den", "der", "ter", "ten", "st.", "st", "el", "al", "bin", "ibn",
}
_WESTERN_SUFFIXES = {"jr.", "jr", "sr.", "sr", "ii", "iii", "iv", "v", "phd", "md"}


def is_chinese_bib(bib: Dict[str, Any]) -> bool:
    """Detect whether a bibliography entry is a Chinese-language publication."""
    if not isinstance(bib, dict):
        return False
    fields = (
        bib.get("title"),
        bib.get("container_title"),
        bib.get("journal"),
        bib.get("publisher"),
        bib.get("authors"),
        bib.get("author"),
        bib.get("archive_ref"),
        bib.get("archive_info"),
    )
    sample = " ".join(_clean(x) for x in fields if _clean(x))
    return _is_cjk(sample)


def _strip_editor_role(raw: str) -> Tuple[str, bool]:
    s = _clean(raw)
    if not s:
        return "", False
    is_ed = False
    if re.search(r"(?:^|\b)edited\s+by\s+", s, flags=re.I):
        s = re.sub(r"(?:^|\b)edited\s+by\s+", "", s, flags=re.I).strip()
        is_ed = True
    if re.search(r"(?:,\s*|\s+)\(?eds?\.?\)?\s*$", s, flags=re.I):
        s = re.sub(r"(?:,\s*|\s+)\(?eds?\.?\)?\s*$", "", s, flags=re.I).strip()
        is_ed = True
    return s.rstrip(",; "), is_ed


def _parse_single_western_name(name: str) -> Tuple[str, str, str]:
    """Return (given, family, suffix) for a Western personal name."""
    s = _clean(name)
    if not s or _is_cjk(s):
        return "", s, ""
    if "," in s:
        parts = [p.strip() for p in s.split(",") if p.strip()]
        if len(parts) == 2:
            # Could be "Last, First" or "First Last, Jr."
            if parts[1].lower() in _WESTERN_SUFFIXES:
                g, f, _ = _parse_single_western_name(parts[0])
                return g, f, parts[1]
            return parts[1], parts[0], ""
        if len(parts) >= 3:
            return parts[1], parts[0], ", ".join(parts[2:])
    tokens = s.split()
    if len(tokens) == 1:
        return "", tokens[0], ""
    suffix = ""
    if tokens[-1].lower() in _WESTERN_SUFFIXES and len(tokens) >= 3:
        suffix = tokens.pop()
    family_tokens = [tokens.pop()]
    while len(tokens) >= 2 and tokens[-1].lower() in _WESTERN_PARTICLES:
        family_tokens.insert(0, tokens.pop())
    return " ".join(tokens), " ".join(family_tokens), suffix


def _format_name_natural(name: str) -> str:
    g, f, suf = _parse_single_western_name(name)
    if not g:
        return f"{f}{', ' + suf if suf else ''}"
    return f"{g} {f}{', ' + suf if suf else ''}"


def _format_name_inverted(name: str) -> str:
    g, f, suf = _parse_single_western_name(name)
    if not g:
        return f"{f}{', ' + suf if suf else ''}"
    return f"{f}, {g}{', ' + suf if suf else ''}"


def _split_western_authors(raw: str) -> Tuple[List[str], bool]:
    """Split author string into individual names + editor flag."""
    cleaned, is_ed = _strip_editor_role(raw)
    if not cleaned:
        return [], is_ed
    if _is_cjk(cleaned):
        return [cleaned], is_ed
    # Semicolon-separated is unambiguous
    if ";" in cleaned:
        items = [x.strip() for x in cleaned.split(";") if x.strip()]
        return items, is_ed
    # Normalize " & " / ", and " / " and "
    if re.search(r"\s+(?:and|&)\s+", cleaned, flags=re.I):
        parts = re.split(r",?\s+(?:and|&)\s+", cleaned, flags=re.I)
        out: List[str] = []
        for idx, part in enumerate(parts):
            part = part.strip()
            if not part:
                continue
            if idx == 0 and "," in part:
                sub = [x.strip() for x in part.split(",") if x.strip()]
                # Distinguish "Last, First" (2 chunks where 1st has 1 token) vs "A B, C D"
                if len(sub) == 2 and len(sub[0].split()) == 1 and len(sub[1].split()) <= 2:
                    out.append(part)
                else:
                    out.extend(sub)
            else:
                out.append(part)
        return out, is_ed
    if "," in cleaned:
        sub = [x.strip() for x in cleaned.split(",") if x.strip()]
        # Single inverted author like "Hecht, Gabrielle" or "Böhme, Gernot"
        if len(sub) == 2 and (len(sub[0].split()) == 1 or (len(sub[0].split()) == 2 and sub[0].split()[0].lower() in _WESTERN_PARTICLES)):
            return [cleaned], is_ed
        # Single author with suffix like "Martin Luther King, Jr."
        if len(sub) == 2 and sub[1].lower() in _WESTERN_SUFFIXES:
            return [cleaned], is_ed
        return sub, is_ed
    return [cleaned], is_ed


def _format_chicago_authors_bib(raw: str) -> str:
    """Format authors strictly per Chicago Manual of Style 17th ed. (Bibliography, 14.76)."""
    names, is_ed = _split_western_authors(raw)
    if not names:
        return ""
    if _is_cjk(" ".join(names)):
        base = "、".join(names)
        return f"{base}，编" if is_ed else base
    ed_suffix = (", eds." if len(names) > 1 else ", ed.") if is_ed else ""
    if len(names) == 1:
        return _format_name_inverted(names[0]) + ed_suffix
    if len(names) == 2:
        return f"{_format_name_inverted(names[0])}, and {_format_name_natural(names[1])}{ed_suffix}"
    if len(names) <= 10:
        first = _format_name_inverted(names[0])
        middle = [_format_name_natural(n) for n in names[1:-1]]
        last = _format_name_natural(names[-1])
        return ", ".join([first] + middle) + f", and {last}{ed_suffix}"
    # 11 or more authors: list first 7, then "et al."
    first = _format_name_inverted(names[0])
    rest = [_format_name_natural(n) for n in names[1:7]]
    return ", ".join([first] + rest) + f", et al.{ed_suffix}"


def _format_chicago_authors_note(raw: str) -> str:
    """Format authors strictly per Chicago Manual of Style 17th ed. (Notes, 14.76)."""
    names, is_ed = _split_western_authors(raw)
    if not names:
        return ""
    if _is_cjk(" ".join(names)):
        base = "、".join(names)
        return f"{base}编" if is_ed else base
    ed_suffix = (", eds." if len(names) > 1 else ", ed.") if is_ed else ""
    if len(names) == 1:
        return _format_name_natural(names[0]) + ed_suffix
    if len(names) == 2:
        return f"{_format_name_natural(names[0])} and {_format_name_natural(names[1])}{ed_suffix}"
    if len(names) == 3:
        return f"{_format_name_natural(names[0])}, {_format_name_natural(names[1])}, and {_format_name_natural(names[2])}{ed_suffix}"
    # 4 or more authors in notes: first author + "et al."
    return f"{_format_name_natural(names[0])} et al.{ed_suffix}"


def _flip_chicago_bib_author(authors: str) -> str:
    """Backward-compatible alias to strict Chicago 17th bibliography author formatter."""
    return _format_chicago_authors_bib(authors)


def _format_doi_url(doi: str) -> str:
    d = _clean(doi)
    if not d:
        return ""
    if d.lower().startswith("http://") or d.lower().startswith("https://"):
        return d
    d = re.sub(r"^doi:\s*", "", d, flags=re.I).strip()
    return f"https://doi.org/{d}" if d else ""


def _end_with_period(text: str) -> str:
    s = _clean(text)
    if not s:
        return ""
    if s[-1] in ".?!":
        return s
    return s + "."


def normalize_bib(raw_or_doc: Optional[Dict[str, Any]], doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if doc is None and isinstance(raw_or_doc, dict) and isinstance(raw_or_doc.get("bib"), dict):
        doc = raw_or_doc
        raw = raw_or_doc.get("bib") or {}
    else:
        raw = raw_or_doc if isinstance(raw_or_doc, dict) else {}
        doc = doc if isinstance(doc, dict) else {}
    doc_type = _clean(doc.get("doc_type"))
    default_cat = "visual" if doc_type == "historical_visual" else ("archive" if doc_type in ("handwritten", "mixed") else "book")
    cat = _clean(raw.get("category")) or default_cat
    if cat not in ("book", "article", "archive", "visual"):
        cat = default_cat
    try:
        offset = int(raw.get("page_offset") or 0)
    except Exception:
        offset = 0
    authors = _clean(raw.get("authors") or raw.get("author"))
    translators = _clean(raw.get("translators") or raw.get("translator"))
    container = _clean(raw.get("container_title") or raw.get("journal"))
    archive_ref = _clean(raw.get("archive_ref") or raw.get("archive_info")) or _clean(doc.get("source_citation"))
    return {
        "category": cat,
        "authors": authors,
        "author": authors,
        "translators": translators,
        "translator": translators,
        "title": _clean(raw.get("title")) or _clean(doc.get("title")),
        "container_title": container,
        "journal": container,
        "volume": _clean(raw.get("volume")),
        "issue": _clean(raw.get("issue")),
        "publisher": _clean(raw.get("publisher")),
        "place": _clean(raw.get("place")),
        "year": _clean(raw.get("year")) or _clean(doc.get("era")),
        "pages": _clean(raw.get("pages")),
        "doi": _clean(raw.get("doi")),
        "isbn": _clean(raw.get("isbn")),
        "archive_ref": archive_ref,
        "archive_info": archive_ref,
        "page_offset": offset,
        "manual_edited": bool(raw.get("manual_edited", False)),
        "auto_source": _clean(raw.get("auto_source")),
    }


def format_lishi_footnote(bib: Dict[str, Any], page_str: str = "") -> str:
    """Format according to 《历史研究》 footnote conventions."""
    cat = bib.get("category", "book")
    authors = _clean(bib.get("authors") or bib.get("author"))
    translators = _clean(bib.get("translators") or bib.get("translator"))
    title = _clean(bib.get("title")) or "未命名文献"
    container = _clean(bib.get("container_title") or bib.get("journal"))
    vol = _clean(bib.get("volume"))
    issue = _clean(bib.get("issue"))
    publisher = _clean(bib.get("publisher"))
    place = _clean(bib.get("place"))
    year = _clean(bib.get("year"))
    archive_ref = _clean(bib.get("archive_ref") or bib.get("archive_info"))
    pg = _clean(page_str)

    if cat == "archive":
        parts = []
        if authors:
            parts.append(authors)
        parts.append(f"《{title}》")
        if year:
            parts.append(year)
        if archive_ref:
            parts.append(archive_ref)
        if pg:
            parts.append(f"第{pg}页")
        return "，".join(parts) + "。"

    if cat == "article":
        head = f"{authors}：" if authors else ""
        body = f"《{title}》"
        tail_parts = []
        if container:
            c_str = f"《{container}》"
            if year:
                c_str += f"{year}年"
            if vol:
                c_str += f"第{vol}卷"
            if issue:
                c_str += f"第{issue}期"
            tail_parts.append(c_str)
        elif year:
            tail_parts.append(f"{year}年")
        if pg:
            tail_parts.append(f"第{pg}页")
        elif bib.get("pages"):
            tail_parts.append(f"第{bib['pages']}页")
        return head + body + ("，" + "，".join(tail_parts) if tail_parts else "") + "。"

    # Book or visual
    head = f"{authors}：" if authors else ""
    body = f"《{title}》"
    tail_parts = []
    if translators:
        tail_parts.append(f"{translators}译" if not translators.endswith("译") else translators)
    pub_str = ""
    if place and publisher:
        pub_str = f"{place}：{publisher}"
    elif publisher:
        pub_str = publisher
    elif place:
        pub_str = place
    if pub_str:
        tail_parts.append(pub_str)
    if year:
        tail_parts.append(f"{year}年" if re.fullmatch(r"\d{4}", year) else year)
    if pg:
        tail_parts.append(f"第{pg}页")
    return head + body + ("，" + "，".join(tail_parts) if tail_parts else "") + "。"


def format_lishi_bibliography(bib: Dict[str, Any]) -> str:
    return format_lishi_footnote(bib, page_str="")


def format_chicago_footnote(bib: Dict[str, Any], page_str: str = "") -> str:
    """Format strictly according to Chicago Manual of Style 17th ed. (Notes & Bibliography — Footnote).
    Book and journal titles are wrapped in *...* for italics.
    """
    cat = bib.get("category", "book")
    authors = _format_chicago_authors_note(bib.get("authors") or bib.get("author") or "")
    translators = _clean(bib.get("translators") or bib.get("translator"))
    title = _clean(bib.get("title")) or "Untitled"
    container = _clean(bib.get("container_title") or bib.get("journal"))
    vol = _clean(bib.get("volume"))
    issue = _clean(bib.get("issue"))
    publisher = _clean(bib.get("publisher"))
    place = _clean(bib.get("place"))
    year = _clean(bib.get("year"))
    archive_ref = _clean(bib.get("archive_ref") or bib.get("archive_info"))
    doi_url = _format_doi_url(bib.get("doi") or "")
    pg = _clean(page_str)

    if cat == "archive":
        parts = []
        if authors:
            parts.append(authors)
        parts.append(f'"{title}"')
        if year:
            parts.append(year)
        if archive_ref:
            parts.append(archive_ref)
        if pg:
            parts.append(pg)
        return _end_with_period(", ".join(parts))

    if cat == "article":
        head = f"{authors}, " if authors else ""
        if title and title[-1] in "?!":
            q_title = f'"{title}"'
        else:
            q_title = f'"{title},"'
        s = f"{head}{q_title}"
        if container:
            s += f" *{container}*"
        if vol and issue:
            s += f" {vol}, no. {issue}"
        elif vol:
            s += f" {vol}"
        elif issue:
            s += f" no. {issue}"
        if year:
            s += f" ({year})"
        if pg:
            s += f": {pg}"
        elif _clean(bib.get("pages")):
            s += f": {_clean(bib.get('pages'))}"
        if doi_url:
            s += f", {doi_url}"
        return _end_with_period(s)

    # Book or visual
    head = f"{authors}, " if authors else ""
    s = f"{head}*{title}*"
    if translators:
        s += f", trans. {translators}"
    pub_bits = []
    if place and publisher:
        pub_bits.append(f"{place}: {publisher}")
    elif publisher:
        pub_bits.append(publisher)
    elif place:
        pub_bits.append(place)
    if year:
        pub_bits.append(year)
    if pub_bits:
        s += f" ({', '.join(pub_bits)})"
    if pg:
        s += f", {pg}"
    if doi_url:
        s += f", {doi_url}"
    return _end_with_period(s)


def format_chicago_bibliography(bib: Dict[str, Any]) -> str:
    """Format strictly according to Chicago Manual of Style 17th ed. (Notes & Bibliography — Bibliography).
    Book and journal titles are wrapped in *...* for italics.
    """
    cat = bib.get("category", "book")
    authors = _format_chicago_authors_bib(bib.get("authors") or bib.get("author") or "")
    translators = _clean(bib.get("translators") or bib.get("translator"))
    title = _clean(bib.get("title")) or "Untitled"
    container = _clean(bib.get("container_title") or bib.get("journal"))
    vol = _clean(bib.get("volume"))
    issue = _clean(bib.get("issue"))
    publisher = _clean(bib.get("publisher"))
    place = _clean(bib.get("place"))
    year = _clean(bib.get("year"))
    archive_ref = _clean(bib.get("archive_ref") or bib.get("archive_info"))
    pages = _clean(bib.get("pages"))
    doi_url = _format_doi_url(bib.get("doi") or "")

    if cat == "archive":
        parts = []
        if authors:
            parts.append(_end_with_period(authors))
        parts.append(f'"{title}"' if title and title[-1] in "?!" else f'"{title}."')
        if year:
            parts.append(_end_with_period(year))
        if archive_ref:
            parts.append(_end_with_period(archive_ref))
        return " ".join(parts)

    if cat == "article":
        head = f"{_end_with_period(authors)} " if authors else ""
        q_title = f'"{title}"' if title and title[-1] in "?!" else f'"{title}."'
        s = f"{head}{q_title}"
        if container:
            s += f" *{container}*"
        if vol and issue:
            s += f" {vol}, no. {issue}"
        elif vol:
            s += f" {vol}"
        elif issue:
            s += f" no. {issue}"
        if year:
            s += f" ({year})"
        if pages:
            s += f": {pages}"
        s = _end_with_period(s)
        if doi_url:
            s += f" {doi_url}."
        return s

    # Book or visual
    head = f"{_end_with_period(authors)} " if authors else ""
    t_part = f"*{title}*" if (title and title[-1] in "?!") else f"*{title}*."
    s = f"{head}{t_part}"
    if translators:
        s += f" Translated by {translators.rstrip('.')}."
    pub_bits = []
    if place and publisher:
        pub_bits.append(f"{place}: {publisher}")
    elif publisher:
        pub_bits.append(publisher)
    elif place:
        pub_bits.append(place)
    if year:
        pub_bits.append(year)
    if pub_bits:
        s += " " + ", ".join(pub_bits) + "."
    if doi_url:
        s += f" {doi_url}."
    return s


def format_auto_footnote(bib: Dict[str, Any], page_str: str = "") -> str:
    """Auto-select 《历史研究》 for Chinese publications and Chicago 17th for foreign-language publications."""
    if is_chinese_bib(bib):
        return format_lishi_footnote(bib, page_str=page_str)
    return format_chicago_footnote(bib, page_str=page_str)


def format_auto_bibliography(bib: Dict[str, Any]) -> str:
    """Auto-select 《历史研究》 for Chinese publications and Chicago 17th for foreign-language publications."""
    if is_chinese_bib(bib):
        return format_lishi_bibliography(bib)
    return format_chicago_bibliography(bib)


def lookup_web_bibliography(query: str, net_opts: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Query Crossref (DOI/title) and Open Library (ISBN/books) with zero API key."""
    q = (query or "").strip()
    if not q:
        return []
    candidates: List[Dict[str, Any]] = []

    # Detect DOI
    doi_m = re.search(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", q)
    isbn_clean = re.sub(r"[^0-9Xx]", "", q)
    is_isbn = len(isbn_clean) in (10, 13) and re.fullmatch(r"[0-9Xx]+", isbn_clean)

    # 1. Crossref lookup
    try:
        if doi_m:
            doi = doi_m.group(1).rstrip(".,;)")
            url = f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='')}"
            res = llm_client._http_json(url, method="GET", timeout=15, net_opts=net_opts)
            items = [res.get("message")] if isinstance(res.get("message"), dict) else []
        else:
            url = f"https://api.crossref.org/works?query={urllib.parse.quote(q)}&rows=5"
            res = llm_client._http_json(url, method="GET", timeout=15, net_opts=net_opts)
            items = (res.get("message") or {}).get("items") or []

        for it in items:
            if not isinstance(it, dict):
                continue
            ctype = str(it.get("type") or "").lower()
            cat = "article" if ("article" in ctype or "paper" in ctype or "proceedings" in ctype) else "book"
            auth_list = []
            for a in (it.get("author") or [])[:6]:
                if isinstance(a, dict):
                    g = (a.get("given") or "").strip()
                    f = (a.get("family") or "").strip()
                    full = f"{g} {f}".strip() if (g or f) else (a.get("name") or "").strip()
                    if full:
                        auth_list.append(full)
            titles = it.get("title") or []
            title = titles[0] if titles else ""
            containers = it.get("container-title") or []
            container = containers[0] if containers else ""
            issued = ((it.get("issued") or {}).get("date-parts") or [[]])[0]
            year = str(issued[0]) if issued else ""
            if title:
                candidates.append({
                    "source": "Crossref",
                    "category": cat,
                    "authors": ", ".join(auth_list),
                    "translators": "",
                    "title": title,
                    "container_title": container,
                    "volume": _clean(it.get("volume")),
                    "issue": _clean(it.get("issue")),
                    "publisher": _clean(it.get("publisher")),
                    "place": _clean(it.get("publisher-location")),
                    "year": year,
                    "pages": _clean(it.get("page")),
                    "doi": _clean(it.get("DOI")),
                    "isbn": ((it.get("ISBN") or [""])[0] if isinstance(it.get("ISBN"), list) else ""),
                    "archive_ref": "",
                })
    except Exception:
        pass

    # 2. Open Library lookup (especially strong for books & publish_place!)
    if not doi_m:
        try:
            ol_q = f"isbn={urllib.parse.quote(isbn_clean)}" if is_isbn else f"q={urllib.parse.quote(q)}"
            url = f"https://openlibrary.org/search.json?{ol_q}&limit=4"
            res = llm_client._http_json(url, method="GET", timeout=15, net_opts=net_opts)
            for doc in (res.get("docs") or [])[:4]:
                if not isinstance(doc, dict):
                    continue
                title = _clean(doc.get("title"))
                if not title:
                    continue
                authors = ", ".join((doc.get("author_name") or [])[:4])
                publishers = doc.get("publisher") or []
                places = doc.get("publish_place") or []
                isbns = doc.get("isbn") or []
                year = _clean(doc.get("first_publish_year"))
                candidates.append({
                    "source": "Open Library",
                    "category": "book",
                    "authors": authors,
                    "translators": "",
                    "title": title,
                    "container_title": "",
                    "volume": "",
                    "issue": "",
                    "publisher": _clean(publishers[0]) if publishers else "",
                    "place": _clean(places[0]) if places else "",
                    "year": year,
                    "pages": "",
                    "doi": "",
                    "isbn": _clean(isbns[0]) if isbns else (isbn_clean if is_isbn else ""),
                    "archive_ref": "",
                })
        except Exception:
            pass

    return candidates[:8]


# ---------------- Automatic Background DOI / ISBN / Copyright-Page Bib Extraction ----------------

def extract_doi_from_text(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", text)
    if not m:
        return ""
    doi = m.group(1).rstrip(".,;:)\]}>\"'")
    return doi if len(doi) >= 8 else ""


def _valid_isbn13(digits: str) -> bool:
    if len(digits) != 13 or not digits.isdigit() or not digits.startswith(("978", "979")):
        return False
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits[:12]))
    check = (10 - (total % 10)) % 10
    return check == int(digits[12])


def _valid_isbn10(digits: str) -> bool:
    if len(digits) != 10 or not re.fullmatch(r"\d{9}[\dXx]", digits):
        return False
    total = sum(int(d) * (10 - i) for i, d in enumerate(digits[:9]))
    last = 10 if digits[9] in ("X", "x") else int(digits[9])
    return (total + last) % 11 == 0


def extract_isbn_from_text(text: str) -> str:
    if not text:
        return ""
    for m in re.finditer(r"ISBN(?:[-–—\s]*1[03])?[：:\s]*([0-9][0-9\-–—\s]{8,16}[0-9Xx])", text, re.IGNORECASE):
        cleaned = re.sub(r"[^0-9Xx]", "", m.group(1)).upper()
        if _valid_isbn13(cleaned) or _valid_isbn10(cleaned):
            return cleaned
    for m in re.finditer(r"\b(97[89][-–—\s]?\d[-–—\s\d]{8,14}\d)\b", text):
        cleaned = re.sub(r"[^0-9]", "", m.group(1))
        if _valid_isbn13(cleaned):
            return cleaned
    return ""


def extract_text_identifiers_from_pdf_bytes(raw_bytes: bytes) -> str:
    if not raw_bytes:
        return ""
    head = raw_bytes[:262144].decode("latin-1", errors="ignore")
    found = []
    doi = extract_doi_from_text(head)
    if doi:
        found.append(f"DOI: {doi}")
    isbn = extract_isbn_from_text(head)
    if isbn:
        found.append(f"ISBN: {isbn}")
    return "\n".join(found)


def parse_copyright_text_heuristic(text: str) -> Dict[str, Any]:
    if not text:
        return {}
    signals = ("图书在版编目", "CIP", "出版发行", "出版社", "责任编辑", "印次", "版次", "Copyright", "Published by", "University Press", "ISBN")
    if not any(sig.lower() in text.lower() for sig in signals):
        return {}

    out: Dict[str, Any] = {"category": "book"}
    isbn = extract_isbn_from_text(text)
    if isbn:
        out["isbn"] = isbn

    cip_m = re.search(r"([^\n/]{2,48})\s*/\s*([^\n.—]{1,36})\s*[.—]+\s*([^\n：:，,]{2,14})[：:]\s*([^\n，,。]{2,32})[，,]\s*(\d{4})", text)
    if cip_m:
        out["title"] = cip_m.group(1).strip().strip("《》")
        auth = re.sub(r"(?:等)?(?:著|编著|主编|编|译|点校|整理)$", "", cip_m.group(2).strip()).strip()
        if auth:
            out["authors"] = auth
        out["place"] = cip_m.group(3).strip()
        out["publisher"] = cip_m.group(4).strip()
        out["year"] = cip_m.group(5).strip()
    else:
        pub_m = re.search(r"(?:出版发行|出\s*版\s*社|出版)[：:\s]*([^\n，,。；;]{2,28}(?:出版社|书局|书店|印书馆|出版公司|University Press|Press))", text)
        if pub_m:
            out["publisher"] = pub_m.group(1).strip()
        else:
            p2 = re.search(r"([\u4e00-\u9fff]{2,14}(?:出版社|书局|印书馆|书店))", text)
            if p2:
                out["publisher"] = p2.group(1).strip()
        auth_m = re.search(r"(?:作\s*者|著\s*者|编\s*者|主\s*编)[：:\s]*([^\n，,。；;]{1,28})", text)
        if auth_m:
            out["authors"] = re.sub(r"(?:等)?(?:著|编著|主编|编)$", "", auth_m.group(1).strip()).strip()
        tr_m = re.search(r"(?:译\s*者|翻\s*译)[：:\s]*([^\n，,。；;]{1,24})", text)
        if tr_m:
            out["translators"] = re.sub(r"译$", "", tr_m.group(1).strip()).strip()
        yr_m = re.search(r"(?:Copyright\s*©?\s*|©\s*|出版(?:时间|日期|年)?[：:\s]*|版次[：:\s]*)(\d{4})", text, re.IGNORECASE)
        if not yr_m:
            yr_m = re.search(r"\b(1[89]\d{2}|20[0-2]\d)\s*年", text)
        if yr_m:
            out["year"] = yr_m.group(1).strip()
        if not out.get("publisher"):
            en_pub = re.search(r"Published\s+by\s+([A-Z][A-Za-z0-9&\s,.-]{2,48})(?:\.|\n|,\s*\d{4})", text)
            if en_pub:
                out["publisher"] = en_pub.group(1).strip().rstrip(",.")

    meaningful = any(out.get(k) for k in ("authors", "publisher", "isbn"))
    return out if meaningful else {}


def is_bib_populated(bib: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(bib, dict):
        return False
    if bib.get("manual_edited"):
        return True
    return bool(
        _clean(bib.get("author") or bib.get("authors"))
        or _clean(bib.get("publisher"))
        or _clean(bib.get("journal") or bib.get("container_title"))
    )


def auto_enrich_bib_from_text(
    text: str,
    doc: Optional[Dict[str, Any]] = None,
    net_opts: Optional[Dict[str, Any]] = None,
    force: bool = False,
) -> Tuple[Optional[Dict[str, Any]], str]:
    existing = (doc or {}).get("bib") if isinstance((doc or {}).get("bib"), dict) else {}
    if not force and is_bib_populated(existing):
        return None, ""

    src_text = (text or "").strip()
    if not src_text:
        return None, ""

    cur_offset = 0
    try:
        cur_offset = int(existing.get("page_offset") or 0)
    except Exception:
        cur_offset = 0

    doi = extract_doi_from_text(src_text)
    if doi:
        cands = lookup_web_bibliography(doi, net_opts=net_opts)
        if cands:
            best = dict(cands[0])
            best["doi"] = best.get("doi") or doi
            best["page_offset"] = cur_offset
            best["auto_source"] = "DOI"
            return normalize_bib(best, doc), "DOI"

    isbn = extract_isbn_from_text(src_text)
    cip = parse_copyright_text_heuristic(src_text)
    if isbn:
        cands = lookup_web_bibliography(isbn, net_opts=net_opts)
        if cands:
            best = dict(cands[0])
            best["isbn"] = best.get("isbn") or isbn
            for k in ("authors", "translators", "publisher", "place", "year"):
                if not _clean(best.get(k)) and _clean(cip.get(k)):
                    best[k] = cip[k]
            best["page_offset"] = cur_offset
            best["auto_source"] = "ISBN"
            return normalize_bib(best, doc), "ISBN"

    if cip:
        cip["page_offset"] = cur_offset
        cip["auto_source"] = "版权页"
        return normalize_bib(cip, doc), "版权页"

    return None, ""


def format_standardized_doc_title(bib: Optional[Dict[str, Any]]) -> str:
    """Format book/article display title as '作者-书名或论文名-年份' for clean document lists."""
    if not isinstance(bib, dict):
        return ""
    cat = _clean(bib.get("category")).lower()
    if cat not in ("book", "article"):
        return ""
    author = _clean(bib.get("author") or bib.get("authors"))
    title = _clean(bib.get("title"))
    year = _clean(bib.get("year"))
    if not author or not title:
        return ""
    if "," in author and len(author) > 36:
        first_a = author.split(",")[0].strip()
        author = f"{first_a} et al." if not _is_cjk(first_a) else f"{first_a}等"
    clean_title = title.replace("/", " ").replace("\\", " ").strip()
    if len(clean_title) > 72:
        clean_title = clean_title[:72].rstrip() + "…"
    yr_m = re.search(r"\d{4}", year)
    yr = yr_m.group(0) if yr_m else ""
    parts = [p for p in (author, clean_title, yr) if p]
    return "-".join(parts)
