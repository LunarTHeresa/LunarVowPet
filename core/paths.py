"""Frozen-safe runtime resource, executable, and persistent user-data path resolution."""

from __future__ import annotations

import os
import pathlib
import sys

APP_DATA_FOLDER_NAME = "LunarVowDesktopPet"


def is_frozen() -> bool:
    """Return True when running from a PyInstaller-frozen bundle."""
    return bool(getattr(sys, "frozen", False))


def get_resource_root() -> pathlib.Path:
    """Return the root folder containing read-only bundled assets."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return pathlib.Path(getattr(sys, "_MEIPASS")).resolve()
    return pathlib.Path(__file__).resolve().parent.parent


def get_exe_dir() -> pathlib.Path:
    """Return the directory containing the running executable (or project root in source mode)."""
    if is_frozen():
        return pathlib.Path(sys.executable).resolve().parent
    return get_resource_root()


def get_data_dir() -> pathlib.Path:
    """Return persistent writable directory for config.json, state.json, and TTS cache."""
    if not is_frozen():
        return get_resource_root() / "data"
    exe_dir = get_exe_dir()
    if (exe_dir / ".portable").exists() or (exe_dir / "data").is_dir():
        return exe_dir / "data"
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    base = pathlib.Path(local_app) if local_app else (pathlib.Path.home() / "AppData" / "Local")
    return base / APP_DATA_FOLDER_NAME


IS_FROZEN = is_frozen()
RESOURCE_ROOT = get_resource_root()
EXE_DIR = get_exe_dir()
DATA_DIR = get_data_dir()
