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
import webbrowser
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from llama_manager import Manager, ROOT


PAGE = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>llama.cpp manager</title>
<style>
:root{color-scheme:dark;--bg:#11131a;--panel:#1a1e27;--panel2:#222936;--line:#364052;--text:#edf2f7;--muted:#a9b4c3;--blue:#6ea8fe;--green:#57d38c;--yellow:#f0c674;--red:#f0788f}
*{box-sizing:border-box}body{margin:0;background:linear-gradient(145deg,#11131a,#171b25);color:var(--text);font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
header{padding:24px clamp(18px,4vw,56px) 18px;border-bottom:1px solid var(--line);background:#151922cc;position:sticky;top:0;z-index:2;backdrop-filter:blur(12px)}
h1{font-size:23px;margin:0 0 3px}header p{margin:0;color:var(--muted)}main{max-width:1450px;margin:auto;padding:22px clamp(18px,4vw,56px) 50px}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}.two{grid-template-columns:repeat(2,minmax(0,1fr))}.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:17px;box-shadow:0 12px 30px #0002}.card h2{font-size:14px;letter-spacing:.08em;margin:0 0 10px;color:#c9d5e5}.value{font-size:18px;font-weight:650}.muted{color:var(--muted)}.good{color:var(--green)}.warn{color:var(--yellow)}.bad{color:var(--red)}
section{margin-top:16px}.actions{display:flex;flex-wrap:wrap;gap:9px}button,.button{border:1px solid #53627a;border-radius:8px;background:#2c3545;color:var(--text);padding:10px 14px;font-weight:650;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;justify-content:center;min-height:40px}button:hover,.button:hover{background:#3a465b;border-color:#7892bc}button.primary,.button.primary{background:#3d79c9;border-color:#6ea8fe}button.danger{background:#7d3042;border-color:#d6637b}button:disabled{opacity:.5;cursor:wait}
.status-card{display:block;color:var(--text);text-decoration:none;min-height:112px;transition:transform .16s ease,border-color .16s ease,box-shadow .16s ease,background .16s ease}.status-card:hover,.status-card:focus-visible{transform:translateY(-2px);border-color:var(--blue);background:#202b3b;box-shadow:0 0 0 2px #6ea8fe66,0 12px 30px #0005;outline:none}.status-card:focus-visible{outline:2px solid var(--blue);outline-offset:3px}.status-card::after{content:'Open section →';display:block;margin-top:8px;color:var(--blue);font-size:12px;font-weight:650}.page-target{scroll-margin-top:100px;transition:box-shadow .2s ease,border-color .2s ease}.page-target.attention{border-color:var(--blue);box-shadow:0 0 0 3px #6ea8fe66,0 12px 30px #0005;animation:target-pulse 1.8s ease-out}@keyframes target-pulse{0%{box-shadow:0 0 0 5px #6ea8fe99}100%{box-shadow:0 0 0 2px #6ea8fe22}}
label{display:block;color:var(--muted);font-size:13px;margin:10px 0 5px}input,select{width:100%;background:#10141b;color:var(--text);border:1px solid var(--line);border-radius:7px;padding:10px;font:inherit}form{max-width:600px}.row{display:flex;gap:9px;align-items:end}.row>*{flex:1}.row button{flex:0 0 auto}.links{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}.links a{color:var(--blue)}#log{height:250px;overflow:auto;background:#0a0d12;border:1px solid var(--line);border-radius:8px;padding:12px;white-space:pre-wrap;font:12px/1.5 ui-monospace,SFMono-Regular,Consolas,monospace;color:#d7e0eb}.op{padding:10px 12px;border-radius:8px;background:#202938;margin-bottom:12px;color:var(--muted)}.op.running{color:var(--yellow)}.op.done{color:var(--green)}.op.failed{color:var(--red)}.small{font-size:13px}.split{display:flex;justify-content:space-between;gap:12px;align-items:center}.hidden{display:none}.examples{display:flex;flex-wrap:wrap;gap:7px;margin-top:12px}.examples button{min-height:34px;padding:7px 10px;background:#25334a;border-color:#46658d}.file-row{padding:8px 0;border-bottom:1px solid #293241;display:flex;justify-content:space-between;gap:12px;align-items:center}.file-row.downloaded{border-left:3px solid var(--green);padding-left:9px}.file-row.manual{border-left:3px solid var(--blue);padding-left:9px}.file-row .file-meta{min-width:0;overflow-wrap:anywhere}.file-row .file-delete{min-height:30px;padding:5px 9px;background:#612b3a;border-color:#a34e63;font-size:12px;flex:0 0 auto}@media(max-width:1050px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:650px){.grid,.two{grid-template-columns:1fr}.row{display:block}.row button{width:100%;margin-top:8px}.split{display:block}.split button{margin-top:8px;width:100%}.file-row{display:block}.file-row .file-delete{margin-top:7px;width:100%}}
</style></head>
<body><header><h1>llama.cpp manager</h1><p>Local AI setup, service controls, models, integrations, and logs in one browser dashboard.</p></header>
<main><div id="operation" class="op">Manager open. Review CPU/CUDA readiness below.</div>
<section class="grid page-target" id="status"></section>
<section class="card page-target" id="backend-panel"><h2>STEP 1 - INSTALL SERVER IMAGE</h2><p class="muted small" id="image-guidance">The server image is required before a model can be downloaded and started.</p><form id="image-form"><div class="row"><div><label for="profile">Backend</label><select id="profile"><option value="cpu">CPU</option><option value="cuda">CUDA GPU</option></select></div><div><label for="mode">Image</label><select id="mode"><option value="prebuilt">Official prebuilt</option><option value="source">Build from source</option></select></div></div><label class="small"><input id="install-allow-unverified" type="checkbox" style="width:auto;margin-right:8px">Try the install anyway if an image registry or GitHub source cannot be verified</label><div class="muted small">This override only applies to external-source checks. Docker, Compose, Linux containers, and CUDA GPU access remain required for the selected setup.</div><div class="actions" style="margin-top:12px"><button class="primary" type="submit">Install server image</button></div></form><p class="muted small">CUDA is checked before the dashboard opens and checked again before installation.</p></section>
<section class="grid two">
<article class="card page-target" id="model-panel"><h2>STEP 2 - CHOOSE MODEL</h2><p class="muted small">Install Step 1 first. Choosing an example only fills the field; Download & start runs after the server image is installed.</p><form id="model-form"><label for="model">Model repository</label><div class="row"><input id="model" placeholder="owner/repository:quantization"><button class="primary" type="submit">Download &amp; start</button></div></form><div class="muted small" style="margin-top:12px">QUICK SELECT - USE AN EXAMPLE TO FILL THE FIELD</div><div id="model-feedback" class="muted small" role="status">Install the server image in Step 1 first. Examples only fill the model field; Download &amp; start downloads and starts.</div><div id="model-examples" class="examples">Loading examples…</div></article>
<article class="card page-target" id="service-panel"><h2>STEP 3 - START SERVICE</h2><p class="muted small" id="service-guidance">After Step 1, choose a model in Step 2. Download & start downloads the model and starts the server.</p><div class="actions"><button class="primary" data-action="start" disabled>Checking service status…</button><button data-action="stop" disabled>Stop service</button><button data-action="restart" disabled>Restart service</button></div><div class="links" id="service-links"></div></article>
</section>
<section class="card page-target" id="requirements-panel"><h2>DOCKER AND GPU READINESS</h2><p class="muted small">Docker Engine must be running Linux containers and Compose v2 must be available. Windows CUDA also requires the Windows WSL 2 feature/kernel and Docker Desktop Settings &gt; General &gt; Use WSL 2 based engine &gt; Apply &amp; restart. You do not need to install a separate Ubuntu/Kali WSL distribution to launch from Windows. The manager checks CUDA access with a test container; CPU mode works without a GPU.</p><div class="grid two"><div class="card"><h3>DOCKER</h3><div id="docker-readiness" class="value">Checking...</div><div class="muted small">Docker status is rechecked before an image build and service action.</div></div><div class="card"><h3>GPU</h3><div id="gpu-readiness" class="value">Checking...</div><div class="muted small">Use the Windows NVIDIA driver. Do not install a Linux NVIDIA driver or CUDA Toolkit in Kali/OpenCode.</div><div class="actions" style="margin-top:10px"><button type="button" id="recheck-cuda">Recheck CUDA</button><button type="button" id="copy-cuda-test">Copy GPU test command</button></div></div></div><details id="cuda-diagnostics-panel" style="margin-top:12px"><summary>GPU diagnostic details and next steps</summary><p id="cuda-diagnostic-summary" class="muted small"></p><div class="muted small">Checks</div><pre id="cuda-diagnostic-facts" class="small" style="white-space:pre-wrap"></pre><div class="muted small">Recommended steps</div><ul id="cuda-next-steps" class="small"></ul><div class="muted small">Exact Docker test</div><pre id="cuda-test-command" class="small" style="white-space:pre-wrap"></pre><div class="muted small">Docker error output</div><pre id="cuda-docker-output" class="small" style="white-space:pre-wrap;overflow-wrap:anywhere"></pre></details><p id="requirements-guidance" class="muted small" role="status">Checking system readiness...</p></section>
<section class="card"><div class="split"><h2>LIVE ACTIVITY</h2><div class="actions"><button id="copy-log">Copy log</button><button id="clear-log">Clear log</button></div></div><pre id="log">Waiting for activity…</pre></section>
<section class="card"><div class="split"><h2>MODEL FILES</h2><button id="clear-cache">Remove downloaded cache</button></div><div id="model-files" class="muted small">Loading model files…</div><p class="muted small">Manual files are kept. The cache action only removes tool-downloaded files and requires the service to be stopped.</p></section>
<section class="card"><h2>SETTINGS</h2><form id="settings-form"><label for="context-preset">Context window</label><div class="row"><select id="context-preset"><option value="4096">4,096 tokens</option><option value="8192">8,192 tokens</option><option value="16384">16,384 tokens</option><option value="32768">32,768 tokens</option><option value="65536">65,536 tokens</option><option value="custom">Custom value</option></select><input id="context" class="hidden" type="number" min="512" max="1048576" step="512" placeholder="512–1,048,576"><button type="submit">Save context</button></div></form><p class="muted small">Changing the context window affects memory use. Restart the service to apply the setting.</p><div class="actions" style="margin-top:14px"><button data-action="uninstall">Remove server image</button></div></section>
<section class="card"><h2>OPENCODE INTEGRATIONS</h2><div id="integration-status" class="muted small">No integration operation has run in this session.</div><label for="target">OpenCode profile</label><div class="row"><select id="target" disabled><option>Checking available profiles.</option></select><button id="refresh-opencode-profiles" type="button">Refresh profiles</button></div><div id="opencode-profile-readiness" class="muted small" role="status">Checking Windows, macOS, Linux, and WSL OpenCode profiles.</div><div class="grid two" style="margin-top:12px"><div><label for="discovery">Model discovery</label><select id="discovery"><option value="current">Current model</option><option value="router">All cached models (router)</option></select></div><div class="muted small" style="align-self:end">Profile setup writes only the llama.cpp or RAG connection into that profile's global OpenCode settings.</div></div><div class="actions" style="margin-top:12px"><button data-integration="opencode" data-ready="false" disabled>Connect llama.cpp models</button><button data-integration="rag" data-ready="false" disabled>Connect local RAG</button></div></section>
<section class="card" id="web-search-panel"><h2>OPTIONAL WEB SEARCH</h2><p class="muted small">SearXNG runs as a separate local Docker service. It is not required to run llama.cpp and does not change model setup. Set up &amp; connect starts SearXNG, checks its JSON search API, downloads the OpenCode connector, and adds search tools to one OpenCode profile. The connector and SearXNG communicate over a private Docker network.</p><div id="searxng-state" class="value">Checking SearXNG status...</div><div id="searxng-address" class="muted small">The local search page appears here when SearXNG is running.</div><div class="actions" style="margin:12px 0"><button data-action="searxng-start" disabled>Checking status...</button><button data-action="searxng-stop" disabled>Stop SearXNG</button><button data-action="searxng-restart" disabled>Restart SearXNG</button></div><label for="search-target">OpenCode profile to connect</label><div class="row"><select id="search-target" disabled><option>Checking available profiles…</option></select><button id="refresh-search-profiles" type="button">Refresh profiles</button></div><div id="search-profile-readiness" class="muted small" role="status">Checking OpenCode and Docker requirements for each profile.</div><div class="actions" style="margin-top:12px"><button class="primary" data-integration="web-search" data-ready="false" disabled>Set up SearXNG + connect to OpenCode</button></div></section>
<section class="card"><div class="split"><div><h2 style="margin-bottom:3px">UNINSTALL EVERYTHING</h2><div class="muted small">Remove project containers and images, tool-downloaded models, generated data, settings, and app-managed OpenCode connections. Modified or unrelated config entries are preserved; project source files stay.</div></div><button class="danger" id="reset">Review full uninstall</button></div><label class="small"><input id="remove-models" type="checkbox" style="width:auto;margin-right:6px"> Also delete manually added model files</label></section>

</main><script>
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)]; let busy=false, actionPending=false, refreshing=false, imageChoiceInitialized=false, contextChoiceInitialized=false, backendChoicePending=false, modelChoicePending=false, lastModelRefresh=0, suggestionsLoaded=false, actionNotice='', actionNoticeUntil=0, lastCudaCategory=null, searchProfiles=[], searchProfilesError='', refreshSearchProfilesWhenDone=false, openCodeProfiles=[], openCodeProfilesError='';
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function renderCudaDiagnostics(d){d=d||{};let category=d.category||'unknown';if(category!==lastCudaCategory){$('#cuda-diagnostics-panel').open=d.state==='blocked';lastCudaCategory=category}$('#cuda-diagnostic-summary').textContent=d.summary||'No detailed CUDA diagnostic is available yet.';$('#cuda-diagnostic-facts').textContent=[d.host_gpus?.length?'Windows NVIDIA GPU: '+d.host_gpus.join(', '):'',d.driver?'Windows NVIDIA driver: '+d.driver:'',d.windows_build?'Windows build: '+d.windows_build:'',d.docker_os?'Docker engine OS type: '+d.docker_os:'',d.docker_server_version?'Docker Engine version: '+d.docker_server_version:'',d.compose_version?'Docker Compose version: '+d.compose_version:'',d.docker_wsl_engine?'Docker Desktop WSL 2 engine setting: '+d.docker_wsl_engine:'',d.wsl_status?'WSL version/status:\n'+d.wsl_status:''].filter(Boolean).join('\n')||'No host GPU details were reported.';$('#cuda-docker-output').textContent=d.docker_output||'No Docker error output is available.';$('#cuda-test-command').textContent=d.test_command||'The GPU test command is unavailable until an NVIDIA GPU is detected.';let steps=$('#cuda-next-steps');steps.replaceChildren();for(const step of d.next_steps||[]){let li=document.createElement('li');li.textContent=step;steps.appendChild(li)}}
function focusPanel(selector){const target=document.querySelector(selector);if(!target)return;target.scrollIntoView({behavior:'smooth',block:'center'});target.classList.remove('attention');void target.offsetWidth;target.classList.add('attention');target.setAttribute('tabindex','-1');target.focus({preventScroll:true});if(selector==='#model-panel')window.setTimeout(()=>document.querySelector('#model')?.focus(),450);window.setTimeout(()=>target.classList.remove('attention'),1900)}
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

  const serviceClass = s.service_state === 'RUNNING' ? 'good' : s.service_state === 'FAILED' ? 'bad' : 'warn';
  const serviceHref = !s.image_installed || backendChoicePending ? '#backend-panel' : (!s.model && !s.router_mode ? '#model-panel' : '#service-panel');
  const modelValue = s.model || (s.router_mode ? 'Router mode' : 'Not selected');
  const imageMismatch = Boolean(s.running_image && s.image_installed && s.running_image !== s.image);
  const imageDetail = backendChoicePending
    ? 'Selection changed; install to apply'
    : !s.image_installed
    ? 'Selected image missing: ' + s.image
    : imageMismatch
      ? 'Running service uses ' + s.running_image + '; start to switch'
      : s.image;
  const modelDetail = s.router_mode && !s.model
    ? 'Models load on demand'
    : s.port
      ? 'Host port ' + s.port
      : 'Choose a model to start';

  $('#status').innerHTML =
    '<a class="card status-card" href="' + serviceHref + '" aria-label="Go to the next service setup step">' +
      '<h2>SERVICE</h2><div class="value ' + serviceClass + '">' + esc(s.service_state) + '</div>' +
      '<div class="muted small">' + esc(s.service_detail) + '</div></a>' +
    '<a class="card status-card" href="#backend-panel" aria-label="Go to backend and image settings">' +
      '<h2>BACKEND</h2><div class="value">' + esc(s.backend) + '</div>' +
      '<div class="muted small">' + esc(imageDetail || 'No image selected') + '</div></a>' +
    '<a class="card status-card" href="' + (s.image_installed && !backendChoicePending ? '#model-panel' : '#backend-panel') + '" aria-label="' +
      (s.image_installed && !backendChoicePending ? 'Go to model selection' : 'Install the server image first') + '">' +
      '<h2>MODEL</h2><div class="value">' + esc(modelValue) + '</div>' +
      '<div class="muted small">' + esc(modelDetail) + '</div></a>' +
    '<a class="card status-card" href="#requirements-panel" aria-label="Docker and GPU readiness">' +
      '<h2>DOCKER / GPU</h2><div class="value">' + esc(s.docker) + '</div>' +
      '<div class="muted small">' + esc(s.cuda_detail || s.gpu) + '</div></a>';
  const needsImage = !s.image_installed || backendChoicePending;
  const needsModel = !s.model && !s.router_mode;
  const dockerReady = String(s.docker || '').startsWith('Ready');
  $('#docker-readiness').textContent = s.docker || 'Status unavailable';
  $('#gpu-readiness').textContent = s.cuda_detail || s.gpu || 'Status unavailable';
  renderCudaDiagnostics(s.cuda_diagnostics);
  const cudaReady = Boolean(s.cuda_ready);
  const selectedProfile = $('#profile').value || s.backend_profile || 'cpu';
  const selectedMode = $('#mode').value || s.image_mode || 'prebuilt';
  const driverParts = String(s.nvidia_driver || '').match(/\d+/g) || [];
  const prebuiltDriverTooOld = selectedProfile === 'cuda' && selectedMode === 'prebuilt' && driverParts.length >= 2 && (Number(driverParts[0]) < 572 || (Number(driverParts[0]) === 572 && Number(driverParts[1]) < 61));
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
  $('#backend-panel h2').textContent = needsImage ? 'STEP 1 - INSTALL SERVER IMAGE' : 'STEP 1 COMPLETE - SERVER IMAGE';
  $('#image-form button[type=submit]').textContent = backendChoicePending ? 'Install selected image' : needsImage ? 'Install server image' : 'Reinstall selected image';
  if (needsImage && !$('#model-feedback').textContent.startsWith('Selected example filled the field.')) {
    $('#model-feedback').textContent = 'Step 1 is required: install the server image above. Then choose a model and download it.';
  } else if ($('#model-feedback').textContent.startsWith('Step 1 is required:') || $('#model-feedback').textContent.startsWith('Nothing was downloaded.') || $('#model-feedback').textContent.startsWith('Install the server image in Step 1 first.') || $('#model-feedback').textContent.startsWith('Install the selected server image in Step 1')) {
    $('#model-feedback').textContent = 'Step 1 complete. Choose an example to fill the model field, then click Download & start.';
  }
  $('#service-guidance').textContent = needsImage
    ? 'Install the server image in Step 1 first.'
    : imageMismatch
      ? 'The selected image is ready, but the running service uses ' + s.running_image + '. Start or restart to switch.'
      : needsModel
        ? 'Choose a model in Step 2. Download & start fetches it if needed, then starts the service; it is ready after the model loads.'
        : s.router_mode && !s.model
          ? 'Router mode is enabled. Start now, then load a model afterward.'
          : 'Model selected. Start or restart; an uncached model downloads while the service starts.';
  $('[data-action="start"]').textContent = s.service_running ? 'Service already running' : needsImage ? 'Install image first' : needsModel ? 'Choose model first' : 'Start service';
  $('#model-form button[type=submit]').textContent = s.service_running ? 'Download & switch model' : 'Download & start';
  if (s.service_running) $('#service-guidance').textContent = s.service_state === 'STARTING'
    ? 'The service is starting. Wait for the model to finish loading, or use Stop or Restart.'
    : 'The service is already running. Use Stop or Restart below; Start is unavailable while it is running.';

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
  updatePrimaryStep();
}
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
function updateSearchProfileReadiness(){const profile=searchProfiles.find(item=>String(item.Distro||item.Label)===$('#search-target').value)||searchProfiles[0];const button=$('[data-integration="web-search"]');if(!profile){$('#search-profile-readiness').textContent=searchProfilesError||'No OpenCode profiles were found. Install or open OpenCode, then refresh profiles.';button.dataset.ready='false';button.textContent='Set up SearXNG + connect to OpenCode';syncActionButtons();return}const host=searchProfiles.find(item=>item.Label==='Windows')||searchProfiles[0];const hostReady=(window.searchProfilePlatform==='windows'?host?.Docker==='Available':profile.Docker==='Available');const openCodeReady=['CLI available','Desktop available','Config found','desktop profile found'].includes(profile.OpenCode);let ready=hostReady&&openCodeReady&&profile.Docker==='Available'&&profile.Python==='Available'&&!profile.Conflict;let note='';if(!hostReady)note='Docker is not available on this computer. Start Docker Desktop or the Docker Engine, then refresh profiles.';else if(!openCodeReady)note=profile.Label==='Windows'?'Open or install OpenCode Desktop, or install the CLI. Desktop does not need the CLI on PATH.':'Open or install OpenCode in this profile. Desktop setup does not require the CLI.';else if(profile.Docker!=='Available')note=String(profile.Label).startsWith('WSL:')?'Docker is unavailable in this WSL profile. Enable Docker Desktop WSL Integration for this distro, then verify docker info.':'Docker is unavailable in this profile. Start Docker and verify docker info.';else if(profile.Python!=='Available')note=profile.Label==='Windows'?'The manager Python environment is missing. Restart it from start.bat so it can be created, then refresh profiles.':'Python 3 is required inside this Linux profile. Install it, then refresh profiles.';else if(profile.Conflict)note='An unmanaged OpenCode MCP entry already uses llama-cpp-web-search. Rename or remove that entry before setup.';else note=profile.Configured?'Ready. Web search is already configured; setup will repair or refresh the managed connection.':'Ready. Setup starts SearXNG and connects this OpenCode profile.';$('#search-profile-readiness').textContent=note;button.dataset.ready=ready?'true':'false';button.textContent=profile.Configured?'Refresh OpenCode search connection':'Set up SearXNG + connect to OpenCode';syncActionButtons()}
async function loadSearchProfiles(force=false){const readiness=$('#search-profile-readiness'),select=$('#search-target');readiness.textContent='Checking OpenCode and Docker requirements for each profile…';select.disabled=true;try{const data=await get('/api/web-search/profiles'+(force?'?refresh=1':''));window.searchProfilePlatform=data.platform||'linux';searchProfilesError=data.error||'';searchProfiles=Array.isArray(data.profiles)?data.profiles:[];select.replaceChildren();for(const profile of searchProfiles){const option=document.createElement('option');option.value=profile.Label==='Windows'?'Windows':String(profile.Distro||'');option.textContent=profile.Label+' — OpenCode: '+(profile.OpenCode||'unknown')+'; Docker: '+(profile.Docker||'unknown')+'; Python: '+(profile.Python||'unknown')+(profile.Conflict?' (MCP name conflict)':profile.Configured?' (connected)':'');select.appendChild(option)}select.disabled=!searchProfiles.length;updateSearchProfileReadiness()}catch(e){searchProfilesError='Could not check profiles. Use Refresh profiles to try again.';searchProfiles=[];updateSearchProfileReadiness()}}
function updateOpenCodeProfileReadiness(){const select=$('#target'),profile=openCodeProfiles.find(item=>item.Id===select.value)||openCodeProfiles[0],buttons=$$('[data-integration="opencode"],[data-integration="rag"]');if(!profile){$('#opencode-profile-readiness').textContent=openCodeProfilesError||'No OpenCode profile was detected. Install or open OpenCode, then refresh profiles.';buttons.forEach(button=>button.dataset.ready='false');syncActionButtons();return}select.value=profile.Id;const detected=profile.OpenCode&&profile.OpenCode!=='Not detected';$('#opencode-profile-readiness').textContent=profile.Label+' selected · '+(profile.OpenCode||'OpenCode not detected')+(profile.Configured?' · llama.cpp integration already configured':'')+'. Setup writes to this profile’s global OpenCode config; restart OpenCode after connecting.';buttons.forEach(button=>button.dataset.ready=detected?'true':'false');syncActionButtons()}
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
  updatePrimaryStep();
}
$('#profile').onchange = backendSelectionChanged;
$('#mode').onchange = backendSelectionChanged;
$('#model').addEventListener('input', emphasizeModelStep);
document.addEventListener('click', event => {
  if (event.target.closest('[data-example-model]')) emphasizeModelStep();
});
function operation(o){const blocked=o.status==='blocked';busy=!!o.running;if(actionPending&&(o.running||o.success!==null||blocked))actionPending=false;let e=$('#operation');e.className='op '+(o.running?'running':blocked?'blocked':o.success===true?'done':o.success===false?'failed':'');e.style.color=blocked?'var(--yellow)':'';if(o.success===false)e.title='See the Live Activity log below for the full error details.';let detail=o.latest?` - ${o.latest}`:'';let elapsed=o.elapsed?` (${Math.floor(o.elapsed)}s)`:'';e.textContent=o.running?`Working: ${o.name}${elapsed}${detail}`:blocked?`Not started: ${o.latest}`:o.success===true?`${o.name}: completed successfully${detail}`:o.success===false?`Failed: ${o.latest&&o.latest!=='Starting'?o.latest:'See Live Activity below for details.'}`:o.name||'Ready.';if(actionNotice&&Date.now()<actionNoticeUntil){e.className='op failed';e.style.color='';e.textContent=actionNotice}else if(Date.now()>=actionNoticeUntil)actionNotice='';if(refreshSearchProfilesWhenDone&&!o.running&&String(o.name||'').includes('SearXNG')){refreshSearchProfilesWhenDone=false;loadSearchProfiles(true)}syncActionButtons()}
function models(items){$('#model-files').innerHTML=items.length?items.map(m=>`<div class="file-row ${m.downloaded?'downloaded':'manual'}"><span class="file-meta"><b>${m.downloaded?'DOWNLOADED':'MANUAL'}</b> · ${esc(m.name)} <span class="muted">(${esc(m.category)} · ${esc(m.size)})</span></span>${m.downloaded?`<button class="file-delete" data-delete-model="${esc(m.name)}" data-delete-category="${esc(m.category)}">Delete file</button>`:''}</div>`).join(''):'No model files found yet.';$$('[data-delete-model]').forEach(b=>b.onclick=()=>{if(confirm('Delete this downloaded model file?'))action('delete-model',{name:b.dataset.deleteModel,category:b.dataset.deleteCategory})})}
function suggestions(items){$('#model-examples').innerHTML=items.length?items.map(m=>`<button type="button" data-example-model="${esc(m.model)}">Use ${esc(m.title)} <span class="muted">(${esc(m.size)})</span></button>`).join(''):'No examples available.';$$('[data-example-model]').forEach(b=>b.onclick=()=>{$('#model').value=b.dataset.exampleModel;const action=window.currentStatus?.service_running?'Download & switch model':'Download & start';$('#model-feedback').textContent='Selected example filled the field. Review it, then click '+action+' to continue.';$('#model').focus()})}
async function refresh(forceModels=false){if(refreshing)return;refreshing=true;try{let shouldLoadModels=forceModels||Date.now()-lastModelRefresh>15000;let [s,o,l,m,x]=await Promise.all([get('/api/status'),get('/api/operation'),get('/api/logs'),shouldLoadModels?get('/api/models'):Promise.resolve(null),suggestionsLoaded?Promise.resolve(null):get('/api/suggestions')]);status(s);if(m){models(m.items||[]);lastModelRefresh=Date.now()}if(x){suggestions(x.items||[]);suggestionsLoaded=true}operation(o);$('#log').textContent=l.lines||'Waiting for activity.';$('#log').scrollTop=$('#log').scrollHeight}catch(e){$('#operation').textContent='Dashboard connection lost. Refresh the page.'}finally{refreshing=false}}
function announceActionError(message){actionNotice=message;actionNoticeUntil=Date.now()+15000;let e=$('#operation');e.className='op failed';e.textContent=message}
async function action(name,data){if(busy||actionPending)return;actionPending=true;syncActionButtons();try{let r=await post('/api/action',Object.assign({action:name},data||{}));if(r.error){actionPending=false;refreshSearchProfilesWhenDone=false;await refresh(true);announceActionError(r.error);if(name==='model'){$('#model-feedback').textContent=r.error;if(r.error.includes('Step 1'))focusPanel('#backend-panel');else focusPanel('#model-panel')}else if(['start','restart'].includes(name)){if(r.error.includes('Step 1'))focusPanel('#backend-panel');else if(r.error.includes('Step 2'))focusPanel('#model-panel')}syncActionButtons();return}if(name==='web-search')refreshSearchProfilesWhenDone=true;await refresh(true)}catch(e){actionPending=false;refreshSearchProfilesWhenDone=false;announceActionError('The request could not reach the manager. Check the connection and try again.');syncActionButtons()}}
$$('[data-action]').forEach(b=>b.onclick=()=>{const name=b.dataset.action;if(name==='uninstall'&&!confirm('Remove the llama.cpp container and project images? Your .env file and all downloaded and manual model files will be kept.'))return;if(name==='start'&&window.currentStatus?.service_running){announceActionError('The service is already running. Use Stop or Restart instead.');return}if(['start','restart'].includes(name)){if(!window.currentStatus?.image_installed||backendChoicePending){focusPanel('#backend-panel');return}if(!window.currentStatus?.model&&!window.currentStatus?.router_mode){focusPanel('#model-panel');return}}action(name)});
$('#model-form').onsubmit=e=>{e.preventDefault();if(!window.currentStatus?.image_installed||backendChoicePending){$('#model-feedback').textContent='Nothing was downloaded. Complete Step 1 above by installing the selected server image, then return here.';focusPanel('#backend-panel');return}let model=$('#model').value.trim();if(!model){$('#model-feedback').textContent='Choose an example or enter a Hugging Face model repository first.';focusPanel('#model-panel');$('#model').focus();return}action('model',{model})};
$('#image-form').onsubmit=e=>{e.preventDefault();action('install',{profile:$('#profile').value,mode:$('#mode').value,allow_unverified:$('#install-allow-unverified').checked})};
$('#profile').onchange=$('#mode').onchange=()=>{if(window.currentStatus)status(window.currentStatus)};
$('#recheck-cuda').onclick=()=>action('check-cuda');
$('#copy-cuda-test').onclick=async()=>{let command=window.currentStatus?.cuda_diagnostics?.test_command||'';if(!command){alert('The CUDA test command is not available until an NVIDIA GPU is detected.');return}try{await navigator.clipboard.writeText(command);alert('GPU test command copied. Run it in Windows PowerShell to verify the Docker GPU handoff.')}catch(e){prompt('Copy this GPU test command into Windows PowerShell:',command)}};
$('#context-preset').onchange=()=>{$('#context').classList.toggle('hidden',$('#context-preset').value!=='custom')};
$('#settings-form').onsubmit=e=>{e.preventDefault();let value=$('#context-preset').value==='custom'?$('#context').value:$('#context-preset').value;if(!value){announceActionError('Enter a custom context window between 512 and 1,048,576 tokens.');$('#context').focus();return}action('context',{context:value})};
$('#clear-cache').onclick=()=>{if(confirm('Remove downloaded model files? Manual models are kept.'))action('clear-cache')};
$('#copy-log').onclick=async()=>{let text=$('#log').textContent||'';try{await navigator.clipboard.writeText(text);alert('The complete activity log was copied.')}catch(e){let area=document.createElement('textarea');area.value=text;document.body.appendChild(area);area.select();document.execCommand('copy');area.remove();alert('The complete activity log was copied.')}};
$$('[data-integration]').forEach(b=>b.onclick=()=>action(b.dataset.integration,{target:b.dataset.integration==='web-search'?$('#search-target').value.trim():$('#target').value.trim(),discovery:$('#discovery').value}));
$('#search-target').onchange=updateSearchProfileReadiness;$('#refresh-search-profiles').onclick=()=>loadSearchProfiles(true);$('#target').onchange=updateOpenCodeProfileReadiness;$('#refresh-opencode-profiles').onclick=()=>loadOpenCodeProfiles(true);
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
            elif router_mode and not model:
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
            "context": env.get("LLAMA_CTX", "8192"),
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

    def run_integration(self, kind: str, target: str, discovery: str) -> Any:
        if kind == "web-search":
            helper = ROOT / "docker" / ("web-search.ps1" if self.manager.windows else "web-search.sh")
            # web-search.ps1 matches WSL profiles by the distro name, while
            # the dashboard displays them as ``wsl:<distro>``.
            web_target = target.removeprefix("wsl:")
            args = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-Action", "configure", "-Target", web_target] if self.manager.windows else ["bash", str(helper), "--action", "configure"])
        elif kind == "opencode":
            helper = ROOT / "docker" / ("opencode-configure.ps1" if self.manager.windows else "opencode-configure.sh")
            args = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper), "-Action", "configure", "-Target", target, "-DiscoveryMode", discovery] if self.manager.windows else ["bash", str(helper), "--action", "configure", "--mode", discovery, "--target", target])
        else:
            from rag import RagManager
            rag = RagManager(self.manager)
            if target.startswith("wsl:"):
                result = rag.connect_opencode(target="wsl", distro=target.removeprefix("wsl:"))
            else:
                result = rag.connect_opencode(target=target or "wsl")
            self.integration_state[kind] = {"ok": bool(result), "message": "Connected successfully." if result else "Could not connect. Check the live activity details."}
            return result
        self.log(f"Target: {target or 'current profile'}")
        # Capture is still performed by WebManager internally, but capture=False
        # marks this as a user operation whose output should be streamed.
        result = self.manager.run(args, capture=False)
        self.integration_state[kind] = {
            "ok": result.returncode == 0,
            "message": "Configured successfully. Restart OpenCode, then verify its MCP/model command." if result.returncode == 0 else f"Failed with exit code {result.returncode}. See live activity for details.",
        }
        if result.returncode == 0:
            self.log(f"{kind} setup reported success. Restart OpenCode and verify its MCP/model commands.")
        else:
            self.log(f"{kind} setup exited with code {result.returncode}.")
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

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized(): return
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc.lower() != self.headers.get("Host", "").lower():
            self.send_json({"error": "Cross-origin requests are not allowed."}, 403); return
        path = urlparse(self.path).path
        if path == "/api/logs/clear":
            with self.dashboard.log_lock: self.dashboard.log_lines.clear()
            self.send_json({"ok": True}); return
        if path != "/api/action": self.send_json({"error": "Not found"}, 404); return
        data = self.body(); action = str(data.get("action", "")).strip()
        manager = self.dashboard.manager
        def start(name: str, fn: Callable[[], Any]) -> None:
            if not self.dashboard.start_operation(name, fn): self.send_json({"error": "Another operation is already running."}, 409)
            else: self.send_json({"ok": True})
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
            def choose_model() -> Any:
                manager.set_env({"LLAMA_MODEL": model, "LLAMA_ROUTER_MODE": "false", "LLAMA_ARG_HF_FILE": ""})
                return manager.start_service(force=True)
            start(f"Downloading and {'switching to' if was_running else 'starting'} {model}", choose_model); return
        if action == "context":
            value = str(data.get("context", ""))
            if not value.isdigit() or not 512 <= int(value) <= 1048576: self.send_json({"error": "Context must be between 512 and 1,048,576."}, 400); return
            start("Saving context window", lambda: manager.set_env({"LLAMA_CTX": value}) or True); return
        if action == "clear-cache":
            if (manager.inspect() or {}).get("State", {}).get("Running"):
                self.send_json({"error": "Stop the service before removing downloaded model files."}, 400); return
            start("Removing downloaded model cache", manager.clear_downloaded_models); return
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
        if action in ("opencode", "web-search", "rag"):
            name = "Setting up SearXNG and connecting OpenCode" if action == "web-search" else f"Configuring {action}"
            start(name, lambda: self.dashboard.run_integration(action, str(data.get("target", "")), str(data.get("discovery", "current")))); return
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
