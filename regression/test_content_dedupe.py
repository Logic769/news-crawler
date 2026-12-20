"""内容去重与错误页识别回归：同站点多 URL 同内容记 duplicate，HTTP 200 错误页记 no_content。"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import news_crawler
import url_extract

CUTOFF = datetime(2026, 1, 1, tzinfo=ZoneInfo("Asia/Shanghai"))
LONG_BODY = "这是一段足够长的新闻正文内容，用来验证内容指纹去重逻辑。" * 6
OTHER_BODY = "另一篇内容完全不同的新闻正文，同样足够长用于通过最短长度检查。" * 6


def _entry(url: str, title: str, *, parsed: datetime | None = None) -> dict[str, Any]:
    return {
        "title": title,
        "url": url,
        "parsed": parsed or datetime(2026, 11, 10, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
        "date_text": "2026-11-10 12:00:00",
    }


def _detail(content: str, title: str = "详情标题") -> dict[str, Any]:
    return {
        "title": title,
        "content": content,
        "publish_time": "",
        "publish_time_source": "",
        "title_source": "gne_default",
        "author": "",
        "images": [],
    }


class ErrorPageDetectionTest(unittest.TestCase):
    def test_recognizes_common_error_pages(self) -> None:
        cases = [
            ("404 Not Found", "404 Not Found openresty"),
            ("404 Not Found", "404 Not Found\nopenresty"),
            ("404 Not Found", "返回404 Not Found"),
            ("404 Not Found", "404 Not Found页面"),
            ("Error 404", "Not Found"),
            ("403 Forbidden", "403 Forbidden nginx"),
            ("502 Bad Gateway", "502 Bad Gateway"),
            ("网页不存在", "您访问的页面不存在"),
            ("页面未找到", "抱歉，页面未找到"),
            ("404", "抱歉，您访问的页面不存在"),
            ("404", "nginx"),
            ("404", "404 Not Found"),
            # 列表标题（非错误标题）但正文整体就是错误页
            ("新闻标题", "404 Not Found openresty"),
            ("", "404 Not Found openresty"),
            ("通知", "您访问的页面不存在，请返回首页。"),
        ]
        for title, body in cases:
            with self.subTest(title=title, body=body):
                self.assertTrue(url_extract.content_is_error_page(title, body))

    def test_does_not_flag_real_articles(self) -> None:
        long_body = ("某站接口返回 404 Not Found 时的处理方式，" + "正文内容。" * 60)
        self.assertFalse(url_extract.content_is_error_page("404 Not Found 排查指南", long_body))
        self.assertFalse(url_extract.content_is_error_page("新闻标题", long_body))
        self.assertFalse(url_extract.content_is_error_page("", ""))
        self.assertFalse(url_extract.content_is_error_page("404", "404 Not Found " + "详细说明" * 200))
        # 裸 "404" 标题但正文是正常短文：不能只凭标题判错误页
        self.assertFalse(url_extract.content_is_error_page("404", "这是一篇标题恰好叫404的短文"))
        self.assertFalse(url_extract.content_is_error_page("404", "本文讨论错误码的设计与排查"))
        self.assertFalse(url_extract.content_is_error_page("Not Found", ""))
        # 正常公告正文里引用错误提示字样：不能仅凭子串判错误页
        self.assertFalse(
            url_extract.content_is_error_page(
                "网站维护公告",
                "原办事入口现显示‘页面不存在’，请使用新版入口提交申请。",
            )
        )
        self.assertFalse(
            url_extract.content_is_error_page(
                "网站维护公告", "文中提到404 Not Found的处理方式，请读者注意。"
            )
        )

    def test_extract_from_html_returns_none_for_error_page(self) -> None:
        extractor = mock.Mock()
        extractor.extract.return_value = {
            "title": "404 Not Found",
            "content": "404 Not Found\nopenresty",
            "body_html": "<h1>404 Not Found</h1>",
        }
        result = url_extract.extract_from_html(
            "<html></html>", "https://example.com/missing.html", extractor, allow_browser=False
        )
        self.assertIsNone(result)
        # 错误页不应触发浏览器渲染回退。
        extractor.extract.assert_called_once()


class ContentHashTest(unittest.TestCase):
    def test_whitespace_differences_share_hash(self) -> None:
        self.assertEqual(
            news_crawler.content_hash_for("标题", "第一段  第二段\n第三段"),
            news_crawler.content_hash_for("标题", "第一段 第二段 第三段"),
        )

    def test_empty_content_has_no_hash(self) -> None:
        self.assertEqual(news_crawler.content_hash_for("标题", ""), "")
        self.assertEqual(news_crawler.content_hash_for("标题", "   \n "), "")

    def test_short_content_requires_same_title(self) -> None:
        first = news_crawler.content_hash_for("标题甲", "很短的占位正文")
        second = news_crawler.content_hash_for("标题乙", "很短的占位正文")
        self.assertTrue(first)
        self.assertNotEqual(first, second)
        self.assertEqual(
            news_crawler.content_hash_for("标题甲", "很短的占位正文"),
            news_crawler.content_hash_for("标题甲", "很短的占位正文"),
        )

    def test_long_content_ignores_title(self) -> None:
        self.assertEqual(
            news_crawler.content_hash_for("标题甲", LONG_BODY),
            news_crawler.content_hash_for("标题乙", LONG_BODY),
        )


class ProcessEntryDedupeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "news.db")
        news_crawler.init_db(self.db_path).close()
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.source = {"name": "site", "timezone": "Asia/Shanghai"}

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def _process(
        self,
        url: str,
        title: str,
        detail: dict[str, Any] | None,
        *,
        source: dict[str, Any] | None = None,
        force: bool = False,
    ) -> str:
        with mock.patch.object(
            news_crawler, "fetch_article_html", return_value=("<html></html>", False)
        ), mock.patch.object(news_crawler, "extract_article", return_value=detail):
            return news_crawler.process_entry(
                self.conn, source or self.source, _entry(url, title), CUTOFF, force
            )

    def _row(self, url: str) -> sqlite3.Row:
        row = self.conn.execute(
            "SELECT * FROM articles WHERE source = ? AND url = ?", ("site", url)
        ).fetchone()
        assert row is not None
        return row

    def test_same_content_second_url_marked_duplicate(self) -> None:
        first = "https://example.com/a.html"
        second = "https://example.com/b.html"
        self.assertEqual(self._process(first, "列表标题一", _detail(LONG_BODY)), "ok")
        self.assertEqual(self._process(second, "列表标题二", _detail(LONG_BODY)), "duplicate")

        canonical = self._row(first)
        dup = self._row(second)
        self.assertEqual(canonical["status"], "ok")
        self.assertEqual(dup["status"], "duplicate")
        self.assertTrue(dup["error"].startswith("内容与 "))
        self.assertIn(first, dup["error"])
        self.assertEqual(dup["content_hash"], canonical["content_hash"])
        self.assertTrue(dup["content"])
        # 重复行不重复归档原文，避免占盘。
        archive_count = self.conn.execute(
            "SELECT COUNT(*) FROM article_archives WHERE url = ?", (second,)
        ).fetchone()[0]
        self.assertEqual(archive_count, 0)

    def test_duplicate_is_skipped_on_rerun_and_revived_when_canonical_removed(self) -> None:
        first = "https://example.com/a.html"
        second = "https://example.com/b.html"
        self._process(first, "标题", _detail(LONG_BODY))
        self._process(second, "标题", _detail(LONG_BODY))
        self.assertEqual(self._process(second, "标题", _detail(LONG_BODY)), "skip")

        self.conn.execute("DELETE FROM articles WHERE url = ?", (first,))
        self.conn.commit()
        self.assertEqual(self._process(second, "标题", _detail(LONG_BODY)), "ok")
        self.assertEqual(self._row(second)["status"], "ok")

    def test_force_recrawl_keeps_earliest_row_as_canonical(self) -> None:
        first = "https://example.com/a.html"
        second = "https://example.com/b.html"
        self._process(first, "标题", _detail(LONG_BODY))
        self._process(second, "标题", _detail(LONG_BODY))
        # 模拟迁移前已存在的两份 ok 重复行：两行都回到 ok 后按逆序 --force 重抓，
        # 仍然只有 rowid 最小的第一行是 ok，与处理顺序无关。
        self.conn.execute("UPDATE articles SET status = 'ok', error = ''")
        self.conn.commit()
        self.assertEqual(self._process(second, "标题", _detail(LONG_BODY), force=True), "duplicate")
        self.assertEqual(self._process(first, "标题", _detail(LONG_BODY), force=True), "ok")
        self.assertEqual(self._row(first)["status"], "ok")
        self.assertEqual(self._row(second)["status"], "duplicate")

    def test_different_content_not_deduped(self) -> None:
        first = "https://example.com/a.html"
        second = "https://example.com/b.html"
        self.assertEqual(self._process(first, "标题", _detail(LONG_BODY)), "ok")
        self.assertEqual(self._process(second, "标题", _detail(OTHER_BODY)), "ok")

    def test_same_content_across_sources_not_deduped(self) -> None:
        first = "https://example.com/a.html"
        second = "https://example.com/b.html"
        self.assertEqual(self._process(first, "标题", _detail(LONG_BODY)), "ok")
        other_source = {"name": "other", "timezone": "Asia/Shanghai"}
        self.assertEqual(
            self._process(second, "标题", _detail(LONG_BODY), source=other_source), "ok"
        )

    def test_short_content_with_different_titles_not_deduped(self) -> None:
        first = "https://example.com/a.html"
        second = "https://example.com/b.html"
        self.assertEqual(
            self._process(first, "标题甲", _detail("附件.doc", title="标题甲")), "ok"
        )
        self.assertEqual(
            self._process(second, "标题乙", _detail("附件.doc", title="标题乙")), "ok"
        )

    def test_error_page_saved_as_no_content(self) -> None:
        url = "https://example.com/gone.html"
        status = self._process(url, "列表标题", _detail("404 Not Found\nopenresty", title="404 Not Found"))
        self.assertEqual(status, "no_content")
        row = self._row(url)
        self.assertEqual(row["status"], "no_content")
        self.assertIn("错误页", row["error"])
        self.assertEqual(row["content"], "")

    def test_error_page_recrawl_keeps_existing_title(self) -> None:
        url = "https://example.com/good-then-gone.html"
        self.assertEqual(self._process(url, "列表标题", _detail(LONG_BODY, title="正常标题")), "ok")
        # --force 重抓：此前成功的文章现在返回 404 错误页
        status = self._process(
            url,
            "列表标题",
            _detail("404 Not Found\nopenresty", title="404 Not Found"),
            force=True,
        )
        self.assertEqual(status, "no_content")
        row = self._row(url)
        self.assertEqual(row["status"], "no_content")
        self.assertIn("错误页", row["error"])
        # 错误页的 "404 Not Found" 标题不能覆盖已成功入库的正常标题
        self.assertEqual(row["title"], "正常标题")
        # 已有正文按部分更新语义保留
        self.assertTrue(row["content"].startswith("这是一段足够长"))

    def test_inline_api_body_error_page_saved_as_no_content(self) -> None:
        url = "https://example.com/api/gone.html"
        entry = _entry(url, "列表标题")
        entry.update(
            {
                "content": "404 Not Found openresty",
                "raw_content": "404 Not Found\nopenresty",
                "body_html": "<h1>404 Not Found</h1>",
                "images": [],
            }
        )
        with mock.patch.object(
            news_crawler,
            "fetch_article_html",
            side_effect=AssertionError("接口型条目不应请求详情页"),
        ):
            status = news_crawler.process_entry(self.conn, self.source, entry, CUTOFF, False)
        self.assertEqual(status, "no_content")
        row = self._row(url)
        self.assertEqual(row["status"], "no_content")
        self.assertIn("错误页", row["error"])

    def test_save_article_computes_hash_when_not_given(self) -> None:
        news_crawler.save_article(
            self.conn,
            "site",
            "https://example.com/x.html",
            title="标题",
            content=LONG_BODY,
            status="ok",
        )
        row = self._row("https://example.com/x.html")
        self.assertEqual(row["content_hash"], news_crawler.content_hash_for("标题", LONG_BODY))


class MigrationV11Test(unittest.TestCase):
    def test_v10_database_gains_content_hash_and_backfills(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "old.db")
            conn = sqlite3.connect(db_path)
            conn.execute(
                """
                CREATE TABLE articles (
                    article_id TEXT, source TEXT NOT NULL, url TEXT NOT NULL,
                    list_title TEXT, title TEXT, publish_time TEXT,
                    publish_time_utc TEXT, publish_time_source TEXT,
                    publish_time_raw TEXT, list_publish_time TEXT,
                    title_source TEXT, timezone TEXT, author TEXT, content TEXT,
                    content_length INTEGER, raw_content TEXT, body_html TEXT,
                    images TEXT, status TEXT NOT NULL, error TEXT,
                    deadline TEXT, deadline_raw TEXT, project_status TEXT,
                    first_seen_at TEXT, updated_at TEXT,
                    PRIMARY KEY (source, url)
                )
                """
            )
            conn.execute(
                "INSERT INTO articles (source, url, title, content, content_length, status) "
                "VALUES ('s', 'https://e.com/1', '标题', ?, ?, 'ok')",
                (LONG_BODY, len(LONG_BODY)),
            )
            conn.execute(
                "INSERT INTO articles (source, url, title, content, content_length, status) "
                "VALUES ('s', 'https://e.com/2', '标题', '', 0, 'error')"
            )
            conn.execute("PRAGMA user_version = 10")
            conn.commit()
            conn.close()

            migrated = news_crawler.init_db(db_path)
            try:
                cols = {r[1] for r in migrated.execute("PRAGMA table_info(articles)")}
                self.assertIn("content_hash", cols)
                indexes = {
                    r[0]
                    for r in migrated.execute(
                        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='articles'"
                    )
                }
                self.assertIn("idx_articles_source_content_hash", indexes)
                rows = dict(
                    migrated.execute("SELECT url, content_hash FROM articles").fetchall()
                )
                self.assertEqual(
                    rows["https://e.com/1"], news_crawler.content_hash_for("标题", LONG_BODY)
                )
                self.assertIsNone(rows["https://e.com/2"])
                self.assertEqual(
                    migrated.execute("PRAGMA user_version").fetchone()[0],
                    news_crawler.SCHEMA_VERSION,
                )
            finally:
                migrated.close()


class MigrationV11GapTest(unittest.TestCase):
    def test_v11_database_with_missing_hash_is_backfilled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "gap.db")
            conn = news_crawler.init_db(db_path)
            conn.execute(
                "INSERT INTO articles (source, url, title, content, content_length, status) "
                "VALUES ('s', 'https://e.com/1', '标题', ?, ?, 'ok')",
                (LONG_BODY, len(LONG_BODY)),
            )
            conn.commit()
            conn.close()
            reopened = news_crawler.init_db(db_path)
            try:
                row = reopened.execute(
                    "SELECT content_hash FROM articles WHERE url = 'https://e.com/1'"
                ).fetchone()
                self.assertEqual(row[0], news_crawler.content_hash_for("标题", LONG_BODY))
            finally:
                reopened.close()

    def test_untitled_short_content_does_not_keep_hash_gap(self) -> None:
        """短正文且无标题的行无法生成指纹：回填后写空串标记已计算，后续 init_db 不再重跑。"""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "short.db")
            conn = news_crawler.init_db(db_path)
            conn.execute(
                "INSERT INTO articles (source, url, title, content, content_length, status) "
                "VALUES ('s', 'https://e.com/short', '', '附件.doc', 6, 'ok')"
            )
            conn.commit()
            conn.close()
            first = news_crawler.init_db(db_path)
            first.close()
            check = sqlite3.connect(db_path)
            try:
                digest = check.execute(
                    "SELECT content_hash FROM articles WHERE url = 'https://e.com/short'"
                ).fetchone()[0]
                self.assertEqual(digest, "")
            finally:
                check.close()
            with mock.patch.object(
                news_crawler,
                "content_hash_for",
                side_effect=AssertionError("已回填的行不应再次触发回填"),
            ):
                second = news_crawler.init_db(db_path)
                second.close()


class RunExitCodeDuplicateTest(unittest.TestCase):
    def test_duplicate_counts_as_effective_output(self) -> None:
        self.assertEqual(news_crawler.run_exit_code({"duplicate": 3}), 0)
        self.assertEqual(news_crawler.run_exit_code({"duplicate": 1, "error": 2}), 0)


class ExtractJobDedupeTest(unittest.TestCase):
    def test_extract_job_marks_duplicate_when_canonical_exists(self) -> None:
        import datetime as dt

        from news_api import tasks
        from news_api.settings import Settings

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = str(root / "news.db")
            config_file = root / "sources.json"
            config_file.write_text(
                json.dumps(
                    {
                        "sources": [
                            {
                                "name": "example",
                                "timezone": "Asia/Shanghai",
                                "list_url": "https://example.com/list",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            conn = news_crawler.init_db(db_path)
            news_crawler.save_article(
                conn,
                "example",
                "https://example.com/a",
                title="原标题",
                publish_time="2026-11-10 12:00:00",
                timezone="Asia/Shanghai",
                content=LONG_BODY,
                status="ok",
            )
            conn.close()
            settings = Settings(
                db_path=db_path,
                config_path=str(config_file),
                timezone="Asia/Shanghai",
                allow_private_urls=True,
            )
            today = dt.datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
            result = {
                "title": "新标题",
                "content": LONG_BODY,
                "publish_time": today,
                "publish_time_source": "xpath",
                "title_source": "gne_default",
                "author": "",
                "images": [],
                "_source_html": "<html></html>",
            }
            with mock.patch.object(
                tasks.url_extract, "extract_article", return_value=result
            ), mock.patch.object(tasks, "close_thread_browser"):
                summary = tasks.execute_extract(
                    {"url": "https://example.com/b", "source": "example"}, settings
                )
            self.assertEqual(summary["status"], "duplicate")
            self.assertIn("https://example.com/a", summary["error"])
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            try:
                rows = {
                    r["url"]: r["status"]
                    for r in conn.execute("SELECT url, status FROM articles")
                }
                self.assertEqual(
                    rows, {"https://example.com/a": "ok", "https://example.com/b": "duplicate"}
                )
                archives = conn.execute(
                    "SELECT COUNT(*) FROM article_archives WHERE url = 'https://example.com/b'"
                ).fetchone()[0]
                self.assertEqual(archives, 0)
            finally:
                conn.close()


class DedupeHistoryScriptTest(unittest.TestCase):
    def _db(self, tmp: str) -> sqlite3.Connection:
        db_path = str(Path(tmp) / "news.db")
        conn = news_crawler.init_db(db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _seed(self, conn: sqlite3.Connection) -> None:
        # 两条同内容 ok 行 + 一条错误页 ok 行 + 一条不同内容的 ok 行。
        for url, title, content in (
            ("https://e.com/1", "标题", LONG_BODY),
            ("https://e.com/2", "标题", LONG_BODY),
            ("https://e.com/404", "404 Not Found", "404 Not Found openresty"),
            ("https://e.com/3", "标题", OTHER_BODY),
        ):
            news_crawler.save_article(
                conn, "site", url, title=title, content=content, status="ok"
            )

    def test_dry_run_does_not_write(self) -> None:
        import dedupe_articles

        with tempfile.TemporaryDirectory() as tmp:
            conn = self._db(tmp)
            try:
                self._seed(conn)
                stats = dedupe_articles.apply_dedupe(conn, dry_run=True)
                self.assertEqual(stats, {"error_pages": 1, "duplicates": 1})
                statuses = {
                    r["url"]: r["status"]
                    for r in conn.execute("SELECT url, status FROM articles")
                }
                self.assertEqual(statuses["https://e.com/2"], "ok")
                self.assertEqual(statuses["https://e.com/404"], "ok")
            finally:
                conn.close()

    def test_apply_marks_duplicates_and_error_pages(self) -> None:
        import dedupe_articles

        with tempfile.TemporaryDirectory() as tmp:
            conn = self._db(tmp)
            try:
                self._seed(conn)
                stats = dedupe_articles.apply_dedupe(conn, dry_run=False)
                self.assertEqual(stats, {"error_pages": 1, "duplicates": 1})
                rows = {
                    r["url"]: r
                    for r in conn.execute(
                        "SELECT url, status, error, content, content_hash FROM articles"
                    )
                }
                self.assertEqual(rows["https://e.com/1"]["status"], "ok")
                self.assertEqual(rows["https://e.com/2"]["status"], "duplicate")
                self.assertIn("https://e.com/1", rows["https://e.com/2"]["error"])
                self.assertEqual(rows["https://e.com/3"]["status"], "ok")
                self.assertEqual(rows["https://e.com/404"]["status"], "no_content")
                self.assertEqual(rows["https://e.com/404"]["content"], "")
                self.assertIsNone(rows["https://e.com/404"]["content_hash"])
                # 幂等：再跑一次不再产生变化。
                again = dedupe_articles.apply_dedupe(conn, dry_run=False)
                self.assertEqual(again, {"error_pages": 0, "duplicates": 0})
            finally:
                conn.close()

    def test_dry_run_on_v10_database_is_read_only(self) -> None:
        import dedupe_articles

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "v10.db"
            raw = sqlite3.connect(str(db_path))
            raw.execute(
                "CREATE TABLE articles (article_id TEXT, source TEXT NOT NULL, "
                "url TEXT NOT NULL, list_title TEXT, title TEXT, publish_time TEXT, "
                "publish_time_utc TEXT, publish_time_source TEXT, publish_time_raw TEXT, "
                "list_publish_time TEXT, title_source TEXT, timezone TEXT, author TEXT, "
                "content TEXT, content_length INTEGER, raw_content TEXT, body_html TEXT, "
                "images TEXT, status TEXT NOT NULL, error TEXT, deadline TEXT, "
                "deadline_raw TEXT, project_status TEXT, first_seen_at TEXT, "
                "updated_at TEXT, PRIMARY KEY (source, url))"
            )
            for url in ("https://e.com/1", "https://e.com/2"):
                raw.execute(
                    "INSERT INTO articles (source, url, title, content, status) VALUES (?, ?, ?, ?, 'ok')",
                    ("site", url, "标题", LONG_BODY),
                )
            raw.execute("PRAGMA user_version = 10")
            raw.commit()
            raw.close()
            before = db_path.read_bytes()

            conn = dedupe_articles._open_readonly(db_path)
            try:
                stats = dedupe_articles.apply_dedupe(conn, dry_run=True)
            finally:
                conn.close()
            self.assertEqual(stats, {"error_pages": 0, "duplicates": 1})
            self.assertEqual(db_path.read_bytes(), before)
            check = sqlite3.connect(str(db_path))
            try:
                self.assertEqual(
                    check.execute("PRAGMA user_version").fetchone()[0], 10
                )
                cols = {r[1] for r in check.execute("PRAGMA table_info(articles)")}
                self.assertNotIn("content_hash", cols)
            finally:
                check.close()

    def test_error_page_duplicates_all_become_no_content(self) -> None:
        import dedupe_articles

        with tempfile.TemporaryDirectory() as tmp:
            conn = self._db(tmp)
            try:
                for url in ("https://e.com/404a", "https://e.com/404b", "https://e.com/404c"):
                    news_crawler.save_article(
                        conn,
                        "site",
                        url,
                        title="404 Not Found",
                        content="404 Not Found openresty",
                        status="ok",
                    )
                stats = dedupe_articles.apply_dedupe(conn, dry_run=False)
                self.assertEqual(stats, {"error_pages": 3, "duplicates": 0})
                statuses = {
                    r[0] for r in conn.execute("SELECT DISTINCT status FROM articles")
                }
                self.assertEqual(statuses, {"no_content"})
            finally:
                conn.close()

    def test_readonly_open_encodes_special_filename_chars(self) -> None:
        import dedupe_articles

        with tempfile.TemporaryDirectory() as tmp:
            # Windows 文件名不允许 ?；用 # 与 % 验证 URI 编码（% 不编码会被当成转义）。
            names = ("news#1.db", "news%201.db", "普通.db")
            for name in names:
                db_path = Path(tmp) / name
                raw = sqlite3.connect(str(db_path))
                raw.execute("CREATE TABLE t (x INTEGER)")
                raw.execute("INSERT INTO t VALUES (1)")
                raw.commit()
                raw.close()
                ro = dedupe_articles._open_readonly(db_path)
                try:
                    self.assertEqual(ro.execute("SELECT COUNT(*) FROM t").fetchone()[0], 1)
                    with self.assertRaises(sqlite3.OperationalError):
                        ro.execute("INSERT INTO t VALUES (2)")
                finally:
                    ro.close()
            # 文件名里的 # / % 不能被当成 URI 片段或转义而创建出别的前缀文件。
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), sorted(names))

    def test_apply_holds_write_lock_while_planning(self) -> None:
        """--apply 在读取计划前就取写锁：读取后并发写入者无法插入修改，旧计划不会覆盖新正文。"""
        import dedupe_articles

        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            writer = self._db(tmp)
            writer.execute(
                "INSERT INTO articles (source, url, title, content, content_length, status) "
                "VALUES ('site', 'https://e.com/404', '404 Not Found', '404 Not Found openresty', 24, 'ok')"
            )
            writer.commit()
            writer.close()
            # 在 _plan 执行时用另一个连接尝试写入：应因写锁被占用而失败，
            # 证明读取计划与后续更新处于同一写事务内。
            other = sqlite3.connect(db_path, timeout=0.1)
            original_plan = dedupe_articles._plan
            observed: list[str] = []

            def probing_plan(rows):
                try:
                    other.execute(
                        "UPDATE articles SET content = '新正文', status = 'ok' "
                        "WHERE url = 'https://e.com/404'"
                    )
                    other.commit()
                    observed.append("written")
                except sqlite3.OperationalError as exc:
                    observed.append(str(exc))
                return original_plan(rows)

            runner = sqlite3.connect(db_path)
            try:
                with mock.patch.object(dedupe_articles, "_plan", side_effect=probing_plan):
                    stats = dedupe_articles.apply_dedupe(runner, dry_run=False)
                self.assertEqual(stats, {"error_pages": 1, "duplicates": 0})
                self.assertEqual(len(observed), 1)
                self.assertIn("locked", observed[0])
                self.assertEqual(
                    runner.execute(
                        "SELECT status FROM articles WHERE url = 'https://e.com/404'"
                    ).fetchone()[0],
                    "no_content",
                )
            finally:
                runner.close()
                other.close()


if __name__ == "__main__":
    unittest.main()
