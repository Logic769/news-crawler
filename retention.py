"""Explicit retention maintenance for crawler-owned historical data.

This module is intentionally standalone and is never called by the crawler,
scheduler, or API at runtime. Operators run it manually. The default mode is a
read-only dry-run; deletions happen only with an explicit `--apply`.

Covered stores:
- crawl_runs + crawl_run_sources (terminal runs older than N days);
- article_outbox (delivered/superseded older than N days; dead older than N
  days only when explicitly enabled -- both default to disabled because the
  table is also the replay/cursor source and must be aligned with the insight
  consumer watermark/idempotency window before deletion);
- archive_trash/{YYYYMMDD}/ folders older than N days (files already removed
  from the live archive index by article_archive.prune_expired_archives).

Safety gates:
- dry-run opens the database with SQLite URI mode=ro and never modifies rows;
  for a WAL database SQLite may still create/use -shm and an empty -wal sidecar
  for shared-memory locking, so the database directory must be writable (do not
  use immutable=1 on a database that may have concurrent writers).
- --apply is rejected unless --yes is also given, and a consistent SQLite backup
  (SQLite backup API + quick_check) is created before any database or archive
  deletion. The backup contains the full database and must be protected and
  cleaned up according to operational retention policy.
- --backup-to may not point at the main DB, its -wal/-shm/-journal sidecars,
  or anywhere inside archive_trash; the backup is re-verified before and after
  deletion, and failures report the created backup path (when one exists).
- Production order: dry-run -> review plan -> backup/authorization -> apply.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

import analysis_contract
import article_archive

DEFAULT_CRAWL_RUNS_DAYS = 180
DEFAULT_ARCHIVE_TRASH_DAYS = 90
DEFAULT_OUTBOX_DELIVERED_DAYS = 0
DEFAULT_OUTBOX_DEAD_DAYS = 0
DB_BUSY_TIMEOUT_MS = 30000
_TERMINAL_RUN_STATUSES = ("succeeded", "failed", "partial", "skipped", "aborted")


class MaintenanceError(RuntimeError):
    """Retention failure that may carry the path of an already-created backup."""

    def __init__(self, message: str, *, backup: str | None = None) -> None:
        super().__init__(message)
        self.backup = backup


def _connect(db_path: str, *, read_only: bool) -> sqlite3.Connection:
    if read_only:
        posix_path = Path(db_path).as_posix()
        target = f"file:{quote(posix_path, safe='/:')}?mode=ro"
        conn = sqlite3.connect(target, timeout=DB_BUSY_TIMEOUT_MS / 1000, uri=True)
    else:
        conn = sqlite3.connect(str(db_path), timeout=DB_BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={DB_BUSY_TIMEOUT_MS}")
    return conn


def _utc_now(now: dt.datetime | None) -> dt.datetime:
    current = now or analysis_contract.utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=dt.timezone.utc)
    return current.astimezone(dt.timezone.utc)


def _cutoff_iso(days: int, now: dt.datetime | None) -> str | None:
    if int(days) <= 0:
        return None
    cutoff = _utc_now(now) - dt.timedelta(days=int(days))
    return analysis_contract.format_utc(cutoff)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1",
        (name,),
    ).fetchone()
    return row is not None


def _default_backup_path(db_path: Path, now: dt.datetime | None) -> Path:
    stamp = _utc_now(now).strftime("%Y%m%dT%H%M%S%fZ")
    return db_path.with_name(f"{db_path.name}.retention-{stamp}.bak")


def _path_key(value: Path) -> str:
    return os.path.normcase(str(value.resolve()))


def _create_backup(
    db_path: Path, backup_to: str | Path | None, now: dt.datetime | None
) -> str:
    target = Path(backup_to) if backup_to else _default_backup_path(db_path, now)
    target = target.expanduser()
    target_key = _path_key(target)
    if target_key == _path_key(db_path):
        raise ValueError("备份路径不能与数据库文件相同")
    sidecar_keys = {
        _path_key(Path(str(db_path) + suffix))
        for suffix in ("-wal", "-shm", "-journal")
    }
    if target_key in sidecar_keys:
        raise ValueError("备份路径不能与数据库侧车文件（-wal/-shm/-journal）相同")
    trash_root = article_archive.trash_root_for_db(db_path)
    trash_key = _path_key(trash_root)
    if target_key == trash_key or target_key.startswith(trash_key + os.sep):
        raise ValueError("备份路径不能位于 archive_trash 目录内")
    if target.exists():
        raise FileExistsError("备份文件已存在，拒绝覆盖")
    target.parent.mkdir(parents=True, exist_ok=True)
    source = _connect(str(db_path), read_only=False)
    destination = sqlite3.connect(str(target))
    try:
        source.backup(destination)
        check = destination.execute("PRAGMA quick_check").fetchone()
        if not check or str(check[0]).lower() != "ok":
            raise RuntimeError("SQLite 备份校验失败")
    except Exception:
        destination.close()
        source.close()
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    else:
        destination.close()
        source.close()
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return str(target)


def _verify_backup(backup_path: str | Path) -> bool:
    target = Path(backup_path)
    if not target.is_file():
        return False
    try:
        if target.stat().st_size <= 0:
            return False
        conn = _connect(str(target), read_only=True)
    except (OSError, sqlite3.Error):
        return False
    try:
        row = conn.execute("PRAGMA quick_check").fetchone()
        return bool(row and str(row[0]).lower() == "ok")
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def prune_crawl_runs(
    conn: sqlite3.Connection,
    *,
    retention_days: int = DEFAULT_CRAWL_RUNS_DAYS,
    now: dt.datetime | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    """Delete terminal crawl_runs (and their sources) older than retention_days."""
    cutoff = _cutoff_iso(retention_days, now)
    result: dict[str, Any] = {
        "retention_days": int(retention_days),
        "cutoff": cutoff,
        "runs": 0,
        "run_sources": 0,
        "applied": bool(apply and cutoff is not None),
    }
    if cutoff is None or not _table_exists(conn, "crawl_runs"):
        return result
    placeholders = ",".join("?" for _ in _TERMINAL_RUN_STATUSES)
    where = f"started_at < ? AND status IN ({placeholders})"
    params: tuple[Any, ...] = (cutoff, *_TERMINAL_RUN_STATUSES)
    result["runs"] = int(
        conn.execute(f"SELECT COUNT(*) FROM crawl_runs WHERE {where}", params).fetchone()[0]
    )
    if _table_exists(conn, "crawl_run_sources"):
        result["run_sources"] = int(
            conn.execute(
                "SELECT COUNT(*) FROM crawl_run_sources WHERE run_id IN "
                f"(SELECT run_id FROM crawl_runs WHERE {where})",
                params,
            ).fetchone()[0]
        )
    if apply and result["runs"]:
        try:
            conn.execute("BEGIN IMMEDIATE")
            if _table_exists(conn, "crawl_run_sources"):
                conn.execute(
                    "DELETE FROM crawl_run_sources WHERE run_id IN "
                    f"(SELECT run_id FROM crawl_runs WHERE {where})",
                    params,
                )
            conn.execute(f"DELETE FROM crawl_runs WHERE {where}", params)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return result


def prune_outbox(
    conn: sqlite3.Connection,
    *,
    delivered_days: int = DEFAULT_OUTBOX_DELIVERED_DAYS,
    dead_days: int = DEFAULT_OUTBOX_DEAD_DAYS,
    now: dt.datetime | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    """Delete aged outbox pointer rows; never touches pending/inflight rows.

    delivered_days/dead_days default to 0 (disabled). Only delivered/superseded
    rows are eligible for the delivered window; dead rows need dead_days > 0.
    """
    delivered_cutoff = _cutoff_iso(delivered_days, now)
    dead_cutoff = _cutoff_iso(dead_days, now)
    result: dict[str, Any] = {
        "delivered_days": int(delivered_days),
        "dead_days": int(dead_days),
        "delivered_cutoff": delivered_cutoff,
        "dead_cutoff": dead_cutoff,
        "delivered_superseded": 0,
        "dead": 0,
        "applied": bool(apply and (delivered_cutoff or dead_cutoff)),
    }
    if not _table_exists(conn, "article_outbox"):
        return result
    delivered_where = (
        "status IN ('delivered', 'superseded') "
        "AND COALESCE(delivered_at, updated_at, created_at) < ?"
    )
    dead_where = (
        "status = 'dead' AND COALESCE(dead_at, updated_at, created_at) < ?"
    )
    if delivered_cutoff is not None:
        result["delivered_superseded"] = int(
            conn.execute(
                f"SELECT COUNT(*) FROM article_outbox WHERE {delivered_where}",
                (delivered_cutoff,),
            ).fetchone()[0]
        )
    if dead_cutoff is not None:
        result["dead"] = int(
            conn.execute(
                f"SELECT COUNT(*) FROM article_outbox WHERE {dead_where}",
                (dead_cutoff,),
            ).fetchone()[0]
        )
    if apply and (result["delivered_superseded"] or result["dead"]):
        try:
            conn.execute("BEGIN IMMEDIATE")
            if delivered_cutoff is not None and result["delivered_superseded"]:
                conn.execute(
                    f"DELETE FROM article_outbox WHERE {delivered_where}",
                    (delivered_cutoff,),
                )
            if dead_cutoff is not None and result["dead"]:
                conn.execute(
                    f"DELETE FROM article_outbox WHERE {dead_where}",
                    (dead_cutoff,),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return result


def prune_archive_trash(
    db_path: str | Path,
    *,
    retention_days: int = DEFAULT_ARCHIVE_TRASH_DAYS,
    now: dt.datetime | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    """Delete dated archive_trash folders older than retention_days (UTC date)."""
    result: dict[str, Any] = {
        "retention_days": int(retention_days),
        "folders": 0,
        "files": 0,
        "bytes": 0,
        "failed": 0,
        "applied": bool(apply and int(retention_days) > 0),
    }
    if int(retention_days) <= 0:
        return result
    root = article_archive.trash_root_for_db(db_path).resolve()
    if not root.is_dir():
        return result
    cutoff_date = (_utc_now(now) - dt.timedelta(days=int(retention_days))).date()
    for child in sorted(root.iterdir()):
        if child.is_symlink() or not child.is_dir():
            continue
        try:
            folder_date = dt.datetime.strptime(child.name, "%Y%m%d").date()
        except ValueError:
            continue
        if folder_date >= cutoff_date:
            continue
        files = 0
        size = 0
        for base, _dirs, names in os.walk(child, followlinks=False):
            for name in names:
                entry = Path(base) / name
                if entry.is_symlink():
                    continue
                try:
                    size += entry.stat().st_size
                    files += 1
                except OSError:
                    pass
        if apply:
            target = child.resolve()
            if target == root or not target.is_relative_to(root):
                result["failed"] += 1
                continue
            try:
                shutil.rmtree(target)
            except OSError:
                result["failed"] += 1
                continue
        result["folders"] += 1
        result["files"] += files
        result["bytes"] += size
    return result


def run_maintenance(
    db_path: str | Path,
    *,
    apply: bool = False,
    confirm: bool = False,
    backup_to: str | Path | None = None,
    crawl_runs_days: int = DEFAULT_CRAWL_RUNS_DAYS,
    outbox_delivered_days: int = DEFAULT_OUTBOX_DELIVERED_DAYS,
    outbox_dead_days: int = DEFAULT_OUTBOX_DEAD_DAYS,
    archive_trash_days: int = DEFAULT_ARCHIVE_TRASH_DAYS,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Run all retention checks; read-only unless apply=True + confirm=True.

    With apply=True a SQLite backup is always created first. Backup failure
    aborts before any database row or archive_trash folder is removed.
    """
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"数据库不存在: {path}")
    if apply and not confirm:
        raise ValueError("--apply 需要显式确认（--yes / confirm=True），未执行任何修改")
    report: dict[str, Any] = {
        "db": str(path),
        "applied": bool(apply),
        "backup": None,
    }
    backup_path: str | None = None
    if apply:
        backup_path = _create_backup(path, backup_to, now)
        if not _verify_backup(backup_path):
            raise MaintenanceError("备份校验失败，已中止删除", backup=backup_path)
        report["backup"] = backup_path
    try:
        conn = _connect(str(path), read_only=not apply)
        try:
            report["crawl_runs"] = prune_crawl_runs(
                conn,
                retention_days=crawl_runs_days,
                now=now,
                apply=apply,
            )
            report["outbox"] = prune_outbox(
                conn,
                delivered_days=outbox_delivered_days,
                dead_days=outbox_dead_days,
                now=now,
                apply=apply,
            )
        finally:
            conn.close()
        report["archive_trash"] = prune_archive_trash(
            path,
            retention_days=archive_trash_days,
            now=now,
            apply=apply,
        )
        if apply and backup_path is not None and not _verify_backup(backup_path):
            raise MaintenanceError(
                "清理后复核发现备份不可用，请立即人工核对", backup=backup_path
            )
    except MaintenanceError:
        raise
    except Exception as exc:
        if apply and backup_path is not None:
            detail = analysis_contract.sanitize_log_text(
                f"{type(exc).__name__}: {exc}"
            )
            raise MaintenanceError(
                f"清理失败，已保留备份: {detail}", backup=backup_path
            ) from exc
        raise
    return report


def _parse_now(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "crawler 保留期维护（默认 dry-run；--apply 需同时 --yes，并在删除前"
            "自动创建 SQLite 备份）"
        ),
        epilog=(
            "生产顺序：dry-run -> 审核计划 -> 备份/取得授权 -> --apply --yes。"
            "WAL 库的 dry-run 可能创建/使用 -shm 与 0 字节 -wal 侧车文件，"
            "数据库行不会修改；请保证库目录可写，勿对并发写入库使用 immutable=1。"
        ),
    )
    parser.add_argument("--db", required=True, help="news.db 路径")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="实际执行删除；不加时只做只读 dry-run；必须同时给 --yes",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="确认已审核 dry-run 结果、已取得授权并知晓删除不可恢复",
    )
    parser.add_argument(
        "--backup-to",
        default=None,
        help=(
            "apply 前 SQLite 备份路径（默认 <db>.retention-<UTC时间>.bak；"
            "不能是主库、-wal/-shm/-journal 侧车或 archive_trash 内）"
        ),
    )
    parser.add_argument(
        "--crawl-runs-days",
        type=int,
        default=DEFAULT_CRAWL_RUNS_DAYS,
        help="终态 crawl_runs 及 crawl_run_sources 保留天数（0=跳过）",
    )
    parser.add_argument(
        "--outbox-delivered-days",
        type=int,
        default=DEFAULT_OUTBOX_DELIVERED_DAYS,
        help="delivered/superseded outbox 保留天数（0=跳过，默认关闭；需先对齐消费水位/insight 幂等窗口）",
    )
    parser.add_argument(
        "--outbox-dead-days",
        type=int,
        default=DEFAULT_OUTBOX_DEAD_DAYS,
        help="dead outbox 保留天数（0=跳过，默认关闭）",
    )
    parser.add_argument(
        "--archive-trash-days",
        type=int,
        default=DEFAULT_ARCHIVE_TRASH_DAYS,
        help="archive_trash/{YYYYMMDD} 保留天数（0=跳过）",
    )
    parser.add_argument("--now", default=None, help="固定当前时间（ISO8601，测试/演练用）")
    args = parser.parse_args(argv)
    try:
        report = run_maintenance(
            args.db,
            apply=args.apply,
            confirm=args.yes,
            backup_to=args.backup_to,
            crawl_runs_days=args.crawl_runs_days,
            outbox_delivered_days=args.outbox_delivered_days,
            outbox_dead_days=args.outbox_dead_days,
            archive_trash_days=args.archive_trash_days,
            now=_parse_now(args.now),
        )
    except MaintenanceError as exc:
        payload: dict[str, Any] = {
            "error": analysis_contract.sanitize_log_text(exc)
        }
        if exc.backup:
            payload["backup"] = exc.backup
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        return 2
    except (FileNotFoundError, OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        print(
            json.dumps(
                {"error": analysis_contract.sanitize_log_text(exc)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
