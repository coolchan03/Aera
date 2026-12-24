"""Checking the AI model server and model from inside the app (M21). No network: the server is faked."""
import io
import json
import unittest

from aera.ollama_client import check_setup, installed_models


def server(payload=None, fail=False):
    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def opener(url, timeout):
        if fail:
            raise OSError("refused")
        assert url.endswith("/api/tags")
        return Response(json.dumps(payload).encode())
    return opener


class OllamaSetupTests(unittest.TestCase):
    def test_models_are_listed_and_the_choice_checked(self):
        opener = server({"models": [{"name": "llama3.2:latest"}, {"name": "qwen2.5:7b"}]})
        self.assertEqual(installed_models("http://127.0.0.1:11434", opener=opener), ["llama3.2:latest", "qwen2.5:7b"])
        self.assertEqual(check_setup("http://127.0.0.1:11434", "llama3.2", opener=opener),
                         "Ready: the server has llama3.2.")
        self.assertIn("doesn't have mistral. It has: llama3.2:latest, qwen2.5:7b",
                      check_setup("http://127.0.0.1:11434", "mistral", opener=opener))
        self.assertIn("has no models", check_setup("http://x", "m", opener=server({"models": []})))

    def test_an_unreachable_or_wrong_server_is_said_plainly(self):
        with self.assertRaisesRegex(ValueError, "can't be reached"):
            installed_models("http://127.0.0.1:1", opener=server(fail=True))
        with self.assertRaisesRegex(ValueError, "not with a list of models"):
            installed_models("http://x", opener=server({"hello": 1}))


if __name__ == "__main__":
    unittest.main()
