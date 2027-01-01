"""定时采集调度器。

每天在 configurable 的时间点（默认 09:00 / 15:00，Asia/Shanghai）执行一次
news_crawler.py run，成功后可选地触发 news-insight 的分析作业。
WP3 增加：scheduler_state misfire 合并补跑、锁冲突 ledger + 延迟重试、
错误退避与可选 outbox drain 后台循环。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import random
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import analysis_contract
import outbox as outbox_module
from file_lock import FileLock

LOG = logging.getLogger("scheduler")

DEFAULT_TIMES = "09:00,15:00"
DEFAULT_TIMEZONE = "Asia/Shanghai"
DEFAULT_DAYS = 3
DEFAULT_LOCK_RETRY_SECONDS = 60
DEFAULT_SCHEDULER_BACKOFF_BASE = 30.0
DEFAULT_SCHEDULER_BACKOFF_MAX = 3600.0
DEFAULT_OUTBOX_INTERVAL = 60


def parse_times(raw: str) -> list[dt.time]:
    """解析 HH:MM 列表，去重并按时间升序返回。"""
    times: list[dt.time] = []
    for item in raw.split(","):
        value = item.strip()
        if not value:
            continue
        try:
            hour_text, minute_text = value.split(":", 1)
            hour, minute = int(hour_text), int(minute_text)
            times.append(dt.time(hour=hour, minute=minute))
        except (ValueError, TypeError) as exc:
            raise ValueError(f"非法时间点: {value!r}，应为 HH:MM") from exc
    if not times:
        raise ValueError("至少需要一个时间点")
    return sorted(set(times))


def next_run_at(now: dt.datetime, times: list[dt.time]) -> dt.datetime:
    """返回严格晚于 now 的下一个触发时刻（保持 now 的时区）。"""
    ordered = sorted(set(times))
    for item in ordered:
        candidate = now.replace(hour=item.hour, minute=item.minute, second=0, microsecond=0)
        if candidate > now:
            return candidate
    tomorrow = now.date() + dt.timedelta(days=1)
    first = ordered[0]
    return dt.datetime.combine(tomorrow, first, tzinfo=now.tzinfo)


def latest_slot_at_or_before(now: dt.datetime, times: list[dt.time]) -> dt.datetime:
    """Return the most recent scheduled slot at or before now."""
    ordered = sorted(set(times))
    for item in reversed(ordered):
        candidate = now.replace(
            hour=item.hour, minute=item.minute, second=0, microsecond=0
        )
        if candidate <= now:
            return candidate
    previous = now.date() - dt.timedelta(days=1)
    return dt.datetime.combine(previous, ordered[-1], tzinfo=now.tzinfo)


def missed_slots_between(
    after_utc: str | None,
    now: dt.datetime,
    times: list[dt.time],
    timezone: ZoneInfo,
    *,
    limit: int = 500,
) -> list[str]:
    """Return UTC slot keys strictly after after_utc and up to now (oldest first)."""
    ordered = sorted(set(times))
    lower = analysis_contract.parse_utc(after_utc) if after_utc else None
    slots: list[dt.datetime] = []
    day = now.date()
    for _ in range(3700):
        for item in reversed(ordered):
            candidate = dt.datetime.combine(day, item, tzinfo=timezone)
            if candidate > now:
                continue
            candidate_utc = candidate.astimezone(dt.timezone.utc)
            if lower is not None and candidate_utc <= lower:
                slots.sort()
                return [analysis_contract.format_utc(item) for item in slots[-limit:]]
            slots.append(candidate_utc)
            if len(slots) >= limit:
                slots.sort()
                return [analysis_contract.format_utc(item) for item in slots]
        if lower is None:
            break
        day = day - dt.timedelta(days=1)
        if lower.date() > day + dt.timedelta(days=1):
            break
    slots.sort()
    return [analysis_contract.format_utc(item) for item in slots]


def crawl_command(
    args: argparse.Namespace,
    *,
    run_id: str | None = None,
    trigger: str | None = None,
    schedule_key: str | None = None,
) -> list[str]:
    """构造抓取命令，便于测试而不真正启动子进程。"""
    script = Path(__file__).resolve().parent / "news_crawler.py"
    command = [
        sys.executable,
        "-X",
        "utf8",
        str(script),
        "run",
        "--db",
        str(args.db),
        "--config",
        str(args.config),
        "--days",
        str(args.days),
    ]
    if run_id:
        command.extend(["--run-id", str(run_id)])
    if trigger:
        command.extend(["--trigger", str(trigger)])
    if schedule_key:
        command.extend(["--schedule-key", str(schedule_key)])
    return command


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never follow redirects for the API key-bearing insight request."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def trigger_analysis(url: str, api_key: str, limit: int = 1000, timeout: int = 15) -> bool:
    """采集成功后提交 insight 分析作业；失败只记日志，不影响下一轮采集。"""
    if not url:
        return False
    payload = json.dumps({"type": "analyze", "limit": limit}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    try:
        # URL 构造也会校验 scheme；非法 INSIGHT_URL 必须只记分析失败，
        # 不能让它冒泡到 run_forever 终止整个调度进程。
        request = urllib.request.Request(
            url.rstrip("/") + "/v1/jobs",
            data=payload,
            headers=headers,
            method="POST",
        )
        # 凭据头不随 3xx 跨源重定向泄漏；同时不走环境代理。
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirectHandler()
        )
        with opener.open(request, timeout=timeout) as response:
            body = response.read(500).decode("utf-8", "replace")
        LOG.info("已触发 insight 分析作业: HTTP %s %s", response.status, body)
        return True
    except Exception as exc:  # noqa: BLE001 - 辅助链路失败不阻断采集
        LOG.warning(
            "触发 insight 分析失败: %s",
            analysis_contract.sanitize_log_text(exc),
        )
        return False


def _ledger_path_usable(db_path: str) -> bool:
    try:
        parent = Path(db_path).resolve().parent
        return parent.is_dir()
    except Exception:
        return False


def _connect_ledger(db_path: str) -> sqlite3.Connection | None:
    if not db_path or not _ledger_path_usable(db_path):
        return None
    try:
        conn = sqlite3.connect(db_path, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'scheduler_state'"
        ).fetchone()
        if row is None:
            conn.close()
            import news_crawler

            initialized = news_crawler.init_db(db_path)
            initialized.close()
            conn = sqlite3.connect(db_path, timeout=30)
            conn.execute("PRAGMA busy_timeout=30000")
        return conn
    except Exception:
        LOG.warning("调度状态数据库不可用，跳过 ledger 写入: %s", db_path)
        return None


def load_scheduler_state(
    db_path: str, job_name: str = "crawl"
) -> dict[str, Any] | None:
    conn = _connect_ledger(db_path)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT job_name, last_scheduled_for, last_started_at, last_finished_at, "
            "last_run_id, next_retry_at, consecutive_failures FROM scheduler_state "
            "WHERE job_name = ?",
            (job_name,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return {
        "job_name": row[0],
        "last_scheduled_for": row[1],
        "last_started_at": row[2],
        "last_finished_at": row[3],
        "last_run_id": row[4],
        "next_retry_at": row[5],
        "consecutive_failures": int(row[6] or 0),
    }


def save_scheduler_baseline(db_path: str, baseline_utc: str) -> None:
    conn = _connect_ledger(db_path)
    if conn is None:
        return
    now = analysis_contract.format_utc()
    try:
        conn.execute(
            "INSERT INTO scheduler_state (job_name, last_scheduled_for, updated_at) "
            "VALUES ('crawl', ?, ?) ON CONFLICT(job_name) DO UPDATE SET "
            "last_scheduled_for = COALESCE(scheduler_state.last_scheduled_for, excluded.last_scheduled_for), "
            "updated_at = excluded.updated_at",
            (baseline_utc, now),
        )
        conn.commit()
    except Exception:
        LOG.exception("写入调度基线失败")
    finally:
        conn.close()


def _prepare_scheduled_run(
    db_path: str,
    run_id: str,
    *,
    trigger: str,
    schedule_key: str | None,
    missed_slots: list[str] | None,
    now: str,
    planned_sources: int = 0,
) -> bool:
    conn = _connect_ledger(db_path)
    if conn is None:
        return False
    try:
        namespace = analysis_contract.get_namespace()
        conn.execute(
            "INSERT INTO crawl_runs (run_id, namespace, schedule_key, trigger, started_at, "
            "status, planned_sources, counts_json, error_category, missed_slots_json, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'running', ?, '{}', 'none', ?, ?, ?) "
            "ON CONFLICT(run_id) DO UPDATE SET status = 'running', updated_at = excluded.updated_at",
            (
                run_id,
                namespace,
                schedule_key,
                trigger,
                now,
                planned_sources,
                json.dumps(missed_slots, ensure_ascii=False) if missed_slots else None,
                now,
                now,
            ),
        )
        conn.execute(
            "INSERT INTO scheduler_state (job_name, last_started_at, last_run_id, updated_at) "
            "VALUES ('crawl', ?, ?, ?) ON CONFLICT(job_name) DO UPDATE SET "
            "last_started_at = excluded.last_started_at, last_run_id = excluded.last_run_id, "
            "updated_at = excluded.updated_at",
            (now, run_id, now),
        )
        conn.commit()
        return True
    except Exception:
        LOG.exception("写入运行开始状态失败")
        return False
    finally:
        conn.close()


def record_scheduled_success(
    db_path: str, run_id: str, schedule_key: str | None, now_dt: dt.datetime
) -> None:
    conn = _connect_ledger(db_path)
    if conn is None:
        return
    now = analysis_contract.format_utc(now_dt)
    try:
        if schedule_key:
            conn.execute(
                "INSERT INTO scheduler_state (job_name, last_scheduled_for, last_finished_at, "
                "last_run_id, next_retry_at, consecutive_failures, updated_at) "
                "VALUES ('crawl', ?, ?, ?, NULL, 0, ?) ON CONFLICT(job_name) DO UPDATE SET "
                "last_scheduled_for = MAX(COALESCE(scheduler_state.last_scheduled_for, ''), "
                "excluded.last_scheduled_for), "
                "last_finished_at = excluded.last_finished_at, last_run_id = excluded.last_run_id, "
                "next_retry_at = NULL, consecutive_failures = 0, updated_at = excluded.updated_at",
                (schedule_key, now, run_id, now),
            )
        else:
            conn.execute(
                "UPDATE scheduler_state SET last_finished_at = ?, updated_at = ? WHERE job_name = 'crawl'",
                (now, now),
            )
        conn.execute(
            "UPDATE crawl_runs SET status = 'succeeded', exit_code = 0, finished_at = ?, "
            "updated_at = ?, error_category = COALESCE(error_category, 'none'), "
            "error_summary = COALESCE(error_summary, 'completed') "
            "WHERE run_id = ? AND status = 'running'",
            (now, now, run_id),
        )
        conn.commit()
    except Exception:
        LOG.exception("写入调度成功状态失败")
    finally:
        conn.close()


def record_scheduled_failure(
    db_path: str,
    run_id: str,
    *,
    schedule_key: str | None = None,
    exit_code: int = 1,
    now_dt: dt.datetime | None = None,
    interrupted: bool = False,
    backoff_base: float = DEFAULT_SCHEDULER_BACKOFF_BASE,
    backoff_max: float = DEFAULT_SCHEDULER_BACKOFF_MAX,
    rng: random.Random | None = None,
    update_scheduler_state: bool = True,
) -> None:
    current = now_dt or analysis_contract.utc_now()
    now = analysis_contract.format_utc(current)
    conn = _connect_ledger(db_path)
    if conn is None:
        return
    try:
        if update_scheduler_state:
            row = conn.execute(
                "SELECT consecutive_failures FROM scheduler_state WHERE job_name = 'crawl'"
            ).fetchone()
            failures = int(row[0] or 0) + 1 if row is not None else 1
            delay = analysis_contract.backoff_delay(
                failures, backoff_base, backoff_max, rng, 0.2
            )
            next_retry = analysis_contract.format_utc(
                current + dt.timedelta(seconds=delay)
            )
            conn.execute(
                "INSERT INTO scheduler_state (job_name, last_finished_at, last_run_id, "
                "next_retry_at, consecutive_failures, updated_at) VALUES ('crawl', ?, ?, ?, ?, ?) "
                "ON CONFLICT(job_name) DO UPDATE SET last_finished_at = excluded.last_finished_at, "
                "last_run_id = excluded.last_run_id, next_retry_at = excluded.next_retry_at, "
                "consecutive_failures = excluded.consecutive_failures, updated_at = excluded.updated_at",
                (now, run_id, next_retry, failures, now),
            )
        conn.execute(
            "UPDATE crawl_runs SET status = ?, exit_code = ?, finished_at = ?, "
            "error_category = ?, error_summary = ?, updated_at = ? "
            "WHERE run_id = ? AND status = 'running'",
            (
                "aborted" if interrupted else "failed",
                int(exit_code),
                now,
                "interrupted" if interrupted else "internal",
                "scheduler child exited before finalizing run",
                now,
                run_id,
            ),
        )
        conn.commit()
    except Exception:
        LOG.exception("写入调度失败状态失败")
    finally:
        conn.close()


def record_lock_conflict(
    db_path: str,
    now_dt: dt.datetime,
    *,
    trigger: str,
    schedule_key: str | None,
    missed_slots: list[str] | None = None,
    lock_retry_seconds: int = DEFAULT_LOCK_RETRY_SECONDS,
) -> None:
    conn = _connect_ledger(db_path)
    if conn is None:
        return
    now = analysis_contract.format_utc(now_dt)
    run_id = analysis_contract.new_id()
    try:
        namespace = analysis_contract.get_namespace()
        conn.execute(
            "INSERT INTO crawl_runs (run_id, namespace, schedule_key, trigger, started_at, "
            "finished_at, status, exit_code, planned_sources, counts_json, error_category, "
            "error_summary, missed_slots_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'skipped', 1, 0, '{}', 'locked', ?, ?, ?, ?)",
            (
                run_id,
                namespace,
                schedule_key,
                trigger,
                now,
                now,
                "crawl lock held by another process",
                json.dumps(missed_slots, ensure_ascii=False) if missed_slots else None,
                now,
                now,
            ),
        )
        if trigger in ("schedule", "catch_up") and schedule_key:
            retry_at = analysis_contract.format_utc(
                now_dt + dt.timedelta(seconds=max(1, int(lock_retry_seconds)))
            )
            conn.execute(
                "INSERT INTO scheduler_state (job_name, next_retry_at, updated_at) "
                "VALUES ('crawl', ?, ?) ON CONFLICT(job_name) DO UPDATE SET "
                "next_retry_at = excluded.next_retry_at, updated_at = excluded.updated_at",
                (retry_at, now),
            )
        conn.commit()
    except Exception:
        LOG.exception("记录锁冲突跳过运行失败")
    finally:
        conn.close()


def _run_outbox_cycle(args: argparse.Namespace) -> dict[str, Any] | None:
    if not getattr(args, "outbox_drain", False):
        return None
    try:
        config = outbox_module.DrainConfig.from_env(
            insight_url=getattr(args, "insight_url", "") or None,
            api_key=getattr(args, "insight_api_key", "") or None,
        )
        summary = outbox_module.drain_outbox(
            str(args.db),
            config,
            max_batches=max(1, int(getattr(args, "outbox_max_batches", 1) or 1)),
        )
        LOG.info(
            "outbox drain: claimed=%s delivered=%s retried=%s dead=%s",
            summary.get("claimed", 0),
            summary.get("delivered", 0),
            summary.get("retried", 0),
            summary.get("dead", 0),
        )
        return summary
    except Exception as exc:  # noqa: BLE001 - drain must not kill scheduler
        LOG.warning(
            "outbox drain 失败（不影响采集调度）: %s",
            analysis_contract.sanitize_log_text(exc),
        )
        return None


def _wait_for_crawl(proc: subprocess.Popen, stop: threading.Event | None) -> int:
    """等待抓取子进程结束；收到停止信号时先终止子进程并回收。"""
    while True:
        try:
            return proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            if stop is None or not stop.is_set():
                continue
            LOG.info("收到停止信号，终止抓取子进程")
            proc.terminate()
            try:
                return proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                LOG.warning("抓取子进程 10 秒内未退出，强制终止")
                proc.kill()
                return proc.wait()


def _legacy_trigger_enabled(args: argparse.Namespace) -> bool:
    explicit = getattr(args, "legacy_trigger", None)
    if explicit is not None:
        return bool(explicit)
    return not bool(getattr(args, "outbox_drain", False))


def _crawl_run_outcome(db_path: str, run_id: str) -> dict[str, Any] | None:
    conn = _connect_ledger(db_path)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT status, counts_json FROM crawl_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
    except Exception:
        return None
    finally:
        conn.close()
    if row is None:
        return None
    counts: dict[str, Any] = {}
    try:
        parsed = json.loads(row[1] or "{}")
        if isinstance(parsed, dict):
            counts = parsed
    except (TypeError, ValueError):
        counts = {}
    return {"status": str(row[0] or ""), "counts": counts}


def _should_trigger_legacy_analysis(outcome: dict[str, Any] | None) -> bool:
    if outcome is None:
        return True
    status = str(outcome.get("status") or "")
    raw_counts = outcome.get("counts")
    counts: dict[str, Any] = raw_counts if isinstance(raw_counts, dict) else {}
    if status in ("skipped", "failed", "aborted"):
        return False
    if (
        status == "partial"
        and int(counts.get("ok", 0) or 0) == 0
        and int(counts.get("duplicate", 0) or 0) == 0
    ):
        return False
    return True


DEFAULT_READINESS_PATH = "/v1/ingest/readiness"


def _default_require_schema_v2() -> bool:
    """Require receiver v2 only when v2 mode is explicitly selected."""
    return analysis_contract.default_outbox_event_schema() in ("auto", "v2")


def _arg_or(args: argparse.Namespace, name: str, default: Any) -> Any:
    value = getattr(args, name, default)
    return default if value is None else value


def _outbox_gate_disabled(args: argparse.Namespace) -> bool:
    return not bool(_arg_or(args, "outbox_readiness_gate", True))


def _fetch_readiness(
    url: str, api_key: str, path: str, timeout: float
) -> dict[str, Any]:
    """GET insight readiness; any unverifiable condition is fail-closed."""
    if not url:
        return {"ready": False, "reasons": ["readiness_unreachable"], "http_status": None,
                "payload_versions": None}
    headers = {"Accept": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    try:
        request = urllib.request.Request(url.rstrip("/") + path, headers=headers, method="GET")
    except ValueError:
        return {"ready": False, "reasons": ["readiness_unreachable"], "http_status": None,
                "payload_versions": None}
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirectHandler()
    )
    raw = ""
    status: int | None = None
    try:
        with opener.open(request, timeout=timeout) as response:
            status = int(response.status)
            raw = response.read(2_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            raw = exc.read(2_000_000).decode("utf-8", "replace")
        except Exception:
            raw = ""
        try:
            exc.close()
        except Exception:
            pass
    except Exception as exc:  # noqa: BLE001 - fail-closed on any transport failure
        reason = getattr(exc, "reason", exc)
        if isinstance(exc, (TimeoutError, socket.timeout)) or isinstance(
            reason, (TimeoutError, socket.timeout)
        ):
            return {"ready": False, "reasons": ["readiness_timeout"], "http_status": None,
                    "payload_versions": None}
        return {"ready": False, "reasons": ["readiness_unreachable"], "http_status": None,
                "payload_versions": None}
    if status in (401, 403):
        return {"ready": False, "reasons": ["readiness_auth_failed"], "http_status": status,
                "payload_versions": None}
    if status in (404, 405, 501):
        return {"ready": False, "reasons": ["readiness_endpoint_missing"], "http_status": status,
                "payload_versions": None}
    if status not in (200, 503):
        return {"ready": False, "reasons": ["readiness_unreachable"], "http_status": status,
                "payload_versions": None}
    try:
        body = json.loads(raw)
    except (TypeError, ValueError):
        return {"ready": False, "reasons": ["readiness_invalid_response"], "http_status": status,
                "payload_versions": None}
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        return {"ready": False, "reasons": ["readiness_invalid_response"], "http_status": status,
                "payload_versions": None}
    raw_reasons = data.get("reasons")
    reasons = [str(item) for item in raw_reasons] if isinstance(raw_reasons, list) else []
    payload_versions: Any = None
    checks = data.get("checks")
    if isinstance(checks, dict):
        ingest = checks.get("ingest")
        if isinstance(ingest, dict):
            payload_versions = ingest.get("payload_versions")
    if status == 200 and data.get("ready") is True and not reasons:
        return {"ready": True, "reasons": [], "http_status": status,
                "payload_versions": payload_versions}
    if not reasons:
        reasons = ["readiness_not_ready"]
    return {"ready": False, "reasons": reasons, "http_status": status,
            "payload_versions": payload_versions}


def check_outbox_readiness(
    args: argparse.Namespace, now_dt: dt.datetime | None = None
) -> dict[str, Any]:
    """Evaluate insight readiness + local outbox thresholds (fail-closed)."""
    current = now_dt or analysis_contract.utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=dt.timezone.utc)
    current = current.astimezone(dt.timezone.utc)
    checked_at = analysis_contract.format_utc(current)
    path = str(_arg_or(args, "outbox_readiness_path", DEFAULT_READINESS_PATH))
    timeout = float(_arg_or(args, "outbox_readiness_timeout", 5.0))
    require_v2 = bool(
        _arg_or(
            args,
            "outbox_readiness_require_schema_v2",
            _default_require_schema_v2(),
        )
    )
    max_pending_age = int(_arg_or(args, "outbox_readiness_max_pending_age", 1800))
    max_pending_count = int(_arg_or(args, "outbox_readiness_max_pending_count", 1000))
    dead_window = int(_arg_or(args, "outbox_readiness_dead_window", 3600))
    max_recent_dead = int(_arg_or(args, "outbox_readiness_max_recent_dead", 0))
    insight = _fetch_readiness(
        str(getattr(args, "insight_url", "") or ""),
        str(getattr(args, "insight_api_key", "") or ""),
        path,
        timeout,
    )
    reasons: list[str] = list(insight.get("reasons", []))
    if insight.get("ready") and require_v2:
        versions = insight.get("payload_versions")
        has_v2 = isinstance(versions, list) and any(
            isinstance(v, int) and not isinstance(v, bool) and v == 2 for v in versions
        )
        if not has_v2:
            reasons.append("receiver_schema_v2_required")
    local: dict[str, Any] = {
        "pending_count": None,
        "oldest_pending_age_seconds": None,
        "recent_dead": None,
    }
    db_path = str(getattr(args, "db", "") or "")
    try:
        if not db_path or not Path(db_path).is_file():
            raise sqlite3.OperationalError("outbox db unavailable")
        conn = sqlite3.connect(db_path, timeout=30)
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            pending_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM article_outbox WHERE status = 'pending'"
                ).fetchone()[0]
            )
            oldest_row = conn.execute(
                "SELECT MIN(created_at) FROM article_outbox WHERE status = 'pending'"
            ).fetchone()
            dead_since = analysis_contract.format_utc(
                current - dt.timedelta(seconds=max(0, dead_window))
            )
            recent_dead = int(
                conn.execute(
                    "SELECT COUNT(*) FROM article_outbox WHERE status = 'dead' "
                    "AND COALESCE(dead_at, updated_at) >= ?",
                    (dead_since,),
                ).fetchone()[0]
            )
        finally:
            conn.close()
        oldest_dt = analysis_contract.parse_utc(
            str(oldest_row[0]) if oldest_row is not None and oldest_row[0] else None
        )
        oldest_age = (
            max(0, int(round((current - oldest_dt).total_seconds())))
            if oldest_dt is not None
            else None
        )
        local = {
            "pending_count": pending_count,
            "oldest_pending_age_seconds": oldest_age,
            "recent_dead": recent_dead,
        }
        if max_pending_count > 0 and pending_count > max_pending_count:
            reasons.append("outbox_pending_count_threshold")
        if max_pending_age > 0 and oldest_age is not None and oldest_age > max_pending_age:
            reasons.append("outbox_pending_age_threshold")
        if recent_dead > max_recent_dead:
            reasons.append("outbox_recent_dead_threshold")
    except Exception:  # noqa: BLE001 - fail-closed on local DB errors
        reasons.append("outbox_local_unavailable")
    deduped: list[str] = []
    for reason in reasons:
        if reason and reason not in deduped:
            deduped.append(reason)
    return {
        "ready": not deduped,
        "reasons": deduped,
        "checked_at": checked_at,
        "http_status": insight.get("http_status"),
        "local": local,
    }


def _read_outbox_route_state(db_path: str) -> dict[str, Any]:
    """Read route latch; any read failure is unavailable (fail-closed, never 0)."""
    state: dict[str, Any] = {
        "available": False,
        "route_active": None,
        "last_gate": None,
        "last_gate_at": None,
    }
    if not db_path or not Path(db_path).is_file():
        return state
    try:
        conn = sqlite3.connect(db_path, timeout=30)
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            row = conn.execute(
                "SELECT outbox_route_active, last_outbox_readiness_json, last_outbox_gate_at "
                "FROM scheduler_state WHERE job_name = 'crawl'"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        LOG.warning("读取 outbox 路线状态失败，按 fail-closed 处理")
        return state
    state["available"] = True
    state["route_active"] = 0
    if row is not None:
        state["route_active"] = int(row[0] or 0)
        try:
            parsed = json.loads(row[1]) if row[1] else None
            if isinstance(parsed, dict):
                state["last_gate"] = parsed
        except (TypeError, ValueError):
            state["last_gate"] = None
        state["last_gate_at"] = row[2]
    return state


def _persist_outbox_gate_state(
    db_path: str,
    *,
    ready: bool | None,
    reasons: list[str],
    checked_at: str,
    route_active: int | None,
    gate_disabled: bool = False,
    local: dict[str, Any] | None = None,
) -> bool:
    """Persist sanitized gate decision atomically; return True only after verify.

    route_active=None preserves the existing latch column (used when the route
    state could not be read). Any failure returns False so callers fail closed
    and never drain before the outbox route latch is durably committed.
    """
    if not db_path:
        return False
    conn = _connect_ledger(db_path)
    if conn is None:
        LOG.error("写入 outbox 门禁状态失败：调度状态数据库不可用")
        return False
    try:
        now_s = analysis_contract.format_utc()
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT outbox_route_active FROM scheduler_state WHERE job_name = 'crawl'"
        ).fetchone()
        existing_active = int(existing[0] or 0) if existing is not None else 0
        requested_active = 0 if route_active is None else int(route_active)
        # M5：路线锁存单调 0→1，任何调用方（即使持有旧读值 0 或传 None）
        # 都不得把已提交的 1 写回 0（stale-read 交错下防止双路/重复分析）。
        effective_active = 1 if (existing_active == 1 or requested_active == 1) else 0
        payload: dict[str, Any] = {
            "ready": ready,
            "checked_at": checked_at,
            "reasons": list(reasons),
            "route_active": effective_active,
            "gate_disabled": bool(gate_disabled),
        }
        if local:
            payload["local"] = {
                "pending_count": local.get("pending_count"),
                "oldest_pending_age_seconds": local.get("oldest_pending_age_seconds"),
                "recent_dead": local.get("recent_dead"),
            }
        conn.execute(
            "INSERT INTO scheduler_state (job_name, updated_at, outbox_route_active, "
            "last_outbox_readiness_json, last_outbox_gate_at) VALUES ('crawl', ?, ?, ?, ?) "
            "ON CONFLICT(job_name) DO UPDATE SET "
            "outbox_route_active = excluded.outbox_route_active, "
            "last_outbox_readiness_json = excluded.last_outbox_readiness_json, "
            "last_outbox_gate_at = excluded.last_outbox_gate_at, "
            "updated_at = excluded.updated_at",
            (
                now_s,
                effective_active,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                checked_at,
            ),
        )
        conn.commit()
        verify = conn.execute(
            "SELECT outbox_route_active, last_outbox_gate_at FROM scheduler_state "
            "WHERE job_name = 'crawl'"
        ).fetchone()
        if (
            verify is None
            or int(verify[0] or 0) != effective_active
            or str(verify[1] or "") != checked_at
        ):
            LOG.error("写入 outbox 门禁状态校验失败，按 fail-closed 处理")
            return False
        return True
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        LOG.exception("写入 outbox 门禁状态失败，按 fail-closed 处理")
        return False
    finally:
        conn.close()


def _post_crawl_analysis_route(
    args: argparse.Namespace, outcome: dict[str, Any] | None
) -> None:
    """Choose outbox drain vs legacy trigger after a successful crawl (WP2)."""
    db_path = str(getattr(args, "db", "") or "")
    outbox_enabled = bool(getattr(args, "outbox_drain", False))
    if not outbox_enabled:
        if _legacy_trigger_enabled(args) and _should_trigger_legacy_analysis(outcome):
            trigger_analysis(args.insight_url, args.insight_api_key, args.analyze_limit)
        return
    state = _read_outbox_route_state(db_path)
    if not state.get("available"):
        LOG.error(
            "outbox route state unavailable; fail-closed: skip drain and legacy trigger"
        )
        _persist_outbox_gate_state(
            db_path,
            ready=None,
            reasons=["route_state_unavailable"],
            checked_at=analysis_contract.format_utc(),
            route_active=None,
        )
        return
    route_active = int(state.get("route_active") or 0)
    if _outbox_gate_disabled(args):
        LOG.info(
            "outbox drain readiness gate disabled (escape hatch); route_active=%s", route_active
        )
        persisted = _persist_outbox_gate_state(
            db_path,
            ready=None,
            reasons=["gate_disabled"],
            checked_at=analysis_contract.format_utc(),
            route_active=None,
            gate_disabled=True,
        )
        if not persisted:
            LOG.warning("gate_disabled 状态写入失败；逃生口仍按旧行为执行 drain")
        _run_outbox_cycle(args)
        if _legacy_trigger_enabled(args) and _should_trigger_legacy_analysis(outcome):
            trigger_analysis(args.insight_url, args.insight_api_key, args.analyze_limit)
        return
    gate = check_outbox_readiness(args)
    if gate["ready"]:
        # 必须先确认 outbox_route_active=1 已提交落盘，之后才允许 drain；
        # 锁存写入失败按 fail-closed 处理：不 drain 也不回落旧触发（防双路）。
        latched = _persist_outbox_gate_state(
            db_path,
            ready=True,
            reasons=[],
            checked_at=gate["checked_at"],
            route_active=1,
            local=gate.get("local"),
        )
        if not latched:
            LOG.error(
                "outbox route latch write failed; fail-closed: skip drain and legacy trigger"
            )
            return
        LOG.info("outbox readiness gate ready; outbox route latched, draining")
        _run_outbox_cycle(args)
        if _legacy_trigger_enabled(args):
            LOG.info("dual_trigger_blocked: outbox route active; legacy trigger suppressed")
        return
    # not-ready 持久化不写回调用方先前读到的 route_active 旧值（M5：
    # 传 None 保留既有列，且写入函数自身保证锁存单调 0→1、永不 1→0）。
    persisted = _persist_outbox_gate_state(
        db_path,
        ready=False,
        reasons=gate["reasons"],
        checked_at=gate["checked_at"],
        route_active=None,
        local=gate.get("local"),
    )
    if not persisted:
        LOG.warning("outbox gate state write failed; continuing with fail-closed checks")
    if route_active:
        LOG.warning(
            "outbox route active but readiness gate not ready (%s); skip drain and legacy trigger",
            ",".join(gate["reasons"]),
        )
        return
    # 切换前（route_active=0）才允许保持旧触发路线；触发前再读一次路线锁存，
    # 防止并发/另一进程刚完成切换时出现 legacy + outbox drain 双路。
    latest = _read_outbox_route_state(db_path)
    if not latest.get("available") or int(latest.get("route_active") or 0) != 0:
        LOG.warning(
            "outbox route state changed/unavailable before legacy trigger; "
            "fail-closed: skip legacy trigger"
        )
        return
    if _legacy_trigger_enabled(args) and _should_trigger_legacy_analysis(outcome):
        LOG.info(
            "outbox readiness gate not ready (%s); keeping legacy trigger route",
            ",".join(gate["reasons"]),
        )
        trigger_analysis(args.insight_url, args.insight_api_key, args.analyze_limit)
    else:
        LOG.info(
            "outbox readiness gate not ready (%s); legacy trigger not enabled",
            ",".join(gate["reasons"]),
        )


def _periodic_outbox_drain(args: argparse.Namespace) -> None:
    """run_forever periodic drain gated by readiness; never triggers legacy."""
    if not getattr(args, "outbox_drain", False):
        return
    db_path = str(getattr(args, "db", "") or "")
    state = _read_outbox_route_state(db_path)
    if not state.get("available"):
        LOG.error(
            "periodic outbox drain: route state unavailable; fail-closed skip drain"
        )
        _persist_outbox_gate_state(
            db_path,
            ready=None,
            reasons=["route_state_unavailable"],
            checked_at=analysis_contract.format_utc(),
            route_active=None,
        )
        return
    route_active = int(state.get("route_active") or 0)
    if _outbox_gate_disabled(args):
        persisted = _persist_outbox_gate_state(
            db_path,
            ready=None,
            reasons=["gate_disabled"],
            checked_at=analysis_contract.format_utc(),
            route_active=None,
            gate_disabled=True,
        )
        if not persisted:
            LOG.warning("gate_disabled 状态写入失败；逃生口仍按旧行为执行周期 drain")
        _run_outbox_cycle(args)
        return
    gate = check_outbox_readiness(args)
    if gate["ready"]:
        latched = _persist_outbox_gate_state(
            db_path,
            ready=True,
            reasons=[],
            checked_at=gate["checked_at"],
            route_active=1,
            local=gate.get("local"),
        )
        if not latched:
            LOG.error(
                "periodic outbox drain: route latch write failed; fail-closed skip drain"
            )
            return
        if not route_active:
            LOG.info("outbox route activated by periodic readiness gate")
        _run_outbox_cycle(args)
        return
    # 周期路径同样传 None 保留既有锁存（防 stale-read 把 1 写回 0）。
    _persist_outbox_gate_state(
        db_path,
        ready=False,
        reasons=gate["reasons"],
        checked_at=gate["checked_at"],
        route_active=None,
        local=gate.get("local"),
    )
    LOG.warning(
        "periodic outbox drain skipped: readiness gate not ready (%s), route_active=%s",
        ",".join(gate["reasons"]),
        route_active,
    )


def execute_once(
    args: argparse.Namespace,
    stop: threading.Event | None = None,
    *,
    trigger: str = "manual",
    schedule_key: str | None = None,
    missed_slots: list[str] | None = None,
    run_id: str | None = None,
    now_dt: dt.datetime | None = None,
) -> int:
    lock = FileLock(
        Path(args.lock_file),
        metadata={"component": "scheduler", "trigger": trigger, "run_id": run_id or ""},
    )
    if not lock.acquire():
        LOG.warning("已有采集任务在运行，跳过本轮")
        current = now_dt or analysis_contract.utc_now()
        record_lock_conflict(
            str(getattr(args, "db", "")),
            current,
            trigger=trigger if trigger in ("schedule", "catch_up", "manual", "api_job", "test") else "manual",
            schedule_key=schedule_key,
            missed_slots=missed_slots,
            lock_retry_seconds=int(getattr(args, "lock_retry_seconds", DEFAULT_LOCK_RETRY_SECONDS)),
        )
        return 1
    try:
        if stop is not None and stop.is_set():
            return 1
        current = now_dt or analysis_contract.utc_now()
        actual_run_id = run_id or analysis_contract.new_id()
        ledger_ready = _prepare_scheduled_run(
            str(getattr(args, "db", "")),
            actual_run_id,
            trigger=trigger,
            schedule_key=schedule_key,
            missed_slots=missed_slots,
            now=analysis_contract.format_utc(current),
            planned_sources=0,
        )
        command = crawl_command(
            args,
            run_id=actual_run_id if ledger_ready else None,
            trigger=trigger if ledger_ready else None,
            schedule_key=schedule_key if ledger_ready else None,
        )
        LOG.info("开始抓取: %s", " ".join(command))
        try:
            proc = subprocess.Popen(command)
        except Exception:
            if ledger_ready:
                record_scheduled_failure(
                    str(args.db),
                    actual_run_id,
                    schedule_key=schedule_key,
                    exit_code=1,
                    now_dt=analysis_contract.utc_now(),
                    backoff_base=float(getattr(args, "scheduler_backoff_base", DEFAULT_SCHEDULER_BACKOFF_BASE)),
                    backoff_max=float(getattr(args, "scheduler_backoff_max", DEFAULT_SCHEDULER_BACKOFF_MAX)),
                )
            raise
        code = _wait_for_crawl(proc, stop)
        LOG.info("抓取结束，exit code=%s", code)
        finished_dt = analysis_contract.utc_now()
        if ledger_ready:
            if code == 0:
                if trigger in ("schedule", "catch_up"):
                    record_scheduled_success(str(args.db), actual_run_id, schedule_key, finished_dt)
                else:
                    record_scheduled_success(str(args.db), actual_run_id, None, finished_dt)
            else:
                interrupted = bool(stop is not None and stop.is_set())
                if trigger in ("schedule", "catch_up"):
                    record_scheduled_failure(
                        str(args.db),
                        actual_run_id,
                        schedule_key=schedule_key,
                        exit_code=int(code),
                        now_dt=finished_dt,
                        interrupted=interrupted,
                        backoff_base=float(getattr(args, "scheduler_backoff_base", DEFAULT_SCHEDULER_BACKOFF_BASE)),
                        backoff_max=float(getattr(args, "scheduler_backoff_max", DEFAULT_SCHEDULER_BACKOFF_MAX)),
                    )
                else:
                    record_scheduled_failure(
                        str(args.db),
                        actual_run_id,
                        schedule_key=None,
                        exit_code=int(code),
                        now_dt=finished_dt,
                        interrupted=interrupted,
                        update_scheduler_state=False,
                    )
        if code == 0:
            outcome = _crawl_run_outcome(str(args.db), actual_run_id)
            _post_crawl_analysis_route(args, outcome)
        return code
    finally:
        lock.release()


def _install_stop_handlers(stop: threading.Event) -> None:
    def _stop(_signum, _frame) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)


def run_forever(
    args: argparse.Namespace,
    *,
    now_fn: Any = None,
    stop_event: threading.Event | None = None,
) -> int:
    times = parse_times(args.times)
    timezone = ZoneInfo(args.timezone)
    stop = stop_event if stop_event is not None else threading.Event()
    if stop_event is None:
        _install_stop_handlers(stop)
    now_provider = now_fn or dt.datetime.now
    LOG.info("定时采集启动: times=%s timezone=%s", args.times, args.timezone)
    db_path = str(getattr(args, "db", ""))
    outbox_enabled = bool(getattr(args, "outbox_drain", False))
    drain_interval = max(1, int(getattr(args, "outbox_interval", DEFAULT_OUTBOX_INTERVAL) or 60))
    last_drain = 0.0
    memory_state: dict[str, Any] | None = None
    while not stop.is_set():
        now = now_provider(timezone)
        now_utc = now.astimezone(dt.timezone.utc)
        latest = latest_slot_at_or_before(now, times)
        latest_key = analysis_contract.format_utc(latest.astimezone(dt.timezone.utc))
        if memory_state is None:
            loaded = load_scheduler_state(db_path)
            if loaded is not None:
                memory_state = dict(loaded)
        state = memory_state
        if state is None:
            if (now - latest).total_seconds() <= 60:
                baseline = latest_slot_at_or_before(
                    latest - dt.timedelta(seconds=1), times
                )
            else:
                baseline = latest
            save_scheduler_baseline(
                db_path, analysis_contract.format_utc(baseline.astimezone(dt.timezone.utc))
            )
            loaded = load_scheduler_state(db_path)
            state = loaded or {
                "last_scheduled_for": analysis_contract.format_utc(
                    baseline.astimezone(dt.timezone.utc)
                ),
                "next_retry_at": None,
                "consecutive_failures": 0,
            }
            memory_state = dict(state)
        assert state is not None
        last_for = state.get("last_scheduled_for")
        last_dt = analysis_contract.parse_utc(last_for)
        latest_dt = analysis_contract.parse_utc(latest_key)
        retry_at = analysis_contract.parse_utc(state.get("next_retry_at"))
        if latest_dt is not None and (last_dt is None or latest_dt > last_dt):
            if retry_at is not None and retry_at > now_utc:
                wait_seconds = max(0.0, (retry_at - now_utc).total_seconds())
                if stop.wait(timeout=min(wait_seconds, 60)):
                    break
                continue
            missed = missed_slots_between(last_for, now, times, timezone)
            trigger = "catch_up"
            if len(missed) == 1:
                slot_dt = analysis_contract.parse_utc(missed[0])
                if slot_dt is not None and (now_utc - slot_dt).total_seconds() <= 60:
                    trigger = "schedule"
            code = execute_once(
                args,
                stop,
                trigger=trigger,
                schedule_key=latest_key,
                missed_slots=missed if len(missed) > 1 else None,
            )
            assert memory_state is not None
            if code == 0:
                memory_state["last_scheduled_for"] = latest_key
                memory_state["next_retry_at"] = None
                memory_state["consecutive_failures"] = 0
            else:
                persisted = load_scheduler_state(db_path)
                if persisted is not None and persisted.get("next_retry_at"):
                    memory_state["next_retry_at"] = persisted.get("next_retry_at")
                    memory_state["consecutive_failures"] = int(
                        persisted.get("consecutive_failures") or 0
                    )
                else:
                    failures = int(
                        memory_state.get("consecutive_failures") or 0
                    ) + 1
                    delay = analysis_contract.backoff_delay(
                        failures,
                        float(
                            getattr(
                                args,
                                "scheduler_backoff_base",
                                DEFAULT_SCHEDULER_BACKOFF_BASE,
                            )
                        ),
                        float(
                            getattr(
                                args,
                                "scheduler_backoff_max",
                                DEFAULT_SCHEDULER_BACKOFF_MAX,
                            )
                        ),
                        None,
                        0.2,
                    )
                    memory_state["consecutive_failures"] = failures
                    memory_state["next_retry_at"] = analysis_contract.format_utc(
                        now_utc + dt.timedelta(seconds=delay)
                    )
            continue
        if outbox_enabled and time.monotonic() - last_drain >= drain_interval:
            _periodic_outbox_drain(args)
            last_drain = time.monotonic()
        at = next_run_at(now, times)
        remaining = max(0.0, (at - now_provider(timezone)).total_seconds())
        slice_seconds = remaining
        if outbox_enabled:
            slice_seconds = min(slice_seconds, float(drain_interval))
        if slice_seconds <= 0:
            continue
        if stop.wait(timeout=min(slice_seconds, 60)):
            break
    LOG.info("定时采集已停止")
    return 0


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是整数") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是数字") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="news-crawler 定时采集调度器")
    parser.add_argument("--once", action="store_true", help="立即执行一次后退出，便于测试")
    parser.add_argument("--times", default=os.getenv("SCHEDULE_TIMES", DEFAULT_TIMES))
    parser.add_argument("--timezone", default=os.getenv("SCHEDULE_TIMEZONE", DEFAULT_TIMEZONE))
    parser.add_argument("--days", type=int, default=int(os.getenv("CRAWL_DAYS", DEFAULT_DAYS)))
    parser.add_argument("--config", default=os.getenv("CRAWL_CONFIG", "sources.local.json"))
    parser.add_argument("--db", default=os.getenv("CRAWL_DB", "/app/data/news.db"))
    parser.add_argument("--lock-file", default=os.getenv("CRAWL_LOCK_FILE", "/app/data/.crawl.lock"))
    parser.add_argument("--insight-url", default=os.getenv("INSIGHT_URL", ""))
    parser.add_argument("--insight-api-key", default=os.getenv("INSIGHT_API_KEY", ""))
    parser.add_argument("--analyze-limit", type=int, default=int(os.getenv("ANALYZE_LIMIT", "1000")))
    parser.add_argument(
        "--lock-retry-seconds",
        type=int,
        default=_env_int("SCHEDULER_LOCK_RETRY_SECONDS", DEFAULT_LOCK_RETRY_SECONDS),
    )
    parser.add_argument(
        "--scheduler-backoff-base",
        type=float,
        default=_env_float("SCHEDULER_BACKOFF_BASE_SECONDS", DEFAULT_SCHEDULER_BACKOFF_BASE),
    )
    parser.add_argument(
        "--scheduler-backoff-max",
        type=float,
        default=_env_float("SCHEDULER_BACKOFF_MAX_SECONDS", DEFAULT_SCHEDULER_BACKOFF_MAX),
    )
    parser.add_argument(
        "--outbox-drain",
        action="store_true",
        default=_env_bool("OUTBOX_DRAIN_ENABLED", False),
        help="采集后及等待期间投递 article_outbox 事件",
    )
    parser.add_argument(
        "--outbox-max-batches",
        type=int,
        default=_env_int("OUTBOX_DRAIN_MAX_BATCHES", 1),
    )
    parser.add_argument(
        "--outbox-interval",
        type=int,
        default=_env_int("OUTBOX_DRAIN_INTERVAL_SECONDS", DEFAULT_OUTBOX_INTERVAL),
    )
    legacy_default: bool | None = None
    if os.getenv("OUTBOX_LEGACY_TRIGGER", "").strip():
        legacy_default = _env_bool("OUTBOX_LEGACY_TRIGGER", True)
    parser.add_argument(
        "--legacy-trigger",
        action=argparse.BooleanOptionalAction,
        default=legacy_default,
    )
    parser.add_argument(
        "--outbox-readiness-gate",
        action=argparse.BooleanOptionalAction,
        default=_env_bool("OUTBOX_DRAIN_READINESS_GATE", True),
        help="outbox drain 前检查 insight readiness（默认开启，fail-closed）",
    )
    parser.add_argument(
        "--outbox-readiness-path",
        default=os.getenv("OUTBOX_READINESS_PATH", DEFAULT_READINESS_PATH),
    )
    parser.add_argument(
        "--outbox-readiness-timeout",
        type=float,
        default=_env_float("OUTBOX_READINESS_TIMEOUT_SECONDS", 5.0),
    )
    parser.add_argument(
        "--outbox-readiness-require-schema-v2",
        action=argparse.BooleanOptionalAction,
        default=_env_bool(
            "OUTBOX_READINESS_REQUIRE_SCHEMA_V2", _default_require_schema_v2()
        ),
    )
    parser.add_argument(
        "--outbox-readiness-max-pending-age",
        type=int,
        default=_env_int("OUTBOX_READINESS_MAX_PENDING_AGE_SECONDS", 1800),
    )
    parser.add_argument(
        "--outbox-readiness-max-pending-count",
        type=int,
        default=_env_int("OUTBOX_READINESS_MAX_PENDING_COUNT", 1000),
    )
    parser.add_argument(
        "--outbox-readiness-dead-window",
        type=int,
        default=_env_int("OUTBOX_READINESS_DEAD_WINDOW_SECONDS", 3600),
    )
    parser.add_argument(
        "--outbox-readiness-max-recent-dead",
        type=int,
        default=_env_int("OUTBOX_READINESS_MAX_RECENT_DEAD", 0),
    )
    return parser


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    args = build_parser().parse_args()
    parse_times(args.times)  # 启动即校验，配置错误直接退出
    if args.lock_retry_seconds < 1:
        raise ValueError("SCHEDULER_LOCK_RETRY_SECONDS 必须 >= 1")
    if args.scheduler_backoff_base <= 0 or args.scheduler_backoff_max < args.scheduler_backoff_base:
        raise ValueError("调度退避参数非法：需要 0 < base <= max")
    if args.outbox_interval < 1:
        raise ValueError("OUTBOX_DRAIN_INTERVAL_SECONDS 必须 >= 1")
    if args.outbox_max_batches < 1 or args.outbox_max_batches > 1000:
        raise ValueError("OUTBOX_DRAIN_MAX_BATCHES 必须在 1-1000 之间")
    if not args.outbox_readiness_path.startswith("/") or "?" in args.outbox_readiness_path:
        raise ValueError("OUTBOX_READINESS_PATH 必须是以 / 开头的路径且不能带查询串")
    if not 0.5 <= args.outbox_readiness_timeout <= 60:
        raise ValueError("OUTBOX_READINESS_TIMEOUT_SECONDS 必须在 0.5-60 秒之间")
    if not 0 <= args.outbox_readiness_max_pending_age <= 86400:
        raise ValueError("OUTBOX_READINESS_MAX_PENDING_AGE_SECONDS 必须在 0-86400 之间")
    if not 0 <= args.outbox_readiness_max_pending_count <= 1000000:
        raise ValueError("OUTBOX_READINESS_MAX_PENDING_COUNT 必须在 0-1000000 之间")
    if not 0 <= args.outbox_readiness_dead_window <= 86400:
        raise ValueError("OUTBOX_READINESS_DEAD_WINDOW_SECONDS 必须在 0-86400 之间")
    if not 0 <= args.outbox_readiness_max_recent_dead <= 100000:
        raise ValueError("OUTBOX_READINESS_MAX_RECENT_DEAD 必须在 0-100000 之间")
    if args.once:
        # --once 也要响应 SIGTERM：docker compose run 被中断时不能留下孤儿抓取进程。
        stop = threading.Event()
        _install_stop_handlers(stop)
        return execute_once(args, stop)
    return run_forever(args)


if __name__ == "__main__":
    raise SystemExit(main())
