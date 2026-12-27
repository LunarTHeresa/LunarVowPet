"""Automated PyInstaller packager producing Portable ZIP and Standalone One-File EXE."""

from __future__ import annotations

import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import zipfile
from typing import List, Tuple

from core.version import APP_VERSION

ROOT = pathlib.Path(__file__).resolve().parent
VERSION = APP_VERSION
APP_NAME = "LunarVowPet"
ONEFILE_NAME = f"LunarVowPet-Windows-x64-{VERSION}"
PORTABLE_ZIP_NAME = f"LunarVowPet-Windows-x64-{VERSION}-portable.zip"
ICON_PATH = ROOT / "assets" / "lunar_vow.ico"

RUNTIME_SPRITE_FILES: Tuple[str, ...] = (
    "idle.png",
    "happy.png",
    "shy.png",
    "yandere.png",
    "pout.png",
    "sleepy.png",
    "pat.png",
    "drag.png",
    "eat.png",
    "sit.png",
    "cheer.png",
    "blink.png",
    "talk.png",
    "pose_anchors.json",
)

HIDDEN_IMPORTS: Tuple[str, ...] = (
    "win32gui",
    "win32process",
    "win32con",
    "win32api",
    "pywintypes",
    "sounddevice",
    "soundfile",
    "edge_tts",
    "httpx",
    "ui.drawer",
    "ui.persona_dialog",
    "ui.minigame_dialog",
    "ui.badminton_game",
    "ui.ball_window",
    "ui.radial_menu",
    "services.http_lite",
    "services.input_monitor",
    "services.audio_react_service",
    "engine.desk_renderer",
    "engine.homu_rig",
)

EXCLUDE_MODULES: Tuple[str, ...] = (
    "torch",
    "torchvision",
    "torchaudio",
    "scipy",
    "matplotlib",
    "pandas",
    "sklearn",
    "cv2",
    "IPython",
    "jupyter",
    "notebook",
    "tkinter",
    "pytest",
    "sympy",
    "bokeh",
    "dask",
    "numba",
    "lxml",
    "sqlalchemy",
    "librosa",
    "qwen_tts",
    "modelscope",
    "transformers",
    "PyQt5",
    "PySide6",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.QtMultimedia",
    "PyQt6.QtMultimediaWidgets",
    "PyQt6.QtQml",
    "PyQt6.QtQuick",
    "PyQt6.QtSql",
    "PyQt6.Qt3DCore",
    "PyQt6.QtBluetooth",
    "PyQt6.QtDesigner",
    "PyQt6.QtHelp",
    "PyQt6.QtLocation",
    "PyQt6.QtNfc",
    "PyQt6.QtOpenGL",
    "PyQt6.QtOpenGLWidgets",
    "PyQt6.QtPositioning",
    "PyQt6.QtPrintSupport",
    "PyQt6.QtRemoteObjects",
    "PyQt6.QtSensors",
    "PyQt6.QtSerialPort",
    "PyQt6.QtSpatialAudio",
    "PyQt6.QtSvg",
    "PyQt6.QtSvgWidgets",
    "PyQt6.QtTest",
    "PyQt6.QtTextToSpeech",
    "PyQt6.QtWebChannel",
    "PyQt6.QtWebSockets",
    "PyQt6.QtXml",
    "services.gpu_tts_worker",
)


def _runtime_data_pairs() -> List[Tuple[pathlib.Path, str]]:
    pairs: List[Tuple[pathlib.Path, str]] = [
        (ICON_PATH, "assets"),
        (ROOT / "assets" / "accessories" / "homu_plush.png", "assets/accessories"),
        (ROOT / "assets" / "accessories" / "gothic_umbrella.png", "assets/accessories"),
        (ROOT / "assets" / "accessories" / "gothic_umbrella_front.png", "assets/accessories"),
        (ROOT / "assets" / "accessories" / "gothic_umbrella_back.png", "assets/accessories"),
        (ROOT / "assets" / "rig", "assets/rig"),
        (ROOT / "assets" / "desk", "assets/desk"),
        (ROOT / "assets" / "homu", "assets/homu"),
        (ROOT / "assets" / "voice" / "manifest.json", "assets/voice"),
        (ROOT / "assets" / "voice" / "lines", "assets/voice/lines"),
    ]
    for fn in RUNTIME_SPRITE_FILES:
        pairs.append((ROOT / "assets" / "sprites" / fn, "assets/sprites"))

    for src, _dst in pairs:
        if not src.exists():
            raise FileNotFoundError(f"Missing required runtime asset: {src}")
    return pairs


def _common_pyinstaller_args(name: str, mode_flag: str) -> List[str]:
    sep = ";" if os.name == "nt" else ":"
    args: List[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--windowed",
        "--noconfirm",
        "--clean",
        mode_flag,
        "--name",
        name,
        "--icon",
        str(ICON_PATH),
        "--distpath",
        str(ROOT / "dist"),
        "--workpath",
        str(ROOT / "build" / name),
        "--specpath",
        str(ROOT / "build"),
        "--collect-all",
        "_sounddevice_data",
        "--collect-all",
        "_soundfile_data",
        "--collect-data",
        "certifi",
    ]
    for src, dst in _runtime_data_pairs():
        args.extend(["--add-data", f"{src}{sep}{dst}"])
    for mod in HIDDEN_IMPORTS:
        args.extend(["--hidden-import", mod])
    for mod in EXCLUDE_MODULES:
        args.extend(["--exclude-module", mod])
    args.append(str(ROOT / "app.py"))
    return args


def _sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _zip_directory(src_dir: pathlib.Path, out_zip: pathlib.Path) -> None:
    if out_zip.exists():
        out_zip.unlink()
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(src_dir.rglob("*")):
            if item.is_file():
                arc = pathlib.Path(src_dir.name) / item.relative_to(src_dir)
                zf.write(item, arc.as_posix())


def main() -> int:
    os.chdir(ROOT)
    dist_dir = ROOT / "dist"
    build_dir = ROOT / "build"
    shutil.rmtree(dist_dir / APP_NAME, ignore_errors=True)
    shutil.rmtree(build_dir, ignore_errors=True)

    # 1. Portable Directory Build (--onedir) -> zipped cleanly with top-level LunarVowPet/ folder
    print("=== Building Portable (--onedir) ===")
    subprocess.run(_common_pyinstaller_args(APP_NAME, "--onedir"), check=True)
    portable_dir = dist_dir / APP_NAME
    internal_dir = portable_dir / "_internal"
    if internal_dir.exists():
        top_files = sorted((f for f in internal_dir.rglob("*") if f.is_file()), key=lambda p: p.stat().st_size, reverse=True)[:10]
        print("=== Top 10 largest files in _internal/ ===")
        for tf in top_files:
            print(f"  {tf.name}: {tf.stat().st_size / (1024 * 1024):.2f} MB")
    portable_zip = dist_dir / PORTABLE_ZIP_NAME
    _zip_directory(portable_dir, portable_zip)

    # 2. Standalone Single-File EXE (--onefile)
    print("=== Building Standalone (--onefile) ===")
    subprocess.run(_common_pyinstaller_args(ONEFILE_NAME, "--onefile"), check=True)
    onefile_exe = dist_dir / f"{ONEFILE_NAME}.exe"

    print("\n=== BUILD ARTIFACTS READY ===")
    for artifact in (onefile_exe, portable_zip):
        size_mb = artifact.stat().st_size / (1024 * 1024)
        digest = _sha256(artifact)
        print(f"{artifact.name}: {size_mb:.2f} MB | SHA256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
