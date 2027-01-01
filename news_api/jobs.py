"""Persistent asynchronous job manager backed by SQLite."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import analysis_contract
import article_archive
from news_api.db import connect
from news_api.settings import Settings
from news_api.tasks import execute_job
from news_api.timeutil import local_iso
from news_crawler import now_iso

LOG = logging.getLogger("news_api.jobs")

# 已完成作业保留 30 天，避免 crawl_jobs 无界增长；查询去重索引见 SCHEMA_SQL。
JOB_RETENTION_DAYS = 30
# 长期运行的 API 进程不能只在启动时清理一次，否则 crawl_jobs 会无界增长；
# 在 create() 路径上按时间间隔触发，最多每小时清理一次。
JOB_CLEANUP_INTERVAL_SECONDS = 3600


class JobQueueFull(RuntimeError):
    """Raised when the number of queued/running jobs reaches the configured cap."""


def _decode(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _row_to_job(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "type": row["type"],
        "status": row["status"],
        "request": _decode(row["payload"], {}),
        "result": _decode(row["result"], None),
        "error": row["error"] or None,
        "created_at": local_iso(row["created_at"]),
        "started_at": local_iso(row["started_at"]),
        "finished_at": local_iso(row["finished_at"]),
    }


class JobManager:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, settings.job_workers),
            thread_name_prefix="news-job",
        )
        self._lock = threading.Lock()
        self._futures: dict[str, Any] = {}
        self._closed = False
        self._last_cleanup = 0.0

    def _connect(self) -> sqlite3.Connection:
        return connect(self._settings.db_path, read_only=False)

    @contextlib.contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def _cleanup_finished(self) -> None:
        """Delete finished jobs older than the retention window."""
        cutoff = (
            dt.datetime.now().astimezone() - dt.timedelta(days=JOB_RETENTION_DAYS)
        ).strftime("%Y-%m-%d %H:%M:%S")
        with self._connection() as conn:
            removed = conn.execute(
                "DELETE FROM crawl_jobs WHERE status IN (?, ?) AND finished_at < ?",
                ("succeeded", "failed", cutoff),
            ).rowcount
            conn.commit()
        if removed:
            LOG.info("清理 %s 条超过 %s 天的已完成作业", removed, JOB_RETENTION_DAYS)
        # API-only 部署没有 crawler 的 cmd_run 入口，归档保留期也要在这里兑现：
        # 过期快照移入 archive_trash/ 并删除索引（不是硬删除）。失败只记日志，
        # 不影响作业队列清理。
        try:
            pruned = article_archive.prune_expired_archives(self._settings.db_path)
            if pruned.get("moved"):
                LOG.info("清理 %s 条超过保留期的原文归档", pruned["moved"])
        except Exception:  # noqa: BLE001 - 归档清理失败不能堵住新作业提交
            LOG.exception("清理过期原文归档失败，已跳过本次清理")

    def _maybe_cleanup(self) -> None:
        now = time.monotonic()
        with self._lock:
            if now - self._last_cleanup < JOB_CLEANUP_INTERVAL_SECONDS:
                return
            self._last_cleanup = now
        try:
            self._cleanup_finished()
        except Exception:  # noqa: BLE001 - 清理失败不能堵住新作业提交
            # 清理是维护动作：DELETE 遇到写锁等异常时，记录已提交的作业仍然
            # 必须 submit；同时把 last_cleanup 归零，下一次 create 会重试清理。
            with self._lock:
                self._last_cleanup = 0.0
            LOG.exception("清理过期作业失败，已跳过本次清理")

    def start(self) -> None:
        """Mark interrupted jobs and resume the queued ones."""
        with self._connection() as conn:
            conn.execute(
                "UPDATE crawl_jobs SET status = ?, error = ?, finished_at = ? "
                "WHERE status = ?",
                ("failed", "服务重启，任务已中断", now_iso(), "running"),
            )
            rows = conn.execute(
                "SELECT id FROM crawl_jobs WHERE status = ? ORDER BY created_at",
                ("queued",),
            ).fetchall()
            conn.commit()
        self._last_cleanup = time.monotonic()
        try:
            self._cleanup_finished()
        except Exception:  # noqa: BLE001 - 清理失败不能阻断 API 启动
            with self._lock:
                self._last_cleanup = 0.0
            LOG.exception("启动时清理过期作业失败，已跳过本次清理")
        for row in rows:
            self.submit(str(row["id"]))

    def create(self, job_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        job_id = uuid.uuid4().hex
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        with self._connection() as conn:
            analysis_contract.begin_immediate_with_retry(conn)
            existing = conn.execute(
                "SELECT id FROM crawl_jobs WHERE type = ? AND payload = ? "
                "AND status IN (?, ?) ORDER BY created_at LIMIT 1",
                (job_type, payload_json, "queued", "running"),
            ).fetchone()
            if existing is not None:
                conn.commit()
                existing_id = str(existing["id"])
                job = self.get(existing_id)
                if job is not None:
                    return job
            pending = int(
                conn.execute(
                    "SELECT COUNT(*) AS n FROM crawl_jobs WHERE status IN (?, ?)",
                    ("queued", "running"),
                ).fetchone()["n"]
            )
            if pending >= self._settings.max_pending_jobs:
                conn.rollback()
                raise JobQueueFull(
                    f"排队或运行中的任务已达上限 {self._settings.max_pending_jobs}，请稍后重试"
                )
            conn.execute(
                "INSERT INTO crawl_jobs (id, type, status, payload, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (job_id, job_type, "queued", payload_json, now_iso()),
            )
            conn.commit()
        self._maybe_cleanup()
        self.submit(job_id)
        job = self.get(job_id)
        if job is None:
            raise RuntimeError("任务创建后无法读取")
        return job

    def submit(self, job_id: str) -> None:
        with self._lock:
            if self._closed or job_id in self._futures:
                return
            future = self._executor.submit(self._run, job_id)
            self._futures[job_id] = future

        def _forget(_future: Any, jid: str = job_id) -> None:
            with self._lock:
                self._futures.pop(jid, None)

        future.add_done_callback(_forget)

    def _run(self, job_id: str) -> None:
        try:
            with self._connection() as conn:
                row = conn.execute("SELECT * FROM crawl_jobs WHERE id = ?", (job_id,)).fetchone()
                if row is None or row["status"] != "queued":
                    return
                claimed = conn.execute(
                    "UPDATE crawl_jobs SET status = ?, started_at = ? WHERE id = ? AND status = ?",
                    ("running", now_iso(), job_id, "queued"),
                ).rowcount
                conn.commit()
        except Exception as exc:  # 领取失败也要落 failed，否则行永久卡 queued
            LOG.exception("任务 %s 领取失败", job_id)
            try:
                message = analysis_contract.sanitize_log_text(
                    f"作业领取失败: {exc}", limit=2000
                )
                self._finish(job_id, "failed", error=message)
            except Exception:
                LOG.exception("任务 %s 的领取失败状态写入失败", job_id)
            return
        if not claimed:
            return

        payload = _decode(row["payload"], {})
        try:
            result = execute_job(row["type"], payload, self._settings, job_id=job_id)
        except BaseException as exc:  # noqa: BLE001 - 包括 KeyboardInterrupt，避免作业卡在 running
            LOG.exception("任务 %s 失败", job_id)
            try:
                error_text = analysis_contract.sanitize_log_text(
                    exc, limit=2000
                ) or exc.__class__.__name__
                self._finish(
                    job_id, "failed", error=error_text
                )
            except Exception:  # 收尾失败不应掩盖原始异常，重启后 start() 会兜底
                LOG.exception("任务 %s 的失败状态写入失败", job_id)
            if not isinstance(exc, Exception):
                raise
        else:
            try:
                self._finish(job_id, "succeeded", result=result)
            except Exception:
                LOG.exception("任务 %s 的结果写入失败", job_id)
                raise

    def _finish(
        self,
        job_id: str,
        status: str,
        *,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        with self._connection() as conn:
            conn.execute(
                "UPDATE crawl_jobs SET status = ?, result = ?, error = ?, finished_at = ? "
                "WHERE id = ? AND status IN ('queued', 'running')",
                (
                    status,
                    json.dumps(result, ensure_ascii=False) if result is not None else None,
                    error,
                    now_iso(),
                    job_id,
                ),
            )
            conn.commit()

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM crawl_jobs WHERE id = ?", (job_id,)).fetchone()
        return _row_to_job(row) if row is not None else None

    def list(
        self,
        *,
        status: str | None = None,
        job_type: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("status = ?")
            params.append(status)
        if job_type:
            where.append("type = ?")
            params.append(job_type)
        where_sql = (" WHERE " + " AND ".join(where)) if where else ""
        with self._connection() as conn:
            conn.execute("BEGIN")
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS n FROM crawl_jobs{where_sql}", params
                ).fetchone()["n"]
            )
            if offset >= total:
                # 超出总数的深分页直接返回空页：避免 (page-1)*page_size 溢出
                # SQLite INTEGER 绑定导致 OverflowError，与 db.query_articles 口径一致。
                rows = []
            else:
                rows = conn.execute(
                    f"SELECT * FROM crawl_jobs{where_sql} ORDER BY created_at DESC, id DESC "
                    "LIMIT ? OFFSET ?",
                    [*params, limit, offset],
                ).fetchall()
            conn.commit()
        return [_row_to_job(row) for row in rows], total

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)
