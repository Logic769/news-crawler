"""Regression tests for the security/correctness hardening patch."""

from __future__ import annotations

import datetime as dt
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import html_sanitize
import news_crawler
import url_extract
from gne import GeneralNewsExtractor, NoContentException


class SchemeAndValidatorTest(unittest.TestCase):
    def test_parse_list_items_skips_non_http_scheme(self) -> None:
        html = (
            "<ul>"
            '<li><a href="file:///etc/passwd">bad</a></li>'
            '<li><a href="https://example.com/a">ok</a></li>'
            "</ul>"
        )
        items = news_crawler.parse_list_items(
            html,
            {
                "name": "x",
                "item_xpath": "//li",
                "title_xpath": ".//a",
                "url_xpath": ".//a/@href",
                "timezone": "Asia/Shanghai",
            },
            "https://example.com/list",
        )
        self.assertEqual([item["url"] for item in items], ["https://example.com/a"])

    def test_api_item_rejects_file_url(self) -> None:
        settings = {
            "title_field": "title",
            "url_field": "url",
            "url_template": "",
            "id_field": "id",
            "base_url": "https://example.com/",
            "date_field": "date",
            "date_format": None,
            "content_field": "content",
            "content_is_html": False,
        }
        result = news_crawler._api_item_to_entry(
            {"title": "bad", "url": "file:///etc/passwd"}, settings, {"name": "x"}, "Asia/Shanghai"
        )
        self.assertIsNone(result)

    def test_websocket_validation_url_maps_scheme(self) -> None:
        self.assertEqual(
            url_extract._websocket_validation_url("wss://example.com/ws?q=1"),
            "https://example.com/ws?q=1",
        )
        self.assertEqual(
            url_extract._websocket_validation_url("ws://example.com/socket"),
            "http://example.com/socket",
        )
        self.assertIsNone(url_extract._websocket_validation_url("file:///etc/passwd"))

    def test_article_fetch_forwards_validator_and_keeps_proxy_mode(self) -> None:
        def validator(_url: str) -> None:
            return None

        with mock.patch.object(news_crawler, "fetch_html", return_value="<html></html>") as fetch:
            fetched = news_crawler.fetch_article_html(
                "https://example.com/a", url_validator=validator
            )
        self.assertEqual(fetched, ("<html></html>", False))
        fetch.assert_called_once_with(
            "https://example.com/a", url_validator=validator, pin_connection=False
        )

    def test_fetch_html_rejects_file_url_and_calls_initial_validator(self) -> None:
        with self.assertRaises(ValueError):
            url_extract.fetch_html("file:///etc/passwd")
        called: list[str] = []

        def reject(target: str) -> None:
            called.append(target)
            raise ValueError("blocked by validator")

        with self.assertRaisesRegex(ValueError, "blocked by validator"):
            url_extract.fetch_html("https://example.com/a", url_validator=reject)
        self.assertEqual(called, ["https://example.com/a"])

    def test_article_fetch_without_proxy_still_pins_connection(self) -> None:
        with (
            mock.patch.object(url_extract.urllib.request, "getproxies", return_value={}),
            mock.patch.object(url_extract.urllib.request, "build_opener") as opener,
        ):
            opener.return_value.open.side_effect = OSError("boom")
            with self.assertRaises(OSError):
                url_extract.fetch_html(
                    "https://example.com/a",
                    url_validator=lambda _url: None,
                    pin_connection=False,
                )
        names = [type(item).__name__ for item in opener.call_args.args]
        self.assertIn("ProxyHandler", names)
        self.assertIn("_PinnedHTTPSHandler", names)

    def test_article_fetch_with_proxy_keeps_proxy_path(self) -> None:
        with (
            mock.patch.object(
                url_extract.urllib.request,
                "getproxies",
                return_value={"https": "http://127.0.0.1:8888"},
            ),
            mock.patch.object(url_extract.urllib.request, "proxy_bypass", return_value=False),
            mock.patch.object(url_extract.urllib.request, "build_opener") as opener,
        ):
            opener.return_value.open.side_effect = OSError("boom")
            with self.assertRaises(OSError):
                url_extract.fetch_html(
                    "https://example.com/a",
                    url_validator=lambda _url: None,
                    pin_connection=False,
                )
        names = [type(item).__name__ for item in opener.call_args.args]
        self.assertNotIn("_PinnedHTTPSHandler", names)
        self.assertIn("_ValidatingRedirectHandler", names)
        self.assertIn("HTTPSHandler", names)

    def test_proxy_detection_is_scheme_specific(self) -> None:
        with mock.patch.object(url_extract.urllib.request, "getproxies", return_value={"no": "x"}):
            self.assertFalse(url_extract._uses_environment_proxy("https://example.com/a"))
        with mock.patch.object(url_extract.urllib.request, "getproxies", return_value={"http": "http://proxy:1"}):
            self.assertFalse(url_extract._uses_environment_proxy("https://example.com/a"))
        with (
            mock.patch.object(
                url_extract.urllib.request, "getproxies", return_value={"https": "http://proxy:1"}
            ),
            mock.patch.object(url_extract.urllib.request, "proxy_bypass", return_value=False),
        ):
            self.assertTrue(url_extract._uses_environment_proxy("https://example.com/a"))

    def test_fetch_json_rejects_file_url(self) -> None:
        with self.assertRaises(ValueError):
            url_extract.fetch_json("file:///etc/passwd")

    def test_opener_has_no_file_ftp_or_data_handlers(self) -> None:
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=url_extract._SSL_CONTEXT)
        )
        handlers = opener.handlers  # type: ignore[attr-defined]
        self.assertTrue(any(isinstance(h, urllib.request.FileHandler) for h in handlers))
        url_extract._strip_non_http_handlers(opener)
        handlers_after = opener.handlers  # type: ignore[attr-defined]
        forbidden = (urllib.request.FileHandler, urllib.request.FTPHandler, urllib.request.DataHandler)
        self.assertFalse(any(isinstance(h, forbidden) for h in handlers_after))
        self.assertNotIn("file", opener.handle_open)  # type: ignore[attr-defined]
        self.assertNotIn("ftp", opener.handle_open)  # type: ignore[attr-defined]
        self.assertNotIn("data", opener.handle_open)  # type: ignore[attr-defined]

    def test_redirect_strips_custom_credential_headers(self) -> None:
        req = urllib.request.Request(
            "https://api.example.com/list",
            headers={"X-API-Key": "secret", "X-Token": "tok", "X-Trace": "keep"},
            method="GET",
        )
        handler = url_extract._ValidatingRedirectHandler(lambda _url: None)
        new_req = handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example.net/x")
        assert new_req is not None
        names = {name.lower() for name in list(new_req.headers) + list(new_req.unredirected_hdrs)}
        self.assertNotIn("x-api-key", names)
        self.assertNotIn("x-token", names)
        self.assertIn("x-trace", names)

    def test_trusted_validator_connection_check_rejects_dns_rebinding(self) -> None:
        source = {
            "name": "x",
            "list_url": "http://intranet.example/list/",
            "item_xpath": "//li",
        }
        validator = news_crawler._pagination_url_validator(source)
        validate_connection = validator.validate_connection  # type: ignore[attr-defined]
        validate_connection("intranet.example", "10.1.2.3", 80, "http")
        with self.assertRaises(ValueError):
            validate_connection("evil.example", "10.1.2.3", 80, "http")
        validate_connection("evil.example", "8.8.8.8", 80, "http")
        with self.assertRaises(ValueError):
            validate_connection("evil.example", "8.8.8.8", 8080, "http")

    def test_admin_managed_host_cannot_rebind_to_private_ip(self) -> None:
        source = {
            "name": "x",
            "list_url": "http://admin.example/list/",
            "item_xpath": "//li",
            "_admin_managed": True,
        }
        validator = news_crawler._pagination_url_validator(source)
        validate_connection = validator.validate_connection  # type: ignore[attr-defined]
        with self.assertRaises(ValueError):
            validate_connection("admin.example", "10.1.2.3", 80, "http")
        validate_connection("admin.example", "8.8.8.8", 80, "http")


class DateFormatTest(unittest.TestCase):
    def test_yearless_date_format_is_not_1900(self) -> None:
        parsed = news_crawler.parse_datetime("09-30", "%m-%d", "Asia/Shanghai")
        assert parsed is not None
        self.assertNotEqual(parsed.year, 1900)
        self.assertEqual((parsed.month, parsed.day), (9, 30))

    def test_yearless_leap_day_format_uses_reference_year(self) -> None:
        parsed = news_crawler.parse_datetime(
            "0229", "%m%d", "Asia/Shanghai", reference_year=2028, allow_future=True
        )
        assert parsed is not None
        self.assertEqual((parsed.year, parsed.month, parsed.day), (2028, 2, 29))

    def test_deadline_leap_day_after_reference_year(self) -> None:
        reference = dt.datetime(2028, 3, 1, tzinfo=news_crawler.get_timezone("Asia/Shanghai"))
        parsed = news_crawler.parse_deadline_after("2月29日", None, reference, "Asia/Shanghai")
        assert parsed is not None
        self.assertEqual((parsed.year, parsed.month, parsed.day), (2032, 2, 29))


class SanitizerAndExtractorTest(unittest.TestCase):
    def test_malformed_url_does_not_raise(self) -> None:
        cleaned = html_sanitize.sanitize_body_html('<a href="http://[">x</a>')
        self.assertNotIn("href", cleaned)

    def test_doctype_document_does_not_raise(self) -> None:
        self.assertEqual(
            html_sanitize.sanitize_body_html("<!doctype html><html><head></head></html>"), ""
        )

    def test_empty_html_is_no_content(self) -> None:
        with self.assertRaises(NoContentException):
            GeneralNewsExtractor().extract("")

    def test_jsonld_non_string_fields_do_not_crash(self) -> None:
        html = (
            "<html><head><title>Test title - Site</title>"
            '<script type="application/ld+json">'
            '{"@type":"NewsArticle","headline":{"a":1,"b":2,"c":3,"d":4},'
            '"author":{"name":123}}</script></head>'
            "<body><article><p>正文内容足够长用来验证抽取</p></article></body></html>"
        )
        result = GeneralNewsExtractor().extract(html)
        self.assertIsInstance(result["title"], str)

    def test_author_xpath_element_is_supported(self) -> None:
        html = "<html><body><span class='author'>张三</span><p>正文</p></body></html>"
        result = GeneralNewsExtractor().extract(html, author_xpath="//span[@class='author']")
        self.assertEqual(result["author"], "张三")

    def test_container_mode_keeps_comment_tail(self) -> None:
        result = url_extract._extract_container_content(
            '<div id="c"><p>前<!--x-->后</p></div>', "https://example.com", '//*[@id="c"]'
        )
        assert result is not None
        self.assertIn("后", result["content"])

    def test_short_content_allowed_when_browser_disabled(self) -> None:
        html = (
            "<html><body><article><p>短短一段刚刚超过一百字的新闻正文，用于验证浏览器回退被禁用时不会"
            "把已经抽到的短正文直接丢掉。这里再加一点文字让正文能被密度算法选中。更多文字在这里。</p>"
            "</article></body></html>"
        )
        result = url_extract.extract_from_html(
            html, "https://example.com/a", GeneralNewsExtractor(), allow_browser=False
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertTrue(result["content"])

    def test_loading_placeholder_still_rejected_when_browser_disabled(self) -> None:
        class _FakeExtractor:
            def extract(self, _html: str, **_kwargs: object) -> dict[str, object]:
                return {
                    "title": "t",
                    "content": "正在加载中",
                    "images": [],
                    "body_html": "",
                }

        result = url_extract.extract_from_html(
            "<html></html>",
            "https://example.com/a",
            _FakeExtractor(),  # type: ignore[arg-type]
            allow_browser=False,
        )
        self.assertIsNone(result)


class AdminConfigValidationTest(unittest.TestCase):
    def test_admin_list_url_rejects_private_host(self) -> None:
        from fastapi import HTTPException

        from news_api.app import _validate_admin_list_url
        from news_api.settings import Settings

        settings = Settings(allow_private_urls=False)
        with self.assertRaises(HTTPException):
            _validate_admin_list_url("http://127.0.0.1/", settings)
        _validate_admin_list_url("https://8.8.8.8/", settings)

    def test_dockerignore_blocks_local_secret_files(self) -> None:
        lines = (Path(__file__).resolve().parents[1] / ".dockerignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(".env", lines)
        self.assertIn(".env.*", lines)
        self.assertIn("**/.env", lines)
        self.assertIn("sources.local.json", lines)
        self.assertIn("*.pem", lines)
        self.assertIn("*.key", lines)


class PublishedAtUtcTest(unittest.TestCase):
    def test_stored_utc_column_is_used(self) -> None:
        from news_api.db import query_articles

        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db)
            try:
                news_crawler.save_article(
                    conn,
                    "s",
                    "https://example.com/a",
                    title="t",
                    publish_time="2026-11-05 00:00:00",
                    timezone="Asia/Shanghai",
                    content="正文" * 60,
                    status="ok",
                )
                conn.execute("UPDATE articles SET timezone = NULL, publish_time_utc = '2026-11-04 16:00:00'")
                conn.commit()
            finally:
                conn.close()
            data, _meta = query_articles(
                db,
                status="all",
                source=None,
                published_from=None,
                published_to=None,
                deadline_from=None,
                deadline_to=None,
                q=None,
                page=1,
                page_size=20,
                order="published_desc",
                include_content=False,
                timezones={},
                default_tz="UTC",
            )
            self.assertEqual(data[0]["published_at_utc"], "2026-11-04T16:00:00Z")


if __name__ == "__main__":
    unittest.main()
