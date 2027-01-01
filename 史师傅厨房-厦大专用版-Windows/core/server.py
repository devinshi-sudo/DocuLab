"""
DocuLab v2.7 — Cross-Platform Local HTTP Server & REST API.
Zero third-party dependencies. Works identically on macOS and Windows.
"""

import base64
import gzip
import hashlib
import json
import re
import mimetypes
import os
import platform
import sys
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from core import citation_formatter, docx_exporter, llm_client, logging_utils, manuscripts, minicpm, obsidian_exporter, routes, storage, updater, validators

STATIC_DIR = storage.RESOURCE_DIR / "web"
APP_VERSION = "4.1.0-XMU.1"
RELEASE_DATE = "2026-12-31"
DEVELOPER_CREDIT = "Developed by Devin Shi, with assistance of AI"

def _compute_runtime_fingerprint() -> str:
    """Compute a fast, deterministic fingerprint of the active installation/build.

    Changes whenever the app is launched from a different directory, rebuilt, or
    overwritten in-place—allowing DocuLab.py to smoothly restart even when APP_VERSION
    is unchanged.
    """
    h = hashlib.sha256()
    h.update(f"ver:{APP_VERSION}|frozen:{int(bool(storage.IS_FROZEN))}|".encode("utf-8"))
    try:
        if getattr(sys, "frozen", False):
            exe = os.path.realpath(sys.executable)
            h.update(f"exe:{exe}|".encode("utf-8"))
            st = os.stat(exe)
            h.update(f"{st.st_size}:{st.st_mtime_ns}|".encode("utf-8"))
        else:
            root_real = os.path.realpath(str(storage.RESOURCE_DIR))
            h.update(f"root:{root_real}|".encode("utf-8"))
    except Exception:
        pass

    base = Path(storage.RESOURCE_DIR)
    candidates = [
        base / "DocuLab.py",
        base / "web" / "index.html",
        base / "web" / "app.js",
        base / "web" / "writer.js",
        base / "web" / "styles.css",
    ]
    for sub, pat in (("core", "*.py"), ("core/routes", "*.py"), ("web/modules", "*.js")):
        d = base / sub
        if d.is_dir():
            candidates.extend(sorted(d.glob(pat)))
    for fp in candidates:
        try:
            if fp.is_file():
                st = fp.stat()
                rel = fp.relative_to(base).as_posix()
                h.update(f"{rel}:{st.st_size}:{st.st_mtime_ns}|".encode("utf-8"))
        except Exception:
            continue
    return h.hexdigest()[:16]


RUNTIME_FINGERPRINT = _compute_runtime_fingerprint()

_STATIC_CACHE: Dict[str, Tuple[bytes, Optional[bytes], str]] = {}
_STATIC_CACHE_LOCK = threading.Lock()
_SERVICE_ACTIVE = True
_FILE_SHA256_CACHE: Dict[str, tuple] = {}
_FILE_SHA256_LOCK = threading.Lock()
MAX_JSON_BODY_BYTES = 64 * 1024 * 1024
_ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "worker-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'"
)


def _compute_file_sha256(file_path: str) -> str:
    p = Path(file_path)
    if not p.exists() or not p.is_file():
        return ""
    st = p.stat()
    with _FILE_SHA256_LOCK:
        cached = _FILE_SHA256_CACHE.get(file_path)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    h = hashlib.sha256()
    with p.open("rb") as fp:
        while True:
            chunk = fp.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    digest = h.hexdigest()
    with _FILE_SHA256_LOCK:
        if len(_FILE_SHA256_CACHE) >= 512:
            _FILE_SHA256_CACHE.clear()
        _FILE_SHA256_CACHE[file_path] = (st.st_mtime_ns, st.st_size, digest)
    return digest
_CLEAN_PROGRESS: Dict[str, Dict[str, Any]] = {}
_CLEAN_PROGRESS_LOCK = threading.Lock()


def preload_static() -> None:
    new_cache: Dict[str, Tuple[bytes, Optional[bytes], str]] = {}
    if STATIC_DIR.is_dir():
        for p in STATIC_DIR.rglob("*"):
            if p.is_file():
                rel = p.relative_to(STATIC_DIR).as_posix()
                mime, _ = mimetypes.guess_type(str(p))
                if rel.endswith(".js"):
                    mime = "application/javascript; charset=utf-8"
                elif rel.endswith(".css"):
                    mime = "text/css; charset=utf-8"
                elif rel.endswith(".html"):
                    mime = "text/html; charset=utf-8"
                elif rel.endswith(".svg"):
                    mime = "image/svg+xml"
                raw = p.read_bytes()
                gz = None
                if len(raw) >= 1024 and rel.endswith((".js", ".css", ".html", ".svg", ".json")):
                    gz = gzip.compress(raw, compresslevel=6)
                new_cache[rel] = (raw, gz, mime or "application/octet-stream")
    with _STATIC_CACHE_LOCK:
        _STATIC_CACHE.clear()
        _STATIC_CACHE.update(new_cache)


def _get_net_opts(override: Optional[Dict[str, Any]] = None, provider: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    s = storage.get_settings()
    opts = {
        "proxy_mode": s.get("proxy_mode", "auto"),
        "custom_proxy": s.get("custom_proxy", ""),
        "verify_ssl": s.get("verify_ssl", "true"),
    }
    if override:
        for k in ("proxy_mode", "custom_proxy", "verify_ssl"):
            if k in override and override[k] is not None:
                opts[k] = override[k]
    if provider:
        pm = str(provider.get("proxy_mode") or "inherit").strip().lower()
        if pm in ("auto", "direct", "custom"):
            opts["proxy_mode"] = pm
            opts["custom_proxy"] = str(provider.get("custom_proxy") or "").strip() if pm == "custom" else ""
    return opts


def _resolve_provider_model(task_kind: str, body: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    settings = storage.get_settings()
    key_p = "ocr_provider_id" if task_kind == "ocr" else "translate_provider_id"
    key_m = "ocr_model_id" if task_kind == "ocr" else "translate_model_id"
    pid = body.get("provider_id") or settings.get(key_p)
    mid = body.get("model_id") or settings.get(key_m)
    prov = storage.get_provider(pid) if pid else None
    if pid == "minicpm":
        if task_kind != "ocr" or not prov or not prov["enabled"]:
            raise RuntimeError("请先在平台设置中启用 MiniCPM-OCR，或另选模型。")
        return prov, minicpm.MODEL
    if pid == "xmu":
        if not prov or not prov["enabled"] or not prov["api_key"]:
            raise RuntimeError("请先在平台设置中绑定并启用厦门大学 · 南强智枢。")
        if not any(m["id"] == mid and (task_kind != "ocr" or m.get("vision")) for m in prov["models"]):
            raise RuntimeError("请重新选择可用的厦大模型。图像识别建议使用 MiniCPM-OCR。")
        return prov, mid

    def _ready(p_obj: Optional[Dict[str, Any]]) -> bool:
        if not p_obj or p_obj.get("id") in ("minicpm", "xmu"):
            return False
        if task_kind != "ocr" and p_obj.get("api_type") in ("paddleocr", "mineru"):
            return False
        if p_obj.get("id") == "ollama":
            return bool(p_obj.get("enabled"))
        if p_obj.get("api_type") == "mineru" and "mineru.net" not in (p_obj.get("base_url") or "").lower():
            return bool(p_obj.get("enabled") and (p_obj.get("base_url") or "").strip())
        if p_obj.get("api_type") == "paddleocr" and "aistudio-app.com" not in (p_obj.get("base_url") or "").lower() and "/ocr/jobs" not in (p_obj.get("base_url") or "").lower():
            return bool(p_obj.get("enabled") and (p_obj.get("base_url") or "").strip())
        return bool((p_obj.get("api_key") or "").strip())

    # Keep an explicit choice even if its credentials have not been supplied yet.
    if not body.get("provider_id") and settings.get(f"xmu_{task_kind}_chosen") == "1":
        if not _ready(prov) or not prov["enabled"]:
            name = prov["name"] if prov else "所选模型"
            raise RuntimeError(f"请在「平台设置 → 模型服务」中配置并启用「{name}」。")

    if _ready(prov):
        if not mid and prov.get("models"):
            if task_kind == "ocr":
                vm = [m for m in prov["models"] if m.get("vision")]
                mid = (vm[0] if vm else prov["models"][0])["id"]
            else:
                mid = prov["models"][0]["id"]
        return prov, mid or ""

    # Smart fallback: pick first configured provider
    cands = [p for p in storage.list_providers() if _ready(p)]
    cands.sort(key=lambda p: (0 if p.get("enabled") else 1))
    if not cands:
        return None, ""
    chosen = cands[0]
    if task_kind == "ocr":
        vprovs = [p for p in cands if any(m.get("vision") for m in p.get("models", []))]
        if vprovs:
            chosen = vprovs[0]
        vmods = [m for m in chosen.get("models", []) if m.get("vision")]
        chosen_mid = (vmods[0] if vmods else (chosen["models"][0] if chosen.get("models") else {"id": ""}))["id"]
    else:
        chosen_mid = chosen["models"][0]["id"] if chosen.get("models") else ""

    if chosen_mid:
        storage.update_settings({key_p: chosen["id"], key_m: chosen_mid})
    return chosen, chosen_mid


def _apply_auto_bib(doc_id: str, text: str, force: bool = False) -> Tuple[Optional[Dict[str, Any]], str]:
    doc = storage.get_document(doc_id)
    if not doc:
        return None, ""
    bib, method = citation_formatter.auto_enrich_bib_from_text(text, doc, net_opts=_get_net_opts(), force=force)
    if not bib:
        return None, ""
    updates: Dict[str, Any] = {"bib": bib}
    if bib.get("year") and not (doc.get("era") or "").strip():
        updates["era"] = bib["year"]
    std_title = citation_formatter.format_standardized_doc_title(bib)
    if std_title:
        updates["title"] = std_title
    updated = storage.update_document(doc_id, updates)
    return updated, method


def _spawn_auto_bib(doc_id: str, text: str) -> None:
    if not text or not doc_id or storage.get_settings().get("ocr_provider_id") == "minicpm":
        return
    def _worker() -> None:
        try:
            _apply_auto_bib(doc_id, text, force=False)
        except Exception:
            pass
    threading.Thread(target=_worker, daemon=True).start()


class DocuLabHandler(BaseHTTPRequestHandler):
    server_version = f"DocuLab/{APP_VERSION}"

    def log_message(self, fmt: str, *args: Any) -> None:
        try:
            print(f"[厦大专用版] {self.address_string()} - {fmt % args}", flush=True)
        except Exception:
            pass

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", _CSP_HEADER)

    @staticmethod
    def _extract_hostname(host_or_url: str) -> str:
        raw = (host_or_url or "").strip()
        if not raw:
            return ""
        if "://" in raw:
            return (urllib.parse.urlparse(raw).hostname or "").lower()
        parsed = urllib.parse.urlparse(f"http://{raw}")
        return (parsed.hostname or "").lower()

    def _check_local_request(self, is_write: bool = False) -> bool:
        """Block DNS-rebinding Host headers and cross-origin write requests to localhost."""
        host_hdr = (self.headers.get("Host") or "").strip()
        if host_hdr:
            hname = self._extract_hostname(host_hdr)
            if hname not in _ALLOWED_LOCAL_HOSTS:
                self._send_json({"error": "Forbidden: invalid Host header"}, 403)
                return False
        if is_write:
            origin_hdr = (self.headers.get("Origin") or "").strip()
            if origin_hdr:
                if origin_hdr.lower() == "null" or self._extract_hostname(origin_hdr) not in _ALLOWED_LOCAL_HOSTS:
                    self._send_json({"error": "Forbidden: cross-origin request blocked"}, 403)
                    return False
            else:
                ref_hdr = (self.headers.get("Referer") or "").strip()
                if ref_hdr and self._extract_hostname(ref_hdr) not in _ALLOWED_LOCAL_HOSTS:
                    self._send_json({"error": "Forbidden: cross-origin referer blocked"}, 403)
                    return False
        return True

    def _send_json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data: bytes, content_type: str, status: int = 200, filename: Optional[str] = None, no_cache: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if no_cache:
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        if filename:
            enc = urllib.parse.quote(filename)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{enc}")
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> Dict[str, Any]:
        ln = int(self.headers.get("Content-Length", "0") or "0")
        if ln <= 0:
            return {}
        if ln > MAX_JSON_BODY_BYTES:
            raise ValueError(f"请求体超过上限（最大允许 {MAX_JSON_BODY_BYTES // (1024 * 1024)}MB）")
        return json.loads(self.rfile.read(ln).decode("utf-8"))

    def _serve_static(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/") or "index.html"
        with _STATIC_CACHE_LOCK:
            empty = not _STATIC_CACHE
        if empty:
            preload_static()
        with _STATIC_CACHE_LOCK:
            entry = _STATIC_CACHE.get(clean) or _STATIC_CACHE.get("index.html")
        if entry:
            raw, gz, ctype = entry
            accept_enc = (self.headers.get("Accept-Encoding") or "").lower()
            if gz is not None and "gzip" in accept_enc:
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
                self.send_header("Content-Length", str(len(gz)))
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(gz)
                return
            self._send_bytes(raw, ctype, no_cache=True)
            return
        self._send_json({"error": "Static asset not found"}, 404)

    def _serve_file_with_range(self, file_path: str, mime_type: str, head_only: bool = False) -> None:
        p = Path(file_path)
        total = p.stat().st_size
        range_hdr = (self.headers.get("Range") or "").strip()
        start = 0
        end = total - 1 if total > 0 else 0
        is_partial = False

        if range_hdr.startswith("bytes=") and total > 0:
            spec = range_hdr[6:].split(",")[0].strip()
            if "-" in spec:
                s_part, e_part = spec.split("-", 1)
                try:
                    if s_part == "" and e_part != "":
                        suffix = int(e_part)
                        start = max(0, total - suffix)
                        end = total - 1
                    else:
                        start = int(s_part) if s_part else 0
                        end = int(e_part) if e_part else (total - 1)
                    if start < 0 or start >= total or end < start:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{total}")
                        self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                        return
                    end = min(end, total - 1)
                    is_partial = True
                except ValueError:
                    is_partial = False

        length = (end - start + 1) if total > 0 else 0
        self.send_response(206 if is_partial else 200)
        self.send_header("Content-Type", mime_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if is_partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self._send_security_headers()
        self.end_headers()
        if head_only or length <= 0:
            return
        try:
            with p.open("rb") as fp:
                if start > 0:
                    fp.seek(start)
                remaining = length
                chunk_size = 1024 * 1024
                while remaining > 0:
                    buf = fp.read(min(chunk_size, remaining))
                    if not buf:
                        break
                    self.wfile.write(buf)
                    remaining -= len(buf)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _handle_raw_upload(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        qget = lambda k, default="": (qs.get(k, [default])[0] or default)

        project_id = qget("project_id")
        if not project_id:
            return self._send_json({"error": "缺少 project_id"}, 400)
        filename = qget("filename")
        title = qget("title") or (Path(filename).stem if filename else "新建文献")
        mime_type = qget("mime_type") or (self.headers.get("Content-Type") or "application/octet-stream")
        source_citation = qget("source_citation") or filename
        doc_type = qget("doc_type", "handwritten")
        source_lang = qget("source_lang", "自动识别")
        target_lang = qget("target_lang", "简体中文")

        ln = int(self.headers.get("Content-Length", "0") or "0")
        file_relpath = ""
        segments = []
        auto_sniff_text = ""

        if ln > 0:
            ext = Path(filename).suffix.lower() or (mimetypes.guess_extension(mime_type) or ".bin")
            storage.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
            stored_name = f"{uuid.uuid4().hex[:12]}{ext}"
            dest = storage.UPLOADS_DIR / stored_name
            remaining = ln
            chunk_size = 4 * 1024 * 1024
            try:
                with dest.open("wb") as fp:
                    while remaining > 0:
                        chunk = self.rfile.read(min(chunk_size, remaining))
                        if not chunk:
                            break
                        fp.write(chunk)
                        remaining -= len(chunk)
            except Exception:
                if dest.exists():
                    try:
                        dest.unlink()
                    except Exception:
                        pass
                raise
            file_relpath = stored_name
            auto_sniff_text = filename
            if mime_type.startswith("text/") or ext in (".txt", ".md"):
                raw_bytes = dest.read_bytes()
                txt = raw_bytes.decode("utf-8", errors="replace").strip()
                auto_sniff_text = txt[:8000]
                paras = [p.strip() for p in txt.split("\n\n") if p.strip()]
                segments = [
                    {"id": f"seg_{i+1}", "original": p, "translation": "", "note": "", "confidence": "high"}
                    for i, p in enumerate(paras)
                ]
            elif ext == ".pdf" or "pdf" in mime_type.lower():
                # Read only up to first 2MB + last 1MB for identifier sniffing so 400MB+ PDFs never spike RAM
                file_sz = dest.stat().st_size
                if file_sz <= 32 * 1024 * 1024:
                    sample = dest.read_bytes()
                else:
                    with dest.open("rb") as fp:
                        head = fp.read(2 * 1024 * 1024)
                        fp.seek(max(0, file_sz - 1024 * 1024))
                        tail = fp.read(1024 * 1024)
                    sample = head + b"\n" + tail
                pdf_ids = citation_formatter.extract_text_identifiers_from_pdf_bytes(sample)
                if pdf_ids:
                    auto_sniff_text = f"{filename}\n{pdf_ids}"

        doc = storage.create_document({
            "project_id": project_id,
            "title": title,
            "filename": filename,
            "file_relpath": file_relpath,
            "mime_type": mime_type,
            "doc_type": doc_type,
            "source_lang": source_lang,
            "target_lang": target_lang,
            "era": qget("era", ""),
            "source_citation": source_citation,
            "segments": segments,
        })
        if auto_sniff_text:
            _spawn_auto_bib(doc["id"], auto_sniff_text)
        return self._send_json({"document": doc})

    def _handle_replace_file(self, doc_id: str) -> None:
        doc = storage.get_document(doc_id)
        if not doc or not doc.get("file_path"):
            return self._send_json({"error": "文献不存在或无原件文件"}, 404)
        dest = Path(doc["file_path"])
        if not dest.parent.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
        ln = int(self.headers.get("Content-Length", "0") or "0")
        if ln <= 0:
            return self._send_json({"error": "上传内容为空"}, 400)
        tmp = dest.with_suffix(dest.suffix + ".rot_tmp")
        remaining = ln
        chunk_size = 4 * 1024 * 1024
        try:
            with tmp.open("wb") as fp:
                while remaining > 0:
                    chunk = self.rfile.read(min(chunk_size, remaining))
                    if not chunk:
                        break
                    fp.write(chunk)
                    remaining -= len(chunk)
            os.replace(str(tmp), str(dest))
        except Exception:
            if tmp.exists():
                try:
                    tmp.unlink()
                except Exception:
                    pass
            raise
        _FILE_SHA256_CACHE.pop(str(dest), None)
        return self._send_json({"ok": True, "document": storage.get_document(doc_id)})

    def do_HEAD(self) -> None:
        if not self._check_local_request(is_write=False):
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/documents/") and path.endswith("/file"):
                doc_id = path.split("/")[3]
                doc = storage.get_document(doc_id)
                if not doc or not doc.get("file_path") or not os.path.exists(doc["file_path"]):
                    self.send_response(404)
                    self.end_headers()
                    return
                mime = doc.get("mime_type") or mimetypes.guess_type(doc["file_path"])[0] or "application/octet-stream"
                return self._serve_file_with_range(doc["file_path"], mime, head_only=True)
            self.send_response(200)
            self.end_headers()
        except Exception:
            self.send_response(500)
            self.end_headers()

    def do_GET(self) -> None:
        if not self._check_local_request(is_write=False):
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/api/backup/download":
                include_up = qs.get("include_uploads", ["0"])[0] in ("1", "true", "yes")
                zbytes = storage.create_backup_zip_bytes(include_uploads=include_up)
                fname = f"DocuLab_XMU_backup_{time.strftime('%Y%m%d_%H%M')}.zip"
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(zbytes)))
                self.end_headers()
                self.wfile.write(zbytes)
                return

            if path.startswith("/api/projects/") and path.endswith("/memory-pack"):
                pid = path.split("/")[3]
                pack = storage.export_project_memory_pack(pid)
                if not pack:
                    return self._send_json({"error": "项目不存在"}, 404)
                return self._send_json(pack)

            if routes.dispatch_get(self, path, qs):
                return

            if path == "/api/health":
                return self._send_json({
                    "ok": True,
                    "active": _SERVICE_ACTIVE,
                    "app": "DocuLab-XMU",
                    "version": APP_VERSION,
                    "build_fingerprint": RUNTIME_FINGERPRINT,
                    "release_date": RELEASE_DATE,
                    "db_integrity_ok": storage.LAST_INTEGRITY_OK,
                    "developer": DEVELOPER_CREDIT,
                    "os": platform.system(),
                    "data_dir": str(storage.DATA_DIR),
                    "is_frozen": storage.IS_FROZEN,
                    "releases_url": storage.RELEASES_URL,
                    "strict_offline_mode": storage.get_settings().get("strict_offline_mode", "0") == "1",
                })

            if path == "/api/ai/clean-progress":
                jk = (qs.get("job_key", [""])[0] or "").strip()
                with _CLEAN_PROGRESS_LOCK:
                    info = dict(_CLEAN_PROGRESS.get(jk) or {"stage": "", "pct": 0, "detail": ""})
                return self._send_json(info)

            if path == "/api/providers":
                return self._send_json({"providers": [storage.sanitize_provider_for_client(p) for p in storage.list_providers()]})

            if path == "/api/settings":
                return self._send_json({"settings": storage.get_settings()})

            if path == "/api/system/storage":
                info = storage.get_storage_info()
                info["app_version"] = APP_VERSION
                info["release_date"] = RELEASE_DATE
                return self._send_json(info)

            if path == "/api/brand-logo":
                for ext, ctype in ((".png", "image/png"), (".jpg", "image/jpeg"), (".jpeg", "image/jpeg"), (".webp", "image/webp"), (".svg", "image/svg+xml")):
                    custom_p = storage.UPLOADS_DIR / f"brand_logo{ext}"
                    if custom_p.exists():
                        return self._send_bytes(custom_p.read_bytes(), ctype, no_cache=True)
                return self._serve_static("logo.svg")

            if path == "/api/projects":
                return self._send_json({"projects": storage.list_projects()})

            if path.startswith("/api/projects/") and path.endswith("/processed"):
                pid = path.split("/")[3]
                return self._send_json({"documents": storage.list_project_processed_documents(pid)})
            if path.startswith("/api/projects/") and path.endswith("/entities"):
                pid = path.split("/")[3]
                return self._send_json(storage.get_project_entities(pid))
            if path.startswith("/api/projects/") and path.endswith("/notes"):
                pid = path.split("/")[3]
                return self._send_json(storage.get_project_notes(pid))
            if path == "/api/system/fonts":
                return self._send_json(manuscripts.list_system_fonts())
            if path == "/api/phrases":
                pid = (qs.get("project_id", [""])[0] or "").strip()
                cat = (qs.get("category", [""])[0] or "").strip()
                q = qs.get("q", [""])[0]
                return self._send_json({
                    "phrases": manuscripts.list_phrases(project_id=pid, category=cat, query=q),
                    "categories": manuscripts.PHRASE_CATEGORIES,
                })
            if path.startswith("/api/projects/") and path.endswith("/materials"):
                pid = path.split("/")[3]
                q = qs.get("q", [""])[0]
                style = (qs.get("style", ["auto"])[0] or "auto").strip().lower()
                cur_mid = (qs.get("manuscript_id", [""])[0] or "").strip()
                return self._send_json(
                    manuscripts.get_project_materials(
                        pid, query=q, citation_style=style, current_manuscript_id=cur_mid
                    )
                )
            if path.startswith("/api/writer/media/"):
                fname = urllib.parse.unquote(path[len("/api/writer/media/"):]).strip()
                if not fname or not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", fname) or ".." in fname:
                    return self._send_json({"error": "非法文件名"}, 400)
                media_path = storage.UPLOADS_DIR / "writer_media" / fname
                if not media_path.exists() or not media_path.is_file():
                    return self._send_json({"error": "图片不存在"}, 404)
                mime = mimetypes.guess_type(str(media_path))[0] or "application/octet-stream"
                return self._serve_file_with_range(str(media_path), mime, head_only=False)
            if path == "/api/manuscripts":
                pid = qs.get("project_id", ["__ALL__"])[0]
                return self._send_json({
                    "manuscripts": manuscripts.list_manuscripts(pid),
                    "presets": {k: v["label"] for k, v in docx_exporter.DOCX_PRESETS.items()},
                })
            if path.startswith("/api/manuscripts/") and path.endswith("/export-docx"):
                mid = path.split("/")[3]
                ms = manuscripts.get_manuscript(mid)
                if not ms:
                    return self._send_json({"error": "论文不存在"}, 404)
                preset = (qs.get("preset", [""])[0] or "").strip() or None
                docx_bytes = docx_exporter.export_manuscript_to_docx_bytes(ms, preset_override=preset)
                safe_title = (ms.get("title") or "manuscript").strip().replace("/", "_").replace("\\", "_")[:60]
                fname_utf8 = urllib.parse.quote(f"{safe_title}.docx")
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
                self.send_header("Content-Disposition", f'attachment; filename="DocuLab_Manuscript.docx"; filename*=UTF-8\'\'{fname_utf8}')
                self.send_header("Content-Length", str(len(docx_bytes)))
                self.send_header("Cache-Control", "no-store")
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(docx_bytes)
                return
            if path.startswith("/api/documents/") and path.endswith("/page-context"):
                did = path.split("/")[3]
                try:
                    pg_int = int(qs.get("pdf_page", ["1"])[0])
                except Exception:
                    pg_int = 1
                return self._send_json(manuscripts.get_document_page_context(did, pg_int))
            if path.startswith("/api/manuscripts/") and "/footnotes/" in path and path.endswith("/source"):
                parts = path.split("/")
                mid = parts[3]
                fn_id = parts[5] if len(parts) > 5 else ""
                info = manuscripts.get_footnote_source(mid, fn_id)
                return self._send_json({"source": info}) if info else self._send_json({"error": "未找到该脚注"}, 404)
            if path.startswith("/api/manuscripts/"):
                mid = path.split("/")[3]
                ms = manuscripts.get_manuscript(mid)
                return self._send_json({"manuscript": ms}) if ms else self._send_json({"error": "论文不存在"}, 404)

            if path.startswith("/api/projects/") and path.endswith("/bibliography"):
                pid = path.split("/")[3]
                style = (qs.get("style", ["auto"])[0] or "auto").strip().lower()
                proj = storage.get_project(pid)
                if not proj:
                    return self._send_json({"error": "项目不存在"}, 404)
                docs = storage.list_documents_summary(pid)
                entries = []
                for d in docs:
                    bib = citation_formatter.normalize_bib(d.get("bib"), d)
                    if style == "chicago":
                        formatted = citation_formatter.format_chicago_bibliography(bib)
                        footnote = citation_formatter.format_chicago_footnote(bib)
                    elif style == "lishi":
                        formatted = citation_formatter.format_lishi_bibliography(bib)
                        footnote = citation_formatter.format_lishi_footnote(bib)
                    else:
                        formatted = citation_formatter.format_auto_bibliography(bib)
                        footnote = citation_formatter.format_auto_footnote(bib)
                    entries.append({
                        "doc_id": d["id"],
                        "title": d["title"],
                        "category": bib.get("category", "archive"),
                        "bib": bib,
                        "formatted": formatted,
                        "footnote": footnote,
                    })
                grouped = {"book": [], "article": [], "archive": [], "visual": []}
                for e in entries:
                    cat = e["category"] if e["category"] in grouped else "archive"
                    grouped[cat].append(e["formatted"])
                sections = []
                labels = (("book", "一、专著与书籍"), ("article", "二、期刊论文与文章"), ("archive", "三、原始档案与手稿"), ("visual", "四、历史图像资料"))
                if style == "chicago":
                    labels = (("book", "Books"), ("article", "Articles"), ("archive", "Archival & Primary Sources"), ("visual", "Visual Materials"))
                for k, lbl in labels:
                    if grouped[k]:
                        sections.append(f"### {lbl}\n" + "\n".join(f"- {x}" for x in grouped[k]))
                full_text = "\n\n".join(sections) if sections else "（当前项目尚无文献条目）"
                return self._send_json({"style": style, "project_name": proj["name"], "entries": entries, "text": full_text})

            if path == "/api/search":
                q = qs.get("q", [""])[0]
                pid = qs.get("project_id", [None])[0]
                return self._send_json({"results": storage.search_local_knowledge(q, pid)})

            if path.startswith("/api/projects/") and path.endswith("/export"):
                pid = path.split("/")[3]
                fmt = qs.get("format", ["markdown"])[0].lower()
                tpl = qs.get("template", ["table"])[0]
                proj = storage.get_project(pid)
                if not proj:
                    return self._send_json({"error": "项目不存在"}, 404)
                docs = storage.list_documents(pid)
                safe = obsidian_exporter.sanitize_filename(proj["name"])
                if fmt == "bibtex":
                    bib_txt = obsidian_exporter.generate_project_bibtex(docs)
                    return self._send_bytes(bib_txt.encode("utf-8"), "application/x-bibtex; charset=utf-8", filename=f"{safe}_书目.bib")
                if fmt == "ris":
                    ris_txt = obsidian_exporter.generate_project_ris(docs)
                    return self._send_bytes(ris_txt.encode("utf-8"), "application/x-research-info-systems; charset=utf-8", filename=f"{safe}_书目.ris")
                md = obsidian_exporter.generate_project_bundle_markdown(proj, docs, template=tpl)
                return self._send_bytes(md.encode("utf-8"), "text/markdown; charset=utf-8", filename=f"{safe}_双语对照汇编.md")

            if path == "/api/documents":
                pid = qs.get("project_id", [None])[0]
                if (qs.get("summary", ["0"])[0] or "0").lower() in ("1", "true", "yes"):
                    return self._send_json({"documents": storage.list_documents_summary(pid)})
                return self._send_json({"documents": storage.list_documents(pid)})

            if path.startswith("/api/projects/") and path.endswith("/file-fingerprints"):
                pid = path.split("/")[3]
                docs = storage.list_documents_summary(pid)
                items = []
                for d in docs:
                    fp = d.get("file_path") or ""
                    sz = 0
                    if fp and os.path.exists(fp):
                        try:
                            sz = os.path.getsize(fp)
                        except OSError:
                            sz = 0
                    items.append({
                        "id": d.get("id"),
                        "filename": d.get("filename") or "",
                        "title": d.get("title") or "",
                        "file_size": sz,
                    })
                return self._send_json({"items": items})

            if path.startswith("/api/documents/") and path.endswith("/sha256"):
                doc_id = path.split("/")[3]
                doc = storage.get_document(doc_id)
                if not doc or not doc.get("file_path") or not os.path.exists(doc["file_path"]):
                    return self._send_json({"sha256": ""})
                return self._send_json({"sha256": _compute_file_sha256(doc["file_path"])})

            if path.startswith("/api/documents/") and path.endswith("/file"):
                doc_id = path.split("/")[3]
                doc = storage.get_document(doc_id)
                if not doc or not doc.get("file_path") or not os.path.exists(doc["file_path"]):
                    return self._send_json({"error": "原件文件不存在"}, 404)
                mime = doc.get("mime_type") or mimetypes.guess_type(doc["file_path"])[0] or "application/octet-stream"
                return self._serve_file_with_range(doc["file_path"], mime, head_only=False)

            if path.startswith("/api/documents/") and path.endswith("/export"):
                doc_id = path.split("/")[3]
                fmt = qs.get("format", ["markdown"])[0]
                tpl = qs.get("template", ["table"])[0]
                doc = storage.get_document(doc_id)
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                proj = storage.get_project(doc["project_id"])
                safe = obsidian_exporter.sanitize_filename(doc["title"])
                if fmt == "html":
                    return self._send_bytes(obsidian_exporter.generate_parallel_html(doc, proj).encode("utf-8"), "text/html; charset=utf-8", filename=f"{safe}.html")
                if fmt == "csv":
                    return self._send_bytes(("\ufeff" + obsidian_exporter.generate_segments_csv(doc)).encode("utf-8"), "text/csv; charset=utf-8", filename=f"{safe}.csv")
                if fmt == "json":
                    return self._send_bytes(json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8"), "application/json; charset=utf-8", filename=f"{safe}.json")
                md = obsidian_exporter.generate_obsidian_markdown(doc, proj, template=tpl)
                return self._send_bytes(md.encode("utf-8"), "text/markdown; charset=utf-8", filename=f"{safe}.md")

            if path.startswith("/api/documents/") and path.endswith("/annotations"):
                doc_id = path.split("/")[3]
                return self._send_json({"annotations": storage.list_document_annotations(doc_id)})

            if path.startswith("/api/documents/"):
                doc = storage.get_document(path.split("/")[3])
                return self._send_json({"document": doc}) if doc else self._send_json({"error": "文献不存在"}, 404)

            if not path.startswith("/api/"):
                return self._serve_static(path)

            self._send_json({"error": "Not found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)

    def _handle_update_from_zip(self) -> None:
        if storage.IS_FROZEN:
            return self._send_json(
                {"error": "请先完整备份数据，再从厦门大学云盘下载对应系统的厦大版安装包。"},
                400,
            )
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0:
            return self._send_json({"error": "未收到升级包文件内容"}, 400)
        if length > 200 * 1024 * 1024:
            return self._send_json({"error": "升级包体积过大（超过 200MB）"}, 400)
        raw_bytes = self.rfile.read(length)
        current_port = int(self.server.server_address[1]) if hasattr(self.server, "server_address") else 18765
        try:
            qs_upd = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            expected_sha256 = (self.headers.get("X-DocuLab-SHA256") or (qs_upd.get("sha256", [""])[0]) or "").strip()
            res = updater.prepare_and_launch_zip_update(raw_bytes, APP_VERSION, current_port, expected_sha256=expected_sha256)
        except ValueError as ve:
            return self._send_json({"error": str(ve)}, 400)
        except Exception as e:
            return self._send_json({"error": f"升级准备失败：{e}"}, 500)

        self._send_json(res)

        def _graceful_exit() -> None:
            time.sleep(0.35)
            try:
                self.server.shutdown()
            except Exception:
                pass
            time.sleep(0.6)
            os._exit(0)

        threading.Thread(target=_graceful_exit, daemon=True).start()

    def do_POST(self) -> None:
        if not self._check_local_request(is_write=True):
            return
        global _SERVICE_ACTIVE
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/documents/upload-raw":
                return self._handle_raw_upload()

            if path == "/api/system/update-from-zip":
                return self._handle_update_from_zip()

            if path.startswith("/api/documents/") and path.endswith("/replace-file"):
                return self._handle_replace_file(path.split("/")[3])

            try:
                body = self._read_json()
            except ValueError as ve:
                return self._send_json({"error": str(ve)}, 413)

            if not _SERVICE_ACTIVE and (path.startswith("/api/ai/") or path == "/api/tasks/offline-ocr-batch" or
                                       (path.startswith("/api/manuscripts/") and path.endswith("/ai-assist"))):
                return self._send_json({"error": "本地服务当前已停止，请先点击左下角「▶ 启动服务」后再运行 AI 任务。"}, 503)

            if routes.dispatch_post(self, path, body):
                return

            if path == "/api/service/stop":
                _SERVICE_ACTIVE = False
                return self._send_json({"ok": True, "active": False, "message": "本地服务已暂停，点击「启动服务」即可随时恢复"})

            if path == "/api/service/start":
                storage.init_db()
                preload_static()
                _SERVICE_ACTIVE = True
                return self._send_json({"ok": True, "active": True, "message": "本地服务已启动并就绪"})

            if path == "/api/shutdown":
                self._send_json({"ok": True, "message": "本地进程正在关闭"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            if path == "/api/system/open-data-dir":
                updater.open_folder_native(storage.DATA_DIR)
                return self._send_json({"ok": True, "data_dir": str(storage.DATA_DIR)})

            if path == "/api/system/pick-folder":
                prompt = (body.get("prompt") or "请选择 DocuLab 数据存储目录").strip()
                picked = updater.pick_folder_native(prompt)
                if picked:
                    return self._send_json({"ok": True, "path": picked})
                return self._send_json({"ok": False, "cancelled": True})

            if path == "/api/system/cleanup-legacy-data":
                try:
                    res = storage.cleanup_legacy_data()
                    return self._send_json(res)
                except ValueError as ve:
                    return self._send_json({"error": str(ve)}, 400)

            if path == "/api/system/change-data-dir":
                new_dir = (body.get("new_dir") or "").strip()
                mode = (body.get("mode") or "auto").strip()
                try:
                    info = storage.set_data_dir(new_dir, mode=mode)
                    info["app_version"] = APP_VERSION
                    info["release_date"] = RELEASE_DATE
                    return self._send_json({"ok": True, **info})
                except ValueError as ve:
                    return self._send_json({"error": str(ve)}, 400)

            if path == "/api/system/import-legacy-dir":
                src_dir = (body.get("source_dir") or "").strip()
                try:
                    info = storage.import_legacy_dir(src_dir)
                    info["app_version"] = APP_VERSION
                    info["release_date"] = RELEASE_DATE
                    return self._send_json(info)
                except ValueError as ve:
                    return self._send_json({"error": str(ve)}, 400)

            if path == "/api/system/dismiss-onboarding":
                return self._send_json(storage.dismiss_onboarding())

            if path in ("/api/xmu/setup", "/api/xmu/bind"):
                # Validate both choices before testing or persisting any credentials.
                setup = path == "/api/xmu/setup"
                choices = {}
                if setup:
                    for kind in ("ocr", "translate"):
                        pid, mid = body.get(kind + "_provider_id"), body.get(kind + "_model_id")
                        provider = storage.get_provider(pid) if isinstance(pid, str) else None
                        model = next((m for m in provider["models"] if m.get("id") == mid), None) if provider else None
                        if not model or (kind == "ocr" and not model.get("vision")) or (
                                kind == "translate" and provider["api_type"] in ("minicpm", "mineru", "paddleocr")):
                            return self._send_json({"error": "请选择有效的 OCR 引擎和翻译与研读模型。"}, 400)
                        choices[kind + "_provider_id"] = pid
                        choices[kind + "_model_id"] = mid
                if not setup or body.get("bind_key"):
                    campus = storage.get_provider("xmu")
                    key = str(body.get("api_key") or "").strip()
                    if not key or not key.isascii() or not key.isprintable() or " " in key:
                        return self._send_json({"error": "请粘贴完整的个人 API Key，不要包含空格或换行。"}, 400)
                    if not campus or not campus["models"]:
                        return self._send_json({"error": "请在平台设置中添加厦大模型。"}, 400)
                    model_id = body.get("model_id")
                    if setup:
                        model_id = (choices["translate_model_id"] if choices["translate_provider_id"] == "xmu"
                                    else campus["models"][0]["id"])
                    if not any(m["id"] == model_id for m in campus["models"]):
                        return self._send_json({"error": "请选择可用的厦大模型。"}, 400)
                    if body.get("test"):
                        check = llm_client.test_connection(dict(campus, api_key=key), model_id)
                        if not check["ok"]:
                            return self._send_json({"error": check["message"]}, 400)
                        for entry in campus["models"]:
                            if entry["id"] == model_id:
                                entry["verified"] = True
                    storage.save_provider(dict(campus, enabled=True, api_key=key))
                    if not setup and body.get("use_for_translation"):
                        choices.update(translate_provider_id="xmu", translate_model_id=model_id)
                elif body.get("test"):
                    return self._send_json({"error": "测试前请填写厦门大学 API Key。"}, 400)
                if choices:
                    storage.update_settings(choices, user_choice=True)
                return self._send_json({"ok": True, "tested": bool(body.get("test"))})

            # ---- Providers ----
            if path == "/api/providers":
                saved_p = storage.save_provider(body)
                return self._send_json({"provider": storage.sanitize_provider_for_client(saved_p)})

            if path == "/api/providers/test":
                prov = body.get("provider") or storage.get_provider(body.get("provider_id", ""))
                if not prov:
                    return self._send_json({"error": "未找到服务商配置"}, 404)
                prov = storage.resolve_provider_for_runtime(prov)
                model_id = (body.get("model_id") or "").strip() or (prov["models"][0]["id"] if prov.get("models") else "")
                if not model_id:
                    return self._send_json({"ok": False, "message": "请先选择或输入一个用于测试的模型 ID"}, 200)
                res = llm_client.test_connection(prov, model_id, net_opts=_get_net_opts(body.get("net_opts"), provider=prov))
                return self._send_json(res)

            if path == "/api/providers/fetch-models":
                prov = body.get("provider") or storage.get_provider(body.get("provider_id", ""))
                if not prov:
                    return self._send_json({"error": "未找到服务商配置"}, 404)
                prov = storage.resolve_provider_for_runtime(prov)
                models = llm_client.fetch_remote_models(prov, net_opts=_get_net_opts(body.get("net_opts"), provider=prov))
                return self._send_json({"models": models})

            # ---- Settings & Projects ----
            if path == "/api/settings":
                return self._send_json({"settings": storage.update_settings(body, user_choice=True)})

            if path == "/api/brand-logo":
                img_b64 = (body.get("image_b64") or "").strip()
                mime = (body.get("mime_type") or "image/png").lower()
                if not img_b64:
                    return self._send_json({"error": "未收到头像图片数据"}, 400)
                ext = ".jpg" if ("jpeg" in mime or "jpg" in mime) else (".webp" if "webp" in mime else (".svg" if "svg" in mime else ".png"))
                storage.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
                for old_ext in (".png", ".jpg", ".jpeg", ".webp", ".svg"):
                    old_p = storage.UPLOADS_DIR / f"brand_logo{old_ext}"
                    if old_p.exists():
                        try:
                            old_p.unlink()
                        except OSError:
                            pass
                (storage.UPLOADS_DIR / f"brand_logo{ext}").write_bytes(base64.b64decode(img_b64))
                return self._send_json({"ok": True})

            if path == "/api/projects":
                return self._send_json({"project": storage.create_project(body)})

            if path.startswith("/api/projects/") and path.endswith("/folders"):
                pid = path.split("/")[3]
                try:
                    proj = storage.create_project_folder(pid, body.get("name", ""))
                except ValueError as ve:
                    return self._send_json({"error": str(ve)}, 400)
                return self._send_json({"project": proj}) if proj else self._send_json({"error": "项目不存在"}, 404)

            if path.startswith("/api/projects/") and path.endswith("/folders/dissolve"):
                pid = path.split("/")[3]
                try:
                    proj = storage.dissolve_project_folder(pid, body.get("name", ""))
                except ValueError as ve:
                    return self._send_json({"error": str(ve)}, 400)
                return self._send_json({"project": proj}) if proj else self._send_json({"error": "项目不存在"}, 404)

            # ---- Documents ----
            if path == "/api/documents":
                file_relpath = ""
                filename = body.get("filename", "")
                mime_type = body.get("mime_type", "")
                file_b64 = body.get("file_b64", "")
                segments = body.get("segments", [])

                if file_b64:
                    raw_bytes = base64.b64decode(file_b64)
                    ext = Path(filename).suffix.lower() or (mimetypes.guess_extension(mime_type) or ".bin")
                    storage.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
                    stored_name = f"{uuid.uuid4().hex[:12]}{ext}"
                    (storage.UPLOADS_DIR / stored_name).write_bytes(raw_bytes)
                    file_relpath = stored_name

                    auto_sniff_text = filename
                    if mime_type.startswith("text/") or ext in (".txt", ".md"):
                        txt = raw_bytes.decode("utf-8", errors="replace").strip()
                        auto_sniff_text = txt[:8000]
                        paras = [p.strip() for p in txt.split("\n\n") if p.strip()]
                        segments = [
                            {"id": f"seg_{i+1}", "original": p, "translation": "", "note": "", "confidence": "high"}
                            for i, p in enumerate(paras)
                        ]
                    elif ext == ".pdf" or "pdf" in mime_type.lower():
                        pdf_ids = citation_formatter.extract_text_identifiers_from_pdf_bytes(raw_bytes)
                        if pdf_ids:
                            auto_sniff_text = f"{filename}\n{pdf_ids}"
                else:
                    auto_sniff_text = ""

                doc = storage.create_document({
                    "project_id": body["project_id"],
                    "title": body.get("title") or (Path(filename).stem if filename else "新建文献"),
                    "filename": filename,
                    "file_relpath": file_relpath,
                    "mime_type": mime_type,
                    "doc_type": body.get("doc_type", "handwritten"),
                    "source_lang": body.get("source_lang", "自动识别"),
                    "target_lang": body.get("target_lang", "简体中文"),
                    "era": body.get("era", ""),
                    "source_citation": body.get("source_citation", ""),
                    "segments": segments,
                })
                if auto_sniff_text:
                    _spawn_auto_bib(doc["id"], auto_sniff_text)
                return self._send_json({"document": doc})

            # ---- AI Processing ----
            if path == "/api/ai/detect-orientation":
                image_b64 = body.get("image_b64") or ""
                image_mime = body.get("image_mime") or "image/jpeg"
                if not image_b64:
                    return self._send_json({"error": "缺少待检测图片数据"}, 400)
                prov, mid = _resolve_provider_model("ocr", body)
                if prov and prov["id"] == "minicpm":
                    return self._send_json({"error": "方向检测需要单独选择支持图像的视觉模型。"}, 400)
                if not prov or prov.get("api_type") in ("mineru", "paddleocr"):
                    # Fallback to any ready vision-capable chat provider
                    prov, mid = _resolve_provider_model("translate", {})
                if not prov or not mid or prov.get("api_type") in ("mineru", "paddleocr"):
                    return self._send_json({"error": "请先在「AI 模型与接口」中配置至少一个视觉大模型（如通义千问、智谱、Gemini 或本地 Ollama）用于方向检测"}, 400)
                res = llm_client.run_detect_image_orientation(
                    prov, mid, image_b64, image_mime, net_opts=_get_net_opts(provider=prov)
                )
                return self._send_json({
                    "rotate": res.get("rotate", 0),
                    "reason": res.get("reason", ""),
                    "used_model": f"{prov['name']} / {mid}",
                })

            if path == "/api/ai/ocr":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                proj = storage.get_project(doc["project_id"])
                prov, mid = _resolve_provider_model("ocr", body)
                if not prov:
                    return self._send_json({"error": "尚未配置任何有效 API Key，请前往左侧「模型服务设置」填写并测试连接。"}, 400)

                image_b64 = body.get("image_b64")
                image_mime = body.get("image_mime") or doc.get("mime_type") or "image/jpeg"
                if not image_b64:
                    if not doc.get("file_path") or not os.path.exists(doc["file_path"]):
                        return self._send_json({"error": "当前文献没有可识别的图像原件"}, 400)
                    image_b64 = base64.b64encode(Path(doc["file_path"]).read_bytes()).decode("ascii")

                ocr_engine_label = f"{prov['name']} / {mid}"
                used_model_label = ocr_engine_label
                include_tr = bool(body.get("include_translation", True))
                warning = ""
                local_ocr = prov["id"] == "minicpm"
                if local_ocr or prov.get("api_type") in ("paddleocr", "mineru"):
                    if local_ocr:
                        result = minicpm.extract(image_b64)
                        ocr_engine_label += " · " + result["device"]
                        used_model_label = ocr_engine_label
                    elif prov.get("api_type") == "mineru":
                        result = llm_client.run_mineru_extract(
                            provider=prov,
                            image_b64=image_b64,
                            model_id=mid,
                            image_mime=image_mime,
                            net_opts=_get_net_opts(provider=prov),
                        )
                        ocr_engine_label = f"{prov['name']} ({mid or 'vlm'})"
                        used_model_label = ocr_engine_label
                    else:
                        result = llm_client.run_paddleocr_extract(
                            provider=prov,
                            image_b64=image_b64,
                            model_id=mid,
                            image_mime=image_mime,
                            net_opts=_get_net_opts(provider=prov),
                        )
                        ocr_engine_label = f"{prov['name']} ({mid or 'PaddleOCR'})"
                        used_model_label = ocr_engine_label
                    if include_tr and result.get("segments"):
                        try:
                            if local_ocr:
                                settings = storage.get_settings()
                                tr_prov = storage.get_provider(settings.get("translate_provider_id"))
                                tr_mid = settings.get("translate_model_id")
                                if (not tr_prov or not tr_prov["enabled"] or
                                        (not tr_prov["api_key"] and tr_prov["id"] != "ollama") or
                                        not any(m["id"] == tr_mid for m in tr_prov["models"])):
                                    raise RuntimeError("请在平台设置中启用默认翻译模型。")
                            else:
                                tr_prov, tr_mid = _resolve_provider_model("translate", {})
                            if not tr_prov:
                                raise RuntimeError(f"{prov['name']} 已完成文字识别，但尚未配置用于翻译的大模型 API Key，请前往「模型服务设置」配置默认翻译模型。")
                            tr_res = llm_client.run_parallel_translation(
                                provider=tr_prov,
                                model_id=tr_mid,
                                segments=result["segments"],
                                source_lang=body.get("source_lang", doc["source_lang"]),
                                target_lang=body.get("target_lang", doc["target_lang"]),
                                project=proj,
                                style=body.get("style", "academic"),
                                deep_polish=True,
                                prev_context=body.get("prev_context", ""),
                                net_opts=_get_net_opts(provider=tr_prov),
                            )
                            if local_ocr and not any(seg.get("translation", "").strip() for seg in tr_res["segments"]):
                                raise RuntimeError("翻译模型未返回译文。")
                            result["segments"] = tr_res["segments"]
                            result["summary"] = tr_res.get("summary") or result.get("summary", "")
                            used_model_label = f"{ocr_engine_label} → {tr_prov['name']} / {tr_mid}"
                        except Exception as exc:
                            if not local_ocr:
                                raise
                            include_tr = False
                            warning = f"本地原文已保存，翻译未完成。{exc}"
                else:
                    result = llm_client.run_ocr_and_optional_translate(
                        provider=prov,
                        model_id=mid,
                        image_b64=image_b64,
                        image_mime=image_mime,
                        doc_type=body.get("doc_type", doc["doc_type"]),
                        source_lang=body.get("source_lang", doc["source_lang"]),
                        target_lang=body.get("target_lang", doc["target_lang"]),
                        include_translation=include_tr,
                        style=body.get("style", "academic"),
                        project=proj,
                        custom_instruction=body.get("custom_instruction", ""),
                        prev_context=body.get("prev_context", ""),
                        source_prompt=body.get("source_prompt", doc.get("source_prompt", "")),
                        net_opts=_get_net_opts(provider=prov),
                    )
                src_ref = (body.get("source_ref") or doc.get("filename") or doc.get("title") or "").strip()
                pdf_page = body.get("pdf_page")
                try:
                    pdf_page = int(pdf_page) if pdf_page is not None and str(pdf_page).strip() != "" else None
                except Exception:
                    pdf_page = None
                new_segs = result["segments"]
                for seg in new_segs:
                    seg["source_ref"] = src_ref
                    if pdf_page is not None:
                        seg["pdf_page"] = pdf_page
                    seg.setdefault("user_note", "")
                    seg["ocr_engine"] = ocr_engine_label

                def _merge_prev_ocr_meta(target_seg: Dict[str, Any], prev_seg: Dict[str, Any]) -> None:
                    if prev_seg.get("user_note") and not target_seg.get("user_note"):
                        target_seg["user_note"] = prev_seg["user_note"]
                    if not include_tr and not (target_seg.get("translation") or "").strip() and (prev_seg.get("translation") or "").strip():
                        target_seg["translation"] = prev_seg["translation"]
                    # Preserve coordinate skeleton (bbox) from MinerU/PaddleOCR when re-OCRing with coordinate-less Vision LLM
                    if not target_seg.get("ocr_blocks") and prev_seg.get("ocr_blocks"):
                        target_seg["ocr_blocks"] = prev_seg["ocr_blocks"]
                    prev_orig_txt = (prev_seg.get("original") or "").strip()
                    new_orig_txt = (target_seg.get("original") or "").strip()
                    if prev_orig_txt and new_orig_txt and prev_orig_txt != new_orig_txt:
                        target_seg["alt_ocr_text"] = prev_orig_txt
                        target_seg["alt_ocr_engine"] = prev_seg.get("ocr_engine") or "上一版识别"
                    elif prev_seg.get("alt_ocr_text"):
                        target_seg["alt_ocr_text"] = prev_seg["alt_ocr_text"]
                        target_seg["alt_ocr_engine"] = prev_seg.get("alt_ocr_engine") or ""

                active_index = 0
                if bool(body.get("append", False)) and doc.get("segments"):
                    existing_segs = list(doc["segments"])
                    same_idx = [
                        i for i, s in enumerate(existing_segs)
                        if (pdf_page is not None and s.get("pdf_page") == pdf_page) or (src_ref and s.get("source_ref") == src_ref)
                    ]
                    if same_idx:
                        pos = same_idx[0]
                        prev_seg = existing_segs[pos]
                        if new_segs:
                            _merge_prev_ocr_meta(new_segs[0], prev_seg)
                        existing_segs = [s for i, s in enumerate(existing_segs) if i not in same_idx]
                        for j, seg in enumerate(new_segs):
                            existing_segs.insert(pos + j, seg)
                        final_segs = existing_segs
                        active_index = pos
                    else:
                        active_index = len(existing_segs)
                        final_segs = existing_segs + new_segs
                    for idx, seg in enumerate(final_segs):
                        seg["id"] = f"page_{idx + 1}"
                else:
                    if doc.get("segments") and new_segs:
                        _merge_prev_ocr_meta(new_segs[0], doc["segments"][0])
                    final_segs = new_segs
                    active_index = 0

                raw_det_lang = str(result.get("detected_language") or "").strip()
                if raw_det_lang.lower().startswith(("mineru", "paddleocr")):
                    raw_det_lang = ""
                updated = storage.update_document(doc["id"], {
                    "segments": final_segs,
                    "summary": result.get("summary") or doc.get("summary", ""),
                    "source_lang": raw_det_lang or body.get("source_lang") or doc["source_lang"],
                    "doc_type": body.get("doc_type", doc["doc_type"]),
                    "target_lang": body.get("target_lang", doc["target_lang"]),
                })
                ocr_sample = "\n".join((s.get("original") or "") for s in new_segs[:2])[:6000]
                if ocr_sample and not local_ocr:
                    _spawn_auto_bib(doc["id"], ocr_sample)
                return self._send_json({"document": updated, "active_index": active_index, "used_model": used_model_label, "warning": warning, "device_reason": result.get("reason", "")})

            if path == "/api/ai/proofread":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                proj = storage.get_project(doc["project_id"])
                prov, mid = _resolve_provider_model("ocr", body)
                if prov and prov["id"] == "minicpm":
                    return self._send_json({"error": "视觉精校需要通用视觉模型。可用「换模型重识并互校」比对 MiniCPM 结果。"}, 400)
                if not prov:
                    return self._send_json({"error": "尚未配置视觉识别模型 API Key"}, 400)
                image_b64 = body.get("image_b64")
                image_mime = body.get("image_mime") or doc.get("mime_type") or "image/jpeg"
                if not image_b64:
                    if not doc.get("file_path") or not os.path.exists(doc["file_path"]):
                        return self._send_json({"error": "缺少原件图像，无法执行视觉精校"}, 400)
                    image_b64 = base64.b64encode(Path(doc["file_path"]).read_bytes()).decode("ascii")
                segments = list(body.get("segments") or doc.get("segments") or [])
                if not segments:
                    return self._send_json({"error": "尚无初稿原文可供精校"}, 400)
                proof_engine_label = f"{prov['name']} / {mid}（视觉精校）"

                def _apply_proofread_diff(prev_seg: Dict[str, Any], new_seg: Dict[str, Any]) -> Dict[str, Any]:
                    merged_seg = dict(prev_seg)
                    merged_seg.update(new_seg)
                    # Preserve coordinate skeleton (bbox) from previous OCR (e.g. MinerU / PaddleOCR)
                    if not merged_seg.get("ocr_blocks") and prev_seg.get("ocr_blocks"):
                        merged_seg["ocr_blocks"] = prev_seg["ocr_blocks"]
                    prev_orig = (prev_seg.get("original") or "").strip()
                    new_orig = (merged_seg.get("original") or "").strip()
                    if prev_orig and new_orig and prev_orig != new_orig:
                        merged_seg["alt_ocr_text"] = prev_orig
                        merged_seg["alt_ocr_engine"] = prev_seg.get("ocr_engine") or "上一版识别"
                        merged_seg["ocr_engine"] = proof_engine_label
                    return merged_seg

                seg_index = body.get("segment_index")
                if seg_index is not None:
                    idx = int(seg_index)
                    if idx < 0 or idx >= len(segments):
                        return self._send_json({"error": "页码索引无效"}, 400)
                    res = llm_client.run_ocr_proofread(
                        provider=prov, model_id=mid, image_b64=image_b64, image_mime=image_mime,
                        segments=[segments[idx]], source_lang=body.get("source_lang", doc["source_lang"]),
                        project=proj, net_opts=_get_net_opts(provider=prov),
                    )
                    if res.get("segments"):
                        segments[idx] = _apply_proofread_diff(segments[idx], res["segments"][0])
                    final_segs = segments
                else:
                    res = llm_client.run_ocr_proofread(
                        provider=prov, model_id=mid, image_b64=image_b64, image_mime=image_mime,
                        segments=segments, source_lang=body.get("source_lang", doc["source_lang"]),
                        project=proj, net_opts=_get_net_opts(provider=prov),
                    )
                    final_segs = [
                        _apply_proofread_diff(segments[i], ns) if i < len(segments) else ns
                        for i, ns in enumerate(res.get("segments") or [])
                    ]
                updated = storage.update_document(doc["id"], {"segments": final_segs})
                return self._send_json({"document": updated, "used_model": proof_engine_label})

            if path == "/api/ai/translate":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                proj = storage.get_project(doc["project_id"])
                prov, mid = _resolve_provider_model("translate", body)
                if not prov:
                    return self._send_json({"error": "尚未配置翻译模型 API Key"}, 400)
                segments = body.get("segments") or doc.get("segments") or []
                if not segments:
                    return self._send_json({"error": "暂无可翻译的原文段落"}, 400)

                seg_index = body.get("segment_index")
                if seg_index is not None:
                    idx = int(seg_index)
                    if idx < 0 or idx >= len(segments):
                        return self._send_json({"error": "页码索引无效"}, 400)
                    prev_ctx = body.get("prev_context", "")
                    if not prev_ctx and idx > 0:
                        prev_seg = segments[idx - 1]
                        p_orig = (prev_seg.get("original") or "").strip()[-220:]
                        p_trans = (prev_seg.get("translation") or "").strip()[-220:]
                        if p_orig or p_trans:
                            prev_ctx = f"上页原文末尾：{p_orig}\n上页译文末尾：{p_trans}"
                    res = llm_client.run_parallel_translation(
                        provider=prov, model_id=mid, segments=[segments[idx]],
                        source_lang=body.get("source_lang", doc["source_lang"]),
                        target_lang=body.get("target_lang", doc["target_lang"]),
                        project=proj, style=body.get("style", "academic"),
                        deep_polish=bool(body.get("deep_polish", True)),
                        prev_context=prev_ctx,
                        net_opts=_get_net_opts(provider=prov),
                    )
                    if res.get("segments"):
                        segments[idx] = res["segments"][0]
                    updated = storage.update_document(doc["id"], {
                        "segments": segments,
                        "summary": res.get("summary") or doc.get("summary", ""),
                        "target_lang": body.get("target_lang", doc["target_lang"]),
                    })
                    return self._send_json({"document": updated, "used_model": f"{prov['name']} / {mid}"})

                res = llm_client.run_parallel_translation(
                    provider=prov, model_id=mid, segments=segments,
                    source_lang=body.get("source_lang", doc["source_lang"]),
                    target_lang=body.get("target_lang", doc["target_lang"]),
                    project=proj, style=body.get("style", "academic"),
                    deep_polish=bool(body.get("deep_polish", True)),
                    prev_context=body.get("prev_context", ""),
                    net_opts=_get_net_opts(provider=prov),
                )
                updated = storage.update_document(doc["id"], {
                    "segments": res["segments"],
                    "summary": res.get("summary") or doc.get("summary", ""),
                    "target_lang": body.get("target_lang", doc["target_lang"]),
                })
                return self._send_json({"document": updated, "used_model": f"{prov['name']} / {mid}"})

            if path == "/api/ai/crop-ocr":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                proj = storage.get_project(doc["project_id"])
                prov, mid = _resolve_provider_model("ocr", body)
                if not prov:
                    return self._send_json({"error": "尚未配置视觉识别模型 API Key"}, 400)
                if prov.get("api_type") in ("paddleocr", "mineru"):
                    v_cands = [
                        p for p in storage.list_providers()
                        if p.get("api_type") not in ("paddleocr", "mineru", "minicpm") and p["id"] != "xmu"
                        and ((p.get("api_key") or "").strip() or (p.get("id") == "ollama" and p.get("enabled")))
                        and any(m.get("vision") for m in p.get("models", []))
                    ]
                    if v_cands:
                        prov = v_cands[0]
                        vmods = [m for m in prov.get("models", []) if m.get("vision")]
                        mid = vmods[0]["id"]
                image_b64 = body.get("image_b64", "")
                if not image_b64:
                    return self._send_json({"error": "未收到局部裁切图像"}, 400)
                if prov["id"] == "minicpm":
                    local = minicpm.request(image_b64)
                    return self._send_json({"original": local["text"],
                                            "translation": "", "note": "MiniCPM 本地识别", "used_model": mid + " · " + local["device"]})
                if prov.get("api_type") == "paddleocr":
                    r = llm_client.run_paddleocr_extract(prov, image_b64, mid, body.get("image_mime", "image/png"), net_opts=_get_net_opts(provider=prov))
                    txt = r["segments"][0]["original"] if r.get("segments") else ""
                    return self._send_json({"original": txt, "translation": "", "note": "由 PaddleOCR 局部识别", "used_model": f"{prov['name']} / {mid}"})
                if prov.get("api_type") == "mineru":
                    r = llm_client.run_mineru_extract(prov, image_b64, mid, body.get("image_mime", "image/png"), net_opts=_get_net_opts(provider=prov))
                    txt = r["segments"][0]["original"] if r.get("segments") else ""
                    return self._send_json({"original": txt, "translation": "", "note": "由 MinerU 局部识别", "used_model": f"{prov['name']} / {mid}"})
                crop_res = llm_client.run_crop_ocr(
                    provider=prov, model_id=mid, image_b64=image_b64,
                    image_mime=body.get("image_mime", "image/png"),
                    source_lang=body.get("source_lang", doc["source_lang"]),
                    target_lang=body.get("target_lang", doc["target_lang"]),
                    surrounding_context=body.get("surrounding_context", ""),
                    project=proj, net_opts=_get_net_opts(provider=prov),
                )
                crop_res["used_model"] = f"{prov['name']} / {mid}"
                return self._send_json(crop_res)

            if path == "/api/ai/clean-pdf":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                if not doc.get("file_path") or not os.path.exists(doc["file_path"]):
                    return self._send_json({"error": "当前文献缺少本地 PDF 原件"}, 400)
                engine = (body.get("engine") or "auto").strip().lower()
                req_pid = (body.get("provider_id") or "").strip()
                prov = None
                mid = ""
                settings_cur = storage.get_settings()
                if req_pid:
                    cand = storage.get_provider(req_pid)
                    if cand and cand.get("api_type") in ("mineru", "paddleocr"):
                        prov = cand
                        default_m = ("auto" if cand["id"] == "mineru_local" else "vlm") if cand.get("api_type") == "mineru" else "PaddleOCR-VL-1.6"
                        mid = body.get("model_id") or (settings_cur.get("ocr_model_id") if settings_cur.get("ocr_provider_id") == cand["id"] else "") or (cand["models"][0]["id"] if cand.get("models") else default_m)
                if not prov and engine == "mineru":
                    # Prefer active OCR MinerU provider if set, else mineru_local (if enabled), else cloud mineru
                    cur_ocr_pid = settings_cur.get("ocr_provider_id") or ""
                    m_cands = []
                    if cur_ocr_pid in ("mineru_local", "mineru"):
                        m_cands.append(cur_ocr_pid)
                    for cid in ("mineru_local", "mineru"):
                        if cid not in m_cands:
                            m_cands.append(cid)
                    for cid in m_cands:
                        p = storage.get_provider(cid)
                        if not p:
                            continue
                        is_local_m = "mineru.net" not in (p.get("base_url") or "").lower()
                        ready_m = (bool(p.get("enabled")) and bool((p.get("base_url") or "").strip())) if is_local_m else bool((p.get("api_key") or "").strip())
                        if ready_m:
                            prov = p
                            break
                    if not prov:
                        prov = storage.get_provider("mineru_local") or storage.get_provider("mineru")
                    if prov:
                        default_m = "auto" if "mineru.net" not in (prov.get("base_url") or "").lower() else "vlm"
                        mid = body.get("model_id") or (settings_cur.get("ocr_model_id") if settings_cur.get("ocr_provider_id") == prov["id"] else "") or (prov["models"][0]["id"] if prov.get("models") else default_m)
                elif not prov and engine == "paddleocr":
                    prov = storage.get_provider("paddleocr")
                    mid = body.get("model_id") or (settings_cur.get("ocr_model_id") if settings_cur.get("ocr_provider_id") == "paddleocr" else "") or "PaddleOCR-VL-1.6"
                elif not prov:
                    for cand_id, def_m in (("mineru_local", "auto"), ("mineru", "vlm"), ("paddleocr", "PaddleOCR-VL-1.6")):
                        p = storage.get_provider(cand_id)
                        if p and (p.get("api_key") or (p.get("api_type") == "mineru" and p.get("enabled") and "mineru.net" not in (p.get("base_url") or "").lower())):
                            prov = p
                            mid = (settings_cur.get("ocr_model_id") if settings_cur.get("ocr_provider_id") == cand_id else "") or def_m
                            break
                if not prov:
                    return self._send_json({"error": "请先在「模型服务设置」中配置 MinerU（本地/局域网或云端）或飞桨 PaddleOCR API。"}, 400)
                start_page_raw = body.get("start_page")
                end_page_raw = body.get("end_page")
                page_ranges = str(body.get("page_ranges") or "").strip()
                start_page = 1
                end_page: Optional[int] = None
                if start_page_raw is not None and end_page_raw is not None:
                    try:
                        sp, ep = int(start_page_raw), int(end_page_raw)
                        if sp >= 1 and ep >= sp:
                            start_page = sp
                            end_page = ep
                            if not page_ranges:
                                page_ranges = f"{sp}-{ep}"
                    except Exception:
                        pass
                job_key = str(body.get("job_key") or "").strip()
                def _report_progress(stage: str, pct: int, detail: str) -> None:
                    if not job_key:
                        return
                    now_t = time.time()
                    with _CLEAN_PROGRESS_LOCK:
                        _CLEAN_PROGRESS[job_key] = {"stage": stage, "pct": max(0, min(100, int(pct))), "detail": detail, "updated_at": now_t}
                        if len(_CLEAN_PROGRESS) > 60:
                            stale = [k for k, v in _CLEAN_PROGRESS.items() if now_t - v.get("updated_at", 0) > 3600]
                            for k in stale:
                                _CLEAN_PROGRESS.pop(k, None)
                _report_progress("upload", 5, "正在准备文件并连接解析服务...")
                pdf_bytes = Path(doc["file_path"]).read_bytes()
                fname = doc.get("filename") or f"{doc['title']}.pdf"
                if prov.get("api_type") == "mineru":
                    is_selfhosted_mineru = "mineru.net" not in (prov.get("base_url") or "").lower()
                    chunk_size = 15
                    if is_selfhosted_mineru and end_page is not None and (end_page - start_page + 1) > chunk_size:
                        pages = []
                        chunks = [
                            (c_start, min(end_page, c_start + chunk_size - 1))
                            for c_start in range(start_page, end_page + 1, chunk_size)
                        ]
                        for ci, (c_start, c_end) in enumerate(chunks, 1):
                            def _chunk_prog(stage: str, pct: int, detail: str, _ci=ci, _cn=len(chunks), _cs=c_start, _ce=c_end) -> None:
                                base_p = int(((_ci - 1) / max(1, _cn)) * 90)
                                span_p = int((pct / 100.0) * (90.0 / max(1, _cn)))
                                _report_progress(stage, min(95, 5 + base_p + span_p), f"[分批 {_ci}/{_cn} · 第 {_cs}–{_ce} 页] {detail}")
                            sub_pages = llm_client.run_mineru_parse_file(
                                prov, pdf_bytes, filename=fname, model_id=mid,
                                page_ranges=f"{c_start}-{c_end}", start_page=c_start, end_page=c_end, timeout=900,
                                net_opts=_get_net_opts(provider=prov), progress_cb=_chunk_prog,
                            )
                            pages.extend(sub_pages)
                    else:
                        pages = llm_client.run_mineru_parse_file(
                            prov, pdf_bytes, filename=fname, model_id=mid,
                            page_ranges=page_ranges, start_page=start_page, end_page=end_page, timeout=900,
                            net_opts=_get_net_opts(provider=prov), progress_cb=_report_progress,
                        )
                    eng_label = f"{prov['name']} ({mid or 'auto'})"
                    for pg_item in pages:
                        pg_item.setdefault("ocr_engine", eng_label)
                else:
                    pages = llm_client.run_paddleocr_pdf_pages(
                        prov, pdf_bytes, filename=fname, model_id=mid,
                        page_ranges=page_ranges, start_page=start_page, timeout=900,
                        net_opts=_get_net_opts(provider=prov), progress_cb=_report_progress,
                    )
                    p_eng_label = f"{prov['name']} ({mid or 'PaddleOCR'})"
                    for pg_item in pages:
                        pg_item.setdefault("ocr_engine", p_eng_label)
                if not pages:
                    return self._send_json({"error": "当前批次清洗未提取到有效文本内容"}, 400)
                _report_progress("done", 100, f"已提取 {len(pages)} 页，正在写入本地数据库...")
                updated = storage.import_document_pages(doc["id"], pages, overwrite=bool(body.get("overwrite", False)))
                if start_page <= 5:
                    head_txt = "\n".join((p.get("original") or "") for p in pages[:5])[:8000]
                    if head_txt:
                        _spawn_auto_bib(doc["id"], head_txt)
                return self._send_json({"document": updated, "page_count": len(pages), "page_ranges": page_ranges, "used_model": f"{prov['name']} / {mid}"})

            if path.startswith("/api/documents/") and path.endswith("/annotations"):
                doc_id = path.split("/")[3]
                if not storage.get_document(doc_id):
                    return self._send_json({"error": "文献不存在"}, 404)
                ann = storage.upsert_text_annotation(doc_id, body)
                return self._send_json({
                    "annotation": ann,
                    "annotations": storage.list_document_annotations(doc_id),
                })

            if path.startswith("/api/documents/") and path.endswith("/import-pages"):
                doc_id = path.split("/")[3]
                pages = body.get("pages") or []
                if not pages:
                    return self._send_json({"error": "未提供有效页文本数据"}, 400)
                updated = storage.import_document_pages(doc_id, pages, overwrite=bool(body.get("overwrite", False)))
                if not updated:
                    return self._send_json({"error": "文献不存在"}, 404)
                head_txt = "\n".join((p.get("original") or "") for p in pages[:5])[:8000]
                if head_txt:
                    _spawn_auto_bib(doc_id, head_txt)
                return self._send_json({"document": updated, "page_count": len(pages)})

            if path.startswith("/api/documents/") and path.endswith("/auto-bib"):
                doc_id = path.split("/")[3]
                text = (body.get("text") or "").strip()
                force = bool(body.get("force", False))
                updated, method = _apply_auto_bib(doc_id, text, force=force)
                if updated:
                    return self._send_json({"enriched": True, "method": method, "document": updated})
                return self._send_json({"enriched": False, "method": ""})

            if path == "/api/ai/polish-segment":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                proj = storage.get_project(doc["project_id"])
                prov, mid = _resolve_provider_model("translate", body)
                if not prov:
                    return self._send_json({"error": "尚未配置翻译模型 API Key"}, 400)
                idx = int(body.get("index", 0))
                segments = body.get("segments") or doc.get("segments") or []
                if idx < 0 or idx >= len(segments):
                    return self._send_json({"error": "段落索引无效"}, 400)
                seg = segments[idx]
                res = llm_client.run_single_segment_polish(
                    provider=prov, model_id=mid,
                    original=seg.get("original", ""),
                    current_translation=seg.get("translation", ""),
                    source_lang=body.get("source_lang", doc["source_lang"]),
                    target_lang=body.get("target_lang", doc["target_lang"]),
                    style=body.get("style", "academic"),
                    user_hint=body.get("user_hint", ""),
                    project=proj, net_opts=_get_net_opts(provider=prov),
                )
                segments[idx]["translation"] = res["translation"]
                if res.get("note"):
                    segments[idx]["note"] = res["note"]
                updated = storage.update_document(doc["id"], {"segments": segments})
                return self._send_json({"document": updated})

            if path == "/api/ai/extract-entities":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                proj = storage.get_project(doc["project_id"])
                prov, mid = _resolve_provider_model("translate", body)
                if not prov:
                    return self._send_json({"error": "尚未配置分析模型 API Key"}, 400)
                entities = llm_client.run_entity_extraction(prov, mid, doc.get("segments") or [], proj, net_opts=_get_net_opts(provider=prov))
                updated = storage.update_document(doc["id"], {"entities": entities})
                return self._send_json({"document": updated, "entities": entities})

            if path == "/api/bib/lookup":
                q = (body.get("query") or "").strip()
                if not q:
                    return self._send_json({"error": "请输入书名、篇名、DOI 或 ISBN"}, 400)
                cat = (body.get("category") or "").strip().lower()
                cands = citation_formatter.lookup_web_bibliography(q, net_opts=_get_net_opts(), category=cat)
                return self._send_json({"candidates": cands})

            if path == "/api/ai/extract-bib":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                prov, mid = _resolve_provider_model("ocr", body)
                if prov and prov["id"] == "minicpm":
                    return self._send_json({"error": "扉页著录需要单独选择支持图像的视觉模型。"}, 400)
                if not prov:
                    return self._send_json({"error": "尚未配置视觉识别模型 API Key"}, 400)
                if prov.get("api_type") in ("paddleocr", "mineru"):
                    v_cands = [
                        p for p in storage.list_providers()
                        if p.get("api_type") not in ("paddleocr", "mineru", "minicpm") and p["id"] != "xmu"
                        and ((p.get("api_key") or "").strip() or (p.get("id") == "ollama" and p.get("enabled")))
                        and any(m.get("vision") for m in p.get("models", []))
                    ]
                    if v_cands:
                        prov = v_cands[0]
                        vmods = [m for m in prov.get("models", []) if m.get("vision")]
                        mid = vmods[0]["id"]
                image_b64 = body.get("image_b64", "")
                image_mime = body.get("image_mime") or doc.get("mime_type") or "image/jpeg"
                if not image_b64:
                    if not doc.get("file_path") or not os.path.exists(doc["file_path"]):
                        return self._send_json({"error": "请先在左侧原件视图切换到扉页或版权页"}, 400)
                    image_b64 = base64.b64encode(Path(doc["file_path"]).read_bytes()).decode("ascii")
                raw_bib = llm_client.run_extract_bib_from_image(prov, mid, image_b64, image_mime, net_opts=_get_net_opts(provider=prov))
                norm_bib = citation_formatter.normalize_bib(raw_bib, doc)
                return self._send_json({"bib": norm_bib, "used_model": f"{prov['name']} / {mid}"})

            if path == "/api/ai/qa":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                q = (body.get("question") or "").strip()
                if not q:
                    return self._send_json({"error": "请输入问题"}, 400)
                proj = storage.get_project(doc["project_id"])
                prov, mid = _resolve_provider_model("translate", body)
                if not prov:
                    return self._send_json({"error": "尚未配置研读模型 API Key"}, 400)
                qa_scope = (body.get("scope") or "page").strip().lower()
                seg_idx = body.get("segment_index")
                try:
                    seg_idx = int(seg_idx) if seg_idx is not None else None
                except Exception:
                    seg_idx = None
                answer = llm_client.run_document_qa(prov, mid, doc, q, proj, scope=qa_scope, segment_index=seg_idx, net_opts=_get_net_opts(provider=prov))
                hist = list(doc.get("chat_history") or [])
                hist.append({"role": "user", "content": q, "ts": time.time()})
                hist.append({"role": "assistant", "content": answer, "ts": time.time()})
                updated = storage.update_document(doc["id"], {"chat_history": hist})
                return self._send_json({"answer": answer, "document": updated})

            if path.startswith("/api/projects/") and path.endswith("/suggest-glossary"):
                pid = path.split("/")[3]
                proj = storage.get_project(pid)
                if not proj:
                    return self._send_json({"error": "项目不存在"}, 404)
                prov, mid = _resolve_provider_model("translate", body)
                if not prov:
                    return self._send_json({"error": "尚未配置翻译/研读模型 API Key"}, 400)
                docs = storage.list_documents(pid)
                suggestions = llm_client.run_suggest_glossary(
                    provider=prov,
                    model_id=mid,
                    project=proj,
                    documents=docs,
                    net_opts=_get_net_opts(provider=prov),
                )
                return self._send_json({"suggestions": suggestions, "used_model": f"{prov['name']} / {mid}"})

            # ---- Obsidian ----
            if path == "/api/obsidian/preview":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                proj = storage.get_project(doc["project_id"])
                s = storage.get_settings()
                tpl = body.get("template") or s.get("obsidian_template", "table")
                notes_only = str(body.get("notes_only", s.get("obsidian_notes_only", "false"))).lower() == "true"
                return self._send_json({
                    "markdown": obsidian_exporter.generate_obsidian_markdown(doc, proj, template=tpl, notes_only=notes_only),
                    "obsidian_uri": obsidian_exporter.build_obsidian_new_uri(doc, proj, template=tpl, notes_only=notes_only),
                })

            if path == "/api/obsidian/preview-project":
                pid = body.get("project_id")
                proj = storage.get_project(pid) if pid else None
                if not proj:
                    return self._send_json({"error": "项目不存在"}, 404)
                docs = [d for d in storage.list_documents(pid) if (d.get("segments") or [])]
                links_map = {d["id"]: obsidian_exporter.resolve_target_note_name(d)[0] for d in docs}
                moc_md = obsidian_exporter.generate_project_moc_markdown(proj, docs, links_map)
                return self._send_json({"markdown": moc_md, "doc_count": len(docs)})

            if path == "/api/obsidian/sync":
                doc = storage.get_document(body["document_id"])
                if not doc:
                    return self._send_json({"error": "文献不存在"}, 404)
                proj = storage.get_project(doc["project_id"])
                s = storage.get_settings()
                res = obsidian_exporter.write_to_obsidian_vault(
                    doc=doc,
                    project=proj,
                    vault_path=body.get("vault_path") or s.get("obsidian_vault_path", ""),
                    subfolder=body.get("subfolder") if "subfolder" in body else s.get("obsidian_subfolder", "DocuLabSources"),
                    template=body.get("template") or s.get("obsidian_template", "table"),
                    copy_image=str(body.get("copy_image", s.get("obsidian_copy_image", "true"))).lower() == "true",
                    append_mode=str(body.get("append_mode", s.get("obsidian_append_mode", "true"))).lower() == "true",
                    custom_note_name=body.get("custom_note_name") if "custom_note_name" in body else s.get("obsidian_custom_note_name", ""),
                    notes_only=str(body.get("notes_only", s.get("obsidian_notes_only", "false"))).lower() == "true",
                    attachments_dir=body.get("attachments_dir") if "attachments_dir" in body else s.get("obsidian_attachments_dir", "attachments"),
                )
                storage.mark_document_synced(doc["id"])
                res["last_synced_at"] = time.time()
                return self._send_json(res)

            if path.startswith("/api/projects/") and path.endswith("/memory-pack"):
                pid = path.split("/")[3]
                res = storage.import_project_memory_pack(pid, body, merge_glossary=bool(body.get("merge_glossary", True)))
                if not res:
                    return self._send_json({"error": "项目不存在"}, 404)
                return self._send_json(res)

            if path == "/api/obsidian/preview-sync-diff":
                proj = storage.get_project(body.get("project_id", ""))
                if not proj:
                    return self._send_json({"error": "项目不存在"}, 404)
                settings = storage.get_settings()
                vault_path = (body.get("vault_path") or settings.get("obsidian_vault_path") or "").strip()
                if not vault_path:
                    return self._send_json({"error": "请先填写 Obsidian Vault 路径"}, 400)
                subfolder = body.get("subfolder", settings.get("obsidian_subfolder", "DocuLabSources"))
                notes_only = bool(body.get("notes_only", str(settings.get("obsidian_notes_only", "false")).lower() == "true"))
                docs = storage.list_documents(proj["id"])
                target_dir = Path(vault_path).expanduser() / (subfolder or "DocuLabSources")
                create_cnt, update_cnt, skip_cnt = 0, 0, 0
                seen_names = set()
                for d in docs:
                    segs = d.get("segments") or []
                    if not segs and not (d.get("notes") or "").strip():
                        skip_cnt += 1
                        continue
                    if notes_only:
                        has_any_note = bool((d.get("notes") or "").strip()) or any(bool((s.get("user_note") or "").strip()) for s in segs if isinstance(s, dict))
                        if not has_any_note:
                            skip_cnt += 1
                            continue
                    fname = obsidian_exporter._safe_filename(d.get("title") or "未命名文献") + ".md"
                    if fname in seen_names:
                        continue
                    seen_names.add(fname)
                    if (target_dir / fname).exists():
                        update_cnt += 1
                    else:
                        create_cnt += 1
                moc_name = obsidian_exporter._safe_filename(f"《{proj.get('name', '研究项目')}》_研究总览") + ".md"
                return self._send_json({
                    "create_count": create_cnt,
                    "update_count": update_cnt,
                    "skip_count": skip_cnt,
                    "moc_name": moc_name,
                    "moc_exists": (target_dir / moc_name).exists(),
                })

            if path == "/api/obsidian/sync-project":
                pid = body.get("project_id")
                proj = storage.get_project(pid) if pid else None
                if not proj:
                    return self._send_json({"error": "项目不存在"}, 404)
                docs = storage.list_documents(pid)
                s = storage.get_settings()
                res = obsidian_exporter.write_project_to_obsidian_vault(
                    project=proj,
                    documents=docs,
                    vault_path=body.get("vault_path") or s.get("obsidian_vault_path", ""),
                    subfolder=body.get("subfolder") if "subfolder" in body else s.get("obsidian_subfolder", "DocuLabSources"),
                    template=body.get("template") or s.get("obsidian_template", "table"),
                    copy_image=str(body.get("copy_image", s.get("obsidian_copy_image", "true"))).lower() == "true",
                    append_mode=str(body.get("append_mode", s.get("obsidian_append_mode", "true"))).lower() == "true",
                    notes_only=str(body.get("notes_only", s.get("obsidian_notes_only", "false"))).lower() == "true",
                    attachments_dir=body.get("attachments_dir") if "attachments_dir" in body else s.get("obsidian_attachments_dir", "attachments"),
                )
                for d in docs:
                    if d.get("segments"):
                        storage.mark_document_synced(d["id"])
                res["last_synced_at"] = time.time()
                return self._send_json(res)

            if path == "/api/citations/format-preview":
                try:
                    return self._send_json(manuscripts.format_citation_preview(body))
                except ValueError as ve:
                    return self._send_json({"error": str(ve)}, 400)
            if path == "/api/phrases":
                try:
                    phr = manuscripts.create_phrase(
                        text=body.get("text") or "",
                        project_id="" if body.get("is_global") else (body.get("project_id") or ""),
                        category=body.get("category") or "analysis",
                        lang=body.get("lang") or "",
                        note=body.get("note") or "",
                        source_doc_id=body.get("source_doc_id") or "",
                    )
                except ValueError as ve:
                    return self._send_json({"error": str(ve)}, 400)
                return self._send_json({"phrase": phr})

            if path == "/api/writer/media":
                data_b64 = (body.get("data_b64") or "").strip()
                mime = (body.get("mime_type") or "image/png").strip().lower()
                if "," in data_b64 and data_b64.startswith("data:"):
                    header_part, data_b64 = data_b64.split(",", 1)
                    m_mime = re.search(r"data:([^;]+);base64", header_part, re.IGNORECASE)
                    if m_mime:
                        mime = m_mime.group(1).strip().lower()
                ext_map = {
                    "image/png": ".png",
                    "image/jpeg": ".jpg",
                    "image/jpg": ".jpg",
                    "image/webp": ".webp",
                    "image/gif": ".gif",
                }
                if mime not in ext_map:
                    return self._send_json({"error": "仅支持 PNG / JPG / WebP / GIF 格式图片"}, 400)
                try:
                    raw = base64.b64decode(data_b64)
                except Exception:
                    return self._send_json({"error": "图片数据解码失败"}, 400)
                if not raw or len(raw) > 12 * 1024 * 1024:
                    return self._send_json({"error": "图片为空或超过 12MB 限制"}, 400)
                media_dir = storage.UPLOADS_DIR / "writer_media"
                media_dir.mkdir(parents=True, exist_ok=True)
                safe_name = f"wfig_{uuid.uuid4().hex[:12]}{ext_map[mime]}"
                (media_dir / safe_name).write_bytes(raw)
                return self._send_json({"url": f"/api/writer/media/{safe_name}", "filename": safe_name, "mime_type": mime})
            if path == "/api/manuscripts":
                pid = (body.get("project_id") or "").strip()
                ms = manuscripts.create_manuscript(
                    project_id=pid,
                    title=body.get("title") or "未命名论文草稿",
                    author=body.get("author") or "",
                    citation_style=body.get("citation_style") or "auto",
                    docx_preset=body.get("docx_preset") or "lishi_journal",
                )
                return self._send_json({"manuscript": ms})

            if path.startswith("/api/manuscripts/") and path.endswith("/verify-quotes"):
                mid = path.split("/")[3]
                report = manuscripts.verify_manuscript_quotes(mid)
                if report is None:
                    return self._send_json({"error": "论文不存在"}, 404)
                return self._send_json(report)

            if path.startswith("/api/manuscripts/") and path.endswith("/ai-assist"):
                mid = path.split("/")[3]
                ms = manuscripts.get_manuscript(mid)
                if not ms:
                    return self._send_json({"error": "论文不存在"}, 404)
                text = (body.get("text") or "").strip()
                if not text:
                    return self._send_json({"error": "请先在正文中选中需要润色或英译的段落"}, 400)
                mode = (body.get("mode") or "polish").strip().lower()
                extra_hint = (body.get("instruction") or "").strip()
                prov, model_id = _resolve_provider_model("translate", body)
                if not prov:
                    return self._send_json({"error": "尚未配置翻译/研读模型，请先在「平台设置」中配置"}, 400)
                proj = storage.get_project(ms["project_id"])
                domain_ctx = llm_client.build_domain_context(proj)
                glossary_count = len((proj or {}).get("glossary") or [])
                if mode == "translate_en":
                    sys_prompt = (
                        "You are an expert academic historian and translator preparing a manuscript for an international peer-reviewed journal "
                        "(Chicago Manual of Style 18th ed.). Translate the user's Chinese academic paragraph into idiomatic, rigorous, publication-grade "
                        "academic English. STRICTLY adhere to any terminology mappings in the Project Domain Context & Glossary below. "
                        "Preserve all citation markers like [1] in their exact logical positions. Do NOT invent any historical facts or citations. "
                        "Output ONLY the translated English text without commentary."
                    )
                else:
                    sys_prompt = (
                        "你是一位资深历史学期刊编辑。请对用户选中的学术论文段落进行克制、严谨的学术表达润色："
                        "提升句式凝练度与论证衔接，严格保持原意、史实与直接引号内的原始史料一字不改，"
                        "严格遵守下方项目术语表（Glossary）中的人名、地名与专有名词译法，保留所有脚注标记（如 [1]）。"
                        "只输出润色后的正文，不要附加解释或客套话。"
                    )
                if domain_ctx:
                    sys_prompt += f"\n\n{domain_ctx}"
                user_msg = text if not extra_hint else f"补充要求：{extra_hint}\n\n原文段落：\n{text}"
                result_text = llm_client.call_llm(
                    prov,
                    model_id,
                    sys_prompt,
                    user_msg,
                    temperature=0.25,
                    max_tokens=4096,
                    net_opts=_get_net_opts(body, prov),
                )
                return self._send_json({
                    "result": (result_text or "").strip(),
                    "mode": mode,
                    "glossary_count": glossary_count,
                    "model": model_id,
                })

            if path.startswith("/api/manuscripts/") and path.endswith("/sections"):
                mid = path.split("/")[3]
                sec = manuscripts.create_section(
                    manuscript_id=mid,
                    title=body.get("title") or "",
                    status=body.get("status") or "draft",
                )
                if not sec:
                    return self._send_json({"error": "论文不存在"}, 404)
                return self._send_json({"section": sec, "manuscript": manuscripts.get_manuscript(mid)})

            self._send_json({"error": "Not found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)

    def do_PUT(self) -> None:
        if not self._check_local_request(is_write=True):
            return
        path = urllib.parse.urlparse(self.path).path
        try:
            try:
                body = self._read_json()
            except ValueError as ve:
                return self._send_json({"error": str(ve)}, 413)
            if path.startswith("/api/projects/") and path.endswith("/folders"):
                pid = path.split("/")[3]
                try:
                    proj = storage.rename_project_folder(pid, body.get("old_name", ""), body.get("new_name", ""))
                except ValueError as ve:
                    return self._send_json({"error": str(ve)}, 400)
                return self._send_json({"project": proj}) if proj else self._send_json({"error": "项目不存在"}, 404)
            if path.startswith("/api/projects/"):
                proj = storage.update_project(path.split("/")[3], body)
                return self._send_json({"project": proj}) if proj else self._send_json({"error": "项目不存在"}, 404)
            if path.startswith("/api/annotations/"):
                ann_id = path.split("/")[3]
                ann, doc_id = storage.update_text_annotation(ann_id, body)
                if doc_id is None:
                    return self._send_json({"error": "标注不存在"}, 404)
                return self._send_json({
                    "annotation": ann,
                    "annotations": storage.list_document_annotations(doc_id),
                })
            if path.startswith("/api/manuscripts/") and path.endswith("/sections/reorder"):
                mid = path.split("/")[3]
                ids = body.get("section_ids") or []
                manuscripts.reorder_sections(mid, ids)
                return self._send_json({"manuscript": manuscripts.get_manuscript(mid)})
            if path.startswith("/api/manuscripts/"):
                mid = path.split("/")[3]
                ms = manuscripts.update_manuscript(mid, body)
                return self._send_json({"manuscript": ms}) if ms else self._send_json({"error": "论文不存在"}, 404)
            if path.startswith("/api/sections/"):
                sid = path.split("/")[3]
                sec = manuscripts.update_section(sid, body)
                if not sec:
                    return self._send_json({"error": "章节不存在"}, 404)
                ms = manuscripts.get_manuscript(sec["manuscript_id"])
                return self._send_json({"section": sec, "manuscript": ms})
            if path.startswith("/api/documents/"):
                v_err = validators.validate_document_patch(body)
                if v_err:
                    return self._send_json({"error": v_err}, 400)
                doc = storage.update_document(path.split("/")[3], body)
                return self._send_json({"document": doc}) if doc else self._send_json({"error": "文献不存在"}, 404)
            self._send_json({"error": "Not found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)

    def do_DELETE(self) -> None:
        if not self._check_local_request(is_write=True):
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if routes.dispatch_delete(self, path):
                return
            if path.startswith("/api/providers/"):
                return self._send_json({"ok": storage.delete_provider(path.split("/")[3])})
            if path.startswith("/api/projects/"):
                return self._send_json({"ok": storage.delete_project(path.split("/")[3])})
            if path.startswith("/api/annotations/"):
                ann_id = path.split("/")[3]
                ok, doc_id = storage.delete_text_annotation(ann_id)
                return self._send_json({
                    "ok": ok,
                    "annotations": storage.list_document_annotations(doc_id) if doc_id else [],
                })
            if path.startswith("/api/phrases/"):
                return self._send_json({"ok": manuscripts.delete_phrase(path.split("/")[3])})
            if path.startswith("/api/manuscripts/"):
                return self._send_json({"ok": manuscripts.delete_manuscript(path.split("/")[3])})
            if path.startswith("/api/sections/"):
                return self._send_json({"ok": manuscripts.delete_section(path.split("/")[3])})
            if path.startswith("/api/documents/"):
                keep_notes = qs.get("keep_notes", ["0"])[0].lower() in ("1", "true", "yes")
                return self._send_json({"ok": storage.delete_document(path.split("/")[3], keep_notes=keep_notes), "keep_notes": keep_notes})
            self._send_json({"error": "Not found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)


def create_server(host: str = "127.0.0.1", port: int = 18765) -> ThreadingHTTPServer:
    storage.init_db()
    manuscripts.init_manuscript_tables()
    preload_static()
    return ThreadingHTTPServer((host, port), DocuLabHandler)
