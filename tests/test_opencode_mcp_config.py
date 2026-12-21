"""Regression checks for OpenCode JSONC configuration updates."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


HELPER_PATH = Path(__file__).resolve().parents[1] / "docker" / "set-opencode-mcp-protocol.py"
SPEC = importlib.util.spec_from_file_location("set_opencode_mcp_protocol", HELPER_PATH)
assert SPEC is not None and SPEC.loader is not None
HELPER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HELPER)


class OpenCodeMcpConfigTests(unittest.TestCase):
    def test_add_server_to_new_windows_profile_preserves_executable_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary)
            docker_path = r"C:\Program Files\Docker Desktop\resources\bin\docker.exe"

            written = HELPER.add_server(
                profile,
                "llama-cpp-web-search",
                docker_path,
                "llama-cpp-docker-websearch",
                "isokoliuk/mcp-searxng:2.14.0",
            )

            self.assertEqual(written.name, "opencode.jsonc")
            value = json.loads(HELPER.strip_jsonc_comments(written.read_text(encoding="utf-8")))
            server = value["mcp"]["servers"]["llama-cpp-web-search"]
            self.assertEqual(server["command"][0], docker_path)
            self.assertEqual(server["protocol"], "legacy")

    def test_add_server_preserves_jsonc_comments_and_bom(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary)
            config = profile / "opencode.jsonc"
            config.write_text("\ufeff{\n  // User's existing settings\n  \"theme\": \"dark\",\n  \"mcp\": {\n    \"servers\": {\n      \"user-tool\": {\"type\": \"local\"}\n    }\n  }\n}\n", encoding="utf-8")

            HELPER.add_server(profile, "llama-cpp-web-search", "docker", "network", "mcp-image")

            written = config.read_text(encoding="utf-8")
            self.assertTrue(written.startswith("\ufeff"))
            self.assertIn("// User's existing settings", written)
            value = json.loads(HELPER.strip_jsonc_comments(written.lstrip("\ufeff")))
            self.assertIn("user-tool", value["mcp"]["servers"])
            self.assertIn("llama-cpp-web-search", value["mcp"]["servers"])

    def test_protocol_patch_and_remove_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary)
            config = profile / "opencode.jsonc"
            config.write_text(
                '{"mcp":{"servers":{"llama-cpp-web-search":{"protocol":"auto",'
                '"command":["docker","isokoliuk/mcp-searxng"]}}}}\n',
                encoding="utf-8",
            )

            self.assertTrue(HELPER.patch_server(config, "llama-cpp-web-search"))
            patched = json.loads(HELPER.strip_jsonc_comments(config.read_text(encoding="utf-8")))
            self.assertEqual(patched["mcp"]["servers"]["llama-cpp-web-search"]["protocol"], "legacy")
            self.assertEqual(
                HELPER.remove_server(profile, "llama-cpp-web-search", "isokoliuk/mcp-searxng"),
                1,
            )
            removed = json.loads(HELPER.strip_jsonc_comments(config.read_text(encoding="utf-8")))
            self.assertEqual(removed["mcp"]["servers"], {})


if __name__ == "__main__":
    unittest.main()
