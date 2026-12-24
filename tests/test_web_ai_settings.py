"""Admins set the AI model server for a company on the web; other roles cannot (M21). No network."""
import unittest
from unittest import mock

from aera import ai_service
from tests import test_web, test_web_screens


class WebAiSettingsTests(unittest.TestCase):
    call, start = test_web.WebApiTests.call, test_web.WebApiTests.start
    setUp, login = test_web_screens.WebScreenTests.setUp, test_web_screens.WebScreenTests.login

    def post(self, route, body, token):
        return self.call("POST", route, dict(body, path=str(self.path)), token=token)

    def test_only_an_admin_sets_the_server_and_any_address_is_allowed(self):
        self.assertEqual(self.post("/api/ai/settings", {"url": "http://10.0.0.5:11434", "model": "m"},
                                   self.viewer)[0], 403)
        status, body = self.post("/api/ai/settings", {"url": "https://models.example.org", "model": "qwen2.5"},
                                 self.admin)
        self.assertEqual((status, body), (200, {"url": "https://models.example.org", "model": "qwen2.5"}))
        self.assertEqual(self.call("GET", f"/api/ai/settings?path={self.path}", token=self.viewer)[1],
                         {"url": "https://models.example.org", "model": "qwen2.5"})
        self.assertEqual(self.post("/api/ai/settings", {"url": "file:///etc/passwd", "model": "m"}, self.admin)[0], 400)
        self.assertEqual(self.post("/api/ai/settings", {"url": "", "model": ""}, self.admin)[1], {})

    def test_the_saved_server_is_used_when_asked_and_wins_over_the_environment(self):
        self.post("/api/ai/settings", {"url": "http://192.0.2.7:11434", "model": "qwen2.5"}, self.admin)
        with mock.patch.dict("os.environ", {"AERA_OLLAMA_URL": "http://127.0.0.1:11434"}), \
                mock.patch("aera.ollama_client.make_chat_llm",
                           return_value=lambda system, messages: "From the model.") as made:
            status, body = self.post("/api/ai/ask", {"question": "What is a journal entry?", "use_llm": True},
                                     self.viewer)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["used_ai"])
        made.assert_called_once_with(base_url="http://192.0.2.7:11434", model="qwen2.5")
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(ai_service.model_server({}), (None, None))


if __name__ == "__main__":
    unittest.main()
