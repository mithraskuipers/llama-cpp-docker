"""Verify that the two full uninstall choices differ only in model retention."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import delete_all


class CleanupModelsTests(unittest.TestCase):
    def test_cleanup_keeps_or_removes_all_model_locations(self):
        models = ("models/manual/own.gguf", "models/older-own.gguf",
                  "models/downloaded/llama.cpp/download.gguf",
                  "models/downloaded/huggingface/download.gguf",
                  "cache/llama.cpp/legacy.gguf")
        generated = (".env", ".data/searxng/settings.yml", "models/.download-state.json")
        source = "app/source.py"
        for keep_models in (True, False):
            with self.subTest(keep_models=keep_models), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                for relative in (*models, *generated, source):
                    target = root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text("test fixture", encoding="utf-8")
                with patch.object(delete_all, "ROOT", root):
                    cleanup = delete_all.Cleanup(output=lambda line: None)
                    cleanup.remove_local_settings(keep_models=keep_models)
                self.assertFalse(cleanup.problems)
                self.assertTrue((root / source).is_file())
                for relative in generated:
                    self.assertFalse((root / relative).exists(), relative)
                for relative in models:
                    self.assertEqual((root / relative).is_file(), keep_models, relative)

    def test_unrecognized_confirmation_never_runs_cleanup(self):
        cleanup = delete_all.Cleanup(output=lambda line: None)
        with patch.object(cleanup, "remove_docker_resources") as remove_docker:
            self.assertEqual(cleanup.run(ask=lambda prompt: "UNINSTALL ALL MODELS"), 0)
            remove_docker.assert_not_called()


if __name__ == "__main__":
    unittest.main()
