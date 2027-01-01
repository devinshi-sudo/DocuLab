"""
DocuLab v3.2 — Zero-Plugin Academic Bibliography Lookup & Citation Formatter.
- Free open bibliographic lookup via Crossref (DOI / articles / books) & Open Library (ISBN / books)
- Deterministic formatting for:
    1. 《历史研究》中文注释体 (lishi): Footnote & Bibliography
    2. Chicago Manual of Style, 18th Edition (chicago): Notes & Bibliography
"""

import concurrent.futures
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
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


def _normalize_bib_language(val: Any) -> str:
    """Normalize explicit bibliography language override to 'zh', 'en', or '' (auto)."""
    s = _clean(val).lower()
    if s in ("zh", "cn", "zh-cn", "zh-tw", "chinese", "lishi"):
        return "zh"
    if s in ("en", "foreign", "western", "chicago", "english", "fr", "de", "ja", "ru", "es", "it", "la"):
        return "en"
    return ""


def is_chinese_bib(bib: Dict[str, Any]) -> bool:
    """Detect whether a bibliography entry is a Chinese-language publication.

    Priority:
      1. Explicit `language` / `citation_lang` / `lang` override ('zh' -> True, 'en' -> False).
      2. Smart auto-detection: Japanese kana -> Foreign; otherwise compare CJK vs Latin weight
         so English titles containing occasional parenthetical Chinese terms stay Foreign.
    """
    if not isinstance(bib, dict):
        return False
    explicit = _normalize_bib_language(
        bib.get("language") or bib.get("citation_lang") or bib.get("lang")
    )
    if explicit == "zh":
        return True
    if explicit == "en":
        return False

    title_pub = " ".join(
        _clean(x) for x in (bib.get("title"), bib.get("publisher"), bib.get("container_title"), bib.get("journal")) if _clean(x)
    )
    if re.search(r"[぀-ヿ]", title_pub):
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
    cjk_count = len(re.findall(r"[一-鿿]", sample))
    if cjk_count == 0:
        return False
    latin_count = len(re.findall(r"[A-Za-z]", sample))
    if latin_count == 0:
        return True
    return (cjk_count * 2.8) >= latin_count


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


_CORPORATE_AUTHOR_RE = re.compile(
    r"\b(?:university|press|ministry|department|institute|committee|association|bank|nations|"
    r"library|archives?|society|commission|council|academy|museum|bureau|office|cent(?:er|re)|"
    r"foundation|organi[sz]ation|government|board|agency|federation|college|school|royal|"
    r"national|international|united\s+states|united\s+kingdom|peoples?\s+republic)\b",
    re.IGNORECASE,
)


def _is_corporate_western_author(name: str) -> bool:
    s = _clean(name)
    if not s or _is_cjk(s):
        return False
    return bool(_CORPORATE_AUTHOR_RE.search(s))


def _parse_single_western_name(name: str) -> Tuple[str, str, str]:
    """Return (given, family, suffix) for a Western personal name."""
    s = _clean(name)
    if not s or _is_cjk(s) or _is_corporate_western_author(s):
        return "", s, ""
    if "," in s:
        parts = [p.strip() for p in s.split(",") if p.strip()]
        if len(parts) == 2:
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
    if _is_corporate_western_author(name):
        return _clean(name)
    g, f, suf = _parse_single_western_name(name)
    if not g:
        return f"{f}{', ' + suf if suf else ''}"
    return f"{g} {f}{', ' + suf if suf else ''}"


def _format_name_inverted(name: str) -> str:
    if _is_corporate_western_author(name):
        return _clean(name)
    g, f, suf = _parse_single_western_name(name)
    if not g:
        return f"{f}{', ' + suf if suf else ''}"
    return f"{f}, {g}{', ' + suf if suf else ''}"


def _looks_like_inverted_surname_chunk(chunk: str) -> bool:
    toks = chunk.strip().split()
    if len(toks) == 1:
        return True
    if len(toks) == 2 and toks[0].lower() in _WESTERN_PARTICLES:
        return True
    return False


def _split_western_authors_ext(raw: str) -> Tuple[List[str], bool, bool]:
    """Split author string into (individual names, is_editor, has_et_al)."""
    cleaned, is_ed = _strip_editor_role(raw)
    if not cleaned:
        return [], is_ed, False
    has_et_al = False
    if re.search(r"(?:,\s*|\s+)et\s+al\.?\s*$", cleaned, flags=re.I):
        cleaned = re.sub(r"(?:,\s*|\s+)et\s+al\.?\s*$", "", cleaned, flags=re.I).strip(" ,;")
        has_et_al = True
    if not cleaned:
        return [], is_ed, has_et_al
    if _is_cjk(cleaned):
        return [cleaned], is_ed, has_et_al
    # Semicolon-separated is completely unambiguous
    if ";" in cleaned:
        items = [x.strip() for x in cleaned.split(";") if x.strip()]
        return items, is_ed, has_et_al
    # Normalize " & " / ", and " / " and "
    if re.search(r"\s+(?:and|&)\s+", cleaned, flags=re.I):
        parts = re.split(r",?\s+(?:and|&)\s+", cleaned, flags=re.I)
        out: List[str] = []
        for idx, part in enumerate(parts):
            part = part.strip(" ,")
            if not part:
                continue
            if idx == 0 and "," in part:
                sub = [x.strip() for x in part.split(",") if x.strip()]
                # Distinguish "Last, First Middle" (2 chunks where 1st is surname) vs "A B, C D"
                if len(sub) == 2 and (_looks_like_inverted_surname_chunk(sub[0]) or sub[1].lower() in _WESTERN_SUFFIXES):
                    out.append(part)
                elif len(sub) >= 4 and len(sub) % 2 == 0 and all(_looks_like_inverted_surname_chunk(sub[i]) for i in range(0, len(sub), 2)):
                    for i in range(0, len(sub), 2):
                        out.append(f"{sub[i]}, {sub[i + 1]}")
                else:
                    out.extend(sub)
            else:
                out.append(part)
        return out, is_ed, has_et_al
    if "," in cleaned:
        sub = [x.strip() for x in cleaned.split(",") if x.strip()]
        # Single inverted author like "Hecht, Gabrielle" or "LaFargue, Thomas E."
        if len(sub) == 2 and (_looks_like_inverted_surname_chunk(sub[0]) or sub[1].lower() in _WESTERN_SUFFIXES):
            return [cleaned], is_ed, has_et_al
        # Multiple inverted authors joined by commas: "Kuhn, Philip A., Fairbank, John K."
        if len(sub) >= 4 and len(sub) % 2 == 0 and all(_looks_like_inverted_surname_chunk(sub[i]) for i in range(0, len(sub), 2)):
            paired = [f"{sub[i]}, {sub[i + 1]}" for i in range(0, len(sub), 2)]
            return paired, is_ed, has_et_al
        return sub, is_ed, has_et_al
    return [cleaned], is_ed, has_et_al


def _split_western_authors(raw: str) -> Tuple[List[str], bool]:
    """Backward-compatible wrapper returning (names, is_ed)."""
    names, is_ed, _ = _split_western_authors_ext(raw)
    return names, is_ed


def _format_chicago_authors_bib(raw: str) -> str:
    """Format authors strictly per Chicago Manual of Style 18th ed. (Bibliography, 13.23 / 13.107):
    Up to 6 authors listed in full; 7+ authors list first 3 followed by ', et al.'.
    """
    names, is_ed, has_et_al = _split_western_authors_ext(raw)
    if not names:
        return ""
    if _is_cjk(" ".join(names)):
        base = "、".join(names)
        return f"{base}，编" if is_ed else base
    ed_suffix = (", eds." if (len(names) > 1 or has_et_al) else ", ed.") if is_ed else ""
    if has_et_al:
        first = _format_name_inverted(names[0])
        rest = [_format_name_natural(n) for n in names[1:3]]
        return ", ".join([first] + rest) + f", et al.{ed_suffix}"
    if len(names) == 1:
        return _format_name_inverted(names[0]) + ed_suffix
    if len(names) == 2:
        return f"{_format_name_inverted(names[0])}, and {_format_name_natural(names[1])}{ed_suffix}"
    if len(names) <= 6:
        first = _format_name_inverted(names[0])
        middle = [_format_name_natural(n) for n in names[1:-1]]
        last = _format_name_natural(names[-1])
        return ", ".join([first] + middle) + f", and {last}{ed_suffix}"
    first = _format_name_inverted(names[0])
    rest = [_format_name_natural(n) for n in names[1:3]]
    return ", ".join([first] + rest) + f", et al.{ed_suffix}"


def _format_chicago_authors_note(raw: str) -> str:
    """Format authors strictly per Chicago Manual of Style 18th ed. (Notes, 13.23):
    1: First Last | 2: First Last and First Last | 3+: First Last et al.
    """
    names, is_ed, has_et_al = _split_western_authors_ext(raw)
    if not names:
        return ""
    if _is_cjk(" ".join(names)):
        base = "、".join(names)
        return f"{base}编" if is_ed else base
    ed_suffix = (", eds." if (len(names) > 1 or has_et_al) else ", ed.") if is_ed else ""
    if has_et_al or len(names) >= 3:
        return f"{_format_name_natural(names[0])} et al.{ed_suffix}"
    if len(names) == 1:
        return _format_name_natural(names[0]) + ed_suffix
    return f"{_format_name_natural(names[0])} and {_format_name_natural(names[1])}{ed_suffix}"


def format_chicago_short_authors(raw: str) -> str:
    """Format authors for Chicago 18th Short Notes (13.23 / 13.34):
    1: Last | 2: Last and Last | 3+: Last et al.
    """
    names, _is_ed, has_et_al = _split_western_authors_ext(raw)
    if not names:
        return ""
    if _is_cjk(" ".join(names)):
        return "、".join(names)
    surnames: List[str] = []
    for n in names:
        if _is_corporate_western_author(n):
            surnames.append(_clean(n))
        else:
            _g, f, _s = _parse_single_western_name(n)
            surnames.append(f or _clean(n))
    if has_et_al or len(surnames) >= 3:
        return f"{surnames[0]} et al."
    if len(surnames) == 1:
        return surnames[0]
    return f"{surnames[0]} and {surnames[1]}"


def _flip_chicago_bib_author(authors: str) -> str:
    """Backward-compatible alias to strict Chicago 18th bibliography author formatter."""
    return _format_chicago_authors_bib(authors)


def _is_pre_1900_year(year_str: str) -> bool:
    """CMOS 18th (14.30): Place of publication is omitted for modern books (1900+),
    retained for older historical books published before 1900."""
    m = re.search(r"\b(\d{4})\b", _clean(year_str))
    if not m:
        return False
    return int(m.group(1)) < 1900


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



_ROMAN_VALS = [
    (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"),
    (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
    (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
]
_ROMAN_CHAR_MAP = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
_ROMAN_STRICT_RE = re.compile(r"^m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$", re.I)


def int_to_roman(n: int, uppercase: bool = False) -> str:
    if not isinstance(n, int) or n <= 0 or n >= 4000:
        return ""
    out = []
    rem = n
    for val, sym in _ROMAN_VALS:
        while rem >= val:
            out.append(sym)
            rem -= val
    s = "".join(out)
    return s.upper() if uppercase else s


def roman_to_int(s: str) -> Optional[int]:
    tok = _clean(s).lower()
    if not tok or not _ROMAN_STRICT_RE.match(tok):
        return None
    total = 0
    prev = 0
    for ch in reversed(tok):
        v = _ROMAN_CHAR_MAP.get(ch, 0)
        if v < prev:
            total -= v
        else:
            total += v
            prev = v
    return total if total > 0 else None


def normalize_page_range_display(page_str: str, is_cjk: bool = False) -> str:
    s = _clean(page_str)
    if not s:
        return ""
    sep = "—" if is_cjk else "–"
    return re.sub(r"\s*[-–—~]+\s*", sep, s)


def pdf_page_to_citation_page(pdf_page: int, bib: Optional[Dict[str, Any]] = None) -> str:
    """Map physical PDF page number to printed citation page (supports Roman front-matter + Arabic body)."""
    if not isinstance(pdf_page, int) or pdf_page <= 0:
        return ""
    b = bib if isinstance(bib, dict) else {}
    try:
        roman_start = int(b.get("roman_start_pdf") or 0)
    except Exception:
        roman_start = 0
    try:
        body_start = int(b.get("body_start_pdf") or 0)
    except Exception:
        body_start = 0
    roman_upper = bool(b.get("roman_uppercase", False))
    try:
        offset = int(b.get("page_offset") or 0)
    except Exception:
        offset = 0

    if body_start > 0:
        if pdf_page >= body_start:
            return str(pdf_page - body_start + 1)
        if roman_start > 0 and pdf_page >= roman_start:
            return int_to_roman(pdf_page - roman_start + 1, uppercase=roman_upper)
        return ""
    if roman_start > 0 and pdf_page >= roman_start:
        return int_to_roman(pdf_page - roman_start + 1, uppercase=roman_upper)
    if offset != 0:
        cal = pdf_page + offset
        return str(cal) if cal > 0 else ""
    return str(pdf_page)


def citation_page_to_pdf_page(page_str: str, bib: Optional[Dict[str, Any]] = None) -> Optional[int]:
    """Map a citation page (single Arabic, Roman numeral, or range like '12-15' / 'xxxii-xxxiv') to starting physical PDF page."""
    s = _clean(page_str)
    if not s:
        return None
    # Strip Chinese '第...页' or English 'p./pp.'
    s = re.sub(r"^第\s*", "", s)
    s = re.sub(r"\s*页$", "", s)
    s = re.sub(r"^pp?\.\s*", "", s, flags=re.I).strip()
    # Take start of range
    first_tok = re.split(r"\s*[-–—~]+\s*", s)[0].strip()
    if not first_tok:
        return None

    b = bib if isinstance(bib, dict) else {}
    try:
        roman_start = int(b.get("roman_start_pdf") or 0)
    except Exception:
        roman_start = 0
    try:
        body_start = int(b.get("body_start_pdf") or 0)
    except Exception:
        body_start = 0
    try:
        offset = int(b.get("page_offset") or 0)
    except Exception:
        offset = 0

    if first_tok.isdigit():
        num = int(first_tok)
        if num <= 0:
            return None
        if body_start > 0:
            return body_start + num - 1
        if offset != 0:
            cand = num - offset
            return cand if cand > 0 else num
        return num

    r_val = roman_to_int(first_tok)
    if r_val is not None:
        if roman_start > 0:
            return roman_start + r_val - 1
        return r_val
    return None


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
    try:
        roman_start_pdf = int(raw.get("roman_start_pdf") or 0)
    except Exception:
        roman_start_pdf = 0
    try:
        body_start_pdf = int(raw.get("body_start_pdf") or 0)
    except Exception:
        body_start_pdf = 0
    roman_uppercase = bool(raw.get("roman_uppercase", False))
    authors = _clean(raw.get("authors") or raw.get("author"))
    translators = _clean(raw.get("translators") or raw.get("translator"))
    container = _clean(raw.get("container_title") or raw.get("journal"))
    archive_ref = _clean(raw.get("archive_ref") or raw.get("archive_info")) or _clean(doc.get("source_citation"))
    lang = _normalize_bib_language(raw.get("language") or raw.get("citation_lang") or raw.get("lang"))
    return {
        "category": cat,
        "language": lang,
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
        "roman_start_pdf": roman_start_pdf,
        "body_start_pdf": body_start_pdf,
        "roman_uppercase": roman_uppercase,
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
    pg = normalize_page_range_display(page_str, is_cjk=True)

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


def _is_redundant_filename_ref(title: str, archive_ref: str) -> bool:
    t = _clean(title).lower()
    r = _clean(archive_ref).lower()
    if not r:
        return True
    base_r = re.sub(r"\.(pdf|png|jpe?g|webp|tiff?|gif|bmp|txt|md)$", "", r, flags=re.I)
    if base_r != r and (base_r == t or base_r.replace("_", " ") == t.replace("_", " ")):
        return True
    return False


def format_lishi_bibliography(bib: Dict[str, Any]) -> str:
    """Format Chinese publications strictly per 《历史研究》 bibliography conventions (NO page numbers)."""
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
    if _is_redundant_filename_ref(title, archive_ref):
        archive_ref = ""

    if cat == "archive":
        parts = []
        if authors:
            parts.append(authors)
        parts.append(f"《{title}》")
        if year:
            parts.append(f"{year}年" if re.fullmatch(r"\d{4}", year) else year)
        if archive_ref:
            parts.append(archive_ref)
        return "，".join(parts) + "。"

    if cat == "article":
        head = f"{authors}：" if authors else ""
        body = f"《{title}》"
        tail_parts = []
        if container:
            c_str = f"《{container}》"
            if year:
                c_str += f"{year}年" if re.fullmatch(r"\d{4}", year) else year
            if vol:
                c_str += f"第{vol}卷"
            if issue:
                c_str += f"第{issue}期"
            tail_parts.append(c_str)
        elif year:
            tail_parts.append(f"{year}年" if re.fullmatch(r"\d{4}", year) else year)
        return head + body + ("，" + "，".join(tail_parts) if tail_parts else "") + "。"

    # Book or visual — strict 《历史研究》 (no page numbers)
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
    return head + body + ("，" + "，".join(tail_parts) if tail_parts else "") + "。"


def format_chicago_footnote(bib: Dict[str, Any], page_str: str = "") -> str:
    """Format strictly according to Chicago Manual of Style 18th ed. (Notes & Bibliography — Footnote).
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
    pg = normalize_page_range_display(page_str, is_cjk=False)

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
            s += f": {normalize_page_range_display(bib.get('pages') or '', is_cjk=False)}"
        if doi_url:
            s += f", {doi_url}"
        return _end_with_period(s)

    # Book or visual
    head = f"{authors}, " if authors else ""
    s = f"{head}*{title}*"
    if translators:
        tr_fmt = _format_chicago_authors_note(translators) or translators
        s += f", trans. {tr_fmt}"
    pub_bits = []
    if publisher:
        if place and _is_pre_1900_year(year):
            pub_bits.append(f"{place}: {publisher}")
        else:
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
    """Format strictly according to Chicago Manual of Style 18th ed. (Notes & Bibliography — Bibliography).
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
    pages = normalize_page_range_display(bib.get("pages") or "", is_cjk=False)
    doi_url = _format_doi_url(bib.get("doi") or "")

    if cat == "archive":
        if _is_redundant_filename_ref(title, archive_ref):
            archive_ref = ""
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
        tr_fmt = (_format_chicago_authors_note(translators) or translators).rstrip(".")
        s += f" Translated by {tr_fmt}."
    pub_bits = []
    if publisher:
        if place and _is_pre_1900_year(year):
            pub_bits.append(f"{place}: {publisher}")
        else:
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
    """Auto-select 《历史研究》 for Chinese publications and Chicago 18th for foreign-language publications."""
    if is_chinese_bib(bib):
        return format_lishi_footnote(bib, page_str=page_str)
    return format_chicago_footnote(bib, page_str=page_str)


def format_auto_bibliography(bib: Dict[str, Any]) -> str:
    """Auto-select 《历史研究》 for Chinese publications and Chicago 18th for foreign-language publications."""
    if is_chinese_bib(bib):
        return format_lishi_bibliography(bib)
    return format_chicago_bibliography(bib)


def _as_list(val: Any) -> List[Any]:
    if val is None:
        return []
    return val if isinstance(val, list) else [val]


def _mods_text(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, dict):
        return str(node.get("#text") or node.get("text") or "").strip()
    if isinstance(node, list):
        for x in node:
            t = _mods_text(x)
            if t:
                return t
    return ""


def _clean_bib_punct(text: str) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    t = t.strip("[]")
    t = re.sub(r"[\s/:;,]+$", "", t).strip()
    return t


def _extract_year4(text: str) -> str:
    m = re.search(r"(1[4-9]\d{2}|20\d{2})", str(text or ""))
    return m.group(1) if m else ""


def _extract_isbn_digits(text: str) -> str:
    cleaned = re.sub(r"[^0-9Xx]", "", str(text or "")).upper()
    if len(cleaned) >= 13:
        m13 = re.search(r"(97[89]\d{10})", cleaned)
        if m13:
            return m13.group(1)
    if len(cleaned) >= 10:
        m10 = re.search(r"(\d{9}[0-9X])", cleaned)
        if m10:
            return m10.group(1)
    return ""


def _parse_page_span(pages: str) -> Optional[int]:
    m = re.match(r"^\s*(\d+)\s*[-–—]\s*(\d+)\s*$", str(pages or ""))
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if b >= a:
            return (b - a) + 1
    if re.fullmatch(r"\s*\d+\s*", str(pages or "")):
        return 1
    return None


def _is_likely_book_review(item: Dict[str, Any], cand: Dict[str, Any]) -> bool:
    """Detect journal book-review entries returned by Crossref so they don't pollute book/article results."""
    ctype = str(item.get("type") or "").lower()
    if ctype != "journal-article":
        return False
    title = (cand.get("title") or "").strip()
    t_low = title.lower()
    container_low = (cand.get("container_title") or "").lower()
    subtype = str(item.get("subtype") or "").lower()
    if "book-review" in subtype or "review" == subtype:
        return True
    if re.search(r"^(?:book\s+reviews?|reviews?\s+of\b|reviewed\s+works?\b|review\s*:|书评|评《)", t_low):
        return True
    if re.search(r"(?:\bbook\s+review\b|\breviewed\s+work\b)", t_low):
        return True
    # Classic AHR / JAS / Pacific Affairs book review title: "Book Title. By Author Name."
    if re.search(r"[.:,;]\s+by\s+[A-Z\u4e00-\u9fff]", title):
        return True
    if re.search(r"\bby\s+[A-Z][a-z]+\s+[A-Z][a-z]+.*(?:press|pp\.|\$|isbn|\b19\d{2}\b|\b20\d{2}\b)", t_low):
        return True
    span = _parse_page_span(cand.get("pages") or "")
    if span is not None and span <= 3:
        if any(k in container_low for k in ("review", "historical", "history", "journal", "quarterly", "studies", "affairs")):
            if any(k in t_low for k in ("university press", "pp.", "isbn", " by ", "$", "£")) or title.count(":") >= 1 and len(title) > 90:
                return True
    return False


def _parse_harvard_mods_json(data: Any) -> List[Dict[str, Any]]:
    """Parse Harvard LibraryCloud /v2/items.json MODS JSON payload into normalized bibliography candidates."""
    if not isinstance(data, dict):
        return []
    items_node = data.get("items") or {}
    mods_list = _as_list(items_node.get("mods") if isinstance(items_node, dict) else None)
    out: List[Dict[str, Any]] = []
    for mod in mods_list:
        if not isinstance(mod, dict):
            continue
        # Title: prefer primary titleInfo without @type
        t_infos = _as_list(mod.get("titleInfo"))
        primary_ti = None
        for ti in t_infos:
            if isinstance(ti, dict) and not ti.get("@type"):
                primary_ti = ti
                break
        if primary_ti is None and t_infos and isinstance(t_infos[0], dict):
            primary_ti = t_infos[0]
        title = ""
        if isinstance(primary_ti, dict):
            non_sort = _mods_text(primary_ti.get("nonSort"))
            main_t = _mods_text(primary_ti.get("title"))
            sub_t = _mods_text(primary_ti.get("subTitle"))
            full_t = f"{non_sort} {main_t}".strip() if non_sort and not non_sort.endswith(("'", "’")) else f"{non_sort}{main_t}".strip()
            full_t = _clean_bib_punct(full_t)
            if sub_t:
                sub_clean = _clean_bib_punct(sub_t)
                if sub_clean:
                    sep = "：" if _is_cjk(full_t) else ": "
                    full_t = f"{full_t}{sep}{sub_clean}"
            title = full_t
        if not title:
            continue

        # Authors
        authors: List[str] = []
        for nm in _as_list(mod.get("name")):
            if not isinstance(nm, dict):
                continue
            roles = " ".join(_mods_text(rt) for r in _as_list(nm.get("role")) if isinstance(r, dict) for rt in _as_list(r.get("roleTerm"))).lower()
            if any(skip in roles for skip in ("publisher", "printer", "bookseller", "donor", "former owner")):
                continue
            parts = []
            for np in _as_list(nm.get("namePart")):
                if isinstance(np, dict):
                    if np.get("@type") == "date":
                        continue
                    txt = _mods_text(np)
                else:
                    txt = _mods_text(np)
                if txt:
                    parts.append(_clean_bib_punct(txt))
            if parts:
                a_name = " ".join(parts).strip()
                if a_name and a_name not in authors:
                    authors.append(a_name)

        # OriginInfo: place, publisher, year
        place = ""
        publisher = ""
        year = ""
        for oi in _as_list(mod.get("originInfo")):
            if not isinstance(oi, dict):
                continue
            if not place:
                for pl in _as_list(oi.get("place")):
                    if not isinstance(pl, dict):
                        continue
                    for pt in _as_list(pl.get("placeTerm")):
                        if isinstance(pt, dict) and pt.get("@type") == "code":
                            continue
                        val = _clean_bib_punct(_mods_text(pt))
                        if val and not place:
                            place = val
            if not publisher:
                pub = _clean_bib_punct(_mods_text(oi.get("publisher")))
                if pub:
                    publisher = pub
            if not year:
                for dk in ("dateIssued", "copyrightDate", "dateCreated"):
                    y = _extract_year4(_mods_text(oi.get(dk)))
                    if y:
                        year = y
                        break

        isbn = ""
        for ident in _as_list(mod.get("identifier")):
            if isinstance(ident, dict) and str(ident.get("@type") or "").lower() == "isbn":
                isbn = _extract_isbn_digits(_mods_text(ident))
                if isbn:
                    break

        out.append({
            "source": "Harvard Library",
            "category": "book",
            "authors": "; ".join(authors[:4]),
            "translators": "",
            "title": title,
            "container_title": "",
            "volume": "",
            "issue": "",
            "publisher": publisher,
            "place": place,
            "year": year,
            "pages": "",
            "doi": "",
            "isbn": isbn,
            "archive_ref": "",
        })
    return out


def _xml_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _parse_loc_mods_xml(xml_text: str) -> List[Dict[str, Any]]:
    """Parse Library of Congress SRU MODS XML response; gracefully returns [] on HTML rate-limit pages."""
    raw = (xml_text or "").lstrip()
    if not raw.startswith("<"):
        return []
    head_low = raw[:256].lower()
    if "<html" in head_low or "<!doctype html" in head_low:
        return []
    try:
        root = ET.fromstring(raw)
    except Exception:
        return []

    out: List[Dict[str, Any]] = []
    for elem in root.iter():
        if _xml_local(elem.tag) != "mods":
            continue
        title = ""
        for child in elem:
            if _xml_local(child.tag) == "titleInfo" and not child.attrib.get("type"):
                ns = ""
                mt = ""
                st = ""
                for tc in child:
                    lt = _xml_local(tc.tag)
                    txt = (tc.text or "").strip()
                    if lt == "nonSort" and not ns:
                        ns = txt
                    elif lt == "title" and not mt:
                        mt = txt
                    elif lt == "subTitle" and not st:
                        st = txt
                full_t = f"{ns} {mt}".strip() if ns and not ns.endswith(("'", "’")) else f"{ns}{mt}".strip()
                full_t = _clean_bib_punct(full_t)
                if st:
                    sub_clean = _clean_bib_punct(st)
                    if sub_clean:
                        sep = "：" if _is_cjk(full_t) else ": "
                        full_t = f"{full_t}{sep}{sub_clean}"
                if full_t:
                    title = full_t
                    break
        if not title:
            continue

        authors: List[str] = []
        for child in elem:
            if _xml_local(child.tag) != "name":
                continue
            roles = " ".join((r.text or "").lower() for r in child.iter() if _xml_local(r.tag) == "roleTerm")
            if any(skip in roles for skip in ("publisher", "printer", "bookseller")):
                continue
            parts = []
            for nc in child:
                if _xml_local(nc.tag) == "namePart" and nc.attrib.get("type") != "date":
                    txt = _clean_bib_punct(nc.text or "")
                    if txt:
                        parts.append(txt)
            if parts:
                a_name = " ".join(parts).strip()
                if a_name and a_name not in authors:
                    authors.append(a_name)

        place = ""
        publisher = ""
        year = ""
        for child in elem:
            if _xml_local(child.tag) != "originInfo":
                continue
            for oc in child:
                lt = _xml_local(oc.tag)
                if lt == "place" and not place:
                    for pc in oc:
                        if _xml_local(pc.tag) == "placeTerm" and pc.attrib.get("type") != "code":
                            val = _clean_bib_punct(pc.text or "")
                            if val:
                                place = val
                                break
                elif lt == "publisher" and not publisher:
                    publisher = _clean_bib_punct(oc.text or "")
                elif lt in ("dateIssued", "copyrightDate") and not year:
                    year = _extract_year4(oc.text or "")

        isbn = ""
        for child in elem:
            if _xml_local(child.tag) == "identifier" and str(child.attrib.get("type") or "").lower() == "isbn":
                isbn = _extract_isbn_digits(child.text or "")
                if isbn:
                    break

        out.append({
            "source": "Library of Congress",
            "category": "book",
            "authors": "; ".join(authors[:4]),
            "translators": "",
            "title": title,
            "container_title": "",
            "volume": "",
            "issue": "",
            "publisher": publisher,
            "place": place,
            "year": year,
            "pages": "",
            "doi": "",
            "isbn": isbn,
            "archive_ref": "",
        })
    return out


def _lookup_harvard(q: str, isbn_clean: str, is_isbn: bool, net_opts: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    try:
        if is_isbn:
            url = f"https://api.lib.harvard.edu/v2/items.json?identifier={urllib.parse.quote(isbn_clean)}&limit=4"
            res = llm_client._http_json(url, method="GET", timeout=8, net_opts=net_opts)
            return _parse_harvard_mods_json(res)[:4]
        url = f"https://api.lib.harvard.edu/v2/items.json?title={urllib.parse.quote(q)}&limit=5"
        res = llm_client._http_json(url, method="GET", timeout=8, net_opts=net_opts)
        items = _parse_harvard_mods_json(res)
        if not items:
            url2 = f"https://api.lib.harvard.edu/v2/items.json?q={urllib.parse.quote(q)}&limit=5"
            res2 = llm_client._http_json(url2, method="GET", timeout=8, net_opts=net_opts)
            items = _parse_harvard_mods_json(res2)
        return items[:4]
    except Exception:
        return []


def _lookup_loc(q: str, isbn_clean: str, is_isbn: bool, net_opts: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    try:
        if is_isbn:
            cql = f"bath.isbn={isbn_clean}"
        else:
            safe_q = re.sub(r'["\\]', " ", q).strip()[:120]
            if not safe_q:
                return []
            cql = f'dc.title="{safe_q}"'
        url = (
            "https://lx2.loc.gov/sru/lcdb?version=1.1&operation=searchRetrieve"
            f"&query={urllib.parse.quote(cql)}&maximumRecords=4&recordSchema=mods"
        )
        raw = llm_client._http_raw(url, method="GET", timeout=8, net_opts=net_opts)
        return _parse_loc_mods_xml(raw)[:4]
    except Exception:
        return []


def _lookup_crossref(
    q: str,
    doi: str,
    is_book_mode: bool,
    net_opts: Optional[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    normal: List[Dict[str, Any]] = []
    reviews: List[Dict[str, Any]] = []
    try:
        if doi:
            url = f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='')}"
            res = llm_client._http_json(url, method="GET", timeout=10, net_opts=net_opts)
            items = [res.get("message")] if isinstance(res.get("message"), dict) else []
        elif is_book_mode:
            url = (
                "https://api.crossref.org/works"
                "?filter=type:book,type:monograph,type:edited-book,type:reference-book"
                f"&query.bibliographic={urllib.parse.quote(q)}&rows=5"
            )
            res = llm_client._http_json(url, method="GET", timeout=10, net_opts=net_opts)
            items = (res.get("message") or {}).get("items") or []
        else:
            url = f"https://api.crossref.org/works?query.bibliographic={urllib.parse.quote(q)}&rows=8"
            res = llm_client._http_json(url, method="GET", timeout=10, net_opts=net_opts)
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
            if not title:
                continue
            containers = it.get("container-title") or []
            container = containers[0] if containers else ""
            issued = ((it.get("issued") or {}).get("date-parts") or [[]])[0]
            year = str(issued[0]) if issued else ""
            cand = {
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
            }
            if not doi and _is_likely_book_review(it, cand):
                if not is_book_mode:
                    cand["source"] = "Crossref (疑似书评)"
                    reviews.append(cand)
            else:
                normal.append(cand)
    except Exception:
        pass
    return normal, reviews


def _lookup_openlibrary(q: str, isbn_clean: str, is_isbn: bool, net_opts: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        ol_q = f"isbn={urllib.parse.quote(isbn_clean)}" if is_isbn else f"title={urllib.parse.quote(q)}"
        url = f"https://openlibrary.org/search.json?{ol_q}&limit=4"
        res = llm_client._http_json(url, method="GET", timeout=8, net_opts=net_opts)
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
            out.append({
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
    return out


def _dedupe_candidates(cands: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    out: List[Dict[str, Any]] = []
    for c in cands:
        norm_title = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (c.get("title") or "").lower())
        key = (
            norm_title[:80],
            (c.get("year") or "").strip(),
            (c.get("category") or "").strip(),
            (c.get("doi") or "").strip().lower(),
        )
        if not norm_title or key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def lookup_web_bibliography(
    query: str,
    net_opts: Optional[Dict[str, Any]] = None,
    category: str = "",
) -> List[Dict[str, Any]]:
    """Query Harvard LibraryCloud, Library of Congress SRU, Crossref (with book-review filter), and Open Library fallback with zero API key."""
    q = (query or "").strip()
    if not q:
        return []

    doi_m = re.search(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", q)
    doi = doi_m.group(1).rstrip(".,;)") if doi_m else ""
    isbn_clean = re.sub(r"[^0-9Xx]", "", q)
    is_isbn = bool(len(isbn_clean) in (10, 13) and re.fullmatch(r"[0-9Xx]+", isbn_clean))
    cat_hint = (category or "").strip().lower()

    if doi:
        cr_normal, cr_reviews = _lookup_crossref(q, doi, False, net_opts)
        return _dedupe_candidates(cr_normal + cr_reviews)[:8]

    is_book_mode = (cat_hint == "book") or is_isbn
    is_article_mode = (cat_hint == "article") and not is_isbn

    if is_article_mode:
        cr_normal, cr_reviews = _lookup_crossref(q, "", False, net_opts)
        merged = _dedupe_candidates(cr_normal)
        if len(merged) < 6 and cr_reviews:
            merged = _dedupe_candidates(merged + cr_reviews)
        return merged[:8]

    # Concurrent fan-out: Harvard LibraryCloud + Library of Congress SRU + Crossref + Open Library fallback
    harvard_res: List[Dict[str, Any]] = []
    loc_res: List[Dict[str, Any]] = []
    cr_normal: List[Dict[str, Any]] = []
    cr_reviews: List[Dict[str, Any]] = []
    ol_res: List[Dict[str, Any]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        f_harvard = ex.submit(_lookup_harvard, q, isbn_clean, is_isbn, net_opts)
        f_loc = ex.submit(_lookup_loc, q, isbn_clean, is_isbn, net_opts)
        f_cr = ex.submit(_lookup_crossref, q, "", is_book_mode, net_opts)
        f_ol = ex.submit(_lookup_openlibrary, q, isbn_clean, is_isbn, net_opts)
        try:
            harvard_res = f_harvard.result(timeout=12)
        except Exception:
            harvard_res = []
        try:
            loc_res = f_loc.result(timeout=12)
        except Exception:
            loc_res = []
        try:
            cr_normal, cr_reviews = f_cr.result(timeout=12)
        except Exception:
            cr_normal, cr_reviews = [], []
        try:
            ol_res = f_ol.result(timeout=12)
        except Exception:
            ol_res = []

    # Priority: Harvard Library -> Library of Congress -> Crossref (clean) -> Open Library (fallback) -> Crossref suspected reviews (only if general & sparse)
    ordered = harvard_res + loc_res + cr_normal + ol_res
    merged = _dedupe_candidates(ordered)
    if not is_book_mode and len(merged) < 6 and cr_reviews:
        merged = _dedupe_candidates(merged + cr_reviews)
    return merged[:8]


# ---------------- Automatic Background DOI / ISBN / Copyright-Page Bib Extraction ----------------

def extract_doi_from_text(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", text)
    if not m:
        return ""
    doi = m.group(1).rstrip(".,;:)]}>\"'")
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
        cands = lookup_web_bibliography(isbn, net_opts=net_opts, category="book")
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
