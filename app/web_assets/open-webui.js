(() => {
  const form = document.querySelector('#open-webui-form');
  if (!form) return;
  const search = form.querySelector('#open-webui-search');
  const voice = form.querySelector('#open-webui-voice');
  const start = form.querySelector('#open-webui-start');
  const stop = form.querySelector('#open-webui-stop');
  const launch = form.querySelector('#open-webui-launch');
  const status = document.querySelector('#open-webui-status');
  let busy = false;
  let loaded = false;

  async function request(url, options) {
    const response = await fetch(url, {cache: 'no-store', ...options});
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Could not reach the manager.');
    return data;
  }

  async function refresh({settings = false} = {}) {
    const state = await request('/api/open-webui');
    if (settings || !loaded) {
      search.checked = state.search;
      voice.checked = state.voice;
    }
    loaded = true;
    start.textContent = state.running ? 'Apply settings and start' : 'Set up and start Open WebUI';
    stop.classList.toggle('hidden', !state.running);
    launch.classList.toggle('hidden', !state.url);
    if (state.url) launch.href = state.url;
    else launch.removeAttribute('href');
    status.textContent = state.ready ? 'Ready. Open Open WebUI to chat.' :
      state.running ? 'Open WebUI is starting. Check the activity log for details.' : 'Open WebUI is stopped.';
  }

  async function manage(action) {
    if (busy) return;
    busy = true;
    start.disabled = stop.disabled = search.disabled = voice.disabled = true;
    status.textContent = action.endsWith('stop') ? 'Stopping Open WebUI…' : 'Preparing Open WebUI…';
    try {
      const needsVoice = action === 'open-webui-start' && voice.checked;
      if (needsVoice && !await reviewVoiceDownloads()) {
        await refresh();
        return;
      }
      const {started} = await request('/api/action', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({action, search: search.checked, voice: voice.checked, downloads_approved: needsVoice}),
      });
      while (true) {
        await new Promise(resolve => setTimeout(resolve, 1500));
        const operation = await request('/api/operation');
        if (operation.started !== started || !operation.running) {
          await refresh({settings: operation.success === true});
          if (operation.started === started && !operation.success) {
            throw Error(operation.latest || 'Open WebUI setup failed.');
          }
          break;
        }
        status.textContent = operation.latest || 'Preparing Open WebUI…';
      }
    } catch (error) {
      status.textContent = error.message;
    } finally {
      busy = false;
      start.disabled = stop.disabled = search.disabled = voice.disabled = false;
    }
  }

  async function onOpen() {
    if (location.hash !== '#open-webui-panel' || busy) return;
    try { await refresh(); }
    catch (error) { status.textContent = error.message; }
  }

  form.addEventListener('submit', event => { event.preventDefault(); manage('open-webui-start'); });
  stop.addEventListener('click', () => manage('open-webui-stop'));
  window.addEventListener('hashchange', onOpen);
  onOpen();
})();
