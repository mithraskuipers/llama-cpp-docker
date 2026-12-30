(() => {
  const $ = (s) => document.querySelector(s);
  const status = $('#voice-status'), transcript = $('#voice-transcript');
  const enable = $('#voice-enable'), start = $('#voice-start'), stop = $('#voice-stop');
  const disable = $('#voice-disable');
  const provider = $('#voice-provider');
  const search = $('#voice-search'), rag = $('#voice-rag');
  let evidence = '';
  let voiceState, changingServices = false;
  if (!status || !transcript) return;
  let stream, context, analyser, recorder, active = false, speaking = false;
  let audio = null, controller = null, messages = [], busy = false, speechStarted = 0, quietAt = 0;
  const language = () => $('#voice-language').value;
  async function refresh() {
    try { const r = await fetch('/api/voice/status'); const v = await r.json();
      voiceState = v;
      provider.value = v.preference;
      updateEnable();
      disable.hidden = !v.enabled;
      start.disabled = !v.ready || active;
      if (!active) status.textContent = v.ready ? `Ready. Spoken replies use ${v.provider === 'piper' ? 'Piper' : 'Fish Speech'}.` :
        v.enabled ? 'The speech services are not ready. Start or retry them here.' : 'Voice services are optional and off by default.';
    } catch { status.textContent = 'Could not read voice service status.'; }
  }
  function updateEnable() {
    const changed = Boolean(voiceState?.enabled && provider.value !== voiceState.preference);
    enable.disabled = changingServices || (voiceState?.ready && !changed);
    enable.textContent = changed ? 'Apply speech provider' : voiceState?.ready ? 'Voice services enabled' :
      voiceState?.enabled ? 'Start or retry voice services' : 'Enable voice services';
  }
  provider.onchange = updateEnable;
  enable.onclick = async () => {
    if (active) stop.click();
    changingServices = provider.disabled = disable.disabled = start.disabled = true;
    updateEnable();
    status.textContent = 'Preparing voice services. First setup downloads the speech models.';
    try {
      const response = await fetch('/api/voice/enable', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({provider: provider.value}),
      });
      const setup = await response.json();
      if (!response.ok) throw Error(setup.error || 'Could not enable voice services.');
      while (true) {
        await new Promise(resolve => setTimeout(resolve, 1500));
        const reply = await fetch('/api/operation', {cache: 'no-store'});
        if (!reply.ok) throw Error('Could not read setup progress. See the activity log.');
        const operation = await reply.json();
        if (operation.started !== setup.started) {
          await refresh();
          break;
        }
        if (!operation.running) {
          await refresh();
          if (!operation.success) throw Error(operation.latest || 'Voice setup failed.');
          break;
        }
        status.textContent = operation.latest || 'Preparing voice services…';
      }
    } catch (error) {
      status.textContent = error.message;
    } finally {
      changingServices = provider.disabled = disable.disabled = false;
      start.disabled = !voiceState?.ready || active;
      updateEnable();
    }
  };
  disable.onclick = async () => {
    if (active) stop.click(); disable.disabled=true; status.textContent='Stopping voice services…';
    try { const r=await fetch('/api/voice/disable',{method:'POST'}),d=await r.json(); if(!r.ok)throw Error(d.error||'Could not disable voice services.');
      const timer=setInterval(async()=>{try{const op=await(await fetch('/api/operation')).json();if(!op.running){clearInterval(timer);disable.disabled=false;await refresh();}}catch{}},1200);
    } catch(e) { status.textContent=e.message; disable.disabled=false; }
  };
  start.onclick = async () => {
    start.disabled = true;
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw Error('Open the dashboard on localhost or HTTPS.');
      stream = await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}});
      context = new AudioContext(); analyser = context.createAnalyser(); analyser.fftSize = 512;
      context.createMediaStreamSource(stream).connect(analyser); active = true; start.disabled = true; stop.disabled = false;
      status.textContent = 'Listening. Microphone is active; use Stop session to end.'; listenLoop();
    } catch (e) {
      stream?.getTracks().forEach(track => track.stop());
      context?.close();
      start.disabled = false;
      status.textContent = `Microphone unavailable: ${e.message}`;
    }
  };
  stop.onclick = () => { active = false; if (recorder?.state === 'recording') recorder.stop(); stream?.getTracks().forEach(t=>t.stop()); context?.close(); audio?.pause(); controller?.abort(); start.disabled = false; stop.disabled = true; status.textContent = 'Voice session stopped; microphone released.'; };
  function listenLoop() {
    const session = stream;
    const data = new Uint8Array(analyser.fftSize);
    const tick = () => {
      if (!active || stream !== session) return;
      analyser.getByteTimeDomainData(data); let sum = 0;
      for (const x of data) { const n=(x-128)/128; sum += n*n; }
      const level = Math.sqrt(sum/data.length), now=Date.now();
      if (level > 0.026) {
        quietAt = 0;
        if (!recorder || recorder.state === 'inactive') {
          if (speaking) { audio?.pause(); controller?.abort(); speaking=false; }
          const chunks = [];
          const recording = new MediaRecorder(stream);
          recorder = recording;
          recording.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
          recording.onstop = () => {
            if (active && stream === session && chunks.length && Date.now() - now >= 250) {
              processUtterance(new Blob(chunks, {type: recording.mimeType || 'audio/webm'}));
            }
          };
          recorder.start(250); speechStarted=now; status.textContent='Listening to your utterance…';
        }
      } else if (recorder?.state === 'recording') {
        if (!quietAt) quietAt=now;
        if (now-quietAt>=850) { recorder.stop(); quietAt=0; }
      }
      if (recorder?.state === 'recording' && now-speechStarted > 30000) recorder.stop();
      requestAnimationFrame(tick);
    }; tick();
  }
  async function processUtterance(blob) {
    if (!active || busy) return;
    busy = true;
    const turn = new AbortController();
    controller = turn;
    try {
      status.textContent = 'Transcribing locally.';
      const form = new FormData();
      form.append('file', blob, blob.type.includes('mp4') ? 'speech.mp4' : 'speech.webm');
      form.append('model', voiceState?.stt_model || 'Systran/faster-whisper-small');
      if (language() !== 'auto') form.append('language', language());
      const transcription = await fetch('/api/voice/transcribe', {method: 'POST', body: form, signal: turn.signal});
      const result = await transcription.json();
      if (!transcription.ok) throw Error(result.error || 'Transcription failed.');
      const text = (result.text || '').trim();
      if (!text || turn.signal.aborted) return;
      addMessage('You', text);
      const next = [...messages.slice(-18), {role: 'user', content: text}];
      status.textContent = search.checked || rag.checked ? 'Looking up sources…' : 'Thinking with the selected llama.cpp model.';
      const response = await fetch('/api/voice/chat', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, signal: turn.signal,
        body: JSON.stringify({messages: next, search: search.checked, rag: rag.checked, evidence}),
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

      busy = false;
      speaking = true;
      status.textContent = 'Preparing spoken reply. You can interrupt by talking.';
      const speech = await fetch('/api/voice/speak', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, signal: turn.signal,
        body: JSON.stringify({text: reply.text.slice(0, 12000), language: language()}),
      });
      if (!speech.ok) throw Error((await speech.json()).error || 'Speech synthesis failed.');
      const audioBlob = await speech.blob();
      if (turn.signal.aborted) return;
      const url = URL.createObjectURL(audioBlob);
      audio = new Audio(url);
      turn.signal.addEventListener('abort', () => URL.revokeObjectURL(url), {once: true});
      audio.onended = () => {
        URL.revokeObjectURL(url);
        if (controller !== turn) return;
        speaking = false;
        if (active) status.textContent = 'Listening. Microphone remains active.';
      };
      status.textContent = 'Speaking. You can interrupt by talking.';
      try { await audio.play(); } catch (error) { URL.revokeObjectURL(url); throw error; }
    } catch (error) {
      if (controller === turn && !turn.signal.aborted) {
        status.textContent = error.message;
        speaking = false;
      }
    } finally {
      if (controller === turn) busy = false;
    }
  }

  function addMessage(role, text) {
    const paragraph = document.createElement('p'), label = document.createElement('strong');
    label.textContent = role + ': ';
    paragraph.append(label, text);
    transcript.append(paragraph);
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
  document.addEventListener('voice-services-changing', () => { if (active) stop.click(); });
  window.addEventListener('hashchange', () => {
    if (location.hash === '#voice-panel' && !changingServices) refresh();
  });
  refresh();
})();
