"""Keyboard-first terminal interface for the llama.cpp manager."""

from __future__ import annotations

import shutil
import sys
from typing import Any

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Vertical, VerticalScroll
from textual.widgets import Button, Footer, Header, Static


class ManagerTui(App[int]):
    """A calm dashboard that keeps the existing manager flows available."""

    TITLE = "llama.cpp manager"
    SUB_TITLE = "Local AI, made simple"
    CSS = """
    Screen {
        background: #f4f5f7;
        color: #202124;
    }
    Header {
        background: #f4f5f7;
        color: #202124;
        height: 1;
    }
    Footer {
        background: #e8eaed;
        color: #4b5563;
    }
    #page {
        width: 100%;
        height: 1fr;
        overflow-y: auto;
        padding: 1 3 2 3;
    }
    #welcome {
        height: auto;
        padding: 1 0;
        color: #5f6368;
    }
    #welcome-title {
        color: #202124;
        text-style: bold;
    }
    #status-grid {
        grid-size: 2;
        grid-gutter: 1 2;
        height: auto;
        margin: 1 0 2 0;
    }
    .status-card {
        height: auto;
        min-height: 5;
        border: round #d8dce2;
        background: #ffffff;
        padding: 0 1;
    }
    .card-label {
        color: #6b7280;
        text-style: bold;
    }
    .card-value {
        color: #202124;
        text-style: bold;
    }
    #section-grid {
        grid-size: 2;
        grid-gutter: 1 3;
        height: auto;
    }
    .action-group {
        height: auto;
        border: round #d8dce2;
        background: #ffffff;
        padding: 0 1 1 1;
    }
    .section-title {
        height: 2;
        padding: 1 0 0 0;
        color: #5f6368;
        text-style: bold;
    }
    Button {
        width: 1fr;
        min-width: 24;
        height: 3;
        margin: 0;
        border: none;
        background: #ffffff;
        color: #202124;
        content-align: left middle;
    }
    Button:hover, Button:focus {
        background: #edf2fa;
        color: #174ea6;
    }
    Button.-primary {
        background: #1a73e8;
        color: #ffffff;
    }
    Button.-primary:hover, Button.-primary:focus {
        background: #1558b0;
        color: #ffffff;
    }
    #footer-note {
        height: auto;
        padding: 1 0 0 0;
        color: #6b7280;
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
                    yield Button("Start service", id="start", variant="primary")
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
                    yield Static("CONFIGURATION AND INTEGRATIONS", classes="section-title")
                    yield Button("Context window", id="context")
                    yield Button("OpenCode connection", id="opencode")
                    yield Button("Web search", id="websearch")
            yield Static("Setup opens a focused terminal flow, then returns here. Use Tab and Enter to navigate, R to refresh, or Q to quit.", id="footer-note")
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
            self.call_from_thread(self._set_status, "Docker CLI not installed", self.manager.env().get("LLAMA_MODEL") or "No model selected", "Not available", "Install Docker Desktop" if self.manager.windows else "Install Docker Engine", gpu)
            return
        if self.manager.docker("info", quiet=True).returncode:
            self.call_from_thread(self._set_status, "Docker is not running", self.manager.env().get("LLAMA_MODEL") or "No model selected", "Waiting for Docker", "Start Docker Desktop" if self.manager.windows else "Start Docker Engine", gpu)
            return
        if self.manager.docker("compose", "version", quiet=True).returncode:
            self.call_from_thread(self._set_status, "Docker Compose unavailable", self.manager.env().get("LLAMA_MODEL") or "No model selected", "Waiting for Compose v2", "Update Docker or install Compose v2", gpu)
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
        self.call_from_thread(self._set_status, service, model, backend, docker, gpu)

    def _set_status(self, service: str, model: str, backend: str, docker: str, gpu: str) -> None:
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
        model_widget.styles.color = "#b06000" if "no model" in model.lower() else "#202124"
        backend_widget.update(backend)
        backend_widget.styles.color = "#5f6368" if backend == "Not installed" or backend == "Not available" else "#202124"
        docker_widget.update(docker)
        docker_widget.styles.color = "#188038" if docker.startswith("Ready") else "#b06000"
        gpu_widget.update(gpu)
        gpu_widget.styles.color = "#202124" if gpu != "CPU only" else "#5f6368"

    def action_refresh(self) -> None:
        self.notify("Refreshing service status", timeout=2)
        self.refresh_status()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        action = event.button.id
        if not action or self._busy:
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
            "websearch": lambda: self.manager.host_integration("web-search"),
        }
        callback = callbacks.get(action)
        if callback:
            self._run_flow(action, callback)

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


def run(manager: Any) -> int:
    """Run the full-screen interface and return its exit code."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("The interactive interface needs a terminal. Run start.bat or ./start.sh from a terminal window.")
    app = ManagerTui(manager)
    app.run()
    return app.return_code or 0
