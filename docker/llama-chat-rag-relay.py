"""Relay one MCP subprocess per connection on the private Docker network."""

import json
import os
import socket
import socketserver
import subprocess
import sys
import threading


MAX_FRAME = 1024 * 1024


def clean_request(line):
    """Keep llama-server's browser conversation metadata out of MCP arguments."""
    try:
        request = json.loads(line)
    except ValueError:
        return line
    if isinstance(request, dict) and request.get("method") == "tools/call":
        params = request.get("params")
        arguments = params.get("arguments") if isinstance(params, dict) else None
        if isinstance(arguments, dict) and "conversation_id" in arguments:
            del arguments["conversation_id"]
            return json.dumps(request).encode() + b"\n"
    return line


def forward_requests(client, target):
    try:
        with client.makefile("rb") as source, target:
            for line in iter(lambda: source.readline(MAX_FRAME + 1), b""):
                if len(line) > MAX_FRAME:
                    break
                target.write(clean_request(line))
                target.flush()
    except OSError:
        pass


def forward_responses(source, client):
    try:
        with source:
            for chunk in iter(lambda: os.read(source.fileno(), 65536), b""):
                client.sendall(chunk)
    except OSError:
        pass


class Relay(socketserver.BaseRequestHandler):
    slots = threading.BoundedSemaphore(8)

    def handle(self):
        if not self.slots.acquire(blocking=False):
            return
        try:
            with subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
                reader = threading.Thread(target=forward_requests, args=(self.request, child.stdin), daemon=True)
                writer = threading.Thread(target=forward_responses, args=(child.stdout, self.request), daemon=True)
                reader.start()
                writer.start()
                try:
                    child.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    child.kill()
                finally:
                    try:
                        self.request.shutdown(socket.SHUT_RD)
                    except OSError:
                        pass
                    reader.join(timeout=1)
                    writer.join(timeout=1)
        finally:
            self.slots.release()


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    with Server(("0.0.0.0", 8766), Relay) as server:
        server.serve_forever()
