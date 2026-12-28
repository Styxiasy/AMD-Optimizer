"""Small Steam library scanner used by the Games view."""
from __future__ import annotations

import os
import re
from pathlib import Path

VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"', re.IGNORECASE)
ACF_NAME_RE = re.compile(r'"name"\s+"([^"]+)"', re.IGNORECASE)
ACF_DIR_RE = re.compile(r'"installdir"\s+"([^"]+)"', re.IGNORECASE)
ACF_APPID_RE = re.compile(r'"appid"\s+"(\d+)"', re.IGNORECASE)

EXE_SKIP_WORDS = (
    "unins",
    "vcredist",
    "dxsetup",
    "dxwebsetup",
    "redist",
    "setup",
    "install",
    "crash",
    "report",
    "handler",
    "cleanup",
    "updater",
    "update",
    "launcher_installer",
    "easyanticheat",
    "eac_",
    "battleye",
    "beservice",
)
EXE_SKIP_DIRS = {
    "__installer",
    "redist",
    "redistributable",
    "support",
    "vcredist",
    "directx",
    "_commonredist",
    "easyanticheat",
    "battleye",
    "installers",
}


def _steam_roots():
    roots = []
    env = os.environ
    if env.get("STEAM_PATH"):
        roots.append(Path(env["STEAM_PATH"]))
    for key in ("PROGRAMFILES(X86)", "PROGRAMFILES"):
        value = env.get(key)
        if value:
            roots.append(Path(value) / "Steam")
    home = Path.home()
    roots.extend(
        [
            home / ".steam" / "steam",
            home / ".local" / "share" / "Steam",
            home / "Library" / "Application Support" / "Steam",
        ]
    )
    seen = []
    for root in roots:
        try:
            resolved = root.resolve()
        except Exception:
            resolved = root
        if resolved not in seen and root.exists():
            seen.append(resolved)
    return seen


def _unescape_vdf(value):
    return value.replace("\\\\", "\\")


def find_libraries():
    libraries = []
    seen = set()
    for root in _steam_roots():
        candidates = [root / "steamapps"]
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            try:
                text = vdf.read_text(encoding="utf-8", errors="ignore")
                for match in VDF_PATH_RE.finditer(text):
                    lib = Path(_unescape_vdf(match.group(1))) / "steamapps"
                    candidates.append(lib)
            except OSError:
                pass
        for steamapps in candidates:
            try:
                key = str(steamapps.resolve()).lower()
            except Exception:
                key = str(steamapps).lower()
            if key not in seen and steamapps.is_dir():
                seen.add(key)
                libraries.append(steamapps)
    return libraries


def _pick_executable(install_dir, game_name):
    if not install_dir.is_dir():
        return None
    install_words = [w for w in re.split(r"[^a-z0-9]+", game_name.lower()) if len(w) > 2]
    found = []
    base_depth = len(install_dir.parts)
    for current, dirs, files in os.walk(install_dir):
        current_path = Path(current)
        depth = len(current_path.parts) - base_depth
        dirs[:] = [
            d
            for d in dirs
            if d.lower() not in EXE_SKIP_DIRS and "redist" not in d.lower()
        ]
        if depth > 3:
            dirs[:] = []
            continue
        for filename in files:
            if not filename.lower().endswith(".exe"):
                continue
            lowered = filename.lower()
            if any(word in lowered for word in EXE_SKIP_WORDS):
                continue
            path = current_path / filename
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            if size < 200_000:
                continue
            name_words = set(re.split(r"[^a-z0-9]+", path.stem.lower()))
            overlap = len(name_words.intersection(install_words))
            score = overlap * 5_000_000 - depth * 750_000 + min(size, 500_000_000) // 50
            found.append((score, size, path))
    if not found:
        return None
    found.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return found[0][2]


def scan_steam():
    """Return a list of game dicts found in installed Steam libraries."""
    games = []
    seen_paths = set()
    for steamapps in find_libraries():
        for manifest in sorted(steamapps.glob("appmanifest_*.acf")):
            try:
                text = manifest.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            name_match = ACF_NAME_RE.search(text)
            dir_match = ACF_DIR_RE.search(text)
            if not name_match or not dir_match:
                continue
            appid_match = ACF_APPID_RE.search(text)
            name = _unescape_vdf(name_match.group(1)).strip()
            install_name = _unescape_vdf(dir_match.group(1)).strip()
            install_dir = steamapps / "common" / install_name
            exe = _pick_executable(install_dir, name)
            if exe is None:
                continue
            key = str(exe).lower()
            if key in seen_paths:
                continue
            seen_paths.add(key)
            games.append(
                {
                    "name": name,
                    "path": str(exe),
                    "args": "",
                    "steam_appid": appid_match.group(1) if appid_match else None,
                }
            )
    return games
