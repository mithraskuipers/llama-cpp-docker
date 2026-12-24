"""Update context discovery in one existing, manager-owned OpenCode profile."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit, urlunsplit


class ProfileProblem(ValueError):
    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def atomic_write(path: Path, content: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_bytes(content)
        if os.name != "nt":
            temporary.chmod(path.stat().st_mode & 0o777)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def connection_files(config_root: Path) -> tuple[dict[Path, bytes], dict]:
    if not config_root.is_absolute():
        raise ProfileProblem("unavailable", "OpenCode did not report its config directory. Refresh profiles in the manager.")
    folder = config_root / "plugins"
    marker = folder / "llama-cpp-docker.manifest"
    source = folder / "llama-cpp-discovery.ts"
    settings = folder / "llama-cpp-discovery.settings.json"
    paths = (source, settings, marker)
    if any(path.is_symlink() for path in paths):
        raise ProfileProblem("redirected", "The model library files are redirected. Review this profile before updating it.")
    missing = [path.name for path in paths if not path.is_file()]
    if len(missing) == len(paths):
        raise ProfileProblem("not-connected", "Model library not connected. Open OpenCode in the manager, select this profile, and click Connect model library.")
    if missing:
        raise ProfileProblem("incomplete", f"Model library setup is incomplete. Missing: {', '.join(missing)}. Review the profile in OpenCode before reconnecting it.")
    original = {path: path.read_bytes() for path in paths}
    ownership = dict(line.split("=", 1) for line in original[marker].decode("utf-8-sig").splitlines() if "=" in line)
    if (ownership.get("APP_ID") != "llama-cpp-docker"
            or ownership.get("PLUGIN_SHA256") != digest(original[source])
            or ownership.get("SETTINGS_SHA256") != digest(original[settings])):
        raise ProfileProblem("modified", "The model library files differ from the manager’s records. Review the profile’s config files in OpenCode diagnostics before reconnecting.")

    data = json.loads(original[settings])
    if not isinstance(data, dict):
        raise ProfileProblem("unreadable", "The model library settings are unreadable. Review the profile in OpenCode diagnostics.")
    base = urlsplit(str(data.get("baseURL") or ""))
    if not base.hostname or base.scheme != "http" or base.username or base.password:
        raise ProfileProblem("invalid-endpoint", "The model library endpoint is invalid. Review the profile in OpenCode diagnostics.")
    return original, data


def check_profile(config_root: Path) -> dict:
    try:
        _, settings = connection_files(config_root)
    except ProfileProblem as exc:
        return {"status": exc.status, "message": str(exc)}
    except (OSError, ValueError):
        return {"status": "unreadable", "message": "Could not read the model library files. Check file access and review OpenCode diagnostics."}
    return {
        "status": "ready", "message": "Model library connected. Its settings can be updated.",
        "fallback": settings.get("context"),
    }


def update_profile(config_root: Path, context: int, port: int, router_mode: bool, plugin: bytes) -> None:
    original, data = connection_files(config_root)
    source, settings, marker = original
    base = urlsplit(data["baseURL"])
    host = f"[{base.hostname}]" if ":" in base.hostname else base.hostname
    data.update(context=context, routerMode=router_mode, baseURL=urlunsplit(base._replace(netloc=f"{host}:{port}")))
    updated_settings = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    updated_marker = (
        f"APP_ID=llama-cpp-docker\nPLUGIN_SHA256={digest(plugin)}\nSETTINGS_SHA256={digest(updated_settings)}\n"
    ).encode("utf-8")
    changed = []
    try:
        for path, content in ((source, plugin), (settings, updated_settings), (marker, updated_marker)):
            if content != original[path]:
                if path.read_bytes() != original[path]:
                    raise ValueError("The OpenCode discovery files changed during the update.")
                atomic_write(path, content)
                changed.append(path)
    except (OSError, ValueError):
        for path in reversed(changed):
            atomic_write(path, original[path])
        raise


if __name__ == "__main__":
    import base64

    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--check":
            print(json.dumps(check_profile(Path(sys.argv[2]))))
        else:
            config, tokens, server_port, router = sys.argv[1:]
            update_profile(Path(config), int(tokens), int(server_port), router == "true", base64.b64decode(sys.stdin.read()))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
