"""Lazy MiniCPM subprocess, one model per DocuLab instance, no listening socket."""
import atexit
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

MODEL = "MiniCPM-OCR-1.0"
ROOT = Path(__file__).resolve().parents[1]
BUNDLE = Path(sys.executable).parent if getattr(sys, "frozen", False) else ROOT
WORKER = ROOT / "core/minicpm_worker.py"
_lock = threading.Lock()
_process = None
_idle = None
_current_mode = None


def locate():
    # Never accept executable or model paths from browser requests / imported databases.
    bundled = BUNDLE / "runtime"
    executable = bundled / ("python.exe" if os.name == "nt" else "bin/python3")
    base = BUNDLE / "models" / MODEL
    if not bundled.exists() and not base.exists():
        cache = Path.home() / ".cache/modelscope/hub/models/OpenBMB"
        base = Path(os.environ.get("DOCULAB_MINICPM_MODEL") or cache / MODEL).expanduser()
        if not base.exists() and "DOCULAB_MINICPM_MODEL" not in os.environ:
            base = cache / "MiniCPM-OCR-1___0"
        python = os.environ.get("DOCULAB_MINICPM_PYTHON")
        if python:
            executable = Path(python).expanduser()
        elif not getattr(sys, "frozen", False):
            local = ROOT.parents[1] / "MinerU/.mineru-runtime/bin/python"
            executable = local if local.is_file() else Path(sys.executable)
    required = ("model.safetensors", "config.json", "tokenizer.json", "processor_config.json",
                "tokenizer_config.json", "generation_config.json", "chat_template.jinja", "preprocessor_config.json")
    if not all((base / f).is_file() for f in required):
        raise RuntimeError("未找到完整的 MiniCPM-OCR 1.0 权重，请使用包含 models 和 runtime 的完整包。")
    if not executable.is_file() or not WORKER.is_file():
        raise RuntimeError("未找到 MiniCPM 运行环境，请重新解压完整包。")
    return executable, base


def _stop():
    global _process
    if _process:
        if _process.poll() is None:
            _process.kill()
        _process.wait()
        _process.stdin.close()
        _process.stdout.close()
        _process = None


def _expire():
    with _lock:
        if threading.current_thread() is _idle:
            _stop()


atexit.register(_stop)


def request(image="", test=False, mode=None):
    from core import storage
    mode = mode or storage.get_settings().get("minicpm_device", "auto")
    if mode not in ("auto", "mps", "cpu"):
        raise ValueError("无效的 MiniCPM 设备选项")
    global _process, _idle, _current_mode
    with _lock:
        if _idle:
            _idle.cancel()
            _idle = None
        executable, base = locate()
        if _process is None or _process.poll() is not None or _current_mode != mode:
            _stop()
            _current_mode = mode
            _process = subprocess.Popen(
                [str(executable), "-I", "-B", str(WORKER), str(base), mode],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        timer = threading.Timer(900, _process.kill)
        timer.daemon = True
        timer.start()
        try:
            _process.stdin.write((json.dumps({"image": image, "test": test, "mode": mode}) + "\n").encode())
            _process.stdin.flush()
            result = json.loads(_process.stdout.readline())
        except (OSError, ValueError) as exc:
            _stop()
            raise RuntimeError("本地识别进程退出或超时，请检查内存及完整包，或缩小图片后重试。") from exc
        finally:
            timer.cancel()
        _idle = threading.Timer(300, _expire)
        _idle.daemon = True
        _idle.start()
        if result.get("error"):
            raise RuntimeError("MiniCPM 本地识别失败：" + result["error"])
        return result


def extract(image):
    result = request(image)
    text = result["text"]
    return {"device": result["device"], "reason": result["reason"], "summary": "", "detected_language": "", "segments": [
        {"id": "page_1", "original": text, "translation": "", "note": "", "ocr_blocks": []}]}
