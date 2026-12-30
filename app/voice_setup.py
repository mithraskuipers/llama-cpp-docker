"""Install the default Fish Speech checkpoint during voice setup."""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener, urlopen

from fish_speech import speech_request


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


VOICE_COMPOSE = ("compose", "--env-file", ".env", "--profile", "voice", "--profile", "voice-piper",
                 "-f", "docker/docker-compose.yml", "-f", "docker/docker-compose.voice.yml")
TTS_SERVICES = {"fish": "fish-tts", "piper": "piper-tts"}
VOICE_SERVICES = ("whisper-stt", *TTS_SERVICES.values())


class VoiceSetupError(RuntimeError):
    """A startup failure with a reason that belongs in the dashboard."""


def _checkpoint_files(root):
    directory = root / ".data/voice/fish-checkpoints/s2-pro"
    manifest = directory / f".installed-{REVISION}.json"
    try:
        sizes = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sizes = {}
    return directory, manifest, sizes if isinstance(sizes, dict) else {}


def fish_download_needed(root, env):
    if _custom_fish_checkpoint(env):
        return False
    directory, _, sizes = _checkpoint_files(root)
    return not all(isinstance(sizes.get(name), int) and sizes[name] > 0
                   and _has_size(directory / name, sizes[name]) for name in FILES)


def _custom_fish_checkpoint(env):
    return ((env.get("VOICE_FISH_CHECKPOINT") or "checkpoints/s2-pro") != "checkpoints/s2-pro"
            or (env.get("VOICE_FISH_DECODER") or "checkpoints/s2-pro/codec.pth") != "checkpoints/s2-pro/codec.pth")


def active_voice_provider(settings):
    return "piper" if settings.get("VOICE_TTS_ACTIVE") == "piper" else "fish"


def stop_voice_services(manager):
    return manager.docker(*VOICE_COMPOSE, "stop", *VOICE_SERVICES, timeout=40).returncode == 0


def start_voice_services(manager, log, root: Path, *, wait: bool = True, provider: str | None = None,
                         reuse_active: bool = False, downloads_approved: bool = False, progress=None):
    settings = manager.env()
    preference = provider or settings.get("VOICE_TTS_PROVIDER") or "auto"
    if preference not in ("auto", "fish", "piper"):
        raise ValueError("Choose automatic, Fish Speech, or Piper for spoken replies.")
    if downloads_approved and preference in ("auto", "fish"):
        manager.set_env({"VOICE_FISH_APPROVED_REVISION": REVISION})
    selected = preference
    if preference == "auto" and (not wait or reuse_active) and active_voice_provider(settings) == "piper":
        selected = "piper"
    fish_approved = downloads_approved or settings.get("VOICE_FISH_APPROVED_REVISION") == REVISION
    if selected in ("auto", "fish") and not fish_approved and fish_download_needed(root, settings):
        raise VoiceSetupError("Fish Speech needs model files. Open Voice Assistant to review and approve the download.")
    ports = {}
    for key, default in VOICE_PORT_DEFAULTS.items():
        try:
            port = int(settings.get(key) or default)
        except ValueError:
            port = default
        ports[key] = port if 1 <= port <= 65535 else default

    try:
        log("Starting Whisper for transcription.")
        _start_container(manager, log, settings, ports, "whisper-stt", "VOICE_STT_PORT", wait, root)
        if selected in ("auto", "fish"):
            try:
                install_fish_checkpoint(root, settings, log, progress=progress, approved=fish_approved)
                manager.docker(*VOICE_COMPOSE, "stop", "piper-tts", quiet=True, timeout=30)
                gpu = _gpu_snapshot(manager)
                if gpu:
                    log(gpu)
                log("Starting Fish Speech. Loading S2-Pro can take several minutes.")
                _start_container(manager, log, settings, ports, "fish-tts", "VOICE_TTS_PORT", wait, root)
                if wait:
                    _check_synthesis(manager, log, ports["VOICE_TTS_PORT"], "fish")
                selected = "fish"
            except (OSError, RuntimeError) as error:
                if selected != "auto":
                    raise
                log(f"{error} Switching to Piper for local speech.")
                selected = "piper"

        if selected == "piper":
            manager.docker(*VOICE_COMPOSE, "stop", "fish-tts", quiet=True, timeout=30)
            log("Starting Piper. It downloads the English and Dutch voices on first use.")
            _start_container(manager, log, settings, ports, "piper-tts", "VOICE_TTS_PORT", wait, root)
            if wait:
                _check_synthesis(manager, log, ports["VOICE_TTS_PORT"], "piper")
        manager.set_env({**{key: str(port) for key, port in ports.items()}, "VOICE_ENABLED": "true",
                         "VOICE_TTS_PROVIDER": preference, "VOICE_TTS_ACTIVE": selected})
        log(f"Spoken replies use {'Piper' if selected == 'piper' else 'Fish Speech'}.")
    except (OSError, RuntimeError):
        if settings.get("VOICE_ENABLED", "false").strip().lower() not in ("true", "1", "yes", "on"):
            stop_voice_services(manager)
        raise


def stream_compose(args, root, env, log):
    """Stream plain Docker output while retaining a bounded tail for errors."""
    lines = deque(maxlen=150)
    timed_out = threading.Event()
    try:
        process = subprocess.Popen(args, cwd=root, env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, errors="replace")
    except FileNotFoundError:
        return subprocess.CompletedProcess(args, 127, "Docker was not found. Start Docker Desktop or install Docker Engine.")

    def abort():
        if process.poll() is None:
            timed_out.set()
            process.kill()

    timer = threading.Timer(1800, abort)
    timer.daemon = True
    with process:
        timer.start()
        try:
            for raw in process.stdout:
                line = raw.strip()
                if line and (not lines or line != lines[-1]):
                    lines.append(line)
                    log(line)
            code = process.wait()
        finally:
            timer.cancel()
    if timed_out.is_set():
        lines.append("Docker did not finish within 30 minutes.")
        code = 124
    return subprocess.CompletedProcess(args, code, "\n".join(lines))


def _start_container(manager, log, settings, ports, service, port_key, wait, root):
    ready = ("--wait", "--wait-timeout", "300") if wait else ()
    extra = ("--build",) if service == "piper-tts" else ()
    for attempt in range(12):
        bindings = {key: str(port) for key, port in ports.items()}
        compose_env = {**os.environ, **bindings}
        if settings.get("VOICE_FISH_REFERENCES"):
            compose_env["VOICE_FISH_REFERENCES"] = settings["VOICE_FISH_REFERENCES"]
        result = stream_compose(
            ["docker", "compose", "--ansi", "never", "--progress", "plain",
             *VOICE_COMPOSE[1:], "up", "-d", *ready, *extra, service],
            root, compose_env, log,
        )
        if result.returncode == 0:
            return
        output = result.stdout or ""
        if not PORT_BIND_ERROR.search(output) or attempt == 11:
            break

        previous = ports[port_key]
        reserved = set(ports.values())
        llama_port = settings.get("LLAMA_PORT") or "8080"
        if llama_port.isdecimal():
            reserved.add(int(llama_port))
        published = manager.published_host_ports()
        for offset in range(1, 257):
            candidate = (previous - 1 + offset) % 65535 + 1
            if not manager.port_in_use(candidate, published=published, reserved=reserved):
                ports[port_key] = candidate
                log(f"{service} port {previous} is occupied. Trying {candidate}.")
                break
        else:
            raise RuntimeError(f"No free port was found near {previous} for {service}.")

    detail = _log_container_failure(manager, log, service)
    last_line = next((line for line in reversed(output.splitlines()) if line.strip()), "")
    reason = detail or last_line or f"Docker exited with code {result.returncode}."
    log(f"{service} startup failed. {reason}")
    raise VoiceSetupError(f"{service} could not start. {reason}")


def _log_container_failure(manager, log, service):
    name = f"llama-cpp-{service}"
    state = manager.docker(
        "inspect", "--format",
        "image={{.Config.Image}} state={{.State.Status}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}} {{.State.Error}} "
        "{{if .State.Health}}{{range .State.Health.Log}}{{println .Output}}{{end}}{{end}}",
        name, timeout=8,
    )
    logs = manager.docker("logs", "--tail", "45", name, timeout=8)
    state_text = state.stdout.strip() if state.returncode == 0 else ""
    logs_text = logs.stdout.strip() if logs.returncode == 0 else ""
    if state_text:
        log(f"{service} container state and health checks:\n{state_text[-2000:]}")
    if logs_text:
        log(f"{service} startup log:\n{logs_text[-6500:]}")
    if not (state_text or logs_text):
        log(f"{service}: Docker has no saved state or logs for this container.")
    detail = (state_text + " " + logs_text).lower()
    if "out of memory" in detail or "oom=true" in detail:
        return "The container ran out of memory. Fish Speech and llama.cpp may be sharing GPU memory."
    if "driver version is insufficient" in detail or "cuda driver" in detail:
        return "The log reports a CUDA driver or runtime problem."
    if "permission denied" in detail or "cannot write to" in detail:
        return "The container could not access a mounted file or directory."
    if "checkpoint" in detail and ("no such file" in detail or "not found" in detail or "not a directory" in detail):
        return "Fish Speech could not find a required checkpoint file inside its container."
    return ""


def _gpu_snapshot(manager):
    result = manager.run(
        ["nvidia-smi", "--query-gpu=name,driver_version,memory.free,memory.total", "--format=csv,noheader"],
        capture=True, timeout=5,
    )
    if result.returncode or not result.stdout.strip():
        return ""
    rows = []
    for line in result.stdout.splitlines():
        parts = line.split(",")
        if len(parts) == 4:
            name, driver, free, total = [part.strip() for part in parts]
            rows.append(f"{name}, driver {driver}, {free} free of {total}")
    return "NVIDIA GPU memory before Fish Speech startup: " + "; ".join(rows) if rows else ""


def voice_diagnostics(manager):
    details = []
    gpu = _gpu_snapshot(manager)
    if gpu:
        details.append(gpu)
    for service in VOICE_SERVICES:
        _log_container_failure(manager, details.append, service)
    return "\n\n".join(details)


def _check_synthesis(manager, log, port, provider):
    log("Checking that the speech provider can generate audio.")
    opener = build_opener(ProxyHandler({}))
    try:
        languages = ("en", "nl") if provider == "piper" else ("en",)
        for language in languages:
            sample = "Hallo." if language == "nl" else "Hello."
            request = speech_request(f"http://127.0.0.1:{port}", provider, sample, language=language)
            with opener.open(request, timeout=60) as response:
                header = response.read(12)
                if header[:4] != b"RIFF" or header[8:] != b"WAVE" or not response.read(1):
                    raise ValueError("No WAV audio returned.")
                while response.read(65536):
                    pass
    except (OSError, ValueError) as error:
        detail = _log_container_failure(manager, log, TTS_SERVICES[provider])
        raise VoiceSetupError(f"{TTS_SERVICES[provider]} could not produce test audio. {detail or error}") from None


def voice_services_ready(manager, provider):
    states = manager.docker(
        "inspect", "--format", "{{if and .State.Running .State.Health}}{{.State.Health.Status}}{{end}}",
        "llama-cpp-whisper-stt", f"llama-cpp-{TTS_SERVICES[provider]}", timeout=5,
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


def install_fish_checkpoint(root: Path, env, log, *, approved=False, progress=None):
    if _custom_fish_checkpoint(env):
        log("Using the custom Fish Speech checkpoint configured in .env.")
        return

    if not fish_download_needed(root, env):
        log("Fish Speech S2-Pro is already downloaded.")
        return
    if not approved:
        raise VoiceSetupError("Fish Speech needs model files. Open Voice Assistant to review and approve the download.")

    directory, manifest, _ = _checkpoint_files(root)
    token = (env.get("HF_TOKEN") or os.environ.get("HF_TOKEN", "")).strip()
    try:
        log("Checking the Fish Speech file list and available disk space.")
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
        if pending:
            log(f"Fish Speech needs {needed / 10**9:.2f} GB across {len(pending)} files. Completed files will be reused.")
        completed = 0
        for index, name in enumerate(pending, 1):
            target = directory / name
            partial = target.with_name(name + ".part")
            log(f"Downloading Fish Speech file {index} of {len(pending)}: {name} ({sizes[name] / 10**6:.1f} MB)")
            written = 0
            last_report = time.monotonic()

            def report():
                done = completed + written
                if progress:
                    progress({"file": name, "index": index, "count": len(pending), "bytes": done, "total": needed})
                log(f"Fish Speech download {done / needed:.1%} · {done / 10**9:.2f} of {needed / 10**9:.2f} GB · file {index}/{len(pending)}")

            report()
            try:
                with _request(f"{MODEL_URL}/resolve/{REVISION}/{name}", token) as response, partial.open("wb") as file:
                    while chunk := response.read1(1024 * 1024):
                        file.write(chunk)
                        written += len(chunk)
                        if written > sizes[name]:
                            raise VoiceSetupError(f"Hugging Face returned more data than expected for {name}.")
                        if time.monotonic() - last_report >= 2:
                            report()
                            last_report = time.monotonic()
                if not _has_size(partial, sizes[name]):
                    raise RuntimeError(f"The download of {name} was incomplete. Enable voice services to retry.")
                partial.replace(target)
                report()
                completed += written
            finally:
                partial.unlink(missing_ok=True)
        manifest.write_text(json.dumps(sizes), encoding="utf-8")
        log("Fish Speech model files are ready.")
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError(
                "Hugging Face denied access. Open the Fish Speech model page to check access, "
                "save an authorized read token in Settings, then enable voice services again."
            ) from None
        raise RuntimeError(f"Hugging Face returned HTTP {exc.code}. Enable voice services to retry.") from None
    except (URLError, TimeoutError):
        raise RuntimeError("The Fish Speech download connection failed. Enable voice services to retry.") from None
    finally:
        if progress:
            progress(None)
