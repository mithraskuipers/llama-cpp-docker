"""Small browser dashboard for the llama.cpp manager.

This intentionally uses only the Python standard library so a fresh install can
open the manager in a browser before any optional UI packages are involved.
The terminal UI and this dashboard share the same Manager methods and .env
settings; the browser is another presentation of the same workflow.
"""

from __future__ import annotations

import html
import io
import json
import base64
import secrets
import re
import socket
import shutil
import subprocess
import threading
import time
import tempfile
import webbrowser
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from llama_manager import Manager, ROOT
from download import is_hf_model
import opencode_diagnostics


PAGE = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>llama.cpp — Local inference studio</title>
<style>

:root{color-scheme:light;--canvas:#f5f5f7;--surface:rgba(255,255,255,.82);--surface-solid:#fff;--line:#e4e4e8;--text:#1d1d1f;--muted:#6e6e73;--blue:#007aff;--green:#248a3d;--amber:#b25000;--red:#d70015;--shadow:0 12px 36px rgba(28,35,48,.07);--shadow-hover:0 18px 42px rgba(28,35,48,.12)}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:160px}body{margin:0;background:radial-gradient(ellipse at 50% -20%,#fff 0%,var(--canvas) 58%);color:var(--text);font:15px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",Arial,sans-serif;-webkit-font-smoothing:antialiased}
header{position:sticky;top:0;z-index:20;padding:14px clamp(18px,4vw,58px) 12px;background:rgba(250,250,252,.86);border-bottom:1px solid rgba(220,220,225,.8);backdrop-filter:saturate(180%) blur(22px);-webkit-backdrop-filter:saturate(180%) blur(22px)}.header-inner,.activity-ribbon{max-width:1320px;margin:0 auto}.header-inner{display:flex;align-items:center;justify-content:space-between;gap:18px}.brand{display:flex;align-items:center;gap:12px}.brand-mark{display:grid;place-items:center;width:40px;height:40px;border-radius:13px;background:linear-gradient(145deg,#2c8cff,#0066d6);color:#fff;font-size:25px;font-weight:650;box-shadow:0 5px 14px #007aff35}.brand-copy h1{margin:0;font-size:19px;line-height:1.15;letter-spacing:-.025em;font-weight:700}.brand-copy p{margin:3px 0 0;color:var(--muted);font-size:12px}.global-readiness{display:inline-flex;align-items:center;gap:9px;padding:8px 13px;border:1px solid var(--line);border-radius:999px;background:#ffffffb8;color:var(--muted);font-size:13px;font-weight:650}.global-readiness.ready{color:var(--green);background:#effaf1;border-color:#cfe9d4}.global-readiness.attention{color:var(--amber);background:#fff7eb;border-color:#f0ddbd}.global-readiness.failed{color:var(--red);background:#fff1f1;border-color:#f0cccc}
.activity-ribbon{display:grid;grid-template-columns:minmax(210px,auto) minmax(0,1fr) auto;align-items:center;gap:12px;margin-top:12px;padding:9px 12px;border:1px solid #e6e7eb;border-radius:14px;background:#ffffffb8;box-shadow:0 3px 12px #1d1d1f08}.activity-live{display:flex;align-items:center;gap:9px;min-width:0}.activity-led{width:8px;height:8px;flex:0 0 auto;border-radius:50%;background:#a1a1a6;box-shadow:0 0 0 3px #a1a1a61c}.activity-led.running{background:var(--blue);box-shadow:0 0 0 3px #007aff1c;animation:blink 1.4s ease-in-out infinite}.activity-led.done{background:var(--green);box-shadow:0 0 0 3px #248a3d1c}.activity-led.failed{background:var(--red);box-shadow:0 0 0 3px #d700151c}.activity-led.blocked{background:var(--amber);box-shadow:0 0 0 3px #b250001c}@keyframes blink{50%{opacity:.45}}#operation{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px;font-weight:650;color:var(--text)}#operation.running{color:var(--blue)}#operation.done{color:var(--green)}#operation.failed{color:var(--red)}#operation.blocked{color:var(--amber)}.activity-latest{min-width:0;overflow:hidden;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;max-height:2.7em;line-height:1.35;color:var(--muted);font-size:12px;overflow-wrap:anywhere}.activity-ribbon a{color:var(--blue);text-decoration:none;font-size:12px;font-weight:650;white-space:nowrap}.activity-ribbon a:hover{text-decoration:underline}
main{max-width:1436px;margin:0 auto;padding:24px clamp(18px,4vw,58px) 68px}.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px}.two{grid-template-columns:repeat(2,minmax(0,1fr))}.card{padding:22px;border:1px solid rgba(224,225,230,.9);border-radius:20px;background:var(--surface);box-shadow:var(--shadow);backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px)}section{margin-top:20px}.page-target{scroll-margin-top:155px;transition:border-color .2s ease,box-shadow .2s ease,transform .2s ease}.page-target.attention{border-color:#80b8ff;box-shadow:0 0 0 4px #007aff1c,var(--shadow-hover);animation:target-pulse 1.4s ease-out}@keyframes target-pulse{0%{box-shadow:0 0 0 7px #007aff30,var(--shadow-hover)}100%{box-shadow:0 0 0 2px #007aff08,var(--shadow)}}
.status-card{position:relative;display:flex;flex-direction:column;min-height:166px;padding:19px 20px;color:var(--text);text-decoration:none;border:1px solid #e3e4e8;border-radius:19px;background:linear-gradient(150deg,#fff,#fbfbfd);box-shadow:var(--shadow);transition:transform .18s ease,border-color .18s ease,box-shadow .18s ease}.status-card:hover,.status-card:focus-visible{transform:translateY(-3px);border-color:#9fcaff;box-shadow:var(--shadow-hover);outline:none}.status-card:focus-visible{box-shadow:0 0 0 4px #007aff24,var(--shadow-hover)}.status-card.is-ok{border-color:#d6e8d9}.status-card.is-pending{border-color:#f0e2c9}.status-card.is-error{border-color:#f0d2d2}.status-card-top{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:17px}.status-index{display:grid;place-items:center;width:30px;height:30px;border-radius:10px;background:#f1f3f5;color:#77777c;font-size:12px;font-weight:700}.status-card h2{margin:0 0 5px;font-size:18px;letter-spacing:-.025em;font-weight:700}.status-card .status-detail{margin:0;color:var(--muted);font-size:12px;line-height:1.4;overflow-wrap:anywhere}.status-card .status-foot{margin-top:auto;padding-top:13px;color:var(--blue);font-size:12px;font-weight:650}.status-chip{display:inline-flex;align-items:center;gap:7px;min-height:27px;padding:4px 9px;border:1px solid #e3e4e8;border-radius:999px;background:#f5f5f7;color:#68686d;font-size:11px;font-weight:700;line-height:1.2;white-space:nowrap}.status-chip.ok{background:#eff8f0;border-color:#d1e8d4;color:#287a38}.status-chip.pending{background:#fff7eb;border-color:#f1e0c4;color:#925000}.status-chip.error{background:#fff0f0;border-color:#f0d0d0;color:#b42331}.status-chip.neutral{background:#f4f4f6;border-color:#e4e4e8;color:#69696f}.status-dot{width:7px;height:7px;flex:0 0 auto;border-radius:50%;background:currentColor;box-shadow:0 0 0 3px color-mix(in srgb,currentColor 13%,transparent)}
.section-head{display:flex;align-items:center;justify-content:space-between;gap:14px;margin:0 0 13px}.section-head h2{margin:0;color:var(--text);font-size:21px;letter-spacing:-.035em;font-weight:700}.eyebrow{margin:0 0 3px;color:#8a8a90;font-size:10px;letter-spacing:.11em;text-transform:uppercase;font-weight:750}.section-intro{margin:0 0 18px;color:var(--muted)}h3{margin:0 0 8px;font-size:13px;letter-spacing:.06em;text-transform:uppercase;color:#68686e}.value{font-size:17px;font-weight:700}.muted{color:var(--muted)}.good{color:var(--green)}.warn{color:var(--amber)}.bad{color:var(--red)}.small{font-size:13px}.hidden{display:none}
.actions{display:flex;flex-wrap:wrap;gap:9px}button,.button{min-height:40px;padding:9px 15px;border:1px solid #d5d6db;border-radius:11px;background:linear-gradient(#fff,#f6f6f8);color:var(--text);font:inherit;font-size:13px;font-weight:650;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;justify-content:center;box-shadow:0 1px 2px #0000000a;transition:background .16s ease,border-color .16s ease,transform .16s ease,box-shadow .16s ease}button:hover,.button:hover{background:#fff;border-color:#b9bbc2;box-shadow:0 4px 12px #0000000d;transform:translateY(-1px)}button:active,.button:active{transform:translateY(0)}button.primary,.button.primary{background:linear-gradient(#1684ff,#0077ed);border-color:#0071e3;color:#fff;box-shadow:0 4px 12px #007aff28}button.primary:hover,.button.primary:hover{background:linear-gradient(#2b91ff,#0878e8)}button.danger{background:linear-gradient(#fff,#fff5f5);border-color:#efc9c9;color:#b42331}button.danger:hover{background:#fff0f0;border-color:#e6aaaa}button:disabled{opacity:.48;cursor:not-allowed;transform:none;box-shadow:none}.actions .primary{box-shadow:0 4px 14px #007aff26}button:focus-visible,input:focus-visible,select:focus-visible,a:focus-visible{outline:3px solid #007aff35;outline-offset:2px}
label{display:block;color:var(--muted);font-size:12px;font-weight:600;margin:12px 0 6px}input,select{width:100%;min-height:42px;padding:10px 12px;border:1px solid #d9dae0;border-radius:11px;background:rgba(255,255,255,.92);color:var(--text);font:inherit;box-shadow:inset 0 1px 2px #1d1d1f08}input::placeholder{color:#a1a1a6}form{max-width:680px}.row{display:flex;align-items:end;gap:10px}.row>*{flex:1}.row button{flex:0 0 auto}.links{display:flex;flex-wrap:wrap;gap:14px;margin-top:14px}.links a{color:var(--blue);font-weight:600;text-decoration:none}.links a:hover{text-decoration:underline}.examples{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}.examples button{min-height:35px;padding:7px 11px;background:#f4f8ff;border-color:#d9e8fc;color:#075fbd;font-size:12px}.examples button:hover{background:#eaf3ff;border-color:#b6d4fb}
.op{min-width:0}.file-row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 0;border-bottom:1px solid #ededef}.file-row.downloaded{border-left:3px solid #35a853;padding-left:10px}.file-row.manual{border-left:3px solid #1684ff;padding-left:10px}.file-row .file-meta{min-width:0;overflow-wrap:anywhere}.file-row .file-delete{min-height:31px;padding:5px 10px;font-size:12px}.op.running{color:var(--blue)}.op.done{color:var(--green)}.op.failed{color:var(--red)}#log{height:250px;overflow:auto;margin:0;padding:16px;border:1px solid #e1e2e6;border-radius:14px;background:#f7f7f9;color:#3b3b40;white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}.split{display:flex;align-items:center;justify-content:space-between;gap:14px}.split h2{margin:0;font-size:18px;letter-spacing:-.025em}.links a{overflow-wrap:anywhere}details{padding:13px 15px;border:1px solid var(--line);border-radius:14px;background:#fafafd}details summary{cursor:pointer;font-weight:650;color:#45454a}pre{max-width:100%;overflow:auto;border-radius:10px;padding:12px;background:#f4f4f6;color:#333}
@media(max-width:1000px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.activity-ribbon{grid-template-columns:minmax(160px,auto) minmax(0,1fr) auto}}
@media(max-width:640px){header{padding:10px 14px}.brand-mark{width:36px;height:36px}.brand-copy h1{font-size:17px}.brand-copy p{font-size:11px}.global-readiness{padding:7px 9px;font-size:11px}.activity-ribbon{grid-template-columns:minmax(0,1fr) auto;gap:4px 8px;margin-top:9px;padding:8px 10px}.activity-live{grid-column:1;grid-row:1}.activity-latest{grid-column:1;grid-row:2}.activity-ribbon a{grid-column:2;grid-row:1/3}main{padding:18px 14px 48px}.grid,.two{grid-template-columns:1fr;gap:11px}.status-card{min-height:142px}.card{padding:18px;border-radius:17px}.row{display:block}.row button{width:100%;margin-top:9px}.section-head{align-items:flex-start}.section-head .status-chip{margin-top:3px}.split{align-items:flex-start;flex-direction:column}.split button{width:100%}.file-row{align-items:flex-start;flex-direction:column}.file-row .file-delete{width:100%}.page-target{scroll-margin-top:150px}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{scroll-behavior:auto!important;animation-duration:.01ms!important;transition-duration:.01ms!important}}

.status-grid{grid-template-columns:repeat(5,minmax(0,1fr))}.search-steps{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin-top:18px}.search-step{min-width:0;padding:20px;border:1px solid #e5e6eb;border-radius:17px;background:linear-gradient(150deg,#fff,#fbfbfd)}.search-step-head{display:flex;align-items:center;gap:11px;margin-bottom:8px}.search-step-head h3{margin:0;color:var(--text);font-size:16px;letter-spacing:-.02em;text-transform:none}.step-number{display:grid;place-items:center;flex:0 0 30px;height:30px;border-radius:10px;background:#edf5ff;color:#0066cc;font-size:13px;font-weight:750}.service-status-row{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:14px 0 8px}.search-step .actions{margin-top:14px}.search-connect-note{margin-top:14px;padding:12px 14px;border:1px solid #dfeaf8;border-radius:12px;background:#f5f9ff;color:#4b5c72;font-size:13px;overflow-wrap:anywhere}
.overview-copy{margin:0 0 4px}.overview-copy .eyebrow{margin-bottom:2px}.status-grid{margin-top:8px}
@media(max-width:1100px){.status-grid{grid-template-columns:repeat(3,minmax(0,1fr))}}@media(max-width:640px){.status-grid,.search-steps{grid-template-columns:1fr}}
.context-next-action:not(:disabled){border-color:#007aff;box-shadow:0 0 0 3px #007aff26}
</style></head>
<body><header><div class="header-inner"><div class="brand"><div class="brand-mark" aria-hidden="true">λ</div><div class="brand-copy"><h1>llama.cpp</h1><p>Local inference studio</p></div></div><div class="global-readiness attention" id="global-readiness"><span class="status-dot"></span><span id="global-readiness-label">Checking setup</span></div></div><div class="activity-ribbon"><div class="activity-live"><span id="activity-led" class="activity-led" aria-hidden="true"></span><div id="operation" class="op" aria-live="polite">Manager open. Reviewing system readiness.</div></div><div id="activity-preview" class="activity-latest" aria-live="polite">Waiting for activity.</div><a href="#activity-panel">View log</a></div></header>
<main>
<div class="overview-copy"><p class="eyebrow">Setup overview</p><p class="muted small">Check system readiness first, then follow steps 1–3. Web Search is optional and configured separately.</p></div>
<section class="grid page-target status-grid" id="status" aria-label="Setup status and navigation"></section>
<section class="card page-target" id="requirements-panel"><div class="section-head"><div><p class="eyebrow">System</p><h2>Docker and GPU readiness</h2></div><span id="system-readiness" class="status-chip neutral"><span class="status-dot"></span><span class="status-copy">Checking</span></span></div><p class="muted small">Docker Engine must be running Linux containers and Compose v2 must be available. Windows CUDA also requires the Windows WSL 2 feature/kernel and Docker Desktop Settings &gt; General &gt; Use WSL 2 based engine &gt; Apply &amp; restart. You do not need to install a separate Ubuntu/Kali WSL distribution to launch from Windows. The manager checks CUDA access with a test container; CPU mode works without a GPU.</p><div class="grid two"><div class="card"><h3>DOCKER</h3><div id="docker-readiness" class="value">Checking...</div><div class="muted small">Docker status is rechecked before an image build and service action.</div></div><div class="card"><h3>GPU</h3><div id="gpu-readiness" class="value">Checking...</div><div class="muted small">Use the Windows NVIDIA driver. Do not install a Linux NVIDIA driver or CUDA Toolkit in Kali/OpenCode.</div><div class="actions" style="margin-top:10px"><button type="button" id="recheck-cuda">Recheck CUDA</button><button type="button" id="copy-cuda-test">Copy GPU test command</button></div></div></div><details id="cuda-diagnostics-panel" style="margin-top:12px"><summary>GPU diagnostic details and next steps</summary><p id="cuda-diagnostic-summary" class="muted small"></p><div class="muted small">Checks</div><pre id="cuda-diagnostic-facts" class="small" style="white-space:pre-wrap"></pre><div class="muted small">Recommended steps</div><ul id="cuda-next-steps" class="small"></ul><div class="muted small">Exact Docker test</div><pre id="cuda-test-command" class="small" style="white-space:pre-wrap"></pre><div class="muted small">Docker error output</div><pre id="cuda-docker-output" class="small" style="white-space:pre-wrap;overflow-wrap:anywhere"></pre></details><p id="requirements-guidance" class="muted small" role="status">Checking system readiness...</p></section>
<section class="card page-target" id="backend-panel"><div class="section-head"><div><p class="eyebrow">Step 1</p><h2>Server image</h2></div><span id="backend-readiness" class="status-chip neutral"><span class="status-dot"></span><span class="status-copy">Checking</span></span></div><p class="muted small" id="image-guidance">The server image is required before a model can be downloaded and started.</p><form id="image-form"><div class="row"><div><label for="profile">Backend</label><select id="profile"><option value="cpu">CPU</option><option value="cuda">CUDA GPU</option></select></div><div><label for="mode">Image</label><select id="mode"><option value="prebuilt">Official prebuilt</option><option value="source">Build from source</option></select></div></div><label class="small"><input id="install-allow-unverified" type="checkbox" style="width:auto;margin-right:8px">Try the install anyway if an image registry or GitHub source cannot be verified</label><div class="muted small">This override only applies to external-source checks. Docker, Compose, Linux containers, and CUDA GPU access remain required for the selected setup.</div><div class="actions" style="margin-top:12px"><button class="primary" type="submit">Install server image</button></div></form><p class="muted small">CUDA is checked before the dashboard opens and checked again before installation.</p></section>
<section class="grid two">
<article class="card page-target" id="model-panel"><div class="section-head"><div><p class="eyebrow">Step 2</p><h2>Model</h2></div><span id="model-readiness" class="status-chip neutral"><span class="status-dot"></span><span class="status-copy">Checking</span></span></div><p class="muted small">Install Step 1 first. Choosing an example only fills the field; Download & start runs after the server image is installed.</p><form id="model-form"><label for="model">Model repository</label><div class="row"><input id="model" placeholder="owner/repository:quantization"><button class="primary" type="submit">Download &amp; start</button></div></form><div class="muted small" style="margin-top:12px">QUICK SELECT - USE AN EXAMPLE TO FILL THE FIELD</div><div id="model-feedback" class="muted small" role="status">Install the server image in Step 1 first. Examples only fill the model field; Download &amp; start downloads and starts.</div><div id="model-examples" class="examples">Loading examples…</div>
<div id="model-resume" class="hidden" style="margin-top:14px">
<h3>Continue a download</h3>
<p class="muted small">Resume reconnects to an active download or uses any partial files saved on disk.</p>
<div id="model-resume-list" class="actions"></div>
</div></article>
<article class="card page-target" id="service-panel"><div class="section-head"><div><p class="eyebrow">Step 3</p><h2>Service</h2></div><span id="service-readiness" class="status-chip neutral"><span class="status-dot"></span><span class="status-copy">Checking</span></span></div><p id="service-context" class="muted small" hidden></p><p class="muted small" id="service-guidance">After Step 1, choose a model in Step 2. Download & start downloads the model and starts the server.</p><div class="actions"><button class="primary" data-action="start" disabled>Checking service status…</button><button data-action="stop" disabled>Stop service</button><button data-action="restart" disabled>Restart service</button></div><div class="links" id="service-links"></div></article>
</section>
<section class="card"><div class="section-head"><div><p class="eyebrow">Connections</p><h2>OpenCode integrations</h2></div><span id="opencode-readiness" class="status-chip neutral"><span class="status-dot"></span><span class="status-copy">Checking</span></span></div><div id="integration-status" class="muted small">No integration operation has run in this session.</div><label for="target">OpenCode profile</label><div class="row"><select id="target" disabled><option>Checking available profiles.</option></select><button id="refresh-opencode-profiles" type="button">Refresh profiles</button></div><div id="opencode-profile-readiness" class="muted small" role="status">Checking Windows, macOS, Linux, and WSL OpenCode profiles.</div><p class="muted small">Connect each profile once. Downloaded models and local GGUFs appear in OpenCode’s /models menu. If the service is running in single-model mode, restart it once after connecting.</p><div class="actions" style="margin-top:12px"><button data-integration="opencode" data-ready="false" disabled>Connect model library</button><button data-integration="opencode-undo" data-ready="false" disabled>Undo model library</button><button data-integration="rag" data-ready="false" disabled>Connect local RAG</button><button data-integration="rag-undo" data-ready="false" disabled>Undo local RAG</button></div></section>
<section class="card page-target" id="integration-diagnostics">
<div class="section-head"><div><p class="eyebrow">Troubleshooting</p><h2>OpenCode profile diagnostics</h2></div><button id="refresh-diagnostics">Scan profile configs</button></div>
<p class="muted small">See which integrations are saved for each user. Run live checks for a profile to test its model API and MCP connections. Open a config location to inspect the files yourself.</p>
<p id="diagnostic-status" role="status" class="muted small">Select Scan profile configs to begin.</p>
<div id="diagnostic-profiles"></div>
</section>
<section class="card page-target" id="web-search-panel">
<div class="section-head"><div><p class="eyebrow">Optional integration</p><h2>Web search</h2></div><span id="web-search-readiness" class="status-chip neutral"><span class="status-dot"></span><span class="status-copy">Checking</span></span></div>
<p class="muted small">Web search is independent of llama.cpp. Set up the SearXNG service first, then connect the OpenCode profile you want to use. Windows and WSL profiles share the Windows Docker Desktop service.</p>
<div class="search-steps">
<article class="search-step" aria-labelledby="search-service-title">
<div class="search-step-head"><span class="step-number">1</span><h3 id="search-service-title">Install and start SearXNG</h3></div>
<p class="muted small">This installs or starts the local search engine in Docker. It does not change any OpenCode profile.</p>
<div class="service-status-row"><div><div id="searxng-state" class="value">Checking SearXNG status...</div><div id="searxng-address" class="muted small">The local search page appears here when SearXNG is running.</div></div><span id="searxng-readiness" class="status-chip neutral"><span class="status-dot"></span><span class="status-copy">Checking</span></span></div>
<div class="actions"><button class="primary" data-action="searxng-start" disabled>Checking status...</button><button data-action="searxng-stop" disabled>Stop</button><button data-action="searxng-restart" disabled>Restart</button></div>
</article>
<article class="search-step" aria-labelledby="search-connect-title">
<div class="search-step-head"><span class="step-number">2</span><h3 id="search-connect-title">Connect an OpenCode profile</h3></div>
<p class="muted small">Choose Windows or a specific WSL user. Only that profile's global OpenCode configuration is updated.</p>
<label for="search-target">OpenCode profile</label><div class="row"><select id="search-target" disabled><option>Checking available profiles...</option></select><button id="refresh-search-profiles" type="button">Refresh profiles</button></div>
<div id="search-profile-readiness" class="muted small" role="status">Checking the selected profile.</div>
<div class="actions"><button class="primary" data-integration="web-search-install" data-ready="false" disabled>Install</button><button data-integration="web-search-repair" data-ready="false" disabled>Repair</button><button data-integration="web-search-undo" data-ready="false" disabled>Undo</button></div>
<div class="search-connect-note"><a href="#integration-diagnostics">Check OpenCode profiles and open config files</a><br>After connecting, restart OpenCode and open <code>/mcps</code>. Confirm <code>llama-cpp-web-search</code> is connected; its search tools should be listed there. You can also search with <code>/llama-search</code>.</div>
</article>
</div>
</section>

<section class="card" id="activity-panel"><div class="split"><h2>Live activity</h2><div class="actions"><button id="copy-log">Copy log</button><button id="clear-log">Clear log</button></div></div><pre id="log">Waiting for activity…</pre></section>
<section class="card"><div class="split"><h2>Model files</h2><button id="clear-cache">Remove downloaded cache</button></div><div id="model-files" class="muted small">Loading model files…</div><p class="muted small">Manual files are kept. The cache action only removes tool-downloaded files and requires the service to be stopped.</p></section>
<section class="card page-target" id="settings-panel"><h2>Settings</h2><form id="settings-form"><label for="context-preset">Context window</label><div class="row"><select id="context-preset"><option value="4096">4,096 tokens</option><option value="8192">8,192 tokens</option><option value="16384">16,384 tokens</option><option value="32768">32,768 tokens</option><option value="65536">65,536 tokens</option><option value="custom">Custom value</option></select><input id="context" class="hidden" type="number" min="512" max="1048576" step="512" placeholder="512–1,048,576"><button type="submit">Save context</button></div></form><p id="context-next-step" class="muted small" role="status"></p><button id="context-go-to-service" type="button" class="hidden">Go to next step</button><p class="muted small">OpenCode sends agent instructions, tool definitions and chat together. At 8,192 tokens, even a new session can compact early. Choose a larger window if your model and memory support it, then restart llama.cpp.</p><div class="actions" style="margin-top:14px"><button data-action="uninstall">Remove server image</button></div></section>
<section class="card"><div class="split"><div><h2 style="margin-bottom:3px">Uninstall everything</h2><div class="muted small">Remove project containers and images, tool-downloaded models, generated data, settings, and app-managed OpenCode connections. Modified or unrelated config entries are preserved; project source files stay.</div></div><button class="danger" id="reset">Review full uninstall</button></div><label class="small"><input id="remove-models" type="checkbox" style="width:auto;margin-right:6px"> Also delete manually added model files</label></section>
</main><script>
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)]; let busy=false, actionPending=false, refreshing=false, imageChoiceInitialized=false, contextChoiceInitialized=false, backendChoicePending=false, modelChoicePending=false, lastModelRefresh=0, suggestionsLoaded=false, actionNotice='', actionNoticeUntil=0, lastCudaCategory=null, searchProfiles=[], searchProfilesError='', openCodeProfiles=[], openCodeProfilesError='';
let searchProfilesRequest = 0, searchProfilesLoading = false;
let contextSave = null, savedContextThisSession = null;
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function setReadiness(id,state,label){const node=document.getElementById(id);if(!node)return;node.className='status-chip '+state;const copy=node.querySelector('.status-copy');if(copy)copy.textContent=label}
function statusCard(href,title,index,state,label,headline,detail,action){return '<a class="card status-card is-'+state+'" href="'+href+'" aria-label="'+esc(title+': '+label+'. '+action)+'"><div class="status-card-top"><span class="status-index">'+index+'</span><span class="status-chip '+state+'"><span class="status-dot"></span>'+esc(label)+'</span></div><h2>'+esc(title)+'</h2><div class="value">'+esc(headline)+'</div><p class="status-detail">'+esc(detail)+'</p><div class="status-foot">'+esc(action)+' &rarr;</div></a>'}
function renderCudaDiagnostics(d){d=d||{};let category=d.category||'unknown';if(category!==lastCudaCategory){$('#cuda-diagnostics-panel').open=d.state==='blocked';lastCudaCategory=category}$('#cuda-diagnostic-summary').textContent=d.summary||'No detailed CUDA diagnostic is available yet.';$('#cuda-diagnostic-facts').textContent=[d.host_gpus?.length?'Windows NVIDIA GPU: '+d.host_gpus.join(', '):'',d.driver?'Windows NVIDIA driver: '+d.driver:'',d.windows_build?'Windows build: '+d.windows_build:'',d.docker_os?'Docker engine OS type: '+d.docker_os:'',d.docker_server_version?'Docker Engine version: '+d.docker_server_version:'',d.compose_version?'Docker Compose version: '+d.compose_version:'',d.docker_wsl_engine?'Docker Desktop WSL 2 engine setting: '+d.docker_wsl_engine:'',d.wsl_status?'WSL version/status:\n'+d.wsl_status:''].filter(Boolean).join('\n')||'No host GPU details were reported.';$('#cuda-docker-output').textContent=d.docker_output||'No Docker error output is available.';$('#cuda-test-command').textContent=d.test_command||'The GPU test command is unavailable until an NVIDIA GPU is detected.';let steps=$('#cuda-next-steps');steps.replaceChildren();for(const step of d.next_steps||[]){let li=document.createElement('li');li.textContent=step;steps.appendChild(li)}}
function focusPanel(selector){const target=document.querySelector(selector);if(!target)return;target.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'center'});target.classList.remove('attention');void target.offsetWidth;target.classList.add('attention');target.setAttribute('tabindex','-1');target.focus({preventScroll:true});if(selector==='#model-panel')window.setTimeout(()=>document.querySelector('#model')?.focus(),450);window.setTimeout(()=>target.classList.remove('attention'),1900)}
document.addEventListener('click',event=>{const link=event.target.closest('a.status-card');if(!link)return;const target=document.querySelector(link.getAttribute('href'));if(!target)return;event.preventDefault();target.scrollIntoView({behavior:'smooth',block:'center'});history.replaceState(null,'',link.getAttribute('href'));target.classList.remove('attention');void target.offsetWidth;target.classList.add('attention');target.setAttribute('tabindex','-1');target.focus({preventScroll:true});window.setTimeout(()=>target.classList.remove('attention'),1900)})
async function get(path){let r=await fetch(path);return r.json()}
async function post(path,data){let r=await fetch(path,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(data||{})});return r.json()}
function status(s) {
  window.currentStatus = s;
  if (!imageChoiceInitialized) {
    $('#profile').value = s.backend_profile || 'cpu';
    $('#mode').value = s.image_mode || 'prebuilt';
    imageChoiceInitialized = true;
  }
  if (backendChoicePending && s.backend_profile === $('#profile').value && s.image_mode === $('#mode').value) {
    backendChoicePending = false;
  }
  if (modelChoicePending && s.model && $('#model').value.trim() === s.model) {
    modelChoicePending = false;
  }
  if (!contextChoiceInitialized) {
    const current = String(s.context || '8192');
    const hasPreset = [...$('#context-preset').options].some(option => option.value === current);
    $('#context-preset').value = hasPreset ? current : 'custom';
    if (!hasPreset) {
      $('#context').value = current;
      $('#context').classList.remove('hidden');
    }
    contextChoiceInitialized = true;
  }

  const needsImage = !s.image_installed || backendChoicePending;
  const needsModel = !s.model && !s.router_mode;
  const modelSelectionPending = Boolean(modelChoicePending && $('#model').value.trim() !== (s.model || ''));
  const dockerReady = String(s.docker || '').startsWith('Ready');
  const cudaReady = Boolean(s.cuda_ready);
  const selectedProfile = $('#profile').value || s.backend_profile || 'cpu';
  const selectedMode = $('#mode').value || s.image_mode || 'prebuilt';
  const driverParts = String(s.nvidia_driver || '').match(/\d+/g) || [];
  const prebuiltDriverTooOld = selectedProfile === 'cuda' && selectedMode === 'prebuilt' && driverParts.length >= 2 && (Number(driverParts[0]) < 572 || (Number(driverParts[0]) === 572 && Number(driverParts[1]) < 61));
  const systemReady = dockerReady && !s.compose_issue && (selectedProfile !== 'cuda' || (cudaReady && !prebuiltDriverTooOld));
  const serviceReady = !needsImage && !needsModel && systemReady;
  const serviceActive = Boolean(s.service_running);
  const serviceRunning = serviceActive && s.service_state === 'RUNNING';
  const serviceFailed = s.service_state === 'FAILED';
  const serviceStarting = serviceActive && s.service_state === 'STARTING';
  const serviceHref = needsImage ? '#backend-panel' : needsModel ? '#model-panel' : '#service-panel';
  const modelValue = s.router_mode ? 'Model library' : s.model || 'Not selected';
  const imageMismatch = Boolean(s.running_image && s.image_installed && s.running_image !== s.image);
  const routerMismatch = serviceRunning && s.router_mode !== s.running_router_mode;
  const contextMismatch = serviceActive && s.running_context !== s.context;
  const serviceNeedsRestart = serviceRunning && (imageMismatch || routerMismatch || contextMismatch);
  const restartDetail = contextMismatch && routerMismatch
    ? 'Restart llama.cpp to apply the saved context window and model library settings.'
    : contextMismatch ? 'Restart llama.cpp to apply the saved context window of ' + s.context + ' tokens.'
    : routerMismatch ? 'Restart llama.cpp to apply the saved model library setting.'
    : '';
  const imageDetail = backendChoicePending
    ? 'Selection changed; install to apply'
    : !s.image_installed
    ? 'Selected image missing: ' + s.image
    : imageMismatch
      ? 'Running service uses ' + s.running_image + '; restart to switch'
      : s.image;
  const modelDetail = modelSelectionPending
    ? 'New choice is in the field; download to apply'
    : s.router_mode && !s.model
    ? 'Models load on demand'
    : s.port
      ? 'Host port ' + s.port
      : 'Choose a model to start';

  const backendState = needsImage ? 'pending' : 'ok';
  const backendLabel = backendChoicePending ? 'Apply changes' : needsImage ? 'Install image' : 'Installed';
  const modelState = needsImage ? 'neutral' : needsModel || modelSelectionPending ? 'pending' : 'ok';
  const modelLabel = needsImage ? 'After image' : modelSelectionPending ? 'Review selection' : needsModel ? 'Choose model' : s.router_mode && !s.model ? 'Router ready' : 'Configured';
  const systemLabel = !dockerReady ? 'Docker needed' : s.compose_issue ? 'Compose issue' : selectedProfile === 'cuda' && !cudaReady ? 'CUDA needed' : prebuiltDriverTooOld ? 'Driver update' : 'Checks passed';
  const systemState = systemReady ? 'ok' : !dockerReady || s.compose_issue ? 'error' : 'pending';
  const serviceState = serviceFailed ? 'error' : serviceNeedsRestart ? 'pending' : serviceRunning ? 'ok' : serviceStarting ? 'pending' : serviceReady ? 'ok' : 'pending';
  const serviceLabel = serviceFailed ? 'Failed' : serviceNeedsRestart ? 'Restart to apply' : serviceRunning ? 'Running' : serviceStarting ? 'Starting' : needsImage ? 'Needs image' : needsModel ? 'Needs model' : !systemReady ? 'Check system' : 'Ready to start';
  const serviceHeadline = serviceNeedsRestart ? 'Running · restart required' : serviceRunning ? 'Service is running' : serviceFailed ? 'Service needs attention' : serviceStarting ? 'Model is loading' : serviceReady ? 'Ready to start' : 'Setup in progress';
  const serviceDetail = restartDetail || (serviceNeedsRestart ? 'The running service uses ' + s.running_image + '. Restart to apply ' + s.image + '.' : serviceRunning ? (s.service_detail || 'The server is online and accepting requests.') : serviceFailed ? (s.service_detail || 'Review the latest activity output for the startup error.') : serviceStarting ? (s.service_detail || 'The model is loading; wait for startup to complete.') : !systemReady ? (s.compose_issue ? 'Docker Compose needs attention: ' + s.compose_issue : selectedProfile === 'cuda' ? 'CUDA checks are not passing. Review the GPU diagnostics below.' : 'Docker is not ready. Review the system requirements below.') : s.service_detail || (needsImage ? 'Install the selected server image first.' : needsModel ? 'Choose a model to continue.' : 'Review the system checks below.'));
  const backendHeadline = backendChoicePending ? selectedProfile.toUpperCase() + ' · ' + (selectedMode === 'prebuilt' ? 'Official image' : 'Source build') : s.backend || selectedProfile.toUpperCase();
  const modelHeadline = modelValue;
  const systemHeadline = dockerReady ? (selectedProfile === 'cuda' ? (s.gpu || 'CUDA GPU') : 'Docker is ready') : (s.docker || 'Docker unavailable');
  const systemDetail = selectedProfile === 'cuda' ? (s.cuda_detail || s.gpu || 'CUDA readiness is unavailable.') : (s.compose_issue || 'Docker and Compose are ready; GPU access is optional in CPU mode.');
  const searchService = s.searxng || {};
  const selectedSearchProfile = searchProfiles.find(item => String(item.Label || '') === $('#search-target').value) || searchProfiles[0];
  const searchConfigured = Boolean(selectedSearchProfile?.Configured);
  const searchCardState = searchProfilesLoading ? 'neutral' : searchService.running ? (searchConfigured ? 'ok' : 'pending') : searchService.state === 'unavailable' ? 'error' : 'neutral';
  const searchCardLabel = searchProfilesLoading ? 'Checking profile' : searchConfigured ? (searchService.running ? 'Configured' : 'Service stopped') : searchService.running ? 'Ready to install' : searchService.state === 'unavailable' ? 'Docker needed' : 'Optional';
  const searchCardHeadline = searchConfigured ? 'OpenCode profile configured' : searchService.running ? 'SearXNG is running' : 'Set up local web search';
  const searchCardDetail = searchConfigured ? (searchService.running ? 'Restart OpenCode and confirm the MCP in /mcps.' : 'Start SearXNG before using the configured connection.') : searchService.running ? 'Choose an OpenCode profile, then select Install.' : 'Start SearXNG, then install Web Search for an OpenCode profile.';
  const statusMarkup =
    statusCard('#requirements-panel','Docker / GPU','00',systemState,systemLabel,systemHeadline,systemDetail,systemReady?'System ready':'Review system checks') +
    statusCard('#backend-panel','Backend','01',backendState,backendLabel,backendHeadline,imageDetail || 'No image selected',needsImage?'Review server image':'View installed image') +
    statusCard(needsImage?'#backend-panel':'#model-panel','Model','02',modelState,modelLabel,modelHeadline,modelDetail,needsImage?'Install image first':needsModel?'Choose a model':'View model settings') +
     statusCard(serviceHref,'Service','03',serviceState,serviceLabel,serviceHeadline,serviceDetail,serviceRunning?serviceNeedsRestart?'Restart the service':'Open service controls':serviceFailed?'Review activity':serviceReady?'Start the service':needsImage?'Install server image':needsModel?'Choose a model':'Review system checks') +
     statusCard('#web-search-panel','Web search','04',searchCardState,searchCardLabel,searchCardHeadline,searchCardDetail,'Manage web search');
  if ($('#status').innerHTML !== statusMarkup) $('#status').innerHTML = statusMarkup;
  const overall = $('#global-readiness');
  const overallLabel = $('#global-readiness-label');
  const selectionNeedsApply = backendChoicePending || modelSelectionPending;
  overall.className = 'global-readiness ' + (serviceFailed ? 'failed' : serviceNeedsRestart || selectionNeedsApply || !serviceReady && !serviceRunning && !serviceStarting ? 'attention' : 'ready');
  overallLabel.textContent = serviceFailed ? 'Service needs attention' : serviceNeedsRestart ? 'Restart to apply changes' : backendChoicePending ? 'Apply backend selection' : modelSelectionPending ? 'Review model selection' : serviceRunning ? 'Service running' : serviceStarting ? 'Service starting' : serviceReady ? 'Ready to start' : systemReady ? 'Setup in progress' : 'Check requirements';
  setReadiness('backend-readiness',needsImage?'pending':'ok',backendChoicePending?'Apply changes':needsImage?'Install image':'Installed');
  setReadiness('model-readiness',needsImage?'neutral':needsModel||modelSelectionPending?'pending':'ok',needsImage?'After image':modelSelectionPending?'Review selection':needsModel?'Choose model':s.router_mode&&!s.model?'Router ready':'Configured');
  setReadiness('service-readiness',serviceState,serviceLabel);
  setReadiness('system-readiness',systemState,systemLabel);
  $('#docker-readiness').textContent = s.docker || 'Status unavailable';
  $('#gpu-readiness').textContent = selectedProfile === 'cuda' ? (s.cuda_detail || s.gpu || 'Status unavailable') : 'Not required for the CPU backend';
  renderCudaDiagnostics(s.cuda_diagnostics);
  $('#requirements-guidance').textContent = !dockerReady
    ? 'Docker is not ready. Installations and service actions are blocked until the Linux Docker Engine and Compose v2 checks pass.'
    : s.compose_issue
      ? 'Docker is running, but the saved Compose configuration failed validation: ' + s.compose_issue + ' The chosen profile and image are checked again before install.'
    : selectedProfile === 'cuda' && !cudaReady
      ? 'CUDA is not ready: ' + (s.cuda_detail || 'Docker GPU access was not verified.') + ' Switch to CPU, or fix the NVIDIA/WSL/Docker setup and retry.'
      : prebuiltDriverTooOld
        ? 'Docker can access the GPU, but this prebuilt CUDA image needs NVIDIA driver 572.61 or newer; detected ' + s.nvidia_driver + '. Update the Windows driver or choose Build from source before installing.'
      : selectedProfile === 'cuda'
        ? 'CPU checks and the Docker CUDA smoke test passed. The image source is checked again before any build starts.'
        : 'Base checks passed: Linux Docker Engine and Compose v2. The exact configuration and image source for your selection are checked before any build starts.';
  $('#image-guidance').textContent = needsImage
    ? backendChoicePending
      ? 'Apply your selected backend and image here before choosing or downloading a model.'
      : 'Install the selected server image here before downloading a model.'
    : 'Step 1 complete. The selected server image is installed; continue to Step 2.';
  $('#image-form button[type=submit]').textContent = backendChoicePending ? 'Install selected image' : needsImage ? 'Install server image' : 'Reinstall selected image';
  if (needsImage && !$('#model-feedback').textContent.startsWith('Selected example filled the field.')) {
    $('#model-feedback').textContent = 'Step 1 is required: install the server image above. Then choose a model and download it.';
  } else if ($('#model-feedback').textContent.startsWith('Step 1 is required:') || $('#model-feedback').textContent.startsWith('Nothing was downloaded.') || $('#model-feedback').textContent.startsWith('Install the server image in Step 1 first.') || $('#model-feedback').textContent.startsWith('Install the selected server image in Step 1')) {
    $('#model-feedback').textContent = 'Step 1 complete. Choose an example to fill the model field, then click Download & start.';
  }
  $('#service-guidance').textContent = needsImage
    ? 'Install the server image in Step 1 first.'
      : imageMismatch
        ? 'The selected image is ready, but the running service uses ' + s.running_image + '. Restart the service to apply it.'
      : needsModel
        ? 'Choose a model in Step 2. Download & start fetches it if needed, then starts the service; it is ready after the model loads.'
        : s.router_mode && !s.model
          ? 'Router mode is enabled. Start now, then load a model afterward.'
          : 'Model selected. Start or restart; an uncached model downloads while the service starts.';
  $('[data-action="start"]').textContent = s.service_running ? 'Service already running' : needsImage ? 'Install image first' : needsModel ? 'Choose model first' : 'Start service';
  if (s.router_mode && !needsImage && !modelChoicePending) {
    $('#model-feedback').textContent = 'Add a model to the shared library, then choose it in OpenCode’s /models menu.';
  }
  $('#model-form button[type=submit]').textContent = s.router_mode ? 'Download to library' : s.service_running ? 'Download & switch model' : 'Download & start';
  renderContextStatus(s);
  if (s.service_running) $('#service-guidance').textContent = restartDetail || (s.service_state === 'STARTING'
    ? 'The service is starting. Wait for the model to finish loading, or use Stop or Restart.'
    : 'The service is already running. Use Stop or Restart below; Start is unavailable while it is running.');

  const links = [];
  if (s.port) {
    links.push('<a href="http://localhost:' + s.port + '/" target="_blank" rel="noopener">Open llama.cpp chat</a>');
    links.push('<a href="http://localhost:' + s.port + '/v1/models" target="_blank" rel="noopener">Model API</a>');
  }
  $('#service-links').innerHTML = links.join(' | ') || '<span class="muted small">Start the service to see its browser links.</span>';
  const search = s.searxng || {};
  const searchRunning = Boolean(search.running);
  const searchState = String(search.state || 'checking');
  const searchLabel = $('#searxng-state');
  searchLabel.textContent = searchState === 'not installed' ? 'Not installed' : searchState === 'unavailable' ? 'Docker unavailable or status unknown' : searchState[0].toUpperCase() + searchState.slice(1);
  searchLabel.className = 'value ' + (searchRunning ? 'good' : searchState === 'unavailable' ? 'bad' : 'warn');
  setReadiness('searxng-readiness',searchRunning?'ok':searchState==='unavailable'?'error':searchState==='not installed'?'neutral':'pending',searchRunning?'Running':searchState==='unavailable'?'Docker needed':searchState==='not installed'?'Not installed':'Stopped');
  $('#searxng-address').innerHTML = searchRunning
    ? 'Local search page: <a href="' + esc(search.url) + '" target="_blank" rel="noopener">' + esc(search.url) + '</a>'
    : 'SearXNG is separate from the llama.cpp model service.';
  const searchStart = $('[data-action="searxng-start"]');
  searchStart.textContent = searchRunning ? 'SearXNG already running' : searchState === 'not installed' ? 'Install & start SearXNG' : 'Start SearXNG';
  searchStart.disabled = busy || actionPending || searchRunning || searchState === 'unavailable';
  $('[data-action="searxng-stop"]').disabled = busy || actionPending || !searchRunning;
  $('[data-action="searxng-restart"]').disabled = busy || actionPending || !searchRunning;
  const states = Object.entries(s.integrations || {});
  $('#integration-status').innerHTML = states.length
    ? states.map(([key, value]) => '<div class="' + (value.ok ? 'good' : 'bad') + '"><b>' + esc(key) + '</b>: ' + esc(value.message) + '</div>').join('')
    : 'No integration operation has run in this session.';
  renderDownloadCheckpoints(s.download_checkpoints || []);
  updatePrimaryStep();
  if (searchProfiles.length) updateSearchProfileReadiness();
}
function renderDownloadCheckpoints(models) {
  const panel = $('#model-resume');
  const list = $('#model-resume-list');
  panel.classList.toggle('hidden', !models.length);
  const key = JSON.stringify(models);
  if (list.dataset.models === key) return;
  list.dataset.models = key;
  list.replaceChildren();
  for (const model of models) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = 'Resume ' + model;
    button.onclick = () => action('model', {model});
    list.append(button);
  }
  syncActionButtons();
}
function contextNextStep(s) {
  if (s.service_running && s.running_context === s.context) return null;
  if (!String(s.docker || '').startsWith('Ready')) {
    return {panel: '#requirements-panel', label: 'Review requirements', detail: 'Get Docker ready, then start llama.cpp to apply it.'};
  }
  if (!s.image_installed || backendChoicePending) {
    return {panel: '#backend-panel', label: 'Go to server image', detail: 'Install the server image in Step 1, then start llama.cpp to apply it.'};
  }
  if (!s.model && !s.router_mode) {
    return {panel: '#model-panel', label: 'Go to model setup', detail: 'Choose a model in Step 2 and start llama.cpp to apply it.'};
  }
  return s.service_running
    ? {panel: '#service-panel', label: 'Go to Restart service', detail: 'Choose Restart service to apply it. This interrupts active requests.'}
    : {panel: '#service-panel', label: 'Go to Start service', detail: 'Choose Start service to apply it.'};
}
function renderContextStatus(s) {
  const tokens = Number(s.context).toLocaleString();
  const next = contextNextStep(s);
  const settingsMessage = next ? 'Saved context: ' + tokens + ' tokens. ' + next.detail
    : 'The running service is configured for ' + tokens + ' tokens.';
  const feedback = $('#context-next-step');
  if (feedback.textContent !== settingsMessage) feedback.textContent = settingsMessage;
  const jump = $('#context-go-to-service');
  jump.classList.toggle('hidden', !next);
  if (next) jump.textContent = next.label;
  const contextSavedHere = savedContextThisSession === Number(s.context);
  const highlightStart = contextSavedHere && next?.panel === '#service-panel' && !s.service_running;
  const highlightRestart = Boolean(s.service_running && s.running_context !== s.context && next?.panel === '#service-panel');
  $('[data-action="start"]').classList.toggle('context-next-action', highlightStart);
  $('[data-action="restart"]').classList.toggle('context-next-action', highlightRestart);
  const serviceMessage = $('#service-context');
  serviceMessage.hidden = false;
  serviceMessage.textContent = s.service_running && s.running_context !== s.context
    ? 'Context in current service: ' + Number(s.running_context).toLocaleString() + ' tokens. Saved: ' + tokens + ' tokens.'
    : s.service_running ? 'Service context setting: ' + tokens + ' tokens.' +
      (contextSavedHere && s.service_state === 'RUNNING' ? ' If an existing OpenCode chat still shows the old limit, open a fresh chat.' : '')
    : 'Context on next start: ' + tokens + ' tokens.';
}
function finishContextSave(o) {
  if (!contextSave || o.started !== contextSave.started || o.running) return;
  if (o.success !== true) { contextSave = null; return; }
  const s = window.currentStatus;
  if (!s || Number(s.context) !== contextSave.tokens) return;
  savedContextThisSession = contextSave.tokens;
  contextSave = null;
  const next = contextNextStep(s);
  renderContextStatus(s);
  if (next) focusPanel(next.panel);
}
$('#context-go-to-service').onclick = () => {
  const next = contextNextStep(window.currentStatus || {});
  if (next) focusPanel(next.panel);
};
function updatePrimaryStep() {
  const s = window.currentStatus || {};
  const imageButton = $('#image-form button[type=submit]');
  const modelButton = $('#model-form button[type=submit]');
  const startButton = $('[data-action="start"]');
  [imageButton, modelButton, startButton].forEach(button => button.classList.remove('primary'));
  if (!s.image_installed || backendChoicePending) imageButton.classList.add('primary');
  else if ((!s.model && !s.router_mode) || modelChoicePending) modelButton.classList.add('primary');
  else if (!s.service_running) startButton.classList.add('primary');
}
function syncActionButtons(){const running=Boolean(window.currentStatus?.service_running),searchRunning=Boolean(window.currentStatus?.searxng?.running),searchUnavailable=window.currentStatus?.searxng?.state==='unavailable';$$('button').forEach(b=>{if(b.id!=='copy-log'&&b.id!=='clear-log'){if(b.dataset.integration){b.disabled=busy||actionPending||b.dataset.ready==='false';return}const action=b.dataset.action;if(action?.startsWith('searxng-')){const name=action.slice('searxng-'.length);b.disabled=busy||actionPending||(name==='start'&&(searchRunning||searchUnavailable))||(['stop','restart'].includes(name)&&!searchRunning);return}b.disabled=busy||actionPending||(action==='start'&&running)||(['stop','restart'].includes(action)&&!running)}})}
function updateSearchProfileReadiness() {
  const select = $('#search-target');
  const profile = searchProfiles.find(item => String(item.Label || item.Id || item.Distro) === select.value) || searchProfiles[0];
  const install = $('[data-integration="web-search-install"]');
  const repair = $('[data-integration="web-search-repair"]');
  const undo = $('[data-integration="web-search-undo"]');
  if (searchProfilesLoading) {
    for (const button of [install, repair, undo]) button.dataset.ready = 'false';
    setReadiness('web-search-readiness', 'neutral', 'Checking profile');
    syncActionButtons();
    return;
  }
  const installed = Boolean(profile?.Configured);
  undo.dataset.ready = String(installed);
  const service = window.currentStatus?.searxng || {};
  const serviceRunning = Boolean(service.running);
  if (!profile) {
    $('#search-profile-readiness').textContent = searchProfilesError || 'No OpenCode profiles were found. Install or open OpenCode, then refresh profiles.';
    setReadiness('web-search-readiness', service.state === 'unavailable' ? 'error' : 'neutral', service.state === 'unavailable' ? 'Docker needed' : 'Choose profile');
    install.dataset.ready = 'false';
    repair.dataset.ready = 'false';
    syncActionButtons();
    return;
  }
  const host = searchProfiles.find(item => item.Label === 'Windows') || searchProfiles[0];
  const hostReady = window.searchProfilePlatform === 'windows' ? host?.Docker === 'Available' : profile.Docker === 'Available';
  const openCodeReady = ['CLI available', 'Desktop available', 'Config found', 'desktop profile found'].includes(profile.OpenCode);
  const requirementsReady = hostReady && openCodeReady && profile.Docker === 'Available' && profile.Python === 'Available' && !profile.Conflict;
  const canConnect = serviceRunning && requirementsReady;
  const blockers = [];
  if (service.state === 'unavailable' || !hostReady) blockers.push('Docker Desktop is unavailable on Windows. Start it, verify docker info in Windows PowerShell, then refresh profiles.');
  else if (profile.Docker !== 'Available') blockers.push(String(profile.Label).startsWith('WSL:') ? 'Windows Docker Desktop could not be reached from this WSL user. Check WSL Windows app interop; Linux Docker and Docker Desktop WSL Integration are not required.' : 'Docker is unavailable in this profile. Start Docker and verify docker info.');
  if (!serviceRunning) blockers.push(installed ? 'Start SearXNG before repairing the connection.' : 'Start SearXNG in Step 1, then choose Install.');
  if (!openCodeReady) blockers.push(profile.Label === 'Windows' ? 'Open or install OpenCode Desktop, or install the CLI, then refresh profiles.' : 'OpenCode was not found for this WSL user. Switch to the user that has OpenCode, then refresh profiles.');
  if (profile.Python !== 'Available') blockers.push(profile.Label === 'Windows' ? 'The manager Python environment is missing. Restart it from start.bat, then refresh profiles.' : 'Python 3 is required for safe config updates in this WSL profile. Install it, then refresh profiles.');
  if (profile.Conflict) blockers.push('Another OpenCode MCP entry already uses llama-cpp-web-search. Rename or remove that entry before connecting.');
  let note = blockers.join(' ');
  if (installed) note += (note ? ' ' : '') + 'Web Search is installed for this profile. Repair checks the connection. Undo removes the OpenCode integration.';
  else if (!note) note = 'Web Search is not installed for this profile. Choose Install to add it.';
  $('#search-profile-readiness').textContent = note;
  const readinessState = canConnect ? (profile.Configured ? 'ok' : 'pending') : serviceRunning && !requirementsReady ? 'error' : 'pending';
  const readinessLabel = installed ? (serviceRunning ? 'Installed' : 'Installed · SearXNG stopped') : canConnect ? 'Ready to install' : serviceRunning ? 'Needs attention' : 'Start SearXNG first';
  setReadiness('web-search-readiness', readinessState, readinessLabel);
  install.dataset.ready = String(canConnect && !installed);
  repair.dataset.ready = String(canConnect && installed);
  syncActionButtons();
}
async function loadSearchProfiles(force = false) {
  const request = ++searchProfilesRequest;
  searchProfilesLoading = true;
  const readiness = $('#search-profile-readiness');
  const select = $('#search-target');
  readiness.textContent = 'Checking OpenCode, Docker, and Python for each profile...';
  select.disabled = true;
  updateSearchProfileReadiness();
  try {
    const data = await get('/api/web-search/profiles' + (force ? '?refresh=1' : ''));
    if (request !== searchProfilesRequest) return;
    window.searchProfilePlatform = data.platform || 'linux';
    searchProfilesError = data.error || '';
    searchProfiles = Array.isArray(data.profiles) ? data.profiles : [];
    const previous = select.value;
    select.replaceChildren();
    for (const profile of searchProfiles) {
      const option = document.createElement('option');
      option.value = String(profile.Label || '');
      const configState = profile.Configured ? 'MCP configured' : (profile.OpenCode || 'OpenCode missing');
      option.textContent = profile.Label + ' - ' + configState + ' - Docker ' + (profile.Docker || 'unknown') + ' - Python ' + (profile.Python || 'unknown') + (profile.Conflict ? ' - name conflict' : '');
      select.appendChild(option);
    }
    if (searchProfiles.some(item => item.Label === previous)) select.value = previous;
  } catch (error) {
    if (request !== searchProfilesRequest) return;
    searchProfilesError = 'Could not check profiles. Use Refresh profiles to try again.';
    searchProfiles = [];
  } finally {
    if (request === searchProfilesRequest) {
      searchProfilesLoading = false;
      select.disabled = !searchProfiles.length;
      updateSearchProfileReadiness();
      if (window.currentStatus) status(window.currentStatus);
    }
  }
}
function updateOpenCodeProfileReadiness() {
  const select = $('#target');
  const profile = openCodeProfiles.find(item => item.Id === select.value) || openCodeProfiles[0];
  const detected = Boolean(profile?.OpenCode && profile.OpenCode !== 'Not detected');
  if (profile) select.value = profile.Id;
  $('#opencode-profile-readiness').textContent = profile
    ? profile.Label + ' selected · ' + (profile.OpenCode || 'OpenCode not detected') +
      (profile.Configured ? ' · llama.cpp integration configured' : '') +
      '. Restart OpenCode after connecting or undoing an integration.'
    : openCodeProfilesError || 'No OpenCode profile was detected. Install or open OpenCode, then refresh profiles.';
  setReadiness('opencode-readiness',profile?.Configured?'ok':'neutral',profile?.Configured?'Connected':detected?'Available':'Optional');
  $$('[data-integration="opencode"],[data-integration="rag"],[data-integration="rag-undo"]')
    .forEach(button => button.dataset.ready = String(detected));
  $('[data-integration="opencode-undo"]').dataset.ready = String(Boolean(profile?.Configured));
  syncActionButtons();
}
async function loadOpenCodeProfiles(force=false){const select=$('#target'),readiness=$('#opencode-profile-readiness');readiness.textContent='Checking Windows, macOS, Linux, and WSL OpenCode profiles…';select.disabled=true;try{const data=await get('/api/opencode/profiles'+(force?'?refresh=1':''));openCodeProfilesError=data.error||'';openCodeProfiles=Array.isArray(data.profiles)?data.profiles:[];const previous=select.value;select.replaceChildren();for(const profile of openCodeProfiles){const option=document.createElement('option');option.value=profile.Id;option.textContent=profile.Label+' · '+(profile.OpenCode||'OpenCode profile')+(profile.Configured?' · llama.cpp connected':'');select.appendChild(option)}if(openCodeProfiles.some(item=>item.Id===previous))select.value=previous;select.disabled=!openCodeProfiles.length;updateOpenCodeProfileReadiness()}catch(e){openCodeProfilesError='Could not check OpenCode profiles. Use Refresh profiles to try again.';openCodeProfiles=[];updateOpenCodeProfileReadiness()}}
function backendSelectionChanged() {
  const s = window.currentStatus || {};
  backendChoicePending = !s.backend_profile || $('#profile').value !== s.backend_profile || $('#mode').value !== s.image_mode;
  if (window.currentStatus) status(s);
  else updatePrimaryStep();
}
function emphasizeModelStep() {
  if (!window.currentStatus?.image_installed || backendChoicePending) return;
  modelChoicePending = true;
  status(window.currentStatus);
}
$('#profile').onchange = backendSelectionChanged;
$('#mode').onchange = backendSelectionChanged;
$('#model').addEventListener('input', emphasizeModelStep);
document.addEventListener('click', event => {
  if (event.target.closest('[data-example-model]')) emphasizeModelStep();
});
let diagnosticOperation = null;
function operation(o){const blocked=o.status==='blocked';busy=!!o.running;if(actionPending&&(o.running||o.success!==null||blocked))actionPending=false;let e=$('#operation');e.className='op '+(o.running?'running':blocked?'blocked':o.success===true?'done':o.success===false?'failed':'');e.style.color=blocked?'var(--amber)':'';if(o.success===false)e.title='The latest details stay visible here; open Live Activity for the full log.';let detail=o.latest?' - '+o.latest:'';let elapsed=o.elapsed?' ('+Math.floor(o.elapsed)+'s)':'';e.textContent=o.running?'Working: '+o.name+elapsed+detail:blocked?'Not started: '+o.latest:o.success===true?o.name+': completed successfully'+detail:o.success===false?'Failed: '+(o.latest&&o.latest!=='Starting'?o.latest:'Open Live Activity for details.'):o.name||'Ready.';if(actionNotice&&Date.now()<actionNoticeUntil){e.className='op failed';e.style.color='';e.textContent=actionNotice}else if(Date.now()>=actionNoticeUntil)actionNotice='';const led=$('#activity-led');led.className='activity-led '+(actionNotice&&Date.now()<actionNoticeUntil?'failed':o.running?'running':o.success===true?'done':o.success===false?'failed':blocked?'blocked':'');if(!o.running && o.success!==null && diagnosticOperation!==o.started && /Installing Web Search|Repairing Web Search|Connecting Web Search|Configuring opencode|Configuring rag|Undoing /.test(o.name||"")){diagnosticOperation=o.started;if(o.name.includes('Web Search'))loadSearchProfiles(true);else loadOpenCodeProfiles();scanDiagnostics()}finishContextSave(o);syncActionButtons()}
function models(items){$('#model-files').innerHTML=items.length?items.map(m=>`<div class="file-row ${m.downloaded?'downloaded':'manual'}"><span class="file-meta"><b>${m.downloaded?'DOWNLOADED':'MANUAL'}</b> · ${esc(m.name)} <span class="muted">(${esc(m.category)} · ${esc(m.size)})</span></span>${m.downloaded?`<button class="file-delete" data-delete-model="${esc(m.name)}" data-delete-category="${esc(m.category)}">Delete file</button>`:''}</div>`).join(''):'No model files found yet.';$$('[data-delete-model]').forEach(b=>b.onclick=()=>{if(confirm('Delete this downloaded model file?'))action('delete-model',{name:b.dataset.deleteModel,category:b.dataset.deleteCategory})})}
function suggestions(items){$('#model-examples').innerHTML=items.length?items.map(m=>`<button type="button" data-example-model="${esc(m.model)}">Use ${esc(m.title)} <span class="muted">(${esc(m.size)})</span></button>`).join(''):'No examples available.';$$('[data-example-model]').forEach(b=>b.onclick=()=>{$('#model').value=b.dataset.exampleModel;const action=window.currentStatus?.router_mode?'Download to library':window.currentStatus?.service_running?'Download & switch model':'Download & start';$('#model-feedback').textContent='Selected example filled the field. Review it, then click '+action+' to continue.';$('#model').focus()})}
async function refresh(forceModels=false){if(refreshing)return;refreshing=true;try{let shouldLoadModels=forceModels||Date.now()-lastModelRefresh>15000;let [s,o,l,m,x]=await Promise.all([get('/api/status'),get('/api/operation'),get('/api/logs'),shouldLoadModels?get('/api/models'):Promise.resolve(null),suggestionsLoaded?Promise.resolve(null):get('/api/suggestions')]);status(s);if(m){models(m.items||[]);lastModelRefresh=Date.now()}if(x){suggestions(x.items||[]);suggestionsLoaded=true}operation(o);const logText=String(l.lines||'Waiting for activity.');$('#log').textContent=logText;const latest=logText.trim().split(/\r?\n/).filter(Boolean).slice(-1)[0]||'Waiting for activity.';const activityLine=o.running?(o.latest&&o.latest!=='Starting'?o.latest:'Working: '+(o.name||'the current operation')):latest;$('#activity-preview').textContent=activityLine;$('#activity-preview').title=activityLine;$('#log').scrollTop=$('#log').scrollHeight}catch(e){$('#operation').textContent='Dashboard connection lost. Refresh the page.';$('#activity-preview').textContent='The manager connection was lost; refresh this page to reconnect.';$('#activity-led').className='activity-led failed'}finally{refreshing=false}}
function announceActionError(message){actionNotice=message;actionNoticeUntil=Date.now()+15000;let e=$('#operation');e.className='op failed';e.textContent=message;$('#activity-led').className='activity-led failed'}
async function action(name,data){if(busy||actionPending)return;actionPending=true;syncActionButtons();const labels={'check-cuda':'Checking CUDA and Docker GPU access',install:'Installing the server image',model:window.currentStatus?.router_mode?'Downloading to the model library':'Downloading the model and starting the service',start:'Starting the service',stop:'Stopping the service',restart:'Restarting the service',context:'Saving service settings','web-search-install':'Installing Web Search in OpenCode','web-search-repair':'Repairing Web Search in OpenCode','web-search-undo':'Undoing Web Search','opencode-undo':'Undoing the model library','rag-undo':'Undoing Local RAG',opencode:'Connecting OpenCode','rag':'Setting up local RAG','searxng-start':'Installing or starting SearXNG','searxng-stop':'Stopping SearXNG','searxng-restart':'Restarting SearXNG',uninstall:'Removing the selected image','clear-cache':'Removing downloaded model files','delete-model':'Deleting the selected model'};$('#operation').className='op running';$('#operation').textContent='Sending request: '+(labels[name]||name);$('#activity-led').className='activity-led running';$('#activity-preview').textContent='Request sent. Live output will appear here as it arrives.';try{let r=await post('/api/action',Object.assign({action:name},data||{}));if(r.error){actionPending=false;await refresh(true);announceActionError(r.error);if(name.startsWith('web-search-')){focusPanel('#web-search-panel');loadSearchProfiles(true)}else if(name==='model'){$('#model-feedback').textContent=r.error;if(r.error.includes('Step 1'))focusPanel('#backend-panel');else focusPanel('#model-panel')}else if(['start','restart'].includes(name)){if(r.error.includes('Step 1'))focusPanel('#backend-panel');else if(r.error.includes('Step 2'))focusPanel('#model-panel')}syncActionButtons();return}if(name==='model'&&window.currentStatus?.router_mode){modelChoicePending=false}if(name==='context')contextSave={started:r.started,tokens:Number(data.context)};await refresh(true)}catch(e){actionPending=false;announceActionError('The request could not reach the manager. Check the connection and try again.');if(name.startsWith('web-search-'))focusPanel('#web-search-panel');syncActionButtons()}}
$$('[data-action]').forEach(b=>b.onclick=()=>{const name=b.dataset.action;if(name==='uninstall'&&!confirm('Remove the llama.cpp container and project images? Your .env file and all downloaded and manual model files will be kept.'))return;if(name==='start'&&window.currentStatus?.service_running){announceActionError('The service is already running. Use Stop or Restart instead.');return}if(['start','restart'].includes(name)){if(!window.currentStatus?.image_installed||backendChoicePending){focusPanel('#backend-panel');return}if(!window.currentStatus?.model&&!window.currentStatus?.router_mode){focusPanel('#model-panel');return}}action(name)});
$('#model-form').onsubmit=e=>{e.preventDefault();if(!window.currentStatus?.image_installed||backendChoicePending){$('#model-feedback').textContent='Nothing was downloaded. Complete Step 1 above by installing the selected server image, then return here.';focusPanel('#backend-panel');return}let model=$('#model').value.trim();if(!model){$('#model-feedback').textContent='Choose an example or enter a Hugging Face model repository first.';focusPanel('#model-panel');$('#model').focus();return}action('model',{model})};
$('#image-form').onsubmit=e=>{e.preventDefault();action('install',{profile:$('#profile').value,mode:$('#mode').value,allow_unverified:$('#install-allow-unverified').checked})};
$('#profile').onchange=backendSelectionChanged;$('#mode').onchange=backendSelectionChanged;
$('#recheck-cuda').onclick=()=>action('check-cuda');
$('#copy-cuda-test').onclick=async()=>{let command=window.currentStatus?.cuda_diagnostics?.test_command||'';if(!command){alert('The CUDA test command is not available until an NVIDIA GPU is detected.');return}try{await navigator.clipboard.writeText(command);alert('GPU test command copied. Run it in Windows PowerShell to verify the Docker GPU handoff.')}catch(e){prompt('Copy this GPU test command into Windows PowerShell:',command)}};
$('#context-preset').onchange=()=>{$('#context').classList.toggle('hidden',$('#context-preset').value!=='custom')};
$('#settings-form').onsubmit=e=>{e.preventDefault();let value=$('#context-preset').value==='custom'?$('#context').value:$('#context-preset').value;if(!value){announceActionError('Enter a custom context window between 512 and 1,048,576 tokens.');$('#context').focus();return}action('context',{context:value})};
$('#clear-cache').onclick=()=>{if(confirm('Remove downloaded model files? Manual models are kept.'))action('clear-cache')};
$('#copy-log').onclick=async()=>{let text=$('#log').textContent||'';try{await navigator.clipboard.writeText(text);alert('The complete activity log was copied.')}catch(e){let area=document.createElement('textarea');area.value=text;document.body.appendChild(area);area.select();document.execCommand('copy');area.remove();alert('The complete activity log was copied.')}};
$$('[data-integration]').forEach(b=>b.onclick=()=>action(b.dataset.integration,{target:b.dataset.integration.startsWith('web-search-')?$('#search-target').value.trim():$('#target').value.trim()}));
$('#search-target').onchange=()=>{updateSearchProfileReadiness();if(window.currentStatus)status(window.currentStatus)};$('#refresh-search-profiles').onclick=()=>loadSearchProfiles(true);$('#target').onchange=updateOpenCodeProfileReadiness;$('#refresh-opencode-profiles').onclick=()=>loadOpenCodeProfiles(true);
function renderDiagnosticReport(container, report) {
  container.innerHTML = '';
  for (const root of report.roots) {
    const path = document.createElement('p');
    path.className = 'muted small';
    path.style.overflowWrap = 'anywhere';
    path.textContent = root;
    container.append(path);
  }
  for (const check of report.checks) {
    const row = document.createElement('div');
    row.className = 'file-row';
    const line = document.createElement('div');
    const label = document.createElement('strong');
    label.textContent = check.name + ' · ' + check.status;
    label.className = ['Passed', 'Configured'].includes(check.status) ? 'good' : ['Failed', 'Incomplete'].includes(check.status) ? 'bad' : 'muted';
    const detail = document.createElement('div');
    detail.className = 'muted small';
    detail.style.whiteSpace = 'pre-wrap';
    detail.style.overflowWrap = 'anywhere';
    detail.textContent = check.detail;
    line.style.minWidth = '0';
    line.append(label, detail);
    row.append(line);
    container.append(row);
  }
}
async function scanDiagnostics(force = false) {
  const button = $('#refresh-diagnostics');
  const statusLine = $('#diagnostic-status');
  const list = $('#diagnostic-profiles');
  if (button.dataset.scanning === 'yes') return;
  button.dataset.scanning = 'yes';
  statusLine.textContent = 'Scanning Windows and Linux user profiles. WSL may take a moment to respond.';
  try {
    const data = await get('/api/integration-diagnostics' + (force ? '?refresh=1' : ''));
    if (data.error) throw new Error(data.error);
    list.replaceChildren();
    for (const profile of data.profiles) {
      const card = document.createElement('article');
      card.className = 'search-step';
      card.style.marginBottom = '12px';
      const title = document.createElement('h3');
      title.textContent = profile.label + ' · ' + profile.opencode;
      const report = document.createElement('div');
      renderDiagnosticReport(report, profile.report);
      const actions = document.createElement('div');
      actions.className = 'actions';
      const live = document.createElement('button');
      live.textContent = 'Run live checks';
      const feedback = document.createElement('p');
      feedback.className = 'muted small';
      feedback.setAttribute('role', 'status');
      live.onclick = async () => {
        live.disabled = true;
        feedback.textContent = 'Checking the model API, SearXNG, and OpenCode MCP. This may take up to a minute.';
        try {
          const result = await post('/api/integration-diagnostics', {profile:profile.id});
          if (result.error) throw new Error(result.error);
          renderDiagnosticReport(report, result.report);
          feedback.textContent = 'Live checks finished. Review each result above.';
        } catch (error) { feedback.textContent = error.message; }
        finally { live.disabled = false; }
      };
      actions.append(live);
      for (const file of profile.report.files) {
        const open = document.createElement('button');
        open.textContent = 'Open ' + file.path.split(/[\\/]/).pop();
        open.title = file.path;
        open.onclick = async () => {
          try {
            const result = await post('/api/integration-config-location', {profile:profile.id, file:file.key});
            if (result.error) throw new Error(result.error);
            feedback.textContent = result.path;
          } catch (error) { feedback.textContent = error.message; }
        };
        actions.append(open);
      }
      card.append(title, report, actions, feedback);
      list.append(card);
    }
    statusLine.textContent = data.profiles.length ? 'Profile files scanned. Run live checks to verify connectivity.' : 'No OpenCode profiles were found.';
    if (data.warning) statusLine.textContent += ' ' + data.warning;
  } catch (error) {
    statusLine.textContent = error.message;
  } finally { button.dataset.scanning = 'no'; }
}
$('#refresh-diagnostics').onclick = () => scanDiagnostics(true);
setTimeout(() => scanDiagnostics(), 0);
$('#reset').onclick=()=>{let removeModels=$('#remove-models').checked;let message='Full uninstall removes the project containers and images, all models downloaded by the tool, settings, generated RAG and search data, and app-managed OpenCode connections in Windows, the current macOS/Linux profile, and every registered WSL profile. A RAG-installed Python 3.12 package is removed only when its ownership record confirms the app installed it. ';message+=removeModels?'It will also permanently delete manually added model files.':'Manually added model files will be kept.';message+=' Modified or unrecognized OpenCode entries are left untouched. The project source and Git history remain.';if(confirm(message+' Continue?'))action('reset',{remove_models:removeModels})};$('#clear-log').onclick=()=>post('/api/logs/clear').then(()=>refresh());refresh(true);loadSearchProfiles();loadOpenCodeProfiles();setInterval(()=>refresh(false),4000);
</script></body></html>'''


class WebManager(Manager):
    """Manager variant that turns command output into dashboard log lines."""

    def __init__(self, sink: Callable[[str], None]) -> None:
        super().__init__()
        self._sink = sink

    def ask(self, prompt: str, default: str = "") -> str:
        # Browser operations run in workers and must never wait for terminal input.
        self._sink(f"Interactive prompt suppressed in browser mode; using safe default {default!r}. {prompt}")
        return default

    def say(self, value: str = "", color: str | None = None) -> None:
        self._sink(value)

    def read_key(self) -> str:
        return ""

    def run(self, args: list[str], *, capture: bool = False, quiet: bool = False, timeout: int | None = None):  # type: ignore[override]
        if capture or quiet:
            try:
                return subprocess.run(
                    args,
                    cwd=ROOT,
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=timeout,
                    check=False,
                )
            except FileNotFoundError:
                return subprocess.CompletedProcess(args, 127, "Command not found: " + args[0], "")
            except subprocess.TimeoutExpired as exc:
                output = exc.stdout or ""
                if isinstance(output, bytes):
                    output = output.decode("utf-8", errors="replace")
                return subprocess.CompletedProcess(args, 124, str(output) + "\nCommand timed out", "")
        try:
            process = subprocess.Popen(
                args,
                cwd=ROOT,
                text=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=1,
            )
        except FileNotFoundError:
            return subprocess.CompletedProcess(args, 127, "Command not found: " + args[0], "")
        lines: list[str] = []
        try:
            assert process.stdout is not None
            for line in process.stdout:
                lines.append(line)
                # ``capture=True`` is used by status/probe calls such as
                # docker inspect. Do not dump those internal JSON responses
                # into the user's activity log. Long-running operations use
                # capture=False and remain streamed line by line.
                if not quiet and not capture:
                    self._sink(line.rstrip())
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait()
            lines.append("Command timed out")
            if not quiet and not capture:
                self._sink("Command timed out")
            return subprocess.CompletedProcess(args, 124, "".join(lines), "")
        return subprocess.CompletedProcess(args, process.returncode or 0, "".join(lines), "")


class Dashboard:
    def __init__(self, network: bool, readiness_source: Manager | None = None) -> None:
        self.network = network
        self.log_lines: list[str] = []
        self.log_lock = threading.RLock()
        self.download_checkpoints_path = ROOT / "models" / ".web-downloads.json"
        self.operation_lock = threading.Lock()
        self.websearch_lock = threading.Lock()
        self._websearch_checked_at = 0.0
        self._websearch_status_cache: dict[str, Any] = {"state": "checking", "port": "8888", "url": "", "running": False}
        self.websearch_profiles_lock = threading.Lock()
        self._websearch_profiles_checked_at = 0.0
        self.opencode_profiles_lock = threading.Lock()
        self._opencode_profiles_checked_at = 0.0
        self.operation: dict[str, Any] = {"running": False, "name": "Manager open. Review CPU/CUDA readiness below.", "status": "idle", "success": None, "latest": "", "started": 0.0, "finished": 0.0}
        self.integration_state: dict[str, dict[str, Any]] = {}
        self.manager = WebManager(self.log)
        self._websearch_profiles_cache: dict[str, Any] = {"profiles": [], "error": "", "platform": "windows" if self.manager.windows else "linux"}
        self._opencode_profiles_cache: dict[str, Any] = {"profiles": [], "error": "", "platform": "windows" if self.manager.windows else "linux"}
        if readiness_source is not None:
            self.manager.gpu_cache = readiness_source.gpu_cache
            self.manager.gpu_error = readiness_source.gpu_error
            self.manager.cuda_diagnostics = dict(readiness_source.cuda_diagnostics)
            self.manager.startup_compose_issue = readiness_source.startup_compose_issue

    def log(self, value: str, *, update_operation: bool = True) -> None:
        text = str(value).rstrip()
        if not text:
            return
        with self.log_lock:
            for line in text.splitlines():
                self.log_lines.append(line)
            self.log_lines = self.log_lines[-600:]
        if update_operation:
            with self.operation_lock:
                if self.operation.get("running"):
                    self.operation["latest"] = text.splitlines()[-1]
                    self.operation["updated"] = time.time()

    def websearch_status(self, *, force: bool = False) -> dict[str, Any]:
        with self.websearch_lock:
            now = time.monotonic()
            if not force and now - self._websearch_checked_at < 5:
                return dict(self._websearch_status_cache)
            result = self.manager.docker("inspect", "llama-cpp-searxng", timeout=5)
            env_port = str(self.manager.env().get("SEARXNG_PORT", "8888"))
            state = "unavailable"
            port = env_port if env_port.isdigit() else "8888"
            running = False
            if result.returncode == 0:
                try:
                    entries = json.loads(result.stdout)
                    container = entries[0] if entries else {}
                    state = str((container.get("State") or {}).get("Status") or "unavailable").lower()
                    running = bool((container.get("State") or {}).get("Running"))
                    bindings = ((container.get("NetworkSettings") or {}).get("Ports") or {}).get("8080/tcp") or []
                    if bindings and str(bindings[0].get("HostPort", "")).isdigit():
                        port = str(bindings[0]["HostPort"])
                except (json.JSONDecodeError, TypeError, IndexError, AttributeError):
                    state = "unavailable"
            elif self.manager.docker("info", quiet=True, timeout=5).returncode != 0:
                state = "unavailable"
            else:
                state = "not installed"
            url = f"http://localhost:{port}" if running else ""
            self._websearch_status_cache = {"state": state, "port": port, "url": url, "running": running}
            self._websearch_checked_at = now
            return dict(self._websearch_status_cache)

    def websearch_profiles(self, *, force: bool = False) -> dict[str, Any]:
        with self.websearch_profiles_lock:
            now = time.monotonic()
            if not force and now - self._websearch_profiles_checked_at < 30:
                return dict(self._websearch_profiles_cache)
            helper = ROOT / "docker" / ("web-search.ps1" if self.manager.windows else "web-search.sh")
            command = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-StatusJson"]
                       if self.manager.windows else ["bash", str(helper), "--status-json"])
            try:
                result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=90, check=False)
                if result.returncode:
                    raise RuntimeError(result.stdout.strip() or result.stderr.strip() or "Could not inspect OpenCode profiles.")
                data = json.loads(result.stdout)
                profiles = data.get("Profiles", []) if isinstance(data, dict) else []
                if not isinstance(profiles, list):
                    raise ValueError("The profile check returned an unexpected response.")
                self._websearch_profiles_cache = {"profiles": profiles, "error": "", "platform": "windows" if self.manager.windows else "linux"}
            except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, ValueError, RuntimeError) as exc:
                self._websearch_profiles_cache = {"profiles": [], "error": " ".join(str(exc).split())[:500], "platform": "windows" if self.manager.windows else "linux"}
            self._websearch_profiles_checked_at = now
            return dict(self._websearch_profiles_cache)

    def opencode_profiles(self, *, force: bool = False) -> dict[str, Any]:
        with self.opencode_profiles_lock:
            now = time.monotonic()
            if not force and now - self._opencode_profiles_checked_at < 30:
                return dict(self._opencode_profiles_cache)
            helper = ROOT / "docker" / ("opencode-configure.ps1" if self.manager.windows else "opencode-configure.sh")
            command = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-ListTargetsJson"]
                       if self.manager.windows else ["bash", str(helper), "--list-targets-json"])
            try:
                result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=90, check=False)
                if result.returncode:
                    raise RuntimeError(result.stdout.strip() or result.stderr.strip() or "Could not inspect OpenCode profiles.")
                data = json.loads(result.stdout)
                profiles = data.get("Profiles", []) if isinstance(data, dict) else []
                if not isinstance(profiles, list):
                    raise ValueError("The profile check returned an unexpected response.")
                self._opencode_profiles_cache = {"profiles": profiles, "error": "", "platform": "windows" if self.manager.windows else "linux"}
            except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, ValueError, RuntimeError) as exc:
                self._opencode_profiles_cache = {"profiles": [], "error": " ".join(str(exc).split())[:500], "platform": "windows" if self.manager.windows else "linux"}
            self._opencode_profiles_checked_at = now
            return dict(self._opencode_profiles_cache)

    def snapshot(self) -> dict[str, Any]:
        container = self.manager.inspect()
        state = (container or {}).get("State", {})
        status, _ = self.manager.container_status(state) if container else ("NOT INSTALLED", "gray")
        health = str((state.get("Health") or {}).get("Status", "not available")).lower()
        port = self.manager.container_port(container) if container else ""
        profile, mode = self.manager.selected_backend(container)
        images = self.manager.installed_images()
        env = self.manager.env()
        selected_image = self.manager.image_for(profile, mode)
        image_installed = selected_image in images
        model = env.get("LLAMA_MODEL", "")
        router_mode = env.get("LLAMA_ROUTER_MODE", "false").lower() in ("true", "yes", "1", "on")
        if not container:
            if not image_installed:
                service_state = "IMAGE NOT INSTALLED"
                service_detail = "Install the server image in Step 1 to begin."
            elif not model and not router_mode:
                service_state = "IMAGE INSTALLED"
                service_detail = "Next choose a model in Step 2. Download & start downloads it, then starts the service."
            elif router_mode:
                service_state = "READY TO START"
                service_detail = "Router mode can start without a default model; load a model after the service starts."
            else:
                service_state = "READY TO START"
                service_detail = "Start the service. The selected model downloads during startup if it is not cached yet."
        elif health == "unhealthy" or status == "FAILED":
            service_state = "FAILED"
            service_detail = f"{status} - review the container output and retry."
        elif health == "starting":
            service_state = "STARTING"
            service_detail = "The model is loading; the service will be ready when startup completes."
        elif state.get("Running"):
            service_state = "RUNNING"
            service_detail = f"{status} - host port {port}." if port else f"{status} - no host port is published."
        else:
            service_state = status
            service_detail = f"{status} - choose Start service to run the installed container."
        gpu, gpu_status = self.manager.nvidia(check_docker=True)
        docker_issues = self.manager.docker_requirement_issues()
        cuda_ready = bool(gpu and gpu_status == "available")
        if cuda_ready:
            cuda_detail = f"PASS — Docker sees {gpu[0].get('name', 'the NVIDIA GPU')}"
        elif gpu and gpu_status == "unavailable":
            cuda_detail = f"BLOCKED - {self.manager.cuda_diagnostics.get('summary', 'Docker GPU test failed.')}"
        elif gpu:
            cuda_detail = "NOT CHECKED — Docker is unavailable, so GPU pass-through could not be tested."
        else:
            cuda_detail = f"UNAVAILABLE — {self.manager.gpu_error or 'No NVIDIA GPU/driver detected; CPU mode remains available.'}"
        return {
            "service_state": service_state,
            "service_running": bool(state.get("Running")) if container else False,
            "service_detail": service_detail,
            "backend": f"{profile.upper()} · {mode}",
            "image": selected_image if image_installed else f"Missing: {selected_image}",
            "running_image": ((container or {}).get("Config") or {}).get("Image", ""),
            "backend_profile": profile,
            "image_mode": mode,
            "image_installed": image_installed,
            "model": model,
            "router_mode": router_mode,
            "download_checkpoints": self.download_checkpoints(),
            "running_router_mode": self.manager.container_uses_router(container),
            "context": env.get("LLAMA_CTX", "8192"),
            "running_context": self.manager.container_env(container).get("LLAMA_CTX", "8192"),
            "port": port or env.get("LLAMA_PORT", ""),
            "docker": "Ready · Linux engine + Compose v2" if not docker_issues else docker_issues[0],
            "gpu": gpu[0].get("name", "NVIDIA GPU detected") if gpu else "CPU available",
            "nvidia_driver": gpu[0].get("driver", "") if gpu else "",
            "cuda_ready": cuda_ready,
            "cuda_detail": cuda_detail,
            "cuda_diagnostics": dict(self.manager.cuda_diagnostics),
            "compose_issue": self.manager.startup_compose_issue,
            "integrations": dict(self.integration_state),
            "searxng": self.websearch_status(),
        }

    def download_checkpoints(self) -> list[str]:
        try:
            models = json.loads(self.download_checkpoints_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [model for model in models if isinstance(model, str) and is_hf_model(model)] if isinstance(models, list) else []

    def save_download_checkpoints(self, models: list[str]) -> None:
        # Only the serialized web operation worker writes checkpoints. Replace
        # the previous file atomically so a crash cannot leave half a record.
        path = self.download_checkpoints_path
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
                temporary = Path(handle.name)
                json.dump(models, handle)
                handle.flush()
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def download_model(self, model: str) -> bool:
        manager = self.manager
        checkpoints = self.download_checkpoints()
        existing = [name for name in checkpoints if name.casefold() != model.casefold()]
        if len(existing) != len(checkpoints):
            self.log(f"Resuming {model}. Any files already downloaded will be reused when available.")
        self.save_download_checkpoints([model, *existing])
        if manager.router_enabled(manager.env()):
            if not manager.start_service():
                return False
            state = (manager.inspect() or {}).get("State") or {}
            health = (state.get("Health") or {}).get("Status")
            if health == "starting" and not manager.wait_ready():
                return False
            ok = manager.download_router_model(model)
        else:
            container = manager.inspect() or {}
            config = container.get("Config") or {}
            variables = dict(item.split("=", 1) for item in config.get("Env") or [] if "=" in item)
            state = container.get("State") or {}
            matching_model = (state.get("Running") and not manager.container_uses_router(container)
                              and variables.get("LLAMA_MODEL") == model)
            manager.set_env({"LLAMA_MODEL": model, "LLAMA_ROUTER_MODE": "false", "LLAMA_ARG_HF_FILE": ""})
            if matching_model and (state.get("Health") or {}).get("Status") == "starting":
                ok = manager.wait_ready()
            else:
                ok = manager.start_service(force=not matching_model)
                if matching_model and ok:
                    # start_service can reuse a running container before it is healthy.
                    state = (manager.inspect() or {}).get("State") or {}
                    if (state.get("Health") or {}).get("Status") != "healthy":
                        ok = manager.wait_ready()
        if ok:
            self.save_download_checkpoints(existing)
        return ok

    def clear_model_cache(self) -> bool:
        if not self.manager.clear_downloaded_models():
            return False
        self.download_checkpoints_path.unlink(missing_ok=True)
        return True

    def models(self) -> list[dict[str, str]]:
        entries: list[dict[str, str]] = []
        roots = ((ROOT / "models" / "manual", "Manual"), (ROOT / "models" / "downloaded", "Downloaded"), (ROOT / "cache", "Legacy cache"))
        seen: set[str] = set()
        for root, category in roots:
            if not root.is_dir():
                continue
            try:
                candidates = [p for p in root.rglob("*") if p.is_file() and (p.suffix.lower() == ".gguf" or p.name.endswith(".safetensors"))]
            except OSError:
                candidates = []
            for path in candidates:
                try:
                    key = str(path.resolve())
                    if key in seen:
                        continue
                    seen.add(key)
                    size = path.stat().st_size
                except OSError:
                    continue
                entries.append({"name": str(path.relative_to(root)), "category": category, "size": self.manager.format_size(size), "downloaded": category != "Manual"})
        return sorted(entries, key=lambda item: (item["category"], item["name"].lower()))[:200]

    def suggestions(self) -> list[dict[str, str]]:
        return [{"title": title, "model": model, "size": self.manager.format_size(size)} for title, model, size in self.manager.suggestions]

    def delete_model_file(self, category: str, name: str) -> bool:
        if category == "Downloaded":
            root = ROOT / "models" / "downloaded"
        elif category == "Legacy cache":
            root = ROOT / "cache"
        else:
            self.log("Refused to delete a manual model file from the downloaded-cache action.")
            return False
        try:
            target = (root / name).resolve()
            target.relative_to(root.resolve())
        except (OSError, ValueError):
            self.log("Refused to delete a model path outside the managed download folder.")
            return False
        if not target.is_file() or target.suffix.lower() not in (".gguf", ".safetensors"):
            self.log("Select one downloaded GGUF or safetensors file to delete.")
            return False
        try:
            target.unlink()
        except OSError as exc:
            self.log(f"Could not delete {target.name}: {exc}")
            return False
        self.log(f"Deleted downloaded model file: {target}")
        return True

    def operation_snapshot(self) -> dict[str, Any]:
        with self.operation_lock:
            snapshot = dict(self.operation)
        started = float(snapshot.get("started") or 0)
        if started:
            snapshot["elapsed"] = max(0.0, (time.time() if snapshot.get("running") else float(snapshot.get("finished") or time.time())) - started)
        return snapshot

    def start_operation(self, name: str, fn: Callable[[], Any]) -> bool:
        with self.operation_lock:
            if self.operation.get("running"):
                return False
            self.operation = {"running": True, "name": name, "status": "running", "success": None, "latest": "Starting", "started": time.time(), "finished": 0.0}

        def worker() -> None:
            self.log(f"--- {name} ---")
            blocked_reason = ""
            try:
                result = fn()
                if isinstance(result, bool):
                    success = result
                elif isinstance(result, int):
                    success = result == 0
                else:
                    success = result is not False
                if not success and name == "Installing server image":
                    blocked_reason = self.manager.last_install_blocked_reason
                if blocked_reason:
                    self.log(f"{name}: not started. {blocked_reason}", update_operation=False)
                else:
                    self.log(f"{name}: {'completed successfully' if success else 'failed'}", update_operation=False)
            except Exception as exc:  # Keep the web server alive and show the actual error.
                success = False
                self.log(f"{name}: {type(exc).__name__}: {exc}")
            with self.operation_lock:
                status = "blocked" if blocked_reason else "completed" if success else "failed"
                self.operation = {
                    "running": False,
                    "name": name,
                    "status": status,
                    "success": None if blocked_reason else success,
                    "latest": blocked_reason or self.operation.get("latest", ""),
                    "started": self.operation.get("started", 0.0),
                    "finished": time.time(),
                }

        threading.Thread(target=worker, name="llama-web-operation", daemon=True).start()
        return True

    def diagnostic_profiles(self, *, force: bool = False):
        models = self.opencode_profiles(force=force)
        search = self.websearch_profiles(force=force)
        profiles = {p["Id"]: dict(p) for p in models["profiles"] if p.get("Id")}
        for profile in search["profiles"]:
            key = profile.get("Id")
            if not key and not self.manager.windows and len(profiles) == 1:
                key = next(iter(profiles))
            if not key:
                continue
            existing = profiles.setdefault(key, dict(profile))
            existing["SearchRoot"] = profile.get("ConfigRoot")
        warnings = "; ".join(dict.fromkeys(source["error"] for source in (models, search) if source["error"]))
        return profiles, warnings

    def run_integration(self, kind: str, target: str, *, undo: bool = False) -> Any:
        self.log(f"Target: {target}")
        if undo:
            self.log("Removing this integration from the selected OpenCode profile.")
        if kind == "web-search":
            helper = ROOT / "docker" / ("web-search.ps1" if self.manager.windows else "web-search.sh")
            # Use the visible profile label so multiple Linux users in one
            # distro remain individually selectable by the PowerShell helper.
            args = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-Action", "undo" if undo else "connect", "-Target", target] if self.manager.windows else ["bash", str(helper), "--action", "undo" if undo else "connect"])
        elif kind == "opencode":
            helper = ROOT / "docker" / ("opencode-configure.ps1" if self.manager.windows else "opencode-configure.sh")
            args = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-Action", "undo" if undo else "configure", "-Target", target] if self.manager.windows else ["bash", str(helper), "--action", "undo" if undo else "configure", "--target", target])
        else:
            from rag import RagManager
            rag = RagManager(self.manager)
            update_rag = rag.disconnect_opencode if undo else rag.connect_opencode
            if target.startswith("wsl:"):
                profile = next((item for item in self.opencode_profiles().get("profiles", []) if item.get("Id") == target), {})
                if not profile.get("Distro") or not profile.get("User"):
                    self.integration_state[kind] = {"ok": False, "message": "The selected WSL OpenCode user profile is no longer available. Refresh profiles and retry."}
                    return False
                result = update_rag(target="wsl", distro=profile.get("Distro"), user=profile.get("User"))
            else:
                result = update_rag(target=target if self.manager.windows else "linux")
            message = ("Undone. Restart OpenCode to apply the change." if undo else "Connected successfully.") if result else "Check Live Activity for details."
            self.integration_state[kind] = {"ok": bool(result), "message": f"{target} · {message}"}
            return result
        # Capture is still performed by WebManager internally, but capture=False
        # marks this as a user operation whose output should be streamed.
        result = self.manager.run(args, capture=False)
        if result.returncode:
            message = f"Failed with exit code {result.returncode}. See Live Activity."
        elif undo:
            message = "Undo finished. Restart OpenCode to apply the change."
        elif kind == "web-search":
            message = "MCP entry registered. Restart OpenCode, then check /mcps for llama-cpp-web-search."
        else:
            message = "Model library connected. Restart llama.cpp once if prompted, then restart OpenCode and use /models."
        self.integration_state[kind] = {"ok": result.returncode == 0, "message": f"{target} · {message}"}
        with self.opencode_profiles_lock:
            self._opencode_profiles_checked_at = 0.0
        with self.websearch_profiles_lock:
            self._websearch_profiles_checked_at = 0.0
        if result.returncode:
            lines = (result.stdout or "").strip().splitlines()
            if lines:
                self.integration_state[kind]["message"] = f"{target} · {lines[-1][:500]}"
        if result.returncode == 0:
            self.log(message)
        else:
            self.log(f"{kind} {'undo' if undo else 'setup'} exited with code {result.returncode}.", update_operation=False)
        if kind == "web-search":
            with self.websearch_lock:
                self._websearch_checked_at = 0.0
        return result.returncode == 0

    def run_websearch_service(self, action: str) -> bool:
        helper = ROOT / "docker" / ("web-search.ps1" if self.manager.windows else "web-search.sh")
        args = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-Action", action]
                if self.manager.windows else ["bash", str(helper), "--action", action])
        result = self.manager.run(args, capture=False)
        with self.websearch_lock:
            self._websearch_checked_at = 0.0
        if result.returncode:
            self.log(f"SearXNG {action} exited with code {result.returncode}.")
            return False
        self.log(f"SearXNG {action} completed successfully.")
        return True


class Handler(BaseHTTPRequestHandler):
    dashboard: Dashboard
    network_password: str | None = None

    def _authorized(self) -> bool:
        if self.network_password is None:
            return True
        expected = "Basic " + base64.b64encode(f"llama:{self.network_password}".encode()).decode()
        supplied = self.headers.get("Authorization", "")
        if secrets.compare_digest(supplied, expected):
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="llama.cpp manager", charset="UTF-8"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def send_json(self, payload: Any, code: int = 200) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers(); self.wfile.write(raw)

    def body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return {}
        if length < 0 or length > 1024 * 1024:
            return {}
        try:
            value = json.loads(self.rfile.read(length) or b"{}")
            return value if isinstance(value, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def do_GET(self) -> None:  # noqa: N802
        if not self._authorized(): return
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/":
            raw = PAGE.encode("utf-8")
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw); return
        if path == "/api/integration-diagnostics":
            if not self._diagnostics_local():
                self.send_json({"error": "Open the manager in a browser on the host computer to inspect local profiles."}, 403)
                return
            force = parse_qs(parsed.query).get("refresh", [""])[0] == "1"
            profiles, warning = self.dashboard.diagnostic_profiles(force=force)
            reports = []
            for key, profile in profiles.items():
                try:
                    report = opencode_diagnostics.inspect_profile(profile)
                except (OSError, ValueError) as exc:
                    report = {"roots": [], "files": [], "checks": [
                        {"name": "Profile files", "status": "Failed", "detail": str(exc)}]}
                reports.append({"id": key, "label": profile["Label"], "opencode": profile.get("OpenCode", "Unknown"),
                                "report": report})
            self.send_json({"profiles": reports, "warning": warning})
            return
        if path == "/api/status": self.send_json(self.dashboard.snapshot()); return
        if path == "/api/web-search/profiles":
            force = parse_qs(parsed.query).get("refresh", [""])[0] == "1"
            result = self.dashboard.websearch_profiles(force=force)
            self.send_json(result, 503 if result["error"] else 200); return
        if path == "/api/opencode/profiles":
            force = parse_qs(parsed.query).get("refresh", [""])[0] == "1"
            result = self.dashboard.opencode_profiles(force=force)
            self.send_json(result, 503 if result["error"] else 200); return
        if path == "/api/operation": self.send_json(self.dashboard.operation_snapshot()); return
        if path == "/api/models": self.send_json({"items": self.dashboard.models()}); return
        if path == "/api/suggestions": self.send_json({"items": self.dashboard.suggestions()}); return
        if path == "/api/logs":
            with self.dashboard.log_lock: lines = "\n".join(self.dashboard.log_lines)
            self.send_json({"lines": lines}); return
        self.send_json({"error": "Not found"}, 404)

    def _diagnostics_local(self) -> bool:
        host = urlparse("//" + self.headers.get("Host", "")).hostname
        return self.client_address[0] in ("127.0.0.1", "::1") and host in ("localhost", "127.0.0.1", "::1")

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized(): return
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc.lower() != self.headers.get("Host", "").lower():
            self.send_json({"error": "Cross-origin requests are not allowed."}, 403); return
        path = urlparse(self.path).path
        if path == "/api/logs/clear":
            with self.dashboard.log_lock: self.dashboard.log_lines.clear()
            self.send_json({"ok": True}); return
        if path in ("/api/integration-diagnostics", "/api/integration-config-location"):
            if not self._diagnostics_local():
                self.send_json({"error": "Open the manager in a browser on the host computer to use profile diagnostics."}, 403)
                return
            data = self.body()
            profiles, _ = self.dashboard.diagnostic_profiles()
            profile = profiles.get(str(data.get("profile", "")))
            if profile is None:
                self.send_json({"error": "Profile unavailable. Scan profile configs again."}, 404)
                return
            try:
                if path == "/api/integration-config-location":
                    file = str(data.get("file", ""))
                    opened = opencode_diagnostics.reveal_config(profile, file)
                    self.send_json({"path": str(opened)})
                else:
                    search = self.dashboard.websearch_status(force=True)
                    port = search.get("port") if search.get("running") else None
                    report = opencode_diagnostics.inspect_profile(profile, search_port=port, live=True)
                    self.send_json({"report": report})
            except (OSError, ValueError) as exc:
                self.send_json({"error": str(exc)}, 400)
            return
        if path != "/api/action": self.send_json({"error": "Not found"}, 404); return
        data = self.body(); action = str(data.get("action", "")).strip()
        manager = self.dashboard.manager
        def start(name: str, fn: Callable[[], Any]) -> None:
            if not self.dashboard.start_operation(name, fn): self.send_json({"error": "Another operation is already running."}, 409)
            else: self.send_json({"ok": True, "started": self.dashboard.operation_snapshot()["started"]})
        if action in ("start", "restart"):
            container = manager.inspect()
            if action == "start" and bool((container or {}).get("State", {}).get("Running")):
                self.send_json({"error": "The service is already running. Use Stop or Restart instead."}, 409); return
            profile, mode = manager.selected_backend(container)
            if manager.image_for(profile, mode) not in manager.installed_images():
                self.send_json({"error": "Install the selected server image in Step 1 before starting the service."}, 400); return
            if not manager.env().get("LLAMA_MODEL") and manager.env().get("LLAMA_ROUTER_MODE", "false").lower() not in ("true", "1", "yes", "on"):
                self.send_json({"error": "Choose or download a model in Step 2 before starting the service."}, 400); return
            start("Starting service" if action == "start" else "Restarting service", lambda: manager.start_service(restart=action == "restart", force=action == "restart")); return
        if action == "stop": start("Stopping service", manager.stop_service); return
        if action == "check-cuda":
            start("Rechecking CUDA readiness", manager.recheck_cuda_readiness); return
        if action == "install":
            profile = str(data.get("profile", "cpu"))
            mode = str(data.get("mode", "prebuilt"))
            if profile not in ("cpu", "cuda") or mode not in ("prebuilt", "source"):
                self.send_json({"error": "Choose CPU or CUDA and either the official prebuilt image or source build."}, 400); return
            allow_unverified = bool(data.get("allow_unverified"))
            start("Installing server image", lambda: manager.install(profile, mode, allow_unverified=allow_unverified)); return
        if action == "uninstall": start("Removing server image", lambda: manager.uninstall(confirmed=True)); return
        if action == "model":
            model = str(data.get("model", "")).strip()
            if not re.fullmatch(r"[^/\s]+/[^/\s]+(?::[^/\s]+)?", model): self.send_json({"error": "Use owner/repository or owner/repository:quantization."}, 400); return
            container = manager.inspect()
            was_running = bool((container or {}).get("State", {}).get("Running"))
            profile, mode = manager.selected_backend(container)
            if manager.image_for(profile, mode) not in manager.installed_images():
                self.send_json({"error": "Install the selected server image in Step 1, then return to Step 2 to download a model."}, 400); return
            name = f"Adding {model} to the model library" if manager.router_enabled(manager.env()) else (
                f"Downloading and {'switching to' if was_running else 'starting'} {model}")
            start(name, lambda: self.dashboard.download_model(model)); return
        if action == "context":
            value = str(data.get("context", ""))
            if not value.isdigit() or not 512 <= int(value) <= 1048576: self.send_json({"error": "Context must be between 512 and 1,048,576."}, 400); return
            def save_context() -> bool:
                manager.set_env({"LLAMA_CTX": str(int(value))})
                self.dashboard.log(f"Saved a context window of {int(value):,} tokens. Start or restart llama.cpp to apply a changed value.")
                return True
            start("Saving context window", save_context)
            return
        if action == "clear-cache":
            if (manager.inspect() or {}).get("State", {}).get("Running"):
                self.send_json({"error": "Stop the service before removing downloaded model files."}, 400); return
            start("Removing downloaded model cache", self.dashboard.clear_model_cache); return
        if action == "delete-model":
            category = str(data.get("category", ""))
            name = str(data.get("name", ""))
            start("Deleting downloaded model file", lambda: self.dashboard.delete_model_file(category, name)); return
        if action in ("searxng-start", "searxng-stop", "searxng-restart"):
            state = self.dashboard.websearch_status(force=True)
            if state["state"] == "unavailable":
                self.send_json({"error": "Docker is unavailable. Start Docker Desktop or the Docker Engine, then retry."}, 503); return
            if action == "searxng-start" and state["running"]:
                self.send_json({"error": "SearXNG is already running. Use Stop or Restart instead."}, 409); return
            if action in ("searxng-stop", "searxng-restart") and not state["running"]:
                self.send_json({"error": "SearXNG is not running. Start it first."}, 409); return
            operation = action.removeprefix("searxng-")
            start(f"{operation.capitalize()} SearXNG", lambda: self.dashboard.run_websearch_service(operation)); return
        integration_actions = {
            "opencode": ("opencode", False, "Configuring opencode"),
            "opencode-undo": ("opencode", True, "Undoing the OpenCode model library"),
            "rag": ("rag", False, "Configuring rag"),
            "rag-undo": ("rag", True, "Undoing Local RAG in OpenCode"),
            "web-search": ("web-search", False, "Connecting Web Search to OpenCode"),
            "web-search-connect": ("web-search", False, "Connecting Web Search to OpenCode"),
            "web-search-install": ("web-search", False, "Installing Web Search in OpenCode"),
            "web-search-repair": ("web-search", False, "Repairing Web Search in OpenCode"),
            "web-search-undo": ("web-search", True, "Undoing Web Search in OpenCode"),
        }
        if action in integration_actions:
            kind, undo, name = integration_actions[action]
            target = str(data.get("target", "")).strip()
            if not target:
                self.send_json({"error": "Select the OpenCode profile first."}, 400)
                return
            if action in ("web-search-install", "web-search-repair", "web-search-undo"):
                source = self.dashboard.websearch_profiles()
                profile = next((item for item in source["profiles"] if target in (item.get("Id"), item.get("Label"))), None)
                if profile is None:
                    self.send_json({"error": "The OpenCode profile is unavailable. Refresh profiles and retry."}, 404)
                    return
                installed = bool(profile.get("Configured"))
                if action == "web-search-install" and installed:
                    self.send_json({"error": "Web Search is already installed. Use Repair or Undo."}, 409)
                    return
                if action != "web-search-install" and not installed:
                    self.send_json({"error": "Web Search is not installed for this profile. Use Install first."}, 409)
                    return
            elif undo:
                source = self.dashboard.opencode_profiles()
                if not any(target in (profile.get("Id"), profile.get("Label")) for profile in source["profiles"]):
                    self.send_json({"error": "The OpenCode profile is unavailable. Refresh profiles and retry."}, 404)
                    return
            if kind == "web-search" and not undo and not self.dashboard.websearch_status(force=True).get("running"):
                self.send_json({"error": "Start SearXNG before installing or repairing Web Search."}, 409)
                return
            start(name, lambda: self.dashboard.run_integration(kind, target, undo=undo))
            return
        if action == "reset":
            remove_models = bool(data.get("remove_models"))
            def reset() -> int:
                from delete_all import Cleanup
                return Cleanup(output=manager.say).run(confirmed=True, remove_models=remove_models)
            start("Uninstalling tool-managed resources", reset); return
        self.send_json({"error": "Unknown action"}, 400)


def _free_port(preferred: int, bind: str) -> int:
    for port in range(preferred, preferred + 100):
        try:
            with socket.socket() as sock:
                sock.bind((bind, port)); return port
        except OSError:
            continue
    raise OSError("Could not find a free web dashboard port")


def run(manager: Manager, *, network: bool = False) -> int:
    dashboard = Dashboard(network, readiness_source=manager)
    bind = "0.0.0.0" if network else "127.0.0.1"
    container = manager.inspect()
    if (container or {}).get("State", {}).get("Running"):
        bindings = (((container.get("HostConfig") or {}).get("PortBindings") or {}).get("8080/tcp") or [])
        current_bind = str(bindings[0].get("HostIp", "")) if bindings else ""
        if current_bind and current_bind != bind:
            manager.say("Updating the llama.cpp service binding for the selected browser mode...", "cyan")
            profile, mode = manager.selected_backend(container)
            if not manager.start_compose(profile, mode, build=False):
                manager.say("The browser manager will still open, but the existing llama.cpp binding could not be changed.", "yellow")
    try:
        preferred = int(manager.env().get("LLAMA_MANAGER_PORT", "8765"))
    except ValueError:
        preferred = 8765
    port = _free_port(preferred, bind)
    server = ThreadingHTTPServer((bind, port), Handler)
    Handler.dashboard = dashboard
    Handler.network_password = secrets.token_urlsafe(24) if network else None
    url = f"http://localhost:{port}/"
    manager.say(f"Browser manager ready at {url}", "green")
    if network:
        manager.say(f"LAN manager address: http://{_lan_address()}:{port}/", "green")
        manager.say("LAN manager username: llama", "yellow")
        manager.say(f"LAN manager password (this session only): {Handler.network_password}", "yellow")
        manager.say("Use this only on a trusted LAN; HTTP does not encrypt credentials. Prefer a VPN or HTTPS reverse proxy.", "yellow")
        manager.say("Allow the dashboard port through Windows Firewall if another device cannot connect.", "yellow")
    manager.set_env({"LLAMA_MANAGER_PORT": str(port)})
    try:
        webbrowser.open(url)
    except OSError:
        pass
    manager.say("The dashboard stays available until you stop this launcher with Ctrl+C.", "cyan")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        manager.say("Browser manager stopped.", "gray")
    finally:
        server.server_close()
    return 0


def _lan_address() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80)); value = sock.getsockname()[0]
            if value and not value.startswith("127."): return value
    except OSError:
        pass
    return socket.gethostbyname(socket.gethostname())
