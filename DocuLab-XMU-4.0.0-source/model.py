"""Fetch or check the exact MiniCPM-OCR files used by this edition."""
from pathlib import Path
import argparse, json, hashlib
root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("directory", type=Path)
parser.add_argument("--download", action="store_true")
args = parser.parse_args()
checks = json.loads((root / "model-sha256.json").read_text(encoding="utf-8"))
if args.download:
    from huggingface_hub import snapshot_download
    snapshot_download(repo_id="openbmb/MiniCPM-OCR-1.0", local_dir=args.directory,
                      allow_patterns=list(checks) + ["README.md","README_zh.md","LICENSE"])
failed = []
for name, expected in checks.items():
    path = args.directory / name
    if not path.is_file():
        failed.append(name)
        print("MISSING", name)
        continue
    with path.open("rb") as f:
        actual = hashlib.file_digest(f,"sha256").hexdigest()
    if actual != expected:
        failed.append(name)
        print("DIFF", name, actual)
    else:
        print("OK", name)
if failed:
    raise SystemExit("Check failed. Verify model version and files.")
