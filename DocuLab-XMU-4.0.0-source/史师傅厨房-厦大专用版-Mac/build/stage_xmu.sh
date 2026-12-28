#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
test -x runtime/bin/python3
test -f models/MiniCPM-OCR-1.0/model.safetensors
runtime/bin/python3 -B -I - <<'PY'
from pathlib import Path
import zipfile
name = '史师傅厨房-厦大专用版'
out = Path('分享包') / (name + '_macOS-arm64.zip')
out.parent.mkdir(exist_ok=True)
pending = out.with_suffix('.tmp')
files = [Path(f) for f in ('DocuLab.py', 'LICENSE', 'README.md', 'XMU使用说明.md',
                          '启动_厦大专用版.command', 'core/presets.json')]
for folder, pattern in [('core', '*.py'), ('build', '*'), ('tests', '*'), ('runtime', '*'), ('models', '*'), ('web', '*')]:
    files += sorted(p for p in Path(folder).rglob(pattern) if p.is_file()
                    and p.name != '.DS_Store' and '__pycache__' not in p.parts)
with zipfile.ZipFile(pending, 'w', allowZip64=True) as z:
    for p in files:
        if p.is_symlink() or p.suffix in ('.db', '.key', '.pyc', '.sqlite', '.sqlite3', '.log'):
            raise ValueError(p)
        z.write(p, name + '/' + p.as_posix(), compress_type=zipfile.ZIP_STORED if p.suffix == '.safetensors' else zipfile.ZIP_DEFLATED, compresslevel=1)
with zipfile.ZipFile(pending) as z:
    bad = z.testzip()
    if bad:
        raise ValueError(bad)
pending.replace(out)
print(out, len(files), out.stat().st_size)
PY
