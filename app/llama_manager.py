#!/usr/bin/env python3
"""Cross-platform command-line manager for the llama.cpp Docker service."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from getpass import getpass
from pathlib import Path
from typing import Any

import download
from download import RouterError, is_gated_error, ModelDownloader


ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
ENV_WRITE_LOCK = threading.Lock()
IMAGE_TAGS = {
    "cpu-source": "local/llama-cpp:cpu",
    "cuda-source": "local/llama-cpp:cuda",
    "cpu-prebuilt": "local/llama-cpp:cpu-prebuilt",
    "cuda-prebuilt": "local/llama-cpp:cuda-prebuilt",
}
SUGGESTIONS = [
    ("Qwen2.5 Coder 7B Instruct, recommended for OpenCode, Q4_K_M", "Qwen/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M", 4_680_000_000),
    ("DeepSeek R1 Distill Qwen 1.5B Abliterated, basic chat only, Q4_K_M", "mradermacher/DeepSeek-R1-Distill-Qwen-1.5B-abliterated-GGUF:Q4_K_M", 1_200_000_000),
    ("Huihui Qwen3 VL 8B Abliterated, image + text, Q4_K_M", "noctrex/Huihui-Qwen3-VL-8B-Instruct-abliterated-GGUF:Q4_K_M", 5_800_000_000),
    ("Qwen3 4B, for Llama Chat tools, Q4_K_M", "Qwen/Qwen3-4B-GGUF:Q4_K_M", 2_500_000_000),
]


def choose_frontend(manager: "Manager") -> str:
    """Ask how the user wants to access llama.cpp for this launch."""
    manager.ensure_env()
    saved = manager.env().get("LLAMA_FRONTEND", "ui").strip().lower()
    default = {"ui": "1", "web": "2", "network": "3"}.get(saved, "1")
    manager.say("\nHow do you want to use llama.cpp?", "cyan")
    manager.say("  1. UI based", "green")
    manager.say("     Manage setup, models, and integrations in this terminal UI.")
    manager.say("  2. Web based", "green")
    manager.say("     Open the full manager dashboard in your browser on this computer only.")
    manager.say("  3. Web based + network availability", "green")
    manager.say("     Open the manager dashboard and allow other devices on your LAN.")
    choice = manager.ask(f"Choose 1, 2, or 3 [{default}]: ", default)
    if choice not in ("1", "2", "3"):
        manager.say(f"Unknown choice '{choice}'. Using option {default}.", "yellow")
        choice = default
    mode = {"1": "ui", "2": "web", "3": "network"}[choice]
    manager.set_env({"LLAMA_FRONTEND": mode, "LLAMA_BIND": "0.0.0.0" if mode == "network" else "127.0.0.1"})
    return mode


def launch_web_frontend(manager: "Manager", *, network: bool) -> int:
    """Run the browser version of the manager, not just llama.cpp chat."""
    from web_dashboard import run as run_web_dashboard
    return run_web_dashboard(manager, network=network)


def _hub_cache_file_available(path: Path) -> bool:
    """Return True when a hub-cache snapshot file has real content.

    In the Hugging Face hub-cache layout, ``snapshots/<commit>/<file>`` is a
    symlink to ``blobs/<oid>``. Docker Desktop's Windows file sharing can turn
    that symlink into a broken 0-byte reparse point (``stat`` raises, neither
    ``is_file`` nor ``is_symlink`` is true) even though the blob content is
    present and the container reads it fine. A snapshot file counts as
    available when it is a readable non-empty file, or when its hub directory
    has a non-empty ``blobs/`` folder.
    """
    try:
        if path.is_file():
            try:
                return path.stat().st_size > 0
            except OSError:
                pass
    except OSError:
        pass
    hub = path.parent.parent.parent  # <cache>/models--X/snapshots/<sha>/file.gguf
    blobs = hub / "blobs"
    if not blobs.is_dir():
        return False
    try:
        return any(entry.is_file() and entry.stat().st_size > 0 for entry in blobs.iterdir())
    except OSError:
        return False


def _hub_cache_file_size(path: Path) -> int:
    """Return the byte size of a hub-cache snapshot file via its blob.

    Uses the same logic as :func:`_hub_cache_file_available`: a readable file's
    own size when possible, otherwise the total size of the hub's ``blobs/``
    directory (which holds the real content on broken-symlink Windows mounts).
    """
    try:
        if path.is_file():
            try:
                return path.stat().st_size
            except OSError:
                pass
    except OSError:
        pass
    hub = path.parent.parent.parent  # <cache>/models--X/snapshots/<sha>/file.gguf
    blobs = hub / "blobs"
    if not blobs.is_dir():
        return 0
    try:
        return sum(entry.stat().st_size for entry in blobs.iterdir() if entry.is_file())
    except OSError:
        return 0


class Manager:
    def __init__(self) -> None:
        self.lan_chat_key = ""
        self.windows = os.name == "nt"
        self.color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
        self.colors = {"cyan": "\033[36m", "green": "\033[32m", "yellow": "\033[33m", "red": "\033[31m", "gray": "\033[90m", "reset": "\033[0m"}
        if self.windows and self.color:
            os.system("")  # Enable ANSI colors in modern Windows terminals.
        self.cli_args: tuple[str | None, str | None] | None = None
        self.allow_unverified_install = False
        self.gpu_cache: tuple[list[dict[str, str]], str] | None = None
        self.gpu_error = ""
        self.cuda_diagnostics: dict[str, Any] = {}
        self.startup_compose_issue = ""
        self.last_install_blocked_reason = ""
        self.suggestions = SUGGESTIONS

    def paint(self, value: str, color: str) -> str:
        return f"{self.colors[color]}{value}{self.colors['reset']}" if self.color else value

    def say(self, value: str = "", color: str | None = None) -> None:
        print(self.paint(value, color) if color else value)

    def ask(self, prompt: str, default: str = "") -> str:
        try:
            answer = input(prompt).strip()
        except EOFError:
            return default
        return answer if answer else default

    @staticmethod
    def read_key() -> str:
        if not sys.stdin.isatty():
            return ""
        if os.name == "nt":
            import msvcrt  # type: ignore[import-not-found]
            return msvcrt.getwch() if msvcrt.kbhit() else ""
        import select
        import termios
        import tty
        descriptor = sys.stdin.fileno()
        previous = termios.tcgetattr(descriptor)
        try:
            tty.setcbreak(descriptor)
            ready, _, _ = select.select([descriptor], [], [], 0)
            return sys.stdin.read(1) if ready else ""
        finally:
            termios.tcsetattr(descriptor, termios.TCSADRAIN, previous)

    def run(
        self, args: list[str], *, capture: bool = False, quiet: bool = False,
        timeout: int | None = None, env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                args,
                cwd=ROOT,
                env=env,
                text=True,
                stdout=subprocess.PIPE if capture or quiet else None,
                stderr=subprocess.STDOUT if capture else (subprocess.DEVNULL if quiet else None),
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError:
            return subprocess.CompletedProcess(args, 127, "Command not found: " + args[0] if capture else "", "")
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(args, 124, "Command timed out" if capture else "", "")

    def docker(self, *args: str, capture: bool = True, quiet: bool = False, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
        return self.run(["docker", *args], capture=capture, quiet=quiet, timeout=timeout)

    @staticmethod
    def parse_env_value(raw: str) -> str:
        value = raw.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        return value

    def env(self) -> dict[str, str]:
        values: dict[str, str] = {}
        if ENV_FILE.exists():
            for line in ENV_FILE.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
                if match and not match.group(1).startswith("#"):
                    values[match.group(1)] = self.parse_env_value(match.group(2).split(" #", 1)[0])
        return values

    def set_env(self, updates: dict[str, str], *, remove: tuple[str, ...] = ()) -> None:
        with ENV_WRITE_LOCK:
            self.ensure_env()
            lines = ENV_FILE.read_text(encoding="utf-8-sig", errors="replace").splitlines()
            written: set[str] = set()
            output: list[str] = []
            for line in lines:
                match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
                if match and match.group(1) in remove:
                    continue
                if match and match.group(1) in updates:
                    name = match.group(1)
                    if name not in written:
                        output.append(f"{name}={updates[name]}")
                        written.add(name)
                else:
                    output.append(line)
            output.extend(f"{name}={value}" for name, value in updates.items() if name not in written)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", prefix=".env.", dir=ENV_FILE.parent, delete=False
                ) as stream:
                    temporary = Path(stream.name)
                    stream.write("\n".join(output) + "\n")
                os.chmod(temporary, ENV_FILE.stat().st_mode & 0o777)
                temporary.replace(ENV_FILE)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)

    def ensure_env(self) -> None:
        if not ENV_FILE.exists():
            example = ROOT / ".env.example"
            if not example.exists():
                raise RuntimeError(".env.example is missing from this project folder.")
            shutil.copyfile(example, ENV_FILE)

    def ensure_model_dirs(self) -> None:
        for path in (ROOT / "models/manual", ROOT / "models/downloaded/llama.cpp", ROOT / "models/downloaded/huggingface"):
            path.mkdir(parents=True, exist_ok=True)

    def inspect(self) -> dict[str, Any] | None:
        result = self.docker("inspect", "llama-cpp")
        if result.returncode:
            return None
        try:
            data = json.loads(result.stdout)
            return data[0] if data else None
        except (json.JSONDecodeError, TypeError):
            return None

    def installed_images(self) -> list[str]:
        return [tag for tag in IMAGE_TAGS.values() if self.docker("image", "inspect", tag, quiet=True).returncode == 0]

    def image_for(self, profile: str, mode: str) -> str:
        return IMAGE_TAGS[f"{profile}-{mode}"]

    def backend(self, container: dict[str, Any] | None = None) -> tuple[str, str]:
        image = ((container or {}).get("Config") or {}).get("Image", "")
        for key, tag in IMAGE_TAGS.items():
            if image == tag:
                profile, mode = key.split("-", 1)
                return profile, mode
        saved = (ROOT / ".backend").read_text(encoding="utf-8", errors="ignore").strip() if (ROOT / ".backend").exists() else ""
        if saved in IMAGE_TAGS:
            return tuple(saved.split("-", 1))  # type: ignore[return-value]
        if saved in ("cpu", "cuda"):
            return saved, "source"
        mode = "prebuilt"
        mode_file = ROOT / ".image-mode"
        if mode_file.exists() and mode_file.read_text(encoding="utf-8", errors="ignore").strip() == "source":
            mode = "source"
        for profile in ("cuda", "cpu"):
            if self.docker("image", "inspect", self.image_for(profile, mode), quiet=True).returncode == 0:
                return profile, mode
        for profile in ("cuda", "cpu"):
            for fallback_mode in ("prebuilt", "source"):
                if self.docker("image", "inspect", self.image_for(profile, fallback_mode), quiet=True).returncode == 0:
                    return profile, fallback_mode
        return "cpu", mode

    def selected_backend(self, container: dict[str, Any] | None = None) -> tuple[str, str]:
        """Return the installed image choice, even while an older image is running."""
        saved = (ROOT / ".backend").read_text(encoding="utf-8", errors="ignore").strip() if (ROOT / ".backend").exists() else ""
        if saved in IMAGE_TAGS:
            return tuple(saved.split("-", 1))  # type: ignore[return-value]
        if saved in ("cpu", "cuda"):
            return saved, "source"
        return self.backend(container)

    def container_port(self, container: dict[str, Any] | None = None) -> str:
        ports = (((container or self.inspect() or {}).get("NetworkSettings") or {}).get("Ports") or {}).get("8080/tcp") or []
        return str(ports[0].get("HostPort", "")) if ports else ""

    def configured_container_port(self, container: dict[str, Any] | None = None) -> str:
        container = container or self.inspect() or {}
        bindings = (((container.get("HostConfig") or {}).get("PortBindings") or {}).get("8080/tcp") or [])
        if bindings and bindings[0].get("HostPort"):
            return str(bindings[0]["HostPort"])
        return self.env().get("LLAMA_PORT", "8080") or "8080"

    @staticmethod
    def container_status(state: dict[str, Any]) -> tuple[str, str]:
        status = str(state.get("Status", "unknown")).lower()
        health = (state.get("Health") or {}).get("Status", "not available")
        if status == "running":
            if health == "healthy":
                return "RUNNING and healthy", "green"
            if health == "starting":
                return "STARTING (model is loading)", "yellow"
            if health == "unhealthy":
                return "RUNNING (health check failed)", "red"
            return "RUNNING", "green"
        if status == "created":
            return "NOT STARTED", "gray"
        if status == "exited":
            exit_code = state.get("ExitCode")
            if exit_code in (None, 0):
                return "STOPPED", "gray"
            return "FAILED", "yellow"
        if status == "dead":
            return "FAILED", "red"
        return status.upper(), "yellow"

    def explain_container_failure(self, output: str) -> None:
        if re.search(r"403|401|restricted|authorized list|gated|access to model", output, re.I):
            self.say("Hugging Face denied access to the configured model.", "red")
            self.say("Open the model page, request or accept access, then save an authorized token with option 10.", "yellow")
            self.say("If access is unavailable, choose a public model with option 7.", "yellow")
        elif re.search(r"model.*not found|repository.*not found|unknown model", output, re.I):
            self.say("llama.cpp could not find this model. Check the Hugging Face repository and quantization tag in option 7.", "yellow")
        elif "GGUF file not found" in output:
            self.say("Check that the selected local GGUF exists under models/manual, then choose it again with option 7.", "yellow")

    @staticmethod
    def container_failure_hint(output: str) -> str:
        if re.search(r"403|401|restricted|authorized list|gated|access to model", output, re.I):
            return "Last start failed: Hugging Face denied model access. Verify approval and the saved token, or choose a public model with option 7."
        if re.search(r"model.*not found|repository.*not found|unknown model", output, re.I):
            return "Last start failed: model repository not found. Check the repository and quantization in option 7."
        if "GGUF file not found" in output:
            return "Last start failed: local GGUF file not found. Select an existing file with option 7."
        return "The last container start failed. Choose option 4 to review its output, or option 1 to retry."

    def docker_requirement_issues(self) -> list[str]:
        """Check the Linux Docker engine and Compose features this project needs."""
        issues: list[str] = []
        if shutil.which("docker") is None:
            return ["Docker CLI is not installed. Install Docker Desktop (Windows) or Docker Engine (Linux)."]
        engine = self.docker("info", "--format", "{{.OSType}}", capture=True, quiet=True, timeout=15)
        if engine.returncode:
            detail = " ".join((engine.stdout or "").split())
            suffix = f" Docker said: {detail[-280:]}" if detail else ""
            issues.append("Docker Engine is unavailable. Start Docker Desktop or Docker Engine." + suffix)
            return issues
        engine_type = (engine.stdout or "").strip().lower()
        if engine_type != "linux":
            if self.windows:
                issues.append(f"Docker is running {engine_type or 'an unknown'} containers. This project requires Linux containers; switch Docker Desktop to Linux containers, then retry.")
            else:
                issues.append(f"Docker reports {engine_type or 'an unknown'} containers. This project requires a Linux Docker Engine.")
        compose = self.docker("compose", "version", capture=True, quiet=True, timeout=15)
        if compose.returncode:
            detail = " ".join((compose.stdout or "").split())
            suffix = f" Docker said: {detail[-280:]}" if detail else ""
            issues.append("Docker Compose v2 is unavailable. Update Docker Desktop or install the Compose plugin." + suffix)
        return issues

    def docker_ready(self) -> bool:
        issues = self.docker_requirement_issues()
        for issue in issues:
            self.say(issue, "red")
        return not issues

    def requirements_preflight(self, *, interactive: bool = True) -> bool:
        """Explain host prerequisites before opening the manager; allow an informed override."""
        self.say("\nBEFORE YOU START", "cyan")
        self.say("Required: Python 3.10+, a running Linux Docker Engine, and Docker Compose v2.")
        self.say("Needed to install or download: access to the selected image source and Hugging Face, plus free disk space.")
        self.say("Optional: NVIDIA GPU + Docker GPU access for CUDA. CPU mode works without these.")
        if self.windows:
            self.say("Windows setup: Docker Desktop must run Linux containers. CUDA additionally requires the Windows WSL 2 feature/kernel, the Windows NVIDIA driver, and Docker Desktop's WSL 2 engine (Settings > General > Use WSL 2 based engine > Apply & restart).")
            self.say("You do not need to install or open a separate Ubuntu/Kali WSL Linux distribution when launching with start.bat; Docker Desktop manages the Linux container environment.", "gray")
            wsl_engine = self.docker_desktop_wsl_engine_status()
            if wsl_engine == "enabled":
                self.say("Docker Desktop WSL 2 engine setting: enabled.", "green")
            elif wsl_engine == "disabled":
                self.say("Docker Desktop WSL 2 engine setting: disabled. CUDA GPU passthrough will not work until enabled and Docker Desktop is restarted.", "yellow")
            else:
                self.say("Docker Desktop WSL 2 engine setting: not confirmed from its local settings file; verify it in Settings > General.", "yellow")
            self.say("Kali/OpenCode needs no Linux NVIDIA driver or CUDA Toolkit; the CUDA runtime is inside the Docker image.", "gray")
        issues: list[str] = []
        if sys.version_info < (3, 10):
            issues.append(f"Python 3.10 or later is required; this launcher is using {sys.version.split()[0]}.")
        docker_issues = self.docker_requirement_issues()
        issues.extend(docker_issues)
        self.startup_compose_issue = ""
        if not docker_issues:
            self.say("Docker check: Linux Engine and Compose v2 are available.", "green")
            profile, mode = self.selected_backend(self.inspect())
            if self.windows and profile == "cuda" and self.docker_desktop_wsl_engine_status() == "disabled":
                issues.append("CUDA is selected, but Docker Desktop's WSL 2 engine setting is disabled. Enable Settings > General > Use WSL 2 based engine, select Apply & restart, or select CPU mode.")
            config = self.docker(*self.compose(profile, mode)[1:], "config", "--quiet", quiet=True, timeout=30)
            if config.returncode:
                detail = " ".join((config.stdout or "").split())
                self.startup_compose_issue = detail[-400:] or "Docker Compose returned an error without details."
                issues.append("The saved Docker Compose configuration is invalid. The exact profile and image choice will be checked again before install." + (f" Docker said: {self.startup_compose_issue}" if detail else ""))
            else:
                self.say(f"Compose check: {profile.upper()} / {mode} configuration is valid.", "green")
        try:
            free_gb = shutil.disk_usage(ROOT).free / (1024 ** 3)
            self.say(f"Free space where project and models are stored: {free_gb:.1f} GB (image/model needs vary).")
            if free_gb < 10:
                issues.append("Less than 10 GB is free where project and model files are stored; image/model downloads may fail or fill the drive.")
        except OSError:
            issues.append("Could not check free disk space.")
        if self.windows:
            system_drive = Path(os.environ.get("SystemDrive", "C:") + "\\")
            try:
                system_free_gb = shutil.disk_usage(system_drive).free / (1024 ** 3)
                if system_drive.drive.lower() != ROOT.drive.lower():
                    self.say(f"Free space on Windows system drive {system_drive.drive}: {system_free_gb:.1f} GB. Docker Desktop may store Linux images here.")
                if system_free_gb < 10:
                    issues.append(f"Less than 10 GB is free on Windows system drive {system_drive.drive}; Docker Desktop's Linux image storage may run out of space.")
            except OSError:
                issues.append("Could not check free space on the Windows system drive used by Docker Desktop.")
        ram_gb = None
        try:
            if self.windows:
                class MemoryStatus(ctypes.Structure):
                    _fields_ = [("length", ctypes.c_ulong), ("memory_load", ctypes.c_ulong), ("total_phys", ctypes.c_ulonglong), ("avail_phys", ctypes.c_ulonglong), ("total_page", ctypes.c_ulonglong), ("avail_page", ctypes.c_ulonglong), ("total_virtual", ctypes.c_ulonglong), ("avail_virtual", ctypes.c_ulonglong), ("avail_extended", ctypes.c_ulonglong)]
                memory = MemoryStatus()
                memory.length = ctypes.sizeof(memory)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
                    ram_gb = memory.total_phys / (1024 ** 3)
            else:
                ram_gb = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / (1024 ** 3)
        except (AttributeError, OSError, ValueError):
            pass
        if ram_gb is not None:
            self.say(f"System RAM: {ram_gb:.1f} GB. This is informational; model and context determine actual needs.")
        try:
            with urllib.request.urlopen("https://huggingface.co", timeout=4):
                self.say("Internet check: Hugging Face is reachable.", "green")
        except Exception:
            issues.append("Could not reach Hugging Face; model downloads may not work (proxy/firewall may also affect this check).")
        gpus, gpu_status = self.nvidia(check_docker=not docker_issues)
        if gpus:
            names = ", ".join(gpu["name"] for gpu in gpus)
            memory = ", ".join(f"{gpu['free']} MiB free / {gpu['total']} MiB" for gpu in gpus)
            if gpu_status == "available":
                self.say(f"CUDA check: PASS — {names} visible to Docker ({memory}).", "green")
            elif gpu_status == "unavailable":
                self.say(f"CUDA check: BLOCKED — Windows/Linux sees {names}, but the Docker GPU test failed. CPU mode remains available.", "yellow")
                self.show_cuda_setup_guidance()
            else:
                self.say(f"CUDA check: NOT RUN — {self.gpu_error or 'Docker is not ready'}.", "yellow")
        else:
            self.say(f"CUDA check: UNAVAILABLE — {self.gpu_error or 'no NVIDIA GPU/driver was detected'}. CPU mode remains available.", "gray")
        if not issues:
            self.say("CPU setup checks passed. CUDA is ready only when the CUDA check above says PASS. Model fit depends on the selected model and context size.", "green")
            self.say("These checks cannot guarantee future registry availability, model access, or that a model fits available RAM/VRAM.", "gray")
            return True
        self.say("\nCHECK THESE ITEMS", "yellow")
        for issue in issues:
            self.say(f"  - {issue}", "yellow")
        if not interactive or not sys.stdin.isatty():
            self.say("The manager is available. Review these checks before installing or starting llama.cpp.", "yellow")
            return True
        return self.ask("Continue to the manager anyway? [y/N]: ", "n").lower() in ("y", "yes")

    @staticmethod
    def diagnostic_tail(output: str, *, max_lines: int = 8, max_chars: int = 1800) -> str:
        """Keep the actionable end of command output while dropping progress noise."""
        cleaned = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output or "")
        lines = [line.strip() for line in cleaned.replace("\r", "\n").splitlines() if line.strip()]
        markers = ("error", "failed", "nvidia", "wsl", "kernel", "version", "oci", "runc", "denied", "adapter", "driver", "unknown")
        diagnostic = [line for line in lines if any(marker in line.lower() for marker in markers)]
        selected = diagnostic[-max_lines:] if diagnostic else lines[-max_lines:]
        return "\n".join(selected)[-max_chars:]

    def docker_desktop_wsl_engine_status(self) -> str:
        """Read Docker Desktop's saved WSL-engine setting when its config exposes it."""
        if not self.windows:
            return "not applicable"
        appdata = os.environ.get("APPDATA", "")
        if not appdata:
            return "not reported"
        docker_settings = Path(appdata) / "Docker"
        for path in (docker_settings / "settings-store.json", docker_settings / "settings.json"):
            try:
                settings = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                continue

            def find_setting(value: Any) -> bool | None:
                if isinstance(value, dict):
                    for key, item in value.items():
                        if key == "wslEngineEnabled":
                            if isinstance(item, dict):
                                item = item.get("value")
                            if isinstance(item, bool):
                                return item
                            if isinstance(item, str) and item.lower() in ("true", "false"):
                                return item.lower() == "true"
                        found = find_setting(item)
                        if found is not None:
                            return found
                elif isinstance(value, list):
                    for item in value:
                        found = find_setting(item)
                        if found is not None:
                            return found
                return None

            enabled = find_setting(settings)
            if enabled is not None:
                return "enabled" if enabled else "disabled"
        return "not reported"

    def _windows_gpu_context(self) -> dict[str, str]:
        """Collect read-only WSL and Docker facts to explain a Windows GPU handoff failure."""
        context = {"windows_build": "", "wsl_status": "", "docker_os": "", "docker_server_version": "", "compose_version": "", "docker_wsl_engine": ""}
        if not self.windows:
            return context
        context["docker_wsl_engine"] = self.docker_desktop_wsl_engine_status()
        try:
            version = sys.getwindowsversion()
            context["windows_build"] = f"{version.major}.{version.minor} (build {version.build})"
        except AttributeError:
            context["windows_build"] = "unavailable"
        if shutil.which("wsl") is None:
            context["wsl_status"] = "WSL command unavailable"
        else:
            wsl = self.run(["wsl", "--version"], capture=True, quiet=True, timeout=15)
            if wsl.returncode:
                wsl = self.run(["wsl", "--status"], capture=True, quiet=True, timeout=15)
            context["wsl_status"] = self.diagnostic_tail(wsl.stdout or "") or ("WSL status command failed" if wsl.returncode else "WSL status returned no details")
        docker_os = self.docker("info", "--format", "{{.OSType}}", capture=True, quiet=True, timeout=15)
        context["docker_os"] = (docker_os.stdout or "").strip() or ("unavailable" if docker_os.returncode else "unknown")
        server = self.docker("version", "--format", "{{.Server.Version}}", capture=True, quiet=True, timeout=15)
        context["docker_server_version"] = (server.stdout or "").strip() or "unavailable"
        compose = self.docker("compose", "version", "--short", capture=True, quiet=True, timeout=15)
        context["compose_version"] = (compose.stdout or "").strip() or "unavailable"
        return context

    def diagnose_cuda_failure(self, output: str, gpus: list[dict[str, str]]) -> dict[str, Any]:
        """Classify the common Windows Docker/WSL GPU startup failures and give next steps."""
        docker_output = self.diagnostic_tail(output)
        lowered = docker_output.lower()
        context = self._windows_gpu_context()
        docker_os = context.get("docker_os", "")
        if docker_os and docker_os not in ("linux", "unavailable", "unknown"):
            category = "windows_containers"
            summary = "Docker is using Windows containers; this project needs the Linux engine."
            steps = ["In Docker Desktop, switch to Linux containers, then rerun the GPU check."]
        elif context.get("docker_wsl_engine") == "disabled":
            category = "docker_wsl2_engine_disabled"
            summary = "Docker Desktop's WSL 2 engine is disabled; Windows CUDA GPU passthrough requires it."
            steps = ["In Docker Desktop, open Settings > General, enable Use WSL 2 based engine, then select Apply & restart.", "A separate Ubuntu/Kali WSL distribution is not required when you launch this project from Windows.", "After Docker Desktop restarts, run `wsl --update` and `wsl --shutdown` in PowerShell if the GPU test still fails."]
        elif any(token in lowered for token in ("no adapters were found", "no adapters found", "gpu access blocked by the operating system")):
            category = "wsl_gpu_adapter_unavailable"
            summary = "WSL could not expose the NVIDIA GPU to the Docker Linux engine."
            steps = ["Update the Windows NVIDIA driver and WSL kernel.", "Run `wsl --update`, then `wsl --shutdown` in PowerShell.", "Quit and restart Docker Desktop; restart Windows if the driver was just installed."]
        elif any(token in lowered for token in ("nvidia-container-cli: initialization error", "driver error", "failed to process request")):
            category = "nvidia_runtime_initialization"
            summary = "The NVIDIA container runtime could not initialize the Windows GPU through WSL."
            steps = ["Install/update the NVIDIA Windows display driver and update WSL.", "Run `wsl --update`, then `wsl --shutdown` in PowerShell.", "Quit and restart Docker Desktop; restart Windows if the driver was just installed."]
        elif any(token in lowered for token in ("pull access denied", "failed to pull", "error pulling image", "failed to resolve reference", "manifest unknown", "no matching manifest", "pull rate limit", "too many requests", "unauthorized", "i/o timeout", "no such host", "tls handshake timeout", "connection refused")):
            category = "test_image_network"
            summary = "Docker could not retrieve or reach the CUDA test image; GPU passthrough was not verified."
            steps = ["Check Docker Desktop proxy/firewall settings and access to Docker Hub, then retry the GPU check."]
        elif any(token in lowered for token in ("oci runtime create failed", "runc create failed", "prestart hook", "failed to create task", "failed to create shim task")):
            category = "oci_gpu_initialization"
            summary = "Docker reached the Linux OCI runtime, but it could not initialize the GPU-enabled container."
            steps = ["Update the NVIDIA Windows driver and WSL kernel.", "Run `wsl --update`, then `wsl --shutdown` in PowerShell.", "Quit and restart Docker Desktop; reboot Windows if the driver or WSL was just updated.", "Retry the exact Docker GPU test shown below and retain its complete stderr if it still fails."]
        else:
            category = "docker_gpu_test_failed"
            summary = "The Docker CUDA test container failed before GPU access could be confirmed."
            steps = ["Check the complete Docker error below, then update the Windows NVIDIA driver and WSL if it reports an OCI, runtime, or driver initialization error."]
        result: dict[str, Any] = {
            "state": "blocked",
            "category": category,
            "summary": summary,
            "host_gpus": [gpu.get("name", "NVIDIA GPU") for gpu in gpus],
            "driver": gpus[0].get("driver", "") if gpus else "",
            "windows_build": context.get("windows_build", ""),
            "docker_os": docker_os,
            "docker_server_version": context.get("docker_server_version", ""),
            "compose_version": context.get("compose_version", ""),
            "docker_wsl_engine": context.get("docker_wsl_engine", ""),
            "wsl_status": context.get("wsl_status", ""),
            "docker_output": docker_output or "Docker returned no diagnostic output.",
            "next_steps": steps,
            "test_command": "docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi -L",
        }
        return result

    def nvidia(self, *, check_docker: bool = True, force: bool = False) -> tuple[list[dict[str, str]], str]:
        if check_docker and self.gpu_cache is not None:
            if not force:
                return self.gpu_cache
        query = ["--query-gpu=name,driver_version,memory.total,memory.free", "--format=csv,noheader,nounits"]
        result = self.run(["nvidia-smi", *query], capture=True, quiet=True, timeout=15)
        if result.returncode and self.windows:
            program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            nvidia_smi = program_files / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe"
            if nvidia_smi.is_file():
                result = self.run([str(nvidia_smi), *query], capture=True, quiet=True, timeout=15)
        gpus: list[dict[str, str]] = []
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                parts = [part.strip() for part in line.split(",")]
                if len(parts) >= 4:
                    gpus.append({"name": parts[0], "driver": parts[1], "total": parts[2], "free": parts[3]})
        if not gpus:
            detail = self.diagnostic_tail(result.stdout or "", max_lines=4, max_chars=500)
            self.gpu_error = "No NVIDIA GPU was reported by nvidia-smi. On Windows, install/update the NVIDIA display driver and restart Windows." if self.windows else "No NVIDIA GPU was reported by nvidia-smi. Install the NVIDIA driver on this Linux host."
            if detail and "command not found" not in detail.lower():
                self.gpu_error += f"\nWindows/Linux command output: {detail}"
            found = ([], "not detected")
            self.cuda_diagnostics = {
                "state": "unavailable",
                "category": "host_gpu_not_detected",
                "summary": self.gpu_error,
                "host_gpus": [],
                "driver": "",
                "docker_os": "",
                "wsl_status": "",
                "docker_output": "",
                "next_steps": ["Install/update the NVIDIA display driver on Windows and restart Windows." if self.windows else "Install the NVIDIA driver on this Linux host."],
                "test_command": "",
            }
            if check_docker:
                self.gpu_cache = found
            return found
        if not check_docker:
            self.gpu_error = ""
            self.cuda_diagnostics = {
                "state": "not_checked",
                "category": "docker_gpu_not_checked",
                "summary": "The host NVIDIA GPU is visible; Docker GPU passthrough has not been tested yet.",
                "host_gpus": [gpu.get("name", "NVIDIA GPU") for gpu in gpus],
                "driver": gpus[0].get("driver", ""),
                "docker_os": "",
                "wsl_status": "",
                "docker_output": "",
                "next_steps": [],
                "test_command": "",
            }
            return gpus, "not checked"
        self.say("Checking Docker GPU access with a CUDA test container. This may download its test image...", "gray")
        test = self.docker("run", "--rm", "--pull=missing", "--gpus", "all", "nvidia/cuda:12.6.3-base-ubuntu22.04", "nvidia-smi", "-L", capture=True, timeout=180)
        if test.returncode == 0:
            self.gpu_error = ""
            self.cuda_diagnostics = {
                "state": "ready",
                "category": "docker_gpu_ready",
                "summary": f"Docker can see {gpus[0].get('name', 'the NVIDIA GPU')}.",
                "host_gpus": [gpu.get("name", "NVIDIA GPU") for gpu in gpus],
                "driver": gpus[0].get("driver", ""),
                "docker_os": "linux",
                "wsl_status": "",
                "docker_output": self.diagnostic_tail(test.stdout or "", max_lines=4, max_chars=500),
                "next_steps": [],
                "test_command": "docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi -L",
            }
        else:
            self.cuda_diagnostics = self.diagnose_cuda_failure(test.stdout or "", gpus)
            self.gpu_error = f"{self.cuda_diagnostics['summary']}\nDocker output:\n{self.cuda_diagnostics['docker_output']}"
            if test.returncode == 124:
                self.cuda_diagnostics["category"] = "docker_gpu_test_timeout"
                self.cuda_diagnostics["summary"] = "The CUDA test exceeded three minutes; Docker GPU access remains unverified."
                self.cuda_diagnostics["next_steps"] = ["Check Docker Desktop's network/proxy and image storage, then retry.", "If WSL or the NVIDIA driver was just updated, run `wsl --shutdown` and restart Docker Desktop."]
                self.gpu_error = f"{self.cuda_diagnostics['summary']}\nDocker output:\n{self.cuda_diagnostics['docker_output']}"
        found = (gpus, "available" if test.returncode == 0 else "unavailable")
        self.gpu_cache = found
        return found

    def show_cuda_setup_guidance(self) -> None:
        if self.windows:
            diagnostic = self.cuda_diagnostics
            self.say(f"CUDA diagnosis: {diagnostic.get('summary', 'Docker GPU access is unavailable.')}", "yellow")
            if diagnostic.get("docker_os"):
                self.say(f"Docker engine type: {diagnostic['docker_os']}", "gray")
            if diagnostic.get("windows_build"):
                self.say(f"Windows build: {diagnostic['windows_build']}", "gray")
            if diagnostic.get("docker_server_version"):
                self.say(f"Docker Engine version: {diagnostic['docker_server_version']}", "gray")
            if diagnostic.get("compose_version"):
                self.say(f"Docker Compose version: {diagnostic['compose_version']}", "gray")
            if diagnostic.get("docker_wsl_engine"):
                self.say(f"Docker Desktop WSL 2 engine setting: {diagnostic['docker_wsl_engine']}", "gray")
            if diagnostic.get("driver"):
                self.say(f"Windows NVIDIA driver: {diagnostic['driver']}", "gray")
            if diagnostic.get("wsl_status"):
                self.say(f"WSL status: {diagnostic['wsl_status']}", "gray")
            if diagnostic.get("docker_output"):
                self.say("Full Docker GPU test detail:", "yellow")
                self.say(str(diagnostic["docker_output"]), "gray")
            for step in diagnostic.get("next_steps", []):
                self.say(f"Next: {step}", "yellow")
            self.say("Install/update the NVIDIA display driver on Windows: https://www.nvidia.com/drivers/", "yellow")
            self.say("Docker Desktop: Settings > General > enable Use WSL 2 based engine, then Apply & restart. In PowerShell, run `wsl --update` then `wsl --shutdown` if needed. Reboot Windows if the driver was just installed.", "yellow")
            self.say("You do not need a separate Ubuntu/Kali WSL distribution to launch this project from Windows.", "gray")
            self.say("Verify with the exact command: `docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi -L`.", "cyan")
            self.say("Do not install a Linux NVIDIA driver or CUDA Toolkit in Kali for this setup. Docker runs the CUDA image; OpenCode in WSL only connects to the server.", "gray")
        else:
            self.say("Install the NVIDIA Container Toolkit on this Linux host, configure Docker, and restart Docker Engine.", "yellow")
            self.say("Guide: https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html", "cyan")

    def recheck_cuda_readiness(self) -> bool:
        """Refresh the read-only CUDA probe and display its diagnosis without installing anything."""
        self.gpu_cache = None
        gpus, status = self.nvidia(force=True)
        if gpus and status == "available":
            self.say(f"CUDA check passed: Docker can use {gpus[0].get('name', 'the NVIDIA GPU')} (driver {gpus[0].get('driver', 'unknown')}).", "green")
            return True
        self.say(f"CUDA remains unavailable: {self.cuda_diagnostics.get('summary', self.gpu_error or 'NVIDIA GPU access could not be verified.')}", "yellow")
        if self.windows or gpus:
            self.show_cuda_setup_guidance()
        return True

    def compose(self, profile: str, mode: str) -> list[str]:
        files = ["docker/docker-compose.yml"]
        if profile == "cuda":
            files.append("docker/docker-compose.cuda.yml")
        if mode == "prebuilt":
            files.append(f"docker/docker-compose.prebuilt{'.cuda' if profile == 'cuda' else ''}.yml")
        args = ["docker", "compose", "--env-file", ".env"]
        for file in files:
            args.extend(("-f", file))
        return args

    def published_host_ports(self) -> set[int] | None:
        """Return host ports published by other running containers."""
        result = self.docker("ps", "--format", "{{.Names}}\t{{.Ports}}")
        if result.returncode:
            return None
        ports: set[int] = set()
        for line in result.stdout.splitlines():
            name, separator, mappings = line.partition("\t")
            if not separator or name.strip() == "llama-cpp":
                continue
            for mapping in mappings.split(","):
                host, arrow, _ = mapping.strip().partition("->")
                if arrow and host.rsplit(":", 1)[-1].isdigit():
                    ports.add(int(host.rsplit(":", 1)[-1]))
        return ports

    def port_in_use(
        self,
        port: int,
        *,
        published: set[int] | None = None,
        own_port: int | None = None,
        reserved: set[int] | None = None,
    ) -> bool:
        if reserved and port in reserved:
            return True
        if published is None:
            for container in self.docker("ps", "--filter", f"publish={port}", "--format", "{{.Names}}").stdout.splitlines():
                if container.strip() and container.strip() != "llama-cpp":
                    return True
        elif port in published:
            return True
        # Compose replaces the llama-cpp container during a model/backend
        # change. Its own existing mapping is reusable once Compose removes it.
        if own_port == port:
            return False
        try:
            with socket.socket() as sock:
                if self.windows and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                sock.bind(("0.0.0.0", port))
                return False
        except OSError:
            return True

    def prepare_legacy_cache(self, *, quiet: bool = False) -> None:
        self.ensure_model_dirs()
        running = self.inspect()
        if running and (running.get("State") or {}).get("Running") and any((ROOT / path).exists() for path in ("cache/llama.cpp", "cache/huggingface")):
            if not quiet:
                self.say("Stopping llama.cpp briefly to organize existing downloads under ./models...")
            self.docker("stop", "--time", "10", "llama-cpp", quiet=quiet)
        for source, target in ((ROOT / "cache/llama.cpp", ROOT / "models/downloaded/llama.cpp"), (ROOT / "cache/huggingface", ROOT / "models/downloaded/huggingface")):
            if not source.exists():
                continue
            target.mkdir(parents=True, exist_ok=True)
            for item in source.iterdir():
                destination = target / item.name
                if not destination.exists():
                    shutil.move(str(item), str(destination))
                elif item.is_dir() and destination.is_dir():
                    shutil.copytree(item, destination, dirs_exist_ok=True)
                    shutil.rmtree(item)
                elif item.is_file() and destination.is_file() and item.stat().st_size == destination.stat().st_size:
                    item.unlink()
                else:
                    if not quiet:
                        self.say(f"Kept conflicting legacy cache item at {item}.", "yellow")
            try:
                source.rmdir()
            except OSError:
                pass

    def start_compose(self, profile: str, mode: str, *, build: bool, quiet: bool = False) -> bool:
        env = self.env()
        try:
            context = int(env.get("LLAMA_CTX", "8192"))
            parallel = int(env.get("LLAMA_PARALLEL", "1"))
            if context < 0 or parallel < 1:
                raise ValueError
        except ValueError:
            self.say("Set LLAMA_CTX to a nonnegative integer and LLAMA_PARALLEL to a positive integer in .env.", "red")
            return False
        # Compose gives inherited variables priority over --env-file. Apply the
        # manager's saved settings when recreating the service.
        os.environ["LLAMA_CTX"] = str(context)
        os.environ["LLAMA_PARALLEL"] = str(parallel)
        if "HF_TOKEN" in env:
            os.environ["HF_TOKEN"] = env["HF_TOKEN"]
        try:
            preferred = int(os.environ.get("LLAMA_PORT") or env.get("LLAMA_PORT") or "8080")
        except ValueError:
            if not quiet:
                self.say("LLAMA_PORT must be a number from 1 to 65535.", "red")
            return False
        if not 1 <= preferred <= 65535:
            if not quiet:
                self.say("LLAMA_PORT must be a number from 1 to 65535.", "red")
            return False
        os.environ["LLAMA_BIND"] = env.get("LLAMA_BIND") or "127.0.0.1"
        self.prepare_legacy_cache(quiet=quiet)
        command = self.compose(profile, mode)
        from llama_chat import ChatTools, lan_api_key, local_binding, requested_tools, saved_prompts, saved_tool_names

        os.environ["LLAMA_CHAT_REQUESTED_TOOLS"] = ",".join(sorted(requested_tools(env)))
        existing = self.inspect()
        prompts = saved_prompts()
        names = saved_tool_names()
        api_key = lan_api_key(env, self.lan_chat_key)
        os.environ["LLAMA_CHAT_ALLOW_UNAUTHENTICATED_TOOLS"] = "true" if local_binding(env) else "false"
        chat_tools = ChatTools(self).prepare(env, self.image_for(profile, mode), prompts, names, api_key=api_key)
        os.environ["LLAMA_CHAT_ACTIVE_NAMES"] = json.dumps({tool: names[tool] for tool in chat_tools})
        os.environ["LLAMA_CHAT_ACTIVE_PROMPTS"] = json.dumps({tool: prompts[tool] for tool in chat_tools})
        os.environ["LLAMA_CHAT_ACTIVE_TOOLS"] = ",".join(chat_tools)
        os.environ["LLAMA_CHAT_UI_MCP"] = "true" if chat_tools else "false"
        if chat_tools:
            command.extend(("-f", "docker/docker-compose.chat.yml"))
        existing_state = (existing or {}).get("State") or {}
        own_port = int(self.container_port(existing)) if self.container_port(existing).isdigit() and existing_state.get("Running") else None
        published_ports = self.published_host_ports()
        reserved_ports: set[int] = set()
        search_is_registered = (
            "SEARXNG_PORT" in env
            or (ROOT / ".data" / "searxng").exists()
            or self.docker("inspect", "llama-cpp-searxng", quiet=True).returncode == 0
        )
        if search_is_registered:
            try:
                other_service_port = int(env.get("SEARXNG_PORT", "8888"))
                if 1 <= other_service_port <= 65535:
                    reserved_ports.add(other_service_port)
            except ValueError:
                pass
        router = self.env().get("LLAMA_ROUTER_MODE", "false").lower() in ("true", "yes", "1", "on")
        for offset in range(65535):
            port = (preferred - 1 + offset) % 65535 + 1
            if self.port_in_use(port, published=published_ports, own_port=own_port, reserved=reserved_ports):
                if not quiet:
                    self.say(f"Port {port} is occupied or reserved for another service. Trying {port + 1 if port < 65535 else 1}...", "yellow")
                continue
            os.environ["LLAMA_PORT"] = str(port)
            if router:
                # Router mode must not carry a single-model --hf-file override
                # into every child server it spawns; a stale LLAMA_ARG_HF_FILE
                # in .env makes each download "succeed" instantly with no bytes
                # (llama-server applies it as --hf-file to any repo).
                os.environ["LLAMA_ROUTER_MODE"] = "true"
                os.environ["LLAMA_MODEL"] = ""
                os.environ["LLAMA_ARG_HF_FILE"] = ""
                self.set_env({"LLAMA_ROUTER_MODE": "true", "LLAMA_MODEL": "", "LLAMA_ARG_HF_FILE": ""})
            if not quiet:
                self.say(f"Starting llama.cpp on host port {port}...", "cyan")
            args = [*command, "up", "-d", "--force-recreate"]
            args.append("--build" if build else "--no-build")
            compose_env = {**os.environ, "LLAMA_CHAT_COMPOSE_API_KEY": api_key}
            result = self.run(args, capture=True, env=compose_env)
            if result.stdout and not quiet:
                print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
            if result.returncode == 0:
                actual = self.container_port()
                if not actual.isdigit():
                    if not quiet:
                        self.say("Docker started the container but did not publish container port 8080 to the host.", "red")
                        self.say("The service cannot be reached from Windows, Linux, or WSL. Review the resolved Compose port mapping.", "yellow")
                    return False
                # .env is the shared port registry consumed by Compose and
                # helper integrations. Always persist Docker's actual mapping,
                # including when an environment override was taken at launch.
                os.environ["LLAMA_PORT"] = actual
                if self.env().get("LLAMA_PORT") != actual:
                    self.set_env({"LLAMA_PORT": actual})
                    if not quiet:
                        self.say(f"Port {actual} saved in .env for future starts and integrations.", "green")
                profile_mode = f"{profile}-{mode}"
                (ROOT / ".backend").write_text(profile_mode + "\n", encoding="utf-8")
                (ROOT / ".image-mode").write_text(mode + "\n", encoding="utf-8")
                self.start_configured_voice()
                return True
            output = result.stdout or ""
            if re.search(r"port is already allocated|address already in use|ports are not available|failed to bind host port|only one usage of each socket address|cannot assign requested address", output, re.I):
                if not quiet:
                    self.say(f"Docker could not bind port {port}. Trying another port...", "yellow")
                continue
            if not quiet:
                self.say(f"Docker Compose could not start llama.cpp on port {port} (exit code {result.returncode}).", "red")
            return False
        if not quiet:
            self.say(f"Could not find an available host port after checking the full TCP port range starting at {preferred}.", "red")
        return False

    def model_cache_info(self, model: str) -> dict[str, Any]:
        """Find completed files for this repository and, when tagged, this quantization."""
        if model.lower().endswith(".gguf"):
            relative = model.removeprefix("/models/").removeprefix("models/")
            path = ROOT / "models" / relative
            size = path.stat().st_size if path.is_file() else 0
            return {"cached": bool(size), "repo_cached": bool(size), "size": size, "repo_size": size, "files": [path] if size else [], "variant_match": bool(size), "partial": False, "partial_size": 0, "partial_files": []}

        repo, _, variant = model.partition(":")
        cache_key = "models--" + repo.replace("/", "--")
        found: list[Path] = []
        partials: list[Path] = []
        for root in (ROOT / "models/downloaded/huggingface/hub" / cache_key, ROOT / "cache/huggingface/hub" / cache_key):
            if not root.is_dir():
                continue
            for path in root.glob("snapshots/*/**/*.gguf"):
                if _hub_cache_file_available(path) and not path.name.lower().startswith("mmproj"):
                    found.append(path)
            partials.extend(path for suffix in ("*.incomplete", "*.part") for path in root.rglob(suffix) if path.is_file())
        prefix = repo.replace("/", "_") + "_"
        for root in (ROOT / "models/downloaded/llama.cpp", ROOT / "cache/llama.cpp"):
            if not root.is_dir():
                continue
            found.extend(path for path in root.glob(prefix + "*.gguf") if path.is_file())
            partials.extend(path for suffix in (prefix + "*.incomplete", prefix + "*.part") for path in root.glob(suffix) if path.is_file())
            # llama.cpp uses the Hugging Face hub-cache layout under LLAMA_CACHE:
            # <cache>/models--user--repo/snapshots/<commit>/file.gguf, where the
            # snapshot files are symlinks to content in blobs/. On Windows those
            # symlinks can surface as broken 0-byte stubs even though the blob
            # content is present, so availability is judged through the blob.
            hub_root = root / cache_key
            if hub_root.is_dir():
                for path in hub_root.glob("snapshots/*/**/*.gguf"):
                    if _hub_cache_file_available(path) and not path.name.lower().startswith("mmproj"):
                        found.append(path)
                partials.extend(path for suffix in ("*.incomplete", "*.part") for path in hub_root.rglob(suffix) if path.is_file())
        unique = list(dict.fromkeys(found))
        if variant:
            pattern = re.compile(rf"(?<![A-Z0-9]){re.escape(variant)}(?![A-Z0-9])", re.I)
            matched = [path for path in unique if pattern.search(path.name)]
        else:
            matched = unique
        size = sum(_hub_cache_file_size(path) for path in matched)
        repo_size = sum(_hub_cache_file_size(path) for path in unique)
        partial_size = sum(path.stat().st_size for path in partials if path.is_file())
        return {"cached": bool(matched), "repo_cached": bool(unique), "size": size, "repo_size": repo_size, "files": matched, "variant_match": bool(matched), "partial": bool(partials), "partial_size": partial_size, "partial_files": partials}

    def model_cached(self, model: str) -> bool:
        return bool(self.model_cache_info(model)["cached"])

    def server_api_key(self) -> str:
        return self.container_env(self.inspect()).get("LLAMA_API_KEY", "")

    def router_model_status(self, base_url: str, model: str) -> tuple[str, bool]:
        """Return the router's reported state and whether the model is in its cache list."""
        with download.open_router(base_url + "/models", timeout=10, api_key=self.server_api_key()) as response:
            payload = json.load(response)
        entries = payload.get("data", []) if isinstance(payload, dict) else []
        for item in entries if isinstance(entries, list) else []:
            if not isinstance(item, dict) or str(item.get("id", item.get("model", ""))).lower() != model.lower():
                continue
            status = item.get("status", {})
            if isinstance(status, dict):
                value = str(status.get("value", "unknown")).lower()
                if status.get("failed"):
                    value = "failed"
            else:
                value = str(status or "unknown").lower()
            return value, True
        return "not listed", False

    def check_model_access(self, model: str) -> bool:
        if not model or model.lower().endswith(".gguf") or self.model_cached(model):
            return True
        repo = model.split(":", 1)[0]
        request = urllib.request.Request(f"https://huggingface.co/api/models/{repo}")
        token = self.env().get("HF_TOKEN", "")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                if response.status == 200:
                    return True
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                self.say(f"Hugging Face denied access to {repo}.", "red")
                self.say(f"Open https://huggingface.co/{repo}, sign in, and request or accept access if the repository is gated.", "yellow")
                if token:
                    self.say("The saved token is being used, but its account may not have access. Verify the token belongs to the approved account, or choose another model with option 7.", "yellow")
                else:
                    self.say("After access is granted, save an authorized token with option 10, then retry.", "yellow")
                return False
            if exc.code == 404:
                self.say(f"Hugging Face repository {repo} was not found. Check the repository name in option 7.", "red")
                return False
            self.say(f"Could not verify access to {repo} (HTTP {exc.code}). Check the repository and retry.", "yellow")
            return False
        except (urllib.error.URLError, TimeoutError) as exc:
            self.say(f"Could not verify Hugging Face access for {repo}: {exc}", "yellow")
            self.say("Check the internet connection and retry. The service was not restarted.", "yellow")
            return False
        return False

    def local_models(self) -> list[Path]:
        paths = list((ROOT / "models/manual").rglob("*.gguf")) if (ROOT / "models/manual").exists() else []
        paths += list((ROOT / "models").glob("*.gguf"))
        return sorted((p for p in paths if not p.name.lower().startswith("mmproj")), key=lambda p: str(p).lower())

    def hf_variants(self, repo: str) -> list[dict[str, Any]]:
        url = f"https://huggingface.co/api/models/{repo}/tree/main?recursive=true&expand=true"
        request = urllib.request.Request(url)
        token = self.env().get("HF_TOKEN", "")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(request, timeout=30) as response:
            entries = json.load(response)
        files = {str(item.get("path", "")): int(item.get("size") or 0) for item in entries if isinstance(item, dict) and item.get("path")}
        result = []
        for path, size in files.items():
            parts = path.split("/")
            low = path.lower()
            if not low.endswith(".gguf") or "mmproj" in low or any(re.match(r"(?i)^(maya|strata|unsloth|patch.*)$", part) for part in parts[:-1]):
                continue
            shard = re.search(r"-(\d{5})-of-(\d{5})\.gguf$", path, re.I)
            if shard:
                if shard.group(1) != "00001":
                    continue
                stem, count = path[: -len(shard.group(0))], int(shard.group(2))
                prefix = re.compile(re.escape(stem) + rf"-\d{{5}}-of-{count:05d}\.gguf$", re.I)
                siblings = [(name, amount) for name, amount in files.items() if prefix.fullmatch(name)]
                if len(siblings) != count:
                    continue
                size = sum(amount for _, amount in siblings)
                name = Path(stem).name
                if repo.lower() == "huihui-ai/huihui-deepseek-v4.1-flash-1017-abliterated-gguf":
                    name = parts[0]
                count_label = count
            else:
                name, count_label = Path(path).stem, 1
            result.append({"name": name, "path": path, "size": size, "parts": count_label})
        result.sort(key=lambda row: (0 if row["name"] == "UD-IQ1_S" else 1 if row["name"] == "UD-IQ1_M" else 2, row["name"].lower()))
        return result[:80]

    @staticmethod
    def format_size(size: int) -> str:
        if size >= 1024**3:
            return f"{size / 1024**3:.1f} GB"
        if size >= 1024**2:
            return f"{size / 1024**2:.0f} MB"
        return "unknown size" if size == 0 else f"{size / 1024:.0f} KB"

    def choose_variant(self, repo: str) -> tuple[str, str] | None:
        self.say(f"\nAvailable standalone GGUF variants for {repo}", "cyan")
        try:
            variants = self.hf_variants(repo)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
            self.say(f"Could not load the Hugging Face file list: {exc}", "yellow")
            tag = self.ask("Enter a quantization tag (for example Q4_K_M), or leave blank to cancel: ")
            return (":" + tag.lstrip(":"), "") if tag else None
        if not variants:
            self.say("No complete standalone GGUF files were found. Patch files and auxiliary projectors are excluded.", "yellow")
            return None
        self.say(f"  {'No.':>3}  {'MODEL VARIANT':<42} {'DOWNLOAD SIZE':>13} {'FILES':>8}", "cyan")
        self.say(f"  {'---':>3}  {'-'*42} {'-'*13} {'-'*8}", "gray")
        for index, row in enumerate(variants, 1):
            count = f"{row['parts']} parts" if row["parts"] > 1 else "1 file"
            self.say(f"  {index:3}. {row['name'][:42]:<42} {self.format_size(row['size']):>13} {count:>8}")
        if repo.lower() == "huihui-ai/huihui-deepseek-v4.1-flash-1017-abliterated-gguf":
            self.say("These quantizations belong to the same very large model, not different parameter sizes.", "yellow")
        answer = self.ask("Choose a model number, enter a quantization tag, or 0 to cancel: ")
        if answer == "0" or not answer:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(variants):
            selected = variants[int(answer) - 1]
            self.say(f"Selected {selected['name']}, {self.format_size(selected['size'])} total.", "green")
            return "", selected["path"]
        if re.fullmatch(r"[A-Za-z0-9_.-]+", answer):
            return ":" + answer.lstrip(":"), ""
        self.say("Enter a listed number or a quantization tag such as Q4_K_M.", "yellow")
        return None

    def choose_model(self, *, router: bool = False) -> str | None:
        self.ensure_env()
        env = self.env()
        configured = env.get("LLAMA_MODEL", "")
        local = self.local_models()
        self.ensure_model_dirs()
        self.say("\nMODEL SETUP", "cyan")
        self.say("Model files can take significant time and disk space to download.", "yellow")
        self.say("Downloaded models: ./models/downloaded | Your own GGUF files: ./models/manual")
        if router:
            self.say("Router mode stays enabled. The selected model will download into its cache and become available automatically.", "cyan")
        self.say("For OpenCode, choose the Qwen2.5 Coder 7B recommendation when your memory can hold its ~4.7 GB model file. The 1.5B option is basic chat only and often cannot follow coding-agent or tool instructions.", "yellow")
        for index, (label, model, size) in enumerate(SUGGESTIONS, 1):
            cache = "cached locally" if self.model_cached(model) else f"download required, about {self.format_size(size)}"
            self.say(f"  {index}. {label} [{cache}]\n     {model}")
        options: list[tuple[str, str]] = [
            ("1", "Use suggested Qwen coding model (best fit for OpenCode)"),
            ("2", "Use suggested DeepSeek basic-chat model"),
            ("3", "Use suggested Qwen vision model"),
        ]
        suggested_models = {str(index): model for index, (_label, model, _size) in enumerate(SUGGESTIONS, 1)}
        if configured:
            cache = "cached locally" if self.model_cached(configured) else "selecting it downloads model files"
            self.say(f"Configured model: {configured} [{cache}]")
            configured_choice = str(len(options) + 1)
            options.append((configured_choice, "Use currently configured model"))
        else:
            configured_choice = ""
        custom = str(len(options) + 1); options.append((custom, "Enter a different Hugging Face model"))
        local_choice = str(len(options) + 1); options.append((local_choice, f"Use a local GGUF file [{len(local)} found]"))
        defer = str(len(options) + 1); options.append((defer, "Defer setup and exit without starting"))
        for number, label in options:
            self.say(f"  {number}. {label}")
        default = configured_choice if configured and self.model_cached(configured) else "1"
        choice = self.ask(f"Choose [1-{defer}] (default {default}): ", default)
        hf_file = ""
        if choice in suggested_models:
            model = suggested_models[choice]
        elif configured and choice == configured_choice:
            model = configured
        elif choice == custom:
            model = self.ask("Hugging Face model (user/model or user/model:quantization): ")
            if not re.fullmatch(r"[^/\s]+/[^/\s]+(?::[^/\s]+)?", model):
                self.say("Enter a model in the form user/model or user/model:quantization.", "yellow")
                return None
            if router and ":" not in model:
                tag = self.ask("Quantization tag [Q4_K_M]: ", "Q4_K_M")
                model += ":" + tag.lstrip(":")
            elif ":" not in model:
                variant = self.choose_variant(model)
                if not variant:
                    return None
                tag, hf_file = variant
                model += tag
        elif choice == local_choice:
            if not local:
                self.say("No local GGUF files found. Add one under ./models/manual first.", "yellow")
                return None
            for index, path in enumerate(local, 1):
                self.say(f"  {index}. {path.relative_to(ROOT).as_posix()}")
            selected = self.ask("Select a local model number: ")
            if not selected.isdigit() or not 1 <= int(selected) <= len(local):
                self.say("That model number is not in the list.", "yellow")
                return None
            model = local[int(selected) - 1].relative_to(ROOT).as_posix()
            hf_file = ""
        elif choice == defer:
            self.say("Model setup deferred. No model was downloaded and no service was started.", "yellow")
            return None
        else:
            self.say(f"Choose a number from 1 to {defer}.", "yellow")
            return None
        if router:
            self.set_env({"LLAMA_ROUTER_MODE": "true", "LLAMA_ARG_HF_FILE": ""})
        elif configured and choice == configured_choice:
            hf_file = env.get("LLAMA_ARG_HF_FILE", "")
        self.set_env({"LLAMA_MODEL": model, "LLAMA_ARG_HF_FILE": hf_file})
        self.say(f"Selected model: {model}", "green")
        if not self.model_cached(model):
            self.say("Model files will download during the first server start.", "yellow")
        return model

    def wait_ready(self, *, max_seconds: int = 600) -> bool:
        self.say("\n[ STARTING ]", "yellow")
        self.say("Waiting for llama.cpp to load. Press X to cancel and stop the service.")
        container = self.inspect()
        container_id = str((container or {}).get("Id", "llama-cpp"))
        started = time.monotonic()
        next_report = started + 10
        while time.monotonic() - started < max_seconds:
            container = self.inspect()
            state = (container or {}).get("State", {})
            status = state.get("Status", "missing")
            health = (state.get("Health") or {}).get("Status", "starting")
            if status in ("exited", "dead", "restarting"):
                self.say("\nThe llama.cpp container stopped before becoming ready. Recent output:", "red")
                logs = self.docker("logs", "--tail=100", "llama-cpp").stdout
                if logs:
                    print(logs, end="" if logs.endswith("\n") else "\n")
                    self.explain_container_failure(logs)
                return False
            if status == "running" and health == "healthy":
                self.say("\nLLAMA.CPP IS READY", "green")
                port = self.container_port(container) or self.env().get("LLAMA_PORT", "8080")
                self.say(f"Service: running and healthy\nAddress: http://localhost:{port}\nAPI: http://localhost:{port}/v1\nModels: http://localhost:{port}/v1/models\nLogs: docker logs -f llama-cpp\nStop: stop.bat / ./stop.sh", "green")
                return True
            now = time.monotonic()
            if now >= next_report:
                elapsed = int(now - started)
                self.say(f"\nStill starting after {elapsed}s. Container: {status}; health: {health}.", "yellow")
                output = self.docker("logs", "--since", "10s", "--tail=30", container_id).stdout.strip()
                if output:
                    self.say("SERVER ACTIVITY", "cyan")
                    print(output)
                progress = self.docker(
                    "exec", container_id, "sh", "-c",
                    'curl -fsSN --max-time 1 -H "Authorization: Bearer ${LLAMA_API_KEY:-}" http://127.0.0.1:8080/models/sse',
                ).stdout
                event = next((line for line in reversed(progress.splitlines()) if '"event":"download_progress"' in line.replace(" ", "")), "")
                if event:
                    try:
                        payload = json.loads(event[event.find("{"):])
                        counters = payload.get("data", {}).get("progress", payload.get("progress", {})) if isinstance(payload.get("data", {}), dict) else payload.get("data", [])
                        if isinstance(counters, dict):
                            counters = list(counters.values())
                        done = sum(int(item.get("done", 0)) for item in counters if isinstance(item, dict))
                        total = sum(int(item.get("total", 0)) for item in counters if isinstance(item, dict))
                        if total > 0:
                            percent = min(100, done * 100 // total)
                            filled = percent * 24 // 100
                            self.say(f"MODEL DOWNLOAD  [{'#' * filled}{'.' * (24 - filled)}] {percent}% ({self.format_size(done)} / {self.format_size(total)})", "cyan")
                    except (ValueError, TypeError, json.JSONDecodeError):
                        pass
                next_report = now + 10
            cancel = self.read_key().lower() == "x"
            if not sys.stdin.isatty():
                time.sleep(2)
            else:
                time.sleep(0.1)
            if cancel:
                self.say("Cancelling startup and stopping the service. Downloaded files remain in ./models/downloaded.", "yellow")
                self.docker("stop", "--time", "10", "llama-cpp", capture=False)
                return False
        self.say("Startup timed out. The container may still be loading. Recent output:", "red")
        self.docker("ps", "-a", capture=False)
        self.docker("logs", "--tail=100", "llama-cpp", capture=False)
        return False

    def choose_install(self, profile: str | None = None, mode: str | None = None) -> tuple[str, str] | None:
        self.ensure_env()
        mode_was_explicit = mode is not None
        if profile is None:
            gpus, gpu_access = self.nvidia()
            if gpus and gpu_access == "available":
                profile = "cuda"
            elif gpus:
                self.say("NVIDIA GPU detected, but Docker cannot access it.", "yellow")
                if self.windows:
                    self.say("Docker Desktop: Settings > General > Use WSL 2 based engine > Apply & restart.", "yellow")
                else:
                    self.say("Linux: install NVIDIA Container Toolkit, configure Docker, then restart Docker Engine.", "yellow")
                    self.say("Guide: https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html", "cyan")
                if self.ask("Continue with CPU mode? [Y/n] ", "Y").lower() in ("n", "no"):
                    return None
                profile = "cpu"
            else:
                self.say("No NVIDIA GPU was detected. CPU mode will be used.", "yellow")
                profile = "cpu"
        elif profile == "cuda":
            gpus, gpu_access = self.nvidia(force=True)
            if not gpus:
                self.say("No NVIDIA GPU and driver were detected on this computer. CUDA image installation was stopped.", "red")
                host = "Windows" if self.windows else "this Linux host"
                self.last_install_blocked_reason = f"CUDA install blocked: {host} did not report an NVIDIA GPU/driver with nvidia-smi."
                if self.gpu_error:
                    self.say(self.gpu_error, "yellow")
                self.show_cuda_setup_guidance()
                return None
            if gpu_access != "available":
                self.say("The NVIDIA GPU is visible to Windows, but Docker could not access it. CUDA image installation was stopped.", "red")
                summary = self.cuda_diagnostics.get("summary", "Docker GPU test failed.")
                self.last_install_blocked_reason = f"CUDA install blocked: {summary} See the CUDA diagnostic details below."
                self.show_cuda_setup_guidance()
                return None
        if mode is None:
            images = self.installed_images()
            preferred = (ROOT / ".image-mode").read_text(encoding="utf-8", errors="ignore").strip() if (ROOT / ".image-mode").exists() else "prebuilt"
            self.say("\nHow would you like to install llama.cpp?", "cyan")
            for number, item in (("1", "prebuilt"), ("2", "source")):
                status = "already installed" if self.image_for(profile, item) in images else "will download/build"
                self.say(f"  {number}. {'Official prebuilt image' if item == 'prebuilt' else 'Build from source'} [{status}]" + (" (saved choice)" if preferred == item else ""))
            self.say("  3. Cancel and return to the menu")
            choice = self.ask("Choose [1/2/3]: ", "1" if preferred == "prebuilt" else "2")
            if choice == "1": mode = "prebuilt"
            elif choice == "2": mode = "source"
            else: return None
        if profile == "cuda" and mode == "prebuilt":
            gpus, _ = self.nvidia(check_docker=False)
            driver = next((gpu.get("driver", "") for gpu in gpus if gpu.get("driver")), "")
            numbers = tuple(int(part) for part in re.findall(r"\d+", driver)[:2])
            if numbers and numbers < (572, 61):
                self.say(f"The prebuilt CUDA image needs NVIDIA driver 572.61 or newer. Detected: {driver}.", "red")
                self.last_install_blocked_reason = f"CUDA prebuilt install blocked: driver 572.61 or newer is required; detected {driver}."
                self.say("The source-built CUDA image uses CUDA 12.6. Choose Source build here, or update the Windows NVIDIA driver.", "yellow")
                if mode_was_explicit:
                    self.say("The selected prebuilt image was not started. Change Image to Source build or update the driver, then retry.", "yellow")
                    return None
                if self.ask("Switch to the source build? [Y/n] ", "Y").lower() in ("n", "no"):
                    return None
                mode = "source"
        return profile, mode

    def install_preflight(self, profile: str, mode: str, *, allow_unverified: bool = False) -> bool:
        """Validate the selected compose file and upstream sources before any build starts."""
        docker_issues = self.docker_requirement_issues()
        if docker_issues:
            self.last_install_blocked_reason = "Install blocked by Docker readiness: " + docker_issues[0]
            self.say("Install was not started because Docker is not ready:", "red")
            for issue in docker_issues:
                self.say(f"  - {issue}", "yellow")
            return False

        config = self.docker(*self.compose(profile, mode)[1:], "config", "--quiet", quiet=True, timeout=30)
        if config.returncode:
            detail = " ".join((config.stdout or "").split())
            self.startup_compose_issue = detail[-400:] or "Docker Compose returned an error without details."
            self.last_install_blocked_reason = "Install blocked by invalid Compose configuration: " + self.startup_compose_issue
            self.say("Install was not started. Docker Compose rejected the selected configuration.", "red")
            if detail:
                self.say(f"Docker said: {detail[-600:]}", "yellow")
            return False
        self.startup_compose_issue = ""
        self.say(f"Configuration check passed: {profile.upper()} / {mode}.", "green")

        if mode == "prebuilt":
            source_images = ["ghcr.io/ggml-org/llama.cpp:server-cuda" if profile == "cuda" else "ghcr.io/ggml-org/llama.cpp:server"]
        elif profile == "cuda":
            source_images = ["nvidia/cuda:12.6.3-devel-ubuntu22.04", "nvidia/cuda:12.6.3-runtime-ubuntu22.04"]
        else:
            source_images = ["ubuntu:24.04"]

        unverified: list[str] = []
        for image in source_images:
            self.say(f"Checking image source: {image}", "gray")
            probe = self.docker("manifest", "inspect", image, quiet=True, timeout=45)
            if probe.returncode:
                detail = " ".join((probe.stdout or "").split())
                unverified.append(f"Docker could not verify {image}" + (f": {detail[-240:]}" if detail else "."))
        if mode == "source":
            try:
                request = urllib.request.Request("https://github.com/ggml-org/llama.cpp", method="HEAD", headers={"User-Agent": "llama-cpp-docker-preflight"})
                with urllib.request.urlopen(request, timeout=8):
                    pass
            except Exception as exc:
                unverified.append(f"Could not verify GitHub access for the llama.cpp source build: {type(exc).__name__}: {exc}")

        try:
            free_gb = shutil.disk_usage(ROOT).free / (1024 ** 3)
            self.say(f"Project/model drive free space before installation: {free_gb:.1f} GB.", "green" if free_gb >= 10 else "yellow")
            if free_gb < 10:
                self.say("Low disk space can stop a build or model download. Free space before continuing.", "yellow")
        except OSError:
            self.say("Could not recheck project/model drive free space. Verify free space before continuing.", "yellow")

        if unverified:
            self.say("The following sources could not be verified; no build has started:", "yellow")
            for issue in unverified:
                self.say(f"  - {issue}", "yellow")
            self.say("Check the internet connection, Docker proxy settings, and registry access. You can retry or explicitly choose to try the build anyway.", "yellow")
            if not allow_unverified:
                self.last_install_blocked_reason = "Install not started because image registry/GitHub access could not be verified."
                return False
            self.say("Continuing because you explicitly chose to try the build despite unverified sources.", "yellow")
        else:
            self.say("Selected image sources are reachable. A later registry, proxy, disk, or upstream build failure is still possible.", "green")
        return True

    def install(self, profile: str | None = None, mode: str | None = None, *, allow_unverified: bool = False) -> bool:
        self.last_install_blocked_reason = ""
        chosen = self.choose_install(profile, mode)
        if not chosen:
            return False
        profile, mode = chosen
        self.ensure_env()
        if not self.install_preflight(profile, mode, allow_unverified=allow_unverified or self.allow_unverified_install):
            return False
        self.say("\nInstalling the llama.cpp image only. No model will be downloaded and the service will not start.", "cyan")
        self.say("Docker may download image layers or build llama.cpp from source. Build output will appear below.")
        command = [*self.compose(profile, mode), "build", "--pull", "llama"]
        result = self.run(command, capture=False)
        if result.returncode:
            self.say(f"Image installation failed with exit code {result.returncode}.", "red")
            return False
        image = self.image_for(profile, mode)
        if self.docker("image", "inspect", image, quiet=True).returncode:
            self.say(f"Compose completed, but the expected image {image} was not found.", "red")
            return False
        profile_mode = f"{profile}-{mode}"
        (ROOT / ".backend").write_text(profile_mode + "\n", encoding="utf-8")
        (ROOT / ".image-mode").write_text(mode + "\n", encoding="utf-8")
        self.say(f"Image installed: {image}", "green")
        self.say("No model was downloaded and the service was not started.", "green")
        self.say("Next, choose a model from the dashboard. It will download if needed, then llama.cpp will start.", "cyan")
        return True

    @staticmethod
    def router_enabled(env: dict[str, str]) -> bool:
        return env.get("LLAMA_ROUTER_MODE", "").lower() in ("true", "yes", "1", "on")

    @staticmethod
    def container_env(container: dict[str, Any] | None) -> dict[str, str]:
        settings = ((container or {}).get("Config") or {}).get("Env") or []
        return dict(item.split("=", 1) for item in settings if "=" in item)

    @classmethod
    def container_uses_router(cls, container: dict[str, Any] | None) -> bool:
        return cls.router_enabled(cls.container_env(container))

    @staticmethod
    def container_bind(container: dict[str, Any] | None) -> str:
        bindings = (((container or {}).get("HostConfig") or {}).get("PortBindings") or {}).get("8080/tcp") or []
        return str(bindings[0].get("HostIp") or "0.0.0.0") if bindings else ""

    def opencode_uses_model_library(self) -> bool:
        try:
            state = (ROOT / ".llama-cpp-docker-opencode.state").read_text(encoding="utf-8-sig")
        except OSError:
            return False
        return ("APP_ID=llama-cpp-docker" in state.splitlines()
                and "ROUTER_MODE_APPLIED=true" in state.splitlines()
                and self.router_enabled(self.env()))

    def start_service(self, *, restart: bool = False, force: bool = False) -> bool:
        self.ensure_env()
        container = self.inspect()
        state = (container or {}).get("State", {})
        profile, mode = self.selected_backend(container)
        expected = self.image_for(profile, mode)
        actual = ((container or {}).get("Config") or {}).get("Image", "")
        selected_image_matches = actual == expected
        env = self.env()
        router = self.router_enabled(env)
        if container and self.container_uses_router(container) != router:
            self.say("Applying the saved llama.cpp model library setting.", "cyan")
            force = True
        bind = self.container_bind(container)
        if bind and bind != (env.get("LLAMA_BIND") or "127.0.0.1"):
            self.say("Applying the saved llama.cpp network access setting.", "cyan")
            force = True
        runtime = self.container_env(container)
        if container and "HF_TOKEN" in env and runtime.get("HF_TOKEN", "") != env["HF_TOKEN"]:
            self.say("Applying the saved Hugging Face access settings.", "cyan")
            force = True
        from llama_chat import active_prompts, active_tool_names, chat_tools_allowed, chat_ui_settings, lan_api_key, requested_tools, saved_prompts, saved_tool_names

        desired_key = lan_api_key(env, self.lan_chat_key)
        if container and runtime.get("LLAMA_API_KEY", "") != desired_key:
            self.say("Applying the Llama Chat API access settings.", "cyan")
            force = True
        desired_chat_tools = requested_tools(env) if chat_tools_allowed(env, desired_key) else set()
        active_chat_tools = set(filter(None, runtime.get("LLAMA_CHAT_TOOLS", "").split(",")))
        prompts = saved_prompts()
        expected_prompts = {tool: prompts[tool] for tool in active_chat_tools if tool in prompts}
        names = saved_tool_names()
        expected_names = {tool: names[tool] for tool in active_chat_tools if tool in names}
        if container and (desired_chat_tools != active_chat_tools or active_prompts(runtime) != expected_prompts
                          or active_tool_names(runtime) != expected_names
                          or (desired_chat_tools and (restart or not state.get("Running")))):
            force = True
        ui_settings = chat_ui_settings(runtime)
        if container and (
            runtime.get("LLAMA_CTX", "8192") != env.get("LLAMA_CTX", "8192")
            or runtime.get("LLAMA_ARG_N_PARALLEL") != env.get("LLAMA_PARALLEL", "1")
            or not ui_settings.get("llamaCppManager")
            or bool(active_chat_tools) != (ui_settings.get("enableMcp") is True)
        ):
            self.say("Applying the saved llama.cpp context and chat settings.", "cyan")
            force = True
        if container and state.get("Status") == "running" and self.container_port(container) and selected_image_matches and not force and not restart:
            self.show_status()
            return True
        if self.docker("image", "inspect", expected, quiet=True).returncode:
            if self.installed_images():
                self.say(f"The selected image {expected} is not installed. Choose option 5 to install it.", "yellow")
                return False
            self.say("llama.cpp is not installed yet. Choose option 5 to install it.", "yellow")
            return False
        if not router and not env.get("LLAMA_MODEL"):
            model = self.choose_model()
            if not model:
                return False
            force = True
        configured_model = self.env().get("LLAMA_MODEL", "")
        if not router and not self.check_model_access(configured_model):
            return False
        if not selected_image_matches and container:
            self.say(f"Switching the llama.cpp container to the selected {profile.upper()} image. The other image stays installed.", "cyan")
        if restart and container and self.container_port(container) and not force and selected_image_matches:
            self.say("Restarting the existing container; model files remain in ./models/downloaded.")
            result = self.docker("restart", "--time", "10", "llama-cpp")
            if result.returncode == 0:
                self.start_configured_voice()
                return self.wait_ready()
        elif container and state.get("Status") in ("exited", "created") and self.container_port(container) and not force and selected_image_matches:
            result = self.docker("start", "llama-cpp")
            if result.returncode == 0:
                self.start_configured_voice()
                return self.wait_ready()
        if not self.start_compose(profile, mode, build=False):
            return False
        return self.wait_ready()

    def start_configured_voice(self) -> None:
        if self.env().get("VOICE_ENABLED", "false").strip().lower() not in ("true", "yes", "1", "on"):
            return
        from voice_setup import start_voice_services

        try:
            start_voice_services(self, self.say, ROOT, wait=False)
        except (OSError, RuntimeError, ValueError) as exc:
            self.say(f"Voice services are unavailable. Retry from Voice Assistant. {exc}", "yellow")

    def stop_service(self) -> bool:
        container = self.inspect()
        if not container:
            self.say("llama.cpp is not installed; nothing to stop.", "yellow")
            return True
        if not (container.get("State") or {}).get("Running"):
            self.say("llama.cpp is already stopped. Its container and image are preserved.", "yellow")
            return True
        result = self.docker("stop", "--time", "10", "llama-cpp", capture=False)
        if result.returncode:
            self.say("Could not stop llama.cpp. Check Docker output.", "red")
            return False
        if self.env().get("VOICE_ENABLED", "false").strip().lower() in ("true", "yes", "1", "on"):
            from voice_setup import stop_voice_services

            if not stop_voice_services(self):
                self.say("Some speech services could not be stopped. Check Docker status.", "yellow")
        self.say("llama.cpp stopped. Models and image are preserved.", "green")
        return True

    def show_status(self) -> None:
        container = self.inspect()
        if not container:
            self.say("llama.cpp is not installed. Choose option 5 to install it.", "yellow")
        else:
            state = container.get("State", {})
            port = self.container_port(container)
            status, color = self.container_status(state)
            self.say(f"Service: {status}", color)
            if port and state.get("Running"):
                self.say(f"Address: http://localhost:{port}\nAPI: http://localhost:{port}/v1\nModel list: http://localhost:{port}/v1/models")
                self.say("WSL NAT clients may need the Windows host IP; mirrored networking can use localhost.")
            elif (state.get("Status") or "").lower() == "running":
                self.say("No host port is published for container port 8080.", "red")
            else:
                configured_port = self.configured_container_port(container)
                if state.get("ExitCode") in (None, 0) and (state.get("Status") or "").lower() != "dead":
                    self.say(f"Address when started: http://localhost:{configured_port}", "gray")
                    self.say("Choose 1 to start the service.", "cyan")
                else:
                    self.say(f"Configured host port: {configured_port}", "gray")
                    self.say("Choose 1 to retry startup or 4 to review the last container output.", "cyan")
                if state.get("ExitCode") not in (None, 0) or (state.get("Status") or "").lower() == "dead":
                    self.say("Last container output:", "yellow")
                    logs = self.docker("logs", "--tail=25", "llama-cpp").stdout.strip()
                    if logs:
                        print(logs)
                        self.explain_container_failure(logs)
            self.say(f"Image: {container.get('Config', {}).get('Image', 'unknown')}")
        env = self.env()
        self.say(f"Configured model: {env.get('LLAMA_MODEL') or 'none'}")
        self.say(f"Installed images: {', '.join(self.installed_images()) or 'none'}")
        gpus, _ = self.nvidia(check_docker=False)
        self.say("NVIDIA GPU: " + (", ".join(g["name"] for g in gpus) if gpus else "not detected"))

    def configure_context(self) -> None:
        env = self.env()
        current = env.get("LLAMA_CTX", "8192")
        try:
            total_ram = self.system_ram_gib()
        except Exception:
            total_ram = 0
        gpus, _ = self.nvidia(check_docker=False)
        free_gpu = max((int(g["free"]) for g in gpus if g["free"].isdigit()), default=0)
        backend, _ = self.backend(self.inspect())
        basis = f"system RAM ({total_ram} GiB)"
        suggested = 4096
        if backend == "cuda" and free_gpu:
            basis = f"free NVIDIA GPU memory ({free_gpu / 1024:.1f} GiB)"
            suggested = 32768 if free_gpu >= 24576 else 16384 if free_gpu >= 12288 else 8192 if free_gpu >= 8192 else 4096
        else:
            suggested = 32768 if total_ram >= 96 else 16384 if total_ram >= 48 else 8192 if total_ram >= 24 else 4096
        self.say("\nLLAMA.CPP CONFIGURATION", "cyan")
        self.say(f"Current context: {current} tokens | Suggested: {suggested}, based on {basis}.", "green")
        self.say("Larger windows consume more memory; model architecture and GPU offload also matter.", "yellow")
        presets = [4096, 8192, 16384, 32768, 65536]
        for number, value in enumerate(presets, 1):
            marker = (" [suggested]" if value == suggested else "") + (" [current]" if str(value) == current else "")
            self.say(f"  {number}. {value:,} tokens{marker}")
        self.say("  6. Enter a custom value\n")
        choice = self.ask("Choose [1-6]: ")
        if choice in ("1", "2", "3", "4", "5"):
            context = str(presets[int(choice) - 1])
        elif choice == "6":
            context = self.ask("Custom context size [512 to 1048576]: ")
            if not context.isdigit() or not 512 <= int(context) <= 1048576:
                self.say("Invalid context size. No settings changed.", "yellow")
                return
        else:
            self.say("No settings changed.", "yellow")
            return
        self.say("Context shifting can discard old tokens; it does not enlarge or preserve the context.", "yellow")
        shift = self.ask(f"Enable context shifting? [y/N] (current {env.get('LLAMA_CONTEXT_SHIFT', 'false')}): ", env.get("LLAMA_CONTEXT_SHIFT", "false"))
        enabled = shift.lower() in ("y", "yes", "true", "1", "on")
        self.set_env({"LLAMA_CTX": context, "LLAMA_CONTEXT_SHIFT": "true" if enabled else "false"})
        self.say(f"Saved context window {context}; context shifting {'enabled' if enabled else 'disabled'}.", "green")
        if (self.inspect() or {}).get("State", {}).get("Running") and self.ask("Restart the service now to apply the settings? [Y/n] ", "Y").lower() not in ("n", "no"):
            self.start_service(restart=True, force=True)

    def configure_token(self) -> None:
        env = self.env()
        existing = env.get("HF_TOKEN", "")
        self.say("The token is stored in .env, which is excluded from Git. Input is hidden.", "gray")
        if existing:
            action = self.ask("A token is saved. [R]eplace, [D]elete, or [C]ancel? ", "C").lower()
            if action == "d":
                self.set_env({"HF_TOKEN": ""})
                self.say("Hugging Face token removed.", "green")
                return
            if action != "r":
                return
        token = getpass("Hugging Face token (hidden): ")
        if not token:
            self.say("No token entered; nothing changed.", "yellow")
        elif not re.fullmatch(r"[A-Za-z0-9._-]+", token):
            self.say("That token contains characters that cannot be safely stored in the Compose .env file.", "red")
        else:
            self.set_env({"HF_TOKEN": token})
            self.say("Token saved. llama.cpp will use it for authenticated downloads.", "green")

    def model_cache(self) -> None:
        if (self.inspect() or {}).get("State", {}).get("Running"):
            self.say("Stop llama.cpp before deleting cached model files.", "yellow")
            return
        items: list[tuple[Path, str, int]] = []
        for root in (ROOT / "models/downloaded/huggingface/hub", ROOT / "cache/huggingface/hub"):
            if root.exists():
                for path in root.glob("models--*"):
                    if path.is_dir() and not path.is_symlink():
                        size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file() and not f.is_symlink())
                        items.append((path, path.name.removeprefix("models--").replace("--", "/"), size))
        for root in (ROOT / "models/downloaded/llama.cpp", ROOT / "cache/llama.cpp"):
            if root.exists():
                # llama.cpp caches Hugging Face downloads in the hub layout
                # (models--user--repo/.../snapshots/<commit>/file.gguf) under
                # LLAMA_CACHE. Group those folders like the huggingface/hub
                # listing; standalone .gguf files are listed individually.
                for path in root.glob("models--*"):
                    if path.is_dir() and not path.is_symlink():
                        size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file() and not f.is_symlink())
                        items.append((path, path.name.removeprefix("models--").replace("--", "/"), size))
                for path in root.glob("*.gguf"):
                    if path.is_file() and not path.is_symlink():
                        items.append((path, path.name, path.stat().st_size))
        self.say("\nDOWNLOADED MODEL CACHE", "cyan")
        self.say("Manual models under models/manual are never listed for deletion.")
        if not items:
            self.say("No tool-downloaded model data found.", "yellow")
            return
        for index, (_, name, size) in enumerate(items, 1):
            self.say(f"  {index}. {name:<60.60} {self.format_size(size)}")
        self.say("  0. Return to menu")
        answer = self.ask("Choose a model to delete: ")
        if not answer.isdigit() or int(answer) == 0:
            return
        if not 1 <= int(answer) <= len(items):
            self.say("Choose a number from the list.", "yellow")
            return
        path, name, size = items[int(answer) - 1]
        self.say(f"Selected {name} ({self.format_size(size)}).", "yellow")
        if self.ask("Delete this downloaded model? [y/N] ").lower() not in ("y", "yes"):
            self.say("Deletion cancelled.")
            return
        allowed_roots = [ROOT / "models/downloaded", ROOT / "cache"]
        if not any(path.resolve().is_relative_to(root.resolve()) for root in allowed_roots):
            self.say("Refusing to delete data outside the model cache.", "red")
            return
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        self.say("Downloaded model data deleted.", "green")

    def clear_downloaded_models(self) -> bool:
        """Remove every tool-downloaded model file. Returns True if anything was removed.

        Only touches the tool-owned download folders (models/downloaded and the
        legacy cache/). models/manual is never touched. Returns False when there
        was nothing to remove.
        """
        removed = False
        for relative in ("models/downloaded", "cache"):
            target = ROOT / relative
            if not target.is_dir():
                continue
            try:
                resolved = target.resolve()
                resolved.relative_to(ROOT.resolve())
            except ValueError:
                continue
            try:
                for child in sorted(target.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                    try:
                        os.chmod(child, 0o777)
                    except OSError:
                        pass
                shutil.rmtree(target)
                removed = True
            except OSError:
                # Leave stray files in place but do not fail the whole cleanup.
                pass
        return removed

    def clear_downloaded_model(self, model: str) -> bool:
        """Remove downloaded files for a specific Hugging Face model.

        Looks in the llama.cpp hub-cache layout (models--user--repo) under
        models/downloaded/llama.cpp and the legacy cache/, plus the
        huggingface/hub layout. models/manual is never touched.
        """
        if model.lower().endswith(".gguf"):
            return False
        repo = model.split(":", 1)[0]
        cache_key = "models--" + repo.replace("/", "--")
        prefix = repo.replace("/", "_") + "_"
        removed = False
        for root in (ROOT / "models/downloaded/llama.cpp", ROOT / "cache/llama.cpp"):
            if root.is_dir():
                for target in root.glob(cache_key + "*"):
                    if target.is_dir() or target.is_symlink():
                        try:
                            shutil.rmtree(target)
                            removed = True
                        except OSError:
                            pass
                for target in root.glob(prefix + "*.gguf"):
                    try:
                        target.unlink()
                        removed = True
                    except OSError:
                        pass
        for root in (ROOT / "models/downloaded/huggingface/hub", ROOT / "cache/huggingface/hub"):
            if root.is_dir():
                for target in root.glob(cache_key + "*"):
                    if target.is_dir() or target.is_symlink():
                        try:
                            shutil.rmtree(target)
                            removed = True
                        except OSError:
                            pass
        return removed

    def pause_all_router_downloads(self) -> None:
        """Ask the router to stop every in-progress model transfer.

        Used for the 'stop and kill all downloads' clean-slate action: the
        router's in-progress downloads are unloaded (which stops them), so their
        partial files are not left actively writing.
        """
        port = self.container_port(self.inspect())
        if not str(port).isdigit():
            return
        base_url = f"http://127.0.0.1:{port}"
        api_key = self.server_api_key()
        try:
            with download.open_router(base_url + "/models", timeout=8, api_key=api_key) as response:
                payload = json.load(response)
        except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError, OSError):
            return
        entries = payload.get("data", []) if isinstance(payload, dict) else []
        for item in entries if isinstance(entries, list) else []:
            if not isinstance(item, dict):
                continue
            status = item.get("status", {})
            status_value = str(status.get("value", "")) if isinstance(status, dict) else str(status)
            if status_value not in ("downloading", "incomplete"):
                continue
            model = str(item.get("id", item.get("model", "")))
            if not model:
                continue
            payload = json.dumps({"model": model}).encode("utf-8")
            request = urllib.request.Request(base_url + "/models/unload", data=payload, headers={"Content-Type": "application/json"}, method="POST")
            try:
                download.open_router(request, timeout=10, api_key=api_key).close()
            except (urllib.error.URLError, TimeoutError, OSError):
                pass

    def download_router_model(self, model: str) -> bool:
        if model.lower().endswith(".gguf"):
            self.say("This local GGUF is already available to the router. No download is needed.", "green")
            return True
        self.say("\nMODEL DOWNLOAD", "cyan")
        self.say(f"Model: {model}\nDestination: ./models/downloaded\nPress X to pause. Partial files can resume later.")
        manager = self

        class TextCallbacks(download.DownloadCallbacks):
            def __init__(self) -> None:
                self._announced_finalizing = False
                self.paused = False

            def say(self, value: str) -> None:
                manager.say(value, "gray")

            def set_progress(self, done: int, total: int, percent: int | None) -> None:
                if not total:
                    return
                fill = (percent or 0) * 24 // 100
                manager.say(f"\r  [{'#' * fill}{'.' * (24 - fill)}] {percent:3}%  {manager.format_size(done)} / {manager.format_size(total)}", "cyan")
                if percent == 100 and not self._announced_finalizing:
                    self._announced_finalizing = True
                    manager.say("\nAll expected bytes have arrived. Waiting for llama.cpp to finalize the model files...", "gray")

            def should_cancel(self) -> bool:
                return manager.read_key().lower() == "x"

            def mark_paused(self) -> None:
                self.paused = True
                manager.say("\n\nDownload paused. Partial files remain and can resume next time.", "yellow")

            def model_status(self, base_url: str, model: str) -> tuple[str, bool]:
                return manager.router_model_status(base_url, model)

        callbacks = TextCallbacks()
        try:
            download.ModelDownloader(callbacks).run(model, self)
        except download.RouterError as exc:
            manager.say(str(exc), "red")
            if download.is_gated_error(str(exc)):
                manager.say("Request or accept access on the model page, save an authorized token with option 10, and retry.", "yellow")
            if "confirm completion" in str(exc):
                manager.say("Partial and completed files remain under ./models/downloaded. Check option 9, then retry option 7 if the model is missing; llama.cpp can resume existing files.", "yellow")
            elif "could not finalize" in str(exc) or "download failed" in str(exc):
                manager.docker("logs", "--tail=60", "llama-cpp", capture=False)
            return False
        except KeyboardInterrupt:
            manager.say("\nDownload paused. Partial files remain and can resume next time.", "yellow")
            return False
        except Exception as exc:
            manager.say(f"Download could not complete: {type(exc).__name__}: {exc}", "red")
            return False
        if callbacks.paused:
            return False
        manager.say("\nModel downloaded and added to the router cache.", "green")
        manager.say(f"It is now available from http://localhost:{self.container_port(self.inspect())}.")
        return True

    @staticmethod
    def system_ram_gib() -> int:
        if os.name == "nt":
            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total_phys", ctypes.c_ulonglong), ("avail_phys", ctypes.c_ulonglong), ("total_page", ctypes.c_ulonglong), ("avail_page", ctypes.c_ulonglong), ("total_virtual", ctypes.c_ulonglong), ("avail_virtual", ctypes.c_ulonglong), ("avail_extended", ctypes.c_ulonglong)]
            info = MemoryStatus(); info.length = ctypes.sizeof(info)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
                return round(info.total_phys / 1024**3)
        else:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            return round(pages * page_size / 1024**3)
        return 0

    def uninstall(self, *, confirmed: bool = False) -> bool:
        self.say("This removes the llama.cpp container and project images. .env and models/ are kept.", "yellow")
        if not confirmed and self.ask("Uninstall llama.cpp? [y/N] ").lower() not in ("y", "yes"):
            self.say("Uninstall cancelled.")
            return False
        if self.docker("info", quiet=True).returncode:
            self.say("Docker is unavailable. The container and images were not removed.", "red")
            return False
        self.docker("rm", "-f", "llama-cpp", quiet=True)
        self.docker("image", "rm", "-f", *IMAGE_TAGS.values(), quiet=True)
        if self.docker("info", quiet=True).returncode:
            self.say("Docker became unavailable before removal could be verified. Keep the current setup and retry when Docker is ready.", "red")
            return False
        container = self.inspect()
        remaining_images = self.installed_images()
        if container or remaining_images:
            self.say("Removal did not complete. The llama.cpp container or project image is still present; check Docker and retry.", "red")
            return False
        for file in (ROOT / ".backend", ROOT / ".image-mode"):
            file.unlink(missing_ok=True)
        self.say("Images and container removed. Downloaded and local models were kept.", "green")
        return True

    def delete_all(self) -> int:
        """Run the full cleanup (containers, images, network, .env, venv,
        OpenCode setup, and optional model files). Returns an exit code."""
        self.say("", "gray")
        from delete_all import Cleanup
        return Cleanup().run()

    def host_integration(self, name: str, *args: str) -> None:
        helper = ROOT / "docker" / f"{name}.{ 'ps1' if self.windows else 'sh' }"
        if not helper.is_file():
            self.say(f"The {name} helper is missing: {helper.name}", "red")
            return
        command = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper)] if self.windows else ["bash", str(helper), *args])
        result = self.run(command, capture=False)
        if result.returncode:
            self.say(f"{name} setup did not complete. Review the message above.", "yellow")

    def menu(self) -> int:
        self.ensure_env()
        if not self.requirements_preflight():
            self.say("Setup paused. Resolve the items above, then launch the manager again.", "yellow")
            return 0
        if self.cli_args and not self.docker_ready():
            return 1
        if self.cli_args:
            profile, mode = self.cli_args
            return 0 if self.install(profile, mode) else 1
        if sys.stdin.isatty() and sys.stdout.isatty():
            try:
                from tui import run as run_tui
            except ImportError as exc:
                raise RuntimeError("The terminal interface could not load. Restart with start.bat or ./start.sh to repair its private environment.") from exc
            return run_tui(self)
        while True:
            container = self.inspect()
            state = (container or {}).get("State", {})
            profile, _ = self.backend(container)
            self.say("\nLLAMA.CPP MANAGER", "cyan")
            self.say("=" * 64, "gray")
            if container:
                port = self.container_port(container)
                service, service_color = self.container_status(state)
                if (state.get("Status") or "").lower() == "running":
                    service += f" on host port {port}" if port else " - no host port is published"
                    if not port:
                        service_color = "red"
                self.say(f"Service: {service}", service_color)
                if ((state.get("Status") or "").lower() in ("exited", "dead") and state.get("ExitCode") not in (None, 0)) or (state.get("Status") or "").lower() == "dead":
                    if state.get("ExitCode") not in (None, 0):
                        self.say(f"Last start failed with exit code {state.get('ExitCode')}.", "yellow")
                    logs = self.docker("logs", "--tail=80", "llama-cpp").stdout
                    self.say(self.container_failure_hint(logs), "yellow")
                    self.say("Choose 1 to retry startup or 4 to review the last container output.", "cyan")
                elif (state.get("Status") or "").lower() in ("exited", "created"):
                    self.say("Choose 1 to start the service.", "gray")
                self.say(f"Image: {container.get('Config', {}).get('Image', 'unknown')}", "gray")
            elif self.installed_images():
                self.say("Image installed; service not started. Choose 1 to select a model if needed and start the service. An uncached model downloads before the service is ready.", "gray")
            else:
                self.say("Service: NOT INSTALLED. Choose 5 to install llama.cpp.", "gray")
            env = self.env()
            self.say(f"Installed images: {', '.join(self.installed_images()) or 'none'}")
            gpus, _ = self.nvidia(check_docker=False)
            self.say("NVIDIA GPU: " + (", ".join(g["name"] for g in gpus) if gpus else "not detected"))
            self.say(f"Configured model: {env.get('LLAMA_MODEL') or 'none'}")
            self.say(f"Context window: {env.get('LLAMA_CTX', '8192')} tokens | Context shifting: {env.get('LLAMA_CONTEXT_SHIFT', 'false')}")
            self.say("\nSERVICE AND ACCESS", "cyan")
            start_action = "Show service status and address (already running)" if state.get("Running") else "Start service / show its address"
            self.say(f"  1. {start_action}\n  2. Stop service\n  3. Restart service\n  4. Show status and connection instructions")
            self.say("\nINSTALLATION", "cyan")
            self.say("  5. Install or reinstall llama.cpp image (no model download)\n  6. Uninstall llama.cpp images and container (keeps models)")
            self.say("\nMODELS", "cyan")
            self.say("  7. Add or switch model")
            self.say("\nCONFIGURATION", "cyan")
            self.say("  8. Configure context window and context shifting")
            self.say("\nMODEL CACHE", "cyan")
            self.say("  9. List or delete tool-downloaded models")
            self.say("\nHUGGING FACE", "cyan")
            self.say("Token: " + ("saved (hidden)" if env.get("HF_TOKEN") else "not set"))
            self.say("  10. Set or remove Hugging Face token")
            self.say("\nOPENCODE", "cyan")
            self.say("  11. Configure or undo OpenCode connection")
            self.say("\nWEB SEARCH", "cyan")
            self.say("  12. Configure OpenCode web search (SearXNG)")
            self.say("\nLOCAL RAG", "cyan")
            self.say("  13. Set up and manage local RAG (notes -> searchable index for OpenCode)")
            self.say("\nMAINTENANCE", "cyan")
            self.say("  14. Delete all project resources (full cleanup)")
            self.say("\n  Q. Quit", "gray")
            self.say("\n" + "-" * 64, "gray")
            choice = self.ask("Select an option [1-14, Q]: ").lower()
            if choice == "q":
                self.say("Goodbye.")
                return 0
            if choice == "1": self.start_service()
            elif choice == "2": self.stop_service()
            elif choice == "3": self.start_service(restart=True)
            elif choice == "4": self.show_status()
            elif choice == "5": self.install()
            elif choice == "6": self.uninstall()
            elif choice == "7": self.manage_model()
            elif choice == "8": self.configure_context()
            elif choice == "9": self.model_cache()
            elif choice == "10": self.configure_token()
            elif choice == "11": self.host_integration("opencode-configure")
            elif choice == "12": self.host_integration("web-search")
            elif choice == "13": self.rag_menu()
            elif choice == "14": self.delete_all()
            else: self.say("Enter 1 to 14, or Q to quit.", "yellow")

    def manage_model(self) -> None:
        if not self.installed_images() and not self.inspect():
            self.say("Install llama.cpp first, then add or switch models.", "yellow")
            return
        self.ensure_env()
        self.ensure_model_dirs()
        router = self.env().get("LLAMA_ROUTER_MODE", "false").lower() in ("true", "yes", "1", "on")
        model = self.choose_model(router=router)
        if not model:
            return
        if not self.check_model_access(model):
            return
        container = self.inspect()
        profile, mode = self.backend(container)
        if router:
            if self.start_compose(profile, mode, build=False) and self.wait_ready():
                self.download_router_model(model)
        else:
            if self.start_compose(profile, mode, build=False):
                self.wait_ready()

    def rag_menu(self) -> None:
        """Sub-menu for the local RAG feature (text menu)."""
        try:
            from rag import RagManager, CONFIG_FILE, WORKSPACE_ROOT_DEFAULT
        except ImportError:
            self.say("The RAG module could not be loaded. Restart the manager.", "red")
            return
        rag = RagManager(self)
        while True:
            config = rag.load_config()
            sources = rag.configured_sources(config)
            paths = rag.refresh_paths(config)
            indexed = (paths["index"] / "manifest.json").is_file()
            image_ready = rag.setup_status()["image"]
            self.say("\nLOCAL RAG", "cyan")
            self.say("=" * 64, "gray")
            self.say(f"Source folders: {'; '.join(sources) or '<not selected>'}")
            self.say(f"Index: {'rebuild required' if config.get('rebuild_required') else ('ready' if indexed else 'not built')} | Docker RAG image ({str(config.get('compute_mode', 'cpu')).upper()}): {'ready' if image_ready else 'not set up'}")
            self.say("\n 1. Set / change source folders (separate paths with ;) ")
            self.say(" 2. Build Dockerized RAG environment (CPU or CUDA)")
            self.say(" 3. Check RAG dependencies")
            self.say(" 4. Scan source files (report only)")
            self.say(" 5. Preview chunks (report only)")
            self.say(" 6. Ingest / update the index")
            self.say(" 7. Rebuild index from scratch")
            self.say(" 8. Search the index")
            self.say(" 9. Index statistics")
            self.say("10. Backup index")
            self.say("11. Restore index")
            self.say("12. Connect index to OpenCode")
            self.say("13. Disconnect index from OpenCode")
            self.say("14. Delete this project's index")
            self.say(" 0. Back to main menu")
            choice = self.ask("\nSelect an option [0-14]: ").lower()
            if choice == "0" or choice == "q":
                return
            if choice == "1":
                raw_sources = self.ask("Enter folder paths separated by ; (blank clears selection): ").strip()
                new_sources = list(dict.fromkeys(str(Path(item.strip().strip('"')).expanduser().resolve()) for item in raw_sources.split(";") if item.strip()))
                missing = [folder for folder in new_sources if not Path(folder).is_dir()]
                if missing:
                    self.say("These folders do not exist: " + "; ".join(missing), "red")
                elif rag.source_signature(sources) != rag.source_signature(new_sources):
                    if (config.get("indexed_sources") or (paths["index"] / "manifest.json").is_file()) and self.ask("Changing folders requires a full index rebuild. The current index stays until rebuilt. Save this list? [y/N] ", "n").lower() not in ("y", "yes"):
                        self.say("Folder change cancelled.", "yellow")
                    else:
                        config["source_dirs"] = new_sources
                        config["source_dir"] = new_sources[0] if new_sources else ""
                        rag.save_config(config)
                        self.say(f"Source folders set: {'; '.join(new_sources) or '<none>'}", "green")
            elif choice == "2":
                self.say("Embedding device:", "cyan")
                self.say("  1. CPU (recommended, works anywhere)\n  2. CUDA 12.8 (NVIDIA Container Toolkit required)")
                mode = self.ask("Choose [1/2], or 0 to cancel: ", "1")
                if mode == "1": rag.setup(torch_mode="cpu")
                elif mode == "2": rag.setup(torch_mode="cuda")
                else: self.say("Cancelled.")
            elif choice == "3":
                rag.check_dependencies()
            elif choice in ("4", "5", "6", "7", "8", "9", "10", "11", "14"):
                if not sources:
                    self.say("Select a source folder first (option 1).", "yellow")
                else:
                    self._rag_action(rag, sources, paths, choice)
            elif choice in ("12", "13"):
                target = self.ask("Target [WSL/Windows]: ", "wsl").strip().lower() if self.windows else "linux"
                if target not in ("wsl", "windows", "linux"):
                    self.say("Choose WSL or Windows.", "yellow")
                    continue
                action = rag.connect_opencode if choice == "12" else rag.disconnect_opencode
                action(target=target)
            else:
                self.say("Enter a number from 0 to 14.", "yellow")

    def _rag_action(self, rag: Any, source: list[str], paths: dict[str, Any], choice: str) -> None:
        if choice == "4":
            rag.pipeline("scan", source=source, paths=paths)
        elif choice == "5":
            rag.pipeline("preview", "--limit", "5", source=source, paths=paths)
        elif choice == "6":
            rag.pipeline("ingest", source=source, paths=paths)
        elif choice == "7":
            if self.ask("Rebuild replaces the current index. Continue? [y/N] ", "n").lower() in ("y", "yes"):
                rag.pipeline("ingest", "--rebuild", source=source, paths=paths)
        elif choice == "8":
            query = self.ask("Query: ").strip()
            if query:
                rag.pipeline("search", "--query", query, "--top-k", "8", source=source, paths=paths)
        elif choice == "9":
            rag.pipeline("stats", source=source, paths=paths)
        elif choice == "10":
            self._rag_backup(paths)
        elif choice == "11":
            self._rag_restore(paths)
        elif choice == "14":
            if self.ask("Delete the built index for this source? [y/N] ", "n").lower() in ("y", "yes"):
                import shutil as _sh
                _sh.rmtree(paths["index"], ignore_errors=True)
                self.say("Index deleted.", "green")

    def _rag_backup(self, paths: dict[str, Any]) -> None:
        import tarfile
        from datetime import datetime as _dt
        paths["reports"].mkdir(parents=True, exist_ok=True)
        stamp = _dt.now().strftime("%Y%m%d-%H%M%S")
        archive = paths["reports"] / f"index-backup-{stamp}.tar.gz"
        try:
            with tarfile.open(archive, "w:gz") as tar:
                if paths["index"].exists():
                    tar.add(paths["index"], arcname="index")
                if paths["config"].exists():
                    tar.add(paths["config"], arcname="config")
            self.say(f"Backup created: {archive}", "green")
        except OSError as exc:
            self.say(f"Backup failed: {exc}", "red")

    def _rag_restore(self, paths: dict[str, Any]) -> None:
        import tarfile
        backups = sorted(paths["reports"].glob("index-backup-*.tar.gz")) if paths["reports"].exists() else []
        if not backups:
            self.say("No backups found.", "yellow")
            return
        self.say("Available backups:", "cyan")
        for i, b in enumerate(backups, 1):
            self.say(f"  {i}. {b.name}")
        choice = self.ask("Choose a backup number (0 to cancel): ").strip()
        if not choice.isdigit() or int(choice) == 0 or int(choice) > len(backups):
            return
        archive = backups[int(choice) - 1]
        if self.ask("This replaces the current index and config. Continue? [y/N] ", "n").lower() not in ("y", "yes"):
            return
        import tempfile
        try:
            with tarfile.open(archive, "r:gz") as tar:
                with tempfile.TemporaryDirectory() as tmp:
                    tar.extractall(tmp, filter="data")
                    tmp_path = Path(tmp)
                    if (tmp_path / "index").exists():
                        shutil.rmtree(paths["index"], ignore_errors=True)
                        shutil.copytree(tmp_path / "index", paths["index"])
                    if (tmp_path / "config").exists():
                        shutil.rmtree(paths["config"], ignore_errors=True)
                        shutil.copytree(tmp_path / "config", paths["config"])
            self.say("Restore completed.", "green")
        except Exception as exc:
            self.say(f"Restore failed: {exc}", "red")

def main() -> int:
    parser = argparse.ArgumentParser(description="Cross-platform llama.cpp Docker manager")
    parser.add_argument("--cpu", action="store_true", help="force CPU installation")
    parser.add_argument("--cuda", action="store_true", help="require NVIDIA CUDA")
    parser.add_argument("--prebuilt", action="store_true", help="use the official prebuilt image")
    parser.add_argument("--source", action="store_true", help="build llama.cpp from source")
    parser.add_argument("--allow-unverified", action="store_true", help="try an image build even if the registry/source reachability check fails")
    parser.add_argument("--stop", action="store_true", help="stop the llama.cpp service")
    args = parser.parse_args()
    manager = Manager()
    if args.stop:
        return 0 if manager.docker_ready() and manager.stop_service() else 1
    if args.cpu and args.cuda:
        parser.error("--cpu and --cuda cannot be used together")
    if args.prebuilt and args.source:
        parser.error("--prebuilt and --source cannot be used together")
    requested = args.cpu or args.cuda or args.prebuilt or args.source
    manager.cli_args = (("cuda" if args.cuda else "cpu" if args.cpu else None), ("prebuilt" if args.prebuilt else "source" if args.source else None)) if requested else None
    manager.allow_unverified_install = args.allow_unverified
    try:
        frontend = choose_frontend(manager) if sys.stdin.isatty() and sys.stdout.isatty() else "ui"
        if frontend == "ui":
            return manager.menu()
        return launch_web_frontend(manager, network=frontend == "network")
    except KeyboardInterrupt:
        container = manager.inspect()
        state = (container or {}).get("State", {})
        health = (state.get("Health") or {}).get("Status", "")
        if state.get("Running") and health != "healthy":
            print("\nCancelling startup and stopping llama.cpp. Downloaded files remain in ./models/downloaded.")
            manager.docker("stop", "--time", "10", "llama-cpp", capture=False)
        else:
            print("\nCancelled. The container was left running." if container else "\nCancelled.")
        return 130
    except (OSError, RuntimeError) as exc:
        manager.say(f"ERROR: {exc}", "red")
        return 1
    except Exception as exc:
        manager.say(f"Unexpected manager error: {exc}", "red")
        manager.say("The manager could not complete this action. Please share this message when reporting the issue.", "yellow")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
