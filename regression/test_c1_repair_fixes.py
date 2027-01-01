"""C1 targeted review fixes: fetch wall clock, query plan, backfill, replay."""

from __future__ import annotations

import datetime as dt
import http.client
import json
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
import backfill_raw_content as bf
import news_crawler
import outbox
import url_extract
from regression import wp2_test_helpers as h


class _RecordingTimer(threading.Timer):
    instances: list[_RecordingTimer] = []

    def __init__(
        self, interval: float, function: Any, args: Any = None, kwargs: Any = None
    ) -> None:
        super().__init__(interval, function, args=args, kwargs=kwargs)
        _RecordingTimer.instances.append(self)


class _DripServer:
    """Loopback raw TCP server for slow headers/body and instant responses."""

    def __init__(
        self,
        *,
        mode: str,
        content_type: bytes,
        body: bytes,
        interval: float = 0.05,
        header_pad: int = 0,
        body_pad: int = 0,
    ) -> None:
        self.mode = mode
        self.interval = interval
        if body_pad:
            body = body + b"a" * body_pad
        self.body = body
        headers = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: " + content_type + b"\r\n"
            + (b"X-Slow: " + b"a" * header_pad + b"\r\n" if header_pad else b"")
            + b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n"
        )
        self.headers = headers
        self.response = headers + body
        self.requests = 0
        self._stop = threading.Event()
        self._handlers: list[threading.Thread] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(5)
        self._sock.settimeout(0.05)
        self.url = f"http://127.0.0.1:{int(self._sock.getsockname()[1])}/item"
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
            handler = threading.Thread(target=self._handle, args=(conn,), daemon=True)
            self._handlers.append(handler)
            handler.start()

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(0.5)
            try:
                conn.recv(65536)
            except OSError:
                pass
            if self.mode == "instant":
                conn.sendall(self.response)
                return
            if self.mode == "headers":
                slow = self.response
            else:
                conn.sendall(self.headers)
                slow = self.body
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
        for handler in self._handlers:
            handler.join(timeout=1.0)


class _RawExchangeServer:
    """Single-shot raw server for truncated responses and slow TLS handshakes."""

    def __init__(
        self,
        payload: bytes = b"",
        *,
        drip: bytes | None = None,
        keep_open_seconds: float = 0.0,
        drip_interval: float = 0.05,
    ) -> None:
        self.payload = payload
        self.drip = drip
        self.keep_open_seconds = keep_open_seconds
        self.drip_interval = drip_interval
        self.requests = 0
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(5)
        self._sock.settimeout(0.05)
        self.url = f"http://127.0.0.1:{int(self._sock.getsockname()[1])}/item"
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
            if self.payload:
                conn.sendall(self.payload)
            if self.drip:
                end = time.monotonic() + self.keep_open_seconds
                while time.monotonic() < end and not self._stop.is_set():
                    conn.sendall(self.drip)
                    if self._stop.wait(self.drip_interval):
                        return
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


class FetchTotalDeadlineTests(unittest.TestCase):
    HTML = b"<html><body>ok</body></html>"
    JSON = b'{"ok": true}'

    def _run_bounded(self, server: _DripServer, call: Any) -> None:
        _RecordingTimer.instances = []
        with (
            mock.patch.object(url_extract, "MAX_FETCH_TOTAL_SECONDS", 0.35),
            mock.patch.object(url_extract, "PER_OP_TIMEOUT", 0.30),
            mock.patch.object(url_extract.threading, "Timer", _RecordingTimer),
        ):
            started = time.monotonic()
            with self.assertRaises(TimeoutError) as ctx:
                call(server.url)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.5)
        self.assertGreater(elapsed, 0.25)
        self.assertIn("总时限", str(ctx.exception))
        self.assertTrue(_RecordingTimer.instances)
        self.assertTrue(all(timer.finished.is_set() for timer in _RecordingTimer.instances))
        self.assertGreaterEqual(server.requests, 1)

    def test_slow_headers_bounded_for_fetch_html_and_fetch_json(self) -> None:
        cases = (
            ("html_no_validator", self.HTML, b"text/html", lambda u: url_extract.fetch_html(u)),
            (
                "html_pinned_validator",
                self.HTML,
                b"text/html",
                lambda u: url_extract.fetch_html(u, url_validator=lambda _url: None),
            ),
            ("json_no_validator", self.JSON, b"application/json", lambda u: url_extract.fetch_json(u)),
            (
                "json_pinned_validator",
                self.JSON,
                b"application/json",
                lambda u: url_extract.fetch_json(u, url_validator=lambda _url: None),
            ),
        )
        for name, body, content_type, call in cases:
            with self.subTest(case=name):
                server = _DripServer(
                    mode="headers", content_type=content_type, body=body, header_pad=100
                )
                try:
                    self._run_bounded(server, call)
                finally:
                    server.close()

    def test_slow_body_bounded_for_fetch_html_and_fetch_json(self) -> None:
        cases = (
            ("html", self.HTML, b"text/html", lambda u: url_extract.fetch_html(u)),
            ("json", self.JSON, b"application/json", lambda u: url_extract.fetch_json(u)),
        )
        for name, body, content_type, call in cases:
            with self.subTest(case=name):
                server = _DripServer(
                    mode="body", content_type=content_type, body=body, body_pad=100
                )
                try:
                    self._run_bounded(server, call)
                finally:
                    server.close()

    def test_fast_response_succeeds_and_cancels_timers(self) -> None:
        _RecordingTimer.instances = []
        html_server = _DripServer(
            mode="instant", content_type=b"text/html; charset=utf-8", body=self.HTML
        )
        json_server = _DripServer(
            mode="instant", content_type=b"application/json", body=self.JSON
        )
        try:
            with (
                mock.patch.object(url_extract, "MAX_FETCH_TOTAL_SECONDS", 5.0),
                mock.patch.object(url_extract.threading, "Timer", _RecordingTimer),
            ):
                self.assertIn("ok", url_extract.fetch_html(html_server.url))
                self.assertEqual(url_extract.fetch_json(json_server.url), {"ok": True})
        finally:
            html_server.close()
            json_server.close()
        self.assertEqual(len(_RecordingTimer.instances), 2)
        self.assertTrue(all(timer.finished.is_set() for timer in _RecordingTimer.instances))


    def test_premature_eof_with_declared_content_length_is_rejected(self) -> None:
        payload = (
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
            b"Content-Length: 1000\r\nConnection: close\r\n\r\n"
            b"<html><body>truncated"
        )
        cases = (
            ("html_no_validator", lambda u: url_extract.fetch_html(u)),
            (
                "html_pinned_validator",
                lambda u: url_extract.fetch_html(u, url_validator=lambda _url: None),
            ),
            ("json_no_validator", lambda u: url_extract.fetch_json(u)),
            (
                "json_pinned_validator",
                lambda u: url_extract.fetch_json(u, url_validator=lambda _url: None),
            ),
        )
        for name, call in cases:
            with self.subTest(case=name):
                server = _RawExchangeServer(payload)
                try:
                    with (
                        mock.patch.object(url_extract, "MAX_FETCH_TOTAL_SECONDS", 5.0),
                        self.assertRaises(http.client.IncompleteRead),
                    ):
                        call(server.url)
                finally:
                    server.close()

    def test_connect_and_tls_phases_register_watchdog_and_recompute_budget(self) -> None:
        clock = [100.0]
        observed: dict[str, Any] = {}
        deadline = clock[0] + 2.5
        state: dict[str, Any] = {"expired": False}
        watchdog = url_extract._RequestWatchdog(deadline, state)

        class FakeSock:
            def __init__(self) -> None:
                self.timeout: float | None = None
                self.shutdown_called = False
                self.closed = False

            def settimeout(self, timeout: float) -> None:
                self.timeout = timeout

            def connect(self, addr: Any) -> None:
                clock[0] += 2.0  # slow TCP connect consumes most of the budget

            def setsockopt(self, *args: Any) -> None:
                pass

            def shutdown(self, how: int) -> None:
                self.shutdown_called = True
                observed["shutdown_how"] = how

            def close(self) -> None:
                self.closed = True

        class FakeSSL:
            def wrap_socket(self, sock: FakeSock, server_hostname: str | None = None) -> FakeSock:
                observed["timeout_at_tls_start"] = sock.timeout
                observed["watchdog_bound_before_tls"] = watchdog._sock is sock
                clock[0] = deadline + 0.001
                watchdog._expire()
                observed["shutdown_called"] = sock.shutdown_called
                return sock

        created: list[FakeSock] = []

        def factory(*args: Any, **kwargs: Any) -> FakeSock:
            sock = FakeSock()
            created.append(sock)
            return sock

        with (
            mock.patch.object(url_extract, "_MONOTONIC", lambda: clock[0]),
            mock.patch.object(
                url_extract.socket,
                "getaddrinfo",
                return_value=[
                    (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 443))
                ],
            ),
            mock.patch.object(url_extract.socket, "socket", side_effect=factory),
        ):
            result = url_extract._validated_create_connection(
                "example.test",
                443,
                25.0,
                lambda _url: None,
                ssl_context=FakeSSL(),  # type: ignore[arg-type]
                deadline=deadline,
                deadline_state=state,
                watchdog=watchdog,
            )
        self.assertIs(result, created[0])
        self.assertAlmostEqual(observed["timeout_at_tls_start"], 0.5, places=3)
        self.assertTrue(observed["watchdog_bound_before_tls"])
        self.assertTrue(observed["shutdown_called"])
        self.assertTrue(state["expired"])

    def test_deadline_create_connection_binds_watchdog_before_tcp_connect(self) -> None:
        clock = [0.0]
        observed: dict[str, Any] = {}
        deadline = 10.0
        state: dict[str, Any] = {"expired": False}
        watchdog = url_extract._RequestWatchdog(deadline, state)
        holder: dict[str, Any] = {}

        class FakeSock:
            def settimeout(self, timeout: float) -> None:
                self.timeout = timeout

            def connect(self, addr: Any) -> None:
                observed["bound_before_connect"] = watchdog._sock is self
                clock[0] += 1.0

            def setsockopt(self, *args: Any) -> None:
                pass

            def close(self) -> None:
                pass

        def factory(*args: Any, **kwargs: Any) -> FakeSock:
            sock = FakeSock()
            holder["sock"] = sock
            return sock

        with (
            mock.patch.object(url_extract, "_MONOTONIC", lambda: clock[0]),
            mock.patch.object(
                url_extract.socket,
                "getaddrinfo",
                return_value=[
                    (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 80))
                ],
            ),
            mock.patch.object(url_extract.socket, "socket", side_effect=factory),
        ):
            result = url_extract._deadline_create_connection(
                "example.test", 80, deadline, state, watchdog
            )
        self.assertIs(result, holder["sock"])
        self.assertTrue(observed["bound_before_connect"])

class ChangesQueryPlanTests(unittest.TestCase):
    NOW = "2027-01-01 00:00:00"

    def _seed(self, db: str) -> sqlite3.Connection:
        conn = news_crawler.init_db(db)
        now = self.NOW
        conn.executemany(
            "INSERT INTO articles (article_id, source, url, list_title, title, publish_time, "
            "publish_time_utc, timezone, content, content_length, content_hash, raw_content, "
            "status, first_seen_at, updated_at, analysis_hash, analysis_hash_version) "
            "VALUES (?, 'src', ?, ?, ?, ?, ?, 'Asia/Shanghai', ?, ?, ?, NULL, 'ok', ?, ?, ?, 'v1')",
            [
                (
                    f"a{i:06d}",
                    f"https://example.invalid/{i}",
                    f"标题{i}",
                    f"标题{i}",
                    now,
                    now,
                    f"合成正文{i}" * 10,
                    60,
                    f"ch{i}",
                    now,
                    now,
                    f"sha256:ah{i}",
                )
                for i in range(400)
            ],
        )
        conn.executemany(
            "INSERT INTO article_outbox (event_id, namespace, origin, article_id, source, "
            "content_hash, hash_version, input_parts_json, article_updated_at, change_kind, "
            "status, created_at, updated_at) "
            "VALUES (?, 'news', 'crawl', ?, 'src', ?, 'v1', '{}', ?, 'created', 'delivered', ?, ?)",
            [
                (f"ev-{i}-{j}", f"a{i:06d}", f"sha256:ah{i}", now, now, now)
                for i in range(400)
                for j in range(3)
            ],
        )
        conn.commit()
        return conn

    def _assert_covering_plan(self, conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> None:
        plan = [str(row[3]) for row in conn.execute("EXPLAIN QUERY PLAN " + sql, params)]
        self.assertIn("CORRELATED SCALAR SUBQUERY 1", plan)
        self.assertTrue(
            any(
                "idx_article_outbox_article_seq" in detail and "COVERING INDEX" in detail
                for detail in plan
            ),
            plan,
        )
        self.assertNotIn("SEARCH o", plan)

    def test_correlated_max_seq_uses_covering_index_on_real_temp_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            conn = self._seed(db)
            conn.row_factory = sqlite3.Row
            try:
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 1200
                )
                list_sql = (
                    "SELECT article_id, source, url, "
                    "(SELECT MAX(seq) FROM article_outbox o WHERE o.article_id = articles.article_id) "
                    "AS latest_outbox_seq FROM articles WHERE status = ? "
                    "ORDER BY publish_time DESC, source ASC, url ASC LIMIT ?"
                )
                detail_sql = (
                    "SELECT article_id, "
                    "(SELECT MAX(seq) FROM article_outbox o WHERE o.article_id = articles.article_id) "
                    "AS latest_outbox_seq FROM articles WHERE article_id = ?"
                )
                changes_sql = (
                    "SELECT articles.*, (SELECT MAX(seq) FROM article_outbox o "
                    "WHERE o.article_id = articles.article_id) AS latest_outbox_seq "
                    "FROM articles WHERE updated_at >= ? AND status = ? "
                    "ORDER BY updated_at ASC, COALESCE(article_id, '') ASC LIMIT ?"
                )
                self._assert_covering_plan(conn, list_sql, ("ok", 50))
                detail = conn.execute(detail_sql, ("a000010",)).fetchone()
                self.assertEqual(detail["latest_outbox_seq"], 33)
                self._assert_covering_plan(conn, detail_sql, ("a000010",))
                changes_rows = conn.execute(
                    changes_sql, (self.NOW, "ok", 51)
                ).fetchall()
                self.assertEqual(len(changes_rows), 51)
                self.assertEqual(changes_rows[0]["latest_outbox_seq"], 3)
                self._assert_covering_plan(conn, changes_sql, (self.NOW, "ok", 51))
            finally:
                conn.close()

    def test_existing_v14_db_missing_new_index_upgrades_on_init_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            conn = self._seed(db)
            try:
                conn.execute("DROP INDEX idx_article_outbox_article_seq")
                conn.execute("PRAGMA user_version = 14")
                conn.commit()
                self.assertIsNone(
                    conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='index' "
                        "AND name='idx_article_outbox_article_seq'"
                    ).fetchone()
                )
            finally:
                conn.close()
            conn = news_crawler.init_db(db)
            try:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 14)
                self.assertIsNotNone(
                    conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='index' "
                        "AND name='idx_article_outbox_article_seq'"
                    ).fetchone()
                )
                columns = [
                    row[2]
                    for row in conn.execute(
                        "PRAGMA index_info(idx_article_outbox_article_seq)"
                    ).fetchall()
                ]
                self.assertEqual(columns, ["article_id", "seq"])
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 1200
                )
                self._assert_covering_plan(
                    conn,
                    "SELECT article_id, (SELECT MAX(seq) FROM article_outbox o "
                    "WHERE o.article_id = articles.article_id) AS latest_outbox_seq "
                    "FROM articles WHERE article_id = ?",
                    ("a000010",),
                )
            finally:
                conn.close()


class BackfillAnalysisConsistencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self._tmp.name) / "news.db")
        news_crawler.init_db(self.db).close()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _article(self, conn: sqlite3.Connection, url: str) -> dict[str, Any]:
        row = conn.execute(
            "SELECT source, url, title, list_title, publish_time, publish_time_utc, content, "
            "raw_content, status, updated_at, content_hash, analysis_hash, analysis_hash_version, "
            "last_run_id FROM articles WHERE url = ?",
            (url,),
        ).fetchone()
        return dict(row)

    def _events(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT seq, event_id, origin, run_id, article_id, content_hash, hash_version, "
                "body_content_hash, input_parts_json, article_updated_at, change_kind, status "
                "FROM article_outbox ORDER BY seq"
            ).fetchall()
        ]

    def _expected_snapshot(self, row: dict[str, Any], raw_content: str) -> dict[str, Any]:
        return analysis_contract.compute_analysis_snapshot(
            namespace="news",
            source=row["source"],
            title=row["title"],
            list_title=row["list_title"],
            content=row["content"],
            raw_content=raw_content,
            publish_time=row["publish_time"],
            publish_time_utc=row["publish_time_utc"],
        )

    def _run_backfill(
        self,
        conn: sqlite3.Connection,
        candidates: list[tuple[str, str]],
        mapping: dict[str, str],
    ) -> tuple[int, int, int, list[Any], int]:
        with mock.patch.object(
            bf, "extract_article", side_effect=lambda url, *a, **k: {"content": mapping[url]}
        ):
            return bf.backfill(
                conn,
                candidates,
                delay=0,
                allow_browser=False,
                dry_run=False,
            )

    def test_ok_backfill_refreshes_hash_and_emits_backfill_event_atomically(self) -> None:
        url = "https://example.invalid/ok"
        conn = self._connect()
        try:
            news_crawler.save_article(
                conn,
                "site",
                url,
                title="标题",
                publish_time="2026-12-30 10:00:00",
                timezone="Asia/Shanghai",
                content="第一段 第二段",
                raw_content="",
                status="ok",
                run_id="run-old",
            )
            before = self._article(conn, url)
            events_before = self._events(conn)
            self.assertEqual(len(events_before), 1)
            self.assertEqual(events_before[0]["status"], "pending")
            self.assertEqual(before["analysis_hash"], events_before[0]["content_hash"])
            mapping = {url: "第一段\n第二段"}
            result = self._run_backfill(conn, [("site", url)], mapping)
            after = self._article(conn, url)
            events_after = self._events(conn)
            self.assertEqual(bf.find_candidates(conn, "site", 0), [])
            second = self._run_backfill(conn, [("site", url)], mapping)
            after_second = self._article(conn, url)
            events_second = self._events(conn)
        finally:
            conn.close()
        self.assertEqual(result[:3], (1, 0, 0))
        self.assertEqual(result[3], [])
        self.assertEqual(result[4], 0)
        self.assertEqual(after["raw_content"], "第一段\n第二段")
        for field in ("content", "status", "updated_at", "content_hash", "last_run_id"):
            self.assertEqual(after[field], before[field], field)
        expected = self._expected_snapshot(after, "第一段\n第二段")
        self.assertNotEqual(after["analysis_hash"], before["analysis_hash"])
        self.assertEqual(after["analysis_hash"], expected["content_hash"])
        self.assertEqual(after["analysis_hash_version"], expected["hash_version"])
        self.assertEqual(len(events_after), 2)
        self.assertEqual(events_after[0], events_before[0])
        new_event = events_after[1]
        self.assertEqual(new_event["origin"], "backfill")
        self.assertIsNone(new_event["run_id"])
        self.assertEqual(new_event["status"], "pending")
        self.assertEqual(new_event["content_hash"], expected["content_hash"])
        self.assertEqual(new_event["hash_version"], expected["hash_version"])
        self.assertEqual(new_event["body_content_hash"], after["content_hash"])
        self.assertEqual(new_event["article_updated_at"], after["updated_at"])
        self.assertEqual(new_event["change_kind"], "changed")
        self.assertEqual(json.loads(new_event["input_parts_json"]), expected["input_parts"])
        self.assertEqual(second[:3], (0, 0, 1))
        self.assertEqual(after_second, after)
        self.assertEqual(events_second, events_after)

    def test_unknown_date_backfill_keeps_analysis_hash_and_outbox_empty(self) -> None:
        url = "https://example.invalid/unknown-date"
        conn = self._connect()
        try:
            news_crawler.save_article(
                conn,
                "site",
                url,
                title="无日期",
                publish_time="",
                timezone="Asia/Shanghai",
                content="无日期段落",
                raw_content="",
                status="unknown_date",
                run_id="run-old",
            )
            before = self._article(conn, url)
            self.assertIsNone(before["analysis_hash"])
            self.assertEqual(self._events(conn), [])
            self.assertEqual(bf.find_candidates(conn, "site", 0), [("site", url)])
            result = self._run_backfill(conn, [("site", url)], {url: "无日期\n段落"})
            after = self._article(conn, url)
            events = self._events(conn)
        finally:
            conn.close()
        self.assertEqual(result[:3], (1, 0, 0))
        self.assertEqual(after["raw_content"], "无日期\n段落")
        for field in (
            "content",
            "status",
            "updated_at",
            "content_hash",
            "analysis_hash",
            "analysis_hash_version",
            "last_run_id",
        ):
            self.assertEqual(after[field], before[field], field)
        self.assertEqual(events, [])

    def test_delivered_same_hash_event_is_not_duplicated_by_backfill(self) -> None:
        url = "https://example.invalid/same-hash"
        conn = self._connect()
        try:
            news_crawler.save_article(
                conn,
                "site",
                url,
                title="同指纹",
                publish_time="2026-12-30 10:00:00",
                timezone="Asia/Shanghai",
                content="同一段正文",
                raw_content="",
                status="ok",
                run_id="run-old",
            )
            conn.execute(
                "UPDATE article_outbox SET status = 'delivered', delivered_at = ?",
                ("2026-12-31T00:00:00.000Z",),
            )
            conn.commit()
            before = self._article(conn, url)
            events_before = self._events(conn)
            result = self._run_backfill(conn, [("site", url)], {url: "同一段正文"})
            after = self._article(conn, url)
            events_after = self._events(conn)
        finally:
            conn.close()
        self.assertEqual(result[:3], (1, 0, 0))
        self.assertEqual(after["raw_content"], "同一段正文")
        self.assertEqual(after["analysis_hash"], before["analysis_hash"])
        self.assertEqual(
            self._expected_snapshot(after, "同一段正文")["content_hash"],
            before["analysis_hash"],
        )
        self.assertEqual(events_after, events_before)
        self.assertEqual(len(events_after), 1)
        self.assertEqual(events_after[0]["status"], "delivered")

    def test_sync_failure_rolls_back_raw_content_update_atomically(self) -> None:
        url = "https://example.invalid/rollback"
        conn = self._connect()
        try:
            news_crawler.save_article(
                conn,
                "site",
                url,
                title="回滚",
                publish_time="2026-12-30 10:00:00",
                timezone="Asia/Shanghai",
                content="原正文",
                raw_content="",
                status="ok",
                run_id="run-old",
            )
            before = self._article(conn, url)
            events_before = self._events(conn)
            with (
                mock.patch.object(
                    bf, "extract_article", return_value={"content": "尝试回填\n正文"}
                ),
                mock.patch.object(
                    bf,
                    "sync_article_analysis_state",
                    side_effect=sqlite3.OperationalError("simulated sync failure"),
                ),
            ):
                result = bf.backfill(
                    conn,
                    [("site", url)],
                    delay=0,
                    allow_browser=False,
                    dry_run=False,
                )
            after = self._article(conn, url)
            events_after = self._events(conn)
            in_transaction = conn.in_transaction
        finally:
            conn.close()
        self.assertEqual(result[:3], (0, 1, 0))
        self.assertEqual(result[3], [])
        self.assertEqual(result[4], 1)
        self.assertEqual(after, before)
        self.assertEqual(events_after, events_before)
        self.assertFalse(in_transaction)


class DeadReplayAtomicityTests(unittest.TestCase):
    NOW = dt.datetime(2026, 2, 1, tzinfo=dt.timezone.utc)

    def test_active_constraint_failure_rolls_back_whole_replay_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", title="a", content="合成正文 A 用于 dead replay 事务测试")
            h.seed(db, url="https://e.com/b", title="b", content="合成正文 B 用于 dead replay 事务测试")
            dead_at = "2026-01-31T00:00:00.000Z"
            h.execute(
                db,
                "UPDATE article_outbox SET status = 'dead', attempts = 5, dead_at = ?, "
                "last_error_code = 'http_401', last_error_kind = 'fixable', updated_at = ? "
                "WHERE seq IN (1, 2)",
                (dead_at, dead_at),
            )
            rows = h.rows(db)
            good_id = str(rows[0]["event_id"])
            conflict_id = str(rows[1]["event_id"])
            h.execute(
                db,
                "INSERT INTO article_outbox (event_id, namespace, run_id, origin, article_id, "
                "source, content_hash, hash_version, body_content_hash, input_parts_json, "
                "article_updated_at, change_kind, payload_version, status, attempts, created_at, "
                "updated_at) SELECT 'active-dup', namespace, run_id, origin, article_id, source, "
                "content_hash, hash_version, body_content_hash, input_parts_json, "
                "article_updated_at, change_kind, payload_version, 'pending', 0, created_at, "
                "updated_at FROM article_outbox WHERE seq = 2",
            )
            before = h.rows(db)
            plan = outbox.plan_replay_dead(db, event_ids=[good_id, conflict_id])
            self.assertEqual([item["event_id"] for item in plan["planned"]], [good_id, conflict_id])
            with self.assertRaises(sqlite3.IntegrityError) as ctx:
                outbox.replay_dead_events(
                    db, event_ids=[good_id, conflict_id], dry_run=False, now=self.NOW
                )
            self.assertIn("UNIQUE constraint failed", str(ctx.exception))
            after = h.rows(db)
            self.assertEqual(after, before)
            active = next(row for row in after if row["event_id"] == "active-dup")
            self.assertEqual(active["status"], "pending")
            self.assertEqual(active["replay_count"], 0)
            for event_id in (good_id, conflict_id):
                row = next(row for row in after if row["event_id"] == event_id)
                self.assertEqual(row["status"], "dead")
                self.assertEqual(row["replay_count"], 0)
                self.assertEqual(row["attempts"], 5)
            # 回滚后事务干净：只重放无冲突事件应成功，不能残留半提交状态。
            result = outbox.replay_dead_events(
                db, event_ids=[good_id], dry_run=False, now=self.NOW
            )
            self.assertEqual(result["requeued"], 1)
            rows_after = h.rows(db)
            good_after = next(row for row in rows_after if row["event_id"] == good_id)
            conflict_after = next(row for row in rows_after if row["event_id"] == conflict_id)
            active_after = next(row for row in rows_after if row["event_id"] == "active-dup")
            self.assertEqual(good_after["status"], "pending")
            self.assertEqual(good_after["replay_count"], 1)
            self.assertEqual(conflict_after["status"], "dead")
            self.assertEqual(conflict_after["replay_count"], 0)
            self.assertEqual(active_after["status"], "pending")
            self.assertEqual(active_after["replay_count"], 0)


if __name__ == "__main__":
    unittest.main()
