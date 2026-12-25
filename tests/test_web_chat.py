"""Exercise the browser chat connection against a key-protected HTTP server."""

import socket
import sys
import threading
import unittest
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from web_dashboard import Dashboard, Handler, NetworkLogin


@contextmanager
def serve(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


class LlamaServer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer running-key":
            self.send_error(401)
            return
        body = b"<title>Llama Chat</title>" if self.path == "/" else b'{"tools":["websearch","localrag"]}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.headers.get("Authorization") != "Bearer running-key":
            self.send_error(401)
            return
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b'data: {"content":"Hello"}\n\ndata: [DONE]\n\n')


class BrowserChatTests(unittest.TestCase):
    def request(self, port, path, *, headers=None, body=None):
        connection = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request("GET" if body is None else "POST", path, body=body, headers=headers or {})
            reply = connection.getresponse()
            return reply.status, reply.headers, reply.read()
        finally:
            connection.close()

    def test_dashboard_chat_uses_running_key_and_reuses_dashboard_login(self):
        dashboard = Dashboard(network=True)
        dashboard.manager.lan_chat_key = "new-launch-key"
        login = NetworkLogin("llama", "dashboard-password")
        handler = type("TestDashboard", (Handler,), {"dashboard": dashboard, "network_login": login})
        with serve(LlamaServer) as upstream, serve(handler) as manager:
            dashboard.manager.inspect = lambda: {
                "State": {"Running": True},
                "Config": {"Env": ["LLAMA_API_KEY=running-key"]},
                "NetworkSettings": {"Ports": {"8080/tcp": [{"HostPort": str(upstream)}]}},
                "HostConfig": {"PortBindings": {"8080/tcp": [{"HostIp": "0.0.0.0"}]}},
            }
            lan_host = f"{socket.gethostname()}:{manager}"
            self.assertEqual(self.request(upstream, "/props")[0], 401)
            self.assertEqual(self.request(manager, "/llama-chat/")[0], 401)
            for host in (f"127.0.0.1:{manager}", lan_host):
                with self.subTest(host=host):
                    status, headers, body = self.request(manager, "/llama-chat/", headers={
                        "Host": host, "Authorization": "Basic " + login.token().decode("ascii"),
                    })
                    self.assertEqual(status, 200)
                    self.assertIn(b"Llama Chat", body)
                    self.assertNotIn(b"running-key", str(headers).encode() + body)
                    self.assertIn("HttpOnly", headers["Set-Cookie"])
                    browser = {"Host": host, "Cookie": headers["Set-Cookie"].split(";", 1)[0],
                               "Authorization": "Bearer stale-browser-key"}
                    self.assertEqual(self.request(manager, "/tools", headers=browser)[0], 200)
                    status, headers, body = self.request(manager, "/llama-chat/v1/chat/completions",
                                                         headers=browser, body=b"{}")
                    self.assertEqual(status, 200)
                    self.assertEqual(headers["Content-Type"], "text/event-stream")
                    self.assertIn(b"[DONE]", body)
                    self.assertEqual(self.request(manager, "/api/status", headers=browser)[0], 401)
                    rejected = {**browser, "Origin": "http://other.example"}
                    self.assertEqual(self.request(manager, "/tools", headers=rejected, body=b"{}")[0], 403)
            dashboard.manager.lan_chat_key = ""
            self.assertEqual(self.request(manager, "/llama-chat/tools", headers=browser)[0], 403)
            handler.network_login = None
            self.assertEqual(self.request(manager, "/llama-chat/tools", headers={"Host": lan_host})[0], 403)
            dashboard.manager.lan_chat_key = "opted-in"
            self.assertEqual(self.request(manager, "/llama-chat/tools", headers={"Host": lan_host})[0], 200)
            self.assertEqual(self.request(manager, "/llama-chat/props", headers={"Host": "other.example"})[0], 403)


if __name__ == "__main__":
    unittest.main()
