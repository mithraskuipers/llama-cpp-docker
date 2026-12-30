"""Fish Speech request format and the internal Open WebUI audio adapter."""

import json
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import ProxyHandler, Request, build_opener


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


class SpeechHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health":
            self.send_error(404)
            return
        try:
            with build_opener(ProxyHandler({})).open("http://fish-tts:8080/v1/health", timeout=3):
                self.send_response(200)
                self.end_headers()
        except OSError:
            self.send_error(503, "Fish Speech is starting or unavailable.")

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
            payload = pack_speech(text, "mp3")
        except (ValueError, UnicodeError):
            self.send_error(400, "Provide text in the input field.")
            return
        request = Request("http://fish-tts:8080/v1/tts", data=payload,
                          headers={"Content-Type": "application/msgpack"})
        try:
            response = build_opener(ProxyHandler({})).open(request, timeout=240)
        except OSError:
            self.send_error(502, "Fish Speech could not generate audio.")
            return
        try:
            with response:
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                shutil.copyfileobj(response, self.wfile)
        except OSError:
            self.close_connection = True


if __name__ == "__main__":
    with ThreadingHTTPServer(("0.0.0.0", 8080), SpeechHandler) as server:
        server.serve_forever()
