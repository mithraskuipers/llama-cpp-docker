#!/usr/bin/env python3
"""Remove llama-cpp-docker resources and its managed OpenCode integration."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parent.parent
LLAMA_IMAGES = (
    "local/llama-cpp:cpu",
    "local/llama-cpp:cuda",
    "local/llama-cpp:cpu-prebuilt",
    "local/llama-cpp:cuda-prebuilt",
    "ghcr.io/ggml-org/llama.cpp:server",
    "ghcr.io/ggml-org/llama.cpp:server-cuda",
)
RAG_IMAGES = ("local/llama-cpp-rag:cpu", "local/llama-cpp-rag:cuda")
SEARXNG_IMAGES = ("docker.io/searxng/searxng:latest", "isokoliuk/mcp-searxng:2.14.0", "isokoliuk/mcp-searxng:2.11.0")


class Cleanup:
    def __init__(self, output: Callable[[str], None] = print) -> None:
        self.windows = os.name == "nt"
        self.problems: list[str] = []
        self.output = output

    def emit(self, value: str = "") -> None:
        self.output(value)

    def command(self, args: list[str], *, cwd: Path = ROOT, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                args, cwd=cwd, text=True, input=input_text, capture_output=True, check=False,
                encoding="utf-8" if input_text is not None else None, errors="replace",
            )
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
        else:
            result = self.command(["bash", str(ROOT / "docker" / "opencode-configure.sh"), "--undo"])
        self.show(result)
        if result.returncode:
            self.problems.append("Could not remove all app-managed model discovery settings.")
        search_clean = self.remove_websearch_connections()
        return result.returncode == 0 and search_clean

    def remove_websearch_connections(self) -> bool:
        self.emit("\nRemoving app-managed Web Search connections...")
        success = True
        if self.windows:
            profile_status = self.powershell("web-search.ps1", "-StatusJson")
            try:
                profiles = json.loads(profile_status.stdout).get("Profiles", [])
            except (ValueError, AttributeError):
                profiles = []
                success = False
                self.show(profile_status)
            for profile in profiles:
                if not profile.get("Distro") or not profile.get("Configured"):
                    continue
                result = self.powershell("web-search.ps1", "-Action", "undo", "-Target", str(profile.get("Label") or profile["Distro"]))
                self.show(result)
                success = success and result.returncode == 0
            if any(not profile.get("Distro") and profile.get("Configured") for profile in profiles):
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
            result = self.command(["bash", str(ROOT / "docker" / "web-search.sh"), "--action", "undo"])
            self.show(result)
            success = result.returncode == 0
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
            self.problems.append("Some Web Search connections could not be safely removed.")
        return success

    def remove_rag_connections(self) -> bool:
        """Remove only localrag entries that point back to this project's RAG pipeline."""
        from rag import RagManager, native_opencode_config

        self.emit("\nRemoving app-managed local RAG connections...")
        updater = ROOT / "docker" / "set-opencode-mcp-protocol.py"
        python = shutil.which("python") or shutil.which("python3") or sys.executable
        config_dir = native_opencode_config(shutil.which("opencode"))
        result = self.command([python, str(updater), "--remove", str(config_dir), "localrag", "local/llama-cpp-rag"])
        legacy = self.command([python, str(updater), "--remove", str(config_dir), "localrag", "rag_pipeline.py"])
        if legacy.stdout:
            result.stdout += legacy.stdout
        if legacy.stderr:
            result.stderr += legacy.stderr
        self.show(result)
        success = result.returncode == 0 and legacy.returncode == 0
        if not success:
            self.problems.append("Could not safely remove the current-profile OpenCode RAG entry.")

        if self.windows:
            helper_source = updater.read_text(encoding="utf-8")
            profile_result = self.powershell("opencode-configure.ps1", "-ListTargetsJson")
            try:
                profiles = json.loads(profile_result.stdout).get("Profiles", [])
            except (ValueError, AttributeError):
                profiles = []
                success = False
                self.show(profile_result)
            for profile in profiles:
                distro, user = profile.get("Distro"), profile.get("User")
                if not distro or not user:
                    continue
                wsl_config = str(profile.get("ConfigRoot") or "")
                if not wsl_config.startswith("/"):
                    success = False
                    self.problems.append(f"Could not verify the OpenCode config path for WSL '{distro}' user '{user}'.")
                    continue
                path_result = RagManager(None)._run_wsl(
                    'config=' + shlex.quote(wsl_config) + '; for f in "$config/opencode.json" "$config/opencode.jsonc"; do [ ! -f "$f" ] || echo CONFIG_PRESENT; done; command -v python3 >/dev/null 2>&1 && echo PYTHON_AVAILABLE || echo PYTHON_MISSING',
                    str(distro), str(user),
                )
                if path_result.returncode:
                    self.show(path_result)
                    self.problems.append(f"Could not inspect the OpenCode config path in WSL '{distro}' for user '{user}'.")
                    success = False
                    continue
                lines = path_result.stdout.splitlines()
                if "CONFIG_PRESENT" not in lines:
                    continue
                if "PYTHON_AVAILABLE" not in lines:
                    success = False
                    self.problems.append(f"Python 3 is unavailable in WSL '{distro}' for user '{user}', so its OpenCode RAG config could not be safely checked.")
                    continue
                result = self.command([
                    "wsl.exe", "--distribution", str(distro), "--user", str(user), "--exec", "python3", "-",
                    "--remove", wsl_config, "localrag", "local/llama-cpp-rag",
                ], input_text=helper_source)
                self.show(result)
                if result.returncode:
                    success = False
                    self.problems.append(f"Could not safely remove the local RAG entry in WSL '{distro}' for user '{user}'.")
                legacy = self.command([
                    "wsl.exe", "--distribution", str(distro), "--user", str(user), "--exec", "python3", "-",
                    "--remove", wsl_config, "localrag", "rag_pipeline.py",
                ], input_text=helper_source)
                self.show(legacy)
                if legacy.returncode:
                    success = False
                    self.problems.append(f"Could not safely inspect the legacy local RAG entry in WSL '{distro}' for user '{user}'.")
        if not success:
            self.emit("Entries that do not match this project's RAG pipeline are left untouched.")
        return success

    def remove_owned_rag_python(self) -> bool:
        """Uninstall the per-user Python package only when RAG recorded installing it."""
        marker = ROOT / ".rag-python-installed.json"
        if not marker.is_file():
            return True
        self.emit("\nRemoving Python installed by this project's RAG setup...")
        try:
            ownership = json.loads(marker.read_text(encoding="utf-8"))
            if ownership.get("package") != "Python.Python.3.12":
                raise ValueError("unexpected package ownership marker")
            python_path = Path(str(ownership.get("path", ""))).resolve()
            local_app_data = Path(os.environ.get("LOCALAPPDATA", "")).resolve()
            expected_parent = (local_app_data / "Programs" / "Python" / "Python312").resolve()
            python_path.relative_to(expected_parent)
            if python_path.name.lower() != "python.exe":
                raise ValueError("unexpected Python executable path")
        except (OSError, ValueError, AttributeError, json.JSONDecodeError) as exc:
            self.problems.append(f"Could not verify ownership of the RAG Python install; kept it and its marker: {exc}")
            return False
        if not python_path.exists():
            marker.unlink(missing_ok=True)
            self.emit("  Python 3.12 was already absent; removed the ownership marker.")
            return True
        if not self.windows or shutil.which("winget") is None:
            self.problems.append("Python 3.12 was installed by RAG, but winget is unavailable to uninstall it; its ownership marker was kept.")
            return False
        result = self.command([
            "winget", "uninstall", "--id", "Python.Python.3.12", "--exact", "--scope", "user",
            "--silent", "--accept-source-agreements",
        ])
        self.show(result)
        if result.returncode or python_path.exists():
            self.problems.append("Could not confirm removal of Python 3.12 installed by RAG; its ownership marker was kept.")
            return False
        marker.unlink(missing_ok=True)
        self.emit("  Removed the RAG-installed Python 3.12 package.")
        return True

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

    def remove_docker_resources(self, scope: str = "all", *, docker_checked: bool = False) -> bool:
        if scope not in {"all", "rag", "search"}:
            raise ValueError(f"Unknown cleanup scope: {scope}")
        previous_problems = len(self.problems)
        if not docker_checked and not self.docker_ready():
            return False
        rag = scope in {"all", "rag"}
        search = scope in {"all", "search"}
        self.emit("\nRemoving project containers...")
        containers = [
            "llama-cpp", "llama-cpp-open-webui", "llama-cpp-open-webui-speech",
            "llama-cpp-whisper-stt", "llama-cpp-fish-tts", "llama-cpp-piper-tts",
        ] if scope == "all" else []
        if search:
            containers.append("llama-cpp-searxng")
        for name in containers:
            result = self.command(["docker", "container", "ls", "--all", "--quiet", "--filter", f"name=^/{name}$"])
            if result.returncode:
                self.show(result)
                self.problems.append(f"Could not check for container {name}.")
            elif result.stdout.strip():
                result = self.command(["docker", "container", "rm", "--force", *result.stdout.split()])
                self.show(result)
                if result.returncode:
                    self.problems.append(f"Could not remove container {name}.")
        if search:
            result = self.command(["docker", "container", "ls", "-aq", "--filter",
                                   "name=^/llama-cpp-chat-search$", "--filter", "label=com.llama-cpp-docker.chat-tool=search"])
            if result.returncode:
                self.problems.append("Could not check the Llama Chat Web Search connector.")
            elif result.stdout.strip():
                result = self.command(["docker", "container", "rm", "--force", *result.stdout.split()])
                self.show(result)
                if result.returncode:
                    self.problems.append("Could not remove the Llama Chat Web Search connector.")
        if search:
            for image in SEARXNG_IMAGES[1:]:
                result = self.command([
                    "docker", "container", "ls", "--all", "--quiet",
                    "--filter", "network=llama-cpp-docker-websearch", "--filter", f"ancestor={image}",
                ])
                if result.returncode:
                    self.show(result)
                    self.problems.append("Could not list Web Search MCP containers.")
                elif result.stdout.strip():
                    result = self.command(["docker", "container", "rm", "--force", *result.stdout.split()])
                    self.show(result)
                    if result.returncode:
                        self.problems.append("Could not stop a Web Search MCP container.")
        if rag:
            result = self.command([
                "docker", "container", "ls", "--all", "--quiet",
                "--filter", "label=com.llama-cpp-docker.component=rag",
            ])
            if result.returncode:
                self.show(result)
                self.problems.append("Could not list app-managed RAG containers.")
            elif result.stdout.strip():
                result = self.command(["docker", "container", "rm", "--force", *result.stdout.split()])
                self.show(result)
                if result.returncode:
                    self.problems.append("Could not remove one or more app-managed RAG containers.")

        if scope != "all" and len(self.problems) != previous_problems:
            return False
        self.emit("\nRemoving project images...")
        images = list(LLAMA_IMAGES if scope == "all" else ())
        if rag:
            images.extend(RAG_IMAGES)
        if search:
            images.extend(SEARXNG_IMAGES)
            configured_search_image = self.env_value("SEARXNG_IMAGE")
            if configured_search_image and configured_search_image not in images:
                images.append(configured_search_image)
        for image in images:
            inspect = self.command(["docker", "image", "inspect", image])
            if inspect.returncode:
                self.emit(f"  {image}: not present")
                continue
            result = self.command(["docker", "image", "rm", *(["--force"] if scope == "all" else []), "--", image])
            self.show(result)
            if result.returncode:
                self.problems.append(f"Could not remove image {image}; it may be in use.")
        networks = {"llama-cpp-docker-websearch"} if search else set()
        if scope == "all":
            networks.add("llama-cpp-docker-chat")
            compose_project = self.env_value("COMPOSE_PROJECT_NAME") or os.environ.get("COMPOSE_PROJECT_NAME") or ROOT.name
            networks_result = self.command([
                "docker", "network", "ls", "--filter", f"label=com.docker.compose.project={compose_project}", "--format", "{{.Name}}",
            ])
            if networks_result.returncode:
                self.problems.append("Could not enumerate the project's Compose networks; review Docker network cleanup manually.")
            else:
                networks.update(networks_result.stdout.splitlines())
            networks.add(f"{compose_project}_default")
        for network in sorted(name.strip() for name in networks if name.strip()):
            inspect = self.command(["docker", "network", "inspect", network])
            if inspect.returncode:
                self.emit(f"  {network}: not present")
                continue
            if network == "llama-cpp-docker-chat":
                try:
                    owned = (json.loads(inspect.stdout)[0].get("Labels") or {}).get("com.llama-cpp-docker.chat-tool") == "true"
                except (ValueError, TypeError, IndexError, AttributeError):
                    owned = False
                if not owned:
                    self.emit(f"  {network}: not owned by this manager")
                    continue
            result = self.command(["docker", "network", "rm", network])
            self.show(result)
            if result.returncode:
                self.problems.append(f"Docker network {network} could not be removed, possibly because another container is using it.")
        return len(self.problems) == previous_problems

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
            if not Path(raw_path).is_symlink():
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
            shutil.rmtree(path, onerror=repair_and_retry)
        else:
            if not path.is_symlink():
                try:
                    os.chmod(path, 0o777)
                except OSError:
                    pass
            path.unlink()

    def remove_project_data(self, relative: str, *, protected: tuple[Path, ...] = ()) -> None:
        path = ROOT / relative
        if not path.exists() and not path.is_symlink():
            return
        try:
            resolved = path.resolve()
            resolved.relative_to(ROOT.resolve())
            if resolved != ROOT.resolve() / path.relative_to(ROOT):
                raise ValueError("the project path is redirected")
            if resolved == ROOT.resolve() or any(source.is_relative_to(resolved) or resolved.is_relative_to(source) for source in protected):
                raise ValueError("the path overlaps a configured RAG source folder")
            self._force_remove(path)
            self.emit(f"  Removed {relative}")
        except (OSError, ValueError) as exc:
            self.problems.append(f"Could not safely remove {relative}: {exc}")

    def run_component(self, scope: str) -> int:
        if scope not in {"rag", "search"}:
            raise ValueError(f"Unknown cleanup component: {scope}")
        if self.docker_ready():
            connected = self.remove_rag_connections() if scope == "rag" else self.remove_websearch_connections()
            if connected and self.remove_docker_resources(scope, docker_checked=True):
                if scope == "rag":
                    from rag import RagManager

                    config = RagManager(None).load_config()
                    sources = tuple(Path(source).expanduser().resolve() for source in RagManager.configured_sources(config))
                    self._remove_configured_rag_data()
                    if not self.problems:
                        for folder in (".rag-venv", ".rag"):
                            self.remove_project_data(folder, protected=sources)
                else:
                    self.remove_project_data(".data/searxng")
        if self.problems:
            self.emit("Cleanup needs attention:")
            for problem in self.problems:
                self.emit(f"  - {problem}")
            return 1
        self.emit("Component cleanup complete.")
        return 0

    def remove_local_settings(self, *, keep_models: bool) -> None:
        self.emit("\nRemoving project settings and generated data...")
        protected = (ROOT / "models", ROOT / "cache") if keep_models else ()
        self._remove_configured_rag_data(protected=protected)
        paths = [
            ".env",
            ".backend",
            ".image-mode",
            ".data/searxng",
            ".data/llama-chat",
            ".data/open-webui",
            ".rag",
            ".rag-venv",
            "models/.download-state.json",
            "models/.web-downloads.json",
            "app/__pycache__",
            "__pycache__",
        ]
        if keep_models:
            self.emit("  Keeping downloaded and manually added models, including legacy model downloads.")
        else:
            paths.extend(("models", "cache"))
        venv_path = ROOT / ".venv"
        for relative in paths:
            self.remove_project_data(relative)
        if venv_path.exists() and venv_path.resolve() == ROOT.resolve() / ".venv":
            # The .venv contains the python.exe currently running this script,
            # so Windows cannot delete it from inside. Defer removal to a
            # detached helper that runs after this process exits.
            self._schedule_venv_removal(venv_path)
        elif venv_path.exists():
            self.problems.append("Skipped .venv because the project environment path is redirected.")

    def _remove_configured_rag_data(self, *, protected: tuple[Path, ...] = ()) -> None:
        """Remove generated RAG data in a custom workspace without touching sources."""
        config_path = ROOT / ".rag" / "config.json"
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            self.problems.append(f"Could not read the RAG workspace settings. Its generated data was kept: {exc}")
            return
        if not isinstance(config, dict):
            self.problems.append("Could not verify the RAG workspace settings. Its generated data was kept.")
            return
        sources = config.get("source_dirs") or ([config.get("source_dir")] if config.get("source_dir") else [])
        source = str(sources[0]).strip() if sources else ""
        name = str(config.get("project_name") or (Path(source).name if source else "default"))
        name = "".join(char if char.isalnum() or char in "._-" else "_" for char in name) or "default"
        if name in {".", ".."}:
            self.problems.append("The configured RAG project name is unsafe. Its generated data was kept.")
            return
        workspace = Path(str(config.get("workspace_root", ROOT / "rag-workspace"))).expanduser()
        project = workspace / "projects" / name
        if project.is_symlink():
            self.problems.append("The RAG project folder is redirected. Its generated data was kept.")
            return
        if not project.is_dir():
            return
        resolved_project = project.resolve()
        if resolved_project != workspace.resolve() / "projects" / name:
            self.problems.append("The RAG project folder is redirected. Its generated data was kept.")
            return
        markers = (project / "config/ingestion.json", project / "index/manifest.json")
        generated = ("index", "reports", "model-cache", "config")
        if any((project / folder).exists() for folder in generated) and not any(marker.is_file() for marker in markers):
            self.problems.append("Could not verify the generated RAG workspace. Its data was kept.")
            return
        for folder in generated:
            target = project / folder
            if target.is_symlink():
                self.problems.append(f"RAG {folder} is redirected. Its data was kept.")
                return
            if not target.exists():
                continue
            try:
                target.resolve().relative_to(resolved_project)
                resolved = target.resolve()
                if any(
                    (source_path := Path(source).expanduser().resolve()).is_relative_to(resolved)
                    or resolved.is_relative_to(source_path) for source in sources
                ):
                    raise ValueError("the path overlaps a configured RAG source folder")
                if any(path.resolve().is_relative_to(resolved) or resolved.is_relative_to(path.resolve())
                       for path in protected):
                    raise ValueError("the path overlaps a model directory selected for preservation")
                self._force_remove(target)
                self.emit(f"  Removed RAG {folder} from configured workspace")
            except (OSError, ValueError) as exc:
                self.problems.append(f"Could not safely remove RAG {folder} from its configured workspace: {exc}")
                return
        # Only remove empty directories created around the generated project.
        # The workspace can also be the user's source folder, so never recurse
        # through or remove it as part of a full reset.
        try:
            resolved_workspace = workspace.resolve()
            resolved_workspace.relative_to(ROOT.resolve())
            for directory in (project, project.parent, workspace):
                if directory.is_symlink():
                    break
                try:
                    directory.rmdir()
                except OSError:
                    break
        except (OSError, ValueError):
            pass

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

    def run(
        self,
        *,
        confirmed: bool = False,
        keep_models: bool | None = None,
        ask: Callable[[str], str] = input,
    ) -> int:
        self.emit("LLAMA.CPP DOCKER FULL CLEANUP")
        self.emit("This removes project containers and images, generated indexes and search data, settings, and app-managed OpenCode connections.")
        self.emit("Project source files and Git history are kept.")
        self.emit("OpenCode files are removed only when they match this tool's saved ownership data or managed command signatures.")
        self.emit()
        if not confirmed:
            self.emit("Type UNINSTALL ALL to also permanently delete downloaded and manually added models.")
            self.emit("Type KEEP MODELS to uninstall and keep every model file.")
            choice = ask("Confirmation: ").strip()
            if choice not in ("UNINSTALL ALL", "KEEP MODELS"):
                self.emit("Cleanup cancelled. Nothing was removed.")
                return 0
            keep_models = choice == "KEEP MODELS"
        elif keep_models is None:
            raise ValueError("Choose whether to keep model files before confirming cleanup.")

        opencode_clean = self.remove_opencode_setup()
        rag_clean = self.remove_rag_connections()
        docker_clean = self.remove_docker_resources()
        if docker_clean:
            self.remove_local_settings(keep_models=keep_models)
            rag_python_clean = self.remove_owned_rag_python()
        else:
            self.emit("Project files were kept because Docker cleanup could not be verified.")
            rag_python_clean = False
        if not opencode_clean or not rag_clean or not rag_python_clean:
            self.emit("\nSome ownership-checked cleanup items were preserved or could not be completed.")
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
