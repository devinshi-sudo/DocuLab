"""
DocuLab v4.0 — Zero-Dependency Native Word (.docx) OOXML Exporter.

Generates 100% standard Microsoft Word (.docx) documents using only Python's
standard library (zipfile + html.parser + xml.sax.saxutils), including:
  - Native Word bottom-of-page footnotes (word/footnotes.xml) with automatic renumbering
  - True italics (<w:i/>) for Chicago 18th book/journal titles (*...*)
  - Academic format presets:
      1. lishi_journal : 《历史研究》 / 国内核心期刊投稿格式
      2. chicago_en    : Chicago Manual of Style 18th ed. (Notes & Bibliography)
      3. thesis_cn     : 通用学位论文格式（章节自动分页 + 标准标题层级 + 页码）
"""

import base64
import io
import json
import os
import re
import struct
import zipfile
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

from core import storage

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"

DOCX_PRESETS: Dict[str, Dict[str, Any]] = {
    "lishi_journal": {
        "label": "《历史研究》/ 国内核心期刊",
        "page_w": 11906,  # A4
        "page_h": 16838,
        "margin_top": 1440,
        "margin_bottom": 1440,
        "margin_left": 1800,
        "margin_right": 1800,
        "font_ascii": "Times New Roman",
        "font_east_asia": "宋体",
        "heading_font_east_asia": "黑体",
        "quote_font_east_asia": "楷体",
        "body_sz": 24,  # 12pt (小四)
        "quote_sz": 21,  # 10.5pt (五号)
        "fn_sz": 18,  # 9pt (小五)
        "line_spacing": 360,  # 1.5x
        "first_line_indent": 480,  # ~2 chars
        "section_page_break": False,
        "bib_heading": "参考文献",
        "abstract_label": "内容提要：",
        "keywords_label": "关键词：",
    },
    "chicago_en": {
        "label": "Chicago 18th 英文期刊 / 书稿",
        "page_w": 12240,  # US Letter
        "page_h": 15840,
        "margin_top": 1440,
        "margin_bottom": 1440,
        "margin_left": 1440,
        "margin_right": 1440,
        "font_ascii": "Times New Roman",
        "font_east_asia": "宋体",
        "heading_font_east_asia": "黑体",
        "quote_font_east_asia": "Times New Roman",
        "body_sz": 24,  # 12pt
        "quote_sz": 24,  # 12pt single-spaced
        "fn_sz": 20,  # 10pt
        "line_spacing": 480,  # double-spaced
        "first_line_indent": 720,  # 0.5 inch
        "section_page_break": False,
        "bib_heading": "Bibliography",
        "abstract_label": "Abstract: ",
        "keywords_label": "Keywords: ",
    },
    "thesis_cn": {
        "label": "学位论文通用格式（自动分页与目录样式）",
        "page_w": 11906,  # A4
        "page_h": 16838,
        "margin_top": 1417,  # 2.5 cm
        "margin_bottom": 1417,
        "margin_left": 1701,  # 3.0 cm
        "margin_right": 1417,  # 2.5 cm
        "font_ascii": "Times New Roman",
        "font_east_asia": "宋体",
        "heading_font_east_asia": "黑体",
        "quote_font_east_asia": "楷体",
        "body_sz": 24,  # 12pt (小四)
        "quote_sz": 21,  # 10.5pt (五号)
        "fn_sz": 18,  # 9pt (小五)
        "line_spacing": 360,  # 1.5x
        "first_line_indent": 480,
        "section_page_break": True,
        "bib_heading": "参考文献",
        "abstract_label": "摘要：",
        "keywords_label": "关键词：",
    },
}

_ITALIC_SPLIT_RE = re.compile(r"\*([^*]+)\*")


def _xml_text_run(
    text: str,
    bold: bool = False,
    italic: bool = False,
    underline: bool = False,
    sz: Optional[int] = None,
    font_ascii: Optional[str] = None,
    font_east_asia: Optional[str] = None,
) -> str:
    if not text:
        return ""
    rpr_parts: List[str] = []
    if font_ascii or font_east_asia:
        fa = xml_escape(font_ascii or "Times New Roman")
        fe = xml_escape(font_east_asia or "宋体")
        rpr_parts.append(f'<w:rFonts w:ascii="{fa}" w:hAnsi="{fa}" w:eastAsia="{fe}" w:cs="{fa}"/>')
    if bold:
        rpr_parts.append("<w:b/>")
    if italic:
        rpr_parts.append("<w:i/>")
    if underline:
        rpr_parts.append('<w:u w:val="single"/>')
    if sz:
        rpr_parts.append(f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/>')
    rpr = f"<w:rPr>{''.join(rpr_parts)}</w:rPr>" if rpr_parts else ""

    lines = text.split("\n")
    out_parts: List[str] = []
    for idx, line in enumerate(lines):
        if idx > 0:
            out_parts.append("<w:br/>")
        if line:
            out_parts.append(f'<w:t xml:space="preserve">{xml_escape(line)}</w:t>')
    if not out_parts:
        return ""
    return f"<w:r>{rpr}{''.join(out_parts)}</w:r>"


def _markdown_italics_to_runs(
    text: str,
    sz: int,
    font_ascii: str,
    font_east_asia: str,
) -> str:
    """Convert `*Book Title*` markers (used by Chicago 18th formatter) into native OOXML italic runs."""
    if not text:
        return ""
    runs: List[str] = []
    pos = 0
    for m in _ITALIC_SPLIT_RE.finditer(text):
        if m.start() > pos:
            runs.append(_xml_text_run(text[pos : m.start()], sz=sz, font_ascii=font_ascii, font_east_asia=font_east_asia))
        runs.append(
            _xml_text_run(m.group(1), italic=True, sz=sz, font_ascii=font_ascii, font_east_asia=font_east_asia)
        )
        pos = m.end()
    if pos < len(text):
        runs.append(_xml_text_run(text[pos:], sz=sz, font_ascii=font_ascii, font_east_asia=font_east_asia))
    return "".join(runs)


class _SectionHtmlParser(HTMLParser):
    """Parse safe WYSIWYG HTML into structured paragraph blocks with inline runs and footnote refs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: List[Dict[str, Any]] = []
        self._cur_block: Optional[Dict[str, Any]] = None
        self._bold = 0
        self._italic = 0
        self._underline = 0
        self._in_fn_span = 0
        self._skip_acad_depth = 0

    def _ensure_block(self, btype: str = "p") -> Dict[str, Any]:
        if self._cur_block is None:
            self._cur_block = {"type": btype, "items": []}
        return self._cur_block

    def _flush_block(self) -> None:
        if self._cur_block is not None:
            if self._cur_block["items"]:
                self.blocks.append(self._cur_block)
            self._cur_block = None

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if self._skip_acad_depth > 0:
            if t == "div":
                self._skip_acad_depth += 1
            return
        if t == "div" and attr_map.get("data-acad-type") in ("table", "figure") and attr_map.get("data-block-json"):
            self._flush_block()
            acad_type = attr_map.get("data-acad-type")
            raw_b64 = attr_map.get("data-block-json") or ""
            try:
                payload = json.loads(base64.b64decode(raw_b64).decode("utf-8"))
                if isinstance(payload, dict):
                    self.blocks.append({"type": f"acad_{acad_type}", "data": payload, "items": []})
            except Exception:
                pass
            self._skip_acad_depth = 1
            return
        if t in ("p", "div", "h1", "h2", "h3", "h4", "blockquote"):
            self._flush_block()
            btype = "p"
            if t in ("h1", "h2"):
                btype = "h2"
            elif t in ("h3", "h4"):
                btype = "h3"
            elif t == "blockquote":
                btype = "blockquote"
            self._cur_block = {"type": btype, "items": []}
        elif t in ("strong", "b"):
            self._bold += 1
        elif t in ("em", "i"):
            self._italic += 1
        elif t == "u":
            self._underline += 1
        elif t == "br":
            blk = self._ensure_block("p")
            blk["items"].append({"kind": "br"})
        elif t == "span":
            fn_id = attr_map.get("data-fn-id", "").strip()
            if fn_id:
                blk = self._ensure_block("p")
                blk["items"].append({"kind": "footnote", "fn_id": fn_id})
                self._in_fn_span += 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._skip_acad_depth > 0:
            if t == "div":
                self._skip_acad_depth -= 1
            return
        if t in ("p", "div", "h1", "h2", "h3", "h4", "blockquote"):
            self._flush_block()
        elif t in ("strong", "b"):
            self._bold = max(0, self._bold - 1)
        elif t in ("em", "i"):
            self._italic = max(0, self._italic - 1)
        elif t == "u":
            self._underline = max(0, self._underline - 1)
        elif t == "span" and self._in_fn_span > 0:
            self._in_fn_span -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_acad_depth > 0 or self._in_fn_span > 0 or not data:
            return
        # Collapse raw HTML formatting newlines unless intentional
        cleaned = data.replace("\r\n", "\n").replace("\r", "\n")
        if not cleaned.strip() and self._cur_block is None:
            return
        blk = self._ensure_block("p")
        blk["items"].append(
            {
                "kind": "text",
                "text": cleaned,
                "bold": self._bold > 0,
                "italic": self._italic > 0,
                "underline": self._underline > 0,
            }
        )

    def finish(self) -> List[Dict[str, Any]]:
        self._flush_block()
        return self.blocks


def _build_styles_xml(cfg: Dict[str, Any]) -> str:
    fa = xml_escape(cfg["font_ascii"])
    fe = xml_escape(cfg["font_east_asia"])
    hfe = xml_escape(cfg["heading_font_east_asia"])
    qfe = xml_escape(cfg["quote_font_east_asia"])
    bsz = cfg["body_sz"]
    qsz = cfg["quote_sz"]
    fsz = cfg["fn_sz"]
    lsp = cfg["line_spacing"]
    indent = cfg["first_line_indent"]

    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W_NS}">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="{fa}" w:hAnsi="{fa}" w:eastAsia="{fe}" w:cs="{fa}"/>
        <w:sz w:val="{bsz}"/><w:szCs w:val="{bsz}"/>
        <w:lang w:val="en-US" w:eastAsia="zh-CN"/>
      </w:rPr>
    </w:rPrDefault>
    <w:pPrDefault>
      <w:pPr>
        <w:spacing w:line="{lsp}" w:lineRule="auto"/>
      </w:pPr>
    </w:pPrDefault>
  </w:docDefaults>

  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
    <w:pPr>
      <w:spacing w:after="0" w:line="{lsp}" w:lineRule="auto"/>
      <w:ind w:firstLine="{indent}"/>
    </w:pPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Title">
    <w:name w:val="Title"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:jc w:val="center"/>
      <w:ind w:firstLine="0"/>
      <w:spacing w:before="120" w:after="200" w:line="320" w:lineRule="auto"/>
    </w:pPr>
    <w:rPr>
      <w:rFonts w:ascii="{fa}" w:hAnsi="{fa}" w:eastAsia="{hfe}" w:cs="{fa}"/>
      <w:b/>
      <w:sz w:val="36"/><w:szCs w:val="36"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/>
    <w:basedOn w:val="Normal"/>
    <w:next w:val="Normal"/>
    <w:pPr>
      <w:keepNext/>
      <w:ind w:firstLine="0"/>
      <w:spacing w:before="280" w:after="120" w:line="320" w:lineRule="auto"/>
      <w:outlineLvl w:val="0"/>
    </w:pPr>
    <w:rPr>
      <w:rFonts w:ascii="{fa}" w:hAnsi="{fa}" w:eastAsia="{hfe}" w:cs="{fa}"/>
      <w:b/>
      <w:sz w:val="28"/><w:szCs w:val="28"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Heading2">
    <w:name w:val="heading 2"/>
    <w:basedOn w:val="Normal"/>
    <w:next w:val="Normal"/>
    <w:pPr>
      <w:keepNext/>
      <w:ind w:firstLine="0"/>
      <w:spacing w:before="200" w:after="80" w:line="300" w:lineRule="auto"/>
      <w:outlineLvl w:val="1"/>
    </w:pPr>
    <w:rPr>
      <w:rFonts w:ascii="{fa}" w:hAnsi="{fa}" w:eastAsia="{hfe}" w:cs="{fa}"/>
      <w:b/>
      <w:sz w:val="24"/><w:szCs w:val="24"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Heading3">
    <w:name w:val="heading 3"/>
    <w:basedOn w:val="Normal"/>
    <w:next w:val="Normal"/>
    <w:pPr>
      <w:keepNext/>
      <w:ind w:firstLine="0"/>
      <w:spacing w:before="160" w:after="60" w:line="280" w:lineRule="auto"/>
      <w:outlineLvl w:val="2"/>
    </w:pPr>
    <w:rPr>
      <w:rFonts w:ascii="{fa}" w:hAnsi="{fa}" w:eastAsia="{hfe}" w:cs="{fa}"/>
      <w:b/>
      <w:sz w:val="24"/><w:szCs w:val="24"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Quote">
    <w:name w:val="Quote"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:ind w:left="720" w:right="360" w:firstLine="0"/>
      <w:spacing w:before="120" w:after="120" w:line="280" w:lineRule="auto"/>
    </w:pPr>
    <w:rPr>
      <w:rFonts w:ascii="{fa}" w:hAnsi="{fa}" w:eastAsia="{qfe}" w:cs="{fa}"/>
      <w:sz w:val="{qsz}"/><w:szCs w:val="{qsz}"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Bibliography">
    <w:name w:val="Bibliography"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:ind w:left="480" w:hanging="480"/>
      <w:spacing w:after="80" w:line="300" w:lineRule="auto"/>
    </w:pPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="FootnoteText">
    <w:name w:val="footnote text"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:ind w:firstLine="0"/>
      <w:spacing w:after="40" w:line="240" w:lineRule="auto"/>
    </w:pPr>
    <w:rPr>
      <w:rFonts w:ascii="{fa}" w:hAnsi="{fa}" w:eastAsia="{fe}" w:cs="{fa}"/>
      <w:sz w:val="{fsz}"/><w:szCs w:val="{fsz}"/>
    </w:rPr>
  </w:style>

  <w:style w:type="character" w:styleId="FootnoteReference">
    <w:name w:val="footnote reference"/>
    <w:rPr>
      <w:vertAlign w:val="superscript"/>
    </w:rPr>
  </w:style>
</w:styles>'''


def _build_footnotes_xml(rendered_footnotes: List[Dict[str, Any]], cfg: Dict[str, Any]) -> str:
    fa = cfg["font_ascii"]
    fe = cfg["font_east_asia"]
    fsz = cfg["fn_sz"]

    entries: List[str] = [
        '''  <w:footnote w:type="separator" w:id="-1">
    <w:p><w:r><w:separator/></w:r></w:p>
  </w:footnote>''',
        '''  <w:footnote w:type="continuationSeparator" w:id="0">
    <w:p><w:r><w:continuationSeparator/></w:r></w:p>
  </w:footnote>''',
    ]

    for fn in rendered_footnotes:
        num = int(fn["number"])
        text = (fn.get("formatted_text") or "").strip()
        runs_xml = _markdown_italics_to_runs(text, sz=fsz, font_ascii=fa, font_east_asia=fe)
        entries.append(
            f'''  <w:footnote w:id="{num}">
    <w:p>
      <w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr>
      <w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>
      <w:r><w:t xml:space="preserve"> </w:t></w:r>
      {runs_xml}
    </w:p>
  </w:footnote>'''
        )

    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:footnotes xmlns:w="{W_NS}">
{chr(10).join(entries)}
</w:footnotes>'''


def _build_footer_xml(cfg: Dict[str, Any]) -> str:
    fa = xml_escape(cfg["font_ascii"])
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:ftr xmlns:w="{W_NS}">
  <w:p>
    <w:pPr><w:jc w:val="center"/><w:ind w:firstLine="0"/></w:pPr>
    <w:r>
      <w:rPr><w:rFonts w:ascii="{fa}" w:hAnsi="{fa}"/><w:sz w:val="20"/></w:rPr>
      <w:fldChar w:fldCharType="begin"/>
    </w:r>
    <w:r>
      <w:rPr><w:rFonts w:ascii="{fa}" w:hAnsi="{fa}"/><w:sz w:val="20"/></w:rPr>
      <w:instrText xml:space="preserve"> PAGE </w:instrText>
    </w:r>
    <w:r>
      <w:rPr><w:rFonts w:ascii="{fa}" w:hAnsi="{fa}"/><w:sz w:val="20"/></w:rPr>
      <w:fldChar w:fldCharType="separate"/>
    </w:r>
    <w:r>
      <w:rPr><w:rFonts w:ascii="{fa}" w:hAnsi="{fa}"/><w:sz w:val="20"/></w:rPr>
      <w:t>1</w:t>
    </w:r>
    <w:r>
      <w:rPr><w:rFonts w:ascii="{fa}" w:hAnsi="{fa}"/><w:sz w:val="20"/></w:rPr>
      <w:fldChar w:fldCharType="end"/>
    </w:r>
  </w:p>
</w:ftr>'''


def _detect_image_size(data: bytes) -> Tuple[int, int]:
    """Detect (width, height) in pixels for PNG, JPEG, GIF, WebP using only Python stdlib."""
    if not data or len(data) < 16:
        return (800, 500)
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        if w > 0 and h > 0:
            return (w, h)
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        w, h = struct.unpack("<HH", data[6:10])
        if w > 0 and h > 0:
            return (w, h)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8X" and len(data) >= 30:
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            if w > 0 and h > 0:
                return (w, h)
        elif chunk == b"VP8 " and len(data) >= 30:
            w, h = struct.unpack("<HH", data[26:30])
            w &= 0x3FFF
            h &= 0x3FFF
            if w > 0 and h > 0:
                return (w, h)
        elif chunk == b"VP8L" and len(data) >= 25:
            bits = struct.unpack("<I", data[21:25])[0]
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            if w > 0 and h > 0:
                return (w, h)
    if data[:2] == b"\xff\xd8":
        idx = 2
        n = len(data)
        while idx + 4 < n:
            if data[idx] != 0xFF:
                idx += 1
                continue
            marker = data[idx + 1]
            idx += 2
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if idx + 2 > n:
                break
            seg_len = struct.unpack(">H", data[idx:idx + 2])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if idx + 7 <= n:
                    h, w = struct.unpack(">HH", data[idx + 3:idx + 7])
                    if w > 0 and h > 0:
                        return (w, h)
                break
            idx += max(2, seg_len)
    return (800, 500)


def _load_writer_image_bytes(src: str) -> Tuple[Optional[bytes], str]:
    """Resolve image bytes and extension ('png'|'jpg'|'gif'|'webp') from local writer media, document file, or data URI."""
    s = (src or "").strip()
    if not s:
        return None, ""
    if s.startswith("data:image/"):
        m = re.match(r"^data:image/([a-z0-9+.-]+);base64,(.+)$", s, re.IGNORECASE | re.DOTALL)
        if m:
            ext = m.group(1).lower().replace("jpeg", "jpg")
            try:
                return base64.b64decode(m.group(2)), ext
            except Exception:
                return None, ""
    if s.startswith("/api/writer/media/"):
        fname = s[len("/api/writer/media/"):].split("?", 1)[0].strip()
        if re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", fname) and ".." not in fname:
            p = storage.UPLOADS_DIR / "writer_media" / fname
            if p.exists() and p.is_file():
                ext = p.suffix.lstrip(".").lower().replace("jpeg", "jpg") or "png"
                return p.read_bytes(), ext
    if s.startswith("/api/documents/") and s.endswith("/file"):
        parts = s.split("/")
        if len(parts) >= 4:
            doc = storage.get_document(parts[3])
            if doc and doc.get("file_path") and os.path.exists(doc["file_path"]):
                fpath = doc["file_path"]
                ext = os.path.splitext(fpath)[1].lstrip(".").lower().replace("jpeg", "jpg") or "png"
                if ext in ("png", "jpg", "gif", "webp"):
                    with open(fpath, "rb") as fh:
                        return fh.read(), ext
    return None, ""


def _build_docx_three_line_table(
    data: Dict[str, Any],
    table_num: int,
    cfg: Dict[str, Any],
    is_en_style: bool,
) -> List[str]:
    """Build native OOXML three-line academic table (caption above, 1.5pt top/bottom, 0.75pt header-bottom, no vertical rules, source/note below)."""
    out: List[str] = []
    fa = cfg["font_ascii"]
    fe = cfg["font_east_asia"]
    he = cfg["heading_font_east_asia"]
    fn_sz = cfg["fn_sz"]
    cell_sz = max(18, cfg["body_sz"] - 3)
    content_w = max(5000, cfg["page_w"] - cfg["margin_left"] - cfg["margin_right"])

    title = (data.get("title") or "").strip()
    source = (data.get("source") or "").strip()
    note = (data.get("note") or "").strip()
    headers = data.get("headers") if isinstance(data.get("headers"), list) else []
    rows = data.get("rows") if isinstance(data.get("rows"), list) else []
    col_count = max(len(headers), max((len(r) for r in rows if isinstance(r, list)), default=0), 1)
    if not headers:
        headers = [f"列{i + 1}" for i in range(col_count)]
    col_w = content_w // col_count

    label_prefix = f"Table {table_num}." if is_en_style else f"表{table_num}"
    cap_text = f"{label_prefix} {title}".strip() if title else label_prefix
    cap_jc = "left" if is_en_style else "center"
    out.append(
        f'<w:p><w:pPr><w:jc w:val="{cap_jc}"/><w:keepNext/>'
        f'<w:spacing w:before="180" w:after="80" w:line="280" w:lineRule="auto"/>'
        f'<w:ind w:firstLine="0"/></w:pPr>'
        f'{_xml_text_run(cap_text, bold=True, sz=cell_sz, font_ascii=fa, font_east_asia=he)}</w:p>'
    )

    grid_cols = "".join(f'<w:gridCol w:w="{col_w}"/>' for _ in range(col_count))
    tbl_pr = (
        f'<w:tblPr>'
        f'<w:tblW w:w="{content_w}" w:type="dxa"/>'
        f'<w:jc w:val="center"/>'
        f'<w:tblBorders>'
        f'<w:top w:val="single" w:sz="12" w:space="0" w:color="000000"/>'
        f'<w:bottom w:val="single" w:sz="12" w:space="0" w:color="000000"/>'
        f'<w:left w:val="none"/><w:right w:val="none"/>'
        f'<w:insideH w:val="none"/><w:insideV w:val="none"/>'
        f'</w:tblBorders>'
        f'<w:tblCellMar>'
        f'<w:top w:w="70" w:type="dxa"/><w:bottom w:w="70" w:type="dxa"/>'
        f'<w:left w:w="100" w:type="dxa"/><w:right w:w="100" w:type="dxa"/>'
        f'</w:tblCellMar>'
        f'</w:tblPr>'
    )

    tr_xml_list: List[str] = []
    h_cells = []
    for ci in range(col_count):
        val = str(headers[ci] if ci < len(headers) else "").strip()
        h_cells.append(
            f'<w:tc><w:tcPr><w:tcW w:w="{col_w}" w:type="dxa"/>'
            f'<w:tcBorders><w:bottom w:val="single" w:sz="6" w:space="0" w:color="000000"/></w:tcBorders>'
            f'<w:vAlign w:val="center"/></w:tcPr>'
            f'<w:p><w:pPr><w:jc w:val="center"/><w:spacing w:before="0" w:after="0" w:line="260" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr>'
            f'{_xml_text_run(val, bold=True, sz=cell_sz, font_ascii=fa, font_east_asia=he)}</w:p></w:tc>'
        )
    tr_xml_list.append(f'<w:tr><w:trPr><w:tblHeader/><w:cantSplit/></w:trPr>{"".join(h_cells)}</w:tr>')

    for row in rows:
        if not isinstance(row, list):
            continue
        b_cells = []
        for ci in range(col_count):
            val = str(row[ci] if ci < len(row) else "").strip()
            jc = "left" if ci == 0 else "center"
            b_cells.append(
                f'<w:tc><w:tcPr><w:tcW w:w="{col_w}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr>'
                f'<w:p><w:pPr><w:jc w:val="{jc}"/><w:spacing w:before="0" w:after="0" w:line="260" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr>'
                f'{_xml_text_run(val, sz=cell_sz, font_ascii=fa, font_east_asia=fe)}</w:p></w:tc>'
            )
        tr_xml_list.append(f'<w:tr><w:trPr><w:cantSplit/></w:trPr>{"".join(b_cells)}</w:tr>')

    out.append(f'<w:tbl>{tbl_pr}<w:tblGrid>{grid_cols}</w:tblGrid>{"".join(tr_xml_list)}</w:tbl>')

    if source:
        src_prefix = "Source: " if is_en_style else "资料来源："
        src_runs = _markdown_italics_to_runs(f"{src_prefix}{source}", sz=fn_sz, font_ascii=fa, font_east_asia=fe)
        out.append(
            f'<w:p><w:pPr><w:spacing w:before="60" w:after="40" w:line="260" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr>{src_runs}</w:p>'
        )
    if note:
        note_prefix = "Note: " if is_en_style else "注："
        note_runs = _markdown_italics_to_runs(f"{note_prefix}{note}", sz=fn_sz, font_ascii=fa, font_east_asia=fe)
        out.append(
            f'<w:p><w:pPr><w:spacing w:before="20" w:after="140" w:line="260" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr>{note_runs}</w:p>'
        )
    elif not source:
        out.append('<w:p><w:pPr><w:spacing w:before="0" w:after="100"/></w:pPr></w:p>')
    return out


def _build_docx_figure(
    data: Dict[str, Any],
    fig_num: int,
    cfg: Dict[str, Any],
    is_en_style: bool,
    media_files: List[Tuple[str, str, bytes]],
    next_rid_box: List[int],
    next_docpr_box: List[int],
) -> List[str]:
    """Build native OOXML embedded figure (<w:drawing>) with caption and source/note below."""
    out: List[str] = []
    fa = cfg["font_ascii"]
    fe = cfg["font_east_asia"]
    he = cfg["heading_font_east_asia"]
    fn_sz = cfg["fn_sz"]
    cap_sz = max(18, cfg["body_sz"] - 3)
    content_w_twips = max(5000, cfg["page_w"] - cfg["margin_left"] - cfg["margin_right"])
    content_h_twips = max(6000, cfg["page_h"] - cfg["margin_top"] - cfg["margin_bottom"])

    src = (data.get("src") or "").strip()
    title = (data.get("title") or "").strip()
    source = (data.get("source") or "").strip()
    note = (data.get("note") or "").strip()
    try:
        width_pct = int(data.get("width_pct") or 75)
    except Exception:
        width_pct = 75
    width_pct = max(30, min(100, width_pct))

    img_bytes, ext = _load_writer_image_bytes(src)
    if img_bytes:
        px_w, px_h = _detect_image_size(img_bytes)
        max_w_emu = int(content_w_twips * 635 * (width_pct / 100.0))
        max_h_emu = int(content_h_twips * 635 * 0.62)
        cx = max_w_emu
        cy = max(1, int(cx * (px_h / max(1, px_w))))
        if cy > max_h_emu:
            cy = max_h_emu
            cx = max(1, int(cy * (px_w / max(1, px_h))))

        rid_num = next_rid_box[0]
        next_rid_box[0] += 1
        docpr_id = next_docpr_box[0]
        next_docpr_box[0] += 1
        rid = f"rId{rid_num}"
        media_name = f"image{len(media_files) + 1}.{ext}"
        media_files.append((rid, media_name, img_bytes))

        drawing_xml = (
            f'<w:r><w:drawing>'
            f'<wp:inline distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{cx}" cy="{cy}"/>'
            f'<wp:docPr id="{docpr_id}" name="Figure {fig_num}"/>'
            f'<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
            f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:pic>'
            f'<pic:nvPicPr><pic:cNvPr id="0" name="{xml_escape(media_name)}"/><pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
            f'</pic:pic></a:graphicData></a:graphic>'
            f'</wp:inline></w:drawing></w:r>'
        )
        out.append(
            f'<w:p><w:pPr><w:jc w:val="center"/><w:keepNext/>'
            f'<w:spacing w:before="160" w:after="60"/><w:ind w:firstLine="0"/></w:pPr>{drawing_xml}</w:p>'
        )
    else:
        out.append(
            f'<w:p><w:pPr><w:jc w:val="center"/><w:keepNext/><w:ind w:firstLine="0"/></w:pPr>'
            f'{_xml_text_run("[图片文件缺失，请重新上传]", italic=True, sz=fn_sz, font_ascii=fa, font_east_asia=fe)}</w:p>'
        )

    label_prefix = f"Figure {fig_num}." if is_en_style else f"图{fig_num}"
    cap_text = f"{label_prefix} {title}".strip() if title else label_prefix
    cap_jc = "left" if is_en_style else "center"
    out.append(
        f'<w:p><w:pPr><w:jc w:val="{cap_jc}"/>'
        f'<w:spacing w:before="40" w:after="40" w:line="260" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr>'
        f'{_xml_text_run(cap_text, bold=True, sz=cap_sz, font_ascii=fa, font_east_asia=he)}</w:p>'
    )
    if source:
        src_prefix = "Source: " if is_en_style else "资料来源："
        src_runs = _markdown_italics_to_runs(f"{src_prefix}{source}", sz=fn_sz, font_ascii=fa, font_east_asia=fe)
        out.append(
            f'<w:p><w:pPr><w:jc w:val="{cap_jc}"/><w:spacing w:before="20" w:after="40" w:line="260" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr>{src_runs}</w:p>'
        )
    if note:
        note_prefix = "Note: " if is_en_style else "注："
        note_runs = _markdown_italics_to_runs(f"{note_prefix}{note}", sz=fn_sz, font_ascii=fa, font_east_asia=fe)
        out.append(
            f'<w:p><w:pPr><w:jc w:val="{cap_jc}"/><w:spacing w:before="20" w:after="140" w:line="260" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr>{note_runs}</w:p>'
        )
    return out


def export_manuscript_to_docx_bytes(
    manuscript: Dict[str, Any],
    preset_override: Optional[str] = None,
) -> bytes:
    """Build a complete, standards-compliant .docx file in memory and return its bytes."""
    preset_key = preset_override or manuscript.get("docx_preset") or "lishi_journal"
    cfg = dict(DOCX_PRESETS.get(preset_key, DOCX_PRESETS["lishi_journal"]))
    typo = manuscript.get("typography") or {}
    if isinstance(typo, dict):
        if typo.get("font_cn"):
            cfg["font_east_asia"] = str(typo["font_cn"]).strip()
        if typo.get("font_en"):
            cfg["font_ascii"] = str(typo["font_en"]).strip()
        if typo.get("font_size_pt"):
            try:
                pt = float(typo["font_size_pt"])
                if 9.0 <= pt <= 20.0:
                    cfg["body_sz"] = int(round(pt * 2))
            except Exception:
                pass
        if typo.get("line_height"):
            try:
                lh = float(typo["line_height"])
                if 1.2 <= lh <= 2.6:
                    cfg["line_spacing"] = int(round(lh * 240))
            except Exception:
                pass
        if "first_line_indent" in typo and not bool(typo["first_line_indent"]):
            cfg["first_line_indent"] = 0

    fa = cfg["font_ascii"]
    fe = cfg["font_east_asia"]
    bsz = cfg["body_sz"]

    fn_num_map: Dict[str, int] = manuscript.get("footnote_numbers") or {}
    rendered_footnotes: List[Dict[str, Any]] = manuscript.get("rendered_footnotes") or []
    bibliography: List[Dict[str, Any]] = manuscript.get("bibliography") or []

    body_paragraphs: List[str] = []
    media_files: List[Tuple[str, str, bytes]] = []
    next_rid_box = [5]
    next_docpr_box = [1]
    table_counter = 0
    figure_counter = 0
    is_en_style = (preset_key == "chicago_en") or (str(manuscript.get("citation_style") or "").lower() == "chicago")

    # 1. Title & Subtitle & Author
    title = (manuscript.get("title") or "未命名论文").strip()
    body_paragraphs.append(
        f'<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr>{_xml_text_run(title)}</w:p>'
    )
    subtitle = (manuscript.get("subtitle") or "").strip()
    if subtitle:
        body_paragraphs.append(
            f'<w:p><w:pPr><w:jc w:val="center"/><w:ind w:firstLine="0"/><w:spacing w:after="120"/></w:pPr>'
            f'{_xml_text_run(subtitle, sz=26, font_ascii=fa, font_east_asia=fe)}</w:p>'
        )
    author = (manuscript.get("author") or "").strip()
    if author:
        body_paragraphs.append(
            f'<w:p><w:pPr><w:jc w:val="center"/><w:ind w:firstLine="0"/><w:spacing w:after="240"/></w:pPr>'
            f'{_xml_text_run(author, sz=bsz, font_ascii=fa, font_east_asia=fe)}</w:p>'
        )

    # 2. Abstract & Keywords
    abstract = (manuscript.get("abstract") or "").strip()
    if abstract:
        body_paragraphs.append(
            f'<w:p><w:pPr><w:ind w:firstLine="0"/><w:spacing w:before="80" w:after="100" w:line="300" w:lineRule="auto"/></w:pPr>'
            f'{_xml_text_run(cfg["abstract_label"], bold=True, sz=cfg["quote_sz"], font_ascii=fa, font_east_asia=fe)}'
            f'{_xml_text_run(abstract, sz=cfg["quote_sz"], font_ascii=fa, font_east_asia=fe)}</w:p>'
        )
    keywords = (manuscript.get("keywords") or "").strip()
    if keywords:
        body_paragraphs.append(
            f'<w:p><w:pPr><w:ind w:firstLine="0"/><w:spacing w:after="200" w:line="300" w:lineRule="auto"/></w:pPr>'
            f'{_xml_text_run(cfg["keywords_label"], bold=True, sz=cfg["quote_sz"], font_ascii=fa, font_east_asia=fe)}'
            f'{_xml_text_run(keywords, sz=cfg["quote_sz"], font_ascii=fa, font_east_asia=fe)}</w:p>'
        )

    # 3. Sections
    sections = manuscript.get("sections") or []
    for sec_idx, sec in enumerate(sections):
        sec_title = (sec.get("title") or "").strip()
        if sec_title:
            pb = "<w:pageBreakBefore/>" if (cfg["section_page_break"] and sec_idx > 0) else ""
            body_paragraphs.append(
                f'<w:p><w:pPr><w:pStyle w:val="Heading1"/>{pb}</w:pPr>{_xml_text_run(sec_title)}</w:p>'
            )
        parser = _SectionHtmlParser()
        parser.feed(sec.get("content_html") or "")
        blocks = parser.finish()
        for blk in blocks:
            btype = blk["type"]
            if btype == "acad_table":
                table_counter += 1
                body_paragraphs.extend(_build_docx_three_line_table(blk.get("data") or {}, table_counter, cfg, is_en_style))
                continue
            if btype == "acad_figure":
                figure_counter += 1
                body_paragraphs.extend(
                    _build_docx_figure(blk.get("data") or {}, figure_counter, cfg, is_en_style, media_files, next_rid_box, next_docpr_box)
                )
                continue
            style_id = "Normal"
            if btype == "h2":
                style_id = "Heading2"
            elif btype == "h3":
                style_id = "Heading3"
            elif btype == "blockquote":
                style_id = "Quote"

            runs_xml: List[str] = []
            for item in blk["items"]:
                kind = item["kind"]
                if kind == "text":
                    runs_xml.append(
                        _xml_text_run(
                            item["text"],
                            bold=item["bold"],
                            italic=item["italic"],
                            underline=item["underline"],
                        )
                    )
                elif kind == "br":
                    runs_xml.append("<w:r><w:br/></w:r>")
                elif kind == "footnote":
                    fid = item["fn_id"]
                    fnum = fn_num_map.get(fid)
                    if fnum is not None:
                        runs_xml.append(
                            f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
                            f'<w:footnoteReference w:id="{fnum}"/></w:r>'
                        )
            if runs_xml:
                body_paragraphs.append(
                    f'<w:p><w:pPr><w:pStyle w:val="{style_id}"/></w:pPr>{"".join(runs_xml)}</w:p>'
                )

    # 4. Bibliography
    if bibliography:
        pb = "<w:pageBreakBefore/>" if cfg["section_page_break"] else ""
        body_paragraphs.append(
            f'<w:p><w:pPr><w:pStyle w:val="Heading1"/>{pb}</w:pPr>{_xml_text_run(cfg["bib_heading"])}</w:p>'
        )
        for entry in bibliography:
            ftext = (entry.get("formatted_text") or "").strip()
            if not ftext:
                continue
            runs = _markdown_italics_to_runs(ftext, sz=bsz, font_ascii=fa, font_east_asia=fe)
            body_paragraphs.append(
                f'<w:p><w:pPr><w:pStyle w:val="Bibliography"/></w:pPr>{runs}</w:p>'
            )

    # 5. Section properties (page size, margins, footer reference)
    sect_pr = (
        f'<w:sectPr>'
        f'<w:footerReference w:type="default" r:id="rId3"/>'
        f'<w:pgSz w:w="{cfg["page_w"]}" w:h="{cfg["page_h"]}"/>'
        f'<w:pgMar w:top="{cfg["margin_top"]}" w:right="{cfg["margin_right"]}" '
        f'w:bottom="{cfg["margin_bottom"]}" w:left="{cfg["margin_left"]}" '
        f'w:header="720" w:footer="720" w:gutter="0"/>'
        f'</w:sectPr>'
    )

    document_xml = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:wp="{WP_NS}" xmlns:a="{A_NS}" xmlns:pic="{PIC_NS}">
  <w:body>
    {chr(10).join(body_paragraphs)}
    {sect_pr}
  </w:body>
</w:document>'''

    content_types_xml = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Default Extension="png" ContentType="image/png"/>
  <Default Extension="jpg" ContentType="image/jpeg"/>
  <Default Extension="jpeg" ContentType="image/jpeg"/>
  <Default Extension="gif" ContentType="image/gif"/>
  <Default Extension="webp" ContentType="image/webp"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
  <Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>
  <Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>
  <Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>
</Types>'''

    root_rels_xml = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>'''

    media_rels_xml = "".join(
        f'  <Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{mname}"/>\n'
        for rid, mname, _ in media_files
    )
    doc_rels_xml = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>
  <Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>
  <Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>
{media_rels_xml}</Relationships>'''

    settings_xml = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:settings xmlns:w="{W_NS}">
  <w:footnotePr>
    <w:footnote w:id="-1"/>
    <w:footnote w:id="0"/>
  </w:footnotePr>
  <w:compat>
    <w:compatSetting w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" w:val="15"/>
  </w:compat>
</w:settings>'''

    styles_xml = _build_styles_xml(cfg)
    footnotes_xml = _build_footnotes_xml(rendered_footnotes, cfg)
    footer_xml = _build_footer_xml(cfg)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml.encode("utf-8"))
        zf.writestr("_rels/.rels", root_rels_xml.encode("utf-8"))
        zf.writestr("word/document.xml", document_xml.encode("utf-8"))
        zf.writestr("word/_rels/document.xml.rels", doc_rels_xml.encode("utf-8"))
        zf.writestr("word/styles.xml", styles_xml.encode("utf-8"))
        zf.writestr("word/footnotes.xml", footnotes_xml.encode("utf-8"))
        zf.writestr("word/footer1.xml", footer_xml.encode("utf-8"))
        zf.writestr("word/settings.xml", settings_xml.encode("utf-8"))
        for _rid, _mname, _mbytes in media_files:
            zf.writestr(f"word/media/{_mname}", _mbytes)
    return buf.getvalue()
