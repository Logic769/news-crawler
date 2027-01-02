#!/usr/bin/env python3
# ruff: noqa: E501
r"""WP11 news 侧隔离磁盘/WAL 基准（5000 条，固定 seed，临时目录）。

- 复用 WP8 的确定性合成数据生成器（scripts/wp8_bench.py），不读取生产 DB。
- 仅写 E:\news\.local\wp11\perf 下（或 %TEMP%），拒绝 data/data_live/backups/E:\newsdocker。
- 输出 P50/P95/P99、错误率、EXPLAIN QUERY PLAN、DB/WAL 大小、10 条批写。
- 不输出正文/标题/URL 原文，只输出聚合指标与 EXPLAIN 文本。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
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

PERF_ROOT = Path(r"E:\news\.local\wp11\perf")
PROTECTED = [
    (REPO_ROOT / "data").resolve(),
    (REPO_ROOT / "data_live").resolve(),
    (REPO_ROOT / "backups").resolve(),
    Path(r"E:\news-insight\data").resolve(),
    Path(r"E:\news-insight\data_live").resolve(),
    Path(r"E:\news-insight\backups").resolve(),
    Path(r"E:\newsdocker").resolve(),
]
DEFAULT_SEED = 20261230
DEFAULT_ROWS = 5000
DEFAULT_ITERATIONS = 100
DEFAULT_WARMUP = 10
DEFAULT_WRITE_ROUNDS = 20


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


def stats(samples: list[float], *, errors: int = 0, warmup: int = 0) -> dict[str, Any]:
    total = len(samples) + errors
    ordered = sorted(samples)
    return {
        "samples": len(samples),
        "errors": errors,
        "error_rate": round(errors / total, 6) if total else 0.0,
        "mean_ms": round(sum(samples) / len(samples), 4) if samples else None,
        "p50_ms": round(percentile(samples, 50), 4) if samples else None,
        "p95_ms": round(percentile(samples, 95), 4) if samples else None,
        "p99_ms": round(percentile(samples, 99), 4) if samples else None,
        "min_ms": round(ordered[0], 4) if ordered else None,
        "max_ms": round(ordered[-1], 4) if ordered else None,
        "warmup": warmup,
    }


def time_call(fn: Callable[[], Any], *, warmup: int, iterations: int) -> dict[str, Any]:
    errors = 0
    last_error = ""
    for _ in range(max(0, warmup)):
        try:
            fn()
        except Exception as exc:  # pragma: no cover - benchmark failure surfaced
            errors += 1
            last_error = f"{type(exc).__name__}: {exc}"
    samples: list[float] = []
    for _ in range(iterations):
        start = time.perf_counter()
        try:
            fn()
        except Exception as exc:
            errors += 1
            last_error = f"{type(exc).__name__}: {exc}"
            continue
        samples.append((time.perf_counter() - start) * 1000.0)
    out = stats(samples, errors=errors, warmup=warmup)
    if last_error:
        out["last_error"] = last_error
    return out


def db_size(db_path: Path) -> dict[str, Any]:
    def size(p: Path) -> int:
        return p.stat().st_size if p.exists() else 0

    conn = sqlite3.connect(db_path)
    try:
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        freelist = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
        journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        busy_timeout = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
    finally:
        conn.close()
    return {
        "db_bytes": size(db_path),
        "wal_bytes": size(Path(str(db_path) + "-wal")),
        "shm_bytes": size(Path(str(db_path) + "-shm")),
        "page_count": page_count,
        "page_size": page_size,
        "freelist_count": freelist,
        "allocated_bytes": page_count * page_size,
        "journal_mode": journal,
        "busy_timeout_ms": busy_timeout,
        "total_bytes": size(db_path) + size(Path(str(db_path) + "-wal")),
    }


def build_dataset(db_path: Path, *, seed: int, rows_count: int) -> tuple[list[dict[str, Any]], str]:
    import wp8_bench as wb

    import news_crawler

    db_path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(db_path) + suffix)
        if candidate.exists():
            candidate.unlink()
    rows = wb.generate_rows(seed, rows_count)
    digest = wb._digest_rows(rows)
    conn = news_crawler.init_db(str(db_path))
    try:
        for statement in news_crawler._PERFORMANCE_INDEX_SQL:
            conn.execute(statement)
        conn.executemany(wb.INSERT_SQL, [tuple(row[name] for name in wb.COLUMNS) for row in rows])
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    return rows, digest


def build_only(out_dir: Path, *, seed: int, rows_count: int, force: bool) -> dict[str, Any]:
    out_dir = guard_path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "news.db"
    meta_path = out_dir / "meta.json"
    if db_path.exists() and meta_path.exists() and not force:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if int(meta.get("rows", 0)) >= DEFAULT_ROWS and int(meta.get("seed", -1)) == seed:
                return meta
        except (OSError, ValueError):
            pass
    rows, digest = build_dataset(db_path, seed=seed, rows_count=rows_count)
    status_counts: dict[str, int] = {}
    for row in rows:
        status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1
    meta = {
        "generator": "wp11_news_db_bench (reuses wp8_bench.generate_rows)",
        "seed": seed,
        "rows": len(rows),
        "dataset_digest": digest,
        "status_counts": dict(sorted(status_counts.items())),
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "db_size": db_size(db_path),
        "sources": len({row["source"] for row in rows}),
        "timezones": len({row["timezone"] for row in rows}),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return meta


def explain_scenarios(db_path: Path, *, detail_id: str, source: str) -> dict[str, Any]:
    import wp8_bench as wb

    from news_api import db as news_db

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
    return {
        "list_default_count": plan("SELECT COUNT(*) AS n FROM articles WHERE status = ?", ("ok",)),
        "list_default_page": plan(
            f"SELECT {list_cols} FROM articles WHERE status = ? ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", 20, 0),
        ),
        "list_page10": plan(
            f"SELECT {list_cols} FROM articles WHERE status = ? ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", 20, 180),
        ),
        "detail": plan("SELECT article_id FROM articles WHERE article_id = ?", (detail_id,)),
        "filter_source": plan(
            f"SELECT {list_cols} FROM articles WHERE status = ? AND source = ? ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", source, 20, 0),
        ),
        "filter_published_range": plan(
            f"SELECT {list_cols} FROM articles WHERE status = ? AND (publish_time_utc >= ? OR (COALESCE(publish_time_utc, '') = '' AND publish_time >= ?)) AND (publish_time_utc <= ? OR (COALESCE(publish_time_utc, '') = '' AND publish_time <= ?)) ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", real_from, "2026-03-01", real_to, "2026-05-01", 20, 0),
        ),
        "sort_updated_desc": plan(
            f"SELECT {list_cols} FROM articles WHERE status = ? ORDER BY updated_at DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", 20, 0),
        ),
        "filter_deadline_sort_desc": plan(
            f"SELECT {list_cols} FROM articles WHERE status = ? AND deadline <> '' AND deadline >= ? AND deadline <= ? ORDER BY {wb.DEADLINE_ORDER_DESC} LIMIT ? OFFSET ?",
            ("ok", wb.DEADLINE_FROM, wb.DEADLINE_TO, 20, 0),
        ),
        "keyword_4char_count": plan(
            "SELECT COUNT(*) AS n FROM articles WHERE status = ? AND (title LIKE ? ESCAPE '!' OR content LIKE ? ESCAPE '!' OR list_title LIKE ? ESCAPE '!')",
            ("ok", q_ai, q_ai, q_ai),
        ),
        "keyword_4char_page": plan(
            f"SELECT {list_cols} FROM articles WHERE status = ? AND (title LIKE ? ESCAPE '!' OR content LIKE ? ESCAPE '!' OR list_title LIKE ? ESCAPE '!') ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", q_ai, q_ai, q_ai, 20, 0),
        ),
        "keyword_2char_page": plan(
            f"SELECT {list_cols} FROM articles WHERE status = ? AND (title LIKE ? ESCAPE '!' OR content LIKE ? ESCAPE '!' OR list_title LIKE ? ESCAPE '!') ORDER BY publish_time DESC, source ASC, url ASC LIMIT ? OFFSET ?",
            ("ok", q_sub, q_sub, q_sub, 20, 0),
        ),
    }


def run_benchmark(*, seed: int, rows_count: int, iterations: int, warmup: int, write_rounds: int) -> dict[str, Any]:
    import wp8_bench as wb

    import news_crawler
    from news_api import db as news_db

    PERF_ROOT.mkdir(parents=True, exist_ok=True)
    tmp_root = PERF_ROOT / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="wp11-news-db-", dir=str(tmp_root)))
    try:
        db_path = tmp / "news.db"
        rows, digest = build_dataset(db_path, seed=seed, rows_count=rows_count)
        db_initial = db_size(db_path)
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
                "page_size": 20,
                "order": "published_desc",
                "include_content": False,
            }
            base.update(kwargs)
            return news_db.query_articles(str(db_path), timezones=timezones, default_tz=default_tz, **base)

        scenarios: dict[str, Callable[[], Any]] = {
            "list_default": lambda: q(),
            "list_page10": lambda: q(page=10, page_size=20),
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
        db_after_reads = db_size(db_path)
        explain = explain_scenarios(db_path, detail_id=detail_id, source=source)

        # 10-row batch write through the real save_article path (BEGIN IMMEDIATE, one commit).
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA busy_timeout=30000")
        write_samples: list[float] = []
        write_errors = 0
        try:
            for round_index in range(warmup + write_rounds):
                start = time.perf_counter()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    for item in range(10):
                        index = round_index * 10 + item
                        news_crawler.save_article(
                            conn,
                            f"wp11-write-src-{index % 5}",
                            f"https://bench.invalid/wp11/write/{index}",
                            title=f"wp11合成写入标题 {index}",
                            publish_time="2026-05-31 12:00:00",
                            timezone="UTC",
                            content=f"wp11合成写入正文内容 {index}。" * 8,
                            status="ok",
                            emit_outbox=False,
                            commit=False,
                            namespace="news",
                        )
                    conn.commit()
                    elapsed = (time.perf_counter() - start) * 1000.0
                    if round_index >= warmup:
                        write_samples.append(elapsed)
                except Exception:
                    write_errors += 1
                    conn.rollback()
        finally:
            conn.close()
        db_after_writes = db_size(db_path)
        timings["batch_write_10"] = stats(write_samples, errors=write_errors, warmup=warmup)
        timings["batch_write_10"].update({"rows_per_batch": 10, "rounds": write_rounds})

        # correctness assertions: counts and result shapes.
        data, meta = q()
        assert len(data) == 20 and int(meta["total"]) > 0
        assert "body" not in data[0]
        detail = news_db.get_article(str(db_path), detail_id, timezones=timezones, default_tz=default_tz)
        assert detail is not None and "content" in detail
        page10, meta10 = q(page=10, page_size=20)
        assert len(page10) == 20 and int(meta10["page"]) == 10
        kw, kw_meta = q(q="人工智能")
        assert int(kw_meta["total"]) > 0
        checks = {
            "list_returns_20": True,
            "detail_has_content": True,
            "page10_returns_20": True,
            "keyword_has_hits": int(kw_meta["total"]),
            "default_list_total": int(meta["total"]),
        }
        return {
            "schema_version": "wp11-news-db-1",
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "machine": {
                "platform": platform.platform(),
                "python_version": platform.python_version(),
                "cpu_count": __import__("os").cpu_count(),
                "sqlite_version": sqlite3.sqlite_version,
            },
            "isolation": {
                "mode": "temp_dir_disk_wal",
                "temp_dir_under_perf_root": True,
                "production_data_touched": False,
            },
            "dataset": {
                "seed": seed,
                "rows": len(rows),
                "digest": digest,
                "status_counts": {
                    s: sum(1 for r in rows if r["status"] == s) for s in sorted({r["status"] for r in rows})
                },
            },
            "config": {"iterations": iterations, "warmup": warmup, "write_rounds": write_rounds, "rows_per_batch": 10},
            "timings_ms": timings,
            "explain_query_plan": explain,
            "db_size": {
                "initial": db_initial,
                "after_reads": db_after_reads,
                "after_batch_writes": db_after_writes,
            },
            "correctness": checks,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WP11 news 隔离 DB 基准/数据集构建")
    parser.add_argument("--out-dir", default=str(PERF_ROOT / "db-bench"))
    parser.add_argument("--dataset-out", default=str(PERF_ROOT / "datasets" / "news"))
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    parser.add_argument("--iterations", type=int, default=DEFAULT_ITERATIONS)
    parser.add_argument("--warmup", type=int, default=DEFAULT_WARMUP)
    parser.add_argument("--write-rounds", type=int, default=DEFAULT_WRITE_ROUNDS)
    args = parser.parse_args(argv)
    try:
        if args.build_only:
            meta = build_only(Path(args.dataset_out), seed=args.seed, rows_count=args.rows, force=args.force)
            print(
                json.dumps(
                    {
                        "dataset": str(Path(args.dataset_out) / "news.db"),
                        "rows": meta["rows"],
                        "digest": meta["dataset_digest"],
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if args.rows < 5000:
            raise ValueError("rows must be >= 5000 for WP11 benchmark")
        report = run_benchmark(
            seed=args.seed,
            rows_count=args.rows,
            iterations=args.iterations,
            warmup=args.warmup,
            write_rounds=args.write_rounds,
        )
        out_dir = guard_path(Path(args.out_dir))
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / "news_db_bench.json"
        json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "json": str(json_path),
                    "scenarios": {
                        k: {"p50_ms": v["p50_ms"], "p95_ms": v["p95_ms"], "p99_ms": v["p99_ms"], "errors": v["errors"]}
                        for k, v in report["timings_ms"].items()
                    },
                },
                ensure_ascii=False,
            )
        )
        return 0
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
