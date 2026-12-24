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
    def test_local_rag_refresh_updates_launcher_and_migrates_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary)
            image = "local/llama-cpp-rag:cpu"
            legacy = {"type": "local", "command": ["docker", "run", image], "environment": {}}
            HELPER.add_entry(profile, "localrag", legacy)
            self.assertEqual(HELPER.managed_server_status(
                profile, "localrag", "local/llama-cpp-rag", windows_docker=True,
            ), "outdated")
            updated = {**legacy, "command": ["/windows/c/Program Files/Docker/docker.exe", "run", image]}
            path = HELPER.replace_managed_entry(profile, "localrag", "local/llama-cpp-rag", updated, "1.5.0")
            config = json.loads(HELPER.strip_jsonc_comments(path.read_text(encoding="utf-8")))
            self.assertEqual(config["mcp"], {"localrag": updated})
            HELPER.replace_managed_entry(profile, "localrag", "local/llama-cpp-rag", updated, "2.4.0")
            config = json.loads(HELPER.strip_jsonc_comments(path.read_text(encoding="utf-8")))
            self.assertEqual(config["mcp"], {"servers": {"localrag": {
                **updated, "protocol": "legacy", "codemode": False,
            }}})
            self.assertEqual(HELPER.managed_server_status(
                profile, "localrag", "local/llama-cpp-rag", windows_docker=True,
            ), "connected")

    def test_v1_uses_flat_mcp_entries_without_v2_options(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary)
            version = HELPER.search_config_version("v1.2.34\n")
            path = HELPER.add_server(profile, "search", "docker", "network", "image", version)
            servers = json.loads(path.read_text(encoding="utf-8"))["mcp"]
            self.assertEqual(list(servers), ["search"])
            self.assertNotIn("protocol", servers["search"])
            self.assertNotIn("codemode", servers["search"])
            self.assertTrue(HELPER.server_exists(profile, "search"))

    def test_retry_migrates_existing_managed_v2_entry_to_v1(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary)
            path = profile / "opencode.jsonc"
            path.write_text('{\n  // Keep this comment\n  "theme":"dark",\n  "mcp":{"custom":{"type":"remote","url":"https://example.com"}}\n}', encoding="utf-8")
            HELPER.add_server(profile, "search", "docker", "network", "image")
            HELPER.replace_managed_server(profile, "search", "/mnt/c/docker.exe", "network", "image", 1)
            content = path.read_text(encoding="utf-8")
            config = json.loads(HELPER.strip_jsonc_comments(content))
            self.assertIn("// Keep this comment", content)
            self.assertEqual(config["theme"], "dark")
            self.assertEqual(config["mcp"]["custom"]["url"], "https://example.com")
            self.assertNotIn("servers", config["mcp"])
            self.assertEqual(config["mcp"]["search"]["command"][0], "/mnt/c/docker.exe")
            self.assertEqual(HELPER.remove_server(profile, "search", "network|image"), 1)
            self.assertFalse(HELPER.server_exists(profile, "search"))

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
            self.assertFalse(server["codemode"])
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

    def test_replace_managed_server_refreshes_docker_exe_and_keeps_other_settings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary)
            config = profile / "opencode.jsonc"
            config.write_text(
                '{\n  // User setting stays intact\n  "theme": "dark",\n  "mcp": {"servers": {'
                '"llama-cpp-web-search": {"type":"local","command":["docker","run","--rm","-i",'
                '"--network","llama-cpp-docker-websearch","-e","SEARXNG_URL",'
                '"isokoliuk/mcp-searxng:2.14.0"],'
                '"environment":{"SEARXNG_URL":"http://searxng:8080"}}}}}\n',
                encoding="utf-8",
            )

            HELPER.replace_managed_server(
                profile,
                "llama-cpp-web-search",
                "/mnt/c/Program Files/Docker/Desktop/resources/bin/docker.exe",
                "llama-cpp-docker-websearch",
                "isokoliuk/mcp-searxng:2.14.0",
            )

            written = config.read_text(encoding="utf-8")
            self.assertIn("// User setting stays intact", written)
            value = json.loads(HELPER.strip_jsonc_comments(written))
            server = value["mcp"]["servers"]["llama-cpp-web-search"]
            self.assertEqual(server["command"][0], "/mnt/c/Program Files/Docker/Desktop/resources/bin/docker.exe")
            self.assertEqual(server["environment"]["SEARXNG_URL"], "http://searxng:8080")
            self.assertFalse(server["codemode"])
            self.assertEqual(server["protocol"], "legacy")
            self.assertEqual(value["theme"], "dark")

    def test_replace_managed_server_refuses_unowned_entry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary)
            config = profile / "opencode.jsonc"
            original = '{"mcp":{"servers":{"llama-cpp-web-search":{"command":["docker","run"]}}}}\n'
            config.write_text(original, encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "not owned by this app"):
                HELPER.replace_managed_server(
                    profile,
                    "llama-cpp-web-search",
                    "/mnt/c/docker.exe",
                    "llama-cpp-docker-websearch",
                    "isokoliuk/mcp-searxng:2.14.0",
                )

            self.assertEqual(config.read_text(encoding="utf-8"), original)

    def test_replace_managed_server_preserves_customized_entry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary)
            config = profile / "opencode.jsonc"
            original = (
                '{"mcp":{"servers":{"llama-cpp-web-search":{"type":"local",'
                '"command":["docker","run","--rm","-i","--network",'
                '"llama-cpp-docker-websearch","-e","SEARXNG_URL",'
                '"isokoliuk/mcp-searxng:2.14.0"],'
                '"environment":{"SEARXNG_URL":"http://searxng:8080"},'
                '"timeout":{"startup":60000}}}}}\n'
            )
            config.write_text(original, encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "no longer matches the managed connector"):
                HELPER.replace_managed_server(
                    profile,
                    "llama-cpp-web-search",
                    "/mnt/c/docker.exe",
                    "llama-cpp-docker-websearch",
                    "isokoliuk/mcp-searxng:2.14.0",
                )

            self.assertEqual(config.read_text(encoding="utf-8"), original)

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
