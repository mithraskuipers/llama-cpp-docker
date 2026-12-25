"""Shared llama.cpp router model downloader.

The manager's text menu and the Textual dashboard both download Hugging Face
models through llama.cpp's multi-model router API (POST /models plus the
/models/sse progress stream). Keeping that protocol in one place stops the two
interfaces from drifting apart.

A :class:`DownloadCallbacks` instance adapts the generic engine to a concrete
user interface:

* ``say`` renders status lines (text menu) or stores them on the job (dashboard).
* ``set_progress`` updates the byte counter and percentage.
* ``should_cancel`` reports whether the user asked to pause (X key, Pause button).
* ``mark_paused`` is invoked when a pause was requested through the router.
* ``model_status`` polls the router's model list to detect completion/failure.
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def open_router(url, *, timeout: float, api_key: str = ""):
    request = urllib.request.Request(url) if isinstance(url, str) else url
    if api_key:
        if urllib.parse.urlsplit(request.full_url).hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("The manager only sends the llama.cpp key to its local service.")
        request.add_unredirected_header("Authorization", f"Bearer {api_key}")
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(request, timeout=timeout)


class RouterError(RuntimeError):
    """The llama.cpp router rejected or could not complete a download."""


def is_hf_model(model: str) -> bool:
    """Return True for ``user/repository`` or ``user/repository:quantization``."""
    return bool(re.fullmatch(r"[^/\s]+/[^/\s]+(?::[^/\s]+)?", model))


def is_gated_error(text: str) -> bool:
    return bool(re.search(r"403|401|restricted|authorized|gated", text, re.I))


class DownloadCallbacks:
    """Interface used by :class:`ModelDownloader` to talk to the caller."""

    def say(self, value: str) -> None:
        """Render a status line."""

    def set_progress(self, done: int, total: int, percent: int | None) -> None:
        """Report byte progress."""

    def opened(self) -> None:
        """Called once the download has been accepted by the router."""

    def should_cancel(self) -> bool:
        """Return True when the user requested a pause."""
        return False

    def mark_paused(self) -> None:
        """Report that the download was paused via the router."""

    def model_status(self, base_url: str, model: str) -> tuple[str, bool]:
        """Return (status, listed) from the router model inventory."""
        with urllib.request.urlopen(base_url + "/models", timeout=10) as response:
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


class ModelDownloader:
    """Download a Hugging Face model through the llama.cpp router API.

    The download runs until it completes, fails, is paused by the caller, or
    one of the inactivity timeouts fires. ``callbacks`` receives progress and
    status updates; see :class:`DownloadCallbacks`.
    """

    #: How long to keep waiting after the byte counter reaches 100% for llama.cpp
    #: to confirm the model files are finalized.
    FINALIZATION_TIMEOUT = 300.0
    #: How long to wait for new byte progress before pausing a stuck download.
    IDLE_TIMEOUT = 600.0
    #: How often to poll the model inventory while waiting.
    STATUS_INTERVAL = 10.0
    #: How often to report a heartbeat while waiting.
    HEARTBEAT_INTERVAL = 30.0

    def __init__(self, callbacks: DownloadCallbacks) -> None:
        self.callbacks = callbacks

    @staticmethod
    def _pause(base_url: str, model: str, api_key: str = "") -> None:
        payload = json.dumps({"model": model}).encode("utf-8")
        request = urllib.request.Request(base_url + "/models/unload", data=payload, headers={"Content-Type": "application/json"}, method="POST")
        try:
            open_router(request, timeout=10, api_key=api_key).close()
        except (urllib.error.URLError, TimeoutError, OSError):
            pass

    def _open_sse(self, base_url: str, api_key: str = "") -> tuple[Any, "queue.Queue[str | None]", threading.Event]:
        stream = open_router(base_url + "/models/sse", timeout=3600, api_key=api_key)
        events: queue.Queue[str | None] = queue.Queue()
        stop_reader = threading.Event()

        def read_events() -> None:
            try:
                while not stop_reader.is_set():
                    raw = stream.readline()
                    if not raw:
                        break
                    events.put(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
            except (OSError, ValueError):
                pass
            finally:
                events.put(None)

        reader = threading.Thread(target=read_events, daemon=True)
        reader.start()
        return stream, events, stop_reader

    def router_port(self, manager: Any) -> int:
        """Return the published router host port or raise :class:`RouterError`."""
        port = manager.container_port(manager.inspect())
        if not str(port).isdigit():
            raise RouterError("The router has no published host port. Restart the service and try again.")
        return int(port)

    def check_health(self, base_url: str) -> bool:
        """Return True when llama.cpp answers /health."""
        try:
            with urllib.request.urlopen(base_url + "/health", timeout=4) as response:
                return response.status < 400
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return False

    def run(self, model: str, manager: Any, *, replace_cache: bool = False) -> None:
        """Download ``model`` through the router.

        The manager supplies the published port and active server API key. On success returns without raising; on
        failure or timeout raises :class:`RouterError`.
        """
        if not model or model.lower().endswith(".gguf"):
            return
        if not is_hf_model(model):
            raise RouterError("Router downloads need a Hugging Face model in user/repository:quantization format.")

        base_url = f"http://127.0.0.1:{self.router_port(manager)}"
        api_key = manager.server_api_key()
        if not self.check_health(base_url):
            raise RouterError(f"The router is not responding at {base_url}.")

        if replace_cache:
            self.callbacks.say("Removing the selected cached variant")
            query = urllib.parse.urlencode({"model": model})
            delete = urllib.request.Request(base_url + "/models?" + query, method="DELETE")
            try:
                with open_router(delete, timeout=30, api_key=api_key) as response:
                    result = json.loads(response.read().decode("utf-8", errors="replace") or "{}")
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError, OSError) as exc:
                raise RouterError(f"llama.cpp could not remove the cached model: {exc}") from exc
            if not isinstance(result, dict) or not result.get("success"):
                raise RouterError("llama.cpp could not remove this cached model. Stop any active use and try again.")

        try:
            state, listed = self.callbacks.model_status(base_url, model)
        except (OSError, ValueError):
            state, listed = "unknown", False
        if not replace_cache and listed and state in ("loaded", "unloaded", "sleeping"):
            self.callbacks.say("The model is already available in the router cache.")
            return
        if not replace_cache and listed and state == "downloading":
            self.callbacks.say("Reconnecting to the download already running in llama.cpp.")
        else:
            payload = json.dumps({"model": model, "sidecars": ["mmproj"]}).encode("utf-8")
            request = urllib.request.Request(base_url + "/models", data=payload, headers={"Content-Type": "application/json"}, method="POST")
            self.callbacks.say("Connecting to Hugging Face and checking model files")
            try:
                with open_router(request, timeout=30, api_key=api_key) as response:
                    result = json.loads(response.read().decode("utf-8", errors="replace") or "{}")
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError, OSError) as exc:
                raise RouterError(self._describe_start_failure(exc)) from exc
            if not isinstance(result, dict) or not result.get("success"):
                error = result.get("error") if isinstance(result, dict) else None
                detail = str(error.get("message") if isinstance(error, dict) else error or "")
                detail = detail or "llama.cpp rejected the download request."
                if is_gated_error(detail):
                    detail = "Hugging Face denied access. Accept the model terms, then save an authorized token in the manager."
                raise RouterError(detail)

        try:
            stream, events, stop_reader = self._open_sse(base_url, api_key)
        except (OSError, ValueError) as exc:
            raise RouterError("Could not connect to download progress. Use Resume to reconnect; existing files are kept.") from exc
        try:
            self.callbacks.opened()
            event_name = ""
            completed = False
            last_progress = last_status_check = last_heartbeat = time.monotonic()
            finalizing_since: float | None = None
            done = total = 0
            stream_closed = False
            while True:
                now = time.monotonic()
                try:
                    line = events.get(timeout=2)
                except queue.Empty:
                    line = ""
                if line is None:
                    stream_closed = True
                    line = ""
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                elif line.startswith("data:"):
                    try:
                        event = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        event = {}
                    if str(event.get("model", "")).lower() == model.lower():
                        name = str(event.get("event") or event_name)
                        data = event.get("data") or {}
                        if name == "download_progress":
                            progress = data.get("progress", data) if isinstance(data, dict) else {}
                            counters = list(progress.values()) if isinstance(progress, dict) else []
                            reported_done = sum(int(item.get("done", 0)) for item in counters if isinstance(item, dict))
                            total = sum(int(item.get("total", 0)) for item in counters if isinstance(item, dict))
                            # The router reports the file's byte position, including
                            # any bytes it reused from disk.
                            if reported_done > done:
                                last_progress = now
                            done = reported_done
                            percent = min(100, int(done * 100 / total)) if total else None
                            if percent is not None and percent >= 100 and finalizing_since is None:
                                finalizing_since = now
                            self.callbacks.set_progress(done, total, percent)
                        elif name == "download_finished":
                            completed = True
                            break
                        elif name == "download_failed":
                            if isinstance(data, dict) and data.get("stopped"):
                                self.callbacks.mark_paused()
                                return
                            raise RouterError("llama.cpp reported that the model download failed. Review Docker logs for details.")
                now = time.monotonic()
                if now - last_status_check >= self.STATUS_INTERVAL:
                    last_status_check = now
                    try:
                        model_state, listed = self.callbacks.model_status(base_url, model)
                    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError):
                        model_state, listed = "unknown", False
                    if listed and model_state in ("unloaded", "loaded", "sleeping"):
                        completed = True
                        break
                    if model_state == "failed":
                        raise RouterError("llama.cpp could not finalize this model. Review Docker logs, then retry; completed files are kept.")
                if finalizing_since is not None and now - finalizing_since >= self.FINALIZATION_TIMEOUT:
                    self._pause(base_url, model, api_key)
                    raise RouterError("Progress reached 100%, but llama.cpp did not confirm completion after 5 minutes. The download was paused; partial files remain. Check View downloads and retry if needed.")
                if finalizing_since is None and now - last_progress >= self.IDLE_TIMEOUT:
                    self._pause(base_url, model, api_key)
                    raise RouterError("No download progress arrived for 10 minutes. The download was paused and partial files are kept. Check Docker logs and internet access, then retry.")
                if stream_closed:
                    try:
                        model_state, listed = self.callbacks.model_status(base_url, model)
                    except (OSError, ValueError):
                        model_state, listed = "unknown", False
                    completed = listed and model_state in ("unloaded", "loaded", "sleeping")
                    if completed:
                        break
                    raise RouterError("llama.cpp closed its progress stream before confirming completion. Check View downloads and retry if needed; existing files remain available.")
                if self.callbacks.should_cancel():
                    self._pause(base_url, model, api_key)
                    self.callbacks.mark_paused()
                    return
                if now - last_heartbeat >= self.HEARTBEAT_INTERVAL:
                    self.callbacks.say("Downloading or finalizing the model. Files remain under ./models/downloaded.")
                    last_heartbeat = now
            if not completed:
                raise RouterError("The progress stream closed before llama.cpp confirmed completion. Reopen View downloads to check whether the model is available.")
        finally:
            stop_reader.set()
            stream.close()
        try:
            urllib.request.urlopen(base_url + "/models?reload=1", timeout=15).close()
        except (urllib.error.URLError, TimeoutError, OSError):
            pass

    def _describe_start_failure(self, exc: Exception) -> str:
        detail = str(exc)
        if is_gated_error(detail):
            return "Hugging Face denied access. Accept the model terms, then save an authorized token in the manager."
        return f"The router could not start the download: {detail}"
