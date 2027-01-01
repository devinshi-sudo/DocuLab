"""Manuscript section revision snapshots, difflib comparison, and one-click restore."""

from __future__ import annotations

import difflib
import html as html_lib
import re
import time
import uuid
from typing import Any, Dict, List, Optional

from core import logging_utils, manuscripts, storage

_LOG = logging_utils.get_logger("routes.revisions")

_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_BREAK_RE = re.compile(r"</(?:p|div|h[1-6]|blockquote|li|tr)>|<br\s*/?>", re.IGNORECASE)


def _html_to_diff_lines(content_html: str) -> List[str]:
    """Convert section HTML into clean paragraph lines for readable human diffing."""
    if not content_html:
        return []
    text = _BLOCK_BREAK_RE.sub("\n", content_html)
    text = _TAG_RE.sub("", text)
    text = html_lib.unescape(text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines


def ensure_revisions_table() -> None:
    conn = storage.get_conn()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS section_revisions (
                id TEXT PRIMARY KEY,
                manuscript_id TEXT NOT NULL,
                section_id TEXT NOT NULL,
                section_title TEXT NOT NULL DEFAULT '',
                label TEXT NOT NULL DEFAULT '自动快照',
                is_milestone INTEGER NOT NULL DEFAULT 0,
                content_html TEXT NOT NULL DEFAULT '',
                word_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sec_rev_ms_sec ON section_revisions(manuscript_id, section_id, created_at DESC)"
        )
        conn.commit()
    finally:
        conn.close()


def create_revision(
    manuscript_id: str,
    section_id: str,
    section_title: str,
    content_html: str,
    label: str = "自动快照",
    is_milestone: bool = False,
    min_interval_sec: int = 0,
) -> Optional[Dict[str, Any]]:
    """Save a revision snapshot. For auto snapshots, skip if unchanged or within min_interval_sec."""
    ensure_revisions_table()
    conn = storage.get_conn()
    try:
        if not is_milestone:
            last = conn.execute(
                """
                SELECT content_html, created_at FROM section_revisions
                WHERE section_id = ? AND is_milestone = 0
                ORDER BY created_at DESC LIMIT 1
                """,
                (section_id,),
            ).fetchone()
            if last:
                if (last["content_html"] or "") == (content_html or ""):
                    return None
                if min_interval_sec > 0:
                    try:
                        last_ts = time.mktime(time.strptime(last["created_at"], "%Y-%m-%d %H:%M:%S"))
                        if (time.time() - last_ts) < min_interval_sec:
                            return None
                    except Exception:
                        pass

        rev_id = f"rev_{uuid.uuid4().hex[:12]}"
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        wc = manuscripts.count_academic_words(content_html or "")
        clean_label = (label or ("里程碑" if is_milestone else "自动快照")).strip()[:60]
        conn.execute(
            """
            INSERT INTO section_revisions
              (id, manuscript_id, section_id, section_title, label, is_milestone, content_html, word_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (rev_id, manuscript_id, section_id, section_title or "", clean_label, 1 if is_milestone else 0, content_html or "", wc, now),
        )
        # Keep latest 30 auto-snapshots per section; milestones are never auto-deleted
        if not is_milestone:
            conn.execute(
                """
                DELETE FROM section_revisions
                WHERE id IN (
                    SELECT id FROM section_revisions
                    WHERE section_id = ? AND is_milestone = 0
                    ORDER BY created_at DESC LIMIT -1 OFFSET 30
                )
                """,
                (section_id,),
            )
        conn.commit()
        return {
            "id": rev_id,
            "manuscript_id": manuscript_id,
            "section_id": section_id,
            "section_title": section_title or "",
            "label": clean_label,
            "is_milestone": bool(is_milestone),
            "word_count": wc,
            "created_at": now,
        }
    finally:
        conn.close()


def list_revisions(manuscript_id: str, section_id: str = "") -> List[Dict[str, Any]]:
    ensure_revisions_table()
    conn = storage.get_conn()
    try:
        if section_id:
            rows = conn.execute(
                """
                SELECT id, manuscript_id, section_id, section_title, label, is_milestone, word_count, created_at
                FROM section_revisions
                WHERE manuscript_id = ? AND section_id = ?
                ORDER BY created_at DESC, rowid DESC LIMIT 80
                """,
                (manuscript_id, section_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, manuscript_id, section_id, section_title, label, is_milestone, word_count, created_at
                FROM section_revisions
                WHERE manuscript_id = ?
                ORDER BY created_at DESC, rowid DESC LIMIT 80
                """,
                (manuscript_id,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "manuscript_id": r["manuscript_id"],
                "section_id": r["section_id"],
                "section_title": r["section_title"],
                "label": r["label"],
                "is_milestone": bool(r["is_milestone"]),
                "word_count": int(r["word_count"] or 0),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def diff_revision_against_current(rev_id: str) -> Optional[Dict[str, Any]]:
    ensure_revisions_table()
    conn = storage.get_conn()
    try:
        rev = conn.execute("SELECT * FROM section_revisions WHERE id = ?", (rev_id,)).fetchone()
        if not rev:
            return None
        sec = conn.execute("SELECT * FROM manuscript_sections WHERE id = ?", (rev["section_id"],)).fetchone()
        if not sec:
            return None
        old_lines = _html_to_diff_lines(rev["content_html"] or "")
        new_lines = _html_to_diff_lines(sec["content_html"] or "")
        matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
        blocks: List[Dict[str, Any]] = []
        added_lines = 0
        removed_lines = 0
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                for ln in old_lines[i1:i2]:
                    blocks.append({"type": "equal", "text": ln})
            elif tag == "delete":
                for ln in old_lines[i1:i2]:
                    blocks.append({"type": "delete", "text": ln})
                    removed_lines += 1
            elif tag == "insert":
                for ln in new_lines[j1:j2]:
                    blocks.append({"type": "insert", "text": ln})
                    added_lines += 1
            elif tag == "replace":
                for ln in old_lines[i1:i2]:
                    blocks.append({"type": "delete", "text": ln})
                    removed_lines += 1
                for ln in new_lines[j1:j2]:
                    blocks.append({"type": "insert", "text": ln})
                    added_lines += 1
        return {
            "ok": True,
            "revision": {
                "id": rev["id"],
                "label": rev["label"],
                "section_id": rev["section_id"],
                "section_title": rev["section_title"],
                "word_count": int(rev["word_count"] or 0),
                "created_at": rev["created_at"],
            },
            "current": {
                "section_id": sec["id"],
                "section_title": sec["title"],
                "word_count": int(sec["word_count"] or 0),
                "updated_at": sec["updated_at"],
            },
            "summary": {
                "added_paragraphs": added_lines,
                "removed_paragraphs": removed_lines,
                "word_delta": int(sec["word_count"] or 0) - int(rev["word_count"] or 0),
            },
            "blocks": blocks,
        }
    finally:
        conn.close()


def restore_revision(rev_id: str) -> Optional[Dict[str, Any]]:
    ensure_revisions_table()
    conn = storage.get_conn()
    try:
        rev = conn.execute("SELECT * FROM section_revisions WHERE id = ?", (rev_id,)).fetchone()
        if not rev:
            return None
        sec = conn.execute("SELECT * FROM manuscript_sections WHERE id = ?", (rev["section_id"],)).fetchone()
        if not sec:
            return None
        cur_html = sec["content_html"] or ""
        cur_title = sec["title"] or ""
        ms_id = sec["manuscript_id"]
        sec_id = sec["id"]
    finally:
        conn.close()

    # Safety snapshot before overwriting current section content
    create_revision(
        manuscript_id=ms_id,
        section_id=sec_id,
        section_title=cur_title,
        content_html=cur_html,
        label="回滚前自动备份",
        is_milestone=True,
    )
    updated = manuscripts.update_section(
        sec_id,
        {"title": rev["section_title"] or cur_title, "content_html": rev["content_html"] or ""},
    )
    return {
        "ok": True,
        "section": updated,
        "restored_from": rev["label"],
        "message": f"已回滚至「{rev['label']}」（回滚前内容已自动备份）",
    }


def handle_get(handler: Any, path: str, query: Dict[str, Any]) -> bool:
    # GET /api/manuscripts/<ms_id>/revisions?section_id=...
    if path.startswith("/api/manuscripts/") and path.endswith("/revisions"):
        parts = path.split("/")
        if len(parts) == 5:
            ms_id = parts[3]
            sec_id = (query.get("section_id", [""])[0] if isinstance(query.get("section_id"), list) else "").strip()
            items = list_revisions(ms_id, section_id=sec_id)
            handler._send_json({"ok": True, "revisions": items})
            return True

    # GET /api/revisions/<rev_id>/diff
    if path.startswith("/api/revisions/") and path.endswith("/diff"):
        parts = path.split("/")
        if len(parts) == 5:
            rev_id = parts[3]
            res = diff_revision_against_current(rev_id)
            if not res:
                handler._send_json({"error": "未找到对应的版本快照或章节"}, 404)
                return True
            handler._send_json(res)
            return True

    return False


def handle_post(handler: Any, path: str, body: Dict[str, Any]) -> bool:
    # POST /api/manuscripts/<ms_id>/revisions
    if path.startswith("/api/manuscripts/") and path.endswith("/revisions"):
        parts = path.split("/")
        if len(parts) == 5:
            ms_id = parts[3]
            sec_id = str(body.get("section_id") or "").strip()
            label = str(body.get("label") or "手动里程碑").strip()
            if not sec_id:
                handler._send_json({"error": "缺少 section_id"}, 400)
                return True
            conn = storage.get_conn()
            try:
                sec = conn.execute(
                    "SELECT * FROM manuscript_sections WHERE id = ? AND manuscript_id = ?",
                    (sec_id, ms_id),
                ).fetchone()
            finally:
                conn.close()
            if not sec:
                handler._send_json({"error": "未找到对应章节"}, 404)
                return True
            rev = create_revision(
                manuscript_id=ms_id,
                section_id=sec_id,
                section_title=sec["title"] or "",
                content_html=sec["content_html"] or "",
                label=label,
                is_milestone=True,
            )
            _LOG.info("Milestone revision created: %s (%s)", rev["id"] if rev else "", label)
            handler._send_json({"ok": True, "revision": rev, "revisions": list_revisions(ms_id, section_id=sec_id)})
            return True

    # POST /api/revisions/<rev_id>/restore
    if path.startswith("/api/revisions/") and path.endswith("/restore"):
        parts = path.split("/")
        if len(parts) == 5:
            rev_id = parts[3]
            res = restore_revision(rev_id)
            if not res:
                handler._send_json({"error": "未找到可回滚的版本快照"}, 404)
                return True
            _LOG.info("Section restored from revision %s", rev_id)
            handler._send_json(res)
            return True

    return False
