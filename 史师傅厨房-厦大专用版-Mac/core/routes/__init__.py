"""Modular HTTP route dispatcher for DocuLab v4.1+ endpoints."""

from __future__ import annotations

from typing import Any, Dict

from core.routes import bib_import, citation_audit, revisions, system_ops, tasks


def dispatch_get(handler: Any, path: str, query: Dict[str, Any]) -> bool:
    """Try modular GET routes. Returns True if handled, False to fall through."""
    for mod in (system_ops, revisions, citation_audit, tasks, bib_import):
        if mod.handle_get(handler, path, query):
            return True
    return False


def dispatch_post(handler: Any, path: str, body: Dict[str, Any]) -> bool:
    """Try modular POST routes. Returns True if handled, False to fall through."""
    for mod in (system_ops, revisions, citation_audit, tasks, bib_import):
        if mod.handle_post(handler, path, body):
            return True
    return False


def dispatch_delete(handler: Any, path: str) -> bool:
    """Try modular DELETE routes. Returns True if handled, False to fall through."""
    return False
