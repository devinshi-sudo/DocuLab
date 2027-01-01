"""Lightweight thread-safe cancellable background task queue for DocuLab v4.1+."""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

_LOCK = threading.Lock()
_TASKS: Dict[str, Dict[str, Any]] = {}
_CANCEL_EVENTS: Dict[str, threading.Event] = {}
_MAX_HISTORY = 40


def _prune_locked() -> None:
    if len(_TASKS) <= _MAX_HISTORY:
        return
    finished = [
        (tid, t.get("updated_ts", 0.0))
        for tid, t in _TASKS.items()
        if t.get("status") in ("done", "error", "cancelled")
    ]
    finished.sort(key=lambda x: x[1])
    for tid, _ in finished[: max(0, len(_TASKS) - _MAX_HISTORY)]:
        _TASKS.pop(tid, None)
        _CANCEL_EVENTS.pop(tid, None)


def submit_task(
    title: str,
    kind: str,
    worker_fn: Callable[[str, Callable[[int, int, str], None], Callable[[], bool]], Any],
    total: int = 1,
) -> Dict[str, Any]:
    """Start a cancellable background task and return its initial snapshot."""
    task_id = f"task_{uuid.uuid4().hex[:10]}"
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    cancel_ev = threading.Event()
    rec: Dict[str, Any] = {
        "id": task_id,
        "title": title,
        "kind": kind,
        "status": "running",  # running | done | cancelled | error
        "progress": 0,
        "total": max(1, int(total)),
        "message": "正在启动...",
        "result": None,
        "error": "",
        "created_at": now_str,
        "updated_ts": time.time(),
    }
    with _LOCK:
        _TASKS[task_id] = rec
        _CANCEL_EVENTS[task_id] = cancel_ev
        _prune_locked()

    def report_progress(done: int, total_n: int, msg: str = "") -> None:
        with _LOCK:
            t = _TASKS.get(task_id)
            if not t:
                return
            t["progress"] = max(0, int(done))
            t["total"] = max(1, int(total_n))
            if msg:
                t["message"] = msg
            t["updated_ts"] = time.time()

    def is_cancelled() -> bool:
        return cancel_ev.is_set()

    def _runner() -> None:
        try:
            res = worker_fn(task_id, report_progress, is_cancelled)
            with _LOCK:
                t = _TASKS.get(task_id)
                if not t:
                    return
                if cancel_ev.is_set():
                    t["status"] = "cancelled"
                    t["message"] = "已由用户取消"
                else:
                    t["status"] = "done"
                    t["progress"] = t["total"]
                    t["result"] = res
                    if not t["message"] or t["message"] == "正在启动...":
                        t["message"] = "已完成"
                t["updated_ts"] = time.time()
        except Exception as exc:
            with _LOCK:
                t = _TASKS.get(task_id)
                if not t:
                    return
                if cancel_ev.is_set():
                    t["status"] = "cancelled"
                    t["message"] = "已由用户取消"
                else:
                    t["status"] = "error"
                    t["error"] = str(exc)
                    t["message"] = f"失败：{str(exc)[:120]}"
                t["updated_ts"] = time.time()

    th = threading.Thread(target=_runner, name=f"doculab-{task_id}", daemon=True)
    th.start()
    return get_task(task_id) or rec


def cancel_task(task_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        ev = _CANCEL_EVENTS.get(task_id)
        t = _TASKS.get(task_id)
        if not t or not ev:
            return None
        ev.set()
        if t["status"] == "running":
            t["message"] = "正在取消..."
            t["updated_ts"] = time.time()
        return dict(t)


def get_task(task_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        t = _TASKS.get(task_id)
        return dict(t) if t else None


def list_tasks(limit: int = 20) -> List[Dict[str, Any]]:
    with _LOCK:
        items = sorted(_TASKS.values(), key=lambda x: x.get("updated_ts", 0.0), reverse=True)
        return [dict(x) for x in items[:limit]]
