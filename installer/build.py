"""Builds what the installers install: JARVIS's files plus its own Python, ready to run.

Run by .github/workflows/installers.yml on GitHub's runners (it needs uv and, on a Mac, hdiutil):

    python installer/build.py windows --version 1.12.0     -> build/stage/ (Inno Setup packs it)
    python installer/build.py mac --version 1.12.0         -> build/JARVIS.app and dist/JARVIS-1.12.0-mac.dmg

What goes in:
  - a private Python 3.12 (python-build-standalone, fetched by uv) with every package from
    requirements-voice.txt (which includes requirements.txt) installed into it;
  - JARVIS's own files, only from an allowlist of files git tracks (jarvis/, claude_page/, persona.md,
    the licence and the requirements);
  - install.json, which tells JARVIS it was installed this way (settings then live in ~/.jarvis).
Never in: settings.cfg, .env or anything like it. The build stops if one turns up.
Standard library only, so it runs on the runner's own Python.
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "build"
DIST = REPO / "dist"
PYTHON = "3.12"
BUNDLE_ID = "io.github.cyclewatchdev.jarvis"

INCLUDE_DIRS = ("jarvis/", "claude_page/")
INCLUDE_FILES = ("persona.md", "LICENSE", "README.md", "SAFETY.md", "requirements.txt", "requirements-voice.txt")
SKIP_PARTS = ("__pycache__",)
SKIP_SUFFIXES = (".pyc", ".pyo", ".mac.html", ".log", ".db")


def forbidden(path: str) -> bool:
    """Private settings: never packed, whatever they're called."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name == ".env.example":
        return False
    return name.startswith("settings.cfg") or name == ".env" or name.startswith(".env.")


def app_files(listing: list[str]) -> list[str]:
    """The tracked files that belong in the app (and none of the private ones)."""
    out = []
    for f in listing:
        f = f.strip().replace("\\", "/")
        if not f or forbidden(f):
            continue
        if any(p in f.split("/") for p in SKIP_PARTS) or f.endswith(SKIP_SUFFIXES):
            continue
        if f.startswith(INCLUDE_DIRS) or f in INCLUDE_FILES:
            out.append(f)
    return sorted(out)


def tracked_files() -> list[str]:
    r = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


def check_clean(stage: Path) -> None:
    """Stops the build if anything private got in."""
    bad = [str(p.relative_to(stage)) for p in stage.rglob("*") if forbidden(p.name)
           and "runtime" not in p.relative_to(stage).parts[:1]]
    if bad:
        raise SystemExit(f"Refusing to build: private settings files found: {bad}")


def version_from_source() -> str:
    text = (REPO / "jarvis" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)


def clean_version(v: str) -> str:
    """'v1.12.0' or 'refs/tags/v1.12.0' -> '1.12.0'. Must be plain numbers (the installers' names)."""
    v = v.strip().removeprefix("refs/tags/").removeprefix("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+", v):
        raise SystemExit(f"Not a version like 1.12.0: {v!r}")
    return v


def marker(version: str, plat: str) -> dict:
    return {"kind": "installer", "version": version, "platform": plat}


def info_plist(version: str) -> dict:
    """The Mac app's Info.plist. The usage lines are what macOS shows when it asks for permission;
    without them macOS would stop JARVIS the moment it opens the microphone or camera."""
    return {
        "CFBundleName": "JARVIS",
        "CFBundleDisplayName": "JARVIS",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleVersion": version,
        "CFBundleShortVersionString": version,
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "JARVIS",
        "CFBundleIconFile": "JARVIS.icns",
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "JARVIS listens for \"Hey Jarvis\" and what you ask it.",
        "NSCameraUsageDescription": "JARVIS uses the camera only when you switch on Camera or Gestures in its Settings.",
        "NSAppleEventsUsageDescription": "JARVIS sends texts through Messages and controls apps when you ask it to.",
        "NSContactsUsageDescription": "JARVIS copies names and numbers from Contacts when you press Import from Contacts.",
    }


MAC_LAUNCHER = """#!/bin/bash
# Starts JARVIS from inside JARVIS.app with the app's own Python (installer/build.py made this).
cd "$(dirname "$0")/../Resources" || exit 1
exec ./runtime/bin/python3 -m jarvis voice
"""


def run(cmd: list, **kw) -> None:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def uv() -> str:
    exe = shutil.which("uv")
    if not exe:
        raise SystemExit("uv is needed (pip install uv).")
    return exe


def make_runtime(dest: Path, plat: str) -> Path:
    """A private Python 3.12 in dest, from uv's standalone builds. Returns its python."""
    pythons = BUILD / "pythons"
    env = dict(os.environ, UV_PYTHON_INSTALL_DIR=str(pythons), UV_PYTHON_PREFERENCE="only-managed")
    run([uv(), "python", "install", PYTHON], env=env)
    found = subprocess.run([uv(), "python", "find", PYTHON], env=env,
                           capture_output=True, text=True, check=True).stdout.strip()
    home = Path(found).parent if plat == "windows" else Path(found).parent.parent
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(home, dest, symlinks=True)
    py = dest / "python.exe" if plat == "windows" else dest / "bin" / "python3"
    run([uv(), "pip", "install", "--python", py, "--break-system-packages", "--link-mode", "copy",
         "--compile-bytecode", "-r", REPO / "requirements-voice.txt"])
    return py


def copy_app(stage: Path, version: str, plat: str) -> None:
    for f in app_files(tracked_files()):
        dst = stage / f
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / f, dst)
    (stage / "install.json").write_text(json.dumps(marker(version, plat), indent=1), encoding="utf-8")


def windows(version: str) -> Path:
    stage = BUILD / "stage"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    copy_app(stage, version, "windows")
    py = make_runtime(stage / "runtime", "windows")
    run([py, "-m", "compileall", "-q", stage / "jarvis"])
    run([py, "-c", "import jarvis, webview, faster_whisper, openwakeword, claude_agent_sdk; print('imports ok')"],
        cwd=stage)
    check_clean(stage)
    return stage


def mac(version: str) -> Path:
    app = BUILD / "JARVIS.app"
    if app.exists():
        shutil.rmtree(app)
    res = app / "Contents" / "Resources"
    res.mkdir(parents=True)
    copy_app(res, version, "mac")
    py = make_runtime(res / "runtime", "mac")
    macos = app / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    (macos / "JARVIS").write_text(MAC_LAUNCHER, encoding="utf-8", newline="\n")
    (macos / "JARVIS").chmod(0o755)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info_plist(version)))
    # The Mac pages are copies with a looser script rule (jarvis/app/__init__.py: page). The app can't
    # write inside itself once installed, so they're made now.
    run([py, "-c", "from jarvis.app import page, WEB\n"
                   "[page(p.name) for p in WEB.glob('*.html') if not p.name.endswith('.mac.html')]"], cwd=res)
    run([py, "-c", "from PIL import Image; Image.open('claude_page/jarvis-icon-512.png').save("
                   "'JARVIS.icns', sizes=[(512, 512), (256, 256), (128, 128), (32, 32), (16, 16)])"], cwd=res)
    run([py, "-m", "compileall", "-q", res / "jarvis"])
    run([py, "-c", "import jarvis, webview, faster_whisper, openwakeword, claude_agent_sdk, AppKit, Quartz; "
                   "print('imports ok')"], cwd=res)
    check_clean(res)
    return app


def dmg(app: Path, version: str) -> Path:
    """A disk image with JARVIS.app, a shortcut to Applications, and the first-launch steps."""
    root = BUILD / "dmg"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    run(["ditto", app, root / app.name])
    os.symlink("/Applications", root / "Applications")
    shutil.copy2(REPO / "installer" / "mac" / "FIRST LAUNCH.txt", root / "FIRST LAUNCH.txt")
    DIST.mkdir(exist_ok=True)
    out = DIST / f"JARVIS-{version}-mac.dmg"
    out.unlink(missing_ok=True)
    run(["hdiutil", "create", "-volname", f"JARVIS {version}", "-srcfolder", root, "-ov", "-format", "UDZO", out])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("platform", choices=["windows", "mac", "list"])
    ap.add_argument("--version", default="", help="like 1.12.0 or v1.12.0 (default: jarvis/__init__.py)")
    args = ap.parse_args(argv)
    version = clean_version(args.version or version_from_source())
    if args.platform == "list":                      # what would go in (for checking by hand)
        print("\n".join(app_files(tracked_files())))
        return 0
    if args.platform == "windows":
        print(f"Staged in {windows(version)}")
    else:
        app = mac(version)
        if sys.platform == "darwin":
            try:                                     # ad-hoc: no certificate, nothing bought
                run(["codesign", "--force", "--deep", "--sign", "-", app])
            except subprocess.CalledProcessError:
                print("::warning::Ad-hoc signing didn't work; the app is left unsigned.")
            print(f"Built {dmg(app, version)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
