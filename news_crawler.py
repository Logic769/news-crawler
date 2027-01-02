"""Multi-site news crawler built on GNE.

Workflow:
1. Read site definitions from a JSON config file.
2. Fetch each site's list page(s) and parse title / URL / publish time.
3. Keep only articles published within the last N days.
4. Fetch every article page and extract title/content with GNE,
   falling back to headless Chrome (Playwright) when needed.
5. Save results into SQLite and skip URLs already seen.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import datetime as dt
import hashlib
import ipaddress
import json
import logging
import os
import random
import re
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

import lxml.html
from lxml import etree

import analysis_contract
import article_archive
import reconcile_outbox
from gne import GeneralNewsExtractor
from gne.netguard import UnsafeUrlError, ensure_url_allowed
from html_sanitize import sanitize_body_html
from outbox import (
    DrainConfig,
    drain_outbox,
    list_dead_events,
    parse_retry_after,
    plan_replay_dead,
    replay_dead_events,
)
from url_extract import (
    BROWSER_FALLBACK_HTTP_CODES,
    MIN_CONTENT_LENGTH,
    close_thread_browser,
    content_is_error_page,
    content_is_too_short,
    extract_from_html,
    fetch_html,
    fetch_html_with_browser,
    normalize_images_for_update,
)

LOG = logging.getLogger("news_crawler")

DEFAULT_SOURCES_FILE = "sources.json"
DEFAULT_DB_FILE = "news.db"
# 锁等待时长与 sqlite3.connect(timeout=...) 保持一致，避免 PRAGMA 把
# 30s 的连接超时悄悄压成 5s（并发写时更早报 database is locked）。
DB_BUSY_TIMEOUT_MS = 30000
SCHEMA_VERSION = 14
# HTTP 200 返回错误页时 no_content 行的 error 文案（dedupe_articles.py 复用）。
ERROR_PAGE_MESSAGE = "页面为错误页（HTTP 200 返回错误页）"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS articles (
    article_id   TEXT,
    source       TEXT NOT NULL,
    url          TEXT NOT NULL,
    list_title   TEXT,
    title        TEXT,
    publish_time TEXT,
    -- 真实时刻（UTC，YYYY-MM-DD HH:MM:SS）：混时区站点按墙钟比较会错位，
    -- 统一存 UTC 供时间过滤；publish_time 仍是站点本地墙钟，供展示与排序。
    publish_time_utc TEXT,
    -- 发布时间来源与原始文本：xpath/labeled_text/meta/text/video_meta/detail/list，便于排查站点改版。
    publish_time_source TEXT,
    publish_time_raw TEXT,
    -- 列表页给出的日期，用于与详情日期交叉校验。
    list_publish_time TEXT,
    -- 标题来源：article_title_xpath / gne_default。
    title_source TEXT,
    -- 项目申报列表特化：截止时间与申报状态（news 站点为 NULL）。
    -- deadline 存站点本地墙钟，deadline_raw 存列表原文。
    deadline     TEXT,
    deadline_raw TEXT,
    project_status TEXT,
    timezone     TEXT,
    author       TEXT,
    content      TEXT,
    content_length INTEGER,
    -- 正文内容指纹（sha256，忽略空白差异），用于同站点多 URL 指向同一内容时去重。
    content_hash TEXT,
    -- v13：跨服务分析输入指纹（news-analysis-input-v1），与上面去重用的
    -- content_hash 语义分离；历史行迁移时保持 NULL，由新写入/补偿回填。
    analysis_hash TEXT,
    analysis_hash_version TEXT,
    last_run_id  TEXT,
    raw_content  TEXT,
    -- 清洗后的正文 HTML（白名单标签/属性），供前端富文本渲染；历史行补列后为 NULL。
    body_html    TEXT,
    images       TEXT,
    status       TEXT NOT NULL,
    error        TEXT,
    first_seen_at TEXT,
    updated_at   TEXT,
    PRIMARY KEY (source, url)
);

CREATE INDEX IF NOT EXISTS idx_articles_source
    ON articles(source);
CREATE INDEX IF NOT EXISTS idx_articles_status
    ON articles(status);
CREATE INDEX IF NOT EXISTS idx_articles_publish_time
    ON articles(publish_time);
-- 查询性能覆盖索引由 _PERFORMANCE_INDEX_SQL 建（见 init_db 的迁移事务），
-- 不写在这里：executescript 会隐式提交，放进 SCHEMA_SQL 会让建索引落在
-- BEGIN IMMEDIATE 之外，多进程并发首启老库时可能撞上 database is locked。

CREATE TABLE IF NOT EXISTS crawl_jobs (
    id          TEXT PRIMARY KEY,
    type        TEXT NOT NULL,
    status      TEXT NOT NULL,
    payload     TEXT NOT NULL,
    result      TEXT,
    error       TEXT,
    created_at  TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_crawl_jobs_status
    ON crawl_jobs(status);
CREATE INDEX IF NOT EXISTS idx_crawl_jobs_created_at
    ON crawl_jobs(created_at);
CREATE INDEX IF NOT EXISTS idx_crawl_jobs_dedupe
    ON crawl_jobs(type, payload, status);

-- v13 WP3：运行账本、来源状态、调度状态与 outbox（只存指针/hash，不存正文）。
CREATE TABLE IF NOT EXISTS crawl_runs (
    run_id            TEXT PRIMARY KEY,
    namespace         TEXT NOT NULL DEFAULT 'news',
    schedule_key      TEXT,
    trigger           TEXT NOT NULL,
    trigger_ref       TEXT,
    started_at        TEXT NOT NULL,
    finished_at       TEXT,
    status            TEXT NOT NULL,
    exit_code         INTEGER,
    days              INTEGER,
    since             TEXT,
    cutoff_at         TEXT,
    force             INTEGER NOT NULL DEFAULT 0,
    workers           INTEGER,
    limit_per_source  INTEGER,
    planned_sources   INTEGER NOT NULL DEFAULT 0,
    source_ok         INTEGER NOT NULL DEFAULT 0,
    source_failed     INTEGER NOT NULL DEFAULT 0,
    source_skipped    INTEGER NOT NULL DEFAULT 0,
    counts_json       TEXT NOT NULL DEFAULT '{}',
    error_category    TEXT,
    error_summary     TEXT,
    missed_slots_json TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crawl_run_sources (
    run_id            TEXT NOT NULL,
    source            TEXT NOT NULL,
    started_at        TEXT,
    finished_at       TEXT,
    status            TEXT NOT NULL,
    list_pages        INTEGER NOT NULL DEFAULT 0,
    stop_reason       TEXT,
    entries_seen      INTEGER NOT NULL DEFAULT 0,
    processed         INTEGER NOT NULL DEFAULT 0,
    counts_json       TEXT NOT NULL DEFAULT '{}',
    attempts          INTEGER NOT NULL DEFAULT 1,
    error_category    TEXT,
    error_summary     TEXT,
    duration_ms       INTEGER,
    PRIMARY KEY (run_id, source)
);

CREATE TABLE IF NOT EXISTS crawl_source_state (
    source                TEXT PRIMARY KEY,
    last_attempt_at       TEXT,
    last_success_at       TEXT,
    consecutive_failures  INTEGER NOT NULL DEFAULT 0,
    next_earliest_at      TEXT,
    last_error_category   TEXT,
    updated_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scheduler_state (
    job_name              TEXT PRIMARY KEY,
    last_scheduled_for    TEXT,
    last_started_at       TEXT,
    last_finished_at      TEXT,
    last_run_id           TEXT,
    next_retry_at         TEXT,
    consecutive_failures  INTEGER NOT NULL DEFAULT 0,
    updated_at            TEXT NOT NULL,
    outbox_route_active   INTEGER NOT NULL DEFAULT 0,
    last_outbox_readiness_json TEXT,
    last_outbox_gate_at   TEXT
);

CREATE TABLE IF NOT EXISTS article_outbox (
    seq               INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id          TEXT NOT NULL UNIQUE,
    namespace         TEXT NOT NULL DEFAULT 'news',
    run_id            TEXT,
    origin            TEXT NOT NULL DEFAULT 'crawl',
    article_id        TEXT NOT NULL,
    source            TEXT NOT NULL,
    content_hash      TEXT NOT NULL,
    hash_version      TEXT NOT NULL,
    body_content_hash TEXT,
    input_parts_json  TEXT NOT NULL DEFAULT '{}',
    article_updated_at TEXT NOT NULL,
    change_kind       TEXT NOT NULL,
    payload_version   INTEGER NOT NULL DEFAULT 1,
    status            TEXT NOT NULL DEFAULT 'pending',
    attempts          INTEGER NOT NULL DEFAULT 0,
    next_attempt_at   TEXT,
    lease_owner       TEXT,
    lease_until       TEXT,
    last_error_code   TEXT,
    last_error_summary TEXT,
    first_attempt_at  TEXT,
    last_error_kind   TEXT,
    last_http_status  INTEGER,
    payload_bytes     INTEGER,
    dead_at           TEXT,
    replay_count      INTEGER NOT NULL DEFAULT 0,
    last_replay_at    TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    delivered_at      TEXT
);
""" + article_archive.SCHEMA_SQL


# 查询性能覆盖索引。放在迁移事务内执行，新建库（user_version=0）同样会走到，
# 与老库升级路径一致，避免两条路径建出不同的索引集合。
# - (status, publish_time DESC, source, url)：列表分页。没有它时 SQLite 要取出
#   全部 status='ok' 的行再 TEMP B-TREE 排序（10 万行实测 220ms），有它之后
#   索引本身即最终顺序，实测 0.1ms。
# - (source, publish_time DESC, updated_at DESC, timezone, status)：/v1/sources
#   的分组与相关子查询，10 万行实测 3.8s → 56ms。
_PERFORMANCE_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_articles_status_published "
    "ON articles(status, publish_time DESC, source, url)",
    "CREATE INDEX IF NOT EXISTS idx_articles_source_cover "
    "ON articles(source, publish_time DESC, updated_at DESC, timezone, status)",
    # order=updated_desc 的列表分页：没有它时 SQLite 取全部 status='ok' 行再
    # TEMP B-TREE 全表排序；有它之后索引本身即最终顺序。
    "CREATE INDEX IF NOT EXISTS idx_articles_status_updated "
    "ON articles(status, updated_at DESC, source, url)",
    # v6：时间过滤改用 publish_time_utc；放迁移事务内建，老库先 ALTER 补列再建索引。
    "CREATE INDEX IF NOT EXISTS idx_articles_publish_time_utc "
    "ON articles(publish_time_utc)",
    # v8：项目申报公告按 deadline 排序/过滤（项目行 publish_time 为空）。
    "CREATE INDEX IF NOT EXISTS idx_articles_deadline "
    "ON articles(deadline)",
    # v11：同站点内容指纹去重（查找已入库的同内容 ok 行）。
    "CREATE INDEX IF NOT EXISTS idx_articles_source_content_hash "
    "ON articles(source, content_hash)",
    # v12：init_db 每次启动检查指纹缺口时只扫描真正缺指纹的行，避免全表扫描。
    "CREATE INDEX IF NOT EXISTS idx_articles_content_hash_gap "
    "ON articles(content_hash) "
    "WHERE content_hash IS NULL AND content IS NOT NULL AND content <> ''",
    # v13：/v1/articles/changes 的 updated_at 兜底游标稳定排序 + 分析指纹查询。
    "CREATE INDEX IF NOT EXISTS idx_articles_updated_keyset "
    "ON articles(status, updated_at, article_id)",
    "CREATE INDEX IF NOT EXISTS idx_articles_analysis_hash "
    "ON articles(analysis_hash)",
    # WP8（索引 DDL，无 schema 版本变更）：项目申报 deadline 排序（表达式与
    # query_articles 的 ORDER BY 逐字一致，
    # 默认排空值在后），DESC/ASC 各一条避免升序仍需 TEMP B-TREE。
    "CREATE INDEX IF NOT EXISTS idx_articles_status_deadline "
    "ON articles(status, (NULLIF(deadline, '') IS NULL), deadline DESC, source, url)",
    "CREATE INDEX IF NOT EXISTS idx_articles_status_deadline_asc "
    "ON articles(status, (NULLIF(deadline, '') IS NULL), deadline ASC, source, url)",
    # WP8（索引 DDL，无 schema 版本变更）：时间过滤 COUNT 的现代段
    # （publish_time_utc 非空）按 status 精确范围计数；
    # 历史回退行（UTC 为空）仍走墙钟比较，语义与原 OR 条件保持等价。
    # 现代索引做成部分索引，避免 SQLite 在只有 status 条件的 COUNT/LIKE 查询上
    # 误选更宽的 (status, publish_time_utc) 索引导致关键词计数退化。
    "CREATE INDEX IF NOT EXISTS idx_articles_status_utc "
    "ON articles(status, publish_time_utc) "
    "WHERE publish_time_utc IS NOT NULL",
    # 历史行（NULL/空串 UTC）单独覆盖索引，让历史段计数只扫描缺口行而不线性
    # 回表扫现代行；条件表达式与 query_articles 历史段逐字一致。
    "CREATE INDEX IF NOT EXISTS idx_articles_status_utc_legacy "
    "ON articles(status, publish_time, publish_time_utc) "
    "WHERE COALESCE(publish_time_utc, '') = ''",
    # source + 时间范围：source 放在首列、时间在第二列，使指定 source 时直接
    # 定位该来源再走时间范围（status 作尾列覆盖过滤），避免回表扫描时间范围内
    # 全部来源的现代行；历史缺口同样为 source 前缀覆盖索引。
    "CREATE INDEX IF NOT EXISTS idx_articles_source_utc_status "
    "ON articles(source, publish_time_utc, status) "
    "WHERE publish_time_utc IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_articles_source_legacy_utc_status "
    "ON articles(source, publish_time, status, publish_time_utc) "
    "WHERE COALESCE(publish_time_utc, '') = ''",
    # v13：运行账本与 outbox 查询/claim 索引。
    "CREATE INDEX IF NOT EXISTS idx_crawl_runs_started ON crawl_runs(started_at)",
    "CREATE INDEX IF NOT EXISTS idx_crawl_runs_status ON crawl_runs(status, started_at)",
    "CREATE INDEX IF NOT EXISTS idx_crawl_run_sources_source "
    "ON crawl_run_sources(source, finished_at)",
    "CREATE INDEX IF NOT EXISTS idx_article_outbox_pending "
    "ON article_outbox(status, next_attempt_at, seq)",
    "CREATE INDEX IF NOT EXISTS idx_article_outbox_article "
    "ON article_outbox(namespace, article_id, seq)",
    # /v1/articles、详情与 /v1/articles/changes(updated_since) 的
    # correlated MAX(seq) 只按 article_id 关联，不带 namespace；上面的
    # (namespace, article_id, seq) 因前导列不匹配无法服务该子查询，
    # SQLite 会对外层每一行全表扫描 article_outbox。单独补 (article_id, seq)
    # 覆盖索引让子查询走 SEARCH ... USING COVERING INDEX。
    "CREATE INDEX IF NOT EXISTS idx_article_outbox_article_seq "
    "ON article_outbox(article_id, seq)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_article_outbox_active "
    "ON article_outbox(namespace, article_id, content_hash, hash_version) "
    "WHERE status IN ('pending', 'inflight')",
    # v14（WP2）：dead 可观察查询（status, dead_at, seq）。
    "CREATE INDEX IF NOT EXISTS idx_article_outbox_dead "
    "ON article_outbox(status, dead_at, seq)",
)


def now_iso() -> str:
    return dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def article_id_for(source: str, url: str) -> str:
    """Return a stable, URL-safe article id derived from source + url."""
    digest = hashlib.sha256(f"{source}\x1f{url}".encode()).hexdigest()
    return digest[:32]


def content_hash_for(title: str | None, content: str | None) -> str:
    """正文内容指纹（sha256）：同站点多个 URL 指向同一内容时据此去重。

    正文不足 MIN_CONTENT_LENGTH 时信息量太低，单独用正文哈希容易把不同文章
    共用的短模板/占位文本误判为重复，因此短正文要求标题也完全相同才生成
    指纹；空正文返回空串（不参与去重）。
    """
    body = clean_text(content)
    if not body:
        return ""
    if len(body) < MIN_CONTENT_LENGTH:
        head = clean_title(title)
        if not head:
            return ""
        material = f"{head}\x1f{body}"
    else:
        material = body
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def sync_article_analysis_state(
    conn: sqlite3.Connection,
    source: str,
    url: str,
    *,
    run_id: str | None = None,
    origin: str = "crawl",
    namespace: str | None = None,
    emit_outbox: bool = True,
) -> dict[str, Any] | None:
    """Refresh analysis_hash and enqueue a pointer-only outbox event in-transaction.

    Callers must already have written the article row in the current transaction.
    The outbox never stores title/body/content: only ids, hashes, timestamps and
    per-part hashes. Non-ok rows do not emit analysis events.
    """
    row = conn.execute(
        "SELECT article_id, source, title, list_title, content, raw_content, "
        "publish_time, publish_time_utc, content_hash, analysis_hash, "
        "analysis_hash_version, status, updated_at "
        "FROM articles WHERE source = ? AND url = ?",
        (source, url),
    ).fetchone()
    if row is None or row[11] != "ok":
        return None
    ns = analysis_contract.validate_namespace(
        namespace if namespace is not None else analysis_contract.get_namespace()
    )
    article_id = str(row[0] or article_id_for(source, url))
    snapshot = analysis_contract.compute_analysis_snapshot(
        namespace=ns,
        source=source,
        title=row[2],
        list_title=row[3],
        content=row[4],
        raw_content=row[5],
        publish_time=row[6],
        publish_time_utc=row[7],
    )
    new_hash = str(snapshot["content_hash"])
    new_version = str(snapshot["hash_version"])
    old_hash = row[9]
    old_version = row[10]
    body_content_hash = str(row[8] or "")
    parts_json = json.dumps(
        snapshot["input_parts"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    conn.execute(
        "UPDATE articles SET analysis_hash = ?, analysis_hash_version = ?, "
        "last_run_id = COALESCE(?, last_run_id) WHERE source = ? AND url = ?",
        (new_hash, new_version, run_id, source, url),
    )
    if not emit_outbox:
        return {**snapshot, "event_seq": None}
    now = analysis_contract.format_utc()
    # 历史行可能没有 updated_at；outbox.article_updated_at 为 NOT NULL，缺失时
    # 用事件写入时刻兜底，不改写 articles.updated_at 本身。
    article_updated_at = row[12] or now
    active = conn.execute(
        "SELECT seq FROM article_outbox WHERE namespace = ? AND article_id = ? "
        "AND content_hash = ? AND hash_version = ? "
        "AND status IN ('pending', 'inflight') ORDER BY seq LIMIT 1",
        (ns, article_id, new_hash, new_version),
    ).fetchone()
    if active is not None:
        seq = int(active[0])
        conn.execute(
            "UPDATE article_outbox SET body_content_hash = ?, input_parts_json = ?, "
            "article_updated_at = ?, updated_at = ?, run_id = COALESCE(?, run_id) "
            "WHERE seq = ?",
            (
                body_content_hash,
                parts_json,
                article_updated_at,
                now,
                run_id,
                seq,
            ),
        )
        return {**snapshot, "event_seq": seq}
    if old_hash == new_hash and old_version == new_version:
        existing = conn.execute(
            "SELECT 1 FROM article_outbox WHERE namespace = ? AND article_id = ? "
            "AND content_hash = ? AND hash_version = ? AND status = 'delivered' LIMIT 1",
            (ns, article_id, new_hash, new_version),
        ).fetchone()
        if existing is not None:
            return {**snapshot, "event_seq": None}
    any_event = conn.execute(
        "SELECT 1 FROM article_outbox WHERE namespace = ? AND article_id = ? LIMIT 1",
        (ns, article_id),
    ).fetchone()
    change_kind = "created" if any_event is None else "changed"
    event_id = analysis_contract.new_id()
    try:
        cursor = conn.execute(
            "INSERT INTO article_outbox ("
            "event_id, namespace, run_id, origin, article_id, source, content_hash, "
            "hash_version, body_content_hash, input_parts_json, article_updated_at, "
            "change_kind, payload_version, status, attempts, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?)",
            (
                event_id,
                ns,
                run_id,
                origin,
                article_id,
                source,
                new_hash,
                new_version,
                body_content_hash,
                parts_json,
                article_updated_at,
                change_kind,
                analysis_contract.PAYLOAD_VERSION,
                now,
                now,
            ),
        )
        seq = int(cursor.lastrowid or 0)
    except sqlite3.IntegrityError:
        # A concurrent writer created the active event for the same version;
        # fold our snapshot into that row instead of duplicating the event.
        existing_active = conn.execute(
            "SELECT seq FROM article_outbox WHERE namespace = ? AND article_id = ? "
            "AND content_hash = ? AND hash_version = ? "
            "AND status IN ('pending', 'inflight') ORDER BY seq LIMIT 1",
            (ns, article_id, new_hash, new_version),
        ).fetchone()
        if existing_active is None:
            raise
        seq = int(existing_active[0])
        conn.execute(
            "UPDATE article_outbox SET body_content_hash = ?, input_parts_json = ?, "
            "article_updated_at = ?, updated_at = ? WHERE seq = ?",
            (body_content_hash, parts_json, article_updated_at, now, seq),
        )
    return {**snapshot, "event_seq": seq}


def find_duplicate_target(
    conn: sqlite3.Connection,
    source: str,
    url: str,
    title: str | None,
    content: str | None,
) -> tuple[str, str]:
    """计算内容指纹并查找同站点的规范行，返回 (content_hash, 规范行 URL)。

    规范行是同一 source 下 content_hash 相同、状态为 ok 且 rowid 最小的一行：
    老库里已存在的多份重复内容在 --force 重抓时会稳定收敛到最早入库的那条，
    与本次处理顺序无关。当前 URL 本身就是规范行（或尚无规范行）时第二个
    返回值为空串，表示正常入库为 ok。
    """
    content_hash = content_hash_for(title, content)
    if not content_hash:
        return "", ""
    row = conn.execute(
        "SELECT url FROM articles WHERE source = ? AND content_hash = ? "
        "AND status = 'ok' ORDER BY rowid LIMIT 1",
        (source, content_hash),
    ).fetchone()
    if row is None:
        # 混合版本运行期间，旧写入者改正文后触发器会把指纹清成 NULL（本轮
        # 初始化之后产生的缺口）：按当前正文重算同站点缺口行并比对，命中即
        # 修复指纹并作为规范行参与裁决，避免同一正文再落一个 ok。
        gap_rows = conn.execute(
            "SELECT rowid, url, title, list_title, content FROM articles "
            "WHERE source = ? AND status = 'ok' AND content_hash IS NULL "
            "AND content IS NOT NULL AND content <> '' ORDER BY rowid",
            (source,),
        ).fetchall()
        for gap_rowid, gap_url, gap_title, gap_list_title, gap_content in gap_rows:
            if content_hash_for(gap_title or gap_list_title, gap_content) == content_hash:
                conn.execute(
                    "UPDATE articles SET content_hash = ? WHERE rowid = ?",
                    (content_hash, gap_rowid),
                )
                row = (gap_url,)
                break
    if row is None or str(row[0]) == url:
        return content_hash, ""
    return content_hash, str(row[0])


@contextlib.contextmanager
def write_transaction(conn: sqlite3.Connection):
    """Run a block inside one serialized write transaction.

    使用 BEGIN IMMEDIATE 先取得写锁，保证「查规范行 → 写入」不会被其他
    连接（API 作业或另一个 crawler 进程）穿插；连接已在事务中时退化为
    SAVEPOINT，不替调用方提交外层事务。
    """
    if conn.in_transaction:
        conn.execute("SAVEPOINT news_write")
        try:
            yield
        except BaseException:
            conn.execute("ROLLBACK TO news_write")
            conn.execute("RELEASE news_write")
            raise
        conn.execute("RELEASE news_write")
        return
    analysis_contract.begin_immediate_with_retry(conn)
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def get_timezone(name: str | None):
    if not name:
        return dt.datetime.now().astimezone().tzinfo
    try:
        return ZoneInfo(name)
    except Exception:
        return dt.datetime.now().astimezone().tzinfo


def resolve_timezone_name(
    value: Any,
    fallback: str,
    *,
    site_name: str | None = None,
    origin: str = "config",
    log_level: int = logging.WARNING,
) -> str:
    """把配置里的时区名归一为可用值：空串与非法名都回退 ``fallback``。

    ``get_timezone()`` 对空名和非法名都会静默回落到运行环境本地时区，配置写错
    时同一批数据的日期解析、墙钟格式化与 UTC 换算会落到不同口径（容器 TZ=UTC
    与站点实际时区可能差 8 小时），因此加载配置时就把名字定死，后续各环节
    拿到的永远是同一个可用时区。

    ``origin`` 区分值的来源：``config``（站点/顶层配置）与 ``row``（入库行内的
    ``articles.timezone``）。行内脏值是历史数据问题，排障时不该让人去改配置，
    因此文案单独说明。``log_level`` 供只读路径降噪（``should_skip_stored`` 每轮
    都会检查所有 ``old`` 行，重复告警没有意义，真正的修复发生在刷新那一轮）。
    """
    name = str(value or "").strip()
    if not name:
        return fallback
    try:
        ZoneInfo(name)
    except Exception:
        if origin == "row":
            if site_name:
                LOG.log(
                    log_level,
                    "站点 %r 的行内 timezone %r 无效，回退为 %r",
                    site_name,
                    name,
                    fallback,
                )
            else:
                LOG.log(log_level, "行内 timezone %r 无效，回退为 %r", name, fallback)
        elif site_name:
            LOG.log(
                log_level,
                "站点 %r 的 timezone %r 无效，回退为 %r",
                site_name,
                name,
                fallback,
            )
        else:
            LOG.log(log_level, "顶层 timezone %r 无效，回退为 %r", name, fallback)
        return fallback
    return name


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


# 只清理常见 HTML 标签名，避免把标题里真的出现的“A < B > C”当成标签删掉。
# 多字母标签名（br/p/div/…）不会出现在普通标题里，带不带属性都直接删。
_TAG_LITERAL_RE = re.compile(
    # 尖括号后必须紧跟标签名：真标签几乎不写 "< br >"，而标题里的
    # "a < b > c" 这类比较表达式都带空格，这样就不会把两者混淆。
    # 属性窗口不设上限：[^<>] 已排除尖括号，`*` 后接 `/?>` 是线性匹配，
    # 不会回溯爆炸；限长（原 40 字符）会漏掉带长 style 的标签，留下半截开标签。
    r"</?(?:br|p|div|span|strong|em|sub|sup)(?:\s[^<>]*)?/?>",
    re.IGNORECASE,
)
# 单字母标签（b/i/u/a）与数学比较式 "A <B> C" 形状完全相同，分两步删：
# 1) 成对的无属性写法 "<b>加粗</b>" 只保留中间文本；
# 2) 其余带属性、自闭和或孤立的结束标签仍然删掉（"<b class=x>"、"</b>"）。
_PAIRED_LETTER_TAG_RE = re.compile(r"<([biua])>([^<>]*)</\1>", re.IGNORECASE)
_LETTER_TAG_RE = re.compile(
    r"</[biua]>|<[biua]\s[^<>]*/?>|<[biua]/>",
    re.IGNORECASE,
)


def clean_title(value: Any) -> str:
    """清理标题里的字面量 HTML 标签。

    部分站点把标题写在 HTML 属性里（例如 `<div title="…"></div>`），属性值
    中的 `<br>` 不会被浏览器解析，会被原样抓出来；这类标记不是正文内容，
    直接删掉而不是压成空格，避免「填报 正式申报书」这种断词。
    """
    text = clean_text(value)
    if not text:
        return ""
    text = _PAIRED_LETTER_TAG_RE.sub(r"\2", text)
    text = _TAG_LITERAL_RE.sub("", text)
    return clean_text(_LETTER_TAG_RE.sub("", text))


def has_explicit_year(value: Any) -> bool:
    """判断日期文本是否自带年份（含解析器支持的两位年份）。"""
    text = clean_text(value)
    if re.search(r"(?:19|20)\d{2}", text):
        return True
    # parse_datetime 支持 18-03-08 / 18年3月8日 这类两位年份，
    # 不能把它们当成缺年份的月日再补一次年。
    return bool(
        re.search(
            r"(?<!\d)\d{2}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}\s*日?(?!\d)",
            text,
        )
    )


def is_yearless_month_day(value: Any) -> bool:
    """是否是需要按基准年份补齐的“月日”文本。

    “昨天”“3小时前”等相对时间已由 parse_datetime 解析为完整日期，
    不能因为文本里没有年份就清空；带两位年份的日期也不算缺年份。
    """
    text = clean_text(value)
    if not text or has_explicit_year(text):
        return False
    if re.search(r"刚刚|昨天|前天|\d+\s*(?:分钟|小时|天)前", text):
        return False
    return bool(
        re.search(r"(?<!\d)\d{1,2}\s*[-/.月]\s*\d{1,2}\s*日?", text)
    )


# 详情抽取器报告的来源 -> 落库展示用的三档来源。
# 解析型来源（meta/json_ld/time_tag）统一归为 meta，避免暴露内部实现细节。
_PUBLISH_SOURCE_MAP = {
    "xpath": "xpath",
    "labeled_text": "labeled_text",
    "meta": "meta",
    "json_ld": "meta",
    "time_tag": "meta",
    "text": "text",
    "video_meta": "video_meta",
}


def publish_source_for(raw: str) -> str:
    """Map a GNE publish-time source to the stored publish_time_source value."""
    return _PUBLISH_SOURCE_MAP.get(raw, "detail" if raw else "")


def parse_datetime(
    value: Any,
    date_format: str | None = None,
    timezone_name: str = "Asia/Shanghai",
    *,
    allow_year_adjust: bool = True,
    reference_year: int | None = None,
    allow_future: bool = False,
) -> dt.datetime | None:
    """Parse common Chinese news date strings into an aware datetime."""
    text = clean_text(value)
    if not text:
        return None

    tz = get_timezone(timezone_name)
    now = dt.datetime.now(tz)

    def _finalize(parsed: dt.datetime) -> dt.datetime | None:
        """Reject (or optionally shift) a future date, regardless of parse path."""
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        if parsed > now + dt.timedelta(days=1):
            # 截止时间允许位于未来：项目申报公告的“11月30日”就是未来日期，
            # 不能按新闻发布时间回退到上一年。
            if allow_future:
                return parsed
            if not allow_year_adjust:
                return None
            # 文本里自带年份时不能减一年：列表页若给出 2026-11-14 这类
            # 明确未来日期，减成 2025 会被误判为 old 并永久跳过。
            # 无年份的月日（09-30）才按“去年”回退。
            if has_explicit_year(text):
                LOG.warning("日期 %r 晚于当前时间，保留其显式年份", text)
                return parsed
            try:
                return parsed.replace(year=parsed.year - 1)
            except ValueError:
                return None
        return parsed

    # ISO8601 带显式时区（Z / +08:00 / +0800）必须先处理：下面的通用日期正则
    # 会先命中日期时间部分并把尾部的时区偏移丢掉，再套用站点时区，导致
    # “2026-08-26T10:30:00+08:00”被当作本地墙钟时间而偏移被吞。这里解析出
    # 真正的偏移量并返回带正确 tzinfo 的时间，避免把绝对时刻算错。
    iso_tz = re.search(
        r"(?P<y>20\d{2})-(?P<mo>\d{1,2})-(?P<d>\d{1,2})"
        r"[T ](?P<h>\d{1,2}):(?P<mi>\d{1,2})"
        r"(?::(?P<s>\d{1,2})(?:\.(?P<frac>\d{1,6}))?)?"
        r"(?P<tz>Z|z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)\b",
        text,
    )
    if iso_tz:
        offset = iso_tz.group("tz")
        frac = iso_tz.group("frac") or ""
        micro = int(frac.ljust(6, "0")) if frac else 0
        try:
            if offset in ("Z", "z"):
                parsed_tz: dt.tzinfo = dt.timezone.utc
            else:
                sign = 1 if offset[0] == "+" else -1
                digits = offset[1:].replace(":", "")
                parsed_tz = dt.timezone(
                    sign
                    * dt.timedelta(hours=int(digits[:2]), minutes=int(digits[2:4]))
                )
            return _finalize(dt.datetime(
                int(iso_tz.group("y")),
                int(iso_tz.group("mo")),
                int(iso_tz.group("d")),
                int(iso_tz.group("h")),
                int(iso_tz.group("mi")),
                int(iso_tz.group("s") or 0),
                micro,
                tzinfo=parsed_tz,
            ))
        except ValueError:
            pass

    if "刚刚" in text or text.lower() == "now":
        return now

    relative = re.search(r"(\d+)\s*(分钟|小时|天)前", text)
    if relative:
        number = int(relative.group(1))
        unit = relative.group(2)
        if unit == "分钟":
            return now - dt.timedelta(minutes=number)
        if unit == "小时":
            return now - dt.timedelta(hours=number)
        return now - dt.timedelta(days=number)

    if "昨天" in text:
        return now - dt.timedelta(days=1)
    if "前天" in text:
        return now - dt.timedelta(days=2)

    if date_format:
        fmt_has_year = "%Y" in date_format or "%y" in date_format or "%G" in date_format
        parsed = None
        try:
            parsed = dt.datetime.strptime(text, date_format)
        except ValueError:
            # %m-%d/%m%d 这类无年份格式按 1900 年解析，非闰年 0229 会在
            # 上方 strptime 里先抛错，走不到年份替换；用闰年 2000 做基准。
            if not fmt_has_year:
                try:
                    parsed = dt.datetime.strptime(f"2000-{text}", f"%Y-{date_format}")
                except ValueError:
                    parsed = None
        if parsed is not None:
            if not fmt_has_year:
                year = reference_year if reference_year is not None else now.year
                try:
                    parsed = parsed.replace(year=year)
                except ValueError:
                    return None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=tz)
            return _finalize(parsed)

    # Day-first format used by some university sites: 04 2026.09
    day_first = re.search(
        r"(?<!\d)(\d{1,2})\s+(20\d{2})\.(\d{1,2})"
        r"(?:\s+(\d{1,2}):(\d{2}))?",
        text,
    )
    if day_first:
        try:
            parsed = dt.datetime(
                int(day_first.group(2)),
                int(day_first.group(3)),
                int(day_first.group(1)),
                int(day_first.group(4) or 0),
                int(day_first.group(5) or 0),
                tzinfo=tz,
            )
        except ValueError:
            pass
        else:
            return _finalize(parsed)

    # Full year: 2026-08-26 / 2026年8月26日 / 2026-08-26 10:30:00
    full = re.search(
        r"(?<!\d)((?:19|20)\d{2}|\d{2})[-/年.](\d{1,2})[-/月.](\d{1,2})"
        r"(?:日)?(?:[ T]+(\d{1,2})[:：](\d{1,2})(?::(\d{1,2}))?)?",
        text,
    )
    if full:
        year = int(full.group(1))
        if year < 100:
            year += 2000
        try:
            parsed = dt.datetime(
                year,
                int(full.group(2)),
                int(full.group(3)),
                int(full.group(4) or 0),
                int(full.group(5) or 0),
                int(full.group(6) or 0),
                tzinfo=tz,
            )
        except ValueError:
            return None
        return _finalize(parsed)

    # Month/day only: 08-26 / 8月26日 / 08-26 10:30
    short = re.search(
        r"(?<!\d)(\d{1,2})[-/月.](\d{1,2})(?:日)?"
        r"(?:[ T]+(\d{1,2})[:：](\d{1,2})(?::(\d{1,2}))?)?",
        text,
    )
    if short:
        year = reference_year if reference_year is not None else now.year
        try:
            parsed = dt.datetime(
                year,
                int(short.group(1)),
                int(short.group(2)),
                int(short.group(3) or 0),
                int(short.group(4) or 0),
                int(short.group(5) or 0),
                tzinfo=tz,
            )
        except ValueError:
            return None
        return _finalize(parsed)

    try:
        return _finalize(dt.datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        return None


def align_yearless_datetime(
    value: dt.datetime,
    reference: dt.datetime,
    timezone_name: str = "Asia/Shanghai",
) -> dt.datetime | None:
    """用可信基准日期的前后年份补齐无年份日期，月日与时分来自 *value*。"""
    tz = get_timezone(timezone_name)
    # 无 tzinfo 的 datetime 按站点本地墙钟解释，不依赖进程系统时区。
    local_value = value.replace(tzinfo=tz) if value.tzinfo is None else value.astimezone(tz)
    local_reference = (
        reference.replace(tzinfo=tz) if reference.tzinfo is None else reference.astimezone(tz)
    )
    # 无年份日期可能是跨年的：列表日期在 1 月初、详情页写“12月28日”，
    # 或列表日期在年末、详情页写次年“01月05日”。因此前后各一年都尝试，
    # 取离基准最近的合法结果，避免把真实发布时间静默换成列表日期。
    candidates: list[tuple[float, dt.datetime]] = []
    for year in (
        local_reference.year - 1,
        local_reference.year,
        local_reference.year + 1,
    ):
        candidate = (
            f"{year:04d}-{local_value.month:02d}-{local_value.day:02d} "
            f"{local_value.hour:02d}:{local_value.minute:02d}:{local_value.second:02d}"
        )
        parsed = parse_datetime(candidate, None, timezone_name, allow_year_adjust=False)
        if parsed is None:
            continue
        distance = abs((parsed - local_reference).total_seconds())
        candidates.append((distance, parsed))
    if not candidates:
        return None
    return min(candidates, key=lambda item: item[0])[1]


def parse_yearless_around(
    raw: str,
    reference: dt.datetime,
    timezone_name: str = "Asia/Shanghai",
) -> dt.datetime | None:
    """按基准日期前后年份解析无年份月日，取离基准最近的合法结果。

    parse_datetime(..., reference_year=基准年) 遇到“列表日期在 1 月初、
    详情写去年 12 月”时，会先构造出未来日期并返回 None；这里前后各一年都尝试，
    取离基准最近的合法结果，避免详情时刻与来源被列表日期整体替代。
    """
    tz = get_timezone(timezone_name)
    local_reference = (
        reference.replace(tzinfo=tz) if reference.tzinfo is None else reference.astimezone(tz)
    )
    candidates: list[tuple[float, dt.datetime]] = []
    for year in (
        local_reference.year,
        local_reference.year - 1,
        local_reference.year + 1,
    ):
        parsed = parse_datetime(
            raw,
            None,
            timezone_name,
            allow_year_adjust=False,
            reference_year=year,
        )
        if parsed is None:
            continue
        candidates.append((abs((parsed - local_reference).total_seconds()), parsed))
    if not candidates:
        return None
    return min(candidates, key=lambda item: item[0])[1]


def _project_status_closed(value: str) -> bool:
    """列表状态是否明确表示已截止，用于无年份截止时间的年份推断。

    判定忽略内部空白（`已 截止`/全角空格/NBSP），落库的 `project_status` 仍保留原文。
    """
    text = re.sub(r"\s+", "", clean_text(value))
    return any(
        token in text for token in ("已截止", "已结束", "已过期", "报名结束", "已关闭")
    )


def parse_deadline_after(
    raw: str,
    fmt: str | None,
    reference: dt.datetime,
    timezone_name: str = "Asia/Shanghai",
    *,
    allow_past: bool = False,
    not_before: dt.datetime | None = None,
    not_after: dt.datetime | None = None,
) -> dt.datetime | None:
    """无年份截止时间按基准年取最近合法年份：默认不早于 reference，
    allow_past 时不晚于 reference。

    例：2026-12-20 发布“1月15日截止”应解析为 2027-01-15，而不是已过去的
    2026-01-15；有明确年份的文本直接按 parse_datetime 处理。

    allow_past=True 用于列表已明确标注“已截止”的行：截止时间必须已经
    过去，取不晚于 reference 的最近年份，避免把 2026-11 列表里的
    “10月01日 / 已截止”推成 2027-10-01。此时可用 not_before/not_after
    限定可信窗口（通常是列表发布日期到抓取时刻，not_before 缺失时只约束
    上界；仅 allow_past=True 时生效）：区间内没有候选时返回 None，不猜年份
    （落库时 deadline 留空、只保留 deadline_raw 原文）。

    fmt 不含 %Y/%y（如 %m%d）时同样按基准年补齐：strptime 会把缺失年份
    填成 1900，不能直接交给通用解析。
    """
    text = clean_text(raw)
    if not text:
        return None
    # 原文自带年份时年份可信，不参与基准年推断。
    if has_explicit_year(text):
        return parse_datetime(
            text, fmt, timezone_name, allow_year_adjust=False, allow_future=True
        )
    fmt_has_year = bool(fmt and re.search(r"%[Yy]", fmt))
    # 不是“月日”形态、且格式本身含年份（或未配置格式）：按普通解析。
    if not is_yearless_month_day(text) and (not fmt or fmt_has_year):
        return parse_datetime(
            text, fmt, timezone_name, allow_year_adjust=False, allow_future=True
        )
    tz = get_timezone(timezone_name)
    local_reference = (
        reference.replace(tzinfo=tz)
        if reference.tzinfo is None
        else reference.astimezone(tz)
    )
    def _local(value: dt.datetime) -> dt.datetime:
        return value.replace(tzinfo=tz) if value.tzinfo is None else value.astimezone(tz)

    lower = _local(not_before).date() if (allow_past and not_before is not None) else None
    upper = (
        _local(not_after).date()
        if (allow_past and not_after is not None)
        else local_reference.date()
    )
    candidates: list[dt.datetime] = []
    # 闰日（2 月 29 日）可能隔两年才出现，多试到第三个后续年份；
    # allow_past 还要回看四年，否则“已截止 + 2月29日”在非闰年附近会解析失败。
    # 已截止且给了 not_before/not_after 时，候选年份必须覆盖整个可信区间
    # （发布日期可能距抓取时刻超过三年），否则选不到区间上界附近的年份。
    if allow_past:
        first_year = min(
            local_reference.year - 4, lower.year if lower is not None else local_reference.year
        )
        last_year = max(local_reference.year + 3, upper.year)
        years = range(first_year, last_year + 1)
    else:
        # 参考日期在闰年 2 月 29 日之后时，下一个合法闰日可能在第 4 年。
        years = range(local_reference.year, local_reference.year + 5)
    for year in years:
        parsed = parse_datetime(
            text,
            fmt,
            timezone_name,
            allow_year_adjust=False,
            reference_year=year,
            allow_future=True,
        )
        if parsed is not None:
            candidates.append(parsed)

    if allow_past:
        if not_before is not None or not_after is not None:
            windowed = [
                candidate
                for candidate in candidates
                if (lower is None or candidate.date() >= lower)
                and (upper is None or candidate.date() <= upper)
            ]
            return max(windowed) if windowed else None
        past = [
            candidate
            for candidate in candidates
            if candidate.date() <= local_reference.date()
        ]
        return max(past) if past else None
    future = [
        candidate
        for candidate in candidates
        if candidate.date() >= local_reference.date()
    ]
    if not future:
        return None
    return min(future)


def format_publish_time(value: dt.datetime, timezone_name: str) -> str:
    """Format an aware datetime as the site local wall clock."""
    tz = get_timezone(timezone_name)
    if value.tzinfo is None:
        value = value.replace(tzinfo=tz)
    return value.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")


def publish_time_to_utc(publish_time: str, timezone_name: str) -> str:
    """把站点本地墙钟发布时间换算成 UTC 墙钟串（YYYY-MM-DD HH:MM:SS）。

    混时区站点若直接按 publish_time 墙钟字符串比较，边界会错位；统一换算
    为 UTC 后可在 SQL 里做同口径过滤。无法解析或缺时区时返回空串。
    """
    text = str(publish_time or "").strip()
    tz_name = str(timezone_name or "").strip()
    if not text or not tz_name:
        return ""
    try:
        parsed = dt.datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=get_timezone(tz_name))
    return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Add columns/indexes introduced after the first schema version."""
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    columns = {row[1] for row in conn.execute("PRAGMA table_info(articles)")}
    indexes = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
    }
    trigger_names = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
    }
    table_names = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    outbox_columns = {row[1] for row in conn.execute("PRAGMA table_info(article_outbox)")}
    scheduler_columns = {row[1] for row in conn.execute("PRAGMA table_info(scheduler_state)")}
    outbox_required_columns = {
        "first_attempt_at",
        "last_error_kind",
        "last_http_status",
        "payload_bytes",
        "dead_at",
        "replay_count",
        "last_replay_at",
    }
    scheduler_required_columns = {
        "outbox_route_active",
        "last_outbox_readiness_json",
        "last_outbox_gate_at",
    }
    required_tables = {
        "crawl_runs",
        "crawl_run_sources",
        "crawl_source_state",
        "scheduler_state",
        "article_outbox",
    }
    # 只有“版本号到位、列齐全、性能索引齐全”才跳过迁移：手工改库、降级、
    # 中途异常都可能让 user_version 已置位而结构缺失，此时早退会让后续
    # INSERT/SELECT 报错或让查询退化成全表排序。
    required_indexes = {sql.split("INDEX IF NOT EXISTS ")[1].split(" ")[0]
                        for sql in _PERFORMANCE_INDEX_SQL}
    # article_id 唯一索引与 crawl_jobs 去重索引同样是结构的一部分：缺了它们
    # 早退会让 article_id 失去唯一约束、作业去重失效，因此一并校验。
    required_indexes |= {"idx_articles_article_id", "idx_crawl_jobs_dedupe"}
    # 正文非空但 content_hash 为 NULL 才需要回填；回填后无法生成指纹的行
    # （短正文且无标题）写空串作为「已计算、不参与去重」的标记，避免每次
    # 启动都把这类行当成缺口、反复全表扫描并重跑回填。
    has_hash_gap = bool(
        "content_hash" in columns
        and conn.execute(
            "SELECT 1 FROM articles WHERE content_hash IS NULL "
            "AND content IS NOT NULL AND content <> '' LIMIT 1"
        ).fetchone()
    )
    if (
        version >= SCHEMA_VERSION
        and {
            "article_id",
            "timezone",
            "raw_content",
            "body_html",
            "content_length",
            "publish_time_utc",
            "publish_time_source",
            "publish_time_raw",
            "list_publish_time",
            "title_source",
            "deadline",
            "deadline_raw",
            "project_status",
            "content_hash",
            "analysis_hash",
            "analysis_hash_version",
            "last_run_id",
        } <= columns
        and required_tables <= table_names
        and required_indexes <= indexes
        and "trg_articles_content_hash_sync" in trigger_names
        and not has_hash_gap
        and outbox_required_columns <= outbox_columns
        and scheduler_required_columns <= scheduler_columns
    ):
        return
    if "article_id" not in columns:
        conn.execute("ALTER TABLE articles ADD COLUMN article_id TEXT")
    if "timezone" not in columns:
        conn.execute("ALTER TABLE articles ADD COLUMN timezone TEXT")
    # v4：正文保留段落换行。content 仍是 clean_text 归一化后的单行文本，
    # raw_content 存 GNE 原始版本；老库只补列，不自动回填（原文已不可得）。
    if "raw_content" not in columns:
        conn.execute("ALTER TABLE articles ADD COLUMN raw_content TEXT")
    # v5：列表接口用 content_length 列避免读整段正文 blob；老库补列后回填。
    if "content_length" not in columns:
        conn.execute("ALTER TABLE articles ADD COLUMN content_length INTEGER")
    # v6：publish_time_utc 存真实时刻（UTC），修复混时区按墙钟过滤的错位。
    if "publish_time_utc" not in columns:
        conn.execute("ALTER TABLE articles ADD COLUMN publish_time_utc TEXT")
    # v7：记录发布时间/标题来源，供站点质量统计与问题排查；老行保持 NULL。
    for column in ("publish_time_source", "publish_time_raw", "list_publish_time", "title_source"):
        if column not in columns:
            conn.execute(f"ALTER TABLE articles ADD COLUMN {column} TEXT")
    # v8：项目申报列表特化，截止时间与申报状态；新闻站点保持 NULL。
    for column in ("deadline", "deadline_raw", "project_status"):
        if column not in columns:
            conn.execute(f"ALTER TABLE articles ADD COLUMN {column} TEXT")
    # v9：正文 HTML 富文本。只补列，历史行不回填（原文已不可得）。
    if "body_html" not in columns:
        conn.execute("ALTER TABLE articles ADD COLUMN body_html TEXT")
    # v11：正文内容指纹（同站点多 URL 指向同一内容时去重）；老库补列后回填。
    if "content_hash" not in columns:
        conn.execute("ALTER TABLE articles ADD COLUMN content_hash TEXT")
    # v13：分析输入指纹与最近运行 ID；历史行保持 NULL，不在迁移里全表重算。
    for column in ("analysis_hash", "analysis_hash_version", "last_run_id"):
        if column not in columns:
            conn.execute(f"ALTER TABLE articles ADD COLUMN {column} TEXT")

    # v14（WP2）：outbox dead 可观察/重放字段与 scheduler readiness 门禁状态。
    # 只做 additive ALTER；article_outbox.payload_version 旧值不改写。
    for column, ddl in (
        ("first_attempt_at", "TEXT"),
        ("last_error_kind", "TEXT"),
        ("last_http_status", "INTEGER"),
        ("payload_bytes", "INTEGER"),
        ("dead_at", "TEXT"),
        ("replay_count", "INTEGER NOT NULL DEFAULT 0"),
        ("last_replay_at", "TEXT"),
    ):
        if column not in outbox_columns:
            conn.execute(f"ALTER TABLE article_outbox ADD COLUMN {column} {ddl}")
    for column, ddl in (
        ("outbox_route_active", "INTEGER NOT NULL DEFAULT 0"),
        ("last_outbox_readiness_json", "TEXT"),
        ("last_outbox_gate_at", "TEXT"),
    ):
        if column not in scheduler_columns:
            conn.execute(f"ALTER TABLE scheduler_state ADD COLUMN {column} {ddl}")
    # 历史 dead 行（若有）一次性补 dead_at=updated_at；非 dead 行保持 NULL。
    conn.execute(
        "UPDATE article_outbox SET dead_at = COALESCE(dead_at, updated_at) "
        "WHERE status = 'dead' AND dead_at IS NULL"
    )

    # 分批回填，避免大库一次性 fetchall 占满内存；仍在同一事务内，保证
    # article_id 全部回填后才会置位 user_version。用 rowid 键集分页而不是
    # 边读游标边改同一张表：后者会让游标在 UPDATE 过程中看到被改动的行，
    # 在不同 SQLite 计划下可能漏读或重复扫描。
    last_rowid = -1
    while True:
        batch = conn.execute(
            "SELECT rowid, source, url FROM articles "
            "WHERE (article_id IS NULL OR article_id = '') AND rowid > ? "
            "ORDER BY rowid LIMIT 2000",
            (last_rowid,),
        ).fetchall()
        if not batch:
            break
        conn.executemany(
            "UPDATE articles SET article_id = ? WHERE rowid = ?",
            [(article_id_for(source, url), rowid) for rowid, source, url in batch],
        )
        last_rowid = batch[-1][0]
    # 回填 content_length（只在列为 NULL 时算一次；正文为 NULL 的行保持 NULL）。
    conn.execute(
        "UPDATE articles SET content_length = length(content) "
        "WHERE content_length IS NULL AND content IS NOT NULL"
    )
    # 回填 content_hash（v11）：按行内标题与正文计算，空正文的行保持 NULL；
    # 无法生成指纹的行（短正文且无标题）写空串，标记已计算过。
    last_rowid = -1
    while True:
        batch = conn.execute(
            "SELECT rowid, title, list_title, content FROM articles "
            "WHERE content_hash IS NULL "
            "AND content IS NOT NULL AND content <> '' AND rowid > ? "
            "ORDER BY rowid LIMIT 2000",
            (last_rowid,),
        ).fetchall()
        if not batch:
            break
        updates = [
            (content_hash_for(title or list_title, content), rowid)
            for rowid, title, list_title, content in batch
        ]
        conn.executemany(
            "UPDATE articles SET content_hash = ? WHERE rowid = ?", updates
        )
        last_rowid = batch[-1][0]
    # v12：旧版本程序（v10）可能绕过指纹约定改写正文而保留旧 content_hash。
    # 仅在从旧版本升级时一次性校验非空指纹与当前正文/有效标题是否一致，
    # 不一致则重算；之后由 trg_articles_content_hash_sync 触发器在正文或
    # 短正文有效标题变化且指纹未同步时将 content_hash 置 NULL，回到 v11 的
    # 增量缺口回填路径，避免已升级库每次启动都全表重算。
    if version < 12:
        last_rowid = -1
        while True:
            batch = conn.execute(
                "SELECT rowid, title, list_title, content, content_hash FROM articles "
                "WHERE content IS NOT NULL AND content <> '' "
                "AND content_hash IS NOT NULL AND rowid > ? "
                "ORDER BY rowid LIMIT 2000",
                (last_rowid,),
            ).fetchall()
            if not batch:
                break
            updates = []
            for rowid, title, list_title, content, stored_hash in batch:
                computed = content_hash_for(title or list_title, content)
                if computed != stored_hash:
                    updates.append((computed, rowid))
            if updates:
                conn.executemany(
                    "UPDATE articles SET content_hash = ? WHERE rowid = ?", updates
                )
            last_rowid = batch[-1][0]
    # 回填 publish_time_utc：按每行自己的 timezone 换算，缺 timezone 的行保持
    # NULL（查询侧对 NULL 回退旧的墙钟比较，行为与升级前一致）。
    last_rowid = -1
    while True:
        batch = conn.execute(
            "SELECT rowid, publish_time, timezone FROM articles "
            "WHERE (publish_time_utc IS NULL OR publish_time_utc = '') "
            "AND publish_time IS NOT NULL AND publish_time <> '' "
            "AND timezone IS NOT NULL AND timezone <> '' AND rowid > ? "
            "ORDER BY rowid LIMIT 2000",
            (last_rowid,),
        ).fetchall()
        if not batch:
            break
        updates = []
        for rowid, publish_time, tz_name in batch:
            utc = publish_time_to_utc(publish_time, tz_name)
            if utc:
                updates.append((utc, rowid))
        if updates:
            conn.executemany(
                "UPDATE articles SET publish_time_utc = ? WHERE rowid = ?", updates
            )
        last_rowid = batch[-1][0]
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_articles_article_id "
        "ON articles(article_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_crawl_jobs_dedupe "
        "ON crawl_jobs(type, payload, status)"
    )
    # 查询性能索引（v3 引入）：老库升级时补建；新建库 user_version=0 同样走这里。
    for statement in _PERFORMANCE_INDEX_SQL:
        conn.execute(statement)
    # v12：任何写入者（包括只认识 v10 的旧版本程序）改了正文却没同步
    # content_hash 时，把指纹清回 NULL，避免旧指纹把不同正文误判为重复；
    # 短正文的指纹还包含标题，标题变化同样需要失效。
    conn.execute("DROP TRIGGER IF EXISTS trg_articles_content_hash_sync")
    conn.execute(
        "CREATE TRIGGER trg_articles_content_hash_sync "
        "AFTER UPDATE OF content, title, list_title ON articles "
        "WHEN NEW.content_hash IS OLD.content_hash AND ("
        "NEW.content IS NOT OLD.content OR ("
        "length(COALESCE(NEW.content, '')) < 100 AND "
        "COALESCE(NULLIF(NEW.title, ''), NEW.list_title) IS NOT "
        "COALESCE(NULLIF(OLD.title, ''), OLD.list_title))) "
        "BEGIN UPDATE articles SET content_hash = NULL WHERE rowid = NEW.rowid; END"
    )
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _ensure_wal(conn: sqlite3.Connection) -> None:
    """Switch to WAL once, tolerating concurrent first-start connections.

    PRAGMA journal_mode 不受 busy_timeout 保护：多个进程同时首次初始化时，
    另一个连接持锁会让该语句直接抛 "database is locked"。已是 WAL 时跳过，
    否则短重试后放行（后续 BEGIN IMMEDIATE 仍负责串行化迁移）。
    """
    try:
        current = conn.execute("PRAGMA journal_mode").fetchone()[0]
    except sqlite3.OperationalError:
        current = ""
    if str(current).lower() == "wal":
        return
    for attempt in range(3):
        try:
            row = conn.execute("PRAGMA journal_mode=WAL").fetchone()
        except sqlite3.OperationalError as exc:
            if attempt == 2:
                LOG.warning("切换到 WAL 失败，继续使用当前日志模式：%s", exc)
                return
            time.sleep(0.2)
            continue
        # 不支持的库（如 :memory: 或网络文件系统）不抛异常，只返回原模式，
        # 因此必须校验返回值，否则会静默跑在 delete 模式。
        mode = str(row[0]).lower() if row else ""
        if mode == "wal":
            return
        if attempt == 2:
            LOG.warning("无法切换到 WAL，继续使用日志模式：%s", mode or "unknown")
            return
        time.sleep(0.2)


def init_db(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=DB_BUSY_TIMEOUT_MS / 1000)
    try:
        conn.execute(f"PRAGMA busy_timeout={DB_BUSY_TIMEOUT_MS}")
        _ensure_wal(conn)
        conn.executescript(SCHEMA_SQL)
        # 迁移必须串行执行：API 可能同时运行多个 extract 作业，
        # 并发 ALTER TABLE / 回填会互相冲突。BEGIN IMMEDIATE 让其他
        # 连接在 busy_timeout 内等待，进入后再重新读取列状态。
        conn.execute("BEGIN IMMEDIATE")
        try:
            _migrate_schema(conn)
        except Exception:
            conn.rollback()
            raise
        conn.commit()
        return conn
    except Exception:
        conn.close()
        raise


def resolve_config_path(path: str) -> str:
    """Prefer a private local config when present; the repo default is public."""
    if path == DEFAULT_SOURCES_FILE and Path("sources.local.json").exists():
        return "sources.local.json"
    return path


def _validate_xpath_field(name: object, value: object, field_name: str) -> str:
    """校验手写的 article_title_xpath / article_publish_time_xpath / article_body_xpath。

    - `string(...)` 开头的表达式一律忽略（统一改用元素节点或 /text()）；
    - 非法 XPath 或 count()/boolean()/string-length() 等标量表达式会被忽略；
    - 运行时无效的表达式由各抽取器安全跳过，不会中断整篇抽取。
    元素节点写法（`//h1`）由标题抽取器取 text_content，可拿到完整标题。
    """
    xpath = str(value or "").strip()
    if not xpath:
        return ""
    if xpath.startswith("string(") or xpath.startswith(
        ("count(", "boolean(", "string-length(", "number(")
    ):
        LOG.warning(
            "站点 %r 的 %s 不能写成 %r（请直接写目标元素，如 //h1），已忽略",
            name,
            field_name,
            xpath,
        )
        return ""
    try:
        etree.XPath(xpath)
    except Exception as exc:
        LOG.warning(
            "站点 %r 的 %s 不是合法 XPath（%s），已忽略: %r",
            name,
            field_name,
            exc,
            xpath,
        )
        return ""
    return xpath


def _validate_title_xpath(name: object, value: object) -> str:
    """兼容旧调用：只校验 article_title_xpath。"""
    return _validate_xpath_field(name, value, "article_title_xpath")


def _coerce_bool(value: object, *, default: bool) -> tuple[bool, bool]:
    """把配置里的布尔值归一化，返回 (结果, 是否合法)。

    JSON 里常见的 "false"/"true"/0/1 字符串不应被 bool() 误判为 True。
    """
    if isinstance(value, bool):
        return value, True
    if isinstance(value, int) and value in (0, 1):
        return bool(value), True
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("true", "1", "yes", "on"):
            return True, True
        if normalized in ("false", "0", "no", "off"):
            return False, True
    return default, False


_API_METHODS = ("GET", "POST")
# 归一化结果的内部标记：让 _api_settings 可以幂等调用（load_config 与
# collect 各一次），不重复打告警、不重复解析。
_API_NORMALIZED_FLAG = "_normalized"
_DATASTORE_NORMALIZED_FLAG = "_normalized"


def _dig(data: Any, path: str) -> Any:
    """按点号路径取嵌套字段；任一层缺失返回 None。

    接口型源的 items_path/total_path/字段映射都用同一套点号路径，
    数字段可以下钻到数组元素（如 data.list.0.name）。
    """
    if not path:
        return data
    current = data
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if 0 <= index < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def _api_string(value: Any) -> str:
    """接口字段转展示/占位字符串：只把 None 视为缺失，0/False 原样保留。"""
    return "" if value is None else str(value).strip()


def _api_settings(source: dict) -> dict[str, Any] | None:
    """归一化「接口型源」配置，返回 None 表示该站点不是接口型。

    接口型源用于页面本身是 SPA、DOM 里拿不到可抓详情链接的站点：列表条目
    与正文都来自同一个后端 JSON 接口。这里只做配置归一与校验（在
    load_config 里执行一次，直接构造 source 的调用方也能靠同一函数兜底），
    实际请求在 _collect_api_entries 里完成。
    """
    raw = source.get("api")
    if raw is None:
        return None
    if isinstance(raw, dict) and raw.get(_API_NORMALIZED_FLAG):
        # 已经归一过（load_config 走一次，collect 里再兜底一次），
        # 直接复用，避免重复告警与重复解析。
        return raw
    name = source.get("name")
    if not isinstance(raw, dict):
        LOG.error("站点 %r 的 api 不是对象，已按空配置处理", name)
        raw = {}
    method = str(raw.get("method") or "POST").strip().upper()
    if method not in _API_METHODS:
        LOG.warning(
            "站点 %r 的 api.method=%r 不支持（可选 GET/POST），回退为 POST",
            name,
            raw.get("method"),
        )
        method = "POST"
    payload_raw = raw.get("payload")
    if payload_raw is None:
        payload: dict[str, Any] = {}
    elif isinstance(payload_raw, dict):
        payload = dict(payload_raw)
    else:
        LOG.warning("站点 %r 的 api.payload 不是对象，已忽略", name)
        payload = {}
    headers_raw = raw.get("headers")
    headers: dict[str, str] = {}
    if isinstance(headers_raw, dict):
        headers = {str(key): str(value) for key, value in headers_raw.items()}
    elif headers_raw is not None:
        LOG.warning("站点 %r 的 api.headers 不是对象，已忽略", name)
    items_path = str(raw.get("items_path") or "").strip()
    html_path = str(raw.get("html_path") or "").strip()
    root_array = _config_bool(raw, "root_array", False, prefix="api")
    if not items_path and not html_path and not root_array:
        LOG.error(
            "站点 %r 的 api.items_path 为空且未配置 html_path/root_array：无法定位条目，该站点不会有数据",
            name,
        )
    api_url = str(raw.get("url") or "").strip()
    base_url = str(raw.get("base_url") or "").strip()
    if not base_url:
        # 接口返回的链接常是 "/p/1.html" 这类相对路径，没有列表页可锚定。
        # 默认取接口自身的 scheme://host[:port]/ 作基准；与接口不同域时
        # 由显式 base_url 覆盖。
        base_url = _origin_prefix(api_url)
    detail_payload_value = raw.get("detail_payload")
    detail_url = str(raw.get("detail_url") or "").strip()
    if html_path and detail_url:
        # html_path 走 parse_list_items，条目只有 title/url/date，没有接口 id；
        # 详情模板里的 {id} 无法展开，固定 URL 又会让所有条目抓同一页。
        LOG.warning(
            "站点 %r 同时配置 api.html_path 与 api.detail_url：HTML 片段条目没有 id，detail_url 无法逐条展开，已禁用",
            name,
        )
        detail_url = ""
    payload_format = str(raw.get("payload_format") or "json").strip().lower()
    if payload_format not in {"json", "form"}:
        LOG.warning(
            "站点 %r 的 api.payload_format=%r 不支持（可选 json/form），回退为 json",
            name,
            raw.get("payload_format"),
        )
        payload_format = "json"
    detail_method = str(raw.get("detail_method") or "POST").strip().upper()
    if detail_method not in _API_METHODS:
        LOG.warning(
            "站点 %r 的 api.detail_method=%r 不支持（可选 GET/POST），回退为 POST",
            name,
            raw.get("detail_method"),
        )
        detail_method = "POST"
    if detail_payload_value is not None and not isinstance(detail_payload_value, dict):
        LOG.warning("站点 %r 的 api.detail_payload 不是对象，已忽略", name)
        detail_payload = {}
    else:
        detail_payload = dict(detail_payload_value) if isinstance(detail_payload_value, dict) else {}
    page_param_mode = str(raw.get("page_param_mode") or "page").strip().lower()
    if page_param_mode not in {"page", "offset"}:
        LOG.warning(
            "站点 %r 的 api.page_param_mode=%r 不支持（可选 page/offset），回退为 page",
            name,
            raw.get("page_param_mode"),
        )
        page_param_mode = "page"
    return {
        _API_NORMALIZED_FLAG: True,
        "url": api_url,
        "base_url": base_url,
        "method": method,
        "payload": payload,
        "payload_format": payload_format,
        "headers": headers,
        "items_path": items_path,
        "html_path": html_path,
        "root_array": root_array,
        "item_path": str(raw.get("item_path") or "").strip(),
        "total_path": str(raw.get("total_path") or "").strip(),
        "page_param": str(raw.get("page_param") or "pageNum").strip(),
        "page_param_mode": page_param_mode,
        "page_size_param": str(raw.get("page_size_param") or "pageSize").strip(),
        "page_size": _config_int(raw, "page_size", 20, 1, 500, prefix="api"),
        "start_page": _config_int(raw, "start_page", 1, 0, 10000, prefix="api"),
        "max_pages": _config_int(raw, "max_pages", 20, 1, 500, prefix="api"),
        "url_field": str(raw.get("url_field") or "originalURL").strip(),
        "url_template": str(raw.get("url_template") or "").strip(),
        "id_field": str(raw.get("id_field") or "id").strip(),
        "title_field": str(raw.get("title_field") or "name").strip(),
        "date_field": str(raw.get("date_field") or "publishTime").strip(),
        "date_format": str(raw.get("date_format") or "").strip() or None,
        "content_field": str(raw.get("content_field") or "content").strip(),
        "detail_url": detail_url,
        "detail_method": detail_method,
        "detail_payload": detail_payload,
        "detail_content_field": str(raw.get("detail_content_field") or "content").strip(),
        "detail_content_is_html": _config_bool(
            raw, "detail_content_is_html", True, prefix="api"
        ),
        "legacy_ssl": _config_bool(raw, "legacy_ssl", False, prefix="api"),
        "author_field": str(raw.get("author_field") or "").strip(),
        "content_is_html": _config_bool(
            raw, "content_is_html", True, prefix="api"
        ),
        "stop_when_older_than_cutoff": _config_bool(
            raw, "stop_when_older_than_cutoff", True, prefix="api"
        ),
        "stop_after_known_pages": _config_int(
            raw, "stop_after_known_pages", 0, 0, 100, prefix="api"
        ),
    }



def _datastore_settings(source: dict) -> dict[str, Any] | None:
    """归一化“datastore 列表源”配置，返回 None 表示该站点不是这种源。

    适用于大汉版通等 CMS：首页把列表条目以 CDATA 形式嵌在 script 里，
    后续页必须 POST 到 dataproxy.jsp 才能拿到 XML。配置放在 source["datastore"]，
    与 source["api"] 互斥；采集入口会自动分派。
    """
    raw = source.get("datastore")
    if raw is None:
        return None
    if isinstance(raw, dict) and raw.get(_DATASTORE_NORMALIZED_FLAG):
        return raw
    name = source.get("name")
    if not isinstance(raw, dict):
        LOG.error("站点 %r 的 datastore 不是对象，已按空配置处理", name)
        raw = {}
    params_raw = raw.get("params")
    if params_raw is None:
        params: dict[str, str] = {}
    elif isinstance(params_raw, dict):
        params = {str(key): str(value) for key, value in params_raw.items()}
    else:
        LOG.warning("站点 %r 的 datastore.params 不是对象，已忽略", name)
        params = {}
    payload_raw = raw.get("payload")
    if payload_raw is None:
        payload: dict[str, str] = {}
    elif isinstance(payload_raw, dict):
        payload = {str(key): str(value) for key, value in payload_raw.items()}
    else:
        LOG.warning("站点 %r 的 datastore.payload 不是对象，已忽略", name)
        payload = {}
    headers_raw = raw.get("headers")
    if headers_raw is None:
        headers: dict[str, str] = {}
    elif isinstance(headers_raw, dict):
        headers = {str(key): str(value) for key, value in headers_raw.items()}
    else:
        LOG.warning("站点 %r 的 datastore.headers 不是对象，已忽略", name)
        headers = {}
    url = str(raw.get("url") or "").strip()
    base_url = str(raw.get("base_url") or "").strip() or _origin_prefix(url)
    method = str(raw.get("method") or "POST").strip().upper()
    if method not in _API_METHODS:
        LOG.warning(
            "站点 %r 的 datastore.method=%r 不支持（可选 GET/POST），回退为 POST",
            name,
            raw.get("method"),
        )
        method = "POST"
    return {
        _DATASTORE_NORMALIZED_FLAG: True,
        "url": url,
        "base_url": base_url,
        "method": method,
        "params": params,
        "payload": payload,
        "headers": headers,
        "page_size": _config_int(raw, "page_size", 25, 1, 500, prefix="datastore"),
        "total": _config_int(raw, "total", 0, 0, 10**9, prefix="datastore"),
        "max_pages": _config_int(raw, "max_pages", 0, 0, 500, prefix="datastore"),
        "start_record_param": str(raw.get("start_record_param") or "startrecord").strip(),
        "end_record_param": str(raw.get("end_record_param") or "endrecord").strip(),
        "per_page_param": str(raw.get("per_page_param") or "perpage").strip(),
        "record_regex": str(
            raw.get("record_regex")
            or r"<record>\s*<!\[CDATA\[(.*?)\]\]>\s*</record>"
        ),
        "total_regex": str(raw.get("total_regex") or r"<totalrecord>(\d+)</totalrecord>"),
        "item_xpath": str(raw.get("item_xpath") or "//li").strip() or "//li",
        "stop_when_older_than_cutoff": _config_bool(
            raw, "stop_when_older_than_cutoff", True, prefix="datastore"
        ),
        "stop_after_known_pages": _config_int(
            raw, "stop_after_known_pages", 0, 0, 100, prefix="datastore"
        ),
        "legacy_ssl": _config_bool(raw, "legacy_ssl", False, prefix="datastore"),
    }


def _html_to_text(html: str) -> tuple[str, list[str]]:
    """把接口返回的 HTML 正文转成（保留段落换行的文本, 图片地址列表）。

    与 GNE 的输出口径保持一致：换行保留在返回值里，调用方再决定
    content 是否压成单行、raw_content 是否保留换行。
    """
    if not html.strip():
        return "", []
    try:
        doc = lxml.html.fromstring(html)
    except (etree.ParserError, ValueError) as exc:
        LOG.warning("接口正文不是合法 HTML，按纯文本处理：%s", exc)
        return clean_text(html), []
    images = [str(src).strip() for src in doc.xpath("//img/@src") if str(src).strip()]
    # 脚本/样式/模板内容不是正文：text_content() 会把它们当纯文本带出来，
    # 而 GNE 路径有噪声剔除，接口路径必须自己删，否则正文里会混进
    # "var a=1;console.log(...)" 与 CSS 规则。
    for node in doc.xpath("//script|//style|//noscript|//template"):
        node.drop_tree()
    # <br> 与块级元素尾部补换行，避免相邻段落被粘成一句话。
    for node in doc.xpath("//br"):
        node.tail = "\n" + (node.tail or "")
    # 表格单元格也按块处理：项目申报的「申请材料」表按单元格罗列，
    # 不加分隔会粘成 "材料A材料B"；用换行而不是制表符，因为下面的
    # 空白压缩会把连续空格/制表符归一成一个空格。
    for node in doc.xpath(
        "//p|//div|//li|//tr|//td|//th|//h1|//h2|//h3|//h4|//h5|//h6"
    ):
        node.tail = "\n" + (node.tail or "")
    raw = doc.text_content()
    raw = raw.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    raw = re.sub(r"[ \t]+", " ", raw)
    raw = re.sub(r" *\n *", "\n", raw)
    raw = re.sub(r"\n{3,}", "\n\n", raw)
    return raw.strip(), images


def load_config(path: str) -> dict:
    """读取 JSON 配置并补齐默认值，同时校验各站点的字段 XPath。"""
    if not Path(path).exists():
        raise FileNotFoundError(
            f"找不到配置文件 {path}。请参考 README 创建并填写配置文件。"
        )
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        data = {"sources": data}
    if not isinstance(data, dict):
        # 手写配置顶层误写成字符串/数字时，后续 data.setdefault 会抛
        # AttributeError（不是 OSError/ValueError），调用方捕获不到就崩栈。
        raise ValueError(f"配置文件 {path} 顶层必须是对象或数组，实际是 {type(data).__name__}")
    data.setdefault("sources", [])
    data.setdefault("workers", 16)
    data.setdefault("days", 3)
    # 顶层时区先归一：空串/非法值回退 "Asia/Shanghai"，避免 get_timezone()
    # 静默用运行环境本地时区解析日期（容器 TZ 与站点实际时区可能差 8 小时）。
    data["timezone"] = resolve_timezone_name(data.get("timezone"), "Asia/Shanghai")
    data.setdefault("delay", 0.3)
    data.setdefault("date_skew_days", 7)
    active_sources = []
    for source in data.get("sources") or []:
        if not isinstance(source, dict):
            continue
        # 管理台的「启用/停用」写在源配置的 enabled 字段上；抓取器在这里统一
        # 过滤，避免管理台停用后 CLI 仍然继续跑该站点。缺省（老配置）视为启用。
        if source.get("enabled") is False:
            LOG.info("站点 %r 已在管理台停用，跳过", source.get("name"))
            continue
        # 站点时区在加载期定死：空串/非法值回退顶层 timezone（默认
        # Asia/Shanghai）。否则 get_timezone('') 会按运行环境本地时区解析列表
        # 日期并格式化墙钟，刷新时又按行内时区换算 UTC，同一串时间被两种口径
        # 解释，published_from/published_to 过滤会错位。
        source["timezone"] = resolve_timezone_name(
            source.get("timezone"), data["timezone"], site_name=source.get("name")
        )
        for field_name in (
            "article_title_xpath",
            "article_publish_time_xpath",
            "article_body_xpath",
        ):
            if field_name in source:
                source[field_name] = _validate_xpath_field(
                    source.get("name"), source.get(field_name), field_name
                )
        body_mode = str(source.get("article_body_mode") or "").strip().lower()
        if body_mode not in ("", "container"):
            LOG.warning(
                "站点 %r 的 article_body_mode %r 不受支持，按默认 GNE 密度算法处理",
                source.get("name"),
                source.get("article_body_mode"),
            )
            body_mode = ""
        if body_mode == "container" and not source.get("article_body_xpath"):
            LOG.warning(
                "站点 %r 配置了 article_body_mode=container 但没有 article_body_xpath，"
                "将退回默认 GNE 密度算法",
                source.get("name"),
            )
            body_mode = ""
        source["article_body_mode"] = body_mode
        # 项目申报特化：deadline_xpath / project_status_xpath 与标题时间 XPath
        # 走同一套校验（非法或标量表达式直接忽略，不中断整站抓取）。
        for field_name in ("deadline_xpath", "project_status_xpath"):
            if field_name in source:
                source[field_name] = _validate_xpath_field(
                    source.get("name"), source.get(field_name), field_name
                )
        listing_type = str(source.get("listing_type") or "news").strip().lower()
        if listing_type not in ("news", "project_application"):
            LOG.warning(
                "站点 %r 的 listing_type %r 不受支持，按 news 处理",
                source.get("name"),
                source.get("listing_type"),
            )
            listing_type = "news"
        source["listing_type"] = listing_type
        # 项目申报列表本身即有效数据（标题+截止时间+状态），详情页可能要求
        # 登录；默认允许无正文入库，news 站点仍要求正文。
        default_content_required = listing_type != "project_application"
        if "content_required" in source:
            content_required, valid = _coerce_bool(
                source.get("content_required"), default=default_content_required
            )
            if not valid:
                LOG.warning(
                    "站点 %r 的 content_required 不是布尔值，回退为 %s: %r",
                    source.get("name"),
                    default_content_required,
                    source.get("content_required"),
                )
            source["content_required"] = content_required
        else:
            source["content_required"] = default_content_required
        if listing_type == "project_application" and not source.get("date_xpath"):
            # 项目行只在配置了 date_xpath 时才有 publish_time；这里提示一次，
            # 便于排查「项目行 published_at 为空」是否因为漏配发布日期列。
            # 用 debug：API 的 extract 作业每篇都会 load_config，info 会刷屏。
            LOG.debug(
                "站点 %r 是项目申报模式且未配置 date_xpath，"
                "项目行 publish_time 将为空，只能按 deadline 查询",
                source.get("name"),
            )
        if listing_type == "project_application" and not source.get("deadline_xpath"):
            LOG.warning(
                "站点 %r 是项目申报模式但未配置 deadline_xpath，deadline 将为空",
                source.get("name"),
            )
        # 接口型源：列表条目与正文都来自后端 JSON 接口（页面是 SPA，
        # DOM 里没有可抓的详情链接）。归一结果写回 source["api"]，
        # 采集与入库两条路径都只认这份归一后的结构。
        api_settings = _api_settings(source)
        if api_settings is not None:
            source["api"] = api_settings
            if (
                not api_settings["items_path"]
                and not api_settings["html_path"]
                and not api_settings["root_array"]
            ):
                LOG.warning(
                    "站点 %r 是接口型源但 items_path 为空且未配置 html_path/root_array，抓取不会得到条目",
                    source.get("name"),
                )
            if (
                not api_settings["html_path"]
                and not api_settings["url_field"]
                and not api_settings["url_template"]
            ):
                LOG.warning(
                    "站点 %r 是接口型源但既没有 url_field 也没有 url_template，"
                    "条目将没有可用链接（下游按 id 识别会失败）",
                    source.get("name"),
                )
            if source.get("list_url") or source.get("list_urls"):
                LOG.debug(
                    "站点 %r 是接口型源，list_url/list_urls 不参与采集",
                    source.get("name"),
                )
            if not source.get("api", {}).get("url"):
                LOG.error(
                    "站点 %r 是接口型源但没有 api.url，该站点不会有数据",
                    source.get("name"),
                )
            if listing_type == "project_application":
                # 这个组合没有实现：process_entry 会先分派到
                # _process_project_entry，那条路径不读 entry 里的接口正文，
                # 也没有 deadline 字段映射，结果是正文被丢弃、截止时间为空，
                # 而项目行还会退化成按 0 字正文记 ok 并被后续运行跳过。
                LOG.warning(
                    "站点 %r 同时配置了 api 与 listing_type=project_application："
                    "接口正文与截止时间都不会被采用，请改成新闻模式或去掉 api",
                    source.get("name"),
                )
        datastore_settings = _datastore_settings(source)
        if datastore_settings is not None:
            source["datastore"] = datastore_settings
            if source.get("api") is not None:
                LOG.warning(
                    "站点 %r 同时配置了 api 与 datastore：按 datastore 采集，api 配置被忽略",
                    source.get("name"),
                )
            if not datastore_settings["url"]:
                LOG.error(
                    "站点 %r 是 datastore 源但没有 datastore.url，该站点不会有数据",
                    source.get("name"),
                )
            if not source.get("list_url"):
                LOG.warning(
                    "站点 %r 是 datastore 源但没有 list_url，首页无法读取",
                    source.get("name"),
                )
            if source.get("list_urls"):
                LOG.warning(
                    "站点 %r 是 datastore 源，list_urls 不参与采集",
                    source.get("name"),
                )
        source.setdefault("date_skew_days", data["date_skew_days"])
        try:
            raw_skew = source["date_skew_days"]
            if isinstance(raw_skew, bool):
                raise ValueError("boolean is not a valid day count")
            source["date_skew_days"] = max(0, min(365, int(raw_skew)))
        except (TypeError, ValueError):
            LOG.warning(
                "站点 %r 的 date_skew_days 不是整数，回退为 7: %r",
                source.get("name"),
                source.get("date_skew_days"),
            )
            source["date_skew_days"] = 7
        active_sources.append(source)
    data["sources"] = active_sources
    return data


def normalize_xpath(xpath: str) -> str:
    """Turn an absolute //xpath into a descendant .//xpath when used on a node."""
    if xpath.startswith("//"):
        return "." + xpath
    return xpath


def _is_http_url(value: str) -> bool:
    try:
        return urlsplit(value).scheme.lower() in ("http", "https")
    except ValueError:
        return False


def _safe_join_url(base_url: str, href: str) -> str:
    try:
        return urljoin(base_url, href)
    except ValueError:
        return ""


def xpath_text(node, xpath: str | None) -> str:
    if not xpath:
        return clean_text(node.text_content())
    try:
        values = node.xpath(normalize_xpath(xpath))
    except Exception:
        return clean_text(node.text_content())
    if isinstance(values, str):
        return clean_text(values)
    # count()/number()/string-length() 等表达式返回标量，不能直接迭代。
    if not isinstance(values, list):
        values = [values]
    parts = []
    for value in values:
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(getattr(value, "tag", None), str):
            text_content = getattr(value, "text_content", None)
            if callable(text_content):
                parts.append(text_content() or "")
            else:
                parts.append("".join(value.itertext()))
    return clean_text(" ".join(parts))


def xpath_href(node, xpath: str | None) -> str:
    try:
        values = node.xpath(normalize_xpath(xpath or ".//a/@href"))
    except Exception:
        values = []
    if isinstance(values, str):
        return clean_text(values)
    if not isinstance(values, list):
        values = [values]
    for value in values:
        if not isinstance(value, str):
            continue
        href = clean_text(value)
        if href and not href.startswith("javascript:"):
            return href
    return ""


def _count_list_nodes(html: str, source: dict) -> int:
    try:
        doc = lxml.html.fromstring(html)
        nodes = doc.xpath(source["item_xpath"])
    except Exception:  # noqa: BLE001 - 与 parse_list_items 相同的容错口径
        return 0
    return len(nodes) if isinstance(nodes, list) else 0


def parse_list_items(html: str, source: dict, base_url: str) -> list[dict]:
    doc = lxml.html.fromstring(html)
    try:
        nodes = doc.xpath(source["item_xpath"])
    except etree.XPathEvalError as exc:
        LOG.error(
            "[%s] item_xpath 非法：%s（%s）",
            source.get("name"),
            source["item_xpath"],
            exc,
        )
        return []
    # load_config 已把空串/非法值归一；直接构造 source 的调用方（测试、
    # 内部复用）没有这一层，这里兜底为仓库默认时区，避免 get_timezone('')
    # 按运行环境本地时区生成墙钟、换算时又用别的时区。
    tz_name = source.get("timezone") or "Asia/Shanghai"
    date_format = source.get("date_format")
    deadline_format = source.get("deadline_format") or date_format
    is_project = source.get("listing_type") == "project_application"
    items: list[dict] = []
    seen: set[str] = set()

    for node in nodes:
        # 标题可能来自 HTML 属性（如 node/@title），属性里的字面量 <br> 会被
        # 原样带出，入库前统一清掉，避免标题正文出现标签碎片。
        title = clean_title(xpath_text(node, source.get("title_xpath") or ".//a"))
        href = xpath_href(node, source.get("url_xpath"))
        if not title and not href:
            continue
        if not href:
            continue
        url = _safe_join_url(base_url, href)
        if not _is_http_url(url):
            continue
        if url in seen:
            continue
        seen.add(url)
        date_xpath = source.get("date_xpath")
        if is_project and not date_xpath:
            # 项目申报列表通常只有「截止时间」没有发布时间，不能把截止时间
            # 当发布日期；未配置 date_xpath 时直接保持 parsed=None。
            date_text = ""
            parsed = None
        elif date_xpath:
            date_text = xpath_text(node, date_xpath)
            parsed = parse_datetime(date_text, date_format, tz_name)
            if parsed is None and not is_project:
                # Some sites put the publish date in the article URL instead,
                # for example https://.../2026/09/05/article.shtml
                # 项目行不认 URL 日期：date_xpath 取到“待定”时回退 URL 会把
                # 链接里的 /2025/11/01/ 当成列表发布日期写进 publish_time，
                # 并在后续刷新中覆盖已有的有效列表日期。
                parsed = parse_datetime(url, None, tz_name)
        else:
            # 未配置 date_xpath 时，URL 中的日期比整节点文本更权威；
            # 直接用整节点文本会把标题里的日期（如“2024年1月1日起施行”）
            # 误当成发布日，故先尝试 URL，再退到“剔除标题后的节点文本”。
            date_text = ""
            parsed = parse_datetime(url, None, tz_name)
            if parsed is None:
                node_text = clean_text(node.text_content())
                title_text = title or xpath_text(
                    node, source.get("title_xpath") or ".//a"
                )
                if title_text:
                    node_text = node_text.replace(title_text, " ", 1)
                date_text = node_text
                parsed = parse_datetime(date_text, date_format, tz_name)
        project_status = ""
        status_xpath = source.get("project_status_xpath")
        if status_xpath:
            project_status = xpath_text(node, status_xpath)
        deadline_xpath = source.get("deadline_xpath")
        deadline_text = ""
        deadline_dt = None
        if deadline_xpath:
            deadline_text = xpath_text(node, deadline_xpath)
            # 截止时间可以晚于当前时间；无年份的“11月30日”必须保留今年，
            # 不能走发布时间“未来回退上一年”的逻辑。跨年场景（2026-12-20
            # 发布“1月15日截止”）则按列表日期/当前时间取不早于基准的年份。
            # 列表已明确“已截止”时截止时间必须已经过去，不能推成下一年。
            status_closed = _project_status_closed(project_status)
            now = dt.datetime.now(get_timezone(tz_name))
            reference = parsed if parsed is not None else now
            deadline_dt = parse_deadline_after(
                deadline_text,
                deadline_format,
                reference,
                tz_name,
                allow_past=status_closed,
                # 已截止：截止时间必须落在公告发布之后、抓取时刻之前；区间内
                # 没有候选时保留原文（例如 2025-12-20 发布的“1月15日”不能
                # 解析成 2025-01-15）。
                not_before=parsed if status_closed else None,
                not_after=now if status_closed else None,
            )
        items.append(
            {
                "title": title,
                "url": url,
                "date_text": date_text,
                "parsed": parsed,
                "deadline_text": deadline_text,
                "deadline": deadline_dt,
                "project_status": project_status,
            }
        )
    return items


_LIST_FETCH_LOCAL = threading.local()


def _list_fetch_state() -> dict[str, dict[str, Any]]:
    state = getattr(_LIST_FETCH_LOCAL, "failures", None)
    if state is None:
        state = {}
        _LIST_FETCH_LOCAL.failures = state
    return state


def _failure_detail(
    exc: BaseException, *, category_override: str | None = None
) -> dict[str, Any]:
    category, retry_after = classify_source_error(exc)
    if category_override and category not in ("rate_limit", "auth", "timeout"):
        category = category_override
    return {
        "error_category": category,
        "retry_after": retry_after,
        "error_summary": analysis_contract.sanitize_error_summary(
            f"{type(exc).__name__}: {exc}"
        ),
    }


def _record_list_fetch_failure(url: str, detail: dict[str, Any]) -> None:
    _list_fetch_state()[url] = detail


def _pop_list_fetch_failure(url: str) -> dict[str, Any] | None:
    return _list_fetch_state().pop(url, None)


def fetch_list_html(
    url: str,
    render: bool,
    *,
    url_validator: Callable[[str], None] | None = None,
) -> str | None:
    safe_url = analysis_contract.sanitize_url_for_log(url, limit=200)
    _pop_list_fetch_failure(url)
    if render:
        try:
            html = fetch_html_with_browser(url, url_validator=url_validator)
        except Exception as exc:
            _record_list_fetch_failure(url, _failure_detail(exc, category_override="render"))
            return None
        if not html:
            _record_list_fetch_failure(
                url,
                {
                    "error_category": "render",
                    "retry_after": None,
                    "error_summary": "browser render returned empty content",
                },
            )
        return html
    try:
        html = fetch_html(url, url_validator=url_validator)
        return html
    except urllib.error.HTTPError as exc:
        detail = _failure_detail(exc)
        # 与文章页同一套规则：404/410/500 渲染后仍是同样错误，不值得再启浏览器。
        if exc.code not in BROWSER_FALLBACK_HTTP_CODES:
            _record_list_fetch_failure(url, detail)
            LOG.warning("直接抓取列表失败 %s (HTTP %s)，不回退浏览器。", safe_url, exc.code)
            return None
        LOG.warning("直接抓取列表被拒绝 %s (HTTP %s)，尝试浏览器。", safe_url, exc.code)
        try:
            rendered = fetch_html_with_browser(url, url_validator=url_validator)
        except Exception as exc2:
            rendered = None
            browser_detail: dict[str, Any] | None = _failure_detail(
                exc2, category_override="render"
            )
        else:
            browser_detail = None
        if rendered:
            return rendered
        chosen = (
            detail
            if detail["error_category"] in ("rate_limit", "auth", "timeout")
            else (browser_detail or detail)
        )
        _record_list_fetch_failure(url, chosen)
        return None
    except Exception as exc:
        detail = _failure_detail(exc)
        LOG.warning("直接抓取列表失败 %s (%s)，尝试浏览器。", safe_url, type(exc).__name__)
        try:
            rendered = fetch_html_with_browser(url, url_validator=url_validator)
        except Exception as exc2:
            rendered = None
            browser_detail = _failure_detail(exc2, category_override="render")
        else:
            browser_detail = None
        if rendered:
            return rendered
        chosen = (
            detail
            if detail["error_category"] in ("rate_limit", "auth", "timeout")
            else (browser_detail or detail)
        )
        _record_list_fetch_failure(url, chosen)
        return None


def _url_origin(value: str) -> tuple[str, str, int] | None:
    """Return the (scheme, host, port) origin of a configured list URL."""
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().strip("[]")
    if scheme not in ("http", "https") or not host:
        return None
    try:
        port = parts.port if parts.port is not None else (443 if scheme == "https" else 80)
    except ValueError:
        return None
    return scheme, host, port


def _origin_prefix(value: str) -> str:
    """返回 URL 的 "scheme://host[:port]/"，用于补全接口返回的相对链接。"""
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").strip("[]")
    if scheme not in ("http", "https") or not host:
        return ""
    try:
        port = parts.port
    except ValueError:
        return ""
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != (443 if scheme == "https" else 80):
        netloc = f"{netloc}:{port}"
    return f"{scheme}://{netloc}/"


_TRUSTED_ENDPOINT_RETRY_SECONDS = 60.0


def _admin_managed_list_url(source: dict) -> list[Any]:
    raw = source.get("_admin_managed_list_url")
    return [raw] if raw else []


def source_configured_origins(source: dict[str, Any]) -> set[tuple[str, str, int]]:
    """All origins a site config declares (list pages, API/detail, datastore)."""
    urls: list[Any] = []
    list_urls = source.get("list_urls") or []
    if isinstance(list_urls, (list, tuple)):
        urls.extend(list_urls)
    if source.get("list_url"):
        urls.append(source["list_url"])
    for block_name in ("api", "datastore"):
        block = source.get(block_name)
        if isinstance(block, dict):
            base_url = str(block.get("base_url") or "")
            for field in ("url", "detail_url", "base_url", "url_template"):
                value = block.get(field)
                if not value:
                    continue
                text = str(value)
                if field == "url_template" and text.startswith("/") and base_url:
                    text = urljoin(base_url.rstrip("/") + "/", text.lstrip("/"))
                urls.append(text)
    origins: set[tuple[str, str, int]] = set()
    for raw in urls:
        origin = _url_origin(str(raw))
        if origin is not None:
            origins.add(origin)
    return origins


def url_host_belongs_to_source(url: str, source: dict[str, Any]) -> bool:
    """Whether url's hostname belongs to one of the site config's declared hosts.

    只接受配置主机本身或其子域名。不同注册主体可能共享同一多级公共后缀
    （如 ``a.sp.gov.br`` 与 ``b.sp.gov.br``、``a.airline.aero`` 与
    ``b.airline.aero``），仅凭后缀无法可靠判断归属，因此不做同根域合并。
    """
    origin = _url_origin(url)
    if origin is None:
        return False
    host = origin[1].lower().strip(".")
    for configured_origin in source_configured_origins(source):
        configured_host = configured_origin[1].lower().strip(".")
        if host == configured_host or host.endswith("." + configured_host):
            return True
    return False


def _pagination_url_validator(source: dict) -> Callable[[str], None]:
    """Build an SSRF guard for a site's list pages and browser subrequests."""
    configured: list[Any] = list(source.get("list_urls") or [])
    if source.get("list_url"):
        configured.append(source["list_url"])
    datastore = source.get("datastore")
    if isinstance(datastore, dict) and datastore.get("url"):
        configured.append(datastore["url"])
    return _trusted_url_validator(
        configured,
        require_public_for_trusted=bool(source.get("_admin_managed")),
        require_public_for_urls=_admin_managed_list_url(source),
    )


def _article_url_validator(source: dict) -> Callable[[str], None]:
    """SSRF guard for article detail URLs derived from site/API/datastore config."""
    configured: list[Any] = []
    list_urls = source.get("list_urls") or []
    if isinstance(list_urls, (list, tuple)):
        configured.extend(list_urls)
    if source.get("list_url"):
        configured.append(source["list_url"])
    for block_name in ("api", "datastore"):
        block = source.get(block_name)
        if isinstance(block, dict):
            for field in ("url", "detail_url", "base_url", "url_template"):
                if block.get(field):
                    configured.append(block[field])
    return _trusted_url_validator(
        configured,
        require_public_for_trusted=bool(source.get("_admin_managed")),
        require_public_for_urls=_admin_managed_list_url(source),
    )


def _api_url_validator(settings: dict[str, Any]) -> Callable[[str], None]:
    """列表请求只信任显式配置的 api.url，不继承文章链接配置的源站。"""
    return _trusted_url_validator([str(settings.get("url") or "")])


def _api_detail_url_validator(settings: dict[str, Any]) -> Callable[[str], None]:
    """详情请求只信任 api.url 与显式 detail_url 的源站。"""
    configured: list[Any] = []
    for field in ("url", "detail_url"):
        if settings.get(field):
            configured.append(str(settings[field]))
    return _trusted_url_validator(configured)


def _trusted_url_validator(
    configured: list[Any],
    *,
    require_public_for_trusted: bool = False,
    require_public_for_urls: list[Any] | None = None,
) -> Callable[[str], None]:
    """Build an SSRF guard anchored on the given configured URLs.

    配置里的 URL 是唯一可信目标，且必须 scheme + host + port 完全一致才允许
    内网地址。其他目标必须是公网地址，并且只允许 http 80 / https 443。这样
    攻击者即使改下一页链接（或让接口 302 到内网），也不能借爬虫访问未配置
    主机的端口；同端口无法按路径区分，配置主机本身视为可信。连接层解析出
    的可信主机 IP 只在与该主机的配置端口组合时放行，不构成独立的 URL 白名单。
    require_public_for_trusted=True 用于管理接口录入的站点：即使 origin 命中
    可信集合，也要求当前解析 IP 为公网，避免校验后 DNS rebinding 到内网。
    require_public_for_urls 用于管理台只改过 list_url、但同一站点还保留手工
    list_urls 的情况：仅这些 URL 的 origin 强制公网解析，手工地址保持原有信任。
    """
    strict_origins: set[tuple[str, str, int]] = set()
    for raw in require_public_for_urls or ():
        origin = _url_origin(str(raw))
        if origin is not None:
            strict_origins.add(origin)
    trusted_origins: set[tuple[str, str, int]] = set()
    trusted_ports: dict[str, set[int]] = {}
    for raw in configured:
        origin = _url_origin(str(raw))
        if origin is None:
            continue
        _scheme, host, port = origin
        trusted_origins.add(origin)
        if require_public_for_trusted or origin in strict_origins:
            # 公网强制 origin 不能进入兼容端点表：DNS rebinding 到私网时
            # 不能让「IP 字面量命中可信端点」的旧兼容路径放行。
            continue
        trusted_ports.setdefault(host, set()).add(port)

    trusted_endpoints: set[tuple[str, int]] = set()
    resolved = False
    warned_hosts: set[str] = set()
    retry_after: dict[str, float] = {}

    def _resolve_trusted_endpoints() -> set[tuple[str, int]]:
        nonlocal resolved
        if resolved:
            return trusted_endpoints
        failed = False
        now = time.monotonic()
        for host, ports in trusted_ports.items():
            if retry_after.get(host, 0.0) > now:
                # 解析失败的 host 在冷却期内跳过，避免每个连接都重试并刷日志。
                failed = True
                continue
            try:
                infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            except OSError as exc:
                # 解析失败不写入缓存，冷却期后重试；否则一次 DNS 抖动会让
                # 本次抓取内所有连接层校验都拿不到可信端点。
                if host not in warned_hosts:
                    LOG.warning("无法解析可信站点主机 %r 的地址: %s", host, exc)
                    warned_hosts.add(host)
                else:
                    LOG.debug("仍未解析可信站点主机 %r: %s", host, exc)
                failed = True
                retry_after[host] = now + _TRUSTED_ENDPOINT_RETRY_SECONDS
                continue
            retry_after.pop(host, None)
            for info in infos:
                address = str(info[4][0]).split("%", 1)[0]
                try:
                    ip = ipaddress.ip_address(address)
                except ValueError:
                    continue
                if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
                    ip = ip.ipv4_mapped
                for port in ports:
                    trusted_endpoints.add((str(ip), port))
        if not failed:
            resolved = True
        return trusted_endpoints

    def _validator(target: str) -> None:
        # allow_private=True 只做格式/凭据/控制字符校验；地址策略在下面自行判断。
        ensure_url_allowed(target, allow_private=True)
        try:
            parts = urlsplit(target)
        except ValueError as exc:
            raise UnsafeUrlError(f"URL 格式不合法: {exc}") from exc
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower().strip("[]")
        if not host:
            raise UnsafeUrlError("URL 缺少主机名")
        try:
            port = parts.port if parts.port is not None else (443 if scheme == "https" else 80)
        except ValueError as exc:
            raise UnsafeUrlError(f"URL 端口不合法: {exc}") from exc
        origin = (scheme, host, port)
        if origin in trusted_origins:
            if not require_public_for_trusted and origin not in strict_origins:
                return
            ensure_url_allowed(target, allow_private=False)
            return
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None:
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
                address = address.ipv4_mapped
            # 连接层会把可信主机解析出的 IP 以字面量 URL 再校验一次；
            # 只有与该主机配置端口组合时放行，不构成独立的 URL 白名单。
            if (
                not require_public_for_trusted
                and (str(address), port) in _resolve_trusted_endpoints()
            ):
                return
        if port not in (80, 443):
            raise UnsafeUrlError(f"非配置主机只允许 80/443 端口: {target}")
        if address is not None:
            if address.is_global:
                return
            raise UnsafeUrlError(f"拒绝访问非配置主机的内网地址: {target}")
        ensure_url_allowed(target, allow_private=False)

    def _validate_connection(host: str, ip: str, port: int, scheme: str) -> None:
        """连接层按原始 hostname 判定可信 origin，防 DNS rebinding 到可信 IP。"""
        host_key = host.lower().strip("[]")
        origin = (scheme.lower(), host_key, port)
        trusted = origin in trusted_origins
        requires_public = trusted and (
            require_public_for_trusted or origin in strict_origins
        )
        if trusted and not requires_public:
            return
        try:
            address = ipaddress.ip_address(ip)
        except ValueError as exc:
            raise UnsafeUrlError(f"连接地址不合法: {ip!r}") from exc
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        if not trusted:
            # 手工配置的可信主机允许直接用其解析出的 IP:port（兼容旧行为）。
            try:
                host_address: ipaddress.IPv4Address | ipaddress.IPv6Address | None = (
                    ipaddress.ip_address(host_key)
                )
            except ValueError:
                host_address = None
            if isinstance(host_address, ipaddress.IPv6Address) and host_address.ipv4_mapped is not None:
                host_address = host_address.ipv4_mapped
            if (
                not require_public_for_trusted
                and host_address is not None
                and (str(host_address), port) in _resolve_trusted_endpoints()
            ):
                return
            if port not in (80, 443):
                raise UnsafeUrlError(f"非配置主机只允许 80/443 端口: {host}")
        if not address.is_global:
            raise UnsafeUrlError(f"拒绝访问非配置主机的内网地址: {host}")

    _validator.validate_connection = _validate_connection  # type: ignore[attr-defined]
    return _validator


def _config_int(
    raw: dict[str, Any],
    name: str,
    default: int,
    minimum: int,
    maximum: int,
    *,
    prefix: str,
) -> int:
    """读一个整数配置项，越界或类型不对时告警并回退默认值。"""
    value = raw.get(name, default)
    if isinstance(value, bool):
        LOG.warning("%s.%s 不能是布尔值，回退为 %d", prefix, name, default)
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        LOG.warning("%s.%s 不是整数（%r），回退为 %d", prefix, name, value, default)
        return default
    if parsed < minimum or parsed > maximum:
        LOG.warning(
            "%s.%s 超出范围 %d..%d（%r），回退为 %d",
            prefix,
            name,
            minimum,
            maximum,
            value,
            default,
        )
        return default
    return parsed


def _config_bool(
    raw: dict[str, Any], name: str, default: bool, *, prefix: str
) -> bool:
    """读一个布尔配置项，JSON 里的 "false"/0 字符串不能被 bool() 误判。"""
    value = raw.get(name, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    LOG.warning("%s.%s 不是布尔值（%r），回退为 %s", prefix, name, value, default)
    return default


def _pagination_int(
    raw: dict[str, Any], name: str, default: int, minimum: int, maximum: int
) -> int:
    return _config_int(
        raw, name, default, minimum, maximum, prefix="pagination"
    )


def _pagination_bool(raw: dict[str, Any], name: str, default: bool) -> bool:
    return _config_bool(raw, name, default, prefix="pagination")


def _pagination_settings(source: dict) -> dict[str, Any]:
    """返回归一化后的分页配置。

    兼容旧配置：未配置 pagination 时保持 list_urls/list_url 的原有行为。
    """
    defaults: dict[str, Any] = {
        "mode": "none",
        "url_template": "",
        "last_url_xpath": "",
        "next_url_xpath": "",
        "total_pages_regex": r"(?:index_|page[=/])(\d+)",
        "start": 1,
        "max_pages": 50,
        "stop_when_older_than_cutoff": True,
        "stop_after_known_pages": 0,
    }
    raw = source.get("pagination")
    if raw is None or source.get("list_urls"):
        # list_urls 是固定地址列表，pagination 配置不生效；提前返回避免无意义告警。
        return defaults
    if not isinstance(raw, dict):
        LOG.warning("站点 %r 的 pagination 不是对象，已忽略", source.get("name"))
        return defaults

    mode = str(raw.get("mode") or "none").strip().lower()
    if mode not in {"auto", "next", "template", "none"}:
        LOG.warning(
            "站点 %r 的 pagination.mode=%r 非法（可选 auto/next/template/none），已回退为 none",
            source.get("name"),
            raw.get("mode"),
        )
        mode = "none"
    defaults["mode"] = mode
    defaults["url_template"] = str(raw.get("url_template") or "").strip()
    if defaults["url_template"] and "{page}" not in defaults["url_template"]:
        LOG.warning(
            "站点 %r 的 pagination.url_template 缺少 {page} 占位符，已忽略：%r",
            source.get("name"),
            defaults["url_template"],
        )
        defaults["url_template"] = ""
        if mode == "template":
            defaults["mode"] = "none"
    defaults["last_url_xpath"] = str(raw.get("last_url_xpath") or "").strip()
    defaults["next_url_xpath"] = str(raw.get("next_url_xpath") or "").strip()
    defaults["total_pages_regex"] = str(
        raw.get("total_pages_regex") or defaults["total_pages_regex"]
    ).strip()
    defaults["start"] = _pagination_int(raw, "start", 1, 1, 1000)
    defaults["max_pages"] = _pagination_int(raw, "max_pages", 50, 1, 500)
    defaults["stop_when_older_than_cutoff"] = _pagination_bool(
        raw, "stop_when_older_than_cutoff", True
    )
    defaults["stop_after_known_pages"] = _pagination_int(
        raw, "stop_after_known_pages", 0, 0, 100
    )
    return defaults


def _max_page_number(text: str, pattern: str) -> int | None:
    """从 HTML/URL 文本中用正则提取最大的页码。"""
    if not text or not pattern:
        return None
    try:
        matches = re.findall(pattern, text)
    except re.error as exc:
        LOG.warning("total_pages_regex 非法：%s（%s）", pattern, exc)
        return None
    numbers: list[int] = []
    for match in matches:
        value = match[0] if isinstance(match, tuple) and match else match
        if isinstance(value, str) and value.isdigit():
            numbers.append(int(value))
    return max(numbers) if numbers else None


def _max_page_from_html(html: str, source: dict, settings: dict[str, Any]) -> int | None:
    pattern = str(settings["total_pages_regex"])
    doc = lxml.html.fromstring(html)
    last_xpath = str(settings["last_url_xpath"] or "")
    if last_xpath:
        try:
            values = doc.xpath(last_xpath)
        except Exception as exc:
            LOG.warning("站点 %r 的 last_url_xpath 无效：%s", source.get("name"), exc)
            values = []
        if not isinstance(values, list):
            values = [values]
        numbers: list[int] = []
        for value in values:
            candidates: list[str] = []
            if isinstance(value, str):
                candidates.append(value)
            elif isinstance(getattr(value, "tag", None), str):
                for attr in ("href", "onclick", "data-page", "value"):
                    attr_value = value.get(attr)
                    if attr_value:
                        candidates.append(str(attr_value))
                candidates.append(value.text_content() or "")
            else:
                continue
            for candidate in candidates:
                text = candidate.strip()
                if text.isdigit():
                    numbers.append(int(text))
                    continue
                number = _max_page_number(candidate, pattern)
                if number is not None:
                    numbers.append(number)
        if numbers:
            return max(numbers)
    return _max_page_number(html, pattern)


def _template_page_urls(
    html: str, page_url: str, source: dict, settings: dict[str, Any]
) -> list[str]:
    template = str(settings["url_template"] or "")
    if not template:
        return []
    max_pages = int(settings["max_pages"])
    detected = _max_page_from_html(html, source, settings)
    start = int(settings["start"])
    # max_pages 是包含 list_url 在内的总页数：后续页最多 max_pages-1 个。
    # 未探测到末页时以 max_pages 为总页数上限；探测到末页时再受末页页码限制。
    page_limit = detected if detected is not None else start + max_pages
    urls: list[str] = []
    page = start
    while len(urls) < max_pages - 1 and page <= page_limit:
        try:
            url = template.format(page=page)
        except (KeyError, IndexError, ValueError) as exc:
            LOG.warning(
                "站点 %r 的 url_template 无法格式化（%s）：%r",
                source.get("name"),
                exc,
                template,
            )
            return []
        if url != page_url:
            urls.append(url)
        page += 1
    return urls


def _usable_href(value: Any) -> str:
    """返回可用链接；空锚点、# 片段和 javascript: 链接都视为无效。"""
    href = str(value or "").strip()
    if not href or href.startswith("#") or href.lower().startswith("javascript:"):
        return ""
    return href


def _onclick_target(value: str) -> str:
    """从 onclick 属性文本中取出 location.href=... 的目标地址。"""
    match = re.search(
        r"(?:window\.)?location(?:\.href)?\s*=\s*"
        r"(?:encodeURI\()?['\"]([^'\"]+)['\"]",
        str(value or ""),
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else ""


def _find_next_page_url(html: str, page_url: str, source: dict, settings: dict[str, Any]) -> str:
    doc = lxml.html.fromstring(html)

    def _first_resolved(targets: list[str]) -> str:
        for target in targets:
            if not target:
                continue
            joined = _safe_join_url(page_url, target)
            if joined:
                return joined
        return ""

    next_xpath = str(settings["next_url_xpath"] or "")
    if next_xpath:
        try:
            values = doc.xpath(next_xpath)
        except Exception as exc:
            LOG.warning("站点 %r 的 next_url_xpath 无效：%s", source.get("name"), exc)
            values = []
        if not isinstance(values, list):
            values = [values]
        for value in values:
            if isinstance(value, str):
                text = value.strip()
                href = _usable_href(text)
                targets = [_onclick_target(text)]
                if href and any(token in href for token in ("/", "?", ".html")):
                    targets.append(href)
                resolved = _first_resolved(targets)
                if resolved:
                    return resolved
                continue
            if not isinstance(getattr(value, "tag", None), str):
                continue
            text = clean_text(value.text_content())
            text_href = _usable_href(text)
            targets = [_usable_href(value.get("href"))]
            targets.append(_onclick_target(str(value.get("onclick") or "")))
            targets.append(_onclick_target(text))
            if text_href and any(token in text_href for token in ("/", "?", ".html")):
                targets.append(text_href)
            resolved = _first_resolved(targets)
            if resolved:
                return resolved

    for anchor in doc.xpath("//a"):
        rel = str(anchor.get("rel") or "").lower()
        text = clean_text(anchor.text_content())
        lower_text = text.lower()
        if "next" not in rel and not any(
            token in lower_text for token in ("下一页", "下页", "后一页", "next")
        ):
            continue
        resolved = _first_resolved(
            [
                _usable_href(anchor.get("href")),
                _onclick_target(str(anchor.get("onclick") or "")),
            ]
        )
        if resolved:
            return resolved
    return ""


def _api_page_value(settings: dict[str, Any], page: int) -> int:
    """把页码转成接口参数值。

    默认 page 直接传页码；page_param_mode=offset 时传 page * page_size，
    适配创客中国这类用 start_index 偏移量而不是页码的接口。
    """
    if settings.get("page_param_mode") == "offset":
        return page * settings["page_size"]
    return page


def _api_page_url(settings: dict[str, Any], page: int) -> str:
    """接口地址：支持 url 里的 {page} 占位符，其余翻页参数走 payload。"""
    url = settings["url"]
    if "{page}" in url:
        return url.replace("{page}", str(_api_page_value(settings, page)))
    return url


def _api_request_payload(settings: dict[str, Any], page: int) -> dict[str, Any]:
    """把页码/页大小合并进 payload，覆盖配置里写死的同名键。"""
    payload = dict(settings["payload"])
    if settings["page_param"]:
        payload[settings["page_param"]] = _api_page_value(settings, page)
    if settings["page_size_param"]:
        payload[settings["page_size_param"]] = settings["page_size"]
    return payload


def _api_fill_detail(
    entry: dict[str, Any],
    item: Any,
    settings: dict[str, Any],
    url_validator: Any,
    delay: float = 0.0,
) -> None:
    """列表接口不带正文时，按 detail_url 再取一次详情 JSON 填充正文。"""
    if not settings["detail_url"] or entry.get("content"):
        return
    if delay > 0:
        time.sleep(delay)
    item_id = _api_string(_dig(item, settings["id_field"]))
    if not item_id and "{id}" in settings["detail_url"]:
        LOG.warning(
            "站点接口条目缺少 id 字段 %r，无法请求详情，跳过正文：%r",
            settings["id_field"],
            entry.get("title"),
        )
        return
    url = settings["detail_url"].replace("{id}", quote(item_id, safe=""))
    from url_extract import _is_sensitive_redirect_header, fetch_json

    request_headers = dict(settings.get("headers") or {})
    api_origin = _url_origin(str(settings.get("url") or ""))
    detail_origin = _url_origin(url)
    if api_origin is None or detail_origin is None or api_origin != detail_origin:
        filtered_headers = {
            name: value
            for name, value in request_headers.items()
            if not _is_sensitive_redirect_header(name)
        }
        if len(filtered_headers) != len(request_headers):
            LOG.warning(
                "站点接口详情与列表接口不同源，已移除敏感请求头：%s",
                analysis_contract.sanitize_url_for_log(url),
            )
        request_headers = filtered_headers

    payload = settings["detail_payload"] if settings["detail_method"] == "POST" else None
    try:
        detail = fetch_json(
            url,
            method=settings["detail_method"],
            payload=payload,
            headers=request_headers,
            url_validator=url_validator,
            legacy_renegotiation=settings["legacy_ssl"],
            form_payload=settings["payload_format"] == "form",
        )
    except Exception as exc:  # noqa: BLE001 - 单篇详情失败不应丢整页列表
        LOG.warning(
            "接口详情获取失败，保留列表字段：%s（%s）",
            analysis_contract.sanitize_url_for_log(url),
            analysis_contract.sanitize_log_text(exc),
        )
        return
    if isinstance(detail, list):
        detail = detail[0] if detail else {}
    if not isinstance(detail, dict):
        return
    raw_body = _dig(detail, settings["detail_content_field"])
    if not raw_body:
        return
    text, images = (
        _html_to_text(str(raw_body))
        if settings["detail_content_is_html"]
        else (str(raw_body), [])
    )
    if not text:
        return
    entry["content"] = clean_text(text)
    entry["raw_content"] = text
    entry["images"] = images
    if settings["detail_content_is_html"]:
        entry["body_html"] = sanitize_body_html(str(raw_body), str(entry["url"]))


def _api_item_to_entry(
    item: Any, settings: dict[str, Any], source: dict, tz_name: str
) -> dict | None:
    """把接口里的一条记录转成与 parse_list_items 同构的条目。

    正文在采集阶段就带进 entry（content/raw_content/images），
    process_entry 见到 entry 自带正文时跳过详情抓取直接入库。
    """
    if not isinstance(item, dict):
        return None
    title = clean_title(_dig(item, settings["title_field"]))
    raw_url = str(_dig(item, settings["url_field"]) or "").strip()
    if not raw_url and settings["url_template"]:
        item_id = _api_string(_dig(item, settings["id_field"]))
        # id 为空时 url_template 会退化成 "https://host/detail/" 这种非空串，
        # 绕过下面的空链接检查，导致整页条目共用一个 URL、去重后只剩第一条。
        if not item_id and "{id}" in settings["url_template"]:
            LOG.warning(
                "站点 %r 的接口条目缺少 id 字段 %r，无法套用 url_template，已跳过：%r",
                source.get("name"),
                settings["id_field"],
                str(title)[:100],
            )
            return None
        raw_url = settings["url_template"].replace("{id}", quote(item_id, safe=""))
    if not title and not raw_url:
        return None
    if not raw_url:
        LOG.warning(
            "站点 %r 的接口条目缺少链接字段 %r，已跳过：%r",
            source.get("name"),
            settings["url_field"],
            str(title)[:100],
        )
        return None
    # 接口常返回 "/p/1.html" 这类相对路径：HTML 路径在 parse_list_items 里
    # 由 urljoin(base_url, href) 补全，接口路径没有列表页可锚定，改用接口
    # 自身（或显式 base_url）作基准，否则详情抓取与入库 URL 都是不可访问
    # 的相对串。
    # 接口数据里的畸形链接（如 "https://[broken/p"）会让 urlsplit 抛
    # ValueError：一条坏链接不该中断整次采集——之前页累积的 all_items 会跟着
    # 一起丢掉，所以按条目跳过并告警。
    try:
        url = raw_url if urlsplit(raw_url).scheme else urljoin(
            settings["base_url"], raw_url
        )
    except ValueError:
        LOG.warning(
            "站点 %r 的接口条目链接无法解析，已跳过：%r（%r）",
            source.get("name"),
            str(title)[:100],
            analysis_contract.sanitize_url_for_log(raw_url),
        )
        return None
    if not _is_http_url(url):
        LOG.warning(
            "站点 %r 的接口条目链接不是 http(s)，已跳过：%r（%r）",
            source.get("name"),
            str(title)[:100],
            analysis_contract.sanitize_url_for_log(raw_url),
        )
        return None
    date_text = clean_text(_dig(item, settings["date_field"]))
    parsed = parse_datetime(date_text, settings["date_format"], tz_name)
    if parsed is None:
        # 接口只给时间、不给日期时（如 "12:00:00"）没有可用发布日期，
        # 交给 process_entry 按 unknown_date 处理，不在这里猜。
        parsed = parse_datetime(url, None, tz_name) if not date_text else None
    entry: dict[str, Any] = {
        "title": title,
        "url": url,
        "date_text": date_text,
        "parsed": parsed,
        "deadline_text": "",
        "deadline": None,
        "project_status": "",
        "api_id": _api_string(_dig(item, settings["id_field"])),
    }
    raw_body = _dig(item, settings["content_field"])
    if raw_body:
        text, images = (
            _html_to_text(str(raw_body))
            if settings["content_is_html"]
            else (str(raw_body), [])
        )
        if text:
            entry["content"] = clean_text(text)
            entry["raw_content"] = text
            entry["images"] = images
            if settings["content_is_html"]:
                # 接口源没有详情页可回抓，正文 HTML 必须在这里就从接口原文
                # 清洗出来；否则这条链路永远无法给前端提供富文本（此前 40 条
                # shpolicy_ssme 正是因此只有纯文本）。
                entry["body_html"] = sanitize_body_html(str(raw_body), url)
    if settings["author_field"]:
        entry["author"] = clean_text(_dig(item, settings["author_field"]))
    return entry


def _datastore_records(html: str, settings: dict[str, Any]) -> list[str]:
    """从首页或 dataproxy XML 中提取 CDATA 里的 record 片段。"""
    try:
        records = re.findall(settings["record_regex"], html, re.S)
    except re.error as exc:
        LOG.warning("datastore.record_regex 非法：%s", exc)
        return []
    return [str(item).strip() for item in records if str(item).strip()]


def _datastore_items(
    records: list[str],
    source: dict,
    settings: dict[str, Any],
    page_url: str,
) -> list[dict]:
    if not records:
        return []
    fragment = "<html><body><ul>" + "\n".join(records) + "</ul></body></html>"
    virtual_source = dict(source)
    virtual_source["item_xpath"] = settings["item_xpath"]
    return parse_list_items(
        fragment,
        virtual_source,
        settings["base_url"] or str(source.get("list_url") or page_url),
    )


def _datastore_page_url(settings: dict[str, Any], start: int, end: int) -> str:
    query = dict(settings["params"])
    query[settings["start_record_param"]] = str(start)
    query[settings["end_record_param"]] = str(end)
    query[settings["per_page_param"]] = str(settings["page_size"])
    base = settings["url"]
    separator = "&" if "?" in base else "?"
    return base + separator + urlencode(query)


def _collect_datastore_entries(
    source: dict,
    settings: dict[str, Any],
    *,
    cutoff: dt.datetime | None = None,
    known_urls: set[str] | None = None,
) -> dict[str, Any]:
    """按首页 CDATA + dataproxy POST 翻页采集，返回与 HTML 采集同构的结果。

    首页由 list_url 提供，record 以 CDATA 嵌在 script 中；后续页 POST
    到 datastore.url（大汉版通 dataproxy.jsp），每页返回 XML recordset。
    停止条件与 HTML/API 分页一致：max_pages、空页、整页早于 cutoff、
    连续若干页全是已入库链接，或达到 totalrecord。
    """
    from url_extract import fetch_text

    page_size = int(settings["page_size"])
    page_urls: list[str] = []
    all_items: list[dict] = []
    seen_urls: set[str] = set()
    pages = 0
    known_streak = 0
    stop_reason = "done"
    failure_detail: dict[str, Any] | None = None
    total = settings["total"] or None
    delay = float(source.get("delay", 0) or 0)
    is_project = source.get("listing_type") == "project_application"
    list_url = str(source.get("list_url") or "").strip()
    if not list_url:
        return {
            "items": [],
            "pages": 0,
            "page_urls": [],
            "stop_reason": "fetch_failed",
            "stop_detail": {
                "error_category": "config",
                "retry_after": None,
                "error_summary": "datastore list_url missing",
            },
        }
    render = bool(source.get("render"))
    page_validator = _pagination_url_validator(source)

    html = fetch_list_html(list_url, render, url_validator=page_validator)
    if not html:
        failure_detail = _pop_list_fetch_failure(list_url) or {
            "error_category": "network",
            "retry_after": None,
            "error_summary": "列表页抓取失败",
        }
        return {
            "items": [],
            "pages": 0,
            "page_urls": [],
            "stop_reason": "fetch_failed",
            "stop_detail": failure_detail,
        }
    pages = 1
    page_urls.append(list_url)
    first_records = _datastore_records(html, settings)
    if total is None:
        try:
            match = re.search(settings["total_regex"], html, re.S)
            total = int(match.group(1)) if match else None
        except (re.error, TypeError, ValueError):
            total = None
    first_items = _datastore_items(first_records, source, settings, list_url)
    if not first_items:
        return {
            "items": [],
            "pages": pages,
            "page_urls": page_urls,
            "stop_reason": "empty",
        }
    all_items.extend(first_items)
    seen_urls.update(item["url"] for item in first_items)

    configured_max_pages = int(settings["max_pages"])
    consumed = len(first_records)

    def _effective_max_pages() -> int:
        if configured_max_pages > 0:
            return max(1, min(configured_max_pages, 500))
        # 总数未知时最多 50 页；已知总数时由 consumed >= total 终止，
        # 仍受 500 页硬上限约束（短页场景不会因 ceil(total/page_size)
        # 低估页数而提前停止）。
        return 500 if total is not None else 50

    def _has_older_page(items: list[dict]) -> bool:
        parsed_dates = [item["parsed"] for item in items if item.get("parsed")]
        return (
            not is_project
            and cutoff is not None
            and settings["stop_when_older_than_cutoff"]
            and len(parsed_dates) == len(items)
            and max(parsed_dates) < cutoff
        )

    # 首页也要参与「连续 N 页全部已入库」判断：此前只在第 2 页起的循环里
    # 累计 known_streak，stop_after_known_pages=1 时首页全已知仍然会继续翻页。
    if known_urls is not None and settings["stop_after_known_pages"] > 0:
        known_streak = (
            1
            if all(item["url"] in known_urls for item in first_items)
            else 0
        )
    if total is not None:
        first_page_complete = consumed >= total
    else:
        first_page_complete = consumed < page_size
    if (
        settings["stop_after_known_pages"] > 0
        and known_streak >= settings["stop_after_known_pages"]
    ):
        stop_reason = "known_pages"
    elif _has_older_page(first_items):
        stop_reason = "cutoff"
    elif first_page_complete:
        stop_reason = "done"
    else:
        page = 2
        while page <= _effective_max_pages():
            if total is not None and consumed >= total:
                stop_reason = "done"
                break
            if delay > 0:
                time.sleep(delay)
            # 按首页实际消费的原始记录数推进 startrecord：短首页（如返回 20 条
            # 而 page_size=25）下一页从第 21 条开始，不会跳过 21–25。
            start = consumed + 1
            end = consumed + page_size
            page_url = _datastore_page_url(settings, start, end)
            try:
                xml = fetch_text(
                    page_url,
                    method=settings["method"],
                    payload=settings["payload"] or None,
                    form_payload=bool(settings["payload"]),
                    headers=settings["headers"],
                    url_validator=page_validator,
                    legacy_renegotiation=settings["legacy_ssl"],
                )
            except Exception as exc:
                LOG.warning(
                    "datastore 翻页失败（第 %d 页）：%s",
                    page,
                    analysis_contract.sanitize_log_text(exc),
                )
                stop_reason = "fetch_failed"
                failure_detail = _failure_detail(exc)
                break
            pages = page
            page_urls.append(page_url)
            if total is None:
                try:
                    match = re.search(settings["total_regex"], xml, re.S)
                    total = int(match.group(1)) if match else None
                except (re.error, TypeError, ValueError):
                    total = None
            records = _datastore_records(xml, settings)
            page_items = _datastore_items(records, source, settings, page_url)
            if not page_items:
                stop_reason = "empty"
                break
            consumed += len(records)
            fresh_items = []
            for item in page_items:
                if item["url"] in seen_urls:
                    continue
                seen_urls.add(item["url"])
                fresh_items.append(item)
            if not fresh_items:
                stop_reason = "empty"
                break
            all_items.extend(fresh_items)
            if _has_older_page(page_items):
                stop_reason = "cutoff"
                break
            if known_urls is not None and settings["stop_after_known_pages"] > 0:
                page_known = all(item["url"] in known_urls for item in page_items)
                known_streak = known_streak + 1 if page_known else 0
                if known_streak >= settings["stop_after_known_pages"]:
                    stop_reason = "known_pages"
                    break
            if total is not None:
                if consumed >= total:
                    stop_reason = "done"
                    break
            elif len(records) < page_size:
                stop_reason = "done"
                break
            page += 1
        else:
            stop_reason = "max_pages"

    LOG.info(
        "[%s] datastore 采集 %d 页（停止原因：%s），解析 %d 条%s",
        source.get("name"),
        pages,
        stop_reason,
        len(all_items),
        f"，记录总数 {total}" if total is not None else "",
    )
    result: dict[str, Any] = {
        "items": all_items,
        "pages": pages,
        "page_urls": page_urls,
        "stop_reason": stop_reason,
    }
    if failure_detail is not None:
        result["stop_detail"] = failure_detail
    return result


def _collect_api_entries(
    source: dict,
    settings: dict[str, Any],
    *,
    cutoff: dt.datetime | None = None,
    known_urls: set[str] | None = None,
) -> dict[str, Any]:
    """按接口翻页采集条目，返回与 collect_list_entries_detailed 同构的结果。

    翻页终止条件与 HTML 分页保持一致：达到 max_pages、本页没有新条目、
    整页日期都早于 cutoff（stop_when_older_than_cutoff）、或连续若干页
    全是已入库链接（stop_after_known_pages）。
    """
    from url_extract import fetch_json

    api_validator = _api_url_validator(settings)
    detail_validator = _api_detail_url_validator(settings)
    tz_name = source.get("timezone") or "Asia/Shanghai"
    is_project = source.get("listing_type") == "project_application"
    delay = float(source.get("delay", 0) or 0)
    page_urls: list[str] = []
    all_items: list[dict] = []
    seen_urls: set[str] = set()
    pages = 0
    known_streak = 0
    stop_reason = "done"
    failure_detail = None
    total: int | None = None

    for offset in range(settings["max_pages"]):
        # 等待放在每轮开头（首轮不睡）：放在末尾的话，因 max_pages 自然
        # 走完时最后一页抓完还会白等一次 delay。
        if offset and delay > 0:
            time.sleep(delay)
        page = settings["start_page"] + offset
        page_url = _api_page_url(settings, page)
        payload = (
            _api_request_payload(settings, page)
            if settings["method"] == "POST"
            else None
        )
        try:
            data = fetch_json(
                page_url,
                method=settings["method"],
                payload=payload,
                headers=settings["headers"],
                # 接口型源没有 list_url 可锚定分页白名单，改以配置的 api.url
                # 为可信目标：重定向到未配置主机一律按公网策略校验，避免
                # 可信接口被篡改后把爬虫导向内网。
                url_validator=api_validator,
                legacy_renegotiation=settings["legacy_ssl"],
                form_payload=settings["payload_format"] == "form",
            )
        except Exception as exc:
            LOG.warning(
                "接口翻页失败（第 %d 页）：%s",
                page,
                analysis_contract.sanitize_log_text(exc),
            )
            stop_reason = "fetch_failed"
            failure_detail = _failure_detail(exc)
            break
        if settings["html_path"]:
            html_fragment = _dig(data, settings["html_path"])
            if not isinstance(html_fragment, str) or not html_fragment.strip():
                LOG.warning(
                    "接口返回里 html_path=%r 不是非空 HTML 字符串，停止翻页",
                    settings["html_path"],
                )
                stop_reason = "empty"
                break
            page_raw_count = _count_list_nodes(html_fragment, source)
            raw_items = parse_list_items(html_fragment, source, settings["base_url"])
        else:
            raw_items = data if settings.get("root_array") else _dig(data, settings["items_path"])
            if isinstance(raw_items, list) and settings["item_path"]:
                # 有些接口把真实字段包在 results[].source 里：先按 item_path
                # 逐条解包，再交给 _api_item_to_entry，避免把包装层当条目。
                raw_items = [_dig(item, settings["item_path"]) for item in raw_items]
            if not isinstance(raw_items, list):
                LOG.warning(
                    "接口返回里 items_path=%r 不是数组，停止翻页",
                    settings["items_path"],
                )
                stop_reason = "empty"
                break
            page_raw_count = len(raw_items)
        if total is None and settings["total_path"]:
            raw_total = _dig(data, settings["total_path"])
            try:
                total = int(raw_total)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                total = None
        pages += 1
        page_urls.append(page_url)
        if not raw_items:
            stop_reason = "empty"
            break
        # page_items 保留本页全部有效条目（含与前面页重复的），早停判断要用
        # 它的完整视图；fresh_items 才是跨页去重后真正新增的条目。
        # 只拿去重结果判早停会漏抓：例如第 2 页是「重复的 A + 已入库的 B」，
        # 去重后只剩 B，stop_after_known_pages=1 会误判整页已入库而停止，
        # 后面的页再也走不到；整页日期都早于窗口的判断同样会被去重削弱。
        page_items: list[dict] = []
        fresh_items: list[dict] = []
        for item in raw_items:
            entry = item if settings["html_path"] else _api_item_to_entry(
                item, settings, source, tz_name
            )
            if entry is None:
                continue
            page_items.append(entry)
            if entry["url"] in seen_urls:
                continue
            seen_urls.add(entry["url"])
            if settings["detail_url"] and not entry.get("content"):
                _api_fill_detail(entry, item, settings, detail_validator, delay=delay)
            fresh_items.append(entry)
        if not page_items or not fresh_items:
            stop_reason = "empty"
            break
        all_items.extend(fresh_items)

        parsed_dates = [item["parsed"] for item in page_items if item.get("parsed")]
        # 与 HTML 分页同一口径：项目申报页的日期是公告发布日期，整页都在
        # 窗口之前不代表后面没有仍在受理的项目，禁止据此早停。
        if (
            not is_project
            and cutoff is not None
            and settings["stop_when_older_than_cutoff"]
            and len(parsed_dates) == len(page_items)
            and max(parsed_dates) < cutoff
        ):
            stop_reason = "cutoff"
            break

        if known_urls is not None and settings["stop_after_known_pages"] > 0:
            page_known = all(item["url"] in known_urls for item in page_items)
            known_streak = known_streak + 1 if page_known else 0
            if known_streak >= settings["stop_after_known_pages"]:
                stop_reason = "known_pages"
                break

        # pages 是本轮已抓页数；start_page=0 或 offset 模式下 page 是绝对页码，
        # 用 page*page_size 会把 offset 之前的页也算进去，导致少抓一页。
        if total is not None and pages * settings["page_size"] >= total:
            stop_reason = "done"
            break
        if page_raw_count < settings["page_size"]:
            # 不足一页即最后一页，省掉一次必然为空的请求；HTML 片段按过滤前
            # 的匹配节点数判断，避免个别无效条目把整页误判为末页。
            stop_reason = "done"
            break
    else:
        # for 正常走完（没被任何 break 打断）说明是 max_pages 把抓取截断的：
        # 否则 stop_reason 会停在初值 "done"，运维会误以为数据已经取全。
        stop_reason = "max_pages"

    LOG.info(
        "[%s] 接口采集 %d 页（停止原因：%s），解析 %d 条%s",
        source.get("name"),
        pages,
        stop_reason,
        len(all_items),
        f"，接口报告总数 {total}" if total is not None else "",
    )
    result: dict[str, Any] = {
        "items": all_items,
        "pages": pages,
        "page_urls": page_urls,
        "stop_reason": stop_reason,
    }
    if failure_detail is not None:
        result["stop_detail"] = failure_detail
    return result


def collect_list_entries_detailed(
    source: dict,
    *,
    cutoff: dt.datetime | None = None,
    known_urls: set[str] | None = None,
) -> dict[str, Any]:
    """抓取列表页并返回条目、页数与停止原因。

    pagination.mode:
    - none: 只抓 list_urls/list_url（旧行为）；
    - template: 抓 list_url 后按 url_template 生成后续页；
    - next: 按 next_url_xpath 或“下一页”链接跟随；
    - auto: 有 url_template 时按模板，否则按下一页链接。

    接口型源（source["api"] 已由 load_config 归一）完全不走 HTML 分页，
    条目与正文都来自后端 JSON 接口。
    """
    datastore_settings = _datastore_settings(source)
    if datastore_settings is not None:
        return _collect_datastore_entries(
            source, datastore_settings, cutoff=cutoff, known_urls=known_urls
        )
    api_settings = _api_settings(source)
    if api_settings is not None:
        return _collect_api_entries(
            source, api_settings, cutoff=cutoff, known_urls=known_urls
        )
    settings = _pagination_settings(source)
    fixed_urls = [str(url) for url in (source.get("list_urls") or [source["list_url"]])]
    fixed_mode = settings["mode"] == "none" or bool(source.get("list_urls"))
    is_project = source.get("listing_type") == "project_application"
    pending = list(fixed_urls)
    all_items: list[dict] = []
    seen_urls: set[str] = set()
    visited_pages: set[str] = set()
    page_urls: list[str] = []
    pages = 0
    known_streak = 0
    fixed_failed = False
    fixed_empty = False
    stop_reason = "done"
    failure_detail = None
    render = bool(source.get("render"))
    delay = float(source.get("delay", 0))
    page_validator = _pagination_url_validator(source)

    while pending:
        page_url = pending.pop(0)
        if page_url in visited_pages:
            continue
        if not fixed_mode and pages >= int(settings["max_pages"]):
            stop_reason = "max_pages"
            break
        visited_pages.add(page_url)
        html = fetch_list_html(page_url, render, url_validator=page_validator)
        if not html:
            page_detail = _pop_list_fetch_failure(page_url) or {
                "error_category": "network",
                "retry_after": None,
                "error_summary": "列表页抓取失败",
            }
            if fixed_mode:
                fixed_failed = True
                if failure_detail is None or page_detail["error_category"] in (
                    "rate_limit",
                    "auth",
                    "timeout",
                ):
                    failure_detail = page_detail
                LOG.warning(
                    "固定列表页抓取失败，继续下一页：%s",
                    analysis_contract.sanitize_url_for_log(page_url),
                )
                continue
            stop_reason = "fetch_failed"
            failure_detail = page_detail
            break
        items = parse_list_items(html, source, page_url)
        if not items and not render:
            LOG.info(
                "列表解析为空，尝试 Chrome 渲染 %s",
                analysis_contract.sanitize_url_for_log(page_url),
            )
            rendered = fetch_html_with_browser(page_url, url_validator=page_validator)
            if rendered:
                # 后续找下一页/模板探测必须基于渲染后的 DOM。
                html = rendered
                items = parse_list_items(html, source, page_url)
        pages += 1
        page_urls.append(page_url)
        if not items:
            if fixed_mode:
                fixed_empty = True
                LOG.warning(
                    "固定列表页没有解析到条目，继续下一页：%s",
                    analysis_contract.sanitize_url_for_log(page_url),
                )
                continue
            stop_reason = "empty"
            break
        for item in items:
            url = item["url"]
            if url in seen_urls:
                continue
            seen_urls.add(url)
            all_items.append(item)

        parsed_dates = [item["parsed"] for item in items if item.get("parsed")]
        # 项目申报页的 parsed 是公告发布日期，不是截止时间；整页公告都
        # 发布于窗口之前并不代表后面的页没有仍在受理的项目，禁止据此早停。
        if (
            not fixed_mode
            and not is_project
            and cutoff is not None
            and settings["stop_when_older_than_cutoff"]
            and len(parsed_dates) == len(items)
            and max(parsed_dates) < cutoff
        ):
            stop_reason = "cutoff"
            break

        if (
            not fixed_mode
            and known_urls is not None
            and int(settings["stop_after_known_pages"]) > 0
        ):
            page_known = all(item["url"] in known_urls for item in items)
            known_streak = known_streak + 1 if page_known else 0
            if known_streak >= int(settings["stop_after_known_pages"]):
                stop_reason = "known_pages"
                break

        if not fixed_mode and settings["mode"] in {"template", "auto"} and settings["url_template"]:
            if pages == 1:
                pending.extend(_template_page_urls(html, page_url, source, settings))
        elif not fixed_mode and settings["mode"] in {"next", "auto"}:
            next_url = _find_next_page_url(html, page_url, source, settings)
            if next_url and next_url not in visited_pages:
                pending.append(next_url)
            else:
                stop_reason = "no_next"
        time.sleep(delay)

    if fixed_mode and not all_items:
        if fixed_failed:
            stop_reason = "fetch_failed"
        elif fixed_empty:
            stop_reason = "empty"
    result = {
        "items": all_items,
        "pages": pages,
        "page_urls": page_urls,
        "stop_reason": stop_reason,
    }
    if failure_detail is not None and stop_reason == "fetch_failed":
        result["stop_detail"] = failure_detail
    return result


def collect_list_entries(
    source: dict,
    *,
    cutoff: dt.datetime | None = None,
    known_urls: set[str] | None = None,
) -> list[dict]:
    """兼容旧调用：只返回条目列表。"""
    return collect_list_entries_detailed(
        source, cutoff=cutoff, known_urls=known_urls
    )["items"]


def fetch_article_html(
    url: str, *, url_validator: Callable[[str], None] | None = None
) -> tuple[str, bool] | None:
    """Fetch an article, returning (html, already_rendered).

    already_rendered tells extract_article whether the HTML came from the
    browser fallback, so it must not launch Chromium a second time just because
    GNE still considers the content short or empty.
    """
    try:
        return (
            fetch_html(url, url_validator=url_validator, pin_connection=False),
            False,
        )
    except urllib.error.HTTPError as exc:
        # 404/410/500 之类渲染后仍然是同样的错误，回退只会白等一次浏览器
        # 启动（实测单条 1.84s）；只有“被拒绝”的错误才值得换浏览器再试。
        if exc.code not in BROWSER_FALLBACK_HTTP_CODES:
            LOG.warning(
                "直接抓取文章失败 %s (HTTP %s)，不回退浏览器。",
                analysis_contract.sanitize_url_for_log(url),
                exc.code,
            )
            return None
        LOG.warning(
            "直接抓取文章被拒绝 %s (HTTP %s)，尝试浏览器。",
            analysis_contract.sanitize_url_for_log(url),
            exc.code,
        )
        rendered = fetch_html_with_browser(url, url_validator=url_validator)
        return (rendered, True) if rendered else None
    except UnsafeUrlError:
        LOG.warning(
            "文章地址被安全校验拒绝：%s",
            analysis_contract.sanitize_url_for_log(url),
        )
        return None
    except Exception as exc:
        LOG.warning(
            "直接抓取文章失败 %s (%s)，尝试浏览器。",
            analysis_contract.sanitize_url_for_log(url),
            analysis_contract.sanitize_log_text(exc),
        )
        rendered = fetch_html_with_browser(url, url_validator=url_validator)
        return (rendered, True) if rendered else None


def extract_article(
    html: str,
    url: str,
    *,
    already_rendered: bool = False,
    title_xpath: str = "",
    publish_time_xpath: str = "",
    body_xpath: str = "",
    body_mode: str = "",
    url_validator: Callable[[str], None] | None = None,
) -> dict | None:
    """用已抓取的 HTML 抽取一篇文章（与 url_extract.extract_article 共用实现）。

    历史原因这里曾维护一份独立的抽取/渲染回退逻辑，与 url_extract.py 的版本
    逐渐分叉（阈值、图片补全、视频判定不一致）。现在统一委托给
    url_extract.extract_from_html，避免两处行为漂移。already_rendered=True
    表示 HTML 已由浏览器渲染过，抽取层不得再次启动 Chromium。
    """
    extractor = GeneralNewsExtractor()
    return extract_from_html(
        html,
        url,
        extractor,
        allow_browser=True,
        url_validator=url_validator,
        already_rendered=already_rendered,
        title_xpath=title_xpath,
        publish_time_xpath=publish_time_xpath,
        body_xpath=body_xpath,
        body_mode=body_mode,
    )


def save_article(
    conn: sqlite3.Connection,
    source: str,
    url: str,
    *,
    list_title: str = "",
    title: str = "",
    publish_time: str = "",
    publish_time_source: str = "",
    publish_time_raw: str = "",
    list_publish_time: str = "",
    title_source: str = "",
    deadline: str = "",
    deadline_raw: str = "",
    project_status: str = "",
    timezone: str = "",
    author: str = "",
    content: str = "",
    raw_content: str = "",
    body_html: str = "",
    images: list[str] | None = None,
    status: str,
    error: str = "",
    content_hash: str = "",
    archive_payload: str | bytes | None = None,
    archive_kind: str = "",
    archive_content_type: str = "text/html; charset=utf-8",
    commit: bool = True,
    run_id: str | None = None,
    emit_outbox: bool = True,
    namespace: str | None = None,
    origin: str = "crawl",
) -> str:
    """Insert or update one article with partial-update semantics.

    空值表示"这次没有拿到该字段"，不会覆盖库中已有内容：重新抓取失败、
    文章被判过期或正文抽取失败时只更新 status/error，已经成功抓到的
    正文、标题、发布时间不会被清空。状态始终按本次结果覆盖。

    images 单独区分三态：None=本次未提供（保留旧值）；[]=明确无图（清空）；
    非空列表=覆盖。旧实现把 [] 也当成"未提供"，导致图片一旦入库就无法清空。
    抓取流程用 normalize_images_for_update 把"抽取不到图"归一为 None，
    只有调用方显式传 [] 才清空，避免成功重抓因抽取失败抹掉历史图片。
    """
    article_id = article_id_for(source, url)
    # 无法换算（缺 timezone / 解析失败）时写 NULL 而不是空串：查询侧对 NULL
    # 回退旧的 wall-clock 比较，空串会让这类行被日期过滤漏掉。
    publish_time_utc = publish_time_to_utc(publish_time, timezone) or None
    images_json = (
        json.dumps(images, ensure_ascii=False) if images is not None else None
    )
    stamp = now_iso()
    if not content_hash and content:
        content_hash = content_hash_for(title or list_title, content)
    if commit and not conn.in_transaction:
        analysis_contract.begin_immediate_with_retry(conn)
    try:
        conn.execute(
        """
        INSERT INTO articles (
            article_id, source, url, list_title, title, publish_time,
            publish_time_utc, publish_time_source, publish_time_raw,
            list_publish_time, title_source, deadline, deadline_raw,
            project_status, timezone, author, content,
            content_length, content_hash, raw_content, body_html, images, status, error,
            first_seen_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source, url) DO UPDATE SET
            article_id = excluded.article_id,
            list_title = COALESCE(NULLIF(excluded.list_title, ''), articles.list_title),
            title = COALESCE(NULLIF(excluded.title, ''), articles.title),
            publish_time = COALESCE(NULLIF(excluded.publish_time, ''), articles.publish_time),
            publish_time_utc = CASE
                WHEN excluded.publish_time <> '' THEN excluded.publish_time_utc
                ELSE articles.publish_time_utc
            END,
            -- 来源必须与本次写入的时间绑定：本次没拿到时间（unknown_date）
            -- 时不能改来源，否则旧时间会挂着新来源。
            publish_time_source = CASE
                WHEN excluded.publish_time <> ''
                THEN COALESCE(NULLIF(excluded.publish_time_source, ''), articles.publish_time_source)
                ELSE articles.publish_time_source
            END,
            -- 原始时间必须与本次写入的 publish_time 同步：回退到列表日期时
            -- 要显式清掉旧详情原文，否则会出现 source=list 却挂详情原文。
            publish_time_raw = CASE
                WHEN excluded.publish_time <> '' THEN excluded.publish_time_raw
                ELSE articles.publish_time_raw
            END,
            list_publish_time = COALESCE(NULLIF(excluded.list_publish_time, ''), articles.list_publish_time),
            title_source = COALESCE(NULLIF(excluded.title_source, ''), articles.title_source),
            -- 项目申报字段：本次给出了新的截止原文时，deadline 必须与它同步：
            -- 解析失败（如“常年受理”）要清空旧解析值，否则会继续用过期截止
            -- 时间过滤该行；本次没给原文才保留旧值。
            deadline = CASE
                WHEN excluded.deadline_raw <> '' THEN excluded.deadline
                ELSE COALESCE(NULLIF(excluded.deadline, ''), articles.deadline)
            END,
            deadline_raw = COALESCE(NULLIF(excluded.deadline_raw, ''), articles.deadline_raw),
            project_status = COALESCE(NULLIF(excluded.project_status, ''), articles.project_status),
            timezone = COALESCE(NULLIF(excluded.timezone, ''), articles.timezone),
            author = COALESCE(NULLIF(excluded.author, ''), articles.author),
            content = COALESCE(NULLIF(excluded.content, ''), articles.content),
            content_length = CASE WHEN excluded.content <> ''
                THEN length(excluded.content) ELSE articles.content_length END,
            -- 指纹必须与 content 同步：本次写了新正文就用新指纹；本次没写正文
            -- （只更新状态）时保留旧指纹，避免状态更新把旧正文的指纹抹掉。
            content_hash = CASE WHEN excluded.content <> ''
                THEN excluded.content_hash ELSE articles.content_hash END,
            raw_content = COALESCE(NULLIF(excluded.raw_content, ''), articles.raw_content),
            body_html = COALESCE(NULLIF(excluded.body_html, ''), articles.body_html),
            images = CASE WHEN excluded.images IS NULL
                THEN articles.images ELSE excluded.images END,
            status = excluded.status,
            error = excluded.error,
            updated_at = excluded.updated_at
        """,
        (
            article_id,
            source,
            url,
            list_title,
            title,
            publish_time,
            publish_time_utc,
            publish_time_source,
            publish_time_raw,
            list_publish_time,
            title_source,
            deadline,
            deadline_raw,
            project_status,
            timezone,
            author,
            content,
            len(content),
            content_hash,
            raw_content,
            body_html,
            images_json,
            status,
            error,
            stamp,
            stamp,
        ),
        )
        sync_article_analysis_state(
            conn,
            source,
            url,
            run_id=run_id,
            origin=origin,
            namespace=namespace,
            emit_outbox=emit_outbox,
        )
        if commit:
            conn.commit()
    except BaseException:
        if commit:
            conn.rollback()
        raise
    if commit:
        # 原文归档是旁路能力：写盘/索引失败只记日志，不能把已成功入库的文章
        # 改写成抓取失败。相同内容按 sha256 去重，重复抓取不会重复占盘。
        # commit=False 时由调用方在提交后调用 archive_saved_article，
        # 避免归档索引写入尚未提交、随后又回滚的事务。
        if archive_payload is not None and archive_kind:
            archive_saved_article(
                conn,
                article_id=article_id,
                source=source,
                url=url,
                payload=archive_payload,
                kind=archive_kind,
                content_type=archive_content_type,
            )
    return article_id


def archive_saved_article(
    conn: sqlite3.Connection,
    *,
    article_id: str,
    source: str,
    url: str,
    payload: str | bytes,
    kind: str,
    content_type: str = "text/html; charset=utf-8",
) -> None:
    """Best-effort archive a committed article; never raise to callers."""
    try:
        article_archive.archive_article(
            conn,
            article_id=article_id,
            source=source,
            url=url,
            payload=payload,
            kind=kind,
            content_type=content_type,
        )
    except Exception:
        LOG.exception(
            "归档原文失败（不影响文章入库）: %s",
            analysis_contract.sanitize_url_for_log(url),
        )


def should_skip_stored(
    conn: sqlite3.Connection,
    source: str,
    url: str,
    cutoff: dt.datetime,
    timezone_name: str,
) -> bool:
    """已入库的条目是否可以跳过。

    ok 是“已成功抓到且在当前窗口内”，永远跳过。
    old 是“当时确认早于窗口”；判过期时同时写了当时的发布时间，因此只要它
    仍早于当前窗口，结论不变。放宽 --days/--since 让窗口前移后重新抓取，
    避免历史数据只能靠 --force 全量重抓。

    时区优先用行内记录的那一个：站点 timezone 配置被修正后，旧行的墙钟是
    按旧时区写入的，用当前配置重解析会把边界条目判错。

    publish_time 为空或格式无法解析（例如旧版写入的中文日期）时返回 False，
    也就是重抓一次：宁可多抓一次，也不要让一批条目永远停留在无法判定的状态。
    """
    row = conn.execute(
        "SELECT status, publish_time, timezone, deadline, content_hash FROM articles "
        "WHERE source = ? AND url = ?",
        (source, url),
    ).fetchone()
    if row is None:
        return False
    if row[0] == "ok":
        return True
    if row[0] == "duplicate":
        # 重复行只在同站点仍有同指纹的规范 ok 行时才跳过；规范行被删或
        # --force 重抓后正文变了，就重新抓取，让该 URL 有机会升级为 ok。
        canonical = conn.execute(
            "SELECT 1 FROM articles WHERE source = ? AND content_hash = ? "
            "AND status = 'ok' AND url <> ? LIMIT 1",
            (source, row[4] or "", url),
        ).fetchone()
        return canonical is not None
    if row[0] != "old":
        return False
    # 行内时区可能是历史版本写入的非法名：get_timezone() 会静默回落到运行环境
    # 本地时区，边界条目会被判错，这里先归一再用（空值仍回落到站点配置）。
    stored_tz = resolve_timezone_name(
        row[2], timezone_name, site_name=source, origin="row", log_level=logging.DEBUG
    )
    stored_date = parse_datetime(row[1] or "", None, stored_tz)
    if stored_date is None and row[3]:
        # 没有 publish_time 时改用 deadline 判定：项目行未配置 date_xpath 时
        # 只有 deadline 可用。注意调用顺序——_process_project_entry 先调
        # _refresh_project_listing（它已按 deadline 算好 status），这里只处理
        # 状态不是 ok/old、或刷新未覆盖到的行；两者结论可能不一致（发布在窗口
        # 外而截止在窗口内），以 deadline 为准更符合项目申报语义。
        stored_date = parse_datetime(row[3] or "", None, stored_tz)
    return stored_date is not None and stored_date < cutoff


def _refresh_project_listing(
    conn: sqlite3.Connection,
    source_name: str,
    url: str,
    title: str,
    deadline_text: str,
    deadline_dt: dt.datetime | None,
    deadline_raw: str,
    project_status: str,
    cutoff: dt.datetime,
    timezone_name: str,
    content_required: bool,
    publish_text: str = "",
    publish_raw: str = "",
    has_date_xpath: bool = False,
    run_id: str | None = None,
    namespace: str | None = None,
) -> str | None:
    """刷新已入库项目行的列表字段与窗口状态，不抓详情。

    返回 None 表示该行不存在或不是 ok/old，交由后续正常流程处理；
    返回 "skip" 表示列表字段与状态都没有变化；返回 "ok"/"old" 表示已刷新；
    返回 "retry" 表示仍需继续抓正文：列表状态从 old 恢复为 ok，或
    content_required 从 false 改成 true 后已入库的 ok 行正文仍缺失。
    """
    row = conn.execute(
        "SELECT status, title, deadline, deadline_raw, project_status, "
        "publish_time, publish_time_utc, content_length, title_source, "
        "publish_time_source, publish_time_raw, list_publish_time, timezone "
        "FROM articles WHERE source = ? AND url = ?",
        (source_name, url),
    ).fetchone()
    if row is None or row[0] not in ("ok", "old"):
        return None
    old_status = str(row[0])
    old_title = str(row[1] or "")
    old_deadline = str(row[2] or "")
    old_raw = str(row[3] or "")
    old_project_status = str(row[4] or "")
    # 只认 publish_time：早期空串兼容写法会把 UTC 墙钟当本地墙钟（差 8 小时，
    # 跨日边界会错一天），这里不再回落到 publish_time_utc。
    old_publish = str(row[5] or "")
    # 旧 UTC 墙钟只参与「值是否变化」的比较，不直接写库：新的 utc 一律由
    # new_publish 重新换算，避免沿用与本地墙钟不再匹配的旧换算结果。
    old_publish_utc = str(row[6] or "")
    old_content_length = int(row[7] or 0)
    old_title_source = str(row[8] or "")
    old_publish_source = str(row[9] or "")
    old_publish_raw = str(row[10] or "")
    old_list_publish = str(row[11] or "")
    # 行内记录的时区是旧墙钟的解释口径：站点 timezone 配置被修正后，沿用旧
    # 墙钟时必须按它换算 UTC，否则同一串墙钟会被当成新时区的本地时间（差 8
    # 小时以上），API 展示与 published_from/published_to 过滤都会错位。
    # 空值表示写入时的口径未知（不能拿站点配置冒充）；非空但非法的历史值先
    # 归一再用，否则 get_timezone() 会静默回落到运行环境时区，换算随之错位。
    # 脏值判定用未 strip 的原文：首尾带空白的合法名也属于要写回一次的历史值。
    old_timezone_raw = str(row[12] or "")
    old_timezone = ""
    if old_timezone_raw.strip():
        old_timezone = resolve_timezone_name(
            old_timezone_raw, timezone_name, site_name=source_name, origin="row"
        )
    # content_required 从 false 改成 true 后，之前以“列表字段完整”入库的 ok 行
    # 正文仍为空；必须按正文要求重新抓详情，不能因为列表字段没变就 skip。
    content_missing = content_required and old_content_length < MIN_CONTENT_LENGTH
    new_title = title or old_title
    # 项目行的 publish_time 只来自列表发布日期（date_xpath），与 deadline 无关：
    # 配了 date_xpath 且本次解析成功才写；解析失败保留旧值，避免列表页临时
    # 抖动抹掉已有日期；完全没配 date_xpath 的站点清空，防止从新闻模式切过来
    # 的历史发布时间把项目行混进 published_from/published_to 的结果里。
    keep_legacy_publish = False
    if has_date_xpath:
        new_publish = publish_text or old_publish
        if publish_text:
            new_publish_source = "list"
            new_publish_raw = publish_raw
            new_list_publish = publish_text
        elif old_publish:
            # 本次列表日期解析失败而沿用旧值：旧值可能来自新闻模式的详情日期
            # （source=xpath 等），语义上不是列表发布日期。保留是为了不丢时间，
            # 但不会自动改写成 list；要清空需临时移除 date_xpath 重抓。
            new_publish_source = old_publish_source
            new_publish_raw = old_publish_raw
            new_list_publish = old_list_publish
            keep_legacy_publish = old_publish_source != "list"
        else:
            # 没有任何可沿用的本地墙钟：来源/原文/列表日期一并清空，避免出现
            # 「有 list_publish_time 却没有 publish_time」的不一致状态。
            new_publish_source = ""
            new_publish_raw = ""
            new_list_publish = ""
    else:
        new_publish = ""
        new_publish_source = ""
        new_publish_raw = ""
        new_list_publish = ""
    # 接受本次列表日期时按站点当前时区换算，并把它同步写入行内 timezone，
    # 让墙钟与 UTC 换算口径始终自洽；沿用旧墙钟时用行内记录的时区，配置改过
    # 也不会把旧墙钟按新时区重算。
    # 行内 timezone 为空表示写入时的口径未知（v6 之前的历史行迁移不会回填）：
    # 已有 publish_time_utc 就原样沿用，没有才按站点配置换算，且都不把这个猜测
    # 回写进行内——否则「未知」会被固化成一个确定的时区，之后每轮都 skip，
    # 换算错误再也无法纠正（站点 timezone 配置被修正过的历史行就是这条路径）。
    tz_guessed = False
    tz_config_missing = False
    if publish_text:
        # 站点配置的 timezone 缺失（写成空串）时保留行内已知口径：否则
        # publish_time_to_utc 拿不到时区会返回空串，行内 timezone 也会被清成 NULL，
        # 「已知」降级成「未知」，published_from/published_to 只能退化成墙钟比较。
        effective_timezone = timezone_name or old_timezone
        new_publish_utc = publish_time_to_utc(new_publish, effective_timezone) or ""
        new_timezone = effective_timezone
        if not timezone_name:
            tz_config_missing = True
    elif new_publish:
        if old_timezone:
            new_publish_utc = publish_time_to_utc(new_publish, old_timezone) or ""
            new_timezone = old_timezone
        elif old_publish_utc:
            new_publish_utc = old_publish_utc
            new_timezone = ""
        else:
            # 猜出来的 utc 下一轮会成为「行内时区缺失但已有 utc」分支的可信旧值被
            # 继续沿用，站点配置日后修正也不会自动重算，只能 --force；宁可有值可
            # 过滤，也不保持 NULL。
            new_publish_utc = publish_time_to_utc(new_publish, timezone_name) or ""
            new_timezone = ""
            tz_guessed = True
    else:
        # 没有本地墙钟的行不必补一个时区，否则排查时会误以为它带可信发布时间。
        new_publish_utc = ""
        new_timezone = old_timezone
    # 本次没有给出截止原文时保留旧解析值；给出了就与原文同步，解析失败
    # 意味着旧截止时间已经失效，必须清空而不是继续沿用。
    new_deadline = deadline_text if deadline_raw else old_deadline
    new_raw = deadline_raw if deadline_raw else old_raw
    new_project_status = project_status or old_project_status
    new_status = old_status
    if deadline_raw:
        if deadline_text and deadline_dt is not None:
            new_status = "old" if deadline_dt < cutoff else "ok"
        elif old_status == "old":
            # 原来按 deadline 判 old，本次截止时间变成“常年受理”等不可解析文本：
            # 不能再维持 old，否则默认查询永远看不到这一行。
            new_status = "ok"
    unchanged = (new_title, new_deadline, new_raw, new_project_status, new_status) == (
        old_title,
        old_deadline,
        old_raw,
        old_project_status,
        old_status,
    )
    if old_title_source != "list_title":
        # 旧行可能来自新闻模式（gne_default）；项目行必须带 list_title 标记，
        # 否则查询侧按 title_source 识别项目行会漏掉它。
        unchanged = False
    if (
        new_publish,
        new_publish_utc,
        new_publish_source,
        new_publish_raw,
        new_list_publish,
    ) != (
        old_publish,
        old_publish_utc,
        old_publish_source,
        old_publish_raw,
        old_list_publish,
    ):
        # 值相同但来源/原文不同的历史新闻行（publish_time_source=xpath）也要刷新，
        # 否则项目行永远带着新闻模式的来源标记，无法自愈成 list。
        unchanged = False
    if new_timezone != old_timezone:
        # 接受本次列表日期时补写行内 timezone，让墙钟与 UTC 的换算依据可自证；
        # 沿用旧墙钟且行内时区缺失时 new_timezone 保持空，不把猜测写库。
        unchanged = False
    if old_timezone and old_timezone_raw != old_timezone:
        # 行内时区名是历史脏值（如 "Asia/Shangha"）：本轮已按归一值换算，再把
        # 合法名写回，避免每轮都要重新猜一次，也避免配置修好后仍留着一个会让
        # get_timezone() 回落运行环境时区的值。
        unchanged = False
    elif old_timezone_raw and not old_timezone:
        # 行内时区只剩空白：语义上等同「未知」，本轮写成 NULL（空串按 NULL 落库），
        # 避免 /v1/sources 按 timezone 聚合时多出一个 "   " 分组、API 也把它当成
        # 合法时区返回。
        unchanged = False
    if unchanged:
        if new_status == "ok" and content_missing:
            return "retry"
        return "skip"
    if keep_legacy_publish:
        # 只在真的要写库时告警：未变化的行每轮都会走到这里，逐轮重复打印
        # 会变成日志噪音。旧值来自新闻模式的详情日期（source=xpath 等），
        # 语义上不是列表发布日期；要清空需临时移除 date_xpath 重抓。
        LOG.warning(
            "站点 %r 的项目行 %s 本次列表日期解析失败，沿用旧发布时间 %r（来源 %r）",
            source_name,
            analysis_contract.sanitize_url_for_log(url),
            new_publish,
            new_publish_source or "空",
        )
    if tz_guessed:
        # 行内时区缺失属于历史数据（v6 之前入库），只能按站点当前配置猜一次
        # UTC；不写回 timezone，站点配置日后被修正时还能靠 --force 重算。
        if timezone_name:
            LOG.warning(
                "站点 %r 的项目行 %s 沿用旧发布时间 %r 但缺少行内时区，"
                "按站点当前时区 %r 换算 publish_time_utc",
                source_name,
                analysis_contract.sanitize_url_for_log(url),
                new_publish,
                timezone_name,
            )
        else:
            # 站点配置也为空时没有可换算的口径，utc 保持 NULL；不要把「没算」
            # 说成「按空时区算过」，否则排障时会误以为已经有可信 UTC 值。
            LOG.warning(
                "站点 %r 的项目行 %s 缺少可用时区（站点配置与行内均未提供），"
                "publish_time_utc 留空",
                source_name,
                analysis_contract.sanitize_url_for_log(url),
            )
    if tz_config_missing:
        # 站点配置缺 timezone 属于配置问题，按行内旧时区换算并提示修正。
        if new_timezone:
            LOG.warning(
                "站点 %r 未配置 timezone，项目行 %s 沿用行内时区 %r 换算 publish_time_utc",
                source_name,
                analysis_contract.sanitize_url_for_log(url),
                new_timezone,
            )
        else:
            LOG.warning(
                "站点 %r 未配置 timezone，项目行 %s 也没有行内时区，"
                "publish_time_utc 留空",
                source_name,
                analysis_contract.sanitize_url_for_log(url),
            )
    # publish_time 在这里按 source 一起写：只有配置了 date_xpath 的站点才有值，
    # 其余站点写空串，与「项目行不伪装发布时间」的语义保持一致。
    utc_value = new_publish_utc or None
    with write_transaction(conn):
        conn.execute(
            "UPDATE articles SET title = ?, list_title = ?, deadline = ?, deadline_raw = ?, "
            "project_status = ?, status = ?, publish_time = ?, publish_time_utc = ?, "
            "publish_time_source = ?, publish_time_raw = ?, list_publish_time = ?, "
            "timezone = ?, title_source = 'list_title', updated_at = ? "
            "WHERE source = ? AND url = ?",
            (
                new_title,
                new_title,
                new_deadline,
                new_raw,
                new_project_status,
                new_status,
                new_publish,
                utc_value,
                new_publish_source,
                new_publish_raw,
                new_list_publish,
                # 空串写成 NULL：行内时区缺失保持「口径未知」，不要留一个空串值。
                new_timezone or None,
                now_iso(),
                source_name,
                url,
            ),
        )
        sync_article_analysis_state(
            conn,
            source_name,
            url,
            run_id=run_id,
            namespace=namespace,
            origin="crawl",
        )
    if new_status == "ok" and content_required and (old_status == "old" or content_missing):
        return "retry"
    return new_status


def _process_project_entry(
    conn: sqlite3.Connection,
    source: dict,
    entry: dict,
    cutoff: dt.datetime,
    force: bool,
    delay: float = 0.0,
    run_id: str | None = None,
    namespace: str | None = None,
) -> str:
    """处理项目申报列表条目（listing_type=project_application）。

    与新闻条目的差别：
    - 列表本身即完整数据（标题/截止时间/申报状态/链接），deadline 单独入库；
    - 不把截止时间伪装成发布时间：publish_time 只取列表自己的发布日期
      （date_xpath），未配置 date_xpath 时保持为空；
    - content_required=False（项目站点默认）时，详情页登录墙/无正文仍记为
      ok，只保存列表字段，避免 no_content 每次重跑；配 true 则退回新闻语义。
    """
    url = entry["url"]
    source_name = source["name"]
    # load_config 已把空串/非法值归一；直接构造 source 的调用方（测试、
    # 内部复用）没有这一层，这里兜底为仓库默认时区，避免 get_timezone('')
    # 按运行环境本地时区生成墙钟、换算时又用别的时区。
    tz_name = source.get("timezone") or "Asia/Shanghai"
    content_required = bool(source.get("content_required", False))
    article_validator = _article_url_validator(source)

    # 只认 deadline 列。绝不回退到 parsed（列表发布时间）：项目站点若误配
    # date_xpath 而漏配 deadline_xpath，回退会把发布时间写成截止时间，
    # 并可能据此把仍在受理的公告误判为 old。
    deadline_dt = entry.get("deadline")
    deadline_text = format_publish_time(deadline_dt, tz_name) if deadline_dt else ""
    deadline_raw = entry.get("deadline_text") or ""
    project_status = entry.get("project_status") or ""
    # 列表发布日期（date_xpath）是真实可信的发布时间，单独入库；没配
    # date_xpath 的站点（如只有「截止时间」列的列表）保持为空，绝不拿
    # deadline 顶替。这里与 deadline 完全解耦。
    list_date = entry.get("parsed")
    publish_text = format_publish_time(list_date, tz_name) if list_date else ""
    publish_raw = clean_text(entry.get("date_text")) if publish_text else ""
    if deadline_raw and deadline_dt is None:
        LOG.warning(
            "[%s] 无法解析项目截止时间 %r，deadline 留空：%s",
            source_name,
            deadline_raw,
            analysis_contract.sanitize_url_for_log(url),
        )

    # 已入库的项目行也要用本次列表数据刷新截止时间、申报状态和窗口状态；
    # 只跳过详情抓取，不能整条跳过，否则列表延期/截止状态变化永远不落库。
    if not force:
        refreshed = _refresh_project_listing(
            conn,
            source_name,
            url,
            entry.get("title", ""),
            deadline_text,
            deadline_dt,
            deadline_raw,
            project_status,
            cutoff,
            tz_name,
            content_required,
            publish_text,
            publish_raw,
            bool(source.get("date_xpath")),
            run_id=run_id,
            namespace=namespace,
        )
        if refreshed is not None and refreshed != "retry":
            return refreshed
        if refreshed != "retry" and should_skip_stored(
            conn, source_name, url, cutoff, tz_name
        ):
            return "skip"

    archived_html = ""

    def _save(status: str, **kwargs: Any) -> str:
        # --force 只跳过“已入库”的争用，不改变窗口分类：过期项目行重抓后
        # 仍必须落 old，不能因为 force 就写成 ok / no_content / error。
        if status in ("ok", "no_content", "error") and deadline_dt is not None and deadline_dt < cutoff:
            status = "old"
            kwargs.pop("error", None)
        # 项目申报的列表标题就是公告标题；详情页常是登录墙，GNE 抽到的
        # <title> 往往是站点名，因此统一以列表标题作为展示标题。
        kwargs.setdefault("title", entry.get("title", ""))
        kwargs.setdefault("title_source", "list_title")
        # 列表发布日期只在配置了 date_xpath 且解析成功时写入；其余情况留空，
        # 并在下面把同一行可能残留的历史发布时间一并清掉。
        kwargs.setdefault("publish_time", publish_text)
        kwargs.setdefault("publish_time_source", "list" if publish_text else "")
        kwargs.setdefault("publish_time_raw", publish_raw)
        kwargs.setdefault("list_publish_time", publish_text)
        # 只要本次确实抓到了页面就归档：no_content（抽不出正文）恰恰是最需要
        # 回看原始页面的场景。非 force 的 old 在抓取前返回（archived_html 为空），
        # force 重抓后仍为 old 的行则归档本次拿到的 HTML。
        if archived_html:
            kwargs.setdefault("archive_payload", archived_html)
            kwargs.setdefault("archive_kind", article_archive.KIND_RAW_HTML)
        archive_to_write: dict[str, Any] | None = None
        with write_transaction(conn):
            content = str(kwargs.get("content") or "")
            if status == "ok" and content:
                # 项目申报带正文入库时与新闻/API 抽取共用同一套规范行裁决：
                # 否则 API 抽取先写入的 ok 行会被项目分支无视，同一正文留下
                # 两个 ok 行与两份归档。
                content_hash, canonical_url = find_duplicate_target(
                    conn,
                    source_name,
                    url,
                    str(kwargs.get("title") or entry.get("title") or ""),
                    content,
                )
                if canonical_url:
                    status = "duplicate"
                    kwargs["error"] = f"内容与 {canonical_url} 重复"
                    kwargs.pop("archive_payload", None)
                    kwargs.pop("archive_kind", None)
                else:
                    kwargs["content_hash"] = content_hash
            article_id = save_article(
                conn,
                source_name,
                url,
                list_title=entry.get("title", ""),
                deadline=deadline_text,
                deadline_raw=deadline_raw,
                project_status=project_status,
                # 只有本次确实写入列表发布日期时才更新行内 timezone：正文重试
                # （content_required 从 false 改成 true、或列表状态从 old 恢复 ok）
                # 会保留旧的 publish_time/publish_time_utc，此时把站点当前时区写
                # 进去会让下一轮刷新按错误的时区重算旧墙钟（差 8 小时且随后固化）。
                # 传空串由 UPSERT 的 COALESCE 保留行内旧值；首插入且无发布日期时
                # 时区落空串，读取侧统一按「未知」处理（与历史行的 NULL 等价）。
                timezone=tz_name if publish_text else "",
                status=status,
                commit=False,
                run_id=run_id,
                namespace=namespace,
                **kwargs,
            )
            if not publish_text and not source.get("date_xpath"):
                # 站点没配 date_xpath（含同一 URL 从新闻模式切到项目模式）时，历史
                # publish_time 会让 /v1/articles?published_from=... 误命中项目行，
                # 这里清空。配了 date_xpath 的站点不清：本次列表日期解析失败要沿用
                # 旧值（与 _refresh_project_listing 的保留分支一致），否则正文重试
                # 期间会把刚保留的日期抹掉。
                # publish_time_utc 写 NULL 而不是空串，与 save_article 一致：
                # 查询侧对 NULL 回退旧的墙钟比较，空串会让这类行漏掉。
                conn.execute(
                    "UPDATE articles SET publish_time = '', publish_time_utc = NULL, "
                    "publish_time_source = '', publish_time_raw = '', list_publish_time = '' "
                    "WHERE source = ? AND url = ?",
                    (source_name, url),
                )
            if kwargs.get("archive_payload") is not None and kwargs.get("archive_kind"):
                archive_to_write = {
                    "article_id": article_id,
                    "source": source_name,
                    "url": url,
                    "payload": kwargs["archive_payload"],
                    "kind": kwargs["archive_kind"],
                }
        if archive_to_write is not None:
            archive_saved_article(conn, **archive_to_write)
        return status

    # 截止时间早于窗口起点视为过期条目，与新闻的 old 语义一致（可用 --days 放宽）。
    if deadline_dt and deadline_dt < cutoff and not force:
        return _save("old")

    if delay > 0:
        time.sleep(delay)
    fetched = fetch_article_html(url, url_validator=article_validator)
    if not fetched:
        if content_required:
            return _save("error", error="抓取 HTML 失败（直接抓取和浏览器回退均失败）")
        return _save("ok")

    html, already_rendered = fetched
    # 拿到页面就先记下来：后面两条 no_content 分支同样需要归档这份 HTML。
    archived_html = html
    result = extract_article(
        html,
        url,
        already_rendered=already_rendered,
        title_xpath=source.get("article_title_xpath") or "",
        publish_time_xpath=source.get("article_publish_time_xpath") or "",
        body_xpath=source.get("article_body_xpath") or "",
        body_mode=source.get("article_body_mode") or "",
        url_validator=article_validator,
    )
    if result is None:
        if content_required:
            return _save("no_content", error="无法提取正文")
        return _save("ok")

    raw_content = str(result.get("content") or "").strip()
    # 登录墙/占位页：GNE 会把站点名当标题、把「还没有账号？立即注册」这类
    # 十几字提示当正文。低于 100 字一律不当作详情内容，只保留列表字段。
    if content_is_too_short(clean_text(raw_content)):
        if content_required:
            return _save("no_content", error="无法提取正文")
        return _save("ok")

    return _save(
        "ok",
        content=clean_text(raw_content),
        raw_content=raw_content,
        body_html=str(result.get("body_html") or ""),
        images=normalize_images_for_update(result.get("images"), url),
    )


def process_entry(
    conn: sqlite3.Connection,
    source: dict,
    entry: dict,
    cutoff: dt.datetime,
    force: bool,
    delay: float = 0.0,
    run_id: str | None = None,
    namespace: str | None = None,
) -> str:
    """处理单篇文章：去重、时间过滤、抓取、抽取并入库，返回处理结果标签。"""
    if source.get("listing_type") == "project_application":
        return _process_project_entry(
            conn,
            source,
            entry,
            cutoff,
            force,
            delay,
            run_id=run_id,
            namespace=namespace,
        )
    url = entry["url"]
    source_name = source["name"]
    # load_config 已把空串/非法值归一；直接构造 source 的调用方（测试、
    # 内部复用）没有这一层，这里兜底为仓库默认时区，避免 get_timezone('')
    # 按运行环境本地时区生成墙钟、换算时又用别的时区。
    tz_name = source.get("timezone") or "Asia/Shanghai"
    article_validator = _article_url_validator(source)

    if not force and should_skip_stored(conn, source_name, url, cutoff, tz_name):
        return "skip"

    list_date = entry.get("parsed")
    list_publish_text = format_publish_time(list_date, tz_name) if list_date else ""
    try:
        date_skew_days = max(0, min(365, int(source.get("date_skew_days", 7))))
    except (TypeError, ValueError):
        date_skew_days = 7

    # --force 表示“忽略已抓记录、强制重抓”，因此窗口外条目也不应被直接标 old 短路，
    # 否则 force 对窗口外的历史条目并不生效。
    if list_date and list_date < cutoff and not force:
        save_article(
            conn,
            source_name,
            url,
            list_title=entry.get("title", ""),
            # 列表阶段就判 old 的条目同样要写 title：展示与检索都读 title 列，
            # 只写 list_title 会让这类行在前端显示为空标题（实测 125/125 全空）。
            title=clean_title(entry.get("title", "")),
            publish_time=list_publish_text,
            publish_time_source="list",
            publish_time_raw="",
            list_publish_time=list_publish_text,
            title_source="list_title" if entry.get("title") else "",
            timezone=tz_name,
            status="old",
            run_id=run_id,
            namespace=namespace,
        )
        return "old"

    # 直接构造 entry 的调用方可能只填 content（没有换行版），两者都认。
    inline_body = str(entry.get("raw_content") or entry.get("content") or "").strip()
    archive_payload: str | bytes | None = None
    archive_kind = ""
    archive_content_type = "text/html; charset=utf-8"
    result: dict[str, Any] | None
    if inline_body:
        # 接口型源的正文随条目一起返回：不再请求详情页，也不跑 GNE
        # （详情页往往就是同一个 SPA，抓下来同样没有正文）。
        # 接口型源没有独立详情页，归档接口返回的原始条目 JSON。
        archive_payload = json.dumps(entry, ensure_ascii=False, sort_keys=True, default=str)
        archive_kind = article_archive.KIND_API_RESPONSE
        archive_content_type = "application/json; charset=utf-8"
        result = {
            "content": inline_body,
            # 接口条目在采集阶段已经把 HTML 清洗进 entry["body_html"]（如
            # content_is_html/detail_content_is_html），这里必须原样带进保存
            # 结果；否则 process_entry 后面只写 content，新行的 body_html 永远
            # 是空串，前端富文本链路直接丢失。
            "body_html": str(entry.get("body_html") or ""),
            "publish_time": "",
            "publish_time_source": "",
            # 标题来自接口字段而不是 GNE/XPath：单独标记，便于下游区分
            # 「详情页抽取的标题」与「接口列表给的标题」。
            "title_source": "api_field",
            "author": entry.get("author", ""),
            "images": list(entry.get("images") or []),
        }
        if entry.get("title"):
            result["title"] = entry["title"]
    else:
        # 详情页请求同样遵守站点 delay，否则单站点内会连续无间隔请求，
        # 实测 3 篇文章之间的间隔只有 0.13s（配置 0.5s 未生效）。
        if delay > 0:
            time.sleep(delay)
        fetched = fetch_article_html(url, url_validator=article_validator)
        if not fetched:
            save_article(
                conn,
                source_name,
                url,
                list_title=entry.get("title", ""),
                list_publish_time=list_publish_text,
                status="error",
                error="抓取 HTML 失败（直接抓取和浏览器回退均失败）",
                run_id=run_id,
                namespace=namespace,
            )
            return "error"
        html, already_rendered = fetched
        archive_payload = html
        archive_kind = article_archive.KIND_RAW_HTML

        result = extract_article(
            html,
            url,
            already_rendered=already_rendered,
            title_xpath=source.get("article_title_xpath") or "",
            publish_time_xpath=source.get("article_publish_time_xpath") or "",
            body_xpath=source.get("article_body_xpath") or "",
            body_mode=source.get("article_body_mode") or "",
            url_validator=article_validator,
        )
        if result is None:
            save_article(
                conn,
                source_name,
                url,
                list_title=entry.get("title", ""),
                list_publish_time=list_publish_text,
                status="no_content",
                error="无法提取正文",
                archive_payload=archive_payload,
                archive_kind=archive_kind,
                archive_content_type=archive_content_type,
                run_id=run_id,
                namespace=namespace,
            )
            return "no_content"

    # GNE 的 content 本身保留段落换行，clean_text 会把它们压成空格。
    # content 继续存归一化文本（搜索/摘要/既有下游语义不变），
    # raw_content 存原始换行版本，供正文展示与导出使用。
    raw_content = str(result.get("content") or "").strip()
    if content_is_error_page(result.get("title"), raw_content):
        # 接口型源的正文也可能直接是错误页文本（HTTP 200 + "404 Not Found"），
        # 这种行不是文章正文，按无正文记录并重试，不能当成 ok 入库。
        # 不写 title：错误页的 <title> 是 "404 Not Found" 之类的站点错误标题，
        # 写进去会把此前成功抓到的正常标题覆盖掉；已有正文按部分更新语义保留
        # （与 --force 重抓失败时一致，成功重抓会整体替换）。
        save_article(
            conn,
            source_name,
            url,
            list_title=entry.get("title", ""),
            list_publish_time=list_publish_text,
            status="no_content",
            error=ERROR_PAGE_MESSAGE,
            archive_payload=archive_payload,
            archive_kind=archive_kind,
            archive_content_type=archive_content_type,
            run_id=run_id,
            namespace=namespace,
        )
        return "no_content"
    publish_raw = clean_text(result.get("publish_time"))
    # 详情日期不允许“未来年份自动减一年”：那会把 2026 年的正文时间
    # 改成 2025 年，从而错误命中 old。解析失败时交给列表日期兜底。
    publish_dt = parse_datetime(publish_raw, None, tz_name, allow_year_adjust=False)
    # 无年份月日按列表日期前后年份取最近结果：列表日期在 1 月初、详情写
    # 去年 12 月时，只按列表年份解析会得到未来日期并返回 None。
    around_applied = False
    if list_date is not None and is_yearless_month_day(publish_raw):
        around = parse_yearless_around(publish_raw, list_date, tz_name)
        if around is not None:
            publish_dt = around
            around_applied = True
    raw_publish_source = str(result.get("publish_time_source") or "")
    publish_source = publish_source_for(raw_publish_source)
    title_source = str(result.get("title_source") or "gne_default")
    if title_source not in ("article_title_xpath", "api_field", "gne_default"):
        title_source = "gne_default"
    # 无年份的“09月30日 09:30”先按列表日期补年份，再比较偏差：
    # 否则 parse_datetime 用当前年生成 2026-09-30，与 2025-09-30 的列表
    # 日期相差一年，偏差校验会直接换成列表日期并丢掉详情里的 09:30。
    if (
        list_date is not None
        and publish_dt is not None
        and publish_source != "list"
        and is_yearless_month_day(publish_raw)
        and not around_applied
    ):
        reconciled = align_yearless_datetime(publish_dt, list_date, tz_name)
        if reconciled is not None:
            publish_dt = reconciled
        else:
            publish_dt = list_date
            publish_source = "list"
    if list_date is not None:
        if publish_dt is None:
            publish_dt = list_date
            publish_source = "list"
        elif publish_source != "list" and abs(
            (
                publish_dt.astimezone(get_timezone(tz_name)).date()
                - list_date.astimezone(get_timezone(tz_name)).date()
            ).days
        ) > date_skew_days:
            LOG.warning(
                "文章 %s 详情日期 %s 与列表日期 %s 相差超过 %d 天，改用列表日期",
                analysis_contract.sanitize_url_for_log(url),
                publish_dt.isoformat(),
                list_date.isoformat(),
                date_skew_days,
            )
            publish_dt = list_date
            publish_source = "list"
    # 没有可信列表日期时，真正缺少年份的月日不能按当前年猜测；
    # 相对时间（昨天/3小时前）已经解析为完整日期，必须保留。
    if (
        publish_dt is not None
        and publish_source != "list"
        and list_date is None
        and is_yearless_month_day(publish_raw)
    ):
        publish_dt = None
        publish_source = ""
    publish_text = format_publish_time(publish_dt, tz_name) if publish_dt else ""
    # 回退到列表日期时，详情原文不再代表当前发布时间，必须清空；
    # 否则下游会看到 source=list 却挂着一段详情页旧时间文本。
    publish_raw_for_save = "" if publish_source == "list" else publish_raw

    if publish_dt and publish_dt < cutoff:
        save_article(
            conn,
            source_name,
            url,
            list_title=entry.get("title", ""),
            title=clean_title(result.get("title")),
            publish_time=publish_text,
            publish_time_source=publish_source,
            publish_time_raw=publish_raw_for_save,
            list_publish_time=list_publish_text,
            title_source=title_source,
            timezone=tz_name,
            author=clean_text(result.get("author")),
            status="old",
            archive_payload=archive_payload,
            archive_kind=archive_kind,
            archive_content_type=archive_content_type,
            run_id=run_id,
            namespace=namespace,
        )
        return "old"

    if publish_dt is None:
        save_article(
            conn,
            source_name,
            url,
            list_title=entry.get("title", ""),
            title=clean_title(result.get("title")),
            publish_time_source="",
            publish_time_raw=publish_raw_for_save,
            list_publish_time=list_publish_text,
            title_source=title_source,
            author=clean_text(result.get("author")),
            content=clean_text(raw_content),
            raw_content=raw_content,
            body_html=str(result.get("body_html") or ""),
            images=normalize_images_for_update(result.get("images"), url),
            status="unknown_date",
            error="无法解析发布日期",
            archive_payload=archive_payload,
            archive_kind=archive_kind,
            archive_content_type=archive_content_type,
            run_id=run_id,
            namespace=namespace,
        )
        return "unknown_date"

    cleaned_content = clean_text(raw_content)
    clean_detail_title = clean_title(result.get("title"))
    # 规范行查询与 UPSERT 必须处于同一个串行化写事务：否则两个连接（API
    # 作业与 crawler，或两个 crawler 进程）可能同时查不到规范行、都写成 ok，
    # 后续普通抓取又会跳过 ok 行，重复状态不会自动收敛。
    archive_to_write: dict[str, Any] | None = None
    with write_transaction(conn):
        content_hash, canonical_url = find_duplicate_target(
            conn,
            source_name,
            url,
            clean_detail_title or clean_title(entry.get("title", "")),
            cleaned_content,
        )
        if canonical_url:
            # 同站点多个 URL 指向同一内容（列表接口重复返回）：只保留最早的
            # 规范行，其余记为 duplicate 并从默认列表/分析中排除。正文照常保存，
            # 规范行日后被删或内容变化时该行可重新抓取升级为 ok；不重复归档。
            LOG.info(
                "[%s] 内容重复，合并到 %s：%s",
                source_name,
                analysis_contract.sanitize_url_for_log(canonical_url),
                analysis_contract.sanitize_url_for_log(url),
            )
            save_article(
                conn,
                source_name,
                url,
                list_title=entry.get("title", ""),
                title=clean_detail_title,
                publish_time=publish_text,
                publish_time_source=publish_source,
                publish_time_raw=publish_raw_for_save,
                list_publish_time=list_publish_text,
                title_source=title_source,
                timezone=tz_name,
                author=clean_text(result.get("author")),
                content=cleaned_content,
                content_hash=content_hash,
                raw_content=raw_content,
                body_html=str(result.get("body_html") or ""),
                images=normalize_images_for_update(result.get("images"), url),
                status="duplicate",
                error=f"内容与 {canonical_url} 重复",
                commit=False,
                run_id=run_id,
                namespace=namespace,
            )
            result_status = "duplicate"
        else:
            article_id = save_article(
                conn,
                source_name,
                url,
                list_title=entry.get("title", ""),
                title=clean_detail_title,
                publish_time=publish_text,
                publish_time_source=publish_source,
                publish_time_raw=publish_raw_for_save,
                list_publish_time=list_publish_text,
                title_source=title_source,
                timezone=tz_name,
                author=clean_text(result.get("author")),
                content=cleaned_content,
                content_hash=content_hash,
                raw_content=raw_content,
                body_html=str(result.get("body_html") or ""),
                images=normalize_images_for_update(result.get("images"), url),
                status="ok",
                commit=False,
                run_id=run_id,
                namespace=namespace,
            )
            if archive_payload is not None and archive_kind:
                archive_to_write = {
                    "article_id": article_id,
                    "source": source_name,
                    "url": url,
                    "payload": archive_payload,
                    "kind": archive_kind,
                    "content_type": archive_content_type,
                }
            result_status = "ok"
    if archive_to_write is not None:
        archive_saved_article(conn, **archive_to_write)
    return result_status


def classify_source_error(exc: BaseException) -> tuple[str, float | None]:
    """Map a source-level exception to the WP3 error category and Retry-After."""
    retry_after: float | None = None
    if isinstance(exc, urllib.error.HTTPError):
        try:
            retry_after = parse_retry_after(
                analysis_contract.header_value(exc.headers, "retry-after")
            )
        except Exception:
            retry_after = None
        code = int(exc.code)
        if code == 429:
            return "rate_limit", retry_after
        if code in (401, 403):
            return "auth", retry_after
        if code in (408, 504):
            return "timeout", retry_after
        return "network", retry_after
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout", None
    if isinstance(exc, sqlite3.OperationalError):
        message = str(exc).lower()
        if "locked" in message or "busy" in message:
            return "db_busy", None
        return "internal", None
    if isinstance(exc, (ValueError, KeyError)):
        return "config", None
    if isinstance(exc, urllib.error.URLError):
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            return "timeout", None
        return "network", None
    if isinstance(exc, (ConnectionError, OSError)):
        return "network", None
    message = str(exc).lower()
    if "timeout" in message or "timed out" in message:
        return "timeout", None
    if "429" in message or "rate limit" in message:
        return "rate_limit", None
    if "locked" in message or "busy" in message:
        return "db_busy", None
    if "captcha" in message or "403" in message or "forbidden" in message:
        return "auth", None
    return "internal", None


def _source_retry_settings(source: dict) -> tuple[float, float, float, float]:
    """Return (backoff_base, backoff_max, min_interval) with safe validation."""

    def _number(
        key: str, env_name: str, default: float, minimum: float, maximum: float
    ) -> float:
        raw = source.get(key)
        if raw is None or str(raw).strip() == "":
            raw = os.getenv(env_name, str(default))
        try:
            value = float(raw)
        except (TypeError, ValueError):
            LOG.warning("站点配置 %s=%r 非法，回退默认 %s", key, raw, default)
            return default
        if not (minimum <= value <= maximum):
            LOG.warning(
                "站点配置 %s=%r 超出范围 %s-%s，回退默认 %s",
                key,
                raw,
                minimum,
                maximum,
                default,
            )
            return default
        return value

    base = _number(
        "backoff_base_seconds", "CRAWL_SOURCE_BACKOFF_BASE_SECONDS", 30.0, 0.1, 86400.0
    )
    cap = _number(
        "backoff_max_seconds", "CRAWL_SOURCE_BACKOFF_MAX_SECONDS", 3600.0, 0.1, 604800.0
    )
    if cap < base:
        LOG.warning("站点配置 backoff_max_seconds < backoff_base_seconds，回退 3600")
        cap = max(base, 3600.0)
    min_interval = _number(
        "min_interval_seconds", "CRAWL_SOURCE_MIN_INTERVAL_SECONDS", 0.0, 0.0, 86400.0
    )
    lease_seconds = _number(
        "lease_seconds", "CRAWL_SOURCE_LEASE_SECONDS", 300.0, 1.0, 86400.0
    )
    return base, cap, min_interval, lease_seconds


def _is_future_utc(value: str | None, now_dt: dt.datetime) -> bool:
    parsed = analysis_contract.parse_utc(value)
    return parsed is not None and parsed > now_dt


def _record_run_source(
    conn: sqlite3.Connection,
    run_id: str | None,
    source_name: str,
    *,
    started_at: str,
    finished_at: str,
    status: str,
    list_pages: int,
    stop_reason: str,
    entries_seen: int,
    processed: int,
    counts: dict[str, int],
    error_category: str | None,
    error_summary: str,
    duration_ms: int,
) -> None:
    if not run_id:
        return
    conn.execute(
        "INSERT INTO crawl_run_sources ("
        "run_id, source, started_at, finished_at, status, list_pages, stop_reason, "
        "entries_seen, processed, counts_json, attempts, error_category, error_summary, "
        "duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?) "
        "ON CONFLICT(run_id, source) DO UPDATE SET "
        "started_at = excluded.started_at, finished_at = excluded.finished_at, "
        "status = excluded.status, list_pages = excluded.list_pages, "
        "stop_reason = excluded.stop_reason, entries_seen = excluded.entries_seen, "
        "processed = excluded.processed, counts_json = excluded.counts_json, "
        "error_category = excluded.error_category, "
        "error_summary = excluded.error_summary, duration_ms = excluded.duration_ms",
        (
            run_id,
            source_name,
            started_at,
            finished_at,
            status,
            int(list_pages),
            stop_reason,
            int(entries_seen),
            int(processed),
            json.dumps(counts, ensure_ascii=False, sort_keys=True),
            error_category,
            error_summary,
            int(duration_ms),
        ),
    )
    conn.commit()


def _finish_source_state(
    conn: sqlite3.Connection,
    source_name: str,
    *,
    failed: bool,
    error_category: str | None,
    retry_after: float | None,
    base: float,
    cap: float,
    min_interval: float,
    now_dt: dt.datetime,
    previous_failures: int,
) -> None:
    now_s = analysis_contract.format_utc(now_dt)
    if not failed:
        next_at = (
            analysis_contract.format_utc(now_dt + dt.timedelta(seconds=min_interval))
            if min_interval > 0
            else None
        )
        conn.execute(
            "UPDATE crawl_source_state SET last_success_at = ?, consecutive_failures = 0, "
            "next_earliest_at = ?, last_error_category = NULL, updated_at = ? "
            "WHERE source = ?",
            (now_s, next_at, now_s, source_name),
        )
        conn.commit()
        return
    failures = max(0, previous_failures) + 1
    category = error_category or "internal"
    if category == "config":
        delay = cap
    else:
        delay = analysis_contract.backoff_delay(
            failures, base, cap, random.Random(), 0.2
        )
        if retry_after is not None:
            delay = min(cap, max(delay, retry_after))
        if min_interval > 0:
            delay = max(delay, min_interval)
    next_at = analysis_contract.format_utc(now_dt + dt.timedelta(seconds=delay))
    conn.execute(
        "UPDATE crawl_source_state SET consecutive_failures = ?, next_earliest_at = ?, "
        "last_error_category = ?, updated_at = ? WHERE source = ?",
        (failures, next_at, category, now_s, source_name),
    )
    conn.commit()


def run_source(
    raw_source: dict,
    common: dict,
    db_path: str,
    cutoff: dt.datetime,
    force: bool,
    limit_per_source: int,
    run_id: str | None = None,
    namespace: str | None = None,
) -> tuple[str, dict[str, int]]:
    source = {**common, **raw_source}
    # 站名缺失时用 <未命名> 兜底，避免 KeyError 在 try 之外抛出、导致整个抓取轮次中断。
    source_name = str(source.get("name") or "<未命名>")
    counts = {
        "ok": 0,
        "old": 0,
        "skip": 0,
        "duplicate": 0,
        "no_content": 0,
        "unknown_date": 0,
        "error": 0,
        "list_empty": 0,
    }
    conn = None
    started_dt = analysis_contract.utc_now()
    started_at = analysis_contract.format_utc(started_dt)
    list_pages = 0
    stop_reason = ""
    entries_seen = 0
    processed = 0
    error_category: str | None = None
    error_summary = ""
    source_status = "ok"
    retry_after: float | None = None
    skipped_backoff = False
    last_entry_category: str | None = None
    previous_failures = 0
    backoff_base, backoff_max, min_interval, lease_seconds = _source_retry_settings(source)
    event_namespace = namespace or analysis_contract.get_namespace()
    try:
        conn = sqlite3.connect(db_path, timeout=DB_BUSY_TIMEOUT_MS / 1000)
        conn.execute(f"PRAGMA busy_timeout={DB_BUSY_TIMEOUT_MS}")
        # 退避检查与占位必须在同一个短写事务里，保证 scheduler/API 跨进程
        # 不会同时读到 next_earliest_at 为空而并发请求同一来源。
        with write_transaction(conn):
            state_row = conn.execute(
                "SELECT consecutive_failures, next_earliest_at FROM crawl_source_state "
                "WHERE source = ?",
                (source_name,),
            ).fetchone()
            if state_row is not None:
                previous_failures = int(state_row[0] or 0)
            next_earliest = (
                str(state_row[1] or "").strip() if state_row is not None else ""
            )
            if _is_future_utc(next_earliest, started_dt):
                source_status = "skipped_backoff"
                skipped_backoff = True
                error_summary = f"backoff_until={next_earliest}"
            else:
                # Reserve the source while this attempt is in flight using the
                # existing next_earliest_at column, so another process skips it
                # even when min_interval_seconds is 0. Success clears the lease
                # (or sets the configured minimum interval); failure writes the
                # exponential backoff below.
                attempt_next = analysis_contract.format_utc(
                    started_dt
                    + dt.timedelta(seconds=max(min_interval, lease_seconds))
                )
                conn.execute(
                    "INSERT INTO crawl_source_state ("
                    "source, last_attempt_at, consecutive_failures, next_earliest_at, updated_at"
                    ") VALUES (?, ?, 0, ?, ?) "
                    "ON CONFLICT(source) DO UPDATE SET "
                    "last_attempt_at = excluded.last_attempt_at, "
                    "next_earliest_at = excluded.next_earliest_at, "
                    "updated_at = excluded.updated_at",
                    (source_name, started_at, attempt_next, started_at),
                )
        if skipped_backoff:
            counts["skipped_backoff"] = 1
            return source_name, counts
        known_urls: set[str] | None = None
        pagination = _pagination_settings(source)
        api_settings = source.get("api")
        datastore_settings = _datastore_settings(source)
        wants_known_urls = (
            (isinstance(api_settings, dict) and api_settings.get("stop_after_known_pages", 0) > 0)
            or (
                isinstance(datastore_settings, dict)
                and datastore_settings.get("stop_after_known_pages", 0) > 0
            )
            or (
                not isinstance(api_settings, dict)
                and not isinstance(datastore_settings, dict)
                and pagination["mode"] != "none"
                and int(pagination["stop_after_known_pages"]) > 0
                and not source.get("list_urls")
            )
        )
        if not force and wants_known_urls:
            known_urls = {
                str(row[0])
                for row in conn.execute(
                    "SELECT url FROM articles WHERE source = ?", (source_name,)
                )
            }
        collected = collect_list_entries_detailed(
            source, cutoff=cutoff, known_urls=known_urls
        )
        entries = collected["items"]
        list_pages = int(collected.get("pages") or 0)
        stop_reason = str(collected.get("stop_reason") or "")
        entries_seen = len(entries)
        LOG.info(
            "[%s] 列表抓取 %d 页（停止原因：%s），解析 %d 条",
            source_name,
            collected["pages"],
            collected["stop_reason"],
            len(entries),
        )
        if not entries:
            # fetch_failed 是列表页请求失败，不是「没有新文章」；如果把它记成
            # list_empty，整轮会误判成功并提交一次无意义的分析作业。
            if collected["stop_reason"] == "fetch_failed":
                counts["error"] += 1
                detail = collected.get("stop_detail")
                if not isinstance(detail, dict):
                    detail = {}
                error_category = str(detail.get("error_category") or "network")
                raw_retry = detail.get("retry_after")
                retry_after = (
                    float(raw_retry)
                    if isinstance(raw_retry, (int, float))
                    else None
                )
                error_summary = str(detail.get("error_summary") or "列表页抓取失败")
                source_status = "failed"
                LOG.error("[%s] 列表页抓取失败，本轮视为站点失败。", source_name)
            else:
                counts["list_empty"] = 1
                if collected["stop_reason"] not in ("cutoff",):
                    error_category = "parse_empty"
                    source_status = "failed"
                    error_summary = (
                        "列表页没有解析到任何条目"
                        f"（stop_reason={collected['stop_reason'] or 'unknown'}）"
                    )
                if collected["stop_reason"] == "cutoff":
                    LOG.info("[%s] 抓取窗口内没有新条目。", source_name)
                else:
                    LOG.warning("[%s] 列表页没有解析到任何条目。", source_name)
        else:
            now = dt.datetime.now(
                get_timezone(source.get("timezone") or "Asia/Shanghai")
            )
            entries.sort(key=lambda item: item.get("parsed") or now, reverse=True)
            # limit_per_source 只统计“实际处理”的条目；已入库被跳过的条目
            # 不占用名额，否则增量运行会一直卡在同一批 skip 上无法前进。
            delay = float(source.get("delay", 0))
            for entry in entries:
                if limit_per_source and processed >= limit_per_source:
                    break
                try:
                    status = process_entry(
                        conn,
                        source,
                        entry,
                        cutoff,
                        force,
                        delay,
                        run_id=run_id,
                        namespace=event_namespace,
                    )
                except Exception as exc:
                    safe_url = analysis_contract.sanitize_url_for_log(
                        entry.get("url", ""), limit=200
                    )
                    safe_error = analysis_contract.sanitize_error_summary(
                        f"{type(exc).__name__}: {exc}", limit=500
                    )
                    LOG.error(
                        "[%s] 文章处理失败 %s: %s",
                        source_name,
                        safe_url,
                        safe_error,
                    )
                    try:
                        save_article(
                            conn,
                            source_name,
                            entry.get("url", ""),
                            list_title=entry.get("title", ""),
                            status="error",
                            error=safe_error,
                            run_id=run_id,
                            namespace=event_namespace,
                        )
                    except Exception:
                        LOG.exception("[%s] 保存错误记录失败", source_name)
                    last_entry_category, _ = classify_source_error(exc)
                    status = "error"
                counts[status] = counts.get(status, 0) + 1
                if status != "skip":
                    processed += 1
            if counts["error"] > 0:
                error_category = last_entry_category or error_category or "internal"
                effective = sum(
                    counts.get(key, 0)
                    for key in ("ok", "old", "skip", "duplicate", "no_content", "unknown_date")
                )
                source_status = "partial" if effective > 0 else "failed"
            if stop_reason == "fetch_failed":
                detail = collected.get("stop_detail")
                if not isinstance(detail, dict):
                    detail = {}
                error_category = str(detail.get("error_category") or "network")
                raw_retry = detail.get("retry_after")
                retry_after = (
                    float(raw_retry)
                    if isinstance(raw_retry, (int, float))
                    else None
                )
                error_summary = str(detail.get("error_summary") or "列表页抓取失败")
                if source_status == "ok":
                    source_status = "partial"
            LOG.info(
                "[%s] 完成：新增/更新 %d，跳过 %d，过期 %d，重复 %d，无正文 %d，"
                "未知日期 %d，错误 %d",
                source_name,
                counts["ok"],
                counts["skip"],
                counts["old"],
                counts["duplicate"],
                counts["no_content"],
                counts["unknown_date"],
                counts["error"],
            )
    except Exception as exc:
        counts["error"] += 1
        category, retry_after = classify_source_error(exc)
        error_category = error_category or category
        source_status = "timeout" if error_category == "timeout" else "failed"
        error_summary = analysis_contract.sanitize_error_summary(
            f"{type(exc).__name__}: {exc}"
        )
        LOG.error("[%s] 站点处理失败：%s", source_name, error_summary)
    finally:
        finished_dt = analysis_contract.utc_now()
        finished_at = analysis_contract.format_utc(finished_dt)
        duration_ms = max(0, int((finished_dt - started_dt).total_seconds() * 1000))
        if conn is not None:
            try:
                if not skipped_backoff:
                    _finish_source_state(
                        conn,
                        source_name,
                        failed=source_status != "ok",
                        error_category=error_category,
                        retry_after=retry_after,
                        base=backoff_base,
                        cap=backoff_max,
                        min_interval=min_interval,
                        now_dt=finished_dt,
                        previous_failures=previous_failures,
                    )
                _record_run_source(
                    conn,
                    run_id,
                    source_name,
                    started_at=started_at,
                    finished_at=finished_at,
                    status=source_status,
                    list_pages=list_pages,
                    stop_reason=stop_reason,
                    entries_seen=entries_seen,
                    processed=processed,
                    counts=counts,
                    error_category=error_category,
                    error_summary=analysis_contract.sanitize_error_summary(error_summary),
                    duration_ms=duration_ms,
                )
            except Exception:
                LOG.exception("[%s] 写入运行账本/来源状态失败", source_name)
                try:
                    conn.rollback()
                except Exception:
                    pass
            conn.close()
        # 站点处理结束就释放该线程的浏览器，避免 worker 池长期占着 Chromium。
        close_thread_browser()
    return source_name, counts


def cmd_init(args: argparse.Namespace) -> None:
    conn = init_db(args.db)
    conn.close()
    print(f"数据库已初始化：{args.db}")


def run_exit_code(total: dict[str, int]) -> int:
    """只在「没有任何有效产出且存在处理失败」时返回非零，供调度器判断是否触发分析。

    单个站点全部失败、或所有站点都没有产出且至少一个站点报错时，整轮视为失败；
    没有新文章（list_empty）不算失败，正常返回 0。no_content/unknown_date 也是
    处理失败状态，不能因为「有记录」就当成有效产出。duplicate 表示内容已由同
    站点更早的 ok 行承载，属于有效产出（不算失败）。
    """
    effective = sum(total.get(key, 0) for key in ("ok", "old", "skip", "duplicate"))
    failed = sum(total.get(key, 0) for key in ("error", "no_content", "unknown_date"))
    return 1 if effective == 0 and failed > 0 else 0


_CRAWL_RUN_TRIGGERS = {"schedule", "catch_up", "manual", "api_job", "test"}
_ERROR_CATEGORY_PRIORITY = (
    "rate_limit",
    "auth",
    "db_busy",
    "network",
    "timeout",
    "render",
    "parse_empty",
    "config",
    "internal",
)


def create_crawl_run(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    namespace: str,
    trigger: str,
    schedule_key: str | None = None,
    trigger_ref: str | None = None,
    missed_slots: list[str] | None = None,
    started_at: str | None = None,
    days: int | None = None,
    since: str | None = None,
    cutoff_at: str | None = None,
    force: bool = False,
    workers: int | None = None,
    limit_per_source: int | None = None,
    planned_sources: int = 0,
) -> None:
    """Insert (or resume) a crawl_runs ledger row in a short write transaction."""
    now = analysis_contract.format_utc()
    started = started_at or now
    if trigger not in _CRAWL_RUN_TRIGGERS:
        raise ValueError(f"非法 trigger: {trigger!r}")
    missed_json = (
        json.dumps(missed_slots, ensure_ascii=False) if missed_slots is not None else None
    )
    with write_transaction(conn):
        existing = conn.execute(
            "SELECT run_id, started_at, missed_slots_json FROM crawl_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if existing is not None:
            conn.execute(
                "UPDATE crawl_runs SET status = 'running', "
                "started_at = COALESCE(started_at, ?), days = ?, since = ?, "
                "cutoff_at = ?, force = ?, workers = ?, limit_per_source = ?, "
                "planned_sources = ?, missed_slots_json = COALESCE(?, missed_slots_json), "
                "updated_at = ? WHERE run_id = ?",
                (
                    started,
                    days,
                    since,
                    cutoff_at,
                    int(bool(force)),
                    workers,
                    limit_per_source,
                    planned_sources,
                    missed_json,
                    now,
                    run_id,
                ),
            )
            return
        conn.execute(
            "INSERT INTO crawl_runs ("
            "run_id, namespace, schedule_key, trigger, trigger_ref, started_at, "
            "status, days, since, cutoff_at, force, workers, limit_per_source, "
            "planned_sources, counts_json, error_category, missed_slots_json, "
            "created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?, ?, ?, '{}', "
            "'none', ?, ?, ?)",
            (
                run_id,
                namespace,
                schedule_key,
                trigger,
                trigger_ref,
                started,
                days,
                since,
                cutoff_at,
                int(bool(force)),
                workers,
                limit_per_source,
                planned_sources,
                missed_json,
                now,
                now,
            ),
        )


def finalize_crawl_run(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    total: dict[str, int],
    exit_code: int,
    status: str | None = None,
    error_category: str | None = None,
    error_summary: str | None = None,
) -> str:
    """Finalize a crawl_runs row from per-source ledger rows and totals."""
    now = analysis_contract.format_utc()
    source_rows = conn.execute(
        "SELECT status, error_category, COUNT(*) AS n FROM crawl_run_sources "
        "WHERE run_id = ? GROUP BY status, error_category",
        (run_id,),
    ).fetchall()
    planned_row = conn.execute(
        "SELECT planned_sources FROM crawl_runs WHERE run_id = ?", (run_id,)
    ).fetchone()
    planned = int(planned_row[0] or 0) if planned_row is not None else 0
    seen = 0
    source_ok = 0
    source_failed = 0
    source_skipped = 0
    categories: list[str] = []
    for row in source_rows:
        count = int(row[2] or 0)
        seen += count
        source_status = str(row[0] or "")
        if source_status == "ok":
            source_ok += count
        elif source_status == "skipped_backoff":
            source_skipped += count
        else:
            source_failed += count
        category = str(row[1] or "").strip()
        if category:
            categories.append(category)
    if planned > seen:
        source_failed += planned - seen
    if status is None:
        if planned > 0 and source_skipped == planned and source_failed == 0:
            status = "skipped"
        elif exit_code != 0:
            status = "failed" if source_ok == 0 else "partial"
        elif source_failed > 0:
            status = "partial"
        else:
            status = "succeeded"
    if error_category is None:
        if not categories:
            error_category = "none"
        else:
            error_category = next(
                (item for item in _ERROR_CATEGORY_PRIORITY if item in categories),
                categories[0],
            )
    summary = error_summary
    if summary is None:
        summary = analysis_contract.sanitize_error_summary(
            f"sources ok={source_ok} failed={source_failed} skipped={source_skipped}; "
            f"category={error_category}"
        )
    conn.execute(
        "UPDATE crawl_runs SET finished_at = ?, status = ?, exit_code = ?, "
        "source_ok = ?, source_failed = ?, source_skipped = ?, counts_json = ?, "
        "error_category = ?, error_summary = ?, updated_at = ? WHERE run_id = ?",
        (
            now,
            status,
            int(exit_code),
            source_ok,
            source_failed,
            source_skipped,
            json.dumps(total, ensure_ascii=False, sort_keys=True),
            error_category,
            analysis_contract.sanitize_error_summary(summary) if summary else summary,
            now,
            run_id,
        ),
    )
    conn.commit()
    return status


def cmd_run(args: argparse.Namespace) -> int:
    config_path = resolve_config_path(args.config)
    config = load_config(config_path)
    sources = config["sources"]
    if not sources:
        print(
            f"{config_path} 里还没有配置任何站点。"
            "请参考 README 中的配置说明添加站点。"
        )
        return 0

    db_path = args.db
    conn = init_db(db_path)

    if args.since:
        cutoff = dt.datetime.strptime(args.since, "%Y-%m-%d").replace(
            tzinfo=get_timezone(config.get("timezone", "Asia/Shanghai"))
        )
    else:
        cutoff = dt.datetime.now(
            get_timezone(config.get("timezone", "Asia/Shanghai"))
        ) - dt.timedelta(days=args.days or config.get("days", 3))

    workers = args.workers or int(config.get("workers", 16))
    workers = max(1, min(workers, len(sources)))
    run_id = str(getattr(args, "run_id", "") or "").strip() or analysis_contract.new_id()
    trigger = str(getattr(args, "trigger", "") or "manual").strip()
    if trigger not in _CRAWL_RUN_TRIGGERS:
        LOG.warning("未知 trigger %r，按 manual 记录", trigger)
        trigger = "manual"
    schedule_key = str(getattr(args, "schedule_key", "") or "").strip() or None
    trigger_ref = str(getattr(args, "trigger_ref", "") or "").strip() or None
    missed_slots = getattr(args, "missed_slots", None)
    namespace = analysis_contract.get_namespace()
    create_crawl_run(
        conn,
        run_id,
        namespace=namespace,
        trigger=trigger,
        schedule_key=schedule_key,
        trigger_ref=trigger_ref,
        missed_slots=missed_slots,
        days=args.days or config.get("days", 3),
        since=args.since or None,
        cutoff_at=analysis_contract.format_utc(cutoff.astimezone(dt.timezone.utc)),
        force=bool(args.force),
        workers=workers,
        limit_per_source=args.limit_per_source,
        planned_sources=len(sources),
    )
    print(
        f"开始抓取 {len(sources)} 个站点（最近 {args.days or config.get('days', 3)} 天）"
    )

    total: dict[str, int] = {}
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(
                    run_source,
                    raw_source,
                    config,
                    db_path,
                    cutoff,
                    args.force,
                    args.limit_per_source,
                    run_id,
                    namespace,
                )
                for raw_source in sources
            ]
            for future in concurrent.futures.as_completed(futures):
                try:
                    name, counts = future.result()
                except Exception as exc:
                    # 单个站点任务抛出未捕获异常时隔离，不影响其余站点继续汇总；
                    # 但必须计入 error，否则全部站点都在线程边界失败时会被误判成功。
                    LOG.error(
                        "站点任务异常：%s",
                        analysis_contract.sanitize_log_text(exc),
                    )
                    total["error"] = total.get("error", 0) + 1
                    continue
                for key, value in counts.items():
                    total[key] = total.get(key, 0) + value
                print(f"[{name}] " + ", ".join(f"{k}={v}" for k, v in counts.items()))

        print("\n汇总：" + ", ".join(f"{k}={v}" for k, v in sorted(total.items())))
        code = run_exit_code(total)
        finalize_crawl_run(conn, run_id, total=total, exit_code=code)
        try:
            pruned = article_archive.prune_expired_archives(db_path)
            if pruned["moved"] or pruned["failed"] or pruned["missing"]:
                print(f"归档保留期清理：{pruned}")
        except Exception:
            LOG.exception("归档保留期清理失败（不影响本轮抓取结果）")
        print("最新结果可查询 SQLite：")
        print(
            "SELECT source, title, publish_time, url FROM articles "
            "WHERE status='ok' ORDER BY publish_time DESC;"
        )
        return code
    except KeyboardInterrupt:
        try:
            finalize_crawl_run(
                conn,
                run_id,
                total=total,
                exit_code=130,
                status="aborted",
                error_category="interrupted",
                error_summary="crawl interrupted",
            )
        except Exception:
            LOG.exception("记录中断运行失败")
        raise
    except BaseException as exc:
        try:
            finalize_crawl_run(
                conn,
                run_id,
                total=total,
                exit_code=1,
                status="failed",
                error_category="internal",
                error_summary=analysis_contract.sanitize_error_summary(
                    f"{type(exc).__name__}: {exc}"
                ),
            )
        except Exception:
            LOG.exception("记录失败运行失败")
        raise
    finally:
        conn.close()


def cmd_test(args: argparse.Namespace) -> None:
    config = load_config(resolve_config_path(args.config))
    sources = config["sources"]
    if args.name:
        sources = [s for s in sources if s.get("name") == args.name]
    if not sources:
        print("没有匹配的站点。已配置的站点：")
        for source in config["sources"]:
            print(" -", source.get("name"))
        return

    try:
        for raw_source in sources:
            source = {**config, **raw_source}
            print(f"\n===== {source['name']} =====")
            try:
                collected = collect_list_entries_detailed(source)
                entries = collected["items"]
                for entry in entries[: args.limit]:
                    parsed = entry.get("deadline") or entry.get("parsed")
                    date_show = (
                        parsed.strftime("%Y-%m-%d %H:%M")
                        if parsed
                        else (
                            entry.get("deadline_text")
                            or entry.get("date_text")
                            or "日期未知"
                        )
                    )
                    status_show = entry.get("project_status") or ""
                    title = entry["title"]
                    url = entry["url"]
                    suffix = f" [{status_show}]" if status_show else ""
                    safe_display_url = analysis_contract.sanitize_url_for_log(url)
                    print(f"{date_show:<20} {title[:50]:<52}{suffix} {safe_display_url}")
                print(
                    f"共解析到 {len(entries)} 条（{collected['pages']} 页，"
                    f"停止原因：{collected['stop_reason']}）"
                )
            except Exception as exc:
                LOG.error(
                    "测试站点失败：%s",
                    analysis_contract.sanitize_log_text(exc),
                )
    finally:
        # 列表页可能需要浏览器渲染，这里同样要回收主线程的 Chromium。
        close_thread_browser()


def cmd_drain_outbox(args: argparse.Namespace) -> int:
    """Drain article_outbox; also list/replay dead events (WP2)."""
    list_dead = bool(getattr(args, "list_dead", False))
    replay_dead = bool(getattr(args, "replay_dead", False))
    event_ids = list(getattr(args, "event_id", None) or [])
    all_dead = bool(getattr(args, "all_dead", False))
    requeue_only = bool(getattr(args, "requeue_only", False))
    limit = int(getattr(args, "limit", 50) or 50)
    if list_dead and replay_dead:
        print("drain-outbox 参数错误: --list-dead 与 --replay-dead 不能同时使用", file=sys.stderr)
        return 2
    if list_dead:
        if not 1 <= limit <= 1000:
            print("drain-outbox 参数错误: --limit 必须在 1-1000 之间", file=sys.stderr)
            return 2
        try:
            rows = list_dead_events(args.db, event_ids=event_ids or None, limit=limit)
        except (ValueError, sqlite3.Error) as exc:
            print(f"drain-outbox 读取 dead 失败: {exc}", file=sys.stderr)
            return 2
        print(
            json.dumps(
                {"dead": rows, "count": len(rows), "limit": limit},
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0
    if replay_dead:
        if not event_ids and not all_dead:
            print(
                "drain-outbox 参数错误: --replay-dead 需要至少一个 --event-id 或显式 --all-dead",
                file=sys.stderr,
            )
            return 2
        if not 1 <= limit <= 1000:
            print("drain-outbox 参数错误: --limit 必须在 1-1000 之间", file=sys.stderr)
            return 2
        if not bool(args.dry_run) and not Path(args.db).is_file():
            print(f"drain-outbox replay 失败: 数据库不存在: {args.db}", file=sys.stderr)
            return 2
        try:
            if bool(args.dry_run):
                plan = plan_replay_dead(
                    args.db,
                    event_ids=event_ids or None,
                    all_dead=all_dead,
                    limit=limit,
                )
                print(json.dumps(plan, ensure_ascii=False, sort_keys=True))
                return 0
            result = replay_dead_events(
                args.db,
                event_ids=event_ids or None,
                all_dead=all_dead,
                dry_run=False,
                limit=limit,
            )
        except (ValueError, sqlite3.Error) as exc:
            print(f"drain-outbox replay 失败: {exc}", file=sys.stderr)
            return 2
        if requeue_only or not result.get("requeued"):
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0
        conn = init_db(args.db)
        conn.close()
        try:
            config = DrainConfig.from_env(
                insight_url=args.insight_url,
                batch_size=args.batch_size,
                lease_seconds=args.lease_seconds,
                backoff_base=args.backoff_base,
                backoff_max=args.backoff_max,
                max_attempts=args.max_attempts,
                timeout=args.timeout,
                total_timeout=getattr(args, "total_timeout", None),
                jitter_ratio=args.jitter_ratio,
                lock_file=args.lock_file,
                ingest_path=args.ingest_path,
                max_batch_bytes=getattr(args, "max_batch_bytes", None),
                max_event_bytes=getattr(args, "max_event_bytes", None),
                event_schema=getattr(args, "event_schema", None),
                capabilities_path=getattr(args, "capabilities_path", None),
                schema_negotiation_ttl=getattr(args, "schema_negotiation_ttl", None),
            )
            summary = drain_outbox(
                args.db,
                config,
                dry_run=False,
                max_batches=int(args.max_batches),
            )
        except ValueError as exc:
            print(f"drain-outbox 配置错误: {exc}", file=sys.stderr)
            return 2
        # 默认随后执行的是普通 drain（会发送所有到期 pending，不只重放目标）；
        # 仅 requeue 不发送请使用 --requeue-only。
        output = {**result, "drain_scope": "all_due_pending", "drain": summary}
        print(json.dumps(output, ensure_ascii=False, sort_keys=True))
        return 1 if summary.get("errors") else 0
    conn = init_db(args.db)
    conn.close()
    try:
        config = DrainConfig.from_env(
            insight_url=args.insight_url,
            batch_size=args.batch_size,
            lease_seconds=args.lease_seconds,
            backoff_base=args.backoff_base,
            backoff_max=args.backoff_max,
            max_attempts=args.max_attempts,
            timeout=args.timeout,
            total_timeout=getattr(args, "total_timeout", None),
            jitter_ratio=args.jitter_ratio,
            lock_file=args.lock_file,
            ingest_path=args.ingest_path,
            max_batch_bytes=getattr(args, "max_batch_bytes", None),
            max_event_bytes=getattr(args, "max_event_bytes", None),
            event_schema=getattr(args, "event_schema", None),
            capabilities_path=getattr(args, "capabilities_path", None),
            schema_negotiation_ttl=getattr(args, "schema_negotiation_ttl", None),
        )
        summary = drain_outbox(
            args.db,
            config,
            dry_run=bool(args.dry_run),
            max_batches=int(args.max_batches),
        )
    except ValueError as exc:
        print(f"drain-outbox 配置错误: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 1 if summary.get("errors") else 0


def cmd_reconcile_outbox(args: argparse.Namespace) -> int:
    """Read-only outbox reconciliation / dry-run repair plan (no writes)."""
    return reconcile_outbox.run_namespace(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="基于 GNE 的多站点新闻抓取器")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="初始化 SQLite 数据库")
    init_parser.add_argument("--db", default=DEFAULT_DB_FILE)
    init_parser.set_defaults(func=cmd_init)

    run_parser = subparsers.add_parser("run", help="运行抓取任务")
    run_parser.add_argument("--config", default=DEFAULT_SOURCES_FILE)
    run_parser.add_argument("--db", default=DEFAULT_DB_FILE)
    run_parser.add_argument("--days", type=int, default=0, help="抓取最近 N 天")
    run_parser.add_argument("--since", default="", help="起始日期 YYYY-MM-DD")
    run_parser.add_argument("--workers", type=int, default=0, help="并发站点数")
    run_parser.add_argument(
        "--limit-per-source",
        type=int,
        default=0,
        help="每个站点最多处理多少条（0 为不限制）",
    )
    run_parser.add_argument("--force", action="store_true", help="强制重新抓取")
    run_parser.add_argument("--run-id", default="", help=argparse.SUPPRESS)
    run_parser.add_argument("--trigger", default="manual", help=argparse.SUPPRESS)
    run_parser.add_argument("--schedule-key", default="", help=argparse.SUPPRESS)
    run_parser.add_argument("--trigger-ref", default="", help=argparse.SUPPRESS)
    run_parser.set_defaults(func=cmd_run)

    test_parser = subparsers.add_parser("test", help="只测试列表页解析，不抓正文")
    test_parser.add_argument("--config", default=DEFAULT_SOURCES_FILE)
    test_parser.add_argument("--name", default="", help="只测试指定站点")
    test_parser.add_argument("--limit", type=int, default=10)
    test_parser.set_defaults(func=cmd_test)

    drain_parser = subparsers.add_parser(
        "drain-outbox", help="把 article_outbox 事件投递到 insight 幂等 ingest 端点"
    )
    drain_parser.add_argument("--db", default=DEFAULT_DB_FILE)
    drain_parser.add_argument("--insight-url", default=None)
    drain_parser.add_argument("--batch-size", type=int, default=None)
    drain_parser.add_argument("--lease-seconds", type=int, default=None)
    drain_parser.add_argument("--backoff-base", type=float, default=None)
    drain_parser.add_argument("--backoff-max", type=float, default=None)
    drain_parser.add_argument("--max-attempts", type=int, default=None)
    drain_parser.add_argument("--timeout", type=float, default=None)
    drain_parser.add_argument("--total-timeout", type=float, default=None)
    drain_parser.add_argument("--jitter-ratio", type=float, default=None)
    drain_parser.add_argument("--lock-file", default=None)
    drain_parser.add_argument("--ingest-path", default=None)
    drain_parser.add_argument("--dry-run", action="store_true")
    drain_parser.add_argument("--max-batches", type=int, default=1)
    drain_parser.add_argument("--max-batch-bytes", type=int, default=None)
    drain_parser.add_argument("--max-event-bytes", type=int, default=None)
    drain_parser.add_argument("--event-schema", default=None, choices=("auto", "v1", "v2"))
    drain_parser.add_argument("--capabilities-path", default=None)
    drain_parser.add_argument("--schema-negotiation-ttl", type=int, default=None)
    drain_parser.add_argument("--list-dead", action="store_true")
    drain_parser.add_argument("--replay-dead", action="store_true")
    drain_parser.add_argument("--event-id", action="append", default=[])
    drain_parser.add_argument("--all-dead", action="store_true")
    drain_parser.add_argument(
        "--requeue-only",
        action="store_true",
        help="replay-dead 只 requeue 不发送；不带时随后执行的是普通 drain（含其它到期 pending）",
    )
    drain_parser.add_argument("--limit", type=int, default=50)
    drain_parser.set_defaults(func=cmd_drain_outbox)

    reconcile_parser = subparsers.add_parser(
        "reconcile-outbox",
        help="只读汇总 outbox 对账并生成脱敏 dry-run 修复计划",
    )
    reconcile_outbox.add_cli_arguments(reconcile_parser)
    reconcile_parser.set_defaults(func=cmd_reconcile_outbox)

    return parser


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = build_parser()
    args = parser.parse_args(argv)
    result = args.func(args)
    # cmd_run 用退出码告诉调度器这一轮是否全部失败；其余命令返回 None。
    raise SystemExit(result or 0)


if __name__ == "__main__":
    main(sys.argv[1:])
