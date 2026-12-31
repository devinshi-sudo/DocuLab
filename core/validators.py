"""Input boundary validation helpers for DocuLab v4.1+."""

from __future__ import annotations

from typing import Any, Dict, Tuple

MAX_TITLE_LEN = 500
MAX_LABEL_LEN = 200
MAX_SHORT_NOTE_LEN = 2000
MAX_ANNOTATION_LEN = 50_000
MAX_LONG_TEXT_LEN = 500_000


def clamp_or_validate_text(
    value: Any,
    field_name: str,
    max_len: int,
    *,
    reject: bool = True,
) -> Tuple[str, str]:
    """Return (text, error_message). If reject=True and len > max_len, returns error_message."""
    text = "" if value is None else str(value)
    if len(text) > max_len:
        if reject:
            return text, f"字段「{field_name}」长度超出上限（当前 {len(text)} 字符，上限 {max_len} 字符）"
        return text[:max_len], ""
    return text, ""


def validate_document_patch(body: Dict[str, Any]) -> str:
    """Validate optional fields on document create/update payloads. Returns '' if valid."""
    if not isinstance(body, dict):
        return ""
    checks = [
        ("title", "文献标题", MAX_TITLE_LEN),
        ("source_citation", "出处引文", MAX_SHORT_NOTE_LEN),
        ("notes", "个人笔记", MAX_LONG_TEXT_LEN),
    ]
    for key, label, limit in checks:
        if key in body and body[key] is not None:
            _, err = clamp_or_validate_text(body[key], label, limit, reject=True)
            if err:
                return err
    anns = body.get("annotations")
    if isinstance(anns, list):
        if len(anns) > 5000:
            return f"单篇文献批注数量超出上限（上限 5000 条）"
        for a in anns:
            if isinstance(a, dict):
                for k, lbl in (("quote", "批注摘录"), ("note", "批注内容"), ("comment", "批注内容")):
                    if k in a and a[k] is not None:
                        _, err = clamp_or_validate_text(a[k], lbl, MAX_ANNOTATION_LEN, reject=True)
                        if err:
                            return err
    return ""
