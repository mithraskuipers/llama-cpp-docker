#!/usr/bin/env python3
"""Remove llama-cpp-docker resources and its managed OpenCode integration."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable


ROOT = Path(__file__).resolve().parent.parent
LLAMA_IMAGES = (
    "local/llama-cpp:cpu",
    "local/llama-cpp:cuda",
    "local/llama-cpp:cpu-prebuilt",
    "local/llama-cpp:cuda-prebuilt",
    "ghcr.io/ggml-org/llama.cpp:server",
    "ghcr.io/ggml-org/llama.cpp:server-cuda",
)
SEARXNG_IMAGES = ("docker.io/searxng/searxng:latest", "isokoliuk/mcp-searxng:2.11.0")


class Cleanup:
    def __init__(self, output: Callable[[str], None] = print) -> None:
        self.windows = os.name == "nt"
        self.problems: list[str] = []
        self.output = output

    def emit(self, value: str = "") -> None:
        self.output(value)

    def command(self, args: list[str], *, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=False)
        except OSError as exc:
            return subprocess.CompletedProcess(args, 127, "", str(exc))

    def show(self, result: subprocess.CompletedProcess[str]) -> None:
        output = (result.stdout or "").strip()
        error = (result.stderr or "").strip()
        if output:
            self.emit(output)
        if error:
            self.emit(error)

    def powershell(self, script: str, *args: str) -> subprocess.CompletedProcess[str]:
        return self.command(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "docker" / script), *args]
        )

    def wsl_distros(self) -> list[str]:
        if shutil.which("wsl.exe") is None:
            return []
        result = self.command(["wsl.exe", "--list", "--quiet"])
        if result.returncode:
            self.problems.append("Could not enumerate WSL distributions for OpenCode cleanup.")
            self.show(result)
            return []
        distros = []
        for line in result.stdout.replace("\x00", "").splitlines():
            name = line.strip().lstrip("*").strip()
            if name and not name.lower().startswith("docker-desktop"):
                distros.append(name)
        return distros

    def remove_opencode_setup(self) -> bool:
        self.emit("\nRemoving app-managed OpenCode settings...")
        if self.windows:
            result = self.powershell("opencode-configure.ps1", "-UndoAll")
            self.show(result)
            success = result.returncode == 0
            distros = self.wsl_distros()
            for distro in distros:
                result = self.powershell("web-search.ps1", "-Action", "undo", "-Target", distro)
                self.show(result)
                success = success and result.returncode == 0
            result = self.powershell("web-search.ps1", "-Action", "undo", "-Target", "Windows")
            self.show(result)
            success = success and result.returncode == 0
            status = self.powershell("web-search.ps1", "-StatusJson")
            try:
                profiles = json.loads(status.stdout).get("Profiles", [])
                if any(profile.get("Configured") for profile in profiles):
                    success = False
                    self.emit("Some app-managed web search profiles remain configured because their files changed after setup.")
            except (ValueError, AttributeError):
                success = False
                self.show(status)
        else:
            result = self.command(["bash", str(ROOT / "docker" / "opencode-configure.sh"), "--undo"])
            self.show(result)
            success = result.returncode == 0
            result = self.command(["bash", str(ROOT / "docker" / "web-search.sh"), "--action", "undo"])
            self.show(result)
            success = success and result.returncode == 0
            status = self.command(["bash", str(ROOT / "docker" / "web-search.sh"), "--status-json"])
            try:
                profiles = json.loads(status.stdout).get("Profiles", [])
                if any(profile.get("Configured") for profile in profiles):
                    success = False
                    self.emit("The app-managed web search profile remains configured because its files changed after setup.")
            except (ValueError, AttributeError):
                success = False
                self.show(status)
        if not success:
            self.problems.append("Some OpenCode changes could not be safely undone; modified or unverified files were kept.")
        return success

    def docker_ready(self) -> bool:
        if shutil.which("docker") is None:
            self.emit("Docker CLI not found. Skipping Docker cleanup.")
            self.problems.append("Docker is unavailable, so project containers, images, and network were not removed.")
            return False
        result = self.command(["docker", "info", "--format", "{{.ServerVersion}}"])
        if result.returncode:
            self.emit("Docker Engine is unavailable. Skipping Docker cleanup.")
            self.show(result)
            self.problems.append("Docker Engine is unavailable, so project containers, images, and network were not removed.")
            return False
        return True

    def remove_docker_resources(self) -> None:
        if not self.docker_ready():
            return
        self.emit("\nRemoving project containers...")
        for name in ("llama-cpp", "llama-cpp-searxng"):
            inspect = self.command(["docker", "container", "inspect", name])
            if inspect.returncode:
                self.emit(f"  {name}: not present")
                continue
            result = self.command(["docker", "container", "rm", "--force", name])
            self.show(result)
            if result.returncode:
                self.problems.append(f"Could not remove container {name}.")

        self.emit("\nRemoving project images...")
        images = list(LLAMA_IMAGES + SEARXNG_IMAGES)
        configured_search_image = self.env_value("SEARXNG_IMAGE")
        if configured_search_image and configured_search_image not in images:
            images.append(configured_search_image)
        for image in images:
            inspect = self.command(["docker", "image", "inspect", image])
            if inspect.returncode:
                self.emit(f"  {image}: not present")
                continue
            result = self.command(["docker", "image", "rm", "--force", image])
            self.show(result)
            if result.returncode:
                self.problems.append(f"Could not remove image {image}.")

        self.emit("\nRemoving the project SearXNG network...")
        inspect = self.command(["docker", "network", "inspect", "llama-cpp-docker-websearch"])
        if inspect.returncode:
            self.emit("  Network not present")
        else:
            result = self.command(["docker", "network", "rm", "llama-cpp-docker-websearch"])
            self.show(result)
            if result.returncode:
                self.problems.append("The SearXNG network could not be removed, possibly because another container is using it.")

    @staticmethod
    def env_value(key: str) -> str:
        path = ROOT / ".env"
        if not path.is_file():
            return ""
        prefix = key + "="
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(prefix):
                return line[len(prefix):].strip().strip('"').strip("'")
        return ""

    @staticmethod
    def _force_remove(path: Path) -> None:
        """Remove a file or complete directory tree, retrying read-only paths."""
        def repair_and_retry(function: Any, raw_path: str, _error: Any) -> None:
            try:
                os.chmod(raw_path, 0o777)
            except OSError:
                pass
            function(raw_path)

        if path.is_dir() and not path.is_symlink():
            try:
                os.chmod(path, 0o777)
            except OSError:
                pass
            for child in path.rglob("*"):
                try:
                    os.chmod(child, 0o777)
                except OSError:
                    pass
            shutil.rmtree(path, onerror=repair_and_retry)
        else:
            try:
                os.chmod(path, 0o777)
            except OSError:
                pass
            path.unlink()

    def remove_local_settings(self, *, remove_models: bool) -> None:
        self.emit("\nRemoving project settings and generated data...")
        self._remove_configured_rag_data()
        paths = [
            ".env",
            ".backend",
            ".image-mode",
            "cache",
            ".data/searxng",
            ".rag",
            ".rag-venv",
            "rag-workspace",
            "models/.download-state.json",
            "app/__pycache__",
            "__pycache__",
        ]
        if remove_models:
            paths.append("models")
        else:
            self.emit("  Keeping models/ with downloaded and manually added model files")
        venv_path = ROOT / ".venv"
        for relative in paths:
            path = ROOT / relative
            if not path.exists() and not path.is_symlink():
                continue
            self.emit(f"  Removing {relative}...")
            try:
                resolved = path.resolve(strict=False)
                resolved.relative_to(ROOT.resolve())
            except ValueError:
                self.problems.append(f"Skipped {relative} because it resolves outside the project folder.")
                continue
            try:
                self._force_remove(path)
                self.emit(f"  Removed {relative}")
            except OSError as exc:
                self.problems.append(f"Could not remove {relative}: {exc}")
        if venv_path.exists():
            # The .venv contains the python.exe currently running this script,
            # so Windows cannot delete it from inside. Defer removal to a
            # detached helper that runs after this process exits.
            self._schedule_venv_removal(venv_path)

    def _remove_configured_rag_data(self) -> None:
        """Remove generated RAG data in a custom workspace without touching sources."""
        config_path = ROOT / ".rag" / "config.json"
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return
        if not isinstance(config, dict):
            return
        source = str(config.get("source_dir", "")).strip()
        name = Path(source).name or "default"
        name = "".join(char if char.isalnum() or char in "._-" else "_" for char in name) or "default"
        workspace = Path(str(config.get("workspace_root", ROOT / "rag-workspace"))).expanduser()
        project = workspace / "projects" / name
        if project.is_symlink() or not project.is_dir():
            return
        resolved_project = project.resolve()
        for folder in ("index", "reports", "config"):
            target = project / folder
            if target.is_symlink() or not target.exists():
                continue
            try:
                target.resolve().relative_to(resolved_project)
                self._force_remove(target)
                self.emit(f"  Removed RAG {folder} from configured workspace")
            except (OSError, ValueError) as exc:
                self.problems.append(f"Could not safely remove RAG {folder} from its configured workspace: {exc}")

    def _schedule_venv_removal(self, venv_path: Path) -> None:
        pending_path = ROOT / ".venv-removal.pending"
        script = (
            "import os, pathlib, shutil, subprocess, sys, time\n"
            f"target = pathlib.Path({str(venv_path)!r})\n"
            f"pending = pathlib.Path({str(pending_path)!r})\n"
            "def repair(func, path, error):\n"
            "    try: os.chmod(path, 0o777)\n"
            "    except OSError: pass\n"
            "    func(path)\n"
            "def force_remove():\n"
            "    if not target.exists() and not target.is_symlink(): return\n"
            "    if target.is_dir() and not target.is_symlink():\n"
            "        try: os.chmod(target, 0o777)\n"
            "        except OSError: pass\n"
            "        for child in target.rglob('*'):\n"
            "            try: os.chmod(child, 0o777)\n"
            "            except OSError: pass\n"
            "        shutil.rmtree(target, onerror=repair)\n"
            "    else:\n"
            "        try: os.chmod(target, 0o777)\n"
            "        except OSError: pass\n"
            "        target.unlink()\n"
            "for _ in range(50):\n"
            "    try:\n"
            "        force_remove()\n"
            "        pending.unlink(missing_ok=True)\n"
            "        break\n"
            "    except OSError: time.sleep(0.5)\n"
            "pending.unlink(missing_ok=True)\n"
        )
        python = Path(getattr(sys, "_base_executable", sys.executable))
        if not python.is_file():
            python = venv_path / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not python.is_file():
            python = sys.executable
        try:
            pending_path.write_text("The previous full reset is removing .venv.\n", encoding="utf-8")
            creationflags = getattr(subprocess, "DETACHED_PROCESS", 0)
            subprocess.Popen(
                [str(python), "-c", script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=creationflags | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            )
            self.emit("  Removed .venv (deferred; finishes as the cleanup script exits).")
        except OSError as exc:
            pending_path.unlink(missing_ok=True)
            self.problems.append(f"Could not schedule .venv removal: {exc}")

    def run(self, *, confirmed: bool = False, remove_models: bool = False, ask: Callable[[str], str] = input) -> int:
        self.emit("LLAMA.CPP DOCKER FULL CLEANUP")
        self.emit("This removes project containers, images, generated SearXNG data, .env, and app-managed OpenCode setup.")
        self.emit("Project source files and Git history are kept. OpenCode files are removed only when ownership checks pass.")
        self.emit("Model files are kept unless you chose to remove them.")
        self.emit()
        if not confirmed and ask('Type DELETE to continue: ').strip() != "DELETE":
            self.emit("Cleanup cancelled. Nothing was removed.")
            return 0
        if not confirmed:
            remove_models = ask("Also permanently delete every file under models/, including manual GGUFs? [y/N]: ").strip().lower() in ("y", "yes")

        opencode_clean = self.remove_opencode_setup()
        self.remove_docker_resources()
        self.remove_local_settings(remove_models=remove_models)
        if not opencode_clean:
            self.emit("\nOpenCode ownership state was preserved where cleanup was incomplete.")
        if self.problems:
            self.emit("\nCleanup finished with items needing attention:")
            for item in self.problems:
                self.emit(f"  - {item}")
            return 1
        self.emit("\nCleanup complete. The project source and Git history remain in this folder.")
        return 0


def main() -> int:
    try:
        return Cleanup().run()
    except (EOFError, KeyboardInterrupt):
        print("\nCleanup cancelled.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
