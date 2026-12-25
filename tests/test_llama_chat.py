"""Check Llama Chat connector and model results independently."""

from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import llama_chat
import llama_manager
from web_dashboard import WebManager


class ChatToolTests(unittest.TestCase):
    def test_legacy_rag_source_and_intermediate_tool_stream(self):
        legacy = "=" * 84 + "\n[1] Notes/My document.pdf | page 2 | chunk 0\nScore: 0.02"
        self.assertEqual(llama_chat.rag_source_files(legacy), ["Notes/My document.pdf"])
        stream = [
            b'data: {"choices":[{"index":0,"delta":{"tool_calls":[{}]},"finish_reason":null}]}\n\n',
            b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}]}\n\n',
            b'data: [DONE]\n\n',
        ]
        self.assertEqual(list(llama_chat.append_stream_sources(stream, "### Sources")), stream)

    def test_explicit_search_accepts_a_plain_word_or_phrase(self):
        examples = (
            ("websearch", "Use websearch to find Python docs", "find Python docs"),
            ("websearch", "WebSearch: Python docs", "Python docs"),
            ("websearch", "Use websearch to search the web for Python docs", "Python docs"),
            ("look it up", "Use look it up to find Python docs", "find Python docs"),
            ("research", "Look online who is Ada Lovelace?", "who is Ada Lovelace?"),
            ("research", "Use SearXNG to find out who is Ada Lovelace?", "who is Ada Lovelace?"),
            ("research", "Could you please search the web for Ada Lovelace?", "Ada Lovelace?"),
            ("research", "Zoek online wie Ada Lovelace is", "wie Ada Lovelace is"),
            ("research", "Use SearXNG for finding it", ""),
            ("research", "Explain what look online means", ""),
            ("websearch", "How is websearch configured?", ""),
            ("websearch", "Use websearching to find Python docs", ""),
        )
        for trigger, prompt, expected in examples:
            with self.subTest(prompt=prompt):
                message = {"role": "user", "content": prompt}
                self.assertEqual(llama_chat.explicit_search_query([message], trigger), expected)
                self.assertEqual(llama_chat.explicit_search_query([message, {"role": "tool", "content": "result"}], trigger), "")

    def test_lan_tools_require_an_explicit_session_key(self):
        local = {"LLAMA_BIND": "127.0.0.1"}
        network = {"LLAMA_BIND": "0.0.0.0"}
        self.assertTrue(llama_chat.chat_tools_allowed(local, ""))
        self.assertFalse(llama_chat.chat_tools_allowed(network, ""))
        self.assertTrue(llama_chat.chat_tools_allowed(network, "fixture"))
        self.assertEqual(llama_chat.lan_api_key(local, "fixture"), "")
        self.assertEqual(llama_chat.lan_api_key(network, "fixture"), "fixture")

    def test_dashboard_restart_passes_the_lan_key_to_compose(self):
        manager = WebManager(lambda line: None)
        manager.lan_chat_key = "test-chat-key"
        env = {"LLAMA_BIND": "0.0.0.0", "LLAMA_PORT": "8080", "LLAMA_ROUTER_MODE": "true"}
        compose = ["docker", "compose", "-f", "docker/docker-compose.yml"]
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(llama_manager, "ROOT", Path(directory)),
            patch.dict(os.environ, {"LLAMA_PORT": "8080"}),
            patch.multiple(manager, ensure_env=lambda: None, env=lambda: env, set_env=lambda _: None,
                           inspect=lambda: None, selected_backend=lambda _: ("cpu", "prebuilt"),
                           prepare_legacy_cache=lambda **_: None, compose=lambda *_: list(compose),
                           container_port=lambda *_: "8080", published_host_ports=lambda: set(),
                           port_in_use=lambda *_, **__: False, wait_ready=lambda: True),
            patch.object(llama_chat.ChatTools, "prepare", return_value=["rag", "search"]),
            patch("web_dashboard.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run,
        ):
            self.assertTrue(manager.start_service(restart=True, force=True))

        restart = run.call_args
        self.assertIn("--force-recreate", restart.args[0])
        self.assertIn("docker/docker-compose.chat.yml", restart.args[0])
        self.assertEqual(restart.kwargs["env"]["LLAMA_CHAT_COMPOSE_API_KEY"], "test-chat-key")
        self.assertEqual(restart.kwargs["env"]["LLAMA_CHAT_ALLOW_UNAUTHENTICATED_TOOLS"], "false")
        self.assertTrue(all(call.kwargs["env"] is None for call in run.call_args_list[:-1]))

    @patch("llama_chat._post_json", return_value={"plain_text_response": "URL: https://www.python.org/"})
    def test_live_tool_check_uses_the_running_servers_key(self, post):
        llama_chat.probe_tool("http://127.0.0.1:8080", "search", api_key="fixture")
        self.assertEqual(post.call_args.kwargs["api_key"], "fixture")

    @patch("llama_chat._post_json")
    def test_search_requires_results_and_checks_the_browser_route(self, post):
        base = "http://127.0.0.1:8080"
        post.return_value = {"plain_text_response": "Web Search sources (1)\n\n[1] Python\nURL: https://www.python.org/"}
        self.assertIn("returned 1 usable source", llama_chat.probe_tool(base, "search"))
        self.assertEqual(post.call_args.args[1], "/tools")
        self.assertEqual(post.call_args.args[2]["tool"], "websearch_searxng_web_search")
        self.assertTrue(post.call_args.kwargs["conversation"])
        post.return_value = {"plain_text_response": "No results found. Check https://example.com/settings."}
        with self.assertRaisesRegex(ValueError, "no usable sources"):
            llama_chat.probe_tool(base, "search")
        post.return_value = {"error": "SearXNG returned HTTP 403"}
        with self.assertRaisesRegex(ValueError, "HTTP 403"):
            llama_chat.probe_tool(base, "search")

    def test_function_names_save_independently_and_reject_shared_prefixes(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(llama_chat, "CHAT_DATA", Path(directory)):
            self.assertEqual(llama_chat.saved_tool_names()["search"], "websearch_searxng_web_search")
            llama_chat.save_tool_name("search", "research_find")
            self.assertEqual(llama_chat.saved_tool_names()["search"], "research_find")
            with self.assertRaisesRegex(ValueError, "different server prefix"):
                llama_chat.save_tool_name("rag", "research_notes")
            with self.assertRaisesRegex(ValueError, "server_function"):
                llama_chat.save_tool_name("search", "websearch")
            self.assertEqual(llama_chat.saved_tool_names()["rag"], "localrag_search_notes")

    def test_feature_cleanup_preserves_the_other_chat_tool(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(llama_chat, "CHAT_DATA", Path(directory)):
            llama_chat.save_prompt("rag", "Find my project notes on")
            llama_chat.save_prompt("search", "Find current sources on")
            llama_chat.save_tool_name("rag", "documents_find")
            llama_chat.save_tool_name("search", "localrag_find")
            config = Path(directory) / "mcp.json"
            config.write_text(json.dumps({"mcpServers": {
                "documents": {"args": ["/llama-chat/stdio.sh", "llama-cpp-chat-rag"]},
                "localrag": {"args": ["/llama-chat/stdio.sh", "llama-cpp-chat-search"]},
            }}), encoding="utf-8")
            llama_chat.clear_tool_settings("rag")
            self.assertEqual(llama_chat.saved_prompts()["search"], "Find current sources on")
            self.assertEqual(llama_chat.saved_tool_names()["search"], "localrag_find")
            self.assertEqual(llama_chat.saved_prompts()["rag"], llama_chat.DEFAULT_PROMPTS["rag"])
            self.assertEqual(set(json.loads(config.read_text(encoding="utf-8"))["mcpServers"]), {"localrag"})

    @patch("llama_chat._post_json", return_value={"plain_text_response": "URL: https://www.python.org/"})
    def test_search_diagnostic_calls_the_configured_function(self, post):
        llama_chat.probe_tool("http://127.0.0.1:8080", "search", "research_find")
        self.assertEqual(post.call_args.args[2]["tool"], "research_find")

    @patch("llama_chat.get_json", return_value={"data": [{"id": "test-model"}]})
    @patch("llama_chat._post_json")
    def test_plain_json_in_model_text_does_not_pass(self, post, _inventory):
        post.return_value = {"choices": [{"message": {
            "content": '{"name":"test_tool_call","arguments":{"value":"hello"}}',
        }}]}
        base = "http://127.0.0.1:8080"
        self.assertEqual(llama_chat.probe_model(base, False)["status"], "failed")
        post.return_value["choices"][0]["message"]["tool_calls"] = [{
            "id": "call_1", "function": {"name": "test_tool_call", "arguments": '{"value":"hello"}'},
        }]
        self.assertEqual(llama_chat.probe_model(base, False)["status"], "ok")

    @patch("llama_chat.get_json", return_value={"data": [{"id": "unloaded", "status": {"value": "unloaded"}}]})
    @patch("llama_chat._post_json")
    def test_router_probe_does_not_load_models_automatically(self, post, _inventory):
        self.assertEqual(llama_chat.probe_model("http://127.0.0.1:8080", True)["status"], "skipped")
        post.assert_not_called()
