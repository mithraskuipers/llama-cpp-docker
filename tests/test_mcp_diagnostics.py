"""Exercise MCP reporting for native and WSL OpenCode profiles."""

import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import opencode_diagnostics as diagnostics


class McpDiagnosticsTests(unittest.TestCase):
    def test_exact_server_rows_distinguish_connected_failed_and_missing(self):
        output = (
            "Error: localrag connected in a different profile\n"
            "✓ localrag-backup  connected\n"
            "\x1b[31m✗ localrag  failed\x1b[0m\n"
            "  Connection closed: docker could not be found\n"
            "✓ llama-cpp-web-search  connected\n"
        )
        self.assertEqual(diagnostics.mcp_connection(output, "localrag"), (False, "✗ localrag  failed"))
        self.assertTrue(diagnostics.mcp_connection(output, "llama-cpp-web-search")[0])
        self.assertEqual(diagnostics.mcp_connection(output, "rag"), (False, ""))

    def test_native_check_uses_selected_project(self):
        with tempfile.TemporaryDirectory(prefix="opencode project ") as folder:
            with patch.object(diagnostics.shutil, "which", return_value="opencode") as locate:
                with patch.object(diagnostics, "run", return_value=(0, "")) as run:
                    diagnostics.check_mcp({}, folder)
            locate.assert_called_once_with("opencode")
            run.assert_called_once_with(["opencode", "mcp", "list"], 45, cwd=Path(folder))

    def test_wsl_check_quotes_project_and_uses_selected_user(self):
        profile = {"Distro": "kali-linux", "User": "tester"}
        project = "/home/tester/Project's folder"
        with patch.object(diagnostics, "wsl", return_value=["wsl.exe"]) as wsl:
            with patch.object(diagnostics, "run", return_value=(0, "")):
                diagnostics.check_mcp(profile, project)
        used_profile, script = wsl.call_args.args
        self.assertEqual(used_profile, profile)
        self.assertIn("cd -- " + diagnostics.shlex.quote(project), script)
        self.assertIn('exec "$opencode_bin" mcp list', script)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "MCP SDK is required for the stdio integration check")
    def test_rag_stdio_handshake_and_tool_call(self):
        import asyncio
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def verify():
            with tempfile.TemporaryDirectory() as folder:
                server = StdioServerParameters(
                    command=sys.executable,
                    args=[
                        str(ROOT / "app/rag_pipeline.py"), "mcp", "--source", folder,
                        "--index", folder, "--reports", folder, "--settings", str(Path(folder) / "settings.json"),
                    ],
                    env=dict(os.environ),
                )
                async with stdio_client(server) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        self.assertIn("search_notes", {tool.name for tool in (await session.list_tools()).tools})
                        result = await session.call_tool("search_notes", {"query": "example"})
                        self.assertFalse(result.isError)
                        self.assertIn("Index is empty", result.content[0].text)

        asyncio.run(asyncio.wait_for(verify(), timeout=20))
