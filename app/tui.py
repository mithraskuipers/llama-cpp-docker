"""Keyboard-first terminal interface for the llama.cpp manager."""

from __future__ import annotations

import shutil
import sys
import json
import subprocess
from typing import Any
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Header, LoadingIndicator, RichLog, Select, Static


class ManagerTui(App[int]):
    """A calm dashboard that keeps the existing manager flows available."""

    TITLE = "llama.cpp manager"
    SUB_TITLE = "Local AI, made simple"
    CSS = """
    Screen {
        background: #111318;
        color: #f1f3f4;
    }
    Header {
        background: #111318;
        color: #f1f3f4;
        height: 1;
    }
    Footer {
        background: #20232a;
        color: #c1c7d0;
    }
    #page {
        width: 100%;
        height: 1fr;
        overflow-y: auto;
        padding: 0 2 1 2;
    }
    #welcome {
        height: auto;
        padding: 0;
        color: #aab2bf;
    }
    #welcome-title {
        color: #f1f3f4;
        text-style: bold;
    }
    #status-grid {
        grid-size: 2;
        grid-gutter: 0 1;
        height: auto;
        margin: 0 0 1 0;
    }
    .status-card {
        height: auto;
        min-height: 3;
        border: round #343943;
        background: #1b1e25;
        padding: 0 1;
    }
    .card-label {
        color: #aab2bf;
        text-style: bold;
    }
    .card-value {
        color: #f1f3f4;
        text-style: bold;
    }
    #section-grid {
        grid-size: 2;
        grid-gutter: 0 1;
        height: auto;
    }
    .action-group {
        height: auto;
        border: round #343943;
        background: #1b1e25;
        padding: 0 1;
    }
    .section-title {
        height: 1;
        padding: 0;
        color: #aab2bf;
        text-style: bold;
    }
    .action-description {
        height: auto;
        color: #aab2bf;
    }
    Button {
        width: auto;
        min-width: 0;
        height: 2;
        padding: 0 1;
        margin: 0 1 0 0;
        border: none;
        background: #1b1e25;
        color: #e8eaed;
        content-align: left middle;
    }
    Button:hover, Button:focus {
        background: #2a303b;
        color: #aecbfa;
    }
    Button.-primary {
        background: #3b78d8;
        color: #ffffff;
    }
    Button.-primary:hover, Button.-primary:focus {
        background: #4b88e8;
        color: #ffffff;
    }
    #footer-note {
        height: auto;
        padding: 1 0 0 0;
        color: #aab2bf;
    }
    """
    BINDINGS = [
        Binding("q", "quit", "Quit", show=True),
        Binding("r", "refresh", "Refresh status", show=True),
    ]

    def __init__(self, manager: Any) -> None:
        super().__init__()
        self.manager = manager
        self._busy = False
        self._ui_ready = False
        self._service_label = "Checking status..."
        self._backend_label = "Checking installation..."
        self._docker_label = "Checking Docker..."

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with VerticalScroll(id="page"):
            with Vertical(id="welcome"):
                yield Static("Your local model server", id="welcome-title")
                yield Static("Start chatting, manage models, or adjust your setup.")
            with Grid(id="status-grid"):
                with Vertical(classes="status-card"):
                    yield Static("SERVICE", classes="card-label")
                    yield Static("Checking status...", id="service-value", classes="card-value")
                with Vertical(classes="status-card"):
                    yield Static("MODEL", classes="card-label")
                    yield Static("Checking configuration...", id="model-value", classes="card-value")
                with Vertical(classes="status-card"):
                    yield Static("BACKEND", classes="card-label")
                    yield Static("Checking installation...", id="backend-value", classes="card-value")
                with Vertical(classes="status-card"):
                    yield Static("DOCKER", classes="card-label")
                    yield Static("Checking Docker Engine...", id="docker-value", classes="card-value")
                with Vertical(classes="status-card"):
                    yield Static("GPU", classes="card-label")
                    yield Static("Checking NVIDIA hardware...", id="gpu-value", classes="card-value")
            with Grid(id="section-grid"):
                with Vertical(classes="action-group"):
                    yield Static("SERVICE", classes="section-title")
                    yield Button("Start service", id="start")
                    yield Button("Stop service", id="stop")
                    yield Button("Restart service", id="restart")
                    yield Button("Connection details", id="details")
                with Vertical(classes="action-group"):
                    yield Static("MODELS", classes="section-title")
                    yield Button("Add or switch a model", id="models")
                    yield Button("Manage downloaded models", id="cache")
                    yield Button("Set Hugging Face token", id="token")
                with Vertical(classes="action-group"):
                    yield Static("INSTALLATION", classes="section-title")
                    yield Button("Install or reinstall", id="install")
                    yield Button("Uninstall", id="uninstall")
                with Vertical(classes="action-group"):
                    yield Static("CONFIGURATION", classes="section-title")
                    yield Button("Context window", id="context")
                with Vertical(classes="action-group"):
                    yield Static("OPENCODE CONNECTION", classes="section-title")
                    yield Static("Connect OpenCode to your local server.", classes="action-description")
                    yield Button("Configure OpenCode", id="opencode")
                with Vertical(classes="action-group"):
                    yield Static("WEB SEARCH", classes="section-title")
                    yield Static("Manage SearXNG search for OpenCode.", classes="action-description")
                    yield Button("Manage web search", id="websearch")
            yield Static("Setup opens a focused terminal flow and returns here. Web search stays in this dashboard. Use Tab and Enter, R to refresh, or Q to quit.", id="footer-note")
        yield Footer()

    def on_mount(self) -> None:
        self._ui_ready = True
        self._apply_layout(self.size.width)
        self.query_one("#start", Button).focus()
        self.refresh_status()

    def on_resize(self, event: Any) -> None:
        if self._ui_ready:
            self._apply_layout(event.size.width)

    def _apply_layout(self, width: int) -> None:
        columns = 1 if width < 72 else 2
        self.query_one("#status-grid", Grid).styles.grid_size_columns = columns
        self.query_one("#section-grid", Grid).styles.grid_size_columns = columns

    @work(thread=True, exclusive=True)
    def refresh_status(self) -> None:
        gpus, _ = self.manager.nvidia(check_docker=False)
        gpu = ", ".join(item["name"] for item in gpus) if gpus else "CPU only"
        if not shutil.which("docker"):
            self._publish_status("Docker CLI not installed", self.manager.env().get("LLAMA_MODEL") or "No model selected", "Not available", "Install Docker Desktop" if self.manager.windows else "Install Docker Engine", gpu)
            return
        if self.manager.docker("info", quiet=True).returncode:
            self._publish_status("Docker is not running", self.manager.env().get("LLAMA_MODEL") or "No model selected", "Waiting for Docker", "Start Docker Desktop" if self.manager.windows else "Start Docker Engine", gpu)
            return
        if self.manager.docker("compose", "version", quiet=True).returncode:
            self._publish_status("Docker Compose unavailable", self.manager.env().get("LLAMA_MODEL") or "No model selected", "Waiting for Compose v2", "Update Docker or install Compose v2", gpu)
            return
        container = self.manager.inspect()
        state = (container or {}).get("State", {})
        if not container:
            service = "Not installed" if not self.manager.installed_images() else "Stopped"
        else:
            service, _ = self.manager.container_status(state)
            service = service.replace("RUNNING and healthy", "Running and ready")
            service = service.replace("RUNNING (health check failed)", "Running with a health issue")
            service = service.replace("STARTING (model is loading)", "Starting model")
            service = service.title()
            port = self.manager.container_port(container)
            if port and state.get("Running"):
                service += f" · port {port}"
        env = self.manager.env()
        model = env.get("LLAMA_MODEL") or "No model selected"
        images = self.manager.installed_images()
        if container or images:
            profile, mode = self.manager.backend(container)
            image_mode = "Prebuilt" if mode == "prebuilt" else "Source build"
            backend = f"{profile.upper()} · {image_mode}"
        else:
            backend = "Not installed"
        docker = "Ready · Compose v2"
        self._publish_status(service, model, backend, docker, gpu)

    def _publish_status(self, service: str, model: str, backend: str, docker: str, gpu: str) -> None:
        try:
            self.call_from_thread(self._set_status, service, model, backend, docker, gpu)
        except RuntimeError:
            pass

    def _set_status(self, service: str, model: str, backend: str, docker: str, gpu: str) -> None:
        self._service_label = service
        self._backend_label = backend
        self._docker_label = docker
        start_button = self.query_one("#start", Button)
        details_button = self.query_one("#details", Button)
        install_button = self.query_one("#install", Button)
        start_button.variant = "default"
        details_button.variant = "default"
        install_button.variant = "default"
        if docker.startswith("Ready"):
            if backend == "Not installed":
                install_button.variant = "primary"
            elif service.lower() == "stopped" or service.lower().startswith("not started"):
                start_button.variant = "primary"
            elif "running" in service.lower():
                details_button.variant = "primary"
        service_widget = self.query_one("#service-value", Static)
        model_widget = self.query_one("#model-value", Static)
        backend_widget = self.query_one("#backend-value", Static)
        docker_widget = self.query_one("#docker-value", Static)
        gpu_widget = self.query_one("#gpu-value", Static)
        service_widget.update(service)
        service_lower = service.lower()
        if "failed" in service_lower or "health issue" in service_lower:
            service_widget.styles.color = "#b3261e"
        elif "ready" in service_lower or "running" in service_lower:
            service_widget.styles.color = "#188038"
        elif "starting" in service_lower:
            service_widget.styles.color = "#b06000"
        else:
            service_widget.styles.color = "#5f6368"
        model_widget.update(model)
        model_widget.styles.color = "#e8aa57" if "no model" in model.lower() else "#f1f3f4"
        backend_widget.update(backend)
        backend_widget.styles.color = "#aab2bf" if backend == "Not installed" or backend == "Not available" else "#f1f3f4"
        docker_widget.update(docker)
        docker_widget.styles.color = "#188038" if docker.startswith("Ready") else "#b06000"
        gpu_widget.update(gpu)
        gpu_widget.styles.color = "#f1f3f4" if gpu != "CPU only" else "#aab2bf"

    def action_refresh(self) -> None:
        self.notify("Refreshing service status", timeout=2)
        self.refresh_status()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        action = event.button.id
        if not action or self._busy:
            return
        if action == "start" and self._service_label.lower() == "not installed":
            self.notify("Install the llama.cpp image first, then return here to start the service.", title="Installation required", severity="warning", timeout=8)
            return
        if action == "models" and self._backend_label == "Not installed":
            self.notify("Install the llama.cpp image first, then add a model.", title="Installation required", severity="warning", timeout=8)
            return
        needs_docker = {"start", "stop", "restart", "details", "install", "uninstall", "models"}
        if action in needs_docker and not self._docker_label.startswith("Ready"):
            self.notify(self._docker_label, title="Docker is not ready", severity="warning", timeout=8)
            return
        callbacks = {
            "start": self.manager.start_service,
            "stop": self.manager.stop_service,
            "restart": lambda: self.manager.start_service(restart=True),
            "details": self.manager.show_status,
            "models": self.manager.manage_model,
            "cache": self.manager.model_cache,
            "token": self.manager.configure_token,
            "install": self.manager.install,
            "uninstall": self.manager.uninstall,
            "context": self.manager.configure_context,
            "opencode": lambda: self.manager.host_integration("opencode-configure"),
        }
        callback = callbacks.get(action)
        if callback:
            self._run_flow(action, callback)
        elif action == "websearch":
            self.push_screen(WebSearchScreen(self.manager))

    def _run_flow(self, action: str, callback: Any) -> None:
        self._busy = True
        for button in self.query(Button):
            button.disabled = True
        self.notify("Opening setup", title=action.replace("_", " ").title(), timeout=2)
        try:
            with self.suspend():
                callback()
        except (OSError, RuntimeError) as exc:
            self.notify(str(exc), title="Action could not finish", severity="error", timeout=8)
        except Exception as exc:
            self.notify(f"{type(exc).__name__}: {exc}", title="Action failed", severity="error", timeout=8)
        finally:
            self._busy = False
            for button in self.query(Button):
                button.disabled = False
            self.refresh_status()


class WebSearchScreen(Screen[None]):
    """Manage SearXNG and per-profile OpenCode setup without leaving the TUI."""

    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back"), Binding("r", "refresh_status", "Refresh")]
    CSS = """
    #web-search-page { height: 1fr; width: 100%; overflow-y: auto; padding: 0 2 1 2; }
    .web-card { height: auto; border: round #343943; background: #1b1e25; padding: 0 1; margin: 0 0 1 0; }
    .web-title { color: #f1f3f4; text-style: bold; }
    .web-muted { color: #aab2bf; }
    #profile-select { width: 1fr; margin: 0; }
    #profile-note { height: auto; color: #aab2bf; padding: 0; }
    .web-actions { height: auto; }
    .web-actions Button { width: auto; min-width: 0; height: 2; padding: 0 1; margin: 0 1 0 0; }
    #web-log { display: none; height: 6; max-height: 10; border: round #343943; background: #15181e; margin: 1 0; }
    #back { margin: 0; }
    ModalScreen { align: center middle; background: #000000 65%; }
    #confirm-box { width: 64; max-width: 90%; height: auto; border: round #586174; background: #20232a; padding: 1 1; }
    #confirm-box Static { height: auto; padding: 0 0 1 0; }
    #confirm-buttons { height: auto; align-horizontal: right; }
    #confirm-buttons Button { width: auto; min-width: 0; height: 2; padding: 0 1; margin-left: 1; }
    """

    def __init__(self, manager: Any) -> None:
        super().__init__()
        self.manager = manager
        self.profiles: dict[str, dict[str, Any]] = {}
        self._busy = False
        self._has_loaded = False
        self._port = "8888"
        self._service = "Checking status..."
        self._host_docker_ready = False

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with VerticalScroll(id="web-search-page"):
            with Vertical(classes="web-card"):
                yield Static("Web search", classes="web-title")
                yield Static("Local SearXNG search for your OpenCode profiles.", classes="web-muted")
                yield Static("Checking service...", id="searxng-state", classes="web-title")
                yield Static("Search page: http://localhost:8888", id="searxng-address", classes="web-muted")
                yield LoadingIndicator(id="profile-loading")
            with Vertical(classes="web-card"):
                yield Static("OPENCODE PROFILE", classes="web-title")
                yield Select([], prompt="Loading profiles...", id="profile-select", disabled=True)
                yield Static("Each Windows or WSL profile has its own OpenCode configuration.", id="profile-note")
                with Horizontal(classes="web-actions"):
                    yield Button("Configure or repair", id="configure", variant="primary", disabled=True)
                    yield Button("Remove setup", id="undo", disabled=True)
            with Vertical(classes="web-card"):
                yield Static("SEARXNG SERVICE", classes="web-title")
                with Horizontal(classes="web-actions"):
                    yield Button("Start or repair", id="start-searxng", disabled=True)
                    yield Button("Stop", id="stop-searxng", disabled=True)
                    yield Button("Remove container", id="remove-searxng", disabled=True)
            yield RichLog(id="web-log", markup=False, wrap=True, highlight=False)
            yield Button("Back to dashboard", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#back", Button).focus()
        self.refresh_data()

    @work(thread=True, exclusive=True)
    def refresh_data(self) -> None:
        try:
            if self.manager.windows:
                helper = self.manager_root / "docker" / "web-search.ps1"
                command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-StatusJson"]
            else:
                helper = self.manager_root / "docker" / "web-search.sh"
                command = ["bash", str(helper), "--status-json"]
            result = subprocess.run(command, cwd=self.manager_root, capture_output=True, text=True, timeout=120, check=False)
            if result.returncode:
                raise RuntimeError(result.stdout.strip() or result.stderr.strip() or "Could not read the Web Search setup status.")
            data = json.loads(result.stdout)
            self._post(self._apply_data, data)
        except Exception as exc:
            self._post(self._show_error, str(exc))

    @property
    def manager_root(self):
        return Path(__file__).resolve().parent.parent

    def _post(self, callback: Any, *args: Any) -> None:
        try:
            self.call_from_thread(self._apply_if_mounted, callback, args)
        except RuntimeError:
            pass

    def _apply_if_mounted(self, callback: Any, args: tuple[Any, ...]) -> None:
        if self.is_mounted:
            callback(*args)

    def _apply_data(self, data: dict[str, Any]) -> None:
        if not self._has_loaded:
            self.query_one("#profile-loading", LoadingIndicator).remove()
            self._has_loaded = True
        self._port = str(data.get("Port") or "8888")
        self._service = str(data.get("Service") or "unavailable")
        labels = {"running": "Running", "exited": "Stopped", "not installed": "Not installed", "unavailable": "Unavailable"}
        state = labels.get(self._service.lower(), self._service.title())
        state_widget = self.query_one("#searxng-state", Static)
        state_widget.update(f"SearXNG  {state}")
        state_widget.styles.color = "#81c995" if state == "Running" else "#e8aa57" if state in ("Stopped", "Not installed") else "#f28b82"
        self.query_one("#searxng-address", Static).update(f"Search page: http://localhost:{self._port}")
        self.profiles = {str(item["Label"]): item for item in data.get("Profiles", [])}
        host_profile = self.profiles.get("Windows") if self.manager.windows else next(iter(self.profiles.values()), {})
        self._host_docker_ready = bool(host_profile and host_profile.get("Docker") == "Available")
        self._set_service_actions()
        select = self.query_one("#profile-select", Select)
        choices = [(label, label) for label in self.profiles]
        select.set_options(choices)
        select.disabled = not choices
        if choices:
            select.value = choices[0][1]
            self._update_profile(choices[0][1])
        else:
            select.prompt = "No OpenCode profiles found"
            self.query_one("#profile-note", Static).update("Install OpenCode in Windows or a WSL distro, then refresh this screen.")

    def _show_error(self, message: str) -> None:
        if not self._has_loaded:
            self.query_one("#profile-loading", LoadingIndicator).remove()
            self._has_loaded = True
        self.query_one("#searxng-state", Static).update("Could not read Web Search status")
        self.query_one("#profile-note", Static).update(message)
        self._host_docker_ready = False
        self._set_profile_actions(None)
        self._set_service_actions()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "profile-select":
            self._update_profile(event.value)

    def _update_profile(self, label: Any) -> None:
        profile = self.profiles.get(str(label))
        self._set_profile_actions(profile)
        if not profile:
            return
        configured = bool(profile.get("Configured"))
        opencode_ready = profile.get("OpenCode") == "CLI available"
        docker_ready = profile.get("Docker") == "Available"
        state = "Web search is configured" if configured else "Web search is not configured"
        readiness = "Ready to configure" if opencode_ready and docker_ready else "Setup requirements are missing"
        guidance = []
        if not self._host_docker_ready:
            readiness = "SearXNG needs Docker on this computer"
            guidance.append("Start Docker Desktop on Windows before configuring search")
        if not opencode_ready:
            if str(profile.get("Label", "")) == "Windows":
                guidance.append("In Git Bash, run: curl -fsSL https://opencode.ai/v2/install | bash. A config folder alone is not enough")
            else:
                guidance.append("Install the OpenCode CLI inside this Linux profile and verify with command -v opencode")
        if not docker_ready:
            if str(profile.get("Label", "")).startswith("WSL:"):
                distro = str(profile.get("Distro") or "this distro")
                guidance.append(f"In Docker Desktop Settings > Resources > WSL Integration, enable {distro}, Apply & Restart, then run docker info inside it")
            else:
                guidance.append("Start Docker Desktop and verify with docker info")
        details = f"{state}. {readiness}."
        if guidance:
            details += " " + ". ".join(guidance) + "."
        if str(profile.get("Label", "")).startswith("WSL:"):
            details += " OpenCode and Docker integration are configured separately for every WSL distro."
        self.query_one("#profile-note", Static).update(details)

    def _set_profile_actions(self, profile: dict[str, Any] | None) -> None:
        ready = bool(self._host_docker_ready and profile and profile.get("OpenCode") == "CLI available" and profile.get("Docker") == "Available")
        configured = bool(profile and profile.get("Configured"))
        self.query_one("#configure", Button).disabled = not ready or self._busy
        self.query_one("#undo", Button).disabled = not configured or self._busy

    def _set_service_actions(self) -> None:
        exists = self._service.lower() not in ("not installed", "unavailable")
        self.query_one("#start-searxng", Button).disabled = self._busy or not self._host_docker_ready
        self.query_one("#stop-searxng", Button).disabled = self._busy or not self._host_docker_ready or self._service.lower() != "running"
        self.query_one("#remove-searxng", Button).disabled = self._busy or not self._host_docker_ready or not exists

    def on_button_pressed(self, event: Button.Pressed) -> None:
        action = event.button.id
        if action == "back":
            self.app.pop_screen()
            return
        if self._busy or not action:
            return
        if action == "remove-searxng":
            self.app.push_screen(ConfirmRemoveScreen(), self._remove_confirmed)
            return
        if action in ("configure", "undo"):
            profile = self.profiles.get(str(self.query_one("#profile-select", Select).value))
            if not profile:
                return
            target = str(profile.get("Distro") or "Windows") if self.manager.windows else ""
            if self.manager.windows and not target:
                target = "Windows"
            self.run_action(action, target)
        elif action == "start-searxng":
            self.run_action("start", "")
        elif action == "stop-searxng":
            self.run_action("stop", "")

    def _remove_confirmed(self, confirmed: bool | None) -> None:
        if confirmed:
            self.run_action("remove", "")

    @work(thread=True, exclusive=True)
    def run_action(self, action: str, target: str) -> None:
        self._busy = True
        self._post(self._set_busy, True)
        self._post(self._log, f"{action.title()} started")
        if self.manager.windows:
            command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.manager_root / "docker" / "web-search.ps1"), "-Action", action]
            if target:
                command += ["-Target", target]
        else:
            command = ["bash", str(self.manager_root / "docker" / "web-search.sh"), "--action", action]
        try:
            process = subprocess.Popen(command, cwd=self.manager_root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
            assert process.stdout is not None
            for line in process.stdout:
                self._post(self._log, line.rstrip())
            code = process.wait()
            self._post(self._action_complete, action, code)
        except OSError as exc:
            self._post(self._log, f"Could not start setup: {exc}")
            self._post(self._set_busy, False)
        finally:
            self._busy = False

    def _set_busy(self, busy: bool) -> None:
        for button in self.query(Button):
            button.disabled = busy
        self.query_one("#profile-select", Select).disabled = busy or not self.profiles
        if not busy:
            self._set_profile_actions(self.profiles.get(str(self.query_one("#profile-select", Select).value)))
            self._set_service_actions()

    def _log(self, line: str) -> None:
        if line:
            log = self.query_one("#web-log", RichLog)
            log.styles.display = "block"
            log.write(line)

    def _action_complete(self, action: str, code: int) -> None:
        self._set_busy(False)
        if code == 0:
            self.notify("Finished", title=action.replace("-", " ").title(), severity="information")
        else:
            self.notify("Review the activity panel for details.", title="Action needs attention", severity="error", timeout=8)
        self.refresh_data()

    def action_back(self) -> None:
        if not self._busy:
            self.app.pop_screen()

    def action_refresh_status(self) -> None:
        if not self._busy:
            self.query_one("#profile-note", Static).update("Refreshing profile and service status...")
            self.refresh_data()


class ConfirmRemoveScreen(ModalScreen[bool]):
    CSS = WebSearchScreen.CSS

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-box"):
            yield Static("Remove the SearXNG container?", classes="web-title")
            yield Static("The image, settings, and search data will be kept.", classes="web-muted")
            with Horizontal(id="confirm-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Remove container", id="confirm", variant="error")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")


def run(manager: Any) -> int:
    """Run the full-screen interface and return its exit code."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("The interactive interface needs a terminal. Run start.bat or ./start.sh from a terminal window.")
    app = ManagerTui(manager)
    app.run()
    return app.return_code or 0
