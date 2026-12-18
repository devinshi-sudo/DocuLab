"""Build an allowlisted Windows x64 release, optionally adding tested CPU wheels."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from core import minicpm
from core import windows_runtime as wr

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "release.json"
BASE = "史师傅厨房-厦大专用版_Windows-x64"
FOLDER = "DocuLab-XMU/"
FIXED = ("LICENSE", "DocuLab.py", "使用说明.txt", "启动_厦大专用版.bat",
         "制作离线分享包.bat", "build_windows.py", "core/presets.json")


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def stage():
    paths = [ROOT / entry for entry in FIXED]
    for folder, glob in [("core", "*.py"), ("tests", "*.py"), ("tests", "*.js"),
                         ("web", "*"), ("models", "*"), ("runtime", "*")]:
        paths.extend(sorted(p for p in (ROOT / folder).rglob(glob) if p.is_file()
                            and "__pycache__" not in p.parts and not p.name.startswith(".")))
    for p in paths:
        if p.is_symlink() or p.suffix.lower() in (".key",".db",".sqlite",".sqlite3",".pyc",".log",".bak"):
            raise ValueError(p)
    manifest = {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def package(output, wheels=None):
    files = json.loads(MANIFEST.read_text(encoding="utf-8"))
    entries = [(ROOT / name, name) for name in files]
    for path, name in entries:
        if (not path.resolve().is_relative_to(ROOT) or path.is_symlink()
                or digest(path) != files[name]):
            raise ValueError("文件已改变，请重新解压原始版后再制作分享包。" + name)
    entries.append((MANIFEST, MANIFEST.name))
    if wheels:
        entries.extend((p, "wheels/cpu/" + p.name) for p in sorted(wheels.glob("*.whl")))
    output.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        pending = Path(tmp) / "pending.zip"
        with zipfile.ZipFile(pending, "w", allowZip64=True) as z:
            for path, name in entries:
                method = zipfile.ZIP_STORED if path.suffix in (".safetensors", ".whl") else zipfile.ZIP_DEFLATED
                z.write(path, FOLDER + name, compress_type=method, compresslevel=1)
        with zipfile.ZipFile(pending) as z:
            bad = z.testzip()
            if bad:
                raise RuntimeError("压缩包校验失败 " + bad)
        if wheels and output.exists():
            raise FileExistsError("同名文件已存在，请将其移走后再运行。")
        pending.replace(output)
    print("已生成并校验", output, len(entries), "files", output.stat().st_size, "bytes")


def offline():
    exe, model = minicpm.locate()
    wr.CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=wr.CACHE, ignore_cleanup_errors=True) as tmp:
        wheels, libs = Path(tmp) / "w", Path(tmp) / "lib"
        wheels.mkdir()
        print("正在下载 Windows x64 版 MiniCPM 的 CPU 组件…", flush=True)
        wr.download(wheels, "cpu")
        wr.install(wheels, libs, "cpu")
        print("正在离线识别测试图…", flush=True)
        run = subprocess.run([str(exe), "-I", "-B", "-X", "utf8", str(minicpm.WORKER),
                              str(model), "cpu", str(libs)], check=True, timeout=900,
                             input=b'{"test":true,"mode":"cpu"}\n', stdout=subprocess.PIPE)
        result = json.loads(run.stdout)
        if "1962" not in result.get("text", "") or result.get("device") != "CPU":
            raise RuntimeError(result.get("error", "CPU 识别自检失败"))
        print("测试通过，正在写入分享包…", flush=True)
        package(ROOT / (BASE + "_离线CPU.zip"), wheels)


if __name__ == "__main__":
    if sys.argv[1:] == ["--stage"] and sys.platform != "win32":
        stage()
        package(ROOT / "分享包" / (BASE + ".zip"))
    elif sys.platform == "win32":
        offline()
    else:
        raise SystemExit("请在 Windows x64 版中双击「制作离线分享包.bat」。")
