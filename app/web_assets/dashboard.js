const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)]; let busy=false, actionPending=false, refreshing=false, ragSettingsSaving=false, imageChoiceInitialized=false, contextChoiceInitialized=false, backendChoicePending=false, modelChoicePending=false, lastModelRefresh=0, lastRagRefresh=0, ragState=null, ragProfiles=[], ragProfilesLoading=false, ragProfilesError='', suggestionsLoaded=false, actionNotice='', actionNoticeUntil=0, lastCudaCategory=null, searchProfiles=[], searchProfilesError='', openCodeProfiles=[], openCodeProfilesError='';
let searchProfilesRequest = 0, searchProfilesLoading = false;
let contextSave = null, savedContextThisSession = null, expectedOperation = null;
let contextProfileReport = null, contextProfileCheckPending = false;
let cleanupRequest = null, modelFiles = [];
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function setReadiness(id,state,label){const node=document.getElementById(id);if(!node)return;node.className='status-chip '+state;const copy=node.querySelector('.status-copy');if(copy)copy.textContent=label}
function statusCard(href,title,index,state,label,headline,detail,action){return '<a class="card status-card is-'+state+'" href="'+href+'" aria-label="'+esc(title+': '+label+'. '+action)+'"><div class="status-card-top"><span class="status-index">'+index+'</span><span class="status-chip '+state+'"><span class="status-dot"></span>'+esc(label)+'</span></div><h2>'+esc(title)+'</h2><div class="value">'+esc(headline)+'</div><p class="status-detail">'+esc(detail)+'</p><div class="status-foot">'+esc(action)+' &rarr;</div></a>'}
function renderCudaDiagnostics(d){d=d||{};let category=d.category||'unknown';if(category!==lastCudaCategory){$('#cuda-diagnostics-panel').open=d.state==='blocked';lastCudaCategory=category}$('#cuda-diagnostic-summary').textContent=d.summary||'No detailed CUDA diagnostic is available yet.';$('#cuda-diagnostic-facts').textContent=[d.host_gpus?.length?'Windows NVIDIA GPU: '+d.host_gpus.join(', '):'',d.driver?'Windows NVIDIA driver: '+d.driver:'',d.windows_build?'Windows build: '+d.windows_build:'',d.docker_os?'Docker engine OS type: '+d.docker_os:'',d.docker_server_version?'Docker Engine version: '+d.docker_server_version:'',d.compose_version?'Docker Compose version: '+d.compose_version:'',d.docker_wsl_engine?'Docker Desktop WSL 2 engine setting: '+d.docker_wsl_engine:'',d.wsl_status?'WSL version/status:\n'+d.wsl_status:''].filter(Boolean).join('\n')||'No host GPU details were reported.';$('#cuda-docker-output').textContent=d.docker_output||'No Docker error output is available.';$('#cuda-test-command').textContent=d.test_command||'The GPU test command is unavailable until an NVIDIA GPU is detected.';let steps=$('#cuda-next-steps');steps.replaceChildren();for(const step of d.next_steps||[]){let li=document.createElement('li');li.textContent=step;steps.appendChild(li)}}
const workspaceTitles = {overview:'Overview', chat:'Llama Chat', setup:'System setup', models:'Models', opencode:'OpenCode',
  search:'Web Search', rag:'Local RAG', settings:'Settings'};
let activeWorkspace = '';
const activityPanel = $('#activity-panel');
const activityToggle = $('#activity-toggle');
const activityLog = $('#log');
const activityWide = matchMedia('(min-width: 1280px)');
const activityPreference = 'llama.dashboard.activityOpen';
let activityChoice = null;
try { activityChoice = localStorage.getItem(activityPreference); } catch {}
let activityCursor = '', activityLines = [], visibleActivityLines = [], activityFollowing = true;
let activityUnread = false, activityPending = false;

function setActivityOpen(open, {remember = false, focus = false} = {}) {
  const restoreFocus = !open && activityPanel.contains(document.activeElement);
  activityPanel.hidden = !open;
  document.querySelector('.studio').classList.toggle('with-activity', open);
  activityToggle.setAttribute('aria-expanded', String(open));
  $('#activity-toggle-label').textContent = open ? 'Hide logs' : 'Show logs';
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
activityWide.addEventListener('change', () => {
  if (activityChoice === null) setActivityOpen(activityWide.matches);
});
setActivityOpen(activityChoice === null ? activityWide.matches : activityChoice === 'true');

function showWorkspace(name) {
  if (!workspaceTitles[name] || activeWorkspace === name) return;
  activeWorkspace = name;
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
  if (target.dataset.workspace) showWorkspace(target.dataset.workspace);
  if (changeLocation && location.hash !== selector) history.pushState(null, '', selector);
  target.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth',block:'start'});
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
async function get(path){let r=await fetch(path);return r.json()}
async function post(path,data){let r=await fetch(path,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(data||{})});return r.json()}
function updateRagIntegrationButtons(){
  const connect=$('[data-integration="rag"]'), disconnect=$('[data-integration="rag-undo"]');
  if(!connect||!disconnect)return;
  const selected=$('#rag-target')?.value;
  const profile=ragProfiles.find(item=>item.Id===selected);
  const available=Boolean(profile?.OpenCode&&profile.OpenCode!=='Not detected');
  const outdated=profile?.RagStatus==='outdated';
  const registered=profile?.RagStatus==='connected'||outdated;
  const conflict=profile?.RagStatus==='conflict';
  const canConnect=Boolean(available&&!conflict&&ragState?.image_ready&&ragState?.index_ready&&!ragState?.rebuild_required&&!ragState?.missing_sources?.length);
  connect.dataset.ready=String(canConnect);
  disconnect.dataset.ready=String(available&&registered);
  connect.textContent=registered?'Update Local RAG connection':'Connect Local RAG';
  if(ragProfilesLoading){setReadiness('rag-connection-readiness','neutral','Checking profile');$('#rag-profile-readiness').textContent='Checking Local RAG connection for this profile...'}
  else if(!profile){setReadiness('rag-connection-readiness','neutral','Choose profile');$('#rag-profile-readiness').textContent=ragProfilesError||'No OpenCode profile found. Refresh profiles or install OpenCode.'}
  else if(!available){setReadiness('rag-connection-readiness','error','OpenCode unavailable');$('#rag-profile-readiness').textContent=profile.Label+' does not have a detected OpenCode installation or config.'}
  else if(conflict){setReadiness('rag-connection-readiness','error','Name conflict');$('#rag-profile-readiness').textContent='This profile already uses the name “localrag” for an entry this app does not manage. Rename or remove that entry in OpenCode config before connecting; it will be left untouched.'}
  else if(profile.RagStatus==='unknown'){setReadiness('rag-connection-readiness','neutral','Status unavailable');$('#rag-profile-readiness').textContent='Could not inspect the Local RAG entry in this profile. Refresh profiles; connection changes will still be checked before applying.'}
  else if(outdated){setReadiness('rag-connection-readiness','error','Update required');$('#rag-profile-readiness').textContent='This Local RAG entry uses an older launcher. Update it to use Windows Docker Desktop.'}
  else if(registered){setReadiness('rag-connection-readiness','ok','Local RAG registered');$('#rag-profile-readiness').textContent=ragState?.rebuild_required?'Folder settings changed. Rebuild the index before updating the registered entry.':'Local RAG is registered for '+profile.Label+'. Check /mcps in OpenCode to confirm it is connected.'}
  else if(!ragState?.image_ready){setReadiness('rag-connection-readiness','neutral','Setup required');$('#rag-profile-readiness').textContent='Local RAG is not connected to '+profile.Label+'. Build the RAG Docker image before connecting.'}
  else if(!ragState?.index_ready||ragState?.rebuild_required||ragState?.missing_sources?.length){setReadiness('rag-connection-readiness','neutral','Index required');$('#rag-profile-readiness').textContent='Local RAG is not connected to '+profile.Label+'. Build or update the index, and resolve any folder warnings, before connecting.'}
  else{setReadiness('rag-connection-readiness','neutral','Not connected');$('#rag-profile-readiness').textContent='Local RAG is not connected to '+profile.Label+'. Connect affects this profile only; Web Search stays independent.'}
  syncActionButtons();
}
function renderRagProfiles(data){
  const select=$('#rag-target'), previous=select.value;
  ragProfiles=Array.isArray(data.profiles)?data.profiles:[];
  ragProfilesError=data.error||'';
  select.replaceChildren();
  for(const profile of ragProfiles){
    const option=document.createElement('option');option.value=profile.Id;
    const suffix=profile.RagStatus==='connected'?'Local RAG registered':profile.RagStatus==='outdated'?'Local RAG update required':profile.RagStatus==='conflict'?'localrag name conflict':profile.RagStatus==='unknown'?'status unavailable':'Local RAG not registered';
    option.textContent=profile.Label+' — '+suffix;
    select.appendChild(option);
  }
  if(ragProfiles.some(item=>item.Id===previous))select.value=previous;
  select.disabled=!ragProfiles.length;
  updateRagIntegrationButtons();
}
async function loadRagProfiles(force=false){
  ragProfilesLoading=true;$('#rag-target').disabled=true;updateRagIntegrationButtons();
  try{const data=await get('/api/rag/profiles'+(force?'?refresh=1':''));renderRagProfiles(data)}
  catch(error){ragProfiles=[];ragProfilesError='Could not check profiles. Use Refresh profiles to try again.';renderRagProfiles({profiles:[],error:ragProfilesError})}
  finally{ragProfilesLoading=false;$('#rag-target').disabled=!ragProfiles.length;updateRagIntegrationButtons()}
}
function renderRagState(state){
  ragState=state||{};
  if(document.activeElement!==$('#rag-sources'))$('#rag-sources').value=(ragState.sources||[]).join('; ');
  if(document.activeElement!==$('#rag-compute'))$('#rag-compute').value=ragState.compute_mode||'cpu';
  if(document.activeElement!==$('#rag-include-subdirs'))$('#rag-include-subdirs').checked=ragState.include_subdirs!==false;
  const missing=ragState.missing_sources||[], mode=(ragState.compute_mode||'cpu').toUpperCase();
  const rebuild=Boolean(ragState.rebuild_required);
  const label=missing.length?'Folder unavailable':rebuild?'Rebuild required':ragState.index_ready?'Index ready':ragState.image_ready?'Choose folders':'Needs setup';
  setReadiness('rag-readiness',missing.length?'error':rebuild?'neutral':ragState.index_ready?'ok':'neutral',label);
  $('#rag-image-status').textContent=ragState.image_ready?`${mode} RAG image is installed. Embedding and retrieval run in the container.`:`${mode} RAG image is not installed yet. Build it here before scanning or indexing.`;
  const folderLine=(ragState.sources||[]).length?`Sources: ${(ragState.sources||[]).join('; ')}`:'No source folders selected.';
  const countLine=ragState.manifest_exists?`Index: ${ragState.files||0} files · ${ragState.chunks||0} chunks.`:'No index has been built.';
  $('#rag-index-status').textContent=[folderLine,ragState.include_subdirs===false?'Subfolders excluded.':'Subfolders included.',countLine,missing.length?`Unavailable: ${missing.join('; ')}`:'',rebuild?'Folder settings changed. Rebuild before searching or connecting OpenCode.':''].filter(Boolean).join(' ');
  updateRagIntegrationButtons();
}
async function loadRagState(force=false){
  if(!force&&Date.now()-lastRagRefresh<10000)return;
  try{const state=await get('/api/rag/state');renderRagState(state);lastRagRefresh=Date.now()}
  catch(error){setReadiness('rag-readiness','error','Status unavailable');$('#rag-index-status').textContent='Could not read RAG status. Refresh the dashboard and try again.'}
}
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
  const serviceHref = needsImage ? '#backend-panel' : needsModel ? '#model-panel' : '#service-panel';
  const modelValue = s.router_mode ? 'Model library' : s.model || 'Not selected';
  const imageMismatch = Boolean(s.running_image && s.image_installed && s.running_image !== s.image);
  const routerMismatch = serviceRunning && s.router_mode !== s.running_router_mode;
  const contextMismatch = serviceActive && s.running_context !== s.context;
  const bindMismatch = serviceActive && s.running_bind && s.saved_bind !== s.running_bind;
  const serviceNeedsRestart = serviceRunning && (imageMismatch || routerMismatch || contextMismatch || bindMismatch);
  const restartDetail = contextMismatch && routerMismatch
    ? 'Restart llama.cpp to apply the saved context window and model library settings.'
    : contextMismatch ? 'Restart llama.cpp to apply the saved context window of ' + s.context + ' tokens.'
    : routerMismatch ? 'Restart llama.cpp to apply the saved model library setting.'
    : bindMismatch ? 'Restart llama.cpp to apply the saved network access setting.'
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
  const searchCardDetail = searchService.running ? 'Choose Llama Chat or an OpenCode profile.' : 'Start SearXNG, then choose where to use Web Search.';
  const statusMarkup =
    statusCard('#requirements-panel','Docker / GPU','00',systemState,systemLabel,systemHeadline,systemDetail,systemReady?'System ready':'Review system checks') +
    statusCard('#backend-panel','Backend','01',backendState,backendLabel,backendHeadline,imageDetail || 'No image selected',needsImage?'Review server image':'View installed image') +
    statusCard(needsImage?'#backend-panel':'#model-panel','Model','02',modelState,modelLabel,modelHeadline,modelDetail,needsImage?'Install image first':needsModel?'Choose a model':'View model settings') +
     statusCard(serviceHref,'Service','03',serviceState,serviceLabel,serviceHeadline,serviceDetail,serviceRunning?serviceNeedsRestart?'Restart the service':'Open service controls':serviceFailed?'Review activity':serviceReady?'Start the service':needsImage?'Install server image':needsModel?'Choose a model':'Review system checks') +
     statusCard('#web-search-panel','Web search','04',searchCardState,searchCardLabel,searchCardHeadline,searchCardDetail,'Manage web search');
  if ($('#status').innerHTML !== statusMarkup) $('#status').innerHTML = statusMarkup;
  const overall = $('#global-readiness');
  const overallLabel = $('#global-readiness-label');
  const nextButton = $('#overview-next');
  const [nextTarget, nextLabel] = serviceNeedsRestart ? ['#service-panel', 'Review pending changes']
    : !systemReady && !serviceRunning ? ['#requirements-panel', 'Review system setup']
    : needsImage ? ['#backend-panel', 'Set up the server']
    : needsModel ? ['#model-panel', 'Choose a model']
    : ['#service-panel', serviceActive ? 'Manage service' : 'Go to Start service'];
  nextButton.dataset.target = nextTarget;
  nextButton.textContent = nextLabel;
  $('#overview-detail').textContent = serviceRunning && !serviceNeedsRestart ? 'Open Llama Chat to choose a model and start a conversation.' : serviceDetail;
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
    $('#model-feedback').textContent = 'Add a model to the shared library, then choose it in Llama Chat or in OpenCode’s /models menu.';
  }
  $('#model-form button[type=submit]').textContent = s.router_mode ? 'Download to library' : s.service_running ? 'Download & switch model' : 'Download & start';
  renderContextStatus(s);
  if (s.service_running) $('#service-guidance').textContent = restartDetail || (s.service_state === 'STARTING'
    ? 'The service is starting. Wait for the model to finish loading, or use Stop or Restart.'
    : 'The service is already running. Use Stop or Restart below; Start is unavailable while it is running.');

  const links = $('#service-links');
  const chat = $('#overview-chat');
  const host = location.hostname;
  const localBrowser = ['localhost', '127.0.0.1', '[::1]'].includes(host);
  const listenEverywhere = ['0.0.0.0', '::', '[::]'].includes(s.running_bind);
  const serviceURL = serviceRunning && s.port && (localBrowser || listenEverywhere || host === s.running_bind)
    ? new URL('http://' + host + ':' + Number(s.port)) : null;
  const serviceLinkKey = serviceURL?.href || String(serviceRunning);
  chat.classList.toggle('hidden', !serviceURL);
  chat.classList.toggle('primary', Boolean(serviceURL));
  nextButton.classList.toggle('primary', !serviceURL);
  if (serviceURL) chat.href = serviceURL.href;
  renderChatTools(s, serviceURL);
  if (links.dataset.endpoint !== serviceLinkKey) {
    links.dataset.endpoint = serviceLinkKey;
    links.replaceChildren();
    if (serviceURL) {
      for (const [label, path] of [['Open llama.cpp chat', '/'], ['Model API', '/v1/models']]) {
      const link = document.createElement('a');
      link.href = new URL(path, serviceURL).href;
      link.target = '_blank';
      link.rel = 'noopener';
      link.textContent = label;
        links.append(link);
      }
    } else {
      links.textContent = serviceRunning
        ? 'Open the dashboard on the host computer, or apply network access and restart the service.'
        : 'Chat and API links appear once llama.cpp is ready.';
    }
  }
  const search = s.searxng || {};
  const searchRunning = Boolean(search.running);
  const searchState = String(search.state || 'checking');
  const searchLabel = $('#searxng-state');
  searchLabel.textContent = searchState === 'not installed' ? 'Not installed' : searchState === 'unavailable' ? 'Docker unavailable or status unknown' : searchState[0].toUpperCase() + searchState.slice(1);
  searchLabel.className = 'value ' + (searchRunning ? 'good' : searchState === 'unavailable' ? 'bad' : 'warn');
  setReadiness('searxng-readiness',searchRunning?'ok':searchState==='unavailable'?'error':searchState==='not installed'?'neutral':'pending',searchRunning?'Running':searchState==='unavailable'?'Docker needed':searchState==='not installed'?'Not installed':'Stopped');
  $('#searxng-address').innerHTML = searchRunning && !localBrowser ? 'Open the search page from the computer running SearXNG.' : searchRunning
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
  const selected = Number(selectedContext());
  const hasDraft = Number.isInteger(selected) && selected >= 512 && selected <= 1048576 && selected !== Number(s.context);
  const next = contextNextStep(s);
  const settingsMessage = hasDraft ? 'Unsaved selection: ' + selected.toLocaleString() + ' tokens. Saved: ' + tokens + ' tokens.'
    : next ? 'Saved context: ' + tokens + ' tokens. ' + next.detail
    : 'The running service is configured for ' + tokens + ' tokens. The model and request slots determine the context available to each OpenCode chat.';
  const restart = s.service_running && selected !== Number(s.running_context);
  const profile = selectedContextProfile();
  const serverOnly = profile && !contextProfileCanUpdate(profile);
  $('#context-save').textContent = restart
    ? (serverOnly ? 'Save and restart llama.cpp only' : 'Save and restart')
    : (serverOnly ? 'Save for llama.cpp only' : 'Save context');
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
      (contextSavedHere && s.service_state === 'RUNNING' ? ' After the model list refreshes, start a new OpenCode chat to check the updated limit.' : '')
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
  const skipped = contextSave.skipped;
  contextSave = null;
  renderContextStatus(s);
  if (o.status === 'warning') $('#context-check-result').textContent = o.latest;
  else if (applied) checkLiveContext(skipped);
  else if (skipped) $('#context-check-result').textContent = `Saved for llama.cpp only. ${skipped} was not changed. See the profile status above for the next step.`;
  else $('#context-check-result').textContent = o.latest || 'Context saved.';
}
function renderChatTools(state, serviceURL) {
  const {saved = [], attempted = [], loaded = [], local_only = true} = state.chat_tools || {};
  for (const chat of $$('[data-open-llama-chat]')) {
    chat.classList.toggle('hidden', !serviceURL);
    if (serviceURL) chat.href = serviceURL.href;
  }
  setReadiness('llama-chat-readiness', serviceURL ? 'ok' : 'neutral', serviceURL ? 'Ready to open' : 'Start llama.cpp first');
  const note = $('#llama-chat-tools-note');
  note.textContent = !local_only
    ? 'Switch the manager to local-only access to use these tools in Llama Chat. Browser chat remains available.'
    : 'Restart llama.cpp after changing tools. These choices do not change any OpenCode profile.';
  for (const [tool, label] of [['rag', 'Local RAG'], ['search', 'Web Search']]) {
    const enabled = saved.includes(tool);
    const active = Boolean(state.service_running && loaded.includes(tool));
    let message = 'Off in Llama Chat.';
    if (enabled && active) message = 'Configured in the running server. Check tools to verify.';
    else if (enabled && !local_only) message = 'Saved. Switch to local-only access to use it.';
    else if (enabled && !state.service_running) message = 'Saved for the next start.';
    else if (enabled && attempted.includes(tool)) message = 'Could not load at startup. Review the activity log.';
    else if (enabled) message = 'Saved. Restart llama.cpp to load it.';
    else if (active) message = 'Turned off for the next restart. Still configured in this server.';
    if (tool === 'search' && state.searxng?.running === false && local_only) {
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

function setChatVerification(message) {
  for (const result of $$('[data-chat-verify-result]')) result.textContent = message;
}

async function verifyChatTools() {
  setChatVerification('Checking tools reported by llama.cpp…');
  try {
    const data = await get('/api/llama-chat/tools');
    if (data.error) { setChatVerification(data.error); return; }
    const registered = data.registered || [];
    const names = [['rag', 'Local RAG'], ['search', 'Web Search']];
    const found = names.filter(([key]) => registered.includes(key)).map(([, name]) => name);
    const requested = window.currentStatus?.chat_tools?.saved || [];
    const missing = names.filter(([key]) => requested.includes(key) && !registered.includes(key)).map(([, name]) => name);
    setChatVerification((found.length ? 'Available in Llama Chat: ' + found.join(', ') + '.' : 'No Local RAG or Web Search tools reported.') +
      (missing.length ? ' Still missing: ' + missing.join(', ') + '. Review the activity log for startup details.' : ''));
  } catch {
    setChatVerification('Could not check Llama Chat tools.');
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
async function checkLiveContext(skipped = '') {
  const feedback = $('#context-check-result');
  feedback.textContent = 'Reading the running llama.cpp context…';
  try {
    const report = await get('/api/context-window');
    if (typeof report.saved !== 'string') throw new Error('Missing context report');
    const tokens = value => Number(value).toLocaleString();
    const saved = 'Saved: ' + tokens(report.saved) + ' tokens.';
    const running = report.running ? ' Running allocation: ' + tokens(report.running) + ' tokens.' : '';
    const profileNotice = skipped ? ` ${skipped} was not changed. See the profile status above.` : '';
    feedback.textContent = saved + running + ' ' + report.details + profileNotice;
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
  for (const button of $$('button')) {
    if (['copy-log', 'clear-log'].includes(button.id)) continue;
    if (button.id === 'cleanup-confirm') {
      button.disabled = locked || !cleanupRequest || $('#cleanup-phrase').value.trim() !== cleanupPhrase();
      continue;
    }
    if (button.dataset.chatTool) {
      const state = window.currentStatus?.chat_tools;
      button.disabled = locked || !state || (!state.local_only && !state.saved.includes(button.dataset.chatTool));
      continue;
    }
    if (button.hasAttribute('data-chat-verify')) {
      button.disabled = locked || !running;
      continue;
    }
    if (button.id === 'context-profile-check') {
      button.disabled = locked || contextProfileCheckPending || !selectedContextProfile();
      continue;
    }
    if (button.dataset.integration) {
      button.disabled = locked || button.dataset.ready === 'false';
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
        (op==='search'&&(!imageReady||!ragState?.index_ready||blocked));
      continue;
    }
    const action = button.dataset.action;
    if (button.id === 'clear-cache' || button.dataset.deleteModel || button.dataset.deleteDownload) {
      button.disabled = locked || running;
    } else if (action === 'searxng-start') {
      button.disabled = locked || search.running || search.state === 'unavailable';
    } else if (['searxng-stop', 'searxng-restart'].includes(action)) {
      button.disabled = locked || !search.running;
    } else {
      button.disabled = locked || (action === 'start' && running) ||
        (['stop', 'restart'].includes(action) && !running);
    }
  }
  $('#rag-compute').disabled=locked;
  $('#rag-sources').disabled=locked;
  $('#rag-include-subdirs').disabled=locked;
  $('#rag-browse-folder').disabled=locked;
  $('#context-profile').disabled = locked;
}
function updateSearchProfileReadiness() {
  const select = $('#search-target');
  const profile = searchProfiles.find(item => String(item.Label || item.Id || item.Distro) === select.value) || searchProfiles[0];
  const install = $('[data-integration="web-search-install"]');
  const repair = $('[data-integration="web-search-repair"]');
  const undo = $('[data-integration="web-search-undo"]');
  const defaultOn = $('[data-integration="web-search-default-on"]');
  const defaultOff = $('[data-integration="web-search-default-off"]');
  if (searchProfilesLoading) {
    for (const button of [install, repair, undo, defaultOn, defaultOff]) button.dataset.ready = 'false';
    setReadiness('web-search-readiness', 'neutral', 'Checking profile');
    syncActionButtons();
    return;
  }
  const installed = Boolean(profile?.Configured);
  const defaultSearch = Boolean(profile?.DefaultSearch);
  undo.dataset.ready = String(installed);
  const service = window.currentStatus?.searxng || {};
  const serviceRunning = Boolean(service.running);
  if (!profile) {
    $('#search-profile-readiness').textContent = searchProfilesError || 'No OpenCode profiles were found. Install or open OpenCode, then refresh profiles.';
    setReadiness('web-search-readiness', service.state === 'unavailable' ? 'error' : 'neutral', service.state === 'unavailable' ? 'Docker needed' : 'Choose profile');
    install.dataset.ready = 'false';
    repair.dataset.ready = 'false';
    defaultOn.dataset.ready = 'false';
    defaultOff.dataset.ready = 'false';
    $('#search-default-readiness').textContent = 'Select a detected OpenCode profile first.';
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
  if (installed) note += (note ? ' ' : '') + 'Web Search MCP is installed. Repair checks the connection. Undo removes the MCP and this app’s default preference.';
  else if (!note) note = 'Web Search is not installed for this profile. Choose Install to add it.';
  $('#search-profile-readiness').textContent = note;
  $('#search-default-readiness').textContent = !installed
    ? 'Install the MCP connection above before setting a default. This preference is optional.'
    : defaultSearch
      ? 'SearXNG is currently preferred for web research in new OpenCode sessions.'
      : 'No default preference is set. OpenCode can still use the connected MCP when requested.';
  const readinessState = installed ? 'ok' : canConnect ? 'pending' : serviceRunning && !requirementsReady ? 'error' : 'pending';
  const readinessLabel = installed ? (defaultSearch ? 'Connected · default' : 'Connected · optional') : canConnect ? 'Ready to install' : serviceRunning ? 'Needs attention' : 'Start SearXNG first';
  setReadiness('web-search-readiness', readinessState, readinessLabel);
  install.dataset.ready = String(canConnect && !installed);
  repair.dataset.ready = String(canConnect && installed);
  defaultOn.dataset.ready = String(installed && profile.Python === 'Available' && !defaultSearch);
  defaultOff.dataset.ready = String(installed && profile.Python === 'Available' && defaultSearch);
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
      const configState = profile.Configured ? 'MCP connected' + (profile.DefaultSearch ? ' · default' : '') : (profile.OpenCode || 'OpenCode missing');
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
  $('[data-integration="opencode"]').dataset.ready = String(detected);
  $('[data-integration="opencode-undo"]').dataset.ready = String(Boolean(profile?.Configured));
  updateRagIntegrationButtons();
  syncActionButtons();
}
function selectedContextProfile() {
  return openCodeProfiles.find(profile => profile.Id === $('#context-profile').value);
}
function contextProfileCanUpdate(profile) {
  return contextProfileReport?.id === profile.Id ? contextProfileReport.status === 'ready' : Boolean(profile.Configured);
}
function updateContextProfileNote() {
  const profile = selectedContextProfile();
  const report = profile && contextProfileReport?.id === profile.Id ? contextProfileReport : null;
  let tone = 'neutral', label = 'llama.cpp only';
  let note = 'Saving changes the llama.cpp setting and leaves OpenCode profiles as they are.';
  if (profile) {
    const ready = contextProfileCanUpdate(profile);
    tone = ready ? 'ok' : 'error';
    label = ready ? 'Model library connected' : report && report.status !== 'not-connected' ? 'Profile needs attention' : 'Model library not connected';
    note = report?.message || (ready
      ? 'Saving also updates model discovery for this profile.'
      : profile.OpenCode === 'Not detected'
        ? 'OpenCode was not detected for this profile. Open or install it in that environment, then refresh profiles.'
        : 'Open model library setup, select this profile, and click Connect model library. You can save for llama.cpp only in the meantime.');
  } else if (openCodeProfilesError) {
    label = 'Profile check unavailable';
    note = 'Could not load OpenCode profiles. Refresh profiles, or save the llama.cpp setting by itself.';
  } else if (!openCodeProfiles.length) {
    label = 'No profiles detected';
    note = 'Open OpenCode on the machine or in WSL, then refresh profiles. You can still save the llama.cpp setting.';
  }
  setReadiness('context-profile-status', tone, label);
  $('#context-profile-note').textContent = note;
  if (window.currentStatus) renderContextStatus(window.currentStatus);
  syncActionButtons();
}
function renderContextProfiles() {
  const select = $('#context-profile');
  const previous = select.value;
  select.replaceChildren(new Option('llama.cpp only', ''));
  for (const profile of openCodeProfiles) {
    select.add(new Option(profile.Label + (profile.Configured ? '' : ' · model library not connected'), profile.Id));
  }
  if (openCodeProfiles.some(profile => profile.Id === previous)) select.value = previous;
  resetContextProfileCheck();
}
function resetContextProfileCheck() {
  contextProfileReport = null;
  $('#context-profile-details').hidden = true;
  updateContextProfileNote();
}
$('#context-profile').onchange = resetContextProfileCheck;
$('#context-profile-refresh').onclick = () => loadOpenCodeProfiles(true);
$('#context-profile-setup').onclick = () => {
  const profile = selectedContextProfile();
  if (profile) {
    $('#target').value = profile.Id;
    updateOpenCodeProfileReadiness();
  }
};
$('#context-profile-check').onclick = async () => {
  const profile = selectedContextProfile();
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
    if (selectedContextProfile()?.Id !== profile.Id) return;
    if (data.error) throw new Error(data.error);
    contextProfileReport = {...data, id:profile.Id};
    $('#context-profile-check-message').textContent = data.message;
    const facts = ['Profile: ' + data.profile, 'OpenCode detection: ' + data.opencode,
      'Config directory: ' + (data.config_root || 'Not detected')];
    if (Number.isInteger(data.fallback)) facts.push('Saved fallback: ' + data.fallback.toLocaleString() + ' tokens per request');
    $('#context-profile-check-facts').textContent = facts.join('\n');
  } catch (error) {
    if (selectedContextProfile()?.Id === profile.Id) $('#context-profile-check-message').textContent = error.message || 'Could not check the profile.';
  } finally {
    contextProfileCheckPending = false;
    updateContextProfileNote();
  }
};
async function loadOpenCodeProfiles(force = false) {
  const select = $('#target');
  $('#opencode-profile-readiness').textContent = 'Checking Windows, macOS, Linux, and WSL OpenCode profiles…';
  select.disabled = true;
  try {
    const data = await get('/api/opencode/profiles' + (force ? '?refresh=1' : ''));
    openCodeProfilesError = data.error || '';
    openCodeProfiles = Array.isArray(data.profiles) ? data.profiles : [];
    const previous = select.value;
    select.replaceChildren();
    for (const profile of openCodeProfiles) {
      select.add(new Option(profile.Label + ' · ' + (profile.OpenCode || 'OpenCode profile') +
        (profile.Configured ? ' · llama.cpp connected' : ''), profile.Id));
    }
    if (openCodeProfiles.some(profile => profile.Id === previous)) select.value = previous;
    select.disabled = !openCodeProfiles.length;
  } catch {
    openCodeProfilesError = 'Could not check OpenCode profiles. Use Refresh profiles to try again.';
    openCodeProfiles = [];
  } finally {
    updateOpenCodeProfileReadiness();
    renderContextProfiles();
  }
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
$('#profile').onchange = backendSelectionChanged;
$('#mode').onchange = backendSelectionChanged;
$('#model').addEventListener('input', emphasizeModelStep);
document.addEventListener('click', event => {
  if (event.target.closest('[data-example-model]')) emphasizeModelStep();
});
let diagnosticOperation = null;
function operation(result) {
  const blocked = result.status === 'blocked';
  const warning = result.status === 'warning';
  busy = Boolean(result.running);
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
  if (!result.running && result.success !== null && diagnosticOperation !== result.started &&
      /Installing Web Search|Repairing Web Search|Connecting Web Search|Configuring opencode|Connecting Local RAG|Disconnecting Local RAG|Removing Web Search|Removing Local RAG|Undoing /.test(result.name || '')) {
    diagnosticOperation = result.started;
    if (/Web Search|default search preference/i.test(result.name || '')) loadSearchProfiles(true);
    else if (result.name === 'Removing Local RAG') {
      loadRagState(true);
      loadRagProfiles(true);
    } else if (/Local RAG/.test(result.name || '')) {
      const selected=ragProfiles.find(item=>item.Id===$('#rag-target').value);
      $('#rag-action-feedback').textContent=result.success===true
        ? (result.name.includes('Disconnecting')?'Local RAG entry removed from ':'Local RAG entry saved for ')+(selected?.Label||'the selected profile')+'. Restart OpenCode to apply the change.'
        : 'Local RAG connection did not complete. Review Live activity for details.';
      loadRagProfiles(true);
    } else loadOpenCodeProfiles();
    if (activeWorkspace === 'opencode') scanDiagnostics();
  }
  finishContextSave(result);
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
    const [state, currentOperation, modelList, examples, rag] = await Promise.all([
      get('/api/status'), get('/api/operation'),
      shouldLoadModels ? get('/api/models') : null,
      suggestionsLoaded ? null : get('/api/suggestions'),
      shouldLoadRag ? get('/api/rag/state') : null
    ]);
    status(state);
    if (modelList) { models(modelList.items || []); lastModelRefresh = Date.now(); }
    if (rag) { renderRagState(rag); lastRagRefresh = Date.now(); }
    if (examples) { suggestions(examples.items || []); suggestionsLoaded = true; }
    operation(currentOperation);
  } catch {
    $('#operation').textContent = 'Dashboard status unavailable. Retrying…';
    $('#activity-led').className = 'activity-led failed';
  } finally {
    refreshing = false;
  }
}
function announceActionError(message){actionNotice=message;actionNoticeUntil=Date.now()+15000;let e=$('#operation');e.className='op failed';e.textContent=message;$('#activity-led').className='activity-led failed'}
async function action(name, data = {}, contextSkipped = '') {
  if (busy || actionPending) return;
  actionPending = true;
  expectedOperation = null;
  actionNotice = '';
  syncActionButtons();
  const labels = {
    'chat-tool':'Saving Llama Chat tool settings',
    'check-cuda':'Checking CUDA and Docker', install:'Installing server image', model:'Preparing model',
    start:'Starting llama.cpp', stop:'Stopping llama.cpp', restart:'Restarting llama.cpp',
    context:'Saving context window', 'context-apply':'Saving context and restarting llama.cpp',
    'web-search-install':'Installing Web Search', 'web-search-repair':'Repairing Web Search',
    'web-search-undo':'Undoing Web Search', 'web-search-default-on':'Setting SearXNG as default search',
    'web-search-default-off':'Clearing default search preference', 'opencode-undo':'Undoing model library',
    'rag-undo':'Disconnecting Local RAG', opencode:'Connecting OpenCode', rag:'Connecting Local RAG',
    'rag-setup':'Building or updating the Local RAG Docker image', 'rag-scan':'Scanning source folders',
    'rag-preview':'Previewing document chunks', 'rag-ingest':'Building or updating the RAG index',
    'rag-rebuild':'Rebuilding the RAG index', 'rag-search':'Searching the RAG index', 'rag-stats':'Reading index statistics',
    'searxng-start':'Starting SearXNG', 'searxng-stop':'Stopping SearXNG', 'searxng-restart':'Restarting SearXNG',
    uninstall:'Removing server image', 'clear-cache':'Removing downloads', 'delete-model':'Deleting model file',
    'delete-download':'Deleting model download', 'remove-rag':'Removing Local RAG',
    'remove-search':'Removing Web Search', reset:'Uninstalling project resources'
  };
  $('#operation').className = 'op running';
  $('#operation').textContent = 'Sending request: ' + (labels[name] || name);
  $('#activity-led').className = 'activity-led running';
  try {
    const result = await post('/api/action', {...data, action:name});
    if (result.error) {
      actionPending = false;
      await refresh(true);
      announceActionError(result.error);
      if (name.startsWith('web-search-')) {
        focusPanel('#web-search-panel');
        loadSearchProfiles(true);
      } else if (name === 'rag-undo') {
        focusPanel('#rag-panel');
        $('#rag-action-feedback').textContent=result.error;
        loadRagProfiles(true);
      } else if (name.startsWith('rag-')) {
        focusPanel('#rag-panel');
        loadRagState(true);
      } else if (name === 'rag') {
        focusPanel('#rag-panel');
        $('#rag-action-feedback').textContent=result.error;
        loadRagProfiles(true);
      } else if (name === 'model') {
        $('#model-feedback').textContent = result.error;
        focusPanel(result.error.includes('Step 1') ? '#backend-panel' : '#model-panel');
      } else if (['start', 'restart'].includes(name)) {
        if (result.error.includes('Step 1')) focusPanel('#backend-panel');
        else if (result.error.includes('Step 2')) focusPanel('#model-panel');
      }
      return;
    }
    if (!Number.isFinite(result.started)) throw new Error('Missing operation acknowledgement');
    expectedOperation = result.started;
    if (name === 'model' && window.currentStatus?.router_mode) modelChoicePending = false;
    if (name === 'context' || name === 'context-apply') {
      contextSave = {started:result.started, tokens:Number(data.context), applied:name === 'context-apply', skipped:contextSkipped};
    }
    await refresh(true);
  } catch {
    actionPending = false;
    expectedOperation = null;
    announceActionError('Could not confirm the action with the manager. Check Activity before trying again.');
  } finally {
    syncActionButtons();
  }
}
$$('[data-action]').forEach(b=>b.onclick=()=>{const name=b.dataset.action;if(name==='uninstall'&&!confirm('Remove the llama.cpp container and project images? Your .env file and all downloaded and manual model files will be kept.'))return;if(name==='start'&&window.currentStatus?.service_running){announceActionError('The service is already running. Use Stop or Restart instead.');return}if(['start','restart'].includes(name)){if(!window.currentStatus?.image_installed||backendChoicePending){focusPanel('#backend-panel');return}if(!window.currentStatus?.model&&!window.currentStatus?.router_mode){focusPanel('#model-panel');return}}action(name)});
$('#model-form').onsubmit=e=>{e.preventDefault();if(!window.currentStatus?.image_installed||backendChoicePending){$('#model-feedback').textContent='Nothing was downloaded. Complete Step 1 above by installing the selected server image, then return here.';focusPanel('#backend-panel');return}let model=$('#model').value.trim();if(!model){$('#model-feedback').textContent='Choose an example or enter a Hugging Face model repository first.';focusPanel('#model-panel');$('#model').focus();return}action('model',{model})};
$('#image-form').onsubmit=e=>{e.preventDefault();action('install',{profile:$('#profile').value,mode:$('#mode').value,allow_unverified:$('#install-allow-unverified').checked})};
$('#profile').onchange=backendSelectionChanged;$('#mode').onchange=backendSelectionChanged;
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
  const profile = selectedContextProfile();
  const canUpdate = profile && contextProfileCanUpdate(profile);
  action(window.currentStatus?.service_running ? 'context-apply' : 'context', {
    context, context_profile:canUpdate ? profile.Id : ''
  }, profile && !canUpdate ? profile.Label : '');
};
const cleanupReviews = {
  'delete-model': {title:'Delete this model file?', phrase:'DELETE MODEL', button:'Delete model file'},
  'delete-download': {title:'Delete this model download?', phrase:'DELETE DOWNLOAD', button:'Delete download'},
  'clear-cache': {title:'Remove downloaded models?', phrase:'DELETE DOWNLOADS', button:'Remove downloaded models',
    detail:'Removes tool-managed model downloads and cached files. Your manually added models stay.'},
  'remove-rag': {title:'Remove Local RAG?', phrase:'REMOVE RAG', button:'Remove Local RAG',
    detail:'Disconnects managed Local RAG entries from OpenCode and removes RAG containers, images, settings and generated index data. Your source documents, models and Web Search stay.'},
  'remove-search': {title:'Remove Web Search?', phrase:'REMOVE SEARCH', button:'Remove Web Search',
    detail:'Disconnects managed Web Search entries from OpenCode and removes SearXNG, its local settings and data. Local RAG and llama.cpp stay.'},
  uninstall: {title:'Remove the llama.cpp server?', phrase:'REMOVE SERVER', button:'Remove server',
    detail:'Removes the llama.cpp container and project server images. Your models, settings, Local RAG and Web Search stay.'},
  reset: {title:'Uninstall everything?', phrase:'UNINSTALL ALL', button:'Uninstall everything',
    detail:'Removes project services, generated data, downloaded models, settings and managed OpenCode connections. Also removes Python if this project recorded installing it for RAG. Source files and Git history stay. Manually added models stay unless you select the option below.'}
};
const cleanupDialog = $('#cleanup-dialog');
function cleanupPhrase() {
  return cleanupRequest?.name === 'reset' && $('#remove-models').checked
    ? 'UNINSTALL ALL MODELS' : cleanupReviews[cleanupRequest?.name]?.phrase;
}
function openCleanupReview(name, data = {}) {
  const review = cleanupReviews[name];
  if (!review || busy || actionPending) return;
  cleanupRequest = {name, data};
  $('#cleanup-dialog-title').textContent = review.title;
  $('#cleanup-dialog-description').textContent = name === 'delete-model'
    ? `Permanently deletes ${data.name} from ${data.category}. If this file is part of a split model, its remaining files may no longer load.`
    : name === 'delete-download'
      ? `Deletes all cached files and variants in ${data.name} under ${data.category}. Other model downloads stay.`
      : review.detail;
  $('#cleanup-confirm').textContent = review.button;
  $('#cleanup-manual-option').hidden = name !== 'reset';
  $('#remove-models').checked = false;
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
$('#remove-models').onchange = () => {
  $('#cleanup-phrase').value = '';
  $('#cleanup-phrase-label').textContent = cleanupPhrase();
  syncActionButtons();
};
$('#cleanup-dialog-form').onsubmit = event => {
  event.preventDefault();
  const confirm = $('#cleanup-phrase').value.trim();
  if (!cleanupRequest || busy || actionPending || confirm !== cleanupPhrase()) return;
  const {name, data} = cleanupRequest;
  const removeModels = name === 'reset' && $('#remove-models').checked;
  cleanupDialog.close();
  action(name, {...data, confirm, ...(name === 'reset' ? {remove_models:removeModels} : {})});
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
$$('[data-integration]').forEach(b=>b.onclick=()=>{
  const integration=b.dataset.integration;
  const target=integration.startsWith('web-search-')?$('#search-target').value.trim():integration.startsWith('rag')?$('#rag-target').value.trim():$('#target').value.trim();
  const profile=ragProfiles.find(item=>item.Id===target);
  if(integration==='rag')$('#rag-action-feedback').textContent='Connecting Local RAG to '+(profile?.Label||'the selected OpenCode profile')+'...';
  if(integration==='rag-undo')$('#rag-action-feedback').textContent='Disconnecting Local RAG from '+(profile?.Label||'the selected OpenCode profile')+'...';
  action(integration,{target});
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
    renderRagState(result.state);lastRagRefresh=Date.now();
  }catch(error){feedback.textContent='Could not save the folder list. Check the paths and try again.'}
  finally{ragSettingsSaving=false;syncActionButtons()}
}
$$('[data-rag-action]').forEach(button=>button.onclick=()=>{
  const op=button.dataset.ragAction;
  if(op==='save-sources'){saveRagSources();return}
  if(op==='setup'){action('rag-setup',{mode:$('#rag-compute').value});return}
  if(op==='rebuild'){
    if(prompt('Type REBUILD to confirm replacing the current index:')!=='REBUILD')return;
    action('rag-rebuild',{confirm:'REBUILD'});return;
  }
  if(op==='search'){
    const query=$('#rag-query').value.trim(),top_k=Number($('#rag-top-k').value);
    if(!query){$('#rag-search-feedback').textContent='Enter a search phrase first.';$('#rag-query').focus();return}
    if(!Number.isInteger(top_k)||top_k<1||top_k>50){$('#rag-search-feedback').textContent='Choose between 1 and 50 results.';return}
    $('#rag-search-feedback').textContent='Search is running. Progress and results appear in Live activity.';
    action('rag-search',{query,top_k});return;
  }
  action('rag-'+op);
});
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
    $('#rag-sources').value=sources.join('; ');
    $('#rag-source-feedback').textContent='Folder added. Choose more folders or save the list.';
  }catch(error){$('#rag-source-feedback').textContent='Could not open the system folder picker. You can enter an absolute path instead.'}
  finally{ragSettingsSaving=false;syncActionButtons()}
};
$('#search-target').onchange=()=>{updateSearchProfileReadiness();if(window.currentStatus)status(window.currentStatus)};$('#refresh-search-profiles').onclick=()=>loadSearchProfiles(true);$('#target').onchange=updateOpenCodeProfileReadiness;$('#refresh-opencode-profiles').onclick=()=>loadOpenCodeProfiles(true);$('#rag-target').onchange=()=>{$('#rag-action-feedback').textContent='';updateRagIntegrationButtons()};$('#refresh-rag-profiles').onclick=()=>loadRagProfiles(true);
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
    statusLine.textContent = data.profiles.length ? 'Profile files scanned. Run live checks to verify connectivity.' : 'No OpenCode profiles were found.';
    if (data.warning) statusLine.textContent += ' ' + data.warning;
  } catch (error) {
    statusLine.textContent = error.message;
  } finally { button.dataset.scanning = 'no'; }
}
$('#refresh-diagnostics').onclick = () => scanDiagnostics(true);
if (activeWorkspace === 'opencode') setTimeout(() => scanDiagnostics(), 0);
watchActivity();
refresh(true);loadSearchProfiles();loadOpenCodeProfiles();loadRagProfiles();setInterval(()=>refresh(false),4000);
