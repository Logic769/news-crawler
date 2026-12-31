#!/usr/bin/env python3
"""WP8 news 侧隔离基准：固定 seed 合成 5000 条，对比索引/COUNT 拆分前后。

只使用临时目录中的 SQLite 文件，不连接生产库/不读取真实数据；输出仅包含
聚合耗时、数据库大小、SQLite 版本与 EXPLAIN QUERY PLAN，不输出正文。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import platform
import random
import sqlite3
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import news_crawler  # noqa: E402
from news_api import db as news_db  # noqa: E402

DEFAULT_SEED = 20261230
DEFAULT_ROWS = 5000
NEW_INDEX_NAMES = (
    "idx_articles_status_deadline",
    "idx_articles_status_deadline_asc",
    "idx_articles_status_utc",
    "idx_articles_status_utc_legacy",
    "idx_articles_source_utc_status",
    "idx_articles_source_legacy_utc_status",
)
SOURCES = tuple(f"src-{i:02d}" for i in range(50))
TIMEZONES = (
    "Asia/Shanghai",
    "UTC",
    "Europe/London",
    "America/New_York",
    "Asia/Tokyo",
    "Australia/Sydney",
)
BASE_UTC = dt.datetime(2026, 6, 1, 0, 0, 0, tzinfo=dt.timezone.utc)
RANGE_FROM = "2026-03-01 00:00:00"
RANGE_TO = "2026-05-01 00:00:00"
WIDE_TO = "2026-08-01 00:00:00"
DEADLINE_FROM = "2026-04-01 00:00:00"
DEADLINE_TO = "2026-08-01 00:00:00"
KEYWORDS = ("人工智能", "申报", "补贴", "专精特新")

COLUMNS = (
    "article_id",
    "source",
    "url",
    "list_title",
    "title",
    "publish_time",
    "publish_time_utc",
    "publish_time_source",
    "publish_time_raw",
    "list_publish_time",
    "title_source",
    "deadline",
    "deadline_raw",
    "project_status",
    "timezone",
    "author",
    "content",
    "content_length",
    "content_hash",
    "status",
    "error",
    "first_seen_at",
    "updated_at",
)

LIST_COLUMNS = (
    "article_id, source, url, list_title, title, publish_time, publish_time_utc, timezone, "
    "publish_time_source, publish_time_raw, list_publish_time, title_source, "
    "deadline, deadline_raw, project_status, "
    "author, COALESCE(content_length, length(content)) AS content_length, "
    "content_hash, analysis_hash, analysis_hash_version, last_run_id, "
    "(SELECT MAX(seq) FROM article_outbox o WHERE o.article_id = articles.article_id) "
    "AS latest_outbox_seq, "
    "images, status, error, first_seen_at, updated_at"
)

DEADLINE_ORDER_DESC = (
    "NULLIF(deadline, '') IS NULL, deadline DESC, source ASC, url ASC"
)
DEADLINE_ORDER_ASC = (
    "NULLIF(deadline, '') IS NULL, deadline ASC, source ASC, url ASC"
)


def _assert_isolated_path(path: Path) -> None:
    resolved = path.resolve()
    forbidden = (
        (REPO_ROOT / "data").resolve(),
        (REPO_ROOT / "data_live").resolve(),
        (REPO_ROOT / "backups").resolve(),
        Path("E:/news-insight").resolve(),
        Path("E:/newsdocker").resolve(),
    )
    for root in forbidden:
        if resolved == root or root in resolved.parents:
            raise RuntimeError(f"refusing to write isolated benchmark under {root}")


def _make_content(rng: random.Random, index: int, title: str) -> str:
    parts = [f"合成正文第{index}篇。"]
    if rng.random() < 0.02:
        parts.append("人工智能")
    if rng.random() < 0.20:
        parts.append("申报")
    if rng.random() < 0.15:
        parts.append("补贴")
    if rng.random() < 0.03:
        parts.append("专精特新")
    repeat = rng.randrange(2, 9)
    parts.extend([f"这是用于性能基准的确定性合成段落{index}。" for _ in range(repeat)])
    return "".join(parts)


def generate_rows(seed: int, count: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    rows: list[dict[str, Any]] = []
    for i in range(count):
        source = SOURCES[rng.randrange(len(SOURCES))]
        tz_name = TIMEZONES[rng.randrange(len(TIMEZONES))]
        utc_dt = BASE_UTC - dt.timedelta(seconds=rng.randrange(180 * 86400))
        publish_time = utc_dt.astimezone(ZoneInfo(tz_name)).strftime("%Y-%m-%d %H:%M:%S")
        publish_time_utc = utc_dt.strftime("%Y-%m-%d %H:%M:%S")
        updated_utc = utc_dt + dt.timedelta(hours=rng.randrange(0, 48))
        updated_at = updated_utc.strftime("%Y-%m-%d %H:%M:%S")
        r = rng.random()
        if r < 0.9042:
            status = "ok"
        elif r < 0.9508:
            status = "old"
        else:
            status = "no_content"
        title = f"合成标题 {i}"
        if rng.random() < 0.02:
            title += " 人工智能"
        if rng.random() < 0.20:
            title += " 申报"
        content = _make_content(rng, i, title)
        if rng.random() < 0.35:
            deadline_dt = BASE_UTC + dt.timedelta(days=rng.randrange(-30, 180))
            deadline: str | None = deadline_dt.strftime("%Y-%m-%d %H:%M:%S")
        elif rng.random() < 0.5:
            deadline = ""
        else:
            deadline = None
        url = f"https://bench.invalid/{source}/{i}"
        rows.append(
            {
                "article_id": news_crawler.article_id_for(source, url),
                "source": source,
                "url": url,
                "list_title": title,
                "title": title,
                "publish_time": publish_time,
                "publish_time_utc": publish_time_utc,
                "publish_time_source": "detail",
                "publish_time_raw": publish_time,
                "list_publish_time": publish_time,
                "title_source": "gne_default",
                "deadline": deadline,
                "deadline_raw": deadline or "",
                "project_status": "",
                "timezone": tz_name,
                "author": f"合成作者摘要{i % 97}",
                "content": content,
                "content_length": len(content),
                "content_hash": None,
                "status": status,
                "error": "",
                "first_seen_at": updated_at,
                "updated_at": updated_at,
            }
        )
    return rows


def _digest_rows(rows: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for row in rows:
        payload = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest.update(payload.encode("utf-8"))
    return digest.hexdigest()


INSERT_SQL = (
    "INSERT INTO articles ("
    + ", ".join(COLUMNS)
    + ") VALUES ("
    + ", ".join("?" for _ in COLUMNS)
    + ")"
)


def _seed_database(db_path: Path, rows: list[dict[str, Any]]) -> None:
    conn = news_crawler.init_db(str(db_path))
    try:
        for name in NEW_INDEX_NAMES:
            conn.execute(f"DROP INDEX IF EXISTS {name}")
        conn.executemany(
            INSERT_SQL,
            [tuple(row[name] for name in COLUMNS) for row in rows],
        )
        conn.commit()
    finally:
        conn.close()


def _copy_database(source_path: Path, target_path: Path) -> None:
    source = sqlite3.connect(source_path)
    target = sqlite3.connect(target_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def _db_size_bytes(db_path: Path) -> int:
    conn = sqlite3.connect(db_path)
    try:
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        return page_count * page_size
    finally:
        conn.close()


def _baseline_query_articles(
    db_path: str,
    *,
    status: str | None = "ok",
    source: str | None = None,
    published_from: str | None = None,
    published_to: str | None = None,
    deadline_from: str | None = None,
    deadline_to: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
    order: str = "published_desc",
    default_tz: str = "Asia/Shanghai",
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    page = max(1, int(page))
    page_size = max(1, int(page_size))
    where: list[str] = []
    params: list[Any] = []
    if status and status != "all":
        where.append("status = ?")
        params.append(status)
    if source:
        where.append("source = ?")
        params.append(source)
    if published_from:
        where.append(
            "(publish_time_utc >= ? "
            "OR (COALESCE(publish_time_utc, '') = '' AND publish_time >= ?))"
        )
        params.extend(
            [news_db._wall_bound_to_utc(published_from, default_tz), published_from]
        )
    if published_to:
        where.append(
            "(publish_time_utc <= ? "
            "OR (COALESCE(publish_time_utc, '') = '' AND publish_time <= ?))"
        )
        params.extend(
            [news_db._wall_bound_to_utc(published_to, default_tz), published_to]
        )
    if deadline_from:
        where.append("deadline <> '' AND deadline >= ?")
        params.append(deadline_from)
    if deadline_to:
        where.append("deadline <> '' AND deadline <= ?")
        params.append(deadline_to)
    if q:
        where.append(
            "(title LIKE ? ESCAPE '!' OR content LIKE ? ESCAPE '!' "
            "OR list_title LIKE ? ESCAPE '!')"
        )
        needle = news_db._like_needle(q)
        params.extend([needle, needle, needle])
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    order_sql = {
        "published_desc": "publish_time DESC, source ASC, url ASC",
        "published_asc": "publish_time ASC, source ASC, url ASC",
        "updated_desc": "updated_at DESC, source ASC, url ASC",
        "deadline_desc": DEADLINE_ORDER_DESC,
        "deadline_asc": DEADLINE_ORDER_ASC,
    }.get(order, "publish_time DESC, source ASC, url ASC")
    with news_db.read_connection(db_path) as conn:
        conn.execute("BEGIN")
        total = int(
            conn.execute(
                f"SELECT COUNT(*) AS n FROM articles{where_sql}", params
            ).fetchone()["n"]
        )
        offset = (page - 1) * page_size
        if offset >= total:
            rows: list[sqlite3.Row] = []
        else:
            rows = conn.execute(
                f"SELECT {LIST_COLUMNS} FROM articles{where_sql} "
                f"ORDER BY {order_sql} LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()
        conn.commit()
    data = [
        news_db.row_to_article(row, timezones={}, default_tz=default_tz, include_content=False)
        for row in rows
    ]
    total_pages = (total + page_size - 1) // page_size if total else 0
    meta = {
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
        "has_next": page * page_size < total,
    }
    return data, meta


def _optimized_query_articles(
    db_path: str, *, default_tz: str = "Asia/Shanghai", **kwargs: Any
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    return news_db.query_articles(
        db_path,
        include_content=False,
        timezones={},
        default_tz=default_tz,
        **kwargs,
    )


def _baseline_time_count(db_path: str, *, default_tz: str = "Asia/Shanghai") -> int:
    from_utc = news_db._wall_bound_to_utc(RANGE_FROM, default_tz)
    to_utc = news_db._wall_bound_to_utc(RANGE_TO, default_tz)
    sql = (
        "SELECT COUNT(*) AS n FROM articles WHERE status = ? "
        "AND (publish_time_utc >= ? OR (COALESCE(publish_time_utc, '') = '' "
        "AND publish_time >= ?)) AND (publish_time_utc <= ? OR "
        "(COALESCE(publish_time_utc, '') = '' AND publish_time <= ?))"
    )
    with news_db.read_connection(db_path) as conn:
        return int(
            conn.execute(
                sql, ("ok", from_utc, RANGE_FROM, to_utc, RANGE_TO)
            ).fetchone()["n"]
        )


def _optimized_time_count(db_path: str, *, default_tz: str = "Asia/Shanghai") -> int:
    from_utc = news_db._wall_bound_to_utc(RANGE_FROM, default_tz)
    to_utc = news_db._wall_bound_to_utc(RANGE_TO, default_tz)
    modern_sql = (
        "SELECT COUNT(*) AS n FROM articles WHERE status = ? "
        "AND publish_time_utc IS NOT NULL "
        "AND publish_time_utc >= ? AND publish_time_utc <= ?"
    )
    hist_sql = (
        "SELECT COUNT(*) AS n FROM articles WHERE status = ? "
        "AND (COALESCE(publish_time_utc, '') = '' AND publish_time >= ? "
        "AND (publish_time_utc = '' OR publish_time <= ?))"
    )
    with news_db.read_connection(db_path) as conn:
        modern = int(
            conn.execute(modern_sql, ("ok", from_utc, to_utc)).fetchone()["n"]
        )
        historical = int(
            conn.execute(hist_sql, ("ok", RANGE_FROM, RANGE_TO)).fetchone()["n"]
        )
    return modern + historical


def _result_digest(data: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for row in data:
        fields = (
            str(row.get("id")),
            str(row.get("source")),
            str(row.get("url")),
            str(row.get("published_at_utc")),
            str(row.get("updated_at")),
            str(row.get("deadline")),
        )
        digest.update("\x1f".join(fields).encode("utf-8"))
    return digest.hexdigest()


def _measure(fn: Callable[[], Any], *, warmup: int, iterations: int) -> dict[str, Any]:
    for _ in range(warmup):
        fn()
    samples: list[float] = []
    for _ in range(iterations):
        start = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - start) / 1_000_000)
    ordered = sorted(samples)
    p95_index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return {
        "iterations": iterations,
        "warmup": warmup,
        "median_ms": round(statistics.median(samples), 4),
        "p95_ms": round(ordered[p95_index], 4),
        "mean_ms": round(statistics.fmean(samples), 4),
        "min_ms": round(ordered[0], 4),
        "max_ms": round(ordered[-1], 4),
    }


def _plan(db_path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[str]:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
        return [str(row[3]) for row in rows]
    finally:
        conn.close()


def _measure_batch_writes(
    db_path: Path, *, rounds: int, warmup: int, default_tz: str = "UTC"
) -> dict[str, Any]:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA busy_timeout=30000")
    samples: list[float] = []
    try:
        for round_index in range(warmup + rounds):
            start = time.perf_counter_ns()
            conn.execute("BEGIN IMMEDIATE")
            try:
                for item in range(10):
                    index = round_index * 10 + item
                    news_crawler.save_article(
                        conn,
                        f"write-src-{index % 5}",
                        f"https://bench.invalid/write/{index}",
                        title=f"合成写入标题 {index}",
                        publish_time="2026-05-31 12:00:00",
                        timezone=default_tz,
                        content=f"合成写入正文内容 {index}。" * 8,
                        status="ok",
                        emit_outbox=False,
                        commit=False,
                        namespace="news",
                    )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            elapsed = (time.perf_counter_ns() - start) / 1_000_000
            if round_index >= warmup:
                samples.append(elapsed)
    finally:
        conn.close()
    ordered = sorted(samples)
    p95_index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return {
        "rows_per_batch": 10,
        "rounds": rounds,
        "warmup": warmup,
        "median_ms": round(statistics.median(samples), 4),
        "p95_ms": round(ordered[p95_index], 4),
        "mean_ms": round(statistics.fmean(samples), 4),
        "min_ms": round(ordered[0], 4),
        "max_ms": round(ordered[-1], 4),
    }


def _collect_query_plans(
    baseline_db: Path,
    optimized_db: Path,
    *,
    article_id: str,
    source: str,
) -> dict[str, Any]:
    q_needle = news_db._like_needle("人工智能")
    q_declare = news_db._like_needle("申报")
    time_sql = (
        "SELECT COUNT(*) AS n FROM articles WHERE status = ? "
        "AND (publish_time_utc >= ? OR (COALESCE(publish_time_utc, '') = '' "
        "AND publish_time >= ?)) AND (publish_time_utc <= ? OR "
        "(COALESCE(publish_time_utc, '') = '' AND publish_time <= ?))"
    )
    plans: dict[str, Any] = {}
    common_queries: dict[str, tuple[str, tuple[Any, ...]]] = {
        "list_default_count": (
            "SELECT COUNT(*) AS n FROM articles WHERE status = ?",
            ("ok",),
        ),
        "list_default_page": (
            f"SELECT {LIST_COLUMNS} FROM articles WHERE status = ? "
            "ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", 20, 0),
        ),
        "page10_page": (
            f"SELECT {LIST_COLUMNS} FROM articles WHERE status = ? "
            "ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", 20, 180),
        ),
        "detail": (
            "SELECT article_id FROM articles WHERE article_id = ?",
            (article_id,),
        ),
        "source_filter_page": (
            f"SELECT {LIST_COLUMNS} FROM articles WHERE status = ? AND source = ? "
            "ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", source, 20, 0),
        ),
        "updated_desc_page": (
            f"SELECT {LIST_COLUMNS} FROM articles WHERE status = ? "
            "ORDER BY updated_at DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", 20, 0),
        ),
        "deadline_desc_page": (
            f"SELECT {LIST_COLUMNS} FROM articles WHERE status = ? "
            f"ORDER BY {DEADLINE_ORDER_DESC} LIMIT ? OFFSET ?",
            ("ok", 20, 0),
        ),
        "deadline_asc_page": (
            f"SELECT {LIST_COLUMNS} FROM articles WHERE status = ? "
            f"ORDER BY {DEADLINE_ORDER_ASC} LIMIT ? OFFSET ?",
            ("ok", 20, 0),
        ),
        "deadline_filter_page": (
            f"SELECT {LIST_COLUMNS} FROM articles WHERE status = ? "
            "AND deadline <> '' AND deadline >= ? AND deadline <> '' AND deadline <= ? "
            f"ORDER BY {DEADLINE_ORDER_DESC} LIMIT ? OFFSET ?",
            ("ok", DEADLINE_FROM, DEADLINE_TO, 20, 0),
        ),
        "keyword_q_count": (
            "SELECT COUNT(*) AS n FROM articles WHERE status = ? AND (title LIKE ? "
            "ESCAPE '!' OR content LIKE ? ESCAPE '!' OR list_title LIKE ? ESCAPE '!')",
            ("ok", q_needle, q_needle, q_needle),
        ),
        "keyword_q_page": (
            f"SELECT {LIST_COLUMNS} FROM articles WHERE status = ? AND (title LIKE ? "
            "ESCAPE '!' OR content LIKE ? ESCAPE '!' OR list_title LIKE ? ESCAPE '!') "
            "ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", q_needle, q_needle, q_needle, 20, 0),
        ),
        "time_range_old_or_count": (
            time_sql,
            (
                "ok",
                news_db._wall_bound_to_utc(RANGE_FROM, "Asia/Shanghai"),
                RANGE_FROM,
                news_db._wall_bound_to_utc(RANGE_TO, "Asia/Shanghai"),
                RANGE_TO,
            ),
        ),
        "time_range_page": (
            f"SELECT {LIST_COLUMNS} FROM articles WHERE status = ? "
            "AND (publish_time_utc >= ? OR (COALESCE(publish_time_utc, '') = '' "
            "AND publish_time >= ?)) AND (publish_time_utc <= ? OR "
            "(COALESCE(publish_time_utc, '') = '' AND publish_time <= ?)) "
            "ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            (
                "ok",
                news_db._wall_bound_to_utc(RANGE_FROM, "Asia/Shanghai"),
                RANGE_FROM,
                news_db._wall_bound_to_utc(RANGE_TO, "Asia/Shanghai"),
                RANGE_TO,
                20,
                0,
            ),
        ),
        "source_time_modern_count": (
            "SELECT COUNT(*) AS n FROM articles WHERE status = ? AND source = ? "
            "AND publish_time_utc IS NOT NULL "
            "AND publish_time_utc >= ? AND publish_time_utc <= ?",
            (
                "ok",
                source,
                news_db._wall_bound_to_utc(RANGE_FROM, "Asia/Shanghai"),
                news_db._wall_bound_to_utc(WIDE_TO, "Asia/Shanghai"),
            ),
        ),
        "source_time_historical_count": (
            "SELECT COUNT(*) AS n FROM articles WHERE status = ? AND source = ? "
            "AND (COALESCE(publish_time_utc, '') = '' AND publish_time >= ? "
            "AND (publish_time_utc = '' OR publish_time <= ?))",
            ("ok", source, RANGE_FROM, WIDE_TO),
        ),
        "source_time_page": (
            f"SELECT {LIST_COLUMNS} FROM articles WHERE status = ? AND source = ? "
            "AND (publish_time_utc >= ? OR (COALESCE(publish_time_utc, '') = '' "
            "AND publish_time >= ?)) AND (publish_time_utc <= ? OR "
            "(COALESCE(publish_time_utc, '') = '' AND publish_time <= ?)) "
            "ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            (
                "ok",
                source,
                news_db._wall_bound_to_utc(RANGE_FROM, "Asia/Shanghai"),
                RANGE_FROM,
                news_db._wall_bound_to_utc(WIDE_TO, "Asia/Shanghai"),
                WIDE_TO,
                20,
                0,
            ),
        ),
        "source_q_time_modern_count": (
            "SELECT COUNT(*) AS n FROM articles WHERE status = ? AND source = ? "
            "AND publish_time_utc IS NOT NULL "
            "AND publish_time_utc >= ? AND publish_time_utc <= ? "
            "AND (title LIKE ? ESCAPE '!' OR content LIKE ? ESCAPE '!' "
            "OR list_title LIKE ? ESCAPE '!')",
            (
                "ok",
                source,
                news_db._wall_bound_to_utc(RANGE_FROM, "Asia/Shanghai"),
                news_db._wall_bound_to_utc(WIDE_TO, "Asia/Shanghai"),
                q_declare,
                q_declare,
                q_declare,
            ),
        ),
    }
    for name, (sql, params) in common_queries.items():
        plans[name] = {
            "baseline": _plan(baseline_db, sql, params),
            "optimized": _plan(optimized_db, sql, params),
        }
    forced_plans: dict[str, tuple[str, tuple[Any, ...]]] = {
        "q_time_count": (
            "SELECT COUNT(*) AS n FROM articles INDEXED BY idx_articles_status "
            "WHERE status = ? "
            "AND (publish_time_utc >= ? OR (COALESCE(publish_time_utc, '') = '' "
            "AND publish_time >= ?)) AND (publish_time_utc <= ? OR "
            "(COALESCE(publish_time_utc, '') = '' AND publish_time <= ?)) "
            "AND (title LIKE ? ESCAPE '!' OR content LIKE ? ESCAPE '!' "
            "OR list_title LIKE ? ESCAPE '!')",
            (
                "ok",
                news_db._wall_bound_to_utc(RANGE_FROM, "Asia/Shanghai"),
                RANGE_FROM,
                news_db._wall_bound_to_utc(WIDE_TO, "Asia/Shanghai"),
                WIDE_TO,
                q_needle,
                q_needle,
                q_needle,
            ),
        ),
        "deadline_time_count": (
            "SELECT COUNT(*) AS n FROM articles INDEXED BY idx_articles_status "
            "WHERE status = ? "
            "AND (publish_time_utc >= ? OR (COALESCE(publish_time_utc, '') = '' "
            "AND publish_time >= ?)) AND (publish_time_utc <= ? OR "
            "(COALESCE(publish_time_utc, '') = '' AND publish_time <= ?)) "
            "AND deadline <> '' AND deadline >= ? AND deadline <> '' "
            "AND deadline <= ?",
            (
                "ok",
                news_db._wall_bound_to_utc(RANGE_FROM, "Asia/Shanghai"),
                RANGE_FROM,
                news_db._wall_bound_to_utc(RANGE_TO, "Asia/Shanghai"),
                RANGE_TO,
                DEADLINE_FROM,
                DEADLINE_TO,
            ),
        ),
    }
    for name, (sql, params) in forced_plans.items():
        plans[name] = {"optimized": _plan(optimized_db, sql, params)}
    modern_sql = (
        "SELECT COUNT(*) AS n FROM articles WHERE status = ? "
        "AND publish_time_utc IS NOT NULL "
        "AND publish_time_utc >= ? AND publish_time_utc <= ?"
    )
    hist_sql = (
        "SELECT COUNT(*) AS n FROM articles WHERE status = ? "
        "AND (COALESCE(publish_time_utc, '') = '' AND publish_time >= ? "
        "AND (publish_time_utc = '' OR publish_time <= ?))"
    )
    plans["time_range_modern_count"] = {
        "optimized": _plan(
            optimized_db,
            modern_sql,
            (
                "ok",
                news_db._wall_bound_to_utc(RANGE_FROM, "Asia/Shanghai"),
                news_db._wall_bound_to_utc(RANGE_TO, "Asia/Shanghai"),
            ),
        )
    }
    plans["time_range_historical_count"] = {
        "optimized": _plan(
            optimized_db,
            hist_sql,
            ("ok", RANGE_FROM, RANGE_TO),
        )
    }
    return plans


def run_benchmark(
    *, seed: int, rows_count: int, iterations: int, warmup: int, write_rounds: int
) -> dict[str, Any]:
    if rows_count < 5000:
        raise ValueError("rows must be >= 5000 for the WP8 benchmark")
    with tempfile.TemporaryDirectory(prefix="wp8-news-bench-") as tmp:
        tmp_path = Path(tmp)
        _assert_isolated_path(tmp_path)
        baseline_db = tmp_path / "baseline.db"
        optimized_db = tmp_path / "optimized.db"
        rows = generate_rows(seed, rows_count)
        dataset_digest = _digest_rows(rows)
        _seed_database(baseline_db, rows)
        _copy_database(baseline_db, optimized_db)
        optimized = sqlite3.connect(optimized_db)
        index_build_ms: dict[str, float] = {}
        try:
            optimized.execute("PRAGMA journal_mode=WAL")
            new_statements = [
                statement
                for statement in news_crawler._PERFORMANCE_INDEX_SQL
                if any(name in statement for name in NEW_INDEX_NAMES)
            ]
            if len(new_statements) != len(NEW_INDEX_NAMES):
                raise RuntimeError("WP8 index statements missing from schema")
            start = time.perf_counter_ns()
            for statement in new_statements:
                index_name = statement.split("INDEX IF NOT EXISTS ")[1].split(" ")[0]
                index_start = time.perf_counter_ns()
                optimized.execute(statement)
                index_build_ms[index_name] = round(
                    (time.perf_counter_ns() - index_start) / 1_000_000, 4
                )
            optimized.commit()
            index_build_ms["total"] = round(
                (time.perf_counter_ns() - start) / 1_000_000, 4
            )
        finally:
            optimized.close()
        baseline = sqlite3.connect(baseline_db)
        try:
            baseline.execute("PRAGMA journal_mode=WAL")
            baseline.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            baseline.close()
        optimized_check = sqlite3.connect(optimized_db)
        try:
            optimized_check.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            optimized_journal = optimized_check.execute("PRAGMA journal_mode").fetchone()[0]
            optimized_check.execute(
                f"PRAGMA busy_timeout={news_crawler.DB_BUSY_TIMEOUT_MS}"
            )
            busy_timeout = optimized_check.execute("PRAGMA busy_timeout").fetchone()[0]
        finally:
            optimized_check.close()
        db_sizes = {
            "baseline_bytes": _db_size_bytes(baseline_db),
            "optimized_bytes": _db_size_bytes(optimized_db),
        }
        status_counts: dict[str, int] = {}
        for row in rows:
            status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1
        source_name = SOURCES[7]
        detail_id = str(rows[0]["article_id"])
        scenario_specs: list[tuple[str, dict[str, Any]]] = [
            (
                "list_default",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": None,
                    "published_to": None,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "list_page10",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": None,
                    "published_to": None,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 10,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "filter_source_published",
                {
                    "status": "ok",
                    "source": source_name,
                    "published_from": None,
                    "published_to": None,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "sort_updated_desc",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": None,
                    "published_to": None,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "updated_desc",
                },
            ),
            (
                "sort_deadline_desc",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": None,
                    "published_to": None,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "deadline_desc",
                },
            ),
            (
                "sort_deadline_asc",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": None,
                    "published_to": None,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "deadline_asc",
                },
            ),
            (
                "filter_deadline_range_desc",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": None,
                    "published_to": None,
                    "deadline_from": DEADLINE_FROM,
                    "deadline_to": DEADLINE_TO,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "deadline_desc",
                },
            ),
            (
                "keyword_q_ai",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": None,
                    "published_to": None,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": "人工智能",
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "keyword_q_2char",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": None,
                    "published_to": None,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": "申报",
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "time_range_filter_page",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": RANGE_FROM,
                    "published_to": RANGE_TO,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "source_time_wide",
                {
                    "status": "ok",
                    "source": source_name,
                    "published_from": RANGE_FROM,
                    "published_to": WIDE_TO,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "source_time_narrow",
                {
                    "status": "ok",
                    "source": source_name,
                    "published_from": "2026-05-01 00:00:00",
                    "published_to": "2026-05-05 00:00:00",
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "source_published_from_only",
                {
                    "status": "ok",
                    "source": source_name,
                    "published_from": RANGE_FROM,
                    "published_to": None,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "source_published_to_only",
                {
                    "status": "ok",
                    "source": source_name,
                    "published_from": None,
                    "published_to": "2026-05-01 00:00:00",
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "source_no_time",
                {
                    "status": "ok",
                    "source": source_name,
                    "published_from": None,
                    "published_to": None,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "source_q_time",
                {
                    "status": "ok",
                    "source": source_name,
                    "published_from": RANGE_FROM,
                    "published_to": WIDE_TO,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": "申报",
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "q_time",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": RANGE_FROM,
                    "published_to": WIDE_TO,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": "人工智能",
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "q_time_status_none",
                {
                    "status": None,
                    "source": None,
                    "published_from": RANGE_FROM,
                    "published_to": WIDE_TO,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": "人工智能",
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "deadline_time",
                {
                    "status": "ok",
                    "source": None,
                    "published_from": RANGE_FROM,
                    "published_to": RANGE_TO,
                    "deadline_from": DEADLINE_FROM,
                    "deadline_to": DEADLINE_TO,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "status_all_time",
                {
                    "status": "all",
                    "source": None,
                    "published_from": RANGE_FROM,
                    "published_to": RANGE_TO,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "status_none_time",
                {
                    "status": None,
                    "source": None,
                    "published_from": RANGE_FROM,
                    "published_to": RANGE_TO,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
            (
                "source_status_all_time",
                {
                    "status": "all",
                    "source": source_name,
                    "published_from": RANGE_FROM,
                    "published_to": WIDE_TO,
                    "deadline_from": None,
                    "deadline_to": None,
                    "q": None,
                    "page": 1,
                    "page_size": 20,
                    "order": "published_desc",
                },
            ),
        ]
        scenarios: dict[str, Any] = {}
        correctness: dict[str, Any] = {}
        for name, params in scenario_specs:
            before_data, before_meta = _baseline_query_articles(str(baseline_db), **params)
            after_data, after_meta = _optimized_query_articles(str(optimized_db), **params)
            if before_meta["total"] != after_meta["total"]:
                raise RuntimeError(f"total mismatch in {name}")
            if _result_digest(before_data) != _result_digest(after_data):
                raise RuntimeError(f"ordered result mismatch in {name}")
            correctness[name] = {
                "total": after_meta["total"],
                "ordered_digest_equal": True,
            }
            before_metrics = _measure(
                lambda p=params: _baseline_query_articles(str(baseline_db), **p),
                warmup=warmup,
                iterations=iterations,
            )
            after_metrics = _measure(
                lambda p=params: _optimized_query_articles(str(optimized_db), **p),
                warmup=warmup,
                iterations=iterations,
            )
            scenarios[name] = {"baseline": before_metrics, "optimized": after_metrics}
        detail_before = news_db.get_article(
            str(baseline_db), detail_id, timezones={}, default_tz="Asia/Shanghai"
        )
        detail_after = news_db.get_article(
            str(optimized_db), detail_id, timezones={}, default_tz="Asia/Shanghai"
        )
        if detail_before is None or detail_after is None:
            raise RuntimeError("detail row missing")
        correctness["detail"] = {"found": True, "id_equal": detail_before["id"] == detail_after["id"]}
        scenarios["detail"] = {
            "baseline": _measure(
                lambda: news_db.get_article(
                    str(baseline_db), detail_id, timezones={}, default_tz="Asia/Shanghai"
                ),
                warmup=warmup,
                iterations=iterations,
            ),
            "optimized": _measure(
                lambda: news_db.get_article(
                    str(optimized_db), detail_id, timezones={}, default_tz="Asia/Shanghai"
                ),
                warmup=warmup,
                iterations=iterations,
            ),
        }
        before_count = _baseline_time_count(str(baseline_db))
        after_count = _optimized_time_count(str(optimized_db))
        query_total = _optimized_query_articles(
            str(optimized_db),
            status="ok",
            source=None,
            published_from=RANGE_FROM,
            published_to=RANGE_TO,
            deadline_from=None,
            deadline_to=None,
            q=None,
            page=1,
            page_size=20,
            order="published_desc",
        )[1]["total"]
        if not (before_count == after_count == query_total):
            raise RuntimeError("time range count mismatch")
        correctness["time_range_count"] = {
            "baseline": before_count,
            "optimized": after_count,
            "query_total": query_total,
            "equal": True,
        }
        scenarios["time_range_count_only"] = {
            "baseline": _measure(
                lambda: _baseline_time_count(str(baseline_db)),
                warmup=warmup,
                iterations=iterations,
            ),
            "optimized": _measure(
                lambda: _optimized_time_count(str(optimized_db)),
                warmup=warmup,
                iterations=iterations,
            ),
        }
        query_plans = _collect_query_plans(
            baseline_db, optimized_db, article_id=detail_id, source=source_name
        )
        batch_write = {
            "baseline": _measure_batch_writes(
                baseline_db, rounds=write_rounds, warmup=2
            ),
            "optimized": _measure_batch_writes(
                optimized_db, rounds=write_rounds, warmup=2
            ),
        }
        return {
            "meta": {
                "seed": seed,
                "rows": rows_count,
                "dataset_sha256": dataset_digest,
                "status_counts": status_counts,
                "iterations": iterations,
                "warmup": warmup,
                "write_rounds": write_rounds,
                "database_bytes": db_sizes,
                "index_build_ms": index_build_ms,
                "sqlite_version": sqlite3.sqlite_version,
                "python_version": sys.version.split()[0],
                "platform": platform.platform(),
                "cpu_count": os.cpu_count(),
                "journal_mode": optimized_journal,
                "busy_timeout_ms": busy_timeout,
                "isolation": "tempfile dir, synthetic rows only, no production access",
            },
            "correctness": correctness,
            "scenarios": scenarios,
            "batch_write_10": batch_write,
            "query_plans": query_plans,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WP8 news isolated 5000-row benchmark")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--write-rounds", type=int, default=20)
    args = parser.parse_args(argv)
    result = run_benchmark(
        seed=args.seed,
        rows_count=args.rows,
        iterations=args.iterations,
        warmup=args.warmup,
        write_rounds=args.write_rounds,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
