"""WP3：outbox drain lease/ack/backoff/dead/reaper 与本地 mock insight 回归。"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
import threading
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import analysis_contract
import news_crawler
import outbox
from file_lock import FileLock


class _MockServer:
    http: Any

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responses: list[Any] = []

    def url(self) -> str:
        host, port = self.http.server_address[:2]
        return f"http://{host}:{port}"


@contextmanager
def _mock_insight() -> Iterator[_MockServer]:
    state = _MockServer()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802 - old receiver without capabilities endpoint
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            body = b'{"code":404,"msg":"not found"}'
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length).decode("utf-8", "replace")
            payload = json.loads(raw or "{}")
            state.requests.append(
                {"path": self.path, "headers": dict(self.headers), "body": payload}
            )
            if state.responses:
                spec = state.responses.pop(0)
                status, headers, body = spec(payload) if callable(spec) else spec
            else:
                status, headers = 200, {}
                body = {
                    "code": 0,
                    "msg": "ok",
                    "data": {
                        "results": [
                            {"event_id": event.get("event_id"), "status": "accepted"}
                            for event in payload.get("events", [])
                        ]
                    },
                }
            encoded = (
                body.encode("utf-8") if isinstance(body, str)
                else json.dumps(body, ensure_ascii=False).encode("utf-8")
            )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            for key, value in (headers or {}).items():
                self.send_header(key, str(value))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    state.http = server
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _seed(
    db_path: str,
    *,
    url: str = "https://e.com/a",
    title: str = "标题ABC",
    content: str = "正文内容 secret-body 不应进入账本",
    raw_content: str = "",
    run_id: str = "run-1",
    source: str = "s",
    namespace: str = "news",
) -> str:
    conn = news_crawler.init_db(db_path)
    try:
        return news_crawler.save_article(
            conn,
            source,
            url,
            title=title,
            publish_time="2026-12-30 10:00:00",
            timezone="Asia/Shanghai",
            content=content,
            raw_content=raw_content,
            status="ok",
            run_id=run_id,
            namespace=namespace,
        )
    finally:
        conn.close()


def _config(url: str, **overrides: Any) -> outbox.DrainConfig:
    values: dict[str, Any] = {
        "insight_url": url,
        "api_key": "test-key",
        "batch_size": 20,
        "lease_seconds": 60,
        "backoff_base": 10.0,
        "backoff_max": 100.0,
        "max_attempts": 3,
        "timeout": 2.0,
        "jitter_ratio": 0.0,
    }
    values.update(overrides)
    return outbox.DrainConfig(**values).validate()


def _outbox_rows(db_path: str) -> list[dict[str, Any]]:
    conn = news_crawler.init_db(db_path)
    try:
        rows = conn.execute("SELECT * FROM article_outbox ORDER BY seq").fetchall()
        cols = [d[0] for d in conn.execute("SELECT * FROM article_outbox LIMIT 0").description]
        return [dict(zip(cols, row, strict=False)) for row in rows]
    finally:
        conn.close()


class OutboxDrainTests(unittest.TestCase):
    def test_drain_success_ack_and_idempotent_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            article_id = _seed(db_path)
            config = _config(server.url())
            summary = outbox.drain_outbox(db_path, config, max_batches=3)
            self.assertEqual(summary["claimed"], 1)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["retried"], 0)
            self.assertEqual(summary["dead"], 0)
            self.assertEqual(len(server.requests), 1)
            request = server.requests[0]
            self.assertEqual(request["path"], "/v1/ingest/articles")
            headers = {key.lower(): value for key, value in request["headers"].items()}
            self.assertEqual(headers.get("x-api-key"), "test-key")
            self.assertEqual(request["body"]["schema_version"], 1)
            events = request["body"]["events"]
            self.assertEqual(len(events), 1)
            event = events[0]
            self.assertEqual(event["article_id"], article_id)
            self.assertEqual(event["namespace"], "news")
            self.assertEqual(event["run_id"], "run-1")
            self.assertEqual(event["origin"], "crawl")
            self.assertEqual(event["hash_version"], "news-analysis-input-v1")
            self.assertEqual(
                set(event["input_parts"]),
                {"title", "body", "published_at", "source"},
            )
            self.assertEqual(event["article"]["content"], "正文内容 secret-body 不应进入账本")
            self.assertEqual(event["article"]["title"], "标题ABC")
            rows = _outbox_rows(db_path)
            self.assertEqual(rows[0]["status"], "delivered")
            self.assertEqual(rows[0]["attempts"], 1)
            self.assertIsNotNone(rows[0]["delivered_at"])
            self.assertIsNone(rows[0]["lease_owner"])
            self.assertIsNone(rows[0]["lease_until"])
            self.assertNotIn("secret-body", json.dumps(rows[0], ensure_ascii=False))
            again = outbox.drain_outbox(db_path, config, max_batches=3)
            self.assertEqual(again["claimed"], 0)
            self.assertEqual(len(server.requests), 1)
            self.assertEqual(_outbox_rows(db_path)[0]["status"], "delivered")

    def test_partial_rejected_marks_dead_without_retry_healthy_delivered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            _seed(db_path, url="https://e.com/a", title="标题A", content="正文A")
            _seed(db_path, url="https://e.com/b", title="标题B", content="正文B")
            now = dt.datetime(2026, 1, 1, 0, 0, 0, tzinfo=dt.timezone.utc)
            events = _outbox_rows(db_path)
            first_id, second_id = events[0]["event_id"], events[1]["event_id"]
            server.responses.append(
                (
                    200,
                    {},
                    {
                        "code": 0,
                        "msg": "ok",
                        "data": {
                            "results": [
                                {"event_id": first_id, "status": "accepted"},
                                {
                                    "event_id": second_id,
                                    "status": "rejected",
                                    "reason": "hash_mismatch",
                                },
                            ]
                        },
                    },
                )
            )
            config = _config(server.url(), max_attempts=2)
            summary = outbox.drain_outbox(db_path, config, now=now)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["dead"], 1)
            self.assertEqual(summary["retried"], 0)
            rows = _outbox_rows(db_path)
            self.assertEqual(rows[0]["status"], "delivered")
            self.assertEqual(rows[1]["status"], "dead")
            self.assertEqual(rows[1]["attempts"], 1)
            self.assertEqual(rows[1]["last_error_code"], "rejected_hash_mismatch")
            self.assertIsNone(rows[1]["next_attempt_at"])
            self.assertNotIn("正文", json.dumps(rows[1], ensure_ascii=False))
            again = outbox.drain_outbox(db_path, config, now=now)
            self.assertEqual(again["claimed"], 0)
            self.assertEqual(len(server.requests), 1)

    def test_http_error_retries_until_max_attempts_dead(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            _seed(db_path)
            now = dt.datetime(2026, 1, 1, 0, 0, 0, tzinfo=dt.timezone.utc)
            config = _config(server.url(), max_attempts=2)
            server.responses.append((500, {}, {"code": 500, "msg": "boom"}))
            first = outbox.drain_outbox(db_path, config, now=now)
            self.assertEqual(first["retried"], 1)
            row = _outbox_rows(db_path)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 1)
            self.assertEqual(row["last_error_code"], "http_500")
            self.assertEqual(
                row["next_attempt_at"],
                analysis_contract.format_utc(now + dt.timedelta(seconds=10)),
            )
            early = outbox.drain_outbox(
                db_path, config, now=now + dt.timedelta(seconds=9)
            )
            self.assertEqual(early["claimed"], 0)
            self.assertEqual(len(server.requests), 1)
            server.responses.append((500, {}, {"code": 500, "msg": "boom"}))
            later = outbox.drain_outbox(
                db_path, config, now=now + dt.timedelta(seconds=10)
            )
            self.assertEqual(later["claimed"], 1)
            self.assertEqual(later["dead"], 1)
            self.assertEqual(later["retried"], 0)
            rows = _outbox_rows(db_path)
            self.assertEqual(rows[0]["status"], "dead")
            self.assertEqual(rows[0]["attempts"], 2)
            self.assertEqual(rows[0]["last_error_code"], "http_500")
            exhausted = outbox.drain_outbox(
                db_path, config, now=now + dt.timedelta(seconds=1000)
            )
            self.assertEqual(exhausted["claimed"], 0)

    def test_http_409_parses_per_item_results_and_keeps_healthy_delivered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            _seed(db_path, url="https://e.com/a", title="标题A", content="正文A")
            _seed(db_path, url="https://e.com/b", title="标题B", content="正文B")
            events = _outbox_rows(db_path)
            first_id, second_id = events[0]["event_id"], events[1]["event_id"]
            server.responses.append(
                (
                    409,
                    {},
                    {
                        "code": 409,
                        "msg": "partial reject",
                        "data": {
                            "results": [
                                {"event_id": first_id, "status": "accepted"},
                                {
                                    "event_id": second_id,
                                    "status": "rejected",
                                    "reason": "hash_mismatch",
                                },
                            ]
                        },
                    },
                )
            )
            config = _config(server.url(), max_attempts=3)
            now = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
            summary = outbox.drain_outbox(db_path, config, now=now)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["dead"], 1)
            self.assertEqual(summary["retried"], 0)
            rows = _outbox_rows(db_path)
            self.assertEqual(rows[0]["status"], "delivered")
            self.assertEqual(rows[1]["status"], "dead")
            self.assertEqual(rows[1]["last_error_code"], "rejected_hash_mismatch")
            again = outbox.drain_outbox(db_path, config, now=now)
            self.assertEqual(again["claimed"], 0)
            self.assertEqual(len(server.requests), 1)

    def test_http_200_handles_all_healthy_states_and_rejected_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            for index in range(5):
                _seed(
                    db_path,
                    url=f"https://e.com/m{index}",
                    title=f"标题{index}",
                    content=f"正文{index}",
                )
            events = _outbox_rows(db_path)
            results = [
                {"event_id": events[0]["event_id"], "status": "accepted"},
                {"event_id": events[1]["event_id"], "status": "duplicate"},
                {"event_id": events[2]["event_id"], "status": "superseded"},
                {
                    "event_id": events[3]["event_id"],
                    "status": "rejected",
                    "reason": "hash_mismatch",
                },
                {
                    "event_id": events[4]["event_id"],
                    "status": "rejected",
                    "reason": "input_parts_mismatch",
                },
            ]
            server.responses.append((200, {}, {"code": 0, "msg": "ok", "data": {"results": results}}))
            config = _config(server.url(), max_attempts=3)
            now = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
            summary = outbox.drain_outbox(db_path, config, now=now)
            self.assertEqual(summary["delivered"], 3)
            self.assertEqual(summary["dead"], 2)
            self.assertEqual(summary["retried"], 0)
            rows = _outbox_rows(db_path)
            self.assertEqual([row["status"] for row in rows[:3]], ["delivered"] * 3)
            self.assertEqual(rows[3]["status"], "dead")
            self.assertEqual(rows[3]["last_error_code"], "rejected_hash_mismatch")
            self.assertEqual(rows[4]["status"], "dead")
            self.assertEqual(rows[4]["last_error_code"], "rejected_input_parts_mismatch")
            again = outbox.drain_outbox(db_path, config, now=now)
            self.assertEqual(again["claimed"], 0)
            self.assertEqual(len(server.requests), 1)

    def test_retry_after_cap_and_permanent_http_statuses(self) -> None:
        for status, expected_action, expected_code in (
            (400, "dead", "http_400"),
            (422, "dead", "http_422"),
            (409, "dead", "http_409"),
            # WP2：401 属 fixable（API key 缺失/失效），立即 dead，不再重试到 max_attempts。
            (401, "dead", "http_401"),
        ):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
                db_path = str(Path(tmp) / "news.db")
                _seed(db_path)
                server.responses.append((status, {}, {"code": status, "msg": "rejected"}))
                config = _config(server.url(), max_attempts=5)
                now = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
                summary = outbox.drain_outbox(db_path, config, now=now)
                row = _outbox_rows(db_path)[0]
                self.assertEqual(row["status"], expected_action)
                self.assertEqual(row["last_error_code"], expected_code)
                if expected_action == "dead":
                    self.assertEqual(summary["dead"], 1)
                else:
                    self.assertEqual(summary["retried"], 1)
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            _seed(db_path)
            server.responses.append((500, {"Retry-After": "120"}, {"code": 500}))
            config = _config(server.url(), max_attempts=5, backoff_max=100.0)
            now = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
            outbox.drain_outbox(db_path, config, now=now)
            row = _outbox_rows(db_path)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(
                row["next_attempt_at"],
                analysis_contract.format_utc(now + dt.timedelta(seconds=100)),
            )
            self.assertIsNone(outbox.parse_retry_after(None))
            self.assertEqual(outbox.parse_retry_after("15"), 15.0)

    def test_lowercase_retry_after_header_is_honored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            _seed(db_path)
            server.responses.append((500, {"retry-after": "120"}, {"code": 500}))
            config = _config(server.url(), max_attempts=5, backoff_max=100.0)
            now = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
            outbox.drain_outbox(db_path, config, now=now)
            row = _outbox_rows(db_path)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(
                row["next_attempt_at"],
                analysis_contract.format_utc(now + dt.timedelta(seconds=100)),
            )

    def test_lease_reaper_recovers_expired_inflight_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            _seed(db_path)
            conn = news_crawler.init_db(db_path)
            now = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
            future = analysis_contract.format_utc(now + dt.timedelta(seconds=300))
            conn.execute(
                "UPDATE article_outbox SET status = 'inflight', lease_owner = 'crashed', "
                "lease_until = ?, attempts = 1, updated_at = ?",
                (future, analysis_contract.format_utc(now)),
            )
            conn.commit()
            conn.close()
            config = _config(server.url())
            self.assertEqual(outbox.drain_once(db_path, config, now=now)["claimed"], 0)
            self.assertEqual(len(server.requests), 0)
            later = now + dt.timedelta(seconds=301)
            summary = outbox.drain_once(db_path, config, now=later)
            self.assertEqual(summary["reaped"], 1)
            self.assertEqual(summary["claimed"], 1)
            self.assertEqual(summary["delivered"], 1)
            row = _outbox_rows(db_path)[0]
            self.assertEqual(row["attempts"], 2)
            self.assertEqual(row["status"], "delivered")

    def test_lock_prevents_concurrent_drainer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            _seed(db_path)
            lock_path = str(Path(tmp) / "drain.lock")
            config = _config(server.url(), lock_file=lock_path)
            holder = FileLock(Path(lock_path))
            self.assertTrue(holder.acquire())
            try:
                summary = outbox.drain_once(db_path, config)
                self.assertTrue(summary["skipped_locked"])
                self.assertEqual(summary["claimed"], 0)
                self.assertEqual(len(server.requests), 0)
                self.assertEqual(_outbox_rows(db_path)[0]["status"], "pending")
            finally:
                holder.release()
            delivered = outbox.drain_once(db_path, config)
            self.assertEqual(delivered["delivered"], 1)
            self.assertEqual(len(server.requests), 1)

    def test_dry_run_and_missing_url_do_not_mutate_or_send(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            _seed(db_path)
            summary = outbox.drain_outbox(
                db_path, _config(server.url()), dry_run=True
            )
            self.assertTrue(summary["dry_run"])
            self.assertEqual(summary["due_count"], 1)
            self.assertEqual(len(summary["would_claim"]), 1)
            self.assertEqual(len(server.requests), 0)
            row = _outbox_rows(db_path)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 0)
            self.assertIsNone(row["lease_owner"])
            missing = outbox.drain_outbox(
                db_path, _config("", lock_file=str(Path(tmp) / "x.lock"))
            )
            self.assertEqual(missing["claimed"], 0)
            self.assertEqual(missing["errors"][0]["code"], "insight_url_not_configured")
            self.assertEqual(_outbox_rows(db_path)[0]["status"], "pending")

    def test_config_validation_rejects_unsafe_values(self) -> None:
        for kwargs in (
            {"batch_size": 0},
            {"batch_size": 101},
            {"max_attempts": 0},
            {"backoff_base": 10, "backoff_max": 5},
            {"lease_seconds": 0},
            {"ingest_path": "v1/ingest"},
            {"insight_url": "ftp://example.com"},
            {"insight_url": "http://user:pass@example.com"},
            {"jitter_ratio": 1.5},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    outbox.DrainConfig(**kwargs).validate()

    def test_stale_snapshot_refresh_and_latest_event_wins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            article_id = _seed(db_path, content="旧正文")
            old_event_id = _outbox_rows(db_path)[0]["event_id"]
            conn = news_crawler.init_db(db_path)
            conn.execute(
                "UPDATE articles SET content = ?, raw_content = ?, updated_at = ? "
                "WHERE article_id = ?",
                ("新正文", "新正文\n换行", "2026-12-30 12:00:00", article_id),
            )
            conn.commit()
            conn.close()
            expected = analysis_contract.compute_analysis_snapshot(
                namespace="news",
                source="s",
                title="标题ABC",
                list_title="",
                content="新正文",
                raw_content="新正文\n换行",
                publish_time="2026-12-30 10:00:00",
                publish_time_utc="2026-12-30 02:00:00",
            )["content_hash"]
            summary = outbox.drain_once(db_path, _config(server.url()))
            self.assertEqual(summary["delivered"], 1)
            sent = server.requests[0]["body"]["events"][0]
            self.assertEqual(sent["content_hash"], expected)
            self.assertEqual(sent["article"]["content"], "新正文")
            self.assertNotEqual(sent["event_id"], old_event_id)
            rows = _outbox_rows(db_path)
            self.assertEqual(rows[0]["content_hash"], expected)
            self.assertEqual(rows[0]["event_id"], sent["event_id"])
            self.assertEqual(rows[0]["status"], "delivered")
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            _seed(db_path, content="版本A")
            _seed(db_path, content="版本B")
            summary = outbox.drain_once(db_path, _config(server.url()))
            self.assertEqual(summary["superseded"], 1)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(len(server.requests), 1)
            self.assertEqual(server.requests[0]["body"]["events"][0]["article"]["content"], "版本B")
            rows = _outbox_rows(db_path)
            self.assertEqual(rows[0]["status"], "superseded")
            self.assertEqual(rows[0]["last_error_code"], "superseded_by_later_event")
            self.assertEqual(rows[1]["status"], "delivered")
        with tempfile.TemporaryDirectory() as tmp, _mock_insight() as server:
            db_path = str(Path(tmp) / "news.db")
            article_id = _seed(db_path)
            conn = news_crawler.init_db(db_path)
            conn.execute(
                "UPDATE articles SET status = 'error' WHERE article_id = ?", (article_id,)
            )
            conn.commit()
            conn.close()
            summary = outbox.drain_once(db_path, _config(server.url()))
            self.assertEqual(summary["superseded"], 1)
            self.assertEqual(summary["delivered"], 0)
            self.assertEqual(len(server.requests), 0)
            self.assertEqual(_outbox_rows(db_path)[0]["last_error_code"], "article_not_ok")


if __name__ == "__main__":
    unittest.main()
