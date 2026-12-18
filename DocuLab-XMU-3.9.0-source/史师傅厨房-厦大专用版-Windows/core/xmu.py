"""XMU 南强智枢. Fixed HTTPS host, no proxy, redirects or keys in DB backups."""
import http.client
import json
import os
import ssl
import tempfile
from pathlib import Path

HOST = "token.xmu.edu.cn"
BASE = "https://" + HOST + "/v1"
MASK = "••••••••"


def key_path():
    from core.storage import CONFIG_DIR
    return CONFIG_DIR / "xmu.key"


def saved_key():
    try:
        return key_path().read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def save_key(value):
    if value == MASK:
        return
    path = key_path()
    if not value:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(value)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def request(key, payload=None, timeout=30):
    if key == MASK:
        key = saved_key()
    if not key or not key.isascii() or any(ord(c) < 33 for c in key):
        raise RuntimeError("请填写南强智枢平台生成的个人 API 密钥。")
    conn = http.client.HTTPSConnection(HOST, timeout=timeout, context=ssl.create_default_context())
    try:
        headers = {"Authorization": "Bearer " + key, "Accept": "application/json"}
        if payload is None:
            conn.request("GET", "/v1/models", headers=headers)
        else:
            headers["Content-Type"] = "application/json"
            conn.request("POST", "/v1/chat/completions", json.dumps(payload).encode(), headers)
        response = conn.getresponse()
        if response.status in (401, 403):
            raise RuntimeError("厦大接口拒绝访问，请检查个人密钥及模型权限。")
        if response.status == 429:
            raise RuntimeError("南强智枢请求过于频繁或额度已用完，请稍后重试。")
        if not 200 <= response.status < 300:
            raise RuntimeError(f"南强智枢返回 HTTP {response.status}，请确认校园网、接口权限和模型 ID。")
        data = json.loads(response.read())
        if not isinstance(data, dict) or data.get("error"):
            raise RuntimeError("南强智枢未返回预期结果，请核对模型 ID 与账户权限。")
        return data
    except ssl.SSLError as exc:
        raise RuntimeError("厦大接口证书校验失败，请检查网络与系统时间。") from exc
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise RuntimeError("无法访问南强智枢，请连接厦大校园网或学校 VPN 后重试。") from exc
    finally:
        conn.close()
