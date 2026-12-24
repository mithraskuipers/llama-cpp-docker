"""Update context discovery in one existing, manager-owned OpenCode profile."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit, urlunsplit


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


def update_profile(config_root: Path, context: int, port: int, router_mode: bool, plugin: bytes) -> None:
    if not config_root.is_absolute():
        raise ValueError("OpenCode did not report an absolute config directory.")
    folder = config_root / "plugins"
    marker = folder / "llama-cpp-docker.manifest"
    source = folder / "llama-cpp-discovery.ts"
    settings = folder / "llama-cpp-discovery.settings.json"
    paths = (source, settings, marker)
    if not all(path.is_file() for path in paths):
        raise ValueError("Connect the model library for this OpenCode profile before updating it.")
    if any(path.is_symlink() for path in paths):
        raise ValueError("The OpenCode discovery files are redirected. Review this profile before updating it.")
    original = {path: path.read_bytes() for path in paths}
    ownership = dict(line.split("=", 1) for line in original[marker].decode("utf-8-sig").splitlines() if "=" in line)
    digest = lambda content: hashlib.sha256(content).hexdigest()
    if (ownership.get("APP_ID") != "llama-cpp-docker"
            or ownership.get("PLUGIN_SHA256") != digest(original[source])
            or ownership.get("SETTINGS_SHA256") != digest(original[settings])):
        raise ValueError("The OpenCode discovery files were modified. Review this profile before updating it.")

    data = json.loads(original[settings])
    if not isinstance(data, dict):
        raise ValueError("The OpenCode discovery settings are unreadable.")
    base = urlsplit(data["baseURL"])
    if not base.hostname or base.scheme != "http" or base.username or base.password:
        raise ValueError("The existing OpenCode discovery endpoint is invalid.")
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
        config, tokens, server_port, router = sys.argv[1:]
        update_profile(Path(config), int(tokens), int(server_port), router == "true", base64.b64decode(sys.stdin.read()))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
