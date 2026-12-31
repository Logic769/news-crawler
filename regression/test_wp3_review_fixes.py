"""WP3 审查修复回归：锁共享/脱敏/Compose 白名单/来源退避/调度边界。"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

import yaml

import analysis_contract
import news_crawler
import scheduler
from file_lock import FileLock
from news_api import tasks
from news_api.settings import Settings


def _write_config(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "workers": 1,
                "days": 3,
                "timezone": "Asia/Shanghai",
                "sources": [
                    {
                        "name": "s",
                        "list_url": "https://example.com/list",
                        "item_xpath": "//li",
                        "title_xpath": ".//a",
                        "url_xpath": ".//a/@href",
                        "timezone": "Asia/Shanghai",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def _scheduler_args(tmp: str, **overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "db": str(Path(tmp) / "news.db"),
        "config": str(Path(tmp) / "sources.json"),
        "days": 3,
        "lock_file": str(Path(tmp) / ".crawl.lock"),
        "insight_url": "http://insight.invalid",
        "insight_api_key": "",
        "analyze_limit": 1000,
        "lock_retry_seconds": 60,
        "scheduler_backoff_base": 30.0,
        "scheduler_backoff_max": 3600.0,
        "outbox_drain": False,
        "outbox_interval": 60,
        "outbox_max_batches": 1,
        "legacy_trigger": None,
        "times": "09:00,15:00",
        "timezone": "Asia/Shanghai",
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _empty_collected() -> dict[str, object]:
    return {"items": [], "pages": 1, "page_urls": [], "stop_reason": "cutoff"}


def _http_error(code: int, headers: dict[str, str] | None = None) -> urllib.error.HTTPError:
    message = Message()
    for key, value in (headers or {}).items():
        message[key] = value
    return urllib.error.HTTPError("https://example.com/list?token=SECRET", code, "err", message, None)


def _ledger_rows(db_path: str, table: str) -> list[dict[str, object]]:
    conn = news_crawler.init_db(db_path)
    try:
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()
        cols = [d[0] for d in conn.execute(f"SELECT * FROM {table} LIMIT 0").description]
        return [dict(zip(cols, row, strict=False)) for row in rows]
    finally:
        conn.close()


def _init_run(db_path: str, run_id: str, planned: int = 1) -> None:
    conn = news_crawler.init_db(db_path)
    try:
        news_crawler.create_crawl_run(
            conn,
            run_id,
            namespace="news",
            trigger="manual",
            planned_sources=planned,
        )
    finally:
        conn.close()


class SharedCrawlLockTests(unittest.TestCase):
    def test_api_crawl_blocked_while_scheduler_lock_held_then_runs_after_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "sources.json"
            _write_config(config_path)
            db_path = str(Path(tmp) / "news.db")
            lock_path = Path(tmp) / ".crawl.lock"
            settings = Settings(
                db_path=db_path,
                config_path=str(config_path),
                timezone="Asia/Shanghai",
                crawl_lock_file=str(lock_path),
            )
            holder = FileLock(lock_path)
            self.assertTrue(holder.acquire())
            try:
                with mock.patch.object(
                    news_crawler, "collect_list_entries_detailed"
                ) as collect, mock.patch.object(news_crawler, "close_thread_browser"):
                    result = tasks.execute_crawl({}, settings, job_id="job-lock")
                    collect.assert_not_called()
                self.assertEqual(result["status"], "skipped")
                self.assertEqual(result["reason"], "crawl_locked")
                self.assertEqual(result["sources"], [])
                self.assertEqual(result["totals"], {})
                run = _ledger_rows(db_path, "crawl_runs")[0]
                self.assertEqual(run["trigger"], "api_job")
                self.assertEqual(run["trigger_ref"], "job-lock")
                self.assertEqual(run["status"], "skipped")
                self.assertEqual(run["error_category"], "locked")
                self.assertEqual(run["exit_code"], 1)
            finally:
                holder.release()
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", return_value=_empty_collected()
            ) as collect, mock.patch.object(news_crawler, "close_thread_browser"):
                result2 = tasks.execute_crawl({}, settings, job_id="job-lock")
                self.assertEqual(collect.call_count, 1)
            self.assertNotEqual(result2.get("status"), "skipped")
            run2 = next(
                row for row in _ledger_rows(db_path, "crawl_runs")
                if row["run_id"] == result2["run_id"]
            )
            self.assertEqual(run2["status"], "succeeded")
            self.assertEqual(run2["trigger_ref"], "job-lock")
            probe = FileLock(lock_path)
            self.assertTrue(probe.acquire())
            probe.release()

    def test_scheduler_blocked_while_api_crawl_lock_held(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "sources.json"
            _write_config(config_path)
            args = _scheduler_args(tmp)
            news_crawler.init_db(args.db).close()
            holder = FileLock(Path(args.lock_file))
            self.assertTrue(holder.acquire())
            try:
                with mock.patch.object(scheduler.subprocess, "Popen") as popen:
                    code = scheduler.execute_once(
                        args,
                        trigger="schedule",
                        schedule_key="2026-12-30T01:00:00.000Z",
                    )
                    self.assertEqual(code, 1)
                    popen.assert_not_called()
            finally:
                holder.release()
            run = _ledger_rows(args.db, "crawl_runs")[0]
            self.assertEqual(run["status"], "skipped")
            self.assertEqual(run["error_category"], "locked")


class SanitizeReviewTests(unittest.TestCase):
    def test_authorization_bearer_basic_cookie_set_cookie_and_tokens_fully_redacted(self) -> None:
        bearer_token = "tok" + "en-abc123"
        basic_token = "dXNl" + "cjpwYXNz"
        proxy_token = "prox" + "ytoken999"
        cookie_value = "sec" + "retcookie"
        csrf_value = "sec" + "retcsrf"
        set_cookie_value = "setcook" + "ieval"
        xkey = "xkey-sec" + "ret-123"
        multiline_token = "multi" + "line-token"
        standalone_token = "stand" + "alone-token-456"
        raw_token = "raw-" + "token-value"
        cases = [
            "Authorization: Bearer " + bearer_token,
            "authorization=Basic " + basic_token,
            "Proxy-Authorization: Bearer " + proxy_token,
            "Cookie: sid=" + cookie_value + "; csrf=" + csrf_value,
            "Set-Cookie: sid=" + set_cookie_value + "; Path=/; HttpOnly",
            "X-API-Key: " + xkey,
            "before\nAuthorization: Bearer " + multiline_token + "\nafter",
            "prefix Bearer " + standalone_token + " suffix",
            "token: " + raw_token + " rest",
        ]
        forbidden = [
            bearer_token, basic_token, proxy_token, cookie_value, csrf_value,
            set_cookie_value, xkey, multiline_token, standalone_token, raw_token,
        ]
        for sample in cases:
            with self.subTest(sample=sample):
                cleaned = analysis_contract.sanitize_error_summary(sample)
                for secret in forbidden:
                    self.assertNotIn(secret, cleaned)
                self.assertIn("<redacted>", cleaned)
        multiline = analysis_contract.sanitize_error_summary(
            "before\nAuthorization: Bearer t0k3n\nafter"
        )
        self.assertIn("before", multiline)
        self.assertIn("after", multiline)
        self.assertNotIn("t0k3n", multiline)
        header = analysis_contract.header_value({"Retry-After": "9"}, "retry-after")
        self.assertEqual(header, "9")
        lower = analysis_contract.header_value({"retry-after": "7"}, "Retry-After")
        self.assertEqual(lower, "7")

    def test_run_source_error_summary_and_article_error_do_not_leak_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            conn.close()
            _init_run(db_path, "r1")
            _init_run(db_path, "r2")
            source = {"name": "s", "list_url": "https://example.com/list"}
            with mock.patch.object(
                news_crawler,
                "collect_list_entries_detailed",
                side_effect=RuntimeError(
                    "Authorization: Bearer OUTERTOKEN Cookie: sid=OUTERCOOKIE"
                ),
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                _, counts = news_crawler.run_source(
                    source, {"timezone": "Asia/Shanghai"}, db_path,
                    dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc), False, 0,
                    run_id="r1", namespace="news",
                )
            self.assertEqual(counts["error"], 1)
            row = _ledger_rows(db_path, "crawl_run_sources")[0]
            serialized = json.dumps(row, ensure_ascii=False)
            self.assertNotIn("OUTERTOKEN", serialized)
            self.assertNotIn("OUTERCOOKIE", serialized)
            entry = {"title": "t", "url": "https://example.com/a?token=SECRETURL"}
            collected = {"items": [entry], "pages": 1, "page_urls": [], "stop_reason": "done"}
            source2 = {"name": "s2", "list_url": "https://example.com/list"}
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", return_value=collected
            ), mock.patch.object(
                news_crawler,
                "process_entry",
                side_effect=RuntimeError(
                    "Authorization: Bearer ENTRYTOKEN Cookie: sid=ENTRYCOOKIE"
                ),
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                news_crawler.run_source(
                    source2, {"timezone": "Asia/Shanghai"}, db_path,
                    dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc), False, 0,
                    run_id="r2", namespace="news",
                )
            conn = news_crawler.init_db(db_path)
            try:
                error_text = conn.execute(
                    "SELECT error FROM articles WHERE source = 's2'"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertNotIn("ENTRYTOKEN", error_text)
            self.assertNotIn("ENTRYCOOKIE", error_text)
            self.assertNotIn("SECRETURL", error_text)


class ComposeWhitelistTests(unittest.TestCase):
    def test_compose_whitelists_namespace_and_outbox_options_consistently(self) -> None:
        compose = yaml.safe_load(
            Path("docker-compose.yml").read_text(encoding="utf-8")
        )
        services = compose["services"]
        api_env = services["api"]["environment"]
        scheduler_env = services["scheduler"]["environment"]
        crawler_env = services["crawler"]["environment"]
        self.assertIn("NEWS_NAMESPACE", api_env)
        self.assertIn("CRAWL_LOCK_FILE", api_env)
        self.assertIn("NEWS_NAMESPACE", scheduler_env)
        self.assertIn("CRAWL_LOCK_FILE", scheduler_env)
        self.assertIn("NEWS_NAMESPACE", crawler_env)
        self.assertEqual(api_env["NEWS_NAMESPACE"], scheduler_env["NEWS_NAMESPACE"])
        self.assertEqual(api_env["NEWS_NAMESPACE"], crawler_env["NEWS_NAMESPACE"])
        self.assertEqual(api_env["CRAWL_LOCK_FILE"], scheduler_env["CRAWL_LOCK_FILE"])
        for key in (
            "OUTBOX_DRAIN_ENABLED",
            "OUTBOX_DRAIN_MAX_BATCHES",
            "OUTBOX_DRAIN_INTERVAL_SECONDS",
            "OUTBOX_DRAIN_BATCH_SIZE",
            "OUTBOX_LEASE_SECONDS",
            "OUTBOX_BACKOFF_BASE_SECONDS",
            "OUTBOX_BACKOFF_MAX_SECONDS",
            "OUTBOX_MAX_ATTEMPTS",
            "OUTBOX_TIMEOUT_SECONDS",
            "OUTBOX_JITTER_RATIO",
            "OUTBOX_INGEST_PATH",
            "OUTBOX_LOCK_FILE",
        ):
            self.assertIn(key, scheduler_env)
        self.assertIn("/v1/ingest/articles", str(scheduler_env["OUTBOX_INGEST_PATH"]))
        readme = Path("README.md").read_text(encoding="utf-8")
        for name in (
            "NEWS_NAMESPACE",
            "CRAWL_LOCK_FILE",
            "OUTBOX_JITTER_RATIO",
            "OUTBOX_INGEST_PATH",
            "CRAWL_SOURCE_LEASE_SECONDS",
        ):
            self.assertIn(name, readme)


class SourceFetchClassificationTests(unittest.TestCase):
    def test_list_429_and_403_keep_category_retry_after_and_backoff(self) -> None:
        for code, expected_category, headers in (
            (429, "rate_limit", {"Retry-After": "120"}),
            (403, "auth", None),
        ):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                db_path = str(Path(tmp) / "news.db")
                news_crawler.init_db(db_path).close()
                _init_run(db_path, "r1")
                source = {"name": "s", "list_url": "https://example.com/list"}
                with mock.patch.object(
                    news_crawler,
                    "fetch_html",
                    side_effect=_http_error(code, headers),
                ), mock.patch.object(
                    news_crawler, "fetch_html_with_browser", return_value=None
                ), mock.patch.object(news_crawler, "close_thread_browser"):
                    _, counts = news_crawler.run_source(
                        source,
                        {"timezone": "Asia/Shanghai"},
                        db_path,
                        dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
                        False,
                        0,
                        run_id="r1",
                        namespace="news",
                    )
                self.assertEqual(counts["error"], 1)
                row = _ledger_rows(db_path, "crawl_run_sources")[0]
                self.assertEqual(row["status"], "failed")
                self.assertEqual(row["error_category"], expected_category)
                state = _ledger_rows(db_path, "crawl_source_state")[0]
                self.assertEqual(state["consecutive_failures"], 1)
                self.assertEqual(state["last_error_category"], expected_category)
                earliest = analysis_contract.parse_utc(str(state["next_earliest_at"]))
                assert earliest is not None
                delta = (earliest - analysis_contract.utc_now()).total_seconds()
                if expected_category == "rate_limit":
                    self.assertGreater(delta, 100)
                else:
                    self.assertGreater(delta, 0)

    def test_api_and_datastore_fetch_failure_retains_stop_detail(self) -> None:
        api_source = {
            "name": "api_site",
            "api": {
                "url": "https://api.example.com/items",
                "items_path": "data.items",
                "url_field": "url",
                "title_field": "title",
            },
        }
        import url_extract

        with mock.patch.object(
            url_extract,
            "fetch_json",
            side_effect=_http_error(429, {"Retry-After": "90"}),
        ):
            result = news_crawler.collect_list_entries_detailed(api_source)
        self.assertEqual(result["stop_reason"], "fetch_failed")
        self.assertEqual(result["stop_detail"]["error_category"], "rate_limit")
        self.assertEqual(result["stop_detail"]["retry_after"], 90.0)
        datastore_source = {
            "name": "ds",
            "list_url": "https://example.com/list",
            "item_xpath": "//li",
            "title_xpath": "./a/@title",
            "url_xpath": "./a/@href",
            "timezone": "Asia/Shanghai",
            "delay": 0,
            "datastore": {
                "url": "https://example.com/dataproxy",
                "item_xpath": "//li",
                "page_size": 2,
                "max_pages": 3,
            },
        }
        first_html = (
            '<html><body><script type="text/xml"><datastore>'
            "<totalrecord>3</totalrecord><recordset>"
            '<record><![CDATA[<li><a href="/p/1.html" title="A">A</a></li>]]></record>'
            '<record><![CDATA[<li><a href="/p/2.html" title="B">B</a></li>]]></record>'
            "</recordset></datastore></script></body></html>"
        )
        with mock.patch.object(
            news_crawler, "fetch_list_html", return_value=first_html
        ), mock.patch.object(
            url_extract,
            "fetch_text",
            side_effect=_http_error(500),
        ):
            ds_result = news_crawler.collect_list_entries_detailed(datastore_source)
        self.assertEqual(ds_result["stop_reason"], "fetch_failed")
        self.assertEqual(ds_result["stop_detail"]["error_category"], "network")

    def test_partial_list_failure_keeps_error_category_and_backoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            news_crawler.init_db(db_path).close()
            _init_run(db_path, "r1")
            source = {"name": "partial_fetch", "list_url": "https://example.com/list"}
            collected = {
                "items": [{"title": "t", "url": "https://example.com/a"}],
                "pages": 1,
                "page_urls": [],
                "stop_reason": "fetch_failed",
                "stop_detail": {
                    "error_category": "rate_limit",
                    "retry_after": 45.0,
                    "error_summary": "HTTP 429",
                },
            }
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", return_value=collected
            ), mock.patch.object(
                news_crawler, "process_entry", return_value="skip"
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                _, counts = news_crawler.run_source(
                    source, {"timezone": "Asia/Shanghai"}, db_path,
                    dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc), False, 0,
                    run_id="r1", namespace="news",
                )
            self.assertEqual(counts["skip"], 1)
            row = _ledger_rows(db_path, "crawl_run_sources")[0]
            self.assertEqual(row["status"], "partial")
            self.assertEqual(row["error_category"], "rate_limit")
            state = _ledger_rows(db_path, "crawl_source_state")[0]
            self.assertEqual(state["consecutive_failures"], 1)
            earliest = analysis_contract.parse_utc(str(state["next_earliest_at"]))
            assert earliest is not None
            self.assertGreater(
                (earliest - analysis_contract.utc_now()).total_seconds(), 30
            )

    def test_parse_empty_marks_failed_and_backs_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            news_crawler.init_db(db_path).close()
            _init_run(db_path, "r1")
            _init_run(db_path, "r2")
            source = {"name": "empty_site", "list_url": "https://example.com/list"}
            collected = {"items": [], "pages": 1, "page_urls": [], "stop_reason": "empty"}
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", return_value=collected
            ) as collect, mock.patch.object(news_crawler, "close_thread_browser"):
                _, counts = news_crawler.run_source(
                    source, {"timezone": "Asia/Shanghai"}, db_path,
                    dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc), False, 0,
                    run_id="r1", namespace="news",
                )
                self.assertEqual(counts["list_empty"], 1)
                self.assertEqual(counts["error"], 0)
                _, skipped = news_crawler.run_source(
                    source, {"timezone": "Asia/Shanghai"}, db_path,
                    dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc), False, 0,
                    run_id="r2", namespace="news",
                )
                self.assertEqual(collect.call_count, 1)
            self.assertEqual(skipped["skipped_backoff"], 1)
            row = next(
                row for row in _ledger_rows(db_path, "crawl_run_sources")
                if row["run_id"] == "r1"
            )
            self.assertEqual(row["status"], "failed")
            self.assertEqual(row["error_category"], "parse_empty")
            state = _ledger_rows(db_path, "crawl_source_state")[0]
            self.assertEqual(state["consecutive_failures"], 1)
            self.assertIsNotNone(state["next_earliest_at"])

    def test_source_lease_blocks_concurrent_attempt_even_with_zero_min_interval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            news_crawler.init_db(db_path).close()
            source = {"name": "leased", "list_url": "https://example.com/list"}
            seen: dict[str, object] = {}

            def first_collect(*_args: object, **_kwargs: object) -> dict[str, object]:
                conn = sqlite3.connect(db_path)
                try:
                    row = conn.execute(
                        "SELECT next_earliest_at FROM crawl_source_state WHERE source = ?",
                        ("leased",),
                    ).fetchone()
                finally:
                    conn.close()
                seen["lease"] = row[0] if row is not None else None
                _, nested = news_crawler.run_source(
                    source,
                    {"timezone": "Asia/Shanghai"},
                    db_path,
                    dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
                    False,
                    0,
                    run_id=None,
                )
                seen["nested"] = nested
                return _empty_collected()

            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", side_effect=first_collect
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                news_crawler.run_source(
                    source, {"timezone": "Asia/Shanghai"}, db_path,
                    dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc), False, 0,
                )
            lease = analysis_contract.parse_utc(str(seen["lease"]))
            assert lease is not None
            self.assertGreater(lease, analysis_contract.utc_now())
            nested = seen["nested"]
            assert isinstance(nested, dict)
            self.assertEqual(nested.get("skipped_backoff"), 1)
            state = _ledger_rows(db_path, "crawl_source_state")[0]
            self.assertEqual(state["consecutive_failures"], 0)
            self.assertIsNone(state["next_earliest_at"])


class SchedulerBoundaryTests(unittest.TestCase):
    def test_skipped_and_empty_partial_runs_do_not_trigger_legacy_analysis(self) -> None:
        self.assertFalse(
            scheduler._should_trigger_legacy_analysis(
                {"status": "skipped", "counts": {"skipped_backoff": 1}}
            )
        )
        self.assertFalse(
            scheduler._should_trigger_legacy_analysis(
                {"status": "partial", "counts": {"list_empty": 1}}
            )
        )
        self.assertTrue(
            scheduler._should_trigger_legacy_analysis({"status": "succeeded", "counts": {}})
        )
        self.assertTrue(
            scheduler._should_trigger_legacy_analysis(
                {"status": "partial", "counts": {"ok": 1}}
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            args = _scheduler_args(tmp)
            news_crawler.init_db(args.db).close()
            def popen_side_effect(command: list[str]) -> mock.Mock:
                run_id = command[command.index("--run-id") + 1]
                conn = news_crawler.init_db(args.db)
                try:
                    news_crawler.finalize_crawl_run(
                        conn,
                        run_id,
                        total={"list_empty": 1},
                        exit_code=0,
                        status="skipped",
                        error_category="none",
                        error_summary="all sources skipped",
                    )
                finally:
                    conn.close()
                proc = mock.Mock()
                proc.wait.return_value = 0
                return proc

            with mock.patch.object(
                scheduler.subprocess, "Popen", side_effect=popen_side_effect
            ), mock.patch.object(scheduler, "trigger_analysis") as trigger:
                code = scheduler.execute_once(
                    args,
                    trigger="schedule",
                    schedule_key="2026-12-30T01:00:00.000Z",
                )
                self.assertEqual(code, 0)
                trigger.assert_not_called()

    def test_run_forever_uses_memory_state_when_ledger_db_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = _scheduler_args(tmp)
            fixed_now = dt.datetime(
                2026, 12, 30, 15, 0, 30, tzinfo=ZoneInfoForTest("Asia/Shanghai")
            )

            class FakeStop:
                def __init__(self) -> None:
                    self.stopped = False

                def is_set(self) -> bool:
                    return self.stopped

                def set(self) -> None:
                    self.stopped = True

                def wait(self, timeout: float | None = None) -> bool:
                    self.stopped = True
                    return True

            calls = {"n": 0}

            def fake_execute_once(*_args: object, **_kwargs: object) -> int:
                calls["n"] += 1
                if calls["n"] > 2:
                    raise AssertionError("DB 不可用时同一 slot 重复抓取")
                return 0

            with mock.patch.object(
                scheduler, "_connect_ledger", return_value=None
            ), mock.patch.object(scheduler, "save_scheduler_baseline"), mock.patch.object(
                scheduler, "load_scheduler_state", return_value=None
            ), mock.patch.object(
                scheduler, "execute_once", side_effect=fake_execute_once
            ), mock.patch.object(scheduler, "_run_outbox_cycle"):
                code = scheduler.run_forever(
                    args,
                    now_fn=lambda _tz: fixed_now,
                    stop_event=FakeStop(),  # type: ignore[arg-type]
                )
            self.assertEqual(code, 0)
            self.assertEqual(calls["n"], 1)

    def test_run_forever_failure_waits_before_retry_without_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = _scheduler_args(tmp)
            fixed_now = dt.datetime(
                2026, 12, 30, 15, 0, 30, tzinfo=ZoneInfoForTest("Asia/Shanghai")
            )

            class FakeStop:
                def __init__(self) -> None:
                    self.stopped = False

                def is_set(self) -> bool:
                    return self.stopped

                def set(self) -> None:
                    self.stopped = True

                def wait(self, timeout: float | None = None) -> bool:
                    self.stopped = True
                    return True

            calls = {"n": 0}

            def fake_execute_once(*_args: object, **_kwargs: object) -> int:
                calls["n"] += 1
                if calls["n"] > 2:
                    raise AssertionError("失败后未等待 next_retry_at 就重复抓取")
                return 1

            with mock.patch.object(
                scheduler, "_connect_ledger", return_value=None
            ), mock.patch.object(scheduler, "save_scheduler_baseline"), mock.patch.object(
                scheduler, "load_scheduler_state", return_value=None
            ), mock.patch.object(
                scheduler, "execute_once", side_effect=fake_execute_once
            ), mock.patch.object(scheduler, "_run_outbox_cycle"):
                code = scheduler.run_forever(
                    args,
                    now_fn=lambda _tz: fixed_now,
                    stop_event=FakeStop(),  # type: ignore[arg-type]
                )
            self.assertEqual(code, 0)
            self.assertEqual(calls["n"], 1)


class ZoneInfoForTest(dt.tzinfo):
    def __init__(self, name: str) -> None:
        from zoneinfo import ZoneInfo

        self._zone = ZoneInfo(name)

    def utcoffset(self, dt_value: dt.datetime | None) -> dt.timedelta | None:
        return self._zone.utcoffset(dt_value)

    def dst(self, dt_value: dt.datetime | None) -> dt.timedelta | None:
        return self._zone.dst(dt_value)

    def tzname(self, dt_value: dt.datetime | None) -> str | None:
        return self._zone.tzname(dt_value)

    def fromutc(self, dt_value: dt.datetime) -> dt.datetime:
        return self._zone.fromutc(dt_value)


if __name__ == "__main__":
    unittest.main()
