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


def check_for_updates() -> None:
    """Offer a safe fast-forward before inspecting or installing the venv."""
    if shutil.which("git") is None:
        return

    def git(*args: str, timeout: int = 20) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )

    try:
        if git("rev-parse", "--is-inside-work-tree").stdout.strip() != "true":
            return
        if not git("remote", "get-url", "origin").stdout.strip():
            return
    except (OSError, subprocess.TimeoutExpired):
        return

    print("Checking for project updates...")
    env = os.environ.copy()
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=8"})
    try:
        fetched = subprocess.run(
            ["git", "-c", "credential.interactive=never", "fetch", "--quiet", "origin"],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        print("Could not check for updates right now; continuing with the current version.")
        return
    if fetched.returncode:
        print("Could not reach the project remote; continuing with the current version.")
        return

    try:
        upstream = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}").stdout.strip()
        if not upstream:
            branch = git("branch", "--show-current").stdout.strip()
            upstream = f"origin/{branch}" if branch else ""
        if not upstream:
            return
        count = git("rev-list", "--count", f"HEAD..{upstream}").stdout.strip()
        if not count.isdigit() or int(count) == 0:
            return
        if git("status", "--porcelain").stdout.strip():
            print(f"{count} project update(s) are available, but local changes prevent a safe update.")
            return
        latest = git("log", "-1", "--format=%h  %s", upstream).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        print("Could not read the available update; continuing with the current version.")
        return

    print(f"\nPROJECT UPDATE AVAILABLE\n{count} commit(s) available\nLatest: {latest}")
    if not sys.stdin.isatty() or input("Update the project now? [y/N] ").strip().lower() not in ("y", "yes"):
        return
    result = git("-c", "merge.ff=only", "merge", "--quiet", upstream)
    if result.returncode:
        print("Could not safely fast-forward the project. Continuing with the current version.")
        return
    print("Update installed. Restarting with the updated files...")
    os.execv(sys.executable, [sys.executable, str(ROOT / "app" / "run.py"), *sys.argv[1:]])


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

    print("\nLLAMA.CPP DOCKER - FIRST-RUN REQUIREMENTS")
    print("Python: ready. Docker Engine + Compose v2 are required to run the server.")
    print("Internet: needed now for manager packages, and later for images/models. Hugging Face tokens are only needed for gated models.")
    try:
        free_gb = shutil.disk_usage(ROOT).free / (1024 ** 3)
        print(f"Free space on project drive: {free_gb:.1f} GB. Image and model sizes vary; allow several GB before continuing.")
    except OSError:
        print("Could not check free disk space. Ensure the project drive has several GB available.")

    check_for_updates()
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
