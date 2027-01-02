"""WP8：news 查询索引、COUNT 拆分等价性与分页边界回归。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

import news_crawler
from news_api import db as news_db

DEADLINE_ORDERS = {
    "deadline_desc": (
        "NULLIF(deadline, '') IS NULL, deadline DESC, source ASC, url ASC"
    ),
    "deadline_asc": (
        "NULLIF(deadline, '') IS NULL, deadline ASC, source ASC, url ASC"
    ),
}


def _insert_article(
    conn: sqlite3.Connection,
    source: str,
    url: str,
    *,
    status: str = "ok",
    publish_time: str = "",
    publish_time_utc: str | None = None,
    timezone: str = "Asia/Shanghai",
    deadline: str | None = None,
    title: str = "",
    content: str = "",
    list_title: str = "",
    updated_at: str = "2026-01-01 00:00:00",
) -> None:
    conn.execute(
        "INSERT INTO articles ("
        "article_id, source, url, list_title, title, publish_time, "
        "publish_time_utc, timezone, deadline, content, content_length, status, "
        "first_seen_at, updated_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            news_crawler.article_id_for(source, url),
            source,
            url,
            list_title,
            title,
            publish_time,
            publish_time_utc,
            timezone,
            deadline,
            content,
            len(content),
            status,
            updated_at,
            updated_at,
        ),
    )


def _reference_query(
    db_path: str,
    *,
    status: str | None,
    source: str | None,
    published_from: str | None,
    published_to: str | None,
    deadline_from: str | None = None,
    deadline_to: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
    order: str = "published_desc",
    default_tz: str = "Asia/Shanghai",
) -> tuple[list[tuple[str, str]], int]:
    """复现改造前的 OR 时间过滤 COUNT/页面查询，作为严格等价参照。"""
    where: list[str] = []
    params: list[Any] = []
    if status and status != "all":
        where.append("status = ?")
        params.append(status)
    if source:
        where.append("source = ?")
        params.append(source)
    if published_from:
        where.append(
            "(publish_time_utc >= ? "
            "OR (COALESCE(publish_time_utc, '') = '' AND publish_time >= ?))"
        )
        params.extend(
            [news_db._wall_bound_to_utc(published_from, default_tz), published_from]
        )
    if published_to:
        where.append(
            "(publish_time_utc <= ? "
            "OR (COALESCE(publish_time_utc, '') = '' AND publish_time <= ?))"
        )
        params.extend(
            [news_db._wall_bound_to_utc(published_to, default_tz), published_to]
        )
    if deadline_from:
        where.append("deadline <> '' AND deadline >= ?")
        params.append(deadline_from)
    if deadline_to:
        where.append("deadline <> '' AND deadline <= ?")
        params.append(deadline_to)
    if q:
        where.append(
            "(title LIKE ? ESCAPE '!' OR content LIKE ? ESCAPE '!' "
            "OR list_title LIKE ? ESCAPE '!')"
        )
        needle = news_db._like_needle(q)
        params.extend([needle, needle, needle])
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    order_sql = {
        "published_desc": "publish_time DESC, source ASC, url ASC",
        "published_asc": "publish_time ASC, source ASC, url ASC",
        "updated_desc": "updated_at DESC, source ASC, url ASC",
        "deadline_desc": DEADLINE_ORDERS["deadline_desc"],
        "deadline_asc": DEADLINE_ORDERS["deadline_asc"],
    }.get(order, "publish_time DESC, source ASC, url ASC")
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        total = int(
            conn.execute(
                f"SELECT COUNT(*) AS n FROM articles{where_sql}", params
            ).fetchone()["n"]
        )
        offset = (page - 1) * page_size
        if offset >= total:
            rows = []
        else:
            rows = conn.execute(
                f"SELECT source, url FROM articles{where_sql} "
                f"ORDER BY {order_sql} LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()
    finally:
        conn.close()
    return [(str(row["source"]), str(row["url"])) for row in rows], total


def _new_query(
    db_path: str,
    *,
    status: str | None,
    source: str | None,
    published_from: str | None,
    published_to: str | None,
    deadline_from: str | None = None,
    deadline_to: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
    order: str = "published_desc",
    default_tz: str = "Asia/Shanghai",
) -> tuple[list[tuple[str, str]], dict[str, int]]:
    data, meta = news_db.query_articles(
        db_path,
        status=status,
        source=source,
        published_from=published_from,
        published_to=published_to,
        deadline_from=deadline_from,
        deadline_to=deadline_to,
        q=q,
        page=page,
        page_size=page_size,
        order=order,
        include_content=False,
        timezones={},
        default_tz=default_tz,
    )
    return [(str(row["source"]), str(row["url"])) for row in data], meta


class TimeRangeCountEquivalenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "news.db")
        conn = news_crawler.init_db(self.db_path)
        try:
            rows = [
                ("modern_before", "s_zh", "ok", "2026-01-01 07:59:59", "2025-12-31 23:59:59"),
                ("modern_from", "s_zh", "ok", "2026-01-01 08:00:00", "2026-01-01 00:00:00"),
                ("modern_mid", "s_zh", "ok", "2026-01-01 20:00:00", "2026-01-01 12:00:00"),
                ("modern_to", "s_zh", "ok", "2026-01-02 08:00:00", "2026-01-02 00:00:00"),
                ("modern_after", "s_zh", "ok", "2026-01-02 08:00:01", "2026-01-02 00:00:01"),
                ("null_before", "s_zh", "ok", "2026-01-01 07:59:59", None),
                ("null_from", "s_zh", "ok", "2026-01-01 08:00:00", None),
                ("null_to", "s_zh", "ok", "2026-01-02 08:00:00", None),
                ("null_after", "s_zh", "ok", "2026-01-02 08:00:01", None),
                ("empty_before", "s_zh", "ok", "2026-01-01 07:59:59", ""),
                ("empty_in", "s_zh", "ok", "2026-01-01 09:00:00", ""),
                ("empty_after", "s_zh", "ok", "2026-01-10 00:00:00", ""),
                ("old_modern", "s_zh", "old", "2026-01-01 20:00:00", "2026-01-01 12:00:00"),
                ("utc_source", "s_utc", "ok", "2026-01-01 20:00:00", "2026-01-01 20:00:00"),
                ("proj", "proj", "ok", "2026-01-01 20:00:00", "2026-01-01 12:00:00"),
            ]
            for name, source, status, wall, utc in rows:
                _insert_article(
                    conn,
                    source,
                    f"https://example.com/{name}",
                    status=status,
                    publish_time=wall,
                    publish_time_utc=utc,
                    timezone="UTC" if source == "s_utc" else "Asia/Shanghai",
                    deadline="2026-06-01 00:00:00" if source == "proj" else None,
                    title=f"标题-{name}" + ("-人工智能" if name == "proj" else ""),
                    content="正文-人工智能" if name == "proj" else "正文",
                    list_title="列表-人工智能" if name == "proj" else "",
                )
            conn.commit()
        finally:
            conn.close()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _assert_equivalent(self, **kwargs: Any) -> tuple[list[tuple[str, str]], int]:
        expected_rows, expected_total = _reference_query(self.db_path, **kwargs)
        actual_rows, meta = _new_query(self.db_path, **kwargs)
        self.assertEqual(actual_rows, expected_rows)
        self.assertEqual(meta["total"], expected_total)
        page = int(kwargs.get("page", 1))
        page_size = int(kwargs.get("page_size", 20))
        self.assertEqual(
            meta["total_pages"],
            (expected_total + page_size - 1) // page_size if expected_total else 0,
        )
        self.assertEqual(meta["has_next"], page * page_size < expected_total)
        return actual_rows, expected_total

    def test_split_count_equivalence_across_time_boundary_combinations(self) -> None:
        bounds = {
            "none": (None, None),
            "from_only": ("2026-01-01 08:00:00", None),
            "to_only": (None, "2026-01-02 08:00:00"),
            "both": ("2026-01-01 08:00:00", "2026-01-02 08:00:00"),
        }
        for bound_name, (published_from, published_to) in bounds.items():
            for status in ("ok", "all", "old"):
                for source in (None, "s_zh", "proj"):
                    with self.subTest(
                        bound=bound_name, status=status, source=source
                    ):
                        self._assert_equivalent(
                            status=status,
                            source=source,
                            published_from=published_from,
                            published_to=published_to,
                        )
        for tz_name in ("Asia/Shanghai", "UTC"):
            with self.subTest(default_tz=tz_name):
                self._assert_equivalent(
                    status="ok",
                    source="s_zh",
                    published_from="2026-01-01 08:00:00",
                    published_to="2026-01-02 08:00:00",
                    default_tz=tz_name,
                )

    def test_both_bounds_include_and_exclude_expected_rows(self) -> None:
        rows, total = self._assert_equivalent(
            status="ok",
            source="s_zh",
            published_from="2026-01-01 08:00:00",
            published_to="2026-01-02 08:00:00",
        )
        names = {url.rsplit("/", 1)[-1] for _source, url in rows}
        self.assertEqual(total, 7)
        self.assertEqual(
            names,
            {
                "modern_from",
                "modern_mid",
                "modern_to",
                "null_from",
                "null_to",
                "empty_in",
                "empty_after",
            },
        )
        self.assertNotIn("null_after", names)
        # 空串 UTC 在旧 OR 语义下：上界被 '' <= 非空串满足，只受墙钟下界约束。
        self.assertIn("empty_after", names)

    def test_to_only_empty_utc_rows_match_legacy_semantics_without_double_count(self) -> None:
        rows, total = self._assert_equivalent(
            status="ok",
            source="s_zh",
            published_from=None,
            published_to="2026-01-02 08:00:00",
        )
        names = {url.rsplit("/", 1)[-1] for _source, url in rows}
        self.assertEqual(len(rows), total)
        self.assertEqual(len(names), total)
        self.assertIn("empty_before", names)
        self.assertIn("empty_in", names)
        self.assertIn("empty_after", names)
        self.assertNotIn("null_after", names)
        self.assertIn("null_to", names)

    def test_timezone_boundary_changes_modern_segment_only(self) -> None:
        shanghai = _new_query(
            self.db_path,
            status="ok",
            source="s_zh",
            published_from="2026-01-01 08:00:00",
            published_to="2026-01-02 08:00:00",
            default_tz="Asia/Shanghai",
        )
        utc = _new_query(
            self.db_path,
            status="ok",
            source="s_zh",
            published_from="2026-01-01 08:00:00",
            published_to="2026-01-02 08:00:00",
            default_tz="UTC",
        )
        shanghai_names = {url.rsplit("/", 1)[-1] for _s, url in shanghai[0]}
        utc_names = {url.rsplit("/", 1)[-1] for _s, url in utc[0]}
        self.assertIn("modern_from", shanghai_names)
        self.assertNotIn("modern_from", utc_names)
        # 历史回退行只比较墙钟，不受默认时区换算影响。
        self.assertIn("null_from", utc_names)
        self.assertIn("empty_in", utc_names)

    def test_time_filter_combines_with_deadline_and_keyword_filters(self) -> None:
        combos = [
            {"deadline_from": "2026-02-01 00:00:00", "deadline_to": None, "q": None},
            {"deadline_from": None, "deadline_to": "2026-12-31 00:00:00", "q": None},
            {"deadline_from": None, "deadline_to": None, "q": "人工智能"},
            {"deadline_from": None, "deadline_to": None, "q": "%"},
        ]
        for extra in combos:
            with self.subTest(**extra):
                self._assert_equivalent(
                    status="ok",
                    source=None,
                    published_from="2026-01-01 08:00:00",
                    published_to="2026-01-02 08:00:00",
                    **extra,
                )

    def test_source_time_combinations_match_legacy_or(self) -> None:
        bounds = {
            "none": (None, None),
            "from_only": ("2026-01-01 08:00:00", None),
            "to_only": (None, "2026-01-02 08:00:00"),
            "both": ("2026-01-01 08:00:00", "2026-01-02 08:00:00"),
            "same_second": ("2026-01-01 08:00:00", "2026-01-01 08:00:00"),
        }
        for source in ("s_zh", "s_utc", "proj"):
            for bound_name, (published_from, published_to) in bounds.items():
                for status in ("ok", "all", None):
                    with self.subTest(
                        source=source,
                        bound=bound_name,
                        status=status,
                    ):
                        self._assert_equivalent(
                            status=status,
                            source=source,
                            published_from=published_from,
                            published_to=published_to,
                        )
        for q in ("标题", "人工智能"):
            for bound_name, (published_from, published_to) in bounds.items():
                with self.subTest(q=q, bound=bound_name):
                    self._assert_equivalent(
                        status="ok",
                        source="s_zh",
                        published_from=published_from,
                            published_to=published_to,
                            q=q,
                        )

    def test_q_or_deadline_time_without_source_matches_legacy_or(self) -> None:
        extras = (
            {"q": "标题"},
            {"q": "人工智能"},
            {"deadline_from": "2026-02-01 00:00:00", "deadline_to": None},
            {
                "q": "%",
                "deadline_from": "2026-02-01 00:00:00",
                "deadline_to": "2026-12-31 00:00:00",
            },
        )
        for status in ("ok", "all", None):
            for published_from, published_to in (
                ("2026-01-01 08:00:00", None),
                (None, "2026-01-02 08:00:00"),
                ("2026-01-01 08:00:00", "2026-01-02 08:00:00"),
            ):
                for extra in extras:
                    with self.subTest(
                        status=status,
                        published_from=published_from,
                        published_to=published_to,
                        **extra,
                    ):
                        self._assert_equivalent(
                            status=status,
                            source=None,
                            published_from=published_from,
                            published_to=published_to,
                            **extra,
                        )


class DeadlineOrderingAndPaginationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "news.db")
        conn = news_crawler.init_db(self.db_path)
        try:
            rows = [
                ("p", "u-a", "ok", "2026-06-01 00:00:00", "2026-01-01 00:00:00"),
                ("p", "u-b", "ok", "2026-06-01 00:00:00", "2026-01-01 00:00:00"),
                ("q", "u-c", "ok", "2026-06-01 00:00:00", "2026-01-01 00:00:00"),
                ("p", "u-early", "ok", "2026-01-01 00:00:00", "2025-12-31 00:00:00"),
                ("p", "u-empty", "ok", "", "2025-12-30 00:00:00"),
                ("p", "u-null", "ok", None, "2025-12-29 00:00:00"),
                ("p", "u-old-a", "old", "2026-03-01 00:00:00", "2026-01-02 00:00:00"),
                ("p", "u-old-b", "old", "2026-03-01 00:00:00", "2026-01-02 00:00:00"),
            ]
            for source, slug, status, deadline, publish_time in rows:
                _insert_article(
                    conn,
                    source,
                    f"https://example.com/{slug}",
                    status=status,
                    deadline=deadline,
                    publish_time=publish_time,
                    publish_time_utc=publish_time,
                    timezone="UTC",
                    title=slug,
                    content="正文",
                    updated_at=publish_time,
                )
            conn.commit()
        finally:
            conn.close()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _collect_pages(self, *, order: str, page_size: int) -> list[tuple[str, str]]:
        collected: list[tuple[str, str]] = []
        for page in range(1, 20):
            rows, meta = _new_query(
                self.db_path,
                status="ok",
                source=None,
                published_from=None,
                published_to=None,
                page=page,
                page_size=page_size,
                order=order,
            )
            collected.extend(rows)
            if not meta["has_next"]:
                break
        return collected

    def test_deadline_asc_desc_order_filter_and_tie_breaker(self) -> None:
        for order in ("deadline_asc", "deadline_desc"):
            for deadline_from, deadline_to in (
                (None, None),
                ("2026-02-01 00:00:00", None),
                (None, "2026-02-01 00:00:00"),
                ("2026-01-01 00:00:00", "2026-06-01 00:00:00"),
            ):
                for status in ("ok", "all"):
                    with self.subTest(
                        order=order,
                        deadline_from=deadline_from,
                        deadline_to=deadline_to,
                        status=status,
                    ):
                        expected, expected_total = _reference_query(
                            self.db_path,
                            status=status,
                            source=None,
                            published_from=None,
                            published_to=None,
                            deadline_from=deadline_from,
                            deadline_to=deadline_to,
                            order=order,
                            page_size=100,
                        )
                        actual, meta = _new_query(
                            self.db_path,
                            status=status,
                            source=None,
                            published_from=None,
                            published_to=None,
                            deadline_from=deadline_from,
                            deadline_to=deadline_to,
                            order=order,
                            page_size=100,
                        )
                        self.assertEqual(actual, expected)
                        self.assertEqual(meta["total"], expected_total)

    def test_deadline_pagination_has_no_duplicates_or_missing_rows(self) -> None:
        for order in ("deadline_asc", "deadline_desc"):
            full, total = _reference_query(
                self.db_path,
                status="ok",
                source=None,
                published_from=None,
                published_to=None,
                order=order,
                page_size=100,
            )
            paged = self._collect_pages(order=order, page_size=2)
            self.assertEqual(paged, full)
            self.assertEqual(len(paged), total)
            self.assertEqual(len(set(paged)), total)

    def test_offset_out_of_range_returns_empty_page_and_keeps_meta(self) -> None:
        full, total = _reference_query(
            self.db_path,
            status="ok",
            source=None,
            published_from=None,
            published_to=None,
            order="deadline_asc",
            page_size=100,
        )
        self.assertEqual(len(full), total)
        rows, meta = _new_query(
            self.db_path,
            status="ok",
            source=None,
            published_from=None,
            published_to=None,
            page=999,
            page_size=3,
            order="deadline_asc",
        )
        self.assertEqual(rows, [])
        self.assertEqual(meta["total"], total)
        self.assertEqual(meta["total_pages"], (total + 2) // 3)
        self.assertFalse(meta["has_next"])
        self.assertEqual(meta["page"], 999)


class PaginationTieBreakerTests(unittest.TestCase):
    def test_published_and_updated_pages_match_reference_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            try:
                for source, slug in (
                    ("s2", "b"),
                    ("s1", "c"),
                    ("s1", "a"),
                    ("s2", "a"),
                    ("s1", "b"),
                    ("s2", "start"),
                ):
                    _insert_article(
                        conn,
                        source,
                        f"https://example.com/{slug}",
                        publish_time="2026-01-01 12:00:00"
                        if slug != "start"
                        else "2025-12-31 00:00:00",
                        publish_time_utc="2026-01-01 12:00:00"
                        if slug != "start"
                        else "2025-12-31 00:00:00",
                        timezone="UTC",
                        updated_at="2026-01-02 00:00:00",
                        title=slug,
                        content="正文",
                    )
                conn.commit()
            finally:
                conn.close()
            for order in ("published_desc", "published_asc", "updated_desc"):
                with self.subTest(order=order):
                    full, total = _reference_query(
                        db_path,
                        status="ok",
                        source=None,
                        published_from=None,
                        published_to=None,
                        order=order,
                        page_size=100,
                    )
                    collected: list[tuple[str, str]] = []
                    for page in range(1, 10):
                        rows, meta = _new_query(
                            db_path,
                            status="ok",
                            source=None,
                            published_from=None,
                            published_to=None,
                            order=order,
                            page=page,
                            page_size=2,
                        )
                        collected.extend(rows)
                        if not meta["has_next"]:
                            break
                    self.assertEqual(collected, full)
                    self.assertEqual(len(collected), total)
                    self.assertEqual(len(set(collected)), total)


class MigrationAndPlanTests(unittest.TestCase):
    NEW_INDEXES = (
        "idx_articles_status_deadline",
        "idx_articles_status_deadline_asc",
        "idx_articles_status_utc",
        "idx_articles_status_utc_legacy",
        "idx_articles_source_utc_status",
        "idx_articles_source_legacy_utc_status",
    )

    def _indexes(self, conn: sqlite3.Connection) -> set[str]:
        return {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }

    def test_new_database_has_wp8_indexes_and_required_index_sql_lists_them(self) -> None:
        joined_sql = "\n".join(news_crawler._PERFORMANCE_INDEX_SQL)
        for name in self.NEW_INDEXES:
            self.assertIn(name, joined_sql)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            try:
                self.assertTrue(set(self.NEW_INDEXES) <= self._indexes(conn))
                sql = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'idx_articles_status_deadline'"
                ).fetchone()[0]
                self.assertIn("(NULLIF(deadline, '') IS NULL)", sql)
                self.assertIn("deadline DESC, source, url", sql)
                sql_asc = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'idx_articles_status_deadline_asc'"
                ).fetchone()[0]
                self.assertIn("deadline ASC, source, url", sql_asc)
                sql_utc = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'idx_articles_status_utc'"
                ).fetchone()[0]
                self.assertIn("(status, publish_time_utc)", sql_utc)
                self.assertIn("WHERE publish_time_utc IS NOT NULL", sql_utc)
                sql_legacy = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'idx_articles_status_utc_legacy'"
                ).fetchone()[0]
                self.assertIn("WHERE COALESCE(publish_time_utc, '') = ''", sql_legacy)
                sql_source_utc = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'idx_articles_source_utc_status'"
                ).fetchone()[0]
                self.assertIn("(source, publish_time_utc, status)", sql_source_utc)
                self.assertIn("WHERE publish_time_utc IS NOT NULL", sql_source_utc)
                sql_source_legacy = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'idx_articles_source_legacy_utc_status'"
                ).fetchone()[0]
                self.assertIn(
                    "(source, publish_time, status, publish_time_utc)",
                    sql_source_legacy,
                )
            finally:
                conn.close()

    def test_missing_wp8_indexes_are_rebuilt_even_when_user_version_is_current(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            try:
                _insert_article(
                    conn,
                    "s",
                    "https://example.com/keep",
                    status="ok",
                    publish_time="2026-01-01 00:00:00",
                    publish_time_utc="2026-01-01 00:00:00",
                    title="保留",
                    content="正文",
                )
                for name in self.NEW_INDEXES:
                    conn.execute(f"DROP INDEX {name}")
                conn.commit()
            finally:
                conn.close()
            for _ in range(2):
                reopened = news_crawler.init_db(db_path)
                try:
                    self.assertEqual(
                        reopened.execute("PRAGMA user_version").fetchone()[0],
                        news_crawler.SCHEMA_VERSION,
                    )
                    self.assertTrue(
                        set(self.NEW_INDEXES) <= self._indexes(reopened)
                    )
                    self.assertEqual(
                        reopened.execute("SELECT COUNT(*) FROM articles").fetchone()[0],
                        1,
                    )
                finally:
                    reopened.close()

    def test_old_version_database_upgrade_creates_wp8_indexes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "old.db")
            conn = news_crawler.init_db(db_path)
            try:
                for name in self.NEW_INDEXES:
                    conn.execute(f"DROP INDEX {name}")
                conn.execute("PRAGMA user_version = 12")
                conn.commit()
            finally:
                conn.close()
            upgraded = news_crawler.init_db(db_path)
            try:
                self.assertEqual(
                    upgraded.execute("PRAGMA user_version").fetchone()[0], 14
                )
                self.assertTrue(set(self.NEW_INDEXES) <= self._indexes(upgraded))
            finally:
                upgraded.close()

    def test_explain_uses_wp8_indexes_without_temp_btree_for_deadline_orders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            try:
                for i in range(100):
                    _insert_article(
                        conn,
                        f"s{i % 5}",
                        f"https://example.com/{i}",
                        status="ok" if i % 10 else "old",
                        publish_time="2026-01-01 00:00:00",
                        publish_time_utc="2026-01-01 00:00:00",
                        timezone="UTC",
                        deadline="" if i % 4 == 0 else f"2026-{(i % 12) + 1:02d}-01 00:00:00",
                        title="t",
                        content="c",
                    )
                conn.commit()
                count_plan = [
                    row[3]
                    for row in conn.execute(
                        "EXPLAIN QUERY PLAN SELECT COUNT(*) AS n FROM articles "
                        "WHERE status = ? AND publish_time_utc IS NOT NULL "
                        "AND publish_time_utc >= ? "
                        "AND publish_time_utc <= ?",
                        ("ok", "2026-01-01 00:00:00", "2026-12-31 00:00:00"),
                    ).fetchall()
                ]
                self.assertTrue(
                    any("idx_articles_status_utc (" in line for line in count_plan),
                    count_plan,
                )
                legacy_plan = [
                    row[3]
                    for row in conn.execute(
                        "EXPLAIN QUERY PLAN SELECT COUNT(*) AS n FROM articles "
                        "WHERE status = ? AND COALESCE(publish_time_utc, '') = '' "
                        "AND publish_time >= ? AND (publish_time_utc = '' "
                        "OR publish_time <= ?)",
                        ("ok", "2026-01-01 00:00:00", "2026-12-31 00:00:00"),
                    ).fetchall()
                ]
                self.assertTrue(
                    any("idx_articles_status_utc_legacy" in line for line in legacy_plan),
                    legacy_plan,
                )
                keyword_plan = [
                    row[3]
                    for row in conn.execute(
                        "EXPLAIN QUERY PLAN SELECT COUNT(*) AS n FROM articles "
                        "WHERE status = ? AND (title LIKE ? ESCAPE '!' OR content LIKE ? "
                        "ESCAPE '!' OR list_title LIKE ? ESCAPE '!')",
                        ("ok", "%a%", "%a%", "%a%"),
                    ).fetchall()
                ]
                self.assertTrue(
                    any("idx_articles_status (" in line for line in keyword_plan),
                    keyword_plan,
                )
                self.assertFalse(
                    any("idx_articles_status_utc" in line for line in keyword_plan),
                    keyword_plan,
                )
                source_modern_plan = [
                    row[3]
                    for row in conn.execute(
                        "EXPLAIN QUERY PLAN SELECT COUNT(*) AS n FROM articles "
                        "WHERE status = ? AND source = ? AND publish_time_utc IS NOT NULL "
                        "AND publish_time_utc >= ? AND publish_time_utc <= ?",
                        ("ok", "s1", "2026-01-01 00:00:00", "2026-12-31 00:00:00"),
                    ).fetchall()
                ]
                self.assertTrue(
                    any("idx_articles_source_utc_status" in line for line in source_modern_plan),
                    source_modern_plan,
                )
                self.assertFalse(
                    any("idx_articles_status_utc" in line for line in source_modern_plan),
                    source_modern_plan,
                )
                source_q_plan = [
                    row[3]
                    for row in conn.execute(
                        "EXPLAIN QUERY PLAN SELECT COUNT(*) AS n FROM articles "
                        "WHERE status = ? AND source = ? AND publish_time_utc IS NOT NULL "
                        "AND publish_time_utc >= ? AND publish_time_utc <= ? "
                        "AND (title LIKE ? ESCAPE '!' OR content LIKE ? ESCAPE '!' "
                        "OR list_title LIKE ? ESCAPE '!')",
                        (
                            "ok",
                            "s1",
                            "2026-01-01 00:00:00",
                            "2026-12-31 00:00:00",
                            "%a%",
                            "%a%",
                            "%a%",
                        ),
                    ).fetchall()
                ]
                self.assertTrue(
                    any("idx_articles_source_utc_status" in line for line in source_q_plan),
                    source_q_plan,
                )
                source_hist_plan = [
                    row[3]
                    for row in conn.execute(
                        "EXPLAIN QUERY PLAN SELECT COUNT(*) AS n FROM articles "
                        "WHERE status = ? AND source = ? AND COALESCE(publish_time_utc, '') = '' "
                        "AND publish_time >= ? AND (publish_time_utc = '' "
                        "OR publish_time <= ?)",
                        ("ok", "s1", "2026-01-01 00:00:00", "2026-12-31 00:00:00"),
                    ).fetchall()
                ]
                self.assertTrue(
                    any(
                        "idx_articles_source_legacy_utc_status" in line
                        for line in source_hist_plan
                    ),
                    source_hist_plan,
                )
                for order, index_name in (
                    ("deadline_desc", "idx_articles_status_deadline"),
                    ("deadline_asc", "idx_articles_status_deadline_asc"),
                ):
                    with self.subTest(order=order):
                        plan = [
                            row[3]
                            for row in conn.execute(
                                "EXPLAIN QUERY PLAN SELECT article_id, source, url "
                                "FROM articles WHERE status = ? "
                                f"ORDER BY {DEADLINE_ORDERS[order]} "
                                "LIMIT ? OFFSET ?",
                                ("ok", 20, 0),
                            ).fetchall()
                        ]
                        joined = " | ".join(plan)
                        self.assertIn(index_name, joined)
                        self.assertNotIn("TEMP B-TREE", joined)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
