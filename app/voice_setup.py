"""Install the default Fish Speech checkpoint during voice setup."""

import json
import os
import re
import shutil
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


MODEL_URL = "https://huggingface.co/fishaudio/s2-pro"
REVISION = "1de9996b6be38b745688de084d87a5633f714e4e"
FILES = (
    "LICENSE.md", "chat_template.jinja", "config.json", "special_tokens_map.json",
    "tokenizer.json", "tokenizer_config.json", "model.safetensors.index.json", "codec.pth",
    "model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors",
)
VOICE_PORT_DEFAULTS = {"VOICE_STT_PORT": 9000, "VOICE_TTS_PORT": 8081}
PORT_BIND_ERROR = re.compile(
    r"port is already allocated|address already in use|ports are not available|failed to bind host port"
    r"|only one usage of each socket address|cannot assign requested address", re.IGNORECASE,
)


def start_voice_services(manager, log, root: Path, *, wait: bool = True):
    settings = manager.env()
    install_fish_checkpoint(root, settings, log)
    log("Starting Whisper and Fish Speech." + (" Waiting for both services to be ready." if wait else ""))
    compose = ("compose", "--env-file", ".env", "--profile", "voice",
               "-f", "docker/docker-compose.yml", "-f", "docker/docker-compose.voice.yml")
    services = ("whisper-stt", "fish-tts")
    ready = ("--wait", "--wait-timeout", "300") if wait else ()
    ports = {}
    for key, default in VOICE_PORT_DEFAULTS.items():
        try:
            port = int(settings.get(key) or default)
        except ValueError:
            port = default
        ports[key] = port if 1 <= port <= 65535 else default
    try:
        for attempt in range(12):
            bindings = {key: str(port) for key, port in ports.items()}
            result = manager.run(
                ["docker", *compose, "up", "-d", *ready, *services],
                capture=True, env={**os.environ, **bindings},
            )
            if not result.returncode:
                manager.set_env({**bindings, "VOICE_ENABLED": "true"})
                return
            output = result.stdout or ""
            if not PORT_BIND_ERROR.search(output) or attempt == 11:
                break
            # Docker usually names the failing endpoint and includes its host
            # port. Replace only that port so the other container can be reused.
            conflict = next((key for key, label in (("VOICE_TTS_PORT", "llama-cpp-fish-tts"),
                                                    ("VOICE_STT_PORT", "llama-cpp-whisper-stt"))
                             if any(label in line and PORT_BIND_ERROR.search(line)
                                    for line in output.splitlines())), None)
            if conflict is None:
                conflict = next((key for key, port in ports.items()
                                 if re.search(rf":{port}(?!\d)", output)), None)
            for key in ((conflict,) if conflict else tuple(ports)):
                previous = ports[key]
                reserved = set(ports.values())
                llama_port = settings.get("LLAMA_PORT") or "8080"
                if llama_port.isdecimal():
                    reserved.add(int(llama_port))
                published = manager.published_host_ports()
                for offset in range(1, 257):
                    candidate = (previous - 1 + offset) % 65535 + 1
                    if not manager.port_in_use(candidate, published=published, reserved=reserved):
                        ports[key] = candidate
                        log(f"Voice port {previous} is occupied. Trying {candidate} for {key}.")
                        break
                else:
                    raise RuntimeError(f"No free voice port was found near {previous}.")
        if output:
            log(output)
        raise RuntimeError("The voice services could not start. See the activity log for Docker details.")
    except Exception:
        if settings.get("VOICE_ENABLED", "false").strip().lower() not in ("true", "1", "yes", "on"):
            manager.docker(*compose, "stop", *services, quiet=True, timeout=30)
        raise


def voice_services_ready(manager):
    states = manager.docker(
        "inspect", "--format", "{{if and .State.Running .State.Health}}{{.State.Health.Status}}{{end}}",
        "llama-cpp-whisper-stt", "llama-cpp-fish-tts", timeout=5,
    )
    return states.returncode == 0 and states.stdout.split() == ["healthy", "healthy"]


def _request(url, token):
    request = Request(url)
    if token:
        # Hugging Face may redirect weights to a signed storage URL.
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    return urlopen(request, timeout=60)


def _has_size(path, size):
    return path.is_file() and path.stat().st_size == size


def install_fish_checkpoint(root: Path, env, log):
    checkpoint = env.get("VOICE_FISH_CHECKPOINT") or "checkpoints/s2-pro"
    decoder = env.get("VOICE_FISH_DECODER") or "checkpoints/s2-pro/codec.pth"
    if (checkpoint, decoder) != ("checkpoints/s2-pro", "checkpoints/s2-pro/codec.pth"):
        log("Using the custom Fish Speech checkpoint configured in .env.")
        return

    directory = root / ".data/voice/fish-checkpoints/s2-pro"
    manifest = directory / f".installed-{REVISION}.json"
    try:
        sizes = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sizes = {}
    if isinstance(sizes, dict) and all(isinstance(sizes.get(name), int) and sizes[name] > 0
           and _has_size(directory / name, sizes[name]) for name in FILES):
        log("Fish Speech S2-Pro is already downloaded.")
        return

    token = (env.get("HF_TOKEN") or os.environ.get("HF_TOKEN", "")).strip()
    try:
        with _request(f"https://huggingface.co/api/models/fishaudio/s2-pro/tree/{REVISION}", token) as response:
            sizes = {entry["path"]: entry["size"] for entry in json.load(response)
                     if entry["type"] == "file" and entry["path"] in FILES}
        if any(not isinstance(sizes.get(name), int) or sizes[name] <= 0 for name in FILES):
            raise RuntimeError("Hugging Face returned an incomplete Fish Speech file list. Try again.")

        directory.mkdir(parents=True, exist_ok=True)
        pending = [name for name in FILES if not _has_size(directory / name, sizes[name])]
        needed = sum(sizes[name] for name in pending)
        if shutil.disk_usage(directory).free < needed:
            raise RuntimeError(f"Free up {needed / 10**9:.1f} GB for the remaining Fish Speech files, then retry.")
        for index, name in enumerate(pending, 1):
            target = directory / name
            partial = target.with_name(name + ".part")
            log(f"Downloading Fish Speech file {index} of {len(pending)}: {name} ({sizes[name] / 10**6:.1f} MB)")
            try:
                with _request(f"{MODEL_URL}/resolve/{REVISION}/{name}", token) as response, partial.open("wb") as file:
                    shutil.copyfileobj(response, file, length=1024 * 1024)
                if not _has_size(partial, sizes[name]):
                    raise RuntimeError(f"The download of {name} was incomplete. Enable voice services to retry.")
                partial.replace(target)
            finally:
                partial.unlink(missing_ok=True)
        manifest.write_text(json.dumps(sizes), encoding="utf-8")
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError(
                "Hugging Face denied access. Open the Fish Speech model page to check access, "
                "save an authorized read token in Settings, then enable voice services again."
            ) from None
        raise RuntimeError(f"Hugging Face returned HTTP {exc.code}. Enable voice services to retry.") from None
    except (URLError, TimeoutError):
        raise RuntimeError("The Fish Speech download connection failed. Enable voice services to retry.") from None
