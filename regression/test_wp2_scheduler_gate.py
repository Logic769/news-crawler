"""WP2 scheduler readiness gate: fail-closed, route latch, no dual trigger.

Covers design matrix T-RDY-10..14 (crawler side). All readiness targets are
local mocks; subprocess/trigger/drain are patched.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import analysis_contract
import news_crawler
import scheduler
from regression import wp2_test_helpers as h

SECRET_KEY = "SECRET-INSIGHT-KEY"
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
        "reasons": ["stage_queue_mode_not_worker", "worker_heartbeat_missing"],
        "checks": {"ingest": {"ok": True, "payload_versions": [1, 2]}},
    },
}


def _args(tmp: str, insight_url: str, **overrides: Any) -> argparse.Namespace:
    values: dict[str, Any] = {
        "db": str(Path(tmp) / "news.db"),
        "config": str(Path(tmp) / "sources.json"),
        "days": 3,
        "lock_file": str(Path(tmp) / ".crawl.lock"),
        "insight_url": insight_url,
        "insight_api_key": SECRET_KEY,
        "analyze_limit": 1000,
        "lock_retry_seconds": 60,
        "scheduler_backoff_base": 30.0,
        "scheduler_backoff_max": 3600.0,
        "outbox_drain": True,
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


def _use_readiness(server: h.MockInsight, status: int, body: Any) -> None:
    def handler(path: str, headers: dict[str, str]) -> tuple[int, dict[str, str], Any]:
        if path == "/v1/ingest/readiness":
            return status, {}, body
        return 404, {}, {"code": 404}

    server.get_handler = handler


def _init_db(tmp: str) -> str:
    db = str(Path(tmp) / "news.db")
    conn = news_crawler.init_db(db)
    conn.close()
    return db


def _state(db: str) -> dict[str, Any]:
    rows = h.rows(db, "scheduler_state", order="job_name")
    return rows[0] if rows else {}


def _run_execute(args: argparse.Namespace) -> tuple[int, mock.MagicMock, mock.MagicMock, mock.MagicMock]:
    with mock.patch.object(scheduler.subprocess, "Popen") as popen, mock.patch.object(
        scheduler, "_run_outbox_cycle"
    ) as drain, mock.patch.object(scheduler, "trigger_analysis") as trigger:
        popen.return_value.wait.return_value = 0
        code = scheduler.execute_once(args)
    return code, drain, trigger, popen


class ReadinessGateTests(unittest.TestCase):
    def test_tready_10_not_ready_keeps_legacy_route_without_drain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            _use_readiness(server, 503, NOT_READY_BODY)
            args = _args(tmp, server.url(), legacy_trigger=True)
            code, drain, trigger, _ = _run_execute(args)
            self.assertEqual(code, 0)
            drain.assert_not_called()
            trigger.assert_called_once()
            state = _state(db)
            self.assertEqual(int(state["outbox_route_active"]), 0)
            gate = json.loads(state["last_outbox_readiness_json"])
            self.assertFalse(gate["ready"])
            self.assertIn("stage_queue_mode_not_worker", gate["reasons"])
            self.assertEqual(gate["route_active"], 0)
            blob = json.dumps(state, ensure_ascii=False)
            self.assertNotIn(SECRET_KEY, blob)
            self.assertNotIn(server.url(), blob)
            readiness_reqs = [
                r for r in server.get_requests if r["path"] == "/v1/ingest/readiness"
            ]
            self.assertEqual(len(readiness_reqs), 1)
            self.assertEqual(readiness_reqs[0]["headers"].get("x-api-key"), SECRET_KEY)

    def test_tready_10_ready_switches_to_outbox_and_blocks_dual_trigger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            _use_readiness(server, 200, READY_BODY)
            args = _args(tmp, server.url(), legacy_trigger=True)
            with self.assertLogs("scheduler", level="INFO") as logs:
                code, drain, trigger, _ = _run_execute(args)
            self.assertEqual(code, 0)
            drain.assert_called_once_with(args)
            trigger.assert_not_called()
            self.assertTrue(any("dual_trigger_blocked" in line for line in logs.output))
            state = _state(db)
            self.assertEqual(int(state["outbox_route_active"]), 1)
            gate = json.loads(state["last_outbox_readiness_json"])
            self.assertTrue(gate["ready"])
            self.assertEqual(gate["reasons"], [])
            self.assertEqual(gate["route_active"], 1)
            self.assertEqual(int(state["outbox_route_active"]), 1)

    def test_tready_10_gate_failure_variants_fail_closed(self) -> None:
        def timeout_handler(path: str, headers: dict[str, str]) -> tuple[int, dict[str, str], Any]:
            if path == "/v1/ingest/readiness":
                time.sleep(0.8)
                return 200, {}, READY_BODY
            return 404, {}, {"code": 404}

        cases: list[tuple[str, Any, int | None, Any, str]] = [
            ("endpoint_missing", None, 404, "not found", "readiness_endpoint_missing"),
            ("auth_failed", None, 401, {"code": 401}, "readiness_auth_failed"),
            ("invalid_json", None, 200, "not-json", "readiness_invalid_response"),
            ("v1_only", None, 200, READY_BODY_V1, "receiver_schema_v2_required"),
            ("timeout", timeout_handler, None, None, "readiness_timeout"),
        ]
        for name, handler, status, body, expected in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
                _init_db(tmp)
                if handler is not None:
                    server.get_handler = handler
                else:
                    assert status is not None
                    _use_readiness(server, status, body)
                args = _args(
                    tmp,
                    server.url(),
                    legacy_trigger=True,
                    outbox_readiness_timeout=0.25 if name == "timeout" else 1.0,
                )
                code, drain, trigger, _ = _run_execute(args)
                self.assertEqual(code, 0)
                drain.assert_not_called()
                trigger.assert_called_once()
                state = _state(args.db)
                gate = json.loads(state["last_outbox_readiness_json"])
                self.assertFalse(gate["ready"])
                self.assertIn(expected, gate["reasons"])
                self.assertEqual(int(state["outbox_route_active"]), 0)
        # unreachable / invalid endpoint
        with tempfile.TemporaryDirectory() as tmp:
            db = _init_db(tmp)
            args = _args(tmp, "not-a-url", legacy_trigger=True)
            code, drain, trigger, _ = _run_execute(args)
            self.assertEqual(code, 0)
            drain.assert_not_called()
            trigger.assert_called_once()
            gate = json.loads(_state(db)["last_outbox_readiness_json"])
            self.assertFalse(gate["ready"])
            self.assertIn("readiness_unreachable", gate["reasons"])

    def test_tready_11_route_active_fail_closed_no_drain_no_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            h.seed(db, content="pending body")
            now = analysis_contract.format_utc()
            h.execute(
                db,
                "INSERT INTO scheduler_state (job_name, updated_at, outbox_route_active) "
                "VALUES ('crawl', ?, 1) ON CONFLICT(job_name) DO UPDATE SET outbox_route_active = 1",
                (now,),
            )
            _use_readiness(server, 503, NOT_READY_BODY)
            args = _args(tmp, server.url(), legacy_trigger=True)
            code, drain, trigger, _ = _run_execute(args)
            self.assertEqual(code, 0)
            drain.assert_not_called()
            trigger.assert_not_called()
            state = _state(db)
            self.assertEqual(int(state["outbox_route_active"]), 1)
            gate = json.loads(state["last_outbox_readiness_json"])
            self.assertFalse(gate["ready"])
            self.assertIn("stage_queue_mode_not_worker", gate["reasons"])
            self.assertEqual(gate["route_active"], 1)
            self.assertEqual(h.rows(db)[0]["status"], "pending")
            self.assertEqual(h.rows(db)[0]["attempts"], 0)
            self.assertEqual(server.requests, [])

    def test_tready_12_gate_disabled_restores_old_drain_behaviour(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            args = _args(
                tmp,
                server.url(),
                outbox_readiness_gate=False,
                legacy_trigger=False,
            )
            code, drain, trigger, _ = _run_execute(args)
            self.assertEqual(code, 0)
            drain.assert_called_once_with(args)
            trigger.assert_not_called()
            state = _state(db)
            gate = json.loads(state["last_outbox_readiness_json"])
            self.assertTrue(gate["gate_disabled"])
            self.assertEqual(gate["reasons"], ["gate_disabled"])
            self.assertEqual(int(state["outbox_route_active"]), 0)
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            args = _args(
                tmp,
                server.url(),
                outbox_readiness_gate=False,
                legacy_trigger=True,
            )
            code, drain, trigger, _ = _run_execute(args)
            self.assertEqual(code, 0)
            drain.assert_called_once_with(args)
            trigger.assert_called_once()
            self.assertEqual(int(_state(db)["outbox_route_active"]), 0)

    def test_tready_13_periodic_run_forever_drain_gated(self) -> None:
        fixed_now = dt.datetime(2026, 12, 30, 15, 0, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
        latest_key = "2026-12-30T07:00:00.000Z"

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

        for ready in (False, True):
            with self.subTest(ready=ready), tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
                db = _init_db(tmp)
                h.execute(
                    db,
                    "INSERT INTO scheduler_state (job_name, last_scheduled_for, updated_at) "
                    "VALUES ('crawl', ?, ?) ON CONFLICT(job_name) DO UPDATE SET "
                    "last_scheduled_for = excluded.last_scheduled_for",
                    (latest_key, analysis_contract.format_utc()),
                )
                if ready:
                    _use_readiness(server, 200, READY_BODY)
                else:
                    _use_readiness(server, 503, NOT_READY_BODY)
                args = _args(tmp, server.url(), outbox_interval=1, legacy_trigger=True)
                with mock.patch.object(scheduler, "_run_outbox_cycle") as drain, mock.patch.object(
                    scheduler, "trigger_analysis"
                ) as trigger, mock.patch.object(scheduler.subprocess, "Popen") as popen, mock.patch.object(
                    scheduler, "execute_once"
                ) as execute_once:
                    code = scheduler.run_forever(
                        args, now_fn=lambda _tz: fixed_now, stop_event=FakeStop()  # type: ignore[arg-type]
                    )
                self.assertEqual(code, 0)
                execute_once.assert_not_called()
                popen.assert_not_called()
                trigger.assert_not_called()
                if ready:
                    drain.assert_called_once_with(args)
                    self.assertEqual(int(_state(db)["outbox_route_active"]), 1)
                    gate = json.loads(_state(db)["last_outbox_readiness_json"])
                    self.assertTrue(gate["ready"])
                else:
                    drain.assert_not_called()
                    self.assertEqual(int(_state(db)["outbox_route_active"]), 0)
                    gate = json.loads(_state(db)["last_outbox_readiness_json"])
                    self.assertFalse(gate["ready"])
                    self.assertIn("stage_queue_mode_not_worker", gate["reasons"])

    def test_tready_14_local_outbox_thresholds_block_ready_insight(self) -> None:
        # pending count threshold
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            h.seed(db, url="https://e.com/a", content="a")
            h.seed(db, url="https://e.com/b", content="b")
            _use_readiness(server, 200, READY_BODY)
            args = _args(
                tmp, server.url(), legacy_trigger=True, outbox_readiness_max_pending_count=1
            )
            code, drain, trigger, _ = _run_execute(args)
            self.assertEqual(code, 0)
            drain.assert_not_called()
            trigger.assert_called_once()
            gate = json.loads(_state(db)["last_outbox_readiness_json"])
            self.assertFalse(gate["ready"])
            self.assertIn("outbox_pending_count_threshold", gate["reasons"])
            self.assertEqual(gate["local"]["pending_count"], 2)
        # pending age threshold
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            h.seed(db, url="https://e.com/a", content="a")
            h.execute(
                db,
                "UPDATE article_outbox SET created_at = ? WHERE seq = 1",
                ("2020-01-01T00:00:00.000Z",),
            )
            _use_readiness(server, 200, READY_BODY)
            args = _args(
                tmp, server.url(), legacy_trigger=True, outbox_readiness_max_pending_age=10
            )
            code, drain, trigger, _ = _run_execute(args)
            self.assertEqual(code, 0)
            drain.assert_not_called()
            trigger.assert_called_once()
            gate = json.loads(_state(db)["last_outbox_readiness_json"])
            self.assertFalse(gate["ready"])
            self.assertIn("outbox_pending_age_threshold", gate["reasons"])
            self.assertGreater(gate["local"]["oldest_pending_age_seconds"], 10)
        # recent dead threshold
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            h.seed(db, url="https://e.com/a", content="a")
            now = analysis_contract.format_utc()
            h.execute(
                db,
                "UPDATE article_outbox SET status = 'dead', dead_at = ?, last_error_code = 'http_401' "
                "WHERE seq = 1",
                (now,),
            )
            _use_readiness(server, 200, READY_BODY)
            args = _args(
                tmp, server.url(), legacy_trigger=True, outbox_readiness_max_recent_dead=0
            )
            code, drain, trigger, _ = _run_execute(args)
            self.assertEqual(code, 0)
            drain.assert_not_called()
            trigger.assert_called_once()
            gate = json.loads(_state(db)["last_outbox_readiness_json"])
            self.assertFalse(gate["ready"])
            self.assertIn("outbox_recent_dead_threshold", gate["reasons"])
            self.assertEqual(gate["local"]["recent_dead"], 1)
        # thresholds satisfied -> ready and drain enabled (dead older than window ignored)
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            h.seed(db, url="https://e.com/a", content="a")
            h.seed(db, url="https://e.com/b", content="b")
            _use_readiness(server, 200, READY_BODY)
            args = _args(
                tmp,
                server.url(),
                legacy_trigger=True,
                outbox_readiness_max_pending_count=2,
                outbox_readiness_max_pending_age=0,
            )
            code, drain, trigger, _ = _run_execute(args)
            self.assertEqual(code, 0)
            drain.assert_called_once_with(args)
            trigger.assert_not_called()
            gate = json.loads(_state(db)["last_outbox_readiness_json"])
            self.assertTrue(gate["ready"])

    def test_parser_exposes_readiness_defaults_and_env(self) -> None:
        parser = scheduler.build_parser()
        args = parser.parse_args(["--once"])
        self.assertTrue(args.outbox_readiness_gate)
        self.assertEqual(args.outbox_readiness_path, "/v1/ingest/readiness")
        self.assertEqual(args.outbox_readiness_timeout, 5.0)
        self.assertFalse(args.outbox_readiness_require_schema_v2)
        self.assertEqual(args.outbox_readiness_max_pending_age, 1800)
        self.assertEqual(args.outbox_readiness_max_pending_count, 1000)
        self.assertEqual(args.outbox_readiness_dead_window, 3600)
        self.assertEqual(args.outbox_readiness_max_recent_dead, 0)
        env = {
            "OUTBOX_DRAIN_READINESS_GATE": "0",
            "OUTBOX_READINESS_PATH": "/v1/ingest/ready",
            "OUTBOX_READINESS_TIMEOUT_SECONDS": "2.5",
            "OUTBOX_READINESS_REQUIRE_SCHEMA_V2": "0",
            "OUTBOX_READINESS_MAX_PENDING_AGE_SECONDS": "60",
            "OUTBOX_READINESS_MAX_PENDING_COUNT": "5",
            "OUTBOX_READINESS_DEAD_WINDOW_SECONDS": "120",
            "OUTBOX_READINESS_MAX_RECENT_DEAD": "3",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            env_parser = scheduler.build_parser()
            env_args = env_parser.parse_args(["--once"])
        self.assertFalse(env_args.outbox_readiness_gate)
        self.assertEqual(env_args.outbox_readiness_path, "/v1/ingest/ready")
        self.assertEqual(env_args.outbox_readiness_timeout, 2.5)
        self.assertFalse(env_args.outbox_readiness_require_schema_v2)
        self.assertEqual(env_args.outbox_readiness_max_pending_age, 60)
        self.assertEqual(env_args.outbox_readiness_max_pending_count, 5)
        self.assertEqual(env_args.outbox_readiness_dead_window, 120)
        self.assertEqual(env_args.outbox_readiness_max_recent_dead, 3)


def _readonly_ledger(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(
        f"file:{Path(db_path).as_posix()}?mode=ro", uri=True, timeout=30
    )
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


class RouteLatchFailClosedTests(unittest.TestCase):
    def test_route_latch_write_failure_blocks_drain_and_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            h.seed(db, content="pending body")
            _use_readiness(server, 200, READY_BODY)
            args = _args(tmp, server.url(), legacy_trigger=True)
            outcome = {"status": "succeeded", "counts": {"ok": 1}}
            with mock.patch.object(
                scheduler, "_connect_ledger", side_effect=_readonly_ledger
            ), mock.patch.object(scheduler, "_run_outbox_cycle") as drain, mock.patch.object(
                scheduler, "trigger_analysis"
            ) as trigger:
                scheduler._post_crawl_analysis_route(args, outcome)
                drain.assert_not_called()
                trigger.assert_not_called()
                # periodic path must also fail closed when latch/write fails
                scheduler._periodic_outbox_drain(args)
                drain.assert_not_called()
            state = _state(db)
            self.assertEqual(int(state.get("outbox_route_active") or 0), 0)
            self.assertIsNone(state.get("last_outbox_readiness_json"))
            self.assertEqual(h.rows(db)[0]["status"], "pending")
            self.assertEqual(h.rows(db)[0]["attempts"], 0)
            self.assertEqual(server.requests, [])

    def test_route_state_read_failure_fail_closed_preserves_latch(self) -> None:
        # real unavailable path: db path is a directory -> read fails (not default 0)
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            _init_db(tmp)
            _use_readiness(server, 200, READY_BODY)
            bad_db = Path(tmp) / "not-a-db-dir"
            bad_db.mkdir()
            args = _args(tmp, server.url(), legacy_trigger=True)
            args.db = str(bad_db)
            outcome = {"status": "succeeded", "counts": {"ok": 1}}
            with mock.patch.object(scheduler, "_run_outbox_cycle") as drain, mock.patch.object(
                scheduler, "trigger_analysis"
            ) as trigger:
                scheduler._post_crawl_analysis_route(args, outcome)
                scheduler._periodic_outbox_drain(args)
                drain.assert_not_called()
                trigger.assert_not_called()
        # previously latched route_active=1 + read failure: never reset to 0, no legacy
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            h.execute(
                db,
                "INSERT INTO scheduler_state (job_name, updated_at, outbox_route_active) "
                "VALUES ('crawl', ?, 1) ON CONFLICT(job_name) DO UPDATE SET outbox_route_active = 1",
                (analysis_contract.format_utc(),),
            )
            _use_readiness(server, 200, READY_BODY)
            args = _args(tmp, server.url(), legacy_trigger=True)
            unavailable = {
                "available": False,
                "route_active": None,
                "last_gate": None,
                "last_gate_at": None,
            }
            with mock.patch.object(
                scheduler, "_read_outbox_route_state", return_value=unavailable
            ), mock.patch.object(scheduler, "_run_outbox_cycle") as drain, mock.patch.object(
                scheduler, "trigger_analysis"
            ) as trigger:
                scheduler._post_crawl_analysis_route(
                    args, {"status": "succeeded", "counts": {"ok": 1}}
                )
                drain.assert_not_called()
                trigger.assert_not_called()
            state = _state(db)
            self.assertEqual(int(state["outbox_route_active"]), 1)
            gate = json.loads(state["last_outbox_readiness_json"])
            self.assertIn("route_state_unavailable", gate["reasons"])
            self.assertEqual(gate["route_active"], 1)

    def test_latch_committed_before_drain_and_concurrent_not_ready_no_dual(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = _init_db(tmp)
            h.seed(db, content="pending body")
            ready_flag = {"ready": True}

            def handler(path: str, headers: dict[str, str]) -> tuple[int, dict[str, str], Any]:
                if path == "/v1/ingest/readiness":
                    if ready_flag["ready"]:
                        return 200, {}, READY_BODY
                    return 503, {}, NOT_READY_BODY
                return 404, {}, {"code": 404}

            server.get_handler = handler
            args = _args(tmp, server.url(), legacy_trigger=True)
            outcome = {"status": "succeeded", "counts": {"ok": 1}}
            entered = threading.Event()
            release = threading.Event()
            observed: dict[str, Any] = {}
            worker_error: list[BaseException] = []

            def fake_drain(_args: argparse.Namespace) -> dict[str, Any]:
                conn = sqlite3.connect(db)
                try:
                    row = conn.execute(
                        "SELECT outbox_route_active, last_outbox_readiness_json "
                        "FROM scheduler_state WHERE job_name = 'crawl'"
                    ).fetchone()
                finally:
                    conn.close()
                observed["route_active"] = int(row[0] or 0)
                observed["gate"] = json.loads(row[1])
                entered.set()
                release.wait(timeout=15)
                return {"claimed": 0}

            def not_ready_route() -> None:
                try:
                    entered.wait(timeout=15)
                    ready_flag["ready"] = False
                    scheduler._post_crawl_analysis_route(args, outcome)
                except BaseException as exc:  # noqa: BLE001
                    worker_error.append(exc)
                finally:
                    release.set()

            with mock.patch.object(
                scheduler, "_run_outbox_cycle", side_effect=fake_drain
            ) as drain, mock.patch.object(scheduler, "trigger_analysis") as trigger:
                thread = threading.Thread(target=not_ready_route)
                thread.start()
                scheduler._post_crawl_analysis_route(args, outcome)
                thread.join(timeout=20)
            self.assertEqual(worker_error, [])
            drain.assert_called_once()
            trigger.assert_not_called()
            # drain 被调用之前 outbox_route_active=1 已经提交并可被其它连接读到
            self.assertEqual(observed["route_active"], 1)
            self.assertTrue(observed["gate"]["ready"])
            state = _state(db)
            self.assertEqual(int(state["outbox_route_active"]), 1)
            gate = json.loads(state["last_outbox_readiness_json"])
            self.assertFalse(gate["ready"])
            self.assertEqual(gate["route_active"], 1)
            self.assertIn("stage_queue_mode_not_worker", gate["reasons"])

    def test_route_latch_is_monotonic_never_1_to_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = _init_db(tmp)
            self.assertTrue(
                scheduler._persist_outbox_gate_state(
                    db,
                    ready=True,
                    reasons=[],
                    checked_at="2026-12-30T07:00:00.000Z",
                    route_active=1,
                )
            )
            self.assertEqual(int(_state(db)["outbox_route_active"]), 1)
            # 调用方持有旧读值 0 / 传 None 都不能把已提交的 1 写回 0
            self.assertTrue(
                scheduler._persist_outbox_gate_state(
                    db,
                    ready=False,
                    reasons=["stage_queue_mode_not_worker"],
                    checked_at="2026-12-30T07:00:05.000Z",
                    route_active=0,
                )
            )
            state = _state(db)
            self.assertEqual(int(state["outbox_route_active"]), 1)
            gate = json.loads(state["last_outbox_readiness_json"])
            self.assertEqual(gate["route_active"], 1)
            self.assertTrue(
                scheduler._persist_outbox_gate_state(
                    db,
                    ready=False,
                    reasons=["stage_queue_mode_not_worker"],
                    checked_at="2026-12-30T07:00:10.000Z",
                    route_active=None,
                )
            )
            state = _state(db)
            self.assertEqual(int(state["outbox_route_active"]), 1)
            self.assertEqual(json.loads(state["last_outbox_readiness_json"])["route_active"], 1)

    def test_m5_stale_read_interleave_execute_and_periodic_no_writeback_no_legacy(self) -> None:
        not_ready = {
            "ready": False,
            "reasons": ["stage_queue_mode_not_worker"],
            "checked_at": "2026-12-30T07:00:05.000Z",
            "http_status": 503,
            "local": {
                "pending_count": 1,
                "oldest_pending_age_seconds": 5,
                "recent_dead": 0,
            },
        }
        for path in ("execute", "periodic"):
            with (
                self.subTest(path=path),
                tempfile.TemporaryDirectory() as tmp,
                h.mock_insight() as server,
            ):
                db = _init_db(tmp)
                h.seed(db, content="pending body")
                args = _args(tmp, server.url(), legacy_trigger=True)
                outcome = {"status": "succeeded", "counts": {"ok": 1}}
                latched = {"done": False}

                def fake_check(
                    _args: argparse.Namespace,
                    *a: Any,
                    _db: str = db,
                    _latched: dict[str, bool] = latched,
                    **kw: Any,
                ) -> dict[str, Any]:
                    # not-ready 路径已先读到 route_active=0；此处另一路径在
                    # check_outbox_readiness 期间提交锁存 1。
                    if not _latched["done"]:
                        _latched["done"] = True
                        ok = scheduler._persist_outbox_gate_state(
                            _db,
                            ready=True,
                            reasons=[],
                            checked_at="2026-12-30T07:00:00.000Z",
                            route_active=1,
                        )
                        self.assertTrue(ok)
                    return not_ready

                with mock.patch.object(
                    scheduler, "check_outbox_readiness", side_effect=fake_check
                ), mock.patch.object(scheduler, "_run_outbox_cycle") as drain, mock.patch.object(
                    scheduler, "trigger_analysis"
                ) as trigger:
                    if path == "execute":
                        scheduler._post_crawl_analysis_route(args, outcome)
                    else:
                        scheduler._periodic_outbox_drain(args)
                self.assertTrue(latched["done"])
                drain.assert_not_called()
                trigger.assert_not_called()
                state = _state(db)
                self.assertEqual(int(state["outbox_route_active"]), 1)
                gate = json.loads(state["last_outbox_readiness_json"])
                self.assertFalse(gate["ready"])
                self.assertEqual(gate["reasons"], ["stage_queue_mode_not_worker"])
                self.assertEqual(gate["route_active"], 1)
                # 其它待发事件保持 pending，未发生 drain/legacy 双路
                self.assertEqual(h.rows(db)[0]["status"], "pending")
                self.assertEqual(h.rows(db)[0]["attempts"], 0)

    def test_run_outbox_cycle_passes_args_api_key_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _init_db(tmp)
            args = _args(tmp, "http://127.0.0.1:1")
            env = {"INSIGHT_API_KEY": "env-key"}
            with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(
                scheduler.outbox_module, "drain_outbox", return_value={"claimed": 0}
            ) as drain:
                result = scheduler._run_outbox_cycle(args)
            self.assertEqual(result, {"claimed": 0})
            self.assertEqual(drain.call_count, 1)
            config = drain.call_args.args[1]
            self.assertEqual(config.api_key, SECRET_KEY)
            self.assertEqual(config.insight_url, "http://127.0.0.1:1")


class ComposeWhitelistWp2Tests(unittest.TestCase):
    def test_compose_whitelists_wp2_env_and_docs_mention_them(self) -> None:
        import yaml

        compose = yaml.safe_load(Path("docker-compose.yml").read_text(encoding="utf-8"))
        scheduler_env = compose["services"]["scheduler"]["environment"]
        api_env = compose["services"]["api"]["environment"]
        for key in (
            "OUTBOX_MAX_BATCH_BYTES",
            "OUTBOX_MAX_EVENT_BYTES",
            "OUTBOX_EVENT_SCHEMA",
            "OUTBOX_CAPABILITIES_PATH",
            "OUTBOX_SCHEMA_NEGOTIATION_TTL_SECONDS",
            "OUTBOX_DRAIN_READINESS_GATE",
            "OUTBOX_READINESS_PATH",
            "OUTBOX_READINESS_TIMEOUT_SECONDS",
            "OUTBOX_READINESS_REQUIRE_SCHEMA_V2",
            "OUTBOX_READINESS_MAX_PENDING_AGE_SECONDS",
            "OUTBOX_READINESS_MAX_PENDING_COUNT",
            "OUTBOX_READINESS_DEAD_WINDOW_SECONDS",
            "OUTBOX_READINESS_MAX_RECENT_DEAD",
        ):
            self.assertIn(key, scheduler_env)
        self.assertIn("NEWS_OUTBOX_REPLAY_API_ENABLED", api_env)
        readme = Path("README.md").read_text(encoding="utf-8")
        agents = Path("AGENTS.md").read_text(encoding="utf-8")
        for name in (
            "OUTBOX_MAX_BATCH_BYTES",
            "OUTBOX_EVENT_SCHEMA",
            "OUTBOX_DRAIN_READINESS_GATE",
            "NEWS_OUTBOX_REPLAY_API_ENABLED",
            "--replay-dead",
        ):
            self.assertIn(name, readme)
        for name in (
            "OUTBOX_MAX_BATCH_BYTES",
            "OUTBOX_EVENT_SCHEMA",
            "OUTBOX_DRAIN_READINESS_GATE",
            "outbox_route_active",
            "/v1/outbox/summary",
        ):
            self.assertIn(name, agents)


READY_BODY_V1: dict[str, Any] = {
    "code": 0,
    "msg": "ok",
    "data": {
        "ready": True,
        "checked_at": "2026-12-30T07:00:00.000Z",
        "reasons": [],
        "checks": {"ingest": {"ok": True, "payload_versions": [1]}},
    },
}


if __name__ == "__main__":
    unittest.main()
