#!/usr/bin/env python3
"""Remove llama-cpp-docker resources and its managed OpenCode integration."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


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
    def __init__(self) -> None:
        self.windows = os.name == "nt"
        self.problems: list[str] = []

    def command(self, args: list[str], *, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=False)
        except OSError as exc:
            return subprocess.CompletedProcess(args, 127, "", str(exc))

    def show(self, result: subprocess.CompletedProcess[str]) -> None:
        output = (result.stdout or "").strip()
        error = (result.stderr or "").strip()
        if output:
            print(output)
        if error:
            print(error)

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
        print("\nRemoving app-managed OpenCode settings...")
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
                    print("Some app-managed web search profiles remain configured because their files changed after setup.")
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
                    print("The app-managed web search profile remains configured because its files changed after setup.")
            except (ValueError, AttributeError):
                success = False
                self.show(status)
        if not success:
            self.problems.append("Some OpenCode changes could not be safely undone; modified or unverified files were kept.")
        return success

    def docker_ready(self) -> bool:
        if shutil.which("docker") is None:
            print("Docker CLI not found. Skipping Docker cleanup.")
            self.problems.append("Docker is unavailable, so project containers, images, and network were not removed.")
            return False
        result = self.command(["docker", "info", "--format", "{{.ServerVersion}}"])
        if result.returncode:
            print("Docker Engine is unavailable. Skipping Docker cleanup.")
            self.show(result)
            self.problems.append("Docker Engine is unavailable, so project containers, images, and network were not removed.")
            return False
        return True

    def remove_docker_resources(self) -> None:
        if not self.docker_ready():
            return
        print("\nRemoving project containers...")
        for name in ("llama-cpp", "llama-cpp-searxng"):
            inspect = self.command(["docker", "container", "inspect", name])
            if inspect.returncode:
                print(f"  {name}: not present")
                continue
            result = self.command(["docker", "container", "rm", "--force", name])
            self.show(result)
            if result.returncode:
                self.problems.append(f"Could not remove container {name}.")

        print("\nRemoving project images...")
        images = list(LLAMA_IMAGES + SEARXNG_IMAGES)
        configured_search_image = self.env_value("SEARXNG_IMAGE")
        if configured_search_image and configured_search_image not in images:
            images.append(configured_search_image)
        for image in images:
            inspect = self.command(["docker", "image", "inspect", image])
            if inspect.returncode:
                print(f"  {image}: not present")
                continue
            result = self.command(["docker", "image", "rm", "--force", image])
            self.show(result)
            if result.returncode:
                self.problems.append(f"Could not remove image {image}.")

        print("\nRemoving the project SearXNG network...")
        inspect = self.command(["docker", "network", "inspect", "llama-cpp-docker-websearch"])
        if inspect.returncode:
            print("  Network not present")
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

    def remove_local_settings(self, *, remove_models: bool) -> None:
        print("\nRemoving project settings and generated data...")
        paths = [".env", ".backend", ".image-mode", ".venv", "cache", ".data/searxng", "app/__pycache__", "__pycache__"]
        if remove_models:
            paths.append("models")
        else:
            print("  Keeping models/ with downloaded and manually added model files")
        for relative in paths:
            path = ROOT / relative
            if not path.exists() and not path.is_symlink():
                continue
            try:
                resolved = path.resolve(strict=False)
                resolved.relative_to(ROOT.resolve())
            except ValueError:
                self.problems.append(f"Skipped {relative} because it resolves outside the project folder.")
                continue
            try:
                if path.is_symlink() or path.is_file():
                    path.unlink()
                else:
                    shutil.rmtree(path)
                print(f"  Removed {relative}")
            except OSError as exc:
                self.problems.append(f"Could not remove {relative}: {exc}")

    def run(self) -> int:
        print("LLAMA.CPP DOCKER FULL CLEANUP")
        print("This removes the project containers, its Docker images and network, generated SearXNG data, .env, and app-managed OpenCode setup.")
        print("Project source files and Git history are kept. OpenCode files are removed only when ownership checks pass.")
        print("Model files under models/ are kept unless you explicitly choose to delete them.")
        print()
        if input('Type DELETE to continue: ').strip() != "DELETE":
            print("Cleanup cancelled. Nothing was removed.")
            return 0
        remove_models = input("Also permanently delete every file under models/, including manual GGUFs? [y/N]: ").strip().lower() in ("y", "yes")

        opencode_clean = self.remove_opencode_setup()
        self.remove_docker_resources()
        self.remove_local_settings(remove_models=remove_models)
        if not opencode_clean:
            print("\nOpenCode ownership state was preserved where cleanup was incomplete.")
        if self.problems:
            print("\nCleanup finished with items needing attention:")
            for item in self.problems:
                print(f"  - {item}")
            return 1
        print("\nCleanup complete. The project source and Git history remain in this folder.")
        return 0


def main() -> int:
    try:
        return Cleanup().run()
    except (EOFError, KeyboardInterrupt):
        print("\nCleanup cancelled.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
