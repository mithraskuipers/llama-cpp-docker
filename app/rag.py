#!/usr/bin/env python3
"""Local RAG setup and management for the llama.cpp Docker manager.

Provides a RAG section: a source folder is scanned, parsed, chunked and
embedded into a local ChromaDB + BM25 index (via rag_pipeline.py) in a
dedicated .rag-venv, and the index is exposed to OpenCode as an MCP server
named 'localrag' (the same registration style as the web-search integration).
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
RAG_VENV = ROOT / ".rag-venv"
PIPELINE = Path(__file__).resolve().parent / "rag_pipeline.py"
CONFIG_DIR = ROOT / ".rag"
CONFIG_FILE = CONFIG_DIR / "config.json"
WORKSPACE_ROOT_DEFAULT = ROOT / "rag-workspace"
RAG_PYTHON_OWNERSHIP = ROOT / ".rag-python-installed.json"

RAG_REQUIREMENTS = [
    "sentence-transformers",
    "chromadb",
    "rank-bm25",
    "markdown-it-py",
    "pypdf",
    "tiktoken",
    "tqdm",
    "PyYAML",
    "Pillow",
    "mcp<2",
]

# numpy has to be pinned to a wheel-based release on Windows (>=2.0 has cp313+
# wheels). Without the pin, pip can resolve it to numpy 1.26.x on newer Pythons
# and try to build it from source, which fails without a C compiler.
NUMPY_PIN = "numpy>=2.0"

DEFAULT_SETTINGS = {
    "embedding_model": "BAAI/bge-small-en-v1.5",
    "collection_name": "rag_knowledge",
    "chunk_size": 2200,
    "chunk_overlap": 300,
    "extensions": [
        ".md", ".markdown", ".txt", ".rst", ".log", ".pdf", ".json", ".jsonl",
        ".yaml", ".yml", ".toml", ".csv", ".tsv", ".xml", ".html", ".htm",
        ".py", ".sh", ".bash", ".zsh", ".ps1", ".js", ".jsx", ".ts", ".tsx",
        ".java", ".go", ".rs", ".c", ".h", ".cpp", ".cs", ".php", ".rb", ".pl",
        ".sql", ".graphql", ".gql", ".ini", ".cfg", ".conf", ".env.example",
    ],
    "exclude_dirs": [".git", ".obsidian", ".venv", "venv", "__pycache__", "node_modules", ".next", "dist", "build", ".cache"],
    "exclude_files": [".DS_Store", "Thumbs.db"],
    "max_file_mb": 30,
    "batch_size": 48,
    "top_k": 8,
    "rrf_k": 60,
    "device": "auto",
    "follow_symlinks": False,
    "ocr_enabled": False,
    "ocr_languages": "eng",
}


def _wsl_path(win_path: str) -> str:
    """Convert a Windows path (including a WSL UNC path) to a WSL mount path."""
    p = str(win_path).replace("\\", "/")
    # When the Windows installer is started from a WSL working directory,
    # pathlib resolves the checkout as \\wsl.localhost\<distro>\mnt\c\... .
    # That UNC path is not a usable path for the Windows Python process used
    # by the WSL OpenCode profile. Recover the underlying Windows drive path.
    match = re.match(r"^//wsl(?:\$|\.localhost)/[^/]+/mnt/([a-z])/(.*)$", p, re.IGNORECASE)
    if match:
        return f"/mnt/{match.group(1).lower()}/{match.group(2)}"
    if len(p) >= 2 and p[1] == ":":
        p = "/mnt/" + p[0].lower() + p[2:]
    return p


def _windows_python_path(path: str) -> str:
    """Return a path Windows Python can open when launched through WSL interop."""
    p = str(path).replace("\\", "/")
    match = re.match(r"^//wsl(?:\$|\.localhost)/[^/]+/mnt/([a-z])/(.*)$", p, re.IGNORECASE)
    if match:
        return f"{match.group(1).upper()}:/{match.group(2)}"
    if re.match(r"^/mnt/[a-z]/", p, re.IGNORECASE):
        return p[5].upper() + ":/" + p[7:]
    return p


class RagManager:
    def __init__(self, parent: Any) -> None:
        self.parent = parent  # the Manager instance (say/ask/run/docker)
        self.windows = os.name == "nt"

    # ---- paths / config ----------------------------------------------------
    def venv_python(self) -> Path | None:
        python = RAG_VENV / ("Scripts/python.exe" if self.windows else "bin/python")
        return python if python.is_file() else None

    def load_config(self) -> dict[str, Any]:
        config = {"source_dir": "", "workspace_root": str(WORKSPACE_ROOT_DEFAULT)}
        if CONFIG_FILE.exists():
            try:
                loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    config.update(loaded)
            except Exception:
                pass
        return config

    def save_config(self, config: dict[str, Any]) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")

    def refresh_paths(self, config: dict[str, Any]) -> dict[str, Path]:
        source = str(config.get("source_dir", "")).strip()
        workspace = Path(str(config.get("workspace_root", WORKSPACE_ROOT_DEFAULT))).expanduser()
        name = "default"
        if source:
            name = Path(source).name or "default"
            name = "".join(c if c.isalnum() or c in "._-" else "_" for c in name) or "default"
        project = workspace / "projects" / name
        return {
            "workspace": workspace,
            "project": project,
            "index": project / "index",
            "reports": project / "reports",
            "config": project / "config",
        }

    def ensure_settings(self, paths: dict[str, Path]) -> Path:
        settings_path = paths["config"] / "ingestion.json"
        if not settings_path.exists():
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings_path.write_text(json.dumps(DEFAULT_SETTINGS, indent=2, ensure_ascii=False), encoding="utf-8")
        return settings_path

    def setup_status(self) -> dict[str, bool]:
        return {
            "venv": self.venv_python() is not None,
            "pipeline": PIPELINE.is_file(),
        }

    # ---- venv / dependency setup -------------------------------------------
    def _compatible_python(self) -> Path | None:
        """Return a Python (<=3.12) that can install chroma-hnswlib from wheels.

        chroma-hnswlib ships wheels only up to cp312, so chromadb cannot install
        on Python 3.13+ on Windows without a C compiler. Prefer an existing
        Python 3.12/3.11; otherwise offer to install Python 3.12 via winget.
        """
        candidates: list[Path] = []
        # py launcher
        py = shutil.which("py")
        if py:
            result = self.parent.run([py, "-0p"], capture=True, quiet=True)
            for line in result.stdout.splitlines():
                m = re.match(r".*?-V:(\d+)\.(\d+).*?\s+(\S+.*?\.exe)\s*$", line.strip())
                if m:
                    major, minor, exe = int(m.group(1)), int(m.group(2)), m.group(3).strip()
                    if major == 3 and minor <= 12 and Path(exe).is_file():
                        candidates.append(Path(exe))
        # common install locations
        for pattern in (
            Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Python\Python312\python.exe")),
            Path(r"C:\Python312\python.exe"),
            Path(r"C:\Python311\python.exe"),
            Path(r"C:\Python310\python.exe"),
            Path(r"C:\Program Files\Python312\python.exe"),
        ):
            if pattern.is_file() and pattern not in candidates:
                candidates.append(pattern)
        if candidates:
            return candidates[0]
        # Offer to install Python 3.12 with winget.
        if self.windows and shutil.which("winget"):
            installed = self.parent.run(["winget", "list", "--id", "Python.Python.3.12", "--exact"], capture=True, quiet=True)
            if installed.returncode == 0 and "python.python.3.12" in installed.stdout.lower():
                self.parent.say("Winget already reports Python 3.12 installed, but its executable was not found in the usual locations. Locate or repair that install before retrying; the manager will not install a second copy.", "yellow")
                return None
            if self.parent.ask("RAG needs Python 3.12 (chromadb has no wheels for your newer Python). Install it with winget now? [Y/n] ", "Y").lower() in ("n", "no"):
                return None
            self.parent.say("Installing Python 3.12 via winget (this may take a minute)...", "gray")
            result = self.parent.run(
                ["winget", "install", "--id", "Python.Python.3.12", "--exact", "--scope", "user", "--accept-package-agreements", "--accept-source-agreements", "--silent"],
                capture=False,
            )
            if result.returncode == 0:
                py312 = Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Python\Python312\python.exe"))
                if py312.is_file():
                    try:
                        RAG_PYTHON_OWNERSHIP.write_text(json.dumps({"package": "Python.Python.3.12", "path": str(py312)}, indent=2) + "\n", encoding="utf-8")
                    except OSError as exc:
                        self.parent.say(f"Python 3.12 was installed, but its ownership record could not be saved ({exc}). RAG setup stopped so cleanup can remain safe.", "red")
                        rollback = self.parent.run(["winget", "uninstall", "--id", "Python.Python.3.12", "--exact", "--scope", "user", "--silent", "--accept-source-agreements"], capture=False)
                        if rollback.returncode:
                            self.parent.say("Automatic rollback failed. Remove Python 3.12 from Windows Settings > Apps > Installed apps if it was installed only for RAG.", "yellow")
                        return None
                    return py312
            self.parent.say("Could not install Python 3.12. Install it from python.org, then retry.", "red")
        return None

    def setup(self, *, torch_mode: str = "cpu") -> bool:
        self.parent.say("Setting up the local RAG environment...", "cyan")
        python = self.venv_python()
        if python is None:
            base = self._compatible_python()
            if base is None:
                return False
            self.parent.say("Creating the RAG virtual environment (.rag-venv) with Python 3.12...", "gray")
            try:
                result = self.parent.run([str(base), "-m", "venv", str(RAG_VENV)], capture=False)
                if result.returncode != 0:
                    self.parent.say("Could not create .rag-venv with Python 3.12.", "red")
                    return False
            except OSError as exc:
                self.parent.say(f"Could not create .rag-venv: {exc}", "red")
                return False
            python = self.venv_python()
            if python is None:
                self.parent.say("RAG venv creation failed.", "red")
                return False
        else:
            # The existing venv may have been created with a too-new Python
            # (e.g. 3.15), which chromadb cannot install on. Recreate it with a
            # compatible interpreter so a broken .rag-venv repairs itself.
            check = self.parent.run(
                [str(python), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                capture=True, quiet=True,
            )
            version = check.stdout.strip()
            try:
                major, minor = (int(x) for x in version.split(".")[:2])
            except (ValueError, AttributeError):
                major, minor = 0, 0
            if not (major == 3 and minor <= 12):
                base = self._compatible_python()
                if base is None:
                    return False
                self.parent.say(f".rag-venv uses Python {version}, which chromadb cannot install on. Recreating with Python 3.12...", "yellow")
                shutil.rmtree(RAG_VENV, ignore_errors=True)
                try:
                    result = self.parent.run([str(base), "-m", "venv", str(RAG_VENV)], capture=False)
                    if result.returncode != 0:
                        self.parent.say("Could not recreate .rag-venv with Python 3.12.", "red")
                        return False
                except OSError as exc:
                    self.parent.say(f"Could not recreate .rag-venv: {exc}", "red")
                    return False
                python = self.venv_python()
                if python is None:
                    self.parent.say("RAG venv recreation failed.", "red")
                    return False
        if torch_mode == "cuda":
            self.parent.say("Installing PyTorch (CUDA 12.8)...", "gray")
            self._pip(python, ["torch", "torchvision", "torchaudio", "--index-url", "https://download.pytorch.org/whl/cu128"])
        elif torch_mode == "cpu":
            self.parent.say("Installing PyTorch (CPU)...", "gray")
            self._pip(python, ["torch", "torchvision", "torchaudio", "--index-url", "https://download.pytorch.org/whl/cpu"])
        else:
            self.parent.say("Installing PyTorch (default PyPI wheel)...", "gray")
            self._pip(python, ["torch", "torchvision", "torchaudio"])
        self.parent.say("Installing numpy (wheel build, avoids source compile)...", "gray")
        if not self._pip(python, [NUMPY_PIN]):
            self.parent.say("numpy installation failed. Check the output above.", "red")
            return False
        self.parent.say("Installing RAG packages...", "gray")
        if not self._pip(python, RAG_REQUIREMENTS):
            self.parent.say("RAG package installation failed. Check the output above.", "red")
            return False
        self.parent.say("RAG environment ready.", "green")
        return True

    def _pip(self, python: Path, args: list[str]) -> bool:
        cmd = [str(python), "-m", "pip", "install", "--disable-pip-version-check", *args]
        result = self.parent.run(cmd, capture=False)
        return result.returncode == 0

    def check_dependencies(self) -> bool:
        python = self.venv_python()
        if python is None:
            self.parent.say("RAG environment not set up yet.", "yellow")
            return False
        required = ["torch", "sentence-transformers", "chromadb", "rank-bm25", "pypdf", "pyyaml", "mcp"]
        result = self.parent.run(
            [str(python), "-c", "import importlib.metadata as m\nfor n in " + repr(required) + ":\n try:\n  print(n, m.version(n))\n except Exception:\n  print(n, 'MISSING')"],
            capture=True,
        )
        if result.stdout:
            self.parent.say(result.stdout.strip(), "gray")
        return "MISSING" not in result.stdout

    # ---- pipeline runner ----------------------------------------------------
    def pipeline(self, command: str, *args: str, source: str, paths: dict[str, Path]) -> int:
        python = self.venv_python()
        if python is None:
            self.parent.say("RAG environment not set up yet. Run the RAG setup step first.", "yellow")
            return 1
        settings_path = self.ensure_settings(paths)
        cmd = [str(python), str(PIPELINE), command, "--source", source,
               "--index", str(paths["index"]), "--reports", str(paths["reports"]),
               "--settings", str(settings_path), *args]
        result = self.parent.run(cmd, capture=False)
        return result.returncode

    # ---- OpenCode MCP connection -------------------------------------------
    def connect_opencode(self, *, target: str = "wsl", distro: str | None = None, user: str | None = None) -> bool:
        config = self.load_config()
        source = str(config.get("source_dir", "")).strip()
        if not source:
            self.parent.say("No source folder selected. Choose one first.", "yellow")
            return False
        paths = self.refresh_paths(config)
        if not (paths["index"] / "manifest.json").is_file():
            self.parent.say("This source has not been ingested yet. Run the ingest step first, then connect OpenCode.", "yellow")
            return False
        python = self.venv_python()
        if python is None:
            self.parent.say("RAG environment not set up yet.", "yellow")
            return False
        settings_path = self.ensure_settings(paths)
        if target in ("windows", "linux"):
            return self._register_windows(source, paths, python, settings_path)
        return self._register_wsl(source, paths, python, settings_path, distro=distro, user=user)

    def _server_command(self, source: str, paths: dict[str, Path], python: Path, settings_path: Path, *, wsl: bool) -> list[str]:
        if wsl:
            return [
                _wsl_path(str(python)),
                _windows_python_path(str(PIPELINE)), "mcp",
                "--source", _windows_python_path(source),
                "--index", _windows_python_path(str(paths["index"])),
                "--reports", _windows_python_path(str(paths["reports"])),
                "--settings", _windows_python_path(str(settings_path)),
            ]
        return [
            str(python), str(PIPELINE), "mcp",
            "--source", source,
            "--index", str(paths["index"]),
            "--reports", str(paths["reports"]),
            "--settings", str(settings_path),
        ]

    def _register_windows(self, source: str, paths: dict[str, Path], python: Path, settings_path: Path) -> bool:
        config_base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")).expanduser()
        config_dir = config_base / "opencode"
        entry = {
            "type": "local",
            "command": self._server_command(source, paths, python, settings_path, wsl=False),
            "environment": {},
        }
        helper = Path(__file__).resolve().parent.parent / "docker" / "set-opencode-mcp-protocol.py"
        result = subprocess.run(
            [sys.executable, str(helper), "--add-entry", str(config_dir), "localrag", "-"],
            input=json.dumps(entry, ensure_ascii=False), text=True, capture_output=True, check=False,
        )
        if result.stdout.strip():
            self.parent.say(result.stdout.strip(), "gray" if result.returncode == 0 else "yellow")
        if result.stderr.strip():
            self.parent.say(result.stderr.strip(), "red")
        if result.returncode:
            self.parent.say("The existing OpenCode MCP entry was left unchanged. Choose another name or remove the conflicting entry, then retry.", "red")
            return False
        profile = "Windows" if self.windows else "Linux"
        self.parent.say(f"Registered 'localrag' MCP server in the {profile} OpenCode global profile.", "green")
        self.parent.say("Restart OpenCode, then run /mcps to confirm it is connected.", "cyan")
        return True

    def _register_wsl(self, source: str, paths: dict[str, Path], python: Path, settings_path: Path, *, distro: str | None = None, user: str | None = None) -> bool:
        # Select a detected distro/user profile so the config is written for
        # the same Linux account that actually runs OpenCode.
        if not distro:
            selected = self._choose_wsl_profile()
            if selected:
                distro, user = selected
        if not distro:
            return False
        server = self._server_command(source, paths, python, settings_path, wsl=True)
        entry = json.dumps({"type": "local", "command": server, "environment": {}}, ensure_ascii=False)
        payload_b64 = base64.b64encode(entry.encode("utf-8")).decode("ascii")
        helper = Path(__file__).resolve().parent.parent / "docker" / "set-opencode-mcp-protocol.py"
        helper_b64 = base64.b64encode(helper.read_bytes()).decode("ascii")
        script = (
            "config=\"${XDG_CONFIG_HOME:-$HOME/.config}/opencode\"\n"
            "mkdir -p \"$config\"\n"
            "command -v python3 >/dev/null 2>&1 || { echo 'Python 3 is required to safely update the WSL OpenCode config.' >&2; exit 1; }\n"
            "helper=\"$(mktemp)\"; trap 'rm -f \"$helper\"' EXIT\n"
            "printf %s " + helper_b64 + " | base64 -d > \"$helper\"\n"
            "printf %s " + payload_b64 + " | base64 -d | python3 \"$helper\" --add-entry \"$config\" localrag -\n"
        )
        result = self._run_wsl(script, distro, user)
        if result.returncode != 0:
            self.parent.say(f"Could not register localrag in WSL distro '{distro}' for user '{user or 'default'}'.", "red")
            if result.stdout.strip():
                self.parent.say(result.stdout.strip(), "red")
            return False
        if result.stdout.strip():
            self.parent.say(result.stdout.strip(), "gray")
        self.parent.say(f"Registered 'localrag' MCP server in the WSL OpenCode profile: {distro} ({user or 'default user'})", "green")
        self.parent.say("Restart OpenCode in that distro, then run /mcps to confirm it is connected.", "cyan")
        return True

    def _choose_wsl_profile(self) -> tuple[str, str] | None:
        if not self.windows:
            self.parent.say("WSL profile selection is available from the Windows manager.", "yellow")
            return None
        helper = Path(__file__).resolve().parent.parent / "docker" / "opencode-configure.ps1"
        result = self.parent.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-ListTargetsJson"],
            capture=True, quiet=True,
        )
        try:
            profiles = json.loads(result.stdout).get("Profiles", []) if result.returncode == 0 else []
        except (ValueError, AttributeError):
            profiles = []
        profiles = [profile for profile in profiles if profile.get("Available") and profile.get("Distro")]
        if not profiles:
            self.parent.say("No installed OpenCode profile was detected in WSL. Install or open OpenCode in its Linux user, then refresh profiles.", "yellow")
            return None
        self.parent.say("\nSelect the WSL OpenCode profile to configure:", "cyan")
        for i, profile in enumerate(profiles, 1):
            self.parent.say(f"  {i}. {profile.get('Label', profile.get('Distro'))}")
        choice = self.parent.ask(f"Choose [1-{len(profiles)}], or 0 to cancel: ", "")
        if choice.isdigit() and 1 <= int(choice) <= len(profiles):
            selected = profiles[int(choice) - 1]
            return str(selected["Distro"]), str(selected.get("User") or "")
        return None

    def _run_wsl(self, script: str, distro: str, user: str | None = None) -> subprocess.CompletedProcess[str]:
        args = ["wsl.exe", "--distribution", distro]
        if user:
            args.extend(["--user", user])
        args.extend(["--exec", "sh", "-s"])
        try:
            return subprocess.run(args, cwd=ROOT, input=script, text=True, capture_output=True, check=False)
        except OSError as exc:
            return subprocess.CompletedProcess(args, 127, "", str(exc))

    def disconnect_opencode(self, *, target: str = "wsl", distro: str | None = None, user: str | None = None) -> bool:
        if target in ("windows", "linux"):
            config_base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")).expanduser()
            helper = Path(__file__).resolve().parent.parent / "docker" / "set-opencode-mcp-protocol.py"
            result = subprocess.run(
                [sys.executable, str(helper), "--remove", str(config_base / "opencode"), "localrag", "rag_pipeline.py"],
                text=True, capture_output=True, check=False,
            )
            if result.stdout.strip():
                self.parent.say(result.stdout.strip(), "gray" if result.returncode == 0 else "yellow")
            if result.stderr.strip():
                self.parent.say(result.stderr.strip(), "red")
            if result.returncode == 0 and "Removed 'localrag'" in result.stdout:
                profile = "Windows" if self.windows else "Linux"
                self.parent.say(f"Removed the app-managed 'localrag' entry from {profile} OpenCode.", "green")
                return True
            profile = "Windows" if self.windows else "Linux"
            self.parent.say(f"No app-managed 'localrag' entry was found in {profile} OpenCode config; unrelated entries were left untouched.", "yellow")
            return False
        if not distro:
            selected = self._choose_wsl_profile()
            if selected:
                distro, user = selected
        if not distro:
            return False
        helper = Path(__file__).resolve().parent.parent / "docker" / "set-opencode-mcp-protocol.py"
        helper_b64 = base64.b64encode(helper.read_bytes()).decode("ascii")
        script = (
            "config=\"${XDG_CONFIG_HOME:-$HOME/.config}/opencode\"\n"
            "if ! command -v python3 >/dev/null 2>&1; then echo 'Python 3 unavailable; WSL OpenCode config was left untouched.' >&2; exit 1; fi\n"
            "helper=\"$(mktemp)\"; trap 'rm -f \"$helper\"' EXIT\n"
            "printf %s " + helper_b64 + " | base64 -d > \"$helper\"\n"
            "python3 \"$helper\" --remove \"$config\" localrag rag_pipeline.py\n"
        )
        result = self._run_wsl(script, distro, user)
        if result.stdout.strip():
            self.parent.say(result.stdout.strip(), "gray" if result.returncode == 0 else "red")
        if result.returncode == 0 and "Removed 'localrag'" in result.stdout:
            self.parent.say(f"Removed the app-managed 'localrag' entry from WSL: {distro}", "green")
            return True
        self.parent.say("No app-managed 'localrag' entry was found in that WSL OpenCode config; unrelated entries were left untouched.", "yellow")
        return False
