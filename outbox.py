"""Transactional outbox drain: claim -> POST insight ingest -> ack/backoff/dead."""

from __future__ import annotations

import contextvars
import dataclasses
import datetime as dt
import email.utils
import functools
import http.client
import json
import logging
import math
import os
import random
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import analysis_contract
from file_lock import FileLock

LOG = logging.getLogger("outbox")
DB_BUSY_TIMEOUT_MS = 30000
DEFAULT_TOTAL_TIMEOUT_SECONDS = 30.0
# Mandatory state persistence after transport (lease renewal / release /
# ack-dead-retry outcomes) has its own bounded SQLite lock wait. It is NOT
# charged against the round's network deadline, so a round that already spent
# its budget can still safely record delivered/retry/dead state.
STATE_CLEANUP_LOCK_BUDGET_SECONDS = 30.0
_MONOTONIC = time.monotonic
_ROUND_DEADLINE: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "outbox_round_deadline", default=None
)
RETRYABLE_REASONS = {
    "rate_limited",
    "timeout",
    "server_busy",
    "conflict",
    "temporary",
}
NON_RETRYABLE_REASONS = {
    "hash_mismatch",
    "input_parts_mismatch",
    "schema_invalid",
    "unsupported_hash_version",
    "invalid_event",
}
PERMANENT_HTTP_STATUSES = {400}
RETRYABLE_HTTP_STATUSES = {408, 425, 429}
FIXABLE_REJECT_REASONS = {"unsupported_payload_version", "unsupported_hash_version"}
CONFLICT_DEAD_CODES = {"seq_content_conflict", "event_id_payload_conflict"}
DEAD_KINDS = ("fixable", "permanent", "retryable_exhausted")
DEAD_OBSERVABLE_FIELDS = (
    "event_id",
    "seq",
    "namespace",
    "article_id",
    "source",
    "content_hash",
    "hash_version",
    "status",
    "attempts",
    "replay_count",
    "payload_bytes",
    "last_http_status",
    "last_error_code",
    "last_error_kind",
    "last_error_summary",
    "next_attempt_at",
    "created_at",
    "updated_at",
    "first_attempt_at",
    "dead_at",
    "last_replay_at",
)

# 进程内能力协商缓存：(insight_url, capabilities_path) -> (expires_monotonic, schema)
_SCHEMA_CACHE: dict[tuple[str, str], tuple[float, str]] = {}


def clear_schema_cache() -> None:
    _SCHEMA_CACHE.clear()


def _encode_batch(events: list[dict[str, Any]]) -> bytes:
    """Single source of truth for the ingest request body bytes."""
    return analysis_contract.encode_ingest_batch(events)


def _batch_bytes(events: list[dict[str, Any]]) -> int:
    return len(_encode_batch(events))


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    return default if value is None or value.strip() == "" else value.strip()


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是整数") from exc
    if value < minimum or value > maximum:
        raise ValueError(f"{name} 超出范围 {minimum}-{maximum}")
    return value


def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是数字") from exc
    if not math.isfinite(value) or value < minimum or value > maximum:
        raise ValueError(f"{name} 超出范围 {minimum}-{maximum}")
    return value


def parse_retry_after(value: Any) -> float | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return max(0.0, (parsed - analysis_contract.utc_now()).total_seconds())


@dataclasses.dataclass(frozen=True)
class DrainConfig:
    insight_url: str = ""
    api_key: str = ""
    batch_size: int = 20
    lease_seconds: int = 60
    backoff_base: float = 30.0
    backoff_max: float = 3600.0
    max_attempts: int = 8
    timeout: float = 10.0
    total_timeout: float = DEFAULT_TOTAL_TIMEOUT_SECONDS
    jitter_ratio: float = 0.2
    lock_file: str | None = None
    ingest_path: str = "/v1/ingest/articles"
    max_batch_bytes: int = analysis_contract.DEFAULT_MAX_BATCH_BYTES
    max_event_bytes: int = analysis_contract.DEFAULT_MAX_EVENT_BYTES
    event_schema: str = "v1"
    capabilities_path: str = analysis_contract.CAPABILITIES_PATH
    schema_negotiation_ttl: int = 300

    def validate(self) -> DrainConfig:
        if not 1 <= self.batch_size <= 100:
            raise ValueError("batch_size 必须在 1-100 之间")
        if not 1 <= self.lease_seconds <= 86400:
            raise ValueError("lease_seconds 必须在 1-86400 之间")
        if not 0.1 <= self.backoff_base <= 86400:
            raise ValueError("backoff_base 必须在 0.1-86400 秒之间")
        if not self.backoff_base <= self.backoff_max <= 86400 * 7:
            raise ValueError("backoff_max 必须 >= backoff_base 且 <= 604800 秒")
        if not 1 <= self.max_attempts <= 100:
            raise ValueError("max_attempts 必须在 1-100 之间")
        if not 0.1 <= self.timeout <= 300:
            raise ValueError("timeout 必须在 0.1-300 秒之间")
        if not 0.1 <= self.total_timeout <= 3600:
            raise ValueError("total_timeout 必须在 0.1-3600 秒之间")
        if not 0.0 <= self.jitter_ratio <= 1.0:
            raise ValueError("jitter_ratio 必须在 0-1 之间")
        if not self.ingest_path.startswith("/") or "?" in self.ingest_path:
            raise ValueError("ingest_path 必须是以 / 开头的路径且不能带查询串")
        if not 1024 <= self.max_batch_bytes <= analysis_contract.RECEIVER_MAX_BODY_BYTES:
            raise ValueError("max_batch_bytes 必须在 1024-8388608 之间")
        if not 1024 <= self.max_event_bytes <= self.max_batch_bytes:
            raise ValueError("max_event_bytes 必须在 1024-max_batch_bytes 之间")
        if self.event_schema not in ("auto", "v1", "v2"):
            raise ValueError("event_schema 必须是 auto/v1/v2 之一")
        if not self.capabilities_path.startswith("/") or "?" in self.capabilities_path:
            raise ValueError("capabilities_path 必须是以 / 开头的路径且不能带查询串")
        if not 0 <= self.schema_negotiation_ttl <= 86400:
            raise ValueError("schema_negotiation_ttl 必须在 0-86400 秒之间")
        if self.insight_url:
            parts = urlsplit(self.insight_url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise ValueError("insight_url 必须是 http(s)://host 形式")
            if parts.username is not None or parts.password is not None:
                raise ValueError("insight_url 不允许包含用户信息")
        return self

    @classmethod
    def from_env(cls, **overrides: Any) -> DrainConfig:
        values: dict[str, Any] = {
            "insight_url": _env_str("INSIGHT_URL", ""),
            "api_key": _env_str("INSIGHT_API_KEY", ""),
            "batch_size": _env_int("OUTBOX_DRAIN_BATCH_SIZE", 20, 1, 100),
            "lease_seconds": _env_int("OUTBOX_LEASE_SECONDS", 60, 1, 86400),
            "backoff_base": _env_float("OUTBOX_BACKOFF_BASE_SECONDS", 30.0, 0.1, 86400),
            "backoff_max": _env_float("OUTBOX_BACKOFF_MAX_SECONDS", 3600.0, 0.1, 86400 * 7),
            "max_attempts": _env_int("OUTBOX_MAX_ATTEMPTS", 8, 1, 100),
            "timeout": _env_float("OUTBOX_TIMEOUT_SECONDS", 10.0, 0.1, 300),
            "total_timeout": _env_float(
                "OUTBOX_TOTAL_TIMEOUT_SECONDS", DEFAULT_TOTAL_TIMEOUT_SECONDS, 0.1, 3600
            ),
            "jitter_ratio": _env_float("OUTBOX_JITTER_RATIO", 0.2, 0.0, 1.0),
            "lock_file": _env_str("OUTBOX_LOCK_FILE", "") or None,
            "ingest_path": _env_str("OUTBOX_INGEST_PATH", "/v1/ingest/articles"),
            "max_batch_bytes": _env_int(
                "OUTBOX_MAX_BATCH_BYTES", analysis_contract.DEFAULT_MAX_BATCH_BYTES, 1024, 8388608
            ),
            "max_event_bytes": _env_int(
                "OUTBOX_MAX_EVENT_BYTES", analysis_contract.DEFAULT_MAX_EVENT_BYTES, 1024, 8388608
            ),
            "event_schema": analysis_contract.default_outbox_event_schema(),
            "capabilities_path": _env_str(
                "OUTBOX_CAPABILITIES_PATH", analysis_contract.CAPABILITIES_PATH
            ),
            "schema_negotiation_ttl": _env_int(
                "OUTBOX_SCHEMA_NEGOTIATION_TTL_SECONDS", 300, 0, 86400
            ),
        }
        for key, value in overrides.items():
            if value is not None:
                values[key] = value
        return cls(**values).validate()


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any) -> None:
        return None


class _RequestWatchdog:
    """Absolute-deadline watchdog for one HTTP exchange (headers + body).

    The timer starts when the connection handshake begins and stays armed until
    the caller finishes reading (or fails to read) the response body. It keeps a
    direct reference to the active socket because urllib's do_open clears
    HTTPConnection.sock after getresponse() returns, while chunked/trailer body
    reads still use that same socket object.
    """

    def __init__(self, deadline: float, state: dict[str, Any]) -> None:
        self._deadline = float(deadline)
        self._state = state
        self._sock: Any = None
        self._timer: threading.Timer | None = None
        self._cancelled = False
        self._lock = threading.Lock()

    def start(self, sock: Any = None) -> None:
        with self._lock:
            if self._cancelled:
                return
            if sock is not None:
                self._sock = sock
            if self._timer is None:
                delay = max(0.0, self._deadline - float(_MONOTONIC()))
                timer = threading.Timer(delay, self._expire)
                timer.daemon = True
                self._timer = timer
                timer.start()

    def rebind(self, sock: Any) -> None:
        if sock is None:
            return
        with self._lock:
            if not self._cancelled:
                self._sock = sock

    def _expire(self) -> None:
        with self._lock:
            self._state["expired"] = True
            sock = self._sock
        if sock is None:
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            timer = self._timer
            self._timer = None
            self._sock = None
        if timer is not None:
            timer.cancel()


class _DeadlineConnectionMixin:
    """Enforce one absolute wall-clock deadline across an HTTP exchange.

    opener.open(timeout=...) only sets a per-socket-operation timeout, so a
    slow-drip peer can reset it on every byte while sending headers or chunked
    body/trailer bytes. The shared watchdog shuts the active socket down at the
    absolute deadline; getresponse keeps it armed and rebinds it to the actual
    response socket until the caller finishes reading or fails.
    """

    timeout: Any
    sock: Any

    def __init__(
        self,
        *args: Any,
        deadline: float,
        deadline_state: dict[str, Any],
        watchdog: _RequestWatchdog,
        **kwargs: Any,
    ) -> None:
        self._abs_deadline = float(deadline)
        self._deadline_state = deadline_state
        self._watchdog = watchdog
        remaining = self._abs_deadline - float(_MONOTONIC())
        kwargs["timeout"] = max(0.001, remaining)
        super().__init__(*args, **kwargs)

    def connect(self) -> None:
        remaining = self._abs_deadline - float(_MONOTONIC())
        if remaining <= 0:
            self._deadline_state["expired"] = True
            raise TimeoutError("request total timeout budget exceeded before connect")
        self.timeout = max(0.001, remaining)
        self._watchdog.start()
        try:
            super().connect()  # type: ignore[misc]
        except Exception:
            if self._abs_deadline - float(_MONOTONIC()) <= 0:
                self._deadline_state["expired"] = True
            raise
        self._watchdog.rebind(self.sock)
        if self._abs_deadline - float(_MONOTONIC()) <= 0:
            self._deadline_state["expired"] = True
            raise TimeoutError("request total timeout budget exceeded after connect")

    def getresponse(self, *args: Any, **kwargs: Any) -> Any:
        response = super().getresponse(*args, **kwargs)  # type: ignore[misc]
        # Keep the watchdog armed through response-body reading; bind it to the
        # response's real socket before urllib clears connection.sock.
        sock = self.sock
        if sock is None:
            sock = getattr(
                getattr(getattr(response, "fp", None), "raw", None), "_sock", None
            )
        self._watchdog.rebind(sock)
        return response

    def close(self) -> None:
        super().close()  # type: ignore[misc]


class _DeadlineHTTPConnection(_DeadlineConnectionMixin, http.client.HTTPConnection):
    pass


class _DeadlineHTTPSConnection(_DeadlineConnectionMixin, http.client.HTTPSConnection):
    pass


class _DeadlineHTTPHandler(urllib.request.HTTPHandler):
    def __init__(
        self, deadline: float, deadline_state: dict[str, Any], watchdog: _RequestWatchdog
    ) -> None:
        super().__init__()
        self._deadline = deadline
        self._deadline_state = deadline_state
        self._watchdog = watchdog

    def http_open(self, req: urllib.request.Request) -> Any:
        http_class = functools.partial(
            _DeadlineHTTPConnection,
            deadline=self._deadline,
            deadline_state=self._deadline_state,
            watchdog=self._watchdog,
        )
        return self.do_open(http_class, req)


class _DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(
        self, deadline: float, deadline_state: dict[str, Any], watchdog: _RequestWatchdog
    ) -> None:
        super().__init__()
        self._deadline = deadline
        self._deadline_state = deadline_state
        self._watchdog = watchdog
        self._deadline_context = getattr(self, "_context", None)

    def https_open(self, req: urllib.request.Request) -> Any:
        http_class = functools.partial(
            _DeadlineHTTPSConnection,
            deadline=self._deadline,
            deadline_state=self._deadline_state,
            watchdog=self._watchdog,
        )
        return self.do_open(http_class, req, context=self._deadline_context)


def _build_deadline_opener(deadline: float) -> tuple[Any, dict[str, Any]]:
    deadline_state: dict[str, Any] = {"expired": False}
    watchdog = _RequestWatchdog(deadline, deadline_state)
    deadline_state["watchdog"] = watchdog
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
        _DeadlineHTTPHandler(deadline, deadline_state, watchdog),
        _DeadlineHTTPSHandler(deadline, deadline_state, watchdog),
    )
    return opener, deadline_state


def _cancel_deadline_watchdog(deadline_state: dict[str, Any]) -> None:
    watchdog = deadline_state.get("watchdog")
    if watchdog is not None:
        watchdog.cancel()





def _connect(db_path: str, read_only: bool = False) -> sqlite3.Connection:
    if read_only:
        posix = Path(db_path).as_posix()
        from urllib.parse import quote

        target = f"file:{quote(posix, safe='/')}?mode=ro"
        conn = sqlite3.connect(target, timeout=DB_BUSY_TIMEOUT_MS / 1000, uri=True)
    else:
        conn = sqlite3.connect(db_path, timeout=DB_BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={DB_BUSY_TIMEOUT_MS}")
    return conn


def _empty_summary(dry_run: bool) -> dict[str, Any]:
    return {
        "dry_run": dry_run,
        "claimed": 0,
        "delivered": 0,
        "retried": 0,
        "dead": 0,
        "superseded": 0,
        "reaped": 0,
        "skipped_locked": False,
        "requests_sent": 0,
        "bytes_sent": 0,
        "batches_planned": 0,
        "split_requests": 0,
        "bisect_requests": 0,
        "http_413_single": 0,
        "event_schema_used": None,
        "dead_by_kind": {kind: 0 for kind in DEAD_KINDS},
        "dead_by_code": {},
        "events": [],
        "errors": [],
    }


def _note_dead(summary: dict[str, Any], code: str, kind: str) -> None:
    if kind not in summary["dead_by_kind"]:
        summary["dead_by_kind"][kind] = 0
    summary["dead_by_kind"][kind] += 1
    by_code = summary["dead_by_code"]
    by_code[code] = int(by_code.get(code, 0)) + 1


def _mark_event(
    conn: sqlite3.Connection,
    seq: int,
    owner: str,
    *status: str,
    now: str,
    delivered_at: str | None = None,
    next_attempt_at: str | None = None,
    error_code: str | None = None,
    error_summary: str | None = None,
    error_kind: str | None = None,
    http_status: int | None = None,
    payload_bytes: int | None = None,
    dead_at: str | None = None,
) -> int:
    if status[0] == "delivered":
        return conn.execute(
            "UPDATE article_outbox SET status = 'delivered', delivered_at = ?, "
            "lease_owner = NULL, lease_until = NULL, next_attempt_at = NULL, "
            "last_error_code = NULL, last_error_summary = NULL, last_error_kind = NULL, "
            "last_http_status = NULL, dead_at = NULL, "
            "payload_bytes = COALESCE(?, payload_bytes), updated_at = ? "
            "WHERE seq = ? AND status = 'inflight' AND lease_owner = ?",
            (delivered_at or now, payload_bytes, now, seq, owner),
        ).rowcount
    return conn.execute(
        "UPDATE article_outbox SET status = ?, next_attempt_at = ?, "
        "lease_owner = NULL, lease_until = NULL, last_error_code = ?, "
        "last_error_summary = ?, last_error_kind = ?, last_http_status = ?, "
        "payload_bytes = COALESCE(?, payload_bytes), dead_at = ?, updated_at = ? "
        "WHERE seq = ? AND status = 'inflight' AND lease_owner = ?",
        (
            status[0],
            next_attempt_at,
            error_code,
            error_summary,
            error_kind,
            http_status,
            payload_bytes,
            dead_at,
            now,
            seq,
            owner,
        ),
    ).rowcount


def _parse_results(raw: str) -> dict[str, dict[str, Any]]:
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    data = payload.get("data") if isinstance(payload, dict) else None
    results: Any = None
    if isinstance(data, dict):
        results = data.get("results")
        if results is None:
            results = data.get("events")
    elif isinstance(data, list):
        results = data
    elif isinstance(payload, dict):
        results = payload.get("results")
    if not isinstance(results, list):
        return {}
    mapped: dict[str, dict[str, Any]] = {}
    for item in results:
        if isinstance(item, dict) and item.get("event_id"):
            mapped[str(item["event_id"])] = item
    return mapped


def _article_payload(row: sqlite3.Row) -> dict[str, Any]:
    content = row["content"] if row["content"] is not None else ""
    length = row["content_length"]
    return {
        "id": row["article_id"],
        "source": row["source"],
        "url": row["url"],
        "title": row["title"] or "",
        "list_title": row["list_title"] or "",
        "published_at": row["publish_time"] or "",
        "published_at_utc": row["publish_time_utc"] or "",
        "timezone": row["timezone"] or "",
        "content": content,
        "raw_content": row["raw_content"] or "",
        "body_html": row["body_html"] or "",
        "content_length": int(length) if length is not None else len(content),
        "updated_at": row["updated_at"] or "",
    }


def _payload_for(item: dict[str, Any], event_schema: str) -> dict[str, Any]:
    """Build the wire payload for the negotiated event schema (v1 or v2)."""
    payload = dict(item["payload_base"])
    if event_schema == "v2":
        payload["payload_version"] = analysis_contract.ORDERED_PAYLOAD_VERSION
        payload["outbox_seq"] = int(item["seq"])
        payload["event_schema_version"] = analysis_contract.EVENT_SCHEMA_VERSION_V2
        payload["trace_id"] = analysis_contract.event_trace_id(
            event_id=payload.get("event_id"),
            seq=item["seq"],
            content_hash=payload.get("content_hash"),
        )
    else:
        payload["payload_version"] = analysis_contract.LEGACY_PAYLOAD_VERSION
    return payload


def _build_send_batch(
    db_path: str,
    claimed: list[dict[str, Any]],
    summary: dict[str, Any],
    now: str,
    owner: str,
    event_schema: str = "v2",
    deadline: float | None = None,
) -> list[dict[str, Any]]:
    if deadline is not None and deadline - float(_MONOTONIC()) <= 0:
        return []
    send_items: list[dict[str, Any]] = []
    conn = _connect(db_path)
    try:
        if deadline is not None:
            remaining = deadline - float(_MONOTONIC())
            if remaining <= 0:
                return []
            analysis_contract.begin_immediate_with_retry(
                conn, total_seconds=max(0.05, remaining)
            )
        else:
            analysis_contract.begin_immediate_with_retry(conn)
        if deadline is not None and deadline - float(_MONOTONIC()) <= 0:
            conn.rollback()
            return []
        for item in claimed:
            seq = int(item["seq"])
            if conn.execute(
                "SELECT 1 FROM article_outbox WHERE namespace = ? AND article_id = ? "
                "AND seq > ? AND status IN ('pending', 'inflight') LIMIT 1",
                (item["namespace"], item["article_id"], seq),
            ).fetchone() is not None:
                if _mark_event(
                    conn, seq, owner, "superseded", now=now,
                    error_code="superseded_by_later_event",
                ):
                    summary["superseded"] += 1
                    summary["events"].append(
                        {"seq": seq, "event_id": item["event_id"], "article_id": item["article_id"],
                         "status": "superseded", "error_code": "superseded_by_later_event"}
                    )
                continue
            article = conn.execute(
                "SELECT article_id, source, url, title, list_title, content, raw_content, "
                "publish_time, publish_time_utc, timezone, body_html, content_length, "
                "status, updated_at, content_hash FROM articles WHERE article_id = ? LIMIT 1",
                (item["article_id"],),
            ).fetchone()
            if article is None or article["status"] != "ok":
                code = "article_missing" if article is None else "article_not_ok"
                if _mark_event(conn, seq, owner, "superseded", now=now, error_code=code):
                    summary["superseded"] += 1
                    summary["events"].append(
                        {"seq": seq, "event_id": item["event_id"], "article_id": item["article_id"],
                         "status": "superseded", "error_code": code}
                    )
                continue
            try:
                ns = analysis_contract.validate_namespace(item["namespace"])
            except ValueError:
                # 本地永久 dead：补齐 dead 可观察字段并计入 summary（S1）。
                try:
                    raw_parts = json.loads(str(item.get("input_parts_json") or "{}"))
                except (TypeError, ValueError):
                    raw_parts = {}
                if not isinstance(raw_parts, dict):
                    raw_parts = {}
                probe_item = {
                    "seq": seq,
                    "event_id": item["event_id"],
                    "payload_base": {
                        "event_id": item["event_id"],
                        "namespace": str(item["namespace"]),
                        "run_id": item.get("run_id"),
                        "origin": item.get("origin"),
                        "article_id": item["article_id"],
                        "source": item["source"],
                        "content_hash": item.get("content_hash"),
                        "hash_version": item.get("hash_version"),
                        "body_content_hash": str(article["content_hash"] or ""),
                        "input_parts": raw_parts,
                        "trace_id": None,
                        "article": _article_payload(article),
                    },
                }
                try:
                    probe_bytes: int | None = _batch_bytes(
                        [_payload_for(probe_item, "v2")]
                    )
                except UnicodeEncodeError:
                    probe_bytes = None
                summary_text = analysis_contract.sanitize_error_summary(
                    f"invalid namespace: {item['namespace']}"
                )
                if _mark_event(
                    conn,
                    seq,
                    owner,
                    "dead",
                    now=now,
                    error_code="invalid_namespace",
                    error_summary=summary_text,
                    error_kind="permanent",
                    payload_bytes=probe_bytes,
                    dead_at=now,
                ):
                    summary["dead"] += 1
                    _note_dead(summary, "invalid_namespace", "permanent")
                    summary["events"].append(
                        {"seq": seq, "event_id": item["event_id"], "article_id": item["article_id"],
                         "status": "dead", "error_code": "invalid_namespace",
                         "error_kind": "permanent", "payload_bytes": probe_bytes}
                    )
                continue
            snapshot = analysis_contract.compute_analysis_snapshot(
                namespace=ns,
                source=str(article["source"]),
                title=article["title"],
                list_title=article["list_title"],
                content=article["content"],
                raw_content=article["raw_content"],
                publish_time=article["publish_time"],
                publish_time_utc=article["publish_time_utc"],
            )
            new_hash = str(snapshot["content_hash"])
            new_version = str(snapshot["hash_version"])
            parts_json = json.dumps(
                snapshot["input_parts"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            if new_hash != item["content_hash"] or new_version != item["hash_version"]:
                other = conn.execute(
                    "SELECT seq FROM article_outbox WHERE namespace = ? AND article_id = ? "
                    "AND content_hash = ? AND hash_version = ? AND seq <> ? "
                    "AND status IN ('pending', 'inflight') LIMIT 1",
                    (ns, item["article_id"], new_hash, new_version, seq),
                ).fetchone()
                if other is not None:
                    if _mark_event(
                        conn, seq, owner, "superseded", now=now,
                        error_code="duplicate_active_version",
                    ):
                        summary["superseded"] += 1
                        summary["events"].append(
                            {"seq": seq, "event_id": item["event_id"], "article_id": item["article_id"],
                             "status": "superseded", "error_code": "duplicate_active_version"}
                        )
                    continue
                # WP2 不变量：一个 seq 只对应一个内容版本。从未发送过的首次尝试
                # （claim 后 attempts==1 且 replay_count==0）可原地刷新同一 seq；
                # 已经尝试发送过（attempts>1 或 replay_count>0）则旧行 superseded，
                # 为当前快照插入新的 outbox 行取得新 seq，绝不改写旧 seq 的 hash。
                already_attempted = (
                    int(item.get("attempts", 1)) > 1
                    or int(item.get("replay_count") or 0) > 0
                    or bool(item.get("first_attempt_at"))
                )
                if already_attempted:
                    if _mark_event(
                        conn, seq, owner, "superseded", now=now,
                        error_code="superseded_by_snapshot_change",
                    ):
                        new_event_id = analysis_contract.new_id()
                        new_seq = 0
                        try:
                            cursor = conn.execute(
                                "INSERT INTO article_outbox ("
                                "event_id, namespace, run_id, origin, article_id, source, content_hash, "
                                "hash_version, body_content_hash, input_parts_json, article_updated_at, "
                                "change_kind, payload_version, status, attempts, created_at, updated_at"
                                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'changed', ?, 'pending', 0, ?, ?)",
                                (
                                    new_event_id,
                                    ns,
                                    item["run_id"],
                                    item["origin"],
                                    item["article_id"],
                                    item["source"],
                                    new_hash,
                                    new_version,
                                    str(article["content_hash"] or ""),
                                    parts_json,
                                    article["updated_at"],
                                    analysis_contract.PAYLOAD_VERSION,
                                    now,
                                    now,
                                ),
                            )
                            new_seq = int(cursor.lastrowid or 0)
                        except sqlite3.IntegrityError:
                            existing_active = conn.execute(
                                "SELECT seq FROM article_outbox WHERE namespace = ? AND article_id = ? "
                                "AND content_hash = ? AND hash_version = ? "
                                "AND status IN ('pending', 'inflight') ORDER BY seq LIMIT 1",
                                (ns, item["article_id"], new_hash, new_version),
                            ).fetchone()
                            new_seq = int(existing_active[0]) if existing_active is not None else 0
                        summary["superseded"] += 1
                        summary["events"].append(
                            {
                                "seq": seq,
                                "event_id": item["event_id"],
                                "article_id": item["article_id"],
                                "status": "superseded",
                                "error_code": "superseded_by_snapshot_change",
                                "replacement_seq": new_seq,
                            }
                        )
                    continue
                # 首次尝试：原地刷新同一 seq 但轮换 event_id，接收端从未见过旧内容。
                new_event_id = analysis_contract.new_id()
                conn.execute(
                    "UPDATE article_outbox SET event_id = ?, content_hash = ?, "
                    "hash_version = ?, body_content_hash = ?, input_parts_json = ?, "
                    "article_updated_at = ?, updated_at = ? "
                    "WHERE seq = ? AND status = 'inflight' AND lease_owner = ?",
                    (
                        new_event_id,
                        new_hash,
                        new_version,
                        str(article["content_hash"] or ""),
                        parts_json,
                        article["updated_at"],
                        now,
                        seq,
                        owner,
                    ),
                )
                item = {
                    **item,
                    "event_id": new_event_id,
                    "content_hash": new_hash,
                    "hash_version": new_version,
                }
            payload_base = {
                "event_id": item["event_id"],
                "namespace": ns,
                "run_id": item["run_id"],
                "origin": item["origin"],
                "article_id": item["article_id"],
                "source": item["source"],
                "content_hash": new_hash,
                "hash_version": new_version,
                "body_content_hash": str(article["content_hash"] or ""),
                "input_parts": snapshot["input_parts"],
                "trace_id": None,
                "article": _article_payload(article),
            }
            send_items.append(
                {
                    "seq": seq,
                    "event_id": item["event_id"],
                    "article_id": item["article_id"],
                    "attempts": int(item["attempts"]),
                    "previous_attempts": max(0, int(item["attempts"]) - 1),
                    "previous_first_attempt_at": item.get("first_attempt_at"),
                    "replay_count": int(item.get("replay_count") or 0),
                    "lease_owner": owner,
                    "payload_base": payload_base,
                }
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return send_items


def _budget_deadline(config: DrainConfig, round_deadline: float | None) -> float:
    """Per-request deadline = min(single-timeout, remaining round budget)."""
    now = float(_MONOTONIC())
    deadline = now + float(config.timeout)
    if round_deadline is not None:
        deadline = min(deadline, float(round_deadline))
    if not round_deadline:
        deadline = min(deadline, now + float(config.total_timeout))
    return deadline


def _set_response_timeout(response: Any, seconds: float) -> None:
    try:
        sock = response.fp.raw._sock
    except AttributeError:
        return
    if sock is None or not hasattr(sock, "settimeout"):
        return
    try:
        sock.settimeout(max(0.001, float(seconds)))
    except OSError:
        return


def _read_bounded(
    response: Any,
    max_bytes: int,
    deadline: float,
    deadline_state: dict[str, Any] | None = None,
) -> bytes:
    """Read a response body incrementally; raise TimeoutError at the deadline."""
    chunks: list[bytes] = []
    total = 0
    reader = getattr(response, "read1", None)
    if reader is None:
        reader = response.read

    def _expired() -> bool:
        return bool(
            (deadline_state and deadline_state.get("expired"))
            or float(_MONOTONIC()) >= deadline
        )

    while total < max_bytes:
        remaining = deadline - float(_MONOTONIC())
        if remaining <= 0:
            raise TimeoutError("response total timeout budget exceeded")
        _set_response_timeout(response, remaining)
        chunk = reader(min(65536, max_bytes - total))
        if not chunk:
            # The watchdog shuts the socket down on expiry; on Linux read1() then
            # returns b'' (clean EOF) instead of raising. Treat that as timeout,
            # never as a complete (possibly truncated) response.
            if _expired():
                raise TimeoutError("response total timeout budget exceeded")
            break
        chunks.append(chunk)
        total += len(chunk)
        if _expired():
            raise TimeoutError("response total timeout budget exceeded")
    return b"".join(chunks)


def _post_batch(
    config: DrainConfig, payloads: list[dict[str, Any]], deadline: float | None = None
) -> dict[str, Any]:
    if deadline is None:
        deadline = _ROUND_DEADLINE.get()
    body = _encode_batch(payloads)
    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["X-API-Key"] = config.api_key
    request = urllib.request.Request(
        config.insight_url.rstrip("/") + config.ingest_path,
        data=body,
        headers=headers,
        method="POST",
    )
    request_deadline = _budget_deadline(config, deadline)
    if request_deadline - float(_MONOTONIC()) <= 0:
        return {
            "status": None,
            "headers": {},
            "raw": "",
            "transport_error": "timeout",
            "request_started": False,
        }
    opener, deadline_state = _build_deadline_opener(request_deadline)
    try:
        remaining = request_deadline - float(_MONOTONIC())
        if remaining <= 0:
            return {
                "status": None,
                "headers": {},
                "raw": "",
                "transport_error": "timeout",
                "request_started": False,
            }
        with opener.open(request, timeout=max(0.001, remaining)) as response:
            if deadline_state.get("expired") or request_deadline - float(_MONOTONIC()) <= 0:
                raise TimeoutError("request total timeout budget exceeded")
            raw = _read_bounded(
                response, 4_000_000, request_deadline, deadline_state
            ).decode(
                "utf-8", "replace"
            )
            if deadline_state.get("expired") or request_deadline - float(_MONOTONIC()) <= 0:
                raise TimeoutError("request total timeout budget exceeded")
            headers = {
                str(key).lower(): str(value)
                for key, value in (response.headers or {}).items()
            }
            return {
                "status": int(response.status),
                "headers": headers,
                "raw": raw,
                "request_started": True,
            }
    except urllib.error.HTTPError as exc:
        try:
            raw = _read_bounded(exc, 4_000_000, request_deadline, deadline_state).decode(
                "utf-8", "replace"
            )
        except Exception:
            raw = ""
        try:
            exc.close()
        except Exception:
            pass
        headers = {
            str(key).lower(): str(value)
            for key, value in (exc.headers or {}).items()
        }
        return {
            "status": int(exc.code),
            "headers": headers,
            "raw": raw,
            "request_started": True,
        }
    except Exception as exc:  # noqa: BLE001 - transport failure is retryable
        reason = getattr(exc, "reason", exc)
        timed_out = (
            bool(deadline_state.get("expired"))
            or isinstance(exc, (TimeoutError, socket.timeout))
            or isinstance(reason, (TimeoutError, socket.timeout))
            or request_deadline - float(_MONOTONIC()) <= 0
        )
        return {
            "status": None,
            "headers": {},
            "raw": "",
            "transport_error": "timeout" if timed_out else "network",
            "request_started": True,
        }
    finally:
        _cancel_deadline_watchdog(deadline_state)


def _probe_capabilities(
    config: DrainConfig, *, deadline: float | None = None
) -> dict[str, Any]:
    """GET the receiver capabilities endpoint and classify the result.

    Returns {"schema": "v1"|"v2"|None, "error": code|None}. Only 404/405 or a
    200 response without the ingest capability field mean an old receiver
    (v1 legacy). Network errors / any other HTTP status (incl. 5xx/501) /
    auth failures / malformed 200 bodies are fail-closed (no claim, no send).
    """
    url = config.insight_url.rstrip("/") + config.capabilities_path
    headers = {"Accept": "application/json"}
    if config.api_key:
        headers["X-API-Key"] = config.api_key
    request = urllib.request.Request(url, headers=headers, method="GET")
    request_deadline = _budget_deadline(config, deadline)
    if request_deadline - float(_MONOTONIC()) <= 0:
        return {
            "schema": None,
            "error": "capability_timeout",
            "http_status": None,
            "started": False,
        }
    opener, deadline_state = _build_deadline_opener(request_deadline)
    try:
        remaining = request_deadline - float(_MONOTONIC())
        if remaining <= 0:
            raise TimeoutError("capabilities total timeout budget exceeded")
        with opener.open(request, timeout=max(0.001, remaining)) as response:
            if deadline_state.get("expired") or request_deadline - float(_MONOTONIC()) <= 0:
                raise TimeoutError("capabilities total timeout budget exceeded")
            status = int(response.status)
            raw = _read_bounded(
                response, 1_000_000, request_deadline, deadline_state
            ).decode(
                "utf-8", "replace"
            )
            if deadline_state.get("expired") or request_deadline - float(_MONOTONIC()) <= 0:
                raise TimeoutError("capabilities total timeout budget exceeded")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            exc.close()
        except Exception:
            pass
        raw = ""
    except Exception as exc:  # noqa: BLE001 - transport failure is fail-closed
        reason = getattr(exc, "reason", exc)
        timed_out = (
            bool(deadline_state.get("expired"))
            or isinstance(exc, (TimeoutError, socket.timeout))
            or isinstance(reason, (TimeoutError, socket.timeout))
            or request_deadline - float(_MONOTONIC()) <= 0
        )
        code = "capability_timeout" if timed_out else "capability_unreachable"
        return {"schema": None, "error": code, "http_status": None, "started": False}
    finally:
        _cancel_deadline_watchdog(deadline_state)
    if status in (404, 405):
        return {"schema": "v1", "error": None, "http_status": status, "started": True}
    if status in (401, 403):
        return {"schema": None, "error": "capability_auth_failed", "http_status": status, "started": True}
    if status != 200:
        return {
            "schema": None,
            "error": f"capability_probe_http_{status}",
            "http_status": status,
            "started": True,
        }
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return {"schema": None, "error": "capability_invalid_response", "http_status": 200, "started": True}
    if not isinstance(payload, dict):
        return {"schema": None, "error": "capability_invalid_response", "http_status": 200, "started": True}
    if "data" in payload:
        data = payload.get("data")
        if not isinstance(data, dict):
            return {
                "schema": None,
                "error": "capability_invalid_response",
                "http_status": 200,
                "started": True,
            }
    else:
        data = payload
    if "ingest" not in data:
        # 200 but no ingest capability field at all: old receiver -> v1.
        return {"schema": "v1", "error": None, "http_status": 200, "started": True}
    ingest = data.get("ingest")
    if not isinstance(ingest, dict):
        return {
            "schema": None,
            "error": "capability_invalid_response",
            "http_status": 200,
            "started": True,
        }
    versions = ingest.get("payload_versions")
    if (
        not isinstance(versions, list)
        or not versions
        or any(not isinstance(v, int) or isinstance(v, bool) for v in versions)
    ):
        # ingest is present but payload_versions is missing/empty/wrong type:
        # malformed capability document -> fail-closed, never guess v1.
        return {
            "schema": None,
            "error": "capability_invalid_response",
            "http_status": 200,
            "started": True,
        }
    if 2 in versions:
        return {"schema": "v2", "error": None, "http_status": 200, "started": True}
    return {"schema": "v1", "error": None, "http_status": 200, "started": True}


def _resolve_event_schema(
    config: DrainConfig, *, deadline: float | None = None
) -> dict[str, Any]:
    """Resolve the wire event schema per OUTBOX_EVENT_SCHEMA (auto/v1/v2)."""
    if config.event_schema == "v1":
        return {"schema": "v1", "error": None, "mode": "v1"}
    cache_key = (config.insight_url.rstrip("/"), config.capabilities_path)
    cached: str | None = None
    if config.schema_negotiation_ttl > 0:
        entry = _SCHEMA_CACHE.get(cache_key)
        if entry is not None and entry[0] > time.monotonic():
            cached = entry[1]
    if cached is None:
        probe = _probe_capabilities(config, deadline=deadline)
        if probe.get("error"):
            return {"schema": None, "error": str(probe["error"]), "mode": config.event_schema}
        schema = str(probe.get("schema") or "v1")
        if config.schema_negotiation_ttl > 0:
            _SCHEMA_CACHE[cache_key] = (
                time.monotonic() + config.schema_negotiation_ttl,
                schema,
            )
        cached = schema
    if config.event_schema == "v2":
        if cached != "v2":
            return {"schema": None, "error": "receiver_supports_v1_only", "mode": "v2"}
        return {"schema": "v2", "error": None, "mode": "v2"}
    # auto: use negotiated schema, cache result; summary reports v1/v2.
    return {"schema": cached, "error": None, "mode": "auto"}


def _clear_schema_cache_for(config: DrainConfig) -> None:
    _SCHEMA_CACHE.pop((config.insight_url.rstrip("/"), config.capabilities_path), None)


def _apply_results(
    db_path: str,
    send_items: list[dict[str, Any]],
    response: dict[str, Any],
    config: DrainConfig,
    summary: dict[str, Any],
    now_dt: dt.datetime,
    now: str,
    rng: random.Random,
) -> None:
    outcomes: list[
        tuple[dict[str, Any], str, str | None, str | None, float | None, str | None, int | None]
    ] = []

    def add_outcome(
        item: dict[str, Any],
        action: str,
        code: str | None,
        summary_text: str | None,
        retry_after: float | None = None,
        error_kind: str | None = None,
        http_status: int | None = None,
    ) -> None:
        outcomes.append(
            (item, action, code, summary_text, retry_after, error_kind, http_status)
        )

    def map_item_result(
        item: dict[str, Any],
        result: dict[str, Any] | None,
        *,
        missing_action: str,
        non_retryable_fallback: bool,
        http_status: int | None,
    ) -> None:
        if result is None:
            if missing_action == "retry":
                add_outcome(
                    item, "retry", "missing_result", "missing_result_in_response", None, None, http_status
                )
            elif missing_action == "dead_422":
                add_outcome(
                    item,
                    "dead",
                    "http_422",
                    "missing result in HTTP 422 response",
                    None,
                    "fixable",
                    http_status,
                )
            else:
                add_outcome(
                    item,
                    "dead",
                    "http_409_missing_result",
                    "missing result in HTTP 409 response",
                    None,
                    "fixable",
                    http_status,
                )
            return
        state = str(result.get("status") or "").lower()
        reason = str(result.get("reason") or "")
        if state in ("accepted", "duplicate", "superseded"):
            add_outcome(item, "delivered", None, None)
            return
        if state == "conflict":
            code = (
                "event_id_payload_conflict"
                if reason == "event_id_payload_conflict"
                else "seq_content_conflict"
            )
            add_outcome(
                item, "dead", code, f"conflict:{reason or 'conflict'}"[:300], None, "permanent", http_status
            )
            return
        if state == "rejected":
            code = f"rejected_{(reason or 'unknown')[:55]}"[:64]
            kind = "fixable" if reason in FIXABLE_REJECT_REASONS else "permanent"
            add_outcome(item, "dead", code, f"rejected:{reason}"[:300], None, kind, http_status)
            return
        if state in ("retryable", "error", "failed", ""):
            if non_retryable_fallback or reason in NON_RETRYABLE_REASONS:
                suffix = (reason or state or "error")[:50]
                code = (
                    f"rejected_{suffix}" if reason else f"http_409_{suffix}"
                )[:64]
                kind = "fixable" if reason in FIXABLE_REJECT_REASONS else "permanent"
                add_outcome(
                    item,
                    "dead",
                    code,
                    f"response:{state or 'empty'} {reason}"[:300],
                    None,
                    kind,
                    http_status,
                )
            else:
                code = reason if reason in RETRYABLE_REASONS else "temporary_rejected"
                add_outcome(
                    item, "retry", code, f"response:{state or 'empty'}", None, None, http_status
                )
            return
        if non_retryable_fallback or reason in NON_RETRYABLE_REASONS:
            code = (f"http_409_{state}" if non_retryable_fallback else f"rejected_{state}")[:64]
            add_outcome(
                item, "dead", code, f"status:{state[:40]}"[:300], None, "permanent", http_status
            )
        else:
            add_outcome(item, "retry", "unknown_status", f"status:{state[:40]}", None, None, http_status)

    transport_error = response.get("transport_error")
    raw_status = response.get("status")
    status = int(raw_status) if raw_status is not None else None
    if transport_error:
        for item in send_items:
            add_outcome(
                item,
                "retry",
                str(transport_error),
                f"transport_{transport_error}",
                None,
                None,
                None,
            )
    elif status is not None and 200 <= status < 300:
        mapped = _parse_results(str(response.get("raw") or ""))
        if not mapped and send_items:
            for item in send_items:
                add_outcome(
                    item,
                    "retry",
                    "invalid_response",
                    "invalid_json_response",
                    None,
                    None,
                    status,
                )
        else:
            for item in send_items:
                map_item_result(
                    item,
                    mapped.get(item["event_id"]),
                    missing_action="retry",
                    non_retryable_fallback=False,
                    http_status=status,
                )
    elif status == 409:
        # HTTP 409 is non-retryable. Parse per-item results so healthy events
        # in the same batch are acknowledged instead of retried forever.
        mapped = _parse_results(str(response.get("raw") or ""))
        for item in send_items:
            result = mapped.get(item["event_id"])
            if result is None and not mapped:
                add_outcome(
                    item, "dead", "http_409", "insight HTTP 409", None, "fixable", 409
                )
            else:
                map_item_result(
                    item,
                    result,
                    missing_action="dead",
                    non_retryable_fallback=True,
                    http_status=409,
                )
    elif status == 422:
        mapped = _parse_results(str(response.get("raw") or ""))
        if mapped:
            for item in send_items:
                map_item_result(
                    item,
                    mapped.get(item["event_id"]),
                    missing_action="dead_422",
                    non_retryable_fallback=True,
                    http_status=422,
                )
        else:
            for item in send_items:
                add_outcome(
                    item,
                    "dead",
                    "http_422",
                    "insight HTTP 422 (unparseable response)",
                    None,
                    "fixable",
                    422,
                )
    elif status == 400:
        for item in send_items:
            add_outcome(
                item, "dead", "http_400", "insight reject HTTP 400", None, "permanent", 400
            )
    elif status is not None and status in RETRYABLE_HTTP_STATUSES:
        # 408/425/429 are retryable; 429 keeps Retry-After.
        code = f"http_{status}"
        retry_after = parse_retry_after(response.get("headers", {}).get("retry-after"))
        for item in send_items:
            add_outcome(
                item, "retry", code, f"insight HTTP {status}", retry_after, None, status
            )
    elif status is not None and (400 <= status < 500):
        # Every other 4xx (402/406/410/411/412/413/414/416/417/418/421/423/
        # 424/426/428/431/451/...; 409/422/400 handled above) is an
        # operational/contract problem -> fixable dead, never blind retries.
        code = f"http_{status}"
        for item in send_items:
            add_outcome(
                item, "dead", code, f"insight reject HTTP {status}", None, "fixable", status
            )
    else:
        code = f"http_{status}" if status is not None else "network"
        retry_after = parse_retry_after(response.get("headers", {}).get("retry-after"))
        for item in send_items:
            add_outcome(
                item, "retry", code, f"insight HTTP {status}", retry_after, None, status
            )
    _apply_outcomes(db_path, outcomes, config, summary, now_dt, now, rng)


def _apply_outcomes(
    db_path: str,
    outcomes: Sequence[
        tuple[dict[str, Any], str, str | None, str | None, float | None, str | None, int | None]
    ],
    config: DrainConfig,
    summary: dict[str, Any],
    now_dt: dt.datetime,
    now: str,
    rng: random.Random,
) -> None:
    conn = _connect(db_path)
    try:
        # Post-transport state cleanup uses its own bounded lock wait and is
        # intentionally not charged to the round network deadline.
        analysis_contract.begin_immediate_with_retry(
            conn, total_seconds=STATE_CLEANUP_LOCK_BUDGET_SECONDS
        )
        pending_counts: dict[str, int] = {"delivered": 0, "dead": 0, "retried": 0}
        pending_dead: list[tuple[str, str]] = []
        pending_events: list[dict[str, Any]] = []
        for item, action, error_code, error_summary, retry_after, error_kind, http_status in outcomes:
            seq = int(item["seq"])
            attempts = int(item["attempts"])
            owner = str(item["lease_owner"])
            payload_bytes = item.get("payload_bytes")
            if action == "delivered":
                changed = _mark_event(
                    conn,
                    seq,
                    owner,
                    "delivered",
                    now=now,
                    delivered_at=now,
                    payload_bytes=payload_bytes,
                )
                if changed:
                    pending_counts["delivered"] += 1
                    pending_events.append(
                        {"seq": seq, "event_id": item["event_id"], "article_id": item["article_id"],
                         "status": "delivered", "payload_bytes": payload_bytes}
                    )
                continue
            if action == "retry" and attempts >= config.max_attempts:
                action = "dead"
                error_kind = error_kind or "retryable_exhausted"
                error_summary = f"{error_summary or error_code}; max attempts reached"
            if action == "dead":
                kind = error_kind or "permanent"
                code64 = (error_code or "dead")[:64]
                changed = _mark_event(
                    conn, seq, owner, "dead", now=now,
                    error_code=code64,
                    error_summary=analysis_contract.sanitize_error_summary(error_summary),
                    error_kind=kind,
                    http_status=http_status,
                    payload_bytes=payload_bytes,
                    dead_at=now,
                )
                if changed:
                    pending_counts["dead"] += 1
                    pending_dead.append((code64, kind))
                    pending_events.append(
                        {"seq": seq, "event_id": item["event_id"], "article_id": item["article_id"],
                         "status": "dead", "error_code": code64, "error_kind": kind,
                         "payload_bytes": payload_bytes}
                    )
                continue
            delay = analysis_contract.backoff_delay(
                attempts, config.backoff_base, config.backoff_max, rng, config.jitter_ratio
            )
            if retry_after is not None:
                delay = min(config.backoff_max, max(delay, retry_after))
            next_at = analysis_contract.format_utc(
                now_dt + dt.timedelta(seconds=delay)
            )
            changed = _mark_event(
                conn, seq, owner, "pending", now=now, next_attempt_at=next_at,
                error_code=(error_code or "retry")[:64],
                error_summary=analysis_contract.sanitize_error_summary(error_summary),
                error_kind=None,
                http_status=http_status,
                payload_bytes=payload_bytes,
            )
            if changed:
                pending_counts["retried"] += 1
                pending_events.append(
                    {"seq": seq, "event_id": item["event_id"], "article_id": item["article_id"],
                     "status": "pending", "next_attempt_at": next_at, "error_code": error_code,
                     "payload_bytes": payload_bytes}
                )
        conn.commit()
        for code64, kind in pending_dead:
            _note_dead(summary, code64, kind)
        for key, value in pending_counts.items():
            summary[key] += value
        summary["events"].extend(pending_events)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _renew_leases(
    db_path: str,
    owner: str,
    seqs: list[int],
    now_dt: dt.datetime,
    lease_seconds: int,
    deadline: float | None = None,
) -> None:
    """Extend the lease for rows in this claim before each network request."""
    if not seqs:
        return
    if deadline is not None:
        remaining = float(deadline) - float(_MONOTONIC())
        if remaining <= 0:
            return
    base = now_dt if now_dt >= analysis_contract.utc_now() else analysis_contract.utc_now()
    until = analysis_contract.format_utc(base + dt.timedelta(seconds=lease_seconds))
    conn = _connect(db_path)
    try:
        if deadline is not None:
            remaining = float(deadline) - float(_MONOTONIC())
            if remaining <= 0:
                return
            analysis_contract.begin_immediate_with_retry(
                conn, total_seconds=max(0.05, remaining)
            )
        else:
            analysis_contract.begin_immediate_with_retry(conn)
        conn.executemany(
            "UPDATE article_outbox SET lease_until = ? "
            "WHERE seq = ? AND status = 'inflight' AND lease_owner = ?",
            [(until, int(seq), owner) for seq in seqs],
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _plan_batches(
    items: list[dict[str, Any]], event_schema: str, max_batch_bytes: int
) -> list[list[dict[str, Any]]]:
    """Greedy seq-ordered batching by real encoded UTF-8 request bytes."""
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_payloads: list[dict[str, Any]] = []
    for item in items:
        payload = _payload_for(item, event_schema)
        if current and _batch_bytes(current_payloads + [payload]) > max_batch_bytes:
            batches.append(current)
            current = []
            current_payloads = []
        current.append(item)
        current_payloads.append(payload)
    if current:
        batches.append(current)
    return batches


def _handle_413(
    config: DrainConfig,
    db_path: str,
    items: list[dict[str, Any]],
    owner: str,
    summary: dict[str, Any],
    now_dt: dt.datetime,
    now_s: str,
    rng: random.Random,
    state: dict[str, Any],
    bisect_depth: int,
) -> None:
    """HTTP 413: bisect until a single event still gets 413 -> dead event_too_large."""
    if len(items) == 1:
        item = items[0]
        summary["http_413_single"] += 1
        outcomes = [
            (
                item,
                "dead",
                "event_too_large",
                f"receiver 413 for single-event payload ({item.get('payload_bytes')} bytes)",
                None,
                "permanent",
                413,
            )
        ]
        _apply_outcomes(db_path, outcomes, config, summary, now_dt, now_s, rng)
        return
    mid = len(items) // 2
    for part in (items[:mid], items[mid:]):
        _send_batch(
            config,
            db_path,
            part,
            owner,
            summary,
            now_dt,
            now_s,
            rng,
            state,
            bisect_depth=bisect_depth + 1,
            sent_externally=True,
        )


def _release_unsent_to_pending(
    db_path: str,
    items: list[dict[str, Any]],
    owner: str,
    summary: dict[str, Any],
    config: DrainConfig,
    now_dt: dt.datetime,
    now_s: str,
    rng: random.Random,
    *,
    snapshot_sent: bool = False,
) -> None:
    """Release budget-truncated events without consuming an attempt or dead-lettering."""
    conn = _connect(db_path)
    pending_events: list[dict[str, Any]] = []
    try:
        analysis_contract.begin_immediate_with_retry(
            conn, total_seconds=STATE_CLEANUP_LOCK_BUDGET_SECONDS
        )
        for item in items:
            seq = int(item["seq"])
            prior_attempts = int(
                item.get("previous_attempts", max(0, int(item.get("attempts", 1)) - 1))
            )
            prior_first = item.get("previous_first_attempt_at")
            delay = analysis_contract.backoff_delay(
                prior_attempts + 1,
                config.backoff_base,
                config.backoff_max,
                rng,
                config.jitter_ratio,
            )
            next_at = analysis_contract.format_utc(now_dt + dt.timedelta(seconds=delay))
            # A snapshot already sent in a parent batch (e.g. HTTP 413 bisect)
            # stays frozen even when its retry attempt counter is restored: keep
            # first_attempt_at so a later snapshot change supersedes this seq
            # instead of mutating the same seq's hash in place.
            first_attempt_sql = (
                "first_attempt_at = COALESCE(?, first_attempt_at)"
                if snapshot_sent
                else "first_attempt_at = ?"
            )
            changed = conn.execute(
                "UPDATE article_outbox SET status = 'pending', attempts = ?, "
                + first_attempt_sql + ", next_attempt_at = ?, lease_owner = NULL, "
                "lease_until = NULL, last_error_code = 'timeout', "
                "last_error_summary = ?, last_error_kind = NULL, "
                "last_http_status = NULL, updated_at = ? "
                "WHERE seq = ? AND status = 'inflight' AND lease_owner = ?",
                (
                    prior_attempts,
                    prior_first,
                    next_at,
                    "total_timeout_budget_exceeded",
                    now_s,
                    seq,
                    owner,
                ),
            ).rowcount
            if changed:
                pending_events.append(
                    {
                        "seq": seq,
                        "event_id": item["event_id"],
                        "article_id": item["article_id"],
                        "status": "pending",
                        "next_attempt_at": next_at,
                        "error_code": "timeout",
                        "payload_bytes": item.get("payload_bytes"),
                    }
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if pending_events:
        summary["retried"] += len(pending_events)
        summary["events"].extend(pending_events)


def _send_batch(
    config: DrainConfig,
    db_path: str,
    items: list[dict[str, Any]],
    owner: str,
    summary: dict[str, Any],
    now_dt: dt.datetime,
    now_s: str,
    rng: random.Random,
    state: dict[str, Any],
    *,
    bisect_depth: int = 0,
    sent_externally: bool = False,
) -> None:
    schema = str(state["schema"])
    payloads = [_payload_for(item, schema) for item in items]
    deadline = state.get("deadline")
    if deadline is not None and float(_MONOTONIC()) >= float(deadline):
        _release_unsent_to_pending(
            db_path, items, owner, summary, config, now_dt, now_s, rng,
            snapshot_sent=sent_externally,
        )
        return
    try:
        _renew_leases(
            db_path,
            owner,
            [int(item["seq"]) for item in items],
            now_dt,
            config.lease_seconds,
            deadline=deadline,
        )
    except analysis_contract.DbBusyRetryExhausted:
        # Round-budget lock wait exhausted before the request started: release
        # unsent events with the independent cleanup budget, restore attempts,
        # and keep the snapshot-frozen marker for 413-derived children.
        _release_unsent_to_pending(
            db_path, items, owner, summary, config, now_dt, now_s, rng,
            snapshot_sent=sent_externally,
        )
        return
    # Lease renewal can wait on a SQLite write lock past the round deadline;
    # do not start a request that has no remaining budget.
    if deadline is not None and float(_MONOTONIC()) >= float(deadline):
        _release_unsent_to_pending(
            db_path, items, owner, summary, config, now_dt, now_s, rng,
            snapshot_sent=sent_externally,
        )
        return
    token = _ROUND_DEADLINE.set(deadline)
    try:
        response = _post_batch(config, payloads)
    finally:
        _ROUND_DEADLINE.reset(token)
    if response.get("request_started") is False:
        # Transport explicitly reported that the request was never started
        # before the deadline: release the events and restore attempts instead
        # of consuming a retry (or dead-lettering the last chance).
        _release_unsent_to_pending(
            db_path, items, owner, summary, config, now_dt, now_s, rng,
            snapshot_sent=sent_externally,
        )
        return
    summary["requests_sent"] += 1
    summary["bytes_sent"] += _batch_bytes(payloads)
    if bisect_depth > 0:
        summary["bisect_requests"] += 1
    raw_status = response.get("status")
    status = int(raw_status) if raw_status is not None else None
    if status == 413:
        _handle_413(
            config,
            db_path,
            items,
            owner,
            summary,
            now_dt,
            now_s,
            rng,
            state,
            bisect_depth,
        )
        return
    if (
        status == 422
        and schema == "v2"
        and state.get("allow_fallback")
        and not state.get("fell_back")
    ):
        mapped = _parse_results(str(response.get("raw") or ""))
        reasons = [str(result.get("reason") or "") for result in mapped.values()]
        if mapped and reasons and all(reason == "unsupported_payload_version" for reason in reasons):
            _clear_schema_cache_for(config)
            state["schema"] = "v1"
            state["fell_back"] = True
            summary["event_schema_used"] = "v1_fallback"
            LOG.info("receiver rejected payload_version=2; downgrading batch to v1 once")
            _send_batch(
                config,
                db_path,
                items,
                owner,
                summary,
                now_dt,
                now_s,
                rng,
                state,
                bisect_depth=bisect_depth,
                sent_externally=True,
            )
            return
    _apply_results(db_path, items, response, config, summary, now_dt, now_s, rng)


def drain_once(
    db_path: str,
    config: DrainConfig | None = None,
    *,
    dry_run: bool = False,
    now: dt.datetime | None = None,
    rng: random.Random | None = None,
    owner: str | None = None,
) -> dict[str, Any]:
    config = (config or DrainConfig.from_env()).validate()
    now_dt = now or analysis_contract.utc_now()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)
    now_dt = now_dt.astimezone(dt.timezone.utc)
    now_s = analysis_contract.format_utc(now_dt)
    summary = _empty_summary(dry_run)
    generator = rng or random.Random()
    if dry_run:
        conn = _connect(db_path, read_only=True)
        try:
            conn.execute("BEGIN")
            expired = int(conn.execute(
                "SELECT COUNT(*) AS n FROM article_outbox WHERE status = 'inflight' "
                "AND (lease_until IS NULL OR lease_until < ?)",
                (now_s,),
            ).fetchone()["n"])
            due = conn.execute(
                "SELECT seq, event_id, namespace, article_id, source, status, attempts, "
                "next_attempt_at, created_at FROM article_outbox "
                "WHERE status = 'pending' AND (next_attempt_at IS NULL OR next_attempt_at = '' "
                "OR next_attempt_at <= ?) ORDER BY seq LIMIT ?",
                (now_s, config.batch_size),
            ).fetchall()
            conn.commit()
        finally:
            conn.close()
        summary["expired_inflight"] = expired
        summary["would_claim"] = [dict(row) for row in due]
        summary["due_count"] = len(due)
        return summary
    if not config.insight_url:
        summary["errors"].append({"code": "insight_url_not_configured"})
        return summary
    lock_path = Path(config.lock_file) if config.lock_file else Path(f"{db_path}.outbox.lock")
    lock = FileLock(lock_path, metadata={"component": "outbox"})
    if not lock.acquire():
        summary["skipped_locked"] = True
        return summary
    try:
        round_deadline = float(_MONOTONIC()) + float(config.total_timeout)
        resolved = _resolve_event_schema(config, deadline=round_deadline)
        if resolved.get("error"):
            summary["errors"].append({"code": resolved["error"]})
            return summary
        schema = str(resolved["schema"])
        summary["event_schema_used"] = schema
        lease_owner = owner or (
            f"{socket.gethostname()}:{os.getpid()}:{analysis_contract.new_id()[:8]}"
        )
        if round_deadline - float(_MONOTONIC()) <= 0:
            # Budget already spent (e.g. capabilities probe): never claim new
            # events after the round deadline has passed.
            return summary
        conn = _connect(db_path)
        try:
            remaining = round_deadline - float(_MONOTONIC())
            if remaining <= 0:
                return summary
            # Claim/reaper lock wait is charged against the remaining round
            # budget, never the independent default SQLite retry budget.
            analysis_contract.begin_immediate_with_retry(
                conn, total_seconds=max(0.05, remaining)
            )
            if round_deadline - float(_MONOTONIC()) <= 0:
                conn.rollback()
                return summary
            summary["reaped"] = conn.execute(
                "UPDATE article_outbox SET status = 'pending', lease_owner = NULL, "
                "lease_until = NULL, next_attempt_at = NULL, last_error_code = 'lease_expired', "
                "updated_at = ? WHERE status = 'inflight' AND "
                "(lease_until IS NULL OR lease_until < ?)",
                (now_s, now_s),
            ).rowcount
            candidates = conn.execute(
                "SELECT * FROM article_outbox WHERE status = 'pending' AND "
                "(next_attempt_at IS NULL OR next_attempt_at = '' OR next_attempt_at <= ?) "
                "ORDER BY seq LIMIT ?",
                (now_s, config.batch_size),
            ).fetchall()
            claimed: list[dict[str, Any]] = []
            lease_until = analysis_contract.format_utc(
                now_dt + dt.timedelta(seconds=config.lease_seconds)
            )
            for row in candidates:
                changed = conn.execute(
                    "UPDATE article_outbox SET status = 'inflight', lease_owner = ?, "
                    "lease_until = ?, attempts = attempts + 1, "
                    "first_attempt_at = COALESCE(first_attempt_at, ?), updated_at = ? "
                    "WHERE seq = ? AND status = 'pending' AND "
                    "(next_attempt_at IS NULL OR next_attempt_at = '' OR next_attempt_at <= ?)",
                    (lease_owner, lease_until, now_s, now_s, row["seq"], now_s),
                ).rowcount
                if changed:
                    item = dict(row)
                    item["previous_attempts"] = int(row["attempts"])
                    item["previous_first_attempt_at"] = row["first_attempt_at"]
                    item["attempts"] = int(row["attempts"]) + 1
                    claimed.append(item)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        summary["claimed"] = len(claimed)
        if not claimed:
            return summary
        if round_deadline - float(_MONOTONIC()) <= 0:
            _release_unsent_to_pending(
                db_path, claimed, lease_owner, summary, config, now_dt, now_s,
                generator, snapshot_sent=False,
            )
            return summary
        try:
            send_items = _build_send_batch(
                db_path, claimed, summary, now_s, lease_owner, event_schema=schema,
                deadline=round_deadline,
            )
        except analysis_contract.DbBusyRetryExhausted:
            # Claim committed, then the build-batch lock wait exhausted the
            # remaining round budget: restore claimed events as unsent pending
            # using the independent cleanup budget instead of leaving inflight.
            _release_unsent_to_pending(
                db_path, claimed, lease_owner, summary, config, now_dt, now_s,
                generator, snapshot_sent=False,
            )
            return summary
        if not send_items:
            if round_deadline - float(_MONOTONIC()) <= 0:
                _release_unsent_to_pending(
                    db_path, claimed, lease_owner, summary, config, now_dt, now_s,
                    generator, snapshot_sent=False,
                )
            return summary
        eligible: list[dict[str, Any]] = []
        local_dead: list[
            tuple[dict[str, Any], str, str | None, str | None, float | None, str | None, int | None]
        ] = []
        for item in send_items:
            try:
                single_bytes = _batch_bytes([_payload_for(item, schema)])
            except UnicodeEncodeError:
                local_dead.append(
                    (
                        item,
                        "dead",
                        "invalid_event",
                        "event payload is not UTF-8 encodable",
                        None,
                        "permanent",
                        None,
                    )
                )
                continue
            item["payload_bytes"] = single_bytes
            if single_bytes > config.max_event_bytes:
                local_dead.append(
                    (
                        item,
                        "dead",
                        "event_too_large",
                        f"单事件请求体 {single_bytes} 字节超过硬上限 {config.max_event_bytes}",
                        None,
                        "permanent",
                        None,
                    )
                )
                continue
            eligible.append(item)
        if local_dead:
            _apply_outcomes(
                db_path, local_dead, config, summary, now_dt, now_s, generator
            )
        if not eligible:
            return summary
        batches = _plan_batches(eligible, schema, config.max_batch_bytes)
        summary["batches_planned"] = len(batches)
        summary["split_requests"] = max(0, len(batches) - 1)
        state: dict[str, Any] = {
            "schema": schema,
            "allow_fallback": config.event_schema == "auto",
            "fell_back": False,
            "deadline": round_deadline,
        }
        for batch in batches:
            _send_batch(
                config,
                db_path,
                batch,
                lease_owner,
                summary,
                now_dt,
                now_s,
                generator,
                state,
            )
        return summary
    finally:
        lock.release()


def _observable_outbox_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        name: (int(row[name]) if name == "seq" and row[name] is not None else row[name])
        for name in DEAD_OBSERVABLE_FIELDS
    }


def list_dead_events(
    db_path: str, *, event_ids: Iterable[str] | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    """Read-only listing of dead rows (observable fields only, no body/title/url)."""
    if not 1 <= limit <= 1000:
        raise ValueError("limit 必须在 1-1000 之间")
    conn = _connect(db_path, read_only=True)
    try:
        conn.execute("BEGIN")
        columns = ", ".join(DEAD_OBSERVABLE_FIELDS)
        ids = [str(item) for item in (event_ids or []) if str(item)]
        if ids:
            rows: list[sqlite3.Row] = []
            for event_id in ids[:limit]:
                row = conn.execute(
                    f"SELECT {columns} FROM article_outbox WHERE event_id = ? AND status = 'dead'",
                    (event_id,),
                ).fetchone()
                if row is not None:
                    rows.append(row)
        else:
            rows = conn.execute(
                f"SELECT {columns} FROM article_outbox WHERE status = 'dead' ORDER BY seq LIMIT ?",
                (limit,),
            ).fetchall()
        conn.commit()
        return [_observable_outbox_row(row) for row in rows]
    finally:
        conn.close()


def _age_seconds(now_dt: dt.datetime, value: Any) -> int | None:
    parsed = analysis_contract.parse_utc(str(value or ""))
    if parsed is None:
        return None
    return max(0, int(round((now_dt - parsed).total_seconds())))


def outbox_summary(
    db_path: str, *, namespace: str | None = None, now: dt.datetime | None = None
) -> dict[str, Any]:
    """Read-only /v1/outbox/summary payload (counts, ages, recent dead, last gate)."""
    ns = analysis_contract.validate_namespace(namespace or analysis_contract.get_namespace())
    now_dt = now or analysis_contract.utc_now()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)
    now_dt = now_dt.astimezone(dt.timezone.utc)
    day_ago = analysis_contract.format_utc(now_dt - dt.timedelta(days=1))
    counts = {"pending": 0, "inflight": 0, "delivered": 0, "dead": 0, "superseded": 0}
    dead_by_kind: dict[str, int] = {}
    dead_by_code: dict[str, int] = {}
    last_gate: dict[str, Any] | None = None
    route_active = 0
    conn = _connect(db_path, read_only=True)
    try:
        conn.execute("BEGIN")
        for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM article_outbox WHERE namespace = ? GROUP BY status",
            (ns,),
        ):
            counts[str(row["status"])] = int(row["n"])
        for row in conn.execute(
            "SELECT COALESCE(last_error_kind, 'unknown') AS kind, COUNT(*) AS n "
            "FROM article_outbox WHERE namespace = ? AND status = 'dead' GROUP BY kind",
            (ns,),
        ):
            dead_by_kind[str(row["kind"])] = int(row["n"])
        for row in conn.execute(
            "SELECT COALESCE(last_error_code, 'unknown') AS code, COUNT(*) AS n "
            "FROM article_outbox WHERE namespace = ? AND status = 'dead' GROUP BY code",
            (ns,),
        ):
            dead_by_code[str(row["code"])] = int(row["n"])
        pending_row = conn.execute(
            "SELECT MIN(created_at) AS oldest FROM article_outbox "
            "WHERE namespace = ? AND status = 'pending'",
            (ns,),
        ).fetchone()
        inflight_row = conn.execute(
            "SELECT MIN(COALESCE(first_attempt_at, updated_at, created_at)) AS oldest "
            "FROM article_outbox WHERE namespace = ? AND status = 'inflight'",
            (ns,),
        ).fetchone()
        recent = conn.execute(
            "SELECT COUNT(*) AS n FROM article_outbox WHERE namespace = ? AND status = 'dead' "
            "AND COALESCE(dead_at, updated_at) >= ?",
            (ns, day_ago),
        ).fetchone()
        try:
            state_row = conn.execute(
                "SELECT outbox_route_active, last_outbox_readiness_json, last_outbox_gate_at "
                "FROM scheduler_state WHERE job_name = 'crawl'"
            ).fetchone()
        except sqlite3.OperationalError:
            state_row = None
        if state_row is not None:
            route_active = int(state_row["outbox_route_active"] or 0)
            raw_gate = state_row["last_outbox_readiness_json"]
            if raw_gate:
                try:
                    parsed_gate = json.loads(str(raw_gate))
                    if isinstance(parsed_gate, dict):
                        last_gate = parsed_gate
                except (TypeError, ValueError):
                    last_gate = None
        conn.commit()
    finally:
        conn.close()
    return {
        "namespace": ns,
        "status_counts": counts,
        "oldest_pending_age_seconds": _age_seconds(
            now_dt, pending_row["oldest"] if pending_row is not None else None
        ),
        "oldest_inflight_age_seconds": _age_seconds(
            now_dt, inflight_row["oldest"] if inflight_row is not None else None
        ),
        "dead_by_kind": dead_by_kind,
        "dead_by_code": dead_by_code,
        "recent_dead_24h": int(recent["n"] if recent is not None else 0),
        "route_active": route_active,
        "last_gate": last_gate,
    }


def _plan_dead_with_conn(
    conn: sqlite3.Connection,
    *,
    event_ids: Iterable[str] | None,
    all_dead: bool,
    limit: int,
) -> dict[str, Any]:
    requested: list[str] = []
    planned: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    columns = ", ".join(DEAD_OBSERVABLE_FIELDS)

    def evaluate(row: sqlite3.Row) -> None:
        event_id = str(row["event_id"])
        if str(row["status"]) != "dead":
            skipped.append(
                {"event_id": event_id, "reason": "not_dead", "status": row["status"]}
            )
            return
        base = {
            "event_id": event_id,
            "seq": int(row["seq"]),
            "article_id": row["article_id"],
            "status": "dead",
            "error_code": row["last_error_code"],
            "error_kind": row["last_error_kind"],
            "payload_bytes": row["payload_bytes"],
        }
        article = conn.execute(
            "SELECT article_id, source, title, list_title, content, raw_content, "
            "publish_time, publish_time_utc, status FROM articles WHERE article_id = ? LIMIT 1",
            (row["article_id"],),
        ).fetchone()
        if article is None or str(article["status"]) != "ok":
            skipped.append(
                {
                    "event_id": event_id,
                    "reason": "skipped_article_not_ok",
                    "status": "dead",
                    "seq": int(row["seq"]),
                }
            )
            return
        try:
            ns = analysis_contract.validate_namespace(str(row["namespace"]))
        except ValueError:
            skipped.append(
                {
                    "event_id": event_id,
                    "reason": "skipped_invalid_namespace",
                    "status": "dead",
                    "seq": int(row["seq"]),
                }
            )
            return
        snapshot = analysis_contract.compute_analysis_snapshot(
            namespace=ns,
            source=str(article["source"]),
            title=article["title"],
            list_title=article["list_title"],
            content=article["content"],
            raw_content=article["raw_content"],
            publish_time=article["publish_time"],
            publish_time_utc=article["publish_time_utc"],
        )
        if (
            str(snapshot["content_hash"]) != str(row["content_hash"])
            or str(snapshot["hash_version"]) != str(row["hash_version"])
        ):
            skipped.append(
                {
                    "event_id": event_id,
                    "reason": "skipped_snapshot_changed",
                    "status": "dead",
                    "seq": int(row["seq"]),
                }
            )
            return
        entry = {**base, "snapshot_matches": True, "action": "requeue"}
        if row["last_error_code"] in CONFLICT_DEAD_CODES:
            entry["requires_new_seq"] = True
        planned.append(entry)

    ids = [str(item) for item in (event_ids or []) if str(item)]
    if ids:
        seen: set[str] = set()
        for event_id in ids[:limit]:
            if event_id in seen:
                continue
            seen.add(event_id)
            requested.append(event_id)
            row = conn.execute(
                f"SELECT {columns} FROM article_outbox WHERE event_id = ?", (event_id,)
            ).fetchone()
            if row is None:
                skipped.append({"event_id": event_id, "reason": "not_found"})
                continue
            evaluate(row)
    elif all_dead:
        rows = conn.execute(
            f"SELECT {columns} FROM article_outbox WHERE status = 'dead' ORDER BY seq LIMIT ?",
            (limit,),
        ).fetchall()
        for row in rows:
            requested.append(str(row["event_id"]))
            evaluate(row)
    else:
        skipped.append({"event_id": None, "reason": "event_id_required"})
    return {"dry_run": True, "requested": requested, "planned": planned, "skipped": skipped}


def plan_replay_dead(
    db_path: str,
    *,
    event_ids: Iterable[str] | None = None,
    all_dead: bool = False,
    limit: int = 1000,
) -> dict[str, Any]:
    """Dry-run replay plan: read-only, never mutates DB or sends HTTP."""
    if not 1 <= limit <= 1000:
        raise ValueError("limit 必须在 1-1000 之间")
    conn = _connect(db_path, read_only=True)
    try:
        conn.execute("BEGIN")
        result = _plan_dead_with_conn(
            conn, event_ids=event_ids, all_dead=all_dead, limit=limit
        )
        conn.commit()
        return result
    finally:
        conn.close()


def replay_dead_events(
    db_path: str,
    *,
    event_ids: Iterable[str] | None = None,
    all_dead: bool = False,
    dry_run: bool = True,
    now: dt.datetime | None = None,
    limit: int = 1000,
) -> dict[str, Any]:
    """Requeue dead events (same event_id/seq) with a snapshot-match check.

    dry_run=True is read-only. Requeue is CAS-guarded (WHERE status='dead') in a
    single BEGIN IMMEDIATE transaction so concurrent replays only requeue once.
    If requeueing would collide with idx_article_outbox_active (an active
    pending/inflight row with the same namespace/article/hash/version already
    exists), the UPDATE raises sqlite3.IntegrityError and the single transaction
    rolls back the whole batch; active rows and all dead rows stay unchanged.
    """
    if dry_run:
        return plan_replay_dead(db_path, event_ids=event_ids, all_dead=all_dead, limit=limit)
    if not 1 <= limit <= 1000:
        raise ValueError("limit 必须在 1-1000 之间")
    now_dt = now or analysis_contract.utc_now()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)
    now_s = analysis_contract.format_utc(now_dt.astimezone(dt.timezone.utc))
    conn = _connect(db_path)
    try:
        analysis_contract.begin_immediate_with_retry(conn)
        plan = _plan_dead_with_conn(
            conn, event_ids=event_ids, all_dead=all_dead, limit=limit
        )
        planned: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = list(plan["skipped"])
        for entry in plan["planned"]:
            changed = conn.execute(
                "UPDATE article_outbox SET status = 'pending', attempts = 0, "
                "replay_count = replay_count + 1, last_replay_at = ?, next_attempt_at = NULL, "
                "lease_owner = NULL, lease_until = NULL, dead_at = NULL, updated_at = ? "
                "WHERE event_id = ? AND status = 'dead'",
                (now_s, now_s, entry["event_id"]),
            ).rowcount
            if changed:
                planned.append({**entry, "status": "pending"})
            else:
                skipped.append(
                    {"event_id": entry["event_id"], "reason": "not_dead", "status": "pending"}
                )
        conn.commit()
        return {
            "dry_run": False,
            "requested": plan["requested"],
            "planned": planned,
            "skipped": skipped,
            "requeued": len(planned),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def drain_outbox(
    db_path: str,
    config: DrainConfig | None = None,
    *,
    dry_run: bool = False,
    max_batches: int = 1,
    now: dt.datetime | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    resolved = (config or DrainConfig.from_env()).validate()
    if max_batches < 1 or max_batches > 1000:
        raise ValueError("max_batches 必须在 1-1000 之间")
    totals = _empty_summary(dry_run)
    for batch_index in range(max_batches):
        summary = drain_once(db_path, resolved, dry_run=dry_run, now=now, rng=rng)
        if batch_index == 0 and "expired_inflight" in summary:
            totals["expired_inflight"] = summary["expired_inflight"]
            totals["would_claim"] = summary.get("would_claim", [])
            totals["due_count"] = summary.get("due_count", 0)
        if "errors" in summary and summary["errors"]:
            totals["errors"].extend(summary["errors"])
            break
        if summary.get("skipped_locked"):
            totals["skipped_locked"] = True
            break
        for key in (
            "claimed",
            "delivered",
            "retried",
            "dead",
            "superseded",
            "reaped",
            "requests_sent",
            "bytes_sent",
            "batches_planned",
            "split_requests",
            "bisect_requests",
            "http_413_single",
        ):
            totals[key] += int(summary.get(key, 0))
        if summary.get("event_schema_used"):
            totals["event_schema_used"] = summary["event_schema_used"]
        for kind in DEAD_KINDS:
            totals["dead_by_kind"][kind] = int(totals["dead_by_kind"].get(kind, 0)) + int(
                summary.get("dead_by_kind", {}).get(kind, 0)
            )
        for code, count in summary.get("dead_by_code", {}).items():
            totals["dead_by_code"][code] = int(totals["dead_by_code"].get(code, 0)) + int(count)
        totals["events"].extend(summary.get("events", []))
        if dry_run or not summary.get("claimed") or not summary.get("events"):
            break
    return totals
