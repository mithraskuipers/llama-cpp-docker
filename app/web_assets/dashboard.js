const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)]; let busy=false, actionPending=false, refreshing=false, ragSettingsSaving=false, imageChoiceInitialized=false, contextChoiceInitialized=false, backendChoicePending=false, modelChoicePending=false, lastModelRefresh=0, lastRagRefresh=0, ragState=null, suggestionsLoaded=false, actionNotice='', actionNoticeUntil=0, lastCudaCategory=null, searchProfiles=[], searchProfilesError='', openCodeProfiles=[], openCodeProfilesError='';
let profileRequest = 0, openCodeProfilesLoading = false, searchProfilesLoading = false;
let searchProfilePlatform = '', integrationOperation = null;
let contextSave = null, savedContextThisSession = null, expectedOperation = null;
let contextProfileReport = null, contextProfileCheckPending = false;
let cleanupRequest = null, modelFiles = [], localOperation = null;
let ragSourceDraft = false, ragComputeDraft = false;
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function setReadiness(id,state,label){const node=document.getElementById(id);if(!node)return;node.className='status-chip '+state;const copy=node.querySelector('.status-copy');if(copy)copy.textContent=label}
function checklistItem(href, title, state, label, detail) {
  return `<li><a href="${href}"><span class="checklist-copy"><strong>${esc(title)}</strong>
    <span>${esc(detail)}</span></span><span class="status-chip ${state}"><span class="status-dot"></span>
    ${esc(label)}</span><span class="checklist-arrow" aria-hidden="true">&rarr;</span></a></li>`;
}
function renderCudaDiagnostics(d){d=d||{};let category=d.category||'unknown';if(category!==lastCudaCategory){$('#cuda-diagnostics-panel').open=d.state==='blocked';lastCudaCategory=category}$('#cuda-diagnostic-summary').textContent=d.summary||'No detailed CUDA diagnostic is available yet.';$('#cuda-diagnostic-facts').textContent=[d.host_gpus?.length?'Windows NVIDIA GPU: '+d.host_gpus.join(', '):'',d.driver?'Windows NVIDIA driver: '+d.driver:'',d.windows_build?'Windows build: '+d.windows_build:'',d.docker_os?'Docker engine OS type: '+d.docker_os:'',d.docker_server_version?'Docker Engine version: '+d.docker_server_version:'',d.compose_version?'Docker Compose version: '+d.compose_version:'',d.docker_wsl_engine?'Docker Desktop WSL 2 engine setting: '+d.docker_wsl_engine:'',d.wsl_status?'WSL version/status:\n'+d.wsl_status:''].filter(Boolean).join('\n')||'No host GPU details were reported.';$('#cuda-docker-output').textContent=d.docker_output||'No Docker error output is available.';$('#cuda-test-command').textContent=d.test_command||'The GPU test command is unavailable until an NVIDIA GPU is detected.';let steps=$('#cuda-next-steps');steps.replaceChildren();for(const step of d.next_steps||[]){let li=document.createElement('li');li.textContent=step;steps.appendChild(li)}}
const workspaceTitles = {overview:'Overview', chat:'Llama Chat', setup:'System setup', models:'Models', service:'llama.cpp Service', opencode:'OpenCode',
  search:'Web Search', rag:'Local RAG', voice:'Voice Assistant', 'open-webui':'Open WebUI', settings:'Settings'};
let activeWorkspace = '';
let overviewServiceState = {};
const activityPanel = $('#activity-panel');
const activityToggle = $('#activity-toggle');
const mobileLayout = matchMedia('(max-width: 720px), (max-width: 1000px) and (max-height: 540px) and (pointer: coarse)');
const activityLog = $('#log');
const activityPreference = 'llama.dashboard.activityOpen';
let activityChoice = null;
try { activityChoice = localStorage.getItem(activityPreference); } catch {}
let activityCursor = '', activityLines = [], visibleActivityLines = [], activityFollowing = true;
let activityUnread = false, activityPending = false;

function setActivityOpen(open, {remember = false, focus = false} = {}) {
  const restoreFocus = !open && activityPanel.contains(document.activeElement);
  if (open && mobileLayout.matches) setWorkspaceMenu(false);
  activityPanel.hidden = !open;
  document.querySelector('.studio').classList.toggle('with-activity', open);
  activityToggle.setAttribute('aria-expanded', String(open));
  $('#activity-toggle-label').textContent = mobileLayout.matches ? 'Activity' : open ? 'Hide activity' : 'Show activity';
  activityToggle.setAttribute('aria-label', open ? 'Hide activity' : 'Show activity');
  if (open) activityUnread = false;
  $('#activity-unread').hidden = !activityUnread;
  if (remember) {
    activityChoice = String(open);
    try { localStorage.setItem(activityPreference, activityChoice); } catch {}
  }
  if (open && activityFollowing) activityLog.scrollTop = activityLog.scrollHeight;
  if (open && focus) $('#activity-title').focus({preventScroll:true});
  if (restoreFocus) activityToggle.focus({preventScroll:true});
}

function renderActivity() {
  const filter = $('#activity-filter').value.trim().toLowerCase();
  const matches = filter ? visibleActivityLines.filter(line => line.toLowerCase().includes(filter)) : visibleActivityLines;
  const text = matches.join('\n') || (filter ? 'No matching log lines.' : 'Waiting for activity…');
  if (activityLog.textContent !== text) {
    if (!matches.length) {
      activityLog.textContent = text;
    } else {
      const output = document.createDocumentFragment();
      matches.forEach((line, index) => {
        if (index) output.append('\n');
        if (/^--- \S(?:.*\S)? ---$/.test(line)) {
          const title = document.createElement('span');
          title.className = index ? 'activity-operation spaced' : 'activity-operation';
          title.textContent = line;
          output.append(title);
        } else {
          output.append(line);
        }
      });
      activityLog.replaceChildren(output);
    }
  }
  if (activityFollowing && !activityPanel.hidden) activityLog.scrollTop = activityLog.scrollHeight;
  $('#activity-count').textContent = filter ? `${matches.length} of ${visibleActivityLines.length} lines` : `${visibleActivityLines.length} / 600 recent lines`;
  $('#activity-follow').textContent = activityFollowing ? 'Pause' : activityPending ? 'Jump to latest' : 'Resume';
  $('#copy-log').disabled = visibleActivityLines.length === 0;
  $('#clear-log').disabled = activityLines.length === 0;
}

function followActivity(follow) {
  activityFollowing = follow;
  if (follow) {
    visibleActivityLines = activityLines;
    activityPending = false;
  }
  renderActivity();
}

function receiveActivity(payload) {
  const reset = activityCursor.split(':')[0] !== payload.cursor.split(':')[0];
  activityCursor = payload.cursor;
  if (typeof payload.lines !== 'string') return;
  const hadActivity = activityLines.length > 0;
  activityLines = payload.lines ? payload.lines.split('\n') : [];
  if (activityPanel.hidden && activityLines.length) activityUnread = true;
  if (!activityLines.length) activityUnread = false;
  $('#activity-unread').hidden = !activityUnread;
  if (reset || activityFollowing || !activityLines.length || !hadActivity) {
    visibleActivityLines = activityLines;
    activityPending = false;
  } else {
    activityPending = true;
  }
  const latest = activityLines.at(-1) || 'Waiting for activity.';
  $('#activity-preview').textContent = latest;
  $('#activity-preview').title = latest;
  renderActivity();
}

async function watchActivity() {
  // The server holds this request until a line arrives or the wait expires.
  // This feed stays independent of slow image, model, and profile probes.
  for (;;) {
    let delay = 160;
    try {
      const reply = await fetch('/api/logs?after=' + encodeURIComponent(activityCursor), {cache:'no-store'});
      if (!reply.ok) throw new Error('Activity feed unavailable');
      const payload = await reply.json();
      receiveActivity(payload);
      $('#activity-connection').textContent = 'Live · Manager output';
      activityPanel.classList.remove('activity-reconnecting');
    } catch {
      $('#activity-connection').textContent = 'Reconnecting…';
      activityPanel.classList.add('activity-reconnecting');
      delay = 2500;
    }
    await new Promise(resolve => setTimeout(resolve, delay));
  }
}

activityToggle.onclick = () => setActivityOpen(activityPanel.hidden, {remember:true, focus:true});
$('#activity-close').onclick = () => setActivityOpen(false, {remember:true});
$('#activity-filter').oninput = renderActivity;
$('#activity-follow').onclick = () => followActivity(!activityFollowing);
activityLog.addEventListener('scroll', () => {
  if (activityFollowing && !activityPanel.hidden &&
      activityLog.scrollHeight - activityLog.clientHeight - activityLog.scrollTop > 12) followActivity(false);
}, {passive:true});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !activityPanel.hidden && (activityPanel.contains(document.activeElement) ||
      document.activeElement === activityToggle)) setActivityOpen(false, {remember:true});
});
const workspaceMenu = $('#workspace-menu');
const workspaceSidebar = $('.studio-sidebar');
const workspaceScrim = $('#workspace-menu-scrim');
const contentHeader = $('.studio-content header');

function setWorkspaceMenu(open, restoreFocus = false) {
  workspaceMenu.setAttribute('aria-expanded', String(open));
  workspaceMenu.textContent = open ? 'Close' : 'Menu';
  workspaceSidebar.classList.toggle('menu-open', open);
  workspaceScrim.hidden = !open;
  if (restoreFocus) workspaceMenu.focus({preventScroll:true});
}
workspaceMenu.onclick = () => {
  const opening = workspaceMenu.getAttribute('aria-expanded') !== 'true';
  if (opening && !activityPanel.hidden) setActivityOpen(false);
  setWorkspaceMenu(opening);
};
workspaceScrim.onclick = () => setWorkspaceMenu(false, true);
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && workspaceMenu.getAttribute('aria-expanded') === 'true') {
    setWorkspaceMenu(false, true);
  }
});
function updateScrollOffset() {
  const header = mobileLayout.matches ? workspaceSidebar : contentHeader;
  document.documentElement.style.setProperty('--workspace-scroll-offset', (header.offsetHeight + 10) + 'px');
}
function placeActivityButton() {
  const wasFocused = document.activeElement === activityToggle;
  const menuWasFocused = workspaceSidebar.contains(document.activeElement);
  const slot = $(mobileLayout.matches ? '#mobile-activity-slot' : '#desktop-activity-slot');
  slot.append(activityToggle);
  setWorkspaceMenu(false);
  setActivityOpen(!activityPanel.hidden);
  if (wasFocused) activityToggle.focus({preventScroll:true});
  else if (menuWasFocused && mobileLayout.matches) workspaceMenu.focus({preventScroll:true});
  updateScrollOffset();
}
mobileLayout.addEventListener('change', placeActivityButton);
const chromeSizes = new ResizeObserver(updateScrollOffset);
chromeSizes.observe(workspaceSidebar);
chromeSizes.observe(contentHeader);
setActivityOpen(activityChoice === 'true');
placeActivityButton();

function showWorkspace(name) {
  if (!workspaceTitles[name] || activeWorkspace === name) return;
  setWorkspaceMenu(false);
  activeWorkspace = name;
  document.dispatchEvent(new CustomEvent('workspace-change', {detail:name}));
  $$('[data-workspace]').forEach(panel => panel.hidden = panel.dataset.workspace !== name);
  $$('.studio-nav [data-view]').forEach(link => {
    if (link.dataset.view === name) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  $('#workspace-title').textContent = workspaceTitles[name];
}
function panelFromHash() { return document.getElementById(location.hash.slice(1)); }
function openWorkspaceFromLocation() {
  const panel = panelFromHash();
  if (panel === activityPanel) {
    if (!activeWorkspace) showWorkspace('overview');
    setActivityOpen(true);
    return;
  }
  showWorkspace(panel?.dataset.workspace || 'overview');
  if (panel?.dataset.workspace && panel.id !== 'overview') focusPanel('#' + panel.id, false);
  else window.scrollTo({top:0, behavior:'instant'});
}
function focusPanel(selector, changeLocation = true) {
  const target = document.getElementById(selector.slice(1));
  if (!target) return;
  if (target === activityPanel) {
    setActivityOpen(true, {remember:true, focus:true});
    return;
  }
  setWorkspaceMenu(false);
  if (target.dataset.workspace) showWorkspace(target.dataset.workspace);
  if (target instanceof HTMLDetailsElement) target.open = true;
  if (changeLocation && location.hash !== selector) history.pushState(null, '', selector);
  const behavior = matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
  const workspaceLink = $('.studio-nav [aria-current="page"]');
  if (mobileLayout.matches && workspaceLink?.hash === selector) window.scrollTo({top:0, behavior});
  else target.scrollIntoView({behavior, block:'start'});
  target.classList.remove('attention');
  void target.offsetWidth;
  target.classList.add('attention');
  target.setAttribute('tabindex','-1');
  target.focus({preventScroll:true});
  window.setTimeout(() => target.classList.remove('attention'), 1900);
}
document.addEventListener('click', event => {
  const link = event.target.closest('a[href^="#"]');
  if (!link || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
  const href = link.getAttribute('href');
  if (href !== '#activity-panel' && !document.getElementById(href.slice(1))?.dataset.workspace) return;
  event.preventDefault();
  focusPanel(href);
});
window.addEventListener('popstate', openWorkspaceFromLocation);
window.addEventListener('hashchange', openWorkspaceFromLocation);
openWorkspaceFromLocation();
$('#overview-next').onclick = () => focusPanel($('#overview-next').dataset.target);
async function get(path){let r=await fetch(path,{signal:AbortSignal.timeout(20000)});return r.json()}
async function post(path,data){let r=await fetch(path,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(data||{})});return r.json()}
function updateRagIntegrationButtons(){
  const connect=$('[data-integration="rag"]'), disconnect=$('[data-integration="rag-undo"]');
  if(!connect||!disconnect)return;
  const profile = selectedOpenCodeProfile();
  const available=Boolean(profile?.OpenCode&&profile.OpenCode!=='Not detected');
  const outdated=profile?.RagStatus==='outdated';
  const registered=profile?.RagStatus==='connected'||outdated;
  const conflict=profile?.RagStatus==='conflict';
  const canConnect=Boolean(available&&profile.RagStatus&&!conflict&&ragState?.image_ready&&ragState?.index_ready&&!ragState?.rebuild_required&&!ragState?.missing_sources?.length);
  connect.dataset.ready=String(canConnect);
  disconnect.dataset.ready=String(available&&registered);
  connect.textContent=registered?'Update Local RAG connection':'Connect Local RAG';
  if(openCodeProfilesLoading){setReadiness('rag-connection-readiness','neutral','Checking profile');$('#rag-profile-readiness').textContent='Checking Local RAG connection for this profile...'}
  else if(!profile){setReadiness('rag-connection-readiness','neutral','Choose profile');$('#rag-profile-readiness').textContent=openCodeProfilesError||'No OpenCode profile found. Refresh profiles or install OpenCode.'}
  else if(!available){setReadiness('rag-connection-readiness','error','OpenCode unavailable');$('#rag-profile-readiness').textContent=profile.Label+' does not have a detected OpenCode installation or config.'}
  else if(conflict){setReadiness('rag-connection-readiness','error','Name conflict');$('#rag-profile-readiness').textContent='This profile already uses the name “localrag” for an entry this app does not manage. Rename or remove that entry in OpenCode config before connecting; it will be left untouched.'}
  else if(!profile.RagStatus||profile.RagStatus==='unknown'){setReadiness('rag-connection-readiness','neutral','Status unavailable');$('#rag-profile-readiness').textContent='Could not inspect the Local RAG entry in this profile. Refresh profiles; connection changes will still be checked before applying.'}
  else if(outdated){setReadiness('rag-connection-readiness','error','Update required');$('#rag-profile-readiness').textContent='This Local RAG entry uses an older launcher. Update it to use Windows Docker Desktop.'}
  else if(registered){setReadiness('rag-connection-readiness','ok','Local RAG registered');$('#rag-profile-readiness').textContent=ragState?.rebuild_required?'Folder settings changed. Rebuild the index before updating the registered entry.':'Local RAG is registered for '+profile.Label+'. Check /mcps in OpenCode to confirm it is connected.'}
  else if(!ragState?.image_ready){setReadiness('rag-connection-readiness','neutral','Setup required');$('#rag-profile-readiness').textContent='Local RAG is not connected to '+profile.Label+'. Build the RAG Docker image before connecting.'}
  else if(!ragState?.index_ready||ragState?.rebuild_required||ragState?.missing_sources?.length){setReadiness('rag-connection-readiness','neutral','Index required');$('#rag-profile-readiness').textContent='Local RAG is not connected to '+profile.Label+'. Build or update the index, and resolve any folder warnings, before connecting.'}
  else{setReadiness('rag-connection-readiness','neutral','Not connected');$('#rag-profile-readiness').textContent='Local RAG is not connected to '+profile.Label+'. Connect affects this profile only; Web Search stays independent.'}
  syncActionButtons();
}
function renderRagCompute() {
  const selector = $('#rag-compute');
  const cudaReady = Boolean(window.currentStatus?.cuda_ready);
  if (!ragComputeDraft) selector.value = ragState?.compute_configured ? ragState.compute_mode : cudaReady ? 'cuda' : 'cpu';
  selector.options[0].textContent = 'CPU';
  selector.options[1].textContent = cudaReady ? 'NVIDIA CUDA (recommended)' : 'NVIDIA CUDA';
  $('#rag-compute-guidance').textContent = cudaReady
    ? 'CUDA is available and recommended for new installations. You can also choose CPU.'
    : 'Choose CPU, or check NVIDIA GPU access in System setup before using CUDA.';
}
function renderRagState(state){
  ragState=state||{};
  if (!ragSourceDraft) {
    $('#rag-sources').value = (ragState.sources || []).join('; ');
    $('#rag-include-subdirs').checked = ragState.include_subdirs !== false;
  }
  renderRagCompute();
  const missing=ragState.missing_sources||[], mode=(ragState.compute_mode||'cpu').toUpperCase();
  const rebuild=Boolean(ragState.rebuild_required);
  if (rebuild || !ragState.index_ready) $('#rag-results').hidden = true;
  const label=missing.length?'Folder unavailable':rebuild?'Rebuild required':ragState.index_ready?'Index ready':ragState.image_ready?(ragState.sources?.length?'Build index':'Choose folders'):'Needs setup';
  setReadiness('rag-readiness',missing.length?'error':rebuild?'neutral':ragState.index_ready?'ok':'neutral',label);
  $('#overview-rag-state').textContent = label;
  $('[data-rag-action="rebuild"]').classList.toggle('hidden', !ragState.manifest_exists && !rebuild);
  $('[data-rag-action="ingest"]').classList.toggle('hidden', rebuild);
  $('#rag-search-guidance').textContent = missing.length ? 'Restore the source folders before searching.'
    : rebuild ? 'Rebuild the index to search the updated folders.'
    : ragState.index_ready ? 'Search the index to check that it can find your documents.'
    : 'Build an index to try a search.';
  $('#rag-image-status').textContent=ragState.image_ready?`${mode} RAG image is installed. Embedding and retrieval run in the container.`:`${mode} RAG image is not installed yet. Build it here before scanning or indexing.`;
  const folderLine = ragState.sources?.length ? '' : 'Save at least one source folder to build the index.';
  const countLine=ragState.manifest_exists?`Index: ${ragState.files||0} files · ${ragState.chunks||0} chunks.`:'No index has been built.';
  $('#rag-index-status').textContent=[folderLine,ragState.include_subdirs===false?'Subfolders excluded.':'Subfolders included.',countLine,missing.length?`Unavailable: ${missing.join('; ')}`:'',rebuild?'Folder settings changed. Rebuild before searching or connecting OpenCode.':''].filter(Boolean).join(' ');
  updateRagIntegrationButtons();
  if (window.currentStatus) renderChatToolStates(window.currentStatus);
}
async function loadRagState(force=false){
  if(!force&&Date.now()-lastRagRefresh<10000)return;
  try{const state=await get('/api/rag/state');renderRagState(state);lastRagRefresh=Date.now()}
  catch(error){setReadiness('rag-readiness','error','Status unavailable');$('#rag-index-status').textContent='Could not read RAG status. Refresh the dashboard and try again.'}
}
function status(s) {
  window.currentStatus = s;
  renderRagCompute();
  renderHfTokenState(s);
  if (!imageChoiceInitialized) {
    $('#profile').value = s.backend_profile || 'cpu';
    $('#mode').value = s.image_mode || 'prebuilt';
    imageChoiceInitialized = true;
  }
  if (!backendProfileEdited) {
    $('#profile').value = !s.image_installed && !s.service_running && s.cuda_ready ? 'cuda' : s.backend_profile || 'cpu';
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
    if (!hasPreset) $('#context').value = current;
    updateContextInput();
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
  const modelValue = s.router_mode ? 'Model library' : s.model || 'Not selected';
  const imageMismatch = Boolean(s.server_image_changed);
  const routerMismatch = serviceActive && s.router_mode !== s.running_router_mode;
  const contextMismatch = serviceActive && s.running_context !== s.context;
  const bindMismatch = serviceActive && s.running_bind && s.saved_bind !== s.running_bind;
  const savedTools = [...(s.chat_tools?.saved || [])].sort().join(',');
  const attemptedTools = [...(s.chat_tools?.attempted || [])].sort().join(',');
  const staleMcpDefault = Boolean(s.chat_tools?.loaded?.length && s.chat_tools.mcp_default === false);
  const staleTriggerPhrases = (s.chat_tools?.loaded || []).some(tool =>
    s.chat_tools?.prompts?.[tool] && s.chat_tools.prompts[tool] !== s.chat_tools.active_prompts?.[tool]);
  const staleToolNames = (s.chat_tools?.loaded || []).some(tool =>
    s.chat_tools?.names?.[tool] && s.chat_tools.names[tool] !== (s.chat_tools.active_names?.[tool] || s.chat_tools.default_names?.[tool]));
  const toolsMismatch = serviceActive && (s.chat_tools?.lan_settings_pending || staleMcpDefault || staleTriggerPhrases || staleToolNames ||
    (savedTools !== attemptedTools && Boolean((s.chat_tools?.permitted ?? s.chat_tools?.local_only) || attemptedTools)));
  const reasons = serviceActive ? {
    image: imageMismatch && 'server image',
    router: routerMismatch && 'model library',
    context: contextMismatch && 'context window',
    network: bindMismatch && 'network access',
    tools: toolsMismatch && 'Llama Chat tools',
    rag: s.chat_tools?.rag_runtime_changed && 'Local RAG runtime',
    hf: s.hugging_face_restart_pending && 'Hugging Face access'
  } : {};
  const serviceNeedsRestart = Object.values(reasons).some(Boolean);
  const restartDetail = serviceNeedsRestart ? 'Restart llama.cpp to apply the saved changes.' : '';
  renderRestartState(reasons);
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

  const modelState = needsImage ? 'neutral' : needsModel || modelSelectionPending ? 'pending' : 'ok';
  const modelLabel = needsImage ? 'Needs image' : modelSelectionPending ? 'Unsaved choice' : needsModel ? 'Choose model' : s.router_mode && !s.model ? 'Library ready' : 'Configured';
  const systemLabel = !dockerReady ? 'Docker needed' : s.compose_issue ? 'Compose issue' : selectedProfile === 'cuda' && !cudaReady ? 'CUDA needed' : prebuiltDriverTooOld ? 'Driver update' : 'Checks passed';
  const systemState = systemReady ? 'ok' : !dockerReady || s.compose_issue ? 'error' : 'pending';
  const serviceState = serviceFailed ? 'error' : serviceNeedsRestart ? 'pending' : serviceRunning ? 'ok' : 'pending';
  const serviceLabel = serviceFailed ? 'Failed' : serviceNeedsRestart ? 'Restart needed' : serviceRunning ? 'Running' : serviceStarting ? 'Starting' : 'Stopped';
  const serviceDetail = restartDetail || (imageMismatch && serviceRunning
    ? 'Restart llama.cpp to use the selected server image.'
    : s.service_detail || (serviceRunning ? 'The server is online and accepting requests.' : 'The server is stopped.'));

  const search = s.searxng || {};
  const searchRunning = Boolean(search.running);
  const searchState = String(search.state || 'checking');
  const searchLabel = searchRunning ? 'Running' : searchState === 'unavailable' ? 'Docker unavailable' : searchState === 'not installed' ? 'Needs setup' : searchState === 'checking' ? 'Checking' : 'Stopped';
  setReadiness('web-search-readiness', searchRunning ? 'ok' : searchState === 'unavailable' ? 'error' : 'neutral', searchLabel);
  $('#overview-search-state').textContent = searchLabel;

  const setupTarget = !systemReady ? '#requirements-panel' : needsImage ? '#backend-panel' : needsModel ? '#model-panel' : '';
  const setupLabel = !systemReady ? 'Review system setup' : needsImage ? 'Install the server image' : 'Choose a model';
  const needsSetup = setupTarget && !serviceActive;
  const host = location.hostname;
  const localBrowser = ['localhost', '127.0.0.1', '[::1]'].includes(host);
  const listenEverywhere = ['0.0.0.0', '::', '[::]'].includes(s.running_bind);
  const port = Number(s.published_port ?? s.port);
  const reachableHost = localBrowser || listenEverywhere || host === s.running_bind;
  const apiURL = serviceRunning && Number.isInteger(port) && port > 0 && port <= 65535 && reachableHost
    ? new URL('http://' + (localBrowser ? '127.0.0.1' : host) + ':' + port) : null;
  const needsChatKey = Boolean(s.chat_tools?.api_key_required);
  const managedTools = s.chat_tools?.saved?.length || s.chat_tools?.loaded?.length;
  const lanChatBlocked = !localBrowser && needsChatKey && !s.chat_tools?.lan_enabled;
  const serviceURL = apiURL && !lanChatBlocked
    ? (needsChatKey || managedTools || !localBrowser ? new URL('/llama-chat/', window.location.href) : apiURL) : null;
  const chatUnavailable = !serviceRunning ? ''
    : !port ? 'The running container has no published chat port. Restart llama.cpp in Service.'
    : bindMismatch ? 'Network access is saved. Restart llama.cpp in Service to apply it.'
    : lanChatBlocked ? 'Restart llama.cpp to apply this launch’s network settings, then open chat again.'
    : 'Open the manager on the host computer, or select network access at startup and restart llama.cpp.';
  const statusMarkup =
    checklistItem(!systemReady ? '#requirements-panel' : '#backend-panel', 'System setup',
      !systemReady ? systemState : needsImage ? 'pending' : 'ok',
      !systemReady ? systemLabel : needsImage ? 'Needs image' : 'Ready',
      !systemReady ? 'Check Docker and your selected compute backend.' : needsImage ? 'Choose and install a server image.' : (s.backend || selectedProfile.toUpperCase())) +
    checklistItem('#model-panel', 'Models', modelState, modelLabel,
      needsModel ? 'Choose and download a local model.' : modelValue) +
    checklistItem('#service-panel', 'llama.cpp Service', serviceState, serviceLabel,
      serviceNeedsRestart ? 'Apply your saved changes.' : 'Start, restart, or stop the local server.') +
    checklistItem('#llama-chat-panel', 'Llama Chat', serviceURL ? 'ok' : 'neutral', serviceURL ? 'Ready' : 'Waiting',
      serviceURL ? 'Open the browser chat and choose a model.' : 'Available when the local server is reachable.');
  if ($('#status').innerHTML !== statusMarkup) $('#status').innerHTML = statusMarkup;
  const overall = $('#global-readiness');
  const overallLabel = $('#global-readiness-label');
  const nextButton = $('#overview-next');
  const nextTarget = needsSetup ? setupTarget : '#service-panel';
  const nextLabel = needsSetup ? setupLabel : serviceFailed ? 'Troubleshoot service' : serviceNeedsRestart ? 'Review pending changes' : serviceActive ? 'Manage service' : 'Go to Start service';
  nextButton.dataset.target = nextTarget;
  nextButton.textContent = nextLabel;
  $('#overview-heading').textContent = serviceFailed ? 'The server needs attention'
    : serviceNeedsRestart ? 'Changes are ready to apply'
    : serviceURL ? 'Your local chat is ready'
    : serviceActive ? (serviceStarting ? 'Starting llama.cpp' : 'llama.cpp is running')
    : needsSetup ? 'Set up local inference' : 'Ready to start llama.cpp';
  $('#overview-detail').textContent = needsSetup
    ? (!systemReady ? 'Check Docker and your selected compute backend to get started.'
      : needsImage ? 'Install the server image before downloading a model.' : 'Download a model to start chatting.')
    : serviceURL && !serviceNeedsRestart ? 'Open Llama Chat, choose a model, and send a message.' : serviceDetail;
  $('#overview-context').textContent = Number(serviceActive ? s.running_context : s.context).toLocaleString();
  $('#overview-context-note').textContent = contextMismatch ? 'Saved for next restart: ' + Number(s.context).toLocaleString()
    : serviceActive ? 'Configured tokens in the running service' : 'Configured tokens for next start';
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
    ? (systemReady ? 'Install the selected server image to continue.' : 'Review the system checks before installing.')
    : 'The selected server image is installed.';
  if (needsImage && systemReady && selectedProfile === 'cuda' && !backendProfileEdited && !s.image_installed) {
    $('#image-guidance').textContent = 'Docker can use your NVIDIA GPU. CUDA GPU is selected. You can still choose CPU.';
  }
  $('#image-form button[type=submit]').textContent = needsImage ? 'Install server image' : 'Reinstall selected image';
  $('#requirements-next').classList.toggle('hidden', !systemReady);
  $('#setup-next').classList.toggle('hidden', needsImage || !systemReady);
  $('#models-setup-link').classList.toggle('hidden', !needsImage || !imageChoiceInitialized);
  $('#models-next').classList.toggle('hidden', Boolean(needsSetup));
  $('#models-next').textContent = serviceURL ? 'Go to Llama Chat' : 'Continue to Service';
  $('#models-next').href = serviceURL ? '#llama-chat-panel' : '#service-panel';
  const modelNote = $('#model-feedback');
  if (!modelChoicePending) {
    modelNote.textContent = needsImage ? 'Install the server image before downloading a model.'
      : s.router_mode ? 'Download a model to the shared library, then choose it in your chat app.'
      : 'Choose an example or enter a model repository.';
  }
  $('#model-form button[type=submit]').textContent = s.router_mode ? 'Download to library' : s.service_running ? 'Download & switch model' : 'Download & start';

  $('#service-model').textContent = serviceActive
    ? (s.running_router_mode ? 'Model library (loads on demand)' : s.running_model || s.model || 'Not reported')
    : (s.router_mode ? 'Model library configured' : s.model || 'No model configured');
  $('#service-port').textContent = s.port || 'Assigned on start';
  $('#service-guidance').textContent = needsSetup
    ? (!systemReady ? 'Resolve the system checks before starting llama.cpp.'
      : needsImage ? 'Install the server image before starting llama.cpp.' : 'Choose a model before starting llama.cpp.')
    : serviceDetail;
  const serviceNext = $('#service-next');
  serviceNext.classList.toggle('hidden', !needsSetup && !serviceFailed);
  serviceNext.href = needsSetup ? setupTarget : '#activity-panel';
  serviceNext.textContent = needsSetup ? setupLabel : 'View startup log';
  $('[data-action="start"]').classList.toggle('hidden', serviceActive);
  $('[data-action="restart"]').classList.toggle('primary', Boolean(serviceNeedsRestart));
  $('#chat-next').href = needsSetup ? setupTarget : '#service-panel';
  $('#chat-next').textContent = needsSetup ? setupLabel : 'Service controls';
  $('#llama-chat-guidance').textContent = serviceURL ? 'Choose a model after opening the chat.'
    : needsSetup ? 'Finish setup to open Llama Chat.' : chatUnavailable || (serviceActive ? 'The service is starting.' : 'Start llama.cpp to open the browser chat.');
  $('#chat-restart-link').classList.toggle('hidden', !toolsMismatch && !reasons.rag);
  renderContextStatus(s);

  const links = $('#service-links');
  const chat = $('#overview-chat');
  const serviceLinkKey = serviceURL ? serviceURL.href + ' ' + apiURL.href : chatUnavailable || 'stopped';
  chat.classList.toggle('hidden', !serviceURL);
  nextButton.classList.toggle('hidden', Boolean(serviceURL && !serviceNeedsRestart));
  nextButton.classList.toggle('primary', !serviceURL || Boolean(serviceNeedsRestart));
  chat.classList.toggle('primary', Boolean(serviceURL && !serviceNeedsRestart));
  if (serviceURL) chat.href = serviceURL.href;
  else chat.removeAttribute('href');
  renderChatTools(s, serviceURL);
  renderChatPrompts(s);
  if (links.dataset.endpoint !== serviceLinkKey) {
    links.dataset.endpoint = serviceLinkKey;
    links.replaceChildren();
    if (serviceURL) {
      for (const [label, url] of [['Open Llama Chat', serviceURL], ['Model API', new URL('/v1/models', apiURL)]]) {
      const link = document.createElement('a');
      link.className = label === 'Open Llama Chat' ? 'button primary' : 'button';
      link.href = url.href;
      link.target = '_blank';
      link.rel = 'noopener';
      link.textContent = label;
        links.append(link);
      }
    } else {
      links.textContent = chatUnavailable || 'Chat and API links appear once llama.cpp is ready.';
    }
  }
  $('#searxng-state').textContent = searchRunning ? 'SearXNG is running in Docker.'
    : searchState === 'unavailable' ? 'Start Docker before setting up SearXNG.'
    : searchState === 'not installed' ? 'Start SearXNG to download and launch its Docker image.'
    : searchState === 'checking' ? 'Checking SearXNG.' : 'SearXNG is stopped.';
  $('#search-system-link').classList.toggle('hidden', searchState !== 'unavailable');
  const address = $('#searxng-address');
  const searchPage = searchRunning && search.published_port ? '/searxng/' : '';
  const addressKey = searchPage || (searchRunning ? 'unpublished' : 'stopped');
  if (address.dataset.endpoint !== addressKey) {
    address.dataset.endpoint = addressKey;
    if (searchPage) {
      const open = document.createElement('a');
      open.className = 'button';
      open.href = searchPage;
      open.target = '_blank';
      open.rel = 'noopener';
      open.textContent = 'Open SearXNG';
      address.replaceChildren(open);
    } else {
      address.textContent = searchRunning ? 'SearXNG is running without a published port. Use Refresh the SearXNG runtime to restore access.'
        : 'Start SearXNG to open the search page.';
    }
  }
  const searchStart = $('[data-action="searxng-start"]');
  searchStart.classList.toggle('hidden', searchRunning);
  searchStart.textContent = searchState === 'not installed' ? 'Install & start SearXNG' : 'Start SearXNG';
  renderDownloadCheckpoints(s.download_checkpoints || []);
  updatePrimaryStep();
  updateSearchProfileReadiness();
  updateSavedOpenCodeContext(s);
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
    return {panel: '#backend-panel', label: 'Go to server image', detail: 'Install the server image in System setup, then start llama.cpp to apply it.'};
  }
  if (!s.model && !s.router_mode) {
    return {panel: '#model-panel', label: 'Go to model setup', detail: 'Choose a model on the Models page and start llama.cpp to apply it.'};
  }
  return s.service_running
    ? {panel: '#service-panel', label: 'Go to Restart service', detail: 'Choose Restart service to apply it. This interrupts active requests.'}
    : {panel: '#service-panel', label: 'Go to Start service', detail: 'Choose Start service to apply it.'};
}
function renderContextStatus(s) {
  const tokens = Number(s.context).toLocaleString();
  const selected = Number(selectedContext());
  const hasDraft = Number.isInteger(selected) && selected >= 512 && selected <= 1048576 && selected !== Number(s.context);
  const next = contextNextStep(s);
  const settingsMessage = hasDraft ? 'Unsaved selection: ' + selected.toLocaleString() + ' tokens. Saved: ' + tokens + ' tokens.'
    : next ? 'Saved context: ' + tokens + ' tokens. ' + next.detail
    : 'The running service is configured for ' + tokens + ' tokens. The model and request slots determine the context available to each request.';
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
      (contextSavedHere && s.service_state === 'RUNNING' ? ' Check the live model context to verify the updated limit.' : '')
    : 'Context on next start: ' + tokens + ' tokens.';
}
function finishContextSave(o) {
  if (!contextSave || o.started !== contextSave.started || o.running) return;
  if (o.success !== true) {
    $('#context-check-result').textContent = o.latest || 'The context change did not complete. See the activity log.';
    contextSave = null;
    return;
  }
  const s = window.currentStatus;
  if (!s || Number(s.context) !== contextSave.tokens) return;
  savedContextThisSession = contextSave.tokens;
  const applied = contextSave.applied;
  contextSave = null;
  renderContextStatus(s);
  if (o.status === 'warning') $('#context-check-result').textContent = o.latest;
  else if (applied) checkLiveContext();
  else $('#context-check-result').textContent = o.latest || 'Context saved.';
}
function renderChatTools(state, serviceURL) {
  for (const chat of $$('[data-open-llama-chat]')) {
    chat.classList.toggle('hidden', !serviceURL);
    if (serviceURL) chat.href = serviceURL.href;
    else chat.removeAttribute('href');
  }
  setReadiness('llama-chat-readiness', serviceURL ? 'ok' : 'neutral', serviceURL ? 'Ready to open' : 'Start llama.cpp first');
  renderChatToolStates(state);
}
function renderChatToolStates(state) {
  const {saved = [], attempted = [], loaded = [], local_only = true, permitted = local_only, lan_enabled, api_key_required} = state.chat_tools || {};
  const note = $('#llama-chat-tools-note');
  note.textContent = !permitted
    ? 'To use these tools over the LAN, relaunch in network mode and opt in to LAN tools. You can also use local-only mode.'
    : lan_enabled ? 'LAN tools are allowed for this launch. Restart llama.cpp after changing tools.'
      : 'Restart llama.cpp after changing tools. These choices do not change any OpenCode profile.';
  $('#chat-api-key-note').hidden = !(lan_enabled || api_key_required);

  for (const [tool, label] of [['rag', 'Local RAG'], ['search', 'Web Search']]) {
    const enabled = saved.includes(tool);
    const active = Boolean(state.service_running && loaded.includes(tool));
    let message = 'Off in Llama Chat.';
    const chat = state.chat_tools;
    const runningName = chat?.active_names?.[tool] || chat?.default_names?.[tool];
    const pendingName = active && runningName && chat.names?.[tool] !== runningName;
    if (runningName) $('#chat-' + tool + '-active-name').textContent = active ? runningName : chat.names?.[tool] || runningName;
    if (enabled && active) message = pendingName ? 'Saved name: ' + chat.names[tool] + '. Restart llama.cpp to apply it.'
      : chat?.prompts?.[tool] !== chat?.active_prompts?.[tool]
      ? 'Phrase saved. Restart llama.cpp to apply it to this tool.'
      : 'Configured in the running server. Test tools and model to verify.';
    else if (enabled && !permitted) message = 'Saved. Enable LAN tools at startup or switch to local-only mode.';
    else if (enabled && !state.service_running) message = 'Saved for the next start.';
    else if (enabled && attempted.includes(tool)) message = 'Could not load at startup. Review the activity log.';
    else if (enabled) message = 'Saved. Restart llama.cpp to load it.';
    else if (active) message = 'Turned off for the next restart. Still configured in this server.';
    if (tool === 'rag' && permitted) {
      if (!ragState?.image_ready || !ragState?.index_ready) message += ' Build the Local RAG index first.';
      else if (ragState.rebuild_required || ragState.missing_sources?.length) message += ' Review the Local RAG index and source folders.';
    }
    if (tool === 'search' && state.searxng?.running === false && permitted) {
      message += ' Start SearXNG to use Web Search.';
    }
    for (const readout of $$('[data-chat-tool-state="' + tool + '"]')) {
      if (readout.textContent !== message) readout.textContent = message;
    }
    for (const button of $$('[data-chat-tool="' + tool + '"]')) {
      button.textContent = enabled ? 'Disable for Llama Chat' : 'Enable for Llama Chat';
      button.setAttribute('aria-label', `${enabled ? 'Disable' : 'Enable'} ${label} for Llama Chat`);
    }
  }
}

function renderPromptExample(tool) {
  const example = $('#chat-' + tool + '-example');
  const phrase = $('#chat-' + tool + '-phrase').value.trim();
  if (!phrase) {
    example.textContent = 'Enter a trigger to see an example.';
    return;
  }
  const question = example.dataset.chatExample;
  if (tool !== 'search') example.textContent = phrase + ' ' + question + '.';
  else if (/^use\s/i.test(phrase)) {
    const exampleQuestion = /\b(?:for|on|about)$/i.test(phrase) ? question.replace(/^find /, '') : question;
    example.textContent = phrase + ' ' + exampleQuestion + '.';
  }
  else example.textContent = 'Use ' + phrase + ' to ' + question + '.';
}
const chatToolForms = $$('[data-chat-prompt], [data-chat-name]');
function chatFormSettings(form) {
  const nameForm = form.hasAttribute('data-chat-name');
  return {
    tool: nameForm ? form.dataset.chatName : form.dataset.chatPrompt,
    input: form.querySelector('input'),
    reset: form.querySelector('button[type="button"]'),
    field: nameForm ? 'name' : 'phrase',
    settings: nameForm ? 'names' : 'prompts',
  };
}
function renderChatPrompts(state) {
  for (const form of chatToolForms) {
    const {tool, input, settings, field} = chatFormSettings(form);
    const value = state.chat_tools?.[settings]?.[tool];
    if (typeof value !== 'string') continue;
    if (input.dataset.saved === undefined || input.value === input.dataset.saved) input.value = value;
    input.dataset.saved = value;
    if (field === 'phrase') renderPromptExample(tool);
  }
}
for (const form of chatToolForms) {
  const {tool, input, reset, settings, field} = chatFormSettings(form);
  input.oninput = () => {
    if (field === 'phrase') renderPromptExample(tool);
    syncActionButtons();
  };
  form.onsubmit = event => {
    event.preventDefault();
    const value = input.value.trim();
    if (form.reportValidity() && value && value !== input.dataset.saved) {
      action(field === 'name' ? 'chat-tool-name' : 'chat-prompt', {tool, [field]:value});
    }
  };
  reset.onclick = () => {
    input.value = window.currentStatus.chat_tools['default_' + settings][tool];
    input.oninput();
    input.focus();
  };
}
for (const button of $$('[data-chat-copy]')) {
  const tool = button.dataset.chatCopy;
  button.onclick = async () => {
    const feedback = $('#chat-' + tool + '-prompt-feedback');
    try {
      await navigator.clipboard.writeText($('#chat-' + tool + '-example').textContent);
      showActionFeedback(feedback, 'Example copied. Paste it into Llama Chat and replace the example topic.', 'ok');
    } catch {
      showActionFeedback(feedback, 'Select the example text above to copy it.', 'warning');
    }
  };
}

function setChatVerification(message) {
  for (const result of $$('[data-chat-verify-result]')) result.textContent = message;
}

let checkingChatTools = false;
async function verifyChatTools() {
  if (checkingChatTools) return;
  checkingChatTools = true;
  syncActionButtons();
  setChatVerification('Running a test tool call and checking the active model. This may take a moment.');
  try {
    const data = await post('/api/llama-chat/tools');
    if (data.error) { setChatVerification(data.error); return; }
    const checks = data.checks?.length ? data.checks : ['No enabled Llama Chat tools to test. Enable one and restart llama.cpp.'];
    if (data.model) checks.push('Model: ' + data.model.message);
    checks.push('In Llama Chat, check Settings → Enable MCP and browser tools, then start a fresh chat.');
    setChatVerification(checks.join('\n'));
  } catch {
    setChatVerification('Could not complete the tool check. Check the service and Activity.');
  } finally {
    checkingChatTools = false;
    syncActionButtons();
  }
}
$$('[data-chat-verify]').forEach(button => button.onclick = verifyChatTools);
$$('[data-chat-tool]').forEach(button => button.onclick = () => {
  const tool = button.dataset.chatTool;
  setChatVerification('');
  action('chat-tool', {tool, enabled:!(window.currentStatus?.chat_tools?.saved || []).includes(tool)});
});

function selectedContext() {
  const preset = $('#context-preset').value;
  return preset === 'custom' ? $('#context').value : preset;
}
function updateContextInput() {
  const custom = $('#context-preset').value === 'custom';
  $('#context').disabled = !custom;
  $('#context').classList.toggle('hidden', !custom);
}
async function checkLiveContext() {
  const feedback = $('#context-check-result');
  feedback.textContent = 'Reading the running llama.cpp context…';
  try {
    const report = await get('/api/context-window');
    if (typeof report.saved !== 'string') throw new Error('Missing context report');
    const tokens = value => Number(value).toLocaleString();
    const saved = 'Saved: ' + tokens(report.saved) + ' tokens.';
    const running = report.running ? ' Running allocation: ' + tokens(report.running) + ' tokens.' : '';
    feedback.textContent = saved + running + ' ' + report.details;
  } catch {
    feedback.textContent = 'Could not read the context from the manager.';
  }
}
$('#context-check').onclick = () => checkLiveContext();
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
function syncActionButtons() {
  const running = Boolean(window.currentStatus?.service_running);
  const search = window.currentStatus?.searxng || {};
  const locked = busy || actionPending || ragSettingsSaving;
  for (const button of $$('[data-overview-action]')) {
    const name = button.dataset.overviewAction;
    const available = name.startsWith('searxng-') ? search.running :
      name.startsWith('voice-') ? overviewServiceState.voice :
      name.startsWith('open-webui-') ? overviewServiceState.open_webui : running;
    button.disabled = locked || !available;
  }
  for (const form of chatToolForms) {
    const {tool, input, reset, settings, field} = chatFormSettings(form);
    const editable = input.dataset.saved !== undefined;
    input.disabled = locked || !editable;
    form.querySelector('[type=submit]').disabled = input.disabled ||
      !input.value.trim() || input.value.trim() === input.dataset.saved;
    reset.disabled = input.disabled || input.value === window.currentStatus?.chat_tools?.['default_' + settings]?.[tool];
    if (field === 'phrase') $('[data-chat-copy="' + tool + '"]').disabled = !editable || !input.value.trim();
  }
  const serviceBlocked = !$('#service-next').classList.contains('hidden') &&
    $('#service-next').getAttribute('href') !== '#activity-panel';
  for (const button of $$('button')) {
    // These controls own their state. The global operation lock must never block Stop.
    if (button.closest('#voice-panel, #voice-download-dialog, #open-webui-panel, [data-overview-action]')) continue;
    if (['restart-review', 'restart-now', 'restart-later'].includes(button.id)) continue;
    if (button.closest('[data-chat-prompt], [data-chat-name]') || button.dataset.chatCopy) continue;
    if (['workspace-menu', 'activity-toggle', 'activity-close', 'activity-follow', 'copy-log', 'clear-log', 'overview-next'].includes(button.id)) continue;
    if (button.id === 'cleanup-confirm') {
      button.disabled = locked || !cleanupRequest || $('#cleanup-phrase').value.trim() !== cleanupPhrase();
      continue;
    }
    if (button.matches('#model-form button[type=submit]')) {
      button.disabled = locked || !window.currentStatus?.image_installed || backendChoicePending;
      continue;
    }
    if (button.closest('#hf-token-form') && button.id === 'hf-token-remove') {
      button.disabled = locked || !window.currentStatus?.hugging_face_token_saved;
      continue;
    }
    if (button.matches('#hf-token-form button[type=submit]')) {
      button.disabled = locked || typeof window.currentStatus?.hugging_face_token_saved !== 'boolean';
      continue;
    }
    if (button.dataset.chatTool) {
      const state = window.currentStatus?.chat_tools;
      button.disabled = locked || !state || (!(state.permitted ?? state.local_only) && !state.saved.includes(button.dataset.chatTool));
      continue;
    }
    if (button.hasAttribute('data-chat-verify')) {
      button.disabled = locked || !running || checkingChatTools;
      continue;
    }
    if (button.id === 'context-profile-check') {
      button.disabled = locked || contextProfileCheckPending || openCodeProfilesLoading || !selectedOpenCodeProfile();
      continue;
    }
    if (button.id === 'refresh-opencode-profiles' || button.id === 'refresh-diagnostics') {
      button.disabled = locked || openCodeProfilesLoading || (button.id === 'refresh-diagnostics' && (!selectedOpenCodeProfile() || button.dataset.scanning === 'yes'));
      continue;
    }
    if (button.dataset.integration) {
      button.disabled = locked || openCodeProfilesLoading || button.dataset.ready === 'false';
      continue;
    }
    if (button.dataset.ragAction) {
      const sourcesReady=Boolean(ragState?.sources?.length&&!ragState?.missing_sources?.length);
      const imageReady=Boolean(ragState?.image_ready);
      const blocked=Boolean(ragState?.rebuild_required);
      const op=button.dataset.ragAction;
      button.disabled=locked||(['scan','preview','stats'].includes(op)&&(!sourcesReady||!imageReady))||
        (op==='ingest'&&(!sourcesReady||!imageReady||blocked))||
        (op==='rebuild'&&(!sourcesReady||!imageReady))||
        (op==='search'&&(!sourcesReady||!imageReady||!ragState?.index_ready||blocked));
      continue;
    }
    const action = button.dataset.action;
    if (button.id === 'clear-cache' || button.dataset.deleteModel || button.dataset.deleteDownload) {
      button.disabled = locked || running;
    } else if (action === 'searxng-refresh-runtime') {
      button.disabled = locked || !search.state || ['checking', 'unavailable', 'not installed'].includes(search.state);
    } else if (action === 'searxng-start') {
      button.disabled = locked || search.running || search.state === 'unavailable';
    } else if (['searxng-stop', 'searxng-restart'].includes(action)) {
      button.disabled = locked || !search.running;
    } else {
      button.disabled = locked || (action === 'start' && (running || serviceBlocked || !window.currentStatus)) ||
        (['stop', 'restart'].includes(action) && !running);
    }
  }
  $('#rag-compute').disabled=locked;
  $('#rag-sources').disabled=locked;
  $('#rag-include-subdirs').disabled=locked;
  $('#rag-browse-folder').disabled=locked;
  $('#target').disabled = locked || openCodeProfilesLoading || !openCodeProfiles.length;
}
function selectedOpenCodeProfile() {
  return openCodeProfiles.find(profile => profile.Id === $('#target').value);
}
function selectedSearchProfile() {
  const profile = selectedOpenCodeProfile();
  if (!profile) return undefined;
  const exact = searchProfiles.find(item => item.Id === profile.Id);
  if (exact) return exact;
  // The native shell inventory predates profile IDs and exposes only its local user.
  if (searchProfilePlatform && searchProfilePlatform !== 'windows' &&
      openCodeProfiles.length === 1 && !profile.Distro && !profile.Id.startsWith('wsl:') && profile.Id !== 'windows' &&
      searchProfiles.length === 1 && !searchProfiles[0].Id && !searchProfiles[0].Distro) return searchProfiles[0];
  return undefined;
}
function updateSearchProfileReadiness() {
  const profile = selectedSearchProfile();
  const install = $('[data-integration="web-search-install"]');
  const repair = $('[data-integration="web-search-repair"]');
  const undo = $('[data-integration="web-search-undo"]');
  const defaultOn = $('[data-integration="web-search-default-on"]');
  const defaultOff = $('[data-integration="web-search-default-off"]');
  if (searchProfilesLoading) {
    for (const button of [install, repair, undo, defaultOn, defaultOff]) button.dataset.ready = 'false';
    $('#search-profile-readiness').textContent = 'Checking OpenCode, Docker, and Python for Web Search.';
    $('#search-default-readiness').textContent = '';
    setReadiness('opencode-search-readiness', 'neutral', 'Checking profile');
    syncActionButtons();
    return;
  }
  const installed = Boolean(profile?.Configured);
  const defaultSearch = Boolean(profile?.DefaultSearch);
  undo.dataset.ready = String(installed);
  const service = window.currentStatus?.searxng || {};
  const serviceRunning = Boolean(service.running);
  if (!profile) {
    $('#search-profile-readiness').textContent = searchProfilesError || (selectedOpenCodeProfile() ? 'Web Search could not inspect the selected profile. Refresh profiles and check Profile diagnostics.' : 'Select an OpenCode profile first.');
    setReadiness('opencode-search-readiness', 'neutral', 'Profile unavailable');
    install.dataset.ready = 'false';
    repair.dataset.ready = 'false';
    defaultOn.dataset.ready = 'false';
    defaultOff.dataset.ready = 'false';
    $('#search-default-readiness').textContent = 'Select a detected OpenCode profile first.';
    syncActionButtons();
    return;
  }
  const host = searchProfiles.find(item => item.Id === 'windows' || item.Label === 'Windows');
  const hostReady = searchProfilePlatform === 'windows' ? host?.Docker === 'Available' : profile.Docker === 'Available';
  const openCodeReady = ['CLI available', 'Desktop available', 'Config found', 'desktop profile found'].includes(profile.OpenCode);
  const requirementsReady = hostReady && openCodeReady && profile.Docker === 'Available' && profile.Python === 'Available' && !profile.Conflict;
  const canConnect = serviceRunning && requirementsReady;
  const blockers = [];
  if (searchProfilePlatform === 'windows' && (service.state === 'unavailable' || !hostReady)) blockers.push('Docker Desktop is unavailable on Windows. Start it, verify docker info in Windows PowerShell, then refresh profiles.');
  else if (profile.Docker !== 'Available') blockers.push(String(profile.Label).startsWith('WSL:') ? 'Windows Docker Desktop could not be reached from this WSL user. Check WSL Windows app interop; Linux Docker and Docker Desktop WSL Integration are not required.' : 'Docker is unavailable in this profile. Start Docker and verify docker info.');
  if (!serviceRunning) blockers.push(installed ? 'Start SearXNG before repairing the connection.' : 'Start SearXNG on the Web Search page, then choose Connect Web Search here.');
  if (!openCodeReady) blockers.push(profile.Label === 'Windows' ? 'Open or install OpenCode Desktop, or install the CLI, then refresh profiles.' : 'Open or install OpenCode for this user, then refresh profiles.');
  if (profile.Python !== 'Available') blockers.push(profile.Label === 'Windows' ? 'The manager Python environment is missing. Restart it from start.bat, then refresh profiles.' : 'Python 3 is required for safe config updates in the selected profile. Install it, then refresh profiles.');
  if (profile.Conflict) blockers.push('Another OpenCode MCP entry already uses llama-cpp-web-search. Rename or remove that entry before connecting.');
  let note = blockers.join(' ');
  if (installed) note += (note ? ' ' : '') + 'Web Search MCP is installed. Repair checks the connection. Undo removes the MCP and this app’s default preference.';
  else if (!note) note = 'Web Search is not installed for this profile. Choose Connect Web Search to add it.';
  $('#search-profile-readiness').textContent = note;
  $('#search-default-readiness').textContent = !installed
    ? 'Connect Web Search above before setting a default. This preference is optional.'
    : defaultSearch
      ? 'SearXNG is currently preferred for web research in new OpenCode sessions.'
      : 'No default preference is set. OpenCode can still use the connected MCP when requested.';
  const readinessState = installed ? 'ok' : canConnect ? 'pending' : serviceRunning && !requirementsReady ? 'error' : 'pending';
  const readinessLabel = installed ? (defaultSearch ? 'Connected · default' : 'Connected · optional') : canConnect ? 'Ready to install' : serviceRunning ? 'Needs attention' : 'Start SearXNG first';
  setReadiness('opencode-search-readiness', readinessState, readinessLabel);
  install.dataset.ready = String(canConnect && !installed);
  repair.dataset.ready = String(canConnect && installed);
  defaultOn.dataset.ready = String(installed && profile.Python === 'Available' && !defaultSearch);
  defaultOff.dataset.ready = String(installed && profile.Python === 'Available' && defaultSearch);
  syncActionButtons();
}
function updateOpenCodeProfileReadiness() {
  const profile = selectedOpenCodeProfile();
  const detected = Boolean(profile?.OpenCode && profile.OpenCode !== 'Not detected');
  $('#opencode-profile-readiness').textContent = openCodeProfilesLoading
    ? 'Checking Windows, macOS, Linux, and WSL OpenCode profiles.'
    : profile ? profile.Label + ' · ' + (profile.OpenCode || 'OpenCode not detected')
      : openCodeProfilesError || 'No OpenCode profile was detected. Install or open OpenCode, then refresh profiles.';
  setReadiness('opencode-readiness', profile?.Configured ? 'ok' : 'neutral',
    profile?.Configured ? 'Connected' : detected ? 'Ready to connect' : 'Unavailable');
  for (const link of $$('[data-profile-link]')) {
    link.textContent = profile ? 'Profile: ' + profile.Label : 'Choose profile';
  }
  const connect = $('[data-integration="opencode"]');
  connect.dataset.ready = String(detected);
  connect.textContent = profile?.Configured ? 'Update model library' : 'Connect model library';
  $('[data-integration="opencode-undo"]').dataset.ready = String(Boolean(profile?.Configured));
  updateRagIntegrationButtons();
  updateSearchProfileReadiness();
  updateContextProfileNote();
}
function contextProfileCanUpdate(profile) {
  return contextProfileReport?.id === profile.Id ? contextProfileReport.status === 'ready' : Boolean(profile.Configured);
}
function updateSavedOpenCodeContext(status) {
  const tokens = Number(status.context);
  $('#opencode-context-saved').textContent = Number.isInteger(tokens) && tokens >= 512
    ? tokens.toLocaleString() + ' tokens saved for llama.cpp. Sync this value to the selected profile’s model library.'
    : 'Open Settings to save a llama.cpp context before syncing.';
}
function updateContextProfileNote() {
  const profile = selectedOpenCodeProfile();
  const report = profile && contextProfileReport?.id === profile.Id ? contextProfileReport : null;
  const ready = Boolean(profile && contextProfileCanUpdate(profile));
  let label = 'Choose a profile';
  let note = 'Select an OpenCode profile above.';
  if (profile) {
    label = ready ? 'Ready to sync' : report && report.status !== 'not-connected' ? 'Profile needs attention' : 'Model library required';
    note = report?.message || (ready
      ? 'Sync updates model discovery for this profile. Open a new OpenCode chat to check the new limit.'
      : 'Connect the model library for ' + profile.Label + ' above, then sync the context.');
  } else if (openCodeProfilesError) {
    label = 'Profile check unavailable';
    note = openCodeProfilesError;
  }
  setReadiness('context-profile-status', ready ? 'ok' : profile ? 'pending' : 'neutral', label);
  $('#context-profile-note').textContent = note;
  $('[data-integration="opencode-context-sync"]').dataset.ready = String(ready);
  syncActionButtons();
}
function resetContextProfileCheck() {
  contextProfileReport = null;
  $('#context-profile-details').hidden = true;
  updateContextProfileNote();
}
$('#context-profile-check').onclick = async () => {
  const profile = selectedOpenCodeProfile();
  if (!profile || contextProfileCheckPending) return;
  const details = $('#context-profile-details');
  details.hidden = false;
  details.open = true;
  $('#context-profile-check-message').textContent = 'Checking model library files for ' + profile.Label + '…';
  $('#context-profile-check-facts').textContent = '';
  contextProfileCheckPending = true;
  syncActionButtons();
  try {
    const data = await get('/api/context-profile?profile=' + encodeURIComponent(profile.Id));
    if (selectedOpenCodeProfile()?.Id !== profile.Id) return;
    if (data.error) throw new Error(data.error);
    contextProfileReport = {...data, id:profile.Id};
    $('#context-profile-check-message').textContent = data.message;
    const facts = ['Profile: ' + data.profile, 'OpenCode detection: ' + data.opencode,
      'Config directory: ' + (data.config_root || 'Not detected')];
    if (Number.isInteger(data.fallback)) facts.push('Saved fallback: ' + data.fallback.toLocaleString() + ' tokens per request');
    $('#context-profile-check-facts').textContent = facts.join('\n');
  } catch (error) {
    if (selectedOpenCodeProfile()?.Id === profile.Id) $('#context-profile-check-message').textContent = error.message || 'Could not check the profile.';
  } finally {
    contextProfileCheckPending = false;
    updateContextProfileNote();
  }
};
async function loadOpenCodeProfiles(force = false) {
  const request = ++profileRequest;
  const query = force ? '?refresh=1' : '';
  const select = $('#target');
  const previous = select.value;
  openCodeProfilesLoading = true;
  searchProfilesLoading = true;
  resetContextProfileCheck();
  updateOpenCodeProfileReadiness();
  const search = (async () => {
    try {
      const data = await get('/api/web-search/profiles' + query);
      if (request !== profileRequest) return;
      searchProfilePlatform = data.platform || '';
      searchProfilesError = data.error || '';
      searchProfiles = Array.isArray(data.profiles) ? data.profiles : [];
    } catch {
      if (request !== profileRequest) return;
      searchProfilesError = 'Could not check Web Search profiles. Refresh profiles to retry.';
      searchProfiles = [];
    } finally {
      if (request === profileRequest) {
        searchProfilesLoading = false;
        updateSearchProfileReadiness();
      }
    }
  })();
  try {
    let data;
    try {
      data = await get('/api/rag/profiles' + query);
      if (!data.profiles?.length) throw new Error('RAG profile inventory unavailable');
    } catch {
      data = await get('/api/opencode/profiles' + query);
    }
    if (request !== profileRequest) return;
    openCodeProfilesError = data.error || '';
    openCodeProfiles = Array.isArray(data.profiles) ? data.profiles : [];
  } catch {
    if (request !== profileRequest) return;
    openCodeProfilesError = 'Could not check OpenCode profiles. Refresh profiles to retry.';
    openCodeProfiles = [];
  } finally {
    if (request === profileRequest) {
      const options = openCodeProfiles.map(profile => new Option(profile.Label + ' · ' + (profile.OpenCode || 'OpenCode profile'), profile.Id));
      select.replaceChildren(...(options.length ? options : [new Option('No OpenCode profiles available', '')]));
      if (openCodeProfiles.some(profile => profile.Id === previous)) select.value = previous;
      else if (options.length && (previous || options.length > 1)) {
        select.prepend(new Option('Choose an OpenCode profile', ''));
        select.value = '';
      }
      if (select.value !== previous) {
        for (const feedback of $$('[data-integration-feedback]')) feedback.hidden = true;
      }
      openCodeProfilesLoading = false;
      resetDiagnostics();
      updateOpenCodeProfileReadiness();
    }
  }
  await search;
}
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
let backendProfileEdited = false;
$('#profile').onchange = () => {
  backendProfileEdited = true;
  backendSelectionChanged();
};
$('#mode').onchange = backendSelectionChanged;
$('#model').addEventListener('input', emphasizeModelStep);
document.addEventListener('click', event => {
  if (event.target.closest('[data-example-model]')) emphasizeModelStep();
});
let diagnosticOperation = null;
function operation(result) {
  renderVoiceDownload(result);
  const progress = $('#task-progress'), bar = $('#task-bar');
  progress.hidden = !result.running;
  if (result.running) {
    const download = result.voice_download;
    const quiet = Math.floor(result.quiet || 0);
    const delay = quiet >= 10 ? ' / No new output for ' + quiet + 's' : '';
    const model = result.latest?.match(/^(?:MODEL DOWNLOAD\s+)?\s*\[[#.]{24}\]\s*(\d+)%/);
    if (download?.total) bar.value = 100 * download.bytes / download.total;
    else if (model) bar.value = Number(model[1]);
    else bar.removeAttribute('value');
    $('#task-detail').textContent = (download?.total ? bar.value.toFixed(1) + '% / ' : '') +
      (model ? result.latest.slice(model[0].length).trim() + ' / ' + model[1] + '%' :
        result.latest || result.name) + delay;
  }
  const blocked = result.status === 'blocked';
  const warning = result.status === 'warning';
  busy = Boolean(result.running);
  if (restartOffer && !result.running && result.started >= restartOffer.started) {
    if (result.started === restartOffer.started && result.success === true) restartOffer.completed = true;
    else restartOffer = null;
  }
  if (actionPending && expectedOperation !== null && result.started >= expectedOperation) {
    actionPending = false;
    expectedOperation = null;
  }
  const banner = $('#operation');
  const led = $('#activity-led');
  // A poll issued before the POST completed cannot replace the pending state.
  if (!actionPending) {
    const tone = result.running ? 'running' : blocked || warning ? 'blocked' : result.success === true
      ? 'done' : result.success === false ? 'failed' : '';
    let message = result.name || 'Ready.';
    const detail = result.latest && result.latest !== 'Starting' ? result.latest : '';
    if (result.running) message = 'Working: ' + message + (result.elapsed ? ' (' + Math.floor(result.elapsed) + 's)' : '');
    if (blocked) message = 'Not started: ' + detail;
    else if (result.success === true) message = detail || message + ': completed successfully';
    else if (result.success === false) message = 'Failed: ' + (detail || 'Open Activity for details.');
    const noticeIsCurrent = actionNotice && Date.now() < actionNoticeUntil;
    if (!noticeIsCurrent) actionNotice = '';
    banner.className = 'op ' + (noticeIsCurrent ? 'failed' : tone);
    banner.style.color = (blocked || warning) && !noticeIsCurrent ? 'var(--amber)' : '';
    banner.title = detail;
    banner.textContent = noticeIsCurrent ? actionNotice : message;
    led.className = 'activity-led ' + (noticeIsCurrent ? 'failed' : tone);
  }
  if (!result.running && typeof result.success === 'boolean' && diagnosticOperation !== result.started &&
      /Installing Web Search|Repairing Web Search|Connecting Web Search|Configuring OpenCode|Connecting Local RAG|Disconnecting Local RAG|Removing Web Search|Removing Local RAG|Reinstalling Web Search|Reinstalling Local RAG|Undoing |Making SearXNG the default|Clearing the default search/.test(result.name || '')) {
    diagnosticOperation = result.started;
    if (['Removing Local RAG', 'Reinstalling Local RAG'].includes(result.name)) {
      if (result.success) {
        ragSourceDraft = false;
        ragComputeDraft = false;
        $('#rag-source-feedback').textContent = '';
      }
      loadRagState(true);
    }
    loadOpenCodeProfiles(true);
  }
  if (integrationOperation && result.started === integrationOperation.started && !result.running) {
    const {name, profile} = integrationOperation;
    if (selectedOpenCodeProfile()?.Id === profile.Id) {
      const completed = result.success === true;
      showIntegrationFeedback(name, profile, completed
        ? (name === 'opencode-context-sync' && result.latest ? result.latest : 'Change saved. Restart OpenCode to apply it.')
        : (result.latest || 'The operation failed. Open Activity for details.'), !completed);
    }
    integrationOperation = null;
    resetDiagnostics();
    if (name === 'opencode-context-sync') resetContextProfileCheck();
  }
  if (localOperation && !result.running && result.started >= localOperation.started) {
    const {name, node, started} = localOperation;
    if (result.started !== started) {
      showActionFeedback(node, 'Check Activity for the operation result.', 'neutral');
    } else {
      const completed = result.success === true;
      const tone = warning || blocked ? 'warning' : completed ? 'ok' : 'error';
      const detail = result.latest && result.latest !== 'Starting' ? result.latest : '';
      let message = detail || (completed ? 'Completed successfully.' : 'The operation did not complete. Check Activity for details.');
      if (completed && name === 'rag-search') renderRagResults(started);
      showActionFeedback(node, message, tone);
      if (completed && name === 'rag-setup') ragComputeDraft = false;
      if (completed && name.startsWith('reset-')) {
        backendProfileEdited = false;
        imageChoiceInitialized = false;
        backendChoicePending = false;
      }
    }
    localOperation = null;
  }
  finishContextSave(result);
  updateRestartButtons();
  syncActionButtons();
}
function models(items) {
  modelFiles = items;
  renderModelFiles();
}
function renderModelFiles() {
  const list = $('#model-files');
  const filter = $('#model-file-filter').value.trim().toLowerCase();
  const items = modelFiles.filter(item => `${item.name} ${item.category}`.toLowerCase().includes(filter));
  const key = JSON.stringify([filter, items]);
  if (list.dataset.models === key) return;
  list.dataset.models = key;
  const openGroups = new Set([...list.querySelectorAll('details[open]')].map(group => group.dataset.downloadGroup));
  const fileRow = item =>
    `<div class="file-row ${item.downloaded ? 'downloaded' : 'manual'}">
      <span class="file-meta"><b>${esc(item.category)}</b><span class="model-file-name">${esc(item.name)}</span><small class="muted">${esc(item.size)}</small></span>
      <button type="button" class="file-delete danger" data-delete-model="${esc(item.name)}" data-delete-category="${esc(item.category)}" aria-label="Review deletion of ${esc(item.name)}">Delete file</button>
    </div>`;
  const downloads = new Map(), looseFiles = [];
  for (const item of items) {
    if (!item.repository) { looseFiles.push(item); continue; }
    const group = JSON.stringify([item.category, item.repository]);
    if (!downloads.has(group)) downloads.set(group, []);
    downloads.get(group).push(item);
  }
  const groups = [...downloads].map(([group, files]) => {
    const {category, repository} = files[0];
    const label = repository.split('/').at(-1).replace(/^models--/, '').replace('--', '/');
    return `<div class="model-download"><div class="model-download-head">
      <div><strong>${esc(label)}</strong><small class="muted">${esc(category)} · ${files.length} visible file${files.length === 1 ? '' : 's'}</small></div>
      <button type="button" class="danger" data-delete-download="${esc(repository)}" data-delete-category="${esc(category)}">Delete download</button>
    </div><details data-download-group="${esc(group)}"${filter || openGroups.has(group) ? ' open' : ''}>
      <summary>Show model files</summary>${files.map(fileRow).join('')}
    </details></div>`;
  });
  list.innerHTML = items.length ? [...looseFiles.map(fileRow), ...groups].join('') : filter ? 'No model files match this filter.' : 'No model files found yet.';
  syncActionButtons();
}
$('#model-file-filter').oninput = renderModelFiles;
$('#model-files').onclick = event => {
  const button = event.target.closest('[data-delete-model], [data-delete-download]');
  if (!button) return;
  const repository = button.dataset.deleteDownload;
  openCleanupReview(repository ? 'delete-download' : 'delete-model', {
    name:repository || button.dataset.deleteModel, category:button.dataset.deleteCategory
  });
};
function suggestions(items){$('#model-examples').innerHTML=items.length?items.map(m=>`<button type="button" data-example-model="${esc(m.model)}">Use ${esc(m.title)} <span class="muted">(${esc(m.size)})</span></button>`).join(''):'No examples available.';$$('[data-example-model]').forEach(b=>b.onclick=()=>{$('#model').value=b.dataset.exampleModel;const action=window.currentStatus?.router_mode?'Download to library':window.currentStatus?.service_running?'Download & switch model':'Download & start';$('#model-feedback').textContent='Selected example filled the field. Review it, then click '+action+' to continue.';$('#model').focus()})}
async function refresh(forceModels = false) {
  if (refreshing) return;
  refreshing = true;
  try {
    const shouldLoadModels = forceModels || Date.now() - lastModelRefresh > 15000;
    const shouldLoadRag = forceModels || Date.now() - lastRagRefresh > 10000;
    const results = await Promise.allSettled([
      get('/api/status'),
      shouldLoadModels ? get('/api/models') : null,
      suggestionsLoaded ? null : get('/api/suggestions'),
      shouldLoadRag ? get('/api/rag/state') : null,
      activeWorkspace === 'overview' ? get('/api/service-controls') : null
    ]);
    const [state, modelList, examples, rag, serviceControls] = results.map(result => result.value);
    if (serviceControls) overviewServiceState = serviceControls;
    if (state) status(state);
    if (!state) throw new Error('Status unavailable');
    if (modelList) { models(modelList.items || []); lastModelRefresh = Date.now(); }
    if (rag) { renderRagState(rag); lastRagRefresh = Date.now(); }
    if (examples) { suggestions(examples.items || []); suggestionsLoaded = true; }
  } catch {
    $('#global-readiness-label').textContent = 'Status unavailable. Retrying...';
  } finally {
    refreshing = false;
  }
}
function announceActionError(message){actionNotice=message;actionNoticeUntil=Date.now()+15000;let e=$('#operation');e.className='op failed';e.textContent=message;$('#activity-led').className='activity-led failed'}
function integrationPanel(name) {
  if (name.startsWith('web-search-')) return '#opencode-web-search';
  if (name === 'rag' || name === 'rag-undo') return '#opencode-local-rag';
  if (name === 'opencode-context-sync') return '#opencode-context';
  if (name === 'opencode' || name === 'opencode-undo') return '#opencode-model-library';
  return '';
}
function showIntegrationFeedback(name, profile, message, failed = false) {
  const panel = integrationPanel(name);
  if (!panel) return;
  const feedback = $(panel + ' [data-integration-feedback]');
  feedback.textContent = profile.Label + ' · ' + message;
  feedback.classList.toggle('bad', failed);
  feedback.hidden = false;
}
function operationFeedback(name, data) {
  if (data.fromOverview) return $('#overview-service-feedback');
  if (name === 'chat-prompt' || name === 'chat-tool-name') return document.getElementById('chat-' + data.tool + '-prompt-feedback');
  if (['start', 'stop', 'restart'].includes(name)) return $('#service-feedback');
  if (name === 'searxng-refresh-runtime') return $('#search-maintenance-feedback');
  if (name.startsWith('searxng-')) return $('#search-action-feedback');
  if (name === 'hf-token-save' || name === 'hf-token-remove') return $('#hf-token-feedback');
  if (name === 'rag-setup') return $('#rag-runtime-feedback');
  if (name === 'rag-search') return $('#rag-search-feedback');
  if (name.startsWith('rag-') && name !== 'rag-undo') return $('#rag-index-feedback');
  if (name === 'model') return $('#model-action-feedback');
  if (['clear-cache', 'delete-model', 'delete-download'].includes(name)) return $('#model-files-feedback');
  if (name === 'remove-rag' || name === 'reinstall-rag') return $(activeWorkspace === 'settings' ? '#maintenance-feedback' : '#rag-maintenance-feedback');
  if (name === 'remove-search' || name === 'reinstall-search') return $(activeWorkspace === 'settings' ? '#maintenance-feedback' : '#search-maintenance-feedback');
  if (name === 'uninstall' || name.startsWith('reset-')) return $('#maintenance-feedback');
  if (['install', 'check-cuda'].includes(name)) return $(name === 'install' ? '#install-feedback' : '#cuda-feedback');
  if (name === 'chat-tool') return $('#chat-action-feedback');
  if (name === 'context' || name === 'context-apply') return $('#context-check-result');
  return null;
}
function showActionFeedback(node, message, tone = 'neutral') {
  if (!node) return;
  node.textContent = message;
  node.dataset.tone = tone;
  node.hidden = false;
}
const restartAfterAction = {
  install:'image', context:'context', 'hf-token-save':'hf', 'hf-token-remove':'hf',
  'chat-tool':'tools', 'chat-prompt':'tools', 'chat-tool-name':'tools', 'rag-setup':'rag',
  'remove-rag':'tools', 'remove-search':'tools', 'reinstall-rag':'tools', 'reinstall-search':'tools',
  opencode:'router', 'opencode-undo':'router'
};
const restartDialog = $('#restart-dialog');
let restartReasons = {};
let restartOffer = null;
function restartSummary() {
  return new Intl.ListFormat('en').format(Object.values(restartReasons).filter(Boolean));
}
function updateRestartButtons() {
  const state = window.currentStatus;
  $('#restart-now').disabled = busy || actionPending || !restartSummary() || !state?.image_installed ||
    (!state.model && !state.router_mode);
}
function showRestartDialog(profile) {
  const summary = restartSummary();
  $('#restart-dialog-title').textContent = summary ? 'Restart llama.cpp?' : 'Apply OpenCode changes';
  $('#restart-dialog-detail').textContent = summary
    ? 'Restart llama.cpp to apply changes to ' + summary + '. Active chats and requests will be interrupted.'
    : 'Your changes are saved.';
  if (summary && !window.currentStatus?.image_installed) {
    $('#restart-dialog-detail').textContent += ' Install the selected server image first.';
  } else if (summary && !window.currentStatus?.model && !window.currentStatus?.router_mode) {
    $('#restart-dialog-detail').textContent += ' Choose a model before restarting.';
  }
  $('#restart-opencode').hidden = !profile;
  if (profile) $('#restart-opencode').textContent = 'Restart OpenCode in ' + profile + ' or open a new session there to apply its changes.';
  $('#restart-now').hidden = !summary;
  $('#restart-later').textContent = summary ? 'Later' : 'Done';
  updateRestartButtons();
  restartDialog.showModal();
}
function renderRestartState(reasons) {
  restartReasons = reasons;
  const summary = restartSummary();
  $('#restart-notice').hidden = !summary;
  const detail = summary ? 'Saved changes waiting to apply to ' + summary + '.' : '';
  if ($('#restart-notice-detail').textContent !== detail) $('#restart-notice-detail').textContent = detail;
  updateRestartButtons();
  if (!restartOffer?.completed || busy || actionPending || $('dialog[open]')) return;
  const {reason, profile} = restartOffer;
  restartOffer = null;
  if (reasons[reason] || profile) showRestartDialog(profile);
}
$('#restart-review').onclick = () => showRestartDialog();
$('#restart-now').onclick = () => {
  if ($('#restart-now').disabled) return;
  restartDialog.close();
  action('restart');
};
async function action(name, data = {}) {
  if (busy || actionPending) return;
  actionPending = true;
  expectedOperation = null;
  actionNotice = '';
  syncActionButtons();
  const integrationProfile = integrationPanel(name) && selectedOpenCodeProfile();
  const feedback = operationFeedback(name, data);
  const labels = {
    'chat-tool':'Saving Llama Chat tool settings',
    'chat-prompt':'Saving trigger phrase',
    'hf-token-save':'Saving Hugging Face access', 'hf-token-remove':'Removing the Hugging Face token',
    'chat-tool-name':'Saving function name',
    'check-cuda':'Checking CUDA and Docker', install:'Installing server image', model:'Preparing model',
    start:'Starting llama.cpp', stop:'Stopping llama.cpp', restart:'Restarting llama.cpp',
    'voice-restart':'Restarting voice services', 'voice-stop':'Stopping voice services',
    'open-webui-restart':'Restarting Open WebUI', 'open-webui-stop':'Stopping Open WebUI',
    'opencode-context-sync':'Syncing context to OpenCode',
    context:'Saving context window', 'context-apply':'Saving context and restarting llama.cpp',
    'web-search-install':'Installing Web Search', 'web-search-repair':'Repairing Web Search',
    'web-search-undo':'Undoing Web Search', 'web-search-default-on':'Setting SearXNG as default search',
    'web-search-default-off':'Clearing default search preference', 'opencode-undo':'Undoing model library',
    'rag-undo':'Disconnecting Local RAG', opencode:'Connecting OpenCode', rag:'Connecting Local RAG',
    'rag-setup':'Building or updating the Local RAG Docker image', 'rag-scan':'Scanning source folders',
    'rag-preview':'Previewing document chunks', 'rag-ingest':'Building or updating the RAG index',
    'rag-rebuild':'Rebuilding the RAG index', 'rag-search':'Searching the RAG index', 'rag-stats':'Reading index statistics',
    'searxng-refresh-runtime':'Refreshing the SearXNG runtime',
    'searxng-start':'Starting SearXNG', 'searxng-stop':'Stopping SearXNG', 'searxng-restart':'Restarting SearXNG',
    uninstall:'Removing server image', 'clear-cache':'Removing downloads', 'delete-model':'Deleting model file',
    'delete-download':'Deleting model download', 'remove-rag':'Removing Local RAG',
    'remove-search':'Removing Web Search', 'reinstall-search':'Reinstalling Web Search',
    'reinstall-rag':'Reinstalling Local RAG',
    'reset-all':'Uninstalling all, including model files', 'reset-keep-models':'Uninstalling and keeping model files'
  };
  $('#operation').className = 'op running';
  $('#operation').textContent = 'Sending request: ' + (labels[name] || name);
  $('#activity-led').className = 'activity-led running';
  showActionFeedback(feedback, (labels[name] || name) + '…');
  if (integrationProfile) showIntegrationFeedback(name, integrationProfile, (labels[name] || name) + '…');
  try {
    const result = await post('/api/action', {...data, action:name});
    if (result.error) {
      actionPending = false;
      await refresh(true);
      announceActionError(result.error);
      showActionFeedback(feedback, result.error, 'error');
      if (integrationProfile) {
        showIntegrationFeedback(name, integrationProfile, result.error, true);
        loadOpenCodeProfiles(true);
      } else if (name.startsWith('rag-')) {
        loadRagState(true);
      }
      return;
    }
    if (!Number.isFinite(result.started)) throw new Error('Missing operation acknowledgement');
    expectedOperation = result.started;
    const reason = restartAfterAction[name];
    if (reason || integrationProfile) {
      restartOffer = {started: result.started, reason, profile: integrationProfile?.Label, completed:false};
    }
    if (feedback) localOperation = {name, node:feedback, started:result.started};
    if (integrationProfile) integrationOperation = {name, profile:integrationProfile, started:result.started};
    if (name === 'model' && window.currentStatus?.router_mode) modelChoicePending = false;
    if (name === 'context' || name === 'context-apply') {
      contextSave = {started:result.started, tokens:Number(data.context), applied:name === 'context-apply'};
    }
    await refresh(true);
  } catch {
    actionPending = false;
    expectedOperation = null;
    const message = 'Could not confirm the action with the manager. Check Activity before trying again.';
    announceActionError(message);
    showActionFeedback(feedback, message, 'error');
    if (integrationProfile) showIntegrationFeedback(name, integrationProfile, message, true);
  } finally {
    syncActionButtons();
  }
}
$$('[data-action]').forEach(b=>b.onclick=()=>{const name=b.dataset.action;if(name==='uninstall'&&!confirm('Remove the llama.cpp container and project images? Your .env file and all downloaded and manual model files will be kept.'))return;if(name==='start'&&window.currentStatus?.service_running){announceActionError('The service is already running. Use Stop or Restart instead.');return}if(['start','restart'].includes(name)){if(!window.currentStatus?.image_installed||backendChoicePending){focusPanel('#backend-panel');return}if(!window.currentStatus?.model&&!window.currentStatus?.router_mode){focusPanel('#model-panel');return}}action(name)});
function modelRepository(value) {
  const clean = value.trim().replace(/:[ ]+/g, ':');
  if (/^[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+(?::[A-Za-z0-9._-]+)?$/.test(clean)) return clean;
  try {
    const url = new URL(clean);
    const match = url.pathname.match(/^\/([A-Za-z0-9._-]+)\/([A-Za-z0-9._-]+)(?:\/tree\/[^/]+)?\/?$/);
    if (url.protocol === 'https:' && url.host === 'huggingface.co' && !url.username && !url.password && match) {
      return match[1] + '/' + match[2];
    }
  } catch {}
  return '';
}
$('#model-form').onsubmit = event => {
  event.preventDefault();
  const field = $('#model');
  const model = modelRepository(field.value);
  if (!model) {
    showActionFeedback($('#model-action-feedback'), 'Enter a Hugging Face GGUF model page link or a repository ID like owner/model-GGUF.', 'error');
    field.focus();
    return;
  }
  field.value = model;
  action('model', {model});
};
function renderHfTokenState(state) {
  if (typeof state.hugging_face_token_saved !== 'boolean') return;
  const saved = state.hugging_face_token_saved;
  setReadiness('hf-token-state', saved ? 'ok' : 'neutral', saved ? 'Token saved' : 'No token saved');
}
$('#hf-token-form').onsubmit = event => {
  event.preventDefault();
  const field = $('#hf-token');
  const token = field.value.trim();
  if (!/^hf_[A-Za-z0-9._-]{1,253}$/.test(token)) {
    showActionFeedback($('#hf-token-feedback'), 'Enter a Hugging Face token that begins with hf_.', 'error');
    field.focus();
    return;
  }
  field.value = '';
  action('hf-token-save', {token});
};
$('#hf-token-remove').onclick = () => {
  if (confirm('Remove the saved Hugging Face token from this computer?')) action('hf-token-remove');
};
$('#image-form').onsubmit=e=>{e.preventDefault();action('install',{profile:$('#profile').value,mode:$('#mode').value,allow_unverified:$('#install-allow-unverified').checked})};
$('#recheck-cuda').onclick=()=>action('check-cuda');
$('#copy-cuda-test').onclick=async()=>{let command=window.currentStatus?.cuda_diagnostics?.test_command||'';if(!command){alert('The CUDA test command is not available until an NVIDIA GPU is detected.');return}try{await navigator.clipboard.writeText(command);alert('GPU test command copied. Run it in Windows PowerShell to verify the Docker GPU handoff.')}catch(e){prompt('Copy this GPU test command into Windows PowerShell:',command)}};
function contextSelectionChanged() {
  updateContextInput();
  if (window.currentStatus) renderContextStatus(window.currentStatus);
}
$('#context-preset').onchange = contextSelectionChanged;
$('#context').oninput = contextSelectionChanged;
$('#settings-form').onsubmit = event => {
  event.preventDefault();
  const context = selectedContext();
  if (!context) {
    announceActionError('Enter a custom context window between 512 and 1,048,576 tokens.');
    $('#context').focus();
    return;
  }
  action('context', {context});
};
const cleanupReviews = {
  'delete-model': {title:'Delete this model file?', phrase:'DELETE MODEL', button:'Delete model file'},
  'delete-download': {title:'Delete this model download?', phrase:'DELETE DOWNLOAD', button:'Delete download'},
  'clear-cache': {title:'Remove downloaded models?', phrase:'DELETE DOWNLOADS', button:'Remove downloaded models',
    detail:'Removes tool-managed model downloads and cached files. Your manually added models stay.'},
  'remove-rag': {title:'Completely remove Local RAG?', phrase:'REMOVE RAG', button:'Remove Local RAG',
    detail:'Removes Local RAG containers and images, the index, cached embedding model, folder settings and managed connections. Source documents stay. Restart llama.cpp afterward if this tool was active. Restart open OpenCode sessions afterward.'},
  'remove-search': {title:'Completely remove Web Search?', phrase:'REMOVE SEARCH', button:'Remove Web Search',
    detail:'Removes SearXNG and Web Search connector containers and images, local search data and settings, and managed connections. Restart llama.cpp afterward if this tool was active. Restart open OpenCode sessions afterward.'},
  'reinstall-rag': {title:'Reinstall Local RAG from scratch?', phrase:'REINSTALL RAG', button:'Reinstall Local RAG',
    detail:'Removes the Local RAG index, folder settings, embedding cache, Docker resources and managed connections. Your source documents stay. The selected runtime is rebuilt. Choose your folders, build a new index and reconnect your apps afterward. Restart llama.cpp afterward if this tool was active.'},
  'reinstall-search': {title:'Reinstall Web Search from scratch?', phrase:'REINSTALL SEARCH', button:'Reinstall Web Search',
    detail:'Removes the existing SearXNG data, settings, Docker resources and managed connections, then installs and starts a fresh SearXNG service. Reconnect your apps afterward. Restart llama.cpp afterward if this tool was active.'},
  uninstall: {title:'Remove the llama.cpp server?', phrase:'REMOVE SERVER', button:'Remove server',
    detail:'Removes the llama.cpp container and project server images. Your models, settings, Local RAG and Web Search stay.'},
  'reset-all': {title:'Uninstall all and delete every model?', phrase:'UNINSTALL ALL', button:'Uninstall all',
    detail:'Permanently deletes downloaded and manually added models, including legacy downloads. It also removes project services, generated data, settings and managed OpenCode connections. Project source files and Git history stay.'},
  'reset-keep-models': {title:'Uninstall and keep model files?', phrase:'KEEP MODELS', button:'Uninstall and keep models',
    detail:'Keeps all downloaded and manually added model files, including legacy downloads. It removes project services, generated data, settings and managed OpenCode connections. Project source files and Git history stay.'}
};
const cleanupDialog = $('#cleanup-dialog');
function cleanupPhrase() {
  return cleanupReviews[cleanupRequest?.name]?.phrase;
}
function openCleanupReview(name, data = {}) {
  const review = cleanupReviews[name];
  if (!review || busy || actionPending) return;
  if (name === 'reinstall-rag') data = {...data, mode:$('#rag-compute').value};
  cleanupRequest = {name, data};
  $('#cleanup-dialog-title').textContent = review.title;
  $('#cleanup-dialog-description').textContent = name === 'delete-model'
    ? `Permanently deletes ${data.name} from ${data.category}. If this file is part of a split model, its remaining files may no longer load.`
    : name === 'delete-download'
      ? `Deletes all cached files and variants in ${data.name} under ${data.category}. Other model downloads stay.`
      : name === 'reinstall-rag' ? review.detail.replace('selected runtime', data.mode.toUpperCase() + ' runtime') : review.detail;
  $('#cleanup-confirm').textContent = review.button;
  $('#cleanup-phrase').value = '';
  $('#cleanup-phrase-label').textContent = cleanupPhrase();
  syncActionButtons();
  cleanupDialog.showModal();
  $('#cleanup-cancel').focus();
}
$$('[data-cleanup]').forEach(button => button.onclick = () => openCleanupReview(button.dataset.cleanup));
$('#cleanup-cancel').onclick = () => cleanupDialog.close();
cleanupDialog.onclose = () => { cleanupRequest = null; };
$('#cleanup-phrase').oninput = syncActionButtons;
$('#cleanup-dialog-form').onsubmit = event => {
  event.preventDefault();
  const confirm = $('#cleanup-phrase').value.trim();
  if (!cleanupRequest || busy || actionPending || confirm !== cleanupPhrase()) return;
  const {name, data} = cleanupRequest;
  cleanupDialog.close();
  action(name, {...data, confirm});
};
$('#copy-log').onclick = async () => {
  const text = visibleActivityLines.join('\n');
  try {
    await navigator.clipboard.writeText(text);
    $('#activity-feedback').textContent = 'Copied.';
  } catch {
    window.prompt('Copy the activity log', text);
  }
};
$('#clear-log').onclick = async () => {
  if (!confirm('Clear the manager activity history for all open dashboard tabs?')) return;
  try {
    const reply = await post('/api/logs/clear');
    if (!reply.ok) throw new Error('Clear failed');
    followActivity(true);
    $('#activity-feedback').textContent = 'Activity history cleared.';
  } catch {
    $('#activity-feedback').textContent = 'Could not clear activity history.';
  }
};
$$('[data-integration]').forEach(button => button.onclick = () => {
  const name = button.dataset.integration;
  const profile = selectedOpenCodeProfile();
  const search = name.startsWith('web-search-') ? selectedSearchProfile() : null;
  const target = name.startsWith('web-search-') ? search?.Id || search?.Label : profile?.Id;
  if (target) action(name, {target});
});
async function saveRagSources(){
  if(ragSettingsSaving)return;
  ragSettingsSaving=true;syncActionButtons();
  const sources=[...new Set($('#rag-sources').value.split(';').map(value=>value.trim().replace(/^"|"$/g,'')).filter(Boolean))];
  const feedback=$('#rag-source-feedback');feedback.textContent='Saving folder list...';
  try{
    const include_subdirs=$('#rag-include-subdirs').checked;
    let result=await post('/api/rag/sources',{sources,include_subdirs});
    if(result.confirmation_required){
      const approved=confirm('Changing folders or subfolder inclusion requires a full index rebuild. The current index will remain available until you rebuild it. Save these settings?');
      if(!approved){feedback.textContent='Settings were not saved.';return}
      result=await post('/api/rag/sources',{sources,include_subdirs,confirmed:true});
    }
    if(result.error){feedback.textContent=result.error;return}
    feedback.textContent='Folder list saved. '+(result.state?.rebuild_required?'Rebuild the index before searching or connecting OpenCode.':'');
    ragSourceDraft = false;
    renderRagState(result.state);lastRagRefresh=Date.now();
  }catch(error){feedback.textContent='Could not save the folder list. Check the paths and try again.'}
  finally{ragSettingsSaving=false;syncActionButtons()}
}
$('#rag-sources').oninput = () => { ragSourceDraft = true; };
$('#rag-include-subdirs').onchange = () => { ragSourceDraft = true; };
$('#rag-compute').onchange = () => { ragComputeDraft = true; };
$$('[data-rag-action]:not([type=submit])').forEach(button=>button.onclick=()=>{
  const op=button.dataset.ragAction;
  if(op==='save-sources'){saveRagSources();return}
  if(op==='setup'){action('rag-setup',{mode:$('#rag-compute').value});return}
  if(op==='rebuild'){
    if(prompt('Type REBUILD to confirm replacing the current index:')!=='REBUILD')return;
    action('rag-rebuild',{confirm:'REBUILD'});return;
  }
  action('rag-'+op);
});
let ragResultRequest = 0;
async function renderRagResults(started) {
  const request = ++ragResultRequest;
  const panel = $('#rag-results');
  try {
    const data = await get('/api/rag/results?operation=' + encodeURIComponent(started));
    if (request !== ragResultRequest) return;
    if (data.error || !Array.isArray(data.matches)) throw new Error(data.error);
    const list = $('#rag-results-list');
    list.replaceChildren();
    for (const match of data.matches) {
      const row = document.createElement('li');
      const heading = document.createElement('h5');
      heading.textContent = match.source || 'Document';
      const meta = document.createElement('p');
      meta.className = 'muted small';
      meta.textContent = [match.section, match.chunk != null ? 'Chunk ' + match.chunk : '', match.file_type].filter(Boolean).join(' · ');
      const passage = document.createElement('p');
      passage.className = 'rag-result-passage';
      passage.textContent = (match.text || '') + (match.truncated ? '…' : '');
      row.append(heading, meta, passage);
      list.append(row);
    }
    $('#rag-results-summary').textContent = data.matches.length
      ? data.matches.length + (data.matches.length === 1 ? ' passage' : ' passages') + ' for “' + data.query + '”'
      : 'No passages found for “' + data.query + '”. Try a different phrase.';
    panel.hidden = false;
  } catch {
    if (request === ragResultRequest) showActionFeedback($('#rag-search-feedback'), 'Could not load these results. Run the search again.', 'error');
  }
}
$('#rag-search-form').onsubmit = event => {
  event.preventDefault();
  if (busy || actionPending || $('[data-rag-action="search"]').disabled) return;
  const query = $('#rag-query').value.trim();
  const top_k = Number($('#rag-top-k').value);
  if (!query) {
    showActionFeedback($('#rag-search-feedback'), 'Enter a search phrase first.', 'error');
    $('#rag-query').focus();
    return;
  }
  if (!Number.isInteger(top_k) || top_k < 1 || top_k > 50) {
    showActionFeedback($('#rag-search-feedback'), 'Choose between 1 and 50 results.', 'error');
    return;
  }
  ragResultRequest++;
  $('#rag-results').hidden = true;
  action('rag-search', {query, top_k});
};
$$('[data-rag-refresh]').forEach(button=>button.onclick=()=>loadRagState(true));
$('#rag-browse-folder').onclick=async()=>{
  if(busy||actionPending||ragSettingsSaving)return;
  ragSettingsSaving=true;syncActionButtons();
  const initial=$('#rag-sources').value.split(';').map(value=>value.trim()).filter(Boolean).at(-1)||'';
  $('#rag-source-feedback').textContent='Opening the system folder picker...';
  try{
    const result=await post('/api/rag/browse',{initial});
    if(result.error){$('#rag-source-feedback').textContent=result.error;return}
    if(!result.path){$('#rag-source-feedback').textContent='Folder selection cancelled.';return}
    const sources=$('#rag-sources').value.split(';').map(value=>value.trim()).filter(Boolean);
    if(!sources.some(source=>source.toLowerCase()===result.path.toLowerCase()))sources.push(result.path);
    ragSourceDraft = true;
    $('#rag-sources').value=sources.join('; ');
    $('#rag-source-feedback').textContent='Folder added. Choose more folders or save the list.';
  }catch(error){$('#rag-source-feedback').textContent='Could not open the system folder picker. You can enter an absolute path instead.'}
  finally{ragSettingsSaving=false;syncActionButtons()}
};
$('#target').onchange = () => {
  for (const feedback of $$('[data-integration-feedback]')) feedback.hidden = true;
  resetContextProfileCheck();
  resetDiagnostics();
  updateOpenCodeProfileReadiness();
};
$('#refresh-opencode-profiles').onclick = () => loadOpenCodeProfiles(true);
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
let diagnosticsGeneration = 0;
function resetDiagnostics() {
  diagnosticsGeneration++;
  $('#diagnostic-profiles').replaceChildren();
  $('#diagnostic-status').textContent = selectedOpenCodeProfile()
    ? 'Scan the selected profile to see its config files and run live checks.'
    : 'Choose an OpenCode profile above to run diagnostics.';
}
async function scanDiagnostics() {
  const button = $('#refresh-diagnostics');
  const statusLine = $('#diagnostic-status');
  const list = $('#diagnostic-profiles');
  const selected = selectedOpenCodeProfile();
  if (!selected || button.dataset.scanning === 'yes') return;
  const generation = diagnosticsGeneration;
  button.dataset.scanning = 'yes';
  syncActionButtons();
  statusLine.textContent = 'Scanning ' + selected.Label + '. WSL may take a moment to respond.';
  try {
    const data = await get('/api/integration-diagnostics?refresh=1&profile=' + encodeURIComponent(selected.Id));
    if (generation !== diagnosticsGeneration) return;
    if (data.error) throw new Error(data.error);
    list.replaceChildren();
    for (const profile of data.profiles.filter(profile => profile.id === selected.Id)) {
      const card = document.createElement('article');
      card.className = 'search-step';
      card.style.marginBottom = '12px';
      const title = document.createElement('h3');
      title.textContent = profile.label + ' · ' + profile.opencode;
      const report = document.createElement('div');
      renderDiagnosticReport(report, profile.report);
      const actions = document.createElement('div');
      actions.className = 'actions';
      const location = document.createElement('label');
      location.textContent = 'OpenCode project folder (optional) ';
      const project = document.createElement('input');
      project.type = 'text';
      project.placeholder = 'Default: profile home folder';
      location.append(project);
      const live = document.createElement('button');
      live.textContent = 'Run live checks';
      const feedback = document.createElement('p');
      feedback.className = 'muted small';
      feedback.setAttribute('role', 'status');
      live.onclick = async () => {
        live.disabled = true;
        feedback.textContent = 'Checking the model API, SearXNG, and OpenCode MCP. This may take up to a minute.';
        try {
          const result = await post('/api/integration-diagnostics', {profile:profile.id, project:project.value});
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
      card.append(title, report, location, actions, feedback);
      list.append(card);
    }
    statusLine.textContent = list.childElementCount ? 'Profile files scanned. Run live checks to verify connectivity.' : 'The selected profile could not be inspected. Refresh profiles and retry.';
    if (data.warning) statusLine.textContent += ' ' + data.warning;
  } catch (error) {
    if (generation === diagnosticsGeneration) statusLine.textContent = error.message;
  } finally {
    button.dataset.scanning = 'no';
    syncActionButtons();
  }
}
$('#refresh-diagnostics').onclick = scanDiagnostics;
for (const button of $$('[data-overview-action]')) {
  button.onclick = () => {
    const name = button.dataset.overviewAction;
    if (busy || actionPending) return;
    if (name.startsWith('voice-') || name === 'stop') document.dispatchEvent(new Event('voice-services-changing'));
    action(name, {fromOverview: true});
  };
}
async function watchOperation() {
  try {
    const response = await fetch('/api/operation', {cache:'no-store', signal:AbortSignal.timeout(8000)});
    if (!response.ok) throw Error('Progress unavailable');
    operation(await response.json());
  } catch {
    $('#operation').textContent = 'Lost contact with the manager. Retrying...';
    $('#task-progress').hidden = true;
  } finally {
    setTimeout(watchOperation, 1000);
  }
}
watchOperation();
watchActivity();
refresh(true);loadOpenCodeProfiles();setInterval(()=>refresh(false),4000);
