"""WP10 crawler security/privacy audit tests (offline, stdlib unittest)."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any
from unittest import mock

import analysis_contract
import html_sanitize
import news_crawler
import url_extract


class ErrorSummaryRedactionTest(unittest.TestCase):
    def test_standard_header_url_and_simple_secret_are_redacted(self) -> None:
        text = analysis_contract.sanitize_error_summary(
            "Authorization: Bearer demo-token-value https://insight.local/v1?token=abc "
            "api_key=SECRETVALUE"
        )
        self.assertNotIn("demo-token-value", text)
        self.assertNotIn("https://", text)
        self.assertNotIn("SECRETVALUE", text)

    def test_quoted_secret_with_space_is_not_partially_leaked(self) -> None:
        text = analysis_contract.sanitize_error_summary(
            'password="correct horse battery"'
        )
        self.assertNotIn("horse", text)
        self.assertNotIn("battery", text)

    def test_standalone_provider_key_is_redacted(self) -> None:
        text = analysis_contract.sanitize_error_summary(
            "provider rejected sk-abcdef1234567890"
        )
        self.assertNotIn("sk-abcdef1234567890", text)
        self.assertIn("<redacted>", text)

    def test_proxy_authorization_and_quoted_single_secret_are_redacted(self) -> None:
        text = analysis_contract.sanitize_error_summary(
            "Proxy-Authorization: Basic ZGVtby1zZWNyZXQ= "
            "api_key='multi word credential'"
        )
        self.assertNotIn("ZGVtby1zZWNyZXQ=", text)
        self.assertNotIn("multi word credential", text)

    def test_json_dict_and_parameterized_headers_are_fully_redacted(self) -> None:
        canaries = [
            "NXBKRF_C1",
            "QFZJTP_C2",
            "MGBLWM_C3",
            "TZJZVJ_C4",
            "WKQXMB_C5",
            "CANARY_P6",
        ]
        samples = [
            '{"api_key": "NXBKRF_C1"}',
            '{"password": "QFZJTP_C2"}',
            '{"X-API-Key": "MGBLWM_C3"}',
            "{'api_key': 'TZJZVJ_C4'}",
            "{'password': 'WKQXMB_C5 with spaces'}",
            'Authorization: Bearer "u", response="CANARY_P6", nonce="abc"',
        ]
        for sample in samples:
            text = analysis_contract.sanitize_error_summary(sample)
            for canary in canaries:
                self.assertNotIn(canary, text, (sample, text))


class HtmlSanitizeAuditTest(unittest.TestCase):
    def test_active_content_and_dangerous_urls_are_removed(self) -> None:
        raw = (
            '<p>ok</p><script>alert(1)</script>'
            '<img src="https://e.invalid/a.png" onerror="alert(1)">'
            '<a href="javascript:alert(1)">x</a>'
            '<a href="data:text/html,<script>alert(1)</script>">y</a>'
            '<iframe srcdoc="<script>alert(1)</script>"></iframe>'
        )
        cleaned = html_sanitize.sanitize_body_html(raw, "https://e.invalid/a")
        self.assertIn("<p>ok</p>", cleaned)
        self.assertNotIn("script", cleaned.lower())
        self.assertNotIn("onerror", cleaned.lower())
        self.assertNotIn("javascript:", cleaned.lower())
        self.assertNotIn("data:text/html", cleaned.lower())
        self.assertNotIn("<iframe", cleaned.lower())


def _asgi_call(
    app: Any,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    query: str = "",
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
    raw_headers = [
        (name.lower().encode("latin-1"), value.encode("latin-1"))
        for name, value in (headers or {}).items()
    ]
    if body is not None:
        raw_headers.append((b"content-type", b"application/json"))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": query.encode("latin-1"),
        "root_path": "",
        "headers": raw_headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "state": {},
    }
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": raw_body, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    asyncio.run(app(scope, receive, send))
    status = int(messages[0]["status"])
    payload = b"".join(
        message.get("body", b"")
        for message in messages
        if message.get("type") == "http.response.body"
    )
    return status, json.loads(payload.decode("utf-8"))


class UrlLogRedactionTest(unittest.TestCase):
    def test_url_helper_masks_query_values_userinfo_and_fragment(self) -> None:
        raw = (
            "https://user:CANARY_USER_9A@news.example.com:8443/a/b"
            "?page=2&token=CANARY_QUERY#CANARY_FRAGMENT"
        )
        cleaned = analysis_contract.sanitize_url_for_log(raw)
        self.assertTrue(cleaned.startswith("https://news.example.com:8443/a/b?"))
        self.assertIn("page=<redacted>", cleaned)
        self.assertIn("token=<redacted>", cleaned)
        for secret in ("CANARY_USER_9A", "CANARY_QUERY", "CANARY_FRAGMENT", "#"):
            self.assertNotIn(secret, cleaned)

    def test_relative_url_and_ipv6_host_are_supported(self) -> None:
        relative = analysis_contract.sanitize_url_for_log(
            "/news/detail?id=42&token=CANARY_REL"
        )
        self.assertEqual(relative, "/news/detail?id=<redacted>&token=<redacted>")
        ipv6 = analysis_contract.sanitize_url_for_log(
            "http://[2001:db8::1]:8080/list?sig=CANARY_V6"
        )
        self.assertEqual(ipv6, "http://[2001:db8::1]:8080/list?sig=<redacted>")

    def test_log_text_keeps_host_path_but_scrubs_tokens(self) -> None:
        text = analysis_contract.sanitize_log_text(
            "GET https://news.example.com/a/b?token=CANARY_LOG failed\n"
            "Authorization: Bearer CANARY_BEARER_9B",
            limit=500,
        )
        self.assertIn("https://news.example.com/a/b?token=<redacted>", text)
        self.assertNotIn("CANARY_LOG", text)
        self.assertNotIn("CANARY_BEARER", text)
        self.assertNotIn("\n", text)

    def test_fetch_article_logs_do_not_leak_query_tokens(self) -> None:
        url = (
            "https://news.example.com/article/1"
            "?token=CANARY_FETCH&page=CANARY_PAGE"
        )
        error = urllib.error.HTTPError(url, 404, "Not Found", Message(), None)
        with mock.patch.object(news_crawler, "fetch_html", side_effect=error):
            with self.assertLogs("news_crawler", level="WARNING") as captured:
                self.assertIsNone(news_crawler.fetch_article_html(url))
        error.close()
        output = "\n".join(captured.output)
        self.assertNotIn("CANARY_FETCH", output)
        self.assertNotIn("CANARY_PAGE", output)
        self.assertIn(
            "https://news.example.com/article/1?token=<redacted>&page=<redacted>",
            output,
        )

    def test_extract_article_start_log_is_redacted(self) -> None:
        from gne import GeneralNewsExtractor

        url = "https://news.example.com/article/2?token=CANARY_EXTRACT"
        with mock.patch.object(
            url_extract, "fetch_html", side_effect=urllib.error.URLError("blocked")
        ):
            with self.assertLogs("url_extract", level="INFO") as captured:
                self.assertIsNone(
                    url_extract.extract_article(url, GeneralNewsExtractor())
                )
        output = "\n".join(captured.output)
        self.assertNotIn("CANARY_EXTRACT", output)
        self.assertIn("https://news.example.com/article/2?token=<redacted>", output)


class ValidationErrorRedactionTest(unittest.TestCase):
    def _app(self, tmp: str) -> Any:
        from news_api.app import create_app
        from news_api.settings import Settings

        root = Path(tmp)
        config = root / "sources.json"
        config.write_text(json.dumps({"sources": []}), encoding="utf-8")
        return create_app(
            Settings(
                db_path=str(root / "news.db"),
                config_path=str(config),
                api_key=None,
            )
        )

    def test_422_never_echoes_canary_or_sensitive_field_names(self) -> None:
        canary = "WP10_CANARY_9F3A7C2E"
        payload = {
            "name": "demo",
            "list_url": "https://example.com/" + "a" * 2100,
            "password": canary,
            "access_token": canary,
            "api_key": canary,
            "secret": canary,
        }
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app(tmp)
            status, body = _asgi_call(app, "POST", "/v1/admin/sites", body=payload)
        self.assertEqual(status, 422)
        error = body["error"]
        self.assertEqual(error["code"], "validation_error")
        self.assertEqual(error["status"], 422)
        self.assertIsInstance(error["message"], str)
        details = error["details"]
        self.assertIsInstance(details, list)
        self.assertTrue(details)
        for detail in details:
            self.assertEqual(set(detail), {"loc", "type", "msg"})
            self.assertIsInstance(detail["loc"], list)
            self.assertIsInstance(detail["type"], str)
            self.assertIsInstance(detail["msg"], str)
        blob = json.dumps(body, ensure_ascii=False)
        for marker in (
            canary,
            "password",
            "access_token",
            "api_key",
            "secret",
        ):
            self.assertNotIn(marker, blob)
        self.assertTrue(
            any(
                d["loc"] == ["body", "list_url"]
                and d["type"] == "string_too_long"
                for d in details
            )
        )
        self.assertTrue(any("<redacted>" in d["loc"] for d in details))

    def test_422_handler_scrubs_synthetic_input_ctx_url_and_msg(self) -> None:
        from fastapi.exceptions import RequestValidationError

        canary = "WP10_MSG_CANARY_4B1D"
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app(tmp)
            handler = app.exception_handlers[RequestValidationError]
            exc = RequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", "password"),
                        "msg": (
                            f"bad https://evil.example/a?token={canary} "
                            f"api_key={canary}"
                        ),
                        "input": canary,
                        "ctx": {"error": canary},
                        "url": f"https://evil.example/?token={canary}",
                    }
                ]
            )
            response = asyncio.run(handler(None, exc))
        body = json.loads(response.body)
        self.assertEqual(response.status_code, 422)
        detail = body["error"]["details"][0]
        self.assertEqual(set(detail), {"loc", "type", "msg"})
        self.assertEqual(detail["loc"], ["body", "<redacted>"])
        blob = json.dumps(body, ensure_ascii=False)
        self.assertNotIn(canary, blob)

    def test_non_sensitive_validation_details_stay_useful(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app(tmp)
            status, body = _asgi_call(
                app,
                "POST",
                "/v1/admin/sites",
                body={"name": "demo", "list_url": "ftp://example.com/list"},
            )
        self.assertEqual(status, 422)
        detail = body["error"]["details"][0]
        self.assertEqual(detail["loc"], ["body", "list_url"])
        self.assertEqual(detail["type"], "value_error")
        self.assertIn("list_url", detail["msg"])

    def test_admin_config_errors_are_controlled_and_logs_are_sanitized(self) -> None:
        canary = "WP10_ADMIN_CANARY_7D2C"
        cases = [
            ("GET", "/v1/admin/sites", None),
            (
                "POST",
                "/v1/admin/sites",
                {"name": "demo", "list_url": "https://8.8.8.8/list"},
            ),
            ("PUT", "/v1/admin/sites/demo", {"category": "news"}),
            ("DELETE", "/v1/admin/sites/demo", None),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app(tmp)
            for method, path, payload in cases:
                target = {
                    "GET": "list_sites",
                    "POST": "create_site",
                    "PUT": "update_site",
                    "DELETE": "delete_site",
                }[method]
                failure = OSError(
                    f"disk failure at https://cfg.example/sources?token={canary}"
                )
                with self.subTest(method=method), mock.patch(
                    f"news_api.app.config_store.{target}", side_effect=failure
                ), self.assertLogs("news_api", level="WARNING") as captured:
                    status, body = _asgi_call(app, method, path, body=payload)
                self.assertEqual(status, 500)
                blob = json.dumps(body, ensure_ascii=False)
                self.assertNotIn(canary, blob)
                self.assertNotIn("disk failure", blob)
                self.assertNotIn("cfg.example", blob)
                self.assertEqual(body["error"]["code"], "http_error")
                logs = "\n".join(captured.output)
                self.assertNotIn(canary, logs)
                self.assertIn("https://cfg.example/sources?token=<redacted>", logs)


class ApiItemEntryLogRedactionTest(unittest.TestCase):
    def _settings(self) -> tuple[dict[str, Any], dict[str, Any]]:
        source: dict[str, Any] = {
            "name": "api_site",
            "api": {
                "url": "https://api.example.com/list",
                "items_path": "items",
                "url_field": "url",
                "title_field": "title",
            },
        }
        settings = news_crawler._api_settings(source)
        self.assertIsNotNone(settings)
        assert settings is not None
        return source, settings

    def test_non_http_api_item_url_is_redacted_in_warning(self) -> None:
        source, settings = self._settings()
        user_canary = "CANARY_API_USER_7Q"
        token_canary = "CANARY_API_TOKEN_8R"
        item = {
            "title": "entry",
            "url": (
                f"ftp://user:{user_canary}@files.example/x"
                f"?token={token_canary}"
            ),
        }
        with self.assertLogs("news_crawler", level="WARNING") as captured:
            entry = news_crawler._api_item_to_entry(
                item, settings, source, "Asia/Shanghai"
            )
        self.assertIsNone(entry)
        output = "\n".join(captured.output)
        self.assertNotIn(user_canary, output)
        self.assertNotIn(token_canary, output)
        self.assertIn("ftp://files.example/x?token=<redacted>", output)

    def test_malformed_api_item_url_is_redacted_in_warning(self) -> None:
        source, settings = self._settings()
        token_canary = "CANARY_API_TOKEN_9S"
        item = {
            "title": "entry",
            "url": f"https://[bad/p?token={token_canary}",
        }
        with self.assertLogs("news_crawler", level="WARNING") as captured:
            entry = news_crawler._api_item_to_entry(
                item, settings, source, "Asia/Shanghai"
            )
        self.assertIsNone(entry)
        output = "\n".join(captured.output)
        self.assertNotIn(token_canary, output)
        self.assertIn("https://[bad/p?token=<redacted>", output)


class SecretNameAndUrlBoundaryTest(unittest.TestCase):
    def test_sensitive_field_name_prefix_suffix_and_plain_words(self) -> None:
        for name in (
            "password",
            "pass_word",
            "passwd",
            "pwd",
            "secret",
            "token",
            "api_key",
            "access_token",
            "refresh_token",
            "X-Auth-Token",
            "X-CSRF-Token",
            "X-API-Key",
            "client_secret",
            "db_password",
            "oauth_token",
            "my-secret",
            "clientSecret",
            "apiKey",
            "MY_APIKEY",
            "accesskey",
        ):
            self.assertTrue(
                analysis_contract.is_sensitive_field_name(name), name
            )
        for name in (
            "monkey",
            "secretary",
            "tokenizer",
            "author",
            "client",
            "event_id",
            "url",
            "list_url",
            "title_source",
            "hash_version",
            "session_count",
        ):
            self.assertFalse(
                analysis_contract.is_sensitive_field_name(name), name
            )

    def test_prefixed_and_json_secret_names_are_redacted(self) -> None:
        cases = [
            ("X-Auth-Token: CANARY_AUTH_HEADER", "CANARY_AUTH_HEADER"),
            ("X-CSRF-Token: CANARY_CSRF_HEADER", "CANARY_CSRF_HEADER"),
            ("client_secret=CANARY_CLIENT_SECRET", "CANARY_CLIENT_SECRET"),
            (
                '{"client_secret": "CANARY_JSON_SECRET"}',
                "CANARY_JSON_SECRET",
            ),
            ("db_password=CANARY_DB_PASSWORD", "CANARY_DB_PASSWORD"),
            ("oauth_token=CANARY_OAUTH_TOKEN", "CANARY_OAUTH_TOKEN"),
            ("my-secret: CANARY_MY_SECRET", "CANARY_MY_SECRET"),
            ("X-API-Key: CANARY_X_API_KEY", "CANARY_X_API_KEY"),
        ]
        for sample, canary in cases:
            for cleaned in (
                analysis_contract.sanitize_log_text(sample, limit=500),
                analysis_contract.sanitize_error_summary(sample, limit=500),
            ):
                self.assertNotIn(canary, cleaned, (sample, cleaned))
                self.assertIn("<redacted>", cleaned, (sample, cleaned))

    def test_ordinary_words_are_not_over_redacted(self) -> None:
        text = "tokenizer failed: monkey=3 secretary: ok"
        self.assertEqual(analysis_contract.sanitize_log_text(text), text)

    def test_relative_url_query_is_masked_in_log_and_error_text(self) -> None:
        log_text = analysis_contract.sanitize_log_text(
            "GET /rel/path?id=CANARY_REL 抓取失败", limit=500
        )
        self.assertNotIn("CANARY_REL", log_text)
        self.assertIn("/rel/path?id=<redacted>", log_text)
        self.assertIn("抓取失败", log_text)
        error_text = analysis_contract.sanitize_error_summary(
            "请求 /rel/path?token=CANARY_REL2 失败", limit=500
        )
        self.assertNotIn("CANARY_REL2", error_text)
        self.assertIn("/rel/path?token=<redacted>", error_text)
        self.assertIn("失败", error_text)

    def test_chinese_punctuation_stops_url_redaction_boundary(self) -> None:
        log_text = analysis_contract.sanitize_log_text(
            "GET https://news.example/a?token=CANARY_CN，失败", limit=500
        )
        self.assertNotIn("CANARY_CN", log_text)
        self.assertIn("https://news.example/a?token=<redacted>", log_text)
        self.assertIn("，失败", log_text)
        error_text = analysis_contract.sanitize_error_summary(
            "see https://news.example/a?token=CANARY_CN2。后续", limit=500
        )
        self.assertNotIn("CANARY_CN2", error_text)
        self.assertIn("<url>", error_text)
        self.assertIn("。后续", error_text)

    def test_malformed_userinfo_and_path_matrix_params_are_redacted(self) -> None:
        pass_canary = "CANARY_MALFORMED_PASS"
        token_canary = "CANARY_MALFORMED_TOKEN"
        first = analysis_contract.sanitize_url_for_log(
            f"https://user:{pass_canary}?@host.example/path"
        )
        self.assertEqual(first, "https://host.example/path")
        second = analysis_contract.sanitize_url_for_log(
            f"https://user:{pass_canary}#@host.example/path?token={token_canary}"
        )
        self.assertNotIn(pass_canary, second)
        self.assertNotIn(token_canary, second)
        self.assertIn("host.example/path?token=<redacted>", second)
        session_canary = "CANARY_JSESSIONID"
        matrix = analysis_contract.sanitize_url_for_log(
            f"https://host.example/a;jsessionid={session_canary};foo=bar/b?x=1"
        )
        self.assertNotIn(session_canary, matrix)
        self.assertIn(
            "a;jsessionid=<redacted>;foo=bar/b?x=<redacted>", matrix
        )

    def test_header_redaction_preserves_following_status_fields(self) -> None:
        cleaned = analysis_contract.sanitize_log_text(
            "Authorization: Bearer CANARY_HEADER status=500 host=news.example",
            limit=500,
        )
        self.assertNotIn("CANARY_HEADER", cleaned)
        self.assertIn("status=500", cleaned)
        self.assertIn("host=news.example", cleaned)


class BackfillFailureListRedactionTest(unittest.TestCase):
    def test_failed_list_error_column_is_sanitized_but_url_column_stays_raw(self) -> None:
        import backfill_raw_content as bf

        canary = "CANARY_BACKFILL_TOKEN"
        bearer = "CANARY_BACKFILL_BEARER"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "news.db"
            conn = news_crawler.init_db(str(db_path))
            try:
                url = "https://site.example/a"
                conn.execute(
                    "INSERT INTO articles (source, url, title, content, "
                    "raw_content, status) VALUES ('site', ?, '标题', '正文', NULL, 'ok')",
                    (url,),
                )
                conn.commit()
                failure = RuntimeError(
                    f"boom https://upstream.example/api?token={canary} "
                    f"Authorization: Bearer {bearer}"
                )
                console = io.StringIO()
                with mock.patch.object(
                    bf, "extract_article", side_effect=failure
                ), contextlib.redirect_stdout(console):
                    updated, failed, skipped, failures, write_failed = bf.backfill(
                        conn,
                        [("site", url)],
                        delay=0,
                        allow_browser=False,
                        dry_run=False,
                    )
            finally:
                conn.close()
            self.assertEqual((updated, failed, skipped), (0, 1, 0))
            self.assertEqual(write_failed, 0)
            self.assertEqual(len(failures), 1)
            self.assertNotIn(canary, failures[0][2])
            self.assertNotIn(bearer, failures[0][2])
            self.assertIn(
                "https://upstream.example/api?token=<redacted>", failures[0][2]
            )
            self.assertNotIn(canary, console.getvalue())
            self.assertNotIn(bearer, console.getvalue())
            failed_file = root / "backfill_failed.txt"
            bf.write_failed_list(failed_file, failures)
            lines = failed_file.read_text(encoding="utf-8").splitlines()
            columns = lines[1].split("\t")
            self.assertEqual(columns[0], "site")
            self.assertEqual(columns[1], url)
            self.assertNotIn(canary, columns[2])
            self.assertNotIn(bearer, columns[2])
            self.assertIn(
                "https://upstream.example/api?token=<redacted>", columns[2]
            )


class R2NestedSecretAndBoundaryTest(unittest.TestCase):
    def test_nested_and_composite_secrets_are_redacted(self) -> None:
        cases: list[tuple[str, tuple[str, ...]]] = [
            ("note=token=CANARY_N1", ("CANARY_N1",)),
            ('note="token=CANARY_N2"', ("CANARY_N2",)),
            ("note='token=CANARY_N3'", ("CANARY_N3",)),
            ('data={"password": "CANARY_N4"}', ("CANARY_N4",)),
            ('data={"password":"CANARY_N5"}', ("CANARY_N5",)),
            ('{"data":{"password":"CANARY_N6"}}', ("CANARY_N6",)),
            (
                '{"request":{"db_password":"CANARY_N7",'
                '"nested":{"client_secret":"CANARY_N8"}}}',
                ("CANARY_N7", "CANARY_N8"),
            ),
            ("outer=inner=client_secret=CANARY_N9", ("CANARY_N9",)),
            ("payload=token=ZVEHXO_D4", ("ZVEHXO_D4",)),
            ("note=https://example.com/a?token=CANARY_N10", ("CANARY_N10",)),
            (
                '{"auth":{"access_token":"QHGQRT_Q6"},"note":"ok"}',
                ("QHGQRT_Q6",),
            ),
        ]
        for sample, canaries in cases:
            for cleaned in (
                analysis_contract.sanitize_log_text(sample, limit=500),
                analysis_contract.sanitize_error_summary(sample, limit=500),
            ):
                for canary in canaries:
                    self.assertNotIn(canary, cleaned, (sample, cleaned))
                self.assertTrue(
                    "<redacted>" in cleaned or "<url>" in cleaned,
                    (sample, cleaned),
                )

    def test_no_path_url_with_at_in_query_or_fragment_keeps_host(self) -> None:
        query_only = analysis_contract.sanitize_url_for_log(
            "https://example.com?email=user@example.com/profile"
        )
        self.assertTrue(query_only.startswith("https://example.com?"))
        self.assertIn("email=<redacted>", query_only)
        self.assertNotIn("user@", query_only)
        fragment_only = analysis_contract.sanitize_url_for_log(
            "https://example.com#@frag.example/x"
        )
        self.assertEqual(fragment_only, "https://example.com")
        log_text = analysis_contract.sanitize_log_text(
            "open https://example.com?email=user@example.com/profile failed",
            limit=500,
        )
        self.assertIn("https://example.com?email=<redacted>", log_text)
        self.assertIn("failed", log_text)
        malformed = analysis_contract.sanitize_url_for_log(
            "https://user:pass?@host.example/path"
        )
        self.assertEqual(malformed, "https://host.example/path")

    def test_schemeless_relative_queries_and_ascii_comma_boundary(self) -> None:
        log_text = analysis_contract.sanitize_log_text(
            "GET api/path?id=CANARY_API 抓取失败", limit=500
        )
        self.assertNotIn("CANARY_API", log_text)
        self.assertIn("api/path?id=<redacted>", log_text)
        self.assertIn("抓取失败", log_text)
        error_text = analysis_contract.sanitize_error_summary(
            "请求 api/path?token=SRAYRO_TX6 失败", limit=500
        )
        self.assertNotIn("SRAYRO_TX6", error_text)
        self.assertIn("api/path?token=<redacted>", error_text)
        self.assertIn("失败", error_text)
        comma_log = analysis_contract.sanitize_log_text(
            "GET https://host.example/a?token=CANARY_COMMA,失败", limit=500
        )
        self.assertNotIn("CANARY_COMMA", comma_log)
        self.assertIn("https://host.example/a?token=<redacted>,失败", comma_log)
        comma_error = analysis_contract.sanitize_error_summary(
            "see https://host.example/a?token=CANARY_COMMAE,失败", limit=500
        )
        self.assertNotIn("CANARY_COMMAE", comma_error)
        self.assertIn("<url>,失败", comma_error)


if __name__ == "__main__":
    unittest.main()
