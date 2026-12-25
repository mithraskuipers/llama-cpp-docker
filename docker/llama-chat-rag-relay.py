"""Relay one MCP subprocess per connection on the private Docker network."""

import json
import os
import socket
import socketserver
import subprocess
import sys
import threading


MAX_FRAME = 1024 * 1024
SEARCH_NAME = "search_notes"


def clean_request(line, name):
    """Keep llama-server's browser conversation metadata out of MCP arguments."""
    try:
        request = json.loads(line)
    except ValueError:
        return line
    if not isinstance(request, dict) or request.get("method") != "tools/call":
        return line
    params = request.get("params")
    if not isinstance(params, dict):
        return line
    arguments = params.get("arguments")
    renamed = name != SEARCH_NAME and params.get("name") == name
    has_metadata = isinstance(arguments, dict) and "conversation_id" in arguments
    if not renamed and not has_metadata:
        return line
    if renamed:
        params["name"] = SEARCH_NAME
    if has_metadata:
        del arguments["conversation_id"]
    return json.dumps(request).encode() + b"\n"


def forward_requests(client, target):
    try:
        name = os.environ.get("LLAMA_CHAT_FUNCTION_NAME") or SEARCH_NAME
        with client.makefile("rb") as source, target:
            for line in iter(lambda: source.readline(MAX_FRAME + 1), b""):
                if len(line) > MAX_FRAME:
                    break
                target.write(clean_request(line, name))
                target.flush()
    except OSError:
        pass


def describe_rag(line, phrase, name):
    if not phrase and name == SEARCH_NAME:
        return line
    try:
        message = json.loads(line)
    except ValueError:
        return line
    result = message.get("result") if isinstance(message, dict) else None
    tools = result.get("tools") if isinstance(result, dict) else None
    if isinstance(tools, list):
        for tool in tools:
            if isinstance(tool, dict) and tool.get("name") == SEARCH_NAME:
                tool["name"] = name
                if phrase:
                    guidance = f'This is localrag. A request beginning with "{phrase}" asks you to search the local index for the following question.'
                    tool["description"] = " ".join(filter(None, (tool.get("description"), guidance)))
                return json.dumps(message).encode() + b"\n"
    return line


def forward_responses(source, client):
    try:
        phrase = os.environ.get("LLAMA_CHAT_TRIGGER_PHRASE")
        name = os.environ.get("LLAMA_CHAT_FUNCTION_NAME") or SEARCH_NAME
        limit = 8 * MAX_FRAME
        with source:
            for line in iter(lambda: source.readline(limit + 1), b""):
                if len(line) > limit:
                    client.shutdown(socket.SHUT_RDWR)
                    return
                client.sendall(describe_rag(line, phrase, name))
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
