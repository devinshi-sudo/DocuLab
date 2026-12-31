# -*- mode: python ; coding: utf-8 -*-
import os
import re
import sys
from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()
ROOT_DIR = SPEC_DIR.parent

# Read APP_VERSION dynamically from core/server.py
srv_text = (ROOT_DIR / "core" / "server.py").read_text(encoding="utf-8")
m_ver = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', srv_text)
APP_VER = m_ver.group(1) if m_ver else "4.0.1"

a = Analysis(
    [str(ROOT_DIR / "DocuLab.py")],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=[
        (str(ROOT_DIR / "web"), "web"),
        (str(ROOT_DIR / "core" / "presets.json"), "core"),
    ],
    hiddenimports=[
        "core",
        "core.storage",
        "core.server",
        "core.llm_client",
        "core.obsidian_exporter",
        "core.citation_formatter",
        "core.updater",
        "core.manuscripts",
        "core.docx_exporter",
        "core.logging_utils",
        "core.routes",
        "core.routes.system_ops",
        "core.routes.revisions",
        "core.routes.citation_audit",
        "core.routes.tasks",
        "core.validators",
        "core.backup_crypto",
        "core.offline_ocr",
        "core.task_queue",
        "core.bib_importers",
        "core.routes.bib_import",
        "http.server",
        "sqlite3",
        "ssl",
        "urllib.request",
        "urllib.error",
        "urllib.parse",
        "mimetypes",
        "gzip",
        "zipfile",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "PIL", "scipy", "pytest", "unittest"],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

icon_file = str(ROOT_DIR / "assets" / ("AppIcon.icns" if sys.platform == "darwin" else "doculab.ico"))

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DocuLab",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=icon_file,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="DocuLab",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="史师傅厨房.app",
        icon=str(ROOT_DIR / "assets" / "AppIcon.icns"),
        bundle_identifier="com.devinshi.doculab",
        info_plist={
            "CFBundleName": "史师傅厨房",
            "CFBundleDisplayName": "史师傅厨房",
            "CFBundleShortVersionString": APP_VER,
            "CFBundleVersion": APP_VER,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "LSUIElement": True,
            "NSDocumentsFolderUsageDescription": "史师傅厨房需要读写「文稿/DocuLab_Data」文件夹，用于安全保存您的历史文献数据库与扫描原件。",
        },
    )
