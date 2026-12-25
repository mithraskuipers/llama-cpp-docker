"""Inspect global OpenCode integrations without changing the profile."""
import base64
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

from download import open_router
from llama_manager import ROOT

FILES = {
    "json": "opencode.json",
    "jsonc": "opencode.jsonc",
    "settings": "plugins/llama-cpp-discovery.settings.json",
    "plugin": "plugins/llama-cpp-discovery.ts",
    "command": "commands/llama-search.md",
}
SERVERS = {"Web Search": "llama-cpp-web-search", "Local RAG": "localrag"}
spec = importlib.util.spec_from_file_location("mcp_config", ROOT / "docker/set-opencode-mcp-protocol.py")
config_helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(config_helper)


def roots(profile):
    default = "" if profile.get("Distro") else str(
        Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"
    )
    search = profile.get("SearchRoot") or profile.get("ConfigRoot") or default
    return profile.get("ConfigRoot") or search, search


def files_for(profile):
    llama, search = roots(profile)
    files = {}
    locations = [(key, name, llama if key in ("settings", "plugin") else search)
                 for key, name in FILES.items()]
    if llama != search:
        locations.extend((f"rag_{key}", FILES[key], llama) for key in ("json", "jsonc"))
    for key, name, root in locations:
        if not root:
            continue
        if profile.get("Distro"):
            root = "//wsl.localhost/" + profile["Distro"] + root
        path = Path(root) / name
        if path.is_file():
            files[key] = path
    return files


def wsl(profile, script):
    encoded = base64.b64encode(script.encode()).decode()
    return ["wsl.exe", "--distribution", profile["Distro"], "--user", profile["User"],
            "--exec", "bash", "-lc", "printf %s " + encoded + " | base64 -d | bash"]


def run(args, timeout, *, cwd=None):
    result = subprocess.run(args, cwd=cwd or Path.home(), stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=timeout)
    def decode(data):
        return data.decode("utf-16-le" if b"\x00" in data[:100] else "utf-8", errors="replace")
    return result.returncode, "\n".join(filter(None, (decode(result.stdout), decode(result.stderr)))).strip()


def mcp_connection(output, name):
    """Parse OpenCode's server row, ignoring references in error and log lines."""
    plain = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    pattern = rf"^[ \t]*(?:[^\s\w]+[ \t]+)?{re.escape(name)}[ \t]+(?P<state>\S.*)$"
    match = re.search(pattern, plain, re.M)
    if not match:
        return False, ""
    return bool(re.match(r"connected\b", match["state"], re.I)), match[0].strip()


def check_mcp(profile, project):
    if profile.get("Distro"):
        from rag import _WSL_OPENCODE_DISCOVERY

        if project and not PurePosixPath(project).is_absolute():
            raise ValueError("Enter an absolute Linux project path as seen from this WSL profile.")
        directory = shlex.quote(project) if project else '"$HOME"'
        script = (
            "set -eu\n"
            f"cd -- {directory}\n"
            + _WSL_OPENCODE_DISCOVERY
            + '[ -n "$opencode_bin" ] || { echo "OpenCode CLI is unavailable in this WSL profile." >&2; exit 127; }\n'
            + 'exec "$opencode_bin" mcp list\n'
        )
        return run(wsl(profile, script), 45)

    directory = Path(project).expanduser() if project else Path.home()
    if not directory.is_absolute() or not directory.is_dir():
        raise ValueError("Enter an existing absolute project path for this profile.")
    executable = shutil.which("opencode")
    if not executable:
        return 127, "OpenCode CLI is unavailable. Use /mcps in OpenCode Desktop from the project you want to check."
    return run([executable, "mcp", "list"], 45, cwd=directory)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get_json(url, *, api_key=""):
    if api_key:
        with open_router(url, timeout=4, api_key=api_key) as response:
            return json.loads(response.read(2_000_000))
    with build_opener(ProxyHandler({}), NoRedirect()).open(url, timeout=4) as response:
        return json.loads(response.read(2_000_000))


def describe_model_context(base, rows=None, *, api_key=""):
    """Report the server allocation and the live window of a loaded model."""
    try:
        props = get_json(base + "/props", api_key=api_key)
        if not isinstance(props, dict):
            return ""
        configured = (props.get("ui_settings") or {}).get("llamaCppManager") or {}
        context = configured.get("context")
        slots = configured.get("parallel")
        measured = (props.get("default_generation_settings") or {}).get("n_ctx")
        model_name = props.get("model_alias")
        if props.get("role") == "router":
            if rows is None:
                inventory = get_json(base + "/models", api_key=api_key)
                rows = inventory.get("data") or []
            active = next((row.get("id") for row in rows if isinstance(row, dict)
                           and isinstance(row.get("status"), dict) and row["status"].get("value") == "loaded"), None)
            if active:
                try:
                    query = urlencode({"model": active, "autoload": "false"})
                    model_props = get_json(base + "/props?" + query, api_key=api_key)
                    measured = (model_props.get("default_generation_settings") or {}).get("n_ctx")
                    model_name = active
                except (OSError, ValueError, AttributeError):
                    pass
        summary = []
        if isinstance(context, int) and context > 0:
            summary.append(f"Server configured for {context:,} tokens across {slots} request slot(s)")
        if isinstance(measured, int) and measured > 0:
            model_label = model_name if isinstance(model_name, str) and model_name else "Loaded model"
            summary.append(f"{model_label} reports {measured:,} tokens per request")
        else:
            summary.append("per-request limit unavailable until a model is loaded")
        return ". ".join(summary) + "."
    except (OSError, ValueError, AttributeError, TypeError):
        return ""


def model_api(profile, settings, *, api_key=""):
    base = urlsplit(settings["baseURL"])
    if base.scheme != "http" or base.username or base.password or not base.hostname:
        raise ValueError("Expected a local HTTP endpoint in the plugin settings.")
    from ipaddress import ip_address
    host = base.hostname
    address = ip_address(host) if host != "localhost" else None
    port = base.port or 80
    saved = f"http://{'[' + host + ']' if ':' in host else host}:{port}"
    endpoints = ("/models", "/v1/models") if settings.get("routerMode") else ("/v1/models", "/models")
    if profile.get("Distro"):
        if api_key:
            return ("Needs key", "Start OpenCode in this WSL profile with LLAMA_CPP_API_KEY set to the launcher’s chat key, then check /models.")
        script = """
gateway=$(awk '$2 == "00000000" && $3 != "00000000" { print $3; exit }' /proc/net/route)
gateway=$(python3 -c 'import sys; s=sys.argv[1]; print(".".join(str(b) for b in bytes.fromhex(s)[::-1]))' "$gateway")
for base in SAVED LOOPBACK ${gateway:+http://$gateway:PORT}; do
  for endpoint in ENDPOINTS; do
    if reply=$(curl --noproxy '*' -fsS --max-time 2 "$base$endpoint" 2>/dev/null) &&
       printf '%s' "$reply" | python3 -c 'import json,sys; sys.exit(not json.load(sys.stdin).get("data"))' 2>/dev/null; then
      printf 'MODEL_API_OK %s\n' "$base$endpoint"
      exit 0
    fi
  done
done
echo 'No model inventory from the saved endpoint, loopback, or WSL gateway. Check that llama.cpp, curl and Python 3 are available.'
exit 1
""".replace("SAVED", shlex.quote(saved)).replace("LOOPBACK", f"http://127.0.0.1:{port}").replace(
            "PORT", str(port)).replace("ENDPOINTS", " ".join(endpoints))
        code, output = run(wsl(profile, script), 18)
        match = re.search(r"^MODEL_API_OK (.+)$", output, re.M)
        return ("Passed", match[1]) if code == 0 and match else ("Failed", output)
    if address and not address.is_loopback:
        return "Not checked", "The saved endpoint is outside local loopback."
    for endpoint in endpoints:
        try:
            rows = get_json(saved + endpoint, api_key=api_key).get("data")
            if isinstance(rows, list) and rows:
                details = describe_model_context(saved, rows, api_key=api_key)
                return "Passed", "\n".join(filter(None, (saved + endpoint, details)))
        except (OSError, ValueError, AttributeError):
            continue
    return "Failed", f"No model inventory at {saved}. Start llama.cpp with a model."


def inspect_profile(profile, search_port=None, live=False, project="", api_key=""):
    files = files_for(profile)
    checks = []

    def add(name, status, detail):
        checks.append({"name": name, "status": status, "detail": detail[:1500]})

    settings = None
    if "settings" in files and "plugin" in files:
        try:
            settings = json.loads(files["settings"].read_text(encoding="utf-8-sig"))
            if not isinstance(settings, dict) or not isinstance(settings.get("baseURL"), str):
                raise ValueError("Missing baseURL in plugin settings.")
            add("llama.cpp configuration", "Configured", "Discovery plugin and endpoint settings are present.")
            bundled = (ROOT / "docker/opencode-plugin/index.ts").read_text(encoding="utf-8-sig")
            if files["plugin"].read_text(encoding="utf-8-sig") != bundled:
                add("OpenCode model discovery plugin", "Update available",
                    "This profile differs from the bundled plugin. Use Connect model library to update the app-managed copy, then restart OpenCode.")
            fallback = settings.get("context")
            if isinstance(fallback, int):
                add("Saved OpenCode context fallback", "Configured",
                    f"{fallback:,} tokens. The discovery plugin uses live server and model settings when available.")
        except (OSError, ValueError) as exc:
            settings = None
            add("llama.cpp configuration", "Failed", str(exc))
    elif "settings" in files or "plugin" in files:
        add("llama.cpp configuration", "Incomplete", "The discovery plugin or its settings file is missing.")
    else:
        add("llama.cpp configuration", "Not configured", "No discovery plugin files found.")

    llama_root, search_root = roots(profile)
    servers = {}
    error = None
    for key in ("json", "jsonc", "rag_json", "rag_jsonc"):
        if key not in files:
            continue
        try:
            config = json.loads(config_helper.strip_jsonc_comments(files[key].read_text(encoding="utf-8-sig")))
            for provider_key in ("providers", "provider"):
                providers = config.get(provider_key)
                provider = providers.get("llama-cpp") if isinstance(providers, dict) else None
                models = provider.get("models") if isinstance(provider, dict) else None
                if isinstance(models, dict) and any(isinstance(model, dict) and model.get("limit")
                                                   for model in models.values()):
                    add("OpenCode context overrides", "Review",
                        f"{files[key].name} contains explicit llama.cpp model limits. Review those settings if OpenCode still shows an old limit.")
            mcp = config.get("mcp", {})
            selected = ("localrag",) if key.startswith("rag_") else (
                ("llama-cpp-web-search",) if llama_root != search_root else SERVERS.values()
            )
            servers.update({name: mcp[name] for name in selected if name in mcp})
            nested = mcp.get("servers")
            if isinstance(nested, dict):
                servers.update({name: nested[name] for name in selected if name in nested})
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            error = f"{files[key].name}: {exc}"
    for name, key in SERVERS.items():
        entry = servers.get(key)
        if error:
            add(name + " configuration", "Failed", error)
        elif not isinstance(entry, dict):
            add(name + " configuration", "Not configured", f"No {key} entry found in the global config.")
        elif entry.get("disabled") or entry.get("enabled") is False:
            add(name + " configuration", "Disabled", f"{key} is disabled in the global config.")
        elif not ((entry.get("type") == "local" and entry.get("command")) or
                  (entry.get("type") == "remote" and entry.get("url"))):
            add(name + " configuration", "Incomplete", f"{key} has no usable command or URL.")
        elif key == "localrag" and profile.get("Distro") and isinstance(entry.get("command"), list) and (
            entry["command"][0] == "docker" and any("local/llama-cpp-rag:" in str(arg) for arg in entry["command"])
        ):
            add(name + " configuration", "Update required",
                "The saved Local RAG entry calls Linux docker. Update Local RAG for this profile to use Windows Docker Desktop.")
        else:
            add(name + " configuration", "Configured", f"{key} is present in the global config.")

    if live:
        if settings:
            try:
                add("llama.cpp model API", *model_api(profile, settings, api_key=api_key))
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                add("llama.cpp model API", "Failed", str(exc))
        if search_port:
            try:
                response = get_json(f"http://127.0.0.1:{int(search_port)}/search?q=llama.cpp&format=json")
                if not isinstance(response.get("results"), list):
                    raise ValueError("JSON search response did not contain a results list.")
                add("SearXNG search API (manager host)", "Passed", f"Returned {len(response['results'])} results.")
            except (ValueError, OSError, AttributeError) as exc:
                add("SearXNG search API (manager host)", "Failed", str(exc))
        else:
            add("SearXNG search API (manager host)", "Not checked", "Start SearXNG to check its search API.")
        try:
            scope = project or "profile home directory"
            code, output = check_mcp(profile, project)
            if code == 127:
                add("OpenCode MCP connection check", "Not checked", output)
            else:
                for name, key in SERVERS.items():
                    connected, line = mcp_connection(output, key)
                    if code or (line and not connected) or (key in servers and not line):
                        status = "Failed"
                    else:
                        status = "Passed" if connected else "Not configured"
                    detail = line if status == "Passed" else output or f"No {key} connection reported."
                    add(name + " OpenCode connection", status, f"Location: {scope}\n{detail}")
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            add("OpenCode MCP connection check", "Failed", str(exc))
    return {"roots": [root for root in dict.fromkeys(roots(profile)) if root],
            "files": [{"key": key, "path": str(path)} for key, path in files.items()], "checks": checks}


def reveal_config(profile, key):
    path = files_for(profile).get(key)
    if path is None:
        raise ValueError("The selected profile file no longer exists.")
    if sys.platform == "win32":
        subprocess.Popen(["notepad.exe", str(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-t", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])
    return path
