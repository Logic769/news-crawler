"""清理历史库里的重复内容与错误页行（v11 内容指纹去重）。

抓取侧已对新入库的文章做内容指纹去重并把 HTTP 200 错误页记为 no_content，
本脚本把同样的规则应用到升级前已入库的历史行（可重复运行、幂等）：

1. 补齐缺失的 content_hash（迁移早退后新增/手工插入的行可能没有指纹）；
2. status=ok 且正文是错误页（如 "404 Not Found openresty"）的行改为 no_content，
   清空正文相关列，留待下次抓取重试；
3. 同一 source 下 content_hash 相同的 ok 行只保留 rowid 最小的一条，其余改为
   duplicate（正文保留，error 记录规范行 URL）。

默认只读统计不写入（以只读方式打开数据库，不做迁移、不改任何字节），
加 --apply 才迁移并落库。

宿主机：
    python -X utf8 dedupe_articles.py --db data/news.db
    python -X utf8 dedupe_articles.py --db data/news.db --apply

容器内：
    docker compose run --rm --entrypoint python crawler -X utf8 dedupe_articles.py --db /app/data/news.db --apply
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import news_crawler
from news_crawler import DEFAULT_DB_FILE, ERROR_PAGE_MESSAGE, content_hash_for, init_db
from url_extract import content_is_error_page


def _rows(conn: sqlite3.Connection, source: str) -> list[tuple[int, str, str, str, str, str]]:
    """按 rowid 顺序读取 status='ok' 的行：(rowid, source, url, title, list_title, content)。

    只处理 ok 行：old/error/no_content/duplicate/unknown_date 都不是「成功且
    应出现在默认列表里」的记录，改它们的状态会打乱重试与过期语义。
    """
    sql = (
        "SELECT rowid, source, url, title, list_title, content FROM articles "
        "WHERE status = 'ok'"
    )
    params: list[object] = []
    if source:
        sql += " AND source = ?"
        params.append(source)
    sql += " ORDER BY rowid"
    return [
        (
            int(rowid),
            str(row_source),
            str(url),
            str(title or ""),
            str(list_title or ""),
            str(content or ""),
        )
        for rowid, row_source, url, title, list_title, content in conn.execute(sql, params).fetchall()
    ]


def _plan(
    rows: list[tuple[int, str, str, str, str, str]],
) -> tuple[list[tuple[str, str]], list[tuple[str, str, str, str]]]:
    """计算要处理的行：返回 (错误页行 [(source, url)], 重复行 [(source, url, hash, 规范 URL)])。"""
    error_rows: list[tuple[str, str]] = []
    error_keys: set[tuple[str, str]] = set()
    seen: dict[tuple[str, str], str] = {}
    duplicates: list[tuple[str, str, str, str]] = []
    for _rowid, row_source, url, title, list_title, content in rows:
        if content_is_error_page(title, content):
            error_rows.append((row_source, url))
            error_keys.add((row_source, url))
            continue
        digest = content_hash_for(title or list_title, content)
        if not digest:
            continue
        key = (row_source, digest)
        canonical = seen.get(key)
        if canonical is None:
            seen[key] = url
        else:
            duplicates.append((row_source, url, digest, canonical))
    # 错误页行要改成 no_content，不能同时被重复判定覆盖成 duplicate。
    duplicates = [item for item in duplicates if (item[0], item[1]) not in error_keys]
    return error_rows, duplicates


def apply_dedupe(
    conn: sqlite3.Connection, *, source: str = "", dry_run: bool = True
) -> dict[str, int]:
    """统计并（非 dry-run 时）落库。dry-run 要求连接可读，不会执行任何写语句。

    非 dry-run 时先取 BEGIN IMMEDIATE 写锁再读取计划，读取、判定与全部更新
    处于同一事务：否则预览之后并发写入者（crawler/API）可能已把错误页刷新成
    正常正文，旧计划会清空新正文并改回 no_content。
    """
    if dry_run:
        rows = _rows(conn, source)
        error_rows, duplicates = _plan(rows)
        return {"error_pages": len(error_rows), "duplicates": len(duplicates)}
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        rows = _rows(conn, source)
        error_rows, duplicates = _plan(rows)
        stats = {"error_pages": len(error_rows), "duplicates": len(duplicates)}
        stamp = news_crawler.now_iso()
        # 1. 补齐缺失的 content_hash（与迁移里的回填口径一致；无法生成指纹的
        #    行写空串标记已计算）。
        backfill = [
            (content_hash_for(title or list_title, content), rowid)
            for rowid, _row_source, _url, title, list_title, content in rows
            if content
        ]
        if backfill:
            conn.executemany(
                "UPDATE articles SET content_hash = ? WHERE rowid = ?", backfill
            )
        # 2. 错误页行改为 no_content 并清空正文相关列。
        if error_rows:
            conn.executemany(
                "UPDATE articles SET status = 'no_content', error = ?, content = '', "
                "content_length = 0, content_hash = NULL, raw_content = '', "
                "body_html = '', updated_at = ? WHERE source = ? AND url = ?",
                [(ERROR_PAGE_MESSAGE, stamp, row_source, url) for row_source, url in error_rows],
            )
        # 3. 重复行改为 duplicate（正文保留，便于规范行失效后重新抓取升级）。
        if duplicates:
            conn.executemany(
                "UPDATE articles SET status = 'duplicate', error = ?, updated_at = ? "
                "WHERE source = ? AND url = ?",
                [
                    (f"内容与 {canonical} 重复", stamp, row_source, url)
                    for row_source, url, _digest, canonical in duplicates
                ],
            )
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    return stats


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    # 先编码为 file URI 再追加 ?mode=ro：文件名里的 #、? 不编码会被当成 URI
    # 片段/查询分隔符，截断路径甚至丢掉 mode=ro。
    target = db_path.resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(target, uri=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="清理历史库里的重复内容与错误页行")
    parser.add_argument("--db", default=DEFAULT_DB_FILE)
    parser.add_argument("--source", default="", help="只处理指定站点")
    parser.add_argument("--apply", action="store_true", help="迁移并写入数据库（默认只读统计）")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    db_path = Path(args.db)
    if not db_path.is_file():
        print(f"找不到数据库：{db_path}")
        return 2
    if args.apply:
        conn = init_db(str(db_path))
    else:
        conn = _open_readonly(db_path)
    try:
        stats = apply_dedupe(conn, source=args.source, dry_run=not args.apply)
    finally:
        conn.close()
    mode = "已写入" if args.apply else "dry-run（只读，未写入）"
    print(
        f"{mode}：错误页行 {stats['error_pages']} 条改为 no_content，"
        f"重复行 {stats['duplicates']} 条改为 duplicate。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
