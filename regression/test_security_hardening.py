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

    def test_netguard_rejects_invalid_port(self) -> None:
        from gne.netguard import UnsafeUrlError, ensure_url_allowed

        for bad in ("https://8.8.8.8:abc/", "https://8.8.8.8:0/"):
            with self.subTest(url=bad), self.assertRaises(UnsafeUrlError):
                ensure_url_allowed(bad)
        ensure_url_allowed("https://8.8.8.8/")

    def test_api_url_validator_does_not_trust_base_url(self) -> None:
        validator = news_crawler._api_url_validator(
            {"url": "https://8.8.8.8/api/list", "base_url": "http://10.0.0.5"}
        )
        validator("https://8.8.8.8/api/list")
        with self.assertRaises(ValueError):
            validator("http://10.0.0.5/internal")

    def test_api_item_url_template_quotes_id(self) -> None:
        settings = news_crawler._api_settings(
            {
                "name": "s",
                "api": {
                    "items_path": "data",
                    "url_field": "",
                    "url_template": "https://example.com/detail/{id}",
                    "id_field": "id",
                },
            }
        )
        assert settings is not None
        entry = news_crawler._api_item_to_entry(
            {"id": "a/b?c", "name": "T"}, settings, {"name": "s"}, "Asia/Shanghai"
        )
        assert entry is not None
        self.assertEqual(entry["url"], "https://example.com/detail/a%2Fb%3Fc")

    def test_api_detail_strips_sensitive_headers_across_origin(self) -> None:
        settings = news_crawler._api_settings(
            {
                "name": "s",
                "api": {
                    "url": "https://api.example.com/list",
                    "items_path": "data",
                    "detail_url": "https://detail.example.com/api/detail/{id}",
                    "headers": {
                        "Authorization": "Bearer secret",
                        "Cookie": "sid=1",
                        "X-Trace": "ok",
                    },
                },
            }
        )
        assert settings is not None
        entry = {"title": "T", "url": "https://example.com/p", "content": "", "images": []}
        with mock.patch(
            "url_extract.fetch_json", return_value={"content": "<p>详情正文</p>"}
        ) as fetch:
            news_crawler._api_fill_detail(entry, {"id": "a/b?c"}, settings, lambda _url: None)
        self.assertEqual(
            fetch.call_args.args[0],
            "https://detail.example.com/api/detail/a%2Fb%3Fc",
        )
        self.assertEqual(fetch.call_args.kwargs["headers"], {"X-Trace": "ok"})
        self.assertEqual(entry["content"], "详情正文")

    def test_find_next_page_skips_malformed_href_candidate(self) -> None:
        html = (
            '<a id="next" href="https://[invalid/path" '
            "onclick=\"location.href='page2.html'\">下一页</a>"
        )
        result = news_crawler._find_next_page_url(
            html,
            "https://example.com/news/index.html",
            {"name": "x"},
            {"next_url_xpath": "//a[@id='next']"},
        )
        self.assertEqual(result, "https://example.com/news/page2.html")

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
        self.assertIn("_PinnedHTTPHandler", names)

    def test_article_fetch_with_proxy_keeps_proxy_and_pins_non_proxied_hops(self) -> None:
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
        args = opener.call_args.args
        names = [type(item).__name__ for item in args]
        # 保留环境代理（ProxyHandler(None) 读取 getproxies()），同时装上 pinned
        # handler 逐跳判断：命中代理的跳走代理，重定向后未命中代理的跳仍钉扎连接 IP。
        self.assertIn("ProxyHandler", names)
        proxy_handler = next(item for item in args if isinstance(item, urllib.request.ProxyHandler))
        self.assertEqual(getattr(proxy_handler, "proxies", None), {"https": "http://127.0.0.1:8888"})
        self.assertIn("_PinnedHTTPSHandler", names)
        self.assertIn("_PinnedHTTPHandler", names)
        self.assertIn("_ValidatingRedirectHandler", names)

    def test_pinned_handlers_pin_direct_hops_and_pass_proxied_hops(self) -> None:
        # 逐跳判断：未设置代理的请求走 pinned 连接（连接层按真实 IP 校验）；
        # 经 ProxyHandler 改写过的请求（HTTP 代理改写 selector、HTTPS 代理设置
        # _tunnel_host）直接交给普通连接对象，由代理去连目标。
        validator = lambda _url: None  # noqa: E731
        direct = urllib.request.Request("https://example.com/a")
        tunneled = urllib.request.Request("https://example.com/a")
        tunneled.set_proxy("127.0.0.1:8888", "http")
        http_direct = urllib.request.Request("http://example.com/a")
        http_proxied = urllib.request.Request("http://example.com/a")
        http_proxied.set_proxy("127.0.0.1:8888", "http")
        self.assertFalse(url_extract._request_is_proxied(direct))
        self.assertTrue(url_extract._request_is_proxied(tunneled))
        self.assertFalse(url_extract._request_is_proxied(http_direct))
        self.assertTrue(url_extract._request_is_proxied(http_proxied))

        seen: list[tuple[object, object, object]] = []
        https_handler = url_extract._PinnedHTTPSHandler(validator, url_extract._SSL_CONTEXT)
        http_handler = url_extract._PinnedHTTPHandler(validator)

        def fake_https_do_open(http_class, req, **kw):  # noqa: ANN001
            seen.append((http_class, kw.get("context"), req))
            return object()

        def fake_http_do_open(http_class, req, **kw):  # noqa: ANN001
            seen.append((http_class, None, req))
            return object()

        with mock.patch.object(https_handler, "do_open", side_effect=fake_https_do_open):
            https_handler.https_open(direct)
            https_handler.https_open(tunneled)
        with mock.patch.object(http_handler, "do_open", side_effect=fake_http_do_open):
            http_handler.http_open(http_direct)
            http_handler.http_open(http_proxied)
        # 直连跳：pinned 连接类 + SSL 上下文；经代理跳：普通连接类。
        self.assertTrue(callable(seen[0][0]) and seen[0][1] is not None)
        self.assertIs(seen[1][0], url_extract.http.client.HTTPSConnection)
        self.assertTrue(callable(seen[2][0]))
        self.assertIs(seen[3][0], url_extract.http.client.HTTPConnection)

    def test_pin_connection_true_disables_environment_proxy(self) -> None:
        # API extract / 列表页等 pin_connection=True 的路径不读环境代理：
        # 显式传 ProxyHandler({})，即使环境里配了代理也直连并校验真实 IP。
        with (
            mock.patch.object(
                url_extract.urllib.request,
                "getproxies",
                return_value={"https": "http://127.0.0.1:8888"},
            ),
            mock.patch.object(url_extract.urllib.request, "build_opener") as opener,
        ):
            opener.return_value.open.side_effect = OSError("boom")
            with self.assertRaises(OSError):
                url_extract.fetch_html("https://example.com/a", url_validator=lambda _url: None)
        args = opener.call_args.args
        proxy_handler = next(item for item in args if isinstance(item, urllib.request.ProxyHandler))
        self.assertEqual(getattr(proxy_handler, "proxies", None), {})

    def test_proxy_detection_is_scheme_specific(self) -> None:
        with mock.patch.object(url_extract.urllib.request, "getproxies", return_value={"no": "x"}):
            self.assertFalse(url_extract._uses_environment_proxy("https://example.com/a"))
        with mock.patch.object(url_extract.urllib.request, "getproxies", return_value={"http": "http://proxy:1"}):
            self.assertFalse(url_extract._uses_environment_proxy("https://example.com/a"))
        with (
            mock.patch.object(
                url_extract.urllib.request, "getproxies", return_value={"https": "http://proxy:1"}
            ),
            mock.patch.object(url_extract.urllib.request, "proxy_bypass", return_value=False) as bypass,
        ):
            self.assertTrue(url_extract._uses_environment_proxy("https://example.com/a"))
        bypass.assert_called_with("example.com")
        with (
            mock.patch.object(
                url_extract.urllib.request, "getproxies", return_value={"https": "http://proxy:1"}
            ),
            mock.patch.object(url_extract.urllib.request, "proxy_bypass", return_value=False) as bypass,
        ):
            self.assertTrue(
                url_extract._uses_environment_proxy("https://example.com:8443/a")
            )
        bypass.assert_called_with("example.com:8443")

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

    def test_admin_managed_list_url_is_strict_without_affecting_manual_list_urls(self) -> None:
        source = {
            "name": "x",
            "list_url": "http://admin.example/list/",
            "list_urls": ["http://10.0.0.5/manual"],
            "item_xpath": "//li",
            "_admin_managed_list_url": "http://admin.example/list/",
        }
        for factory in (
            news_crawler._pagination_url_validator,
            news_crawler._article_url_validator,
        ):
            validator = factory(source)
            validator("http://10.0.0.5/manual")
            validate_connection = validator.validate_connection  # type: ignore[attr-defined]
            validate_connection("10.0.0.5", "10.0.0.5", 80, "http")
            validate_connection("admin.example", "8.8.8.8", 80, "http")
            with self.assertRaises(ValueError):
                validate_connection("admin.example", "10.1.2.3", 80, "http")
            with mock.patch.object(
                news_crawler.socket,
                "getaddrinfo",
                return_value=[(0, 0, 0, "", ("10.1.2.3", 0))],
            ):
                with self.assertRaises(ValueError):
                    validator("http://admin.example/list/")
                validator("http://10.0.0.5/manual")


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

    def test_iso_week_year_format_is_treated_as_explicit_year(self) -> None:
        parsed = news_crawler.parse_datetime("2020-W01-1", "%G-W%V-%u", "Asia/Shanghai")
        assert parsed is not None
        self.assertEqual((parsed.year, parsed.month, parsed.day), (2019, 12, 30))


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
        for bad in ("https://8.8.8.8:abc/", "https://8.8.8.8:0/"):
            with self.subTest(url=bad), self.assertRaises(HTTPException) as ctx:
                _validate_admin_list_url(bad, settings)
            self.assertEqual(ctx.exception.status_code, 400)
        _validate_admin_list_url("https://8.8.8.8:8443/", settings)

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
            self.assertEqual(data[0]["published_at"], "2026-11-04T16:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
