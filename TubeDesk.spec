# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir build for 64-bit Windows (source remains usable without mpv)."""
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None
ROOT = os.path.abspath(SPECPATH)
PACKAGE_DIR = os.path.join(ROOT, "packaging")

# Runtime data required by CustomTkinter and yt-dlp's dynamically loaded
# extractor registry. The application itself only accepts YouTube URLs.
datas = []
datas += collect_data_files("customtkinter")
datas += collect_data_files("yt_dlp")
for name in ("logo.png", "icon.ico", "icon_32.png", "icon_64.png", "icon_256.png"):
    source = os.path.join(ROOT, "assets", name)
    if os.path.isfile(source):
        datas.append((source, "assets"))
for name in ("README.md", "THIRD_PARTY_NOTICES.md"):
    source = os.path.join(ROOT, name)
    if os.path.isfile(source):
        datas.append((source, "."))
for source_name in ("DEPENDENCY_SOURCES.txt",):
    source = os.path.join(PACKAGE_DIR, source_name)
    if os.path.isfile(source):
        datas.append((source, "."))
license_dir = os.path.join(ROOT, "licenses")
if os.path.isdir(license_dir):
    for name in os.listdir(license_dir):
        source = os.path.join(license_dir, name)
        if os.path.isfile(source):
            datas.append((source, "licenses"))

binaries = []
missing = []
mpv_runtime_dir = os.path.join(PACKAGE_DIR, "mpv-runtime")
mpv_library_found = False
if os.path.isdir(mpv_runtime_dir):
    for directory, _subdirs, filenames in os.walk(mpv_runtime_dir):
        relative_dir = os.path.relpath(directory, mpv_runtime_dir)
        bundle_dir = os.path.join("mpv-runtime", "" if relative_dir == "." else relative_dir)
        for filename in filenames:
            source = os.path.join(directory, filename)
            if filename.lower() in ("mpv-2.dll", "libmpv-2.dll"):
                mpv_library_found = True
            destination = (os.path.join(bundle_dir, filename)
                           if relative_dir != "." else os.path.join("mpv-runtime", filename))
            if filename.lower().endswith(".dll"):
                binaries.append((source, os.path.dirname(destination)))
            else:
                datas.append((source, os.path.dirname(destination)))
else:
    missing.append("mpv runtime DLL dependencies")
if not mpv_library_found:
    missing.append("mpv-2.dll")

for name in ("ffmpeg.exe", "ffprobe.exe"):
    source = os.path.join(PACKAGE_DIR, name)
    if os.path.isfile(source):
        binaries.append((source, "."))
    else:
        missing.append(name)

if missing:
    message = "Required Windows release dependencies are missing: " + ", ".join(missing)
    if sys.platform == "win32":
        raise SystemExit(message + ". Run scripts/fetch_deps.py packaging before building.")
    print("[spec] " + message + " (allowed for non-Windows source smoke builds)")

hiddenimports = [
    "PIL._tkinter_finder",
    "yt_dlp",
    "mpv",
    "requests",
    "certifi",
]
hiddenimports += collect_submodules("yt_dlp.extractor")
# WinRT uses generated modules for native Windows toast notifications and callback activation.
hiddenimports += collect_submodules("windows_toasts")
hiddenimports += collect_submodules("winrt")

version_file = os.path.join(ROOT, "installer", "version_info.txt")

analysis = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["numpy", "pandas", "matplotlib", "PyQt5", "PyQt6", "PySide2", "PySide6", "wx"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(analysis.pure, analysis.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="TubeDesk",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ROOT, "assets", "icon.ico"),
    version=version_file if sys.platform == "win32" and os.path.isfile(version_file) else None,
    uac_admin=False,
)

coll = COLLECT(
    exe,
    analysis.binaries,
    analysis.zipfiles,
    analysis.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TubeDesk",
)
