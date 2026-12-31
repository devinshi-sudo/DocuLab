"""Local offline OCR fallback engines (macOS Apple Vision + cross-platform Tesseract).

Zero third-party Python dependencies; never makes outbound network requests.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

_APPLE_VISION_SWIFT = r'''
import Foundation
import Vision
import AppKit

let args = CommandLine.arguments
guard args.count >= 2 else {
    fputs("Usage: vision_ocr <image_path>\n", stderr)
    exit(2)
}
let path = args[1]
guard let nsImage = NSImage(contentsOfFile: path),
      let cgImage = nsImage.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    fputs("Failed to load image\n", stderr)
    exit(3)
}
let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.usesLanguageCorrection = true
if #available(macOS 13.0, *) {
    req.automaticallyDetectsLanguage = true
} else {
    req.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US", "ja-JP"]
}
let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
do {
    try handler.perform([req])
    let lines = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    print(lines.joined(separator: "\n"))
} catch {
    fputs("Vision OCR error: \(error)\n", stderr)
    exit(4)
}
'''


def _subprocess_kwargs() -> Dict[str, Any]:
    kw: Dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if sys.platform == "win32":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return kw


def detect_offline_ocr_engines() -> Dict[str, Any]:
    """Detect available local offline OCR engines on this machine."""
    tesseract_bin = shutil.which("tesseract") or ""
    tesseract_ok = bool(tesseract_bin)
    tesseract_langs = []
    if tesseract_ok:
        try:
            proc = subprocess.run([tesseract_bin, "--list-langs"], timeout=3, **_subprocess_kwargs())
            if proc.returncode == 0:
                tesseract_langs = [
                    ln.strip()
                    for ln in proc.stdout.splitlines()[1:]
                    if ln.strip()
                ]
        except Exception:
            pass

    swift_bin = shutil.which("swift") or ("/usr/bin/swift" if os.path.exists("/usr/bin/swift") else "")
    apple_vision_ok = sys.platform == "darwin" and bool(swift_bin)

    preferred = ""
    if apple_vision_ok:
        preferred = "apple_vision"
    elif tesseract_ok:
        preferred = "tesseract"

    return {
        "available": bool(preferred),
        "preferred": preferred,
        "engines": {
            "apple_vision": {
                "available": apple_vision_ok,
                "label": "macOS 原生 Apple Vision OCR",
                "binary": swift_bin if apple_vision_ok else "",
            },
            "tesseract": {
                "available": tesseract_ok,
                "label": "本地 Tesseract OCR",
                "binary": tesseract_bin,
                "langs": tesseract_langs[:20],
            },
        },
    }


def run_offline_ocr(image_path: Path, engine: str = "auto", lang: str = "auto") -> Dict[str, Any]:
    """Run local offline OCR on an image file without any network call."""
    if not image_path.exists():
        raise FileNotFoundError(f"找不到待识别图片：{image_path.name}")

    info = detect_offline_ocr_engines()
    chosen = info["preferred"] if engine in ("", "auto") else engine
    if not chosen or not info["engines"].get(chosen, {}).get("available"):
        raise RuntimeError(
            "本机未检测到可用的离线 OCR 引擎。macOS 可直接启用系统原生 Apple Vision（需命令行工具），"
            "Windows/Linux 可安装开源 Tesseract OCR（tesseract-ocr）并加入 PATH。"
        )

    t0 = time.monotonic()
    if chosen == "apple_vision":
        swift_bin = info["engines"]["apple_vision"]["binary"]
        with tempfile.NamedTemporaryFile("w", suffix=".swift", delete=False, encoding="utf-8") as sf:
            sf.write(_APPLE_VISION_SWIFT)
            script_path = sf.name
        try:
            proc = subprocess.run([swift_bin, script_path, str(image_path)], timeout=45, **_subprocess_kwargs())
        finally:
            try:
                os.unlink(script_path)
            except OSError:
                pass
        if proc.returncode != 0:
            raise RuntimeError(f"Apple Vision OCR 执行失败：{(proc.stderr or proc.stdout).strip()[:240]}")
        text = proc.stdout.strip()
    elif chosen == "tesseract":
        tess_bin = info["engines"]["tesseract"]["binary"]
        avail_langs = set(info["engines"]["tesseract"].get("langs") or [])
        if lang in ("", "auto"):
            chosen_langs = [l for l in ("chi_sim", "chi_tra", "eng") if l in avail_langs]
            lang_arg = "+".join(chosen_langs) if chosen_langs else "eng"
        else:
            lang_arg = lang
        proc = subprocess.run(
            [tess_bin, str(image_path), "stdout", "-l", lang_arg],
            timeout=60,
            **_subprocess_kwargs(),
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Tesseract OCR 执行失败：{(proc.stderr or proc.stdout).strip()[:240]}")
        text = proc.stdout.strip()
    else:
        raise ValueError(f"不支持的离线 OCR 引擎：{chosen}")

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    return {
        "ok": True,
        "engine": chosen,
        "engine_label": info["engines"][chosen]["label"],
        "text": text,
        "elapsed_ms": elapsed_ms,
    }
