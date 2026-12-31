#!/usr/bin/env python3
r"""WP6 news 隔离规模基准（5k / 50k / 可选 100k）。

- 复用 scripts/wp11_db_bench.py 的固定 seed 数据集构建与 wp8_bench 行生成器；
- 只写 E:\news\.local\wp6 下（或显式 --out-dir/--dataset-dir），拒绝 data/data_live/backups/E:\newsdocker；
- 覆盖列表首页/第 10/100/500/1000 页、详情、来源/时间/截止时间过滤、关键词检索、
  列表/详情 payload 字节、冷启动首查、进程峰值工作集与 EXPLAIN QUERY PLAN；
- 不读生产 DB、不联网、不调用真实 LLM。

用法：
  python scripts/wp6_scale_bench.py --rows 50000 --iterations 5 --tag final
"""
from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import json
import os
import platform
import sqlite3
import statistics
import sys
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
for _p in (SCRIPTS_DIR, ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import wp11_db_bench as wb11  # noqa: E402

WP6_ROOT = Path(r"E:\news\.local\wp6")


class BenchError(ValueError):
    pass


def guard_out(path: Path) -> Path:
    resolved = wb11.guard_path(path)
    try:
        rel = resolved.relative_to(ROOT.resolve())
    except ValueError:
        return resolved
    if not rel.parts or rel.parts[0] != ".local":
        raise BenchError(f"output must be under .local or outside repo: {path}")
    return resolved


class _PMC(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def process_memory() -> dict[str, int | None]:
    if os.name != "nt":
        return {"working_set_bytes": None, "peak_working_set_bytes": None}
    try:
        counters = _PMC()
        counters.cb = ctypes.sizeof(_PMC)
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        handle = kernel32.GetCurrentProcess()
        get_info = ctypes.windll.psapi.GetProcessMemoryInfo
        get_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
        get_info.restype = wintypes.BOOL
        if not get_info(handle, ctypes.byref(counters), counters.cb):
            return {"working_set_bytes": None, "peak_working_set_bytes": None}
        return {
            "working_set_bytes": int(counters.WorkingSetSize),
            "peak_working_set_bytes": int(counters.PeakWorkingSetSize),
        }
    except Exception:
        return {"working_set_bytes": None, "peak_working_set_bytes": None}


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = (len(ordered) - 1) * (pct / 100.0)
    lo = int(rank // 1)
    hi = min(lo + 1, len(ordered) - 1)
    frac = rank - lo
    return float(ordered[lo] * (1.0 - frac) + ordered[hi] * frac)


def stats(samples: list[float], *, errors: int = 0, warmup: int = 0) -> dict[str, Any]:
    ordered = sorted(samples)
    return {
        "samples": len(samples),
        "errors": errors,
        "warmup": warmup,
        "mean_ms": round(statistics.mean(samples), 4) if samples else None,
        "p50_ms": round(percentile(samples, 50) or 0.0, 4) if samples else None,
        "p95_ms": round(percentile(samples, 95) or 0.0, 4) if samples else None,
        "p99_ms": round(percentile(samples, 99) or 0.0, 4) if samples else None,
        "min_ms": round(ordered[0], 4) if ordered else None,
        "max_ms": round(ordered[-1], 4) if ordered else None,
    }


def time_call(fn: Callable[[], Any], *, warmup: int, iterations: int) -> dict[str, Any]:
    errors = 0
    for _ in range(max(0, warmup)):
        try:
            fn()
        except Exception:
            errors += 1
    samples: list[float] = []
    for _ in range(iterations):
        start = time.perf_counter()
        try:
            fn()
        except Exception:
            errors += 1
            continue
        samples.append((time.perf_counter() - start) * 1000.0)
    return stats(samples, errors=errors, warmup=warmup)


def ensure_dataset(dataset_dir: Path, *, rows: int, seed: int) -> tuple[Path, dict[str, Any]]:
    dataset_dir = guard_out(dataset_dir)
    db_path = dataset_dir / "news.db"
    meta_path = dataset_dir / "meta.json"
    meta: dict[str, Any] = {}
    reuse = False
    if db_path.exists() and meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            reuse = int(meta.get("rows", 0)) == rows and int(meta.get("seed", -1)) == seed
        except Exception:
            reuse = False
    if not reuse:
        dataset_dir.mkdir(parents=True, exist_ok=True)
        meta = wb11.build_only(dataset_dir, seed=seed, rows_count=rows, force=True)
    return db_path, meta


def db_size(path: Path) -> dict[str, int]:
    return {
        "db_bytes": path.stat().st_size if path.exists() else 0,
        "wal_bytes": Path(str(path) + "-wal").stat().st_size if Path(str(path) + "-wal").exists() else 0,
        "shm_bytes": Path(str(path) + "-shm").stat().st_size if Path(str(path) + "-shm").exists() else 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WP6 news 隔离规模基准")
    parser.add_argument("--rows", type=int, default=5000)
    parser.add_argument("--seed", type=int, default=20261231)
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--dataset-dir", default="")
    parser.add_argument("--out-dir", default=str(WP6_ROOT / "news"))
    parser.add_argument("--tag", default="run")
    args = parser.parse_args(argv)
    try:
        from news_api import db as news_db

        dataset_dir = (
            Path(args.dataset_dir)
            if args.dataset_dir
            else WP6_ROOT / "datasets" / f"news-{args.rows}"
        )
        db_path, meta = ensure_dataset(dataset_dir, rows=args.rows, seed=args.seed)
        conn = sqlite3.connect(db_path)
        try:
            detail_id = str(
                conn.execute(
                    "SELECT article_id FROM articles WHERE status = 'ok'"
                    " ORDER BY publish_time DESC, source ASC, url ASC LIMIT 1"
                ).fetchone()[0]
            )
            source = str(
                conn.execute(
                    "SELECT source FROM articles WHERE status = 'ok'"
                    " GROUP BY source ORDER BY COUNT(*) DESC, source LIMIT 1"
                ).fetchone()[0]
            )
        finally:
            conn.close()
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
            return news_db.query_articles(
                str(db_path), timezones=timezones, default_tz=default_tz, **base
            )

        # Fresh-process first query after the metadata probe queries; OS page cache
        # may already be partly warm (not a strict cold-disk measurement).
        cold_start = time.perf_counter()
        first_data, first_meta = q()
        cold_first_ms = (time.perf_counter() - cold_start) * 1000.0

        scenarios: dict[str, Callable[[], Any]] = {
            "list_page1": lambda: q(),
            "list_page10": lambda: q(page=10),
            "list_page100": lambda: q(page=100),
            "list_page500": lambda: q(page=500),
            "list_page1000": lambda: q(page=1000),
            "detail": lambda: news_db.get_article(
                str(db_path), detail_id, timezones=timezones, default_tz=default_tz
            ),
            "filter_source": lambda: q(source=source),
            "filter_published_range": lambda: q(
                published_from="2026-03-01", published_to="2026-05-01"
            ),
            "sort_updated_desc": lambda: q(order="updated_desc"),
            "filter_deadline_desc": lambda: q(
                deadline_from="2026-01-01", deadline_to="2026-12-31", order="deadline_desc"
            ),
            "keyword_2char": lambda: q(q="补贴"),
            "keyword_4char": lambda: q(q="人工智能"),
            "keyword_no_result": lambda: q(q="绝无此项基准词"),
            "list_include_content": lambda: q(include_content=True),
        }
        timings = {
            name: time_call(fn, warmup=args.warmup, iterations=args.iterations)
            for name, fn in scenarios.items()
        }
        timings["cold_first_call"] = {
            "samples": 1,
            "errors": 0,
            "mean_ms": round(cold_first_ms, 4),
            "p50_ms": round(cold_first_ms, 4),
            "p95_ms": round(cold_first_ms, 4),
            "p99_ms": round(cold_first_ms, 4),
            "min_ms": round(cold_first_ms, 4),
            "max_ms": round(cold_first_ms, 4),
            "note": (
                "fresh process first query after metadata probes; "
                "OS page cache may be partly warm (not strict cold disk)"
            ),
        }

        list_rows, list_meta = q()
        inc_rows, _ = q(include_content=True)
        detail = news_db.get_article(
            str(db_path), detail_id, timezones=timezones, default_tz=default_tz
        )
        payload = {
            "list_page1_bytes": len(json.dumps(list_rows, ensure_ascii=False).encode("utf-8")),
            "list_include_content_bytes": len(json.dumps(inc_rows, ensure_ascii=False).encode("utf-8")),
            "detail_bytes": len(json.dumps(detail, ensure_ascii=False).encode("utf-8")),
            "list_content_is_null": all(row.get("content") is None for row in list_rows),
            "list_has_raw_content": any(row.get("raw_content") is not None for row in list_rows),
            "detail_has_content": bool(detail and detail.get("content")),
        }
        page1_ids = [row["id"] for row in list_rows]
        page2_ids = [row["id"] for row in q(page=2)[0]]
        checks = {
            "rows": int(meta.get("rows", 0)),
            "default_total": int(list_meta["total"]),
            "list_returns_20": len(list_rows) == 20,
            "page1_page2_disjoint": not (set(page1_ids) & set(page2_ids)),
            "detail_has_content": bool(detail and detail.get("content")),
            "list_content_is_null": payload["list_content_is_null"],
            "keyword_2char_total": int(q(q="补贴")[1]["total"]),
            "filter_source_rows": len(q(source=source)[0]),
        }
        explain = wb11.explain_scenarios(db_path, detail_id=detail_id, source=source)
        out_dir = guard_out(Path(args.out_dir))
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_tag = "".join(ch for ch in args.tag if ch.isalnum() or ch in "-_")
        report = {
            "schema_version": "wp6-news-scale-1",
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "machine": {
                "platform": platform.platform(),
                "python_version": platform.python_version(),
                "cpu_count": os.cpu_count(),
                "sqlite_version": sqlite3.sqlite_version,
            },
            "isolation": {
                "mode": "dataset_under_E_news_local_wp6",
                "production_data_touched": False,
                "network_used": False,
                "llm_calls": 0,
            },
            "dataset": {
                "rows": args.rows,
                "seed": args.seed,
                "digest": meta.get("dataset_digest"),
                "path": str(db_path),
                "size": db_size(db_path),
            },
            "config": {"iterations": args.iterations, "warmup": args.warmup},
            "timings_ms": timings,
            "payload": payload,
            "memory": {"after_workload": process_memory()},
            "explain_query_plan": explain,
            "checks": checks,
        }
        json_path = out_dir / f"news_scale_{args.rows}_{safe_tag}.json"
        md_path = out_dir / f"news_scale_{args.rows}_{safe_tag}.md"
        json_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        md_lines = [
            f"# WP6 news 规模基准 ({args.rows} rows)",
            "",
            f"- seed: {args.seed} / digest: {meta.get('dataset_digest')}",
            f"- payload: {json.dumps(payload, ensure_ascii=False)}",
            "",
            "| scenario | p50_ms | p95_ms | p99_ms | errors |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for name, s in timings.items():
            md_lines.append(
                f"| {name} | {s.get('p50_ms')} | {s.get('p95_ms')} | {s.get('p99_ms')} | {s.get('errors')} |"
            )
        md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "json": str(json_path),
                    "rows": args.rows,
                    "key_ms": {
                        k: {"p50_ms": v.get("p50_ms"), "p95_ms": v.get("p95_ms")}
                        for k, v in timings.items()
                        if k in (
                            "list_page1", "list_page10", "list_page100", "list_page500",
                            "list_page1000", "detail", "keyword_2char", "keyword_4char",
                            "filter_published_range", "cold_first_call",
                        )
                    },
                    "checks": checks,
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
