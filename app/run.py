#!/usr/bin/env python3
"""Create the project virtual environment and start the cross-platform manager."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import venv
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"


def fail(message: str) -> int:
    print(f"\nSetup error: {message}", file=sys.stderr)
    return 1


def environment_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main() -> int:
    if sys.version_info < (3, 10):
        return fail("Python 3.10 or later is required. Install it from https://www.python.org/downloads/ and try again.")

    python = environment_python()
    try:
        if not python.is_file():
            print("Setting up the private Python environment (.venv)...")
            venv.EnvBuilder(with_pip=True, clear=False).create(VENV)
            python = environment_python()

        if REQUIREMENTS.is_file():
            digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
            marker = VENV / ".requirements.sha256"
            if marker.exists() and marker.read_text(encoding="ascii").strip() != digest:
                marker.unlink()
            if not marker.exists():
                print("Installing Python dependencies into .venv...")
                pip_check = subprocess.run(
                    [str(python), "-m", "pip", "--version"],
                    cwd=ROOT,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
                if pip_check.returncode:
                    print("Preparing the private package installer...")
                    bootstrap = subprocess.run([str(python), "-m", "ensurepip", "--upgrade"], cwd=ROOT)
                    if bootstrap.returncode:
                        return fail("Could not prepare pip in .venv. Recreate the .venv folder and retry.")
                result = subprocess.run(
                    [str(python), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(REQUIREMENTS)],
                    cwd=ROOT,
                )
                if result.returncode:
                    return fail("Python dependency installation failed. Check your internet connection and retry.")
                marker.write_text(digest, encoding="ascii")
    except (OSError, venv.Error) as exc:
        return fail(f"Could not prepare .venv: {exc}")

    try:
        return subprocess.call([str(python), str(ROOT / "app" / "llama_manager.py"), *sys.argv[1:]], cwd=ROOT)
    except OSError as exc:
        return fail(f"Could not start the manager: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
