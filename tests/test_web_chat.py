"""Exercise the dashboard's chat and search routes using HTTP fixtures."""

import gzip
import json
import socket
import subprocess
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
        asset = self.path in ("/", "/_app/immutable/chat.js")
        body = b"<title>Llama Chat</title>" if self.path == "/" else b'{"tools":["websearch","localrag"]}'
        if asset:
            if self.headers.get("Accept-Encoding") != "gzip":
                self.send_error(415, "gzip is not supported by this browser")
                return
            body = gzip.compress(body)
        self.send_response(200)
        if asset:
            self.send_header("Content-Encoding", "gzip")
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
                    status, headers, body = self.request(manager, "/llama-chat/_app/immutable/chat.js", headers={
                        **browser, "Accept-Encoding": "gzip, deflate, br",
                    })
                    self.assertEqual(status, 200)
                    self.assertEqual(headers["Content-Encoding"], "gzip")
                    self.assertIn(b"localrag", gzip.decompress(body))
                    status, headers, body = self.request(manager, "/llama-chat/_app/immutable/chat.js", headers={
                        **browser, "Accept-Encoding": "gzip;q=0, *;q=1",
                    })
                    self.assertEqual(status, 200)
                    self.assertNotIn("Content-Encoding", headers)
                    self.assertIn(b"localrag", body)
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

    def test_lan_search_uses_container_port_and_preserves_prefix_and_preferences(self):
        dashboard = Dashboard(network=True)
        login = NetworkLogin("llama", "dashboard-password")
        handler = type("SearchDashboard", (Handler,), {"dashboard": dashboard, "network_login": login})
        with serve(SearchServer) as upstream, serve(handler) as manager:
            container = {"State": {"Running": True, "Status": "running"},
                         "NetworkSettings": {"Ports": {"8080/tcp": [{"HostPort": str(upstream)}]}}}
            dashboard.manager.env = lambda: {"SEARXNG_PORT": "8888"}
            dashboard.manager.docker = lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, json.dumps([container]))
            lan_host = f"{socket.gethostname()}:{manager}"
            self.assertEqual(self.request(manager, "/searxng/", headers={"Host": lan_host})[0], 401)
            browser = {"Host": lan_host, "Authorization": "Basic " + login.token().decode("ascii"),
                       "Cookie": "llama_chat_session=private"}
            status, _, page = self.request(manager, "/searxng/", headers=browser)
            self.assertEqual(status, 200)
            self.assertIn(b'action="/searxng/search"', page)
            self.assertEqual(self.request(manager, "/searxng/static/theme.css", headers=browser)[0], 200)
            status, _, results = self.request(manager, "/searxng/search?q=llama", headers=browser)
            self.assertEqual(status, 200)
            self.assertIn(b"Results for q=llama", results)
            status, headers, _ = self.request(manager, "/searxng/preferences", headers=browser, body=b"language=en")
            self.assertEqual(status, 302)
            self.assertEqual(headers["Location"], "/searxng/")
            self.assertEqual(headers["Set-Cookie"], "language=en; Path=/searxng/")
            self.assertEqual(self.request(manager, "/searxng/search", body=b"q=llama", headers={
                **browser, "Origin": "http://other.example",
            })[0], 403)

    def test_explicit_search_proposes_a_native_tool_call_before_any_connector_request(self):
        received = []

        class ToolServer(LlamaServer):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.path, self.headers.get("X-Conversation-Id"), payload))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"plain_text_response":"https://docs.python.org/"}')

        dashboard = Dashboard(network=True)
        dashboard.manager.lan_chat_key = "fixture-lan-key"
        handler = type("SearchChatDashboard", (Handler,), {"dashboard": dashboard})
        name = "websearch_searxng_web_search"
        with serve(ToolServer) as upstream, serve(handler) as manager:
            dashboard.manager.inspect = lambda: {
                "State": {"Running": True},
                "Config": {"Env": ["LLAMA_CHAT_TOOLS=search", 'LLAMA_CHAT_ACTIVE_PROMPTS={"search":"look up"}',
                                   "LLAMA_API_KEY=fixture-lan-key"]},
                "NetworkSettings": {"Ports": {"8080/tcp": [{"HostPort": str(upstream)}]}},
                "HostConfig": {"PortBindings": {"8080/tcp": [{"HostIp": "0.0.0.0"}]}},
            }
            messages = [{"role": "user", "content": "Use look up to find Python docs"}]
            body = {"messages": messages, "stream": True, "tools": [{"type": "function", "function": {"name": name}}]}
            browser = {"X-Conversation-Id": "fixture-conversation"}
            status, headers, reply = self.request(manager, "/llama-chat/v1/chat/completions",
                                                  headers=browser, body=json.dumps(body).encode())
            self.assertEqual(status, 200)
            self.assertTrue(headers["Content-Type"].startswith("text/event-stream"))
            events = [json.loads(line[6:]) for line in reply.splitlines()
                      if line.startswith(b"data: ") and line != b"data: [DONE]"]
            call = events[0]["choices"][0]["delta"]["tool_calls"][0]
            self.assertEqual(events[1]["choices"][0]["finish_reason"], "tool_calls")
            self.assertEqual(call["function"]["name"], name)
            self.assertEqual(received, [])

            lan_host = f"{socket.gethostname()}:{manager}"
            phone = {"Host": lan_host, "Origin": f"http://{lan_host}", "User-Agent": "Mobile Safari"}
            phone_call = {"tool": name, "params": {"query": "who is Ada Lovelace?"}}
            for prompt in ("Look online who is Ada Lovelace?", "Use SearXNG to find out who is Ada Lovelace?"):
                with self.subTest(phone_prompt=prompt):
                    proposal = {**body, "stream": False, "messages": [{"role": "user", "content": prompt}]}
                    status, _, reply = self.request(manager, "/llama-chat/v1/chat/completions",
                                                    headers=phone, body=json.dumps(proposal).encode())
                    self.assertEqual(status, 200)
                    proposed = json.loads(reply)["choices"][0]["message"]["tool_calls"][0]["function"]
                    self.assertEqual(proposed["name"], name)
                    self.assertEqual(json.loads(proposed["arguments"]), {"query": "who is Ada Lovelace?"})
            self.assertEqual(received, [])
            self.assertEqual(self.request(manager, "/tools", headers=phone, body=json.dumps(phone_call).encode())[0], 200)
            self.assertEqual(received.pop(), ("/tools", None, phone_call))

            body["tools"] = []
            self.assertEqual(self.request(manager, "/v1/chat/completions", body=json.dumps(body).encode())[0], 409)
            self.assertEqual(received, [])
            approved = {"tool": name, "params": json.loads(call["function"]["arguments"])}
            self.assertEqual(self.request(manager, "/tools", headers=browser, body=json.dumps(approved).encode())[0], 200)
            self.assertEqual(received, [("/tools", "fixture-conversation", {"tool": name, "params": {"query": "find Python docs"}})])

            messages.extend([
                {"role": "assistant", "tool_calls": [call]},
                {"role": "tool", "tool_call_id": call["id"],
                 "content": "Web Search sources (1)\n\n[1] Python\nURL: https://docs.python.org/\nSnippet: Official Python documentation."},
            ])
            body["tools"] = [{"type": "function", "function": {"name": name}}]
            self.assertEqual(self.request(manager, "/v1/chat/completions", headers=browser, body=json.dumps(body).encode())[0], 200)
            path, conversation, continuation = received[-1]
            self.assertEqual(path, "/v1/chat/completions")
            self.assertEqual(conversation, "fixture-conversation")
            self.assertIn("Cite the exact source URLs", continuation["messages"][0]["content"])
            self.assertIn("https://docs.python.org/", continuation["messages"][-1]["content"])
            self.assertEqual(continuation["tools"], [])

            calls_before = len(received)
            messages[-1]["content"] = '{"error":"SearXNG returned no results. Unresponsive engines: fixture. Check https://example.com/help"}'
            status, _, reply = self.request(manager, "/v1/chat/completions", headers=browser, body=json.dumps(body).encode())
            self.assertEqual(status, 200)
            self.assertIn(b"Web Search returned no usable sources", reply)
            self.assertIn(b"search engines did not respond", reply)
            self.assertEqual(len(received), calls_before)

            messages.append({"role": "user", "content": "Tell me a joke"})
            self.assertEqual(self.request(manager, "/v1/chat/completions", headers=browser, body=json.dumps(body).encode())[0], 200)
            self.assertEqual(received[-1][2]["messages"][0]["role"], "user")

    def test_answers_include_current_web_and_rag_sources_with_or_without_streaming(self):
        class CompletionServer(LlamaServer):
            def do_GET(self):
                self.reply(True)

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.reply(request["stream"])

            def reply(self, stream):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
                if stream:
                    events = [{"choices": [{"index": 0, "delta": {"content": "Answer."}, "finish_reason": None}]},
                              {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]
                    body = "".join(f"data: {json.dumps(event)}\r\n\r\n" for event in events) + "data: [DONE]\r\n\r\n"
                else:
                    body = json.dumps({"choices": [{"message": {"content": "Answer."}, "finish_reason": "stop"}]})
                self.send_header("Content-Length", str(len(body.encode())))
                self.end_headers()
                self.wfile.write(body.encode())

        dashboard = Dashboard(network=False)
        handler = type("CitationDashboard", (Handler,), {"dashboard": dashboard})
        with serve(CompletionServer) as upstream, serve(handler) as manager:
            dashboard.manager.inspect = lambda: {
                "State": {"Running": True},
                "Config": {"Env": ["LLAMA_CHAT_TOOLS=search,rag", 'LLAMA_CHAT_ACTIVE_NAMES={"rag":"notes_find"}']},
                "NetworkSettings": {"Ports": {"8080/tcp": [{"HostPort": str(upstream)}]}},
            }
            messages = [
                {"role": "user", "content": "Earlier question"},
                {"role": "assistant", "tool_calls": [{"id": "old", "function": {"name": "notes_find"}}]},
                {"role": "tool", "tool_call_id": "old", "content": 'RAG_SOURCE_REFS ["old.txt"]'},
                {"role": "user", "content": "Current question"},
                {"role": "assistant", "tool_calls": [
                    {"id": "web", "function": {"name": "websearch_searxng_web_search"}},
                    {"id": "rag", "function": {"name": "notes_find"}},
                ]},
                {"role": "tool", "tool_call_id": "web",
                 "content": json.dumps({"plain_text_response": "URL: https://example.com/evidence"})},
                {"role": "tool", "tool_call_id": "rag", "content": 'RAG_SOURCE_REFS ["Notes/My file.pdf"]\nText'},
            ]
            headers = {"X-Conversation-Id": "fixture"}
            for stream in (False, True):
                request = json.dumps({"messages": messages, "stream": stream}).encode()
                status, _, reply = self.request(manager, "/llama-chat/v1/chat/completions", headers=headers, body=request)
                self.assertEqual(status, 200)
                self.assertEqual(reply.count(b"### Sources"), 1)
                self.assertIn(b"https://example.com/evidence", reply)
                self.assertIn(b"Notes/My file.pdf", reply)
                self.assertNotIn(b"old.txt", reply)
                if stream:
                    self.assertLess(reply.index(b"### Sources"), reply.index(b'"finish_reason": "stop"'))
            status, _, resumed = self.request(manager, "/v1/stream?conv_id=fixture")
            self.assertEqual(status, 200)
            self.assertIn(b"Notes/My file.pdf", resumed)


class SearchServer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        prefix = self.headers.get("X-Script-Name")
        if prefix != "/searxng" or self.headers.get("Authorization") or "private" in self.headers.get("Cookie", ""):
            self.send_error(400)
            return
        if self.path == "/":
            body = f'<form action="{prefix}/search"><input name="q"><button>Search</button></form>'.encode()
            content_type = "text/html"
        elif self.path.startswith("/search?"):
            body = ("Results for " + self.path.split("?", 1)[1]).encode()
            content_type = "text/plain"
        else:
            body = b"form { display: block; }"
            content_type = "text/css"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path != "/preferences" or body != b"language=en":
            self.send_error(400)
            return
        self.send_response(302)
        self.send_header("Location", "http://" + self.headers["X-Forwarded-Host"] + "/searxng/")
        self.send_header("Set-Cookie", "language=en; Path=/")
        self.send_header("Content-Length", "0")
        self.end_headers()


class VoiceServer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_data(self, data, status=200):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer running-key":
            self.send_error(401)
        elif self.path == "/models":
            self.send_data(b'{"data":[{"id":"first"},{"id":"second","status":{"value":"loaded"}}]}')
        elif self.path == "/v1/models":
            self.send_data(b'{"data":[{"id":"single"}]}')
        else:
            self.send_error(404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/v1/audio/transcriptions":
            self.send_data(b'{"text":"Six times seven?"}')
        elif self.path == "/v1/chat/completions" and self.headers.get("Authorization") == "Bearer running-key":
            request = json.loads(body)
            if request["model"] == "first":
                self.send_data(b'{"error":{"message":"Insufficient context"}}', 400)
            elif request["model"] in ("second", "single") and request["messages"][-1]["content"] == "Six times seven?":
                self.send_data(b'{"choices":[{"message":{"content":"Forty-two"}}]}')
            else:
                self.send_error(422)
        elif self.path == "/v1/tts" and b"Forty-two" in body:
            self.send_data(b"RIFF-test-audio")
        else:
            self.send_error(404)


class VoiceRoutes(unittest.TestCase):
    request = BrowserChatTests.request

    def test_voice_round_trip(self):
        dashboard = Dashboard(network=False)
        handler = type("VoiceDashboard", (Handler,), {"dashboard": dashboard})
        with serve(VoiceServer) as upstream, serve(handler) as manager:
            dashboard.manager.env = lambda: {"VOICE_ENABLED": "true", "VOICE_STT_PORT": str(upstream),
                                            "VOICE_TTS_PORT": str(upstream), "VOICE_TTS_PROVIDER": "fish"}
            dashboard.manager.inspect = lambda: {
                "State": {"Running": True},
                "Config": {"Env": ["LLAMA_API_KEY=running-key", "LLAMA_ROUTER_MODE=" + router]},
                "NetworkSettings": {"Ports": {"8080/tcp": [{"HostPort": str(upstream)}]}},
                "HostConfig": {"PortBindings": {"8080/tcp": [{"HostIp": "127.0.0.1"}]}},
            }
            for router, name in (("true", "second"), ("false", "single")):
                code, _, data = self.request(manager, "/api/voice/models")
                self.assertEqual(code, 200, data)
                self.assertIn({"id": name, "loaded": True}, json.loads(data)["models"])
                code, _, data = self.request(manager, "/api/voice/transcribe", body=b"audio")
                self.assertEqual(code, 200, data)
                question = {"messages": [{"role": "user", "content": json.loads(data)["text"]}], "model": name}
                code, _, data = self.request(manager, "/api/voice/chat", body=json.dumps(question))
                self.assertEqual(code, 200, data)
                self.assertEqual(json.loads(data)["text"], "Forty-two")
                code, _, data = self.request(manager, "/api/voice/speak", body=data)
                self.assertEqual((code, data), (200, b"RIFF-test-audio"))
            router = "true"
            question["model"] = "first"
            code, _, data = self.request(manager, "/api/voice/chat", body=json.dumps(question))
            self.assertEqual(code, 502)
            self.assertIn(b"Insufficient context", data)
            question["model"] = "unknown"
            self.assertEqual(self.request(manager, "/api/voice/chat", body=json.dumps(question))[0], 409)


if __name__ == "__main__":
    unittest.main()
