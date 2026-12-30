(() => {
  const $ = (s) => document.querySelector(s);
  const status = $('#voice-status'), transcript = $('#voice-transcript');
  const enable = $('#voice-enable'), start = $('#voice-start'), stop = $('#voice-stop');
  const disable = $('#voice-disable');
  if (!status || !transcript) return;
  let stream, context, analyser, recorder, chunks = [], active = false, speaking = false;
  let audio = null, controller = null, messages = [], busy = false, speechStarted = 0, quietAt = 0;
  const language = () => $('#voice-language').value;
  async function refresh() {
    try { const r = await fetch('/api/voice/status'); const v = await r.json();
      enable.disabled = v.enabled; enable.textContent = v.enabled ? 'Voice services enabled' : 'Enable voice services';
      disable.hidden = !v.enabled;
      start.disabled = !v.enabled || active; if (!active) status.textContent = v.enabled ? 'Ready. Start a session to enable the microphone.' : 'Voice services are optional and off by default.';
    } catch { status.textContent = 'Could not read voice service status.'; }
  }
  enable.onclick = async () => {
    enable.disabled = true;
    status.textContent = 'Preparing voice services. First setup downloads the speech models.';
    try {
      const response = await fetch('/api/voice/enable', {method: 'POST'});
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
      enable.disabled = false;
    }
  };
  disable.onclick = async () => {
    if (active) stop.click(); disable.disabled=true; status.textContent='Stopping voice services…';
    try { const r=await fetch('/api/voice/disable',{method:'POST'}),d=await r.json(); if(!r.ok)throw Error(d.error||'Could not disable voice services.');
      const timer=setInterval(async()=>{try{const op=await(await fetch('/api/operation')).json();if(!op.running){clearInterval(timer);disable.disabled=false;await refresh();}}catch{}},1200);
    } catch(e) { status.textContent=e.message; disable.disabled=false; }
  };
  start.onclick = async () => {
    try {
      stream = await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}});
      context = new AudioContext(); analyser = context.createAnalyser(); analyser.fftSize = 512;
      context.createMediaStreamSource(stream).connect(analyser); active = true; start.disabled = true; stop.disabled = false;
      status.textContent = 'Listening. Microphone is active; use Stop session to end.'; listenLoop();
    } catch (e) { status.textContent = `Microphone unavailable: ${e.message}`; }
  };
  stop.onclick = () => { active = false; if (recorder?.state === 'recording') recorder.stop(); stream?.getTracks().forEach(t=>t.stop()); context?.close(); audio?.pause(); controller?.abort(); start.disabled = false; stop.disabled = true; status.textContent = 'Voice session stopped; microphone released.'; };
  function listenLoop() {
    const data = new Uint8Array(analyser.frequencyBinCount);
    const tick = () => {
      if (!active) return;
      analyser.getByteTimeDomainData(data); let sum = 0;
      for (const x of data) { const n=(x-128)/128; sum += n*n; }
      const level = Math.sqrt(sum/data.length), now=Date.now();
      if (level > 0.026) {
        quietAt = 0;
        if (!recorder || recorder.state === 'inactive') {
          if (speaking) { audio?.pause(); controller?.abort(); speaking=false; }
          chunks=[]; recorder = new MediaRecorder(stream); recorder.ondataavailable=e=>{if(e.data.size)chunks.push(e.data)};
          recorder.onstop=()=>{if(chunks.length && Date.now()-speechStarted>=250) processUtterance(new Blob(chunks,{type:recorder.mimeType||'audio/webm'}));};
          recorder.start(250); speechStarted=now; status.textContent='Listening to your utterance…';
        }
      } else if (recorder?.state === 'recording') {
        if (!quietAt) quietAt=now;
        if (now-quietAt>=850) { recorder.stop(); quietAt=0; }
        if (now-speechStarted>30000) recorder.stop();
      }
      requestAnimationFrame(tick);
    }; tick();
  }
  async function processUtterance(blob) {
    if (!active || busy) return; busy=true;
    try {
      status.textContent='Transcribing locally…'; const form=new FormData(); form.append('file',blob,'speech.webm'); form.append('language',language()==='auto'?'':language());
      const tr=await fetch('/api/voice/transcribe',{method:'POST',body:form}); const td=await tr.json(); if(!tr.ok) throw Error(td.error||'Transcription failed.');
      const text=(td.text||'').trim(); if(!text) return; transcript.insertAdjacentHTML('beforeend',`<p><b>You:</b> ${escapeText(text)}</p>`);
      messages.push({role:'user',content:text}); status.textContent='Thinking with the selected llama.cpp model…';
      controller=new AbortController(); const cr=await fetch('/api/voice/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({messages}),signal:controller.signal}); const cd=await cr.json(); if(!cr.ok) throw Error(cd.error||'Chat request failed.');
      messages.push({role:'assistant',content:cd.text}); transcript.insertAdjacentHTML('beforeend',`<p><b>Assistant:</b> ${escapeText(cd.text)}</p>`); transcript.scrollTop=transcript.scrollHeight; busy=false;
      status.textContent='Speaking. You can interrupt by talking.'; speaking=true;
      const sr=await fetch('/api/voice/speak',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:cd.text})}); if(!sr.ok){const err=await sr.json();throw Error(err.error||'Speech synthesis failed.');}
      audio=new Audio(URL.createObjectURL(await sr.blob())); audio.onended=()=>{speaking=false;if(active)status.textContent='Listening. Microphone remains active.';}; await audio.play();
    } catch(e) { if(e.name!=='AbortError') status.textContent=e.message; speaking=false; }
    finally {busy=false;}
  }
  function escapeText(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
  refresh();
})();
