"""回填 articles.raw_content：重抓 v4 之前入库的文章，补齐保留段落换行的原始正文。

content 列保持 clean_text() 归一化后的单行文本不变，只写 raw_content，
因此对下游检索与展示零影响；重抓失败的行原样保留，可稍后重跑。

失败条目会写入失败清单（默认与 --db 同目录的 backfill_failed.txt，TSV：source / url / error），
下次可用 --skip-file 传入该清单跳过这些死链，避免它们反复占用 --limit 名额。清单每次覆盖写，
但会保留本次 --skip-file 读入的条目（标注「上次失败，本次跳过」），因此多次运行不会把死链洗掉。
容器内数据库在 /app/data，因此默认落盘到 /app/data/backfill_failed.txt（随 ./data 挂载保留）。

宿主机（数据库在 ./data/news.db）：
    python -X utf8 backfill_raw_content.py --db data/news.db --dry-run
    python -X utf8 backfill_raw_content.py --db data/news.db

容器内（数据库在 /app/data/news.db，必须显式传 --db）：
    docker compose run --rm --entrypoint python crawler -X utf8 backfill_raw_content.py --db /app/data/news.db
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

import analysis_contract
from gne import GeneralNewsExtractor
from news_crawler import (
    DEFAULT_DB_FILE,
    DEFAULT_SOURCES_FILE,
    SCHEMA_VERSION,
    init_db,
    load_config,
    resolve_config_path,
    sync_article_analysis_state,
    write_transaction,
)
from url_extract import close_thread_browser, extract_article

# 只有 ok / unknown_date 会写入 raw_content：old 分支刻意不写（见 process_entry），
# error 行本来就没有正文，回填它们只会浪费请求。
BACKFILL_STATUSES = ("ok", "unknown_date")

_UPDATE_SQL = (
    "UPDATE articles SET raw_content = ? "
    "WHERE source = ? AND url = ? AND (raw_content IS NULL OR raw_content = '')"
)

Failure = tuple[str, str, str]  # (source, url, error)


def find_candidates(
    conn: sqlite3.Connection,
    source: str,
    limit: int,
    skip: set[tuple[str, str]] | None = None,
) -> list[tuple[str, str]]:
    """列出 raw_content 为空、且本应写入 raw_content 的文章。

    skip 来自上一次运行的失败清单：死链的 raw_content 一直为空，
    不排除的话每次运行都会重新占用 --limit 名额。
    """
    placeholders = ", ".join("?" * len(BACKFILL_STATUSES))
    sql = (
        "SELECT source, url FROM articles "
        "WHERE (raw_content IS NULL OR raw_content = '') "
        f"AND status IN ({placeholders})"
    )
    params: list[object] = list(BACKFILL_STATUSES)
    if source:
        sql += " AND source = ?"
        params.append(source)
    # 空 publish_time（unknown_date 行）在 DESC 排序里永远排最后，较小的
    # --limit 每次都只取到有日期的行，unknown_date 反而永远轮不到。把无日期
    # 的候选提到最前面（它们本来就缺日期，先回填更合理），其余仍按发布时间倒序。
    sql += (
        " ORDER BY CASE WHEN publish_time IS NULL OR publish_time = '' "
        "THEN 0 ELSE 1 END, publish_time DESC, source, url"
    )
    # skip 为空时把 LIMIT 下推到 SQL：让 SQLite 只做 top-N，避免为排序扫描全表；
    # skip 非空时不能下推（被排除的行会占用名额），改用游标逐行过滤，凑够 limit 立即停止，
    # 避免把全部候选行一次性读进内存。
    if limit > 0 and not skip:
        sql += " LIMIT ?"
        params.append(limit)
    rows: list[tuple[str, str]] = []
    cursor = conn.execute(sql, params)
    try:
        for row in cursor:
            candidate = (str(row[0]), str(row[1]))
            if skip and candidate in skip:
                continue
            rows.append(candidate)
            if limit > 0 and len(rows) >= limit:
                break
    finally:
        cursor.close()
    return rows


def load_skip_list(path: Path) -> set[tuple[str, str]]:
    """读取失败清单（TSV：source / url / error），返回要跳过的 (source, url)。"""
    skipped: set[tuple[str, str]] = set()
    if not path.is_file():
        return skipped
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 2:
            skipped.add((parts[0], parts[1]))
    return skipped


def _clean_tsv_field(value: str) -> str:
    """把任意文本压成单行，避免 TAB / 换行破坏 TSV 的列结构。"""
    return " ".join(value.replace("\t", " ").splitlines())


def _clean_error(error: str) -> str:
    """异常文本先脱敏，再压成单行，避免密钥/URL 查询串与列结构问题。"""
    return _clean_tsv_field(analysis_contract.sanitize_log_text(error, limit=500))


def write_failed_list(path: Path, failures: list[Failure]) -> None:
    """把失败明细写成 TSV，供 --skip-file 复用。

    第二列 URL 保留原始值：--skip-file 按 (source, url) 与数据库精确匹配，
    脱敏后无法命中。若 URL 含查询串/一次性 token，该文件与数据库同目录，
    应按数据库同级权限保护并按运维保留期清理；error 列统一脱敏后落盘。
    """
    lines = ["# source\turl\terror"]
    lines.extend(
        f"{_clean_tsv_field(source)}\t{_clean_tsv_field(url)}\t{_clean_error(error)}"
        for source, url, error in failures
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_source_body_modes(config_path: str) -> dict[str, str]:
    """读取站点配置里的 article_body_mode，返回 {站点名: 模式}。

    回填和主抓取共用 extract_article；只传 body_xpath 而不传 body_mode 时，
    article_body_mode=container 的站点会退回 GNE 密度算法，回填出的正文与
    现抓结果不一致。配置缺失或损坏时返回空字典，按默认 GNE 处理。
    """
    path = resolve_config_path(config_path)
    try:
        config = load_config(path)
    except (OSError, ValueError):
        return {}
    result: dict[str, str] = {}
    for item in config.get("sources") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        mode = str(item.get("article_body_mode") or "").strip().lower()
        if name and mode:
            result[name] = mode
    return result


def load_source_xpaths(config_path: str) -> dict[str, str]:
    """读取站点配置里的 article_body_xpath，返回 {站点名: body_xpath}。

    回填走的是与主抓取相同的 url_extract.extract_article，不读站点配置就会
    对「默认密度算法被页面其他长文本块带偏」的站点把诱饵正文写进 raw_content，
    与同一行历史 content 不一致。配置缺失或损坏时返回空字典（按 GNE 默认抽取），
    只提示一次，不阻断回填。
    """
    path = resolve_config_path(config_path)
    try:
        config = load_config(path)
    except (OSError, ValueError) as exc:
        print(f"未读取站点配置（{path}）：{exc}；回填将使用 GNE 默认抽取", file=sys.stderr)
        return {}
    result: dict[str, str] = {}
    for item in config.get("sources") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        body_xpath = str(item.get("article_body_xpath") or "").strip()
        if name and body_xpath:
            result[name] = body_xpath
    return result


def backfill(
    conn: sqlite3.Connection,
    candidates: list[tuple[str, str]],
    *,
    delay: float,
    allow_browser: bool,
    dry_run: bool,
    source_xpaths: dict[str, str] | None = None,
    source_body_modes: dict[str, str] | None = None,
) -> tuple[int, int, int, list[Failure], int]:
    """逐条重抓并写回 raw_content。

    返回 (成功数, 失败数, 跳过数, 抓取失败明细, 写库失败数)。跳过指 UPDATE 未命中：
    通常是另一个进程已经回填，或行已被删除，不能与抓取失败混为一谈。
    写库失败（如数据库锁）是临时错误，不写入 --skip-file，数据库恢复后下次会重试。
    """
    if dry_run or not candidates:
        return 0, 0, 0, [], 0

    source_xpaths = source_xpaths or {}
    source_body_modes = source_body_modes or {}
    # 单线程串行复用同一实例是安全的（跨线程共享才会出 math domain error）。
    extractor = GeneralNewsExtractor()
    updated = 0
    failed = 0
    skipped = 0
    write_failed = 0
    failures: list[Failure] = []
    try:
        for index, (source, url) in enumerate(candidates):
            if index and delay > 0:
                time.sleep(delay)
            try:
                result = extract_article(
                    url,
                    extractor,
                    allow_browser=allow_browser,
                    body_xpath=source_xpaths.get(source, ""),
                    body_mode=source_body_modes.get(source, ""),
                )
                raw_content = str((result or {}).get("content") or "").strip()
            except Exception as exc:  # 单条失败不能中止整批
                safe_error = analysis_contract.sanitize_log_text(exc)
                failed += 1
                failures.append((source, url, safe_error))
                print(
                    f"  [失败] {source} {analysis_contract.sanitize_url_for_log(url)}："
                    f"{safe_error}"
                )
                continue
            if not raw_content:
                failed += 1
                failures.append((source, url, "抽取结果没有正文"))
                print(f"  [失败] {source} {analysis_contract.sanitize_url_for_log(url)}")
                continue
            try:
                # raw_content 是 analysis_hash/outbox 的优先输入：回填后必须在
                # 同一写事务内刷新分析指纹并按需写事件，否则下游会一直看到
                # 基于旧空 raw_content 的过期 hash 且收不到变更事件。
                # write_transaction 负责 BEGIN IMMEDIATE / 提交，异常时整体
                # 回滚（raw_content 与分析状态不会只落一半）。
                with write_transaction(conn):
                    cursor = conn.execute(_UPDATE_SQL, (raw_content, source, url))
                    if cursor.rowcount:
                        # 回填不是一次 crawl/API extract，run_id 不伪造，保持 NULL；
                        # origin 使用契约保留的 backfill 值。
                        sync_article_analysis_state(
                            conn,
                            source,
                            url,
                            run_id=None,
                            origin="backfill",
                        )
            except sqlite3.Error as exc:  # 单行写库失败不中止整批
                # write_transaction 已在异常时回滚整个事务；这里仍兜底 rollback，
                # 防止连接上残留失败事务影响后续行。
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                failed += 1
                write_failed += 1
                # 写库失败通常是数据库锁等临时问题，不能写进 --skip-file，
                # 否则数据库恢复后这些文章会被永久排除在候选之外。
                print(
                    f"  [失败] {source} {analysis_contract.sanitize_url_for_log(url)}："
                    f"写库失败 {analysis_contract.sanitize_log_text(exc)}"
                )
                continue
            if cursor.rowcount:
                updated += 1
                print(
                    f"  [回填 {len(raw_content)} 字] {source} "
                    f"{analysis_contract.sanitize_url_for_log(url)}"
                )
            else:
                skipped += 1
                print(
                    f"  [跳过] {source} {analysis_contract.sanitize_url_for_log(url)}"
                    "（已被其他进程回填或条件不再满足）"
                )
    finally:
        close_thread_browser()
    return updated, failed, skipped, failures, write_failed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="回填 articles.raw_content：重抓历史行，补齐保留段落换行的原始正文"
    )
    parser.add_argument("--db", default=DEFAULT_DB_FILE)
    parser.add_argument(
        "--config",
        default=DEFAULT_SOURCES_FILE,
        help="站点配置路径，用于读取 article_body_xpath（存在 sources.local.json 时优先）",
    )
    parser.add_argument("--source", default="", help="只回填指定站点（source 字段）")
    parser.add_argument(
        "--limit", type=int, default=0, help="本次最多尝试多少条（跨站点全局计数，0 为不限制）"
    )
    parser.add_argument(
        "--delay", type=float, default=0.5, help="两次请求之间的等待秒数，默认 0.5"
    )
    parser.add_argument(
        "--allow-browser",
        action="store_true",
        help="直接抓取失败时允许回退本机 Chrome 渲染（默认关闭）",
    )
    parser.add_argument(
        "--failed-list",
        default=None,
        help="失败清单输出路径（TSV：source / url / error），默认与 --db 同目录的 backfill_failed.txt",
    )
    parser.add_argument(
        "--skip-file",
        default="",
        help="跳过清单路径（通常是上一次的 --failed-list），避免死链重复占用名额",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="只统计候选数量，不抓取（v3 旧库仍会升级表结构）"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.limit < 0:
        print("--limit 不能为负数（0 表示不限制）", file=sys.stderr)
        return 2
    db_path = Path(args.db)
    if not db_path.is_file():
        # init_db 会建新库，写错路径就静默变成「0 条候选」，因此先拦住。
        print(f"找不到数据库：{db_path}（回填只处理已有库，不会新建）", file=sys.stderr)
        return 2

    skip: set[tuple[str, str]] = set()
    if args.skip_file:
        skip_path = Path(args.skip_file)
        if not skip_path.is_file():
            print(f"找不到跳过清单：{skip_path}", file=sys.stderr)
            return 2
        skip = load_skip_list(skip_path)

    failed_path = Path(args.failed_list) if args.failed_list else db_path.parent / "backfill_failed.txt"
    # 输出路径的防呆必须在抓取之前：否则整批网络请求做完才发现清单路径无效，白跑一趟。
    # 用 samefile() 比较文件身份：resolve() 只能消除符号链接与路径差异，
    # 认不出指向数据库的硬链接，会把数据库原地截断；WAL/SHM 侧车文件同样不能覆盖。
    # sidecar 可能尚未创建（如首次 WAL 初始化前），此时退回规范化路径比较。
    db_sidecars = (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm"))
    failed_resolved = failed_path.resolve()
    for sidecar in db_sidecars:
        if failed_path.exists() and sidecar.exists():
            same = failed_path.samefile(sidecar)
        else:
            same = failed_resolved == sidecar.resolve()
        if same:
            print("--failed-list 不能指向数据库文件或其 WAL/SHM 侧车文件", file=sys.stderr)
            return 2
    if failed_path.is_dir():
        print(f"--failed-list 是目录：{failed_path}", file=sys.stderr)
        return 2

    if args.dry_run:
        # dry-run 不抓取，但 init_db 仍会把 v3 库迁移到 v4 结构，这里提前说明。
        try:
            probe = sqlite3.connect(db_path)
            try:
                version = int(probe.execute("PRAGMA user_version").fetchone()[0])
            finally:
                probe.close()
        except sqlite3.Error as exc:
            print(f"无法读取数据库版本：{db_path}（{exc}）", file=sys.stderr)
            return 2
        if version != SCHEMA_VERSION:
            print(
                f"注意：dry-run 仍会把库结构从 v{version} 迁移到 v{SCHEMA_VERSION}"
                "（只做库结构升级，含 article_id 回填，不改任何正文）。"
            )

    conn = init_db(str(db_path))
    try:
        candidates = find_candidates(conn, args.source, args.limit, skip)
        statuses = ", ".join(BACKFILL_STATUSES)
        print(f"候选 {len(candidates)} 条（status in {statuses} 且 raw_content 为空）")
        if skip:
            print(f"已跳过清单中的 {len(skip)} 条")
        source_xpaths = {} if args.dry_run else load_source_xpaths(args.config)
        source_body_modes = {} if args.dry_run else load_source_body_modes(args.config)
        if source_xpaths:
            names = "、".join(sorted(source_xpaths))
            print(f"已读取 {len(source_xpaths)} 个站点的 article_body_xpath：{names}")
        elif not args.dry_run:
            # 常见于未挂载 sources.local.json、只读到镜像内空模板的情况：
            # 不提示的话用户会以为容器 XPath 已生效，实际走的是 GNE 默认抽取。
            print(
                f"未在 {resolve_config_path(args.config)} 读到 article_body_xpath，"
                "回填将使用 GNE 默认抽取"
            )
        updated, failed, skipped, failures, write_failed = backfill(
            conn,
            candidates,
            delay=args.delay,
            allow_browser=args.allow_browser,
            dry_run=args.dry_run,
            source_xpaths=source_xpaths,
            source_body_modes=source_body_modes,
        )
    finally:
        conn.close()

    if args.dry_run:
        print("dry-run：未抓取，未写入任何正文。")
        return 0
    # 每次运行覆盖写，但保留本次 --skip-file 中的条目（它们仍是已知死链，只是这次没轮到），
    # 否则第二次运行会清空清单，第三次又把死链重新抓一遍。
    known = {(source, url) for source, url, _ in failures}
    preserved: list[Failure] = [
        (source, url, "上次失败，本次跳过") for source, url in sorted(skip) if (source, url) not in known
    ]
    write_failed_list(failed_path, failures + preserved)
    if failures or preserved:
        print(
            f"失败清单已写入：{failed_path}"
            f"（本次失败 {len(failures)} 条，保留上次失败 {len(preserved)} 条；下次可用 --skip-file 跳过这些条目）"
        )
    if write_failed:
        print(
            f"警告：有 {write_failed} 条因写库失败未回填；这些条目未加入失败清单，"
            "数据库恢复后下次运行会重试。",
            file=sys.stderr,
        )
    print(f"完成：回填 {updated} 条，失败 {failed} 条，跳过 {skipped} 条。")
    # 写库失败说明本次数据未完整落库，返回非零让调度器能识别任务失败。
    return 1 if write_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
