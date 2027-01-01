"""Private, versioned Windows dependencies. Imported only for local OCR."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / "runtime/python.exe"
CACHE = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "DocuLab-XMU/ocr"
WHEELS = ROOT / "wheels"
COMMON = ["transformers==5.27.1", "pillow>=11,<14", "numpy>=2.3,<3"]
TORCH = {
    "cpu": ["torch==2.15.0", "torchvision==0.29.2"],
    "cuda": ["torch==2.14.1+cu130", "torchvision==0.29.1+cu130"],
}
PYPI = "https://pypi.org/simple"
CUDA = "https://download.pytorch.org/whl/cu130"


def pip(action, *args):
    # Keep pip away from system Python, user site, and the OCR pipe.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    cmd = [str(PYTHON), "-I", "-B", "-X", "utf8", "-m", "pip", "--isolated",
           "--disable-pip-version-check", "--no-input", action, "--only-binary=:all:",
           "--timeout", "60", "--retries", "3", *map(str, args)]
    try:
        subprocess.run(cmd, check=True, env=env, stdin=subprocess.DEVNULL, stdout=sys.stderr,
                       stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError:
        raise RuntimeError("准备 MiniCPM 组件失败。请查看终端提示，检查网络、磁盘空间或离线包完整性后重试。") from None


def download(directory, flavor):
    if flavor == "cuda":
        # Use the PyTorch index exclusively for the two CUDA builds.
        pip("download", "--dest", directory, "--no-deps", "--index-url", CUDA, *TORCH[flavor])
    pip("download", "--dest", directory, "--find-links", directory,
        "--index-url", PYPI, *TORCH[flavor], *COMMON)


def install(directory, target, flavor):
    pip("install", "--no-index", "--find-links", directory, "--no-compile",
        "--target", target, *TORCH[flavor], *COMMON)
    check = ("import sys; sys.path.insert(0,sys.argv[1]); import torch,torchvision,PIL;"
             "from transformers import AutoProcessor,MiniCPMOcrForConditionalGeneration; "
             "print('PyTorch',torch.__version__)")
    result = subprocess.run([str(PYTHON), "-I", "-B", "-X", "utf8", "-c", check, str(target)],
                            stdin=subprocess.DEVNULL, stdout=sys.stderr, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError("MiniCPM 组件加载失败。请查看终端，若缺少 DLL，请安装 Microsoft Visual C++ x64 运行库后重试。")


def location(flavor):
    key = hashlib.sha256(str(TORCH[flavor] + COMMON).encode()).hexdigest()[:8]
    return CACHE / ("314-" + flavor + "-" + key)


def ready(folder):
    return all((folder / name).is_file() for name in
               (".ready", "torch/__init__.py", "transformers/__init__.py", "PIL/__init__.py"))


def prepare(mode, *, offline=False):
    if mode not in ("auto", "cpu", "cuda"):
        raise ValueError("识别设备无效")
    flavor = "cuda" if mode == "cuda" or (mode == "auto" and ready(location("cuda"))) else "cpu"
    dest = location(flavor)
    if ready(dest):
        return dest
    CACHE.mkdir(parents=True, exist_ok=True)
    print("[厦大专用版] 正在准备 MiniCPM " + flavor.upper() + " 组件，请保留此窗口。", flush=True)
    with tempfile.TemporaryDirectory(dir=CACHE, prefix="tmp-", ignore_cleanup_errors=True) as tmp:
        local = WHEELS / flavor
        if not local.is_dir():
            if offline:
                raise RuntimeError("严格离线模式下无法下载 MiniCPM 组件。请使用离线组件包，或关闭离线模式后再安装。")
            local = Path(tmp) / "w"
            local.mkdir()
            download(local, flavor)
        stage = Path(tmp) / "lib"
        install(local, stage, flavor)
        (stage / ".ready").write_text(flavor, encoding="ascii")
        if dest.exists() and not ready(dest):
            dest.rename(CACHE / ("damaged-" + Path(tmp).name))
        try:
            stage.rename(dest)
        except OSError:
            if not ready(dest):
                raise
    print("[厦大专用版] MiniCPM 组件就绪。", flush=True)
    return dest
