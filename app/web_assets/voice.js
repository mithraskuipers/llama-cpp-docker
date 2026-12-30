async function reviewVoiceDownloads(preference) {
  const response = await fetch('/api/voice/status', {cache: 'no-store', signal:AbortSignal.timeout(20000)});
  if (!response.ok) throw Error('Could not check which voice files are already installed.');
  const state = await response.json();
  const mode = preference || state.preference;
  const dialog = document.querySelector('#voice-download-dialog');
  const fish = mode !== 'piper';
  const needsFish = fish && state.fish_download_needed;
  const parts = ['Docker images and the Whisper model may be downloaded if they are missing. Their sizes vary.'];
  if (needsFish) parts.unshift('Fish Speech S2-Pro may download up to 11 GB. Setup checks the exact amount still needed and your free disk space before downloading.');
  else if (fish) parts.unshift('Setup will reuse your existing Fish Speech checkpoint.');
  if (mode === 'auto') parts.push('If Fish Speech fails, setup may download the smaller English and Dutch Piper voices.');
  if (mode === 'piper') parts.push('Setup may download the smaller English and Dutch Piper voices.');
  document.querySelector('#voice-download-plan').textContent = parts.join(' ');
  document.querySelector('#voice-download-terms').hidden = !fish;
  dialog.querySelector('[value="approve"]').textContent = needsFish ? 'Approve download and continue' : 'Continue setup';
  dialog.returnValue = '';
  return new Promise(resolve => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'approve'), {once: true});
    dialog.showModal();
  });
}

function renderVoiceDownload(operation) {
  const section = document.querySelector('#voice-progress');
  const download = operation?.voice_download;
  section.hidden = !download;
  if (!download) return;
  const percent = 100 * download.bytes / download.total;
  document.querySelector('#voice-download-bar').value = percent;
  document.querySelector('#voice-download-label').textContent = `Fish Speech download · ${percent.toFixed(1)}%`;
  document.querySelector('#voice-download-detail').textContent =
    `${(download.bytes / 1e9).toFixed(2)} of ${(download.total / 1e9).toFixed(2)} GB · file ${download.index} of ${download.count} · ${download.file}`;
}

(() => {
  const $ = (s) => document.querySelector(s);
  const status = $('#voice-status'), transcript = $('#voice-transcript');
  const enable = $('#voice-enable'), start = $('#voice-start'), stop = $('#voice-stop');
  const disable = $('#voice-disable');
  const provider = $('#voice-provider');
  const diagnostics = $('#voice-diagnostics'), diagnosticOutput = $('#voice-diagnostic-output');
  const search = $('#voice-search'), rag = $('#voice-rag');
  let evidence = '';
  let voiceState, changingServices = false;
  if (!status || !transcript) return;
  const model = $('#voice-model'), reload = $('#voice-reload'), send = $('#voice-send');
  const interrupt = $('#voice-interrupt'), playback = $('#voice-playback'), progress = $('#voice-turn');
  let stream, context, analyser, recorder, active = false, session = 0, refreshId = 0;
  let controller = null, messages = [], audioURL = '', timer;
  const language = () => $('#voice-language').value;

  function controls() {
    start.disabled = active || changingServices || !voiceState?.ready || !model.value;
    stop.disabled = !active;
    model.disabled = active || !model.options.length;
    reload.disabled = active || changingServices;
    provider.disabled = active || changingServices;
    disable.disabled = changingServices;
    send.hidden = recorder?.state !== 'recording';
    interrupt.hidden = !controller;
    updateEnable();
  }

  function report(message, pending = false, error = false) {
    clearInterval(timer);
    const since = Date.now();
    status.dataset.tone = error ? 'error' : '';
    progress.hidden = !pending;
    status.textContent = message;
    if (pending) timer = setInterval(() => {
      status.textContent = message + ' / ' + Math.floor((Date.now() - since)/1000) + 's';
    }, 1000);
  }

  async function refresh() {
    const id = ++refreshId;
    start.disabled = reload.disabled = true;
    report('Checking voice services and llama.cpp models.', true);
    try {
      const [state, inventory] = await Promise.all(['/api/voice/status', '/api/voice/models'].map(async path => {
        const response = await fetch(path, {cache:'no-store', signal:AbortSignal.timeout(20000)});
        return response.json();
      }));
      if (id !== refreshId || active) return;
      if (state.error) throw Error(state.error);
      voiceState = state;
      provider.value = state.preference;
      disable.hidden = !state.enabled;
      const previous = model.value;
      const items = inventory.models || [];
      model.replaceChildren(...items.map(item => new Option(item.id, item.id)));
      const loaded = items.filter(item => item.loaded);
      if (items.some(item => item.id === previous)) model.value = previous;
      else if (loaded.length === 1) model.value = loaded[0].id;
      else if (items.length > 1) model.prepend(new Option('Choose a model', '', true, true));
      setReadiness('voice-readiness', state.ready ? 'ok' : state.enabled ? 'error' : 'neutral',
        state.ready ? 'Services ready' : state.enabled ? 'Needs attention' : 'Off');
      if (!items.length) throw Error(inventory.error || 'No model found. Add one in Models, then refresh models.');
      report(state.ready ? 'Choose your model and start listening. Replies use ' +
        (state.provider === 'piper' ? 'Piper.' : 'Fish Speech.') :
        state.enabled ? 'Retry voice services below.' : 'Enable voice services below to start.');
    } catch (error) {
      if (id === refreshId) {
        model.replaceChildren();
        report(error.message, false, true);
      }
    } finally {
      if (id === refreshId) controls();
    }
  }
  reload.onclick = refresh;
  model.onchange = () => { messages = []; evidence = ''; controls(); };
  function updateEnable() {
    const changed = Boolean(voiceState?.enabled && provider.value !== voiceState.preference);
    enable.disabled = active || changingServices || (voiceState?.ready && !changed);
    enable.textContent = changed ? 'Apply speech provider' : voiceState?.ready ? 'Voice services enabled' :
      voiceState?.enabled ? 'Start or retry voice services' : 'Enable voice services';
  }
  provider.onchange = updateEnable;
  enable.onclick = async () => {
    ++refreshId;
    report('Checking the download plan.', true);
    changingServices = true;
    controls();
    try {
      if (!await reviewVoiceDownloads(provider.value)) {
        changingServices = false;
        report('Setup cancelled.');
        controls();
        return;
      }
    } catch (error) {
      changingServices = false;
      report(error.message, false, true);
      controls();
      return;
    }
    setReadiness('voice-readiness', 'neutral', 'Setting up');
    updateEnable();
    report('Preparing voice services.', true);
    try {
      const response = await fetch('/api/voice/enable', {
        signal: AbortSignal.timeout(30000),
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({provider: provider.value, downloads_approved: true}),
      });
      const setup = await response.json();
      if (!response.ok) throw Error(setup.error || 'Could not enable voice services.');
      while (true) {
        await new Promise(resolve => setTimeout(resolve, 1500));
        const reply = await fetch('/api/operation', {cache: 'no-store', signal:AbortSignal.timeout(20000)});
        if (!reply.ok) throw Error('Could not read setup progress. See the activity log.');
        const operation = await reply.json();
        renderVoiceDownload(operation);
        if (operation.started !== setup.started) {
          await refresh();
          break;
        }
        if (!operation.running) {
          await refresh();
          if (!operation.success) throw Error(operation.latest || 'Voice setup failed.');
          break;
        }
        clearInterval(timer);
        status.textContent = (operation.latest || 'Preparing voice services') + ' · ' + Math.floor(operation.elapsed || 0) + 's elapsed';
      }
    } catch (error) {
      report(error.message, false, true);
      setReadiness('voice-readiness', 'error', 'Setup failed');
    } finally {
      changingServices = false;
      controls();
    }
  };
  diagnostics.onclick = async () => {
    diagnostics.disabled = true;
    diagnosticOutput.hidden = false;
    diagnosticOutput.textContent = 'Reading container state and recent startup output…';
    try {
      const response = await fetch('/api/voice/diagnostics', {cache: 'no-store', signal:AbortSignal.timeout(20000)});
      const data = await response.json();
      diagnosticOutput.textContent = data.details || data.error || 'No startup details were returned.';
    } catch {
      diagnosticOutput.textContent = 'Could not read the startup details.';
    } finally {
      diagnostics.disabled = false;
    }
  };
  disable.onclick = async () => {
    if (active) stopSession();
    ++refreshId;
    changingServices = true;
    controls();
    report('Stopping voice services.', true);
    try {
      const response = await fetch('/api/voice/disable', {method:'POST', signal:AbortSignal.timeout(20000)});
      const data = await response.json();
      if (!response.ok) throw Error(data.error);
      for (;;) {
        await new Promise(resolve => setTimeout(resolve, 1000));
        const op = await get('/api/operation');
        if (op.started !== data.started || !op.running) {
          await refresh();
          if (op.started === data.started && !op.success) throw Error(op.latest);
          break;
        }
      }
    } catch (error) { report(error.message, false, true); }
    finally { changingServices = false; controls(); }
  };
  function cancelTurn() {
    controller?.abort();
    controller = null;
    playback.pause();
    playback.onended = playback.onerror = playback.onplay = null;
    playback.hidden = true;
    playback.removeAttribute('src');
    if (audioURL) URL.revokeObjectURL(audioURL);
    audioURL = '';
  }
  function stopSession(message = 'Session stopped. Microphone released.', failed = false) {
    ++session;
    active = false;
    stream?.getTracks().forEach(track => track.stop());
    stream = null;
    recorder = null;
    context?.close().catch(() => {});
    context = null;
    cancelTurn();
    controls();
    report(message, false, failed);
  }
  stop.onclick = () => stopSession();
  function resumeListening() {
    cancelTurn();
    stream.getAudioTracks().forEach(track => track.enabled = true);
    controls();
    report('Listening. Pause to send your question.');
  }
  interrupt.onclick = resumeListening;
  send.onclick = () => { if (recorder?.state === 'recording') recorder.stop(); };
  start.onclick = async () => {
    const id = ++session;
    active = true;
    controls();
    report('Waiting for microphone permission.', true);
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw Error('Open the dashboard on localhost or HTTPS.');
      const input = await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}});
      if (id !== session) { input.getTracks().forEach(track => track.stop()); return; }
      stream = input;
      stream.getAudioTracks()[0].onended = () => {
        if (session === id) stopSession('Microphone disconnected. Reconnect and start again.', true);
      };
      context = new AudioContext();
      await context.resume();
      if (id !== session) return;
      analyser = context.createAnalyser();
      analyser.fftSize = 512;
      context.createMediaStreamSource(stream).connect(analyser);
      resumeListening();
      listenLoop(id);
    } catch (e) {
      if (id === session) stopSession('Microphone unavailable. ' + e.message, true);
    }
  };
  function listenLoop(id) {
    const data = new Uint8Array(analyser.fftSize);
    let quietAt = 0, speechStarted = 0;
    function tick() {
      if (session !== id) return;
      requestAnimationFrame(tick);
      if (controller || (recorder && recorder.state !== 'recording')) return;
      analyser.getByteTimeDomainData(data);
      let sum = 0;
      for (const x of data) sum += ((x-128)/128)**2;
      const now = Date.now();
      if (Math.sqrt(sum/data.length) > 0.026) {
        quietAt = 0;
        if (!recorder) {
          const chunks = [];
          try {
            const recording = new MediaRecorder(stream);
            recorder = recording;
            recording.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
            recording.onerror = () => { if (id === session) stopSession('Audio recording failed.', true); };
            recording.onstop = () => {
              if (id !== session) return;
              recorder = null;
              controls();
              if (chunks.length) processUtterance(new Blob(chunks, {type: recording.mimeType || 'audio/webm'}));
              else report('No audio captured. Listening again.');
            };
            recording.start(250);
            speechStarted = now;
            controls();
            report('Recording. Pause or press Send now.', true);
          } catch (error) { stopSession('Recording failed. ' + error.message, true); return; }
        }
      } else if (recorder && !quietAt) quietAt = now;
      if (recorder && ((quietAt && now-quietAt >= 850) || now-speechStarted >= 30000)) recorder.stop();
    }
    tick();
  }
  async function processUtterance(blob) {
    if (!active || controller) return;
    stream.getAudioTracks().forEach(track => track.enabled = false);
    const turn = new AbortController();
    controller = turn;
    controls();
    let phase = 'Transcription';
    try {
      report('Transcribing locally.', true);
      const form = new FormData();
      form.append('file', blob, blob.type.includes('mp4') ? 'speech.mp4' : 'speech.webm');
      form.append('model', voiceState?.stt_model || 'Systran/faster-whisper-small');
      if (language() !== 'auto') form.append('language', language());
      const transcription = await fetch('/api/voice/transcribe', {method: 'POST', body: form, signal: turn.signal});
      const result = await transcription.json();
      if (!transcription.ok) throw Error(result.error || 'Transcription failed.');
      const text = (result.text || '').trim();
      if (turn.signal.aborted) return;
      if (!text) { resumeListening(); return; }
      addMessage('You', text);
      const next = [...messages.slice(-18), {role: 'user', content: text}];
      status.textContent = search.checked || rag.checked ? 'Looking up sources…' : 'Thinking with the selected llama.cpp model.';
      const response = await fetch('/api/voice/chat', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, signal: turn.signal,
        body: JSON.stringify({model: model.value, messages: next, search: search.checked, rag: rag.checked, evidence}),
      });
      const reply = await response.json();
      if (!response.ok) throw Error(reply.error || 'Chat request failed.');
      if (turn.signal.aborted) return;
      search.checked = false;
      rag.checked = false;
      evidence = reply.evidence || '';
      messages = [...next, {role: 'assistant', content: reply.text.slice(0, 16000)}];
      addMessage('Assistant', reply.text);
      showSources(reply.sources);
      transcript.scrollTop = transcript.scrollHeight;

      phase = 'Spoken reply';
      report('Generating speech.', true);
      const speech = await fetch('/api/voice/speak', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, signal: turn.signal,
        body: JSON.stringify({text: reply.text.slice(0, 12000), language: language()}),
      });
      if (!speech.ok) throw Error((await speech.json()).error || 'Speech synthesis failed.');
      const audioBlob = await speech.blob();
      if (turn.signal.aborted) return;
      if (!audioBlob.size) throw Error('The speech service returned no audio.');
      audioURL = URL.createObjectURL(audioBlob);
      playback.src = audioURL;
      playback.hidden = false;
      playback.onended = () => { if (controller === turn) resumeListening(); };
      playback.onplay = () => report('Speaking. Press Interrupt reply to ask another question.');
      playback.onerror = () => {
        if (controller === turn) stopSession('Could not decode the spoken reply. Check voice service details.', true);
      };
      try { await playback.play(); }
      catch (error) {
        if (error.name !== 'NotAllowedError') throw error;
        if (controller === turn) report('Your browser blocked autoplay. Press Play below to hear the answer.');
      }
    } catch (error) {
      if (controller === turn && !turn.signal.aborted) {
        const message = phase + ' failed. ' + error.message;
        addMessage('Error', message);
        stopSession(message, true);
      }
    }
  }

  function addMessage(role, text) {
    const paragraph = document.createElement('p'), label = document.createElement('strong');
    label.textContent = role + ': ';
    paragraph.append(label, text);
    transcript.append(paragraph);
    transcript.scrollTop = transcript.scrollHeight;
  }

  function showSources(sources) {
    const list = document.createElement('ul');
    for (const source of sources?.web || []) {
      let url;
      try { url = new URL(source); } catch { continue; }
      if (!['http:', 'https:'].includes(url.protocol)) continue;
      const entry = document.createElement('li'), link = document.createElement('a');
      link.href = url.href;
      link.textContent = source;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      entry.append(link);
      list.append(entry);
    }
    for (const path of sources?.documents || []) {
      const entry = document.createElement('li');
      entry.textContent = path;
      list.append(entry);
    }
    if (!list.childElementCount) return;
    const label = document.createElement('strong');
    label.textContent = 'Sources';
    transcript.append(label, list);
  }
  document.addEventListener('voice-services-changing', () => { if (active) stopSession(); });
  window.addEventListener('pagehide', () => { if (active) stopSession(); });
  document.addEventListener('workspace-change', event => {
    if (event.detail !== 'voice') {
      if (active) stopSession();
    } else if (!changingServices) refresh();
  });
  if (activeWorkspace === 'voice') refresh();
})();
