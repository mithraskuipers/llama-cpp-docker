#!/usr/bin/env python3
"""Local RAG setup and management for the llama.cpp Docker manager.

Provides a RAG section: a source folder is scanned, parsed, chunked and
embedded into a local ChromaDB + BM25 index (via rag_pipeline.py) in a
dedicated .rag-venv, and the index is exposed to OpenCode as an MCP server
named 'localrag' (the same registration style as the web-search integration).
"""

from __future__ import annotations

import json
import os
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

RAG_REQUIREMENTS = [
    "sentence-transformers",
    "chromadb",
    "rank-bm25",
    "markdown-it-py",
    "pypdf",
    "tiktoken",
    "numpy",
    "tqdm",
    "PyYAML",
    "Pillow",
    "mcp<2",
]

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
    """Convert a Windows path like C:/x/y to /mnt/c/x/y."""
    p = str(win_path).replace("\\", "/")
    if len(p) >= 2 and p[1] == ":":
        p = "/mnt/" + p[0].lower() + p[2:]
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
    def setup(self, *, torch_mode: str = "cpu") -> bool:
        self.parent.say("Setting up the local RAG environment...", "cyan")
        python = self.venv_python()
        if python is None:
            self.parent.say("Creating the RAG virtual environment (.rag-venv)...", "gray")
            import venv
            try:
                venv.EnvBuilder(with_pip=True, clear=False).create(RAG_VENV)
            except (OSError, venv.Error) as exc:
                self.parent.say(f"Could not create .rag-venv: {exc}", "red")
                return False
            python = self.venv_python()
            if python is None:
                self.parent.say("RAG venv creation failed.", "red")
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
    def connect_opencode(self, *, target: str = "wsl") -> bool:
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
        if target == "windows":
            return self._register_windows(source, paths, python, settings_path)
        return self._register_wsl(source, paths, python, settings_path)

    def _server_command(self, source: str, paths: dict[str, Path], python: Path, settings_path: Path, *, wsl: bool) -> list[str]:
        if wsl:
            return [
                _wsl_path(str(python)),
                _wsl_path(str(PIPELINE)), "mcp",
                "--source", _wsl_path(source),
                "--index", _wsl_path(str(paths["index"])),
                "--reports", _wsl_path(str(paths["reports"])),
                "--settings", _wsl_path(str(settings_path)),
            ]
        return [
            str(python), str(PIPELINE), "mcp",
            "--source", source,
            "--index", str(paths["index"]),
            "--reports", str(paths["reports"]),
            "--settings", str(settings_path),
        ]

    def _register_windows(self, source: str, paths: dict[str, Path], python: Path, settings_path: Path) -> bool:
        config_dir = Path(os.path.expanduser("~/.config/opencode"))
        config_dir.mkdir(parents=True, exist_ok=True)
        config_file = config_dir / "opencode.json"
        data: dict[str, Any] = {"mcp": {"servers": {}}}
        if config_file.exists():
            try:
                loaded = json.loads(config_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                pass
        servers = data.setdefault("mcp", {}).setdefault("servers", {})
        servers["localrag"] = {
            "type": "local",
            "command": self._server_command(source, paths, python, settings_path, wsl=False),
            "environment": {},
        }
        config_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        self.parent.say("Registered 'localrag' MCP server in Windows OpenCode.", "green")
        self.parent.say("Restart OpenCode, then run /mcps to confirm it is connected.", "cyan")
        return True

    def _register_wsl(self, source: str, paths: dict[str, Path], python: Path, settings_path: Path) -> bool:
        # Ask which WSL distro to target, then write the MCP server into that
        # distro's OpenCode config (the same pattern as the web-search setup).
        distro = self._choose_wsl_distro()
        if not distro:
            return False
        server = self._server_command(source, paths, python, settings_path, wsl=True)
        payload = json.dumps({"mcp": {"servers": {"localrag": {"type": "local", "command": server, "environment": {}}}}})
        script = (
            "config=\"${XDG_CONFIG_HOME:-$HOME/.config}/opencode\"\n"
            "mkdir -p \"$config\"\n"
            "file=\"$config/opencode.json\"\n"
            "if [ -f \"$file\" ]; then\n"
            "  if grep -q '\"localrag\"' \"$file\" 2>/dev/null; then\n"
            "    echo 'localrag already registered'\n"
            "    exit 0\n"
            "  fi\n"
            "fi\n"
            # Prefer merging via python3 if available, else write a fresh file.
            "if command -v python3 >/dev/null 2>&1; then\n"
            f"  python3 -c 'import json,sys; p={json.dumps(json.loads(payload))!r}; from pathlib import Path; f=Path(sys.argv[1]); d=json.loads(f.read_text()) if f.exists() else {{\"mcp\":{{\"servers\":{{}}}}}}; d.setdefault(\"mcp\",{{}}).setdefault(\"servers\",{{}})[\"localrag\"]=p[\"mcp\"][\"servers\"][\"localrag\"]; f.write_text(json.dumps(d,indent=2))' \"$file\"\n"
            "else\n"
            "  printf '%s\\n' '" + payload.replace("'", "'\\''") + "' > \"$file\"\n"
            "fi\n"
            "echo 'localrag registered in WSL OpenCode config'\n"
        )
        result = self._run_wsl(script, distro)
        if result.returncode != 0:
            self.parent.say(f"Could not register localrag in WSL distro '{distro}'.", "red")
            return False
        self.parent.say(f"Registered 'localrag' MCP server in WSL: {distro}", "green")
        self.parent.say("Restart OpenCode in that distro, then run /mcps to confirm it is connected.", "cyan")
        return True

    def _choose_wsl_distro(self) -> str | None:
        if self.windows:
            result = self.parent.run(["wsl.exe", "--list", "--quiet"], capture=True, quiet=True)
            distros = [line.strip().lstrip("*").strip().replace("\x00", "")
                       for line in result.stdout.splitlines() if line.strip()]
            distros = [d for d in distros if d and not d.lower().startswith("docker-desktop")]
        else:
            result = self.parent.run(["wsl.exe", "--list", "--quiet"], capture=True, quiet=True)
            distros = [line.strip().lstrip("*").strip().replace("\x00", "")
                       for line in result.stdout.splitlines() if line.strip()]
            distros = [d for d in distros if d and not d.lower().startswith("docker-desktop")]
        if not distros:
            self.parent.say("No WSL distributions found.", "yellow")
            return None
        self.parent.say("\nSelect a WSL distribution to configure:", "cyan")
        for i, d in enumerate(distros, 1):
            self.parent.say(f"  {i}. {d}")
        choice = self.parent.ask(f"Choose [1-{len(distros)}], or 0 to cancel: ", "")
        if choice.isdigit() and 1 <= int(choice) <= len(distros):
            return distros[int(choice) - 1]
        return None

    def _run_wsl(self, script: str, distro: str) -> subprocess.CompletedProcess[str]:
        encoded = _base64(script)
        wrapper = f"printf %s {encoded} | base64 -d | sh"
        return self.parent.run(["wsl.exe", "-d", distro, "--", "sh", "-c", wrapper], capture=True)

    def disconnect_opencode(self, *, target: str = "wsl") -> bool:
        if target == "windows":
            config_file = Path(os.path.expanduser("~/.config/opencode/opencode.json"))
            if config_file.exists():
                try:
                    data = json.loads(config_file.read_text(encoding="utf-8"))
                    servers = data.get("mcp", {}).get("servers", {})
                    if "localrag" in servers:
                        del servers["localrag"]
                        config_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
                        self.parent.say("Removed 'localrag' from Windows OpenCode config.", "green")
                        return True
                except Exception:
                    pass
            self.parent.say("No 'localrag' entry found in Windows OpenCode config.", "yellow")
            return False
        distro = self._choose_wsl_distro()
        if not distro:
            return False
        script = (
            "config=\"${XDG_CONFIG_HOME:-$HOME/.config}/opencode\"\n"
            "file=\"$config/opencode.json\"\n"
            "if [ -f \"$file\" ] && command -v python3 >/dev/null 2>&1; then\n"
            "  python3 -c 'import json,sys; from pathlib import Path; f=Path(sys.argv[1]); d=json.loads(f.read_text()); s=d.get(\"mcp\",{{}}).get(\"servers\",{{}}); s.pop(\"localrag\",None); f.write_text(json.dumps(d,indent=2))' \"$file\" && echo removed\n"
            "else echo absent\n"
            "fi\n"
        )
        result = self._run_wsl(script, distro)
        if result.returncode == 0 and "removed" in result.stdout:
            self.parent.say(f"Removed 'localrag' from WSL: {distro}", "green")
            return True
        self.parent.say("No 'localrag' entry found in that WSL OpenCode config.", "yellow")
        return False


def _base64(text: str) -> str:
    import base64
    return base64.b64encode(text.encode("utf-8")).decode("ascii")
