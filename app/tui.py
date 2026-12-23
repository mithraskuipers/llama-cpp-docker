"""Keyboard-first terminal interface for the llama.cpp manager."""

from __future__ import annotations

import shutil
import sys
import json
import subprocess
import re
import time
import threading
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Checkbox, Footer, Header, Input, LoadingIndicator, RichLog, SelectionList, Select, Static, TabbedContent, TabPane
from rich.markup import escape

import download


def copy_activity_log(app: App, lines: list[str], *, title: str = "Activity log") -> None:
    """Copy every captured activity line, using the native clipboard when available."""
    text = "\n".join(lines).rstrip()
    if not text:
        app.notify("There is no log output to copy yet.", title=title, severity="information")
        return

    command: list[str] | None = None
    proc_version = Path("/proc/version")
    is_wsl = proc_version.exists() and "microsoft" in proc_version.read_text(encoding="utf-8", errors="ignore").lower()
    if os.name == "nt" and shutil.which("powershell.exe"):
        command = [
            "powershell.exe", "-NoLogo", "-NoProfile", "-STA", "-Command",
            "[Console]::InputEncoding=[Text.UTF8Encoding]::new(); $text=[Console]::In.ReadToEnd(); Set-Clipboard -Value $text",
        ]
    elif is_wsl:
        if shutil.which("clip.exe"):
            command = ["clip.exe"]
    elif shutil.which("wl-copy"):
        command = ["wl-copy"]
    elif shutil.which("xclip"):
        command = ["xclip", "-selection", "clipboard"]
    elif shutil.which("xsel"):
        command = ["xsel", "--clipboard", "--input"]

    if command:
        try:
            result = subprocess.run(command, input=text, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=10, check=False)
            if result.returncode == 0:
                app.notify("The complete log was copied to the clipboard.", title=title, timeout=4)
                return
        except (OSError, subprocess.SubprocessError):
            pass

    try:
        app.copy_to_clipboard(text)
    except Exception:
        app.notify("Clipboard access failed. Select the log and copy it manually.", title=title, severity="error", timeout=8)
    else:
        app.notify("Copy request sent to the terminal clipboard. If it was not copied, select the log and copy it manually.", title=title, timeout=7)


class _TuiDownloadCallbacks(download.DownloadCallbacks):
    """Adapt the shared downloader to the dashboard's job list."""

    def __init__(self, manager_app: ManagerTui, job: dict[str, Any], job_id: str, base_url: str) -> None:
        super().__init__()
        self.manager_app = manager_app
        self.job = job
        self.job_id = job_id
        self.base_url = base_url
        self._announced_finalizing = False
        self._last_progress_bytes = 0

    def say(self, value: str) -> None:
        self.manager_app._set_job(self.job_id, message=value)

    def opened(self) -> None:
        self.manager_app._set_job(self.job_id, state="Downloading", message="Connecting to Hugging Face and checking model files")

    def set_progress(self, done: int, total: int, percent: int | None) -> None:
        manager_app = self.manager_app
        if done > self._last_progress_bytes:
            self._last_progress_bytes = done
        self.manager_app._record_download_speed(self.job, done)
        if percent is not None and percent >= 100 and not self._announced_finalizing:
            self._announced_finalizing = True
            message = "All bytes received. llama.cpp is finalizing model files."
        else:
            message = "Downloading model files"
        self.manager_app._set_job(
            self.job_id,
            state="Downloading",
            message=message,
            done=done,
            total=total,
            percent=percent,
            speed_bps=self.job.get("speed_bps"),
            speed_updated=self.job.get("speed_updated"),
            speed_samples=self.job.get("speed_samples", []),
        )

    def should_cancel(self) -> bool:
        return self.job.get("_pause_requested") is True

    def mark_paused(self) -> None:
        self.job["_paused"] = True
        self.manager_app._set_job(self.job_id, state="Paused", message="Paused. Partial files are kept and can resume later.")

    def model_status(self, base_url: str, model: str) -> tuple[str, bool]:
        return self.manager_app.manager.router_model_status(base_url, model)


class ManagerTui(App[int]):
    """A calm dashboard that keeps the existing manager flows available."""

    TITLE = "llama.cpp manager"
    SUB_TITLE = "Local AI, made simple"
    CSS = """
    Screen {
        background: #1e1e2e;
        color: #cdd6f4;
        overflow-x: hidden;
        overflow-y: auto;
    }
    Header {
        background: #1e1e2e;
        color: #cdd6f4;
        height: 3;
        padding: 0 3;
        border-bottom: solid #45475a;
    }
    Footer {
        background: #181825;
        color: #a6adc8;
        height: 2;
        border-top: solid #45475a;
    }
    #page {
        width: 100%;
        height: 1fr;
        padding: 0 1;
        min-width: 0;
        overflow-x: hidden;
        overflow-y: auto;
    }
    #welcome {
        height: auto;
        padding: 0;
        color: #a6adc8;
    }
    #welcome-title {
        color: #f5e0ff;
        text-style: bold;
        height: 1;
        content-align: left middle;
    }
    #status-grid {
        grid-size: 4;
        grid-gutter: 2 2;
        height: auto;
        margin: 0;
    }
    .status-card {
        height: auto;
        min-height: 3;
        border: round #45475a;
        background: #181825;
        padding: 0 1;
    }
    .card-label {
        color: #a6adc8;
        text-style: bold;
        height: 1;
    }
    .card-value {
        color: #cdd6f4;
        text-style: bold;
        padding-top: 1;
        height: 1;
    }
    .chat-url { height: 1; color: #89b4fa; padding-top: 0; }
    #section-grid {
        grid-size: 2;
        grid-rows: auto;
        grid-gutter: 2 2;
        height: auto;
    }
    .action-group {
        height: auto;
        border: round #45475a;
        background: #181825;
        padding: 0 1 0 1;
        margin-bottom: 1;
    }
    .section-title {
        height: 1;
        padding: 0 1;
        background: #313244;
        color: #f5e0ff;
        text-style: bold;
        content-align: left middle;
    }
    .action-description {
        height: auto;
        padding: 0 1 0 1;
        color: #a6adc8;
    }
    Button {
        width: 1fr;
        min-width: 18;
        height: 3;
        padding: 0 2;
        margin: 0 1 1 0;
        border: round #45475a;
        background: #313244;
        color: #cdd6f4;
        content-align: center middle;
        text-style: bold;
    }
    Button:hover {
        background: #45475a;
        color: #ffffff;
    }
    Button:focus {
        background: #45475a;
        color: #ffffff;
        text-style: bold;
    }
    Button:disabled {
        background: #1b202b;
        color: #a6adc8;
        text-opacity: 1;
        text-style: bold;
    }
    Button.-primary {
        background: #89b4fa;
        color: #1e1e2e;
    }
    Button.-primary:hover, Button.-primary:focus {
        background: #b4befe;
        color: #ffffff;
    }
    Button.-error {
        background: #f38ba8;
        color: #1e1e2e;
    }
    Button.-error:hover, Button.-error:focus {
        background: #eba0ac;
        color: #ffffff;
    }
    .action-group Button {
        width: 100%;
        margin: 0 0 1 0;
    }
    Input {
        border: tall #45475a;
        background: #181825;
        color: #cdd6f4;
        min-height: 3;
        margin-bottom: 1;
    }
    Input:focus {
        border: tall #89b4fa;
    }
    Select {
        background: #313244;
        color: #cdd6f4;
        min-height: 3;
        margin-bottom: 1;
        width: 1fr;
    }
    Select SelectCurrent {
        border: tall #45475a;
        background: #313244;
        color: #cdd6f4;
    }
    Select:focus > SelectCurrent {
        border: tall #89b4fa;
        background-tint: #89b4fa 8%;
    }
    Select SelectOverlay {
        border: tall #45475a;
        background: #181825;
        color: #cdd6f4;
    }
    Select SelectOverlay > .option-list--option.--highlight {
        background: #45475a;
        color: #ffffff;
    }
    #footer-note {
        height: auto;
        padding: 1 0 0 0;
        color: #8b949e;
    }
    #home-tabs { height: 1fr; min-width: 0; overflow-y: auto; }
    #home-tabs > Tabs { height: 3; background: #181825; border: round #45475a; }
    #home-tabs Tab { height: 3; padding: 0 3; color: #a6adc8; }
    #home-tabs Tab.-active { color: #1e1e2e; background: #cba6f7; text-style: bold; }
    #home-tabs > TabPane { padding: 1 1 0 1; min-width: 0; overflow-x: hidden; overflow-y: auto; }
    #overview-actions { grid-size: 5; grid-rows: 4; grid-gutter: 1 1; height: auto; margin-top: 1; }
    #overview-actions Button { width: 1fr; height: 4; padding: 0 2; }
    #overview-secondary-grid { grid-size: 2; grid-gutter: 1 1; height: auto; margin-bottom: 1; }
    .quick-card { height: auto; border: round #45475a; background: #181825; padding: 1 2; }
    .quick-title { height: 2; color: #cdd6f4; text-style: bold; }
    .quick-note { height: auto; color: #a6adc8; padding: 0 0 1 0; }
    .quick-state { height: auto; color: #a6adc8; padding-top: 1; }
    #integration-actions { grid-size: 3; grid-rows: 4; grid-gutter: 1 1; height: auto; }
    #integration-actions Button { width: 1fr; margin: 0 0 1 0; }
    .home-actions { height: auto; }
    .home-actions Button { width: 1fr; height: 3; margin: 0 1 1 0; padding: 0 2; }
    #models-actions { height: auto; margin: 0 1; }
    #models-actions > Button { width: 100%; height: 3; margin-bottom: 1; }
    #models-secondary-actions { height: auto; }
    #models-secondary-actions Button { width: 1fr; height: 3; margin: 0 1 1 0; }
    #maintenance-actions { height: auto; width: 100%; padding: 0 1; }
    #settings-primary { height: auto; grid-size: 3; grid-gutter: 1 1; }
    .dashboard-settings-card { width: 1fr; height: auto; border: round #45475a; background: #181825; padding: 1 2; margin: 0 1 1 0; }
    .dashboard-settings-title { height: 2; color: #ffffff; text-style: bold; }
    .dashboard-settings-note { height: auto; color: #a6adc8; padding: 0 0 1 0; }
    .dashboard-settings-actions { grid-size: 2; grid-rows: 4; grid-gutter: 1 1; height: auto; }
    .dashboard-settings-actions Button { width: 1fr; height: 3; padding: 0 2; margin: 0 0 1 0; }
    #hf-token-state { height: 1; padding: 0; color: #d29922; }
    #settings-danger { height: auto; border: round #f38ba8; background: #30202a; padding: 2 2; margin: 1 1 2 0; }
    #settings-danger-copy { width: 1fr; height: auto; }
    #settings-danger-title { height: 1; color: #f85149; text-style: bold; }
    #settings-danger-note { height: auto; color: #bac2de; }
    #deleteall { width: auto; min-width: 22; height: 3; margin: 0 1; padding: 0 2; }
    #task-page, #opencode-setup-page, #opencode-task-page, #interactive-page,
    #settings-page, #rag-page, #model-page, #downloads-page, #connection-page,
    #library-page, #web-search-page, #web-task-page, #cleanup-confirm-page,
    #cleanup-page {
        overflow-x: hidden;
        overflow-y: auto;
        min-width: 0;
    }
    .settings-actions, .rag-actions, .model-actions, .download-actions, #task-actions,
    #opencode-setup-actions, #opencode-task-actions, #interactive-actions,
    #action-confirm-buttons { height: auto; margin-top: 1; }
    .settings-actions Button, .rag-actions Button, .model-actions Button,
    .download-actions Button, #task-actions Button, #opencode-setup-actions Button,
    #opencode-task-actions Button, #interactive-actions Button, #action-confirm-buttons Button {
        min-width: 18;
        height: 3;
        margin: 0 1 1 0;
    }

    /* Shared second-level screen language: one spacious panel, one clear
       action row, and a live activity area. The Screen prefix keeps these
       rules consistent with each screen's local CSS. */
    Screen #task-page, Screen #opencode-setup-page, Screen #opencode-task-page,
    Screen #interactive-page, Screen #settings-page, Screen #rag-page,
    Screen #model-page, Screen #downloads-page, Screen #connection-page,
    Screen #library-page, Screen #web-search-page, Screen #web-task-page,
    Screen #cleanup-page {
        padding: 2 3;
        min-width: 0;
    }
    Screen .task-card, Screen #opencode-setup-card, Screen #opencode-task-card,
    Screen .interactive-card, Screen .settings-card, Screen .rag-card,
    Screen .model-card, Screen .download-card, Screen .connection-card,
    Screen .library-card, Screen .web-card, Screen #web-task-card,
    Screen #cleanup-card {
        border: round #45475a;
        background: #181825;
        padding: 2 3;
    }
    Screen .task-title, Screen #opencode-setup-title, Screen #opencode-task-title,
    Screen .interactive-title, Screen .settings-title, Screen .rag-title,
    Screen .model-title, Screen .download-title, Screen .connection-title,
    Screen .library-title, Screen .web-title, Screen #web-task-title,
    Screen #cleanup-confirm-title {
        color: #cdd6f4;
        text-style: bold;
        height: auto;
        padding-bottom: 1;
    }
    Screen .task-note, Screen #opencode-setup-note, Screen #opencode-task-state,
    Screen .interactive-note, Screen .settings-note, Screen .rag-note,
    Screen .model-note, Screen .download-note, Screen .connection-note,
    Screen .web-muted, Screen #web-task-note, Screen #cleanup-status {
        color: #a6adc8;
        height: auto;
        padding: 0 0 2 0;
    }
    Screen RichLog {
        border: round #45475a;
        background: #11111b;
        padding: 1 2;
    }
    Screen Button {
        min-width: 18;
        height: 3;
        margin: 0 1 1 0;
        padding: 0 2;
    }
    Screen Select, Screen Input {
        min-height: 3;
        margin-bottom: 2;
    }
    Screen .settings-actions, Screen .rag-actions, Screen .model-actions,
    Screen .download-actions, Screen #task-actions,
    Screen #opencode-setup-actions, Screen #opencode-task-actions,
    Screen #interactive-actions, Screen #action-confirm-buttons {
        height: auto;
        margin-top: 2;
    }
    Screen #task-actions Button, Screen #opencode-setup-actions Button,
    Screen #opencode-task-actions Button, Screen #interactive-actions Button,
    Screen .settings-actions Button, Screen .model-actions Button,
    Screen .download-actions Button {
        min-width: 18;
        height: 4;
        margin: 0 1 1 0;
    }
    Screen #rag-actions Button, Screen .rag-actions Button,
    Screen #download-actions-grid Button, Screen #download-cleanup-grid Button,
    Screen #model-page-nav Button, Screen #job-page-nav Button,
    Screen #library-page-nav Button, Screen .library-actions Button,
    Screen .connection-actions Button, Screen .web-actions Button {
        min-width: 16;
        height: 4;
        margin: 0 1 0 0;
    }
    Screen #web-log, Screen #rag-log, Screen #cleanup-log,
    Screen #task-log, Screen #opencode-task-log, Screen #web-task-log,
    Screen #interactive-log {
        height: 1fr;
        min-height: 10;
    }
    Screen #connection-info, Screen #connection-logs,
    Screen #library-selected, Screen #download-progress {
        height: auto;
        min-height: 3;
        padding: 1 2;
        border: round #45475a;
        background: #11111b;
    }
    """
    BINDINGS = [
        Binding("q", "quit", "Quit", show=True),
        Binding("r", "refresh", "Refresh status", show=True),
        Binding("ctrl+right", "next_section", "Next section", show=True),
        Binding("ctrl+left", "previous_section", "Previous section", show=False),
    ]

    def __init__(self, manager: Any) -> None:
        super().__init__()
        self.manager = manager
        self._busy = False
        self._ui_ready = False
        self._service_label = "Checking status..."
        self._backend_label = "Checking installation..."
        self._docker_label = "Checking Docker..."
        self._download_state_path = Path(__file__).resolve().parent.parent / "models" / ".download-state.json"
        self._download_state_lock = threading.Lock()
        self.download_jobs: list[dict[str, Any]] = self._load_download_jobs()
        self._router_prepare_lock = threading.Lock()
        self._pending_start_model: str | None = None

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="page"):
            with Vertical(id="welcome"):
                yield Static("Local AI manager", id="welcome-title")
                yield Static("Choose a section, then follow its short workflow. Tab moves between controls; Enter opens a selection.")
            with TabbedContent(initial="overview-tab", id="home-tabs"):
                with TabPane("Overview", id="overview-tab"):
                    with Grid(id="status-grid"):
                        with Vertical(classes="status-card"):
                            yield Static("SERVICE", classes="card-label")
                            yield Static("Checking status...", id="service-value", classes="card-value")
                            yield Static("Web UI: http://localhost:8080/", id="chat-url", classes="chat-url")
                        with Vertical(classes="status-card"):
                            yield Static("BACKEND", classes="card-label")
                            yield Static("Checking installation...", id="backend-value", classes="card-value")
                        with Vertical(classes="status-card"):
                            yield Static("DOCKER", classes="card-label")
                            yield Static("Checking Docker Engine...", id="docker-value", classes="card-value")
                        with Vertical(classes="status-card"):
                            yield Static("GPU", classes="card-label")
                            yield Static("Checking NVIDIA hardware...", id="gpu-value", classes="card-value")
                    with Vertical(classes="action-group"):
                        yield Static("GETTING STARTED", classes="section-title")
                        yield Static("Step 1: install the server image. Step 2: choose a model. Step 3: download it if needed and start the service; it is ready after the model loads.", classes="action-description")
                        with Grid(id="overview-actions"):
                            yield Button("Step 1: Install server image", id="install", variant="primary")
                            yield Button("Step 2: Choose model", id="models")
                            yield Button("Step 3: Start service", id="start")
                            yield Button("Stop service", id="stop", disabled=True)
                            yield Button("Restart service", id="restart", disabled=True)
                            yield Button("Details", id="details")
                            yield Button("Browse files", id="cache")
                            yield Button("Downloads", id="downloads")
                            yield Button("OpenCode", id="opencode")
                            yield Button("Web search", id="websearch")
                            yield Button("Local RAG", id="rag")
                        yield Static("No model downloads running", id="download-summary", classes="quick-state")
                    with Vertical(id="maintenance-actions"):
                        yield Static("SETUP & SETTINGS", classes="section-title")
                        yield Static("Install the server, adjust preferences, or review removal of all tool-managed resources.", classes="action-description")
                        with Grid(id="settings-primary"):
                            yield Button("Remove image", id="uninstall")
                            yield Button("Context window", id="context")
                            yield Button("HF token", id="token")
                            yield Button("Review full uninstall", id="deleteall", variant="error")
                        yield Static("Checking token status...", id="hf-token-state")
                with TabPane("Models", id="models-tab"):
                    with Vertical(classes="action-group"):
                        yield Static("MODELS", classes="section-title")
                        yield Static("Choose or switch the active model, inspect downloads, or manage cached files.", classes="action-description")
                        with Vertical(classes="home-actions"):
                            yield Button("Choose or switch model", id="models-tab-open", variant="primary")
                            yield Button("View downloads", id="downloads-tab-open")
                            yield Button("Browse model files", id="cache-tab-open")
                with TabPane("OpenCode", id="opencode-tab"):
                    with Vertical(classes="action-group"):
                        yield Static("INTEGRATIONS", classes="section-title")
                        yield Static("Connect OpenCode, configure web search, or index local documents.", classes="action-description")
                        with Vertical(classes="home-actions"):
                            yield Button("OpenCode", id="opencode-tab-open")
                            yield Button("Web search", id="websearch-tab-open")
                            yield Button("Local RAG", id="rag-tab-open")
                with TabPane("Settings", id="settings-tab"):
                    with Vertical(classes="action-group"):
                        yield Static("SETTINGS", classes="section-title")
                        yield Static("Install or remove the server image, adjust context size, manage your Hugging Face token, or review cleanup.", classes="action-description")
                        with Vertical(classes="home-actions"):
                            yield Button("Install server image", id="install-tab-open", variant="primary")
                            yield Button("Remove server image", id="uninstall-tab-open")
                            yield Button("Context window", id="context-tab-open")
                            yield Button("Hugging Face token", id="token-tab-open")
                            yield Button("Review full uninstall", id="deleteall-tab-open", variant="error")
            yield Static("Ctrl+Left/Right: switch sections   Tab: move between controls   Enter: select   R: refresh   Q: quit", id="footer-note")
        yield Footer()

    def on_mount(self) -> None:
        self._ui_ready = True
        self._apply_layout(self.size.width)
        env = self.manager.env()
        has_model = bool(env.get("LLAMA_MODEL")) or env.get("LLAMA_ROUTER_MODE", "false").lower() in ("true", "yes", "1", "on")
        selected_profile, selected_mode = self.manager.selected_backend(self.manager.inspect())
        has_image = self.manager.image_for(selected_profile, selected_mode) in self.manager.installed_images()
        first_action = "#start" if has_model else "#models"
        if not has_image:
            first_action = "#install"
        self._dashboard_query_one(first_action, Button).focus()
        self.refresh_status()
        self.sync_router_downloads()
        self._update_hf_token_status()

    def on_resize(self, event: Any) -> None:
        if self._ui_ready:
            self._apply_layout(event.size.width)

    def _apply_layout(self, width: int) -> None:
        status_columns = 1 if width < 60 else 2 if width < 96 else 4
        self._dashboard_query_one("#status-grid", Grid).styles.grid_size_columns = status_columns
        self._dashboard_query_one("#overview-actions", Grid).styles.grid_size_columns = 2 if width < 90 else 4 if width < 128 else 5
        self._dashboard_query_one("#settings-primary", Grid).styles.grid_size_columns = 1 if width < 90 else 5
        # If the terminal is shorter than the header/footer, keep dashboard
        # content scrollable so controls are never silently clipped.
        self._dashboard_query_one("#home-tabs", TabbedContent).styles.overflow_y = "auto"

    def action_next_section(self) -> None:
        tabs = self._dashboard_query_one("#home-tabs", TabbedContent)
        pane_ids = ["overview-tab", "models-tab", "opencode-tab", "settings-tab"]
        tabs.active = pane_ids[(pane_ids.index(tabs.active) + 1) % len(pane_ids)]

    def action_previous_section(self) -> None:
        tabs = self._dashboard_query_one("#home-tabs", TabbedContent)
        pane_ids = ["overview-tab", "models-tab", "opencode-tab", "settings-tab"]
        tabs.active = pane_ids[(pane_ids.index(tabs.active) - 1) % len(pane_ids)]

    def _dashboard_query_one(self, selector: str, widget_type: Any) -> Any:
        """Find a dashboard widget even when a modal or secondary screen is active."""
        return self.screen_stack[0].query_one(selector, widget_type)

    def _load_download_jobs(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self._download_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return []
        if not isinstance(data, list):
            return []
        jobs = []
        for item in data:
            if not isinstance(item, dict) or not item.get("model"):
                continue
            job = dict(item)
            job.setdefault("id", "saved-" + str(int(time.time() * 1000)))
            job.setdefault("done", 0)
            job.setdefault("total", 0)
            job.setdefault("percent", None)
            job.setdefault("replace", False)
            job["speed_samples"] = []
            job["speed_bps"] = None
            job["speed_updated"] = None
            state = str(job.get("state", ""))
            if state in ("Queued", "Preparing", "Downloading", "Pausing"):
                job["state"] = "Paused"
                job["message"] = "Previous session ended. Partial files are saved; resume to continue."
            # A "Complete" entry whose files are no longer on disk is stale
            # (e.g. the models folder was cleared by a reinstall). Drop it so
            # the UI does not show phantom downloaded models.
            if state in ("Complete", "Paused", "Failed"):
                info = self.manager.model_cache_info(str(job.get("model", "")))
                if state == "Complete" and not info.get("cached"):
                    continue
                if state == "Complete" and info.get("cached"):
                    job["done"] = info.get("size", job.get("done", 0))
                    job["total"] = max(int(job.get("total") or 0), info.get("size", 0))
                    job["percent"] = 100
                    job["message"] = "Model files are present under models/downloaded"
            jobs.append(job)
        # Collapse duplicate entries for the same model: keep the newest entry.
        unique: dict[str, dict[str, Any]] = {}
        for job in jobs:
            key = str(job.get("model", "")).lower()
            existing = unique.get(key)
            if existing is None or job.get("total", 0) >= existing.get("total", 0):
                unique[key] = job
        return list(unique.values())[-50:]

    def _persist_download_jobs(self) -> None:
        fields = ("id", "model", "state", "done", "total", "percent", "message", "replace", "remote")
        payload = [{key: job.get(key) for key in fields if key in job} for job in self.download_jobs[-50:]]
        try:
            with self._download_state_lock:
                self._download_state_path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self._download_state_path.with_suffix(".tmp")
                temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(temporary, self._download_state_path)
        except OSError:
            pass

    @staticmethod
    def _record_download_speed(job: dict[str, Any], done: int) -> None:
        now = time.monotonic()
        samples = job.setdefault("speed_samples", [])
        if samples and now - samples[-1][0] > 30:
            samples.clear()
        if not samples or done > samples[-1][1]:
            samples.append((now, done))
            job["speed_updated"] = now
        while len(samples) > 2 and samples[1][0] < now - 30:
            samples.pop(0)
        if len(samples) > 1 and samples[-1][0] > samples[0][0]:
            job["speed_bps"] = max(0, samples[-1][1] - samples[0][1]) / (samples[-1][0] - samples[0][0])

    @staticmethod
    def _format_speed(speed: float | None) -> str:
        if speed is None:
            return "measuring"
        if speed >= 1024 * 1024:
            return f"{speed / (1024 * 1024):.1f} MB/s"
        if speed >= 1024:
            return f"{speed / 1024:.0f} KB/s"
        return f"{speed:.0f} B/s"

    def _update_hf_token_status(self) -> None:
        try:
            saved = bool(self.manager.env().get("HF_TOKEN", "").strip())
            widget = self._dashboard_query_one("#hf-token-state", Static)
            widget.update("Hugging Face token: saved locally · value hidden" if saved else "Hugging Face token: not set · only needed for gated model downloads")
            widget.styles.color = "#3fb950" if saved else "#d29922"
        except (AttributeError, RuntimeError):
            pass  # The dashboard screen may not be mounted yet.

    @work(thread=True, exclusive=True)
    def refresh_status(self) -> None:
        gpus, gpu_status = self.manager.nvidia(check_docker=True)
        if gpus and gpu_status == "available":
            gpu = f"CUDA ready · {', '.join(item['name'] for item in gpus)}"
        elif gpus and gpu_status == "unavailable":
            gpu = f"CUDA blocked · {self.manager.cuda_diagnostics.get('summary', self.manager.gpu_error or 'Docker GPU test failed')}"
        elif gpus:
            gpu = f"NVIDIA GPU detected · CUDA not checked ({self.manager.gpu_error or 'Docker is unavailable'})"
        else:
            gpu = f"CPU available · {self.manager.gpu_error or 'no NVIDIA GPU/driver detected'}"
        port = self.manager.env().get("LLAMA_PORT", "8080").strip()
        if not port.isdecimal() or not 1 <= int(port) <= 65535:
            port = "8080"
        chat_url = f"http://localhost:{port}/"
        docker_issues = self.manager.docker_requirement_issues()
        if docker_issues:
            self._publish_status("Docker not ready", "Not available", docker_issues[0], gpu, chat_url)
            return
        container = self.manager.inspect()
        state = (container or {}).get("State", {})
        if not container:
            profile, mode = self.manager.selected_backend()
            image_ready = self.manager.image_for(profile, mode) in self.manager.installed_images()
            env = self.manager.env()
            has_model = bool(env.get("LLAMA_MODEL")) or env.get("LLAMA_ROUTER_MODE", "false").lower() in ("true", "yes", "1", "on")
            service = "Image not installed" if not image_ready else "Image installed · choose model" if not has_model else "Image installed · service not started"
        else:
            service, _ = self.manager.container_status(state)
            service = service.replace("RUNNING and healthy", "Running and ready")
            service = service.replace("RUNNING (health check failed)", "Running with a health issue")
            service = service.replace("STARTING (model is loading)", "Starting model")
            service = service.title()
            port = self.manager.container_port(container)
            if port and state.get("Running"):
                service += f" · port {port}"
                chat_url = f"http://localhost:{port}/"
        images = self.manager.installed_images()
        if container or images:
            profile, mode = self.manager.selected_backend(container)
            image_mode = "Prebuilt" if mode == "prebuilt" else "Source build"
            selected_image = self.manager.image_for(profile, mode)
            backend = f"{profile.upper()} · {image_mode}" if selected_image in images else f"Not installed · {profile.upper()} {image_mode} image is missing"
            running_image = ((container or {}).get("Config") or {}).get("Image", "")
            if container and running_image and running_image != selected_image:
                running_profile, _ = self.manager.backend(container)
                backend += f" · running {running_profile.upper()} until next start"
        else:
            backend = "Not installed"
        docker = "Ready · Linux engine + Compose v2"
        if self.manager.startup_compose_issue:
            docker += f" — saved Compose config failed: {self.manager.startup_compose_issue}"
        self._publish_status(service, backend, docker, gpu, chat_url)

    def _publish_status(self, service: str, backend: str, docker: str, gpu: str, chat_url: str) -> None:
        try:
            self.call_from_thread(self._set_status, service, backend, docker, gpu, chat_url)
        except RuntimeError:
            pass

    def _set_status(self, service: str, backend: str, docker: str, gpu: str, chat_url: str) -> None:
        self._service_label = service
        self._backend_label = backend
        self._docker_label = docker
        start_button = self._dashboard_query_one("#start", Button)
        stop_button = self._dashboard_query_one("#stop", Button)
        restart_button = self._dashboard_query_one("#restart", Button)
        models_button = self._dashboard_query_one("#models", Button)
        details_button = self._dashboard_query_one("#details", Button)
        install_button = self._dashboard_query_one("#install", Button)
        service_lower = service.lower()
        service_running = "running" in service_lower or "starting" in service_lower
        start_button.disabled = self._busy or service_running
        stop_button.disabled = self._busy or not service_running
        restart_button.disabled = self._busy or not service_running
        start_button.label = "Service is starting" if "starting" in service_lower else "Service already running" if service_running else "Step 3: Start service"
        install_button.label = "Step 1: Install server image" if backend.startswith("Not installed") else "Reinstall or change image"
        models_button.variant = "default"
        start_button.variant = "default"
        details_button.variant = "default"
        install_button.variant = "default"
        if docker.startswith("Ready"):
            if backend.startswith("Not installed"):
                install_button.variant = "primary"
            else:
                env = self.manager.env()
                has_model = bool(env.get("LLAMA_MODEL")) or env.get("LLAMA_ROUTER_MODE", "false").lower() in ("true", "yes", "1", "on")
                if not has_model:
                    models_button.variant = "primary"
                elif service.lower() == "stopped" or service.lower().startswith("not started") or service.lower().startswith("image installed · service not started"):
                    start_button.variant = "primary"
                elif "running" in service.lower():
                    details_button.variant = "primary"
        service_widget = self._dashboard_query_one("#service-value", Static)
        chat_url_widget = self._dashboard_query_one("#chat-url", Static)
        backend_widget = self._dashboard_query_one("#backend-value", Static)
        docker_widget = self._dashboard_query_one("#docker-value", Static)
        gpu_widget = self._dashboard_query_one("#gpu-value", Static)
        service_widget.update(service)
        chat_url_widget.update(f"Chat interface: [link={chat_url}]{chat_url}[/link]" if chat_url.startswith("http") else chat_url)
        chat_url_widget.styles.color = "#58a6ff" if chat_url.startswith("http") else "#8b949e"
        service_lower = service.lower()
        if "failed" in service_lower or "health issue" in service_lower:
            service_widget.styles.color = "#e05c4f"
        elif "ready" in service_lower or "running" in service_lower:
            service_widget.styles.color = "#3fb950"
        elif "starting" in service_lower:
            service_widget.styles.color = "#d29922"
        elif "choose model" in service_lower or "not started" in service_lower:
            service_widget.styles.color = "#d29922"
        else:
            service_widget.styles.color = "#b9c2cf"
        backend_widget.update(backend)
        backend_widget.styles.color = "#a8b2c0" if backend.startswith("Not installed") or backend == "Not available" else "#ffffff"
        docker_widget.update(docker)
        docker_widget.styles.color = "#d29922" if "needs attention" in docker.lower() else "#3fb950" if docker.startswith("Ready") else "#d29922"
        gpu_widget.update(gpu)
        gpu_widget.styles.color = "#ffffff" if gpu != "CPU only" else "#a8b2c0"

    def action_refresh(self) -> None:
        self.notify("Refreshing service status", timeout=2)
        self.refresh_status()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        action = event.button.id
        service_state = self._service_label.lower()
        if action == "start" and ("running" in service_state or "starting" in service_state):
            self.notify("The service is already running. Use Stop or Restart instead.", title="Service already running", severity="warning", timeout=6)
            return
        if not action:
            return
        action = {
            "models-tab-open": "models", "downloads-tab-open": "downloads",
            "cache-tab-open": "cache", "opencode-tab-open": "opencode",
            "websearch-tab-open": "websearch", "rag-tab-open": "rag",
            "install-tab-open": "install", "uninstall-tab-open": "uninstall",
            "context-tab-open": "context", "token-tab-open": "token",
            "deleteall-tab-open": "deleteall",
        }.get(action, action)
        if action in ("start", "restart", "models") and self._backend_label.startswith("Not installed"):
            self.push_screen(InstallScreen(self))
            return
        needs_docker = {"start", "stop", "restart", "install", "uninstall", "models"}
        if action in needs_docker and not self._docker_label.startswith("Ready"):
            self.notify(self._docker_label, title="Docker is not ready", severity="warning", timeout=8)
            return
        callbacks = {
            "start": self.manager.start_service,
            "stop": self.manager.stop_service,
            "restart": lambda: self.manager.start_service(restart=True),
            "opencode": lambda: self.manager.host_integration("opencode-configure"),
        }
        callback = callbacks.get(action)
        if action == "token":
            self.push_screen(HuggingFaceScreen(self))
        elif action == "context":
            self.push_screen(ContextSettingsScreen(self))
        elif action == "install":
            self.push_screen(InstallScreen(self))
        elif action == "uninstall":
            self.push_screen(ConfirmActionScreen("Remove the llama.cpp container and project images? Your .env file and model files will stay."), self._uninstall_confirmed)
        elif action == "models":
            self.push_screen(ModelDownloadScreen(self, purpose="start"))
        elif action in ("start", "restart"):
            env = self.manager.env()
            router = env.get("LLAMA_ROUTER_MODE", "false").lower() in ("true", "yes", "1", "on")
            if not router and not env.get("LLAMA_MODEL"):
                self.push_screen(ModelDownloadScreen(self, purpose="start"))
            elif callback:
                self._run_flow(action, callback)
        elif action == "details":
            self.push_screen(ConnectionDetailsScreen(self.manager))
        elif action == "cache":
            self.push_screen(ModelLibraryScreen(self))
        elif action == "downloads":
            self.push_screen(ModelDownloadsScreen(self))
        elif callback:
            self._run_flow(action, callback)
        elif action == "websearch":
            self.push_screen(WebSearchScreen(self.manager))
        elif action == "deleteall":
            self.push_screen(ConfirmDeleteAllScreen(), self._delete_all_confirmed)
        elif action == "rag":
            self.push_screen(RagScreen(self))

    def _uninstall_confirmed(self, confirmed: bool | None) -> None:
        if confirmed:
            self._run_flow("uninstall", lambda: self.manager.uninstall(confirmed=True))

    def _delete_all_confirmed(self, choice: tuple[bool, bool] | None) -> None:
        if not choice:
            return
        _, remove_models = choice
        self.push_screen(CleanupScreen(self, remove_models=remove_models))

    def begin_model_download(self, model: str, *, replace_cache: bool = False, queued: bool = False, start_when_ready: bool = False) -> None:
        model = model.strip()
        if not re.fullmatch(r"[^/\s]+/[^/\s]+(?::[^/\s]+)?", model):
            self.notify("Enter a Hugging Face model as owner/repository or owner/repository:quantization.", title="Check the model name", severity="warning")
            return
        if not self._require_selected_image():
            return
        active = next((job for job in self.download_jobs if job["model"].lower() == model.lower() and job["state"] in ("Queued", "Preparing", "Downloading", "Pausing")), None)
        if active:
            if start_when_ready:
                self._pending_start_model = model
                self.push_screen(ModelDownloadsScreen(self))
                return
            self.notify(f"{model} is already {active['state'].lower()}. Open View downloads to follow it.", title="Download already exists", timeout=6)
            return
        info = self.manager.model_cache_info(model)
        if info["cached"]:
            if start_when_ready:
                self._pending_start_model = None
                if self.manager.router_enabled(self.manager.env()):
                    self.call_after_refresh(lambda: self._run_flow("start", self.manager.start_service))
                    return
                self.manager.set_env({"LLAMA_MODEL": model, "LLAMA_ROUTER_MODE": "false", "LLAMA_ARG_HF_FILE": ""})
                self.push_screen(ModelDownloadsScreen(self))
                self.call_after_refresh(lambda: self._run_flow("start", lambda: self.manager.start_service(force=True)))
                return
            self.push_screen(CachedModelScreen(model, info), lambda choice: self._cached_model_decision(model, choice))
            return
        if info["repo_cached"]:
            self.notify(f"Another variant from this repository is cached ({self.manager.format_size(info['repo_size'])}). Those files will be kept.", title="Different variant found", timeout=8)
        if info.get("partial"):
            self.notify(f"Found partial model files ({self.manager.format_size(info['partial_size'])}). llama.cpp will try to resume them.", title="Partial download found", timeout=8)
        if start_when_ready:
            self._pending_start_model = model
            self._download_mode_decision(model, "queue" if self._active_downloads() else "parallel", replace_cache=replace_cache)
        else:
            self.push_screen(DownloadModeScreen(model), lambda mode: self._download_mode_decision(model, mode, replace_cache=replace_cache))

    def _cached_model_decision(self, model: str, choice: str | None) -> None:
        if choice == "use":
            self.push_screen(DownloadModeScreen(model), lambda mode: self._download_mode_decision(model, mode, replace_cache=False))
        elif choice == "replace":
            self.push_screen(DownloadModeScreen(model), lambda mode: self._download_mode_decision(model, mode, replace_cache=True))

    def _download_mode_decision(self, model: str, mode: str | None, *, replace_cache: bool = False) -> None:
        if mode not in ("parallel", "queue"):
            return
        queued = mode == "queue" and bool(self._active_downloads())
        info = self.manager.model_cache_info(model)
        previous = next((item for item in reversed(self.download_jobs) if item["model"].lower() == model.lower() and item.get("total")), None)
        # Avoid duplicate jobs for the same model: reuse an existing entry if
        # one is still active/queued, otherwise drop stale completed/failed
        # entries for this model before creating a fresh job.
        existing = next((item for item in self.download_jobs if item["model"].lower() == model.lower()), None)
        if existing and existing["state"] in ("Queued", "Preparing", "Downloading", "Pausing"):
            self.notify(f"{model} is already downloading or queued. Open View downloads to follow it.", title="Download already exists", timeout=6)
            return
        if existing:
            self.download_jobs[:] = [item for item in self.download_jobs if item["model"].lower() != model.lower()]
        job = {
            "id": str(int(time.time() * 1000)), "model": model, "state": "Queued" if queued else "Preparing",
            "done": 0, "total": 0, "percent": None, "message": "Waiting for another download" if queued else "Preparing the llama.cpp model manager",
            "replace": replace_cache, "speed_samples": [], "speed_bps": None, "speed_updated": None,
            "_pause_requested": False, "_paused": False,
        }
        if info.get("partial"):
            job["done"] = max(int(info.get("partial_size") or 0), int((previous or {}).get("done") or 0))
            job["total"] = int((previous or {}).get("total") or 0)
            if job["total"]:
                job["percent"] = min(99, int(job["done"] * 100 / job["total"]))
            job["message"] = f"Resuming from {self.manager.format_size(job['done'])} already downloaded"
        self.download_jobs.append(job)
        self._persist_download_jobs()
        self.manager.set_env({"LLAMA_MODEL": model, "LLAMA_ROUTER_MODE": "true", "LLAMA_ARG_HF_FILE": ""})
        self._dashboard_query_one("#download-summary", Static).update(self._download_summary())
        self.notify("Added to the download queue." if queued else "Download started in the background. You can keep using the manager.", title="Model download", timeout=5)
        self.refresh_status()
        if queued:
            self._advance_download_queue()
        else:
            self._launch_download(job)
        self.push_screen(ModelDownloadsScreen(self))

    def _active_downloads(self) -> list[dict[str, Any]]:
        return [job for job in self.download_jobs if job["state"] in ("Preparing", "Downloading", "Pausing")]

    def _launch_download(self, job: dict[str, Any]) -> None:
        job["state"] = "Preparing"
        job["message"] = "Preparing the llama.cpp model manager"
        self._publish_job(job)
        self._run_model_download(job)

    def resume_model_download(self, job_id: str) -> None:
        job = next((item for item in self.download_jobs if item["id"] == job_id), None)
        if not job or job.get("state") not in ("Paused", "Failed"):
            return
        info = self.manager.model_cache_info(job["model"])
        if info.get("cached") and not info.get("partial"):
            job.update(state="Complete", done=info.get("size", job.get("done", 0)), total=max(info.get("size", 0), job.get("total", 0)), percent=100, message="Model files are present under models/downloaded")
            self._publish_job(job)
            return
        if info.get("partial"):
            job["done"] = int(info.get("partial_size") or 0)
            if job.get("total"):
                job["percent"] = min(99, int(job["done"] * 100 / job["total"]))
        job["replace"] = False
        job["speed_samples"] = []
        job["speed_bps"] = None
        job["speed_updated"] = None
        job["_pause_requested"] = False
        job["_paused"] = False
        job["state"] = "Preparing"
        job["message"] = f"Resuming from {self.manager.format_size(job.get('done', 0))} already downloaded" if job.get("done") else "Resuming download from saved partial files"
        self._publish_job(job)
        self._run_model_download(job)
        self.push_screen(ModelDownloadsScreen(self))

    def _advance_download_queue(self) -> None:
        if self._active_downloads():
            return
        queued = next((job for job in self.download_jobs if job["state"] == "Queued"), None)
        if queued:
            self._launch_download(queued)

    def _download_summary(self) -> str:
        active = self._active_downloads()
        queued = sum(job["state"] == "Queued" for job in self.download_jobs)
        if not active and not queued:
            return "No model downloads running"
        parts = [f"{len(active)} active" if active else "", f"{queued} queued" if queued else ""]
        return "Downloads: " + " · ".join(part for part in parts if part)

    @work(thread=True, exclusive=True, group="download-sync")
    def sync_router_downloads(self) -> None:
        try:
            container = self.manager.inspect()
            port = self.manager.container_port(container)
            if not port:
                return
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/models", timeout=8) as response:
                payload = json.load(response)
            jobs = []
            for item in payload.get("data", []) if isinstance(payload, dict) else []:
                if not isinstance(item, dict):
                    continue
                model = str(item.get("id", item.get("model", "")))
                status = item.get("status", {})
                status_value = str(status.get("value", "")) if isinstance(status, dict) else str(status)
                if status_value not in ("downloading", "incomplete"):
                    continue
                progress = status.get("progress", {}) if isinstance(status, dict) else {}
                counters = list(progress.values()) if isinstance(progress, dict) else []
                done = sum(int(value.get("done", 0)) for value in counters if isinstance(value, dict))
                total = sum(int(value.get("total", 0)) for value in counters if isinstance(value, dict))
                percent = min(100, int(done * 100 / total)) if total else None
                info = self.manager.model_cache_info(model) if status_value == "incomplete" else {}
                existing = next((job for job in self.download_jobs if job["model"].lower() == model.lower()), {})
                done = max(done, int(info.get("partial_size") or 0), int(existing.get("done") or 0))
                total = max(total, int(existing.get("total") or 0))
                percent = min(99, int(done * 100 / total)) if total else None
                jobs.append({"model": model, "state": "Downloading" if status_value == "downloading" else "Paused", "done": done, "total": total, "percent": percent, "message": "Resumed status from llama.cpp; existing partial files are retained" if status_value == "downloading" else "Partial files are ready to resume", "remote": True})
            active_models = {job["model"].lower() for job in jobs}
            known_jobs = [dict(job) for job in self.download_jobs if job.get("remote") and job["state"] in ("Downloading", "Paused")]
            for known in known_jobs:
                if known["model"].lower() in active_models:
                    continue
                info = self.manager.model_cache_info(known["model"])
                if info["cached"]:
                    jobs.append({"model": known["model"], "state": "Complete", "done": info["size"], "total": info["size"], "percent": 100, "message": "Model files are present under models/downloaded", "remote": True})
                else:
                    done = max(int(info.get("partial_size") or 0), int(known.get("done") or 0))
                    total = int(known.get("total") or 0)
                    state = "Paused" if info.get("partial") else "Failed"
                    percent = min(99, int(done * 100 / total)) if total else None
                    message = "Partial files are ready to resume" if info.get("partial") else "The server no longer reports this transfer. Retry to resume any partial files."
                    jobs.append({"model": known["model"], "state": state, "done": done, "total": total, "percent": percent, "message": message, "remote": True})
            self.call_from_thread(self._merge_router_downloads, jobs)
        except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError, RuntimeError):
            pass

    def _merge_router_downloads(self, remote_jobs: list[dict[str, Any]]) -> None:
        for update in remote_jobs:
            job = next((item for item in self.download_jobs if item["model"].lower() == update["model"].lower()), None)
            if job:
                if job["state"] not in ("Complete", "Failed", "Cancelled"):
                    if update.get("state") == "Downloading":
                        self._record_download_speed(job, int(update.get("done") or 0))
                        update["speed_bps"] = job.get("speed_bps")
                        update["speed_updated"] = job.get("speed_updated")
                    job.update(update)
            else:
                job = {"id": "remote-" + update["model"], "replace": False, "speed_samples": [], **update}
                if update.get("state") == "Downloading":
                    self._record_download_speed(job, int(update.get("done") or 0))
                self.download_jobs.append(job)
        self._persist_download_jobs()
        self._dashboard_query_one("#download-summary", Static).update(self._download_summary())
        for screen in self.screen_stack:
            if isinstance(screen, ModelDownloadsScreen) and screen.is_mounted:
                screen.refresh_jobs()
                break

    def _publish_job(self, job: dict[str, Any]) -> None:
        try:
            self.call_from_thread(self._apply_job_update, dict(job))
        except RuntimeError:
            self._apply_job_update(dict(job))

    def _apply_job_update(self, update: dict[str, Any]) -> None:
        job = next((item for item in self.download_jobs if item["id"] == update["id"]), None)
        if job:
            job.update(update)
            self._persist_download_jobs()
        try:
            self._dashboard_query_one("#download-summary", Static).update(self._download_summary())
        except (AttributeError, RuntimeError):
            pass  # The dashboard screen may not be mounted yet.
        for screen in self.screen_stack:
            if isinstance(screen, ModelDownloadsScreen) and screen.is_mounted:
                screen.refresh_jobs()
                break

    def _set_job(self, job_id: str, **updates: Any) -> None:
        job = next((item for item in self.download_jobs if item["id"] == job_id), None)
        if job:
            job.update(updates)
            self._persist_download_jobs()
            self._publish_job(job)

    @work(thread=True, group="model-download", exclusive=False)
    def _run_model_download(self, job: dict[str, Any]) -> None:
        model = job["model"]
        job_id = job["id"]
        try:
            with self._router_prepare_lock:
                self._set_job(job_id, state="Preparing", message="Starting or checking the llama.cpp model manager")
                if not self._ensure_router():
                    raise RuntimeError("Could not start the llama.cpp model manager. Check Docker and the installed image, then retry.")
            self._download_model(job, model, job_id)
        except RuntimeError as exc:
            detail = str(exc)
            if download.is_gated_error(detail):
                detail = "Hugging Face denied access. Accept the model terms, then save an authorized token in the manager."
            self._set_job(job_id, state="Failed", message=detail)
        except Exception as exc:
            # Never let an unexpected network/OS error crash the worker with a
            # traceback; report it on the job instead.
            self._set_job(job_id, state="Failed", message=f"{type(exc).__name__}: {exc}")
        finally:
            try:
                self.call_from_thread(self._after_model_download, job_id)
            except RuntimeError:
                pass

    def _download_model(self, job: dict[str, Any], model: str, job_id: str) -> None:
        base_url = f"http://127.0.0.1:{self.manager.container_port(self.manager.inspect())}"
        if job.get("replace"):
            self._set_job(job_id, state="Preparing", message="Removing the selected cached variant")
            query = urllib.parse.urlencode({"model": model})
            delete = urllib.request.Request(base_url + "/models?" + query, method="DELETE")
            try:
                with urllib.request.urlopen(delete, timeout=30) as response:
                    result = json.loads(response.read().decode("utf-8", errors="replace") or "{}")
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"llama.cpp could not remove the cached model: {exc}") from exc
            if not result.get("success"):
                raise RuntimeError("llama.cpp could not remove this cached model. Stop any active use and try again.")

        callbacks = _TuiDownloadCallbacks(self, job, job_id, base_url)
        downloader = download.ModelDownloader(callbacks)
        downloader.run(model, self.manager)
        if job.get("_paused"):
            return
        size = self.manager.format_size(int(job.get("total") or 0)) if job.get("total") else "size unavailable"
        total = int(job.get("total") or 0)
        self._set_job(job_id, state="Complete", done=max(total, int(job.get("done") or 0)), total=total, percent=100, message=f"Ready in models/downloaded ({size})")

    def _after_model_download(self, job_id: str) -> None:
        self.refresh_status()
        self._advance_download_queue()
        job = next((item for item in self.download_jobs if item.get("id") == job_id), None)
        pending_model = self._pending_start_model
        if not pending_model or not job or str(job.get("model", "")).lower() != pending_model.lower():
            return
        if job.get("state") == "Complete":
            self._pending_start_model = None
            if self.manager.opencode_uses_model_library():
                self.notify("Model added to the library. Choose it in OpenCode’s /models menu.", title="Download complete")
                return
            self.manager.set_env({"LLAMA_MODEL": pending_model, "LLAMA_ROUTER_MODE": "false", "LLAMA_ARG_HF_FILE": ""})
            flow = "switch_model" if any(state in self._service_label.lower() for state in ("running", "starting")) else "start"
            self._run_flow(flow, lambda: self.manager.start_service(force=True))
        elif job.get("state") in ("Failed", "Cancelled"):
            self._pending_start_model = None
            self.notify(f"The model download {str(job.get('state')).lower()}. Review its message and retry from Downloads.", title="Service was not started", severity="warning", timeout=8)

    def _ensure_router(self) -> bool:
        env = self.manager.env()
        if self.manager.docker("info", quiet=True).returncode or self.manager.docker("compose", "version", quiet=True).returncode:
            return False
        container = self.manager.inspect()
        profile, mode = self.manager.selected_backend(container)
        if self.manager.image_for(profile, mode) not in self.manager.installed_images():
            return False
        is_router = any(item.startswith("LLAMA_ROUTER_MODE=") and item.split("=", 1)[1].lower() in ("1", "true", "yes", "on") for item in ((container or {}).get("Config") or {}).get("Env", []))
        if container and (container.get("State") or {}).get("Running") and is_router:
            port = self.manager.container_port(container)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=4):
                    return True
            except (urllib.error.URLError, TimeoutError, OSError):
                pass
        self.manager.ensure_env()
        self.manager.ensure_model_dirs()
        # Router mode must not inherit a stale --hf-file override from a prior
        # single-model selection; it makes every download "succeed" with no bytes.
        self.manager.set_env({"LLAMA_ROUTER_MODE": "true", "LLAMA_MODELS_MAX": env.get("LLAMA_MODELS_MAX") or "1", "LLAMA_ARG_HF_FILE": ""})
        if not self.manager.start_compose(profile, mode, build=False, quiet=True):
            return False
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            container = self.manager.inspect()
            if not container or (container.get("State") or {}).get("Status") in ("exited", "dead", "restarting"):
                return False
            port = self.manager.container_port(container)
            if port:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=4):
                        return True
                except (urllib.error.URLError, TimeoutError, OSError):
                    pass
            time.sleep(2)
        return False

    def _require_selected_image(self) -> bool:
        container = self.manager.inspect()
        profile, mode = self.manager.selected_backend(container)
        if self.manager.image_for(profile, mode) in self.manager.installed_images():
            return True
        self.notify(
            "Install the selected server image in Step 1 before downloading or starting a model.",
            title="Server image required",
            severity="warning",
            timeout=8,
        )
        self.push_screen(InstallScreen(self))
        return False

    def pause_model_download(self, job_id: str) -> None:
        job = next((item for item in self.download_jobs if item["id"] == job_id), None)
        if not job or job["state"] != "Downloading":
            return
        self._set_job(job_id, state="Pausing", message="Pause requested. Keeping completed and partial files.")
        job["_pause_requested"] = True
        self._publish_job(job)

    def cancel_queued_download(self, job_id: str) -> None:
        self._set_job(job_id, state="Cancelled", message="Removed from the download queue")
        self._advance_download_queue()

    def clear_download_history(self) -> None:
        """Clear the saved download history (the jobs list on disk)."""
        self.download_jobs.clear()
        try:
            self._download_state_path.unlink(missing_ok=True)
        except OSError:
            pass
        self.notify("Download history cleared. Downloaded files are kept.", title="Downloads", severity="information", timeout=5)

    def clear_all_model_downloads(self) -> None:
        """Remove all tool-downloaded model files from disk and clear history."""
        if self._active_downloads():
            self.notify("Pause active downloads before removing model files.", title="Downloads are active", severity="warning", timeout=8)
            return
        removed = self.manager.clear_downloaded_models()
        self.download_jobs.clear()
        try:
            self._download_state_path.unlink(missing_ok=True)
        except OSError:
            pass
        if removed:
            self.notify("All downloaded model files removed.", title="Downloads", severity="information", timeout=5)
        else:
            self.notify("No downloaded model files were found to remove.", title="Downloads", severity="information", timeout=5)

    def stop_all_downloads(self) -> None:
        """Stop and kill every listed download: active, queued, failed, and
        completed entries are all removed. Active router transfers are paused,
        queued jobs are cancelled, downloaded model files are wiped, and the
        history list is cleared — a clean slate."""
        # Signal every active download to pause (the downloader checks
        # _pause_requested and asks the router to unload).
        for job in list(self.download_jobs):
            if job["state"] in ("Preparing", "Downloading", "Pausing"):
                job["_pause_requested"] = True
                job["_paused"] = True
                self._set_job(job["id"], state="Pausing", message="Stopping download...")
        # Ask the router to stop any in-progress transfers by unloading them.
        self.manager.pause_all_router_downloads()
        # Wipe downloaded model files on disk (models/manual untouched).
        self.manager.clear_downloaded_models()
        # Clear the whole list and the on-disk history.
        self.download_jobs.clear()
        try:
            self._download_state_path.unlink(missing_ok=True)
        except OSError:
            pass
        self._advance_download_queue()
        self.notify("All downloads stopped and removed. Clean slate.", title="Downloads", severity="information", timeout=6)

    def delete_download_jobs(self, job_ids: list[str]) -> None:
        """Remove the given download entries from the list and delete their
        downloaded model files from disk (models/manual untouched)."""
        models: list[str] = []
        for job_id in job_ids:
            job = next((item for item in self.download_jobs if str(item.get("id")) == str(job_id)), None)
            if job:
                if job["state"] in ("Preparing", "Downloading", "Pausing"):
                    job["_pause_requested"] = True
                    job["_paused"] = True
                models.append(str(job.get("model", "")))
                self.download_jobs.remove(job)
        self._persist_download_jobs()
        # Remove the downloaded files for the selected models (deduplicated).
        for model in dict.fromkeys(m for m in models if m):
            self.manager.clear_downloaded_model(model)
        self._advance_download_queue()
        self.notify(f"Removed {len(job_ids)} download(s). Files deleted where they were tool-downloaded.", title="Downloads", severity="information", timeout=5)

    def use_local_model(self, relative_path: str) -> None:
        if self._active_downloads():
            self.notify("Pause or finish active downloads before switching out of router mode. This avoids interrupting model files.", title="Downloads are active", severity="warning", timeout=8)
            return
        model = "/models/" + relative_path.removeprefix("models/").removeprefix("/")
        self.manager.set_env({"LLAMA_MODEL": model, "LLAMA_ROUTER_MODE": "false", "LLAMA_ARG_HF_FILE": ""})
        for key in ("LLAMA_MODEL", "LLAMA_ROUTER_MODE", "LLAMA_ARG_HF_FILE"):
            os.environ.pop(key, None)
        self.notify("Local model selected. Starting the service with that file.", title="Local model", timeout=5)

    def action_open_downloads(self) -> None:
        self.push_screen(ModelDownloadsScreen(self))

    def _run_flow(self, action: str, callback: Any) -> None:
        if action == "opencode":
            self._busy = True
            self.push_screen(OpenCodeSetupScreen(self), self._flow_screen_closed)
            return
        self._busy = True
        self.push_screen(TuiActionScreen(self, action, callback), self._flow_screen_closed)

    def _flow_screen_closed(self, _result: bool | None) -> None:
        self._busy = False
        self.refresh_status()
        self._update_hf_token_status()


class TuiActionScreen(Screen[bool]):
    """Keep long manager actions inside the TUI and show their output."""

    CSS = """
    #task-page { height: 1fr; padding: 2 3; min-width: 0; }
    .task-card { height: 1fr; border: round #2b3445; background: #151922; padding: 2 3; min-width: 0; }
    .task-title { color: #f0f6fc; text-style: bold; }
    .task-note { height: auto; color: #8b949e; padding: 0 0 1 0; }
    #task-state { height: auto; text-style: bold; }
    #task-next-step { display: none; height: auto; border: round #238636; background: #0d1b11; color: #3fb950; padding: 1; margin: 0 0 1 0; }
    #task-log { height: 1fr; min-height: 8; border: round #2b3445; background: #0d1016; }
    #task-actions { height: auto; margin-top: 1; }
    #task-actions Button { width: auto; min-width: 14; margin-right: 1; }
    """
    BINDINGS = [Binding("x", "cancel_operation", "Cancel operation"), Binding("q", "cancel_operation", "Cancel operation", show=False), Binding("escape", "back", "Back", show=False)]

    def __init__(self, manager_app: ManagerTui, action: str, callback: Any) -> None:
        super().__init__()
        self.manager_app = manager_app
        self.action_name = action.replace("_", " ").title()
        self.callback = callback
        self.finished = False
        self.cancel_requested = False
        self.output_lines: list[str] = []

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="task-page"):
            with Vertical(classes="task-card"):
                yield Static(self.action_name, classes="task-title")
                yield Static("Working… You can keep this screen open while the operation runs.", id="task-state", classes="task-note")
                yield Static("", id="task-next-step")
                yield LoadingIndicator(id="task-spinner")
                yield RichLog(id="task-log", markup=False, wrap=True, highlight=False)
                with Horizontal(id="task-actions"):
                    yield Button("Cancel operation", id="task-cancel", variant="error")
                    yield Button("Copy log", id="task-copy-log")
                    yield Button("Back to dashboard", id="task-back", disabled=True)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#task-cancel", Button).focus()
        self._write("Starting…")
        self.run_worker(self._execute, thread=True, exclusive=True)

    def _write(self, message: str) -> None:
        if self.is_mounted and message:
            line = str(message).rstrip()
            self.output_lines.append(line)
            self.query_one("#task-log", RichLog).write(line)

    def _execute(self) -> None:
        manager = self.manager_app.manager
        original_say, original_run = manager.say, manager.run
        original_ask, original_read_key = manager.ask, manager.read_key

        def say(value: str = "", color: str | None = None) -> None:
            if value:
                self.app.call_from_thread(self._write, value)

        def run(args: list[str], *, capture: bool = False, quiet: bool = False, timeout: int | None = None):
            if capture or quiet or timeout is not None:
                result = original_run(args, capture=True, quiet=quiet, timeout=timeout)
                if not capture and not quiet and result.stdout:
                    self.app.call_from_thread(self._write, result.stdout)
                return result
            try:
                process = subprocess.Popen(
                    args,
                    cwd=Path(__file__).resolve().parent.parent,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
                output: list[str] = []
                assert process.stdout is not None
                for line in process.stdout:
                    output.append(line)
                    self.app.call_from_thread(self._write, line)
                return subprocess.CompletedProcess(args, process.wait(), "".join(output), "")
            except OSError as exc:
                return subprocess.CompletedProcess(args, 127, str(exc), "")

        def ask(_prompt: str, default: str = "") -> str:
            # Interactive choices are handled by TUI pages before execution.
            # Remaining confirmations use the manager's documented default.
            return default

        def read_key() -> str:
            return "x" if self.cancel_requested else ""

        manager.say, manager.run, manager.ask, manager.read_key = say, run, ask, read_key
        error = ""
        success = True
        try:
            result = self.callback()
            if isinstance(result, bool):
                success = result
            elif isinstance(result, int):
                success = result == 0
            elif hasattr(result, "returncode"):
                success = result.returncode == 0
            elif result is not None:
                success = bool(result)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            success = False
        finally:
            manager.say, manager.run, manager.ask, manager.read_key = original_say, original_run, original_ask, original_read_key
        self.app.call_from_thread(self._finish, error, success)

    def _finish(self, error: str, success: bool) -> None:
        self.finished = True
        self.query_one("#task-spinner", LoadingIndicator).remove()
        self.query_one("#task-cancel", Button).disabled = True
        self.query_one("#task-back", Button).disabled = False
        state = self.query_one("#task-state", Static)
        if error:
            state.update("FAILED · The operation stopped with an error. Review the output below.")
            state.styles.color = "#f85149"
            self._write(error)
        elif self.cancel_requested:
            state.update("CANCELLED · Review the output below.")
            state.styles.color = "#d29922"
        elif not success:
            state.update("NOT COMPLETED · Review the output and follow any setup instructions below.")
            state.styles.color = "#f85149"
        else:
            state.update("✓  COMPLETED SUCCESSFULLY")
            state.styles.color = "#3fb950"
            if self.action_name.lower() == "install":
                self.query_one("#task-next-step", Static).update(
                    "NEXT STEP  ·  Go back to the dashboard and open Models → Choose model & start. "
                    "Select a GGUF that is already on disk, or choose a model to download; the service starts after selection."
                )
                self.query_one("#task-next-step", Static).styles.display = "block"
                self.query_one("#task-next-step", Static).styles.color = "#3fb950"
        self.query_one("#task-back", Button).focus()

    def action_cancel_operation(self) -> None:
        if self.finished:
            return
        self.cancel_requested = True
        self.query_one("#task-state", Static).update("Cancellation requested. The current Docker command will finish first.")

    def action_back(self) -> None:
        if self.finished:
            self.dismiss(True)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "task-back" and self.finished:
            self.dismiss(True)
        elif event.button.id == "task-cancel":
            self.action_cancel_operation()
        elif event.button.id == "task-copy-log":
            copy_activity_log(self.app, self.output_lines, title="Operation log")


class OpenCodeSetupScreen(Screen[None]):
    """Choose an OpenCode profile and discovery mode without a terminal wizard."""

    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back")]
    CSS = """
    #opencode-setup-page { height: 1fr; padding: 1 3; }
    #opencode-setup-card { height: auto; border: round #30363d; background: #161b22; padding: 1 2; }
    #opencode-setup-title { color: #f0f6fc; text-style: bold; }
    #opencode-setup-note { height: auto; color: #a8b2c0; padding: 0 0 1 0; }
    #opencode-profile { width: 1fr; margin-bottom: 1; }
    #opencode-setup-actions { height: auto; margin-top: 1; }
    #opencode-setup-actions Button { width: auto; min-width: 16; height: 3; padding: 0 2; margin-right: 1; }
    """

    def __init__(self, manager_app: ManagerTui) -> None:
        super().__init__()
        self.manager_app = manager_app
        self.profiles: list[dict[str, Any]] = []
        self.loading = True
        self._last_action = ""

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="opencode-setup-page"):
            with Vertical(id="opencode-setup-card"):
                yield Static("Connect llama.cpp models to OpenCode", id="opencode-setup-title")
                yield Static("Checking available OpenCode Desktop and CLI profiles.", id="opencode-setup-note")
                yield LoadingIndicator(id="opencode-profile-spinner")
                yield Select([], prompt="Choose an OpenCode profile", id="opencode-profile", disabled=True)
                with Horizontal(id="opencode-setup-actions"):
                    yield Button("Configure or update", id="opencode-configure", variant="primary", disabled=True)
                    yield Button("Reset app connection", id="opencode-undo", disabled=True)
                    yield Button("Reset all OpenCode settings…", id="opencode-reset-profile", variant="error", disabled=True)
                    yield Button("Back", id="opencode-back")
        yield Footer()

    def on_mount(self) -> None:
        self._apply_layout(self.size.width)
        self.load_profiles()

    def on_resize(self, event: Any) -> None:
        self._apply_layout(event.size.width)

    def _apply_layout(self, width: int) -> None:
        if self.is_mounted:
            self.query_one("#opencode-setup-actions", Horizontal).styles.layout = "vertical" if width < 110 else "horizontal"

    @work(thread=True, exclusive=True)
    def load_profiles(self) -> None:
        helper = Path(__file__).resolve().parent.parent / "docker" / ("opencode-configure.ps1" if self.manager_app.manager.windows else "opencode-configure.sh")
        command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-ListTargetsJson"] if self.manager_app.manager.windows else ["bash", str(helper), "--list-targets-json"]
        try:
            result = subprocess.run(command, cwd=helper.parent.parent, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or result.stdout.strip() or f"Profile scan exited with code {result.returncode}.")
            payload = json.loads(result.stdout)
            profiles = payload.get("Profiles", [])
            if isinstance(profiles, dict):
                profiles = [profiles]
            self.app.call_from_thread(self._apply_profiles, profiles)
        except Exception as exc:
            self.app.call_from_thread(self._show_profile_error, str(exc))

    def _apply_profiles(self, profiles: list[dict[str, Any]]) -> None:
        self.loading = False
        self.profiles = profiles
        spinner = self.query_one("#opencode-profile-spinner", LoadingIndicator)
        spinner.display = False
        select = self.query_one("#opencode-profile", Select)
        choices = [(str(profile.get("Label", "OpenCode profile")), str(profile.get("Id", profile.get("Label", "")))) for profile in profiles]
        select.set_options(choices)
        select.disabled = not choices
        if choices:
            select.value = choices[0][1]
            select.focus()
            self.query_one("#opencode-setup-note", Static).update("Connect each profile once. Use /models in OpenCode to switch between downloaded models. If llama.cpp is running in single-model mode, restart the service once after connecting.")
        else:
            self.query_one("#opencode-setup-note", Static).update("No OpenCode profile was detected. Install or open OpenCode Desktop or CLI on this computer, or in a WSL distro, then refresh profiles.")
        self._update_actions()

    def _show_profile_error(self, message: str) -> None:
        self.loading = False
        self.query_one("#opencode-profile-spinner", LoadingIndicator).display = False
        self.query_one("#opencode-setup-note", Static).update("Could not read OpenCode profiles: " + " ".join(message.split())[:300])

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "opencode-profile":
            self._update_actions()

    def _update_actions(self) -> None:
        target = str(self.query_one("#opencode-profile", Select).value)
        profile = next((item for item in self.profiles if str(item.get("Id", item.get("Label", ""))) == target), None)
        open_code_state = str(profile.get("OpenCode", "")).lower() if profile else ""
        open_code_ready = open_code_state in ("cli available", "desktop available", "config found")
        self.query_one("#opencode-configure", Button).disabled = self.loading or not profile or not open_code_ready
        self.query_one("#opencode-undo", Button).disabled = self.loading or not profile or not bool(profile.get("Configured"))
        self.query_one("#opencode-reset-profile", Button).disabled = self.loading or not profile

    def on_button_pressed(self, event: Button.Pressed) -> None:
        action = event.button.id
        if action in ("opencode-back",):
            self.app.pop_screen()
            return
        if action == "opencode-reset-profile":
            target = str(self.query_one("#opencode-profile", Select).value)
            profile = next((item for item in self.profiles if str(item.get("Id", item.get("Label", ""))) == target), {})
            label = str(profile.get("Label", "selected profile"))
            self.app.push_screen(OpenCodeProfileResetConfirmScreen(label), lambda confirmed: self._reset_confirmed(confirmed, target))
            return
        if action not in ("opencode-configure", "opencode-undo"):
            return
        target = str(self.query_one("#opencode-profile", Select).value)
        task_action = "configure" if action == "opencode-configure" else "undo"
        self._last_action = task_action
        self.app.push_screen(OpenCodeSetupTaskScreen(self.manager_app, task_action, target), self._task_closed)

    def _reset_confirmed(self, confirmed: bool | None, target: str) -> None:
        if confirmed:
            self._last_action = "reset-profile"
            self.app.push_screen(OpenCodeSetupTaskScreen(self.manager_app, "reset-profile", target), self._task_closed)

    def _task_closed(self, success: bool | None) -> None:
        if success is True:
            message = "OpenCode profile reset. Restart OpenCode to finish applying the reset." if self._last_action == "reset-profile" else "Setup completed. Restart OpenCode to load the model discovery plugin."
        else:
            message = "Setup needs attention. Review the activity output, then retry after fixing the reported issue." if success is False else "No changes made."
        self.query_one("#opencode-setup-note", Static).update(message)
        self.load_profiles()

    def action_back(self) -> None:
        self.app.pop_screen()


class OpenCodeProfileResetConfirmScreen(ModalScreen[bool]):
    """Require a deliberate confirmation before deleting an entire profile config."""

    CSS = """
    #opencode-reset-box { width: 76; max-width: 90%; height: auto; border: round #da3633; background: #161b22; padding: 1 2; }
    #opencode-reset-copy { height: auto; padding: 0 0 1 0; }
    #opencode-reset-entry { margin: 0 0 1 0; }
    #opencode-reset-buttons { height: auto; align-horizontal: right; }
    #opencode-reset-buttons Button { width: auto; min-width: 14; height: 3; margin-left: 1; }
    """

    def __init__(self, profile_label: str) -> None:
        super().__init__()
        self.profile_label = profile_label

    def compose(self) -> ComposeResult:
        with Vertical(id="opencode-reset-box"):
            yield Static(f"Reset all OpenCode settings for {self.profile_label}?", classes="task-title")
            yield Static("Close OpenCode first. This permanently deletes the selected profile’s entire OpenCode config folder, including custom settings, plugins, commands, and themes. Chat history, sign-in data, models, and Docker resources are stored separately and are not removed. Restart OpenCode after the reset.", id="opencode-reset-copy")
            yield Input(placeholder="Type RESET to continue", id="opencode-reset-entry")
            with Horizontal(id="opencode-reset-buttons"):
                yield Button("Cancel", id="opencode-reset-cancel")
                yield Button("Erase profile settings", id="opencode-reset-confirm", variant="error", disabled=True)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "opencode-reset-entry":
            self.query_one("#opencode-reset-confirm", Button).disabled = event.value.strip() != "RESET"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "opencode-reset-cancel":
            self.dismiss(False)
        elif event.button.id == "opencode-reset-confirm" and self.query_one("#opencode-reset-entry", Input).value.strip() == "RESET":
            self.dismiss(True)

    def on_mount(self) -> None:
        self.query_one("#opencode-reset-entry", Input).focus()


class OpenCodeSetupTaskScreen(Screen[bool]):
    BINDINGS = [Binding("escape", "back", "Back", show=False), Binding("q", "back", "Back", show=False)]
    CSS = """
    #opencode-task-page { height: 1fr; padding: 1 3; }
    #opencode-task-card { height: 1fr; border: round #30363d; background: #161b22; padding: 1 2; }
    #opencode-task-title { color: #f0f6fc; text-style: bold; }
    #opencode-task-state { height: auto; color: #a8b2c0; padding: 0 0 1 0; }
    #opencode-task-result { display: none; height: auto; border: round #238636; background: #0d1b11; color: #3fb950; padding: 1; margin: 0 0 1 0; }
    #opencode-task-log { height: 1fr; min-height: 7; border: round #30363d; background: #0d1117; }
    #opencode-task-actions { height: auto; margin-top: 1; }
    #opencode-task-actions Button { width: auto; min-width: 18; height: 3; padding: 0 2; }
    """

    def __init__(self, manager_app: ManagerTui, action: str, target: str) -> None:
        super().__init__()
        self.manager_app = manager_app
        self.action_name = action
        self.target = target
        self.finished = False
        self.exit_code = 1
        self.output_lines: list[str] = []

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="opencode-task-page"):
            with Vertical(id="opencode-task-card"):
                yield Static("Configuring llama.cpp model discovery", id="opencode-task-title")
                yield Static("Checking the service, WSL connection, and OpenCode profile…", id="opencode-task-state")
                yield LoadingIndicator(id="opencode-task-spinner")
                yield Static("", id="opencode-task-result")
                yield RichLog(id="opencode-task-log", markup=False, wrap=True, highlight=False)
                with Horizontal(id="opencode-task-actions"):
                    yield Button("Copy log", id="opencode-task-copy-log")
                    yield Button("Back to OpenCode setup", id="opencode-task-back", disabled=True)
        yield Footer()

    def on_mount(self) -> None:
        self.run_worker(self._execute, thread=True, exclusive=True)

    def _write(self, line: str) -> None:
        if self.is_mounted and line:
            self.output_lines.append(line)
            self.query_one("#opencode-task-log", RichLog).write(line)

    def _execute(self) -> None:
        helper = Path(__file__).resolve().parent.parent / "docker" / ("opencode-configure.ps1" if self.manager_app.manager.windows else "opencode-configure.sh")
        if self.manager_app.manager.windows:
            command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-Action", self.action_name, "-Target", self.target]
            if self.action_name == "configure":
                command += ["-DiscoveryMode", "router"]
            elif self.action_name == "reset-profile":
                command += ["-ConfirmReset"]
        else:
            command = ["bash", str(helper), "--action", self.action_name]
            if self.action_name == "configure":
                command += ["--mode", "router"]
            elif self.action_name == "reset-profile":
                command += ["--target", self.target, "--confirm-reset"]
        try:
            process = subprocess.Popen(command, cwd=helper.parent.parent, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
            assert process.stdout is not None
            for line in process.stdout:
                self.app.call_from_thread(self._write, line.rstrip())
            self.exit_code = process.wait()
        except OSError as exc:
            self.exit_code = 127
            self.app.call_from_thread(self._write, f"Could not start OpenCode setup: {exc}")
        self.app.call_from_thread(self._finish)

    def _finish(self) -> None:
        self.finished = True
        self.query_one("#opencode-task-spinner", LoadingIndicator).display = False
        state = self.query_one("#opencode-task-state", Static)
        result = self.query_one("#opencode-task-result", Static)
        result.styles.display = "block"
        if self.exit_code == 0:
            detail = "Model discovery is installed. Restart OpenCode, then run /models to choose a llama.cpp model."
            if self.action_name == "reset-profile":
                state.update("✓  FINISHED SUCCESSFULLY")
                state.styles.color = "#3fb950"
                detail = "All settings in the selected OpenCode profile were erased. Restart OpenCode to finish the reset."
            elif self.action_name == "undo":
                state.update("✓  FINISHED SUCCESSFULLY")
                state.styles.color = "#3fb950"
                detail = "The app-managed model discovery files were removed. Restart OpenCode to apply the change."
            elif any("CONNECTION_STATUS=WAITING_FOR_LLAMA_CPP" in line for line in self.output_lines):
                state.update("✓  CONNECTION SAVED · WAITING FOR SERVICE")
                state.styles.color = "#d29922"
                detail = "The model library is connected. Start or restart llama.cpp, then restart OpenCode and use /models."
            else:
                state.update("✓  FINISHED SUCCESSFULLY")
                state.styles.color = "#3fb950"
                detail = "The model library is connected. Start llama.cpp or restart it once if it was in single-model mode. Then restart OpenCode and use /models."
            result.update("✓  " + detail)
        else:
            state.update("✕  SETUP NEEDS ATTENTION")
            state.styles.color = "#f85149"
            result.styles.border = ("round", "#da3633")
            result.styles.background = "#211516"
            result.styles.color = "#ff7b72"
            result.update(f"Model discovery setup did not finish (exit code {self.exit_code}). Review the streamed output above and retry after correcting the reported issue.")
        self.query_one("#opencode-task-back", Button).disabled = False
        self.query_one("#opencode-task-back", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "opencode-task-copy-log":
            copy_activity_log(self.app, self.output_lines, title="OpenCode setup log")
        elif event.button.id == "opencode-task-back" and self.finished:
            self.dismiss(self.exit_code == 0)

    def action_back(self) -> None:
        if self.finished:
            self.dismiss(self.exit_code == 0)


class InteractiveProcessScreen(Screen[bool]):
    """Show a legacy helper inside the TUI while keeping its prompts usable."""

    CSS = """
    #interactive-page { height: 1fr; padding: 1 3; }
    .interactive-card { height: 1fr; border: round #30363d; background: #161b22; padding: 1 2; }
    .interactive-title { color: #f0f6fc; text-style: bold; }
    .interactive-note { height: auto; color: #8b949e; padding: 0 0 1 0; }
    #interactive-log { height: 1fr; min-height: 7; border: round #30363d; background: #0d1117; }
    #interactive-input { width: 1fr; }
    #interactive-actions { height: auto; margin-top: 1; }
    #interactive-actions Button { width: auto; min-width: 13; margin-left: 1; }
    """
    BINDINGS = [Binding("escape", "cancel_process", "Cancel"), Binding("x", "cancel_process", "Cancel"), Binding("q", "cancel_process", "Cancel", show=False)]

    def __init__(self, manager_app: ManagerTui, title: str, command: list[str]) -> None:
        super().__init__()
        self.manager_app = manager_app
        self.title_text = title
        self.command = command
        self.process: subprocess.Popen[str] | None = None
        self.finished = False
        self.output_lines: list[str] = []

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="interactive-page"):
            with Vertical(classes="interactive-card"):
                yield Static(self.title_text, classes="interactive-title")
                yield Static("Helper output and prompts stay here. Type a response below and press Enter.", classes="interactive-note")
                yield RichLog(id="interactive-log", markup=False, wrap=True, highlight=False)
                with Horizontal(id="interactive-actions"):
                    yield Input(placeholder="Response to helper", id="interactive-input", disabled=True)
                    yield Button("Send", id="interactive-send", disabled=True)
                    yield Button("Cancel", id="interactive-cancel", variant="error")
                    yield Button("Copy log", id="interactive-copy-log")
                    yield Button("Back", id="interactive-back", disabled=True)
        yield Footer()

    def on_mount(self) -> None:
        self.run_worker(self._run_process, thread=True, exclusive=True)

    def _append(self, text: str) -> None:
        if self.is_mounted and text:
            line = text.rstrip()
            self.output_lines.append(line)
            self.query_one("#interactive-log", RichLog).write(line)

    def _run_process(self) -> None:
        root = Path(__file__).resolve().parent.parent
        try:
            process = subprocess.Popen(self.command, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
            self.process = process
            self.app.call_from_thread(self._process_started)
            assert process.stdout is not None
            for line in process.stdout:
                self.app.call_from_thread(self._append, line)
            code = process.wait()
            error = "" if code == 0 else f"The helper exited with code {code}."
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        self.app.call_from_thread(self._process_finished, error)

    def _process_started(self) -> None:
        self.query_one("#interactive-input", Input).disabled = False
        self.query_one("#interactive-send", Button).disabled = False
        self.query_one("#interactive-input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "interactive-input":
            self._send_response()

    def _send_response(self) -> None:
        if not self.process or self.process.poll() is not None or not self.process.stdin:
            return
        value = self.query_one("#interactive-input", Input).value
        try:
            self.process.stdin.write(value + "\n")
            self.process.stdin.flush()
            self.query_one("#interactive-input", Input).value = ""
        except (BrokenPipeError, OSError):
            self._append("The helper is no longer waiting for input.")

    def _process_finished(self, error: str) -> None:
        self.finished = True
        self.query_one("#interactive-input", Input).disabled = True
        self.query_one("#interactive-send", Button).disabled = True
        self.query_one("#interactive-cancel", Button).disabled = True
        self.query_one("#interactive-back", Button).disabled = False
        self._append(error or "Helper finished.")
        self.query_one("#interactive-back", Button).focus()

    def action_cancel_process(self) -> None:
        if self.finished:
            self.dismiss(True)
        elif self.process and self.process.poll() is None:
            self.process.terminate()
            self._append("Cancellation requested.")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "interactive-send":
            self._send_response()
        elif event.button.id == "interactive-cancel":
            self.action_cancel_process()
        elif event.button.id == "interactive-copy-log":
            copy_activity_log(self.app, self.output_lines, title="Helper log")
        elif event.button.id == "interactive-back" and self.finished:
            self.dismiss(True)


class ConfirmActionScreen(ModalScreen[bool]):
    CSS = """
    ConfirmActionScreen { align: center middle; background: #000000 70%; }
    #action-confirm-box { width: 68; max-width: 90%; height: auto; padding: 1 2; border: round #30363d; background: #161b22; }
    #action-confirm-box Static { height: auto; padding: 0 0 1 0; }
    .confirm-title { color: #f0f6fc; text-style: bold; }
    #action-confirm-buttons { height: auto; align-horizontal: right; }
    #action-confirm-buttons Button { width: auto; min-width: 12; margin-left: 1; }
    """
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, message: str, *, confirm_label: str = "Continue") -> None:
        super().__init__()
        self.message = message
        self.confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Vertical(id="action-confirm-box"):
            yield Static("Please confirm", classes="confirm-title")
            yield Static(self.message)
            with Horizontal(id="action-confirm-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button(self.confirm_label, id="confirm", variant="error")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")

    def action_cancel(self) -> None:
        self.dismiss(False)


class ContextSettingsScreen(Screen[None]):
    CSS = """
    #settings-page { height: 1fr; padding: 2 3; min-width: 0; }
    .settings-card { height: auto; border: round #2b3445; background: #151922; padding: 2 3; margin-bottom: 2; min-width: 0; }
    .settings-title { color: #f0f6fc; text-style: bold; }
    .settings-note { height: auto; color: #8b949e; padding: 0 0 1 0; }
    .settings-actions { height: auto; }
    .settings-actions Button { width: 1fr; min-width: 18; margin: 0 1 1 0; }
    #context-choice, #context-custom, #context-shift { width: 1fr; margin-bottom: 1; }
    """
    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back")]

    def __init__(self, manager_app: ManagerTui) -> None:
        super().__init__()
        self.manager_app = manager_app
        self.suggested = 8192
        self.current = "8192"
        self.shift = "false"
        self.running = False

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="settings-page"):
            with Vertical(classes="settings-card"):
                yield Static("Context window", classes="settings-title")
                yield Static("OpenCode sends agent instructions, tool definitions and chat together. At 8,192 tokens, even a new session can compact early. Choose a larger window if your model and memory support it.", classes="settings-note")
                yield Static("Current: checking…", id="context-current", classes="settings-title")
                yield Select([(f"{v:,} tokens" + (" · suggested" if v == self.suggested else ""), str(v)) for v in (4096, 8192, 16384, 32768, 65536)] + [("Custom size", "custom")], prompt="Choose a context size", id="context-choice")
                yield Input(placeholder="Custom tokens (512–1,048,576)", id="context-custom", type="integer", disabled=True)
                yield Select([("Context shifting off", "false"), ("Context shifting on", "true")], id="context-shift")
                yield Static("Context shifting can discard older tokens; it does not increase the context size.", classes="settings-note")
                with Horizontal(classes="settings-actions"):
                    yield Button("Save settings", id="save", variant="primary")
                    yield Button("Save and restart", id="restart")
                    yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        manager = self.manager_app.manager
        env = manager.env()
        self.current = env.get("LLAMA_CTX", "8192")
        self.shift = env.get("LLAMA_CONTEXT_SHIFT", "false").lower()
        try:
            ram = manager.system_ram_gib()
        except Exception:
            ram = 0
        gpus, _ = manager.nvidia(check_docker=False)
        free_gpu = max((int(g["free"]) for g in gpus if str(g.get("free", "")).isdigit()), default=0)
        backend, _ = manager.backend(manager.inspect())
        if backend == "cuda" and free_gpu:
            self.suggested = 32768 if free_gpu >= 24576 else 16384 if free_gpu >= 12288 else 8192 if free_gpu >= 8192 else 4096
            basis = f"{free_gpu / 1024:.1f} GiB free GPU memory"
        else:
            self.suggested = 32768 if ram >= 96 else 16384 if ram >= 48 else 8192 if ram >= 24 else 4096
            basis = f"{ram} GiB system memory"
        choice = self.query_one("#context-choice", Select)
        choice.set_options([(f"{v:,} tokens" + (" · suggested" if v == self.suggested else ""), str(v)) for v in (4096, 8192, 16384, 32768, 65536)] + [("Custom size", "custom")])
        choice.value = self.current if self.current in {"4096", "8192", "16384", "32768", "65536"} else "custom"
        self.query_one("#context-custom", Input).value = self.current if choice.value == "custom" else ""
        self.query_one("#context-custom", Input).disabled = choice.value != "custom"
        self.query_one("#context-shift", Select).value = "true" if self.shift in ("true", "yes", "1", "on") else "false"
        try:
            current_label = f"{int(self.current):,} tokens"
        except ValueError:
            current_label = f"{self.current} tokens (custom value)"
        self.query_one("#context-current", Static).update(f"Current setting: {current_label} · Suggested: {self.suggested:,} ({basis})")
        self.running = bool((manager.inspect() or {}).get("State", {}).get("Running"))
        self.query_one("#restart", Button).disabled = not self.running

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "context-choice":
            self.query_one("#context-custom", Input).disabled = event.value != "custom"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id in ("save", "restart"):
            value = self.query_one("#context-choice", Select).value
            if value == "custom":
                value = self.query_one("#context-custom", Input).value.strip()
            if not str(value).isdigit() or not 512 <= int(value) <= 1_048_576:
                self.notify("Enter a context size from 512 to 1,048,576 tokens.", title="Invalid size", severity="warning")
                return
            shift = str(self.query_one("#context-shift", Select).value)
            self.manager_app.manager.set_env({"LLAMA_CTX": str(value), "LLAMA_CONTEXT_SHIFT": shift})
            restart = event.button.id == "restart"
            self.app.pop_screen()
            if restart:
                self.manager_app._run_flow("restart", lambda: self.manager_app.manager.start_service(restart=True, force=True))
            else:
                self.notify("Settings saved. Restart the service to apply them.", title="Configuration saved", timeout=6)
                self.manager_app.refresh_status()

    def action_back(self) -> None:
        self.app.pop_screen()


class HuggingFaceScreen(Screen[None]):
    CSS = ContextSettingsScreen.CSS
    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back")]

    def __init__(self, manager_app: ManagerTui) -> None:
        super().__init__()
        self.manager_app = manager_app

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="settings-page"):
            with Vertical(classes="settings-card"):
                yield Static("Hugging Face access", classes="settings-title")
                yield Static("Save a token for gated model downloads. It is stored in .env, excluded from Git, and never shown after saving.", classes="settings-note")
                yield Static("Checking token status…", id="token-state", classes="settings-title")
                yield Input(placeholder="Paste a Hugging Face access token", password=True, id="token-input")
                with Horizontal(classes="settings-actions"):
                    yield Button("Save token", id="save-token", variant="primary")
                    yield Button("Remove token", id="remove-token", variant="error")
                    yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        saved = bool(self.manager_app.manager.env().get("HF_TOKEN", "").strip())
        self.query_one("#token-state", Static).update("A token is saved (hidden)." if saved else "No token is saved.")
        self.query_one("#remove-token", Button).disabled = not saved
        self.query_one("#token-input", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        manager = self.manager_app.manager
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "save-token":
            token = self.query_one("#token-input", Input).value.strip()
            if not token or not re.fullmatch(r"[A-Za-z0-9._-]+", token):
                self.notify("Enter a valid token using letters, numbers, dots, underscores, or hyphens.", title="Check the token", severity="warning")
                return
            manager.set_env({"HF_TOKEN": token})
            self.query_one("#token-input", Input).value = ""
            self.query_one("#token-state", Static).update("Token saved (hidden).")
            self.query_one("#remove-token", Button).disabled = False
            self.manager_app._update_hf_token_status()
            self.notify("Token saved locally.", title="Hugging Face")
        elif event.button.id == "remove-token":
            manager.set_env({"HF_TOKEN": ""})
            self.query_one("#token-state", Static).update("No token is saved.")
            self.query_one("#remove-token", Button).disabled = True
            self.manager_app._update_hf_token_status()
            self.notify("Token removed.", title="Hugging Face")

    def action_back(self) -> None:
        self.app.pop_screen()


class InstallScreen(Screen[None]):
    CSS = ContextSettingsScreen.CSS
    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back")]

    def __init__(self, manager_app: ManagerTui) -> None:
        super().__init__()
        self.manager_app = manager_app
        self.profile, self.mode = self.manager_app.manager.selected_backend(self.manager_app.manager.inspect())

    def _readiness_text(self, profile: str | None = None, mode: str | None = None) -> str:
        profile = profile or self.profile
        mode = mode or self.mode
        if profile != "cuda":
            return "CPU readiness: no NVIDIA hardware is required. Linux Docker Engine and Compose are checked before install."
        cached_gpu = self.manager_app.manager.gpu_cache
        if not cached_gpu:
            return "CUDA readiness will be checked before installation. CPU mode does not need an NVIDIA GPU."
        if not cached_gpu[0]:
            diagnostic = self.manager_app.manager.cuda_diagnostics
            steps = "\n".join(f"Next: {step}" for step in diagnostic.get("next_steps", []))
            return f"CUDA readiness: unavailable - {diagnostic.get('summary', self.manager_app.manager.gpu_error or 'no NVIDIA GPU/driver detected')}. CPU is available.\n{steps}"
        if cached_gpu[1] != "available":
            diagnostic = self.manager_app.manager.cuda_diagnostics
            facts = [
                f"Windows build: {diagnostic.get('windows_build', 'unknown')}",
                f"Docker engine OS: {diagnostic.get('docker_os', 'unknown')}",
                f"Docker Engine / Compose: {diagnostic.get('docker_server_version', 'unknown')} / {diagnostic.get('compose_version', 'unknown')}",
                f"Docker Desktop WSL 2 engine setting: {diagnostic.get('docker_wsl_engine', 'not reported')}",
                f"Windows NVIDIA driver: {diagnostic.get('driver', 'unknown')}",
                f"WSL: {diagnostic.get('wsl_status', 'not checked')}",
                f"Docker output: {diagnostic.get('docker_output', self.manager_app.manager.gpu_error)}",
                f"Test: {diagnostic.get('test_command', '')}",
            ]
            steps = "\n".join(f"Next: {step}" for step in diagnostic.get("next_steps", []))
            return f"CUDA readiness: BLOCKED - {diagnostic.get('summary', self.manager_app.manager.gpu_error or 'Docker could not access the NVIDIA GPU.')}\n" + "\n".join(facts) + (f"\n{steps}" if steps else "")
        gpu = cached_gpu[0][0]
        driver = gpu.get("driver", "")
        numbers = tuple(int(part) for part in re.findall(r"\d+", driver)[:2])
        if mode == "prebuilt" and numbers and numbers < (572, 61):
            return f"Docker GPU test passed, but the prebuilt CUDA image needs driver 572.61 or newer; detected {driver}. Update the driver or choose Build from source."
        return f"CUDA readiness: PASS — Docker test sees {gpu.get('name', 'the NVIDIA GPU')} (driver {driver})."

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="settings-page"):
            with Vertical(classes="settings-card"):
                yield Static("STEP 1 OF 3 - INSTALL SERVER IMAGE", classes="settings-title")
                yield Static("Choose a backend and image type. This installs the server image only; no model is downloaded and no service starts.", classes="settings-note")
                yield Static("COMPUTE BACKEND", classes="card-label")
                yield Select([("CPU · works without an NVIDIA GPU", "cpu"), ("NVIDIA CUDA · checks GPU and Docker before build", "cuda")], value=self.profile, id="install-profile")
                yield Static(self._readiness_text(), id="install-cuda-readiness", classes="settings-note")
                if self.manager_app.manager.windows:
                    yield Static("Windows CUDA needs Linux containers, the Windows NVIDIA driver, the WSL 2 feature/kernel, and Docker Desktop Settings > General > Use WSL 2 based engine > Apply & restart. You do not need a separate Ubuntu/Kali WSL distribution to launch from Windows. Kali/OpenCode needs no Linux NVIDIA driver or CUDA Toolkit.", classes="settings-note")
                else:
                    yield Static("Linux setup: NVIDIA driver on this host + NVIDIA Container Toolkit for Docker.", classes="settings-note")
                yield Static("CPU and CUDA images can both stay installed. The latest choice is used on the next service start; you do not need to remove the other image.", classes="settings-note")
                yield Static("IMAGE TYPE", classes="card-label")
                yield Select([("Official prebuilt image · fastest setup", "prebuilt"), ("Build from source · customizable", "source")], value=self.mode, id="install-mode")
                yield Checkbox("Try installation anyway if the selected image registry or GitHub source cannot be verified", value=False, id="install-allow-unverified")
                yield Static("This override applies only to external-source checks. A valid Linux Docker Engine, Compose configuration, and working GPU pass-through are still required for CUDA.", classes="settings-note")
                with Horizontal(classes="settings-actions"):
                    yield Button("Recheck CUDA", id="recheck-cuda")
                    yield Button("Install server image", id="install-image", variant="primary")
                    yield Button("Back", id="back")
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
            return
        if event.button.id == "recheck-cuda":
            readiness = self.query_one("#install-cuda-readiness", Static)
            def recheck() -> bool:
                result = self.manager_app.manager.recheck_cuda_readiness()
                self.app.call_from_thread(readiness.update, self._readiness_text())
                return result
            self.manager_app._run_flow("check_cuda", recheck)
            return
        if event.button.id == "install-image":
            if not self.manager_app._docker_label.startswith("Ready"):
                self.manager_app.notify(
                    self.manager_app._docker_label or "Checking Docker readiness. Wait for the status check, then try again.",
                    title="Docker is not ready",
                    severity="warning",
                    timeout=8,
                )
                return
            profile = str(self.query_one("#install-profile", Select).value)
            mode = str(self.query_one("#install-mode", Select).value)
            allow_unverified = self.query_one("#install-allow-unverified", Checkbox).value
            self.manager_app._run_flow("install", lambda: self.manager_app.manager.install(profile, mode, allow_unverified=allow_unverified))

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "install-profile":
            self.profile = str(event.value)
            cuda = self.profile == "cuda"
            self.query_one("#install-image", Button).label = "Check GPU and install CUDA image" if cuda else "Install server image"
        elif event.select.id == "install-mode":
            self.mode = str(event.value)
        self.query_one("#install-cuda-readiness", Static).update(self._readiness_text())

    def action_back(self) -> None:
        self.app.pop_screen()


class _RagUiReporter:
    """Route RAG worker messages and subprocess output into its TUI log."""

    def __init__(self, screen: RagScreen) -> None:
        self.screen = screen

    def say(self, value: str = "", color: str | None = None) -> None:
        self.screen._thread_log(value)

    def ask(self, prompt: str, default: str = "") -> str:
        # RAG setup's only prompt is whether to install its required Python.
        # The user has already started setup from the explicit setup action.
        self.say(prompt)
        return default

    def run(self, args: list[str], *, capture: bool = False, quiet: bool = False, timeout: int | None = None):
        manager = self.screen.manager_app.manager
        if capture or quiet or timeout is not None:
            result = manager.run(args, capture=True, quiet=quiet, timeout=timeout)
            if result.stdout and not quiet and not capture:
                self.say(result.stdout.rstrip())
            return result
        try:
            process = subprocess.Popen(args, cwd=Path(__file__).resolve().parent.parent, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
            output: list[str] = []
            assert process.stdout is not None
            for line in process.stdout:
                output.append(line)
                self.say(line.rstrip())
            return subprocess.CompletedProcess(args, process.wait(), "".join(output), "")
        except OSError as exc:
            return subprocess.CompletedProcess(args, 127, str(exc), "")


class RagScreen(Screen[None]):
    """Manage local notes indexing without leaving the Textual interface."""

    CSS = """
    #rag-page { height: 1fr; padding: 2 3; min-width: 0; }
    .rag-card { height: auto; border: round #2b3445; background: #151922; padding: 2 3; margin-bottom: 2; min-width: 0; }
    .rag-title { color: #f0f6fc; text-style: bold; }
    .rag-note { height: auto; color: #8b949e; padding: 0 0 1 0; }
    .rag-row { height: auto; }
    .rag-row Input, .rag-row Select { width: 1fr; margin-right: 1; }
    .rag-card Button { height: 4; padding: 0 2; margin: 0 1 1 0; }
    .rag-actions { height: auto; }
    .rag-actions Button { width: auto; min-width: 13; margin: 0 1 0 0; }
    #rag-log { height: 1fr; min-height: 8; border: round #2b3445; background: #0d1016; margin: 1 0; }
    #rag-actions { grid-size: 3; grid-rows: 4; grid-gutter: 0 1; height: auto; margin: 0 0 1 0; }
    #rag-actions Button { width: 1fr; height: 4; margin: 0 1 0 0; padding: 0 2; }
    .rag-actions Button { height: 4; padding: 0 2; margin: 0 1 1 0; }
    #rag-backups { width: 1fr; margin-bottom: 1; }
    #rag-tabs { height: 1fr; }
    #rag-tabs > TabPane { padding: 0; }
    """
    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back")]

    def __init__(self, manager_app: ManagerTui) -> None:
        super().__init__()
        self.manager_app = manager_app
        from rag import RagManager
        self.rag = RagManager(_RagUiReporter(self))
        self.config = self.rag.load_config()
        self.busy = False
        self.distros: list[str] = []
        self.rag_profiles: dict[str, dict[str, Any]] = {}
        self.output_lines: list[str] = []

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="rag-page"):
            yield Static("Local knowledge  ·  Index and files stay on this computer", classes="rag-title")
            yield Static("Loading RAG status…", id="rag-status", classes="rag-note")
            with TabbedContent(initial="rag-index-tab", id="rag-tabs"):
                with TabPane("Index", id="rag-index-tab"):
                    with Horizontal(classes="rag-row"):
                        yield Input(placeholder="Folder paths separated by ;", id="rag-source")
                        yield Button("Save folders", id="rag-set-source", variant="primary")
                    with Horizontal(classes="rag-row"):
                        yield Select([("CPU · recommended", "cpu"), ("CUDA 12.8 · NVIDIA", "cuda")], value="cpu", id="rag-compute")
                        yield Button("Set up", id="rag-setup")
                        yield Button("Check packages", id="rag-deps")
                    with Grid(id="rag-actions"):
                        yield Button("Scan", id="rag-scan")
                        yield Button("Preview", id="rag-preview")
                        yield Button("Build / update", id="rag-ingest", variant="primary")
                        yield Button("Rebuild", id="rag-rebuild")
                        yield Button("Statistics", id="rag-stats")
                        yield Button("Delete index", id="rag-delete", variant="error")
                    with Horizontal(classes="rag-row"):
                        yield Input(placeholder="Search this index", id="rag-query")
                        yield Input(placeholder="Top", value="8", id="rag-top-k", type="integer")
                        yield Button("Search", id="rag-search")
                with TabPane("OpenCode", id="rag-opencode-tab"):
                    with Horizontal(classes="rag-row"):
                        yield Select([], prompt="Choose a profile", id="rag-target")
                        yield Button("Connect or update", id="rag-connect", variant="primary")
                        yield Button("Disconnect", id="rag-disconnect")
                    yield Static("Reconnect to replace an older localrag command. Restart OpenCode after connecting.", classes="rag-note")
                with TabPane("Backups", id="rag-backups-tab"):
                    with Horizontal(classes="rag-row"):
                        yield Select([], prompt="Choose a saved backup", id="rag-backups")
                        yield Button("Create backup", id="rag-backup")
                        yield Button("Restore", id="rag-restore")
                    yield Static("Backups include the index and ingestion settings.", classes="rag-note")
            yield RichLog(id="rag-log", markup=False, wrap=True, highlight=False)
            with Horizontal(classes="rag-actions"):
                yield Button("Copy log", id="rag-copy-log")
                yield Button("Refresh", id="rag-refresh")
                yield Button("Back", id="rag-back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#rag-source", Input).value = "; ".join(self.rag.configured_sources(self.config))
        self.query_one("#rag-compute", Select).value = str(self.config.get("compute_mode", "cpu"))
        if self.manager_app.manager.windows:
            choices = [("This computer - Windows OpenCode", "windows")]
        else:
            choices = [("This Linux profile", "linux")]
        target = self.query_one("#rag-target", Select)
        target.set_options(choices)
        if choices:
            target.value = choices[0][1]
        if self.manager_app.manager.windows:
            self._load_wsl_opencode_profiles()
        self._refresh_state()
        self._refresh_backups()
        self.query_one("#rag-source", Input).focus()

    @work(thread=True, exclusive=True)
    def _load_wsl_opencode_profiles(self) -> None:
        helper = Path(__file__).resolve().parent.parent / "docker" / "opencode-configure.ps1"
        result = self.manager_app.manager.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-ListTargetsJson"],
            capture=True, quiet=True,
        )
        try:
            profiles = json.loads(result.stdout).get("Profiles", []) if result.returncode == 0 else []
        except (ValueError, AttributeError):
            profiles = []
        self.app.call_from_thread(self._apply_wsl_opencode_profiles, profiles)

    def _apply_wsl_opencode_profiles(self, profiles: list[dict[str, Any]]) -> None:
        self.rag_profiles = {
            str(profile.get("Id")): profile for profile in profiles
            if profile.get("Available") and profile.get("Distro") and profile.get("Id")
        }
        self.distros = list(dict.fromkeys(str(profile.get("Distro")) for profile in self.rag_profiles.values()))
        choices = [("This computer - Windows OpenCode", "windows")] + [
            (str(profile.get("Label", profile.get("Distro"))), profile_id)
            for profile_id, profile in self.rag_profiles.items()
        ]
        target = self.query_one("#rag-target", Select)
        selected = str(target.value)
        target.set_options(choices)
        target.value = selected if any(value == selected for _, value in choices) else choices[0][1]
        if not self.rag_profiles:
            self.query_one("#rag-log", RichLog).write("No WSL OpenCode profile was detected. Install OpenCode for a Linux user, then refresh this screen.")

    def _thread_log(self, text: str) -> None:
        try:
            self.app.call_from_thread(self._append_log, str(text))
        except RuntimeError:
            pass

    def _append_log(self, text: str) -> None:
        if self.is_mounted and text.strip():
            self.output_lines.append(str(text).rstrip())
            self.query_one("#rag-log", RichLog).write(text)

    def _refresh_state(self) -> None:
        sources = self.rag.configured_sources(self.config)
        paths = self.rag.refresh_paths(self.config)
        ready = self.rag.setup_status()["image"]
        indexed = (paths["index"] / "manifest.json").is_file()
        rebuild = bool(self.config.get("rebuild_required"))
        self.query_one("#rag-status", Static).update(
            f"Docker RAG image ({str(self.config.get('compute_mode', 'cpu')).upper()}): {'ready' if ready else 'needs setup'}   ·   Index: {'rebuild required' if rebuild else ('ready' if indexed else 'not built')}\n"
            f"Sources ({len(sources)}): {'; '.join(sources) if sources else 'not selected'}"
        )
        for action in ("scan", "preview", "ingest", "rebuild", "search", "stats", "backup", "restore", "delete"):
            button = self.query_one(f"#rag-{action}", Button)
            button.disabled = not bool(sources) or self.busy
        self.query_one("#rag-connect", Button).disabled = not indexed or rebuild or self.busy
        self.query_one("#rag-disconnect", Button).disabled = self.busy
        self.query_one("#rag-setup", Button).disabled = self.busy
        self.query_one("#rag-deps", Button).disabled = self.busy
        self.query_one("#rag-set-source", Button).disabled = self.busy

    def _refresh_backups(self) -> list[Path]:
        paths = self.rag.refresh_paths(self.config)
        files = sorted(paths["reports"].glob("index-backup-*.tar.gz"), reverse=True) if paths["reports"].exists() else []
        select = self.query_one("#rag-backups", Select)
        select.set_options([(file.name, str(file)) for file in files])
        select.disabled = not files or self.busy
        self.query_one("#rag-restore", Button).disabled = not files or self.busy
        return files

    def _start_task(self, label: str, operation: Any) -> None:
        if self.busy:
            return
        self.busy = True
        self.query_one("#rag-tabs", TabbedContent).display = False
        self._refresh_state()
        self._append_log(f"\n{label}…")
        self.run_worker(lambda: self._execute_task(label, operation), thread=True, exclusive=True)

    def _execute_task(self, label: str, operation: Any) -> None:
        try:
            result = operation()
            if isinstance(result, str):
                self._thread_log(result)
            success = result is not False and (result is None or result is True or (isinstance(result, int) and result == 0) or (hasattr(result, "returncode") and result.returncode == 0) or isinstance(result, str))
            message = "Completed." if success else "Finished with an error. Review the output above."
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
        self.app.call_from_thread(self._task_finished, label, message)

    def _task_finished(self, label: str, message: str) -> None:
        self.busy = False
        self.config = self.rag.load_config()
        self.query_one("#rag-tabs", TabbedContent).display = True
        self._append_log(f"{label}: {message}")
        self._refresh_state()
        self._refresh_backups()

    def _paths(self) -> tuple[list[str], dict[str, Path]] | None:
        sources = self.rag.configured_sources(self.config)
        if not sources:
            self.notify("Choose at least one source folder first.", title="Source required", severity="warning")
            return None
        return sources, self.rag.refresh_paths(self.config)

    def _save_sources(self, sources: list[str]) -> None:
        self.config["source_dirs"] = sources
        self.config["source_dir"] = sources[0] if sources else ""
        self.rag.save_config(self.config)
        if self.config.get("rebuild_required"):
            self.notify("Folder list saved. Rebuild the index before search or OpenCode use.", title="Rebuild required", severity="warning")
        self._refresh_state()
        self._refresh_backups()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button = event.button.id
        if button in ("rag-back",):
            self.app.pop_screen()
        elif button == "rag-copy-log":
            copy_activity_log(self.app, self.output_lines, title="Local RAG log")
        elif button == "rag-refresh":
            self._refresh_state(); self._refresh_backups()
        elif button == "rag-set-source":
            raw = self.query_one("#rag-source", Input).value.strip()
            new_sources = [str(Path(item.strip().strip('"')).expanduser().resolve()) for item in raw.split(";") if item.strip()]
            if any(not Path(path).is_dir() for path in new_sources):
                self.notify("Every folder path must exist and be accessible.", title="Folder not found", severity="warning")
                return
            previous = self.rag.configured_sources(self.config)
            old_index = self.rag.refresh_paths(self.config)["index"] / "manifest.json"
            if self.rag.source_signature(previous) != self.rag.source_signature(new_sources) and (self.config.get("indexed_sources") or old_index.is_file()):
                self.app.push_screen(ConfirmActionScreen("Changing source folders requires a full index rebuild. The current index stays available until rebuilt. Save this folder list?", confirm_label="Save folders"), lambda ok: self._save_sources(new_sources) if ok else None)
            else:
                self._save_sources(new_sources)
        elif button == "rag-setup":
            mode = str(self.query_one("#rag-compute", Select).value)
            self._start_task("Dockerized RAG setup", lambda: self.rag.setup(torch_mode=mode))
        elif button == "rag-deps":
            self._start_task("Dependency check", self.rag.check_dependencies)
        elif button in ("rag-scan", "rag-preview", "rag-ingest", "rag-rebuild", "rag-search", "rag-stats"):
            selected = self._paths()
            if not selected:
                return
            sources, paths = selected
            actions = {
                "rag-scan": lambda: self.rag.pipeline("scan", source=sources, paths=paths),
                "rag-preview": lambda: self.rag.pipeline("preview", "--limit", "5", source=sources, paths=paths),
                "rag-ingest": lambda: self.rag.pipeline("ingest", source=sources, paths=paths),
                "rag-rebuild": lambda: self.app.push_screen(ConfirmActionScreen("Rebuilding replaces the current index and re-reads all selected folders. Continue?", confirm_label="Rebuild"), lambda ok: self._start_task("Rebuild index", lambda: self.rag.pipeline("ingest", "--rebuild", source=sources, paths=paths)) if ok else None),
                "rag-stats": lambda: self.rag.pipeline("stats", source=sources, paths=paths),
            }
            if button == "rag-search":
                query = self.query_one("#rag-query", Input).value.strip()
                top_k = self.query_one("#rag-top-k", Input).value.strip() or "8"
                if not query:
                    self.notify("Enter a search phrase first.", title="Search", severity="warning")
                    return
                if not top_k.isdigit() or not 1 <= int(top_k) <= 50:
                    self.notify("Top results must be between 1 and 50.", title="Search", severity="warning")
                    return
                self._start_task("Search index", lambda: self.rag.pipeline("search", "--query", query, "--top-k", top_k, source=sources, paths=paths))
            elif button == "rag-rebuild":
                actions[button]()
            else:
                action_names = {"rag-scan": "Scan files", "rag-preview": "Preview chunks", "rag-ingest": "Build or update index", "rag-stats": "Index statistics"}
                self._start_task(action_names[button], actions[button])
        elif button in ("rag-connect", "rag-disconnect"):
            target_value = str(self.query_one("#rag-target", Select).value)
            target = "wsl" if target_value.startswith("wsl:") else target_value
            profile = self.rag_profiles.get(target_value, {})
            distro = str(profile.get("Distro")) if target == "wsl" and profile.get("Distro") else None
            user = str(profile.get("User")) if target == "wsl" and profile.get("User") else None
            action = self.rag.connect_opencode if button == "rag-connect" else self.rag.disconnect_opencode
            name = "Connect OpenCode" if button == "rag-connect" else "Disconnect OpenCode"
            self._start_task(name, lambda: action(target=target, distro=distro, user=user))
        elif button == "rag-backup":
            selected = self._paths()
            if selected:
                _, paths = selected
                self._start_task("Create index backup", lambda: self._create_backup(paths))
        elif button == "rag-restore":
            selected = str(self.query_one("#rag-backups", Select).value)
            if not selected:
                return
            paths = self.rag.refresh_paths(self.config)
            self.app.push_screen(ConfirmActionScreen("Restoring replaces the current index and ingestion settings. Continue?", confirm_label="Restore"), lambda ok: self._start_task("Restore index", lambda: self._restore_backup(Path(selected), paths)) if ok else None)
        elif button == "rag-delete":
            selected = self._paths()
            if selected:
                _, paths = selected
                self.app.push_screen(ConfirmActionScreen("Permanently delete this source's built index? Your source files will stay untouched.", confirm_label="Delete index"), lambda ok: self._start_task("Delete index", lambda: shutil.rmtree(paths["index"], ignore_errors=True)) if ok else None)

    @staticmethod
    def _create_backup(paths: dict[str, Path]) -> str:
        import tarfile
        from datetime import datetime
        paths["reports"].mkdir(parents=True, exist_ok=True)
        archive = paths["reports"] / f"index-backup-{datetime.now():%Y%m%d-%H%M%S}.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            if paths["index"].exists(): tar.add(paths["index"], arcname="index")
            if paths["config"].exists(): tar.add(paths["config"], arcname="config")
        return f"Backup created: {archive}"

    @staticmethod
    def _restore_backup(archive: Path, paths: dict[str, Path]) -> str:
        import tarfile
        import tempfile
        with tarfile.open(archive, "r:gz") as tar:
            with tempfile.TemporaryDirectory() as temp_dir:
                tar.extractall(temp_dir, filter="data")
                temp = Path(temp_dir)
                for name in ("index", "config"):
                    candidate = temp / name
                    if candidate.exists():
                        shutil.rmtree(paths[name], ignore_errors=True)
                        shutil.copytree(candidate, paths[name])
        return "Restore completed."

    def action_back(self) -> None:
        self.app.pop_screen()


class ModelDownloadScreen(Screen[None]):
    """Pick a model to download or use, without suspending the dashboard."""

    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back")]
    CSS = """
    #model-page { height: 1fr; width: 100%; padding: 2 3; min-width: 0; }
    .model-card { height: 1fr; border: round #2b3445; background: #151922; padding: 2 3; min-width: 0; }
    .model-title { color: #ffffff; text-style: bold; }
    .model-note { color: #8b949e; height: auto; min-height: 1; margin-bottom: 1; }
    #model-input { width: 1fr; margin: 0; }
    #model-list { width: 1fr; height: 8; margin: 1 0 2 0; border: tall #2b3445; background: #0d1016; color: #e6edf3; }
    #model-list:focus { border: tall #7aa2f7; }
    #model-selection-note { color: #c9d1d9; height: 1; margin-top: 1; }
    #opencode-model-tip { color: #d29922; height: 1; }
    .model-actions { height: auto; }
    .model-actions { margin-top: 1; }
    .model-actions Button { width: auto; min-width: 14; height: 3; padding: 0 2; margin: 0 1 1 0; }
    #model-page-nav { height: 4; }
    #model-page-nav Button { height: 4; min-width: 12; padding: 0 2; margin: 0 1 0 0; }
    #model-page-state { width: 1fr; text-align: center; }
    """

    def __init__(self, manager_app: ManagerTui, *, purpose: str = "add") -> None:
        super().__init__()
        self.manager_app = manager_app
        self.purpose = purpose
        service_state = manager_app._service_label.lower()
        self.service_running = "running" in service_state or "starting" in service_state
        self.model_page = 0
        self.model_page_size = 5
        self.model_option_count = 0

    def _model_options(self) -> list[tuple[str, str]]:
        options: list[tuple[str, str]] = []
        for label, model, estimate in self.manager_app.manager.suggestions:
            cached = self.manager_app.manager.model_cache_info(model)
            status = f"downloaded · {self.manager_app.manager.format_size(cached['size'])}" if cached["cached"] else f"download · about {self.manager_app.manager.format_size(estimate)}"
            options.append((f"{label}  |  {status}", model))
        root = Path(__file__).resolve().parent.parent
        for path in self.manager_app.manager.local_models():
            options.append((f"Local GGUF  |  {path.relative_to(root).as_posix()}", "local:" + path.relative_to(root).as_posix()))
        self.model_option_count = len(options)
        start = self.model_page * self.model_page_size
        return options[start:start + self.model_page_size]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="model-page"):
            with Vertical(classes="model-card"):
                yield Static("STEP 2 - CHOOSE MODEL" if self.purpose == "start" else "CHOOSE A MODEL", classes="model-title")
                yield Static(
                    "Select a suggestion to fill the field only. Then choose Download and switch model to fetch it and restart llama.cpp."
                    if self.purpose == "start" and self.service_running else
                    "Select a suggestion to fill the field only. Then choose Download and start service to fetch it and start llama.cpp."
                    if self.purpose == "start" else
                    "Select a suggestion to fill the field only. Choose Download to begin fetching it.",
                    classes="model-note",
                )
                yield Static("SUGGESTED MODELS", classes="model-title")
                try:
                    free_gb = shutil.disk_usage(Path(__file__).resolve().parent.parent).free / (1024 ** 3)
                    yield Static(f"Free space on project drive: {free_gb:.1f} GB. Compare this with each listed download size; leave extra space for image/cache data.", classes="model-note")
                except OSError:
                    yield Static("Check that the project drive has enough free space for the selected model and Docker image.", classes="model-note")
                yield SelectionList(*self._model_options(), id="model-list")
                with Horizontal(id="model-page-nav"):
                    yield Button("Previous", id="model-previous", disabled=True)
                    yield Static("Page 1", id="model-page-state")
                    yield Button("Next", id="model-next")
                yield Static("MODEL REPOSITORY - selecting a suggestion fills this field; it does not start a download.", classes="model-note")
                yield Input(placeholder="owner/repository:Q4_K_M", id="model-input")
                yield Static("Selecting a suggestion fills the field only. Press Download to begin, or choose Download and switch model to restart the running service." if self.service_running else "Selecting a suggestion fills the field only. Press Download to begin, or Download and start service on this setup screen.", id="model-selection-note")
                yield Static("For OpenCode tool use, choose a capable instruction model.", id="opencode-model-tip")
                with Horizontal(classes="model-actions"):
                    yield Button("Download and switch model" if self.purpose == "start" and self.service_running else "Download and start service" if self.purpose == "start" else "Download", id="download", variant="primary")
                    yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self._update_model_pager()
        self.query_one("#model-input", Input).focus()

    def _update_model_pager(self) -> None:
        pages = max(1, (self.model_option_count + self.model_page_size - 1) // self.model_page_size)
        self.query_one("#model-page-state", Static).update(f"Page {self.model_page + 1} of {pages}")
        self.query_one("#model-previous", Button).disabled = self.model_page == 0
        self.query_one("#model-next", Button).disabled = self.model_page + 1 >= pages

    def on_selection_list_selected_changed(self, event: SelectionList.SelectedChanged) -> None:
        if event.selection_list.id != "model-list":
            return
        selected = event.selection_list.selected
        value = str(selected[0]) if selected else ""
        if not value:
            return
        if value.startswith("local:"):
            self.query_one("#model-input", Input).value = ""
            self.query_one("#model-selection-note", Static).update("This local GGUF is already on disk. Selecting it fills the choice only; press the action button to use it.")
        else:
            self.query_one("#model-input", Input).value = value
            self.query_one("#model-selection-note", Static).update("Selecting a suggestion fills the field only. Press Download to begin, or choose Download and switch model to restart the running service." if self.service_running else "Selecting a suggestion fills the field only. Press Download to begin, or Download and start service on this setup screen.")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id in ("model-previous", "model-next"):
            pages = max(1, (self.model_option_count + self.model_page_size - 1) // self.model_page_size)
            self.model_page = max(0, min(pages - 1, self.model_page + (1 if event.button.id == "model-next" else -1)))
            choices = self._model_options()
            selection = self.query_one("#model-list", SelectionList)
            selection.clear_options()
            selection.add_options(choices)
            self._update_model_pager()
        elif event.button.id == "download":
            selected = self.query_one("#model-list", SelectionList).selected
            entered = self.query_one("#model-input", Input).value.strip()
            choice = ""
            if entered:
                choice = entered
            elif selected:
                choice = str(selected[0])
            if choice and (choice.startswith("local:") or self.purpose == "start") and not self.manager_app._require_selected_image():
                return
            if choice.startswith("local:"):
                if self.manager_app.manager.router_enabled(self.manager_app.manager.env()):
                    self.app.pop_screen()
                    self.manager_app.call_after_refresh(lambda: self.manager_app._run_flow("start", self.manager_app.manager.start_service))
                    return
                self.manager_app.use_local_model(choice.removeprefix("local:"))
                self.app.pop_screen()
                flow = "switch_model" if self.service_running else "start"
                self.manager_app.call_after_refresh(lambda: self.manager_app._run_flow(flow, lambda: self.manager_app.manager.start_service(force=True)))
                return
            if not choice:
                self.notify("Pick a model from the list or type a repository.", title="No model chosen", severity="warning")
                return
            if self.purpose == "start":
                info = self.manager_app.manager.model_cache_info(choice)
                if info.get("cached"):
                    if self.manager_app.manager.router_enabled(self.manager_app.manager.env()):
                        self.app.pop_screen()
                        self.manager_app.call_after_refresh(lambda: self.manager_app._run_flow("start", self.manager_app.manager.start_service))
                        return
                    # Already downloaded: select it and start the service now.
                    self.manager_app.manager.set_env({"LLAMA_MODEL": choice, "LLAMA_ROUTER_MODE": "false", "LLAMA_ARG_HF_FILE": ""})
                    self.app.pop_screen()
                    flow = "switch_model" if self.service_running else "start"
                    self.manager_app.call_after_refresh(lambda: self.manager_app._run_flow(flow, lambda: self.manager_app.manager.start_service(force=True)))
                    return
                self.app.pop_screen()
                # Not on disk: close the chooser, then show the live download screen.
                self.manager_app.begin_model_download(choice, start_when_ready=True)
                return
            self.manager_app.begin_model_download(choice)

    def action_back(self) -> None:
        self.app.pop_screen()


class ModelDownloadsScreen(Screen[None]):
    """Show background and queued model jobs and allow pause or queue removal."""

    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back"), Binding("r", "refresh_jobs", "Refresh")]
    CSS = """
    #downloads-page { height: 1fr; width: 100%; padding: 2 3; min-width: 0; }
    .download-card { height: 1fr; padding: 0 1; }
    .download-title { color: #ffffff; text-style: bold; }
    .download-note { color: #a8b2c0; height: auto; }
    .download-label { color: #d3dae5; text-style: bold; height: auto; padding: 1 0 0 0; }
    #download-list { height: 1; color: #e6edf3; margin-bottom: 1; }
    #download-progress { height: 2; color: #58a6ff; margin-bottom: 1; }
    #job-list { height: 8; margin: 1 0; }
    #job-page-nav { height: 4; }
    #job-page-nav Button { height: 4; min-width: 12; padding: 0 2; margin: 0 1 0 0; }
    #job-page-state { width: 1fr; text-align: center; }
    #download-actions-grid, #download-cleanup-grid { grid-size: 2; grid-rows: 4; grid-gutter: 0 1; height: auto; }
    #download-actions-grid Button, #download-cleanup-grid Button { width: 1fr; height: 4; padding: 0 2; margin: 0 1 0 0; }
    #download-tabs { height: 1fr; }
    #download-tabs > TabPane { padding: 0; }
    .download-actions { height: auto; }
    .download-actions Button { width: auto; min-width: 10; height: 4; padding: 0 2; margin: 0 1 1 0; }
    """

    def __init__(self, manager_app: ManagerTui) -> None:
        super().__init__()
        self.manager_app = manager_app
        self.job_page = 0
        self.job_page_size = 5
        self.job_count = 0

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="downloads-page"):
            yield Static("Downloads", classes="download-title")
            with TabbedContent(initial="download-list-tab", id="download-tabs"):
                with TabPane("Manage", id="download-list-tab"):
                    yield Static("Loading download status…", id="download-list")
                    yield Static("", id="download-progress")
                    yield SelectionList(*self._job_options(), id="job-list")
                    with Horizontal(id="job-page-nav"):
                        yield Button("Previous", id="job-previous", disabled=True)
                        yield Static("Page 1", id="job-page-state")
                        yield Button("Next", id="job-next")
                    with Grid(id="download-actions-grid"):
                        yield Button("Pause selected", id="pause", disabled=True)
                        yield Button("Resume selected", id="resume", disabled=True, variant="primary")
                        yield Button("Remove selected · keep files", id="remove-selected")
                        yield Button("Delete selected files", id="delete-selected", variant="error")
                    with Horizontal(classes="download-actions"):
                        yield Button("Refresh", id="refresh")
                with TabPane("Clear data", id="download-clear-tab"):
                    yield Static("Clear downloads", classes="download-title")
                    yield Static("These actions affect tool-downloaded files only. Your own files under models/manual are never touched.", classes="download-note")
                    with Grid(id="download-cleanup-grid"):
                        yield Button("Stop and clear all", id="stop-all", variant="error")
                        yield Button("Remove downloaded files", id="clear-files", variant="error")
                        yield Button("Clear history only", id="clear-history")
            with Horizontal(classes="download-actions"):
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.refresh_jobs()
        self.manager_app.sync_router_downloads()
        self.set_interval(5, self._refresh_live_status)

    def _refresh_live_status(self) -> None:
        self.manager_app.sync_router_downloads()
        self.refresh_jobs()

    def _job_options(self) -> list[tuple[str, str]]:
        options: list[tuple[str, str]] = []
        for job in reversed(self.manager_app.download_jobs):
            state = str(job.get("state", "Unknown"))
            model = str(job.get("model", "Unknown model"))
            percent = job.get("percent")
            if state == "Complete":
                percent = 100
            pct = f"  [{int(percent)}%]" if percent is not None else ""
            options.append((f"{state:12}  {model}{pct}", str(job.get("id"))))
        self.job_count = len(options)
        start = self.job_page * self.job_page_size
        return options[start:start + self.job_page_size]

    def refresh_jobs(self) -> None:
        jobs = self.manager_app.download_jobs
        active_jobs = self.manager_app._active_downloads()
        active = len(active_jobs)
        self.query_one("#download-list", Static).update(f"{active} active  ·  {len(jobs)} total download(s)")
        progress = self.query_one("#download-progress", Static)
        if active_jobs:
            job = active_jobs[0]
            name = escape(str(job.get("model", "Model")))
            state = str(job.get("state", "Preparing"))
            done = int(job.get("done") or 0)
            total = int(job.get("total") or 0)
            percent_value = job.get("percent")
            if total:
                percent = max(0, min(100, int(percent_value if percent_value is not None else done * 100 / total)))
                filled = round(percent / 10)
                bar = "█" * filled + "░" * (10 - filled)
                size = f"{self.manager_app.manager.format_size(done)} / {self.manager_app.manager.format_size(total)}"
                speed = job.get("speed_bps")
                speed_text = f" · {self.manager_app.manager.format_size(int(speed))}/s" if speed else ""
                detail = f"{bar} {percent}% · {size}{speed_text}"
            else:
                detail = str(job.get("message") or "Preparing download")
            progress.update(f"{escape(state)} · {name}\n{escape(detail)}")
        elif jobs:
            latest = jobs[-1]
            state = str(latest.get("state", "Unknown"))
            message = str(latest.get("message") or "")
            if state == "Complete":
                detail = "Download complete. Model is ready."
            elif state in ("Failed", "Cancelled"):
                detail = message or "Open the selected download below for details."
            elif state == "Queued":
                detail = "Waiting for the active download to finish."
            else:
                detail = message or "No active download."
            progress.update(f"Latest: {escape(state)} · {escape(str(latest.get('model', 'Unknown model')))}\n{escape(detail)}")
        else:
            progress.update("No active downloads. Choose a model to begin.")
        select = self.query_one("#job-list", SelectionList)
        select.clear_options()
        self._job_options()
        pages = max(1, (self.job_count + self.job_page_size - 1) // self.job_page_size)
        self.job_page = min(self.job_page, pages - 1)
        select.add_options(self._job_options())
        self.query_one("#job-page-state", Static).update(f"Page {self.job_page + 1} of {pages}")
        self.query_one("#job-previous", Button).disabled = self.job_page == 0
        self.query_one("#job-next", Button).disabled = self.job_page + 1 >= pages
        self._update_controls(select.selected)

    def on_selection_list_selected_changed(self, event: SelectionList.SelectedChanged) -> None:
        if event.selection_list.id == "job-list":
            self._update_controls(event.selection_list.selected)

    def _update_controls(self, selected: list[str]) -> None:
        jobs = self.manager_app.download_jobs
        states = [next((j["state"] for j in jobs if str(j.get("id")) == sid), "") for sid in selected]
        can_pause = any(s == "Downloading" for s in states)
        can_resume = any(s in ("Paused", "Failed") for s in states)
        can_remove = any(s == "Queued" for s in states)
        self.query_one("#pause", Button).disabled = not (selected and can_pause)
        self.query_one("#resume", Button).disabled = not (selected and can_resume)
        self.query_one("#remove-selected", Button).disabled = not selected
        self.query_one("#delete-selected", Button).disabled = not selected

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id in ("job-previous", "job-next"):
            pages = max(1, (self.job_count + self.job_page_size - 1) // self.job_page_size)
            self.job_page = max(0, min(pages - 1, self.job_page + (1 if event.button.id == "job-next" else -1)))
            self.refresh_jobs()
        elif event.button.id == "refresh":
            self.refresh_jobs()
            self.manager_app.sync_router_downloads()
        elif event.button.id in ("pause", "resume", "remove-selected", "delete-selected"):
            selected = self.query_one("#job-list", SelectionList).selected
            ids = [str(s) for s in selected]
            if event.button.id == "pause":
                for job_id in ids:
                    self.manager_app.pause_model_download(job_id)
            elif event.button.id == "resume":
                for job_id in ids:
                    self.manager_app.resume_model_download(job_id)
            elif event.button.id == "remove-selected":
                for job_id in ids:
                    self.manager_app.cancel_queued_download(job_id)
                self.notify(f"Removed {len(ids)} download(s).", title="Downloads", timeout=5)
            else:
                self.manager_app.delete_download_jobs(ids)
            self.refresh_jobs()
        elif event.button.id == "clear-files":
            self.app.push_screen(ConfirmClearDownloadsScreen("files"), self._clear_confirmed)
        elif event.button.id == "clear-history":
            self.app.push_screen(ConfirmClearDownloadsScreen("history"), self._clear_confirmed)
        elif event.button.id == "stop-all":
            self.app.push_screen(ConfirmClearDownloadsScreen("all"), self._clear_confirmed)

    def _clear_confirmed(self, choice: str | None) -> None:
        if not choice:
            return
        if choice == "all":
            self.manager_app.stop_all_downloads()
        elif choice == "files":
            self.manager_app.clear_all_model_downloads()
        else:
            self.manager_app.clear_download_history()
        self.refresh_jobs()
        self.manager_app.refresh_status()

    def action_refresh_jobs(self) -> None:
        self.refresh_jobs()

    def action_back(self) -> None:
        self.app.pop_screen()


class ConnectionDetailsScreen(Screen[None]):
    """Keep service endpoints and access guidance visible until the user leaves."""

    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back"), Binding("r", "refresh", "Refresh")]
    CSS = """
    #connection-page { height: 1fr; width: 100%; padding: 2 3; min-width: 0; }
    .connection-card { height: auto; border: round #2b3445; background: #151922; padding: 2 3; margin: 0 0 2 0; }
    .connection-title { color: #ffffff; text-style: bold; }
    .connection-note { color: #a8b2c0; height: 1; }
    #connection-status { height: 1; text-style: bold; }
    #connection-info { height: 8; color: #eef1f6; padding: 1 2; border: round #2b3445; background: #151922; }
    #connection-logs { height: 8; color: #c6cdd9; padding: 1 2; border: round #2b3445; background: #151922; }
    .connection-actions { height: auto; }
    .connection-actions Button { width: auto; min-width: 10; height: 4; padding: 0 2; margin: 0 1 1 0; }
    """

    def __init__(self, manager: Any) -> None:
        super().__init__()
        self.manager = manager

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="connection-page"):
            with Vertical(classes="connection-card"):
                yield Static("Connection details", classes="connection-title")
                yield Static("These addresses stay visible while you use this screen.", classes="connection-note")
                yield Static("Checking service...", id="connection-status")
                yield Static("Loading connection information...", id="connection-info")
            with Vertical(classes="connection-card"):
                yield Static("RECENT SERVICE OUTPUT", classes="connection-title")
                yield Static("No recent service output.", id="connection-logs")
            with Horizontal(classes="connection-actions"):
                yield Button("Refresh", id="refresh")
                yield Button("Back to dashboard", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#back", Button).focus()
        self.refresh_details()

    @work(thread=True, exclusive=True)
    def refresh_details(self) -> None:
        manager = self.manager
        lines: list[str] = []
        logs = ""
        if manager.docker("info", quiet=True).returncode:
            status, color = "Docker is not running", "#d29922"
            lines.extend(("Start Docker Desktop or Docker Engine, then select Refresh.", "The llama.cpp service addresses will appear here when Docker is available."))
        else:
            container = manager.inspect()
            if not container:
                if manager.installed_images():
                    status, color = "Service is stopped", "#d29922"
                    port = manager.configured_container_port()
                    lines.extend((f"Address when started: http://localhost:{port}", f"API: http://localhost:{port}/v1", f"Model list: http://localhost:{port}/v1/models", "Choose Start service on the dashboard to launch it."))
                else:
                    status, color = "llama.cpp is not installed", "#d29922"
                    lines.append("Install llama.cpp from the dashboard before connecting a client.")
            else:
                state = container.get("State", {})
                status, _ = manager.container_status(state)
                status = status.replace("RUNNING and healthy", "Running and healthy").replace("RUNNING (health check failed)", "Running with a health issue").replace("RUNNING", "Running").replace("STOPPED", "Stopped").replace("NOT STARTED", "Not started").replace("FAILED", "Failed")
                color = "#3fb950" if state.get("Running") and (state.get("Health") or {}).get("Status") in ("healthy", "not available") else "#d29922"
                port = manager.container_port(container)
                if state.get("Running") and port:
                    lines.extend((f"Chat interface: http://localhost:{port}/", f"Service address: http://localhost:{port}", f"OpenAI-compatible API: http://localhost:{port}/v1", f"Available models: http://localhost:{port}/v1/models", "Windows clients can use localhost. WSL clients using NAT may need the Windows host IP; mirrored networking can use localhost."))
                elif state.get("Running"):
                    lines.extend(("No host port is published for container port 8080.", "Restart the service from the dashboard to publish an address."))
                else:
                    port = manager.configured_container_port(container)
                    lines.extend((f"Address when started: http://localhost:{port}", f"API when started: http://localhost:{port}/v1", "Choose Start service on the dashboard to launch it."))
                    if state.get("ExitCode") not in (None, 0) or (state.get("Status") or "").lower() == "dead":
                        logs = manager.docker("logs", "--tail=30", "llama-cpp", quiet=True).stdout.strip()
        info = "\n".join(escape(line) for line in lines)
        try:
            self.app.call_from_thread(self._apply_details, status, color, info, logs)
        except (RuntimeError, AttributeError):
            pass

    def _apply_details(self, status: str, color: str, info: str, logs: str) -> None:
        if not self.is_mounted:
            return
        widget = self.query_one("#connection-status", Static)
        widget.update(escape(status))
        widget.styles.color = color
        self.query_one("#connection-info", Static).update(info)
        log_widget = self.query_one("#connection-logs", Static)
        log_widget.update(escape(logs) if logs else "No recent service output.")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "refresh":
            self.query_one("#connection-status", Static).update("Refreshing service status...")
            self.refresh_details()

    def action_refresh(self) -> None:
        self.refresh_details()

    def action_back(self) -> None:
        self.app.pop_screen()


class ModelLibraryScreen(Screen[None]):
    """List model files with clear ownership labels and safe deletion controls."""

    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back"), Binding("r", "refresh", "Refresh")]
    CSS = """
    #library-page { height: 1fr; width: 100%; padding: 2 3; min-width: 0; }
    .library-card { height: 1fr; border: round #2b3445; background: #151922; padding: 2 3; min-width: 0; }
    .library-title { color: #ffffff; text-style: bold; }
    .library-note { color: #a8b2c0; height: 1; }
    .library-section { color: #d3dae5; text-style: bold; height: 1; }
    #library-list { height: 2; color: #eef1f6; padding: 0 1; border: round #2b3039; background: #151923; }
    #library-selected { height: 3; color: #eef1f6; padding: 0 1; border: round #2b3039; background: #151923; }
    #library-state { height: 1; color: #d29922; }
    #library-model-select { width: 1fr; height: 8; margin: 1 0; }
    #library-page-nav { height: 4; }
    #library-page-nav Button { height: 4; min-width: 12; margin: 0 1 0 0; padding: 0 2; }
    #library-page-state { width: 1fr; text-align: center; }
    .library-actions { height: auto; margin-top: 1; }
    .library-actions Button { width: auto; min-width: 10; height: 4; padding: 0 2; margin: 0 1 1 0; }
    """

    def __init__(self, manager_app: ManagerTui) -> None:
        super().__init__()
        self.manager_app = manager_app
        self.entries: list[dict[str, Any]] = []
        self.entry_page = 0
        self.entry_page_size = 5
        self._selected = ""
        self._busy = False
        self._service_running = False

    @property
    def manager_root(self) -> Path:
        return Path(__file__).resolve().parent.parent

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="library-page"):
            with Vertical(classes="library-card"):
                yield Static("Model library", classes="library-title")
                yield Static("Tool downloads are under models/downloaded; your GGUFs are under models/manual. Repository entries include every cached variant.", classes="library-note")
                yield Static("Found model files", classes="library-section")
                yield Static("Scanning model folders...", id="library-list")
                yield Static("", id="library-state")
                yield Static("MODEL TO DELETE  ·  Choose an item", classes="library-section")
                yield Select([], prompt="Select a model file", id="library-model-select", disabled=True)
                with Horizontal(id="library-page-nav"):
                    yield Button("Previous", id="library-previous", disabled=True)
                    yield Static("Page 1", id="library-page-state")
                    yield Button("Next", id="library-next")
                yield Static("Select a model to see its location and size.", id="library-selected")
                with Horizontal(classes="library-actions"):
                    yield Button("Delete selected model files", id="delete", variant="error", disabled=True)
                    yield Button("Refresh", id="refresh")
                    yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.load_entries()

    @work(thread=True, exclusive=True)
    def load_entries(self) -> None:
        root = self.manager_root
        entries: list[dict[str, Any]] = []
        seen: set[str] = set()

        def add_directory(path: Path, category: str, display: str, allowed_root: Path) -> None:
            if not path.is_dir() or path.is_symlink():
                return
            names: set[str] = set()
            size = 0
            seen_files: set[tuple[int, int] | str] = set()
            try:
                for file in path.rglob("*"):
                    is_gguf = file.suffix.lower() == ".gguf"
                    if is_gguf:
                        names.add(file.name)
                    if not file.is_file():
                        continue
                    is_symlink = file.is_symlink()
                    try:
                        stat = file.stat()
                    except OSError:
                        continue
                    identity: tuple[int, int] | str = (stat.st_dev, stat.st_ino) if stat.st_ino else str(file.resolve())
                    if not is_symlink and identity not in seen_files:
                        seen_files.add(identity)
                        size += stat.st_size
            except OSError:
                pass
            if not size and not names:
                return
            key = str(path.resolve())
            if key in seen:
                return
            seen.add(key)
            shown_names = sorted(names, key=str.lower)
            variant_text = ", ".join(shown_names[:4]) + (f", +{len(shown_names) - 4} more" if len(shown_names) > 4 else "")
            entries.append({"id": key, "category": category, "name": display, "path": path, "allowed_root": allowed_root, "size": size, "details": variant_text or "Partial download data", "delete_scope": "This removes the entire repository cache, including every GGUF variant and partial download listed here."})

        for parent, kind in (
            (root / "models" / "downloaded" / "huggingface" / "hub", "Tool download"),
            (root / "cache" / "huggingface" / "hub", "Tool download · legacy cache"),
        ):
            if parent.is_dir():
                for path in parent.glob("models--*"):
                    display = path.name.removeprefix("models--").replace("--", "/")
                    add_directory(path, kind, display, parent)

        for parent, kind in (
            (root / "models" / "downloaded" / "llama.cpp", "Tool download"),
            (root / "cache" / "llama.cpp", "Tool download · legacy cache"),
        ):
            if not parent.is_dir():
                continue
            # llama.cpp caches Hugging Face downloads in the hub layout
            # (models--user--repo/.../snapshots/<commit>/file.gguf) under
            # LLAMA_CACHE; group these whole cache folders like the
            # huggingface/hub listing above. Standalone .gguf files stored
            # directly in the cache folder are listed individually.
            hub_folders = sorted(parent.glob("models--*"))
            standalone = sorted(parent.glob("*.gguf"))
            if hub_folders:
                for folder in hub_folders:
                    if not folder.is_dir() or folder.is_symlink():
                        continue
                    add_directory(folder, kind, folder.name.removeprefix("models--").replace("--", "/"), parent)
            for path in standalone:
                if path.is_file() and not path.is_symlink():
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    key = str(path.resolve())
                    if key not in seen:
                        seen.add(key)
                        entries.append({"id": key, "category": kind, "name": path.name, "path": path, "allowed_root": parent, "size": stat.st_size, "details": path.name, "delete_scope": "This removes only this downloaded GGUF file."})

        manual_root = root / "models" / "manual"
        if manual_root.is_dir():
            for path in manual_root.rglob("*.gguf"):
                if path.is_file() and not path.is_symlink():
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    key = str(path.resolve())
                    if key not in seen:
                        seen.add(key)
                        entries.append({"id": key, "category": "Added manually", "name": path.relative_to(manual_root).as_posix(), "path": path, "allowed_root": manual_root, "size": stat.st_size, "details": path.name, "delete_scope": "This removes only this manually added GGUF file."})
        entries.sort(key=lambda item: (item["category"].lower(), item["name"].lower()))
        state = self.manager_app.manager.inspect()
        running = bool((state or {}).get("State", {}).get("Running"))
        try:
            self.app.call_from_thread(self._apply_entries, entries, running)
        except (RuntimeError, AttributeError):
            pass

    def _apply_entries(self, entries: list[dict[str, Any]], running: bool) -> None:
        if not self.is_mounted:
            return
        self.entries = entries
        self._service_running = running
        self.query_one("#library-state", Static).update("Stop llama.cpp before deleting model files. Your models will remain installed." if running else "Deleting any item permanently removes only its shown model files.")
        tool = [item for item in entries if item["category"].startswith("Tool download")]
        manual = [item for item in entries if item["category"] == "Added manually"]
        self.query_one("#library-list", Static).update(f"[bold #3fb950]Downloaded by tool: {len(tool)}[/]   [bold #7aa2f7]Added manually: {len(manual)}[/]   Total: {len(entries)}")
        choices = [(f"{item['category']}  |  {item['name']}  |  {self.manager_app.manager.format_size(item['size'])}", item["id"]) for item in entries]
        select = self.query_one("#library-model-select", Select)
        pages = max(1, (len(choices) + self.entry_page_size - 1) // self.entry_page_size)
        self.entry_page = min(self.entry_page, pages - 1)
        start = self.entry_page * self.entry_page_size
        page_choices = choices[start:start + self.entry_page_size]
        select.set_options(page_choices)
        self.query_one("#library-page-state", Static).update(f"Page {self.entry_page + 1} of {pages}")
        self.query_one("#library-previous", Button).disabled = self.entry_page == 0
        self.query_one("#library-next", Button).disabled = self.entry_page + 1 >= pages
        select.disabled = not choices or self._busy
        if page_choices:
            valid = [value for _label, value in page_choices]
            if self._selected not in valid:
                self._selected = valid[0]
            select.value = self._selected
            self._show_selected()
        else:
            self._selected = ""
            self.query_one("#library-selected", Static).update("No model files are available to manage.")
        self._update_delete_button()

    def _show_selected(self) -> None:
        entry = next((item for item in self.entries if item["id"] == self._selected), None)
        if not entry:
            return
        category = entry["category"]
        location = entry["path"].relative_to(self.manager_root).as_posix()
        text = f"{escape(category)} · {self.manager_app.manager.format_size(entry['size'])}\n{escape(entry['name'])}\n{escape(location)}\n{escape(entry['details'])}"
        self.query_one("#library-selected", Static).update(text)

    def _update_delete_button(self) -> None:
        self.query_one("#delete", Button).disabled = self._busy or self._service_running or not self._selected

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "library-model-select" and event.value != Select.BLANK:
            self._selected = str(event.value)
            self._show_selected()
            self._update_delete_button()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "refresh":
            self.query_one("#library-list", Static).update("Scanning model folders...")
            self.load_entries()
        elif event.button.id in ("library-previous", "library-next"):
            self.entry_page = max(0, self.entry_page + (-1 if event.button.id == "library-previous" else 1))
            self._apply_entries(self.entries, self._service_running)
        elif event.button.id == "delete" and not self._busy:
            entry = next((item for item in self.entries if item["id"] == self._selected), None)
            if entry and not self._service_running:
                self.app.push_screen(DeleteModelScreen(entry), self._delete_confirmed)

    def _delete_confirmed(self, confirmed: bool | None) -> None:
        if confirmed:
            entry = next((item for item in self.entries if item["id"] == self._selected), None)
            if entry:
                self._delete_entry(entry)

    @work(thread=True, exclusive=True)
    def _delete_entry(self, entry: dict[str, Any]) -> None:
        self._busy = True
        try:
            self.app.call_from_thread(self._set_delete_busy, True)
        except (RuntimeError, AttributeError):
            pass
        try:
            container = self.manager_app.manager.inspect()
            if (container or {}).get("State", {}).get("Running"):
                raise RuntimeError("Stop llama.cpp before deleting model files.")
            target = Path(entry["path"])
            allowed_path = Path(entry["allowed_root"])
            if allowed_path.is_symlink():
                raise RuntimeError("The model folder is a symbolic link. Nothing was deleted.")
            allowed = allowed_path.resolve()
            resolved = target.resolve()
            workspace = self.manager_root.resolve()
            if target.is_symlink() or not resolved.is_relative_to(allowed) or not resolved.is_relative_to(workspace) or not target.exists():
                raise RuntimeError("The selected path is outside its expected model folder. Nothing was deleted.")
            if entry["category"] == "Added manually" and target.is_file():
                manual_root = (self.manager_root / "models" / "manual").resolve()
                if not resolved.is_relative_to(manual_root):
                    raise RuntimeError("Refusing to delete a manual model outside models/manual.")
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
            message = f"Deleted {entry['name']} ({self.manager_app.manager.format_size(entry['size'])})."
        except (OSError, RuntimeError) as exc:
            message = str(exc)
        try:
            self.app.call_from_thread(self._delete_finished, message)
        except (RuntimeError, AttributeError):
            pass

    def _set_delete_busy(self, busy: bool) -> None:
        self._busy = busy
        self.query_one("#delete", Button).disabled = busy or self._service_running or not self._selected

    def _delete_finished(self, message: str) -> None:
        if not self.is_mounted:
            return
        self._set_delete_busy(False)
        self.notify(message, title="Model library", severity="information" if message.startswith("Deleted ") else "error", timeout=6)
        self.load_entries()

    def action_refresh(self) -> None:
        self.query_one("#library-list", Static).update("Scanning model folders...")
        self.load_entries()

    def action_back(self) -> None:
        self.app.pop_screen()


class DeleteModelScreen(ModalScreen[bool]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    CSS = """
    ModalScreen { align: center middle; background: #000000 70%; }
    #delete-model-box { width: 74; max-width: 92%; height: auto; border: round #6c86ad; background: #1d222b; padding: 1 2; }
    #delete-model-box Static { height: auto; padding: 0 0 1 0; }
    #delete-model-actions { height: auto; align-horizontal: right; }
    #delete-model-actions Button { width: auto; min-width: 10; height: 3; padding: 0 2; margin-left: 1; }
    .delete-model-title { color: #ffffff; text-style: bold; }
    .delete-model-note { color: #c6cdd9; }
    """

    def __init__(self, entry: dict[str, Any]) -> None:
        super().__init__()
        self.entry = entry

    def compose(self) -> ComposeResult:
        with Vertical(id="delete-model-box"):
            yield Static("Delete model files?", classes="delete-model-title")
            yield Static(f"{escape(self.entry['category'])}\n{escape(self.entry['name'])}\n{self.entry['size'] / 1024**3:.2f} GB\n{escape(str(self.entry['path']))}", classes="delete-model-note")
            yield Static(self.entry.get("delete_scope", "This permanently removes the selected model files."), classes="delete-model-note")
            with Horizontal(id="delete-model-actions"):
                yield Button("Cancel", id="cancel")
                yield Button("Delete files", id="confirm-delete", variant="error")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm-delete")

    def action_cancel(self) -> None:
        self.dismiss(False)


class CachedModelScreen(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    CSS = """
    ModalScreen { align: center middle; background: #000000 70%; }
    #cached-box { width: 68; max-width: 92%; height: auto; border: round #6c86ad; background: #1d222b; padding: 1 2; }
    #cached-box Static { height: auto; padding: 0 0 1 0; }
    #cached-actions { height: auto; align-horizontal: right; }
    #cached-actions Button { width: auto; min-width: 10; height: 3; padding: 0 2; margin-left: 1; }
    .cache-heading { color: #ffffff; text-style: bold; }
    .cache-note { color: #c6cdd9; }
    """

    def __init__(self, model: str, info: dict[str, Any]) -> None:
        super().__init__()
        self.model = model
        self.info = info

    def compose(self) -> ComposeResult:
        with Vertical(id="cached-box"):
            yield Static("This model is already downloaded", classes="cache-heading")
            yield Static(self.model, classes="cache-note")
            yield Static(f"Found {len(self.info['files'])} model file(s), {self.info['size'] / 1024**3:.2f} GB under models/downloaded or the legacy cache.", classes="cache-note")
            yield Static("Use the existing files, or delete this exact model variant and download it again? Using an existing model can still fetch a missing projector file. Replacement deletes this cached copy first.", classes="cache-note")
            with Horizontal(id="cached-actions"):
                yield Button("Cancel", id="cancel")
                yield Button("Use existing", id="use", variant="primary")
                yield Button("Replace and download", id="replace", variant="error")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss({"use": "use", "replace": "replace"}.get(event.button.id))

    def action_cancel(self) -> None:
        self.dismiss(None)


class DownloadModeScreen(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    CSS = CachedModelScreen.CSS

    def __init__(self, model: str) -> None:
        super().__init__()
        self.model = model

    def compose(self) -> ComposeResult:
        active = bool(self.app._active_downloads())
        with Vertical(id="cached-box"):
            yield Static("Download model", classes="cache-heading")
            yield Static(self.model, classes="cache-note")
            yield Static("Background downloads need llama.cpp router mode. The manager may briefly restart a single-model service to enable it. Existing model files are kept under models/downloaded.", classes="cache-note")
            with Horizontal(id="cached-actions"):
                yield Button("Cancel", id="cancel")
                yield Button("Start in parallel", id="parallel", variant="primary")
                yield Button("Queue after active downloads", id="queue", disabled=not active)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss({"parallel": "parallel", "queue": "queue"}.get(event.button.id))

    def action_cancel(self) -> None:
        self.dismiss(None)


class WebSearchScreen(Screen[None]):
    """Manage SearXNG and per-profile OpenCode setup without leaving the TUI."""

    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "back", "Back"), Binding("r", "refresh_status", "Refresh")]
    CSS = """
    #web-search-page { height: 1fr; width: 100%; padding: 2 3; min-width: 0; }
    .web-card { height: auto; border: round #2b3445; background: #151922; padding: 2 3; margin: 0 0 2 0; min-width: 0; }
    .web-title { color: #ffffff; text-style: bold; }
    .web-muted { color: #a8b2c0; }
    .web-select-hint { height: 1; color: #d3dae5; text-style: bold; }
    #profile-select { width: 1fr; height: 3; margin: 0; }
    #profile-note { height: auto; color: #a8b2c0; padding: 0; }
    .web-actions { height: auto; }
    .web-actions Button { width: auto; min-width: 10; height: 4; padding: 0 2; margin: 0 1 1 0; }
    #back { margin: 1 0; height: 4; min-width: 18; padding: 0 2; }
    #web-log { height: 8; min-height: 8; border: round #2b3445; background: #0d1016; margin: 1 0 2 0; }
    ModalScreen { align: center middle; background: #000000 70%; }
    #confirm-box { width: 64; max-width: 90%; height: auto; border: round #6c86ad; background: #1d222b; padding: 1 1; }
    #confirm-box Static { height: auto; padding: 0 0 1 0; }
    #confirm-buttons { height: auto; align-horizontal: right; }
    #confirm-buttons Button { width: auto; min-width: 12; height: 3; padding: 0 2; margin: 0 0 0 1; }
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
        with Vertical(id="web-search-page"):
            with Vertical(classes="web-card"):
                yield Static("Checking service...", id="searxng-state", classes="web-title")
                yield Static("Search page: http://localhost:8888", id="searxng-address", classes="web-muted")
                yield LoadingIndicator(id="profile-loading")
            with Vertical(classes="web-card"):
                yield Static("SEARXNG SERVICE", classes="web-title")
                yield Static("SearXNG is optional and separate from the llama.cpp model service. Start it here, then install its MCP connection in the selected OpenCode profile. Choosing a default search preference is a separate optional action.", classes="web-muted")
                with Horizontal(classes="web-actions"):
                    yield Button("Start SearXNG", id="start-searxng", disabled=True)
                    yield Button("Stop", id="stop-searxng", disabled=True)
                    yield Button("Restart", id="restart-searxng", disabled=True)
                    yield Button("Remove container", id="remove-searxng", disabled=True)
            with Vertical(classes="web-card"):
                yield Static("OPENCODE PROFILE", classes="web-title")
                yield Static("Loading profiles...", id="profile-select-hint", classes="web-select-hint")
                yield Select([], prompt="Choose an OpenCode profile", id="profile-select", disabled=True)
                yield Static("Step 2: install the MCP connection for this OpenCode profile. This makes search available in /mcps and adds /llama-search without changing OpenCode's default behavior. On Windows, Docker Desktop runs both containers; WSL profiles use Windows Docker through WSL interop and do not need a Linux Docker Engine or WSL Integration.", id="profile-note")
                with Horizontal(classes="web-actions"):
                    yield Button("Install Web Search MCP", id="configure", variant="primary", disabled=True)
                    yield Button("Prefer SearXNG by default", id="default-on", disabled=True)
                    yield Button("Clear default preference", id="default-off", disabled=True)
                    yield Button("Remove setup", id="undo", disabled=True)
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
            self.app.call_from_thread(self._apply_if_mounted, callback, args)
        except (RuntimeError, AttributeError):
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
        state_widget.styles.color = "#3fb950" if state == "Running" else "#d29922" if state in ("Stopped", "Not installed") else "#e05c4f"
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
        clean_message = " ".join(str(message).split())
        if len(clean_message) > 500:
            clean_message = clean_message[:497] + "..."
        self.query_one("#profile-note", Static).update(clean_message or "Could not read the Web Search setup status.")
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
        hint = self.query_one("#profile-select-hint", Static)
        if len(self.profiles) > 1:
            hint.update(f"Selected: {label}  ·  Click the outlined field or press Enter to switch profiles")
        else:
            hint.update(f"Selected profile: {label}")
        configured = bool(profile.get("Configured"))
        default_search = bool(profile.get("DefaultSearch"))
        opencode_state = str(profile.get("OpenCode", "")).lower()
        opencode_ready = opencode_state in ("cli available", "desktop available", "config found", "desktop profile found")
        docker_ready = profile.get("Docker") == "Available"
        python_ready = profile.get("Python") == "Available"
        mcp_conflict = bool(profile.get("Conflict"))
        state = "Web Search MCP is installed" if configured else "Web Search MCP is not installed"
        readiness = "Ready to configure" if opencode_ready and docker_ready and python_ready and not mcp_conflict else "Setup requirements are missing"
        guidance = []
        if not self._host_docker_ready:
            readiness = "SearXNG needs Docker on this computer"
            guidance.append("Start Docker Desktop on Windows before configuring search")
        if not opencode_ready:
            if str(profile.get("Label", "")) == "Windows":
                guidance.append("Install or open OpenCode Desktop, or install the CLI. Desktop does not need the CLI on PATH")
            else:
                guidance.append("Install or open OpenCode in this profile. Desktop setup does not require the CLI")
        if not docker_ready:
            if str(profile.get("Label", "")).startswith("WSL:"):
                guidance.append("Start Docker Desktop on Windows and check WSL Windows app interop; this profile does not need a Linux Docker Engine or Docker Desktop WSL Integration")
            else:
                guidance.append("Start Docker Desktop and verify with docker info")
        if not python_ready:
            if str(profile.get("Label", "")) == "Windows":
                guidance.append("Restart the manager from start.bat so its Python environment can be created")
            else:
                guidance.append("Install Python 3 inside this Linux profile and verify with python3 --version")
        if mcp_conflict:
            guidance.append("An unmanaged OpenCode MCP entry already uses llama-cpp-web-search. Rename or remove it before setup")
        if self._service.lower() != "running":
            readiness = "Start SearXNG before installing or repairing the MCP"
            guidance.append("Step 1: install and start SearXNG above. Then install the MCP connection in Step 2. The default-search preference can be changed independently")
        elif configured:
            guidance.append("Restart OpenCode and confirm llama-cpp-web-search in /mcps")
        if configured:
            guidance.append("SearXNG is " + ("preferred for new sessions" if default_search else "not set as the default search; the MCP remains available"))
        details = f"{state}. {readiness}."
        if guidance:
            details += " " + ". ".join(guidance) + "."
        if str(profile.get("Label", "")).startswith("WSL:"):
            details += " This profile uses Windows Docker Desktop through WSL interop; a Linux Docker Engine and Docker Desktop WSL Integration are not required."
        self.query_one("#profile-note", Static).update(details)

    def _set_profile_actions(self, profile: dict[str, Any] | None) -> None:
        open_code_state = str(profile.get("OpenCode", "")).lower() if profile else ""
        open_code_ready = open_code_state in ("cli available", "desktop available", "config found", "desktop profile found")
        ready = bool(self._service.lower() == "running" and self._host_docker_ready and profile and open_code_ready and profile.get("Docker") == "Available" and profile.get("Python") == "Available" and not profile.get("Conflict"))
        configured = bool(profile and profile.get("Configured"))
        can_manage_preference = configured and profile.get("Python") == "Available"
        self.query_one("#configure", Button).disabled = not ready or self._busy
        self.query_one("#default-on", Button).disabled = not can_manage_preference or bool(profile.get("DefaultSearch")) or self._busy
        self.query_one("#default-off", Button).disabled = not can_manage_preference or not bool(profile.get("DefaultSearch")) or self._busy
        self.query_one("#undo", Button).disabled = not configured or self._busy

    def _set_service_actions(self) -> None:
        exists = self._service.lower() not in ("not installed", "unavailable")
        running = self._service.lower() == "running"
        start = self.query_one("#start-searxng", Button)
        start.label = "SearXNG already running" if running else "Install & start SearXNG" if self._service.lower() == "not installed" else "Start SearXNG"
        start.disabled = self._busy or not self._host_docker_ready or running
        self.query_one("#stop-searxng", Button).disabled = self._busy or not self._host_docker_ready or not running
        self.query_one("#restart-searxng", Button).disabled = self._busy or not self._host_docker_ready or not running
        self.query_one("#remove-searxng", Button).disabled = self._busy or not self._host_docker_ready or not exists

    def on_button_pressed(self, event: Button.Pressed) -> None:
        action = event.button.id
        if action == "back":
            self.app.pop_screen()
            return
        if self._busy or not action:
            return
        if action == "start-searxng" and self._service.lower() == "running":
            self.notify("SearXNG is already running. Use Stop or Restart instead.", title="SearXNG already running", severity="warning")
            return
        if action == "remove-searxng":
            self.app.push_screen(ConfirmRemoveScreen(), self._remove_confirmed)
            return
        if action in ("configure", "undo", "default-on", "default-off"):
            profile = self.profiles.get(str(self.query_one("#profile-select", Select).value))
            if not profile:
                return
            target = str(profile.get("Label") or profile.get("Distro") or "Windows") if self.manager.windows else ""
            if self.manager.windows and not target:
                target = "Windows"
            self.run_action("connect" if action == "configure" else action, target)
        elif action == "start-searxng":
            self.run_action("start", "")
        elif action == "stop-searxng":
            self.run_action("stop", "")
        elif action == "restart-searxng":
            self.run_action("restart", "")

    def _remove_confirmed(self, confirmed: bool | None) -> None:
        if confirmed:
            self.run_action("remove", "")

    def run_action(self, action: str, target: str) -> None:
        if self._busy:
            return
        self._busy = True
        self.app.push_screen(WebSearchActionScreen(self, action, target), self._action_screen_closed)

    def _action_screen_closed(self, _result: bool | None) -> None:
        self._busy = False
        self.refresh_data()


class WebSearchActionScreen(Screen[bool]):
    """Show installation output and the final result in a readable task view."""

    BINDINGS = [Binding("escape", "back", "Back", show=False), Binding("q", "back", "Back", show=False)]
    CSS = """
    #web-task-page { height: 1fr; padding: 2 3; min-width: 0; }
    #web-task-card { height: 1fr; border: round #2b3445; background: #151922; padding: 2 3; min-width: 0; }
    #web-task-title { height: auto; color: #f0f6fc; text-style: bold; }
    #web-task-note { height: auto; color: #a8b2c0; padding: 0 0 1 0; }
    #web-task-state { height: auto; color: #a8b2c0; text-style: bold; padding: 0 0 1 0; }
    #web-task-result { display: none; height: auto; border: round #238636; background: #0d1b11; color: #3fb950; padding: 1; margin: 0 0 1 0; }
    #web-task-log { height: 1fr; min-height: 8; border: round #2b3445; background: #0d1016; }
    #web-task-actions { height: auto; margin-top: 1; }
    #web-task-actions Button { width: auto; min-width: 18; height: 3; padding: 0 2; }
    """

    def __init__(self, parent: WebSearchScreen, action: str, target: str) -> None:
        super().__init__()
        self.parent_screen = parent
        self.action_name = action
        self.target = target
        self.finished = False
        self.exit_code = 1
        self.output_lines: list[str] = []

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="web-task-page"):
            with Vertical(id="web-task-card"):
                yield Static("Preparing Web Search setup", id="web-task-title")
                yield Static("The selected step runs separately: first the SearXNG service, then the OpenCode connection.", id="web-task-note")
                yield Static("Starting…", id="web-task-state")
                yield LoadingIndicator(id="web-task-spinner")
                yield Static("", id="web-task-result")
                yield RichLog(id="web-task-log", markup=False, wrap=True, highlight=False)
                with Horizontal(id="web-task-actions"):
                    yield Button("Copy log", id="web-task-copy-log")
                    yield Button("Back to Web Search", id="web-task-back", disabled=True)
        yield Footer()

    def on_mount(self) -> None:
        action_labels = {"configure": "Installing the Web Search MCP", "connect": "Installing the Web Search MCP", "default-on": "Setting SearXNG as default search", "default-off": "Clearing the default search preference", "start": "Starting SearXNG", "stop": "Stopping SearXNG", "remove": "Removing SearXNG", "undo": "Removing OpenCode Web Search setup"}
        self.query_one("#web-task-title", Static).update(action_labels.get(self.action_name, self.action_name.title()))
        self.run_worker(self._execute, thread=True, exclusive=True)

    def _write(self, line: str) -> None:
        if not self.is_mounted or not line:
            return
        self.output_lines.append(line)
        # Native tools may emit a single enormous diagnostic line. Keep the
        # activity view responsive and preserve a readable indication that it
        # was shortened.
        if len(line) > 4000:
            line = line[:4000] + " … [line shortened]"
        self.query_one("#web-task-log", RichLog).write(line)

    def _execute(self) -> None:
        if self.parent_screen.manager.windows:
            command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.parent_screen.manager_root / "docker" / "web-search.ps1"), "-Action", self.action_name]
            if self.target:
                command += ["-Target", self.target]
        else:
            command = ["bash", str(self.parent_screen.manager_root / "docker" / "web-search.sh"), "--action", self.action_name]
        try:
            process = subprocess.Popen(command, cwd=self.parent_screen.manager_root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
            assert process.stdout is not None
            for line in process.stdout:
                self.app.call_from_thread(self._write, line.rstrip())
            code = process.wait()
            self.exit_code = code
        except Exception as exc:
            self.exit_code = 127 if isinstance(exc, OSError) else 1
            message = " ".join(str(exc).split())
            self.app.call_from_thread(self._write, f"Could not complete Web Search setup: {message[:1000]}")
        finally:
            self.app.call_from_thread(self._finish)

    def _finish(self) -> None:
        self.finished = True
        self.query_one("#web-task-spinner", LoadingIndicator).display = False
        state = self.query_one("#web-task-state", Static)
        result = self.query_one("#web-task-result", Static)
        result.styles.display = "block"
        if self.exit_code == 0:
            state.update("✓  FINISHED SUCCESSFULLY")
            state.styles.color = "#3fb950"
            result.styles.border = ("round", "#238636")
            result.styles.background = "#0d1b11"
            result.styles.color = "#3fb950"
            heading = {"configure": "Web Search MCP is installed.", "connect": "Web Search MCP is installed.", "default-on": "SearXNG is preferred for web research in new sessions.", "default-off": "The default search preference was cleared.", "start": "SearXNG is running and ready.", "stop": "SearXNG stopped. Its data is preserved.", "remove": "The SearXNG container was removed. Its data is preserved.", "undo": "Web Search was removed from the selected OpenCode profile."}.get(self.action_name, "The action completed successfully.")
            url_match = next((re.search(r"SearXNG is ready at (https?://\S+)", line) for line in reversed(self.output_lines) if "SearXNG is ready at " in line), None)
            url = url_match.group(1).rstrip(".,") if url_match else ""
            next_step = "Restart OpenCode, then open /mcps and confirm llama-cpp-web-search is connected. Default search preference is optional." if self.action_name in ("configure", "connect") else "Start a new OpenCode session to apply the preference." if self.action_name in ("default-on", "default-off") else "Select an OpenCode profile and install its MCP connection." if self.action_name == "start" else ""
            result.update("✓  " + heading + (f"\nSearch page: {url}" if url else "") + (f"\n{next_step}" if next_step else ""))
        else:
            state.update("✕  SETUP NEEDS ATTENTION")
            state.styles.color = "#f85149"
            result.styles.border = ("round", "#da3633")
            result.styles.background = "#211516"
            result.styles.color = "#ff7b72"
            result.update(f"Web Search did not finish successfully (exit code {self.exit_code}). Review the streamed output above, correct the reported issue, then retry.")
        self.query_one("#web-task-back", Button).disabled = False
        self.query_one("#web-task-back", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "web-task-copy-log":
            copy_activity_log(self.app, self.output_lines, title="Web Search log")
        elif event.button.id == "web-task-back" and self.finished:
            self.dismiss(self.exit_code == 0)

    def action_back(self) -> None:
        if self.finished:
            self.dismiss(self.exit_code == 0)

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


class ConfirmClearDownloadsScreen(ModalScreen[str]):
    """Ask before removing all downloaded model files or clearing history."""

    CSS = WebSearchScreen.CSS

    def __init__(self, mode: str) -> None:
        super().__init__()
        self.mode = mode  # "all", "files", or "history"

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-box"):
            if self.mode == "all":
                yield Static("Stop & clear ALL downloads?", classes="web-title")
                yield Static("This stops every active and queued download, deletes all downloaded model files from disk, and clears the download history. Your own models under models/manual are never touched. This gives you a clean slate.", classes="web-muted")
            elif self.mode == "files":
                yield Static("Remove ALL downloaded model files?", classes="web-title")
                yield Static("This deletes every tool-downloaded model under models/downloaded (including partial downloads) from disk. Your own models under models/manual are kept.", classes="web-muted")
            else:
                yield Static("Clear the download history?", classes="web-title")
                yield Static("This removes the list of past downloads from the manager. Already downloaded model files stay on disk.", classes="web-muted")
            with Horizontal(id="confirm-buttons"):
                yield Button("Cancel", id="cancel")
                label = "Stop & clear all" if self.mode == "all" else ("Remove everything" if self.mode == "files" else "Clear history")
                yield Button(label, id="confirm", variant="error")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(self.mode if event.button.id == "confirm" else None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ConfirmDeleteAllScreen(Screen[tuple[bool, bool] | None]):
    """Confirm full cleanup in a clear, self-contained TUI page."""

    CSS = """
    #cleanup-confirm-page { height: 1fr; align: center middle; padding: 1 3; }
    #cleanup-confirm-card { width: 76; max-width: 100%; height: auto; border: round #da3633; background: #161b22; padding: 1 2; }
    #cleanup-confirm-title { color: #f85149; text-style: bold; }
    #cleanup-confirm-card Static { height: auto; padding: 0 0 1 0; }
    #cleanup-confirm-actions { height: auto; align-horizontal: right; }
    #cleanup-confirm-actions Button { width: auto; min-width: 15; margin-left: 1; }
    #cleanup-confirm-input { width: 1fr; margin-bottom: 1; }
    """
    BINDINGS = [Binding("escape", "cancel", "Cancel"), Binding("q", "cancel", "Cancel")]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="cleanup-confirm-page"):
            with Vertical(id="cleanup-confirm-card"):
                yield Static("Full uninstall - remove tool-managed data and Docker resources", id="cleanup-confirm-title")
                yield Static("The uninstall removes llama.cpp and SearXNG containers, their project images and networks, saved settings and tokens, RAG and search data, app virtual environments, download history, and app-managed OpenCode connections in Windows, the current macOS/Linux profile, and every registered WSL profile. A RAG-installed Python 3.12 package is removed only when its ownership record confirms the app installed it.")
                yield Static("All downloaded models and partial downloads are removed. Manually added model files are kept unless you choose to remove them. Unrelated or modified OpenCode settings are left untouched. Project source files and Git history stay.")
                yield Checkbox("Also delete manually added model files", id="cleanup-remove-models")
                yield Static("This cannot be undone. Type DELETE to confirm.")
                yield Input(placeholder="Type DELETE", id="cleanup-confirm-input")
                with Horizontal(id="cleanup-confirm-actions"):
                    yield Button("Cancel", id="cancel")
                    yield Button("Delete resources", id="confirm", variant="error", disabled=True)
        yield Footer()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "cleanup-confirm-input":
            self.query_one("#confirm", Button).disabled = event.value.strip() != "DELETE"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(None)
        else:
            remove_models = self.query_one("#cleanup-remove-models", Checkbox).value
            self.dismiss((True, remove_models))

    def action_cancel(self) -> None:
        self.dismiss(None)


class CleanupScreen(Screen[None]):
    CSS = """
    #cleanup-page { height: 1fr; padding: 2 3; min-width: 0; }
    #cleanup-card { height: 1fr; border: round #2b3445; background: #151922; padding: 2 3; min-width: 0; }
    #cleanup-log { height: 1fr; min-height: 8; border: round #2b3445; background: #0d1016; }
    #cleanup-status { height: auto; color: #8b949e; padding: 0 0 1 0; }
    #cleanup-actions { height: auto; margin-top: 1; }
    """
    BINDINGS = [Binding("q", "close", "Close", show=False)]

    def __init__(self, manager_app: ManagerTui, *, remove_models: bool) -> None:
        super().__init__()
        self.manager_app = manager_app
        self.remove_models = remove_models
        self.exit_code = 1
        self.finished = False
        self.output_lines: list[str] = []

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="cleanup-page"):
            with Vertical(id="cleanup-card"):
                yield Static("Removing project resources", classes="settings-title")
                yield Static("Keep this screen open. Progress and any items needing attention will appear below.", id="cleanup-status")
                yield LoadingIndicator(id="cleanup-spinner")
                yield RichLog(id="cleanup-log", markup=False, wrap=True, highlight=False)
                with Horizontal(id="cleanup-actions"):
                    yield Button("Copy log", id="cleanup-copy-log")
                    yield Button("Close and exit", id="cleanup-close", disabled=True)
        yield Footer()

    def on_mount(self) -> None:
        self.run_worker(self._run_cleanup, thread=True, exclusive=True)

    def _emit(self, line: str) -> None:
        try:
            self.app.call_from_thread(self._write, line)
        except RuntimeError:
            pass

    def _write(self, line: str) -> None:
        if self.is_mounted and line:
            message = line.rstrip()
            self.output_lines.append(message)
            self.query_one("#cleanup-log", RichLog).write(message)
            if message.strip():
                self.query_one("#cleanup-status", Static).update(message.strip()[:160])

    def _run_cleanup(self) -> None:
        try:
            from delete_all import Cleanup
            self.exit_code = Cleanup(output=self._emit).run(confirmed=True, remove_models=self.remove_models)
            message = "Cleanup complete." if self.exit_code == 0 else "Cleanup finished with items needing attention. Review the log above."
        except Exception as exc:
            self.exit_code = 1
            message = f"Cleanup failed: {type(exc).__name__}: {exc}"
        self.app.call_from_thread(self._finish_cleanup, message)

    def _finish_cleanup(self, message: str) -> None:
        self.finished = True
        self.query_one("#cleanup-spinner", LoadingIndicator).remove()
        self.query_one("#cleanup-status", Static).update(message)
        self.query_one("#cleanup-close", Button).disabled = False
        self.query_one("#cleanup-close", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cleanup-copy-log":
            copy_activity_log(self.app, self.output_lines, title="Cleanup log")
        elif event.button.id == "cleanup-close" and self.finished:
            self.manager_app.exit(self.exit_code)

    def action_close(self) -> None:
        if self.finished:
            self.manager_app.exit(self.exit_code)


def run(manager: Any) -> int:
    """Run the full-screen interface and return its exit code."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("The interactive interface needs a terminal. Run start.bat or ./start.sh from a terminal window.")
    app = ManagerTui(manager)
    app.run()
    return app.return_code or 0
