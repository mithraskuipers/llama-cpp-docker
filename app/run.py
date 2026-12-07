#!/usr/bin/env python3
"""Create the project virtual environment and start the cross-platform manager."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
import venv
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
VENV_REMOVAL_PENDING = ROOT / ".venv-removal.pending"


def fail(message: str) -> int:
    print(f"\nSetup error: {message}", file=sys.stderr)
    return 1


def environment_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def wait_for_previous_reset() -> None:
    if not VENV_REMOVAL_PENDING.exists():
        return
    print("Finishing the previous reset before starting the manager...")
    deadline = time.monotonic() + 120
    last_notice = time.monotonic()
    while VENV_REMOVAL_PENDING.exists() and time.monotonic() < deadline:
        time.sleep(0.5)
        if time.monotonic() - last_notice >= 10:
            print("The old Python environment is still being removed...")
            last_notice = time.monotonic()
    if VENV_REMOVAL_PENDING.exists():
        print("The old environment did not finish removing; repairing it automatically...")


def remove_incomplete_environment() -> None:
    def repair_and_retry(function, raw_path, _error) -> None:
        try:
            os.chmod(raw_path, 0o777)
        except OSError:
            pass
        function(raw_path)

    if not VENV.exists() and not VENV.is_symlink():
        return
    if VENV.is_symlink() or not VENV.is_dir():
        VENV.unlink(missing_ok=True)
        return
    deadline = time.monotonic() + 60
    while True:
        try:
            if not VENV.exists():
                return
            for child in VENV.rglob("*"):
                try:
                    os.chmod(child, 0o777)
                except OSError:
                    pass
            shutil.rmtree(VENV, onerror=repair_and_retry)
            return
        except FileNotFoundError:
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.5)


def environment_is_usable(python: Path) -> bool:
    if not python.is_file() or not (VENV / "pyvenv.cfg").is_file():
        return False
    try:
        result = subprocess.run(
            [str(python), "-m", "pip", "--version"],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0


def main() -> int:
    if sys.version_info < (3, 10):
        return fail("Python 3.10 or later is required. Install it from https://www.python.org/downloads/ and try again.")

    python = environment_python()
    try:
        wait_for_previous_reset()
        environment_ready = environment_is_usable(python)
        if not environment_ready:
            if VENV.exists() or VENV.is_symlink():
                print("Repairing the incomplete Python environment (.venv)...")
                remove_incomplete_environment()
            print("Setting up the private Python environment (.venv)...")
            venv.EnvBuilder(with_pip=True, clear=True).create(VENV)
            python = environment_python()
        VENV_REMOVAL_PENDING.unlink(missing_ok=True)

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
                        return fail("Could not prepare pip in the rebuilt .venv. Check that Python's ensurepip module is available.")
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
