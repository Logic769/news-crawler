"""WP3：run ledger、来源退避/限速、scheduler misfire/锁冲突与 CLI/entrypoint 回归。"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import sqlite3
import tempfile
import unittest
import urllib.error
from pathlib import Path
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import analysis_contract
import news_crawler
import scheduler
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


def _args(tmp: str, **overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "db": str(Path(tmp) / "news.db"),
        "config": str(Path(tmp) / "sources.json"),
        "days": 3,
        "lock_file": str(Path(tmp) / ".crawl.lock"),
        "insight_url": "",
        "insight_api_key": "",
        "analyze_limit": 1000,
        "lock_retry_seconds": 60,
        "scheduler_backoff_base": 30.0,
        "scheduler_backoff_max": 3600.0,
        "outbox_drain": False,
        "outbox_interval": 60,
        "outbox_max_batches": 1,
        "legacy_trigger": None,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _source(name: str = "s", **extra: object) -> dict[str, object]:
    return {
        "name": name,
        "list_url": "https://example.com/list",
        "timezone": "Asia/Shanghai",
        **extra,
    }


def _cutoff() -> dt.datetime:
    return dt.datetime(2026, 1, 1, tzinfo=ZoneInfo("Asia/Shanghai"))


def _empty_collected() -> dict[str, object]:
    return {"items": [], "pages": 1, "page_urls": [], "stop_reason": "cutoff"}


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


def _ledger_rows(db_path: str, table: str) -> list[dict[str, Any]]:
    conn = news_crawler.init_db(db_path)
    try:
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()
        cols = [d[0] for d in conn.execute(f"SELECT * FROM {table} LIMIT 0").description]
        return [dict(zip(cols, row, strict=False)) for row in rows]
    finally:
        conn.close()


class SchedulerSlotTests(unittest.TestCase):
    def test_latest_slot_and_missed_slots_are_merged_and_ordered(self) -> None:
        tz = ZoneInfo("Asia/Shanghai")
        times = [dt.time(9, 0), dt.time(15, 0)]
        now = dt.datetime(2026, 12, 30, 16, 0, tzinfo=tz)
        self.assertEqual(
            scheduler.latest_slot_at_or_before(now, times),
            dt.datetime(2026, 12, 30, 15, 0, tzinfo=tz),
        )
        before = dt.datetime(2026, 12, 30, 8, 0, tzinfo=tz)
        self.assertEqual(
            scheduler.latest_slot_at_or_before(before, times),
            dt.datetime(2026, 12, 29, 15, 0, tzinfo=tz),
        )
        after = analysis_contract.format_utc(
            dt.datetime(2026, 12, 28, 9, 0, tzinfo=tz)
        )
        missed = scheduler.missed_slots_between(after, now, times, tz)
        self.assertEqual(len(missed), 5)
        self.assertEqual(missed[0], "2026-12-28T07:00:00.000Z")
        self.assertEqual(missed[-1], "2026-12-30T07:00:00.000Z")
        self.assertEqual(missed, sorted(missed))
        latest_key = analysis_contract.format_utc(
            dt.datetime(2026, 12, 30, 15, 0, tzinfo=tz)
        )
        self.assertEqual(scheduler.missed_slots_between(latest_key, now, times, tz), [])

    def test_parser_keeps_compat_and_exposes_outbox_flags(self) -> None:
        parser = scheduler.build_parser()
        args = parser.parse_args(["--once", "--outbox-drain", "--outbox-interval", "30"])
        self.assertTrue(args.once)
        self.assertTrue(args.outbox_drain)
        self.assertEqual(args.outbox_interval, 30)
        self.assertTrue(hasattr(args, "lock_retry_seconds"))
        crawler_parser = news_crawler.build_parser()
        drain_args = crawler_parser.parse_args(["drain-outbox", "--db", "x.db", "--dry-run"])
        self.assertEqual(drain_args.command, "drain-outbox")
        self.assertTrue(drain_args.dry_run)
        self.assertEqual(drain_args.func, news_crawler.cmd_drain_outbox)


class SchedulerReliabilityTests(unittest.TestCase):
    def test_catch_up_records_merged_missed_slots_and_advances_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = _args(tmp, insight_url="http://insight.invalid")
            conn = news_crawler.init_db(args.db)
            conn.close()
            scheduler.save_scheduler_baseline(args.db, "2026-12-28T01:00:00.000Z")
            schedule_key = "2026-12-30T07:00:00.000Z"
            missed = ["2026-12-28T07:00:00.000Z", "2026-12-30T07:00:00.000Z"]
            with mock.patch.object(scheduler.subprocess, "Popen") as popen, mock.patch.object(
                scheduler, "trigger_analysis"
            ) as trigger:
                popen.return_value.wait.return_value = 0
                code = scheduler.execute_once(
                    args,
                    trigger="catch_up",
                    schedule_key=schedule_key,
                    missed_slots=missed,
                )
            self.assertEqual(code, 0)
            command = popen.call_args.args[0]
            self.assertIn("--run-id", command)
            self.assertIn("--trigger", command)
            self.assertIn("catch_up", command)
            run_id = command[command.index("--run-id") + 1]
            run = _ledger_rows(args.db, "crawl_runs")[0]
            self.assertEqual(run["run_id"], run_id)
            self.assertEqual(run["trigger"], "catch_up")
            self.assertEqual(run["schedule_key"], schedule_key)
            self.assertEqual(json.loads(run["missed_slots_json"]), missed)
            self.assertEqual(run["status"], "succeeded")
            state = scheduler.load_scheduler_state(args.db)
            assert state is not None
            self.assertEqual(state["last_scheduled_for"], schedule_key)
            self.assertEqual(state["consecutive_failures"], 0)
            self.assertIsNone(state["next_retry_at"])
            self.assertEqual(state["last_run_id"], run_id)
            trigger.assert_called_once()

    def test_lock_conflict_records_skipped_ledger_and_retry_delay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = _args(tmp)
            conn = news_crawler.init_db(args.db)
            conn.close()
            holder = scheduler.FileLock(Path(args.lock_file))
            self.assertTrue(holder.acquire())
            now = dt.datetime(2026, 12, 30, 1, 0, tzinfo=dt.timezone.utc)
            try:
                with mock.patch.object(scheduler.subprocess, "Popen") as popen:
                    code = scheduler.execute_once(
                        args,
                        trigger="schedule",
                        schedule_key="2026-12-30T01:00:00.000Z",
                        now_dt=now,
                    )
                    self.assertEqual(code, 1)
                    popen.assert_not_called()
            finally:
                holder.release()
            run = _ledger_rows(args.db, "crawl_runs")[0]
            self.assertEqual(run["status"], "skipped")
            self.assertEqual(run["trigger"], "schedule")
            self.assertEqual(run["schedule_key"], "2026-12-30T01:00:00.000Z")
            self.assertEqual(run["error_category"], "locked")
            self.assertEqual(run["exit_code"], 1)
            state = scheduler.load_scheduler_state(args.db)
            assert state is not None
            self.assertEqual(state["next_retry_at"], "2026-12-30T01:01:00.000Z")
            with mock.patch.object(scheduler.subprocess, "Popen") as popen, mock.patch.object(
                scheduler, "trigger_analysis"
            ):
                popen.return_value.wait.return_value = 0
                self.assertEqual(
                    scheduler.execute_once(
                        args,
                        trigger="schedule",
                        schedule_key="2026-12-30T01:00:00.000Z",
                    ),
                    0,
                )
            state = scheduler.load_scheduler_state(args.db)
            assert state is not None
            self.assertEqual(state["last_scheduled_for"], "2026-12-30T01:00:00.000Z")
            self.assertIsNone(state["next_retry_at"])

    def test_failure_backoff_exponential_and_success_clears(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = _args(tmp)
            conn = news_crawler.init_db(args.db)
            conn.close()
            now = dt.datetime(2026, 12, 30, 1, 0, tzinfo=dt.timezone.utc)
            with mock.patch.object(scheduler, "_prepare_scheduled_run", return_value=True) as prep, mock.patch.object(
                scheduler, "record_scheduled_success"
            ) as success, mock.patch.object(scheduler, "record_scheduled_failure") as failure, mock.patch.object(
                scheduler.subprocess, "Popen"
            ) as popen:
                popen.return_value.wait.return_value = 1
                code = scheduler.execute_once(args, trigger="schedule", schedule_key="k1")
                self.assertEqual(code, 1)
                # failure helper should receive schedule_key and nonzero exit code
                self.assertEqual(failure.call_args.kwargs["schedule_key"], "k1")
                self.assertEqual(failure.call_args.kwargs["exit_code"], 1)
                success.assert_not_called()
                prep.assert_called_once()
            scheduler.record_scheduled_failure(
                args.db, "r1", schedule_key="k1", exit_code=1, now_dt=now,
                backoff_base=30.0, backoff_max=3600.0, rng=random.Random(0),
            )
            state1 = scheduler.load_scheduler_state(args.db)
            assert state1 is not None
            self.assertEqual(state1["consecutive_failures"], 1)
            retry1 = analysis_contract.parse_utc(state1["next_retry_at"])
            assert retry1 is not None
            delay1 = (retry1 - now).total_seconds()
            self.assertGreater(delay1, 0)
            later = now + dt.timedelta(seconds=delay1)
            scheduler.record_scheduled_failure(
                args.db, "r2", schedule_key="k1", exit_code=1, now_dt=later,
                backoff_base=30.0, backoff_max=3600.0, rng=random.Random(0),
            )
            state2 = scheduler.load_scheduler_state(args.db)
            assert state2 is not None
            self.assertEqual(state2["consecutive_failures"], 2)
            retry2 = analysis_contract.parse_utc(state2["next_retry_at"])
            assert retry2 is not None
            self.assertGreater((retry2 - later).total_seconds(), delay1)
            # 成功会清空失败计数与 next_retry_at，并推进 last_scheduled_for
            scheduler.record_scheduled_success(args.db, "r3", "k1", later)
            state3 = scheduler.load_scheduler_state(args.db)
            assert state3 is not None
            self.assertEqual(state3["consecutive_failures"], 0)
            self.assertIsNone(state3["next_retry_at"])
            self.assertEqual(state3["last_scheduled_for"], "k1")
            # 中断时 ledger 行标 aborted/interrupted
            _init_run(args.db, "r4")
            scheduler.record_scheduled_failure(
                args.db, "r4", schedule_key="k1", exit_code=143, now_dt=later,
                interrupted=True,
            )
            aborted = next(
                row for row in _ledger_rows(args.db, "crawl_runs") if row["run_id"] == "r4"
            )
            self.assertEqual(aborted["status"], "aborted")
            self.assertEqual(aborted["error_category"], "interrupted")

    def test_outbox_drain_hook_runs_only_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = _args(
                tmp,
                outbox_drain=True,
                legacy_trigger=False,
                # WP2：默认门禁 fail-closed 会阻止 drain；本用例只验证 hook 开关。
                outbox_readiness_gate=False,
                insight_url="http://127.0.0.1:1",
            )
            conn = news_crawler.init_db(args.db)
            conn.close()
            with mock.patch.object(scheduler, "_run_outbox_cycle") as drain, mock.patch.object(
                scheduler, "trigger_analysis"
            ) as trigger, mock.patch.object(scheduler.subprocess, "Popen") as popen:
                popen.return_value.wait.return_value = 0
                self.assertEqual(scheduler.execute_once(args), 0)
            drain.assert_called_once_with(args)
            trigger.assert_not_called()


class SourceLedgerAndBackoffTests(unittest.TestCase):
    def test_classify_source_error_categories(self) -> None:
        def http_error(code: int, headers: dict[str, str] | None = None) -> urllib.error.HTTPError:
            from email.message import Message

            message = Message()
            for key, value in (headers or {}).items():
                message[key] = value
            return urllib.error.HTTPError(
                "https://example.com/x?token=SECRET", code, "err", message, None
            )

        self.assertEqual(
            news_crawler.classify_source_error(http_error(429, {"Retry-After": "120"})),
            ("rate_limit", 120.0),
        )
        self.assertEqual(news_crawler.classify_source_error(http_error(403)), ("auth", None))
        self.assertEqual(news_crawler.classify_source_error(http_error(503)), ("network", None))
        self.assertEqual(news_crawler.classify_source_error(TimeoutError()), ("timeout", None))
        self.assertEqual(
            news_crawler.classify_source_error(sqlite3.OperationalError("database is locked")),
            ("db_busy", None),
        )
        self.assertEqual(news_crawler.classify_source_error(ValueError("bad")), ("config", None))
        self.assertEqual(
            news_crawler.classify_source_error(urllib.error.URLError("dns")),
            ("network", None),
        )
        self.assertEqual(
            news_crawler.classify_source_error(RuntimeError("boom")), ("internal", None)
        )

    def test_run_source_records_ledger_rate_limit_backoff_skip_and_success_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            conn.close()
            _init_run(db_path, "run-1")
            from email.message import Message

            headers = Message()
            headers["Retry-After"] = "120"
            error = urllib.error.HTTPError(
                "https://example.com/list?api_key=SECRET", 429, "limit", headers, None
            )
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", side_effect=error
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                _, counts = news_crawler.run_source(
                    _source(),
                    {"timezone": "Asia/Shanghai"},
                    db_path,
                    _cutoff(),
                    False,
                    0,
                    run_id="run-1",
                    namespace="news",
                )
            self.assertEqual(counts["error"], 1)
            source_row = _ledger_rows(db_path, "crawl_run_sources")[0]
            self.assertEqual(source_row["status"], "failed")
            self.assertEqual(source_row["error_category"], "rate_limit")
            self.assertEqual(source_row["attempts"], 1)
            self.assertNotIn("SECRET", str(source_row["error_summary"]))
            self.assertNotIn("https://", str(source_row["error_summary"]))
            state = _ledger_rows(db_path, "crawl_source_state")[0]
            self.assertEqual(state["consecutive_failures"], 1)
            self.assertEqual(state["last_error_category"], "rate_limit")
            next_earliest = analysis_contract.parse_utc(state["next_earliest_at"])
            assert next_earliest is not None
            self.assertGreaterEqual(
                (next_earliest - analysis_contract.utc_now()).total_seconds(), 100
            )
            _init_run(db_path, "run-2")
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed"
            ) as collect, mock.patch.object(news_crawler, "close_thread_browser"):
                _, skipped = news_crawler.run_source(
                    _source(),
                    {"timezone": "Asia/Shanghai"},
                    db_path,
                    _cutoff(),
                    False,
                    0,
                    run_id="run-2",
                    namespace="news",
                )
                collect.assert_not_called()
            self.assertEqual(skipped["skipped_backoff"], 1)
            run2_row = next(
                row for row in _ledger_rows(db_path, "crawl_run_sources")
                if row["run_id"] == "run-2"
            )
            self.assertEqual(run2_row["status"], "skipped_backoff")
            # 清除退避后成功会清空失败计数与 last_error_category
            conn = news_crawler.init_db(db_path)
            conn.execute("UPDATE crawl_source_state SET next_earliest_at = NULL")
            conn.commit()
            conn.close()
            _init_run(db_path, "run-3")
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", return_value=_empty_collected()
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                _, ok_counts = news_crawler.run_source(
                    _source(),
                    {"timezone": "Asia/Shanghai"},
                    db_path,
                    _cutoff(),
                    False,
                    0,
                    run_id="run-3",
                    namespace="news",
                )
            self.assertEqual(ok_counts["list_empty"], 1)
            state = _ledger_rows(db_path, "crawl_source_state")[0]
            self.assertEqual(state["consecutive_failures"], 0)
            self.assertIsNone(state["last_error_category"])
            self.assertIsNotNone(state["last_success_at"])
            self.assertIsNone(state["next_earliest_at"])

    def test_source_min_interval_and_partial_error_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            conn.close()
            _init_run(db_path, "run-1")
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", return_value=_empty_collected()
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                news_crawler.run_source(
                    _source("rate", min_interval_seconds=30),
                    {"timezone": "Asia/Shanghai"},
                    db_path,
                    _cutoff(),
                    False,
                    0,
                    run_id="run-1",
                    namespace="news",
                )
            state = _ledger_rows(db_path, "crawl_source_state")[0]
            earliest = analysis_contract.parse_utc(state["next_earliest_at"])
            assert earliest is not None
            self.assertGreater(
                (earliest - analysis_contract.utc_now()).total_seconds(), 10
            )
            _init_run(db_path, "run-2")
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed"
            ) as collect2, mock.patch.object(news_crawler, "close_thread_browser"):
                _, skipped = news_crawler.run_source(
                    _source("rate", min_interval_seconds=30),
                    {"timezone": "Asia/Shanghai"},
                    db_path,
                    _cutoff(),
                    False,
                    0,
                    run_id="run-2",
                    namespace="news",
                )
                collect2.assert_not_called()
            self.assertEqual(skipped["skipped_backoff"], 1)
            # 部分成功 + 一个条目异常 -> partial，错误摘要脱敏
            entries = [
                {"title": "a", "url": "https://example.com/a"},
                {"title": "b", "url": "https://example.com/b"},
            ]
            collected = {"items": entries, "pages": 1, "page_urls": [], "stop_reason": "done"}
            _init_run(db_path, "run-3")

            def fake_process(*args: object, **kwargs: object) -> str:
                url = args[2]["url"] if isinstance(args[2], dict) else ""
                if str(url).endswith("/b"):
                    raise RuntimeError("https://example.com/b?token=SECRET boom")
                return "ok"

            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", return_value=collected
            ), mock.patch.object(news_crawler, "process_entry", side_effect=fake_process), mock.patch.object(
                news_crawler, "close_thread_browser"
            ):
                _, counts = news_crawler.run_source(
                    _source("partial"),
                    {"timezone": "Asia/Shanghai"},
                    db_path,
                    _cutoff(),
                    False,
                    0,
                    run_id="run-3",
                    namespace="news",
                )
            self.assertEqual(counts["ok"], 1)
            self.assertEqual(counts["error"], 1)
            row = next(
                row for row in _ledger_rows(db_path, "crawl_run_sources")
                if row["run_id"] == "run-3"
            )
            self.assertEqual(row["status"], "partial")
            self.assertEqual(row["error_category"], "internal")
            self.assertEqual(row["entries_seen"], 2)
            self.assertEqual(row["processed"], 2)
            self.assertNotIn("SECRET", str(row["error_summary"]))

    def test_cmd_run_ledger_success_skipped_and_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "sources.json"
            _write_config(config_path)
            args = argparse.Namespace(
                config=str(config_path),
                db=str(Path(tmp) / "news.db"),
                days=3,
                since="",
                workers=1,
                limit_per_source=0,
                force=False,
                run_id="",
                trigger="manual",
                schedule_key="",
                trigger_ref="",
            )
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", return_value=_empty_collected()
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                self.assertEqual(news_crawler.cmd_run(args), 0)
            run = _ledger_rows(args.db, "crawl_runs")[0]
            self.assertEqual(run["status"], "succeeded")
            self.assertEqual(run["planned_sources"], 1)
            self.assertEqual(run["source_ok"], 1)
            self.assertEqual(run["exit_code"], 0)
            counts = json.loads(run["counts_json"])
            self.assertEqual(counts["list_empty"], 1)
            self.assertEqual(counts["error"], 0)
            source_row = _ledger_rows(args.db, "crawl_run_sources")[0]
            self.assertEqual(source_row["status"], "ok")
            # 全部来源退避跳过：状态 skipped，退出码保持 0（旧语义）
            future = analysis_contract.format_utc(
                analysis_contract.utc_now() + dt.timedelta(seconds=3600)
            )
            conn = news_crawler.init_db(args.db)
            try:
                conn.execute(
                    "INSERT INTO crawl_source_state (source, consecutive_failures, "
                    "next_earliest_at, updated_at) VALUES ('s', 1, ?, ?) "
                    "ON CONFLICT(source) DO UPDATE SET consecutive_failures = 1, "
                    "next_earliest_at = excluded.next_earliest_at, updated_at = excluded.updated_at",
                    (future, analysis_contract.format_utc()),
                )
                conn.commit()
            finally:
                conn.close()
            with mock.patch.object(news_crawler, "close_thread_browser"):
                self.assertEqual(news_crawler.cmd_run(args), 0)
            runs = _ledger_rows(args.db, "crawl_runs")
            skipped_run = next(run for run in runs if run["status"] == "skipped")
            self.assertEqual(skipped_run["source_skipped"], 1)
            self.assertEqual(skipped_run["source_failed"], 0)
            skipped_counts = json.loads(skipped_run["counts_json"])
            self.assertEqual(skipped_counts["skipped_backoff"], 1)
            self.assertEqual(skipped_counts["error"], 0)
            # 全部失败：退出码 1，ledger status failed
            conn = news_crawler.init_db(args.db)
            conn.execute("UPDATE crawl_source_state SET next_earliest_at = NULL")
            conn.commit()
            conn.close()
            with mock.patch.object(
                news_crawler,
                "collect_list_entries_detailed",
                side_effect=RuntimeError("network down"),
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                self.assertEqual(news_crawler.cmd_run(args), 1)
            failed_run = next(
                run for run in _ledger_rows(args.db, "crawl_runs")
                if run["status"] == "failed"
            )
            self.assertEqual(failed_run["exit_code"], 1)
            self.assertEqual(failed_run["source_failed"], 1)
            self.assertEqual(failed_run["error_category"], "internal")

    def test_execute_crawl_and_extract_ledgers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "sources.json"
            _write_config(config_path)
            db_path = str(Path(tmp) / "news.db")
            settings = Settings(
                db_path=db_path,
                config_path=str(config_path),
                timezone="Asia/Shanghai",
            )
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", return_value=_empty_collected()
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                result = tasks.execute_crawl({}, settings, job_id="job-1")
            self.assertIn("run_id", result)
            run = _ledger_rows(db_path, "crawl_runs")[0]
            self.assertEqual(run["run_id"], result["run_id"])
            self.assertEqual(run["trigger"], "api_job")
            self.assertEqual(run["trigger_ref"], "job-1")
            self.assertEqual(run["status"], "succeeded")
            with mock.patch.object(
                news_crawler, "collect_list_entries_detailed", return_value=_empty_collected()
            ), mock.patch.object(news_crawler, "close_thread_browser"):
                result2 = tasks.execute_job("crawl", {}, settings, job_id="job-2")
            run2 = next(
                row for row in _ledger_rows(db_path, "crawl_runs")
                if row["run_id"] == result2["run_id"]
            )
            self.assertEqual(run2["trigger_ref"], "job-2")
            extract_settings = Settings(
                db_path=db_path,
                config_path=str(config_path),
                timezone="Asia/Shanghai",
                allow_private_urls=True,
            )
            detail = {
                "title": "抽取标题",
                "content": "抽取正文",
                "publish_time": "2026-12-30 10:00:00",
                "publish_time_source": "meta",
                "title_source": "gne_default",
                "author": "作者",
                "images": [],
                "body_html": "<p>抽取正文</p>",
            }
            with mock.patch.object(
                tasks.url_extract, "extract_article", return_value=detail
            ), mock.patch.object(tasks, "close_thread_browser"):
                extracted = tasks.execute_extract(
                    {"url": "https://example.com/extract"}, extract_settings
                )
            self.assertEqual(extracted["status"], "ok")
            rows = _ledger_rows(db_path, "article_outbox")
            extract_events = [row for row in rows if row["origin"] == "api_extract"]
            self.assertEqual(len(extract_events), 1)
            self.assertIsNone(extract_events[0]["run_id"])
            self.assertEqual(extract_events[0]["status"], "pending")
            self.assertIsNotNone(extract_events[0]["content_hash"])


if __name__ == "__main__":
    unittest.main()
