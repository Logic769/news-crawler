#!/usr/bin/env python3
"""WP1 isolated SQLite benchmark: legacy migration, 10-row batch writes, queries.

Uses only synthetic data in the system temp directory (or an explicit
--work-root); never opens production databases and never prints article
content/title/URL bodies.
Outputs one machine-readable JSON document to stdout (or --out file).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
for _p in (REPO_ROOT, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import news_crawler  # noqa: E402
from news_api import db as news_db  # noqa: E402

PROTECTED = (
    (REPO_ROOT / "data").resolve(),
    (REPO_ROOT / "data_live").resolve(),
    (REPO_ROOT / "backups").resolve(),
    Path(r"E:\news-insight\data").resolve(),
    Path(r"E:\news-insight\data_live").resolve(),
    Path(r"E:\news-insight\backups").resolve(),
    Path(r"E:\newsdocker").resolve(),
)
DEFAULT_SEED = 20261230
DEFAULT_ROWS = 5000
DEFAULT_LEGACY_ROWS = 3000
DEFAULT_ITERATIONS = 40
DEFAULT_WARMUP = 5
DEFAULT_WRITE_ROUNDS = 20
WRITE_BATCH_SIZE = 10
LIST_PAGE_SIZE = 20
LIST_PAGE10 = 10
# page 10 with 20 rows/page needs rows 181..200 to exist up front.
MIN_OK_ROWS_FOR_PAGE10 = LIST_PAGE_SIZE * LIST_PAGE10
TARGETS_MS = {
    "list_default": 200.0,
    "list_page10": 200.0,
    "detail": 100.0,
    "filter_source": 500.0,
    "filter_published_range": 500.0,
    "sort_updated_desc": 500.0,
    "filter_deadline_sort_desc": 500.0,
    "keyword_4char": 300.0,
    "keyword_2char": 300.0,
    "keyword_no_result": 300.0,
}
WRITE_BATCH_TARGET_MS = 2000.0

LEGACY_ARTICLES_SQL = """
CREATE TABLE articles (
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    list_title TEXT,
    title TEXT,
    publish_time TEXT,
    timezone TEXT,
    author TEXT,
    content TEXT,
    raw_content TEXT,
    body_html TEXT,
    images TEXT,
    status TEXT NOT NULL,
    error TEXT,
    first_seen_at TEXT,
    updated_at TEXT,
    PRIMARY KEY (source, url)
)
"""
LEGACY_COLUMNS = (
    "source", "url", "list_title", "title", "publish_time", "timezone",
    "author", "content", "raw_content", "body_html", "images", "status",
    "error", "first_seen_at", "updated_at",
)


def guard_path(path: Path) -> Path:
    resolved = path.resolve()
    for root in PROTECTED:
        if resolved == root or root in resolved.parents:
            raise ValueError(f"refusing protected path: {resolved}")
    return resolved


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (len(ordered) - 1) * (pct / 100.0)
    lo = int(rank // 1)
    hi = min(lo + 1, len(ordered) - 1)
    frac = rank - lo
    return float(ordered[lo] * (1.0 - frac) + ordered[hi] * frac)


def stats(
    samples: list[float],
    *,
    errors: int = 0,
    warmup: int = 0,
    attempts: int | None = None,
) -> dict[str, Any]:
    # error_rate must use one interval for numerator and denominator: warmup
    # failures and warmup successes both count as attempts, while latency
    # samples can still exclude warmup successes.
    total = len(samples) + errors if attempts is None else int(attempts)
    ordered = sorted(samples)
    p50 = percentile(samples, 50)
    p95 = percentile(samples, 95)
    p99 = percentile(samples, 99)
    return {
        "samples": len(samples),
        "attempts": total,
        "errors": errors,
        "error_rate": round(errors / total, 6) if total else 0.0,
        "mean_ms": round(sum(samples) / len(samples), 4) if samples else None,
        "p50_ms": round(p50, 4) if p50 is not None else None,
        "p95_ms": round(p95, 4) if p95 is not None else None,
        "p99_ms": round(p99, 4) if p99 is not None else None,
        "min_ms": round(ordered[0], 4) if ordered else None,
        "max_ms": round(ordered[-1], 4) if ordered else None,
        "warmup": warmup,
    }


def time_call(fn: Callable[[], Any], *, warmup: int, iterations: int) -> dict[str, Any]:
    errors = 0
    last_error = ""
    warmup_count = max(0, warmup)
    iteration_count = max(0, iterations)
    attempts = warmup_count + iteration_count
    for _ in range(warmup_count):
        try:
            fn()
        except Exception as exc:  # pragma: no cover - surfaced in report
            errors += 1
            last_error = f"{type(exc).__name__}"
    samples: list[float] = []
    for _ in range(iteration_count):
        start = time.perf_counter()
        try:
            fn()
        except Exception as exc:
            errors += 1
            last_error = f"{type(exc).__name__}"
            continue
        samples.append((time.perf_counter() - start) * 1000.0)
    out = stats(samples, errors=errors, warmup=warmup, attempts=attempts)
    if last_error:
        out["last_error"] = last_error
    return out


def _file_size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0


def _conn_busy_timeout(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA busy_timeout").fetchone()[0])


def db_size(
    db_path: Path,
    *,
    conn: sqlite3.Connection | None = None,
    busy_timeout_ms: int | None = None,
) -> dict[str, Any]:
    """Report DB file/pragma sizes; busy_timeout comes from the tested connection.

    busy_timeout is per-connection, not a database property. A freshly opened
    sqlite3 connection always defaults to 5000ms and would misreport the
    benchmark's configured connection timeout (e.g. 30000ms).
    """
    if conn is not None:
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        freelist = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
        journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        busy_timeout = _conn_busy_timeout(conn)
    else:
        probe = sqlite3.connect(db_path)
        try:
            page_count = int(probe.execute("PRAGMA page_count").fetchone()[0])
            page_size = int(probe.execute("PRAGMA page_size").fetchone()[0])
            freelist = int(probe.execute("PRAGMA freelist_count").fetchone()[0])
            journal = str(probe.execute("PRAGMA journal_mode").fetchone()[0]).lower()
            busy_timeout = (
                int(busy_timeout_ms)
                if busy_timeout_ms is not None
                else _conn_busy_timeout(probe)
            )
        finally:
            probe.close()
    db_bytes = _file_size(db_path)
    wal_bytes = _file_size(Path(str(db_path) + "-wal"))
    shm_bytes = _file_size(Path(str(db_path) + "-shm"))
    return {
        "db_bytes": db_bytes,
        "wal_bytes": wal_bytes,
        "shm_bytes": shm_bytes,
        "total_bytes": db_bytes + wal_bytes,
        "page_count": page_count,
        "page_size": page_size,
        "freelist_count": freelist,
        "journal_mode": journal,
        "busy_timeout_ms": busy_timeout,
    }


def _tested_read_busy_timeout(db_path: Path) -> int:
    """busy_timeout of the read connections query_articles/get_article open."""
    probe = news_db.connect(str(db_path), read_only=True)
    try:
        return _conn_busy_timeout(probe)
    finally:
        probe.close()


def build_dataset(db_path: Path, *, seed: int, rows_count: int) -> tuple[list[dict[str, Any]], str]:
    import wp8_bench as wb

    rows = wb.generate_rows(seed, rows_count)
    digest = wb._digest_rows(rows)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(db_path) + suffix)
        if candidate.exists():
            candidate.unlink()
    conn = news_crawler.init_db(str(db_path))
    try:
        conn.executemany(wb.INSERT_SQL, [tuple(row[name] for name in wb.COLUMNS) for row in rows])
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    return rows, digest


def benchmark_legacy_migration(base_dir: Path, *, seed: int, rows_count: int) -> dict[str, Any]:
    import wp8_bench as wb

    legacy_dir = base_dir / "legacy"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    db_path = legacy_dir / "legacy-v10.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(db_path) + suffix)
        if candidate.exists():
            candidate.unlink()
    rows = wb.generate_rows(seed, rows_count)
    seed_conn = sqlite3.connect(db_path)
    try:
        seed_conn.execute(f"PRAGMA busy_timeout={news_crawler.DB_BUSY_TIMEOUT_MS}")
        seed_conn.execute(LEGACY_ARTICLES_SQL)
        placeholders = ", ".join("?" for _ in LEGACY_COLUMNS)
        legacy_columns_sql = ", ".join(LEGACY_COLUMNS)
        seed_conn.executemany(
            f"INSERT INTO articles ({legacy_columns_sql}) VALUES ({placeholders})",
            [tuple(row.get(name, "") for name in LEGACY_COLUMNS) for row in rows],
        )
        seed_conn.execute("PRAGMA user_version = 10")
        seed_conn.commit()
        seed_busy_timeout = _conn_busy_timeout(seed_conn)
    finally:
        seed_conn.close()
    before = db_size(db_path, busy_timeout_ms=seed_busy_timeout)
    started = time.perf_counter()
    conn = news_crawler.init_db(str(db_path))
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    try:
        migration_busy_timeout = _conn_busy_timeout(conn)
        user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        article_count = int(conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0])
        filled = int(conn.execute("SELECT COUNT(*) FROM articles WHERE article_id IS NOT NULL").fetchone()[0])
        indexes = int(conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'index'").fetchone()[0])
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    after = db_size(db_path, busy_timeout_ms=migration_busy_timeout)
    return {
        "legacy_schema": "v10-articles-minimal",
        "legacy_rows": rows_count,
        "migration_ms": round(elapsed_ms, 4),
        "user_version_before": 10,
        "user_version_after": user_version,
        "articles_after": article_count,
        "article_id_filled": filled,
        "index_count_after": indexes,
        "db_size_before": before,
        "db_size_after": after,
        "db_growth_bytes": after["db_bytes"] - before["db_bytes"],
    }


def explain_scenarios(db_path: Path, *, detail_id: str, source: str) -> dict[str, list[str]]:
    import wp8_bench as wb

    def plan(sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[str]:
        conn = sqlite3.connect(db_path)
        try:
            return [str(row[3]) for row in conn.execute("EXPLAIN QUERY PLAN " + sql, list(params)).fetchall()]
        finally:
            conn.close()

    q_ai = news_db._like_needle("人工智能")
    q_sub = news_db._like_needle("补贴")
    real_from = news_db._wall_bound_to_utc("2026-03-01", "Asia/Shanghai")
    real_to = news_db._wall_bound_to_utc("2026-05-01", "Asia/Shanghai")
    list_cols = wb.LIST_COLUMNS
    list_select = f"SELECT {list_cols} FROM articles WHERE status = ?"
    list_order = " ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?"
    keyword_where = (
        " AND (title LIKE ? ESCAPE '!' OR content LIKE ? ESCAPE '!' "
        "OR list_title LIKE ? ESCAPE '!')"
    )
    published_where = (
        " AND (publish_time_utc >= ? OR (COALESCE(publish_time_utc, '') = '' "
        "AND publish_time >= ?)) AND (publish_time_utc <= ? OR "
        "(COALESCE(publish_time_utc, '') = '' AND publish_time <= ?))"
    )
    return {
        "list_default_page": plan(
            list_select + list_order,
            ("ok", 20, 0),
        ),
        "detail": plan("SELECT article_id FROM articles WHERE article_id = ?", (detail_id,)),
        "filter_source": plan(
            list_select + " AND source = ?" + list_order,
            ("ok", source, 20, 0),
        ),
        "filter_published_range": plan(
            list_select + published_where + list_order,
            ("ok", real_from, "2026-03-01", real_to, "2026-05-01", 20, 0),
        ),
        "sort_updated_desc": plan(
            list_select + " ORDER BY updated_at DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", 20, 0),
        ),
        "filter_deadline_sort_desc": plan(
            list_select + " AND deadline <> '' AND deadline >= ? AND deadline <= ?"
            + f" ORDER BY {wb.DEADLINE_ORDER_DESC} LIMIT ? OFFSET ?",
            ("ok", wb.DEADLINE_FROM, wb.DEADLINE_TO, 20, 0),
        ),
        "keyword_4char_page": plan(
            list_select + keyword_where + list_order,
            ("ok", q_ai, q_ai, q_ai, 20, 0),
        ),
        "keyword_2char_page": plan(
            list_select + keyword_where + list_order,
            ("ok", q_sub, q_sub, q_sub, 20, 0),
        ),
    }


def run_benchmark(
    *,
    seed: int,
    rows_count: int,
    legacy_rows: int,
    iterations: int,
    warmup: int,
    write_rounds: int,
    label: str,
    work_root: Path | None = None,
) -> dict[str, Any]:
    import wp8_bench as wb

    if work_root is None:
        tmp = Path(tempfile.mkdtemp(prefix="fr-wp1-bench-"))
    else:
        root = guard_path(work_root)
        root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix="fr-wp1-", dir=str(root)))
    try:
        db_path = tmp / "news.db"
        rows, digest = build_dataset(db_path, seed=seed, rows_count=rows_count)
        ok_rows = sum(1 for row in rows if row["status"] == "ok")
        if ok_rows < MIN_OK_ROWS_FOR_PAGE10:
            raise ValueError(
                f"合成数据只有 {ok_rows} 条 ok 文章，不足第 {LIST_PAGE10} 页"
                f"（每页 {LIST_PAGE_SIZE} 条，需 >= {MIN_OK_ROWS_FOR_PAGE10} 条）"
                "分页校验所需；请增大 --rows，不要依赖后续写入补足"
            )
        db_initial = db_size(db_path, busy_timeout_ms=_tested_read_busy_timeout(db_path))
        detail_id = str(rows[0]["article_id"])
        source = wb.SOURCES[7]
        default_tz = "Asia/Shanghai"
        timezones: dict[str, str] = {}

        def q(**kwargs: Any) -> tuple[list[dict[str, Any]], dict[str, int]]:
            base: dict[str, Any] = {
                "status": "ok",
                "source": None,
                "published_from": None,
                "published_to": None,
                "deadline_from": None,
                "deadline_to": None,
                "q": None,
                "page": 1,
                "page_size": LIST_PAGE_SIZE,
                "order": "published_desc",
                "include_content": False,
            }
            base.update(kwargs)
            return news_db.query_articles(str(db_path), timezones=timezones, default_tz=default_tz, **base)

        scenarios: dict[str, Callable[[], Any]] = {
            "list_default": lambda: q(),
            "list_page10": lambda: q(page=LIST_PAGE10, page_size=LIST_PAGE_SIZE),
            "detail": lambda: news_db.get_article(str(db_path), detail_id, timezones=timezones, default_tz=default_tz),
            "filter_source": lambda: q(source=source),
            "filter_published_range": lambda: q(published_from="2026-03-01", published_to="2026-05-01"),
            "sort_updated_desc": lambda: q(order="updated_desc"),
            "filter_deadline_sort_desc": lambda: q(
                deadline_from=wb.DEADLINE_FROM, deadline_to=wb.DEADLINE_TO, order="deadline_desc"
            ),
            "keyword_4char": lambda: q(q="人工智能"),
            "keyword_2char": lambda: q(q="补贴"),
            "keyword_no_result": lambda: q(q="绝无此项基准词"),
        }
        timings: dict[str, Any] = {
            name: time_call(fn, warmup=warmup, iterations=iterations) for name, fn in scenarios.items()
        }
        db_after_reads = db_size(db_path, busy_timeout_ms=_tested_read_busy_timeout(db_path))
        explain = explain_scenarios(db_path, detail_id=detail_id, source=source)

        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA busy_timeout=30000")
        write_samples: list[float] = []
        write_errors = 0
        write_attempts = 0
        payload_bytes = 0
        amp_rows_written = 0
        amp_rounds = 0
        outbox_before = 0
        db_before_writes = db_size(db_path, conn=conn)
        write_busy_timeout = _conn_busy_timeout(conn)
        try:
            outbox_before = int(conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0])
            for round_index in range(warmup + write_rounds):
                write_attempts += 1
                start = time.perf_counter()
                round_title_bytes = 0
                round_content_bytes = 0
                try:
                    with news_crawler.write_transaction(conn):
                        for item in range(WRITE_BATCH_SIZE):
                            index = round_index * WRITE_BATCH_SIZE + item
                            title = f"fr-wp1 合成写入标题 {index}"
                            content = f"fr-wp1 合成写入正文内容 {index}。" * 8
                            round_title_bytes += len(title.encode("utf-8"))
                            round_content_bytes += len(content.encode("utf-8"))
                            news_crawler.save_article(
                                conn,
                                f"fr-wp1-write-src-{index % 5}",
                                f"https://bench.invalid/fr-wp1/write/{index}",
                                title=title,
                                publish_time="2026-05-31 12:00:00",
                                timezone="UTC",
                                content=content,
                                status="ok",
                                emit_outbox=True,
                                commit=False,
                                namespace="news",
                            )
                    elapsed = (time.perf_counter() - start) * 1000.0
                    # Write-amplification numerator (file/WAL growth) and
                    # denominator (logical payload/rows) must cover the same
                    # successful rounds: warmup is included here but remains
                    # excluded from latency samples below.
                    payload_bytes += round_title_bytes + round_content_bytes
                    amp_rows_written += WRITE_BATCH_SIZE
                    amp_rounds += 1
                    if round_index >= warmup:
                        write_samples.append(elapsed)
                except Exception:
                    write_errors += 1
            outbox_after = int(conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0])
            db_after_batch_open = db_size(db_path, conn=conn)
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
        db_after_batch_closed = db_size(db_path, busy_timeout_ms=write_busy_timeout)
        timings["batch_write_10"] = stats(
            write_samples,
            errors=write_errors,
            warmup=warmup,
            attempts=write_attempts,
        )
        timings["batch_write_10"].update({
            "rows_per_batch": WRITE_BATCH_SIZE,
            "rounds": write_rounds,
            "target_ms": WRITE_BATCH_TARGET_MS,
            "p95_met_target": (timings["batch_write_10"]["p95_ms"] is not None
                               and timings["batch_write_10"]["p95_ms"] <= WRITE_BATCH_TARGET_MS),
        })
        write_amplification = {
            "logical_payload_bytes": payload_bytes,
            "db_plus_wal_growth_bytes": db_after_batch_open["total_bytes"] - db_before_writes["total_bytes"],
            "ratio": round(
                (db_after_batch_open["total_bytes"] - db_before_writes["total_bytes"]) / payload_bytes, 4
            ) if payload_bytes else None,
            "outbox_rows_added": outbox_after - outbox_before,
            "rows_written": amp_rows_written,
            "rounds_included": amp_rounds,
        }

        # Correctness checks (result shapes only, no content output).
        data, meta = q()
        assert len(data) == 20 and int(meta["total"]) > 0
        assert data[0].get("content") is None
        detail = news_db.get_article(str(db_path), detail_id, timezones=timezones, default_tz=default_tz)
        assert detail is not None and "content" in detail
        page10, meta10 = q(page=LIST_PAGE10, page_size=LIST_PAGE_SIZE)
        assert len(page10) == LIST_PAGE_SIZE and int(meta10["page"]) == LIST_PAGE10
        kw, kw_meta = q(q="人工智能")
        assert int(kw_meta["total"]) > 0
        checks = {
            "list_returns_20": True,
            "detail_has_content": True,
            "page10_returns_20": True,
            "keyword_has_hits": int(kw_meta["total"]),
            "default_list_total": int(meta["total"]),
        }

        legacy = benchmark_legacy_migration(tmp, seed=seed, rows_count=legacy_rows)

        target_rows: dict[str, Any] = {}
        for name, timing in timings.items():
            if name == "batch_write_10":
                continue
            target_ms = TARGETS_MS.get(name)
            p95 = timing.get("p95_ms")
            target_rows[name] = {
                "p50_ms": timing.get("p50_ms"),
                "p95_ms": p95,
                "p99_ms": timing.get("p99_ms"),
                "target_ms": target_ms,
                "p95_within_target": (target_ms is None or (p95 is not None and p95 <= target_ms)),
                "errors": timing.get("errors", 0),
            }
        return {
            "schema_version": "fr-wp1-db-bench-1",
            "label": label,
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "machine": {
                "platform": platform.platform(),
                "python_version": platform.python_version(),
                "cpu_count": os.cpu_count(),
                "sqlite_version": sqlite3.sqlite_version,
            },
            "dataset": {
                "seed": seed,
                "rows": len(rows),
                "digest": digest,
                "sources": len({row["source"] for row in rows}),
            },
            "config": {
                "iterations": iterations,
                "warmup": warmup,
                "write_rounds": write_rounds,
                "rows_per_batch": WRITE_BATCH_SIZE,
                "legacy_rows": legacy_rows,
                "sqlite_busy_timeout_ms": write_busy_timeout,
            },
            "legacy_migration": legacy,
            "timings_ms": timings,
            "targets": target_rows,
            "all_query_targets_met": all(item["p95_within_target"] for item in target_rows.values()),
            "batch_write_target_met": bool(timings["batch_write_10"]["p95_met_target"]),
            "write_amplification": write_amplification,
            "db_size": {
                "initial": db_initial,
                "after_reads": db_after_reads,
                "before_batch_writes": db_before_writes,
                "after_batch_writes_open": db_after_batch_open,
                "after_batch_writes_closed": db_after_batch_closed,
            },
            "explain_query_plan": explain,
            "correctness": checks,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WP1 isolated SQLite benchmark (synthetic data)")
    parser.add_argument("--label", default="current")
    parser.add_argument("--out", default="")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    parser.add_argument("--legacy-rows", type=int, default=DEFAULT_LEGACY_ROWS)
    parser.add_argument("--iterations", type=int, default=DEFAULT_ITERATIONS)
    parser.add_argument("--warmup", type=int, default=DEFAULT_WARMUP)
    parser.add_argument("--write-rounds", type=int, default=DEFAULT_WRITE_ROUNDS)
    parser.add_argument(
        "--work-root",
        default="",
        help="可选隔离临时工作根目录（默认使用系统临时目录；禁止受保护数据目录）",
    )
    args = parser.parse_args(argv)
    try:
        if args.rows < 100 or args.legacy_rows < 100:
            raise ValueError("rows/legacy-rows must be >= 100")
        work_root = guard_path(Path(args.work_root)) if args.work_root else None
        report = run_benchmark(
            seed=args.seed,
            rows_count=args.rows,
            legacy_rows=args.legacy_rows,
            iterations=args.iterations,
            warmup=args.warmup,
            write_rounds=args.write_rounds,
            label=args.label,
            work_root=work_root,
        )
        text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            out_path = guard_path(Path(args.out))
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        return 0
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
