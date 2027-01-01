# PyInstaller spec for PulseTune (Windows x64, single file).
# Build on Windows:  py -m PyInstaller --noconfirm --clean PulseTune.spec
# Output: dist\PulseTune.exe
from pathlib import Path

ROOT = Path(SPECPATH)
ICON = ROOT / "packaging" / "pulsetune.ico"
VERSION_FILE = ROOT / "packaging" / "version_info.txt"

datas = [(str(ROOT / "web"), "web")]
binaries = []
hiddenimports = ["native", "PySide6.QtOpenGLWidgets", "PySide6.QtOpenGL"]

# Bundle the official AMD ADLX wheel when it is installed in the build Python.
try:
    from PyInstaller.utils.hooks import collect_all

    adlx_datas, adlx_binaries, adlx_hiddenimports = collect_all("adlx")
    datas += adlx_datas
    binaries += adlx_binaries
    hiddenimports += adlx_hiddenimports
except Exception:
    pass

# Bundle the PySide6 native desktop UI. PyInstaller ships hooks for PySide6
# (Qt plugins, translations, Qt libraries) via collect_all so the standalone
# exe contains the full Qt stack and does not need Qt installed on the target.
try:
    pyside_datas, pyside_binaries, pyside_hiddenimports = collect_all("PySide6")
    datas += pyside_datas
    binaries += pyside_binaries
    hiddenimports += pyside_hiddenimports
except Exception:
    pass

a = Analysis(
    ["app.py"],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="PulseTune",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON) if ICON.is_file() else None,
    version=str(VERSION_FILE) if VERSION_FILE.is_file() else None,
)
