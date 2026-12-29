"""Optional LLM providers: Ollama and OpenAI/Atlas-compatible gateways.

All servers here are local synthetic HTTP servers.  No external network is used.
"""
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from aera import ai_service, llm_client, ollama_client
from aera.llm_client import (LLMConfig, LLMProviderError, check_setup, chat, credential_path,
                             credential_status, delete_api_key, extract_json, infer_provider,
                             list_models, load_api_key, make_chat_llm, make_json_llm,
                             provider_config, redact, save_api_key)


class FakeModelServer:
    """Local HTTP server that records requests and calls ``responder(method, path, body, headers)``."""

    def __init__(self, responder):
        self.responder = responder
        self.requests = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _do(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else None
                except ValueError:
                    body = raw.decode("utf-8", "replace")
                owner.requests.append({
                    "method": self.command, "path": self.path, "body": body,
                    "authorization": self.headers.get("Authorization"),
                    "content_type": self.headers.get("Content-Type"),
                })
                result = owner.responder(self.command, self.path, body, self.headers)
                extra_headers = {}
                if isinstance(result, tuple) and len(result) == 4 and isinstance(result[0], int):
                    status, payload, content_type, extra_headers = result
                elif isinstance(result, tuple) and len(result) == 3 and isinstance(result[0], int):
                    status, payload, content_type = result
                else:
                    status, payload = result
                    content_type = "application/json"
                if isinstance(payload, (dict, list)):
                    data = json.dumps(payload).encode("utf-8")
                elif isinstance(payload, bytes):
                    data = payload
                else:
                    data = str(payload).encode("utf-8")
                self.send_response(int(status))
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                for header, value in (extra_headers or {}).items():
                    self.send_header(header, value)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._do()

            def do_POST(self):
                self._do()

            def log_message(self, *_args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_args):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def chat_reply(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


class OllamaProviderTests(unittest.TestCase):
    def test_chat_and_json_extraction(self):
        def responder(method, path, body, headers):
            self.assertEqual(method, "POST")
            if body.get("format") == "json":
                return 200, {"message": {"role": "assistant", "content": "```json\n[{\"index\": 0}]\n```"}}
            return 200, {"message": {"role": "assistant", "content": "  Use Reports.  "}}

        with FakeModelServer(responder) as server:
            config = LLMConfig(provider="ollama", url=server.base, model="llama3.2")
            self.assertEqual(chat(config, "system", [{"question": "profit?"}]), "Use Reports.")
            self.assertEqual(make_chat_llm(config)("system", [{"question": "profit?"}]), "Use Reports.")
            self.assertEqual(make_json_llm(config)("Return JSON", [{"index": 0}]), [{"index": 0}])
            first = server.requests[0]
            self.assertEqual(first["path"], "/api/chat")
            self.assertIsNone(first["authorization"])
            self.assertEqual(first["body"]["model"], "llama3.2")
            self.assertFalse(first["body"]["stream"])
            self.assertEqual(first["body"]["messages"][0], {"role": "system", "content": "system"})
            self.assertEqual(server.requests[2]["body"]["format"], "json")


class OpenAiProviderTests(unittest.TestCase):
    def test_openai_compatible_chat_models_and_check_setup_with_key(self):
        key = "sk-synthetic-secret-123"

        def responder(method, path, body, headers):
            if path == "/v1/models":
                return 200, {"data": [{"id": "atlas-model"}, {"id": "other-model"}]}
            if path == "/v1/chat/completions":
                return 200, chat_reply("Gateway reply.")
            return 404, {"error": "not found"}

        with FakeModelServer(responder) as server:
            config = LLMConfig(provider="openai", url=server.base + "/v1", model="atlas-model", api_key=key)
            self.assertEqual(chat(config, "system", [{"question": "hello"}]), "Gateway reply.")
            self.assertEqual(list_models(config), ["atlas-model", "other-model"])
            self.assertEqual(check_setup(config), "Ready: the server has atlas-model.")
            request = server.requests[0]
            self.assertEqual(request["path"], "/v1/chat/completions")
            self.assertEqual(request["authorization"], "Bearer " + key)
            self.assertEqual(request["body"]["model"], "atlas-model")
            self.assertFalse(request["body"]["stream"])
            self.assertNotIn("response_format", request["body"])
            self.assertEqual(server.requests[1]["path"], "/v1/models")
            self.assertEqual(server.requests[2]["authorization"], "Bearer " + key)

    def test_base_url_without_v1_still_uses_v1_endpoints(self):
        def responder(method, path, body, headers):
            if path == "/v1/chat/completions":
                return 200, chat_reply("ok")
            return 404, {"error": "not found"}

        with FakeModelServer(responder) as server:
            config = LLMConfig(provider="openai", url=server.base, model="m")
            self.assertEqual(chat(config, "s", []), "ok")
            self.assertEqual(server.requests[0]["path"], "/v1/chat/completions")

    def test_json_mode_retries_without_response_format_when_gateway_rejects_it(self):
        def responder(method, path, body, headers):
            if "response_format" in body:
                return 400, {"error": {"message": "response_format is not supported"}}
            return 200, chat_reply(json.dumps({"suggestions": [
                {"index": 0, "account_id": "a1", "confidence": 0.9, "reason": "ok", "question": None}]}))

        with FakeModelServer(responder) as server:
            config = LLMConfig(provider="openai", url=server.base + "/v1", model="m")
            result = make_json_llm(config)("categorise", [{"index": 0}])
            self.assertEqual(result[0]["account_id"], "a1")
            self.assertEqual(len(server.requests), 2)
            self.assertIn("response_format", server.requests[0]["body"])
            self.assertNotIn("response_format", server.requests[1]["body"])

    def test_cross_origin_redirect_does_not_forward_api_key(self):
        key = "sk-redirect-secret-777"

        with FakeModelServer(lambda *_: (200, chat_reply("must not be called"))) as target:
            def redirect(method, path, body, headers):
                return 302, b"", "text/plain", {"Location": target.base + "/v1/chat/completions"}

            with FakeModelServer(redirect) as server:
                config = LLMConfig(provider="openai", url=server.base + "/v1", model="m", api_key=key)
                with self.assertRaises(LLMProviderError) as caught:
                    chat(config, "s", [])
                message = str(caught.exception)
                self.assertIn("redirect", message.lower())
                self.assertNotIn(key, message)
                self.assertEqual(caught.exception.status, 302)
                self.assertEqual(target.requests, [])
                self.assertEqual(len(server.requests), 1)
                self.assertEqual(server.requests[0]["authorization"], "Bearer " + key)

    def test_same_origin_redirect_is_followed_with_api_key(self):
        key = "sk-same-origin-111"

        def responder(method, path, body, headers):
            if path == "/v1/start/v1/chat/completions":
                return 302, b"", "text/plain", {"Location": "/v1/chat/completions"}
            return 200, chat_reply("same origin works")

        with FakeModelServer(responder) as server:
            config = LLMConfig(provider="openai", url=server.base + "/v1/start", model="m", api_key=key)
            self.assertEqual(chat(config, "s", []), "same origin works")
            self.assertEqual([row["path"] for row in server.requests],
                             ["/v1/start/v1/chat/completions", "/v1/chat/completions"])
            self.assertEqual(server.requests[1]["authorization"], "Bearer " + key)

    def test_url_credentials_are_refused(self):
        with self.assertRaisesRegex(LLMProviderError, "credentials"):
            llm_client.validate_url("https://owner:secret@gateway.example/v1")
        with self.assertRaisesRegex(LLMProviderError, "credentials"):
            llm_client.validate_url("https://owner@gateway.example/v1")

    def test_error_messages_redact_key_and_url_password(self):
        key = "sk-do-not-leak-999"

        def responder(method, path, body, headers):
            return 401, {"error": {"message": f"bad key {key} for https://owner:hunter2@gateway.example/v1"}}

        with FakeModelServer(responder) as server:
            config = LLMConfig(provider="openai", url=server.base + "/v1", model="m", api_key=key)
            with self.assertRaises(LLMProviderError) as caught:
                chat(config, "s", [])
            message = str(caught.exception)
            self.assertIn("401", message)
            self.assertNotIn(key, message)
            self.assertNotIn("hunter2", message)
            self.assertIn("https://***@gateway.example", message)
            self.assertNotIn(key, repr(config))
            public = config.public()
            self.assertTrue(public["api_key_set"])
            self.assertNotIn(key, json.dumps(public))
            self.assertEqual(caught.exception.status, 401)

    def test_unreachable_server_is_reported_plainly(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        config = LLMConfig(provider="openai", url=f"http://127.0.0.1:{port}/v1", model="m", timeout=2)
        with self.assertRaises(LLMProviderError) as caught:
            chat(config, "s", [])
        self.assertIn("can't be reached", str(caught.exception))
        with self.assertRaisesRegex(ValueError, "can't be reached"):
            check_setup(config)

    def test_timeout_is_bounded_and_reported(self):
        def responder(method, path, body, headers):
            time.sleep(0.6)
            return 200, chat_reply("too late")

        with FakeModelServer(responder) as server:
            config = LLMConfig(provider="openai", url=server.base + "/v1", model="m", timeout=1)
            with self.assertRaises(LLMProviderError) as caught:
                chat(config, "s", [], timeout=0.1)
            self.assertIn("can't be reached", str(caught.exception))

    def test_check_setup_reports_missing_model_and_empty_server(self):
        with FakeModelServer(lambda *_: (200, {"data": [{"id": "other"}]})) as server:
            config = LLMConfig(provider="openai", url=server.base + "/v1", model="wanted")
            message = check_setup(config)
            self.assertIn("doesn't have wanted", message)
            self.assertIn("other", message)
        with FakeModelServer(lambda *_: (200, {"data": []})) as server:
            config = LLMConfig(provider="openai", url=server.base + "/v1", model="wanted")
            self.assertIn("has no models", check_setup(config))


class JsonAndRedactionTests(unittest.TestCase):
    def test_extract_json_accepts_plain_fenced_prose_and_wrappers(self):
        self.assertEqual(extract_json('{"a": 1}'), {"a": 1})
        self.assertEqual(extract_json('```json\n{"items": [{"x": 1}]}\n```'), [{"x": 1}])
        self.assertEqual(extract_json('Here you go: {"suggestions": [{"index": 0}]} thanks'), [{"index": 0}])
        self.assertEqual(extract_json("  [1, 2] trailing"), [1, 2])
        self.assertIsNone(extract_json("not json"))
        self.assertIsNone(extract_json(""))

    def test_redact_removes_keys_url_passwords_and_bearer_tokens(self):
        text = redact("key=abc123 at https://u:p@x.test Bearer zzz.999 api_key: hidden", ["abc123"])
        for secret in ("abc123", "u:p", "zzz.999", "hidden"):
            self.assertNotIn(secret, text)


class CredentialStoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.env = {"XDG_CONFIG_HOME": str(self.root / "config"), "HOME": str(self.root)}

    def test_default_path_uses_xdg_config_home(self):
        self.assertEqual(credential_path(self.env), self.root / "config" / "aera" / "llm-credentials.json")

    def test_save_status_load_delete_and_private_permissions(self):
        url = "http://127.0.0.1:1234/v1"
        saved = save_api_key(url, "sk-store-secret", environ=self.env)
        self.assertTrue(saved["stored"])
        self.assertNotIn("sk-store-secret", json.dumps(saved))
        path = Path(saved["path"])
        self.assertEqual(path, credential_path(self.env))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        raw = path.read_text(encoding="utf-8")
        self.assertIn("sk-store-secret", raw)
        self.assertNotIn("http://", raw)
        self.assertEqual(load_api_key(url, environ=self.env), "sk-store-secret")
        self.assertEqual(load_api_key("http://127.0.0.1:1234/v1/", environ=self.env), "sk-store-secret")
        self.assertEqual(load_api_key("http://127.0.0.1:9999/v1", environ=self.env), "")
        status = credential_status(url, environ=self.env)
        self.assertTrue(status["stored"])
        self.assertNotIn("sk-store-secret", json.dumps(status))
        self.assertTrue(delete_api_key(url, environ=self.env))
        self.assertEqual(load_api_key(url, environ=self.env), "")
        self.assertFalse(delete_api_key(url, environ=self.env))

    def test_unsafe_file_permissions_are_refused(self):
        save_api_key("http://127.0.0.1:1234/v1", "sk-secret", environ=self.env)
        path = credential_path(self.env)
        os.chmod(path, 0o644)
        with self.assertRaises(LLMProviderError) as caught:
            load_api_key("http://127.0.0.1:1234/v1", environ=self.env)
        self.assertIn("0600", str(caught.exception))
        status = credential_status("http://127.0.0.1:1234/v1", environ=self.env)
        self.assertFalse(status["stored"])
        self.assertIn("error", status)

    def test_bad_key_or_url_is_refused(self):
        for key in ("", "   ", "has space", "line\nbreak"):
            with self.subTest(key=key), self.assertRaises(LLMProviderError):
                save_api_key("http://127.0.0.1:1234/v1", key, environ=self.env)
        with self.assertRaises(LLMProviderError):
            save_api_key("file:///tmp/x", "sk-secret", environ=self.env)

    def test_environment_key_wins_over_stored_key(self):
        save_api_key("http://127.0.0.1:1234/v1", "sk-stored", environ=self.env)
        env = dict(self.env, AERA_LLM_PROVIDER="openai", AERA_LLM_URL="http://127.0.0.1:1234/v1",
                   AERA_LLM_MODEL="m", AERA_LLM_API_KEY="sk-env")
        config = provider_config({}, environ=env)
        self.assertEqual(config.api_key, "sk-env")
        env.pop("AERA_LLM_API_KEY")
        config = provider_config({}, environ=env)
        self.assertEqual(config.api_key, "sk-stored")


class ProviderConfigTests(unittest.TestCase):
    def test_atlas_aliases_are_openai_compatible_and_never_expose_key(self):
        env = {"AERA_LLM_PROVIDER": "atlas", "AERA_ATLAS_URL": "http://127.0.0.1:5555/v1",
               "AERA_ATLAS_MODEL": "atlas-large", "AERA_ATLAS_API_KEY": "sk-atlas"}
        config = provider_config({}, environ=env)
        self.assertEqual((config.provider, config.url, config.model), ("openai", "http://127.0.0.1:5555/v1",
                                                                      "atlas-large"))
        self.assertEqual(config.api_key, "sk-atlas")
        self.assertNotIn("sk-atlas", repr(config))
        public = config.public()
        self.assertEqual(public["provider"], "openai")
        self.assertTrue(public["api_key_set"])
        self.assertNotIn("sk-atlas", json.dumps(public))

    def test_saved_company_setting_wins_over_environment(self):
        env = {"AERA_LLM_PROVIDER": "openai", "AERA_LLM_URL": "http://env.example/v1",
               "AERA_LLM_MODEL": "env-model"}
        config = provider_config({"url": "http://127.0.0.1:11434", "model": "saved-model"}, environ=env)
        self.assertEqual((config.url, config.model), ("http://127.0.0.1:11434", "saved-model"))
        self.assertEqual(config.provider, "ollama")

    def test_missing_url_and_unknown_provider(self):
        config = provider_config({}, environ={})
        self.assertFalse(config.configured)
        self.assertEqual((config.url, config.model), ("", ""))
        with self.assertRaises(LLMProviderError):
            provider_config({}, environ={"AERA_LLM_PROVIDER": "made-up"})

    def test_infer_provider_common_urls(self):
        self.assertEqual(infer_provider("http://127.0.0.1:11434"), "ollama")
        self.assertEqual(infer_provider("http://127.0.0.1:11434/v1"), "openai")
        self.assertEqual(infer_provider("http://localhost:1234/v1"), "openai")
        self.assertEqual(infer_provider("https://api.openai.com/v1"), "openai")
        self.assertEqual(infer_provider("https://openrouter.ai/api/v1"), "openai")
        self.assertEqual(infer_provider("https://gateway.example/v1", "auto"), "openai")
        self.assertEqual(infer_provider("https://gateway.example", "atlas"), "openai")
        self.assertEqual(infer_provider("https://gateway.example", "auto"), "ollama")

    def test_ollama_client_check_setup_uses_openai_when_provider_is_set(self):
        with FakeModelServer(lambda *_: (200, {"data": [{"id": "m"}]})) as server:
            with mock.patch.dict(os.environ, {"AERA_LLM_PROVIDER": "openai", "AERA_LLM_API_KEY": "sk-x"}):
                message = ollama_client.check_setup(server.base + "/v1", "m")
            self.assertEqual(message, "Ready: the server has m.")
            self.assertEqual(server.requests[0]["path"], "/v1/models")
            self.assertEqual(server.requests[0]["authorization"], "Bearer sk-x")


class AiServiceWithProviderTests(unittest.TestCase):
    ACCOUNTS = [{"account_id": "acc-sales", "name": "Sales"}, {"account_id": "acc-bank", "name": "Bank"}]

    def test_openai_provider_answers_questions_and_categorises_with_validation(self):
        key = "sk-ai-service-secret"

        def responder(method, path, body, headers):
            if path == "/v1/models":
                return 200, {"data": [{"id": "atlas-model"}]}
            content = (body.get("messages") or [{}])[-1].get("content", "")
            if "Categorise each bank transaction" in (body.get("messages") or [{}])[0].get("content", ""):
                payload = [{"index": 0, "account_id": "acc-sales", "confidence": 0.91,
                            "reason": "customer receipt", "question": None},
                           {"index": 1, "account_id": "fabricated-account", "confidence": 0.99,
                            "reason": "guess", "question": None}]
                return 200, chat_reply(json.dumps(payload))
            return 200, chat_reply("Ask on the Reports screen.")

        env = {"AERA_LLM_PROVIDER": "openai", "AERA_LLM_MODEL": "atlas-model", "AERA_LLM_API_KEY": key}
        with FakeModelServer(responder) as server:
            env["AERA_LLM_URL"] = server.base + "/v1"
            with mock.patch.dict(os.environ, env, clear=False):
                answer = ai_service.ask_bookkeeper("Where is profit?", {"company": "Synthetic"}, use_llm=True)
                proposal = ai_service.categorize_bank_lines(
                    [{"date": "2026-02-01", "description": "customer sale", "amount": "25.00"},
                     {"date": "2026-02-02", "description": "mystery", "amount": "-10.00"}],
                    self.ACCOUNTS, use_llm=True)
                status = ai_service.provider_status({})
            self.assertEqual(answer["answer"], "Ask on the Reports screen.")
            self.assertTrue(answer["used_ai"])
            self.assertEqual(answer["provider"], "openai")
            self.assertTrue(proposal["used_ai"])
            self.assertTrue(proposal["requires_approval"])
            self.assertFalse(proposal["approved"])
            self.assertTrue(proposal["posts_nothing"])
            first, second = proposal["lines"]
            self.assertEqual(first["suggested_account_id"], "acc-sales")
            self.assertEqual(first["source"], "llm")
            self.assertAlmostEqual(first["confidence"], 0.91)
            self.assertIsNone(second["suggested_account_id"])
            self.assertIn("unknown account", second["question"])
            self.assertFalse(status["configured"] is False)
            self.assertTrue(status["api_key_set"])
            self.assertNotIn(key, json.dumps(status))
            self.assertEqual(server.requests[0]["path"], "/v1/chat/completions")
            self.assertEqual(server.requests[0]["authorization"], "Bearer " + key)

    def test_invalid_confidence_is_not_accepted_as_fact(self):
        def llm(_prompt, _items):
            return [{"account_id": "acc-sales", "confidence": 99, "reason": "overconfident"}]

        proposal = ai_service.categorize_bank_lines(
            [{"date": "2026-02-01", "description": "customer sale", "amount": "25.00"}],
            self.ACCOUNTS, llm=llm)
        line = proposal["lines"][0]
        self.assertEqual(line["suggested_account_id"], "acc-sales")
        self.assertEqual(line["confidence"], 0.0)
        self.assertIn("invalid confidence", line["question"])
        self.assertFalse(proposal["approved"])

    def test_provider_failure_falls_back_deterministically_without_leaking_key(self):
        key = "sk-failure-secret"

        def responder(method, path, body, headers):
            return 500, {"error": "upstream failed with " + key}

        env = {"AERA_LLM_PROVIDER": "openai", "AERA_LLM_MODEL": "m", "AERA_LLM_API_KEY": key}
        with FakeModelServer(responder) as server:
            env["AERA_LLM_URL"] = server.base + "/v1"
            with mock.patch.dict(os.environ, env, clear=False):
                answer = ai_service.ask_bookkeeper("How do I reconcile?", {}, use_llm=True)
                proposal = ai_service.categorize_bank_lines(
                    [{"date": "2026-02-01", "description": "customer sale", "amount": "25.00"}],
                    self.ACCOUNTS, use_llm=True)
            self.assertFalse(answer["used_ai"])
            self.assertIn("Reconciliation", answer["answer"])
            self.assertNotIn(key, json.dumps(answer))
            self.assertFalse(proposal["used_ai"])
            self.assertEqual(proposal["lines"][0]["suggested_account_id"], "acc-sales")
            self.assertIn("deterministic keyword", proposal["fallback_reason"])
            self.assertNotIn(key, json.dumps(proposal))

    def test_check_provider_reports_unconfigured_when_no_url(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(ai_service.check_provider({}), "No model server is set.")


if __name__ == "__main__":
    unittest.main()
