"""
DocuLab v2.7 — Bulletproof Cross-Platform Multi-Provider LLM Engine.
Supports OpenAI-compatible, Anthropic Claude, and Google Gemini APIs on both macOS and Windows.
Features:
  - Native curl (macOS/Windows built-in) with urllib fallback
  - Explicit proxy control (Auto / Direct / Custom) + smart direct fallback on proxy error
  - Transparent connection diagnostics (URL, HTTP status, latency, clear error reason)
  - High-precision paleography OCR + second-pass AI proofread
  - Fluency-oriented academic translation + single-segment polish
"""

import base64
import io
import json
import os
import platform
import re
import shutil
import ssl
import subprocess
import sys

_WIN_SUBPROC_KWARGS = (
    {"creationflags": subprocess.CREATE_NO_WINDOW}
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW")
    else {}
)
import tempfile
import ipaddress
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

_CURL_BIN = shutil.which("curl") or (
    "/usr/bin/curl" if os.path.exists("/usr/bin/curl") else None
)
_MAIN_PROXIES = urllib.request.getproxies()


def _is_private_or_local_host(target_url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(target_url).hostname or "").strip().lower()
    except Exception:
        host = ""
    if not host:
        return False
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def _detect_system_proxy(target_url: str) -> Optional[str]:
    if _is_private_or_local_host(target_url):
        return None
    for env_key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        v = os.environ.get(env_key, "").strip()
        if v:
            return v
    if platform.system() == "Darwin" and os.path.exists("/usr/sbin/scutil"):
        try:
            out = subprocess.check_output(["/usr/sbin/scutil", "--proxy"], timeout=2).decode("utf-8", errors="replace")
            kv: Dict[str, str] = {}
            for line in out.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    kv[k.strip()] = v.strip()
            if kv.get("HTTPSEnable") == "1" and kv.get("HTTPSProxy") and kv.get("HTTPSPort"):
                return f"http://{kv['HTTPSProxy']}:{kv['HTTPSPort']}"
            if kv.get("HTTPEnable") == "1" and kv.get("HTTPProxy") and kv.get("HTTPPort"):
                return f"http://{kv['HTTPProxy']}:{kv['HTTPPort']}"
            if kv.get("SOCKSEnable") == "1" and kv.get("SOCKSProxy") and kv.get("SOCKSPort"):
                return f"socks5h://{kv['SOCKSProxy']}:{kv['SOCKSPort']}"
        except Exception:
            pass
    # Fallback to Python's captured system proxy (works on Windows registry too)
    if _MAIN_PROXIES:
        p = _MAIN_PROXIES.get("https") or _MAIN_PROXIES.get("http")
        if p:
            return p if "://" in p else f"http://{p}"
    return None


def _resolve_proxy(target_url: str, net_opts: Optional[Dict[str, Any]]) -> Tuple[Optional[str], bool]:
    """Returns (proxy_url_or_None, force_no_proxy). Always bypass proxy (--noproxy *) for localhost/LAN services."""
    if _is_private_or_local_host(target_url):
        return None, True
    opts = net_opts or {}
    mode = (opts.get("proxy_mode") or "auto").strip().lower()
    if mode == "direct":
        return None, True
    if mode == "custom":
        cp = (opts.get("custom_proxy") or "").strip()
        return (cp if cp else None), (not bool(cp))
    return _detect_system_proxy(target_url), False


def _diagnose_http_error(status_code: int, body: str, url: str) -> str:
    snippet = body.strip()[:400]
    hint = ""
    if "10010" in snippet or "任务提交队列已满" in snippet:
        hint = "（接口配置与密钥正常！当前为飞桨免费公共算力池高峰排队已满，建议稍候几分钟再试，或临时从左下角切换主流视觉大模型）"
    elif status_code == 400:
        hint = "（请求参数不被该模型支持，常见原因：所选模型不支持图片视觉输入，或该模型锁定了 temperature 等参数）"
    elif status_code == 401:
        hint = "（API Key 无效、已过期或格式有误，请检查是否多复制了空格）"
    elif status_code == 403:
        hint = "（无权限访问该模型或地区受限，请检查账号权限或代理设置）"
    elif status_code == 404:
        hint = "（接口地址或模型 ID 不存在，请检查 Base URL 路径与模型名称）"
    elif status_code == 429:
        hint = "（请求过于频繁或账户余额不足）"
    elif status_code >= 500:
        hint = "（模型服务商服务器暂时异常，请稍后重试）"
    return f"HTTP {status_code}{hint} | 地址: {url} | 详情: {snippet}"


def _curl_request(
    url: str,
    method: str,
    headers: Dict[str, str],
    data: Optional[bytes],
    timeout: int,
    proxy: Optional[str],
    force_no_proxy: bool,
    verify_ssl: bool,
) -> Tuple[int, str]:
    cmd = [
        _CURL_BIN,
        "-sS",
        "-L",
        "-X",
        method,
        "--connect-timeout",
        "15",
        "--max-time",
        str(timeout),
        "-w",
        "\n%{http_code}",
    ]
    if not verify_ssl:
        cmd.append("-k")
    if force_no_proxy:
        cmd.extend(["--noproxy", "*"])
    elif proxy:
        cmd.extend(["--proxy", proxy])
    for k, v in headers.items():
        cmd.extend(["-H", f"{k}: {v}"])
    if data is not None:
        cmd.extend(["--data-binary", "@-"])
    cmd.append(url)

    proc = subprocess.run(
        cmd,
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout + 5,
        **_WIN_SUBPROC_KWARGS,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ConnectionError(err or f"curl 错误码 {proc.returncode}")

    out = proc.stdout.decode("utf-8", errors="replace")
    if "\n" in out:
        body_str, code_str = out.rsplit("\n", 1)
    else:
        body_str, code_str = "", out.strip()
    try:
        status_code = int(code_str.strip())
    except ValueError:
        status_code = 0
    return status_code, body_str


def _urllib_request(
    url: str,
    method: str,
    headers: Dict[str, str],
    data: Optional[bytes],
    timeout: int,
    proxy: Optional[str],
    force_no_proxy: bool,
    verify_ssl: bool,
) -> Tuple[int, str]:
    ctx = ssl.create_default_context() if verify_ssl else ssl._create_unverified_context()
    handlers: List[Any] = [urllib.request.HTTPSHandler(context=ctx)]
    if force_no_proxy:
        handlers.append(urllib.request.ProxyHandler({}))
    elif proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        return e.code, err_body
    except urllib.error.URLError as e:
        raise ConnectionError(str(e.reason))



def _is_local_loopback_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").strip().lower()
    except Exception:
        return False
    return host in ("127.0.0.1", "localhost", "::1")


def _enforce_offline_policy(url: str) -> None:
    try:
        from core import storage as _st
        if _st.get_settings().get("strict_offline_mode", "0") == "1":
            if not _is_local_loopback_url(url):
                raise RuntimeError(
                    "当前已开启「严格本地离线模式」，已拦截对外网络请求（仅允许连接本机 Ollama / LM Studio 等 127.0.0.1 服务）。如需调用外部模型，请先关闭左侧栏的离线模式开关。"
                )
    except RuntimeError:
        raise
    except Exception:
        pass


def _http_json(
    url: str,
    method: str = "POST",
    headers: Optional[Dict[str, str]] = None,
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 180,
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    _enforce_offline_policy(url)
    req_headers = {"User-Agent": "DocuLab/2.7", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json"

    verify_ssl = str((net_opts or {}).get("verify_ssl", "true")).lower() != "false"
    proxy, force_no_proxy = _resolve_proxy(url, net_opts)
    runner = _curl_request if _CURL_BIN else _urllib_request

    status_code, body_str = 0, ""
    for attempt in range(3):
        try:
            status_code, body_str = runner(url, method, req_headers, data, timeout, proxy, force_no_proxy, verify_ssl)
        except ConnectionError as first_err:
            if proxy and (net_opts or {}).get("proxy_mode", "auto") == "auto":
                try:
                    status_code, body_str = runner(url, method, req_headers, data, timeout, None, True, verify_ssl)
                except ConnectionError as second_err:
                    raise RuntimeError(
                        f"网络连接失败（已尝试代理 {proxy} 与直连均失败）：{second_err}。"
                        "请在「模型服务设置 → 网络与代理」中检查代理模式或手动填写代理地址。"
                    )
            else:
                if "11434" in str(first_err) or "localhost:11434" in url:
                    raise RuntimeError(
                        "无法连接本地 Ollama 服务 (localhost:11434)。请先确认本机已安装并启动 Ollama，"
                        "或在左侧「模型服务设置」中填写云端大模型（如 Gemini / OpenAI / Claude / 百炼）的 API Key 并设为默认模型。"
                    )
                raise RuntimeError(
                    f"网络连接失败：{first_err}。"
                    "若你在代理/VPN 环境下，请在「网络与代理」中切换代理模式或关闭 SSL 校验再试。"
                )
        if status_code in (429, 502, 503, 504) and attempt < 2:
            time.sleep(3 * (attempt + 1))
            continue
        break

    if status_code >= 400 or status_code == 0:
        raise RuntimeError(_diagnose_http_error(status_code, body_str, url))

    if not body_str.strip():
        return {}
    try:
        return json.loads(body_str)
    except json.JSONDecodeError:
        raise RuntimeError(f"服务端返回了非 JSON 内容（可能 Base URL 填成了网页地址）：{body_str[:260]}")


def normalize_openai_url(base_url: str, endpoint: str) -> str:
    raw = (base_url or "").strip()
    if not raw:
        raise RuntimeError("请先填写 API Base URL")
    # Cherry Studio convention: trailing '#' disables automatic /v1 suffixing
    if raw.endswith("#"):
        exact = raw[:-1].rstrip("/")
        if endpoint == "/chat/completions" and exact.endswith("/chat/completions"):
            return exact
        return exact + endpoint

    base = raw.rstrip("/")
    if endpoint == "/chat/completions" and base.endswith("/chat/completions"):
        return base
    if endpoint == "/models" and base.endswith("/chat/completions"):
        return base[: -len("/chat/completions")] + "/models"
    if re.search(r"/v\d+$", base) or "/compatible-mode/v1" in base or "/api/v" in base or base.endswith("/openai"):
        return base + endpoint
    return base + "/v1" + endpoint


def resolve_endpoint_url(provider: Dict[str, Any], model_id: str) -> str:
    api_type = provider.get("api_type", "openai")
    base = (provider.get("base_url") or "").strip().rstrip("/")
    if api_type == "paddleocr":
        return base[:-1].rstrip("/") if base.endswith("#") else base
    if api_type == "mineru":
        clean = base[:-1].rstrip("/") if base.endswith("#") else base
        low_c = clean.lower()
        if "mineru.net" in low_c:
            return f"{clean}/api/v4/file-urls/batch"
        if low_c.endswith("/v1/file_parse") or low_c.endswith("/file_parse"):
            return clean
        if low_c.endswith("/v1"):
            return f"{clean}/file_parse"
        return f"{clean}/file_parse"
    if api_type == "anthropic":
        return base if base.endswith("/v1/messages") else f"{base}/v1/messages"
    if api_type == "gemini":
        return f"{base}/models/{model_id}:generateContent"
    return normalize_openai_url(base, "/chat/completions")


def fetch_remote_models(provider: Dict[str, Any], net_opts: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    api_type = provider.get("api_type", "openai")
    api_key = (provider.get("api_key") or "").strip()
    base_url = (provider.get("base_url") or "").strip().rstrip("/")

    if api_type == "paddleocr":
        return [
            {"id": "PaddleOCR-VL-1.6", "name": "PaddleOCR-VL-1.6 (最新文档解析)", "vision": True},
            {"id": "PP-OCRv6", "name": "PP-OCRv6 (最新通用识别)", "vision": True},
            {"id": "PaddleOCR-VL-1.5", "name": "PaddleOCR-VL-1.5", "vision": True},
            {"id": "PaddleOCR-VL", "name": "PaddleOCR-VL", "vision": True},
            {"id": "PP-StructureV3", "name": "PP-StructureV3 (版面解析)", "vision": True},
            {"id": "PP-OCRv5", "name": "PP-OCRv5", "vision": True},
        ]
    if api_type == "mineru":
        if "mineru.net" in base_url.lower():
            return [
                {"id": "vlm", "name": "MinerU VLM (复杂排版/公式表格推荐)", "vision": True},
                {"id": "pipeline", "name": "MinerU Pipeline (高速印刷版面解析)", "vision": True},
            ]
        return [
            {"id": "auto", "name": "自动选档 (推荐 · 由服务端决定)", "vision": True},
            {"id": "standard", "name": "Standard (标准 VLM · 表格强项)", "vision": True},
            {"id": "advanced", "name": "Advanced (高级 VLM · 精细标题/图像)", "vision": True},
            {"id": "basic", "name": "Basic (轻量小模型 · 快速)", "vision": True},
            {"id": "flash", "name": "Flash (极速文本提取)", "vision": True},
        ]

    if not api_key and provider.get("id") != "ollama":
        raise RuntimeError("请先填写 API Key")

    if api_type == "gemini":
        url = f"{base_url}/models?key={api_key}"
        res = _http_json(url, method="GET", timeout=30, net_opts=net_opts)
        models = []
        for m in res.get("models", []):
            mid = m.get("name", "").replace("models/", "")
            if not mid or "embedding" in mid.lower():
                continue
            models.append({"id": mid, "name": m.get("displayName") or mid, "vision": True})
        return models[:80]

    if api_type == "anthropic":
        url = f"{base_url}/v1/models"
        res = _http_json(
            url,
            method="GET",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            timeout=30,
            net_opts=net_opts,
        )
        models = []
        for m in res.get("data", []):
            mid = m.get("id", "")
            if mid:
                models.append({"id": mid, "name": m.get("display_name") or mid, "vision": True})
        return models[:80]

    url = normalize_openai_url(base_url, "/models")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    res = _http_json(url, method="GET", headers=headers, timeout=30, net_opts=net_opts)
    raw_list = res.get("data") or res.get("models") or []
    models = []
    for m in raw_list:
        mid = m.get("id", "") if isinstance(m, dict) else str(m)
        if not mid:
            continue
        low = mid.lower()
        is_vision = any(
            kw in low
            for kw in ["4o", "4.1", "gpt-5", "vision", "vl", "gemini", "claude", "glm-4v", "pixtral", "qvq", "omni", "doubao-1-5-vision"]
        )
        models.append({"id": mid, "name": mid, "vision": is_vision})
    models.sort(key=lambda x: x["id"])
    return models[:120]




def _should_omit_temperature(model_id: str, base_url: str = "") -> bool:
    """Return True for reasoning / fixed-temperature models whose API rejects custom temperature."""
    low_mid = (model_id or "").strip().lower()
    low_url = (base_url or "").strip().lower()
    if any(low_mid.startswith(p) for p in ("o1", "o3", "o4", "gpt-5", "kimi-k2", "kimi-k3", "kimi-for-coding")):
        return True
    if "reasoner" in low_mid or "thinking" in low_mid:
        return True
    if low_mid.startswith("kimi-") and any(h in low_url for h in ("moonshot.cn", "moonshot.ai", "kimi.com", "kimi.ai")):
        return True
    return False


def _is_kimi_k3_model(model_id: str) -> bool:
    low_mid = (model_id or "").strip().lower()
    return low_mid == "kimi-k3" or low_mid.startswith("kimi-k3.") or low_mid.startswith("kimi-k3-")


def _supports_reasoning_effort(model_id: str) -> bool:
    """Return True only for model families verified to support top-level reasoning_effort ('low'/'high')."""
    low_mid = (model_id or "").strip().lower()
    if _is_kimi_k3_model(low_mid):
        return True
    if low_mid in ("o1-mini", "o1-preview"):
        return False
    return any(
        low_mid == p or low_mid.startswith(p + "-") or low_mid.startswith(p + ".")
        for p in ("o1", "o3", "o4", "gpt-5")
    )

def call_llm(
    provider: Dict[str, Any],
    model_id: str,
    system_prompt: str,
    user_text: str,
    image_b64: Optional[str] = None,
    image_mime: str = "image/jpeg",
    temperature: float = 0.2,
    max_tokens: int = 4096,
    timeout: int = 180,
    net_opts: Optional[Dict[str, Any]] = None,
    reasoning_tier: Optional[str] = None,
) -> str:
    api_type = provider.get("api_type", "openai")
    api_key = (provider.get("api_key") or "").strip()
    base_url = (provider.get("base_url") or "").strip().rstrip("/")

    if not api_key and provider.get("id") != "ollama":
        raise RuntimeError(f"服务商「{provider.get('name', '')}」尚未填写 API Key。")
    if not model_id:
        raise RuntimeError("请先选择要使用的模型。")

    if api_type == "anthropic":
        url = base_url if base_url.endswith("/v1/messages") else f"{base_url}/v1/messages"
        content: List[Dict[str, Any]] = []
        if image_b64:
            safe_mime = image_mime if image_mime in ("image/jpeg", "image/png", "image/gif", "image/webp") else "image/jpeg"
            content.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": safe_mime, "data": image_b64},
                }
            )
        content.append({"type": "text", "text": user_text})
        payload: Dict[str, Any] = {
            "model": model_id,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{"role": "user", "content": content}],
        }
        if system_prompt:
            payload["system"] = system_prompt
        res = _http_json(
            url,
            method="POST",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            payload=payload,
            timeout=timeout,
            net_opts=net_opts,
        )
        blocks = res.get("content", [])
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()

    if api_type == "gemini":
        url = f"{base_url}/models/{model_id}:generateContent?key={api_key}"
        parts: List[Dict[str, Any]] = []
        if image_b64:
            parts.append({"inline_data": {"mime_type": image_mime or "image/jpeg", "data": image_b64}})
        parts.append({"text": user_text})
        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if system_prompt:
            payload["system_instruction"] = {"parts": [{"text": system_prompt}]}
        res = _http_json(url, method="POST", payload=payload, timeout=timeout, net_opts=net_opts)
        candidates = res.get("candidates", [])
        if not candidates:
            raise RuntimeError(f"Gemini 未返回有效内容: {json.dumps(res, ensure_ascii=False)[:300]}")
        out_parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in out_parts).strip()

    # OpenAI-compatible protocol
    url = normalize_openai_url(base_url, "/chat/completions")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    if image_b64:
        user_content: Any = [
            {"type": "image_url", "image_url": {"url": f"data:{image_mime or 'image/jpeg'};base64,{image_b64}"}},
            {"type": "text", "text": user_text},
        ]
    else:
        user_content = user_text

    messages: List[Dict[str, Any]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_content})

    payload: Dict[str, Any] = {"model": model_id, "messages": messages}
    if not _should_omit_temperature(model_id, base_url):
        payload["temperature"] = temperature
    norm_tier = (reasoning_tier or "").strip().lower()
    if _supports_reasoning_effort(model_id):
        if norm_tier in ("low", "high"):
            payload["reasoning_effort"] = norm_tier
        elif _is_kimi_k3_model(model_id):
            # Kimi K3 series defaults to reasoning_effort="max"; default to "low" if caller did not specify a tier.
            payload["reasoning_effort"] = "low"

    try:
        res = _http_json(url, method="POST", headers=headers, payload=payload, timeout=timeout, net_opts=net_opts)
    except RuntimeError as err:
        # Universal compatibility retry for strict OpenAI-compatible endpoints rejecting optional params
        # (temperature / reasoning_effort) on BOTH text and multimodal vision requests.
        if "HTTP 400" in str(err):
            stripped_payload = {"model": model_id, "messages": messages}
            if stripped_payload != payload:
                try:
                    res = _http_json(url, method="POST", headers=headers, payload=stripped_payload, timeout=timeout, net_opts=net_opts)
                except RuntimeError:
                    if not image_b64 and system_prompt:
                        minimal_payload = {"model": model_id, "messages": [{"role": "user", "content": f"{system_prompt}\n\n{user_text}".strip()}]}
                        res = _http_json(url, method="POST", headers=headers, payload=minimal_payload, timeout=timeout, net_opts=net_opts)
                    else:
                        raise
            elif not image_b64 and system_prompt:
                minimal_payload = {"model": model_id, "messages": [{"role": "user", "content": f"{system_prompt}\n\n{user_text}".strip()}]}
                res = _http_json(url, method="POST", headers=headers, payload=minimal_payload, timeout=timeout, net_opts=net_opts)
            else:
                raise
        else:
            raise

    choices = res.get("choices", [])
    if not choices:
        raise RuntimeError(f"模型未返回有效结果: {json.dumps(res, ensure_ascii=False)[:300]}")
    msg = choices[0].get("message", {})
    content_val = msg.get("content")
    if isinstance(content_val, list):
        return "".join(c.get("text", "") for c in content_val if isinstance(c, dict)).strip()
    return (content_val or "").strip()


# 1x1 white PNG for lightweight PaddleOCR API connectivity verification
_TINY_TEST_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _http_raw(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: int = 180,
    net_opts: Optional[Dict[str, Any]] = None,
) -> str:
    _enforce_offline_policy(url)
    req_headers = {"User-Agent": "DocuLab/2.7"}
    if headers:
        req_headers.update(headers)
    verify_ssl = str((net_opts or {}).get("verify_ssl", "true")).lower() != "false"
    proxy, force_no_proxy = _resolve_proxy(url, net_opts)
    runner = _curl_request if _CURL_BIN else _urllib_request
    try:
        status_code, body_str = runner(url, method, req_headers, data, timeout, proxy, force_no_proxy, verify_ssl)
    except ConnectionError as first_err:
        if proxy and (net_opts or {}).get("proxy_mode", "auto") == "auto":
            status_code, body_str = runner(url, method, req_headers, data, timeout, None, True, verify_ssl)
        else:
            raise RuntimeError(f"网络连接失败：{first_err}")
    if status_code >= 400 or status_code == 0:
        raise RuntimeError(_diagnose_http_error(status_code, body_str, url))
    return body_str


def _encode_multipart(
    fields: Dict[str, str],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    file_mime: str = "image/jpeg",
) -> Tuple[bytes, str]:
    boundary = f"----DocuLabBoundary{uuid.uuid4().hex}"
    parts: List[bytes] = []
    for k, v in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\nContent-Type: {file_mime}\r\n\r\n".encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _paddle_poly_to_bbox(poly: Any) -> Optional[List[float]]:
    if not isinstance(poly, (list, tuple)) or len(poly) < 2:
        return None
    if len(poly) == 4 and all(isinstance(v, (int, float)) for v in poly):
        return [float(v) for v in poly]
    xs, ys = [], []
    for pt in poly:
        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
            try:
                xs.append(float(pt[0]))
                ys.append(float(pt[1]))
            except Exception:
                pass
    if len(xs) >= 2 and len(ys) >= 2:
        return [min(xs), min(ys), max(xs), max(ys)]
    return None


def _extract_pages_from_paddle_result(result_obj: Dict[str, Any]) -> List[Tuple[str, List[Dict[str, Any]]]]:
    """Extract per-page (markdown_text, normalized_ocr_blocks) from PaddleOCR layoutParsingResults or ocrResults."""
    pages_out: List[Tuple[str, List[Dict[str, Any]]]] = []
    for item in result_obj.get("layoutParsingResults") or []:
        if not isinstance(item, dict):
            continue
        md = (item.get("markdown") or {}).get("text")
        txt = md.strip() if isinstance(md, str) else ""
        pruned = item.get("prunedResult") or {}
        pw = float(pruned.get("width") or item.get("width") or 0)
        ph = float(pruned.get("height") or item.get("height") or 0)
        blks: List[Dict[str, Any]] = []
        for blk in pruned.get("parsing_res_list") or []:
            if not isinstance(blk, dict):
                continue
            bt = str(blk.get("block_content") or blk.get("text") or blk.get("content") or "").strip()
            raw_bb = _paddle_poly_to_bbox(blk.get("block_bbox") or blk.get("bbox"))
            if bt and raw_bb:
                nb = _normalize_bbox(raw_bb, pw, ph)
                if nb:
                    blks.append({"text": bt[:600], "bbox": nb})
        if txt:
            pages_out.append((txt, blks))
    if not pages_out:
        for item in result_obj.get("ocrResults") or []:
            if not isinstance(item, dict):
                continue
            pruned = item.get("prunedResult") or {}
            rec_texts = pruned.get("rec_texts") or item.get("rec_texts") or []
            if not rec_texts:
                continue
            txt = "\n".join(str(x) for x in rec_texts if str(x).strip())
            pw = float(pruned.get("width") or item.get("width") or 0)
            ph = float(pruned.get("height") or item.get("height") or 0)
            boxes = pruned.get("rec_boxes") or item.get("rec_boxes") or pruned.get("dt_polys") or item.get("dt_polys") or []
            blks = []
            if isinstance(boxes, list) and len(boxes) == len(rec_texts):
                for rt, rb in zip(rec_texts, boxes):
                    rts = str(rt).strip()
                    raw_bb = _paddle_poly_to_bbox(rb)
                    if rts and raw_bb:
                        nb = _normalize_bbox(raw_bb, pw, ph)
                        if nb:
                            blks.append({"text": rts[:600], "bbox": nb})
            if txt:
                pages_out.append((txt, blks))
    return pages_out


def _extract_texts_from_paddle_result(result_obj: Dict[str, Any]) -> List[str]:
    return [t for t, _ in _extract_pages_from_paddle_result(result_obj)]


def _http_raw_bytes(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: int = 180,
    net_opts: Optional[Dict[str, Any]] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> bytes:
    """Download/upload binary payloads (e.g., MinerU presigned OSS PUT & result ZIP) via native curl first, with optional live byte progress."""
    _enforce_offline_policy(url)
    req_headers: Dict[str, str] = {}
    if method.upper() != "PUT":
        req_headers["User-Agent"] = "DocuLab/3.2"
    if headers:
        req_headers.update(headers)
    verify_ssl = str((net_opts or {}).get("verify_ssl", "true")).lower() != "false"
    proxy, force_no_proxy = _resolve_proxy(url, net_opts)

    if _CURL_BIN:
        def _run_curl_bytes(use_proxy: Optional[str], no_proxy: bool) -> bytes:
            use_stream_dl = bool(progress_cb and method.upper() == "GET" and data is None)
            if use_stream_dl:
                with tempfile.TemporaryDirectory(prefix="doculab_dl_") as td:
                    body_p = Path(td) / "body.bin"
                    hdr_p = Path(td) / "hdr.txt"
                    cmd = [
                        _CURL_BIN, "-sS", "-L", "-X", "GET",
                        "--connect-timeout", "15", "--max-time", str(timeout),
                        "-D", str(hdr_p), "-o", str(body_p), "-w", "%{http_code}",
                    ]
                    if not verify_ssl:
                        cmd.append("-k")
                    if no_proxy:
                        cmd.extend(["--noproxy", "*"])
                    elif use_proxy:
                        cmd.extend(["--proxy", use_proxy])
                    for k, v in req_headers.items():
                        cmd.extend(["-H", f"{k}: {v}"])
                    cmd.append(url)
                    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **_WIN_SUBPROC_KWARGS)
                    t0 = time.time()
                    total_len = 0
                    while proc.poll() is None:
                        if time.time() - t0 > timeout + 15:
                            proc.kill()
                            raise ConnectionError(f"下载超时（超过 {timeout} 秒）")
                        if hdr_p.exists():
                            try:
                                htxt = hdr_p.read_text(encoding="utf-8", errors="replace")
                                cl_matches = re.findall(r"(?i)^content-length:\s*(\d+)", htxt, re.M)
                                if cl_matches:
                                    total_len = int(cl_matches[-1])
                            except Exception:
                                pass
                        cur_sz = body_p.stat().st_size if body_p.exists() else 0
                        try:
                            progress_cb(cur_sz, total_len)
                        except Exception:
                            pass
                        time.sleep(0.45)
                    out_b, err_b = proc.communicate()
                    if proc.returncode != 0:
                        err_txt = err_b.decode("utf-8", errors="replace").strip()
                        raise ConnectionError(err_txt or f"curl 错误码 {proc.returncode}")
                    code_str = out_b.decode("utf-8", errors="replace").strip()
                    try:
                        status_code = int(code_str)
                    except ValueError:
                        status_code = 0
                    body_bytes = body_p.read_bytes() if body_p.exists() else b""
                    if status_code >= 400 or status_code == 0:
                        err_body = body_bytes.decode("utf-8", errors="replace")[:360]
                        raise RuntimeError(f"HTTP {status_code} | {err_body}")
                    try:
                        progress_cb(len(body_bytes), total_len or len(body_bytes))
                    except Exception:
                        pass
                    return body_bytes

            cmd = [
                _CURL_BIN,
                "-sS",
                "-L",
                "-X",
                method,
                "--connect-timeout",
                "15",
                "--max-time",
                str(timeout),
                "-w",
                "\n%{http_code}",
            ]
            if not verify_ssl:
                cmd.append("-k")
            if no_proxy:
                cmd.extend(["--noproxy", "*"])
            elif use_proxy:
                cmd.extend(["--proxy", use_proxy])
            has_ct = any(k.lower() == "content-type" for k in req_headers)
            if method.upper() == "PUT" and not has_ct:
                cmd.extend(["-H", "Content-Type:", "-H", "Expect:"])
            for k, v in req_headers.items():
                cmd.extend(["-H", f"{k}: {v}"])
            if data is not None:
                cmd.extend(["--data-binary", "@-"])
            cmd.append(url)
            proc = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout + 10, **_WIN_SUBPROC_KWARGS)
            if proc.returncode != 0:
                err_txt = proc.stderr.decode("utf-8", errors="replace").strip()
                raise ConnectionError(err_txt or f"curl 错误码 {proc.returncode}")
            raw_out = proc.stdout
            sep_idx = raw_out.rfind(b"\n")
            if sep_idx != -1:
                body_bytes = raw_out[:sep_idx]
                code_str = raw_out[sep_idx + 1 :].decode("utf-8", errors="replace").strip()
            else:
                body_bytes = b""
                code_str = raw_out.decode("utf-8", errors="replace").strip()
            try:
                status_code = int(code_str)
            except ValueError:
                status_code = 0
            if status_code >= 400 or status_code == 0:
                err_body = body_bytes.decode("utf-8", errors="replace")[:360]
                raise RuntimeError(f"HTTP {status_code} | {err_body}")
            return body_bytes

        try:
            return _run_curl_bytes(proxy, force_no_proxy)
        except ConnectionError as first_err:
            if proxy and (net_opts or {}).get("proxy_mode", "auto") == "auto":
                try:
                    return _run_curl_bytes(None, True)
                except ConnectionError as second_err:
                    raise RuntimeError(f"下载或上传文件失败（代理与直连均失败）：{second_err}")
            raise RuntimeError(f"下载或上传文件失败：{first_err}")

    ctx = ssl.create_default_context() if verify_ssl else ssl._create_unverified_context()
    handlers: List[Any] = [urllib.request.HTTPSHandler(context=ctx)]
    if force_no_proxy:
        handlers.append(urllib.request.ProxyHandler({}))
    elif proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with opener.open(req, timeout=timeout) as resp:
            if not progress_cb:
                return resp.read()
            total_len = int(resp.headers.get("Content-Length") or 0)
            chunks: List[bytes] = []
            dl = 0
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                chunks.append(chunk)
                dl += len(chunk)
                try:
                    progress_cb(dl, total_len)
                except Exception:
                    pass
            return b"".join(chunks)
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise RuntimeError(_diagnose_http_error(e.code, err_body, url))
    except urllib.error.URLError as e:
        raise RuntimeError(f"下载或上传文件失败：{e.reason}")


def _run_paddleocr_async_job(
    url: str,
    token: str,
    model_id: str,
    image_b64: Optional[str] = None,
    image_mime: str = "image/jpeg",
    file_bytes: Optional[bytes] = None,
    filename: str = "",
    return_pages: bool = False,
    page_ranges: str = "",
    start_page: int = 1,
    timeout: int = 900,
    net_opts: Optional[Dict[str, Any]] = None,
    progress_cb: Optional[Callable[[str, int, str], None]] = None,
) -> Dict[str, Any]:
    """Call PaddleOCR v2 Async Jobs API (/api/v2/ocr/jobs) with 15-min timeout, pageRanges batching, live progress, and rate-limit retry."""
    def _emit(st: str, pct: int, msg: str) -> None:
        if progress_cb:
            try:
                progress_cb(st, pct, msg)
            except Exception:
                pass

    job_url = url.rstrip("/")
    chosen_model = (model_id or "PaddleOCR-VL-1.6").strip()
    low_m = chosen_model.lower()
    if "pp-ocr" in low_m:
        opt_payload = {"useDocOrientationClassify": False, "useDocUnwarping": False, "useTextlineOrientation": False}
    else:
        opt_payload = {"useDocOrientationClassify": False, "useDocUnwarping": False, "useChartRecognition": False}

    raw_bytes = file_bytes if file_bytes is not None else base64.b64decode(image_b64 or "")
    if len(raw_bytes) > 50 * 1024 * 1024:
        mb = len(raw_bytes) / (1024 * 1024)
        raise RuntimeError(f"飞桨异步接口本地上传单文件上限为 50 MB（当前约 {mb:.1f} MB），建议改用 MinerU（上限 200 MB）或先拆分 PDF 文件。")
    if filename:
        up_name = filename
        mime = image_mime or ("application/pdf" if filename.lower().endswith(".pdf") else "image/jpeg")
    else:
        ext = "png" if "png" in (image_mime or "").lower() else ("pdf" if "pdf" in (image_mime or "").lower() else "jpg")
        up_name = f"page.{ext}"
        mime = "application/pdf" if ext == "pdf" else ("image/png" if ext == "png" else "image/jpeg")

    form_fields: Dict[str, str] = {"model": chosen_model, "optionalPayload": json.dumps(opt_payload, ensure_ascii=False)}
    if (page_ranges or "").strip():
        form_fields["pageRanges"] = page_ranges.strip()

    body_bytes, content_type = _encode_multipart(
        fields=form_fields,
        file_field="file",
        filename=up_name,
        file_bytes=raw_bytes,
        file_mime=mime,
    )
    headers = {"Authorization": f"bearer {token}", "Content-Type": content_type, "Accept": "application/json"}
    mb_sz = len(raw_bytes) / (1024 * 1024)
    _emit("upload", 25, f"正在上传文件（{mb_sz:.1f} MB）至飞桨服务...")

    # Auto-retry up to 3 times when AI Studio free public queue returns 10010 / 12002 / 429 / 503
    submit_str = ""
    last_err: Optional[Exception] = None
    for attempt in range(3):
        try:
            submit_str = _http_raw(job_url, method="POST", headers=headers, data=body_bytes, timeout=max(300, timeout), net_opts=net_opts)
            last_err = None
            break
        except RuntimeError as err:
            last_err = err
            s_err = str(err)
            if any(k in s_err for k in ("10010", "12002", "任务提交队列已满", "HTTP 429", "HTTP 503", "HTTP 504")) and attempt < 2:
                time.sleep(6 * (attempt + 1))
                continue
            raise
    if last_err is not None:
        raise last_err
    _emit("upload", 100, f"上传完成（{mb_sz:.1f} MB），等待飞桨云端解析...")

    submit_res = json.loads(submit_str) if submit_str.strip() else {}
    if submit_res.get("code") not in (None, 0):
        code_val = submit_res.get("code")
        if str(code_val) == "10010":
            raise RuntimeError("飞桨接口配置正常，但当前免费公共提交队列已满（10010），请稍候几分钟再试或临时切换视觉大模型。")
        if str(code_val) == "12001":
            raise RuntimeError("飞桨当前模型已达每日 20,000 页配额上限（12001），可切换其他模型或明日再试。")
        raise RuntimeError(f"PaddleOCR 提交任务失败 ({code_val})：{submit_res.get('msg') or submit_str[:240]}")
    job_id = (submit_res.get("data") or {}).get("jobId")
    if not job_id:
        raise RuntimeError(f"PaddleOCR 未返回 jobId：{submit_str[:240]}")

    # Poll GET /api/v2/ocr/jobs/{jobId}
    poll_headers = {"Authorization": f"bearer {token}", "Accept": "application/json"}
    deadline = time.time() + max(60, timeout)
    result_url_obj: Dict[str, Any] = {}
    while time.time() < deadline:
        poll_res = _http_json(f"{job_url}/{job_id}", method="GET", headers=poll_headers, timeout=45, net_opts=net_opts)
        if poll_res.get("code") not in (None, 0):
            raise RuntimeError(f"PaddleOCR 查询任务失败 ({poll_res.get('code')})：{poll_res.get('msg')}")
        pdata = poll_res.get("data") or {}
        st = (pdata.get("state") or "").lower()
        ep = pdata.get("extractProgress") or {}
        try:
            ex_p = int(ep.get("extractedPages") or 0)
            tot_p = int(ep.get("totalPages") or 0)
        except Exception:
            ex_p, tot_p = 0, 0
        if st == "done":
            _emit("parse", 100, f"云端解析完成（共 {tot_p or ex_p} 页），准备下载结果...")
            result_url_obj = pdata.get("resultUrl") or {}
            break
        if st == "failed":
            raise RuntimeError(f"PaddleOCR 解析失败：{pdata.get('errorMsg') or '未知错误'}")
        if tot_p > 0:
            pct = min(99, int(ex_p * 100 / tot_p))
            _emit("parse", pct, f"云端解析中：已解析 {ex_p}/{tot_p} 页 ({pct}%)")
        else:
            _emit("parse", 5, "云端排队中..." if st == "pending" else "云端正在解析...")
        time.sleep(3.0)
    else:
        raise RuntimeError(f"PaddleOCR 异步解析超时（已等待 {timeout} 秒，jobId: {job_id}）")

    page_items: List[Tuple[str, List[Dict[str, Any]]]] = []
    md_url = result_url_obj.get("markdownUrl")
    json_url = result_url_obj.get("jsonUrl")
    dl_timeout = max(300, timeout)
    def _dl_cb(done_b: int, total_b: int) -> None:
        if total_b > 0:
            pct = min(100, int(done_b * 100 / total_b))
            _emit("download", pct, f"正在下载解析结果：{done_b/1048576:.1f} / {total_b/1048576:.1f} MB ({pct}%)")
        elif done_b > 0:
            _emit("download", 50, f"正在下载解析结果：{done_b/1048576:.1f} MB...")
    if json_url:
        _emit("download", 5, "正在下载飞桨解析结果...")
        jsonl_text = _http_raw_bytes(json_url, method="GET", timeout=dl_timeout, net_opts=net_opts, progress_cb=_dl_cb).decode("utf-8", errors="replace")
        for line in jsonl_text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            res_part = obj.get("result") if isinstance(obj, dict) else None
            if isinstance(res_part, dict):
                extracted = _extract_pages_from_paddle_result(res_part)
                if extracted:
                    page_items.extend(extracted)
    if not page_items and md_url:
        md_text = _http_raw(md_url, method="GET", timeout=dl_timeout, net_opts=net_opts).strip()
        if md_text:
            page_items.append((md_text, []))

    base_page = max(1, int(start_page or 1))
    if return_pages:
        return {
            "detected_language": "",
            "pages": [
                {"pdf_page": base_page + i, "original": txt, "ocr_blocks": blks}
                for i, (txt, blks) in enumerate(page_items)
                if txt.strip()
            ],
        }

    full_text = "\n\n".join(txt for txt, _ in page_items).strip()
    all_blks: List[Dict[str, Any]] = []
    for _, blks in page_items:
        all_blks.extend(blks)
    return {
        "detected_language": "",
        "summary": "",
        "segments": [
            {"id": "page_1", "original": full_text, "translation": "", "note": "", "confidence": "high", "ocr_blocks": all_blks}
        ]
        if full_text
        else [],
    }


def _is_local_paddleocr_url(url: str) -> bool:
    low = (url or "").lower()
    return bool(low) and ("aistudio-app.com" not in low) and ("/ocr/jobs" not in low)


def run_paddleocr_extract(
    provider: Dict[str, Any],
    image_b64: str,
    model_id: str = "",
    image_mime: str = "image/jpeg",
    timeout: int = 180,
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Auto-detect PaddleOCR v2 Async Jobs API (/api/v2/ocr/jobs) vs. Local/LAN PaddleX Serving (/layout-parsing)."""
    url = resolve_endpoint_url(provider, model_id)
    token = (provider.get("api_key") or "").strip()
    if not url:
        raise RuntimeError("请先填写飞桨 PaddleOCR 的 API 地址（云端或本地/局域网 /layout-parsing 地址）")
    is_local = _is_local_paddleocr_url(url)
    if not is_local and not token:
        raise RuntimeError("请先填写飞桨 PaddleOCR 云端 Access Token（填入 API 密钥栏）")

    if "/ocr/jobs" in url.lower():
        return _run_paddleocr_async_job(
            url=url,
            token=token,
            model_id=model_id or "PaddleOCR-VL-1.6",
            image_b64=image_b64,
            image_mime=image_mime,
            timeout=timeout,
            net_opts=net_opts,
        )

    # Local / LAN PaddleX Serving or Sync API (/layout-parsing or /ocr)
    headers = {"Authorization": f"token {token}"} if token else {}
    payload: Dict[str, Any] = {
        "file": image_b64,
        "fileType": 1,
        "useDocOrientationClassify": False,
        "useDocUnwarping": False,
        "useChartRecognition": False,
        "visualize": False,
    }
    res = _http_json(url, method="POST", headers=headers, payload=payload, timeout=timeout, net_opts=net_opts)
    err_code = res.get("errorCode")
    if err_code not in (None, 0):
        raise RuntimeError(f"PaddleOCR 返回错误 ({err_code})：{res.get('errorMsg') or json.dumps(res, ensure_ascii=False)[:240]}")

    page_items = _extract_pages_from_paddle_result(res.get("result") or {})
    full_text = "\n\n".join(txt for txt, _ in page_items).strip()
    all_blks: List[Dict[str, Any]] = []
    for _, blks in page_items:
        all_blks.extend(blks)
    return {
        "detected_language": "",
        "summary": "",
        "segments": [
            {"id": "page_1", "original": full_text, "translation": "", "note": "", "confidence": "high", "ocr_blocks": all_blks}
        ]
        if full_text
        else [],
    }


def run_paddleocr_pdf_pages(
    provider: Dict[str, Any],
    pdf_bytes: bytes,
    filename: str = "document.pdf",
    model_id: str = "PaddleOCR-VL-1.6",
    page_ranges: str = "",
    start_page: int = 1,
    timeout: int = 900,
    net_opts: Optional[Dict[str, Any]] = None,
    progress_cb: Optional[Callable[[str, int, str], None]] = None,
) -> List[Dict[str, Any]]:
    """Parse a multi-page PDF via Cloud PaddleOCR v2 Async API (/ocr/jobs) OR Local/LAN PaddleX Serving (/layout-parsing)."""
    url = resolve_endpoint_url(provider, model_id)
    token = (provider.get("api_key") or "").strip()
    if not url:
        raise RuntimeError("请先填写飞桨 PaddleOCR 的 API 地址")

    if _is_local_paddleocr_url(url):
        if progress_cb:
            try:
                progress_cb("parse", 20, "本地/局域网飞桨 PaddleOCR 正在解析 PDF，请稍候...")
            except Exception:
                pass
        headers = {"Authorization": f"token {token}"} if token else {}
        payload: Dict[str, Any] = {
            "file": base64.b64encode(pdf_bytes).decode("ascii"),
            "fileType": 0,
            "useDocOrientationClassify": False,
            "useDocUnwarping": False,
            "useChartRecognition": False,
            "visualize": False,
        }
        res = _http_json(url, method="POST", headers=headers, payload=payload, timeout=max(300, timeout), net_opts=net_opts)
        err_code = res.get("errorCode")
        if err_code not in (None, 0):
            raise RuntimeError(f"本地飞桨返回错误 ({err_code})：{res.get('errorMsg') or json.dumps(res, ensure_ascii=False)[:240]}")
        page_items = _extract_pages_from_paddle_result(res.get("result") or {})
        base_page = max(1, int(start_page or 1))
        if progress_cb:
            try:
                progress_cb("download", 95, f"本地飞桨解析完成（共返回 {len(page_items)} 页）")
            except Exception:
                pass
        return [
            {"pdf_page": base_page + i, "original": txt, "ocr_blocks": blks}
            for i, (txt, blks) in enumerate(page_items)
            if txt.strip()
        ]

    if "/ocr/jobs" not in url.lower():
        raise RuntimeError("云端整本 PDF 异步清洗需要飞桨新版异步地址：https://paddleocr.aistudio-app.com/api/v2/ocr/jobs")
    if not token:
        raise RuntimeError("请先填写飞桨 PaddleOCR 的 Access Token")
    res = _run_paddleocr_async_job(
        url=url,
        token=token,
        model_id=model_id or "PaddleOCR-VL-1.6",
        image_mime="application/pdf",
        file_bytes=pdf_bytes,
        filename=filename or "document.pdf",
        return_pages=True,
        page_ranges=page_ranges,
        start_page=start_page,
        timeout=timeout,
        net_opts=net_opts,
        progress_cb=progress_cb,
    )
    return res.get("pages") or []


# ---------------- MinerU Document Parsing API (Official Cloud + Self-Hosted) ----------------


def _normalize_bbox(raw_bbox: Any, page_w: float = 0.0, page_h: float = 0.0) -> Optional[List[float]]:
    """Normalize a MinerU/PaddleOCR [x1, y1, x2, y2] bbox into [0..1] floats."""
    if not isinstance(raw_bbox, (list, tuple)) or len(raw_bbox) != 4:
        return None
    try:
        x1, y1, x2, y2 = [float(v) for v in raw_bbox]
    except Exception:
        return None
    if x2 <= x1 or y2 <= y1:
        return None
    max_v = max(abs(x1), abs(y1), abs(x2), abs(y2))
    if max_v <= 1.05:
        nx1, ny1, nx2, ny2 = x1, y1, x2, y2
    elif page_w > 1.0 and page_h > 1.0 and x2 <= page_w * 1.05 and y2 <= page_h * 1.05:
        nx1, ny1, nx2, ny2 = x1 / page_w, y1 / page_h, x2 / page_w, y2 / page_h
    elif max_v <= 1005.0:
        # MinerU content_list / VLM standard 0..1000 coordinate space
        nx1, ny1, nx2, ny2 = x1 / 1000.0, y1 / 1000.0, x2 / 1000.0, y2 / 1000.0
    else:
        return None
    nx1 = max(0.0, min(1.0, round(nx1, 4)))
    ny1 = max(0.0, min(1.0, round(ny1, 4)))
    nx2 = max(0.0, min(1.0, round(nx2, 4)))
    ny2 = max(0.0, min(1.0, round(ny2, 4)))
    if nx2 - nx1 < 0.002 or ny2 - ny1 < 0.002:
        return None
    return [nx1, ny1, nx2, ny2]


def _group_mineru_content_list_by_page(content_list: Any, start_page: int = 1) -> List[Dict[str, Any]]:
    """Group MinerU content_list blocks by 0-based page_idx into clean per-page Markdown with accurate PDF page mapping."""
    if not isinstance(content_list, list):
        return []
    pages_map: Dict[int, List[str]] = {}
    blocks_map: Dict[int, List[Dict[str, Any]]] = {}
    for blk in content_list:
        if not isinstance(blk, dict):
            continue
        pidx = int(blk.get("page_idx", 0) or 0)
        btype = str(blk.get("type", "text")).lower()
        text = ""
        if btype == "table":
            text = str(blk.get("table_body") or blk.get("text") or "").strip()
        elif btype == "equation":
            eq = str(blk.get("text") or "").strip()
            text = f"$$\n{eq}\n$$" if eq and not eq.startswith("$") else eq
        elif btype == "image":
            cap = blk.get("img_caption") or blk.get("image_caption") or []
            if isinstance(cap, list):
                text = " ".join(str(x).strip() for x in cap if str(x).strip())
            elif isinstance(cap, str):
                text = cap.strip()
            if text:
                text = f"[图注] {text}"
        else:
            text = str(blk.get("text") or "").strip()
            lvl = blk.get("text_level")
            if text and lvl and isinstance(lvl, int) and 1 <= lvl <= 6:
                text = f"{'#' * lvl} {text}"
        if text:
            pages_map.setdefault(pidx, []).append(text)
            nb = _normalize_bbox(blk.get("bbox"))
            if nb:
                blocks_map.setdefault(pidx, []).append({"text": text[:600], "bbox": nb})
    if not pages_map:
        return []
    base_page = max(1, int(start_page or 1))
    min_pidx = min(pages_map.keys())
    # If MinerU re-indexed a page_ranges batch starting from 0, shift back to true PDF page numbers
    shift = (base_page - 1) if (base_page > 1 and min_pidx < base_page - 1) else 0
    return [
        {
            "pdf_page": pidx + 1 + shift,
            "original": "\n\n".join(pages_map[pidx]).strip(),
            "ocr_blocks": blocks_map.get(pidx, []),
        }
        for pidx in sorted(pages_map.keys())
        if pages_map[pidx]
    ]


def _make_test_png_bytes(width: int = 64, height: int = 32) -> bytes:
    """Build a valid minimal white PNG (64x32) via stdlib zlib/struct so layout/VLM models accept it cleanly."""
    import struct
    import zlib
    def _chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    raw_rows = b"".join(b"\x00" + (b"\xff" * width) for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw_rows)) + _chunk(b"IEND", b"")


def _extract_mineru4_block_text(blk: Any) -> str:
    """Extract clean Markdown text from a MinerU 4.x structured_content.json or middle_json.json block."""
    if isinstance(blk, str):
        return blk.strip()
    if not isinstance(blk, dict):
        return ""
    btype = str(blk.get("type") or "").lower()
    if btype == "table":
        for k in ("table_body", "html", "markdown", "content", "text"):
            v = blk.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    elif "equation" in btype or btype == "formula":
        for k in ("latex", "text", "content"):
            v = blk.get(k)
            if isinstance(v, str) and v.strip():
                s = v.strip()
                return f"$$\n{s}\n$$" if not s.startswith("$") else s
    elif btype == "image" or btype == "figure":
        cap = blk.get("img_caption") or blk.get("image_caption") or blk.get("caption") or []
        if isinstance(cap, list):
            txt = " ".join(str(x).strip() for x in cap if str(x).strip())
        elif isinstance(cap, str):
            txt = cap.strip()
        else:
            txt = ""
        return f"[图注] {txt}" if txt else ""

    text = ""
    for k in ("text", "content", "markdown"):
        v = blk.get(k)
        if isinstance(v, str) and v.strip():
            text = v.strip()
            break
    if not text and isinstance(blk.get("lines"), list):
        line_parts: List[str] = []
        for ln in blk["lines"]:
            if not isinstance(ln, dict):
                continue
            spans = ln.get("spans") or []
            if isinstance(spans, list) and spans:
                sp_txt = "".join(
                    str(sp.get("content") or sp.get("text") or "")
                    for sp in spans
                    if isinstance(sp, dict)
                ).strip()
                if sp_txt:
                    line_parts.append(sp_txt)
            elif isinstance(ln.get("text"), str) and ln["text"].strip():
                line_parts.append(ln["text"].strip())
        text = "\n".join(line_parts).strip()
    if not text and isinstance(blk.get("blocks"), list):
        sub = [_extract_mineru4_block_text(sb) for sb in blk["blocks"]]
        text = "\n\n".join(x for x in sub if x).strip()
    if text and ("title" in btype or blk.get("text_level") or blk.get("level")):
        lvl = blk.get("text_level") or blk.get("level")
        if isinstance(lvl, int) and 1 <= lvl <= 6 and not text.startswith("#"):
            text = f"{'#' * lvl} {text}"
        elif "title" in btype and not text.startswith("#"):
            text = f"## {text}"
    return text


def _extract_mineru4_pages_from_doc(doc_obj: Any, start_page: int = 1) -> List[Dict[str, Any]]:
    """Extract per-page Markdown from MinerU 4.x structured_content.json / middle_json.json."""
    if isinstance(doc_obj, list):
        return _group_mineru_content_list_by_page(doc_obj, start_page=start_page)
    if not isinstance(doc_obj, dict):
        return []
    raw_pages = doc_obj.get("pages") or doc_obj.get("pdf_info")
    if not isinstance(raw_pages, list) or not raw_pages:
        return []
    pages_map: Dict[int, List[str]] = {}
    blocks_map: Dict[int, List[Dict[str, Any]]] = {}
    for idx, pg in enumerate(raw_pages):
        if not isinstance(pg, dict):
            continue
        pidx_raw = pg.get("page_idx")
        try:
            pidx = int(pidx_raw) if pidx_raw is not None else idx
        except Exception:
            pidx = idx
        psize = pg.get("page_size") or pg.get("size") or []
        pw = float(psize[0]) if isinstance(psize, (list, tuple)) and len(psize) >= 2 else float(pg.get("width") or 0)
        ph = float(psize[1]) if isinstance(psize, (list, tuple)) and len(psize) >= 2 else float(pg.get("height") or 0)
        blocks = pg.get("preproc_blocks") or pg.get("blocks") or pg.get("para_blocks") or []
        texts: List[str] = []
        page_blks: List[Dict[str, Any]] = []
        if isinstance(blocks, list):
            for blk in blocks:
                t = _extract_mineru4_block_text(blk)
                if t:
                    texts.append(t)
                    if isinstance(blk, dict):
                        nb = _normalize_bbox(blk.get("bbox"), pw, ph)
                        if nb:
                            page_blks.append({"text": t[:600], "bbox": nb})
        elif isinstance(pg.get("markdown"), str) and pg["markdown"].strip():
            texts.append(pg["markdown"].strip())
        if texts:
            pages_map.setdefault(pidx, []).extend(texts)
        if page_blks:
            blocks_map.setdefault(pidx, []).extend(page_blks)
    if not pages_map:
        return []
    base_page = max(1, int(start_page or 1))
    min_pidx = min(pages_map.keys())
    shift = (base_page - 1) if (base_page > 1 and min_pidx < base_page - 1) else 0
    return [
        {
            "pdf_page": pidx + 1 + shift,
            "original": "\n\n".join(pages_map[pidx]).strip(),
            "ocr_blocks": blocks_map.get(pidx, []),
        }
        for pidx in sorted(pages_map.keys())
        if pages_map[pidx]
    ]


def _extract_pages_from_mineru_zip(zip_bytes: bytes, start_page: int = 1) -> List[Dict[str, Any]]:
    base_page = max(1, int(start_page or 1))
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = zf.namelist()
        # 1. Strict physical-page middle.json / middle_json.json / *_middle.json (avoids Cloud cross-page paragraph merging)
        for n in names:
            low_n = n.lower()
            if low_n.endswith("middle_json.json") or low_n.endswith("_middle.json") or low_n.endswith("/middle.json") or low_n == "middle.json":
                try:
                    mj = json.loads(zf.read(n).decode("utf-8", errors="replace"))
                    pages = _extract_mineru4_pages_from_doc(mj, start_page=base_page)
                    if pages:
                        return pages
                except Exception:
                    pass
        # 2. MinerU 4.x structured_content.json (strict per-page)
        for n in names:
            low_n = n.lower()
            if low_n.endswith("structured_content.json"):
                try:
                    sc = json.loads(zf.read(n).decode("utf-8", errors="replace"))
                    pages = _extract_mineru4_pages_from_doc(sc, start_page=base_page)
                    if pages:
                        return pages
                except Exception:
                    pass
        # 3. Fallback: MinerU Cloud / 3.x content_list.json
        for n in names:
            if n.endswith("_content_list.json") or n.endswith("content_list.json"):
                try:
                    cl = json.loads(zf.read(n).decode("utf-8", errors="replace"))
                    pages = _group_mineru_content_list_by_page(cl, start_page=base_page)
                    if pages:
                        return pages
                except Exception:
                    pass
        # 4. Universal Markdown fallback
        for n in names:
            if n.endswith(".md"):
                md = zf.read(n).decode("utf-8", errors="replace").strip()
                if md:
                    return [{"pdf_page": base_page, "original": md}]
    return []


def _http_post_binary_with_status(
    url: str,
    headers: Dict[str, str],
    data: bytes,
    timeout: int = 900,
    net_opts: Optional[Dict[str, Any]] = None,
) -> Tuple[int, str, bytes]:
    """POST multipart/binary data and return (status_code, content_type, raw_bytes) cleanly for MinerU 4.x ZIP/202."""
    _enforce_offline_policy(url)
    req_headers = {"User-Agent": "DocuLab/3.3"}
    req_headers.update(headers)
    verify_ssl = str((net_opts or {}).get("verify_ssl", "true")).lower() != "false"
    proxy, force_no_proxy = _resolve_proxy(url, net_opts)

    if _CURL_BIN:
        def _run_curl(use_proxy: Optional[str], no_proxy: bool) -> Tuple[int, str, bytes]:
            with tempfile.TemporaryDirectory(prefix="doculab_m4_") as td:
                hdr_p = Path(td) / "hdr.txt"
                body_p = Path(td) / "body.bin"
                cmd = [
                    _CURL_BIN, "-sS", "-L", "-X", "POST",
                    "--connect-timeout", "15", "--max-time", str(timeout),
                    "-D", str(hdr_p), "-o", str(body_p), "-w", "%{http_code}",
                ]
                if not verify_ssl:
                    cmd.append("-k")
                if no_proxy:
                    cmd.extend(["--noproxy", "*"])
                elif use_proxy:
                    cmd.extend(["--proxy", use_proxy])
                for k, v in req_headers.items():
                    cmd.extend(["-H", f"{k}: {v}"])
                cmd.extend(["--data-binary", "@-", url])
                proc = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout + 15, **_WIN_SUBPROC_KWARGS)
                if proc.returncode != 0:
                    err = proc.stderr.decode("utf-8", errors="replace").strip()
                    raise ConnectionError(err or f"curl 错误码 {proc.returncode}")
                try:
                    code = int(proc.stdout.decode("utf-8", errors="replace").strip())
                except ValueError:
                    code = 0
                ctype = ""
                if hdr_p.exists():
                    htxt = hdr_p.read_text(encoding="utf-8", errors="replace")
                    cts = re.findall(r"(?i)^content-type:\s*([^\r\n]+)", htxt, re.M)
                    if cts:
                        ctype = cts[-1].strip()
                raw_b = body_p.read_bytes() if body_p.exists() else b""
                return code, ctype, raw_b

        try:
            return _run_curl(proxy, force_no_proxy)
        except ConnectionError as first_err:
            if proxy and (net_opts or {}).get("proxy_mode", "auto") == "auto":
                return _run_curl(None, True)
            lan_tip = (
                "（系统已自动绕过代理直连局域网，但对方无响应：请确认部署 MinerU 的电脑未休眠、服务正在运行、两台设备连在同一局域网，且 IP 地址未发生变化）"
                if _is_private_or_local_host(url)
                else ""
            )
            raise RuntimeError(f"连接 MinerU 服务失败：{first_err}{lan_tip}")

    ctx = ssl.create_default_context() if verify_ssl else ssl._create_unverified_context()
    handlers: List[Any] = [urllib.request.HTTPSHandler(context=ctx)]
    if force_no_proxy:
        handlers.append(urllib.request.ProxyHandler({}))
    elif proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, (resp.headers.get("Content-Type") or ""), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, (e.headers.get("Content-Type") or ""), e.read()
    except urllib.error.URLError as e:
        raise RuntimeError(f"连接 MinerU 服务失败：{e.reason}")


def run_mineru_parse_file(
    provider: Dict[str, Any],
    file_bytes: bytes,
    filename: str = "document.pdf",
    model_id: str = "vlm",
    page_ranges: str = "",
    start_page: int = 1,
    end_page: Optional[int] = None,
    timeout: int = 900,
    net_opts: Optional[Dict[str, Any]] = None,
    progress_cb: Optional[Callable[[str, int, str], None]] = None,
) -> List[Dict[str, Any]]:
    """Parse PDF or image via MinerU Official Cloud API (mineru.net) or self-hosted MinerU (/file_parse), with 15-min timeout, page_ranges, and live progress."""
    def _emit(st: str, pct: int, msg: str) -> None:
        if progress_cb:
            try:
                progress_cb(st, pct, msg)
            except Exception:
                pass

    base = (provider.get("base_url") or "https://mineru.net").strip().rstrip("/")
    if base.endswith("#"):
        base = base[:-1].rstrip("/")
    token = (provider.get("api_key") or "").strip()
    backend_ver = (model_id or "vlm").strip()
    xfer_timeout = max(900, int(timeout or 900))

    if "mineru.net" in base.lower():
        if not token:
            raise RuntimeError("请先填写 MinerU 官方 API Token（在 mineru.net API 管理页面创建）")
        if len(file_bytes) > 200 * 1024 * 1024:
            mb = len(file_bytes) / (1024 * 1024)
            raise RuntimeError(f"MinerU 单文件上限为 200 MB（当前约 {mb:.1f} MB），请先将 PDF 拆分为较小文件后再导入。")
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        file_item: Dict[str, Any] = {"name": filename or "document.pdf", "is_ocr": True}
        if (page_ranges or "").strip():
            file_item["page_ranges"] = page_ranges.strip()
        batch_req = {
            "enable_formula": True,
            "enable_table": True,
            "model_version": backend_ver if backend_ver in ("vlm", "pipeline") else "vlm",
            "files": [file_item],
        }
        res: Dict[str, Any] = {}
        for attempt in range(3):
            res = _http_json(f"{base}/api/v4/file-urls/batch", method="POST", headers=headers, payload=batch_req, timeout=60, net_opts=net_opts)
            if res.get("code") in (None, 0):
                break
            if str(res.get("code")) == "-60009" and attempt < 2:
                time.sleep(6 * (attempt + 1))
                continue
            if str(res.get("code")) == "-60018":
                raise RuntimeError("MinerU 今日解析任务数量已达上限（-60018），请明日再试。")
            raise RuntimeError(f"MinerU 申请上传地址失败 ({res.get('code')})：{res.get('msg')}")
        data = res.get("data") or {}
        batch_id = data.get("batch_id")
        file_urls = data.get("file_urls") or []
        if not batch_id or not file_urls:
            raise RuntimeError(f"MinerU 未返回上传链接：{json.dumps(res, ensure_ascii=False)[:240]}")

        mb_sz = len(file_bytes) / (1024 * 1024)
        _emit("upload", 25, f"正在上传 PDF（{mb_sz:.1f} MB）至 MinerU...")
        _http_raw_bytes(file_urls[0], method="PUT", data=file_bytes, timeout=xfer_timeout, net_opts=net_opts)
        _emit("upload", 100, f"上传完成（{mb_sz:.1f} MB），等待云端解析...")

        poll_url = f"{base}/api/v4/extract-results/batch/{batch_id}"
        deadline = time.time() + xfer_timeout
        zip_url = ""
        while time.time() < deadline:
            pres = _http_json(poll_url, method="GET", headers={"Authorization": f"Bearer {token}"}, timeout=45, net_opts=net_opts)
            items = (pres.get("data") or {}).get("extract_result") or []
            if items:
                st = str(items[0].get("state") or "").lower()
                ep = items[0].get("extract_progress") or {}
                try:
                    ex_p = int(ep.get("extracted_pages") or 0)
                    tot_p = int(ep.get("total_pages") or 0)
                except Exception:
                    ex_p, tot_p = 0, 0
                if st == "done":
                    _emit("parse", 100, f"云端解析完成（共 {tot_p or ex_p} 页），准备下载结果包...")
                    zip_url = items[0].get("full_zip_url") or ""
                    break
                if st == "failed":
                    raise RuntimeError(f"MinerU 解析失败：{items[0].get('err_msg') or '未知错误'}")
                if tot_p > 0:
                    pct = min(99, int(ex_p * 100 / tot_p))
                    _emit("parse", pct, f"云端解析中：已解析 {ex_p}/{tot_p} 页 ({pct}%)")
                else:
                    st_label = "云端排队中..." if st in ("pending", "waiting-file") else "云端正在解析..."
                    _emit("parse", 5, st_label)
            time.sleep(3.0)
        else:
            raise RuntimeError(f"MinerU 云端解析超时（已等待 {xfer_timeout} 秒，batch_id: {batch_id}）")

        if not zip_url:
            raise RuntimeError("MinerU 解析完成但未返回结果包下载链接")
        # Download result ZIP with 15-min timeout, live percentage progress, and 1 automatic retry
        def _dl_cb(done_b: int, total_b: int) -> None:
            if total_b > 0:
                pct = min(100, int(done_b * 100 / total_b))
                _emit("download", pct, f"正在下载结果包：{done_b/1048576:.1f} / {total_b/1048576:.1f} MB ({pct}%)")
            elif done_b > 0:
                _emit("download", 50, f"正在下载结果包：{done_b/1048576:.1f} MB...")
        last_dl_err: Optional[Exception] = None
        zbytes = b""
        for dl_try in range(2):
            try:
                _emit("download", 2, "正在下载 MinerU 解析结果包...")
                zbytes = _http_raw_bytes(zip_url, method="GET", timeout=xfer_timeout, net_opts=net_opts, progress_cb=_dl_cb)
                last_dl_err = None
                break
            except Exception as dl_err:
                last_dl_err = dl_err
                if dl_try == 0:
                    _emit("download", 0, "下载中断，3 秒后自动重试...")
                    time.sleep(3)
                    continue
                raise
        if last_dl_err is not None:
            raise last_dl_err
        return _extract_pages_from_mineru_zip(zbytes, start_page=start_page)

    # Self-hosted MinerU server: auto-detect MinerU 4.x (/v1/file_parse) vs legacy 2.x/3.x (/file_parse)
    low_base = base.lower()
    is_v4_selfhosted = ("/v1/file_parse" in low_base) or low_base.endswith("/v1")
    if is_v4_selfhosted:
        ep = base if low_base.endswith("/v1/file_parse") else f"{base}/file_parse"
    else:
        ep = base if low_base.endswith("/file_parse") else f"{base}/file_parse"
    mime = "application/pdf" if filename.lower().endswith(".pdf") else ("image/png" if filename.lower().endswith(".png") else "image/jpeg")
    sp_val = max(1, int(start_page or 1))
    ep_val = int(end_page) if end_page is not None else None
    if ep_val is None and (page_ranges or "").strip():
        m_rng = re.match(r"^\s*(\d+)\s*-\s*(\d+)\s*$", page_ranges.strip())
        if m_rng:
            sp_val = max(1, int(m_rng.group(1)))
            ep_val = max(sp_val, int(m_rng.group(2)))
    rng_hint = f"（第 {sp_val}–{ep_val} 页）" if ep_val is not None else ""

    if is_v4_selfhosted:
        form_fields_v4: Dict[str, str] = {
            "ocr_mode": "auto",
            "wait_timeout": "15",
        }
        # Per MinerU 4.3 spec: omit 'tier' when auto/vlm/pipeline so server chooses standard->basic->flash->advanced
        if backend_ver.lower() in ("flash", "basic", "standard", "advanced"):
            form_fields_v4["tier"] = backend_ver.lower()
        if ep_val is not None and ep_val >= sp_val:
            form_fields_v4["page_range"] = f"{sp_val}-{ep_val}"
        elif (page_ranges or "").strip():
            form_fields_v4["page_range"] = page_ranges.strip()
        body_bytes, content_type = _encode_multipart(
            fields=form_fields_v4,
            file_field="file",
            filename=filename or "document.pdf",
            file_bytes=file_bytes,
            file_mime=mime,
        )
        headers = {"Content-Type": content_type, "Accept": "application/zip, application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        _emit("parse", 20, f"本地/局域网 MinerU 4.x 正在解析{rng_hint}，请稍候...")
        status_code, resp_ctype, resp_bytes = _http_post_binary_with_status(
            ep, headers=headers, data=body_bytes, timeout=xfer_timeout + 60, net_opts=net_opts
        )
        if status_code == 202:
            # Accepted; poll status_url until terminal state
            acc = json.loads(resp_bytes.decode("utf-8", errors="replace") or "{}")
            parsed_ep = urllib.parse.urlparse(ep)
            origin = f"{parsed_ep.scheme}://{parsed_ep.netloc}"
            status_url = str(acc.get("status_url") or "").strip()
            if status_url and status_url.startswith("/"):
                status_url = origin + status_url
            elif not status_url and acc.get("task_id"):
                status_url = f"{origin}/v1/tasks/{acc['task_id']}"
            if not status_url:
                raise RuntimeError(f"MinerU 4.x 返回 202 但缺少 status_url：{resp_bytes[:240]!r}")
            poll_headers = {"Accept": "application/json"}
            if token:
                poll_headers["Authorization"] = f"Bearer {token}"
            deadline = time.time() + xfer_timeout
            result_url = ""
            while time.time() < deadline:
                st_res = _http_json(status_url, method="GET", headers=poll_headers, timeout=45, net_opts=net_opts)
                st_val = str(st_res.get("status") or "").lower()
                if st_val in ("completed", "partial"):
                    result_url = str(st_res.get("result_url") or "").strip()
                    if not result_url and isinstance(st_res.get("files"), list) and st_res["files"]:
                        result_url = str(st_res["files"][0].get("result_url") or "").strip()
                    if not result_url and acc.get("task_id"):
                        result_url = f"{origin}/v1/tasks/{acc['task_id']}/result?response_format=zip"
                    break
                if st_val in ("failed", "canceled"):
                    raise RuntimeError(f"MinerU 4.x 解析失败：{st_res.get('error') or st_res}")
                _emit("parse", 45, f"本地/局域网 MinerU 4.x 后台解析中（状态：{st_val or 'running'}）...")
                time.sleep(2.5)
            else:
                raise RuntimeError(f"MinerU 4.x 等待解析超时（已等待 {xfer_timeout} 秒）")
            if result_url.startswith("/"):
                result_url = origin + result_url
            dl_headers = {"Authorization": f"Bearer {token}"} if token else {}
            _emit("download", 85, "正在下载 MinerU 4.x 解析结果包...")
            resp_bytes = _http_raw_bytes(result_url, method="GET", headers=dl_headers, timeout=xfer_timeout, net_opts=net_opts)
            status_code = 200
            resp_ctype = "application/zip"
        if status_code >= 400 or status_code == 0:
            err_txt = resp_bytes.decode("utf-8", errors="replace")
            raise RuntimeError(_diagnose_http_error(status_code, err_txt, ep))
        _emit("download", 95, "本地/局域网 MinerU 4.x 解析完成，正在整理按页结果...")
        if resp_bytes[:2] == b"PK" or "zip" in (resp_ctype or "").lower():
            return _extract_pages_from_mineru_zip(resp_bytes, start_page=sp_val)
        parsed_v4 = json.loads(resp_bytes.decode("utf-8", errors="replace") or "{}")
        for entry in (parsed_v4.get("files") or []):
            if not isinstance(entry, dict):
                continue
            cont = entry.get("content") or {}
            if isinstance(cont, dict):
                for key in ("structured_content", "middle_json"):
                    if cont.get(key):
                        pages = _extract_mineru4_pages_from_doc(cont[key], start_page=sp_val)
                        if pages:
                            return pages
                if isinstance(cont.get("markdown"), str) and cont["markdown"].strip():
                    return [{"pdf_page": sp_val, "original": cont["markdown"].strip()}]
        pages = _extract_mineru4_pages_from_doc(parsed_v4, start_page=sp_val)
        if pages:
            return pages
        if isinstance(parsed_v4.get("md_content"), str) and parsed_v4["md_content"].strip():
            return [{"pdf_page": sp_val, "original": parsed_v4["md_content"].strip()}]
        return []

    # Legacy self-hosted MinerU 2.x/3.x (/file_parse)
    form_fields: Dict[str, str] = {"return_content_list": "true", "return_md": "true"}
    if backend_ver and backend_ver.lower() not in ("vlm", "auto"):
        form_fields["backend"] = backend_ver
    if ep_val is not None and ep_val >= sp_val:
        form_fields["start_page_id"] = str(sp_val - 1)
        form_fields["end_page_id"] = str(ep_val - 1)
    body_bytes, content_type = _encode_multipart(
        fields=form_fields,
        file_field="files",
        filename=filename or "document.pdf",
        file_bytes=file_bytes,
        file_mime=mime,
    )
    headers = {"Content-Type": content_type, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    _emit("parse", 20, f"本地 MinerU 正在解析{rng_hint}，请稍候...")
    raw = _http_raw(ep, method="POST", headers=headers, data=body_bytes, timeout=xfer_timeout, net_opts=net_opts)
    _emit("download", 95, "本地 MinerU 解析完成，正在整理按页结果...")
    parsed = json.loads(raw) if raw.strip() else {}
    results_obj = parsed.get("results") or parsed
    if isinstance(results_obj, dict):
        for v in results_obj.values():
            if isinstance(v, dict):
                cl_val = v.get("content_list")
                if isinstance(cl_val, str) and cl_val.strip():
                    try:
                        cl_val = json.loads(cl_val)
                    except Exception:
                        cl_val = None
                if cl_val:
                    pages = _group_mineru_content_list_by_page(cl_val, start_page=sp_val)
                    if pages:
                        return pages
                if v.get("md_content"):
                    return [{"pdf_page": sp_val, "original": str(v["md_content"]).strip()}]
    if isinstance(parsed.get("md_content"), str) and parsed["md_content"].strip():
        return [{"pdf_page": sp_val, "original": parsed["md_content"].strip()}]
    return []


def run_mineru_extract(
    provider: Dict[str, Any],
    image_b64: str,
    model_id: str = "vlm",
    image_mime: str = "image/jpeg",
    timeout: int = 180,
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    ext = "png" if "png" in (image_mime or "").lower() else "jpg"
    pages = run_mineru_parse_file(
        provider=provider,
        file_bytes=base64.b64decode(image_b64),
        filename=f"page.{ext}",
        model_id=model_id or "vlm",
        timeout=timeout,
        net_opts=net_opts,
    )
    full_text = "\n\n".join(p.get("original", "") for p in pages if p.get("original")).strip()
    return {
        "detected_language": "",
        "summary": "",
        "segments": [
            {"id": "page_1", "original": full_text, "translation": "", "note": "", "confidence": "high"}
        ]
        if full_text
        else [],
    }


def test_connection(
    provider: Dict[str, Any],
    model_id: str,
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    t0 = time.time()
    endpoint = resolve_endpoint_url(provider, model_id)
    try:
        if provider.get("api_type") == "paddleocr":
            test_b64 = base64.b64encode(_make_test_png_bytes(64, 32)).decode("ascii") if _is_local_paddleocr_url(endpoint) else _TINY_TEST_PNG_B64
            run_paddleocr_extract(
                provider=provider,
                image_b64=test_b64,
                model_id=model_id or "PaddleOCR-VL-1.6",
                image_mime="image/png",
                timeout=45,
                net_opts=net_opts,
            )
            ms = int((time.time() - t0) * 1000)
            return {
                "ok": True,
                "latency_ms": ms,
                "endpoint": endpoint,
                "model_id": model_id or "PaddleOCR",
                "message": f"连接成功！PaddleOCR ({model_id or 'API'}) 响应正常（耗时 {ms}ms）",
            }
        if provider.get("api_type") == "mineru":
            base = (provider.get("base_url") or "https://mineru.net").strip().rstrip("/")
            token = (provider.get("api_key") or "").strip()
            if "mineru.net" in base.lower():
                if not token:
                    raise RuntimeError("请先填写 MinerU 官方 API Token")
                res = _http_json(
                    f"{base}/api/v4/file-urls/batch",
                    method="POST",
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                    payload={"enable_formula": True, "enable_table": True, "model_version": model_id or "vlm", "files": [{"name": "ping.png", "is_ocr": True}]},
                    timeout=25,
                    net_opts=net_opts,
                )
                if res.get("code") not in (None, 0):
                    raise RuntimeError(f"MinerU Token 验证失败 ({res.get('code')})：{res.get('msg')}")
            else:
                test_png_b64 = base64.b64encode(_make_test_png_bytes(64, 32)).decode("ascii")
                run_mineru_extract(provider, test_png_b64, model_id=model_id or "auto", image_mime="image/png", timeout=60, net_opts=net_opts)
            ms = int((time.time() - t0) * 1000)
            shown_m = model_id or ("vlm" if "mineru.net" in base.lower() else "auto")
            return {
                "ok": True,
                "latency_ms": ms,
                "endpoint": endpoint,
                "model_id": shown_m,
                "message": f"连接成功！MinerU ({shown_m}) 接口与解析响应正常（耗时 {ms}ms）",
            }
        reply = call_llm(
            provider=provider,
            model_id=model_id,
            system_prompt="",
            user_text="Reply with OK",
            temperature=0.0,
            max_tokens=16,
            timeout=25,
            net_opts=net_opts,
            reasoning_tier="low",
        )
        ms = int((time.time() - t0) * 1000)
        return {
            "ok": True,
            "latency_ms": ms,
            "endpoint": endpoint,
            "model_id": model_id,
            "message": f"连接成功！模型 {model_id} 响应正常（耗时 {ms}ms），返回：{reply[:40]}",
        }
    except Exception as e:
        ms = int((time.time() - t0) * 1000)
        return {
            "ok": False,
            "latency_ms": ms,
            "endpoint": endpoint,
            "model_id": model_id,
            "message": str(e),
        }


# ---------------- Historical Paleography OCR & High-Fluency Translation ----------------

def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence:
        return fence.group(1).strip()
    open_fence = re.match(r"^```(?:json)?\s*", cleaned, re.IGNORECASE)
    if open_fence:
        cleaned = cleaned[open_fence.end():].strip()
    return cleaned





def _unescape_loose_json_string(raw_val: str) -> str:
    """Decode standard JSON escape sequences while preserving literal newlines and unescaped quotes."""
    def _repl(m: re.Match) -> str:
        seq = m.group(1)
        if seq == "n":
            return "\n"
        if seq == "r":
            return "\r"
        if seq == "t":
            return "\t"
        if seq == '"':
            return '"'
        if seq == "\\":
            return "\\"
        if seq == "/":
            return "/"
        if seq.startswith("u") and len(seq) == 5:
            try:
                return chr(int(seq[1:], 16))
            except ValueError:
                return m.group(0)
        return m.group(0)

    return re.sub(r'\\(u[0-9a-fA-F]{4}|[nrt"\\/])', _repl, raw_val)


def _salvage_flat_json_fields(text: str) -> Optional[Dict[str, Any]]:
    """Recover flat OCR/translation JSON fields even when values contain unescaped quotes or raw newlines."""
    key_pattern = re.compile(
        r'(?:^|[\{,\n])\s*"(detected_language|summary|original|translation|note|notes|confidence)"\s*:\s*"',
        re.MULTILINE,
    )
    matches = list(key_pattern.finditer(text))
    if not matches:
        return None

    result: Dict[str, Any] = {}
    for idx, m in enumerate(matches):
        key = m.group(1)
        val_start = m.end()
        if idx + 1 < len(matches):
            next_start = matches[idx + 1].start()
            raw_slice = text[val_start:next_start]
        else:
            raw_slice = text[val_start:]
            raw_slice = re.sub(r'\s*\}\s*$', '', raw_slice)

        raw_slice = re.sub(r'"\s*,?\s*$', '', raw_slice.rstrip())
        val = _unescape_loose_json_string(raw_slice).strip()
        if key == "notes":
            if not result.get("note"):
                result["note"] = val
        else:
            result[key] = val

    if result.get("original") or result.get("translation") or result.get("summary"):
        return result
    return None


def _salvage_truncated_json(text: str) -> Optional[Dict[str, Any]]:
    """Recover detected_language, summary, and all complete segment objects from truncated LLM JSON."""
    result: Dict[str, Any] = {}
    m_lang = re.search(r'"detected_language"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
    if m_lang:
        result["detected_language"] = m_lang.group(1)
    m_sum = re.search(r'"summary"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
    if m_sum:
        result["summary"] = m_sum.group(1)

    seg_pos = text.find('"segments"')
    segments: List[Dict[str, Any]] = []
    if seg_pos != -1:
        arr_start = text.find("[", seg_pos)
        if arr_start != -1:
            depth = 0
            in_str = False
            esc = False
            obj_start = -1
            for i in range(arr_start + 1, len(text)):
                ch = text[i]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    if depth == 0:
                        obj_start = i
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0 and obj_start != -1:
                        chunk = text[obj_start : i + 1]
                        try:
                            segments.append(json.loads(chunk, strict=False))
                        except Exception:
                            pass
                        obj_start = -1
    if segments or result:
        result["segments"] = segments
        return result
    return None


def extract_json_from_text(text: str) -> Any:
    cleaned = _strip_json_fences(text)

    # 1. Lenient parse (strict=False allows literal newlines inside strings!)
    try:
        return json.loads(cleaned, strict=False)
    except json.JSONDecodeError:
        pass

    # 2. Extract outermost { ... } or [ ... ] and fix trailing commas
    for open_c, close_c in (("{", "}"), ("[", "]")):
        s, e = cleaned.find(open_c), cleaned.rfind(close_c)
        if s != -1 and e > s:
            sub = cleaned[s : e + 1]
            sub_fixed = re.sub(r",\s*([}\]])", r"\1", sub)
            for attempt in (sub, sub_fixed):
                try:
                    return json.loads(attempt, strict=False)
                except json.JSONDecodeError:
                    pass

    # 3a. Salvage flat OCR/translation JSON with unescaped inner quotes or raw newlines
    flat_salvaged = _salvage_flat_json_fields(cleaned)
    if flat_salvaged:
        return flat_salvaged

    # 3b. Salvage partial/truncated segments JSON (e.g., long handwritten page hit token limit)
    salvaged = _salvage_truncated_json(cleaned)
    if salvaged and salvaged.get("segments"):
        return salvaged

    # 4. Ultimate fallback: never lose recognized text
    if cleaned:
        return {
            "detected_language": "自动识别",
            "summary": "（模型返回了非标准 JSON 格式，系统已自动保留全部识别文本）",
            "segments": [{"original": cleaned, "translation": "", "note": "建议点击「精译/重译」生成标准对照译文", "confidence": "medium"}],
        }
    raise RuntimeError(f"模型未返回可解析内容，原始输出预览：{text[:300]}")


def build_domain_context(project: Optional[Dict[str, Any]]) -> str:
    if not project:
        return ""
    parts = []
    if project.get("era"):
        parts.append(f"- 历史时期：{project['era']}")
    if project.get("domain_memory"):
        parts.append(f"- 研究背景与校勘规范：{project['domain_memory']}")
    glossary = project.get("glossary") or []
    if glossary:
        lines = [
            f"  * {g.get('source', '')} => {g.get('target', '')}" + (f"（{g.get('note')}）" if g.get("note") else "")
            for g in glossary
            if g.get("source")
        ]
        if lines:
            parts.append("- 项目专属术语表（翻译时请严格保持一致）：\n" + "\n".join(lines))
    return "\n".join(parts)


def _to_text(val: Any, default: str = "") -> str:
    """Safely coerce unexpected dict/list LLM JSON fields into clean display text."""
    if val is None:
        return default
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, dict):
        parts = [_to_text(v) for v in val.values() if _to_text(v)]
        return " / ".join(parts) if parts else default
    if isinstance(val, list):
        parts = [_to_text(x) for x in val if _to_text(x)]
        return "；".join(parts) if parts else default
    return str(val).strip()


def run_ocr_and_optional_translate(
    provider: Dict[str, Any],
    model_id: str,
    image_b64: str,
    image_mime: str,
    doc_type: str,
    source_lang: str,
    target_lang: str,
    include_translation: bool,
    style: str = "academic",
    project: Optional[Dict[str, Any]] = None,
    custom_instruction: str = "",
    prev_context: str = "",
    source_prompt: str = "",
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    doc_type_map = {
        "handwritten": "历史手写体文书/信札/档案（注意连笔、缩写、旧式拼写、眉批边注、涂改与褪色笔画）",
        "print": "历史印刷体文献/古籍/报刊/名录（如哥特体 Fraktur、繁体竖排刻本、旧铅印等）",
        "mixed": "印刷正文与手写批注/涂改/印章混合的历史档案文献",
        "historical_visual": "近现代国际事务与历史图像史料（历史人物照片、外交会议、建筑地标、历史地图、宣传海报等）",
    }
    style_map = {
        "academic": "学术信达：准确忠实史料原意，行文典雅流畅、无生硬翻译腔，保留专名与旧制官职准确性",
        "fluent": "深度润色：在忠实原意的基础上，按目标语言母语习惯重构句式，追求极高的自然流畅度与可读性",
        "literal": "逐句直译：尽量贴近原文词序与句法结构，便于语言学与古文书精读对照",
    }
    domain_ctx = build_domain_context(project)

    if doc_type == "historical_visual":
        system_prompt = (
            "你是一位精通近现代国际关系史、历史地理学与图像史料考证的资深历史学者。"
            "请对输入的 historical photograph / map / architecture / poster 等历史图像进行严谨的视觉要素提取与史料研读。"
            "不臆造画面中不存在的人物身份或具体日期；如为推测请明确标注「推测」。只输出合法 JSON 对象。"
        )
        user_prompt = f"""请对这张历史图像史料进行**系统视觉要素提取与历史研读**（输出语言：{target_lang}）。
{f"【项目领域记忆与术语表】{chr(10)}{domain_ctx}" if domain_ctx else ""}
{f"【附加要求】{custom_instruction}" if custom_instruction else ""}

请严格按以下 JSON 格式返回（所有字段均为纯字符串）：
{{
  "detected_language": "图像史料类型（如 外交合影/历史地图/建筑照片/新闻画报）及图上可见语种",
  "summary": "用1-2句流畅中文概括画面核心历史场景或地图主题",
  "original": "【画面视觉要素与可见文字】\n1. 主体与场景（人物/建筑/地理范围与空间构图）\n2. 图上可见文字原文（标牌、横幅、地图地名/图例、图注或照片背注原文，无则注明）\n3. 细节线索（服饰、徽章、旗帜、交通工具、地图边界/比例尺等）",
  "translation": "【历史语境解读与可见文字译文】\n1. 画面可见文字的准确译文（如有）\n2. 结合时代背景与项目记忆的历史场景解读、地标/人物/边界变化分析",
  "note": "【图像考证提示】分条列出年代/地点推断依据、可进一步查证的档案线索及存疑细节",
  "confidence": "high | medium | low"
}}"""
    else:
        system_prompt = (
            "你是一位精通古文书学（Paleography）、历史文献校勘与学术翻译的资深历史学者。"
            "你必须以「整页」为单位完整输出识别结果，绝对不要把一页拆分成多个碎片段落！"
            "识别原文时必须逐字忠实于图像，并尽可能通过换行、空行和缩进保持原页文字之间的相对版面位置（如页眉/档案号、日期、边注、称谓、正文自然段、落款与抄送的上下先后位置）；"
            "遇到起草人或阅办人留下的手写眉批、边注、铅笔涂改或印章时，请务必完整保留并用 [手写眉批: ...]、[涂改: ...]、[印章: ...] 清晰标注，切勿遗漏；"
            "无法辨认处标注 [?]，推测字迹标注 [字?]。"
            "翻译时必须兼顾「史料精确度」与「目标语言流畅度」，自然通顺、无生硬翻译腔，并尽量与原页版面结构对应。"
            "只输出合法 JSON 对象，不要输出额外说明。"
        )

        trans_req = (
            f"同时将整页原文（含手写眉批与印章）精准、流畅地翻译为「{target_lang}」，翻译风格：{style_map.get(style, style_map['academic'])}；译文结构与原页对应，并将专有名词、历史背景、模糊字迹与手写批注说明整理为条目化的多行校注放入 note 字段。"
            if include_translation
            else "本次仅执行高精度整页原文转录，translation 字段留空字符串，如有释读难点与手写眉批说明请整理在 note 字段。"
        )

        user_prompt = f"""请对这张历史文献扫描件执行**整页高精度识别（OCR/HTR）**。
- 文献体例：{doc_type_map.get(doc_type, '历史文献')}
- 预期原文语种：{source_lang}
- 输出要求：{trans_req}
- 版面与批注还原要求：请将整页所有文字完整输出在同一个 original 字符串中，**不要拆分成多个段落对象**；用合理的换行、空行与缩进保持信头、日期、正文、落款与抄送的相对位置；印刷正文之外的手写眉批、涂改或印章请用 [手写眉批: ...]、[涂改: ...]、[印章: ...] 明确标出。
{f"【项目领域记忆与术语表】{chr(10)}{domain_ctx}" if domain_ctx else ""}
{f"【本文献/文件夹专属识别提示】{chr(10)}{source_prompt.strip()}" if (source_prompt or "").strip() else ""}
{f"【上一页末尾衔接语境（仅供判断与衔接，切勿重复转录或重复翻译）】{chr(10)}{prev_context.strip()[:550]}{chr(10)}衔接规则：若当前页在页眉编号、日期、称谓或残句上延续上一页（同一份书信、文稿、报告或会议纪要的续页），请无缝衔接跨页断句、保持人名/机构译法与语气一致，并在 summary 开头注明「续上页」；若当前页是独立新文书开头，请忽略上页语境独立解读。" if (prev_context or "").strip() else ""}
{f"【附加要求】{custom_instruction}" if custom_instruction else ""}

请严格按以下 JSON 格式返回（整页合并为单一对象，所有字段值均为纯字符串）：
{{
  "detected_language": "识别出的具体语种与书体/字体特征",
  "summary": "用1-2句流畅中文概括本页史料核心内容",
  "original": "整页完整逐字转录原文（保持原文字的相对位置、空行与自然换行，保留手写眉批与印章标注）",
  "translation": "整页完整精准流畅译文（与原页版面结构对应；仅识别时留空）",
  "note": "本页校注提示（可按 1. ...\\n2. ... 分条列出专名考释、古拼写、手写眉批或模糊字迹说明）",
  "confidence": "high | medium | low"
}}"""

    raw = call_llm(
        provider=provider,
        model_id=model_id,
        system_prompt=system_prompt,
        user_text=user_prompt,
        image_b64=image_b64,
        image_mime=image_mime,
        temperature=0.15,
        max_tokens=8192,
        net_opts=net_opts,
        reasoning_tier="low",
    )
    parsed = extract_json_from_text(raw)
    if not isinstance(parsed, dict):
        parsed = {"segments": parsed if isinstance(parsed, list) else []}

    # Whole-page output: support top-level original/translation/note,
    # or auto-merge if an LLM still returns a segments array so 1 page = 1 unified card!
    if parsed.get("original") is not None or not parsed.get("segments"):
        orig_text = _to_text(parsed.get("original"))
        trans_text = _to_text(parsed.get("translation"))
        note_text = _to_text(parsed.get("note"))
        conf = _to_text(parsed.get("confidence"), "high").lower()
    else:
        segs = [s for s in (parsed.get("segments") or []) if isinstance(s, dict)]
        orig_text = "\n\n".join(_to_text(s.get("original")) for s in segs if _to_text(s.get("original")))
        trans_text = "\n\n".join(_to_text(s.get("translation")) for s in segs if _to_text(s.get("translation")))
        notes_list = [_to_text(s.get("note")) for s in segs if _to_text(s.get("note"))]
        note_text = "\n".join(notes_list)
        confs = [_to_text(s.get("confidence"), "high").lower() for s in segs]
        conf = "low" if "low" in confs else ("medium" if "medium" in confs else "high")

    if conf not in ("high", "medium", "low"):
        conf = "high"

    page_entry = {
        "id": "page_1",
        "original": orig_text,
        "translation": trans_text,
        "note": note_text,
        "confidence": conf,
    }
    return {
        "detected_language": _to_text(parsed.get("detected_language"), source_lang),
        "summary": _to_text(parsed.get("summary")),
        "segments": [page_entry] if (orig_text or trans_text) else [],
    }


def run_crop_ocr(
    provider: Dict[str, Any],
    model_id: str,
    image_b64: str,
    image_mime: str,
    source_lang: str,
    target_lang: str,
    surrounding_context: str = "",
    project: Optional[Dict[str, Any]] = None,
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """High-resolution focused OCR & translation for a cropped archival region (e.g., handwritten marginalia)."""
    domain_ctx = build_domain_context(project)
    system_prompt = (
        "你是精通古文书与手写体辨识的历史文献专家。用户从档案扫描件中放大裁切了一块局部区域（常为潦草手写眉批、签名、涂改或模糊字迹）。"
        "请集中全部注意力逐字精确辨认该局部区域中的所有文字，并给出准确译文与简明释读说明。无法辨认处标 [?]，推测处标 [字?]。只返回合法 JSON。"
    )
    ctx_block = f"\n【本页上下文参考（仅作语境辅助，不要重复转录）】\n{surrounding_context[:600]}" if surrounding_context else ""
    user_prompt = f"""请辨识这张局部高清裁切图中的文字（预期语种：{source_lang}），并翻译为「{target_lang}」。
{f"【项目领域记忆与术语表】{chr(10)}{domain_ctx}" if domain_ctx else ""}{ctx_block}

请返回 JSON：
{{
  "original": "局部区域逐字辨识原文",
  "translation": "对应的准确中文/目标语译文",
  "note": "字迹特征、缩写释读或存疑说明（可留空）"
}}"""
    raw = call_llm(
        provider=provider,
        model_id=model_id,
        system_prompt=system_prompt,
        user_text=user_prompt,
        image_b64=image_b64,
        image_mime=image_mime,
        temperature=0.1,
        max_tokens=2048,
        net_opts=net_opts,
        reasoning_tier="low",
    )
    parsed = extract_json_from_text(raw)
    if not isinstance(parsed, dict):
        parsed = {"original": str(raw)}
    return {
        "original": _to_text(parsed.get("original")),
        "translation": _to_text(parsed.get("translation")),
        "note": _to_text(parsed.get("note")),
    }


def run_ocr_proofread(
    provider: Dict[str, Any],
    model_id: str,
    image_b64: str,
    image_mime: str,
    segments: List[Dict[str, Any]],
    source_lang: str,
    project: Optional[Dict[str, Any]] = None,
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Second-pass visual proofreading: compares original scan against current transcription to fix OCR errors."""
    domain_ctx = build_domain_context(project)
    draft_payload = [{"id": s.get("id", f"seg_{i+1}"), "original": s.get("original", "")} for i, s in enumerate(segments)]

    system_prompt = (
        "你是一位严谨的古文书校勘专家。请对照原始图像逐字核查已有的初稿转录，"
        "重点修正形近字误识、手写连笔误读、漏字错行与古拼写偏差。只返回合法 JSON。"
    )
    user_prompt = f"""请对照这张原件图像，复核并精校以下初稿转录（语种：{source_lang}）。
{f"【项目领域记忆】{chr(10)}{domain_ctx}" if domain_ctx else ""}

初稿段落：
{json.dumps(draft_payload, ensure_ascii=False, indent=2)}

请保持段落 id 一一对应，返回精校后的 JSON：
{{
  "segments": [
    {{
      "id": "与输入一致的段号",
      "original": "对照原图精校后的准确原文",
      "note": "如修正了关键误识字迹，请简要说明原初稿与修正依据",
      "confidence": "high | medium | low"
    }}
  ]
}}"""

    raw = call_llm(
        provider=provider,
        model_id=model_id,
        system_prompt=system_prompt,
        user_text=user_prompt,
        image_b64=image_b64,
        image_mime=image_mime,
        temperature=0.1,
        max_tokens=4096,
        net_opts=net_opts,
        reasoning_tier="high",
    )
    parsed = extract_json_from_text(raw)
    by_id = {str(x.get("id")): x for x in parsed.get("segments", [])}
    merged = []
    for idx, s in enumerate(segments):
        sid = str(s.get("id", f"seg_{idx+1}"))
        fix = by_id.get(sid) or (parsed.get("segments", [])[idx] if idx < len(parsed.get("segments", [])) else {})
        item = dict(s)
        item["id"] = sid
        item["original"] = str(fix.get("original", s.get("original", ""))).strip()
        item["translation"] = s.get("translation", "")
        item["note"] = str(fix.get("note", s.get("note", ""))).strip()
        item["confidence"] = fix.get("confidence", s.get("confidence", "high"))
        merged.append(item)
    return {"segments": merged}


def run_parallel_translation(
    provider: Dict[str, Any],
    model_id: str,
    segments: List[Dict[str, Any]],
    source_lang: str,
    target_lang: str,
    project: Optional[Dict[str, Any]] = None,
    style: str = "academic",
    deep_polish: bool = True,
    prev_context: str = "",
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    style_desc = {
        "academic": "学术信达风格：精准传达历史语境与专有名词，同时确保目标语言通顺优雅、符合学术出版规范，杜绝生硬直译与翻译腔",
        "fluent": "深度润色风格：忠实史料事实的前提下，按母语习惯自然重构长难句，使译文如原生优美散文/史学专著般流畅易读",
        "literal": "逐句直译对照风格：尽量贴近原文词序与句法结构，便于语言学与原始史料逐词核对",
    }.get(style, "学术信达风格")

    polish_hint = (
        "请执行「内化两步精译」：先在思维中逐词核对史料原意与术语表，再对目标语言进行流畅度打磨与逻辑衔接，确保最终输出的译文既精准又自然流畅。"
        if deep_polish
        else ""
    )

    domain_ctx = build_domain_context(project)
    prev_block = (
        f"\n【上一页末尾衔接语境（仅供保持人名译法、指代与跨页句意连贯，切勿重复翻译此部分）】\n{prev_context.strip()[:500]}"
        if (prev_context or "").strip()
        else ""
    )
    system_prompt = (
        "你是一位兼具深厚史学素养与一流译笔的历史文献翻译家。"
        "请对输入的原文段落进行逐段精准且流畅的翻译，保持段落数量与 id 严格一一对应。只返回合法 JSON。"
    )
    payload_segments = [{"id": s.get("id", f"seg_{i+1}"), "original": s.get("original", "")} for i, s in enumerate(segments)]

    user_prompt = f"""请将以下历史文献原文逐段翻译为「{target_lang}」。
- 原文语种：{source_lang}
- 翻译风格：{style_desc}
{polish_hint}
{f"【项目领域记忆与术语表】{chr(10)}{domain_ctx}" if domain_ctx else ""}{prev_block}

待翻译段落：
{json.dumps(payload_segments, ensure_ascii=False, indent=2)}

请严格返回以下 JSON：
{{
  "summary": "用1-2句流畅中文概括整篇文献核心内容",
  "segments": [
    {{
      "id": "与输入一致的段号",
      "translation": "精准且自然流畅的译文",
      "note": "可选：专有名词、纪年换算、历史典故或旧制官职简明译注"
    }}
  ]
}}"""

    raw = call_llm(
        provider=provider,
        model_id=model_id,
        system_prompt=system_prompt,
        user_text=user_prompt,
        temperature=0.25,
        max_tokens=4096,
        net_opts=net_opts,
        reasoning_tier="high",
    )
    parsed = extract_json_from_text(raw)
    trans_map = {str(item.get("id")): item for item in parsed.get("segments", [])}
    merged = []
    for idx, s in enumerate(segments):
        sid = str(s.get("id", f"seg_{idx+1}"))
        t = trans_map.get(sid) or (parsed.get("segments", [])[idx] if idx < len(parsed.get("segments", [])) else {})
        entry = dict(s)
        entry.update({
            "id": sid,
            "original": s.get("original", ""),
            "translation": str(t.get("translation", s.get("translation", ""))).strip(),
            "note": str(t.get("note", s.get("note", ""))).strip(),
            "confidence": s.get("confidence", "high"),
        })
        merged.append(entry)
    return {"summary": parsed.get("summary", ""), "segments": merged}


def run_single_segment_polish(
    provider: Dict[str, Any],
    model_id: str,
    original: str,
    current_translation: str,
    source_lang: str,
    target_lang: str,
    style: str = "academic",
    user_hint: str = "",
    project: Optional[Dict[str, Any]] = None,
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    domain_ctx = build_domain_context(project)
    system_prompt = "你是资深历史文献翻译审校专家。请针对单段史料进行精细重译与语言流畅度润色。只返回合法 JSON。"
    user_prompt = f"""请精细打磨以下段落的「{target_lang}」译文（原文语种：{source_lang}，风格：{style}）。
{f"【项目领域记忆与术语表】{chr(10)}{domain_ctx}" if domain_ctx else ""}
{f"【研究者具体修改要求】{user_hint}" if user_hint else "请在忠实原意的前提下，大幅提升译文的自然流畅度与学术表现力。"}

原文：
{original}

当前译文参考：
{current_translation or "（尚无译文）"}

请返回 JSON：
{{
  "translation": "精修后的高质量流畅译文",
  "note": "可选：关键术语或史实简明译注"
}}"""

    raw = call_llm(
        provider=provider,
        model_id=model_id,
        system_prompt=system_prompt,
        user_text=user_prompt,
        temperature=0.25,
        max_tokens=1500,
        net_opts=net_opts,
        reasoning_tier="high",
    )
    parsed = extract_json_from_text(raw)
    return {
        "translation": str(parsed.get("translation", current_translation)).strip(),
        "note": str(parsed.get("note", "")).strip(),
    }


def run_entity_extraction(
    provider: Dict[str, Any],
    model_id: str,
    segments: List[Dict[str, Any]],
    project: Optional[Dict[str, Any]] = None,
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    domain_ctx = build_domain_context(project)
    text_block = "\n\n".join(
        f"[段落 {i+1}]\n原文：{s.get('original','')}\n译文：{s.get('translation','')}"
        for i, s in enumerate(segments)
    )
    system_prompt = "你是数字人文与历史实体抽取专家。请严格依据文本提取历史实体，不臆造。只返回合法 JSON。"
    user_prompt = f"""请从以下历史文献中提取关键历史实体（用于生成 Obsidian 双向链接与研究索引）：
{f"【项目领域记忆】{chr(10)}{domain_ctx}" if domain_ctx else ""}

文献内容：
{text_block}

请严格返回 JSON：
{{
  "people": ["人物名称（可附译名/身份）"],
  "places": ["地点名称（可附古今对照）"],
  "dates": ["时间/纪年（可附公历换算）"],
  "organizations": ["机构/商号/衙署/团体"],
  "terms": ["关键历史术语/概念"]
}}"""

    raw = call_llm(
        provider=provider,
        model_id=model_id,
        system_prompt=system_prompt,
        user_text=user_prompt,
        temperature=0.15,
        max_tokens=2048,
        net_opts=net_opts,
        reasoning_tier="high",
    )
    parsed = extract_json_from_text(raw)
    return {
        "people": parsed.get("people", []),
        "places": parsed.get("places", []),
        "dates": parsed.get("dates", []),
        "organizations": parsed.get("organizations", []),
        "terms": parsed.get("terms", []),
    }


def run_document_qa(
    provider: Dict[str, Any],
    model_id: str,
    doc: Dict[str, Any],
    question: str,
    project: Optional[Dict[str, Any]] = None,
    scope: str = "all",
    segment_index: Optional[int] = None,
    net_opts: Optional[Dict[str, Any]] = None,
) -> str:
    domain_ctx = build_domain_context(project)
    all_segs = doc.get("segments", []) or []
    if scope == "page" and all_segs and segment_index is not None and 0 <= segment_index < len(all_segs):
        target_pairs = [(segment_index, all_segs[segment_index])]
        scope_note = f"当前仅聚焦第 {segment_index + 1} 页（共 {len(all_segs)} 页）"
    else:
        target_pairs = list(enumerate(all_segs))
        scope_note = f"整篇档案（共 {len(all_segs)} 页）"

    seg_blocks = []
    for i, s in target_pairs:
        pdf_tag = f" / PDF第{s.get('pdf_page')}页" if s.get("pdf_page") else ""
        block = f"【第 {i+1} 页{pdf_tag}】\n原文：{s.get('original','')}\n译文：{s.get('translation','')}"
        if s.get("note"):
            block += f"\n校注：{s.get('note')}"
        if s.get("user_note"):
            block += f"\n个人研究笔记：{s.get('user_note')}"
        seg_blocks.append(block)
    segments_text = "\n\n".join(seg_blocks)
    system_prompt = (
        "你是 DocuLab 的历史文献研读助手。请结合文献原文、译文与项目背景记忆，"
        "用清晰严谨、条理分明、引证页码的学术风格回答提问（支持使用 Markdown 加粗与分条列表）。"
    )
    user_prompt = f"""当前文献：{doc.get('title', '')}（{doc.get('source_lang', '')} -> {doc.get('target_lang', '')}，年代：{doc.get('era', '未知')}）
研读范围：{scope_note}
{f"【项目领域记忆】{chr(10)}{domain_ctx}" if domain_ctx else ""}

【文献内容】
{segments_text or "（当前尚无识别文本）"}

【研究者提问】
{question}"""

    return call_llm(
        provider=provider,
        model_id=model_id,
        system_prompt=system_prompt,
        user_text=user_prompt,
        temperature=0.3,
        max_tokens=2048,
        net_opts=net_opts,
        reasoning_tier="high",
    )


def run_extract_bib_from_image(
    provider: Dict[str, Any],
    model_id: str,
    image_b64: str,
    image_mime: str = "image/jpeg",
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Extract structured bibliography metadata from a scanned title page, copyright page, or article header."""
    system_prompt = (
        "你是精通中外学术出版规范的目录学专家。请从输入的书本扉页、版权页、期刊论文首页或档案封面扫描图中，"
        "精确提取结构化书目信息。未出现在图中的字段留空字符串，不要臆造。只返回合法 JSON。"
    )
    user_prompt = """请从这张图片中提取学术书目信息，严格按以下 JSON 格式返回：
{
  "category": "book | article | archive | visual",
  "authors": "作者（多位用英文逗号分隔；外文保留原名）",
  "translators": "译者（无则留空）",
  "title": "书名、论文篇名或档案标题",
  "container_title": "所属期刊名、论文集名或丛书名（无则留空）",
  "volume": "卷号（无则留空）",
  "issue": "期号（无则留空）",
  "publisher": "出版社或出版机构（无则留空）",
  "place": "出版地城市（无则留空）",
  "year": "出版/发表年份或档案日期（如 1964）",
  "pages": "文章起止页码（如 185-210，无则留空）",
  "doi": "DOI（如有）",
  "isbn": "ISBN（如有）",
  "archive_ref": "档案馆/全宗号/卷宗号（档案类填写，无则留空）"
}"""
    raw = call_llm(
        provider=provider,
        model_id=model_id,
        system_prompt=system_prompt,
        user_text=user_prompt,
        image_b64=image_b64,
        image_mime=image_mime,
        temperature=0.1,
        max_tokens=1024,
        net_opts=net_opts,
        reasoning_tier="low",
    )
    parsed = extract_json_from_text(raw)
    if not isinstance(parsed, dict):
        return {}
    keys = (
        "category", "authors", "translators", "title", "container_title",
        "volume", "issue", "publisher", "place", "year", "pages", "doi", "isbn", "archive_ref",
    )
    return {k: _to_text(parsed.get(k)) for k in keys}


def run_detect_image_orientation(
    provider: Dict[str, Any],
    model_id: str,
    image_b64: str,
    image_mime: str = "image/jpeg",
    net_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Detect clockwise rotation (0/90/180/270) needed to make a scanned document upright."""
    system_prompt = (
        "你是古籍与历史档案影像校准助手。请判断图片中正文文字的朝向，并给出需要【顺时针旋转】的角度（0、90、180 或 270）才能让页面顶部朝上、文字正常正向阅读。"
        "注意：竖排中文古籍只要文字正立、天头朝上就是 0 度，不要误判为 90 度。只返回合法 JSON。"
    )
    user_prompt = (
        "请判断这张档案/文献图片需要顺时针旋转多少度才能正向阅读，只返回如下 JSON：\n"
        '{"rotate": 0, "reason": "简短说明"}\n'
        "其中 rotate 只能是 0、90、180、270 之一："
        "0=已正向无需旋转；90=当前逆时针倒了90度，需顺时针转90度；180=上下倒置，需转180度；270=当前顺时针倒了90度，需顺时针转270度（即逆时针90度）。"
    )
    raw = call_llm(
        provider=provider,
        model_id=model_id,
        system_prompt=system_prompt,
        user_text=user_prompt,
        image_b64=image_b64,
        image_mime=image_mime,
        temperature=0.0,
        max_tokens=160,
        net_opts=net_opts,
        reasoning_tier="low",
    )
    parsed = extract_json_from_text(raw)
    rotate = 0
    reason = ""
    if isinstance(parsed, dict):
        try:
            cand = int(parsed.get("rotate", 0))
            if cand in (0, 90, 180, 270):
                rotate = cand
            elif cand == -90:
                rotate = 270
        except Exception:
            rotate = 0
        reason = _to_text(parsed.get("reason"))
    else:
        m = re.search(r"\b(270|180|90|0)\b", str(raw or ""))
        if m:
            rotate = int(m.group(1))
    return {"rotate": rotate, "reason": reason}


def run_suggest_glossary(
    provider: Dict[str, Any],
    model_id: str,
    project: Dict[str, Any],
    documents: List[Dict[str, Any]],
    net_opts: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, str]]:
    """Scan processed documents in a project and suggest new candidate glossary terms not yet in project glossary."""
    existing = project.get("glossary") or []
    existing_sources = {
        (g.get("source") or "").strip().lower()
        for g in existing
        if isinstance(g, dict) and (g.get("source") or "").strip()
    }

    samples: List[str] = []
    char_budget = 9000
    used = 0
    for d in documents:
        segs = d.get("segments") or []
        if not segs:
            continue
        title = d.get("title") or "未命名文献"
        doc_lines = [f"【文献：{title}】"]
        for s in segs[:8]:
            if not isinstance(s, dict):
                continue
            orig = (s.get("original") or "").strip()[:450]
            trans = (s.get("translation") or "").strip()[:450]
            if orig or trans:
                doc_lines.append(f"原文：{orig}")
                if trans:
                    doc_lines.append(f"译文：{trans}")
        block = "\n".join(doc_lines)
        if used + len(block) > char_budget and samples:
            break
        samples.append(block)
        used += len(block)

    if not samples:
        raise RuntimeError("当前项目暂无已识别的文献文本，无法提取候选术语。")

    existing_text = "、".join(
        f"{g.get('source', '')}={g.get('target', '')}"
        for g in existing[:60]
        if isinstance(g, dict) and g.get("source")
    ) or "（暂无）"

    sys_prompt = (
        "你是资深历史文献语文学与翻译专家。请从给定研究项目的历史文献摘录中，"
        "梳理出需要在整个项目内统一译法的关键历史专有名词（人名、职官、机构、地名、制度、器物或核心学术术语）。"
        "请排除已有术语表中已经收录的词条，只输出高质量、有复用价值的新候选词条（5 至 18 条）。"
        "严格输出纯 JSON 数组，每个元素包含 source（原文专名）、target（建议统一中文译名）、note（简明语境或词源说明，15字内）。"
        "不要输出 Markdown 代码块之外的多余文字。"
    )
    user_prompt = (
        f"项目名称：{project.get('name', '')}\n"
        f"历史时期：{project.get('era', '')}\n"
        f"研究背景：{((project.get('domain_memory') or project.get('memory_prompt') or '') or '')[:400]}\n"
        f"已有术语表（请勿重复）：{existing_text}\n\n"
        f"文献摘录：\n" + "\n\n".join(samples)
    )
    raw = call_llm(
        provider=provider,
        model_id=model_id,
        system_prompt=sys_prompt,
        user_text=user_prompt,
        temperature=0.2,
        net_opts=net_opts,
        reasoning_tier="high",
    )
    parsed = extract_json_from_text(raw)
    items = parsed if isinstance(parsed, list) else (parsed.get("glossary") or parsed.get("terms") or parsed.get("items") or [] if isinstance(parsed, dict) else [])
    out: List[Dict[str, str]] = []
    seen = set(existing_sources)
    for item in items:
        if not isinstance(item, dict):
            continue
        src = str(item.get("source") or item.get("orig") or item.get("term") or "").strip()
        tgt = str(item.get("target") or item.get("translation") or "").strip()
        note = str(item.get("note") or item.get("desc") or "").strip()
        if not src or not tgt:
            continue
        key = src.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"source": src, "target": tgt, "note": note})
    return out
