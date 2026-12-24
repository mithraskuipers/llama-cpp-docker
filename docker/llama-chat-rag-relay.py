"""Relay one MCP subprocess per connection on the private Docker network."""

import socketserver
import subprocess
import sys
import threading


class Relay(socketserver.BaseRequestHandler):
    slots = threading.BoundedSemaphore(8)

    def handle(self):
        if not self.slots.acquire(blocking=False):
            return
        try:
            with subprocess.Popen(sys.argv[1:], stdin=self.request, stdout=self.request) as child:
                try:
                    child.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    child.kill()
        finally:
            self.slots.release()


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


with Server(("0.0.0.0", 8766), Relay) as server:
    server.serve_forever()
