"""Run with a tested Python 3.13 (conda base + OCR venv) on an arm64 Mac."""
import json
import platform
import shutil
import sys
from importlib.metadata import distribution
from pathlib import Path
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT
RUNTIME = OUT / "runtime"
MODEL = OUT / "models" / "MiniCPM-OCR-1.0"
BASE = Path(sys.base_prefix)
if sys.version_info[:2] != (3, 13) or sys.platform != "darwin" or platform.machine() != "arm64":
    raise SystemExit("需要 Apple Silicon Mac 和 Python 3.13")
if RUNTIME.exists() or MODEL.exists():
    raise SystemExit("请先移走旧版打包目录，避免混入不同版本的文件。")


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    dst.chmod(src.stat().st_mode & 0o755)


# Copy only the interpreter, redistributable library files and notices, never a user environment.
lib_names = ("libbz2.dylib", "libcrypto.3.dylib", "libexpat.1.dylib", "libffi.8.dylib",
             "liblzma.5.dylib", "libmpdec.4.dylib", "libsqlite3.dylib", "libssl.3.dylib", "libz.1.dylib")
for name in lib_names:
    copy(BASE / "lib" / name, RUNTIME / "lib" / name)
copy(BASE / "bin/python3.13", RUNTIME / "bin/python3")
for meta in (BASE / "conda-meta").glob("*.json"):
    pkg = json.loads(meta.read_text())
    if pkg["name"] not in ("python", "bzip2", "openssl", "libexpat", "libffi", "xz", "libmpdec", "sqlite", "libzlib", "zlib", "ca-certificates"):
        continue
    package = BASE / "pkgs" / meta.stem
    licenses = package / "info/licenses"
    if licenses.is_dir():
        shutil.copytree(licenses, RUNTIME / "licenses" / meta.stem)
    if pkg["name"] == "python":
        for f in pkg["files"]:
            path = Path(f)
            if (f.startswith("lib/python3.13/") and not path.name.startswith(("_tkinter.", "_curses.", "_curses_panel.", "readline."))
                    and not set(path.parts).intersection(("site-packages", "__pycache__", "tkinter", "idlelib", "test", "ensurepip"))
                    and path.suffix != ".pyc"):
                copy(BASE / path, RUNTIME / path)
copy(BASE / "ssl/cacert.pem", RUNTIME / "ssl/cacert.pem")
site = RUNTIME / "lib/python3.13/site-packages"
packages = {}


def include(name):
    dist = distribution(name)
    if dist.name in packages:
        return
    packages[dist.name] = dist.version
    for path in dist.files:
        if (path.is_absolute() or ".." in path.parts or "__pycache__" in path.parts
                or path.name in ("direct_url.json", "uv_cache.json", "uv_build.json") or path.suffix == ".pyc"):
            continue
        copy(Path(dist.locate_file(path)), site / path)
    for requirement in dist.requires or []:
        req = Requirement(requirement)
        if not req.marker or req.marker.evaluate():
            include(req.name)


for name in ("torch", "torchvision", "transformers", "pillow", "numpy"):
    include(name)
(RUNTIME / "packages.json").write_text(json.dumps(packages, indent=2))
source = Path(sys.argv[1]).expanduser()
for part in ("model.safetensors", "config.json", "tokenizer.json", "tokenizer_config.json",
             "generation_config.json", "processor_config.json", "preprocessor_config.json",
             "chat_template.jinja", "README.md", "README_zh.md"):
    copy(source / part, MODEL / part)
license_text = next(site.glob("transformers-*.dist-info/licenses/LICENSE")).read_text()
(MODEL / "LICENSE").write_text(license_text[license_text.index("Apache License"):])
print(OUT)
