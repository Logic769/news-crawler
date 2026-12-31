"""SQLite read model for the public API."""

from __future__ import annotations

import datetime as dt
import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

import analysis_contract
from news_api.timeutil import (
    iso_or_none,
    local_iso,
    parse_db_time,
    resolve_timezone,
    system_timezone,
    utc_iso_or_none,
)
from news_crawler import (
    DB_BUSY_TIMEOUT_MS,
    article_id_for,
    load_config,
    resolve_config_path,
)
from url_extract import normalize_images

LOG = logging.getLogger("news_api.db")


def connect(db_path: str, *, read_only: bool = True) -> sqlite3.Connection:
    if read_only:
        # mode=ro 让缺失的数据库直接报错，而不是静默创建空文件；
        # 路径需转义 ?/#，否则会被当成 URI 参数。注意 WAL 库仍需要目录可写
        # 才能创建 -shm/-wal，只读挂载的卷请改用不可变快照或只读模式关闭。
        # Windows 盘符路径的反斜杠会被当成转义序列，统一转成 POSIX 形式再编码。
        posix_path = Path(db_path).as_posix()
        target = f"file:{quote(posix_path, safe='/:')}?mode=ro"
        conn = sqlite3.connect(
            target, timeout=DB_BUSY_TIMEOUT_MS / 1000, uri=True
        )
    else:
        conn = sqlite3.connect(db_path, timeout=DB_BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={DB_BUSY_TIMEOUT_MS}")
    return conn


@contextmanager
def read_connection(db_path: str) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path, read_only=True)
    try:
        yield conn
    finally:
        conn.close()


def load_timezones(config_path: str, default_tz: str) -> dict[str, str]:
    """Map source name -> configured timezone; tolerate a missing config."""
    try:
        config = load_config(resolve_config_path(config_path))
    except Exception as exc:
        # 配置缺失/损坏时不能静默：下游会把所有来源按 default_tz 处理，
        # 混时区场景会因此错位，必须留下 warning 便于定位。
        LOG.warning(
            "加载时区配置失败，按默认时区 %s 处理：%s（%s）",
            default_tz,
            config_path,
            exc,
        )
        return {}
    fallback = config.get("timezone") or default_tz
    result: dict[str, str] = {}
    for source in config.get("sources", []):
        name = str(source.get("name") or "").strip()
        if name:
            result[name] = str(source.get("timezone") or fallback)
    return result


def _source_timezone(
    source: str, timezones: dict[str, str], default_tz: str
) -> str:
    return timezones.get(source, default_tz)


def _wall_bound_to_utc(value: str, tz_name: str) -> str:
    """把查询边界（默认时区的墙钟串）换算成 UTC 墙钟串，用于同口径过滤。"""
    try:
        parsed = dt.datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return value
    parsed = parsed.replace(tzinfo=resolve_timezone(tz_name))
    return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _like_needle(value: str) -> str:
    """Escape LIKE wildcards so the user query is matched literally."""
    escaped = value.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    return f"%{escaped}%"


def _images(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed if item]


def row_to_article(
    row: sqlite3.Row,
    *,
    timezones: dict[str, str],
    default_tz: str,
    include_content: bool,
) -> dict[str, Any]:
    source = str(row["source"])
    url = str(row["url"])
    keys = row.keys()
    # 写入时落库的时区优先；旧行没有记录时才回落到当前配置。
    stored_tz = str(row["timezone"] or "").strip() if "timezone" in keys else ""
    tz_name = stored_tz or _source_timezone(source, timezones, default_tz)
    content = (row["content"] or "") if "content" in keys else ""
    stored_length = row["content_length"] if "content_length" in keys else None
    content_length = int(stored_length) if stored_length is not None else len(content)
    article_id = row["article_id"] or article_id_for(source, url)
    stored_utc = str(row["publish_time_utc"] or "").strip() if "publish_time_utc" in keys else ""
    stored_utc_iso = (
        utc_iso_or_none(stored_utc, "UTC")
        if stored_utc and str(row["publish_time"] or "").strip()
        else None
    )
    published_at = iso_or_none(row["publish_time"], tz_name)
    if stored_utc_iso:
        stored_utc_dt = parse_db_time(stored_utc, "UTC")
        if stored_utc_dt is not None:
            published_at = stored_utc_dt.astimezone(resolve_timezone(tz_name)).isoformat()
    return {
        "id": article_id,
        "source": source,
        "url": url,
        "title": row["title"] or "",
        "list_title": row["list_title"] or "",
        "author": row["author"] or "",
        "published_at": published_at,
        "published_at_utc": stored_utc_iso or utc_iso_or_none(row["publish_time"], tz_name),
        "published_raw": row["publish_time"] or "",
        "publish_time_source": (row["publish_time_source"] or "")
        if "publish_time_source" in keys
        else "",
        "publish_time_raw": (row["publish_time_raw"] or "")
        if "publish_time_raw" in keys
        else "",
        "list_publish_time": (row["list_publish_time"] or "")
        if "list_publish_time" in keys
        else "",
        "title_source": (row["title_source"] or "") if "title_source" in keys else "",
        # 项目申报特化字段：新闻站点为空字符串。
        "deadline": (row["deadline"] or "") if "deadline" in keys else "",
        "deadline_raw": (row["deadline_raw"] or "") if "deadline_raw" in keys else "",
        "project_status": (row["project_status"] or "")
        if "project_status" in keys
        else "",
        "timezone": tz_name,
        "content": content if include_content else None,
        # 保留段落换行的原始正文；与 content 一样只在详情（include_content）中返回。
        "raw_content": (row["raw_content"] or "")
        if include_content and "raw_content" in keys
        else None,
        "body_html": (row["body_html"] or "")
        if include_content and "body_html" in keys
        else None,
        "content_length": content_length,
        # 历史行可能存着 //cdn/x.jpg 这类协议相对地址（v1.1.1 之前写入的），
        # 读取时按文章 URL 归一化，保证 /v1 对外始终是可直接使用的绝对地址。
        "images": normalize_images(_images(row["images"]), url),
        "status": row["status"],
        "error": row["error"] or None,
        "fetched_at": local_iso(row["first_seen_at"]),
        "updated_at": local_iso(row["updated_at"]),
        "analysis_hash": (row["analysis_hash"] or None)
        if "analysis_hash" in keys
        else None,
        "analysis_hash_version": (row["analysis_hash_version"] or None)
        if "analysis_hash_version" in keys
        else None,
        "body_content_hash": (row["content_hash"] or None)
        if "content_hash" in keys
        else None,
        "last_run_id": (row["last_run_id"] or None) if "last_run_id" in keys else None,
        "ingested_event_seq": int(row["latest_outbox_seq"])
        if "latest_outbox_seq" in keys and row["latest_outbox_seq"] is not None
        else None,
    }


def query_articles(
    db_path: str,
    *,
    status: str | None,
    source: str | None,
    published_from: str | None,
    published_to: str | None,
    deadline_from: str | None,
    deadline_to: str | None,
    q: str | None,
    page: int,
    page_size: int,
    order: str,
    include_content: bool,
    timezones: dict[str, str],
    default_tz: str,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    page = max(1, int(page))
    page_size = max(1, int(page_size))
    # status/source 在前，时间条件居中，deadline/q 在后：页面查询沿用原有条件
    # 顺序；COUNT 拆分时复用前后两段静态过滤，避免两份条件漂移。
    pre_where: list[str] = []
    pre_params: list[Any] = []
    if status and status != "all":
        pre_where.append("status = ?")
        pre_params.append(status)
    if source:
        pre_where.append("source = ?")
        pre_params.append(source)
    post_where: list[str] = []
    post_params: list[Any] = []
    # 项目申报公告没有 publish_time，按截止时间过滤/排序用 deadline 列。
    if deadline_from:
        post_where.append("deadline <> '' AND deadline >= ?")
        post_params.append(deadline_from)
    if deadline_to:
        post_where.append("deadline <> '' AND deadline <= ?")
        post_params.append(deadline_to)
    if q:
        post_where.append(
            "(title LIKE ? ESCAPE '!' OR content LIKE ? ESCAPE '!' "
            "OR list_title LIKE ? ESCAPE '!')"
        )
        needle = _like_needle(q)
        post_params.extend([needle, needle, needle])
    time_where: list[str] = []
    time_params: list[Any] = []
    from_utc = (
        _wall_bound_to_utc(published_from, default_tz) if published_from else None
    )
    to_utc = _wall_bound_to_utc(published_to, default_tz) if published_to else None
    # 时间过滤按真实时刻（publish_time_utc）比较，避免 UTC 站点与 UTC+8 站点
    # 的墙钟串直接相减造成边界错位；历史行没有 publish_time_utc 时回退旧的
    # 墙钟比较，保证升级前后这些行的命中集合不变。
    if published_from:
        time_where.append(
            "(publish_time_utc >= ? "
            "OR (COALESCE(publish_time_utc, '') = '' AND publish_time >= ?))"
        )
        time_params.extend([from_utc, published_from])
    if published_to:
        time_where.append(
            "(publish_time_utc <= ? "
            "OR (COALESCE(publish_time_utc, '') = '' AND publish_time <= ?))"
        )
        time_params.extend([to_utc, published_to])
    where = [*pre_where, *time_where, *post_where]
    params = [*pre_params, *time_params, *post_params]

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    order_sql = {
        "published_desc": "publish_time DESC, source ASC, url ASC",
        "published_asc": "publish_time ASC, source ASC, url ASC",
        "updated_desc": "updated_at DESC, source ASC, url ASC",
        "deadline_desc": (
            "NULLIF(deadline, '') IS NULL, deadline DESC, source ASC, url ASC"
        ),
        "deadline_asc": (
            "NULLIF(deadline, '') IS NULL, deadline ASC, source ASC, url ASC"
        ),
    }.get(order, "publish_time DESC, source ASC, url ASC")

    with read_connection(db_path) as conn:
        conn.execute("BEGIN")
        count_base_where = [*pre_where, *post_where]
        count_base_params = [*pre_params, *post_params]
        if time_where and not source and (q or deadline_from or deadline_to):
            # q/deadline 过滤需要逐行取正文/字段判定：拆分后的现代段会按时间
            # 索引随机回表，反而慢于原 OR COUNT 按 status 索引的 rowid 顺序扫描。
            # 对无 source 的这类组合保留原 OR COUNT，并显式使用始终存在的
            # idx_articles_status，避免新时间索引把计划带偏（结果集完全等价）。
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS n FROM articles INDEXED BY idx_articles_status{where_sql}",
                    params,
                ).fetchone()["n"]
            )
        elif time_where:
            # 原 OR 条件等价拆成现代段（publish_time_utc 范围，可走
            # idx_articles_status_utc）与历史回退段（UTC 为空时按墙钟范围）。
            # 注意空串与 NULL 的边界差异：原条件中 publish_time_utc = ''
            # 满足 '' <= 任意非空上界，所以仅上界时 '' 行归现代段；同时有
            # 上下界时 '' 行只受墙钟下界约束，历史段必须保留这一语义。
            # 指定 source 时条件进入两段查询，由 source 前缀的部分索引
            # （idx_articles_source_utc_status / idx_articles_source_legacy_*）
            # 直接定位该来源，避免回表扫描时间范围内的全部来源行。
            modern_where = list(count_base_where)
            modern_params = list(count_base_params)
            # 显式条件用于匹配部分索引 idx_articles_status_utc；范围比较本身
            # 已排除 NULL，因此不改变命中集合。
            modern_where.append("publish_time_utc IS NOT NULL")
            if published_from:
                modern_where.append("publish_time_utc >= ?")
                modern_params.append(from_utc)
            if published_to:
                modern_where.append("publish_time_utc <= ?")
                modern_params.append(to_utc)
            modern_sql = (
                (" WHERE " + " AND ".join(modern_where)) if modern_where else ""
            )
            modern_total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS n FROM articles{modern_sql}",
                    modern_params,
                ).fetchone()["n"]
            )
            hist_where = list(count_base_where)
            hist_params = list(count_base_params)
            if published_from and published_to:
                hist_where.append(
                    "(COALESCE(publish_time_utc, '') = '' "
                    "AND publish_time >= ? "
                    "AND (publish_time_utc = '' OR publish_time <= ?))"
                )
                hist_params.extend([published_from, published_to])
            elif published_from:
                hist_where.append(
                    "COALESCE(publish_time_utc, '') = '' AND publish_time >= ?"
                )
                hist_params.append(published_from)
            else:
                # 仅上界时 publish_time_utc = '' 已由现代段计入，避免重复计数。
                hist_where.append(
                    "COALESCE(publish_time_utc, '') = '' "
                    "AND publish_time_utc IS NULL AND publish_time <= ?"
                )
                hist_params.append(published_to)
            hist_sql = (
                (" WHERE " + " AND ".join(hist_where)) if hist_where else ""
            )
            hist_total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS n FROM articles{hist_sql}",
                    hist_params,
                ).fetchone()["n"]
            )
            total = modern_total + hist_total
        else:
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS n FROM articles{where_sql}",
                    params,
                ).fetchone()["n"]
            )
        offset = (page - 1) * page_size
        # 列表接口用显式列清单：include_content=true 时给 content，但始终不给
        # raw_content（这列体积约为正文两倍，只经由详情接口返回）。
        if include_content:
            columns = (
                "article_id, source, url, list_title, title, publish_time, publish_time_utc, timezone, "
                "publish_time_source, publish_time_raw, list_publish_time, title_source, "
                "deadline, deadline_raw, project_status, "
                "author, content, COALESCE(content_length, length(content)) AS content_length, "
                "content_hash, analysis_hash, analysis_hash_version, last_run_id, "
                "(SELECT MAX(seq) FROM article_outbox o WHERE o.article_id = articles.article_id) "
                "AS latest_outbox_seq, "
                "images, status, error, first_seen_at, updated_at"
            )
        else:
            columns = (
                "article_id, source, url, list_title, title, publish_time, publish_time_utc, timezone, "
                "publish_time_source, publish_time_raw, list_publish_time, title_source, "
                "deadline, deadline_raw, project_status, "
                "author, COALESCE(content_length, length(content)) AS content_length, "
                "content_hash, analysis_hash, analysis_hash_version, last_run_id, "
                "(SELECT MAX(seq) FROM article_outbox o WHERE o.article_id = articles.article_id) "
                "AS latest_outbox_seq, "
                "images, status, error, first_seen_at, updated_at"
            )
        # OFFSET 无界会被 ?page=999999999 放大成整表单扫；total 已知时越界直接返回空页。
        if offset >= total:
            rows = []
        else:
            rows = conn.execute(
                f"SELECT {columns} FROM articles{where_sql} "
                f"ORDER BY {order_sql} LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()
        conn.commit()

    data = [
        row_to_article(
            row,
            timezones=timezones,
            default_tz=default_tz,
            include_content=include_content,
        )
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


def get_article(
    db_path: str,
    article_id: str,
    *,
    timezones: dict[str, str],
    default_tz: str,
) -> dict[str, Any] | None:
    with read_connection(db_path) as conn:
        row = conn.execute(
            "SELECT article_id, source, url, list_title, title, publish_time, "
            "publish_time_utc, timezone, publish_time_source, publish_time_raw, list_publish_time, "
            "title_source, deadline, deadline_raw, project_status, "
            "author, content, content_length, raw_content, body_html, images, "
            "status, error, first_seen_at, updated_at, content_hash, analysis_hash, "
            "analysis_hash_version, last_run_id, "
            "(SELECT MAX(seq) FROM article_outbox o WHERE o.article_id = articles.article_id) "
            "AS latest_outbox_seq "
            "FROM articles WHERE article_id = ?",
            (article_id,),
        ).fetchone()
    if row is None:
        return None
    return row_to_article(
        row, timezones=timezones, default_tz=default_tz, include_content=True
    )


def list_sources(
    db_path: str, *, timezones: dict[str, str], default_tz: str
) -> list[dict[str, Any]]:
    with read_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT source,
                   COUNT(*) AS total,
                   SUM(CASE WHEN status = 'ok' THEN 1 ELSE 0 END) AS ok,
                   -- 与 latest_tz 用同一排序取同一条记录，避免 MAX(publish_time)
                   -- 与子查询挑中不同行（并列/时区不同）导致时间被按错误时区解释。
                   (SELECT a2.publish_time FROM articles a2
                     WHERE a2.source = a.source
                     ORDER BY a2.publish_time DESC, a2.updated_at DESC
                     LIMIT 1) AS latest_publish,
                   (SELECT a2.timezone FROM articles a2
                     WHERE a2.source = a.source
                     ORDER BY a2.publish_time DESC, a2.updated_at DESC
                     LIMIT 1) AS latest_tz,
                   MAX(updated_at) AS latest_update
            FROM articles a
            GROUP BY source
            ORDER BY source ASC
            """
        ).fetchall()
    return [
        {
            "source": row["source"],
            "total": int(row["total"]),
            "ok": int(row["ok"] or 0),
            "latest_published_at": iso_or_none(
                row["latest_publish"],
                str(row["latest_tz"] or "").strip()
                or _source_timezone(row["source"], timezones, default_tz),
            ),
            "latest_updated_at": local_iso(row["latest_update"]),
        }
        for row in rows
    ]


def stats(db_path: str, *, default_tz: str) -> dict[str, Any]:
    with read_connection(db_path) as conn:
        # 四条查询必须看到同一快照，否则 total 与 by_status 可能互相矛盾。
        conn.execute("BEGIN")
        total = int(
            conn.execute("SELECT COUNT(*) AS n FROM articles").fetchone()["n"]
        )
        status_rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM articles GROUP BY status ORDER BY status"
        ).fetchall()
        # 与 /v1/sources 口径一致：取“最新那条记录”的 publish_time，并用该行
        # 落库的时区来解释，而不是全局套用 default_tz（否则跨时区站点会偏移）。
        latest_row = conn.execute(
            "SELECT publish_time, timezone FROM articles "
            "ORDER BY publish_time DESC, updated_at DESC LIMIT 1"
        ).fetchone()
        sources = int(
            conn.execute("SELECT COUNT(DISTINCT source) AS n FROM articles")
            .fetchone()["n"]
        )
        conn.commit()
    latest_publish = latest_row["publish_time"] if latest_row else None
    latest_tz = str((latest_row["timezone"] if latest_row else "") or "").strip() or default_tz
    return {
        "total": total,
        "by_status": {row["status"]: int(row["n"]) for row in status_rows},
        "sources": sources,
        "latest_published_at": iso_or_none(latest_publish, latest_tz),
        "generated_at": dt.datetime.now(resolve_timezone(default_tz))
        .replace(microsecond=0)
        .isoformat(),
    }


def ping_database(db_path: str) -> None:
    """Cheap liveness probe for /v1/health (no full-table COUNT).

    Raises if the database cannot be opened or read.
    """
    with read_connection(db_path) as conn:
        conn.execute("SELECT 1 FROM articles LIMIT 1").fetchone()


def count_articles(db_path: str) -> int:
    with read_connection(db_path) as conn:
        return int(conn.execute("SELECT COUNT(*) AS n FROM articles").fetchone()["n"])


def normalize_changes_since(value: str) -> str:
    """Normalize cursor bounds to the DB naive local format used by updated_at."""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("时间参数为空")
    if len(raw) == 10:
        raw = raw + " 00:00:00"
    try:
        parsed = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"时间参数不合法: {value}") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(system_timezone()).replace(tzinfo=None)
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def normalize_changes_created_since(value: str) -> str:
    """Normalize a created_at bound to the outbox RFC3339 UTC format."""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("时间参数为空")
    if len(raw) == 10:
        raw = raw + "T00:00:00"
    try:
        parsed = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"时间参数不合法: {value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return analysis_contract.format_utc(parsed)


def _safe_counts(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _safe_list(raw: Any) -> list[Any]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _outbox_event(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "seq": int(row["seq"]),
        "event_id": row["event_id"],
        "namespace": row["namespace"],
        "run_id": row["run_id"],
        "origin": row["origin"],
        "article_id": row["article_id"],
        "source": row["source"],
        "content_hash": row["content_hash"],
        "hash_version": row["hash_version"],
        "body_content_hash": row["body_content_hash"],
        "input_parts": _safe_counts(row["input_parts_json"]),
        "article_updated_at": row["article_updated_at"],
        "change_kind": row["change_kind"],
        "payload_version": int(row["payload_version"] or 1),
        "status": row["status"],
        "attempts": int(row["attempts"] or 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "delivered_at": row["delivered_at"],
    }


def query_changes(
    db_path: str,
    *,
    cursor: int | None,
    updated_since: str | None,
    after_updated_at: str | None,
    after_article_id: str | None,
    created_since: str | None,
    limit: int,
    overlap_seconds: int,
    overlap_events: int,
    status: str,
    include_content: bool,
    namespace: str,
    timezones: dict[str, str],
    default_tz: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Replayable incremental cursor: outbox seq primary, updated_at fallback."""
    meta: dict[str, Any] = {
        "limit": limit,
        "overlap_seconds": overlap_seconds,
        "namespace": namespace,
        "payload_version": analysis_contract.PAYLOAD_VERSION,
        "generated_at": analysis_contract.format_utc(),
        "server_time": analysis_contract.format_utc(),
    }
    with read_connection(db_path) as conn:
        conn.execute("BEGIN")
        if updated_since is None:
            base_cursor = 0 if cursor is None else max(0, int(cursor))
            effective = max(0, base_cursor - max(0, overlap_events))
            where = ["namespace = ?", "seq > ?"]
            seq_params: list[Any] = [namespace, effective]
            if overlap_seconds > 0:
                cutoff = analysis_contract.format_utc(
                    analysis_contract.utc_now()
                    - dt.timedelta(seconds=max(0, overlap_seconds))
                )
                where.append("created_at >= ?")
                seq_params.append(cutoff)
            if created_since:
                where.append("created_at >= ?")
                seq_params.append(created_since)
            rows = conn.execute(
                "SELECT * FROM article_outbox WHERE "
                + " AND ".join(where)
                + " ORDER BY seq ASC LIMIT ?",
                [*seq_params, limit + 1],
            ).fetchall()
            has_more = len(rows) > limit
            rows = rows[:limit]
            events = []
            for row in rows:
                event = _outbox_event(row)
                if include_content:
                    article = conn.execute(
                        "SELECT content, raw_content, body_html FROM articles "
                        "WHERE article_id = ? LIMIT 1",
                        (row["article_id"],),
                    ).fetchone()
                    event["content"] = article["content"] if article is not None else None
                    event["raw_content"] = (
                        article["raw_content"] if article is not None else None
                    )
                    event["body_html"] = (
                        article["body_html"] if article is not None else None
                    )
                events.append(event)
            conn.commit()
            last_seq = int(rows[-1]["seq"]) if rows else base_cursor
            meta.update(
                {
                    "cursor_kind": "seq",
                    "next_cursor": last_seq,
                    "has_more": has_more,
                    "overlap_events": max(0, overlap_events),
                    "created_since": created_since,
                }
            )
            return events, meta
        since_dt = dt.datetime.strptime(updated_since, "%Y-%m-%d %H:%M:%S")
        lower = (since_dt - dt.timedelta(seconds=max(0, overlap_seconds))).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        where = ["updated_at >= ?"]
        params: list[Any] = [lower]
        if status != "all":
            where.append("status = ?")
            params.append(status)
        if after_updated_at:
            where.append(
                "(updated_at > ? OR (updated_at = ? AND COALESCE(article_id, '') > ?))"
            )
            params.extend([after_updated_at, after_updated_at, after_article_id or ""])
        where_sql = " WHERE " + " AND ".join(where)
        rows = conn.execute(
            "SELECT articles.*, (SELECT MAX(seq) FROM article_outbox o "
            "WHERE o.article_id = articles.article_id) AS latest_outbox_seq "
            "FROM articles" + where_sql +
            " ORDER BY updated_at ASC, COALESCE(article_id, '') ASC LIMIT ?",
            [*params, limit + 1],
        ).fetchall()
        conn.commit()
    has_more = len(rows) > limit
    rows = rows[:limit]
    data: list[dict[str, Any]] = []
    last_key: dict[str, str] | None = None
    for row in rows:
        entry = dict(
            row_to_article(
                row,
                timezones=timezones,
                default_tz=default_tz,
                include_content=include_content,
            )
        )
        entry["article_id"] = entry["id"]
        row_status = str(row["status"] or "")
        content_hash = row["analysis_hash"]
        hash_version = row["analysis_hash_version"]
        if row_status != "ok":
            content_hash = None
            hash_version = None
            entry["analysis_hash"] = None
        elif not content_hash:
            try:
                snapshot = analysis_contract.compute_analysis_snapshot(
                    namespace=namespace,
                    source=str(row["source"]),
                    title=row["title"],
                    list_title=row["list_title"],
                    content=row["content"],
                    raw_content=row["raw_content"],
                    publish_time=row["publish_time"],
                    publish_time_utc=row["publish_time_utc"],
                )
            except ValueError:
                snapshot = None
            if snapshot is not None:
                content_hash = snapshot["content_hash"]
                hash_version = snapshot["hash_version"]
                entry["analysis_hash"] = content_hash
        entry["content_hash"] = content_hash
        entry["hash_version"] = hash_version
        entry["body_content_hash"] = row["content_hash"] or None
        data.append(entry)
        last_key = {
            "updated_at": str(row["updated_at"] or ""),
            "article_id": str(row["article_id"] or ""),
        }
    meta.update(
        {
            "cursor_kind": "updated_at",
            "next_cursor": (
                f"{last_key['updated_at']}|{last_key['article_id']}"
                if last_key is not None
                else None
            ),
            "last_key": last_key,
            "next_updated_at": last_key["updated_at"] if last_key else None,
            "next_article_id": last_key["article_id"] if last_key else None,
            "has_more": has_more,
        }
    )
    return data, meta


def _run_row(row: sqlite3.Row, include_sources: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": row["run_id"],
        "namespace": row["namespace"],
        "schedule_key": row["schedule_key"],
        "trigger": row["trigger"],
        "trigger_ref": row["trigger_ref"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "status": row["status"],
        "exit_code": row["exit_code"],
        "days": row["days"],
        "since": row["since"],
        "cutoff_at": row["cutoff_at"],
        "force": bool(row["force"]),
        "workers": row["workers"],
        "limit_per_source": row["limit_per_source"],
        "planned_sources": int(row["planned_sources"] or 0),
        "source_ok": int(row["source_ok"] or 0),
        "source_failed": int(row["source_failed"] or 0),
        "source_skipped": int(row["source_skipped"] or 0),
        "counts": _safe_counts(row["counts_json"]),
        "error_category": row["error_category"],
        "error_summary": row["error_summary"],
        "missed_slots": _safe_list(row["missed_slots_json"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if include_sources:
        sources: list[dict[str, Any]] = []
        for source_row in row["sources"] if "sources" in row.keys() else []:
            sources.append(
                {
                    "source": source_row["source"],
                    "started_at": source_row["started_at"],
                    "finished_at": source_row["finished_at"],
                    "status": source_row["status"],
                    "list_pages": int(source_row["list_pages"] or 0),
                    "stop_reason": source_row["stop_reason"],
                    "entries_seen": int(source_row["entries_seen"] or 0),
                    "processed": int(source_row["processed"] or 0),
                    "counts": _safe_counts(source_row["counts_json"]),
                    "attempts": int(source_row["attempts"] or 0),
                    "error_category": source_row["error_category"],
                    "error_summary": source_row["error_summary"],
                    "duration_ms": source_row["duration_ms"],
                }
            )
        payload["sources"] = sources
    return payload


def list_runs(
    db_path: str,
    *,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("status = ?")
        params.append(status)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    with read_connection(db_path) as conn:
        conn.execute("BEGIN")
        total = int(
            conn.execute(
                f"SELECT COUNT(*) AS n FROM crawl_runs{where_sql}", params
            ).fetchone()["n"]
        )
        if offset >= total:
            rows = []
        else:
            rows = conn.execute(
                f"SELECT * FROM crawl_runs{where_sql} "
                "ORDER BY started_at DESC, run_id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        conn.commit()
    return [_run_row(row) for row in rows], total


def get_run(db_path: str, run_id: str) -> dict[str, Any] | None:
    with read_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM crawl_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            return None
        sources = conn.execute(
            "SELECT * FROM crawl_run_sources WHERE run_id = ? ORDER BY source ASC",
            (run_id,),
        ).fetchall()
    payload = _run_row(row)
    payload["sources"] = []
    for source_row in sources:
        payload["sources"].append(
            {
                "source": source_row["source"],
                "started_at": source_row["started_at"],
                "finished_at": source_row["finished_at"],
                "status": source_row["status"],
                "list_pages": int(source_row["list_pages"] or 0),
                "stop_reason": source_row["stop_reason"],
                "entries_seen": int(source_row["entries_seen"] or 0),
                "processed": int(source_row["processed"] or 0),
                "counts": _safe_counts(source_row["counts_json"]),
                "attempts": int(source_row["attempts"] or 0),
                "error_category": source_row["error_category"],
                "error_summary": source_row["error_summary"],
                "duration_ms": source_row["duration_ms"],
            }
        )
    return payload
