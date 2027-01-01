"""
DocuLab v3.7 — Cross-Platform Storage Utilities & One-Click ZIP Self-Updater (macOS & Windows).
Zero third-party dependencies.
"""

import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional

from core import storage


def open_folder_native(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    elif sys.platform == "win32":
        os.startfile(str(folder))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(folder)])


def pick_folder_native(prompt: str = "请选择 DocuLab 数据存储目录") -> Optional[str]:
    if sys.platform == "darwin":
        safe_prompt = prompt.replace("\\", "\\\\").replace("\"", "\\\"")
        script = f"POSIX path of (choose folder with prompt \"{safe_prompt}\")"
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=120)
        if res.returncode == 0 and (res.stdout or "").strip():
            return res.stdout.strip().rstrip("/") or "/"
        return None

    if sys.platform == "win32":
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
            f"$f.Description = \"{prompt}\"; "
            "$f.ShowNewFolderButton = $true; "
            "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $f.SelectedPath }"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=120,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}),
        )
        if res.returncode == 0 and (res.stdout or "").strip():
            return res.stdout.strip()
        return None

    return None


_APPLY_SCRIPT_TEMPLATE = r"""#!/usr/bin/env python3
import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            SYNCHRONIZE = 0x00100000
            handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
            if not handle:
                return False
            res = ctypes.windll.kernel32.WaitForSingleObject(handle, 0)
            ctypes.windll.kernel32.CloseHandle(handle)
            return res == 258  # WAIT_TIMEOUT -> still running
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _copy_with_retry(src: Path, dst: Path, retries: int = 8) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    last_err = None
    for _ in range(retries):
        try:
            shutil.copy2(src, dst)
            return
        except PermissionError as e:
            last_err = e
            time.sleep(0.35)
    if last_err:
        raise last_err


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--src", required=True)
    parser.add_argument("--dst", required=True)
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--python", required=True)
    parser.add_argument("--log", required=True)
    args = parser.parse_args()

    log_path = Path(args.log)
    def log(msg: str) -> None:
        try:
            with log_path.open("a", encoding="utf-8") as fp:
                fp.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    log(f"Updater started: waiting for old PID {args.pid} to exit...")
    deadline = time.time() + 10.0
    while time.time() < deadline and _is_pid_running(args.pid):
        time.sleep(0.2)
    time.sleep(0.25)

    src_dir = Path(args.src)
    dst_dir = Path(args.dst)

    try:
        # Remove outdated manual PDFs if the new release includes a fresh manual PDF
        new_manuals = list(src_dir.glob("DocuLab_*使用说明书*.pdf"))
        if new_manuals:
            for old_pdf in dst_dir.glob("DocuLab_*使用说明书*.pdf"):
                if old_pdf.name not in {m.name for m in new_manuals}:
                    try:
                        old_pdf.unlink()
                    except Exception:
                        pass

        copied = 0
        for item in src_dir.rglob("*"):
            if item.is_dir():
                continue
            rel = item.relative_to(src_dir)
            if rel.parts and rel.parts[0] in ("data", ".git", "__pycache__"):
                continue
            target = dst_dir / rel
            _copy_with_retry(item, target)
            if sys.platform != "win32" and target.suffix == ".command":
                try:
                    os.chmod(target, 0o755)
                except Exception:
                    pass
            copied += 1

        log(f"Copied {copied} updated files into {dst_dir}")
        shutil.rmtree(src_dir, ignore_errors=True)
    except Exception as e:
        log(f"ERROR applying update: {e}")
        return

    # Relaunch updated DocuLab without opening a duplicate browser tab
    py_exe = args.python
    if sys.platform == "win32":
        pyw = Path(py_exe).with_name("pythonw.exe")
        if pyw.exists():
            py_exe = str(pyw)
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(
            [py_exe, str(dst_dir / "DocuLab.py"), "--no-browser", "--port", str(args.port)],
            cwd=str(dst_dir),
            creationflags=flags,
            close_fds=True,
        )
    else:
        subprocess.Popen(
            [py_exe, str(dst_dir / "DocuLab.py"), "--no-browser", "--port", str(args.port)],
            cwd=str(dst_dir),
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    log(f"Relaunched DocuLab on port {args.port}")


if __name__ == "__main__":
    main()
"""


def _detect_zip_root(names: list) -> Optional[str]:
    required = {"DocuLab.py", "core/server.py", "web/app.js"}
    norm = [n.replace("\\", "/") for n in names if not n.startswith("__MACOSX/")]
    norm_set = set(norm)
    if required.issubset(norm_set):
        return ""
    top_dirs = {n.split("/", 1)[0] for n in norm if "/" in n}
    for td in sorted(top_dirs):
        prefix = td + "/"
        if all((prefix + r) in norm_set for r in required):
            return prefix
    return None


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().lower()


def backup_current_code(current_version: str) -> Optional[Path]:
    """Archive current DocuLab.py, core/, and web/ before hot-update so rollback is always possible."""
    if storage.IS_FROZEN:
        return None
    backups_dir = storage.DATA_DIR / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    safe_ver = re.sub(r"[^0-9A-Za-z._-]+", "_", str(current_version or "unknown"))
    out_zip = backups_dir / f"code_backup_v{safe_ver}_{ts}.zip"
    base = storage.BASE_DIR
    targets = [base / "DocuLab.py", base / "core", base / "web"]
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in targets:
            if not item.exists():
                continue
            if item.is_file():
                zf.write(item, item.relative_to(base).as_posix())
            else:
                for sub in sorted(item.rglob("*")):
                    if sub.is_dir() or "__pycache__" in sub.parts or sub.name == ".DS_Store" or sub.suffix == ".pyc":
                        continue
                    zf.write(sub, sub.relative_to(base).as_posix())
    try:
        zips = sorted(backups_dir.glob("code_backup_*.zip"), key=lambda x: x.stat().st_mtime, reverse=True)
        for old in zips[5:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass
    return out_zip


def rollback_latest_code_backup() -> Dict[str, Any]:
    """Restore the most recent code_backup_*.zip into BASE_DIR."""
    if storage.IS_FROZEN:
        raise ValueError("当前为独立安装包版本，不支持源码热回滚，请直接重新安装旧版 .dmg / .exe。")
    backups_dir = storage.DATA_DIR / "backups"
    candidates = sorted(backups_dir.glob("code_backup_*.zip"), key=lambda x: x.stat().st_mtime, reverse=True) if backups_dir.is_dir() else []
    if not candidates:
        raise ValueError("未找到可用的源码回滚备份包（仅在执行过 ZIP 热更新后才会生成）。")
    latest = candidates[0]
    restored = 0
    with zipfile.ZipFile(latest, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = info.filename.replace("\\", "/")
            if not rel or rel.startswith("/") or ".." in Path(rel).parts:
                continue
            if not (rel == "DocuLab.py" or rel.startswith("core/") or rel.startswith("web/")):
                continue
            dest = storage.BASE_DIR / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(info))
            restored += 1
    return {
        "ok": True,
        "backup_used": latest.name,
        "restored_files": restored,
        "message": f"已从 {latest.name} 恢复 {restored} 个核心文件，重启 DocuLab 后即可生效。",
    }


def prepare_and_launch_zip_update(zip_bytes: bytes, current_version: str, current_port: int, expected_sha256: str = "") -> Dict[str, Any]:
    if not zip_bytes or len(zip_bytes) < 1024:
        raise ValueError("上传的压缩包为空或过小，请选择完整的 DocuLab 升级包 (.zip)")

    actual_sha256 = compute_sha256_bytes(zip_bytes)
    want_sha = (expected_sha256 or "").strip().lower()
    if want_sha:
        if not re.fullmatch(r"[0-9a-f]{64}", want_sha):
            raise ValueError("填写的 SHA256 校验码格式无效（应为 64 位十六进制字符）")
        if actual_sha256 != want_sha:
            raise ValueError(f"升级包 SHA256 校验不通过！实际值：{actual_sha256[:16]}...，请确认压缩包来源与完整性。")

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile:
        raise ValueError("不是有效的 .zip 压缩包文件")

    with zf:
        bad_member = zf.testzip()
        if bad_member is not None:
            raise ValueError(f"压缩包已损坏（校验失败：{bad_member}），请重新下载后再试")

        root_prefix = _detect_zip_root(zf.namelist())
        if root_prefix is None:
            raise ValueError("未在压缩包中找到 DocuLab 核心程序文件（DocuLab.py / core/server.py / web/app.js），请确认选择了正确的升级包")

        # Extract target version from core/server.py inside the zip
        srv_text = zf.read(root_prefix + "core/server.py").decode("utf-8", errors="replace")
        m_ver = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', srv_text)
        target_version = m_ver.group(1) if m_ver else "新版本"

        if "-XMU" not in target_version or '"app": "DocuLab-XMU"' not in srv_text:
            raise ValueError("请选择厦大专用版升级包，原版请单独安装。")

        # 1. Create automatic SQLite safety backup before touching any files
        backup_path = storage.create_db_snapshot(f"pre_update_v{current_version}")
        code_backup_path = backup_current_code(current_version)

        # 2. Unpack cleanly into staging folder inside DATA_DIR
        staging_dir = storage.DATA_DIR / "_update_staging"
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        staging_dir.mkdir(parents=True, exist_ok=True)

        extracted_count = 0
        for info in zf.infolist():
            raw_name = info.filename.replace("\\", "/")
            if info.is_dir() or raw_name.startswith("__MACOSX/"):
                continue
            if root_prefix and not raw_name.startswith(root_prefix):
                continue
            rel = raw_name[len(root_prefix):] if root_prefix else raw_name
            if not rel or rel.startswith("/") or ".." in Path(rel).parts:
                continue
            first_part = Path(rel).parts[0]
            if first_part in ("data", ".git", "__pycache__") or Path(rel).name == ".DS_Store":
                continue
            dest = staging_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(info))
            extracted_count += 1

    # 3. Write & spawn detached cross-platform updater helper
    helper_path = storage.DATA_DIR / "_apply_update.py"
    helper_path.write_text(_APPLY_SCRIPT_TEMPLATE, encoding="utf-8")
    log_path = storage.DATA_DIR / "update.log"

    cmd = [
        sys.executable,
        str(helper_path),
        "--pid", str(os.getpid()),
        "--src", str(staging_dir),
        "--dst", str(storage.BASE_DIR),
        "--port", str(current_port),
        "--python", sys.executable,
        "--log", str(log_path),
    ]
    if sys.platform == "win32":
        pyw = Path(sys.executable).with_name("pythonw.exe")
        if pyw.exists():
            cmd[0] = str(pyw)
        flags = 0x00000008 | 0x00000200
        subprocess.Popen(cmd, creationflags=flags, close_fds=True)
    else:
        subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)

    return {
        "ok": True,
        "from_version": current_version,
        "target_version": target_version,
        "extracted_files": extracted_count,
        "backup_path": str(backup_path) if backup_path else "",
        "code_backup_path": str(code_backup_path) if code_backup_path else "",
        "sha256": actual_sha256,
        "message": f"已完成自动备份，正在升级至 v{target_version} 并重启服务...",
    }
