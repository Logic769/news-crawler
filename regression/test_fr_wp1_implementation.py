"""WP1 implementation regression tests: reconcile, v2 flag, budgets, busy retry, summary fix."""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

import analysis_contract
import news_crawler
import outbox
import reconcile_outbox
import scheduler
from regression import wp2_test_helpers as h

NOW = dt.datetime(2030, 1, 1, 0, 0, 0, tzinfo=dt.timezone.utc)
READY_BODY_V1 = {
    "code": 0,
    "msg": "ok",
    "data": {
        "ready": True,
        "checked_at": "2026-12-30T07:00:00.000Z",
        "reasons": [],
        "checks": {"ingest": {"ok": True, "payload_versions": [1]}},
    },
}


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("OUTBOX_", "INSIGHT_", "DB_BUSY_", "NEWS_"))
    }
    if extra:
        env.update(extra)
    return env


def _engine_digest(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for name in ("news.db", "news.db-wal", "news.db-shm"):
        path = root / name
        if path.is_file():
            result[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _assert_engine_bytes_unchanged(test: unittest.TestCase, before: dict[str, str], after: dict[str, str]) -> None:
    for name in ("news.db", "news.db-wal"):
        if name in before:
            test.assertEqual(before[name], after.get(name), f"{name} bytes changed")


class ReconcileOutboxTests(unittest.TestCase):
    def _build_db(self, tmp: str) -> tuple[str, dict[str, Any]]:
        db = str(Path(tmp) / "news.db")
        h.seed(db, url="https://secret.example/a", title="SECRET_TITLE_A", content="SECRET_BODY_A")
        h.seed(db, url="https://secret.example/b", title="SECRET_TITLE_B", content="SECRET_BODY_B")
        h.seed(db, url="https://secret.example/c", title="SECRET_TITLE_C", content="SECRET_BODY_C")
        conn = sqlite3.connect(db, timeout=5)
        try:
            rows = conn.execute("SELECT seq, event_id FROM article_outbox ORDER BY seq").fetchall()
            seq1, seq2, seq3 = int(rows[0][0]), int(rows[1][0]), int(rows[2][0])
            dead_id = str(rows[1][1])
            conn.execute(
                "UPDATE article_outbox SET status = 'delivered', delivered_at = ?, updated_at = ? "
                "WHERE seq = ?",
                (analysis_contract.format_utc(NOW), analysis_contract.format_utc(NOW), seq1),
            )
            conn.execute(
                "UPDATE article_outbox SET status = 'dead', last_error_code = 'http_401', "
                "last_error_kind = 'fixable', dead_at = ?, updated_at = ? WHERE seq = ?",
                (analysis_contract.format_utc(NOW), analysis_contract.format_utc(NOW), seq2),
            )
            conn.execute(
                "UPDATE article_outbox SET status = 'pending', attempts = 0, "
                "created_at = '2020-01-01T00:00:00.000Z', next_attempt_at = NULL WHERE seq = ?",
                (seq3,),
            )
            orphan_id = "0" * 32
            conn.execute(
                "INSERT INTO article_outbox (seq, event_id, namespace, origin, article_id, source, "
                "content_hash, hash_version, article_updated_at, change_kind, payload_version, "
                "status, attempts, created_at, updated_at) VALUES (?, ?, 'news', 'crawl', ?, 's', "
                "'sha256:orphan', ?, ?, 'created', 1, 'pending', 0, ?, ?)",
                (
                    seq3 + 7,
                    "orphan-event-id",
                    orphan_id,
                    analysis_contract.HASH_VERSION,
                    analysis_contract.format_utc(NOW),
                    "2020-01-02T00:00:00.000Z",
                    "2020-01-02T00:00:00.000Z",
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return db, {"dead_id": dead_id, "orphan_id": orphan_id, "seq3": seq3}

    def test_read_only_summary_counts_gaps_orphans_and_never_leaks_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db, meta = self._build_db(tmp)
            before = _engine_digest(Path(tmp))
            summary = reconcile_outbox.reconcile_summary(db, now=NOW)
            self.assertTrue(summary["read_only"])
            self.assertFalse(summary["writes_performed"])
            self.assertEqual(summary["status_counts"]["pending"], 2)
            self.assertEqual(summary["status_counts"]["delivered"], 1)
            self.assertEqual(summary["status_counts"]["dead"], 1)
            self.assertEqual(summary["gap_types"]["orphan_article_id"], 1)
            self.assertEqual(summary["gap_types"]["seq_gap"], 6)
            self.assertEqual(summary["seq"]["gap_count"], 6)
            self.assertEqual(summary["seq"]["gaps"][0], {"from": 4, "to": 9, "size": 6})
            self.assertGreater(summary["oldest_pending_age_seconds"] or 0, 0)
            self.assertEqual(summary["oldest_pending_seq"], meta["seq3"])
            self.assertEqual(summary["dead_by_kind"], {"fixable": 1})
            self.assertEqual(summary["read_only_mode"], "sqlite_mode_ro_query_only")
            self.assertIn("sqlite_may_create_or_update_shm_sidecar", summary["warnings"])
            dumped = json.dumps(summary, ensure_ascii=False)
            for secret in ("SECRET_TITLE", "SECRET_BODY", "secret.example"):
                self.assertNotIn(secret, dumped)
            _assert_engine_bytes_unchanged(self, before, _engine_digest(Path(tmp)))

    def test_fix_plan_requires_explicit_ids_and_limit_and_is_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db, meta = self._build_db(tmp)
            with self.assertRaises(ValueError):
                reconcile_outbox.plan_repairs(db, event_ids=[meta["dead_id"]])
            with self.assertRaises(ValueError):
                reconcile_outbox.plan_repairs(db, limit=1)
            with self.assertRaises(ValueError):
                reconcile_outbox.plan_repairs(db, event_ids=[meta["dead_id"]], limit=0)
            with self.assertRaises(ValueError):
                reconcile_outbox.plan_repairs(db, event_ids=[meta["dead_id"]], limit=1001)
            before = _engine_digest(Path(tmp))
            plan = reconcile_outbox.plan_repairs(
                db, event_ids=[meta["dead_id"]], article_ids=[meta["orphan_id"]], limit=5, now=NOW
            )
            self.assertTrue(plan["dry_run"])
            self.assertTrue(plan["read_only"])
            self.assertFalse(plan["writes_performed"])
            self.assertEqual([op["action"] for op in plan["operations"]], ["requeue_dead"])
            self.assertEqual(plan["operations"][0]["event_id"], meta["dead_id"])
            self.assertTrue(plan["operations"][0]["requires_snapshot_match"])
            reasons = {entry["reason"] for entry in plan["skipped"]}
            self.assertIn("orphan_article_id", reasons)
            dumped = json.dumps(plan, ensure_ascii=False)
            for secret in ("SECRET_TITLE", "SECRET_BODY", "secret.example"):
                self.assertNotIn(secret, dumped)
            self.assertIn("sqlite_may_create_or_update_shm_sidecar", plan["warnings"])
            _assert_engine_bytes_unchanged(self, before, _engine_digest(Path(tmp)))

    def test_duplicate_active_events_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            conn = sqlite3.connect(db, timeout=5)
            try:
                cur = conn.execute("SELECT * FROM article_outbox LIMIT 1")
                columns = [d[0] for d in cur.description]
                original = dict(zip(columns, cur.fetchone(), strict=False))
                conn.execute("DROP INDEX IF EXISTS idx_article_outbox_active")
                insert_cols = [
                    "event_id", "namespace", "origin", "article_id", "source", "content_hash",
                    "hash_version", "article_updated_at", "change_kind", "payload_version",
                    "status", "attempts", "created_at", "updated_at",
                ]
                values = [
                    "duplicate-event-id", original["namespace"], original["origin"],
                    original["article_id"], original["source"], original["content_hash"],
                    original["hash_version"], original["article_updated_at"], "created", 1,
                    "pending", 0, original["created_at"], original["updated_at"],
                ]
                col_sql = ", ".join(insert_cols)
                placeholder_sql = ", ".join("?" for _ in insert_cols)
                conn.execute(
                    f"INSERT INTO article_outbox ({col_sql}) VALUES ({placeholder_sql})",
                    values,
                )
                conn.commit()
            finally:
                conn.close()
            summary = reconcile_outbox.reconcile_summary(db, now=NOW)
            self.assertEqual(summary["duplicates"]["active_version_groups"], 1)
            self.assertEqual(summary["duplicates"]["active_version_extra_rows"], 1)
            self.assertEqual(summary["gap_types"]["outbox_active_duplicate"], 1)

    def test_cli_json_and_guards_do_not_leak_or_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db, meta = self._build_db(tmp)
            before = _engine_digest(Path(tmp))
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                code = reconcile_outbox.main(["--db", db, "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["schema_version"], reconcile_outbox.SCHEMA_VERSION)
            self.assertNotIn("SECRET_TITLE", stdout.getvalue())
            _assert_engine_bytes_unchanged(self, before, _engine_digest(Path(tmp)))
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
                missing_limit = reconcile_outbox.main(
                    ["--db", db, "--fix-plan", "--event-id", meta["dead_id"]]
                )
                missing_ids = reconcile_outbox.main(
                    ["--db", db, "--fix-plan", "--limit", "1"]
                )
            self.assertEqual(missing_limit, 2)
            self.assertEqual(missing_ids, 2)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                exit_code = 0
                try:
                    news_crawler.main(
                        ["reconcile-outbox", "--db", db, "--json", "--fix-plan",
                         "--event-id", meta["dead_id"], "--limit", "1"]
                    )
                except SystemExit as exc:
                    exit_code = int(exc.code or 0)
            self.assertEqual(exit_code, 0)
            plan = json.loads(stdout.getvalue())
            self.assertEqual(plan["summary"]["by_action"].get("requeue_dead"), 1)
            _assert_engine_bytes_unchanged(self, before, _engine_digest(Path(tmp)))


    def _add_second_active_event(self, db: str) -> tuple[str, str, str]:
        conn = sqlite3.connect(db, timeout=5)
        try:
            cur = conn.execute("SELECT * FROM article_outbox ORDER BY seq LIMIT 1")
            columns = [d[0] for d in cur.description]
            original = dict(zip(columns, cur.fetchone(), strict=False))
            insert_cols = [
                "event_id", "namespace", "origin", "article_id", "source", "content_hash",
                "hash_version", "article_updated_at", "change_kind", "payload_version",
                "status", "attempts", "created_at", "updated_at",
            ]
            values = [
                "second-active-event", original["namespace"], original["origin"],
                original["article_id"], original["source"], "sha256:alternative-version",
                original["hash_version"], original["article_updated_at"], "changed", 1,
                "pending", 0, original["created_at"], original["updated_at"],
            ]
            col_sql = ", ".join(insert_cols)
            placeholder_sql = ", ".join("?" for _ in insert_cols)
            conn.execute(
                f"INSERT INTO article_outbox ({col_sql}) VALUES ({placeholder_sql})", values
            )
            conn.commit()
            return str(original["article_id"]), str(original["event_id"]), "second-active-event"
        finally:
            conn.close()

    def test_plan_truncation_records_limit_reached_and_truncated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", content="v1")
            aid, first_event, second_event = self._add_second_active_event(db)
            plan = reconcile_outbox.plan_repairs(db, article_ids=[aid], limit=1, now=NOW)
            self.assertTrue(plan["requested"]["truncated"])
            self.assertEqual(plan["scanned"], 1)
            limit_skips = [s for s in plan["skipped"] if s["reason"] == "limit_reached"]
            self.assertEqual(len(limit_skips), 1)
            self.assertEqual(limit_skips[0]["event_id"], second_event)
            plan2 = reconcile_outbox.plan_repairs(
                db, event_ids=[first_event], article_ids=[aid], limit=1, now=NOW
            )
            self.assertTrue(plan2["requested"]["truncated"])
            self.assertTrue(
                any(
                    s.get("article_id") == aid and s["reason"] == "limit_reached"
                    for s in plan2["skipped"]
                )
            )
            plan3 = reconcile_outbox.plan_repairs(
                db, event_ids=[first_event, "unseen-event"], limit=1, now=NOW
            )
            self.assertTrue(plan3["requested"]["truncated"])
            self.assertEqual(plan3["requested"]["event_ids_count"], 2)
            self.assertTrue(
                any(
                    s.get("event_id") == "unseen-event" and s["reason"] == "limit_reached"
                    for s in plan3["skipped"]
                )
            )

    def test_active_wal_read_only_preserves_db_and_wal_and_writer_works(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            aid = h.seed(db, url="https://e.com/active", content="active wal")
            writer = sqlite3.connect(db, timeout=5)
            try:
                writer.execute("PRAGMA wal_autocheckpoint=0")
                stamp = analysis_contract.format_utc(NOW)
                writer.execute(
                    "UPDATE article_outbox SET status = 'delivered', delivered_at = ?, "
                    "updated_at = ? WHERE seq = 1",
                    (stamp, stamp),
                )
                writer.commit()
                wal_path = Path(db + "-wal")
                self.assertTrue(wal_path.is_file())
                self.assertGreater(wal_path.stat().st_size, 0)
                before = _engine_digest(Path(tmp))
                summary = reconcile_outbox.reconcile_summary(db, now=NOW)
                self.assertEqual(summary["status_counts"]["delivered"], 1)
                _assert_engine_bytes_unchanged(self, before, _engine_digest(Path(tmp)))
                plan = reconcile_outbox.plan_repairs(db, article_ids=[aid], limit=5, now=NOW)
                self.assertEqual(plan["scanned"], 1)
                _assert_engine_bytes_unchanged(self, before, _engine_digest(Path(tmp)))
                writer.execute("UPDATE article_outbox SET status = 'pending' WHERE seq = 1")
                writer.commit()
                row = writer.execute(
                    "SELECT status FROM article_outbox WHERE seq = 1"
                ).fetchone()
                self.assertEqual(row[0], "pending")
            finally:
                writer.close()


class OutboxSchemaFlagTests(unittest.TestCase):
    def test_default_is_v1_legacy_without_capabilities_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server, mock.patch.dict(
            os.environ, _clean_env(), clear=True
        ):
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            cfg = outbox.DrainConfig.from_env(insight_url=server.url())
            self.assertEqual(cfg.event_schema, "v1")
            summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(summary["event_schema_used"], "v1")
            self.assertEqual(len(server.requests), 1)
            self.assertEqual(server.get_requests, [])
            event = server.requests[0]["body"]["events"][0]
            self.assertEqual(event["payload_version"], 1)
            self.assertNotIn("outbox_seq", event)
            self.assertNotIn("event_schema_version", event)
            self.assertIsNone(event["trace_id"])

    def test_flag_enables_v2_with_event_schema_version_and_stable_trace_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server, mock.patch.dict(
            os.environ, _clean_env({"OUTBOX_SEQ_V2": "1"}), clear=True
        ):
            db = str(Path(tmp) / "news.db")
            h.seed(db, title="SECRET_TITLE", content="SECRET_BODY")
            cfg = outbox.DrainConfig.from_env(
                insight_url=server.url(), backoff_base=10.0, backoff_max=100.0,
                max_attempts=3, jitter_ratio=0.0, schema_negotiation_ttl=0,
            )
            self.assertEqual(cfg.event_schema, "auto")
            calls = {"n": 0}

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                calls["n"] += 1
                if calls["n"] == 1:
                    return 500, {}, {"code": 500, "msg": "temporary"}
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler
            first = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(first["retried"], 1)
            first_event = server.requests[0]["body"]["events"][0]
            self.assertEqual(first_event["payload_version"], 2)
            self.assertEqual(first_event["event_schema_version"], 2)
            self.assertEqual(first_event["outbox_seq"], h.rows(db)[0]["seq"])
            trace_id = str(first_event["trace_id"])
            self.assertRegex(trace_id, r"^trc-[0-9a-f]{16}$")
            self.assertNotIn("SECRET", trace_id)
            self.assertNotIn("secret", trace_id)
            second = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=11))
            self.assertEqual(second["delivered"], 1)
            second_event = server.requests[1]["body"]["events"][0]
            self.assertEqual(second_event["trace_id"], trace_id)
            self.assertEqual(second_event["event_id"], first_event["event_id"])
            self.assertEqual(second_event["event_schema_version"], 2)
            self.assertEqual(server.requests[0]["body"]["schema_version"], 1)

    def test_replay_keeps_trace_id_and_overrides_keep_legacy_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            cfg = h.make_config(server.url(), event_schema="v2")
            server.post_handler = lambda payload, raw: (401, {}, {"code": 401})
            outbox.drain_outbox(db, cfg, now=NOW)
            first_trace = server.requests[0]["body"]["events"][0]["trace_id"]
            self.assertTrue(first_trace)
            event_id = h.rows(db)[0]["event_id"]
            outbox.replay_dead_events(db, event_ids=[event_id], dry_run=False, now=NOW)
            server.post_handler = None
            outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(server.requests[1]["body"]["events"][0]["trace_id"], first_trace)
        env_cases = (
            (_clean_env(), "v1"),
            (_clean_env({"OUTBOX_SEQ_V2": "1"}), "auto"),
            (_clean_env({"OUTBOX_SEQ_V2": "1", "OUTBOX_EVENT_SCHEMA": "v1"}), "v1"),
            (_clean_env({"OUTBOX_EVENT_SCHEMA": "auto"}), "auto"),
            (_clean_env({"OUTBOX_EVENT_SCHEMA": "v2"}), "v2"),
        )
        for env, expected in env_cases:
            with self.subTest(expected=expected), mock.patch.dict(os.environ, env, clear=True):
                cfg = outbox.DrainConfig.from_env(insight_url="http://127.0.0.1:1")
                self.assertEqual(cfg.event_schema, expected)
        with mock.patch.dict(os.environ, _clean_env(), clear=True):
            self.assertEqual(
                outbox.DrainConfig(insight_url="http://127.0.0.1:1").validate().event_schema,
                "v1",
            )

    def test_scheduler_readiness_defaults_follow_v2_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db)
            conn.close()
            with mock.patch.dict(os.environ, _clean_env(), clear=True):
                args = scheduler.build_parser().parse_args(
                    ["--once", "--db", db, "--insight-url", server.url()]
                )
                self.assertFalse(args.outbox_readiness_require_schema_v2)
            def readiness(path: str, headers: dict[str, str]) -> tuple[int, dict[str, str], Any]:
                if path == "/v1/ingest/readiness":
                    return 200, {}, READY_BODY_V1
                return 404, {}, {"code": 404}

            server.get_handler = readiness
            with mock.patch.dict(os.environ, _clean_env(), clear=True):
                args = scheduler.build_parser().parse_args(
                    ["--once", "--db", db, "--insight-url", server.url()]
                )
                gate = scheduler.check_outbox_readiness(args, now_dt=NOW)
                self.assertTrue(gate["ready"], gate)
            with mock.patch.dict(os.environ, _clean_env({"OUTBOX_SEQ_V2": "1"}), clear=True):
                args_v2 = scheduler.build_parser().parse_args(
                    ["--once", "--db", db, "--insight-url", server.url()]
                )
                self.assertTrue(args_v2.outbox_readiness_require_schema_v2)
                gate_v2 = scheduler.check_outbox_readiness(args_v2, now_dt=NOW)
                self.assertFalse(gate_v2["ready"])
                self.assertIn("receiver_schema_v2_required", gate_v2["reasons"])
            with mock.patch.dict(
                os.environ,
                _clean_env({"OUTBOX_SEQ_V2": "1", "OUTBOX_READINESS_REQUIRE_SCHEMA_V2": "0"}),
                clear=True,
            ):
                args_override = scheduler.build_parser().parse_args(["--once"])
                self.assertFalse(args_override.outbox_readiness_require_schema_v2)


class TotalTimeoutBudgetTests(unittest.TestCase):
    def test_total_timeout_default_env_and_validation(self) -> None:
        with mock.patch.dict(os.environ, _clean_env(), clear=True):
            cfg = outbox.DrainConfig.from_env(insight_url="http://127.0.0.1:1")
            self.assertEqual(cfg.total_timeout, outbox.DEFAULT_TOTAL_TIMEOUT_SECONDS)
        with mock.patch.dict(
            os.environ, _clean_env({"OUTBOX_TOTAL_TIMEOUT_SECONDS": "0.75"}), clear=True
        ):
            cfg = outbox.DrainConfig.from_env(insight_url="http://127.0.0.1:1")
            self.assertEqual(cfg.total_timeout, 0.75)
        with self.assertRaises(ValueError):
            outbox.DrainConfig(insight_url="http://127.0.0.1:1", total_timeout=0).validate()

    def _slow_server(self, *, mode: str) -> tuple[ThreadingHTTPServer, str]:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "100000")
                self.end_headers()
                try:
                    self.wfile.write(b'{"data": {"ingest": {"payload_versions": [1, 2]}}')
                    for _ in range(15):
                        time.sleep(0.12)
                        self.wfile.write(b" ")
                        self.wfile.flush()
                except OSError:
                    return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length:
                    self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "100000")
                self.end_headers()
                try:
                    self.wfile.write(b'{"code": 0, "data": {"results": [')
                    for _ in range(15):
                        time.sleep(0.12)
                        self.wfile.write(b" ")
                        self.wfile.flush()
                except OSError:
                    return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        thread.start()
        host, port = server.server_address[:2]
        return server, f"http://{str(host)}:{int(port)}"

    def test_slow_drip_post_times_out_and_enters_pending_backoff(self) -> None:
        server, url = self._slow_server(mode="post")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                db = str(Path(tmp) / "news.db")
                h.seed(db)
                cfg = h.make_config(
                    url, event_schema="v1", timeout=5.0, total_timeout=0.35,
                    max_attempts=3, backoff_base=10.0, backoff_max=100.0, jitter_ratio=0.0,
                )
                started = time.monotonic()
                summary = outbox.drain_outbox(db, cfg, now=NOW)
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 3.0)
                self.assertEqual(summary["retried"], 1)
                self.assertEqual(summary["delivered"], 0)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["last_error_code"], "timeout")
                self.assertEqual(row["attempts"], 1)
                self.assertIsNotNone(row["next_attempt_at"])
        finally:
            server.shutdown()
            server.server_close()

    def test_slow_drip_capabilities_probe_is_bounded_and_fail_closed(self) -> None:
        server, url = self._slow_server(mode="get")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                db = str(Path(tmp) / "news.db")
                h.seed(db)
                cfg = h.make_config(
                    url, event_schema="v2", timeout=5.0, total_timeout=0.35,
                    schema_negotiation_ttl=0,
                )
                started = time.monotonic()
                summary = outbox.drain_outbox(db, cfg, now=NOW)
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 3.0)
                self.assertEqual(summary["errors"][0]["code"], "capability_timeout")
                self.assertEqual(summary["claimed"], 0)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["attempts"], 0)
        finally:
            server.shutdown()
            server.server_close()

    def test_413_bisect_is_truncated_by_round_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            for index in range(4):
                h.seed(db, url=f"https://e.com/{index}", content=f"content-{index}")
            cfg = outbox.DrainConfig(
                insight_url="http://127.0.0.1:9", event_schema="v1", timeout=10.0,
                total_timeout=0.35, max_attempts=3, backoff_base=10.0, backoff_max=100.0,
                jitter_ratio=0.0, schema_negotiation_ttl=0,
            ).validate()
            clock = {"t": 0.0}
            calls: list[list[str]] = []

            def fake_post(
                config: Any, payloads: list[dict[str, Any]], deadline: float | None = None
            ) -> dict[str, Any]:
                calls.append([str(p["event_id"]) for p in payloads])
                clock["t"] += 0.12
                if len(payloads) == 1:
                    body = {"data": {"results": [
                        {"event_id": payloads[0]["event_id"], "status": "accepted"}
                    ]}}
                    return {"status": 200, "headers": {}, "raw": json.dumps(body)}
                return {"status": 413, "headers": {}, "raw": ""}

            with mock.patch.object(outbox, "_MONOTONIC", lambda: clock["t"]), mock.patch.object(
                outbox, "_post_batch", side_effect=fake_post
            ):
                summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(len(calls), 3)
            self.assertEqual(summary["requests_sent"], 3)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["retried"], 3)
            self.assertEqual(summary["dead"], 0)
            rows = h.rows(db)
            self.assertEqual(sum(r["status"] == "delivered" for r in rows), 1)
            pending = [r for r in rows if r["status"] == "pending"]
            self.assertEqual(len(pending), 3)
            self.assertTrue(all(r["last_error_code"] == "timeout" for r in pending))
            self.assertTrue(all(r["next_attempt_at"] for r in pending))
            self.assertTrue(all(r["attempts"] == 0 for r in pending))
            # The parent batch was already sent (HTTP 413): restoring the
            # retry counter must not erase the first-send marker, otherwise a
            # later snapshot change could rewrite this seq's hash in place.
            self.assertTrue(all(r["first_attempt_at"] is not None for r in pending))

    def test_budget_truncation_does_not_consume_attempt_when_max_attempts_is_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/first", content="first-" + "x" * 900)
            h.seed(db, url="https://e.com/second", content="second-" + "y" * 900)
            cfg = outbox.DrainConfig(
                insight_url="http://127.0.0.1:9", event_schema="v1", batch_size=20,
                max_batch_bytes=2048, max_event_bytes=2048,
                max_attempts=1, timeout=10.0, total_timeout=0.5,
                backoff_base=10.0, backoff_max=100.0, jitter_ratio=0.0,
                schema_negotiation_ttl=0,
            ).validate()
            clock = {"t": 0.0}
            posted: list[str] = []

            def fake_post(
                config: Any, payloads: list[dict[str, Any]], deadline: float | None = None
            ) -> dict[str, Any]:
                posted.extend(str(p["event_id"]) for p in payloads)
                clock["t"] += 0.6
                body = {"data": {"results": [
                    {"event_id": p["event_id"], "status": "accepted"} for p in payloads
                ]}}
                return {"status": 200, "headers": {}, "raw": json.dumps(body)}

            with mock.patch.object(outbox, "_MONOTONIC", lambda: clock["t"]), mock.patch.object(
                outbox, "_post_batch", side_effect=fake_post
            ):
                summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(len(posted), 1)
            self.assertEqual(summary["claimed"], 2)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["retried"], 1)
            self.assertEqual(summary["dead"], 0)
            self.assertEqual(summary["requests_sent"], 1)
            rows = h.rows(db)
            self.assertEqual(rows[0]["status"], "delivered")
            self.assertEqual(rows[0]["attempts"], 1)
            self.assertEqual(rows[1]["status"], "pending")
            self.assertEqual(rows[1]["attempts"], 0)
            self.assertIsNone(rows[1]["first_attempt_at"])
            self.assertEqual(rows[1]["last_error_code"], "timeout")
            self.assertIsNotNone(rows[1]["next_attempt_at"])
            second_event = rows[1]["event_id"]
            with mock.patch.object(outbox, "_MONOTONIC", lambda: clock["t"]), mock.patch.object(
                outbox, "_post_batch", side_effect=fake_post
            ):
                second_round = outbox.drain_outbox(
                    db, cfg, now=NOW + dt.timedelta(seconds=11)
                )
            self.assertEqual(second_round["delivered"], 1)
            self.assertEqual(second_round["dead"], 0)
            self.assertEqual(len(posted), 2)
            self.assertEqual(posted[1], second_event)
            final = h.rows(db)[1]
            self.assertEqual(final["status"], "delivered")
            self.assertEqual(final["attempts"], 1)


class SqliteBusyRetryTests(unittest.TestCase):
    def test_begin_immediate_retries_until_lock_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            conn_init = news_crawler.init_db(db)
            conn_init.close()
            holder = sqlite3.connect(db, timeout=1, check_same_thread=False)
            holder.execute("BEGIN IMMEDIATE")
            releaser = threading.Thread(target=self._release_after, args=(holder, 0.15))
            releaser.start()
            conn = sqlite3.connect(db, timeout=0.04)
            env = {
                "DB_BUSY_RETRY_ATTEMPTS": "10",
                "DB_BUSY_RETRY_BASE_SECONDS": "0.02",
                "DB_BUSY_RETRY_MAX_SECONDS": "0.05",
                "DB_BUSY_RETRY_TOTAL_SECONDS": "2",
            }
            try:
                with mock.patch.dict(os.environ, env, clear=False):
                    attempts = analysis_contract.begin_immediate_with_retry(conn)
                self.assertGreater(attempts, 1)
                self.assertLess(attempts, 10)
                self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 40)
                conn.commit()
            finally:
                conn.close()
                releaser.join(timeout=2)

    def _release_after(self, conn: sqlite3.Connection, delay: float) -> None:
        time.sleep(delay)
        try:
            conn.rollback()
        finally:
            conn.close()

    def test_busy_retry_exhaustion_raises_classified_operational_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            conn_init = news_crawler.init_db(db)
            conn_init.close()
            holder = sqlite3.connect(db, timeout=1, check_same_thread=False)
            holder.execute("BEGIN IMMEDIATE")
            conn = sqlite3.connect(db, timeout=0.03)
            conn.execute("PRAGMA busy_timeout=30")
            env = {
                "DB_BUSY_RETRY_ATTEMPTS": "2",
                "DB_BUSY_RETRY_BASE_SECONDS": "0.01",
                "DB_BUSY_RETRY_MAX_SECONDS": "0.02",
                "DB_BUSY_RETRY_TOTAL_SECONDS": "1",
            }
            try:
                started = time.monotonic()
                with mock.patch.dict(os.environ, env, clear=False):
                    with self.assertRaises(analysis_contract.DbBusyRetryExhausted) as caught:
                        analysis_contract.begin_immediate_with_retry(conn)
                elapsed = time.monotonic() - started
                self.assertIsInstance(caught.exception, sqlite3.OperationalError)
                self.assertEqual(caught.exception.attempts, 3)
                self.assertEqual(caught.exception.classification, "db_busy_exhausted")
                self.assertLess(elapsed, 0.5)
                message = str(caught.exception).lower()
                self.assertTrue("locked" in message or "busy" in message)
                self.assertFalse(conn.in_transaction)
            finally:
                conn.close()
                holder.rollback()
                holder.close()

    def test_write_transaction_and_save_article_retry_and_save(self) -> None:
        env = {
            "DB_BUSY_RETRY_ATTEMPTS": "10",
            "DB_BUSY_RETRY_BASE_SECONDS": "0.02",
            "DB_BUSY_RETRY_MAX_SECONDS": "0.05",
            "DB_BUSY_RETRY_TOTAL_SECONDS": "2",
        }
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            init_conn = news_crawler.init_db(db)
            init_conn.close()
            holder = sqlite3.connect(db, timeout=1, check_same_thread=False)
            holder.execute("BEGIN IMMEDIATE")
            releaser = threading.Thread(target=self._release_after, args=(holder, 0.15))
            releaser.start()
            conn = sqlite3.connect(db, timeout=0.04)
            try:
                with mock.patch.dict(os.environ, env, clear=False):
                    with news_crawler.write_transaction(conn):
                        news_crawler.save_article(
                            conn, "s", "https://e.com/tx", title="tx",
                            publish_time="2026-05-31 12:00:00", timezone="UTC",
                            content="tx content", status="ok", commit=False,
                            emit_outbox=False,
                        )
                count = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
                self.assertEqual(count, 1)
            finally:
                conn.close()
                releaser.join(timeout=2)
            holder2 = sqlite3.connect(db, timeout=1, check_same_thread=False)
            holder2.execute("BEGIN IMMEDIATE")
            releaser2 = threading.Thread(target=self._release_after, args=(holder2, 0.15))
            releaser2.start()
            conn2 = sqlite3.connect(db, timeout=0.04)
            try:
                with mock.patch.dict(os.environ, env, clear=False):
                    news_crawler.save_article(
                        conn2, "s", "https://e.com/direct", title="direct",
                        publish_time="2026-05-31 12:00:00", timezone="UTC",
                        content="direct content", status="ok", commit=True,
                        emit_outbox=False,
                    )
                count = conn2.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
                self.assertEqual(count, 2)
            finally:
                conn2.close()
                releaser2.join(timeout=2)

    def test_outbox_ack_retries_without_lease_redelivery_and_claim_exhaustion(self) -> None:
        env = {
            "DB_BUSY_RETRY_ATTEMPTS": "10",
            "DB_BUSY_RETRY_BASE_SECONDS": "0.02",
            "DB_BUSY_RETRY_MAX_SECONDS": "0.05",
            "DB_BUSY_RETRY_TOTAL_SECONDS": "2",
        }
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            cfg = h.make_config(
                "http://127.0.0.1:9", event_schema="v1", lease_seconds=60, timeout=0.5
            )
            holders: list[sqlite3.Connection] = []
            posted: list[int] = []

            def fake_post(
                config: Any, payloads: list[dict[str, Any]], deadline: float | None = None
            ) -> dict[str, Any]:
                posted.append(len(payloads))
                if len(posted) == 1:
                    holder = sqlite3.connect(db, timeout=1, check_same_thread=False)
                    holder.execute("BEGIN IMMEDIATE")
                    holders.append(holder)
                    threading.Thread(
                        target=self._release_after, args=(holder, 0.15), daemon=True
                    ).start()
                body = {"data": {"results": [
                    {"event_id": payload["event_id"], "status": "accepted"}
                    for payload in payloads
                ]}}
                return {"status": 200, "headers": {}, "raw": json.dumps(body)}

            with mock.patch.object(outbox, "DB_BUSY_TIMEOUT_MS", 40), mock.patch.dict(
                os.environ, env, clear=False
            ), mock.patch.object(outbox, "_post_batch", side_effect=fake_post):
                summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["retried"], 0)
            self.assertEqual(len(posted), 1)
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "delivered")
            self.assertEqual(row["attempts"], 1)
            self.assertIsNone(row["lease_owner"])
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            cfg = h.make_config("http://127.0.0.1:9", event_schema="v1")
            holder = sqlite3.connect(db, timeout=1, check_same_thread=False)
            holder.execute("BEGIN IMMEDIATE")
            env2 = {
                "DB_BUSY_RETRY_ATTEMPTS": "2",
                "DB_BUSY_RETRY_BASE_SECONDS": "0.01",
                "DB_BUSY_RETRY_MAX_SECONDS": "0.02",
                "DB_BUSY_RETRY_TOTAL_SECONDS": "1",
            }
            try:
                with mock.patch.object(outbox, "DB_BUSY_TIMEOUT_MS", 30), mock.patch.dict(
                    os.environ, env2, clear=False
                ):
                    with self.assertRaises(analysis_contract.DbBusyRetryExhausted):
                        outbox.drain_once(db, cfg, now=NOW, owner="busy-owner")
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["attempts"], 0)
                self.assertIsNone(row["lease_owner"])
            finally:
                holder.rollback()
                holder.close()


class ApplyOutcomesSummaryRollbackTests(unittest.TestCase):
    def test_mid_batch_failure_does_not_increment_summary_until_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", content="batch a")
            h.seed(db, url="https://e.com/b", content="batch b")
            lease = analysis_contract.format_utc(NOW + dt.timedelta(seconds=60))
            conn = sqlite3.connect(db, timeout=5)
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
            outcomes = [(item, "delivered", None, None, None, None, None) for item in items]
            cfg = outbox.DrainConfig(insight_url="http://127.0.0.1:9").validate()
            summary = outbox._empty_summary(False)
            with self.assertRaises(sqlite3.DatabaseError):
                outbox._apply_outcomes(
                    db, outcomes, cfg, summary, NOW,
                    analysis_contract.format_utc(NOW), random.Random(0),
                )
            self.assertEqual(summary["delivered"], 0)
            self.assertEqual(summary["dead"], 0)
            self.assertEqual(summary["retried"], 0)
            self.assertEqual(summary["events"], [])
            self.assertEqual(summary["dead_by_kind"], {"fixable": 0, "permanent": 0, "retryable_exhausted": 0})
            self.assertEqual([r["status"] for r in h.rows(db)], ["inflight", "inflight"])
            conn = sqlite3.connect(db, timeout=5)
            try:
                conn.execute("DROP TRIGGER fail_second_outcome")
                conn.commit()
            finally:
                conn.close()
            mixed = [
                (items[0], "delivered", None, None, None, None, None),
                (items[1], "retry", "timeout", "retry_later", None, None, None),
            ]
            outbox._apply_outcomes(
                db, mixed, cfg, summary, NOW,
                analysis_contract.format_utc(NOW), random.Random(0),
            )
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["retried"], 1)
            self.assertEqual(len(summary["events"]), 2)
            rows = h.rows(db)
            self.assertEqual(rows[0]["status"], "delivered")
            self.assertEqual(rows[1]["status"], "pending")


class DbBenchmarkScriptTests(unittest.TestCase):
    def test_benchmark_emits_machine_readable_metrics_without_content(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        script_text = (repo / "scripts" / "fr_wp1_db_bench.py").read_text(encoding="utf-8")
        self.assertNotIn("E:\\news\\.local", script_text)
        self.assertIn("--work-root", script_text)
        self.assertIn("tempfile.mkdtemp", script_text)
        with tempfile.TemporaryDirectory() as work_root:
            result = subprocess.run(
                [
                    sys.executable, "-X", "utf8", str(repo / "scripts" / "fr_wp1_db_bench.py"),
                    "--rows", "250", "--legacy-rows", "100", "--iterations", "2",
                    "--warmup", "1", "--write-rounds", "2", "--label", "test",
                    "--work-root", work_root,
                ],
                cwd=repo,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
                env=_clean_env(),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(Path(work_root).iterdir()), [])
        report = json.loads(result.stdout)
        self.assertEqual(report["schema_version"], "fr-wp1-db-bench-1")
        self.assertEqual(report["label"], "test")
        self.assertIn("migration_ms", report["legacy_migration"])
        self.assertGreater(report["legacy_migration"]["migration_ms"], 0)
        self.assertIn("batch_write_10", report["timings_ms"])
        batch = report["timings_ms"]["batch_write_10"]
        for key in ("p50_ms", "p95_ms", "p99_ms", "rows_per_batch", "target_ms"):
            self.assertIn(key, batch)
        self.assertEqual(batch["rows_per_batch"], 10)
        self.assertIn("db_size", report)
        self.assertIn("wal_bytes", report["db_size"]["after_batch_writes_open"])
        self.assertIn("ratio", report["write_amplification"])
        self.assertTrue(report["explain_query_plan"]["list_default_page"])
        self.assertNotIn("合成标题", result.stdout)
        self.assertNotIn("合成正文", result.stdout)


class ComposeLegacyDefaultsTests(unittest.TestCase):
    @staticmethod
    def _resolve(raw_env: dict[str, Any], host_env: dict[str, str]) -> dict[str, str]:
        import re

        out: dict[str, str] = {}
        for key, value in raw_env.items():
            def repl(match: Any) -> str:
                return str(host_env.get(match.group(1), match.group(2)))

            out[key] = re.sub(r"\$\{([A-Za-z0-9_]+):-([^}]*)\}", repl, str(value))
        return out

    def _compose(self) -> dict[str, Any]:
        import yaml

        return yaml.safe_load(Path("docker-compose.yml").read_text(encoding="utf-8"))

    def test_compose_defaults_are_legacy_and_new_env_is_whitelisted(self) -> None:
        services = self._compose()["services"]
        sched = services["scheduler"]["environment"]
        crawler = services["crawler"]["environment"]
        api = services["api"]["environment"]
        self.assertEqual(sched["OUTBOX_EVENT_SCHEMA"], "${OUTBOX_EVENT_SCHEMA:-}")
        self.assertEqual(
            sched["OUTBOX_READINESS_REQUIRE_SCHEMA_V2"],
            "${OUTBOX_READINESS_REQUIRE_SCHEMA_V2:-}",
        )
        self.assertEqual(sched["OUTBOX_SEQ_V2"], "${OUTBOX_SEQ_V2:-0}")
        for key in (
            "OUTBOX_TOTAL_TIMEOUT_SECONDS",
            "DB_BUSY_RETRY_ATTEMPTS",
            "DB_BUSY_RETRY_BASE_SECONDS",
            "DB_BUSY_RETRY_MAX_SECONDS",
            "DB_BUSY_RETRY_TOTAL_SECONDS",
        ):
            self.assertIn(key, sched)
            self.assertIn(key, crawler)
        self.assertEqual(crawler["OUTBOX_SEQ_V2"], "${OUTBOX_SEQ_V2:-0}")
        self.assertEqual(crawler["OUTBOX_EVENT_SCHEMA"], "${OUTBOX_EVENT_SCHEMA:-}")
        for key in (
            "DB_BUSY_RETRY_ATTEMPTS",
            "DB_BUSY_RETRY_BASE_SECONDS",
            "DB_BUSY_RETRY_MAX_SECONDS",
            "DB_BUSY_RETRY_TOTAL_SECONDS",
        ):
            self.assertIn(key, api)
        default_resolved = self._resolve(sched, {})
        self.assertEqual(default_resolved["OUTBOX_EVENT_SCHEMA"], "")
        self.assertEqual(default_resolved["OUTBOX_SEQ_V2"], "0")
        self.assertEqual(default_resolved["OUTBOX_READINESS_REQUIRE_SCHEMA_V2"], "")

        def env_for(resolved: dict[str, str]) -> dict[str, str]:
            return {
                **_clean_env(),
                **{
                    key: str(value)
                    for key, value in resolved.items()
                    if key.startswith(("OUTBOX_", "DB_BUSY_"))
                },
            }

        with mock.patch.dict(os.environ, env_for(default_resolved), clear=True):
            self.assertEqual(analysis_contract.default_outbox_event_schema(), "v1")
            args = scheduler.build_parser().parse_args(["--once"])
            self.assertFalse(args.outbox_readiness_require_schema_v2)
            cfg = outbox.DrainConfig.from_env(insight_url="http://127.0.0.1:1")
            self.assertEqual(cfg.event_schema, "v1")
        v2_resolved = self._resolve(sched, {"OUTBOX_SEQ_V2": "1"})
        with mock.patch.dict(os.environ, env_for(v2_resolved), clear=True):
            self.assertEqual(analysis_contract.default_outbox_event_schema(), "auto")
            args_v2 = scheduler.build_parser().parse_args(["--once"])
            self.assertTrue(args_v2.outbox_readiness_require_schema_v2)
            cfg_v2 = outbox.DrainConfig.from_env(insight_url="http://127.0.0.1:1")
            self.assertEqual(cfg_v2.event_schema, "auto")
        override_resolved = self._resolve(
            sched, {"OUTBOX_SEQ_V2": "1", "OUTBOX_EVENT_SCHEMA": "v1"}
        )
        with mock.patch.dict(os.environ, env_for(override_resolved), clear=True):
            self.assertEqual(analysis_contract.default_outbox_event_schema(), "v1")
            args_override = scheduler.build_parser().parse_args(["--once"])
            self.assertFalse(args_override.outbox_readiness_require_schema_v2)
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            # compose 默认锁文件是容器内 /app/data/.outbox.drain.lock；CI runner 上 /app 不存在且不可写，
            # 这里只验证默认开关与 drain 行为，把锁文件指向临时目录（不改变 compose 默认值断言）。
            drain_env = env_for(default_resolved)
            drain_env["OUTBOX_LOCK_FILE"] = str(Path(tmp) / ".outbox.drain.lock")
            with mock.patch.dict(os.environ, drain_env, clear=True):
                cfg = outbox.DrainConfig.from_env(
                    insight_url=server.url(), schema_negotiation_ttl=0
                )
                summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(summary["event_schema_used"], "v1")
            self.assertEqual(server.get_requests, [])
            self.assertEqual(server.requests[0]["body"]["events"][0]["payload_version"], 1)

    def test_docs_record_new_defaults_and_reconcile_command(self) -> None:
        readme = Path("README.md").read_text(encoding="utf-8")
        agents = Path("AGENTS.md").read_text(encoding="utf-8")
        for text in (readme, agents):
            for key in (
                "OUTBOX_SEQ_V2",
                "OUTBOX_TOTAL_TIMEOUT_SECONDS",
                "DB_BUSY_RETRY_ATTEMPTS",
                "reconcile-outbox",
            ):
                self.assertIn(key, text)
        self.assertNotIn("（默认 auto）", agents)
        self.assertNotIn(
            "| `OUTBOX_EVENT_SCHEMA` / `OUTBOX_CAPABILITIES_PATH` / "
            "`OUTBOX_SCHEMA_NEGOTIATION_TTL_SECONDS` | `auto`",
            readme,
        )


class EntrypointReconcileTests(unittest.TestCase):
    def test_entrypoint_routes_reconcile_outbox_with_default_db(self) -> None:
        text = Path("docker/entrypoint.sh").read_text(encoding="utf-8")
        self.assertIn("drain-outbox|reconcile-outbox)", text)
        start = text.index("drain-outbox|reconcile-outbox)")
        branch = text[start:text.index("\n  live|live-news)", start)]
        self.assertIn("news_crawler.py \"$cmd\" \"$@\"", branch)
        self.assertIn("news_crawler.py \"$cmd\" --db \"$DB_PATH\" \"$@\"", branch)
        self.assertIn("--db=*) has_db=1", branch)


if __name__ == "__main__":
    unittest.main()
