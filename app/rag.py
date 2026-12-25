#!/usr/bin/env python3
"""Local RAG setup and management for the llama.cpp Docker manager.

Provides a RAG section: selected source folders are scanned, parsed, chunked
and embedded into a local ChromaDB + BM25 index in a dedicated Docker image.
That same container exposes the index to OpenCode as an MCP server named
'localrag'.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
PIPELINE = Path(__file__).resolve().parent / "rag_pipeline.py"
RAG_DOCKERFILE = ROOT / "docker" / "rag.Dockerfile"
RAG_IMAGES = {
    "cpu": "local/llama-cpp-rag:cpu",
    "cuda": "local/llama-cpp-rag:cuda",
}
CONFIG_DIR = ROOT / ".rag"
CONFIG_FILE = CONFIG_DIR / "config.json"
WORKSPACE_ROOT_DEFAULT = ROOT / "rag-workspace"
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


def _windows_docker_path_for_wsl(path: str) -> str:
    """Return a Windows path suitable for docker.exe bind mount sources."""
    p = str(path).replace("\\", "/")
    match = re.match(r"^/mnt/([a-z])/(.*)$", p, re.IGNORECASE)
    if match:
        return f"{match.group(1).upper()}:/{match.group(2)}"
    raise ValueError(
        f"Windows Docker Desktop cannot bind-mount the WSL-only path '{path}'. "
        "Move the project and source folders to a Windows drive (for example /mnt/c/...) and reconnect."
    )


def _wsl_opencode_bootstrap() -> str:
    return (
        'for dir in "$HOME/.opencode/bin" "$HOME/.local/bin" "$HOME/bin" "$HOME/.bun/bin" '
        '"$HOME/.npm-global/bin" "$HOME/.volta/bin" "$HOME/.asdf/shims" "$HOME/.cargo/bin" '
        '"$HOME/go/bin" "$HOME/.nix-profile/bin" "/nix/var/nix/profiles/default/bin" '
        '"$HOME/.local/share/pnpm" "$HOME/.local/share/mise/shims" '
        '"$HOME/.config/yarn/global/node_modules/.bin" "$HOME/.nvm/versions/node/"*/bin '
        '"$HOME/.local/share/fnm/node-versions/"*/installation/bin '
        '"$HOME/.fnm/node-versions/"*/installation/bin "$HOME/.local/share/mise/installs/node/"*/bin; '
        'do [ -d "$dir" ] && PATH="$dir:$PATH"; done; export PATH; '
    )
def _wsl_opencode_config_root_command() -> str:
    return (
        'config_root="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"; '
        'if [ -n "$opencode_bin" ]; then '
        'cli_config="$("$opencode_bin" debug paths config 2>/dev/null | tail -n 1 | tr -d "\\r" || true)"; '
        'if [ -z "$cli_config" ]; then cli_config="$("$opencode_bin" path config 2>/dev/null | tail -n 1 | tr -d "\\r" || true)"; fi; '
        'case "$cli_config" in /*) if [ -d "$cli_config" ]; then config_root="$cli_config"; '
        'elif [ -f "$cli_config" ]; then config_root="$(dirname -- "$cli_config")"; fi ;; esac; fi; '
        'printf "%s\\n" "$config_root"'
    )


_WSL_OPENCODE_DISCOVERY = (
    _wsl_opencode_bootstrap() + '\n'
    'opencode_bin="$(command -v opencode 2>/dev/null || true)"\n'
    'if [ -n "$opencode_bin" ]; then\n'
    '  resolved="$(readlink -f "$opencode_bin" 2>/dev/null || printf "%s" "$opencode_bin")"\n'
    '  case "$resolved" in /mnt/*|*.exe) opencode_bin="" ;; esac\n'
    'fi\n'
)


def _docker_bind(source: str, target: str, *, read_only: bool = False) -> list[str]:
    # --mount rejects missing paths instead of creating empty host directories.
    spec = io.StringIO()
    fields = ["type=bind", f"source={source}", f"target={target}"]
    if read_only:
        fields.append("readonly")
    csv.writer(spec, lineterminator="\r\n").writerow(fields)
    return ["--mount", spec.getvalue()[:-2]]


def _rag_docker_probe(server: list[str]) -> list[str]:
    probe = (
        "from pathlib import Path; from mcp.server.fastmcp import FastMCP; "
        "p = Path('/rag-data'); "
        "assert (p / 'index/manifest.json').is_file(), 'RAG index is missing inside Docker'; "
        "assert (p / 'config/ingestion.json').is_file(), 'RAG settings are missing inside Docker'"
    )
    return [*server[:server.index("/opt/rag/rag_pipeline.py")], "-c", probe]


def native_opencode_config(executable: str | None) -> Path:
    config_base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")).expanduser()
    if executable:
        for args in (["debug", "paths", "config"], ["path", "config"]):
            try:
                probe = subprocess.run([executable, *args], capture_output=True, text=True, timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                break
            lines = probe.stdout.strip().splitlines()
            if probe.returncode == 0 and lines:
                candidate = Path(lines[-1])
                if candidate.is_absolute() and candidate.is_dir():
                    return candidate
                if candidate.is_absolute() and candidate.is_file():
                    return candidate.parent
    return config_base / "opencode"


class RagManager:
    def __init__(self, parent: Any) -> None:
        self.parent = parent  # the Manager instance (say/ask/run/docker)
        self.windows = os.name == "nt"

    # ---- paths / config ----------------------------------------------------
    def load_config(self) -> dict[str, Any]:
        config = {"source_dir": "", "source_dirs": [], "workspace_root": str(WORKSPACE_ROOT_DEFAULT), "compute_mode": "cpu", "include_subdirs": True}
        if CONFIG_FILE.exists():
            try:
                loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    config.update(loaded)
            except Exception:
                pass
        return config

    def save_config(self, config: dict[str, Any]) -> None:
        prior = self.load_config()
        previous_sources = self.source_signature(self.configured_sources(prior))
        current_sources = self.source_signature(self.configured_sources(config))
        prior_index = self.refresh_paths(prior)["index"] / "manifest.json"
        has_index = bool(prior.get("indexed_sources") or prior_index.is_file())
        previous_recursive = bool(prior.get("indexed_include_subdirs", prior.get("include_subdirs", True)))
        current_recursive = bool(config.get("include_subdirs", True))
        indexed_sources = config.get("indexed_sources", prior.get("indexed_sources"))
        indexed_recursive = bool(config.get("indexed_include_subdirs", prior.get("indexed_include_subdirs", True)))
        matches_index = bool(indexed_sources) and current_sources == indexed_sources and current_recursive == indexed_recursive
        if matches_index:
            config.pop("rebuild_required", None)
        elif has_index and (previous_sources != current_sources or previous_recursive != current_recursive):
            config["rebuild_required"] = True
        if not config.get("project_name"):
            anchor = (self.configured_sources(prior) or self.configured_sources(config) or [""])[0]
            config["project_name"] = self.project_name_for_source(anchor)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")

    def refresh_paths(self, config: dict[str, Any]) -> dict[str, Path]:
        sources = self.configured_sources(config)
        workspace = Path(str(config.get("workspace_root", WORKSPACE_ROOT_DEFAULT))).expanduser()
        name = self.project_name_for_source(str(config.get("project_name") or (sources[0] if sources else "")))
        project = workspace / "projects" / name
        return {
            "workspace": workspace,
            "project": project,
            "index": project / "index",
            "reports": project / "reports",
            "config": project / "config",
        }

    @staticmethod
    def configured_sources(config: dict[str, Any]) -> list[str]:
        raw = config.get("source_dirs") or ([config.get("source_dir")] if config.get("source_dir") else [])
        return list(dict.fromkeys(str(path).strip() for path in raw if str(path).strip()))

    @staticmethod
    def project_name_for_source(source: str) -> str:
        name = Path(source).name if source else "default"
        return "".join(char if char.isalnum() or char in "._-" else "_" for char in name) or "default"

    @staticmethod
    def source_signature(sources: list[str]) -> list[str]:
        return [os.path.normcase(os.path.normpath(str(Path(path).expanduser().resolve()))) for path in sources]

    @staticmethod
    def image_for_mode(mode: str) -> str:
        return RAG_IMAGES.get(mode, RAG_IMAGES["cpu"])

    def selected_image(self) -> str:
        return self.image_for_mode(str(self.load_config().get("compute_mode", "cpu")))

    def ensure_settings(self, paths: dict[str, Path]) -> Path:
        settings_path = paths["config"] / "ingestion.json"
        if not settings_path.exists():
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings_path.write_text(json.dumps(DEFAULT_SETTINGS, indent=2, ensure_ascii=False), encoding="utf-8")
        return settings_path

    def setup_status(self) -> dict[str, bool]:
        try:
            result = subprocess.run(["docker", "image", "inspect", self.selected_image()], capture_output=True, text=True, timeout=15, check=False)
        except (OSError, subprocess.TimeoutExpired):
            result = subprocess.CompletedProcess(["docker"], 127)
        return {
            "image": result.returncode == 0,
            "pipeline": PIPELINE.is_file(),
        }

    # ---- Docker image / dependency setup -----------------------------------
    def setup(self, *, torch_mode: str = "cpu", fresh: bool = False) -> bool:
        if torch_mode not in RAG_IMAGES:
            self.parent.say("Choose CPU or CUDA for RAG embeddings.", "yellow")
            return False
        image = self.image_for_mode(torch_mode)
        torch_index = "https://download.pytorch.org/whl/cu128" if torch_mode == "cuda" else "https://download.pytorch.org/whl/cpu"
        self.parent.say(f"Building the Dockerized RAG image ({torch_mode.upper()}). The first build downloads Python dependencies and the embedding runtime.", "cyan")
        options = ["--pull", "--no-cache"] if fresh else []
        result = self.parent.run(["docker", "build", *options, "--build-arg", f"RAG_TORCH_INDEX={torch_index}", "-t", image, "-f", str(RAG_DOCKERFILE), str(ROOT)], capture=False)
        if result.returncode == 0:
            config = self.load_config()
            previous_mode = str(config.get("compute_mode", "cpu"))
            config["compute_mode"] = torch_mode
            config["compute_mode_explicit"] = True
            self.save_config(config)
            self.parent.say("Dockerized RAG environment ready.", "green")
            if previous_mode != torch_mode:
                self.parent.say("Compute mode changed. Reconnect each OpenCode profile so its MCP command uses the selected container image; the index does not need rebuilding.", "yellow")
            return True
        self.parent.say("RAG image build failed. Check Docker Desktop/Engine and the output above.", "red")
        return False

    def check_dependencies(self) -> bool:
        if not self.setup_status()["image"]:
            self.parent.say("RAG Docker image is not built yet. Run RAG setup first.", "yellow")
            return False
        required = ["torch", "sentence-transformers", "chromadb", "rank-bm25", "pypdf", "pyyaml", "mcp"]
        result = self.parent.run(
            ["docker", "run", "--rm", *( ["--gpus", "all"] if self.load_config().get("compute_mode") == "cuda" else []), self.selected_image(), "python", "-c", "import importlib.metadata as m\nfor n in " + repr(required) + ":\n try:\n  print(n, m.version(n))\n except Exception:\n  print(n, 'MISSING')"],
            capture=True,
        )
        if result.stdout:
            self.parent.say(result.stdout.strip(), "gray")
        return result.returncode == 0 and "MISSING" not in (result.stdout or "")

    # ---- pipeline runner ----------------------------------------------------
    def pipeline(self, command: str, *args: str, source: str | list[str], paths: dict[str, Path],
                 browser_results: list[dict] | None = None) -> int:
        if not self.setup_status()["image"]:
            self.parent.say("RAG Docker image is not built yet. Run RAG setup first.", "yellow")
            return 1
        sources = [source] if isinstance(source, str) else list(source)
        missing = [folder for folder in sources if not Path(folder).expanduser().is_dir()]
        if missing:
            self.parent.say("These source folders are unavailable: " + "; ".join(missing), "yellow")
            return 1
        config = self.load_config()
        if config.get("rebuild_required") and command not in {"scan", "preview", "stats"} and not (command == "ingest" and "--rebuild" in args):
            self.parent.say("The source folder list changed. Rebuild the index to apply the new list before searching or connecting OpenCode.", "yellow")
            return 1
        settings_path = self.ensure_settings(paths)
        paths["project"].mkdir(parents=True, exist_ok=True)
        sources = [str(Path(item).expanduser().resolve()) for item in sources]
        project_path = str(paths["project"].resolve()).replace("\\", "/")
        cmd = ["docker", "run", "--rm", "--init", "--label", "com.llama-cpp-docker.component=rag",
               *_docker_bind(project_path, "/rag-data"), "-e", "HF_HOME=/rag-data/model-cache"]
        if not self.windows and hasattr(os, "getuid"):
            cmd[2:2] = ["--user", f"{os.getuid()}:{os.getgid()}"]
        for i, folder in enumerate(sources):
            docker_folder = folder.replace("\\", "/")
            cmd.extend(_docker_bind(docker_folder, f"/sources/{i}", read_only=True))
        if browser_results is not None:
            # Search results also work with an image installed before the browser JSON output was added.
            cmd.extend(_docker_bind((ROOT / "app/rag_pipeline.py").resolve().as_posix(), "/opt/rag/rag_pipeline.py", read_only=True))
        if config.get("compute_mode") == "cuda":
            cmd.extend(["--gpus", "all"])
        cmd.extend([self.image_for_mode(str(config.get("compute_mode", "cpu"))), "python", "/opt/rag/rag_pipeline.py", command])
        if not config.get("include_subdirs", True):
            cmd.append("--no-recursive")
        for i, folder in enumerate(sources):
            cmd.extend(["--source", f"/sources/{i}", "--source-name", f"{i + 1:02d}-{Path(folder).name or 'source'}"])
        cmd.extend(["--index", "/rag-data/index", "--reports", "/rag-data/reports",
                    "--settings", "/rag-data/config/ingestion.json", *args])
        if browser_results is not None:
            cmd.append("--browser-json")
        result = self.parent.run(cmd, capture=browser_results is not None)
        if browser_results is not None:
            marker = "RAG_SEARCH_JSON "
            lines = (result.stdout or "").splitlines()
            payload = next((line[len(marker):] for line in reversed(lines) if line.startswith(marker)), "")
            if result.returncode:
                self.parent.say("\n".join(line for line in lines if not line.startswith(marker))[-3000:], "red")
                return result.returncode
            try:
                matches = json.loads(payload)
                if not isinstance(matches, list) or not all(isinstance(item, dict) for item in matches):
                    raise ValueError("Invalid search results")
            except ValueError:
                self.parent.say("The RAG container did not return valid search results.", "red")
                return 1
            browser_results.extend(matches)
        if result.returncode == 0 and command == "ingest":
            if "--rebuild" in args:
                config["rebuild_required"] = False
            config["indexed_sources"] = self.source_signature(sources)
            config["indexed_include_subdirs"] = bool(config.get("include_subdirs", True))
            self.save_config(config)
        return result.returncode

    # ---- OpenCode MCP connection -------------------------------------------
    def connect_opencode(self, *, target: str = "wsl", distro: str | None = None, user: str | None = None) -> bool:
        config = self.load_config()
        sources = self.configured_sources(config)
        if not sources:
            self.parent.say("No source folder selected. Choose one first.", "yellow")
            return False
        missing = [folder for folder in sources if not Path(folder).expanduser().is_dir()]
        if missing:
            self.parent.say("These source folders are unavailable: " + "; ".join(missing), "yellow")
            return False
        if config.get("rebuild_required"):
            self.parent.say("The source folder list changed. Rebuild the index before connecting OpenCode.", "yellow")
            return False
        paths = self.refresh_paths(config)
        if not (paths["index"] / "manifest.json").is_file():
            self.parent.say("These folders have not been ingested yet. Build the index first, then connect OpenCode.", "yellow")
            return False
        if not self.setup_status()["image"]:
            self.parent.say("RAG Docker image is not built yet. Run setup first.", "yellow")
            return False
        settings_path = self.ensure_settings(paths)
        if target in ("windows", "linux"):
            return self._register_windows(sources, paths, settings_path)
        return self._register_wsl(sources, paths, settings_path, distro=distro, user=user)

    def _server_command(self, sources: list[str], paths: dict[str, Path], *, wsl: bool, docker_exe: str | None = None) -> list[str]:
        project = str(paths["project"].resolve())
        source_paths = [str(Path(source).expanduser().resolve()) for source in sources]
        if wsl:
            if not docker_exe:
                raise RuntimeError("Windows Docker Desktop executable was not found; Local RAG cannot be connected to this WSL profile.")
            project = _windows_docker_path_for_wsl(_wsl_path(project))
            source_paths = [_windows_docker_path_for_wsl(_wsl_path(source)) for source in source_paths]
        project = project.replace("\\", "/")
        source_paths = [source.replace("\\", "/") for source in source_paths]
        command = [docker_exe or "docker", "run", "--rm", "--pull=never", "-i", "--init",
                   "--label", "com.llama-cpp-docker.component=rag",
                   *_docker_bind(project, "/rag-data"), "-e", "HF_HOME=/rag-data/model-cache"]
        if not self.windows and not wsl and hasattr(os, "getuid"):
            command[2:2] = ["--user", f"{os.getuid()}:{os.getgid()}"]
        for i, source in enumerate(source_paths):
            command.extend(_docker_bind(source, f"/sources/{i}", read_only=True))
        config = self.load_config()
        if config.get("compute_mode") == "cuda":
            command.extend(["--gpus", "all"])
        command.extend([self.image_for_mode(str(config.get("compute_mode", "cpu"))), "python", "/opt/rag/rag_pipeline.py", "mcp"])
        for i, source in enumerate(source_paths):
            command.extend(["--source", f"/sources/{i}", "--source-name", f"{i + 1:02d}-{Path(sources[i]).name or 'source'}"])
        if not config.get("include_subdirs", True):
            command.append("--no-recursive")
        command.extend(["--index", "/rag-data/index", "--reports", "/rag-data/reports",
                        "--settings", "/rag-data/config/ingestion.json"])
        return command

    def _register_windows(self, sources: list[str], paths: dict[str, Path], settings_path: Path) -> bool:
        server = self._server_command(sources, paths, wsl=False)
        entry = {"type": "local", "command": server, "environment": {}}
        try:
            docker_probe = subprocess.run(
                _rag_docker_probe(server), cwd=Path.home(), stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.parent.say(f"Could not start the Local RAG container: {exc}", "red")
            return False
        if docker_probe.returncode:
            self.parent.say(docker_probe.stderr.strip() or docker_probe.stdout.strip() or
                            "Docker could not start the Local RAG container.", "red")
            return False
        helper = Path(__file__).resolve().parent.parent / "docker" / "set-opencode-mcp-protocol.py"
        opencode = shutil.which("opencode")
        config_dir = native_opencode_config(opencode)
        version = ""
        if opencode:
            try:
                probe = subprocess.run([opencode, "--version"], capture_output=True, text=True, timeout=10)
                version = probe.stdout.strip() if probe.returncode == 0 else ""
            except (OSError, subprocess.TimeoutExpired):
                pass
        result = subprocess.run(
            [sys.executable, str(helper), "--replace-managed-entry", str(config_dir), "localrag", "local/llama-cpp-rag|rag_pipeline.py", "-", version],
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
        if opencode:
            from opencode_diagnostics import check_mcp, mcp_connection

            try:
                code, output = check_mcp({}, "")
                connected, line = mcp_connection(output, "localrag")
            except (OSError, subprocess.TimeoutExpired) as exc:
                self.parent.say(f"The entry was saved, but OpenCode verification failed: {exc}", "red")
                return False
            if code or not connected:
                self.parent.say("The entry was saved, but OpenCode did not connect Local RAG.", "red")
                self.parent.say(output or "OpenCode did not report a localrag entry.", "red")
                return False
            self.parent.say(line, "green")
        else:
            self.parent.say("OpenCode CLI is unavailable. The Docker launch passed. Check /mcps for the live connection.", "yellow")
        self.parent.say("Restart OpenCode, then run /mcps to confirm it is connected.", "cyan")
        return True

    def _register_wsl(self, sources: list[str], paths: dict[str, Path], settings_path: Path, *, distro: str | None = None, user: str | None = None) -> bool:
        # Select a detected distro/user profile so the config is written for
        # the same Linux account that actually runs OpenCode.
        if not distro:
            selected = self._choose_wsl_profile()
            if selected:
                distro, user = selected
        if not distro:
            return False
        docker_exe = shutil.which("docker.exe")
        if not docker_exe:
            standard = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker/Docker/resources/bin/docker.exe"
            docker_exe = str(standard) if standard.is_file() else None
        if not docker_exe:
            self.parent.say("Could not find Docker Desktop's Windows docker.exe. Ensure Docker Desktop is installed and available on Windows PATH, then retry.", "red")
            return False
        translated = self._run_wsl(
            "set -eu\n"
            "docker_exe=$(wslpath -u " + shlex.quote(docker_exe) + ")\n"
            '[ -x "$docker_exe" ] || { echo "Windows docker.exe is unavailable from this distro. Check WSL interoperability." >&2; exit 1; }\n'
            'printf "RAG_DOCKER=%s\\n" "$docker_exe"\n',
            distro, user,
        )
        docker_wsl = next((line.removeprefix("RAG_DOCKER=") for line in translated.stdout.splitlines()
                           if line.startswith("RAG_DOCKER=/")), "")
        if translated.returncode or not docker_wsl:
            self.parent.say(translated.stderr.strip() or "Could not resolve Windows docker.exe in this WSL profile.", "red")
            return False
        try:
            server = self._server_command(sources, paths, wsl=True, docker_exe=docker_wsl)
        except (RuntimeError, ValueError) as exc:
            self.parent.say(str(exc), "red")
            return False
        entry = json.dumps({"type": "local", "command": server, "environment": {}}, ensure_ascii=False)
        payload_b64 = base64.b64encode(entry.encode("utf-8")).decode("ascii")
        helper = Path(__file__).resolve().parent.parent / "docker" / "set-opencode-mcp-protocol.py"
        helper_b64 = base64.b64encode(helper.read_bytes()).decode("ascii")
        probe = shlex.join(_rag_docker_probe(server))
        self.parent.say(f"Checking Windows Docker and the RAG mounts from WSL: {docker_wsl}", "cyan")
        script = (
            "set -eu\n"
            "cd \"$HOME\"\n" + _WSL_OPENCODE_DISCOVERY +
            "config=\"$(" + _wsl_opencode_config_root_command() + ")\"\n"
            "case \"$config\" in /*) ;; *) echo 'OpenCode returned a non-absolute WSL config path; no files were changed.' >&2; exit 2 ;; esac\n"
            "command -v python3 >/dev/null 2>&1 || { echo 'Python 3 is required to safely update the WSL OpenCode config.' >&2; exit 1; }\n"
            + probe + " </dev/null >/dev/null\n"
            "version=''\n"
            "if [ -n \"$opencode_bin\" ]; then version=\"$(timeout 10 \"$opencode_bin\" --version || true)\"; fi\n"
            "helper=\"$(mktemp)\"; trap 'rm -f \"$helper\"' EXIT\n"
            "printf %s " + helper_b64 + " | base64 -d > \"$helper\"\n"
            "printf %s " + payload_b64 + " | base64 -d | python3 \"$helper\" --replace-managed-entry \"$config\" localrag 'local/llama-cpp-rag|rag_pipeline.py' - \"$version\"\n"
            "if [ -n \"$opencode_bin\" ]; then\n"
            "  echo RAG_MCP_CHECK\n"
            "  timeout 35 \"$opencode_bin\" mcp list </dev/null\n"
            "fi\n"
        )
        result = self._run_wsl(script, distro, user)
        saved, checked, listing = result.stdout.partition("RAG_MCP_CHECK\n")
        if checked:
            from opencode_diagnostics import mcp_connection

            connected, _ = mcp_connection(listing, "localrag")
            if result.returncode or not connected:
                self.parent.say(saved.strip(), "gray")
                self.parent.say((listing.strip() + "\n" + result.stderr.strip()).strip(), "red")
                self.parent.say("Local RAG was saved, but OpenCode could not verify it. Check the output above and any overriding Local RAG entry in the project config.", "red")
                return False
        elif result.returncode != 0:
            self.parent.say(f"Could not register localrag in WSL distro '{distro}' for user '{user or 'default'}'.", "red")
            details = "\n".join(dict.fromkeys(value.strip() for value in (result.stdout or "", result.stderr or "") if value.strip()))
            if details:
                self.parent.say(details, "red")
            return False
        if saved.strip():
            self.parent.say(saved.strip(), "gray")
        if checked:
            self.parent.say("OpenCode verified the Local RAG connection from the WSL user's home folder.", "green")
        else:
            self.parent.say("OpenCode CLI was unavailable in this WSL profile. The Docker launch passed, and the MCP entry is saved. Verify it in /mcps.", "yellow")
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
        # Keep the WSL command line short. Encoding the full setup script in
        # the command arguments can exceed Windows' CreateProcess limit.
        encoded = base64.b64encode(script.encode("utf-8")).decode("ascii")
        wrapper = "base64 -d | sh"

        def run(shell: str, login: bool) -> subprocess.CompletedProcess[str]:
            args = ["wsl.exe", "--distribution", distro]
            if user:
                args.extend(["--user", user])
            args.extend(["--exec", shell, "-lc" if login else "-c", wrapper])
            return subprocess.run(args, cwd=ROOT, input=encoded, text=True, encoding="utf-8",
                                  errors="replace", capture_output=True, timeout=75, check=False)

        try:
            result = run("bash", True)
            if result.returncode != 0 and re.search(
                r"(?i)execvpe\(bash\).*failed|bash:.*(not found|no such file)",
                (result.stdout or "") + "\n" + (result.stderr or ""),
            ):
                result = run("sh", False)
            return result
        except (OSError, subprocess.TimeoutExpired) as exc:
            return subprocess.CompletedProcess(["wsl.exe", "--distribution", distro], 127, "", str(exc))

    def disconnect_opencode(self, *, target: str = "wsl", distro: str | None = None, user: str | None = None) -> bool:
        if target in ("windows", "linux"):
            config_dir = native_opencode_config(shutil.which("opencode"))
            helper = Path(__file__).resolve().parent.parent / "docker" / "set-opencode-mcp-protocol.py"
            result = subprocess.run(
                [sys.executable, str(helper), "--remove", str(config_dir), "localrag", "local/llama-cpp-rag"],
                text=True, capture_output=True, check=False,
            )
            if result.returncode == 0 and "Removed 'localrag'" not in result.stdout:
                result = subprocess.run(
                    [sys.executable, str(helper), "--remove", str(config_dir), "localrag", "rag_pipeline.py"],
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
            "set -eu\n"
            "cd \"$HOME\"\n" + _WSL_OPENCODE_DISCOVERY +
            "config=\"$(" + _wsl_opencode_config_root_command() + ")\"\n"
            "case \"$config\" in /*) ;; *) echo 'OpenCode returned a non-absolute WSL config path; no files were changed.' >&2; exit 2 ;; esac\n"
            "if ! command -v python3 >/dev/null 2>&1; then echo 'Python 3 unavailable; WSL OpenCode config was left untouched.' >&2; exit 1; fi\n"
            "helper=\"$(mktemp)\"; trap 'rm -f \"$helper\"' EXIT\n"
            "printf %s " + helper_b64 + " | base64 -d > \"$helper\"\n"
            "python3 \"$helper\" --remove \"$config\" localrag local/llama-cpp-rag\n"
            "python3 \"$helper\" --remove \"$config\" localrag rag_pipeline.py\n"
        )
        result = self._run_wsl(script, distro, user)
        if result.stdout.strip():
            self.parent.say(result.stdout.strip(), "gray" if result.returncode == 0 else "red")
        if result.stderr.strip():
            self.parent.say(result.stderr.strip(), "red")
        if result.returncode == 0 and "Removed 'localrag'" in result.stdout:
            self.parent.say(f"Removed the app-managed 'localrag' entry from WSL: {distro}", "green")
            return True
        self.parent.say("No app-managed 'localrag' entry was found in that WSL OpenCode config; unrelated entries were left untouched.", "yellow")
        return False
