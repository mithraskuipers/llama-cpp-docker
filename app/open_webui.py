"""Manage the optional Open WebUI service on the llama.cpp Compose network."""

import json
import os
import secrets


SERVICE = "llama-cpp-open-webui"
SPEECH_SERVICE = "llama-cpp-open-webui-speech"


def _inspect(manager, name):
    result = manager.docker("inspect", name, timeout=5)
    if result.returncode:
        return {}
    return json.loads(result.stdout)[0]


def status(manager):
    info = _inspect(manager, SERVICE)
    config = manager.env()
    runtime = dict(item.split("=", 1) for item in (info.get("Config", {}).get("Env") or []) if "=" in item)
    state = info.get("State", {})
    bindings = (info.get("NetworkSettings", {}).get("Ports") or {}).get("8080/tcp") or []
    port = bindings[0]["HostPort"] if bindings else ""
    running = bool(state.get("Running"))
    ready = running and (state.get("Health") or {}).get("Status") == "healthy"
    return {
        "running": running,
        "ready": ready,
        "url": f"http://127.0.0.1:{port}/" if ready and port.isdecimal() else "",
        "search": runtime.get("ENABLE_WEB_SEARCH", config.get("OPEN_WEBUI_SEARCH", "false")) == "true",
        "voice": (runtime.get("AUDIO_STT_ENGINE") == "openai" if runtime
                  else config.get("OPEN_WEBUI_VOICE", "false") == "true"),
    }


def start(manager, *, key, search, voice, log, recreate=False):
    args = ["docker", "compose", "--env-file", ".env", "--profile", "open-webui",
            "-f", "docker/docker-compose.yml", "-f", "docker/docker-compose.open-webui.yml"]
    services = ["open-webui"]
    if search:
        args.extend(("-f", "docker/docker-compose.open-webui.search.yml"))
    if voice:
        args.extend(("-f", "docker/docker-compose.open-webui.voice.yml"))
        services.append("open-webui-speech")
    secret = manager.env().get("OPEN_WEBUI_SECRET_KEY")
    if not secret:
        secret = secrets.token_hex(32)
        manager.set_env({"OPEN_WEBUI_SECRET_KEY": secret})
    log("Starting Open WebUI. The first run downloads its Docker image.")
    up = ["up", "-d", "--wait", "--wait-timeout", "240"]
    if recreate:
        up.append("--force-recreate")
    result = manager.run(
        [*args, *up, *services],
        capture=True, env={**os.environ, "OPEN_WEBUI_LLAMA_KEY": key or "local", "OPEN_WEBUI_SECRET_KEY": secret},
    )
    if result.returncode:
        if result.stdout:
            log(result.stdout)
        raise RuntimeError("Open WebUI failed to start. See the activity log for Docker details.")
    if not voice:
        _stop(manager, SPEECH_SERVICE)
    manager.set_env({"OPEN_WEBUI_SEARCH": str(search).lower(), "OPEN_WEBUI_VOICE": str(voice).lower()})
    return True


def _stop(manager, name):
    if _inspect(manager, name).get("State", {}).get("Running"):
        result = manager.docker("stop", name, timeout=30)
        if result.returncode:
            raise RuntimeError(f"Could not stop {name}. Check Docker status.")


def stop(manager):
    _stop(manager, SERVICE)
    _stop(manager, SPEECH_SERVICE)
    return True
