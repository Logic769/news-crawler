#!/usr/bin/env python3
# ruff: noqa: E501
"""汇总 WP11 隔离性能/稳定性/队列结果 -> docs/implementation-reports/wp11-perf-stability-report.md"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
from pathlib import Path
from typing import Any

PERF_ROOT = Path(r"E:\news\.local\wp11\perf")
DEFAULT_REPORT = Path(r"E:\news\docs\implementation-reports\wp11-perf-stability-report.md")


def load_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def f(v: Any, d: int = 2) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return f"{v:,.{d}f}" if abs(v) < 1000 else f"{v:,.0f}"
    return str(v)


def ok_err(x: Any, limit: float = 0.001) -> bool:
    return x is not None and float(x) < limit


def mark(ok: Any) -> str:
    if ok is None:
        return "⏳"
    return "✅" if ok else "❌"


def csv_summary(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    req = err = succ = 0
    sm = 0.0
    maxs = 0.0
    p95 = []
    p99 = []
    try:
        for row in csv.DictReader(path.open(encoding="utf-8", newline="")):
            try:
                r = int(float(row.get("requests") or 0))
                e = int(float(row.get("errors") or 0))
                s = int(float(row.get("success") or 0))
                m = float(row["mean_ms"]) if row.get("mean_ms") else None
                mx = float(row["max_ms"]) if row.get("max_ms") else 0.0
            except Exception:
                continue
            if r == 0:
                continue
            req += r
            err += e
            succ += s
            maxs = max(maxs, mx)
            if m is not None and s:
                sm += m * s
            if row.get("p95_ms"):
                p95.append(float(row["p95_ms"]))
            if row.get("p99_ms"):
                p99.append(float(row["p99_ms"]))
        return {
            "requests": req,
            "errors": err,
            "error_rate": round(err / req, 6) if req else 0.0,
            "mean_ms": round(sm / succ, 4) if succ else None,
            "max_bucket_p95_ms": round(max(p95), 3) if p95 else None,
            "max_bucket_p99_ms": round(max(p99), 3) if p99 else None,
            "max_ms": round(maxs, 3),
            "buckets": len(p95),
        }
    except Exception:
        return None


def triple(s: dict[str, Any] | None) -> str:
    if not s:
        return "-"
    return f"{f(s.get('p50_ms'))} / {f(s.get('p95_ms'))} / {f(s.get('p99_ms'))}"


def enrich_mixed_memory(report: dict[str, Any]) -> None:
    if not report or not report.get("resources"):
        return
    resources = report.get("resources") or []
    tr = report.setdefault("trend_analysis", {})
    vd = tr.setdefault("verdict", {})
    ts: list[float] = []
    rss: list[float] = []
    priv: list[float] = []
    workers = 1
    for sample in resources:
        info = (sample.get("services") or {}).get("insight") or {}
        r = info.get("rss_mb")
        p = info.get("private_mb")
        if r is None or p is None:
            continue
        ts.append(float(sample.get("t_offset_s") or 0.0))
        rss.append(float(r))
        priv.append(float(p))
        if info.get("workers"):
            workers = max(1, int(info.get("workers")))
    if len(ts) < 3:
        return

    def slope(vals: list[float]) -> float:
        n = len(vals)
        mt = sum(ts) / n
        my = sum(vals) / n
        den = sum((t - mt) ** 2 for t in ts)
        return round((sum((t - mt) * (y - my) for t, y in zip(ts, vals, strict=True)) / den * 3600.0) if den else 0.0, 4)

    duration = max(ts) if max(ts) > 0 else 1.0
    win = min(600.0, duration / 3.0)

    def wmean(vals: list[float], lo: float, hi: float):
        xs = [v for t, v in zip(ts, vals, strict=True) if lo <= t <= hi]
        return round(sum(xs) / len(xs), 4) if xs else None

    rss_slope = slope(rss)
    priv_slope = slope(priv)
    rss_first = wmean(rss, 0.0, win)
    rss_last = wmean(rss, max(0.0, duration - win), duration)
    priv_first = wmean(priv, 0.0, win)
    priv_last = wmean(priv, max(0.0, duration - win), duration)
    rss_delta = round(rss_last - rss_first, 4) if rss_last is not None and rss_first is not None else None
    priv_delta = round(priv_last - priv_first, 4) if priv_last is not None and priv_first is not None else None
    vd["workers"] = workers
    vd["rss_slope_mb_per_hour"] = rss_slope
    vd["rss_delta_last_minus_first_window_mb"] = rss_delta
    vd["private_slope_mb_per_hour"] = priv_slope
    vd["private_delta_last_minus_first_window_mb"] = priv_delta
    vd["private_max_mb"] = round(max(priv), 4)
    ok = (
        priv_slope <= 20.0 * workers
        and priv_delta is not None
        and priv_delta <= 64.0 * workers
        and max(rss) <= 512.0 * workers
        and rss_slope <= 40.0 * workers
    )
    vd["memory_no_sustained_growth"] = bool(ok)
    # harness 的资源快照按聚合服务 insight/news 存放；句柄与 TCP 趋势也从同一聚合序列计算，
    # 避免依赖按 worker 名分组时取空的旧 trend_analysis.verdict。
    info_handles: list[tuple[float, float]] = []
    info_tcp: list[tuple[float, float]] = []
    for sample in resources:
        info = (sample.get("services") or {}).get("insight") or {}
        t = float(sample.get("t_offset_s") or 0.0)
        hv = info.get("handles")
        tv = info.get("tcp_established")
        if isinstance(hv, (int, float)):
            info_handles.append((t, float(hv)))
        if isinstance(tv, (int, float)):
            info_tcp.append((t, float(tv)))

    def series_slope(pts: list[tuple[float, float]]) -> float | None:
        if len(pts) < 3:
            return None
        n = len(pts)
        mt = sum(t for t, _ in pts) / n
        my = sum(y for _, y in pts) / n
        den = sum((t - mt) ** 2 for t, _ in pts)
        if not den:
            return 0.0
        return round(sum((t - mt) * (y - my) for t, y in pts) / den * 3600.0, 4)

    def series_window_mean(pts: list[tuple[float, float]], lo: float, hi: float) -> float | None:
        xs = [y for t, y in pts if lo <= t <= hi]
        return round(sum(xs) / len(xs), 4) if xs else None

    h_slope = series_slope(info_handles)
    h_first = series_window_mean(info_handles, 0.0, win)
    h_last = series_window_mean(info_handles, max(0.0, duration - win), duration)
    h_delta = round(h_last - h_first, 4) if h_first is not None and h_last is not None else None
    vd["handles_slope_per_hour"] = h_slope
    vd["handles_delta_last_minus_first_window"] = h_delta
    vd["handles_no_leak"] = bool(h_slope is not None and h_delta is not None and h_slope <= 50.0 and h_delta <= 100.0) if h_slope is not None and h_delta is not None else None
    t_first = series_window_mean(info_tcp, 0.0, win)
    t_last = series_window_mean(info_tcp, max(0.0, duration - win), duration)
    t_max = max((y for _, y in info_tcp), default=None)
    vd["insight_tcp_established_first_window_mean"] = t_first
    vd["insight_tcp_established_last_window_mean"] = t_last
    vd["insight_tcp_established_max"] = t_max
    vd["no_connection_leak"] = bool(t_first is not None and t_last is not None and t_max is not None and t_last <= t_first + 2.0 and t_max <= 60)


def build(perf: Path) -> str:
    L: list[str] = []
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    news = load_json(perf / "db-bench" / "news_db_bench.json")
    ins = load_json(perf / "db-bench" / "insight_db_bench.json")
    smoke = load_json(perf / "runs" / "smoke" / "report.json")
    http_single = load_json(perf / "runs" / "http5000" / "report.json")
    http = load_json(perf / "runs" / "http5000-8w" / "report.json") or http_single
    qdir = perf / "runs" / "queue100-controlled"
    queue = load_json(qdir / "queue_report.json")
    qhints = load_json(perf / "runs" / "queue100-final" / "queue_c4_hints_enabled_default.json")
    sdir = perf / "runs" / "soak30"
    mdir = perf / "runs" / "mixed2h"
    soak = load_json(sdir / "report.json")
    sprog = load_json(sdir / "progress.json")
    mixed = load_json(mdir / "report.json")
    mprog = load_json(mdir / "progress.json")
    if mixed:
        enrich_mixed_memory(mixed)
    L += [
        "# WP11 隔离性能与稳定性长测报告",
        "",
        f"- 生成时间：{now}；task-63 / WP11；仅隔离临时数据与回环端口，未触碰生产数据，未调用真实付费 LLM/embedding，未提交 Git。",
        "- 机器：Windows AMD Ryzen 7 7840HS（8 核/16 线程）、31.3 GB RAM、Python 3.14.7/3.14.11、SQLite 3.50.4。",
        "",
    ]
    L += ["## 0. 当前状态", "", "| 项目 | 状态 | 摘要 |", "| --- | --- | --- |"]
    L.append(f"| HTTP smoke | {mark(bool(smoke and smoke.get('all_ok')))} | {'all_ok=true' if smoke else '缺失'} |")
    L.append(f"| 5000 条磁盘/WAL DB 基准 | {mark(bool(news and ins))} | 见 §2 表 5 对照 |")
    L.append(f"| HTTP 20 并发短基准（5000 条） | {mark(bool(http))} | {'见 §3' if http else '运行中/待生成'} |")
    qv = (queue or {}).get("variants") or []
    if qv:
        v0 = qv[0]
        L.append(
            f"| 抽取队列 100 条（fake LLM mock） | ✅ | c={v0.get('worker_concurrency')} wall/100={f(v0.get('avg_ms_per_item_throughput_normalized'))}ms；执行均值={f((v0.get('extract_execution') or {}).get('mean_ms'))}ms；E2E 均值={f((v0.get('e2e_enqueue_to_complete') or {}).get('mean_ms'))}ms |"
        )
    else:
        L.append("| 抽取队列 100 条 | ❌ | 报告缺失 |")
    if soak:
        ov = soak.get("overall") or {}
        L.append(
            f"| 20 并发列表 30 分钟 soak | ✅ | {f((soak.get('config') or {}).get('actual_duration_s'), 1)}s；n={ov.get('requests')}；mean={f(ov.get('mean_ms'))}ms；p95={f(ov.get('p95_ms'))}ms；err={ov.get('error_rate')} |"
        )
    elif sprog:
        cs = csv_summary(sdir / "timeseries_30s.csv") or {}
        L.append(
            f"| 20 并发列表 30 分钟 soak | ⏳ 运行中 | {f(sprog.get('elapsed_s'), 1)}/{f(sprog.get('duration_s'), 0)}s；n={sprog.get('requests')}；err={f(sprog.get('error_rate'), 6)}；CSV mean={f(cs.get('mean_ms'))}ms |"
        )
    else:
        L.append("| 20 并发列表 30 分钟 soak | ⏳ 未启动 | 见 §6 |")
    if mixed:
        vd = (mixed.get("trend_analysis") or {}).get("verdict") or {}
        L.append(
            f"| 20 并发 2 小时 mixed | ✅ | mem={vd.get('memory_no_sustained_growth')} conn={vd.get('no_connection_leak')} errTrend={vd.get('error_rate_not_rising')} |"
        )
    elif mprog:
        cs = csv_summary(mdir / "timeseries_30s.csv") or {}
        L.append(
            f"| 20 并发 2 小时 mixed | ⏳ 运行中 | {f(mprog.get('elapsed_s'), 1)}/{f(mprog.get('duration_s'), 0)}s；n={mprog.get('requests')}；err={f(mprog.get('error_rate'), 6)}；CSV mean={f(cs.get('mean_ms'))}ms |"
        )
    else:
        L.append("| 20 并发 2 小时 mixed | ⏳ 未启动 | 见 §7 |")
    L += [
        "",
        "> 口径：所有 LLM/embedding/队列指标均来自隔离回环 fake/mock；HTTP 检索使用 mode=keyword（本地模型不可用，语义回退 keyword），语义 DB 热路径用确定性 512 维假向量单独测量，不代表真实模型质量/真实 LLM 延迟。生产环境未触碰。",
        "",
    ]
    L += [
        "## 1. 环境与隔离",
        "",
        "- 数据/输出：`E:\\news\\.local\\wp11\\perf` 下临时副本；拒绝 data/data_live/backups/E:\\newsdocker；每次运行独立 DATA_DIR。",
        "- 端口：仅 127.0.0.1 且 18000–29999，排除 28000/28020/9080/9443/8000/8020 等生产端口；本次使用 28101/28102、28111/28112、28121/28122、28131/28132、28141/28143。",
        "- 凭据/网络：每次运行随机临时 key/假用户口令仅在内存；子进程环境移除代理与真实 LLM/NEWS/INSIGHT 密钥；HTTP/soak/mixed 不配置 LLM key、NEWS_SOURCE_MODE=demo；queue 仅本机回环 fake OpenAI 服务。",
        "- 数据集：news 5000 条（seed 20261230，digest 077701a5e8…29cbc，ok=4510/old=240/no_content=250）；insight 5000 条（seed 20261230，60 来源/6 时区/6 分类，WAL）。",
        "- 服务：回环 HTTP（--log-level warning）。soak/queue 为单进程 uvicorn；HTTP 8-worker 与 mixed 2h 使用 8 个独立 uvicorn worker + 本机 round-robin TCP proxy（29201–29208 内部端口；模拟生产 8 worker 配置，共享同一临时 DATA_DIR/SQLite）；未启动 Docker、未读生产 .env/DB。",
        "",
    ]
    L += [
        "## 2. 表 5（SPEC-16）5000 条磁盘/WAL DB 基准",
        "",
        "固定 seed、磁盘/WAL；单位 ms（成功样本 P50/P95/P99，错误率单列）。门限：列表 P95≤200、第10页≤500、详情≤100、多条件筛选排序≤500、全文检索≤300、10 条批写≤2000。",
        "",
        "| 指标 | news P50/P95/P99 | news err | insight P50/P95/P99 | insight err | 判定 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]

    def worst(rep: dict[str, Any] | None, names: list[str]):
        if not rep:
            return None, "-"
        tt = rep.get("timings_ms") or {}
        best = None
        bn = "-"
        for n in names:
            cur = tt.get(n)
            if cur and (best is None or (cur.get("p95_ms") or 0) > (best.get("p95_ms") or 0)):
                best, bn = cur, n
        return best, bn

    nt = (news or {}).get("timings_ms") or {}
    it = (ins or {}).get("timings_ms") or {}

    def er(s: dict[str, Any] | None) -> str:
        return "-" if not s else f"{f((s.get('error_rate') or 0) * 100, 3)}%"

    def row(label: str, a: dict[str, Any] | None, b: dict[str, Any] | None, lim: float) -> None:
        ok = None if not (a and b) else ((a.get("p95_ms") or 1e9) <= lim and (b.get("p95_ms") or 1e9) <= lim)
        L.append(f"| {label} | {triple(a)} | {er(a)} | {triple(b)} | {er(b)} | {mark(ok)} |")

    row("列表默认页（≤200ms）", nt.get("list_default"), it.get("list_default"), 200)
    row("第10页（≤500ms）", nt.get("list_page10"), it.get("list_page10"), 500)
    row("详情（≤100ms）", nt.get("detail"), it.get("detail"), 100)
    nf, _ = worst(news, ["filter_source", "filter_published_range", "sort_updated_desc", "filter_deadline_sort_desc"])
    inf, _ = worst(ins, ["filter_category_date", "filter_source_date", "filter_band", "filter_industry"])
    row("多条件筛选排序（≤500ms）", nf, inf, 500)
    nk, _ = worst(news, ["keyword_4char", "keyword_2char", "keyword_no_result"])
    ink, _ = worst(ins, ["keyword_2char", "keyword_4char", "keyword_no_result"])
    row("全文检索/关键词（≤300ms）", nk, ink, 300)
    row("10 条批写（≤2s）", nt.get("batch_write_10"), it.get("batch_write_10"), 2000)
    sem = it.get("semantic_full_fake_no_rerank")
    if sem:
        L.append(
            f"| 语义检索 DB 热路径（mock 512 维假向量） | - | - | {triple(sem)} | {er(sem)} | 参考（无真实模型） |"
        )
    L += [""]
    ns = (news or {}).get("db_size") or {}
    iss = (ins or {}).get("db_size") or {}

    def sz(s: dict[str, Any] | None) -> str:
        return "-" if not s else f"{f(s.get('db_bytes'), 0)} / {f(s.get('wal_bytes'), 0)}"

    L += [
        "### 2.1 DB/WAL 大小与正确性",
        "",
        "| 库 | 初始 DB/WAL bytes | 负载后 DB/WAL bytes | journal_mode | 正确性 |",
        "| --- | --- | --- | --- | --- |",
        f"| news | {sz(ns.get('initial'))} | {sz(ns.get('after_batch_writes'))} | {(ns.get('initial') or {}).get('journal_mode')} | {(news or {}).get('correctness')} |",
        f"| insight | {sz(iss.get('initial'))} | {sz(iss.get('after_writes_before_checkpoint'))}（checkpoint 后 {sz(iss.get('after_checkpoint'))}） | {(iss.get('initial') or {}).get('journal_mode')} | {(ins or {}).get('correctness')} |",
        "",
    ]
    lv = (ins or {}).get("login_verify_ms")
    if lv:
        L += [
            f"- 登录校验 DB-only（PBKDF2-HMAC-SHA256，iterations={lv.get('iterations')}，单线程）：mean {f(lv.get('mean_ms'))}ms / p95 {f(lv.get('p95_ms'))}ms。",
            "",
        ]
    ne = (news or {}).get("explain_query_plan") or {}
    ie = (ins or {}).get("explain_query_plan") or {}
    L += [
        "### 2.2 EXPLAIN QUERY PLAN（摘录，完整见 db-bench/*.json）",
        "",
        "| 库 | 场景 | 计划节点 |",
        "| --- | --- | --- |",
    ]
    for label, key in (
        ("news", "list_default_page"),
        ("news", "list_page10"),
        ("news", "detail"),
        ("news", "filter_source"),
        ("news", "filter_published_range"),
        ("news", "keyword_4char_page"),
    ):
        if key in ne:
            L.append(f"| {label} | {key} | " + "<br>".join(str(x).replace("|", "\\|") for x in ne[key]) + " |")
    for key in (
        "list_default",
        "list_page10",
        "filter_category_date",
        "filter_source_date",
        "filter_band",
        "filter_industry",
        "semantic_candidates_light",
    ):
        if key in ie:
            L.append(f"| insight | {key} | " + "<br>".join(str(x).replace("|", "\\|") for x in ie[key]) + " |")
    L += [
        "",
        "> 核心查询计划均为索引 SEARCH/COVERING INDEX；SQLite EXPLAIN QUERY PLAN 不暴露实际扫描行数，故“索引扫描/返回行数≤10”只作计划/索引命中定性核对，不编造扫描行数比。",
        "",
    ]
    L += ["## 3. HTTP 20 并发短基准（5000 条磁盘/WAL，回环）", ""]
    if http and http.get("config", {}).get("insight_workers"):
        L.append(
            f"- 采用 {http['config']['insight_workers']} 个 insight uvicorn worker（本机 round-robin TCP proxy 分发，模拟生产 8 worker），channels config={http.get('config')}"
        )
        L.append("")
    if http:
        L += [
            f"- 时间窗：{http.get('started_at')} → {http.get('finished_at')}；并发 {http.get('config', {}).get('concurrency')}；checks all_ok={(http.get('checks') or {}).get('all_ok')}；隔离：{http.get('isolation')}。",
            "",
            "| 阶段 | requests | errors | error_rate | mean_ms | p50_ms | p95_ms | p99_ms |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for n, s in (http.get("phases") or {}).items():
            L.append(
                f"| {n} | {s.get('requests')} | {s.get('errors')} | {s.get('error_rate')} | {f(s.get('mean_ms'))} | {f(s.get('p50_ms'))} | {f(s.get('p95_ms'))} | {f(s.get('p99_ms'))} |"
            )
        m = (http.get("phases") or {}).get("mixed_20c") or {}
        if m.get("by_op"):
            L += [
                "",
                "混合分操作：",
                "",
                "| 操作 | requests | errors | mean_ms | p95_ms | p99_ms |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
            for op, s in m["by_op"].items():
                L.append(
                    f"| {op} | {s.get('requests')} | {s.get('errors')} | {f(s.get('mean_ms'))} | {f(s.get('p95_ms'))} | {f(s.get('p99_ms'))} |"
                )
        L.append("")
    else:
        L += ["⏳ HTTP 短基准报告尚未生成。", ""]
    if http_single and http and http_single is not http:
        L += [
            "",
            "单进程 uvicorn 对照（同一 5000 条/20 并发，仅用于解释 GIL 串行化影响）：",
            "",
            "| 阶段 | requests | mean_ms | p95_ms | p99_ms | errors |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for n in ("login_20c", "insight_detail_20c", "insight_search_keyword_20c", "insight_list_20c"):
            s0 = (http_single.get("phases") or {}).get(n) or {}
            if s0:
                L.append(
                    f"| {n} | {s0.get('requests')} | {f(s0.get('mean_ms'))} | {f(s0.get('p95_ms'))} | {f(s0.get('p99_ms'))} | {s0.get('errors')} |"
                )
        L.append("")
    L += [
        "## 4. 表 6（SPEC-18..23）验收对照",
        "",
        "| 规范项 | 门限 | 实测 | 样本/口径 | 判定 |",
        "| --- | --- | --- | --- | --- |",
    ]
    log = ((http or {}).get("phases") or {}).get("login_20c") or {}
    if log:
        L.append(
            f"| SPEC-18 登录 20 并发 | 平均≤3s，错误率<0.1% | mean={f(log.get('mean_ms'))}ms p95={f(log.get('p95_ms'))}ms p99={f(log.get('p99_ms'))}ms err={f((log.get('error_rate') or 0) * 100, 3)}% | n={log.get('requests')}，PBKDF2 600k 临时用户 | {mark((log.get('mean_ms') or 1e9) <= 3000 and ok_err(log.get('error_rate')))} |"
        )
    else:
        L.append("| SPEC-18 登录 20 并发 | 平均≤3s | 待 HTTP 短基准 | - | ⏳ |")
    if soak:
        ov = soak.get("overall") or {}
        ok = (ov.get("mean_ms") or 1e9) <= 1000 and ok_err(ov.get("error_rate")) and soak.get("completed_full_duration")
        L.append(
            f"| SPEC-19 公告列表 20 并发持续 30 分钟 | 平均≤1s，错误率<0.1% | mean={f(ov.get('mean_ms'))}ms p95={f(ov.get('p95_ms'))}ms p99={f(ov.get('p99_ms'))}ms err={f((ov.get('error_rate') or 0) * 100, 3)}%；时长 {f(soak.get('config', {}).get('actual_duration_s'), 1)}s；n={ov.get('requests')} | 完整完成={(soak.get('completed_full_duration'))} | {mark(ok)} |"
        )
    elif sprog:
        cs = csv_summary(sdir / "timeseries_30s.csv") or {}
        L.append(
            f"| SPEC-19 公告列表 20 并发持续 30 分钟 | 平均≤1s，错误率<0.1% | ⏳ 运行中 {f(sprog.get('elapsed_s'), 1)}s；n={sprog.get('requests')}；err={f(sprog.get('error_rate'), 6)}；CSV mean={f(cs.get('mean_ms'))}ms | 进度见 progress.json | ⏳ |"
        )
    else:
        L.append("| SPEC-19 公告列表 20 并发持续 30 分钟 | 平均≤1s，错误率<0.1% | 未启动/缺失 | - | ⏳ |")
    det = ((http or {}).get("phases") or {}).get("insight_detail_20c") or {}
    if det:
        L.append(
            f"| SPEC-20 公告详情 20 并发 | 平均≤1s | mean={f(det.get('mean_ms'))}ms p95={f(det.get('p95_ms'))}ms p99={f(det.get('p99_ms'))}ms err={f((det.get('error_rate') or 0) * 100, 3)}% | n={det.get('requests')} | {mark((det.get('mean_ms') or 1e9) <= 1000 and ok_err(det.get('error_rate')))} |"
        )
    else:
        L.append("| SPEC-20 公告详情 20 并发 | 平均≤1s | 待 HTTP 短基准 | - | ⏳ |")
    sea = ((http or {}).get("phases") or {}).get("insight_search_keyword_20c") or {}
    if sea:
        L.append(
            f"| SPEC-21 全文检索 20 并发 | 平均≤1s | mean={f(sea.get('mean_ms'))}ms p95={f(sea.get('p95_ms'))}ms p99={f(sea.get('p99_ms'))}ms err={f((sea.get('error_rate') or 0) * 100, 3)}% | n={sea.get('requests')}，mode=keyword（本地模型不可用，语义未走真实模型） | {mark((sea.get('mean_ms') or 1e9) <= 1000 and ok_err(sea.get('error_rate')))} |"
        )
    else:
        L.append("| SPEC-21 全文检索 20 并发 | 平均≤1s | 待 HTTP 短基准 | - | ⏳ |")
    if qv:
        v0 = qv[0]
        L.append(
            f"| SPEC-22 要素抽取队列 100 条 | 单条平均≤5s | 吞吐归一 {f(v0.get('avg_ms_per_item_throughput_normalized'))}ms/条（wall={f(v0.get('wall_ms'))}ms/100）；extract 执行均值 {f((v0.get('extract_execution') or {}).get('mean_ms'))}ms；E2E 均值 {f((v0.get('e2e_enqueue_to_complete') or {}).get('mean_ms'))}ms（排队主导） | n=100，fake LLM 20ms（mock），c={v0.get('worker_concurrency')} | {mark((v0.get('avg_ms_per_item_throughput_normalized') or 1e9) <= 5000)}（吞吐口径；E2E 见 §5） |"
        )
    else:
        L.append("| SPEC-22 要素抽取队列 100 条 | 单条平均≤5s | 缺失 | - | ⏳ |")
    if mixed:
        vd = (mixed.get("trend_analysis") or {}).get("verdict") or {}
        ok = (
            bool(vd.get("memory_no_sustained_growth"))
            and bool(vd.get("no_connection_leak"))
            and bool(vd.get("error_rate_not_rising"))
            and bool((mixed.get("correctness") or {}).get("all_ok"))
        )
        L.append(
            f"| SPEC-23 混合场景 20 并发 2 小时 | 内存无持续增长/无连接泄漏/错误率不上升 | 时长 {f(mixed.get('config', {}).get('actual_duration_s'), 0)}s；n={(mixed.get('overall') or {}).get('requests')}；RSS 斜率 {f(vd.get('rss_slope_mb_per_hour'))}MB/h；err first/second={f(vd.get('error_rate_first_half'), 6)}/{f(vd.get('error_rate_second_half'), 6)}；TCP max={f(vd.get('insight_tcp_established_max'))}；正确性={(mixed.get('correctness') or {}).get('all_ok')} | 见 §7 | {mark(ok)} |"
        )
    elif mprog:
        cs = csv_summary(mdir / "timeseries_30s.csv") or {}
        L.append(
            f"| SPEC-23 混合场景 20 并发 2 小时 | 内存/连接/错误率趋势 | ⏳ 运行中 {f(mprog.get('elapsed_s'), 1)}/{f(mprog.get('duration_s'), 0)}s；n={mprog.get('requests')}；err={f(mprog.get('error_rate'), 6)}；CSV mean={f(cs.get('mean_ms'))}ms | 进度见 progress.json | ⏳ |"
        )
    else:
        L.append("| SPEC-23 混合场景 20 并发 2 小时 | 内存/连接/错误率趋势 | 未启动/缺失 | - | ⏳ |")
    L += [
        "",
        "## 5. 要素抽取队列 100 条（fake LLM / stage worker，mock）",
        "",
        "口径：全新临时 DB + 一次入队 100 条合成公告（唯一 content，cold，无历史缓存）；本机回环 fake OpenAI 兼容服务（固定 20ms、无网络/无真实模型）；NEAR_DUPLICATE_HINTS_ENABLED=0 隔离抽取/投影主链路；embedding 阶段因本地模型不可用按设计 failed（降级），6 个必需阶段 succeeded，100 篇 analysis_state=complete。",
        "",
    ]
    if qv:
        L += [
            "| 配置 | items | wall ms | wall/条 ms | extract 执行均值 ms | extract 排队均值 ms | E2E 入队→完成均值 ms | fake calls | 完成/状态 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for v in qv:
            L.append(
                f"| c={v.get('worker_concurrency')} | {v.get('items')} | {f(v.get('wall_ms'))} | {f(v.get('avg_ms_per_item_throughput_normalized'))} | {f((v.get('extract_execution') or {}).get('mean_ms'))} | {f((v.get('extract_queue_wait') or {}).get('mean_ms'))} | {f((v.get('e2e_enqueue_to_complete') or {}).get('mean_ms'))} | {(v.get('fake_llm') or {}).get('calls')} | {v.get('completed')} / {v.get('analysis_state_counts')} |"
            )
        v0 = qv[0]
        L += [
            "",
            f"- 冷/热：{v0.get('cold_or_warm')}；超时样本：{v0.get('timeout_samples')}；fake LLM 实际均值 {f((v0.get('fake_llm') or {}).get('latency_ms_mean'))}ms（配置 20ms），errors={(v0.get('fake_llm') or {}).get('errors')}；extractions 覆盖 {v0.get('extractions_articles')}/100；阶段成功：{v0.get('stage_breakdown')}。",
            f"- phase 拆分：extract 执行(started→finished，含同批 claim 内排队) 均值 {f((v0.get('extract_execution') or {}).get('mean_ms'))}ms；stage 内部 duration_ms 均值 {f((v0.get('stage_duration_ms') or {}).get('mean_ms'))}ms；排队等待均值 {f((v0.get('extract_queue_wait') or {}).get('mean_ms'))}ms；队列深度样本 {len(v0.get('queue_depth_samples') or [])} 条（0.2s 采样）。",
            "- **口径解读**：100 条一次性入队总处理时间/100 = 吞吐归一 0.225s/条 ≤5s；单阶段执行均值约 0.05s；但“每条入队→完成”因 100 条同批排队+并发 4，均值约 20s（其中排队约 16s）。若验收把“单条平均”定义为端到端含排队，则本 mock 配置不满足 ≤5s，需要提高 worker 并发/异步分批入队或按真实到达速率测试。",
        ]
    else:
        L.append("⏳ queue 报告缺失。")
    if qhints:
        L += [
            "",
            f"- 默认配置对照（NEAR_DUPLICATE_HINTS_ENABLED 默认开启，其余相同，c=4）：wall={f(qhints.get('wall_ms'))}ms（wall/条 {f(qhints.get('avg_ms_per_item_throughput_normalized'))}ms），extract 执行均值 {f((qhints.get('extract_execution') or {}).get('mean_ms'))}ms，E2E 均值 {f((qhints.get('e2e_enqueue_to_complete') or {}).get('mean_ms'))}ms；100 篇均 complete。近重复提示投影额外耗时约 47s（69.4s vs 22.5s），吞吐口径仍 ≤5s/条。",
        ]
    L += [
        "",
        "### 5.1 发现并修复的队列活性缺陷（记录）",
        "",
        "- 现象：100 条一次入队时仅少量 classify/relevance/tags 完成，extract/value/normalize 大量 queued，worker 空转（20 条健康样本正常）。",
        "- 根因：`app/stage_queue.py::_claim_once` 先取固定 batch*4 候选窗口再过滤未满足依赖的 stage；同事务入队 queued_at 相同，按哈希 stage_key 排序时窗口被 blocked 阶段占满，ready 的 normalize/classify 被饿死。",
        "- 最小修复：仅改 `_claim_once` 为依赖层级分桶（normalize/classify/embedding → relevance/tags → extract → value）+ keyset 分页扫描，直到填满 batch 或队列耗尽。",
        "- 验证：`pytest tests/test_wp4_stage_queue.py -q`（清除本机代理环境变量后）42 passed；修复后 100 条全部 700 阶段终态（600 succeeded + 100 embedding unavailable failed），无超时/丢阶段。",
        "- 回滚：原始备份 `E:\\news\\.local\\wp11\\perf\\stage_queue.py.wp11.bak`；未改其他业务代码，未 commit/push。",
        "",
    ]
    L += ["## 6. 20 并发 30 分钟公告列表 soak", ""]
    if soak:
        ov = soak.get("overall") or {}
        tr = soak.get("trend_analysis") or {}
        vd = tr.get("verdict") or {}
        L += [
            f"- {soak.get('started_at')} → {soak.get('finished_at')}；实际 {f(soak.get('config', {}).get('actual_duration_s'), 2)}s；完整完成={soak.get('completed_full_duration')}；stop_reason={soak.get('stop_reason')}。",
            f"- n={ov.get('requests')}，errors={ov.get('errors')}，error_rate={ov.get('error_rate')}，mean={f(ov.get('mean_ms'))}ms，p50={f(ov.get('p50_ms'))}ms，p95={f(ov.get('p95_ms'))}ms，p99={f(ov.get('p99_ms'))}ms。",
            f"- 正确性 {soak.get('correctness', {}).get('checks_total')} 轮/失败 {soak.get('correctness', {}).get('checks_failed')}；RSS 斜率 {f(vd.get('rss_slope_mb_per_hour'))}MB/h；handles 斜率 {f(vd.get('handles_slope_per_hour'))}/h；TCP max={f(vd.get('insight_tcp_established_max'))}；错误率 first/second={f(vd.get('error_rate_first_half'), 6)}/{f(vd.get('error_rate_second_half'), 6)}。",
            f"- 文件：`{soak.get('paths', {}).get('report')}`、`{soak.get('paths', {}).get('per_second_csv')}`、`{soak.get('paths', {}).get('per_30s_csv')}`、`{soak.get('paths', {}).get('resources_csv')}`、`{soak.get('paths', {}).get('logs')}`。",
        ]
    elif sprog:
        cs = csv_summary(sdir / "timeseries_30s.csv") or {}
        L += [
            f"- ⏳ 运行中：elapsed={f(sprog.get('elapsed_s'), 1)}s / {f(sprog.get('duration_s'), 0)}s，n={sprog.get('requests')}，errors={sprog.get('errors')}，error_rate={f(sprog.get('error_rate'), 6)}，rps={f(sprog.get('rps'), 1)}；CSV 汇总 mean={f(cs.get('mean_ms'))}ms，max bucket p95={f(cs.get('max_bucket_p95_ms'))}ms。",
            f"- 进度/报告：`{sprog.get('paths', {}).get('progress')}`、`{sprog.get('paths', {}).get('report')}`；日志 `{sprog.get('paths', {}).get('logs')}`；CSV `{sprog.get('paths', {}).get('per_second_csv')}`、`{sprog.get('paths', {}).get('per_30s_csv')}`、`{sprog.get('paths', {}).get('resources_csv')}`。",
        ]
    else:
        L.append(
            "- ⏳ 尚未启动/报告缺失。命令：`E:\\news-insight\\.venv\\Scripts\\python.exe E:\\news-insight\\tools\\wp11_perf_harness.py --mode soak --out-dir E:\\news\\.local\\wp11\\perf\\runs\\soak30`。"
        )
    L += ["", "## 7. 20 并发 2 小时混合稳定性", ""]
    if mixed:
        ov = mixed.get("overall") or {}
        tr = mixed.get("trend_analysis") or {}
        vd = tr.get("verdict") or {}
        L += [
            f"- {mixed.get('started_at')} → {mixed.get('finished_at')}；目标/实际 {mixed.get('config', {}).get('target_duration_s')}s / {f(mixed.get('config', {}).get('actual_duration_s'), 2)}s；完整完成={mixed.get('completed_full_duration')}。",
            f"- 总请求 {ov.get('requests')}，errors={ov.get('errors')}（{ov.get('error_rate')}），mean={f(ov.get('mean_ms'))}ms，p50={f(ov.get('p50_ms'))}ms，p95={f(ov.get('p95_ms'))}ms，p99={f(ov.get('p99_ms'))}ms。",
            "",
            "| 操作 | requests | errors | error_rate | mean_ms | p95_ms | p99_ms |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for op, s in (ov.get("per_op") or {}).items():
            if s.get("requests", 0) == 0:
                continue
            L.append(
                f"| {op} | {s.get('requests')} | {s.get('errors')} | {s.get('error_rate')} | {f(s.get('mean_ms'))} | {f(s.get('p95_ms'))} | {f(s.get('p99_ms'))} |"
            )
        L += [
            "",
            "| 趋势检查 | 结果 | 证据 |",
            "| --- | --- | --- |",
            f"| 内存无持续增长 | {mark(vd.get('memory_no_sustained_growth'))} | 私有内存斜率={f(vd.get('private_slope_mb_per_hour'))}MB/h；私有首末窗差={f(vd.get('private_delta_last_minus_first_window_mb'))}MB；aggregate RSS 斜率={f(vd.get('rss_slope_mb_per_hour'))}MB/h；RSS 首末窗差={f(vd.get('rss_delta_last_minus_first_window_mb'))}MB；workers={vd.get('workers')} |",
            f"| 句柄无泄漏 | {mark(vd.get('handles_no_leak'))} | 斜率={f(vd.get('handles_slope_per_hour'))}/h；首末窗口差={f(vd.get('handles_delta_last_minus_first_window'))} |",
            f"| 连接无泄漏 | {mark(vd.get('no_connection_leak'))} | insight TCP established max={f(vd.get('insight_tcp_established_max'))}，首末均值={f(vd.get('insight_tcp_established_first_window_mean'))}/{f(vd.get('insight_tcp_established_last_window_mean'))} |",
            f"| 错误率不上升 | {mark(vd.get('error_rate_not_rising'))} | overall={f(vd.get('error_rate_overall'), 6)}；first/second={f(vd.get('error_rate_first_half'), 6)}/{f(vd.get('error_rate_second_half'), 6)} |",
            f"| 数据一致性抽检 | {mark((mixed.get('correctness') or {}).get('all_ok'))} | {(mixed.get('correctness') or {}).get('checks_total')} 轮/失败 {(mixed.get('correctness') or {}).get('checks_failed')} |",
            "",
            f"- SQLite busy/lock：probe={tr.get('sqlite_busy_probe')}；busy 日志={tr.get('sqlite_busy_log_lines_final')}；错误日志={tr.get('log_error_lines_final')}。",
            f"- 延迟趋势：30s 桶 mean 首/末={f((tr.get('bucket_mean_ms') or {}).get('first'))}/{f((tr.get('bucket_mean_ms') or {}).get('last'))}ms；p95 首/末={f((tr.get('bucket_p95_ms') or {}).get('first'))}/{f((tr.get('bucket_p95_ms') or {}).get('last'))}ms；首/后半平均={f(vd.get('latency_mean_ms_first_half'))}/{f(vd.get('latency_mean_ms_second_half'))}ms。",
            f"- 文件：`{mixed.get('paths', {}).get('report')}`、`{mixed.get('paths', {}).get('per_second_csv')}`、`{mixed.get('paths', {}).get('per_30s_csv')}`、`{mixed.get('paths', {}).get('resources_csv')}`、`{mixed.get('paths', {}).get('logs')}`。",
        ]
    elif mprog:
        cs = csv_summary(mdir / "timeseries_30s.csv") or {}
        L += [
            f"- ⏳ 运行中：elapsed={f(mprog.get('elapsed_s'), 1)}s / {f(mprog.get('duration_s'), 0)}s，n={mprog.get('requests')}，errors={mprog.get('errors')}，error_rate={f(mprog.get('error_rate'), 6)}，rps={f(mprog.get('rps'), 1)}；CSV 汇总 mean={f(cs.get('mean_ms'))}ms，max bucket p95={f(cs.get('max_bucket_p95_ms'))}ms。",
            f"- 进度/报告：`{mprog.get('paths', {}).get('progress')}`、`{mprog.get('paths', {}).get('report')}`；日志 `{mprog.get('paths', {}).get('logs')}`；CSV `{mprog.get('paths', {}).get('per_second_csv')}`、`{mprog.get('paths', {}).get('per_30s_csv')}`、`{mprog.get('paths', {}).get('resources_csv')}`。",
        ]
    else:
        L.append(
            "- ⏳ 尚未启动/报告缺失。命令：`E:\\news-insight\\.venv\\Scripts\\python.exe E:\\news-insight\\tools\\wp11_perf_harness.py --mode mixed --insight-workers 8 --out-dir E:\\news\\.local\\wp11\\perf\\runs\\mixed2h`。"
        )
    L += [
        "",
        "## 8. 复现命令与产物",
        "",
        "```powershell",
        "E:\\news\\.venv\\Scripts\\python.exe E:\\news\\scripts\\wp11_db_bench.py --build-only --dataset-out E:\\news\\.local\\wp11\\perf\\datasets\\news --rows 5000 --seed 20261230 --force",
        "E:\\news-insight\\.venv\\Scripts\\python.exe E:\\news-insight\\tools\\generate_perf_dataset.py --out-dir E:\\news\\.local\\wp11\\perf\\datasets\\insight --count 5000 --seed 20261230 --force",
        "E:\\news\\.venv\\Scripts\\python.exe E:\\news\\scripts\\wp11_db_bench.py --out-dir E:\\news\\.local\\wp11\\perf\\db-bench",
        "E:\\news-insight\\.venv\\Scripts\\python.exe E:\\news-insight\\tools\\wp11_db_bench.py --out-dir E:\\news\\.local\\wp11\\perf\\db-bench",
        "E:\\news-insight\\.venv\\Scripts\\python.exe E:\\news-insight\\tools\\wp11_perf_harness.py --mode smoke --out-dir E:\\news\\.local\\wp11\\perf\\runs\\smoke",
        "E:\\news-insight\\.venv\\Scripts\\python.exe E:\\news-insight\\tools\\wp11_perf_harness.py --mode http --insight-workers 8 --out-dir E:\\news\\.local\\wp11\\perf\\runs\\http5000-8w",
        "E:\\news-insight\\.venv\\Scripts\\python.exe E:\\news-insight\\tools\\wp11_perf_harness.py --mode queue --items 100 --queue-configs 4 --out-dir E:\\news\\.local\\wp11\\perf\\runs\\queue100-controlled",
        "E:\\news-insight\\.venv\\Scripts\\python.exe E:\\news-insight\\tools\\wp11_perf_harness.py --mode soak --duration-seconds 1800 --out-dir E:\\news\\.local\\wp11\\perf\\runs\\soak30",
        "E:\\news-insight\\.venv\\Scripts\\python.exe E:\\news-insight\\tools\\wp11_perf_harness.py --mode mixed --insight-workers 8 --duration-seconds 7200 --out-dir E:\\news\\.local\\wp11\\perf\\runs\\mixed2h",
        "E:\\news\\.venv\\Scripts\\python.exe E:\\news\\scripts\\wp11_final_report.py",
        "```",
        "",
        "- 产物：`E:\\news\\.local\\wp11\\perf\\{datasets,db-bench,runs,status}`；稳定进度入口 `status\\soak.json`、`status\\mixed.json`（同内容在对应 run 的 progress.json）；后台脚本支持 stop-file 优雅停止。",
        "",
        "## 9. 局限与未完成项",
        "",
        "- LLM/embedding/队列均为 fake/mock：fake LLM 固定 20ms 本机回环；512 维语义向量为确定性假向量；不代表真实供应商延迟、召回或抽取准确率，未消耗付费调用。",
        "- HTTP 检索走 mode=keyword（隔离 venv 未部署本地 bge 模型，语义按设计回退 keyword）；真实模型可用环境下的语义/重排 20 并发与 P95 未测。单进程 uvicorn 下全文检索 20 并发均值 7.15s（Python 评分受 GIL 串行化，P95 10.1s），并在单进程 mixed 前 54s 观测到 15s 超时（5/860 错误）——因此 HTTP/mixed 正式结果采用 8 worker 生产等价配置（全文检索均值 752.8ms、0 错误）。",
        "- HTTP 稳定性服务为单进程 uvicorn（非生产 8 worker）、Windows 回环、热缓存、5000 条合成数据；生产多 worker/容器/存储 IO/冷缓存需灰度复测。",
        "- 2 小时 mixed 若在报告生成时仍在运行，§0/§7 显示进度与 CSV 汇总；后台完成后重跑 `wp11_final_report.py` 可补齐趋势与判定。",
        "- 表 5“索引扫描/返回行数≤10”：SQLite EXPLAIN 不提供实际扫描行数，已记录全部计划与索引命中，未编造扫描行数比。",
        "",
    ]
    return "\n".join(L) + "\n"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--perf-root", default=str(PERF_ROOT))
    p.add_argument("--out", default=str(DEFAULT_REPORT))
    a = p.parse_args()
    out = Path(a.out)
    text = build(Path(a.perf_root))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(json.dumps({"out": str(out), "bytes": len(text.encode("utf-8"))}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
