"""
DocuLab v3.5 — Obsidian & Academic Export Engine (macOS & Windows compatible).
Produces clean, scannable, publication-grade Obsidian Markdown with YAML frontmatter tags,
selective notes-only sync (for large MinerU books kept in local SQLite), cumulative
(append-only) syncing with per-page personal research notes (`user_note`), in-place
per-page revision updates, and one-click Project MOC (`《项目名》_研究总览.md`) sync.
"""

import csv
import hashlib
import html
import io
import os
import re
import shutil
import urllib.parse
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Tuple


_BIB_CAT_LABELS = {
    "book": "专著",
    "journal": "期刊论文",
    "archive": "原始档案",
    "newspaper": "报刊",
    "collection": "文集析出",
    "other": "文献",
}


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", (name or "未命名文献").strip())
    return cleaned[:100] or "未命名文献"


def _sanitize_tag_segment(text: str) -> str:
    cleaned = re.sub(r'[\s#/\\:*?"<>|·,，。()（）【】]+', "_", (text or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned[:40] or "未分类"


def _yaml_escape(val: str) -> str:
    s = str(val or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").strip()
    return f'"{s}"'


def _wikilinks(items: List[str]) -> str:
    return " · ".join(f"[[{item.split(' (')[0].split('（')[0].strip()}]]" for item in items if item and item.strip())


def _short_hash(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:12]


def _resolve_annotation_span(text: str, ann: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    """Resolve an annotation's [start, end) in plain text, gracefully re-anchoring if offsets drifted."""
    if not text:
        return None
    n = len(text)
    s = max(0, min(n, int(ann.get("start_offset") or 0)))
    e = max(s, min(n, int(ann.get("end_offset") or s)))
    anchor = str(ann.get("anchor_text") or "")
    if e > s and (not anchor or text[s:e] == anchor):
        return s, e
    if not anchor:
        return (s, e) if e > s else None
    prefix = str(ann.get("prefix_context") or "")
    suffix = str(ann.get("suffix_context") or "")
    if prefix or suffix:
        combo = f"{prefix}{anchor}{suffix}"
        pos = text.find(combo)
        if pos >= 0:
            ns = pos + len(prefix)
            return ns, ns + len(anchor)
    # Fallback: find occurrence of anchor closest to original start_offset
    best = None
    best_dist = 10**9
    idx = text.find(anchor, 0)
    while idx >= 0:
        dist = abs(idx - s)
        if dist < best_dist:
            best_dist = dist
            best = (idx, idx + len(anchor))
        idx = text.find(anchor, idx + 1)
    return best


def _wrap_md_inline(chunk: str, is_bold: bool, has_hl: bool, text_color: str) -> str:
    if not chunk:
        return ""
    if not (is_bold or has_hl or text_color):
        return chunk
    lines = chunk.split("\n")
    out_lines = []
    for ln in lines:
        if not ln.strip():
            out_lines.append(ln)
            continue
        lead_len = len(ln) - len(ln.lstrip(" \t"))
        trail_len = len(ln) - len(ln.rstrip(" \t"))
        lead = ln[:lead_len]
        trail = ln[len(ln) - trail_len:] if trail_len else ""
        core = ln[lead_len:len(ln) - trail_len] if trail_len else ln[lead_len:]
        if text_color:
            safe_col = re.sub(r'[^#a-zA-Z0-9(),.%\s-]', '', text_color).strip()
            if safe_col:
                core = f'<span style="color:{safe_col}">{core}</span>'
        if is_bold:
            core = f"**{core}**"
        if has_hl:
            core = f"=={core}=="
        out_lines.append(f"{lead}{core}{trail}")
    return "\n".join(out_lines)


def apply_annotations_to_markdown(text: str, annotations: List[Dict[str, Any]]) -> str:
    """Apply independent-layer formatting & Word-style comments to plain text for Markdown/Obsidian export."""
    if not text or not annotations:
        return text or ""
    resolved = []
    for ann in annotations:
        if not isinstance(ann, dict):
            continue
        has_any = bool(
            ann.get("is_bold")
            or (ann.get("highlight_color") or "").strip()
            or (ann.get("text_color") or "").strip()
            or (ann.get("comment") or "").strip()
        )
        if not has_any:
            continue
        span = _resolve_annotation_span(text, ann)
        if not span:
            continue
        s, e = span
        if e > s:
            resolved.append((s, e, ann))
    if not resolved:
        return text

    points = sorted(set([0, len(text)] + [s for s, _, _ in resolved] + [e for _, e, _ in resolved]))
    parts: List[str] = []
    for i in range(len(points) - 1):
        ps, pe = points[i], points[i + 1]
        if pe <= ps:
            continue
        seg_txt = text[ps:pe]
        active = [ann for s, e, ann in resolved if s <= ps and e >= pe]
        if not active:
            parts.append(seg_txt)
        else:
            is_bold = any(bool(a.get("is_bold")) for a in active)
            has_comment = any(bool((a.get("comment") or "").strip()) for a in active)
            has_hl = has_comment or any(bool((a.get("highlight_color") or "").strip()) for a in active)
            txt_color = ""
            for a in active:
                tc = (a.get("text_color") or "").strip()
                if tc:
                    txt_color = tc
            parts.append(_wrap_md_inline(seg_txt, is_bold=is_bold, has_hl=has_hl, text_color=txt_color))
        # Emit Obsidian inline comments right after the end of their annotated span
        ending_comments = [
            (ann.get("comment") or "").strip()
            for s, e, ann in resolved
            if e == pe and (ann.get("comment") or "").strip()
        ]
        for cm in ending_comments:
            clean_cm = cm.replace("%%", "% %").replace("\r\n", " ").replace("\n", " ").strip()
            if clean_cm:
                parts.append(f" %%{clean_cm}%%")
    return "".join(parts)


_HTML_HL_COLORS = {
    "yellow": "rgba(253, 224, 71, 0.45)",
    "green": "rgba(134, 239, 172, 0.42)",
    "blue": "rgba(147, 197, 253, 0.42)",
    "pink": "rgba(249, 168, 212, 0.42)",
}


def apply_annotations_to_html(text: str, annotations: List[Dict[str, Any]]) -> str:
    """Render annotated plain text as escaped HTML with inline formatting and comment tooltips."""
    if not text:
        return ""
    if not annotations:
        return html.escape(text).replace("\n", "<br>")
    resolved = []
    for ann in annotations:
        if not isinstance(ann, dict):
            continue
        span = _resolve_annotation_span(text, ann)
        if span and span[1] > span[0]:
            resolved.append((span[0], span[1], ann))
    if not resolved:
        return html.escape(text).replace("\n", "<br>")
    points = sorted(set([0, len(text)] + [s for s, _, _ in resolved] + [e for _, e, _ in resolved]))
    parts: List[str] = []
    for i in range(len(points) - 1):
        ps, pe = points[i], points[i + 1]
        if pe <= ps:
            continue
        raw_chunk = html.escape(text[ps:pe]).replace("\n", "<br>")
        active = [ann for s, e, ann in resolved if s <= ps and e >= pe]
        if not active:
            parts.append(raw_chunk)
            continue
        styles = []
        if any(bool(a.get("is_bold")) for a in active):
            styles.append("font-weight:700")
        hl_col = ""
        txt_col = ""
        comments = []
        for a in active:
            if (a.get("highlight_color") or "").strip():
                hl_col = (a.get("highlight_color") or "").strip()
            if (a.get("text_color") or "").strip():
                txt_col = (a.get("text_color") or "").strip()
            if (a.get("comment") or "").strip():
                comments.append((a.get("comment") or "").strip())
        if hl_col and hl_col in _HTML_HL_COLORS:
            styles.append(f"background:{_HTML_HL_COLORS[hl_col]};padding:0 2px;border-radius:3px")
        if txt_col:
            safe_col = re.sub(r'[^#a-zA-Z0-9(),.%\s-]', '', txt_col).strip()
            if safe_col:
                styles.append(f"color:{safe_col}")
        if comments:
            styles.append("border-bottom:1.5px dashed #d97706")
        title_attr = f' title="批注：{html.escape("；".join(comments))}"' if comments else ""
        style_attr = f' style="{";".join(styles)}"' if styles else ""
        parts.append(f"<span{style_attr}{title_attr}>{raw_chunk}</span>")
    return "".join(parts)


def _segment_annotations(annotations: Optional[List[Dict[str, Any]]], seg: Dict[str, Any], idx: int, field: str) -> List[Dict[str, Any]]:
    if not annotations:
        return []
    seg_id = str(seg.get("id") or f"page_{idx}")
    return [
        a for a in annotations
        if isinstance(a, dict) and str(a.get("segment_id") or "") == seg_id and str(a.get("field") or "") == field
    ]


def _seg_markers(
    doc_id: str,
    seg: Dict[str, Any],
    idx: int,
    fallback_src: str,
    annotations: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, str]:
    src_ref = (seg.get("source_ref") or fallback_src or f"page_{idx}").strip()
    ref_hash = _short_hash(f"{doc_id}|{src_ref}")
    seg_id = str(seg.get("id") or f"page_{idx}")
    seg_anns = [a for a in (annotations or []) if isinstance(a, dict) and str(a.get("segment_id") or "") == seg_id]
    ann_sig = "|".join(
        f"{a.get('field')}:{a.get('start_offset')}-{a.get('end_offset')}:{int(bool(a.get('is_bold')))}:"
        f"{a.get('highlight_color','')}:{a.get('text_color','')}:{a.get('comment','')}"
        for a in seg_anns
    )
    content_hash = _short_hash(
        f"{doc_id}|{src_ref}|{(seg.get('original') or '').strip()}|{(seg.get('translation') or '').strip()}|"
        f"{(seg.get('note') or '').strip()}|{(seg.get('user_note') or '').strip()}|{ann_sig}"
    )
    return ref_hash, content_hash


def _filter_segments_for_sync(
    segments: List[Dict[str, Any]],
    notes_only: bool = False,
    annotations: Optional[List[Dict[str, Any]]] = None,
) -> List[Tuple[int, Dict[str, Any]]]:
    """Return list of (1-based original index, seg) filtered by notes_only when enabled.

    When notes_only=True, keeps any page that has either a personal user_note OR
    at least one v3.9.0 text annotation (highlight, text color, bold, or Word-style comment).
    """
    ann_seg_ids = set()
    for a in (annotations or []):
        if not isinstance(a, dict):
            continue
        if a.get("is_bold") or (a.get("highlight_color") or "").strip() or (a.get("text_color") or "").strip() or (a.get("comment") or "").strip():
            sid = str(a.get("segment_id") or "").strip()
            if sid:
                ann_seg_ids.add(sid)
    out: List[Tuple[int, Dict[str, Any]]] = []
    for idx, seg in enumerate(segments or [], 1):
        if not isinstance(seg, dict):
            continue
        if notes_only:
            has_user_note = bool((seg.get("user_note") or "").strip())
            seg_id = str(seg.get("id") or f"page_{idx}")
            has_ann = seg_id in ann_seg_ids
            if not (has_user_note or has_ann):
                continue
        out.append((idx, seg))
    return out


def resolve_target_note_name(doc: Dict[str, Any], custom_note_name: str = "") -> Tuple[str, str]:
    """
    Determine the target Obsidian note filename (without .md) and display title:
    1. If user specified custom_note_name -> use it.
    2. If document is a PDF -> use PDF title (all pages of the same PDF accumulate in one note).
    3. If document was imported from a folder (filename contains '/' or '\\') ->
       use the immediate folder name (all images in the same folder accumulate in one note).
    4. Otherwise -> use document title.
    """
    if custom_note_name and custom_note_name.strip():
        clean = sanitize_filename(custom_note_name.strip())
        return clean, custom_note_name.strip()

    filename = (doc.get("filename") or "").strip()
    mime = (doc.get("mime_type") or "").lower()
    is_pdf = ("pdf" in mime) or filename.lower().endswith(".pdf")

    if is_pdf:
        title = (doc.get("title") or Path(filename).stem or "未命名文献").strip()
        return sanitize_filename(title), title

    norm_fn = filename.replace("\\", "/")
    if "/" in norm_fn:
        parent_name = PurePosixPath(norm_fn).parent.name.strip()
        if parent_name and parent_name not in (".", ".."):
            return sanitize_filename(parent_name), parent_name

    title = (doc.get("title") or (Path(filename).stem if filename else "未命名文献")).strip()
    return sanitize_filename(title), title


def _build_yaml_frontmatter(
    doc: Dict[str, Any],
    project: Optional[Dict[str, Any]] = None,
    display_title: str = "",
    notes_only: bool = False,
) -> List[str]:
    proj_name = (project or {}).get("name") or "默认项目"
    bib = doc.get("bib") or {}
    cat_key = (bib.get("category") or "other").strip().lower()
    cat_label = _BIB_CAT_LABELS.get(cat_key, "文献")
    era = (doc.get("era") or bib.get("year") or "").strip()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    tags = [
        f"DocuLab/{_sanitize_tag_segment(cat_label)}",
        f"课题/{_sanitize_tag_segment(proj_name)}",
    ]
    if notes_only:
        tags.append("DocuLab/精华摘录")

    fm = [
        "---",
        f"title: {_yaml_escape(display_title or doc.get('title', '未命名文献'))}",
        f"project: {_yaml_escape(proj_name)}",
        f"category: {_yaml_escape(cat_label)}",
        f"source_lang: {_yaml_escape(doc.get('source_lang', '自动识别'))}",
        f"target_lang: {_yaml_escape(doc.get('target_lang', '简体中文'))}",
    ]
    if era:
        fm.append(f"era: {_yaml_escape(era)}")
    if notes_only:
        fm.append('sync_scope: "notes_only"')
    fm.append("tags:")
    for t in tags:
        fm.append(f"  - {t}")
    fm.append(f"synced_at: {_yaml_escape(now_str)}")
    fm.append("---")
    fm.append("")
    return fm


def _render_segment_block(
    seg: Dict[str, Any],
    idx: int,
    source_file: str,
    template: str,
    doc_id: str,
    sync_label: str = "",
    annotations: Optional[List[Dict[str, Any]]] = None,
) -> List[str]:
    src_ref = seg.get("source_ref") or source_file
    ref_hash, content_hash = _seg_markers(doc_id, seg, idx, source_file, annotations=annotations)
    pdf_page = seg.get("pdf_page")
    page_label = f"PDF 第 {pdf_page} 页" if pdf_page else f"第 {idx} 页"
    meta_parts = [f"来源：`{src_ref}`"]
    if sync_label:
        meta_parts.append(sync_label)
    start_marker = f"<!-- ss-seg-start:{ref_hash} ss-seg:{content_hash} -->"
    end_marker = f"<!-- ss-seg-end:{ref_hash} -->"

    orig_raw = seg.get("original") or ""
    trans_raw = seg.get("translation") or ""
    orig = apply_annotations_to_markdown(orig_raw, _segment_annotations(annotations, seg, idx, "original")).strip()
    trans = apply_annotations_to_markdown(trans_raw, _segment_annotations(annotations, seg, idx, "translation")).strip()
    note = (seg.get("note") or "").strip()
    user_note = (seg.get("user_note") or "").strip()

    lines: List[str] = [
        start_marker,
        f"### {page_label}",
        f"<sub>{' · '.join(meta_parts)}</sub>",
        "",
    ]

    if template == "callout":
        if orig:
            lines.append("> [!quote] 原文")
            for ol in orig.splitlines():
                lines.append(f"> {ol}")
            lines.append("")
        if trans:
            lines.append("> [!success] 译文")
            for tl in trans.splitlines():
                lines.append(f"> {tl}")
            lines.append("")
    elif template == "interlinear":
        if orig:
            for ol in orig.splitlines():
                lines.append(f"> {ol}")
            lines.append("")
        if trans:
            lines.append(trans)
            lines.append("")
    else:
        o = orig.replace("|", "\\|").replace("\n", "<br>")
        t = trans.replace("|", "\\|").replace("\n", "<br>")
        lines.append("| 原文 (Original) | 译文 (Translation) |")
        lines.append("| :--- | :--- |")
        lines.append(f"| {o} | {t} |")
        lines.append("")

    if note:
        lines.append("> [!note] 校注提示")
        for nl in note.splitlines():
            lines.append(f"> {nl}")
        lines.append("")
    if user_note:
        lines.append("> [!tip] 个人研究笔记")
        for ul in user_note.splitlines():
            lines.append(f"> {ul}")
        lines.append("")

    lines.append(end_marker)
    lines.append("")
    return lines


def generate_obsidian_markdown(
    doc: Dict[str, Any],
    project: Optional[Dict[str, Any]] = None,
    template: str = "table",
    image_rel_link: Optional[str] = None,
    note_title_override: Optional[str] = None,
    notes_only: bool = False,
) -> str:
    entities = doc.get("entities") or {}
    people = entities.get("people") or []
    places = entities.get("places") or []
    dates = entities.get("dates") or []
    orgs = entities.get("organizations") or []
    terms = entities.get("terms") or []
    total_entities = len(people) + len(places) + len(dates) + len(orgs) + len(terms)

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    source_file = doc.get("filename") or "手工录入"
    citation = (doc.get("source_citation") or "").strip()
    era = (doc.get("era") or "").strip()
    display_title = note_title_override or doc.get("title", "未命名文献")
    doc_id = str(doc.get("id") or "doc")

    all_segments = doc.get("segments") or []
    selected_segments = _filter_segments_for_sync(all_segments, notes_only=notes_only, annotations=doc.get("annotations"))

    meta_row1 = [
        f"**项目**：{(project or {}).get('name', '默认项目')}",
        f"**语种**：{doc.get('source_lang', '自动识别')} → {doc.get('target_lang', '简体中文')}",
    ]
    if era:
        meta_row1.append(f"**年代**：{era}")

    meta_row2 = [f"**原件**：`{source_file}`"]
    if citation and citation != source_file:
        meta_row2.append(f"**出处/馆藏**：{citation}")
    if notes_only:
        meta_row2.append(f"**同步模式**：仅精华笔记页（{len(selected_segments)} / {len(all_segments)} 页，全文常驻本地 DocuLab 数据库）")

    lines = _build_yaml_frontmatter(doc, project, display_title=display_title, notes_only=notes_only)
    lines.extend([
        f"# {display_title}",
        "",
        "> [!info] 档案信息",
        f"> {' ｜ '.join(meta_row1)}",
        f"> {' ｜ '.join(meta_row2)}",
        "",
    ])

    if (doc.get("summary") or "").strip():
        lines.extend([f"> **提要**：{doc.get('summary').strip()}", ""])

    if image_rel_link:
        lines.extend([f"![[{image_rel_link}]]", ""])

    if total_entities > 0:
        fold = "-" if total_entities > 6 else "+"
        lines.append(f"> [!example]{fold} 历史实体索引（共 {total_entities} 项）")
        if people:
            lines.append(f"> - **人物**：{_wikilinks(people)}")
        if places:
            lines.append(f"> - **地点**：{_wikilinks(places)}")
        if dates:
            lines.append(f"> - **纪年**：{' · '.join(dates)}")
        if orgs:
            lines.append(f"> - **机构**：{_wikilinks(orgs)}")
        if terms:
            lines.append(f"> - **术语**：{_wikilinks(terms)}")
        lines.append("")

    section_heading = "## 个人笔记与摘录精华页" if notes_only else "## 原文与译文对照"
    lines.extend([section_heading, ""])

    if notes_only and not selected_segments:
        lines.extend([
            "> *本文献当前尚无逐页个人笔记；全文已永久保存在本地 DocuLab 数据库中，后续在研读工作台添加笔记后再次同步即可自动增量写入本页。*",
            "",
        ])
    else:
        doc_anns = doc.get("annotations") or []
        for idx, seg in selected_segments:
            lines.extend(_render_segment_block(seg, idx, source_file, template, doc_id, sync_label=f"同步于 {now_str}", annotations=doc_anns))

    notes_text = (doc.get("notes") or "").strip()
    has_per_page_notes = any((s.get("user_note") or "").strip() for s in all_segments if isinstance(s, dict))
    if notes_text and not has_per_page_notes:
        note_hash = _short_hash(f"{doc_id}|{notes_text}")
        lines.extend([
            f"<!-- ss-note:{note_hash} -->",
            f"> [!tip] 研究笔记（同步于 {now_str}）",
            *[f"> {nl}" for nl in notes_text.splitlines()],
            "",
        ])

    return "\n".join(lines)


def generate_project_moc_markdown(
    project: Dict[str, Any],
    documents: List[Dict[str, Any]],
    note_links_map: Dict[str, str],
) -> str:
    """Generate a Project MOC (`《项目名》_研究总览.md`) for Obsidian."""
    proj_name = (project.get("name") or "研究项目").strip()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    proj_tag = _sanitize_tag_segment(proj_name)

    lines: List[str] = [
        "---",
        f"title: {_yaml_escape(f'《{proj_name}》研究总览')}",
        f"project: {_yaml_escape(proj_name)}",
        "tags:",
        "  - DocuLab/项目总览",
        f"  - 课题/{proj_tag}",
        f"synced_at: {_yaml_escape(now_str)}",
        "---",
        "",
        f"# 《{proj_name}》研究总览（MOC）",
        "",
        "> [!info] 课题背景",
        f"> **历史时期**：{project.get('era') or '未标注'} ｜ **已同步文献**：{len(documents)} 篇 ｜ **更新于**：{now_str}",
    ]
    if (project.get("description") or "").strip():
        lines.append(f"> **项目简介**：{project.get('description').strip()}")
    if ((project.get("domain_memory") or project.get("memory_prompt") or "") or "").strip():
        lines.append(f"> **研究提示**：{(project.get('domain_memory') or project.get('memory_prompt') or '').strip()}")
    lines.append("")

    # Group documents by bibliographic category
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for d in documents:
        cat_key = ((d.get("bib") or {}).get("category") or "other").strip().lower()
        cat_label = _BIB_CAT_LABELS.get(cat_key, "文献")
        grouped.setdefault(cat_label, []).append(d)

    lines.extend(["## 文献书目与笔记索引", ""])
    if not documents:
        lines.extend(["*（本项目暂无已处理文献）*", ""])
    else:
        for cat_label, cat_docs in grouped.items():
            lines.append(f"### {cat_label}（{len(cat_docs)}）")
            lines.append("")
            for d in cat_docs:
                note_stem = note_links_map.get(d["id"]) or resolve_target_note_name(d)[0]
                segs = d.get("segments") or []
                note_pages = sum(1 for s in segs if isinstance(s, dict) and (s.get("user_note") or "").strip())
                cite = (d.get("source_citation") or "").strip()
                meta = f"（{len(segs)} 页" + (f" · {note_pages} 条个人笔记" if note_pages else "") + "）"
                cite_part = f" — {cite}" if cite and cite != (d.get("filename") or "") else ""
                lines.append(f"- [[{note_stem}]] {meta}{cite_part}")
            lines.append("")

    glossary = project.get("glossary") or []
    valid_terms = [g for g in glossary if isinstance(g, dict) and (g.get("source") or "").strip()]
    if valid_terms:
        lines.extend([
            f"## 项目专名术语表（共 {len(valid_terms)} 条）",
            "",
            "| 原文专名 | 统一译名 | 语境说明 |",
            "| :--- | :--- | :--- |",
        ])
        for g in valid_terms:
            s = str(g.get("source") or "").replace("|", "\\|")
            t = str(g.get("target") or "").replace("|", "\\|")
            n = str(g.get("note") or "").replace("|", "\\|")
            lines.append(f"| {s} | {t} | {n} |")
        lines.append("")

    return "\n".join(lines)


def generate_project_bundle_markdown(
    project: Dict[str, Any],
    documents: List[Dict[str, Any]],
    template: str = "table",
) -> str:
    """Export all documents in a project into one consolidated bilingual Markdown with clean hierarchy."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# {project.get('name', '研究项目')} · 史料双语对照汇编",
        "",
        f"> 共收录 **{len(documents)}** 份档案 ｜ 导出时间：{now_str}",
        "",
    ]
    for i, doc in enumerate(documents, 1):
        src_file = doc.get("filename") or "手工录入"
        cite = (doc.get("source_citation") or "").strip()
        meta_bits = [f"原件：`{src_file}`", f"{doc.get('source_lang', '')} → {doc.get('target_lang', '')}"]
        if cite and cite != src_file:
            meta_bits.insert(1, f"出处：{cite}")
        lines.extend([
            f"## {i}. {doc.get('title', '未命名文献')}",
            f"<sub>{' ｜ '.join(meta_bits)}</sub>",
            "",
        ])
        if (doc.get("summary") or "").strip():
            lines.extend([f"> **提要**：{doc.get('summary').strip()}", ""])
        segs = doc.get("segments") or []
        if not segs:
            lines.extend(["*（暂无识别文本）*", ""])
            continue
        doc_anns = doc.get("annotations") or []
        for idx, seg in enumerate(segs, 1):
            lines.extend(_render_segment_block(seg, idx, src_file, template, str(doc.get("id") or f"doc_{i}"), annotations=doc_anns))
    return "\n".join(lines)


def write_to_obsidian_vault(
    doc: Dict[str, Any],
    project: Optional[Dict[str, Any]],
    vault_path: str,
    subfolder: str = "DocuLabSources",
    template: str = "table",
    copy_image: bool = True,
    append_mode: bool = True,
    custom_note_name: str = "",
    notes_only: bool = False,
    attachments_dir: str = "attachments",
) -> Dict[str, Any]:
    vault = Path(os.path.expanduser(vault_path.strip()))
    if not vault_path.strip() or not vault.exists() or not vault.is_dir():
        raise RuntimeError(f"Obsidian Vault 目录不存在或无效：{vault_path}")

    sub = subfolder.strip().strip("/\\")
    target_dir = vault / sub if sub else vault
    target_dir.mkdir(parents=True, exist_ok=True)

    target_note_stem, display_title = resolve_target_note_name(doc, custom_note_name=custom_note_name)
    doc_safe_name = sanitize_filename(doc.get("title", "未命名文献"))
    image_rel_link = None


    all_segments = doc.get("segments") or []
    selected_segments = _filter_segments_for_sync(all_segments, notes_only=notes_only, annotations=doc.get("annotations"))
    should_copy_img = copy_image and (not notes_only or len(selected_segments) > 0)

    if should_copy_img and doc.get("file_path") and os.path.exists(doc["file_path"]):
        ext = Path(doc["file_path"]).suffix or ".png"
        att_clean = (attachments_dir or "attachments").strip().replace("\\", "/")
        if att_clean.startswith("/"):
            attach_dir = vault / att_clean.lstrip("/")
            rel_prefix = att_clean.lstrip("/").rstrip("/")
        else:
            attach_dir = (target_dir / att_clean).resolve()
            try:
                rel_prefix = attach_dir.relative_to(vault.resolve()).as_posix()
            except Exception:
                rel_prefix = att_clean.strip("/")
        attach_dir.mkdir(parents=True, exist_ok=True)
        img_filename = f"{doc_safe_name}{ext}"
        shutil.copy2(doc["file_path"], attach_dir / img_filename)
        image_rel_link = f"{rel_prefix}/{img_filename}" if rel_prefix else img_filename

    note_path = target_dir / f"{target_note_stem}.md"
    rel_note = note_path.relative_to(vault).as_posix()
    obsidian_uri = f"obsidian://open?vault={urllib.parse.quote(vault.name)}&file={urllib.parse.quote(rel_note)}"

    all_segments = doc.get("segments") or []
    selected_segments = _filter_segments_for_sync(all_segments, notes_only=notes_only, annotations=doc.get("annotations"))

    if (not append_mode) or (not note_path.exists()):
        md_content = generate_obsidian_markdown(
            doc,
            project,
            template=template,
            image_rel_link=image_rel_link,
            note_title_override=display_title,
            notes_only=notes_only,
        )
        note_path.write_text(md_content, encoding="utf-8")
        return {
            "saved_path": str(note_path),
            "obsidian_uri": obsidian_uri,
            "markdown": md_content,
            "mode": "created" if append_mode else "overwritten",
            "note_filename": f"{target_note_stem}.md",
            "note_stem": target_note_stem,
            "appended_segments": len(selected_segments),
            "updated_segments": 0,
            "notes_only": notes_only,
        }

    existing_md = note_path.read_text(encoding="utf-8")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    source_file = doc.get("filename") or "手工录入"
    doc_id = str(doc.get("id") or "doc")

    new_seg_blocks: List[str] = []
    appended_seg_count = 0
    updated_seg_count = 0

    doc_anns = doc.get("annotations") or []
    for idx, seg in selected_segments:
        ref_hash, content_hash = _seg_markers(doc_id, seg, idx, source_file, annotations=doc_anns)
        if f"ss-seg:{content_hash}" in existing_md:
            continue

        block_pattern = re.compile(
            rf"<!-- ss-seg-start:{re.escape(ref_hash)}[^>]*-->.*?<!-- ss-seg-end:{re.escape(ref_hash)} -->",
            re.DOTALL,
        )
        if block_pattern.search(existing_md):
            replacement = "\n".join(
                _render_segment_block(seg, idx, source_file, template, doc_id, sync_label=f"更新于 {now_str}", annotations=doc_anns)
            ).rstrip()
            existing_md = block_pattern.sub(lambda _m: replacement, existing_md, count=1)
            updated_seg_count += 1
        else:
            new_seg_blocks.extend(
                _render_segment_block(seg, idx, source_file, template, doc_id, sync_label=f"同步于 {now_str}", annotations=doc_anns)
            )
            appended_seg_count += 1

    notes_text = (doc.get("notes") or "").strip()
    has_per_page_notes = any((s.get("user_note") or "").strip() for s in all_segments if isinstance(s, dict))
    note_hash = _short_hash(f"{doc_id}|{notes_text}") if (notes_text and not has_per_page_notes) else ""
    has_new_doc_note = bool(note_hash and (f"ss-note:{note_hash}" not in existing_md))
    has_new_image = bool(image_rel_link and (f"![[{image_rel_link}]]" not in existing_md))

    if appended_seg_count == 0 and updated_seg_count == 0 and not has_new_doc_note and not has_new_image:
        return {
            "saved_path": str(note_path),
            "obsidian_uri": obsidian_uri,
            "markdown": existing_md,
            "mode": "unchanged",
            "note_filename": f"{target_note_stem}.md",
            "note_stem": target_note_stem,
            "appended_segments": 0,
            "updated_segments": 0,
            "notes_only": notes_only,
        }

    new_full_md = existing_md
    if new_seg_blocks or has_new_doc_note or has_new_image:
        append_lines: List[str] = ["", "---", ""]
        is_different_doc_entry = sanitize_filename(doc.get("title", "")) != target_note_stem
        if is_different_doc_entry and (appended_seg_count > 0 or has_new_image):
            append_lines.extend([
                f"## {doc.get('title', '未命名文献')}",
                f"<sub>来源：`{source_file}` · 同步于 {now_str}</sub>",
                "",
            ])
            if (doc.get("summary") or "").strip():
                append_lines.extend([f"> **提要**：{doc.get('summary').strip()}", ""])
        if has_new_image:
            append_lines.extend([f"![[{image_rel_link}]]", ""])
        if new_seg_blocks:
            append_lines.extend(new_seg_blocks)
        if has_new_doc_note:
            append_lines.extend([
                f"<!-- ss-note:{note_hash} -->",
                f"> [!tip] 研究笔记（来源：`{doc.get('title', source_file)}` · 同步于 {now_str}）",
                *[f"> {nl}" for nl in notes_text.splitlines()],
                "",
            ])
        new_full_md = existing_md.rstrip() + "\n" + "\n".join(append_lines).rstrip() + "\n"
    else:
        new_full_md = existing_md.rstrip() + "\n"

    note_path.write_text(new_full_md, encoding="utf-8")

    mode = "appended" if (appended_seg_count > 0 or has_new_image or has_new_doc_note) else "updated"
    return {
        "saved_path": str(note_path),
        "obsidian_uri": obsidian_uri,
        "markdown": new_full_md,
        "mode": mode,
        "note_filename": f"{target_note_stem}.md",
        "note_stem": target_note_stem,
        "appended_segments": appended_seg_count,
        "updated_segments": updated_seg_count,
        "notes_only": notes_only,
    }


def write_project_to_obsidian_vault(
    project: Dict[str, Any],
    documents: List[Dict[str, Any]],
    vault_path: str,
    subfolder: str = "DocuLabSources",
    template: str = "table",
    copy_image: bool = True,
    append_mode: bool = True,
    notes_only: bool = False,
    attachments_dir: str = "attachments",
) -> Dict[str, Any]:
    """Incrementally sync all processed documents in a project and maintain a Project MOC index."""
    vault = Path(os.path.expanduser(vault_path.strip()))
    if not vault_path.strip() or not vault.exists() or not vault.is_dir():
        raise RuntimeError(f"Obsidian Vault 目录不存在或无效：{vault_path}")

    sub = subfolder.strip().strip("/\\")
    target_dir = vault / sub if sub else vault
    target_dir.mkdir(parents=True, exist_ok=True)

    processed_docs = [d for d in documents if (d.get("segments") or [])]
    created_docs = 0
    updated_docs = 0
    unchanged_docs = 0
    note_links_map: Dict[str, str] = {}

    for d in processed_docs:
        res = write_to_obsidian_vault(
            doc=d,
            project=project,
            vault_path=vault_path,
            subfolder=subfolder,
            template=template,
            copy_image=copy_image,
            append_mode=append_mode,
            custom_note_name="",
            notes_only=notes_only,
            attachments_dir=attachments_dir,
        )
        note_links_map[d["id"]] = res.get("note_stem") or resolve_target_note_name(d)[0]
        mode = res.get("mode", "")
        if mode in ("created", "overwritten"):
            created_docs += 1
        elif mode in ("appended", "updated"):
            updated_docs += 1
        else:
            unchanged_docs += 1

    proj_safe = sanitize_filename(project.get("name") or "研究项目")
    moc_filename = f"《{proj_safe}》_研究总览.md"
    moc_path = target_dir / moc_filename
    moc_md = generate_project_moc_markdown(project, processed_docs, note_links_map)
    moc_path.write_text(moc_md, encoding="utf-8")

    rel_moc = moc_path.relative_to(vault).as_posix()
    obsidian_uri = f"obsidian://open?vault={urllib.parse.quote(vault.name)}&file={urllib.parse.quote(rel_moc)}"

    return {
        "project_name": project.get("name", ""),
        "synced_docs": len(processed_docs),
        "created_docs": created_docs,
        "updated_docs": updated_docs,
        "unchanged_docs": unchanged_docs,
        "skipped_docs": len(documents) - len(processed_docs),
        "moc_path": str(moc_path),
        "moc_filename": moc_filename,
        "obsidian_uri": obsidian_uri,
        "notes_only": notes_only,
    }


def build_obsidian_new_uri(
    doc: Dict[str, Any],
    project: Optional[Dict[str, Any]],
    template: str = "table",
    notes_only: bool = False,
) -> str:
    md_content = generate_obsidian_markdown(doc, project, template=template, notes_only=notes_only)
    safe_name, _ = resolve_target_note_name(doc)
    return f"obsidian://new?name={urllib.parse.quote(safe_name)}&content={urllib.parse.quote(md_content)}"


def generate_parallel_html(doc: Dict[str, Any], project: Optional[Dict[str, Any]] = None) -> str:
    title = html.escape(doc.get("title", "未命名文献"))
    summary = html.escape(doc.get("summary", ""))
    src_file = doc.get("filename") or "手工录入"
    rows = []
    doc_anns = doc.get("annotations") or []
    for idx, seg in enumerate(doc.get("segments", []), 1):
        sref = html.escape(seg.get("source_ref") or src_file)
        o = apply_annotations_to_html(seg.get("original", ""), _segment_annotations(doc_anns, seg, idx, "original"))
        t = apply_annotations_to_html(seg.get("translation", ""), _segment_annotations(doc_anns, seg, idx, "translation"))
        n = html.escape(seg.get("note", "")).replace("\n", "<br>")
        un = html.escape(seg.get("user_note", "")).replace("\n", "<br>")
        note_cell = n + (f"<hr style='border:none;border-top:1px dashed #cbd5e1;margin:6px 0;'><b>研究笔记：</b>{un}" if un else "")
        rows.append(f"<tr><td class='idx'>{idx}</td><td class='src'>{sref}</td><td class='orig'>{o}</td><td class='trans'>{t}</td><td class='note'>{note_cell}</td></tr>")
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8" /><title>{title} - 双语对照</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", serif; background: #f3f9fe; color: #16324f; max-width: 1200px; margin: 32px auto; padding: 0 24px; line-height: 1.75; }}
  .card {{ background: #fff; border: 1px solid #d5e6f6; border-radius: 14px; padding: 28px; box-shadow: 0 4px 18px rgba(43,125,233,0.06); }}
  h1 {{ margin-top: 0; font-size: 24px; }}
  .meta {{ color: #5b7899; font-size: 13px; margin-bottom: 16px; }}
  .summary {{ background: #eef6ff; border-left: 4px solid #2b7de9; padding: 12px 16px; border-radius: 8px; margin-bottom: 20px; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th {{ background: #eaf4fd; text-align: left; padding: 10px 12px; border: 1px solid #d5e6f6; font-size: 13px; }}
  td {{ padding: 12px; border: 1px solid #e1edf8; vertical-align: top; font-size: 14px; }}
  td.idx {{ width: 42px; text-align: center; color: #6482a3; font-weight: 700; }}
  td.src {{ width: 14%; font-size: 12px; color: #4b6b8a; word-break: break-all; }}
  td.orig {{ width: 35%; font-family: Georgia, "Songti SC", serif; background: #fafdff; }}
  td.trans {{ width: 35%; }}
  td.note {{ width: 16%; color: #4b6b8a; font-size: 13px; }}
</style></head><body><div class="card">
  <h1>{title}</h1>
  <div class="meta">项目：{html.escape((project or {}).get('name', ''))} ｜ 原始文件：{html.escape(src_file)} ｜ 出处：{html.escape(doc.get('source_citation','') or src_file)} ｜ 语种：{html.escape(doc.get('source_lang',''))} → {html.escape(doc.get('target_lang',''))}</div>
  {f'<div class="summary"><strong>提要：</strong>{summary}</div>' if summary else ''}
  <table><thead><tr><th>页</th><th>内容来源</th><th>原文 (Original)</th><th>译文 (Translation)</th><th>校注与研究笔记</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
</div></body></html>"""


def generate_segments_csv(doc: Dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    src_file = doc.get("filename") or "手工录入"
    writer.writerow(["页码", "内容来源", "原文", "译文", "本页校注提示", "个人校勘与研究笔记", "置信度"])
    for idx, seg in enumerate(doc.get("segments", []), 1):
        writer.writerow([
            idx,
            seg.get("source_ref") or src_file,
            seg.get("original", ""),
            seg.get("translation", ""),
            seg.get("note", ""),
            seg.get("user_note", ""),
            seg.get("confidence", ""),
        ])
    return buf.getvalue()


def _bibtex_cite_key(doc: Dict[str, Any], idx: int) -> str:
    bib = doc.get("bib") or {}
    author = re.sub(r"[^A-Za-z0-9]+", "", str(bib.get("author") or ""))[:14]
    year = re.sub(r"[^0-9]+", "", str(bib.get("year") or doc.get("era") or ""))[:4]
    return f"{author or 'doc'}{year or idx}"


def generate_project_bibtex(documents: List[Dict[str, Any]]) -> str:
    """Export project bibliography as standard BibTeX (.bib) for Zotero / LaTeX / JabRef."""
    type_map = {
        "book": "book",
        "journal": "article",
        "collection": "incollection",
        "archive": "misc",
        "newspaper": "article",
        "other": "misc",
    }
    entries: List[str] = []
    for idx, doc in enumerate(documents, 1):
        bib = doc.get("bib") or {}
        cat = str(bib.get("category") or "other").strip().lower()
        btype = type_map.get(cat, "misc")
        key = _bibtex_cite_key(doc, idx)
        title = (bib.get("title") or doc.get("title") or "Untitled").strip()
        fields: List[Tuple[str, str]] = [("title", title)]
        if bib.get("author"):
            fields.append(("author", str(bib["author"]).strip()))
        if bib.get("year") or doc.get("era"):
            fields.append(("year", str(bib.get("year") or doc.get("era")).strip()))
        if bib.get("publisher"):
            fields.append(("publisher", str(bib["publisher"]).strip()))
        if bib.get("place"):
            fields.append(("address", str(bib["place"]).strip()))
        if bib.get("journal"):
            fields.append(("journal", str(bib["journal"]).strip()))
        if bib.get("volume"):
            fields.append(("volume", str(bib["volume"]).strip()))
        if bib.get("issue"):
            fields.append(("number", str(bib["issue"]).strip()))
        if bib.get("doi_isbn"):
            di = str(bib["doi_isbn"]).strip()
            fields.append(("doi" if di.startswith("10.") else "isbn", di))
        note_bits = [x for x in (bib.get("archive_info"), doc.get("source_citation")) if x]
        if note_bits:
            fields.append(("note", "; ".join(dict.fromkeys(str(x).strip() for x in note_bits))))
        lines = [f"@{btype}{{{key},"]
        for k, v in fields:
            safe_v = v.replace("{", "\\{").replace("}", "\\}")
            lines.append(f"  {k} = {{{safe_v}}},")
        lines.append("}")
        entries.append("\n".join(lines))
    return "\n\n".join(entries) + ("\n" if entries else "")


def generate_project_ris(documents: List[Dict[str, Any]]) -> str:
    """Export project bibliography as standard RIS (.ris) for Zotero / EndNote."""
    type_map = {
        "book": "BOOK",
        "journal": "JOUR",
        "collection": "CHAP",
        "archive": "MANSCPT",
        "newspaper": "NEWS",
        "other": "GEN",
    }
    blocks: List[str] = []
    for doc in documents:
        bib = doc.get("bib") or {}
        cat = str(bib.get("category") or "other").strip().lower()
        ty = type_map.get(cat, "GEN")
        lines = [f"TY  - {ty}"]
        title = (bib.get("title") or doc.get("title") or "Untitled").strip()
        lines.append(f"TI  - {title}")
        if bib.get("author"):
            for a in re.split(r"[;；、/]+", str(bib["author"])):
                if a.strip():
                    lines.append(f"AU  - {a.strip()}")
        if bib.get("year") or doc.get("era"):
            lines.append(f"PY  - {str(bib.get('year') or doc.get('era')).strip()}")
        if bib.get("publisher"):
            lines.append(f"PB  - {str(bib['publisher']).strip()}")
        if bib.get("place"):
            lines.append(f"CY  - {str(bib['place']).strip()}")
        if bib.get("journal"):
            lines.append(f"JO  - {str(bib['journal']).strip()}")
        if bib.get("volume"):
            lines.append(f"VL  - {str(bib['volume']).strip()}")
        if bib.get("issue"):
            lines.append(f"IS  - {str(bib['issue']).strip()}")
        if bib.get("doi_isbn"):
            di = str(bib["doi_isbn"]).strip()
            lines.append(f"{'DO' if di.startswith('10.') else 'SN'}  - {di}")
        if bib.get("archive_info") or doc.get("source_citation"):
            lines.append(f"N1  - {str(bib.get('archive_info') or doc.get('source_citation')).strip()}")
        lines.append("ER  - ")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + ("\n" if blocks else "")
