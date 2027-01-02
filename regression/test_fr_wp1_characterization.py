"""WP1 characterization tests: pin current crawler/outbox/SQLite/scheduler behavior.

This module is characterization only: it asserts existing behavior without
changing product code. It complements existing coverage in:
- regression/test_wp2_outbox_413.py (UTF-8 batching, 413 bisect, negotiation)
- regression/test_wp3_outbox.py (ack/retry/dead/lease/repeated drain)
- regression/test_wp2_dead_replay.py (429/Retry-After, dead replay idempotency)
- regression/test_wp3_migration.py (same-hash pending/delivered save paths)
- regression/test_wp2_scheduler_gate.py (readiness gate fail-closed matrix)
- regression/test_wp3_scheduler_ledger.py (slots, lock conflict, backoff)
- regression/test_scheduler.py (stop translation and child termination)

All HTTP targets are local mocks or closed loopback sockets; SQLite files are
temporary; payloads are synthetic and no production data is touched.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import random
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import analysis_contract
import news_crawler
import outbox
import scheduler
from news_api.app import create_app
from news_api.settings import Settings
from regression import wp2_test_helpers as h

# Future fixed clock: injected lease renewals use now_dt exactly.
NOW = dt.datetime(2030, 1, 1, 0, 0, 0, tzinfo=dt.timezone.utc)
FIXED_LOCAL_SECOND = "2026-12-30 10:00:00"
SCHEDULE_KEY = "2026-12-30T07:00:00.000Z"

READY_BODY: dict[str, Any] = {
    "code": 0,
    "msg": "ok",
    "data": {
        "ready": True,
        "checked_at": "2026-12-30T07:00:00.000Z",
        "reasons": [],
        "checks": {
            "ingest": {
                "ok": True,
                "payload_versions": [1, 2],
                "ordering": "outbox_seq",
            }
        },
    },
}
NOT_READY_BODY: dict[str, Any] = {
    "code": 50301,
    "msg": "ingest not ready",
    "data": {
        "ready": False,
        "checked_at": "2026-12-30T07:00:00.000Z",
        "reasons": ["stage_queue_mode_not_worker"],
        "checks": {"ingest": {"ok": True, "payload_versions": [1, 2]}},
    },
}


def _asgi_get(
    app: Any, path: str, params: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    query = urlencode(params or {})
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": query.encode("latin-1"),
        "root_path": "",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "state": {},
    }
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    asyncio.run(app(scope, receive, send))
    status = int(messages[0]["status"])
    body = b"".join(
        message.get("body", b"")
        for message in messages
        if message.get("type") == "http.response.body"
    )
    return status, json.loads(body.decode("utf-8"))


def _scheduler_args(tmp: str, insight_url: str = "", **overrides: Any) -> argparse.Namespace:
    values: dict[str, Any] = {
        "db": str(Path(tmp) / "news.db"),
        "config": str(Path(tmp) / "sources.json"),
        "days": 3,
        "lock_file": str(Path(tmp) / ".crawl.lock"),
        "insight_url": insight_url,
        "insight_api_key": "test-key",
        "analyze_limit": 1000,
        "lock_retry_seconds": 60,
        "scheduler_backoff_base": 30.0,
        "scheduler_backoff_max": 3600.0,
        "outbox_drain": False,
        "outbox_interval": 60,
        "outbox_max_batches": 1,
        "legacy_trigger": None,
        "outbox_readiness_gate": True,
        "outbox_readiness_path": "/v1/ingest/readiness",
        "outbox_readiness_timeout": 1.0,
        "outbox_readiness_require_schema_v2": True,
        "outbox_readiness_max_pending_age": 1800,
        "outbox_readiness_max_pending_count": 1000,
        "outbox_readiness_dead_window": 3600,
        "outbox_readiness_max_recent_dead": 0,
        "times": "09:00,15:00",
        "timezone": "Asia/Shanghai",
    }
    values.update(overrides)
    return argparse.Namespace(**values)


class SameSecondUpdateCharacterizationTests(unittest.TestCase):
    def test_same_second_updates_emit_created_then_changed_in_seq_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            with mock.patch.object(news_crawler, "now_iso", return_value=FIXED_LOCAL_SECOND):
                article_id = h.seed(
                    db, url="https://e.com/a", title="同一秒标题",
                    content="版本一", run_id="run-1",
                )
                h.seed(
                    db, url="https://e.com/a", title="同一秒标题",
                    content="版本二", run_id="run-2",
                )
                h.seed(
                    db, url="https://e.com/a", title="同一秒标题",
                    content="版本三", run_id="run-3",
                )
            rows = h.rows(db)
            self.assertEqual([r["seq"] for r in rows], [1, 2, 3])
            self.assertEqual([r["change_kind"] for r in rows], ["created", "changed", "changed"])
            self.assertEqual([r["run_id"] for r in rows], ["run-1", "run-2", "run-3"])
            self.assertTrue(all(r["article_id"] == article_id for r in rows))
            self.assertEqual({r["article_updated_at"] for r in rows}, {FIXED_LOCAL_SECOND})
            self.assertEqual(len({r["event_id"] for r in rows}), 3)
            self.assertEqual(len({r["content_hash"] for r in rows}), 3)
            self.assertTrue(all(r["status"] == "pending" and r["attempts"] == 0 for r in rows))
            serialized = json.dumps(rows, ensure_ascii=False)
            self.assertNotIn("同一秒标题", serialized)
            self.assertNotIn("版本一", serialized)
            self.assertNotIn("版本二", serialized)
            self.assertNotIn("版本三", serialized)

            summary = outbox.drain_outbox(db, h.make_config(server.url()), now=NOW)
            self.assertEqual(summary["claimed"], 3)
            self.assertEqual(summary["superseded"], 2)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["requests_sent"], 1)
            self.assertEqual(len(server.requests), 1)
            sent = server.requests[0]["body"]["events"]
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["outbox_seq"], 3)
            self.assertEqual(sent[0]["payload_version"], 2)
            self.assertEqual(sent[0]["article"]["content"], "版本三")
            after = h.rows(db)
            self.assertEqual([r["status"] for r in after], ["superseded", "superseded", "delivered"])
            self.assertEqual(
                [r["last_error_code"] for r in after[:2]],
                ["superseded_by_later_event", "superseded_by_later_event"],
            )
            self.assertTrue(all(r["attempts"] == 1 for r in after))
            self.assertIsNotNone(after[2]["delivered_at"])

    def test_same_second_update_after_delivery_creates_new_changed_seq(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            cfg = h.make_config(server.url())
            with mock.patch.object(news_crawler, "now_iso", return_value=FIXED_LOCAL_SECOND):
                h.seed(
                    db, url="https://e.com/a", title="同一秒标题",
                    content="版本一", run_id="run-1",
                )
            first = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(first["delivered"], 1)
            with mock.patch.object(news_crawler, "now_iso", return_value=FIXED_LOCAL_SECOND):
                h.seed(
                    db, url="https://e.com/a", title="同一秒标题",
                    content="版本二", run_id="run-2",
                )
            rows = h.rows(db)
            self.assertEqual([r["seq"] for r in rows], [1, 2])
            self.assertEqual([r["change_kind"] for r in rows], ["created", "changed"])
            self.assertEqual([r["status"] for r in rows], ["delivered", "pending"])
            self.assertEqual({r["article_updated_at"] for r in rows}, {FIXED_LOCAL_SECOND})
            self.assertNotEqual(rows[0]["content_hash"], rows[1]["content_hash"])
            second = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(second["delivered"], 1)
            self.assertEqual(len(server.requests), 2)
            sent = [r["body"]["events"][0] for r in server.requests]
            self.assertEqual([e["outbox_seq"] for e in sent], [1, 2])
            self.assertEqual([e["article"]["content"] for e in sent], ["版本一", "版本二"])
            self.assertEqual([r["status"] for r in h.rows(db)], ["delivered", "delivered"])

    def test_same_second_multiple_articles_keep_seq_order_and_updated_since_tie_break(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            ids: dict[str, str] = {}
            insertion = ("c", "a", "b")
            with mock.patch.object(news_crawler, "now_iso", return_value=FIXED_LOCAL_SECOND):
                for name in insertion:
                    ids[name] = h.seed(
                        db, url=f"https://e.com/{name}", title=f"标题{name}",
                        content=f"正文{name}", run_id=f"run-{name}",
                    )
            rows = h.rows(db)
            self.assertEqual([r["seq"] for r in rows], [1, 2, 3])
            self.assertEqual({r["article_updated_at"] for r in rows}, {FIXED_LOCAL_SECOND})
            summary = outbox.drain_outbox(db, h.make_config(server.url()), now=NOW)
            self.assertEqual(summary["delivered"], 3)
            sent = server.requests[0]["body"]["events"]
            self.assertEqual(
                [e["article_id"] for e in sent],
                [ids[name] for name in insertion],
            )

            settings = Settings(
                db_path=db,
                config_path=str(Path(tmp) / "missing-sources.json"),
                api_key=None,
            )
            app = create_app(settings)
            expected_sorted = sorted(ids.values())
            params = {
                "updated_since": FIXED_LOCAL_SECOND,
                "limit": 2,
                "namespace": "news",
            }
            status, first = _asgi_get(app, "/v1/articles/changes", params)
            self.assertEqual(status, 200)
            self.assertEqual(
                [row["article_id"] for row in first["data"]],
                expected_sorted[:2],
            )
            self.assertTrue(first["meta"]["has_more"])
            last_key = first["meta"]["last_key"]
            status, second = _asgi_get(
                app,
                "/v1/articles/changes",
                {
                    **params,
                    "after_updated_at": last_key["updated_at"],
                    "after_article_id": last_key["article_id"],
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual(
                [row["article_id"] for row in second["data"]],
                expected_sorted[2:],
            )
            status, repeat = _asgi_get(app, "/v1/articles/changes", params)
            self.assertEqual(status, 200)
            self.assertEqual(
                [row["article_id"] for row in repeat["data"]],
                expected_sorted[:2],
            )


class RepeatedDrainAndResaveCharacterizationTests(unittest.TestCase):
    def test_repeated_drain_is_noop_and_resave_after_dead_emits_new_changed_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            cfg = h.make_config(server.url(), max_attempts=3)
            url_ok = "https://e.com/ok"
            h.seed(db, url=url_ok, title="稳定标题", content="稳定正文", run_id="run-1")
            first = outbox.drain_outbox(db, cfg, max_batches=5, now=NOW)
            self.assertEqual(first["claimed"], 1)
            self.assertEqual(first["delivered"], 1)
            self.assertEqual(len(server.requests), 1)
            second = outbox.drain_outbox(db, cfg, max_batches=5, now=NOW)
            self.assertEqual(second["claimed"], 0)
            self.assertEqual(len(server.requests), 1)
            # Same content after delivery: no duplicate event, only run_id refresh.
            h.seed(db, url=url_ok, title="稳定标题", content="稳定正文", run_id="run-2")
            self.assertEqual(
                len([r for r in h.rows(db) if r["article_id"] == news_crawler.article_id_for("s", url_ok)]),
                1,
            )
            third = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(third["claimed"], 0)
            self.assertEqual(len(server.requests), 1)

            url_dead = "https://e.com/dead"
            dead_id = h.seed(
                db, url=url_dead, title="死信标题", content="死信正文", run_id="run-dead-1",
            )
            server.post_handler = lambda payload, raw: (401, {}, {"code": 401, "msg": "no"})
            dead_result = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(dead_result["dead"], 1)
            self.assertEqual(len(server.requests), 2)
            dead_row = next(r for r in h.rows(db) if r["article_id"] == dead_id)
            self.assertEqual(dead_row["status"], "dead")
            self.assertEqual(dead_row["last_error_code"], "http_401")
            self.assertEqual(dead_row["last_error_kind"], "fixable")
            dead_again = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(dead_again["claimed"], 0)
            self.assertEqual(len(server.requests), 2)
            # Re-saving the same content after dead is allowed and starts a new seq.
            server.post_handler = None
            h.seed(
                db, url=url_dead, title="死信标题", content="死信正文", run_id="run-dead-2",
            )
            dead_rows = [r for r in h.rows(db) if r["article_id"] == dead_id]
            self.assertEqual([r["status"] for r in dead_rows], ["dead", "pending"])
            self.assertEqual([r["change_kind"] for r in dead_rows], ["created", "changed"])
            self.assertEqual(dead_rows[0]["content_hash"], dead_rows[1]["content_hash"])
            self.assertGreater(dead_rows[1]["seq"], dead_rows[0]["seq"])
            final = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(final["delivered"], 1)
            self.assertEqual(len(server.requests), 3)
            final_rows = [r for r in h.rows(db) if r["article_id"] == dead_id]
            self.assertEqual([r["status"] for r in final_rows], ["dead", "delivered"])
            self.assertEqual(final_rows[1]["attempts"], 1)


class TransportRetryCharacterizationTests(unittest.TestCase):
    def test_network_transport_failure_retries_then_exhausts_dead(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", content="断网正文")
            cfg = h.make_config(
                "http://127.0.0.1:9",
                event_schema="v1",
                max_attempts=2,
                backoff_base=10.0,
            )
            failure: dict[str, Any] = {
                "status": None,
                "headers": {},
                "raw": "",
                "transport_error": "network",
            }
            with mock.patch.object(outbox, "_post_batch", return_value=failure):
                first = outbox.drain_outbox(db, cfg, now=NOW)
                self.assertEqual(first["claimed"], 1)
                self.assertEqual(first["retried"], 1)
                self.assertEqual(first["delivered"], 0)
                self.assertEqual(first["requests_sent"], 1)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["attempts"], 1)
                self.assertEqual(row["last_error_code"], "network")
                self.assertIsNone(row["last_error_kind"])
                self.assertIsNone(row["last_http_status"])
                self.assertEqual(
                    row["next_attempt_at"],
                    analysis_contract.format_utc(NOW + dt.timedelta(seconds=10)),
                )
                second = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=10))
                self.assertEqual(second["dead"], 1)
                self.assertEqual(second["dead_by_kind"]["retryable_exhausted"], 1)
                self.assertEqual(second["dead_by_code"], {"network": 1})
                dead = h.rows(db)[0]
                self.assertEqual(dead["status"], "dead")
                self.assertEqual(dead["attempts"], 2)
                self.assertEqual(dead["last_error_code"], "network")
                self.assertEqual(dead["last_error_kind"], "retryable_exhausted")
                self.assertIsNone(dead["last_http_status"])
                self.assertIsNotNone(dead["dead_at"])
                terminal = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=100))
                self.assertEqual(terminal["claimed"], 0)
                self.assertEqual(h.rows(db)[0]["status"], "dead")

    def test_post_batch_classifies_timeout_and_network_transport_errors(self) -> None:
        cfg = outbox.DrainConfig(
            insight_url="http://127.0.0.1:9", timeout=0.1, jitter_ratio=0.0,
        ).validate()

        class _FailingOpener:
            def __init__(self, exc: BaseException) -> None:
                self.exc = exc

            def open(self, request: Any, timeout: float | None = None) -> Any:
                raise self.exc

        cases: tuple[tuple[BaseException, str], ...] = (
            (TimeoutError("timed out"), "timeout"),
            (urllib.error.URLError("connection refused"), "network"),
            (urllib.error.URLError(TimeoutError("timed out")), "timeout"),
        )
        for exc, expected in cases:
            with self.subTest(expected=expected, exc=repr(exc)):
                with mock.patch.object(
                    outbox.urllib.request,
                    "build_opener",
                    return_value=_FailingOpener(exc),
                ):
                    response = outbox._post_batch(cfg, [])
                self.assertIsNone(response["status"])
                self.assertEqual(response["transport_error"], expected)
                self.assertEqual(response["raw"], "")

    def test_429_retry_after_applies_to_all_events_then_recovers_when_due(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            for index in range(3):
                h.seed(db, url=f"https://e.com/{index}", content=f"正文{index}")
            calls = {"n": 0}

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                calls["n"] += 1
                if calls["n"] == 1:
                    return 429, {"Retry-After": "30"}, {"code": 429, "msg": "slow down"}
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler
            cfg = h.make_config(
                server.url(), max_attempts=3, backoff_base=10.0, backoff_max=100.0,
            )
            first = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(first["claimed"], 3)
            self.assertEqual(first["retried"], 3)
            self.assertEqual(first["delivered"], 0)
            self.assertEqual(len(server.requests), 1)
            due_at = analysis_contract.format_utc(NOW + dt.timedelta(seconds=30))
            rows = h.rows(db)
            self.assertEqual([r["status"] for r in rows], ["pending"] * 3)
            self.assertEqual([r["last_error_code"] for r in rows], ["http_429"] * 3)
            self.assertEqual([r["last_http_status"] for r in rows], [429] * 3)
            self.assertEqual([r["attempts"] for r in rows], [1] * 3)
            self.assertEqual([r["next_attempt_at"] for r in rows], [due_at] * 3)
            early = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=29))
            self.assertEqual(early["claimed"], 0)
            self.assertEqual(len(server.requests), 1)
            due = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=30))
            self.assertEqual(due["claimed"], 3)
            self.assertEqual(due["delivered"], 3)
            self.assertEqual(len(server.requests), 2)
            final = h.rows(db)
            self.assertEqual([r["status"] for r in final], ["delivered"] * 3)
            self.assertEqual([r["attempts"] for r in final], [2] * 3)
            self.assertEqual([r["last_error_code"] for r in final], [None] * 3)

    def test_413_bisect_with_middle_oversized_event_keeps_siblings_delivered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            a_id = h.seed(db, url="https://e.com/a", title="a", content="small a")
            b_id = h.seed(db, url="https://e.com/b", title="b", content="oversized b")
            c_id = h.seed(db, url="https://e.com/c", title="c", content="small c")

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                if any(e.get("article_id") == b_id for e in payload.get("events", [])):
                    return 413, {}, {"code": 41301, "msg": "too large"}
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler
            cfg = h.make_config(server.url())
            summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(summary["claimed"], 3)
            self.assertEqual(summary["delivered"], 2)
            self.assertEqual(summary["dead"], 1)
            self.assertEqual(summary["requests_sent"], 5)
            self.assertEqual(summary["bisect_requests"], 4)
            self.assertEqual(summary["http_413_single"], 1)
            self.assertEqual(summary["dead_by_kind"]["permanent"], 1)
            self.assertEqual(summary["dead_by_code"], {"event_too_large": 1})
            sent_shapes = [
                [e["article_id"] for e in req["body"]["events"]] for req in server.requests
            ]
            self.assertEqual(
                sent_shapes,
                [[a_id, b_id, c_id], [a_id], [b_id, c_id], [b_id], [c_id]],
            )
            rows = {r["article_id"]: r for r in h.rows(db)}
            self.assertEqual(rows[a_id]["status"], "delivered")
            self.assertEqual(rows[c_id]["status"], "delivered")
            self.assertEqual(rows[b_id]["status"], "dead")
            self.assertEqual(rows[b_id]["last_error_code"], "event_too_large")
            self.assertEqual(rows[b_id]["last_error_kind"], "permanent")
            self.assertEqual(rows[b_id]["last_http_status"], 413)
            self.assertTrue(all(r["attempts"] == 1 for r in rows.values()))
            repeat = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(repeat["claimed"], 0)
            self.assertEqual(len(server.requests), 5)


class SqliteBusyCharacterizationTests(unittest.TestCase):
    def test_busy_timeout_bounds_claim_wait_then_releases_and_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", content="busy claim")
            cfg = h.make_config(server.url())
            holder = sqlite3.connect(db, timeout=1)
            holder.execute("BEGIN IMMEDIATE")
            try:
                with mock.patch.object(outbox, "DB_BUSY_TIMEOUT_MS", 80):
                    probe = outbox._connect(db)
                    try:
                        self.assertEqual(
                            probe.execute("PRAGMA busy_timeout").fetchone()[0], 80,
                        )
                    finally:
                        probe.close()
                    started = time.monotonic()
                    with self.assertRaises(sqlite3.OperationalError) as caught:
                        outbox.drain_once(db, cfg, now=NOW, owner="busy-claim")
                    elapsed = time.monotonic() - started
                self.assertLess(elapsed, 5.0)
                message = str(caught.exception).lower()
                self.assertTrue("locked" in message or "busy" in message, message)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["attempts"], 0)
                self.assertIsNone(row["lease_owner"])
                self.assertEqual(server.requests, [])
            finally:
                holder.rollback()
                holder.close()
            recovered = outbox.drain_once(db, cfg, now=NOW, owner="busy-claim")
            self.assertEqual(recovered["claimed"], 1)
            self.assertEqual(recovered["delivered"], 1)
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "delivered")
            self.assertEqual(row["attempts"], 1)
            self.assertEqual(len(server.requests), 1)

    def test_busy_timeout_during_ack_rolls_back_outcomes_and_lease_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", content="busy ack")
            cfg = h.make_config(
                "http://127.0.0.1:9", event_schema="v1", lease_seconds=60, timeout=0.5,
            )
            holders: list[sqlite3.Connection] = []
            posted: list[list[str]] = []

            def fake_post(config: Any, payloads: list[dict[str, Any]]) -> dict[str, Any]:
                posted.append([str(p["event_id"]) for p in payloads])
                if len(posted) == 1:
                    holder = sqlite3.connect(db, timeout=1)
                    holder.execute("BEGIN IMMEDIATE")
                    holders.append(holder)
                body = {
                    "code": 0,
                    "msg": "ok",
                    "data": {
                        "results": [
                            {"event_id": p["event_id"], "status": "accepted"}
                            for p in payloads
                        ]
                    },
                }
                return {"status": 200, "headers": {}, "raw": json.dumps(body)}

            try:
                with mock.patch.object(outbox, "DB_BUSY_TIMEOUT_MS", 80), mock.patch.object(
                    outbox, "_post_batch", side_effect=fake_post
                ):
                    started = time.monotonic()
                    with self.assertRaises(sqlite3.OperationalError):
                        outbox.drain_once(db, cfg, now=NOW, owner="busy-ack")
                    elapsed = time.monotonic() - started
                self.assertLess(elapsed, 5.0)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "inflight")
                self.assertEqual(row["attempts"], 1)
                self.assertEqual(row["lease_owner"], "busy-ack")
                self.assertEqual(
                    row["lease_until"],
                    analysis_contract.format_utc(NOW + dt.timedelta(seconds=60)),
                )
                self.assertIsNone(row["delivered_at"])
                self.assertEqual(len(posted), 1)
            finally:
                for holder in holders:
                    holder.rollback()
                    holder.close()
            with mock.patch.object(outbox, "_post_batch", side_effect=fake_post):
                not_expired = outbox.drain_once(db, cfg, now=NOW, owner="busy-ack-2")
                self.assertEqual(not_expired["reaped"], 0)
                self.assertEqual(not_expired["claimed"], 0)
                self.assertEqual(len(posted), 1)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "inflight")
                self.assertEqual(row["attempts"], 1)
                later = outbox.drain_once(
                    db, cfg, now=NOW + dt.timedelta(seconds=61), owner="busy-ack-3",
                )
                self.assertEqual(later["reaped"], 1)
                self.assertEqual(later["claimed"], 1)
                self.assertEqual(later["delivered"], 1)
                self.assertEqual(len(posted), 2)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "delivered")
                self.assertEqual(row["attempts"], 2)
                self.assertIsNone(row["lease_owner"])


class PartialAckAndBatchWriteCharacterizationTests(unittest.TestCase):
    def test_200_missing_result_acknowledges_healthy_and_retries_missing_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            for name in ("m1", "m2", "m3"):
                h.seed(
                    db, url=f"https://e.com/{name}", title=f"标题{name}",
                    content=f"正文{name}",
                )
            events = h.rows(db)
            first_id, second_id = events[0]["event_id"], events[1]["event_id"]
            calls = {"n": 0}

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                calls["n"] += 1
                if calls["n"] == 1:
                    results = [
                        {"event_id": first_id, "status": "accepted"},
                        {
                            "event_id": second_id,
                            "status": "rejected",
                            "reason": "hash_mismatch",
                        },
                        # Third event result is intentionally omitted.
                    ]
                    return 200, {}, {"code": 0, "msg": "ok", "data": {"results": results}}
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler
            cfg = h.make_config(server.url(), max_attempts=2, backoff_base=10.0)
            summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["dead"], 1)
            self.assertEqual(summary["retried"], 1)
            self.assertEqual(len(server.requests), 1)
            rows = h.rows(db)
            self.assertEqual([r["status"] for r in rows], ["delivered", "dead", "pending"])
            self.assertEqual(rows[1]["last_error_code"], "rejected_hash_mismatch")
            self.assertEqual(rows[1]["last_error_kind"], "permanent")
            self.assertEqual(rows[2]["last_error_code"], "missing_result")
            self.assertEqual(rows[2]["attempts"], 1)
            self.assertEqual(
                rows[2]["next_attempt_at"],
                analysis_contract.format_utc(NOW + dt.timedelta(seconds=10)),
            )
            early = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(early["claimed"], 0)
            self.assertEqual(len(server.requests), 1)
            due = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=10))
            self.assertEqual(due["claimed"], 1)
            self.assertEqual(due["delivered"], 1)
            self.assertEqual(len(server.requests), 2)
            self.assertEqual(
                [e["article_id"] for e in server.requests[1]["body"]["events"]],
                [events[2]["article_id"]],
            )
            final = h.rows(db)
            self.assertEqual([r["status"] for r in final], ["delivered", "dead", "delivered"])
            self.assertEqual(final[2]["attempts"], 2)

    def test_409_partial_results_marks_missing_event_dead_fixable_without_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", title="a", content="正文a")
            h.seed(db, url="https://e.com/b", title="b", content="正文b")
            first_id = h.rows(db)[0]["event_id"]
            server.post_handler = lambda payload, raw: (
                409,
                {},
                {
                    "code": 409,
                    "msg": "partial",
                    "data": {
                        "results": [{"event_id": first_id, "status": "accepted"}]
                    },
                },
            )
            cfg = h.make_config(server.url(), max_attempts=3)
            summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["dead"], 1)
            self.assertEqual(summary["retried"], 0)
            rows = h.rows(db)
            self.assertEqual([r["status"] for r in rows], ["delivered", "dead"])
            self.assertEqual(rows[1]["last_error_code"], "http_409_missing_result")
            self.assertEqual(rows[1]["last_error_kind"], "fixable")
            self.assertEqual(rows[1]["last_http_status"], 409)
            self.assertEqual(rows[1]["attempts"], 1)
            again = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(again["claimed"], 0)
            self.assertEqual(len(server.requests), 1)

    def test_apply_outcomes_rolls_back_entire_batch_on_mid_write_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", content="batch write a")
            h.seed(db, url="https://e.com/b", content="batch write b")
            lease = analysis_contract.format_utc(NOW + dt.timedelta(seconds=60))
            conn = sqlite3.connect(db, timeout=1)
            try:
                conn.execute(
                    "UPDATE article_outbox SET status = 'inflight', attempts = 1, "
                    "lease_owner = 'batch-owner', lease_until = ?",
                    (lease,),
                )
                conn.execute(
                    "CREATE TRIGGER fail_second_outcome BEFORE UPDATE OF status "
                    "ON article_outbox WHEN OLD.seq = 2 "
                    "BEGIN SELECT RAISE(ABORT, 'injected_outcome_failure'); END"
                )
                conn.commit()
            finally:
                conn.close()
            before = h.rows(db)
            items = [
                {
                    "seq": int(r["seq"]),
                    "event_id": r["event_id"],
                    "article_id": r["article_id"],
                    "attempts": 1,
                    "lease_owner": "batch-owner",
                    "payload_bytes": r["payload_bytes"],
                }
                for r in before
            ]
            outcomes = [
                (item, "delivered", None, None, None, None, None) for item in items
            ]
            cfg = outbox.DrainConfig(insight_url="http://127.0.0.1:9").validate()
            summary = outbox._empty_summary(False)
            with self.assertRaises(sqlite3.DatabaseError):
                outbox._apply_outcomes(
                    db, outcomes, cfg, summary, NOW,
                    analysis_contract.format_utc(NOW), random.Random(0),
                )
            after = h.rows(db)
            self.assertEqual([r["status"] for r in after], ["inflight", "inflight"])
            self.assertEqual([r["attempts"] for r in after], [1, 1])
            self.assertTrue(all(r["delivered_at"] is None for r in after))
            self.assertTrue(all(r["lease_owner"] == "batch-owner" for r in after))


class SchedulerStopRestartCharacterizationTests(unittest.TestCase):
    def test_execute_once_stop_marks_aborted_and_restart_success_clears_backoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = _scheduler_args(tmp)
            conn = news_crawler.init_db(args.db)
            conn.close()
            stop = threading.Event()
            first_proc = mock.Mock()

            def interrupted_wait(proc: Any, stop_event: threading.Event | None) -> int:
                assert stop_event is not None
                stop_event.set()
                return 143

            with mock.patch.object(
                scheduler.subprocess, "Popen", return_value=first_proc
            ), mock.patch.object(
                scheduler, "_wait_for_crawl", side_effect=interrupted_wait
            ), mock.patch.object(scheduler, "_post_crawl_analysis_route") as route:
                code = scheduler.execute_once(
                    args, stop, trigger="schedule", schedule_key=SCHEDULE_KEY, now_dt=NOW,
                )
            self.assertEqual(code, 143)
            route.assert_not_called()
            runs = h.rows(args.db, "crawl_runs", order="run_id")
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["status"], "aborted")
            self.assertEqual(runs[0]["exit_code"], 143)
            self.assertEqual(runs[0]["error_category"], "interrupted")
            self.assertEqual(runs[0]["schedule_key"], SCHEDULE_KEY)
            first_run_id = runs[0]["run_id"]
            state = scheduler.load_scheduler_state(args.db)
            assert state is not None
            self.assertEqual(state["consecutive_failures"], 1)
            self.assertIsNotNone(state["next_retry_at"])
            self.assertIsNone(state["last_scheduled_for"])
            self.assertEqual(state["last_run_id"], first_run_id)

            restarted_stop = threading.Event()
            second_proc = mock.Mock()
            second_proc.wait.return_value = 0
            with mock.patch.object(
                scheduler.subprocess, "Popen", return_value=second_proc
            ) as popen, mock.patch.object(
                scheduler, "_post_crawl_analysis_route"
            ):
                code2 = scheduler.execute_once(
                    args, restarted_stop, trigger="schedule",
                    schedule_key=SCHEDULE_KEY,
                    now_dt=NOW + dt.timedelta(seconds=5),
                )
            self.assertEqual(code2, 0)
            popen.assert_called_once()
            runs = h.rows(args.db, "crawl_runs", order="run_id")
            self.assertEqual(len(runs), 2)
            self.assertEqual(
                sorted(r["status"] for r in runs), ["aborted", "succeeded"],
            )
            succeeded = next(r for r in runs if r["status"] == "succeeded")
            self.assertEqual(succeeded["exit_code"], 0)
            state = scheduler.load_scheduler_state(args.db)
            assert state is not None
            self.assertEqual(state["last_scheduled_for"], SCHEDULE_KEY)
            self.assertEqual(state["consecutive_failures"], 0)
            self.assertIsNone(state["next_retry_at"])
            self.assertEqual(state["last_run_id"], succeeded["run_id"])
            self.assertNotEqual(succeeded["run_id"], first_run_id)

    def test_run_forever_restart_loads_persisted_slot_and_skips_duplicate_crawl(self) -> None:
        fixed_now = dt.datetime(2026, 12, 30, 15, 0, 30, tzinfo=ZoneInfo("Asia/Shanghai"))

        class OneShotStop:
            def __init__(self) -> None:
                self.stopped = False

            def is_set(self) -> bool:
                return self.stopped

            def set(self) -> None:
                self.stopped = True

            def wait(self, timeout: float | None = None) -> bool:
                self.stopped = True
                return True

        with tempfile.TemporaryDirectory() as tmp:
            args = _scheduler_args(tmp, outbox_drain=False, legacy_trigger=False)
            conn = news_crawler.init_db(args.db)
            conn.close()
            scheduler.save_scheduler_baseline(args.db, "2026-12-30T01:00:00.000Z")
            proc = mock.Mock()
            proc.wait.return_value = 0
            with mock.patch.object(
                scheduler.subprocess, "Popen", return_value=proc
            ) as popen:
                code = scheduler.run_forever(
                    args, now_fn=lambda _tz: fixed_now,
                    stop_event=OneShotStop(),  # type: ignore[arg-type]
                )
            self.assertEqual(code, 0)
            popen.assert_called_once()
            runs = h.rows(args.db, "crawl_runs", order="run_id")
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["schedule_key"], SCHEDULE_KEY)
            self.assertEqual(runs[0]["status"], "succeeded")
            state = scheduler.load_scheduler_state(args.db)
            assert state is not None
            self.assertEqual(state["last_scheduled_for"], SCHEDULE_KEY)

            with mock.patch.object(scheduler.subprocess, "Popen") as popen_after:
                code2 = scheduler.run_forever(
                    args, now_fn=lambda _tz: fixed_now,
                    stop_event=OneShotStop(),  # type: ignore[arg-type]
                )
            self.assertEqual(code2, 0)
            popen_after.assert_not_called()
            self.assertEqual(len(h.rows(args.db, "crawl_runs", order="run_id")), 1)
            state = scheduler.load_scheduler_state(args.db)
            assert state is not None
            self.assertEqual(state["last_scheduled_for"], SCHEDULE_KEY)

    def test_route_latch_survives_execute_once_restart_and_blocks_drain_and_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            args = _scheduler_args(
                tmp, server.url(), outbox_drain=True, legacy_trigger=True,
            )
            conn = news_crawler.init_db(args.db)
            conn.close()
            h.seed(args.db, url="https://e.com/a", content="pending body")
            mode = {"ready": True}

            def get_handler(path: str, headers: dict[str, str]) -> tuple[int, dict[str, str], Any]:
                if path == "/v1/ingest/readiness":
                    if mode["ready"]:
                        return 200, {}, READY_BODY
                    return 503, {}, NOT_READY_BODY
                return 404, {}, {"code": 404}

            server.get_handler = get_handler
            proc = mock.Mock()
            proc.wait.return_value = 0
            with mock.patch.object(
                scheduler.subprocess, "Popen", return_value=proc
            ), mock.patch.object(scheduler, "_run_outbox_cycle") as drain, mock.patch.object(
                scheduler, "trigger_analysis"
            ) as trigger:
                first = scheduler.execute_once(args, trigger="manual")
                self.assertEqual(first, 0)
                drain.assert_called_once_with(args)
                trigger.assert_not_called()
                state = h.rows(args.db, "scheduler_state", order="job_name")[0]
                self.assertEqual(int(state["outbox_route_active"]), 1)
                gate = json.loads(state["last_outbox_readiness_json"])
                self.assertTrue(gate["ready"])
                self.assertEqual(gate["route_active"], 1)

                mode["ready"] = False
                second = scheduler.execute_once(args, trigger="manual")
            self.assertEqual(second, 0)
            drain.assert_called_once()
            trigger.assert_not_called()
            state = h.rows(args.db, "scheduler_state", order="job_name")[0]
            self.assertEqual(int(state["outbox_route_active"]), 1)
            gate = json.loads(state["last_outbox_readiness_json"])
            self.assertFalse(gate["ready"])
            self.assertIn("stage_queue_mode_not_worker", gate["reasons"])
            self.assertEqual(gate["route_active"], 1)
            outbox_rows = h.rows(args.db)
            self.assertEqual(outbox_rows[0]["status"], "pending")
            self.assertEqual(outbox_rows[0]["attempts"], 0)
            # Only the readiness GETs were made; no ingest POST occurred.
            self.assertEqual(server.requests, [])
            self.assertEqual(len(server.get_requests), 2)


if __name__ == "__main__":
    unittest.main()
