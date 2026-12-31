"""Pre-submission pure citation checklist with author verification notes & MD/HTML export."""

from __future__ import annotations

import html
import re
import time
from typing import Any, Dict, List, Optional

from core import logging_utils, manuscripts, storage, validators

_LOG = logging_utils.get_logger("routes.citation_audit")

_RE_CHECKLIST = re.compile(r"^/api/manuscripts/([^/]+)/citation-checklist$")
_RE_CHECKLIST_EXPORT = re.compile(r"^/api/manuscripts/([^/]+)/citation-checklist/export$")


def ensure_citation_checks_table() -> None:
    conn = storage.get_conn()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS manuscript_citation_checks (
                manuscript_id TEXT NOT NULL,
                fn_id TEXT NOT NULL,
                checked INTEGER NOT NULL DEFAULT 0,
                author_note TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (manuscript_id, fn_id)
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def _load_saved_checks(manuscript_id: str) -> Dict[str, Dict[str, Any]]:
    ensure_citation_checks_table()
    conn = storage.get_conn()
    try:
        rows = conn.execute(
            "SELECT fn_id, checked, author_note, updated_at FROM manuscript_citation_checks WHERE manuscript_id = ?",
            (manuscript_id,),
        ).fetchall()
        return {
            r["fn_id"]: {
                "checked": bool(r["checked"]),
                "author_note": r["author_note"] or "",
                "updated_at": r["updated_at"] or "",
            }
            for r in rows
        }
    finally:
        conn.close()


def save_citation_check(manuscript_id: str, fn_id: str, checked: Optional[bool], author_note: Optional[str]) -> Dict[str, Any]:
    ensure_citation_checks_table()
    if author_note is not None:
        author_note, err = validators.clamp_or_validate_text(
            author_note, "作者核对备注", validators.MAX_SHORT_NOTE_LEN, reject=True
        )
        if err:
            raise ValueError(err)

    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    conn = storage.get_conn()
    try:
        existing = conn.execute(
            "SELECT checked, author_note FROM manuscript_citation_checks WHERE manuscript_id = ? AND fn_id = ?",
            (manuscript_id, fn_id),
        ).fetchone()
        final_checked = int(bool(checked)) if checked is not None else (int(existing["checked"]) if existing else 0)
        final_note = author_note if author_note is not None else (existing["author_note"] if existing else "")
        conn.execute(
            """
            INSERT INTO manuscript_citation_checks (manuscript_id, fn_id, checked, author_note, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(manuscript_id, fn_id) DO UPDATE SET
                checked = excluded.checked,
                author_note = excluded.author_note,
                updated_at = excluded.updated_at
            """,
            (manuscript_id, fn_id, final_checked, final_note, now_str),
        )
        conn.commit()
        return {
            "fn_id": fn_id,
            "checked": bool(final_checked),
            "author_note": final_note,
            "updated_at": now_str,
        }
    finally:
        conn.close()


def build_citation_checklist(manuscript_id: str) -> Optional[Dict[str, Any]]:
    ms = manuscripts.get_manuscript(manuscript_id)
    if not ms:
        return None

    ver = manuscripts.verify_manuscript_quotes(manuscript_id) or {}
    ver_by_fn: Dict[str, Dict[str, Any]] = {}
    for item in (ver.get("items") or []):
        fid = str(item.get("fn_id") or "")
        if fid:
            ver_by_fn[fid] = item

    saved = _load_saved_checks(manuscript_id)
    raw_fns = ms.get("footnotes") or {}
    rendered = ms.get("rendered_footnotes") or []
    sections_by_id = {s["id"]: s.get("title") or "未命名章节" for s in (ms.get("sections") or [])}

    rows: List[Dict[str, Any]] = []
    custom_count = 0
    mismatch_count = 0
    checked_count = 0

    for idx, rfn in enumerate(rendered, start=1):
        fid = str(rfn.get("id") or rfn.get("fn_id") or f"fn_{idx}")
        meta = raw_fns.get(fid) if isinstance(raw_fns, dict) else {}
        if not isinstance(meta, dict):
            meta = {}
        sources = meta.get("sources") if isinstance(meta.get("sources"), list) else []
        has_lib = bool(meta.get("doc_id")) or any(
            isinstance(s, dict) and s.get("kind") == "library" and s.get("doc_id") for s in sources
        )
        has_custom = bool((meta.get("custom_text") or "").strip()) or any(
            isinstance(s, dict) and s.get("kind") == "manual" for s in sources
        )

        if has_lib and has_custom:
            source_kind = "composite"
            source_kind_label = "混合复合注"
        elif has_lib:
            source_kind = "library"
            source_kind_label = "库内史料"
        else:
            source_kind = "author_custom"
            source_kind_label = "作者自填注"
            custom_count += 1

        v = ver_by_fn.get(fid) or {}
        v_status = str(v.get("status") or ("manual" if source_kind == "author_custom" else "unlinked"))
        if v_status == "mismatch":
            mismatch_count += 1

        ck = saved.get(fid) or {}
        is_checked = bool(ck.get("checked", False))
        if is_checked:
            checked_count += 1

        sec_id = str(rfn.get("section_id") or v.get("section_id") or "")
        rows.append({
            "index": int(rfn.get("number") or idx),
            "fn_id": fid,
            "section_title": sections_by_id.get(sec_id, rfn.get("section_title") or ""),
            "source_kind": source_kind,
            "source_kind_label": source_kind_label,
            "formatted_footnote": rfn.get("formatted_text") or meta.get("custom_text") or "",
            "custom_text": meta.get("custom_text") or "",
            "doc_title": rfn.get("doc_title") or meta.get("doc_title") or v.get("doc_title") or "",
            "page_number": str(rfn.get("page_number") or meta.get("page_number") or ""),
            "quote_excerpt": str(v.get("quote") or ""),
            "verify_status": v_status,
            "verify_score": v.get("score"),
            "checked": is_checked,
            "author_note": ck.get("author_note") or "",
            "updated_at": ck.get("updated_at") or "",
        })

    return {
        "ok": True,
        "manuscript_id": ms["id"],
        "manuscript_title": ms.get("title") or "未命名论文",
        "citation_style": ms.get("citation_style") or "lishi",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "summary": {
            "total": len(rows),
            "checked": checked_count,
            "custom_notes": custom_count,
            "mismatch": mismatch_count,
        },
        "items": rows,
    }


def _status_label(st: str) -> str:
    return {
        "exact": "原文一致",
        "partial": "部分吻合",
        "mismatch": "疑似偏差",
        "manual": "作者自填",
        "unlinked": "无原文比对",
    }.get(st, st)


def render_checklist_markdown(data: Dict[str, Any]) -> str:
    lines = [
        f"# 引文核对清单：{data['manuscript_title']}",
        "",
        f"- 导出时间：{data['generated_at']}",
        f"- 脚注总数：{data['summary']['total']} 条（已复核 {data['summary']['checked']} 条 · 作者自填注 {data['summary']['custom_notes']} 条 · 疑似偏差 {data['summary']['mismatch']} 条）",
        "",
        "| 核对 | 注号 | 来源类型 | 注释内容（含作者自填） | 原文摘录 / 页码 | 核验状态 | 作者核对备注 |",
        "| :---: | :---: | :---: | :--- | :--- | :---: | :--- |",
    ]
    for it in data["items"]:
        mark = "[x]" if it["checked"] else "[ ]"
        fn_txt = str(it["formatted_footnote"] or "").replace("\n", " ").replace("|", "\\|")
        q_part = str(it["quote_excerpt"] or "").replace("\n", " ").replace("|", "\\|")
        pg = f"p.{it['page_number']}" if it["page_number"] else ""
        ref_col = " · ".join(x for x in (pg, q_part[:90]) if x) or "—"
        note_col = str(it["author_note"] or "").replace("\n", " ").replace("|", "\\|") or "—"
        lines.append(
            f"| {mark} | [{it['index']}] | {it['source_kind_label']} | {fn_txt} | {ref_col} | {_status_label(it['verify_status'])} | {note_col} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_checklist_html(data: Dict[str, Any]) -> str:
    esc = html.escape
    rows_html = []
    for it in data["items"]:
        mark = "☑" if it["checked"] else "☐"
        st_cls = f"st-{it['verify_status']}"
        ref_parts = []
        if it["page_number"]:
            ref_parts.append(f"p.{esc(it['page_number'])}")
        if it["quote_excerpt"]:
            ref_parts.append(esc(it["quote_excerpt"][:120]))
        ref_str = " · ".join(ref_parts) or "—"
        rows_html.append(
            f"<tr>"
            f"<td class='c'>{mark}</td>"
            f"<td class='c'>[{it['index']}]</td>"
            f"<td class='c'>{esc(it['source_kind_label'])}</td>"
            f"<td>{esc(it['formatted_footnote'])}</td>"
            f"<td>{ref_str}</td>"
            f"<td class='c'><span class='tag {st_cls}'>{esc(_status_label(it['verify_status']))}</span></td>"
            f"<td>{esc(it['author_note'] or '—')}</td>"
            f"</tr>"
        )
    title = esc(data["manuscript_title"])
    s = data["summary"]
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>引文核对清单 - {title}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Serif SC", serif; color: #14263d; margin: 28px; line-height: 1.55; }}
  h1 {{ font-size: 20px; margin: 0 0 6px; }}
  .meta {{ color: #5b6d85; font-size: 13px; margin-bottom: 18px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th, td {{ border: 1px solid #d5dce6; padding: 7px 9px; vertical-align: top; text-align: left; }}
  th {{ background: #f4f7fb; font-weight: 600; }}
  td.c {{ text-align: center; white-space: nowrap; }}
  .tag {{ display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 11px; }}
  .st-exact {{ background: #e7f6ee; color: #13734a; }}
  .st-partial {{ background: #fff5e0; color: #9c6500; }}
  .st-mismatch {{ background: #fdeaea; color: #b42318; }}
  .st-manual {{ background: #eaf2ff; color: #1d57b8; }}
  .st-unlinked {{ background: #f1f4f8; color: #5b6d85; }}
  @media print {{ body {{ margin: 12px; }} }}
</style>
</head>
<body>
  <h1>引文核对清单：{title}</h1>
  <div class="meta">导出时间：{esc(data['generated_at'])} · 共 {s['total']} 条脚注（已复核 {s['checked']} 条 · 作者自填注 {s['custom_notes']} 条 · 疑似偏差 {s['mismatch']} 条）</div>
  <table>
    <thead>
      <tr>
        <th style="width:42px;">核对</th>
        <th style="width:52px;">注号</th>
        <th style="width:82px;">来源类型</th>
        <th>注释内容（含作者自填）</th>
        <th style="width:22%;">原文摘录 / 页码</th>
        <th style="width:82px;">核验状态</th>
        <th style="width:18%;">作者核对备注</th>
      </tr>
    </thead>
    <tbody>
      {"".join(rows_html)}
    </tbody>
  </table>
</body>
</html>"""


def handle_get(handler: Any, path: str, query: Dict[str, Any]) -> bool:
    m_exp = _RE_CHECKLIST_EXPORT.match(path)
    if m_exp:
        ms_id = m_exp.group(1)
        data = build_citation_checklist(ms_id)
        if not data:
            handler._send_json({"error": "论文不存在"}, 404)
            return True
        fmt = (query.get("format", ["md"])[0] if isinstance(query.get("format"), list) else "md").lower()
        stamp = time.strftime("%Y%m%d_%H%M")
        if fmt == "html":
            raw = render_checklist_html(data).encode("utf-8")
            ctype = "text/html; charset=utf-8"
            fname = f"citation_checklist_{stamp}.html"
        else:
            raw = render_checklist_markdown(data).encode("utf-8")
            ctype = "text/markdown; charset=utf-8"
            fname = f"citation_checklist_{stamp}.md"
        handler.send_response(200)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Disposition", f'attachment; filename="{fname}"')
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header("Cache-Control", "no-store")
        handler._send_security_headers()
        handler.end_headers()
        handler.wfile.write(raw)
        return True

    m_get = _RE_CHECKLIST.match(path)
    if m_get:
        ms_id = m_get.group(1)
        data = build_citation_checklist(ms_id)
        if not data:
            handler._send_json({"error": "论文不存在"}, 404)
            return True
        handler._send_json(data)
        return True

    return False


def handle_post(handler: Any, path: str, body: Dict[str, Any]) -> bool:
    m = _RE_CHECKLIST.match(path)
    if not m:
        return False
    ms_id = m.group(1)
    if not manuscripts.get_manuscript(ms_id):
        handler._send_json({"error": "论文不存在"}, 404)
        return True

    items = body.get("items")
    try:
        saved_list = []
        if isinstance(items, list):
            for it in items:
                if not isinstance(it, dict) or not it.get("fn_id"):
                    continue
                saved_list.append(
                    save_citation_check(
                        ms_id,
                        str(it["fn_id"]),
                        it.get("checked") if "checked" in it else None,
                        it.get("author_note") if "author_note" in it else None,
                    )
                )
        else:
            fn_id = str(body.get("fn_id") or "").strip()
            if not fn_id:
                handler._send_json({"error": "缺少 fn_id"}, 400)
                return True
            saved_list.append(
                save_citation_check(
                    ms_id,
                    fn_id,
                    body.get("checked") if "checked" in body else None,
                    body.get("author_note") if "author_note" in body else None,
                )
            )
        handler._send_json({"ok": True, "saved": saved_list})
    except ValueError as ve:
        handler._send_json({"error": str(ve)}, 400)
    return True
