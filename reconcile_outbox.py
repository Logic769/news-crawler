"""Read-only outbox reconciliation and dry-run repair planning (WP1 B1).

This module never writes to the database, never opens the network and never
selects or prints URL/title/body/secrets. It only aggregates ids, statuses,
counts, hashes and timestamps from a temporary or live SQLite file using a
read-only URI connection (PRAGMA query_only=ON).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

import analysis_contract

SCHEMA_VERSION = "outbox-reconcile-v1"
FIX_PLAN_SCHEMA_VERSION = "outbox-reconcile-fixplan-v1"
MAX_LIMIT = 1000
MAX_GAP_RANGES = 20
KNOWN_STATUSES = ("pending", "inflight", "delivered", "dead", "superseded")
GAP_TYPE_KEYS = (
    "orphan_article_id",
    "active_article_not_ok",
    "outbox_active_duplicate",
    "outbox_multi_active_version",
    "seq_gap",
    "ok_article_without_outbox",
)


def _connect_ro(db_path: str) -> sqlite3.Connection:
    path = Path(db_path)
    if not path.is_file():
        raise ValueError("数据库文件不存在")
    posix = path.as_posix()
    # Always use SQLite mode=ro (never immutable=1): the latter skips locking
    # and WAL change detection, which is unsafe if a writer/checkpoint starts
    # concurrently. mode=ro leaves db/-wal bytes untouched, but SQLite may
    # create or update the -shm shared-memory sidecar while reading.
    target = f"file:{quote(posix, safe='/')}?mode=ro"
    conn = sqlite3.connect(target, timeout=30, uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def _now(now: dt.datetime | None) -> dt.datetime:
    current = now or analysis_contract.utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=dt.timezone.utc)
    return current.astimezone(dt.timezone.utc)


def _age_seconds(now_dt: dt.datetime, value: Any) -> int | None:
    parsed = analysis_contract.parse_utc(str(value or ""))
    if parsed is None:
        return None
    return max(0, int(round((now_dt - parsed).total_seconds())))


def _validate_namespace(namespace: str | None) -> str | None:
    if namespace is None or str(namespace).strip() == "":
        return None
    return analysis_contract.validate_namespace(namespace)


def _require_tables(conn: sqlite3.Connection) -> None:
    tables = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if "article_outbox" not in tables or "articles" not in tables:
        raise ValueError("数据库缺少 article_outbox 或 articles 表")


def _ns_clause(alias: str, namespace: str | None) -> tuple[str, tuple[Any, ...]]:
    if namespace is None:
        return "", ()
    return f" AND {alias}.namespace = ?", (namespace,)


def reconcile_summary(
    db_path: str,
    *,
    namespace: str | None = None,
    now: dt.datetime | None = None,
    max_gap_ranges: int = MAX_GAP_RANGES,
) -> dict[str, Any]:
    """Read-only summary of outbox state, seq gaps, duplicates and orphans."""
    ns = _validate_namespace(namespace)
    now_dt = _now(now)
    now_s = analysis_contract.format_utc(now_dt)
    conn = _connect_ro(db_path)
    try:
        conn.execute("BEGIN")
        _require_tables(conn)
        where, params = _ns_clause("o", ns)
        counts: dict[str, int] = {status: 0 for status in KNOWN_STATUSES}
        for row in conn.execute(
            "SELECT o.status AS status, COUNT(*) AS n FROM article_outbox o "
            f"WHERE 1 = 1{where} GROUP BY o.status",
            params,
        ):
            counts[str(row["status"])] = int(row["n"])
        dead_by_kind: dict[str, int] = {}
        dead_by_code: dict[str, int] = {}
        for row in conn.execute(
            "SELECT COALESCE(o.last_error_kind, 'unknown') AS kind, COUNT(*) AS n "
            "FROM article_outbox o WHERE o.status = 'dead'" + where + " GROUP BY kind",
            params,
        ):
            dead_by_kind[str(row["kind"])] = int(row["n"])
        for row in conn.execute(
            "SELECT COALESCE(o.last_error_code, 'unknown') AS code, COUNT(*) AS n "
            "FROM article_outbox o WHERE o.status = 'dead'" + where + " GROUP BY code",
            params,
        ):
            dead_by_code[str(row["code"])] = int(row["n"])
        oldest_pending = conn.execute(
            "SELECT o.seq AS seq, o.created_at AS created_at FROM article_outbox o "
            "WHERE o.status = 'pending'"
            + (" AND o.namespace = ?" if ns is not None else "")
            + " ORDER BY o.created_at ASC, o.seq ASC LIMIT 1",
            params,
        ).fetchone()
        oldest_inflight = conn.execute(
            "SELECT o.created_at AS created_at, o.first_attempt_at AS first_attempt_at, "
            "o.updated_at AS updated_at FROM article_outbox o WHERE o.status = 'inflight'"
            + (" AND o.namespace = ?" if ns is not None else "")
            + " ORDER BY COALESCE(o.first_attempt_at, o.updated_at, o.created_at) ASC LIMIT 1",
            params,
        ).fetchone()
        inflight_oldest_value = None
        if oldest_inflight is not None:
            inflight_oldest_value = (
                oldest_inflight["first_attempt_at"]
                or oldest_inflight["updated_at"]
                or oldest_inflight["created_at"]
            )
        due_pending = int(conn.execute(
            "SELECT COUNT(*) AS n FROM article_outbox o WHERE o.status = 'pending'"
            + where
            + " AND (o.next_attempt_at IS NULL OR o.next_attempt_at = '' "
            "OR o.next_attempt_at <= ?)",
            (*params, now_s),
        ).fetchone()["n"])
        expired_inflight = int(conn.execute(
            "SELECT COUNT(*) AS n FROM article_outbox o WHERE o.status = 'inflight'"
            + where
            + " AND (o.lease_until IS NULL OR o.lease_until = '' OR o.lease_until < ?)",
            (*params, now_s),
        ).fetchone()["n"])
        seq_row = conn.execute(
            "SELECT MIN(o.seq) AS min_seq, MAX(o.seq) AS max_seq, COUNT(*) AS n "
            "FROM article_outbox o WHERE 1 = 1" + where,
            params,
        ).fetchone()
        seq_min = int(seq_row["min_seq"]) if seq_row is not None and seq_row["min_seq"] is not None else None
        seq_max = int(seq_row["max_seq"]) if seq_row is not None and seq_row["max_seq"] is not None else None
        seq_count = int(seq_row["n"]) if seq_row is not None and seq_row["n"] is not None else 0
        # seq is a table-wide AUTOINCREMENT primary key shared by every
        # namespace, not a per-namespace sequence. Detect gaps over the full
        # table first; filtering by namespace before LAG would falsely report
        # another namespace's existing seq as missing. For a namespace-scoped
        # summary, keep only real (globally missing) gaps intersecting its own
        # [min, max] span, so normal jumps over other namespaces are not gaps.
        global_gap_rows = conn.execute(
            "SELECT prev_seq + 1 AS gap_from, seq - 1 AS gap_to, seq - prev_seq - 1 AS gap_size "
            "FROM (SELECT seq, LAG(seq) OVER (ORDER BY seq) AS prev_seq FROM article_outbox) "
            "WHERE prev_seq IS NOT NULL AND seq > prev_seq + 1 ORDER BY seq"
        ).fetchall()
        scoped_gaps: list[dict[str, int]] = []
        for row in global_gap_rows:
            gap_from = int(row["gap_from"])
            gap_to = int(row["gap_to"])
            if ns is not None:
                if seq_min is None or seq_max is None:
                    continue
                gap_from = max(gap_from, seq_min)
                gap_to = min(gap_to, seq_max)
                if gap_from > gap_to:
                    continue
            scoped_gaps.append(
                {"from": gap_from, "to": gap_to, "size": gap_to - gap_from + 1}
            )
        gap_count = sum(int(gap["size"]) for gap in scoped_gaps)
        ranges = scoped_gaps[: max(0, int(max_gap_ranges))]
        active_dupes = conn.execute(
            "SELECT COUNT(*) AS groups_count, COALESCE(SUM(n - 1), 0) AS extra_rows FROM ("
            "SELECT COUNT(*) AS n FROM article_outbox o WHERE o.status IN ('pending', 'inflight')"
            + where
            + " GROUP BY o.namespace, o.article_id, o.content_hash, o.hash_version HAVING COUNT(*) > 1)",
            params,
        ).fetchone()
        multi_active = int(conn.execute(
            "SELECT COUNT(*) AS n FROM ("
            "SELECT o.namespace AS namespace, o.article_id AS article_id FROM article_outbox o "
            "WHERE o.status IN ('pending', 'inflight')" + where
            + " GROUP BY o.namespace, o.article_id HAVING COUNT(*) > 1)",
            params,
        ).fetchone()["n"])
        event_id_dupes = int(conn.execute(
            "SELECT COUNT(*) AS n FROM ("
            "SELECT o.event_id AS event_id FROM article_outbox o GROUP BY o.event_id HAVING COUNT(*) > 1)",
        ).fetchone()["n"])
        orphan_rows = int(conn.execute(
            "SELECT COUNT(*) AS n FROM article_outbox o LEFT JOIN articles a "
            "ON a.article_id = o.article_id WHERE a.article_id IS NULL"
            + where,
            params,
        ).fetchone()["n"])
        not_ok_rows = int(conn.execute(
            "SELECT COUNT(*) AS n FROM article_outbox o JOIN articles a "
            "ON a.article_id = o.article_id WHERE o.status IN ('pending', 'inflight') "
            "AND a.status <> 'ok'" + where,
            params,
        ).fetchone()["n"])
        not_ok_status: dict[str, int] = {}
        for row in conn.execute(
            "SELECT a.status AS status, COUNT(*) AS n FROM article_outbox o JOIN articles a "
            "ON a.article_id = o.article_id WHERE o.status IN ('pending', 'inflight') "
            "AND a.status <> 'ok'" + where + " GROUP BY a.status",
            params,
        ):
            not_ok_status[str(row["status"])] = int(row["n"])
        ok_without_outbox = int(conn.execute(
            "SELECT COUNT(*) AS n FROM articles a WHERE a.status = 'ok' AND NOT EXISTS ("
            "SELECT 1 FROM article_outbox o WHERE o.article_id = a.article_id"
            + where + ")",
            params,
        ).fetchone()["n"])
        conn.commit()
    finally:
        conn.close()
    gap_types = {
        "orphan_article_id": orphan_rows,
        "active_article_not_ok": not_ok_rows,
        "outbox_active_duplicate": int(active_dupes["extra_rows"]) if active_dupes is not None else 0,
        "outbox_multi_active_version": multi_active,
        "seq_gap": gap_count,
        "ok_article_without_outbox": ok_without_outbox,
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "read_only": True,
        "dry_run": True,
        "writes_performed": False,
        "read_only_mode": "sqlite_mode_ro_query_only",
        "warnings": ["sqlite_may_create_or_update_shm_sidecar"],
        "namespace": ns or "all",
        "generated_at": now_s,
        "status_counts": counts,
        "total_outbox_rows": sum(counts.values()),
        "dead_by_kind": dead_by_kind,
        "dead_by_code": dead_by_code,
        "oldest_pending_age_seconds": _age_seconds(
            now_dt, oldest_pending["created_at"] if oldest_pending is not None else None
        ),
        "oldest_pending_seq": int(oldest_pending["seq"]) if oldest_pending is not None else None,
        "oldest_inflight_age_seconds": _age_seconds(now_dt, inflight_oldest_value),
        "pending_due_count": due_pending,
        "inflight_expired_count": expired_inflight,
        "seq": {
            "min": seq_min,
            "max": seq_max,
            "count": seq_count,
            "gap_count": gap_count,
            "gaps": ranges,
            "gaps_truncated": len(scoped_gaps) > len(ranges),
        },
        "duplicates": {
            "active_version_groups": int(active_dupes["groups_count"]) if active_dupes is not None else 0,
            "active_version_extra_rows": int(active_dupes["extra_rows"]) if active_dupes is not None else 0,
            "multi_active_article_ids": multi_active,
            "event_id_duplicate_groups": event_id_dupes,
        },
        "orphans": {
            "orphan_article_id_rows": orphan_rows,
            "active_article_not_ok_rows": not_ok_rows,
            "active_article_status_counts": not_ok_status,
            "ok_articles_without_outbox": ok_without_outbox,
        },
        "gap_types": gap_types,
    }


def _dedupe_ids(values: Sequence[str] | None) -> list[str]:
    seen: set[str] = set()
    ids: list[str] = []
    for raw in values or []:
        text = str(raw or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        ids.append(text)
    return ids


def _evaluate_plan_row(
    conn: sqlite3.Connection, row: sqlite3.Row, now_s: str
) -> tuple[str | None, dict[str, Any]]:
    event_id = str(row["event_id"])
    article_id = str(row["article_id"] or "")
    base = {
        "event_id": event_id,
        "seq": int(row["seq"]),
        "article_id": article_id,
        "current_status": str(row["status"]),
    }
    if not article_id:
        return None, {**base, "reason": "invalid_article_id"}
    article = conn.execute(
        "SELECT status FROM articles WHERE article_id = ? LIMIT 1", (article_id,)
    ).fetchone()
    if article is None:
        return None, {**base, "reason": "orphan_article_id"}
    if str(article["status"]) != "ok":
        return None, {**base, "reason": "article_not_ok"}
    status = str(row["status"])
    if status == "dead":
        entry = {
            **base,
            "action": "requeue_dead",
            "gap_type": "dead_event",
            "requires_snapshot_match": True,
        }
        return "operation", entry
    if status == "inflight":
        lease_until = str(row["lease_until"] or "")
        if not lease_until or lease_until < now_s:
            return "operation", {
                **base,
                "action": "reap_expired_inflight",
                "gap_type": "expired_lease",
            }
        return None, {**base, "reason": "lease_active"}
    if status == "pending":
        next_attempt = str(row["next_attempt_at"] or "")
        reason = "pending_backoff" if next_attempt and next_attempt > now_s else "pending_due"
        return None, {**base, "reason": reason}
    if status in ("delivered", "superseded"):
        return None, {**base, "reason": "already_terminal"}
    return None, {**base, "reason": "unknown_status"}


def plan_repairs(
    db_path: str,
    *,
    event_ids: Sequence[str] | None = None,
    article_ids: Sequence[str] | None = None,
    limit: int | None = None,
    namespace: str | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Build a read-only, dry-run repair plan for explicitly supplied ids."""
    if limit is None:
        raise ValueError("必须显式提供 limit")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit 必须在 1-{MAX_LIMIT} 之间")
    if not event_ids and not article_ids:
        raise ValueError("必须显式提供 event_id 或 article_id，禁止自动全库修复")
    ns = _validate_namespace(namespace)
    now_s = analysis_contract.format_utc(_now(now))
    all_event_ids = _dedupe_ids(event_ids)
    all_article_ids = _dedupe_ids(article_ids)
    ev_ids = all_event_ids[:limit]
    art_ids = all_article_ids[:limit]
    truncated = len(all_event_ids) > len(ev_ids) or len(all_article_ids) > len(art_ids)
    conn = _connect_ro(db_path)
    operations: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for event_id in all_event_ids[len(ev_ids):]:
        skipped.append({"event_id": event_id, "reason": "limit_reached"})
    for article_id in all_article_ids[len(art_ids):]:
        skipped.append({"article_id": article_id, "reason": "limit_reached"})
    try:
        conn.execute("BEGIN")
        _require_tables(conn)
        rows: list[sqlite3.Row] = []
        seen_seqs: set[int] = set()
        where, params = _ns_clause("o", ns)
        if ev_ids:
            placeholders = ",".join("?" for _ in ev_ids)
            found = conn.execute(
                "SELECT o.seq, o.event_id, o.article_id, o.status, o.lease_until, "
                "o.next_attempt_at, o.last_error_kind FROM article_outbox o "
                f"WHERE o.event_id IN ({placeholders}){where} ORDER BY o.seq",
                (*ev_ids, *params),
            ).fetchall()
            by_id = {str(r["event_id"]): r for r in found}
            for event_id in ev_ids:
                row = by_id.get(event_id)
                if row is None:
                    skipped.append({"event_id": event_id, "reason": "not_found"})
                    continue
                seq = int(row["seq"])
                if seq in seen_seqs:
                    continue
                seen_seqs.add(seq)
                rows.append(row)
        if art_ids:
            if len(rows) >= limit:
                for article_id in art_ids:
                    skipped.append({"article_id": article_id, "reason": "limit_reached"})
                truncated = True
            else:
                placeholders = ",".join("?" for _ in art_ids)
                found = conn.execute(
                    "SELECT o.seq, o.event_id, o.article_id, o.status, o.lease_until, "
                    "o.next_attempt_at, o.last_error_kind FROM article_outbox o "
                    f"WHERE o.article_id IN ({placeholders}){where} ORDER BY o.seq",
                    (*art_ids, *params),
                ).fetchall()
                found_by_article: dict[str, list[sqlite3.Row]] = {}
                for row in found:
                    found_by_article.setdefault(str(row["article_id"]), []).append(row)
                for article_id in art_ids:
                    matched = found_by_article.get(article_id, [])
                    if not matched:
                        skipped.append(
                            {"article_id": article_id, "reason": "article_has_no_outbox_event"}
                        )
                        continue
                    for row in matched:
                        seq = int(row["seq"])
                        if seq in seen_seqs:
                            continue
                        if len(rows) >= limit:
                            skipped.append(
                                {
                                    "event_id": str(row["event_id"]),
                                    "article_id": article_id,
                                    "reason": "limit_reached",
                                }
                            )
                            truncated = True
                            continue
                        seen_seqs.add(seq)
                        rows.append(row)
        scanned = 0
        for row in rows[:limit]:
            scanned += 1
            kind, entry = _evaluate_plan_row(conn, row, now_s)
            if kind == "operation":
                operations.append(entry)
            else:
                skipped.append(entry)
        conn.commit()
    finally:
        conn.close()
    by_action: dict[str, int] = {}
    for entry in operations:
        action = str(entry["action"])
        by_action[action] = by_action.get(action, 0) + 1
    by_skip_reason: dict[str, int] = {}
    for entry in skipped:
        reason = str(entry["reason"])
        by_skip_reason[reason] = by_skip_reason.get(reason, 0) + 1
    return {
        "schema_version": FIX_PLAN_SCHEMA_VERSION,
        "read_only": True,
        "dry_run": True,
        "writes_performed": False,
        "read_only_mode": "sqlite_mode_ro_query_only",
        "warnings": ["sqlite_may_create_or_update_shm_sidecar"],
        "namespace": ns or "all",
        "generated_at": now_s,
        "requested": {
            "event_ids_count": len(all_event_ids),
            "article_ids_count": len(all_article_ids),
            "limit": limit,
            "truncated": truncated,
        },
        "scanned": scanned,
        "operations": operations,
        "skipped": skipped,
        "summary": {
            "planned": len(operations),
            "skipped": len(skipped),
            "by_action": by_action,
            "by_skip_reason": by_skip_reason,
        },
    }


def format_summary_text(payload: dict[str, Any]) -> str:
    if "operations" in payload:
        lines = [
            f"outbox reconcile fix-plan dry_run={payload.get('dry_run')} "
            f"read_only={payload.get('read_only')} scanned={payload.get('scanned')} "
            f"planned={payload['summary']['planned']} skipped={payload['summary']['skipped']}",
        ]
        for entry in payload.get("operations", []):
            lines.append(
                f"  op seq={entry['seq']} event_id={entry['event_id']} "
                f"article_id={entry['article_id']} action={entry['action']}"
            )
        for entry in payload.get("skipped", []):
            ident = entry.get("event_id") or entry.get("article_id") or entry.get("seq")
            lines.append(f"  skip id={ident} reason={entry.get('reason')}")
        return "\n".join(lines)
    lines = [
        f"outbox reconcile read_only={payload.get('read_only')} "
        f"namespace={payload.get('namespace')}",
        "status_counts=" + json.dumps(payload.get("status_counts", {}), sort_keys=True),
        "gap_types=" + json.dumps(payload.get("gap_types", {}), sort_keys=True),
        f"oldest_pending_age_seconds={payload.get('oldest_pending_age_seconds')} "
        f"pending_due_count={payload.get('pending_due_count')} "
        f"inflight_expired_count={payload.get('inflight_expired_count')}",
        "seq=" + json.dumps(payload.get("seq", {}), sort_keys=True),
        "duplicates=" + json.dumps(payload.get("duplicates", {}), sort_keys=True),
    ]
    return "\n".join(lines)


def add_cli_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", default="news.db", help="SQLite 数据库路径（只读打开）")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--namespace", default=None, help="仅统计指定 namespace")
    parser.add_argument("--fix-plan", action="store_true", help="生成 dry-run 修复计划")
    parser.add_argument("--event-id", action="append", default=[], help="显式 event_id（可重复）")
    parser.add_argument("--article-id", action="append", default=[], help="显式 article_id（可重复）")
    parser.add_argument("--limit", type=int, default=None, help="修复计划上限（1-1000，必填）")


def run_namespace(args: argparse.Namespace) -> int:
    db_path = str(getattr(args, "db", "") or "")
    if not db_path or not Path(db_path).is_file():
        print("reconcile-outbox 错误: 数据库文件不存在", file=sys.stderr)
        return 2
    try:
        if bool(getattr(args, "fix_plan", False)):
            event_ids = list(getattr(args, "event_id", None) or [])
            article_ids = list(getattr(args, "article_id", None) or [])
            if not event_ids and not article_ids:
                print(
                    "reconcile-outbox 参数错误: --fix-plan 需要显式 --event-id 或 --article-id",
                    file=sys.stderr,
                )
                return 2
            if getattr(args, "limit", None) is None:
                print(
                    "reconcile-outbox 参数错误: --fix-plan 需要显式 --limit（1-1000）",
                    file=sys.stderr,
                )
                return 2
            payload: dict[str, Any] = plan_repairs(
                db_path,
                event_ids=event_ids or None,
                article_ids=article_ids or None,
                limit=getattr(args, "limit", None),
                namespace=getattr(args, "namespace", None),
            )
        else:
            payload = reconcile_summary(
                db_path,
                namespace=getattr(args, "namespace", None),
            )
    except (ValueError, sqlite3.Error) as exc:
        print(f"reconcile-outbox 失败: {exc}", file=sys.stderr)
        return 2
    if bool(getattr(args, "json", False)):
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    else:
        print(format_summary_text(payload))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="reconcile-outbox",
        description="只读 SQLite outbox 对账与 dry-run 修复计划（不输出 URL/标题/正文/密钥）",
    )
    add_cli_arguments(parser)
    args = parser.parse_args(list(argv) if argv is not None else None)
    return run_namespace(args)


if __name__ == "__main__":
    raise SystemExit(main())
