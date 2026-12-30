"""Fish Speech request format and the internal Open WebUI audio adapter."""

import json
import shutil
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import ProxyHandler, Request, build_opener


PROVIDER_URLS = {"fish": "http://fish-tts:8080", "piper": "http://piper-tts:5000"}
PROVIDER_HEALTH = {"fish": "/v1/health", "piper": "/health"}


def pack_speech(text: str, audio_format: str = "wav") -> bytes:
    def string(value: str) -> bytes:
        raw = value.encode("utf-8")
        size = len(raw)
        if size < 32:
            return bytes([0xA0 | size]) + raw
        if size < 256:
            return b"\xd9" + bytes([size]) + raw
        return b"\xda" + size.to_bytes(2, "big") + raw

    return b"\x82" + string("text") + string(text) + string("format") + string(audio_format)


def speech_request(base, provider, text, *, audio_format="wav", language="en"):
    if provider == "piper":
        voice = "nl_BE-rdh-medium" if language in ("nl", "nl_BE-rdh-medium") else "en_US-hifi_tts_92-medium"
        data = json.dumps({"text": text, "voice": voice}).encode()
        return Request(base + "/synthesize", data=data, headers={"Content-Type": "application/json"})
    return Request(base + "/v1/tts", data=pack_speech(text, audio_format),
                   headers={"Content-Type": "application/msgpack"})


def available_provider(opener):
    for provider, base in PROVIDER_URLS.items():
        try:
            with opener.open(base + PROVIDER_HEALTH[provider], timeout=2):
                return provider
        except OSError:
            continue
    return None


class SpeechHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health":
            self.send_error(404)
            return
        if available_provider(build_opener(ProxyHandler({}))) is None:
            self.send_error(503, "Local speech synthesis is unavailable.")
            return
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        if self.path != "/v1/audio/speech":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 100_000:
                raise ValueError
            data = json.loads(self.rfile.read(size))
            text = data.get("input") if isinstance(data, dict) else None
            if not isinstance(text, str) or not text.strip() or len(text) > 12000:
                raise ValueError
        except (ValueError, UnicodeError):
            self.send_error(400, "Provide text in the input field.")
            return
        opener = build_opener(ProxyHandler({}))
        provider = available_provider(opener)
        if provider is None:
            self.send_error(503, "Local speech synthesis is unavailable.")
            return
        request = speech_request(PROVIDER_URLS[provider], provider, text, audio_format="mp3", language=data.get("voice"))
        try:
            response = opener.open(request, timeout=240)
        except OSError:
            self.send_error(502, "Local speech synthesis failed.")
            return
        try:
            with response:
                audio = None
                if provider == "piper":
                    wav = response.read(32_000_001)
                    if len(wav) > 32_000_000:
                        self.send_error(502, "Piper returned too much audio.")
                        return
                    converted = subprocess.run(
                        ["lame", "--quiet", "-", "-"], input=wav, capture_output=True, timeout=45,
                    )
                    if converted.returncode or not converted.stdout:
                        self.send_error(502, "Could not convert Piper audio for Open WebUI.")
                        return
                    audio = converted.stdout
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if audio is None:
                    shutil.copyfileobj(response, self.wfile)
                else:
                    self.wfile.write(audio)
        except subprocess.TimeoutExpired:
            self.send_error(502, "Piper audio conversion timed out.")
        except OSError:
            self.close_connection = True


if __name__ == "__main__":
    with ThreadingHTTPServer(("0.0.0.0", 8080), SpeechHandler) as server:
        server.serve_forever()
