import json
import unittest
from unittest.mock import MagicMock, patch

from ryze.contracts import ServiceError
from ryze.llm_transport import complete, validate_server_url


class LlmTransportTests(unittest.TestCase):
    def test_completion_preserves_prompt_schema_and_returns_only_timing_counters(self):
        schema = {"type": "object", "required": ["usable"]}
        response = MagicMock(status=200)
        response.read.return_value = json.dumps({
            "content": '{"usable":true}',
            "timings": {"cache_n": 20, "prompt_n": 5, "predicted_ms": 42.5,
                        "prompt_ms": -1, "prompt": "private"},
        }).encode()
        with patch("ryze.llm_transport.HTTPConnection") as connection:
            http = connection.return_value
            http.getresponse.return_value.__enter__.return_value = response
            output, diagnostics = complete("http://localhost:8080", "original prompt",
                                           schema=schema, tokens=40, timeout=5)
        connection.assert_called_once_with("127.0.0.1", 8080, timeout=5)
        method, path, body, _ = http.request.call_args.args
        self.assertEqual((method, path), ("POST", "/completion"))
        self.assertEqual(json.loads(body), {
            "prompt": "original prompt", "json_schema": schema, "n_predict": 40,
            "temperature": 0, "stream": False, "cache_prompt": True,
        })
        self.assertEqual(json.loads(output), {"usable": True})
        self.assertEqual(json.loads(diagnostics), {"cache_n": 20, "prompt_n": 5, "predicted_ms": 42.5})
        http.close.assert_called_once()

    def test_rejects_invalid_origins_before_a_request(self):
        for url in ("https://127.0.0.1:8080", "http://0.0.0.0:8080",
                    "http://example.com", "http://localhost:8080/completion",
                    "http://user@127.0.0.1", "http://localhost:0"):
            with self.subTest(url=url), self.assertRaisesRegex(ServiceError, "loopback HTTP origin"):
                validate_server_url(url)
        self.assertEqual(validate_server_url("http://[::1]:8080"), ("::1", 8080))

    def test_timeout_does_not_retry_and_closes_connection(self):
        with patch("ryze.llm_transport.HTTPConnection") as connection:
            http = connection.return_value
            http.getresponse.side_effect = TimeoutError
            with self.assertRaisesRegex(ServiceError, "^timeout$"):
                complete("http://127.0.0.1:8080", "prompt", schema={}, tokens=40, timeout=5)
        http.request.assert_called_once()
        http.close.assert_called_once()

    def test_redirect_is_reported_without_following_it(self):
        with patch("ryze.llm_transport.HTTPConnection") as connection:
            http = connection.return_value
            http.getresponse.return_value.__enter__.return_value.status = 307
            with self.assertRaisesRegex(ServiceError, "HTTP 307"):
                complete("http://127.0.0.1:8080", "prompt", schema={}, tokens=40, timeout=5)
        http.request.assert_called_once()
        http.close.assert_called_once()
