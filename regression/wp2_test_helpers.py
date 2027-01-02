"""Shared local mock-insight + DB helpers for WP2 crawler regression tests."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import analysis_contract
import news_crawler
import outbox

PostHandler = Callable[[dict[str, Any], bytes], tuple[int, dict[str, str], Any]]
GetHandler = Callable[[str, dict[str, str]], tuple[int, dict[str, str], Any]]


def accepted_results(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": 0,
        "msg": "ok",
        "data": {
            "results": [
                {"event_id": event.get("event_id"), "status": "accepted"}
                for event in payload.get("events", [])
            ]
        },
    }


class MockInsight:
    def __init__(self) -> None:
        self.http: Any = None
        self.requests: list[dict[str, Any]] = []
        self.get_requests: list[dict[str, Any]] = []
        self.post_handler: PostHandler | None = None
        self.get_handler: GetHandler | None = None
        self.capabilities_status: int = 200
        self.capabilities_body: Any = {
            "code": 0,
            "msg": "ok",
            "data": {
                "service": "news-insight",
                "ingest": {
                    "schema_versions": [1],
                    "payload_versions": [1, 2],
                    "ordering": "outbox_seq",
                    "max_body_bytes": 8388608,
                    "max_events_per_batch": 100,
                },
            },
        }

    def url(self) -> str:
        host, port = self.http.server_address[:2]
        return f"http://{host}:{port}"


@contextmanager
def mock_insight() -> Iterator[MockInsight]:
    state = MockInsight()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _respond(self, status: int, headers: dict[str, str], body: Any) -> None:
            if isinstance(body, (dict, list)):
                encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
                content_type = "application/json"
            elif isinstance(body, str):
                encoded = body.encode("utf-8")
                content_type = "text/plain; charset=utf-8"
            else:
                encoded = bytes(body or b"")
                content_type = "application/octet-stream"
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(encoded)))
            for key, value in (headers or {}).items():
                self.send_header(key, str(value))
            self.end_headers()
            try:
                self.wfile.write(encoded)
            except (ConnectionError, OSError):
                return

        def do_GET(self) -> None:  # noqa: N802
            headers = {key.lower(): value for key, value in self.headers.items()}
            state.get_requests.append({"path": self.path, "headers": headers})
            if state.get_handler is not None:
                status, resp_headers, body = state.get_handler(self.path, headers)
            else:
                status, resp_headers, body = (
                    state.capabilities_status,
                    {},
                    state.capabilities_body,
                )
            self._respond(status, resp_headers, body)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8", "replace") or "{}")
            except ValueError:
                payload = {}
            state.requests.append(
                {
                    "path": self.path,
                    "headers": {key.lower(): value for key, value in self.headers.items()},
                    "body": payload,
                    "raw": raw,
                    "content_length": length,
                }
            )
            if state.post_handler is not None:
                status, resp_headers, body = state.post_handler(payload, raw)
            else:
                status, resp_headers, body = 200, {}, accepted_results(payload)
            self._respond(status, resp_headers, body)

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


def seed(
    db_path: str,
    *,
    url: str = "https://e.com/a",
    title: str = "标题ABC",
    content: str = "正文内容",
    raw_content: str = "",
    run_id: str = "run-1",
    source: str = "s",
    namespace: str = "news",
    publish_time: str = "2026-12-30 10:00:00",
) -> str:
    conn = news_crawler.init_db(db_path)
    try:
        return news_crawler.save_article(
            conn,
            source,
            url,
            title=title,
            publish_time=publish_time,
            timezone="Asia/Shanghai",
            content=content,
            raw_content=raw_content,
            status="ok",
            run_id=run_id,
            namespace=namespace,
        )
    finally:
        conn.close()


def make_config(url: str, **overrides: Any) -> outbox.DrainConfig:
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
        "schema_negotiation_ttl": 0,
        "event_schema": "auto",
    }
    values.update(overrides)
    return outbox.DrainConfig(**values).validate()


def rows(db_path: str, table: str = "article_outbox", order: str = "seq") -> list[dict[str, Any]]:
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        result = conn.execute(f"SELECT * FROM {table} ORDER BY {order}").fetchall()
        return [dict(row) for row in result]
    finally:
        conn.close()


def execute(db_path: str, sql: str, params: tuple[Any, ...] = ()) -> None:
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def snapshot_hash(
    *, namespace: str = "news", source: str = "s", title: str = "标题ABC",
    list_title: str = "", content: str, raw_content: str = "",
    publish_time: str = "2026-12-30 10:00:00", publish_time_utc: str = "2026-12-30 02:00:00",
) -> str:
    return str(
        analysis_contract.compute_analysis_snapshot(
            namespace=namespace,
            source=source,
            title=title,
            list_title=list_title,
            content=content,
            raw_content=raw_content,
            publish_time=publish_time,
            publish_time_utc=publish_time_utc,
        )["content_hash"]
    )
