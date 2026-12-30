"""Run the assembled dashboard against deterministic browser media and service fixtures."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from web_dashboard import PAGE

BROWSER = (os.environ.get("CHROME_BIN") or shutil.which("chromium") or shutil.which("google-chrome")
           or shutil.which("chrome", path=r"C:\Program Files\Google\Chrome\Application"))

FIXTURE = r"""
window.onerror = message => document.title = 'ERROR ' + message;
window.onunhandledrejection = e => document.title = 'ERROR ' + e.reason;
let calls = [], tracks = [], job = {running:false}, rejectChat = false, loud = true, permissionDelay = 0;
window.fetch = async (path, options={}) => {
  calls.push(path);
  if (path.startsWith('/api/logs')) return new Promise(()=>{});
  if (path === '/api/voice/status') return Response.json({ready:true, enabled:true, preference:'auto'});
  if (path === '/api/voice/models') return Response.json({models:[{id:'one',loaded:true},{id:'two'}]});
  if (path === '/api/voice/transcribe') return Response.json({text:'What is six times seven?'});
  if (path === '/api/voice/chat') {
    await new Promise(resolve => setTimeout(resolve,300));
    if (rejectChat) return Response.json({error:'Model unavailable'}, {status:503});
    return Response.json({text:JSON.parse(options.body).model === 'one' ? 'Forty-two' : 'Wrong model'});
  }
  if (path === '/api/voice/speak') return new Response(new Blob(['audio']));
  if (path === '/api/action') {
    job = {running:true,started:30,name:'Setting up Open WebUI',latest:'Downloading layer',elapsed:2};
    return Response.json(job);
  }
  if (path === '/api/operation') return Response.json(job);
  return Response.json({});
};
Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{
  const track = {stop(){this.stopped=true}};
  tracks.push(track);
  await new Promise(resolve => setTimeout(resolve, permissionDelay));
  return {getTracks:()=>[track],getAudioTracks:()=>[track]};
}}});
window.AudioContext = class {
  async resume(){} async close(){} createMediaStreamSource(){return {connect(){}}}
  createAnalyser(){return {getByteTimeDomainData(data){data.fill(loud ? 180 : 128)}}}
};
window.MediaRecorder = class {
  start(){this.state='recording'}
  stop(){this.state='inactive'; this.ondataavailable({data:new Blob(['speech'])}); this.onstop()}
};
const player = document.querySelector('#voice-playback');
Object.defineProperty(player, 'src', {writable:true});
player.play = async () => {calls.push('play');player.onplay()};
window.requestAnimationFrame = callback => setTimeout(callback, 40);
"""

SCENARIO = r"""
(async () => {
  const wait = ms => new Promise(resolve=>setTimeout(resolve,ms));
  function check(ok, label) {if (!ok) throw Error(label + ' ' + $('#voice-status').textContent)}
  $('[data-view="voice"]').click();
  await wait(100);
  $('#voice-start').click();
  await wait(100);
  loud = false;
  await wait(1500);
  check(calls.includes('play') && $('#voice-transcript').textContent.includes('Forty-two'), 'answer');
  loud = true;
  player.onended();
  await wait(100);
  $('#voice-send').click();
  job = {running:true,started:10,name:'Busy'};
  operation(job);
  $('#voice-stop').click();
  check(tracks[0].stopped, 'stop during model turn');
  await wait(400);
  check(calls.filter(x=>x==='play').length === 1,'late reply');
  rejectChat = true;
  $('#voice-start').click();
  await wait(100);
  loud = false;
  await wait(1500);
  check(tracks[1].stopped && $('#voice-status').textContent.includes('Model unavailable'), 'persistent failure');
  permissionDelay = 200;
  $('#voice-start').click();
  $('#voice-stop').click();
  await wait(300);
  check(tracks[2].stopped, 'permission race');
  permissionDelay = 0;
  $('#voice-start').click();
  await wait(100);
  $('[data-view="open-webui"]').click();
  await wait(100);
  check(tracks[3].stopped && calls.includes('/api/open-webui'), 'navigation');
  operation({running:true,name:'Download',latest:'MODEL DOWNLOAD  [############............] 50% (1 GB / 2 GB)'});
  check($('#task-bar').value === 50 && !$('#task-progress').hidden, 'model download');
  job = {running:false};
  operation(job);
  $('#open-webui-start').click();
  await wait(1650);
  check(!$('#open-webui-progress').hidden && $('#open-webui-status').textContent.includes('Downloading layer'), 'setup progress');
  job = {running:false,started:30,success:false,latest:'Port unavailable'};
  await wait(1600);
  check(!$('#open-webui-start').disabled && $('#open-webui-status').textContent.includes('Port unavailable'), 'retry');
  if (!document.title.startsWith('ERROR')) document.title = 'SCENARIO PASSED';
})().catch(error => document.title = 'FAILED ' + error.message);
"""


@unittest.skipUnless(BROWSER, "Chrome or Chromium required")
class DashboardBrowser(unittest.TestCase):
    def test_voice_and_setup(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            page = Path(folder) / "dashboard.html"
            page.write_text(PAGE.replace("<script>", "<script>" + FIXTURE + "\n", 1)
                            .replace("</script>", SCENARIO + "</script>", 1), encoding="utf-8")
            result = subprocess.run([BROWSER, "--headless", "--disable-background-networking",
                                     "--user-data-dir=" + folder, "--virtual-time-budget=8500",
                                     "--dump-dom", page.as_uri()], capture_output=True, timeout=30)
            title = result.stdout.partition(b"<title>")[2].partition(b"</title>")[0]
            self.assertEqual(title, b"SCENARIO PASSED", result.stderr[-300:])
