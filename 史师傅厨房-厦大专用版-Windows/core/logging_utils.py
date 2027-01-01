"""Structured rotating file logging and privacy-redacted diagnostic export for DocuLab."""

from __future__ import annotations

import logging
import platform
import re
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_CONFIGURED = False

_REDACT_PATTERNS = [
    # OpenAI / Anthropic / DeepSeek / generic sk-* keys
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"), "sk-***REDACTED***"),
    # Google Gemini API keys
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"), "AIza***REDACTED***"),
    # Authorization / Bearer tokens
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{10,}"), r"\1***REDACTED***"),
    # JSON or key=value api_key fields
    (re.compile(r'(?i)("?(?:api_key|apikey|token|secret|authorization)"?\s*[:=]\s*"?)[^"\s,&}]{6,}'), r"\1***REDACTED***"),
]


class _StreamToLogger:
    """Redirect stdout/stderr in frozen windowed builds into the rotating logger."""

    def __init__(self, logger: logging.Logger, level: int) -> None:
        self._logger = logger
        self._level = level

    def write(self, message: str) -> int:
        text = (message or "").rstrip()
        if text:
            for line in text.splitlines():
                self._logger.log(self._level, line)
        return len(message or "")

    def flush(self) -> None:
        return None


def redact_sensitive_text(text: str) -> str:
    """Strip API keys, bearer tokens, and secrets before exporting diagnostic logs."""
    out = text or ""
    for pat, repl in _REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return out


def setup_rotating_logging(
    data_dir: Path,
    redirect_stdio: bool = False,
    max_bytes: int = 2 * 1024 * 1024,
    backup_count: int = 3,
) -> Path:
    """Configure root DocuLab rotating file logger under data_dir/app.log."""
    global _CONFIGURED
    data_dir.mkdir(parents=True, exist_ok=True)
    log_path = data_dir / "app.log"
    root_logger = logging.getLogger("doculab")
    root_logger.setLevel(logging.INFO)

    # Avoid duplicate handlers if called multiple times (e.g. during tests or reload)
    has_file_handler = any(
        isinstance(h, RotatingFileHandler) and Path(getattr(h, "baseFilename", "")) == log_path.resolve()
        for h in root_logger.handlers
    )
    if not has_file_handler:
        handler = RotatingFileHandler(
            str(log_path),
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter(_LOG_FORMAT))
        root_logger.addHandler(handler)
        root_logger.propagate = False

    if redirect_stdio:
        sys.stdout = _StreamToLogger(logging.getLogger("doculab.stdout"), logging.INFO)  # type: ignore[assignment]
        sys.stderr = _StreamToLogger(logging.getLogger("doculab.stderr"), logging.ERROR)  # type: ignore[assignment]

    _CONFIGURED = True
    return log_path


def get_logger(name: str = "doculab") -> logging.Logger:
    if not name.startswith("doculab"):
        name = f"doculab.{name}"
    return logging.getLogger(name)


def build_diagnostic_report(
    app_version: str,
    release_date: str,
    data_dir: Path,
    db_path: Path,
    strict_offline: bool = False,
    tail_lines: int = 200,
) -> str:
    """Build a local, privacy-redacted plain-text diagnostic report for troubleshooting."""
    lines = [
        "============================================================",
        "DocuLab（史师傅厨房）脱敏诊断日志",
        "============================================================",
        f"生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"DocuLab 版本: v{app_version} ({release_date})",
        f"操作系统: {platform.system()} {platform.release()} ({platform.machine()})",
        f"Python 版本: {platform.python_version()}",
        f"严格本地离线模式: {'已开启' if strict_offline else '未开启'}",
        f"数据目录存在: {data_dir.exists()}",
    ]
    if db_path.exists():
        try:
            size_mb = db_path.stat().st_size / (1024 * 1024)
            lines.append(f"数据库体积: {size_mb:.2f} MB")
        except OSError:
            lines.append("数据库体积: 无法读取")
    else:
        lines.append("数据库体积: 尚未初始化")

    backups_dir = data_dir / "backups"
    if backups_dir.is_dir():
        db_snaps = list(backups_dir.glob("*.db"))
        code_snaps = list(backups_dir.glob("code_backup_*.zip"))
        lines.append(f"冷备份快照数: {len(db_snaps)} 份数据库快照 / {len(code_snaps)} 份源码回滚包")

    lines.append("")
    lines.append(f"--- 最近运行日志（最多 {tail_lines} 行，已自动脱敏 API Key 与令牌）---")
    log_path = data_dir / "app.log"
    if log_path.exists():
        try:
            raw_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            tail = raw_lines[-tail_lines:] if tail_lines > 0 else raw_lines
            lines.extend(redact_sensitive_text(ln) for ln in tail)
        except Exception as e:
            lines.append(f"[读取日志失败: {e}]")
    else:
        lines.append("(当前尚无运行日志记录)")

    return "\n".join(lines) + "\n"
