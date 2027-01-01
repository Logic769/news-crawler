"""CodeRabbit PR #51 fixes: env NaN, outbox deadline/freeze/budget, reconcile gaps."""

from __future__ import annotations

import datetime as dt
import json
import os
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import analysis_contract
import news_crawler
import outbox
import reconcile_outbox
from regression import wp2_test_helpers as h

NOW = dt.datetime(2030, 1, 1, 0, 0, 0, tzinfo=dt.timezone.utc)


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("OUTBOX_", "INSIGHT_", "DB_BUSY_", "NEWS_"))
    }
    if extra:
        env.update(extra)
    return env


class EnvNumberValidationTests(unittest.TestCase):
    def test_busy_retry_rejects_nan_and_inf_values(self) -> None:
        keys = (
            "DB_BUSY_RETRY_ATTEMPTS",
            "DB_BUSY_RETRY_BASE_SECONDS",
            "DB_BUSY_RETRY_MAX_SECONDS",
            "DB_BUSY_RETRY_TOTAL_SECONDS",
        )
        for key in keys:
            for value in ("nan", "NaN", "inf", "-inf"):
                with self.subTest(key=key, value=value), mock.patch.dict(
                    os.environ, _clean_env({key: value}), clear=True
                ):
                    with self.assertRaises(ValueError):
                        analysis_contract.busy_retry_settings()

    def test_outbox_float_env_rejects_nan(self) -> None:
        for key, value in (
            ("OUTBOX_TIMEOUT_SECONDS", "nan"),
            ("OUTBOX_TOTAL_TIMEOUT_SECONDS", "inf"),
            ("OUTBOX_BACKOFF_BASE_SECONDS", "-inf"),
        ):
            with self.subTest(key=key, value=value), mock.patch.dict(
                os.environ, _clean_env({key: value}), clear=True
            ):
                with self.assertRaises(ValueError):
                    outbox.DrainConfig.from_env(insight_url="http://127.0.0.1:1")


class ReconcileNamespaceGapTests(unittest.TestCase):
    def test_other_namespace_occupied_seq_is_not_reported_as_gap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", namespace="news")
            h.seed(db, url="https://e.com/b", namespace="other")
            h.seed(db, url="https://e.com/c", namespace="news")
            summary = reconcile_outbox.reconcile_summary(db, namespace="news", now=NOW)
            self.assertEqual(summary["gap_types"]["seq_gap"], 0)
            self.assertEqual(summary["seq"]["gap_count"], 0)
            self.assertEqual(summary["seq"]["gaps"], [])
            self.assertEqual(summary["seq"]["min"], 1)
            self.assertEqual(summary["seq"]["max"], 3)
            self.assertEqual(summary["seq"]["count"], 2)
            self.assertEqual(reconcile_outbox.reconcile_summary(db, now=NOW)["seq"]["gap_count"], 0)

    def test_true_global_gap_within_namespace_span_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", namespace="news")
            h.seed(db, url="https://e.com/b", namespace="other")
            h.seed(db, url="https://e.com/c", namespace="other")
            h.seed(db, url="https://e.com/d", namespace="news")
            h.execute(db, "DELETE FROM article_outbox WHERE seq = 3")
            news_summary = reconcile_outbox.reconcile_summary(db, namespace="news", now=NOW)
            self.assertEqual(news_summary["gap_types"]["seq_gap"], 1)
            self.assertEqual(news_summary["seq"]["gap_count"], 1)
            self.assertEqual(
                news_summary["seq"]["gaps"],
                [{"from": 3, "to": 3, "size": 1}],
            )
            other_summary = reconcile_outbox.reconcile_summary(db, namespace="other", now=NOW)
            self.assertEqual(other_summary["seq"]["gap_count"], 0)


class _DripServer:
    """Raw TCP server that drips response status line/headers one byte at a time."""

    def __init__(self, *, interval: float = 0.03) -> None:
        self.interval = interval
        self.response = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: application/json\r\n"
            b"X-Slow: " + b"a" * 20 + b"\r\n"
            b"Content-Length: 2\r\n\r\n{}"
        )
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(5)
        self._sock.settimeout(0.05)
        self.port = int(self._sock.getsockname()[1])
        self.url = f"http://127.0.0.1:{self.port}"
        self.requests = 0
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            self.requests += 1
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(0.5)
            try:
                conn.recv(65536)
            except OSError:
                pass
            for byte in self.response:
                if self._stop.is_set():
                    return
                conn.sendall(bytes([byte]))
                time.sleep(self.interval)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=1.0)


class _ChunkDripServer:
    """Immediate headers, then slow drip of chunk length line or trailer bytes."""

    def __init__(self, *, body: bytes, phase: str = "chunk_line", interval: float = 0.04) -> None:
        self.interval = interval
        self.phase = phase
        self.body = body
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(5)
        self._sock.settimeout(0.05)
        self.port = int(self._sock.getsockname()[1])
        self.url = f"http://127.0.0.1:{self.port}"
        self.requests = 0
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            self.requests += 1
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(0.5)
            try:
                conn.recv(65536)
            except OSError:
                pass
            conn.sendall(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n"
            )
            chunk = f"{len(self.body):x}\r\n".encode("ascii") + self.body + b"\r\n"
            trailer = b"0\r\nX-Slow-Trailer: " + b"a" * 20 + b"\r\n\r\n"
            if self.phase == "chunk_line":
                slow = chunk + trailer
            else:
                conn.sendall(chunk)
                slow = trailer
            for byte in slow:
                if self._stop.is_set():
                    return
                conn.sendall(bytes([byte]))
                time.sleep(self.interval)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=1.0)


class OutboxDeadlineBudgetTests(unittest.TestCase):
    def test_post_header_drip_respects_total_wall_deadline(self) -> None:
        server = _DripServer()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                db = str(Path(tmp) / "news.db")
                h.seed(db)
                cfg = h.make_config(
                    server.url, event_schema="v1", timeout=5.0, total_timeout=0.35,
                    max_attempts=3, schema_negotiation_ttl=0,
                )
                started = time.monotonic()
                summary = outbox.drain_outbox(db, cfg, now=NOW)
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 1.2)
                self.assertEqual(summary["retried"], 1)
                self.assertEqual(summary["delivered"], 0)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["last_error_code"], "timeout")
                self.assertEqual(row["attempts"], 1)
                self.assertEqual(server.requests, 1)
        finally:
            server.close()

    def test_capabilities_header_drip_respects_total_wall_deadline(self) -> None:
        server = _DripServer()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                db = str(Path(tmp) / "news.db")
                h.seed(db)
                cfg = h.make_config(
                    server.url, event_schema="v2", timeout=5.0, total_timeout=0.35,
                    schema_negotiation_ttl=0,
                )
                started = time.monotonic()
                summary = outbox.drain_outbox(db, cfg, now=NOW)
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 1.2)
                self.assertEqual(summary["errors"][0]["code"], "capability_timeout")
                self.assertEqual(summary["claimed"], 0)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["attempts"], 0)
                self.assertEqual(server.requests, 1)
        finally:
            server.close()

    def test_post_chunked_slow_chunk_line_body_respects_watchdog(self) -> None:
        server = _ChunkDripServer(body=b'{"data":{"results":[]}}', phase="chunk_line")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                db = str(Path(tmp) / "news.db")
                h.seed(db)
                cfg = h.make_config(
                    server.url, event_schema="v1", timeout=5.0, total_timeout=0.35,
                    max_attempts=3, schema_negotiation_ttl=0,
                )
                started = time.monotonic()
                summary = outbox.drain_outbox(db, cfg, now=NOW)
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 1.0)
                self.assertEqual(summary["retried"], 1)
                self.assertEqual(summary["delivered"], 0)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["last_error_code"], "timeout")
                self.assertEqual(row["attempts"], 1)
        finally:
            server.close()

    def test_capabilities_chunked_slow_trailer_respects_watchdog(self) -> None:
        body = b'{"data":{"ingest":{"payload_versions":[1,2]}}}'
        server = _ChunkDripServer(body=body, phase="trailer")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                db = str(Path(tmp) / "news.db")
                h.seed(db)
                cfg = h.make_config(
                    server.url, event_schema="v2", timeout=5.0, total_timeout=0.35,
                    schema_negotiation_ttl=0,
                )
                started = time.monotonic()
                summary = outbox.drain_outbox(db, cfg, now=NOW)
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 1.0)
                self.assertEqual(summary["errors"][0]["code"], "capability_timeout")
                self.assertEqual(summary["claimed"], 0)
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["attempts"], 0)
        finally:
            server.close()

    def test_renew_leases_busy_exhaustion_releases_before_send(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            cfg = h.make_config(
                "http://127.0.0.1:9", event_schema="v1", timeout=10.0,
                total_timeout=0.25, max_attempts=1, schema_negotiation_ttl=0,
            )
            holder = sqlite3.connect(db, timeout=1, check_same_thread=False)
            orig_renew = outbox._renew_leases
            releasers: list[threading.Thread] = []
            posted: list[Any] = []

            def busy_renew(*args: Any, **kwargs: Any) -> None:
                holder.execute("BEGIN IMMEDIATE")
                t = threading.Thread(
                    target=OutboxDeadlineBudgetTests._release_after,
                    args=(holder, 0.45),
                    daemon=True,
                )
                t.start()
                releasers.append(t)
                return orig_renew(*args, **kwargs)

            with mock.patch.object(outbox, "_renew_leases", side_effect=busy_renew), mock.patch.object(
                outbox, "_post_batch", side_effect=lambda *a, **k: posted.append(1)
            ):
                summary = outbox.drain_outbox(db, cfg, now=NOW)
            for t in releasers:
                t.join(timeout=2)
            self.assertEqual(posted, [])
            self.assertEqual(summary["claimed"], 1)
            self.assertEqual(summary["retried"], 1)
            self.assertEqual(summary["requests_sent"], 0)
            self.assertEqual(summary["dead"], 0)
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 0)
            self.assertIsNone(row["first_attempt_at"])
            self.assertIsNone(row["lease_owner"])
            self.assertEqual(row["last_error_code"], "timeout")

    def test_renew_busy_after_413_parent_preserves_frozen_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", title="A", content="a")
            h.seed(db, url="https://e.com/b", title="B", content="b")
            cfg = h.make_config(
                "http://127.0.0.1:9", event_schema="v1", timeout=10.0,
                total_timeout=0.4, max_attempts=3, schema_negotiation_ttl=0,
            )
            holder = sqlite3.connect(db, timeout=1, check_same_thread=False)
            orig_renew = outbox._renew_leases
            renew_calls = {"n": 0}
            releasers: list[threading.Thread] = []
            posted: list[int] = []

            def renew_then_lock(*args: Any, **kwargs: Any) -> None:
                renew_calls["n"] += 1
                if renew_calls["n"] == 2:
                    holder.execute("BEGIN IMMEDIATE")
                    t = threading.Thread(
                        target=OutboxDeadlineBudgetTests._release_after,
                        args=(holder, 0.55),
                        daemon=True,
                    )
                    t.start()
                    releasers.append(t)
                return orig_renew(*args, **kwargs)

            def parent_413(
                config: Any, payloads: list[dict[str, Any]], deadline: float | None = None
            ) -> dict[str, Any]:
                posted.append(len(payloads))
                return {"status": 413, "headers": {}, "raw": ""}

            with mock.patch.object(outbox, "_renew_leases", side_effect=renew_then_lock), mock.patch.object(
                outbox, "_post_batch", side_effect=parent_413
            ):
                summary = outbox.drain_outbox(db, cfg, now=NOW)
            for t in releasers:
                t.join(timeout=2)
            self.assertEqual(renew_calls["n"], 2)
            self.assertEqual(posted, [2])
            self.assertEqual(summary["requests_sent"], 1)
            self.assertEqual(summary["retried"], 2)
            self.assertEqual(summary["dead"], 0)
            rows = h.rows(db)
            self.assertEqual([r["status"] for r in rows], ["pending", "pending"])
            self.assertTrue(all(r["attempts"] == 0 for r in rows))
            self.assertTrue(all(r["first_attempt_at"] is not None for r in rows))
            self.assertTrue(all(r["lease_owner"] is None for r in rows))

    def test_renew_leases_crossing_deadline_releases_without_consuming_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            cfg = h.make_config(
                "http://127.0.0.1:9", event_schema="v1", timeout=10.0,
                total_timeout=0.3, max_attempts=1, schema_negotiation_ttl=0,
            )
            clock = {"t": 0.0}
            posted: list[Any] = []

            def cross_deadline(*args: Any, **kwargs: Any) -> None:
                clock["t"] = 0.31

            def fail_post(*args: Any, **kwargs: Any) -> dict[str, Any]:
                posted.append(1)
                raise AssertionError("request must not start after deadline")

            with mock.patch.object(outbox, "_MONOTONIC", lambda: clock["t"]), mock.patch.object(
                outbox, "_renew_leases", side_effect=cross_deadline
            ), mock.patch.object(outbox, "_post_batch", side_effect=fail_post):
                summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(posted, [])
            self.assertEqual(summary["requests_sent"], 0)
            self.assertEqual(summary["retried"], 1)
            self.assertEqual(summary["dead"], 0)
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 0)
            self.assertIsNone(row["first_attempt_at"])
            self.assertEqual(row["last_error_code"], "timeout")
            self.assertIsNotNone(row["next_attempt_at"])

    def test_post_batch_deadline_before_start_reports_request_started_false(self) -> None:
        cfg = outbox.DrainConfig(
            insight_url="http://127.0.0.1:9", timeout=0.5, total_timeout=0.5,
        ).validate()
        response = outbox._post_batch(cfg, [], deadline=time.monotonic() - 1.0)
        self.assertIsNone(response["status"])
        self.assertEqual(response["transport_error"], "timeout")
        self.assertIs(response["request_started"], False)

    def test_not_started_timeout_releases_without_dead_lettering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            cfg = h.make_config(
                "http://127.0.0.1:9", event_schema="v1", timeout=10.0,
                total_timeout=10.0, max_attempts=1, schema_negotiation_ttl=0,
            )
            not_started: dict[str, Any] = {
                "status": None,
                "headers": {},
                "raw": "",
                "transport_error": "timeout",
                "request_started": False,
            }
            with mock.patch.object(outbox, "_post_batch", return_value=not_started):
                summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(summary["requests_sent"], 0)
            self.assertEqual(summary["retried"], 1)
            self.assertEqual(summary["dead"], 0)
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 0)
            self.assertIsNone(row["first_attempt_at"])

    def test_413_parent_sent_child_unsent_freezes_snapshot_and_uses_new_seq(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", title="A", content="v1-a")
            h.seed(db, url="https://e.com/b", title="B", content="v1-b")
            cfg = h.make_config(
                "http://127.0.0.1:9", event_schema="v1", timeout=10.0,
                total_timeout=0.35, max_attempts=3, schema_negotiation_ttl=0,
            )
            clock = {"t": 0.0}
            calls: list[list[str]] = []

            def parent_413(
                config: Any, payloads: list[dict[str, Any]], deadline: float | None = None
            ) -> dict[str, Any]:
                calls.append([str(p["event_id"]) for p in payloads])
                clock["t"] += 0.4
                return {"status": 413, "headers": {}, "raw": ""}

            with mock.patch.object(outbox, "_MONOTONIC", lambda: clock["t"]), mock.patch.object(
                outbox, "_post_batch", side_effect=parent_413
            ):
                first = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(len(calls), 1)
            self.assertEqual(first["requests_sent"], 1)
            self.assertEqual(first["retried"], 2)
            rows = h.rows(db)
            self.assertEqual([r["status"] for r in rows], ["pending", "pending"])
            self.assertTrue(all(r["attempts"] == 0 for r in rows))
            self.assertTrue(all(r["first_attempt_at"] is not None for r in rows))
            old_hash_a = str(rows[0]["content_hash"])

            conn = news_crawler.init_db(db)
            try:
                news_crawler.save_article(
                    conn,
                    "s",
                    "https://e.com/a",
                    title="A",
                    publish_time="2026-12-30 10:00:00",
                    timezone="Asia/Shanghai",
                    content="v2-a",
                    status="ok",
                    emit_outbox=False,
                )
            finally:
                conn.close()

            sent: list[list[dict[str, Any]]] = []

            def accept_all(
                config: Any, payloads: list[dict[str, Any]], deadline: float | None = None
            ) -> dict[str, Any]:
                sent.append(payloads)
                body = {
                    "data": {
                        "results": [
                            {"event_id": p["event_id"], "status": "accepted"}
                            for p in payloads
                        ]
                    }
                }
                return {"status": 200, "headers": {}, "raw": json.dumps(body)}

            clock["t"] = 10.0
            with mock.patch.object(outbox, "_MONOTONIC", lambda: clock["t"]), mock.patch.object(
                outbox, "_post_batch", side_effect=accept_all
            ):
                second = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=11))
            self.assertEqual(second["superseded"], 1)
            self.assertEqual(second["delivered"], 1)
            rows2 = h.rows(db)
            by_seq = {int(r["seq"]): r for r in rows2}
            self.assertEqual(by_seq[1]["status"], "superseded")
            self.assertEqual(by_seq[1]["last_error_code"], "superseded_by_snapshot_change")
            self.assertEqual(str(by_seq[1]["content_hash"]), old_hash_a)
            self.assertEqual(by_seq[2]["status"], "delivered")
            new_rows = [r for r in rows2 if int(r["seq"]) not in (1, 2)]
            self.assertEqual(len(new_rows), 1)
            new_row = new_rows[0]
            new_seq = int(new_row["seq"])
            self.assertGreater(new_seq, 2)
            self.assertEqual(new_row["status"], "pending")
            expected_hash = h.snapshot_hash(source="s", title="A", content="v2-a")
            self.assertEqual(str(new_row["content_hash"]), expected_hash)
            self.assertNotEqual(expected_hash, old_hash_a)
            superseded_event = next(
                e for e in second["events"] if e.get("status") == "superseded"
            )
            self.assertEqual(superseded_event["replacement_seq"], new_seq)

    def test_build_send_batch_busy_exhaustion_releases_claimed_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            cfg = h.make_config(
                "http://127.0.0.1:9", event_schema="v1", timeout=10.0,
                total_timeout=0.25, max_attempts=3, schema_negotiation_ttl=0,
            )
            holder = sqlite3.connect(db, timeout=1, check_same_thread=False)
            orig_build = outbox._build_send_batch
            releasers: list[threading.Thread] = []
            posted: list[Any] = []

            def busy_build(*args: Any, **kwargs: Any) -> Any:
                holder.execute("BEGIN IMMEDIATE")
                t = threading.Thread(
                    target=OutboxDeadlineBudgetTests._release_after,
                    args=(holder, 0.45),
                    daemon=True,
                )
                t.start()
                releasers.append(t)
                return orig_build(*args, **kwargs)

            with mock.patch.object(outbox, "_build_send_batch", side_effect=busy_build), mock.patch.object(
                outbox, "_post_batch", side_effect=lambda *a, **k: posted.append(1)
            ):
                summary = outbox.drain_outbox(db, cfg, now=NOW)
            for t in releasers:
                t.join(timeout=2)
            self.assertEqual(posted, [])
            self.assertEqual(summary["claimed"], 1)
            self.assertEqual(summary["retried"], 1)
            self.assertEqual(summary["requests_sent"], 0)
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 0)
            self.assertIsNone(row["first_attempt_at"])
            self.assertIsNone(row["lease_owner"])
            self.assertEqual(row["last_error_code"], "timeout")
            self.assertIsNotNone(row["next_attempt_at"])

    def test_claim_lock_wait_is_bounded_by_remaining_round_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            cfg = h.make_config(
                "http://127.0.0.1:9", event_schema="v1", timeout=10.0,
                total_timeout=0.35, max_attempts=3, schema_negotiation_ttl=0,
            )
            holder = sqlite3.connect(db, timeout=1, check_same_thread=False)
            holder.execute("BEGIN IMMEDIATE")
            releaser = threading.Thread(
                target=self._release_after, args=(holder, 1.5), daemon=True
            )
            releaser.start()
            posted: list[Any] = []
            try:
                with mock.patch.object(
                    outbox, "_post_batch", side_effect=lambda *a, **k: posted.append(1)
                ):
                    started = time.monotonic()
                    with self.assertRaises(sqlite3.OperationalError):
                        outbox.drain_once(db, cfg, now=NOW, owner="budget-owner")
                    elapsed = time.monotonic() - started
            finally:
                releaser.join(timeout=2)
            self.assertLess(elapsed, 1.0)
            self.assertEqual(posted, [])
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 0)
            self.assertIsNone(row["lease_owner"])

    def test_expired_round_budget_does_not_claim_new_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            cfg = h.make_config(
                "http://127.0.0.1:9", event_schema="v1", timeout=10.0,
                total_timeout=0.3, schema_negotiation_ttl=0,
            )
            clock = {"t": 0.0}
            posted: list[Any] = []

            def slow_schema(config: Any, deadline: float | None = None) -> dict[str, Any]:
                clock["t"] = 0.31
                return {"schema": "v1", "error": None, "mode": "v1"}

            with mock.patch.object(outbox, "_MONOTONIC", lambda: clock["t"]), mock.patch.object(
                outbox, "_resolve_event_schema", side_effect=slow_schema
            ), mock.patch.object(
                outbox, "_post_batch", side_effect=lambda *a, **k: posted.append(1)
            ):
                summary = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(summary["claimed"], 0)
            self.assertEqual(summary["requests_sent"], 0)
            self.assertEqual(posted, [])
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 0)
            self.assertIsNone(row["lease_owner"])

    @staticmethod
    def _release_after(conn: sqlite3.Connection, delay: float) -> None:
        time.sleep(delay)
        try:
            conn.rollback()
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
