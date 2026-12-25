"""v12 指纹一致性、去重串行化、extract 来源校验与 API 归档清理回归。"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import news_crawler
from news_api import tasks

LONG_BODY = "这是一段足够长的新闻正文内容，用来验证内容指纹去重逻辑。" * 6
OTHER_BODY = "另一篇内容完全不同的新闻正文，同样足够长用于通过最短长度检查。" * 6


class MigrationV12TriggerTest(unittest.TestCase):
    def test_stale_hash_from_old_writer_is_reset_and_recomputed(self) -> None:
        """旧版程序改了正文却保留旧指纹：触发器清 NULL，重开 init_db 重算。"""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "v11.db")
            conn = news_crawler.init_db(db_path)
            news_crawler.save_article(
                conn, "s", "https://e.com/1", title="标题", content=LONG_BODY, status="ok"
            )
            old_hash = conn.execute("SELECT content_hash FROM articles").fetchone()[0]
            # 模拟只认识 v10 的写入者：改正文，不更新 content_hash。
            conn.execute("UPDATE articles SET content = ? WHERE url = 'https://e.com/1'", (OTHER_BODY,))
            conn.commit()
            row = conn.execute("SELECT content, content_hash FROM articles").fetchone()
            self.assertIsNone(row[1])
            conn.close()
            reopened = news_crawler.init_db(db_path)
            try:
                row = reopened.execute(
                    "SELECT content, content_hash FROM articles WHERE url = 'https://e.com/1'"
                ).fetchone()
                self.assertEqual(row[0], OTHER_BODY)
                self.assertNotEqual(row[1], old_hash)
                self.assertEqual(row[1], news_crawler.content_hash_for("标题", OTHER_BODY))
            finally:
                reopened.close()

    def test_v11_database_with_stale_hash_is_repaired_on_migrate(self) -> None:
        """v11 库中已有过期指纹（旧版改过正文）：迁移时一次性校验并重算。"""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "stale.db")
            conn = news_crawler.init_db(db_path)
            news_crawler.save_article(
                conn, "s", "https://e.com/1", title="标题", content=LONG_BODY, status="ok"
            )
            # 模拟没有 v12 触发器的旧库：先去掉触发器，再制造过期指纹。
            conn.execute("DROP TRIGGER IF EXISTS trg_articles_content_hash_sync")
            conn.execute(
                "UPDATE articles SET content = ?, content_hash = ? WHERE url = 'https://e.com/1'",
                (OTHER_BODY, news_crawler.content_hash_for("标题", LONG_BODY)),
            )
            conn.execute("PRAGMA user_version = 11")
            conn.commit()
            conn.close()
            reopened = news_crawler.init_db(db_path)
            try:
                row = reopened.execute(
                    "SELECT content_hash FROM articles WHERE url = 'https://e.com/1'"
                ).fetchone()
                self.assertEqual(row[0], news_crawler.content_hash_for("标题", OTHER_BODY))
                self.assertEqual(
                    reopened.execute("PRAGMA user_version").fetchone()[0],
                    news_crawler.SCHEMA_VERSION,
                )
            finally:
                reopened.close()


class TriggerEffectiveTitleTest(unittest.TestCase):
    def test_list_title_change_keeps_hash_when_title_present(self) -> None:
        """短正文已有非空 title 时，仅 list_title 变化不清空指纹。"""
        with tempfile.TemporaryDirectory() as tmp:
            conn = news_crawler.init_db(str(Path(tmp) / "x.db"))
            try:
                news_crawler.save_article(
                    conn,
                    "s",
                    "https://e.com/short",
                    title="详情标题",
                    list_title="列表标题甲",
                    content="附件.doc",
                    status="ok",
                )
                before = conn.execute(
                    "SELECT content_hash FROM articles WHERE url = 'https://e.com/short'"
                ).fetchone()[0]
                conn.execute(
                    "UPDATE articles SET list_title = '列表标题乙' WHERE url = 'https://e.com/short'"
                )
                conn.commit()
                after = conn.execute(
                    "SELECT content_hash FROM articles WHERE url = 'https://e.com/short'"
                ).fetchone()[0]
                self.assertEqual(after, before)
                # 有效标题变化（title 为空时 list_title 生效）仍使指纹失效
                news_crawler.save_article(
                    conn,
                    "s",
                    "https://e.com/short2",
                    title="",
                    list_title="列表标题甲",
                    content="附件.doc",
                    status="ok",
                )
                conn.execute(
                    "UPDATE articles SET list_title = '列表标题乙' WHERE url = 'https://e.com/short2'"
                )
                conn.commit()
                after2 = conn.execute(
                    "SELECT content_hash FROM articles WHERE url = 'https://e.com/short2'"
                ).fetchone()[0]
                self.assertIsNone(after2)
            finally:
                conn.close()

    def test_v12_gap_does_not_recheck_existing_hashes(self) -> None:
        """已升级 v12 库有 NULL 缺口时只补缺口，不重新校验/重算已有指纹。"""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "v12.db")
            conn = news_crawler.init_db(db_path)
            news_crawler.save_article(
                conn, "s", "https://e.com/1", title="标题", content=LONG_BODY, status="ok"
            )
            # 人为写入一个与正文不符的“已有指纹”，v12 已升级库不应再重算它。
            wrong = "0" * 64
            conn.execute(
                "UPDATE articles SET content_hash = ? WHERE url = 'https://e.com/1'", (wrong,)
            )
            conn.execute(
                "INSERT INTO articles (source, url, title, content, content_hash, status) "
                "VALUES ('s', 'https://e.com/2', '标题', ?, NULL, 'ok')",
                (LONG_BODY,),
            )
            conn.commit()
            conn.close()
            reopened = news_crawler.init_db(db_path)
            try:
                rows = dict(
                    reopened.execute("SELECT url, content_hash FROM articles").fetchall()
                )
                self.assertEqual(rows["https://e.com/1"], wrong)
                self.assertEqual(
                    rows["https://e.com/2"], news_crawler.content_hash_for("标题", LONG_BODY)
                )
            finally:
                reopened.close()


class MixedVersionGapHealingTest(unittest.TestCase):
    def test_gap_row_created_after_init_is_found_and_healed(self) -> None:
        """旧写入者在本轮初始化后改正文产生 NULL 缺口：裁决时重算并命中规范行。"""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "x.db")
            conn = news_crawler.init_db(db_path)
            try:
                news_crawler.save_article(
                    conn, "s", "https://e.com/a", title="标题", content=LONG_BODY, status="ok"
                )
                # 模拟旧写入者：改正文、保留旧指纹 -> 触发器清 NULL
                conn.execute(
                    "UPDATE articles SET content = ? WHERE url = 'https://e.com/a'",
                    (OTHER_BODY,),
                )
                conn.commit()
                self.assertIsNone(
                    conn.execute(
                        "SELECT content_hash FROM articles WHERE url = 'https://e.com/a'"
                    ).fetchone()[0]
                )
                content_hash, canonical = news_crawler.find_duplicate_target(
                    conn, "s", "https://e.com/b", "标题", OTHER_BODY
                )
                self.assertEqual(canonical, "https://e.com/a")
                self.assertEqual(content_hash, news_crawler.content_hash_for("标题", OTHER_BODY))
                self.assertEqual(
                    conn.execute(
                        "SELECT content_hash FROM articles WHERE url = 'https://e.com/a'"
                    ).fetchone()[0],
                    content_hash,
                )
            finally:
                conn.close()


class ProjectDedupeTest(unittest.TestCase):
    def test_project_entry_marks_duplicate_when_canonical_exists(self) -> None:
        """项目申报带正文入库时与新闻/API 共用规范行裁决，不再留下两个 ok。"""
        with tempfile.TemporaryDirectory() as tmp:
            conn = news_crawler.init_db(str(Path(tmp) / "x.db"))
            try:
                cutoff = news_crawler.parse_datetime("2026-01-01", None, "Asia/Shanghai")
                assert cutoff is not None
                news_crawler.save_article(
                    conn, "proj", "https://e.com/first", title="列表标题", content=LONG_BODY, status="ok"
                )
                entry = {
                    "title": "项目公告",
                    "url": "https://e.com/second",
                    "deadline_text": "2026-11-30 16:30:00",
                    "deadline": news_crawler.parse_datetime(
                        "2026-11-30 16:30:00", None, "Asia/Shanghai"
                    ),
                    "project_status": "申报中",
                }
                detail = {
                    "title": "站点名",
                    "content": LONG_BODY,
                    "publish_time": "",
                    "images": [],
                }
                with mock.patch.object(
                    news_crawler,
                    "fetch_article_html",
                    return_value=("<html></html>", False),
                ), mock.patch.object(news_crawler, "extract_article", return_value=detail):
                    status = news_crawler.process_entry(
                        conn,
                        {"name": "proj", "listing_type": "project_application", "timezone": "Asia/Shanghai"},
                        entry,
                        cutoff,
                        force=False,
                    )
                self.assertEqual(status, "duplicate")
                rows = {
                    r[0]: r[1]
                    for r in conn.execute("SELECT url, status FROM articles").fetchall()
                }
                self.assertEqual(rows["https://e.com/first"], "ok")
                self.assertEqual(rows["https://e.com/second"], "duplicate")
                archive_count = conn.execute(
                    "SELECT COUNT(*) FROM article_archives WHERE url = 'https://e.com/second'"
                ).fetchone()[0]
                self.assertEqual(archive_count, 0)
            finally:
                conn.close()


class DedupeSerializationTest(unittest.TestCase):
    def test_write_transaction_serializes_two_connections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            news_crawler.init_db(db_path).close()
            first = sqlite3.connect(db_path, timeout=5)
            second = sqlite3.connect(db_path, timeout=0.2)
            try:
                with news_crawler.write_transaction(first):
                    first.execute(
                        "INSERT INTO articles (source, url, content, status) VALUES ('s','u1','a','ok')"
                    )
                    with self.assertRaises(sqlite3.OperationalError):
                        second.execute("BEGIN IMMEDIATE")
            finally:
                first.close()
                second.close()

    def test_write_transaction_rolls_back_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            try:
                with self.assertRaises(RuntimeError):
                    with news_crawler.write_transaction(conn):
                        conn.execute(
                            "INSERT INTO articles (source, url, content, status) VALUES ('s','u1','a','ok')"
                        )
                        raise RuntimeError("boom")
                count = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
                self.assertEqual(count, 0)
                self.assertFalse(conn.in_transaction)
            finally:
                conn.close()


class ExtractSourceOwnershipTest(unittest.TestCase):
    def _settings(self, tmp: str) -> Any:
        from news_api.settings import Settings

        root = Path(tmp)
        config_file = root / "sources.json"
        config_file.write_text(
            json.dumps(
                {
                    "sources": [
                        {
                            "name": "site",
                            "list_url": "https://news.example.com/list",
                            "timezone": "Asia/Shanghai",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        return Settings(
            db_path=str(root / "news.db"),
            config_path=str(config_file),
            timezone="Asia/Shanghai",
            allow_private_urls=True,
        )

    def test_foreign_url_cannot_write_as_configured_source(self) -> None:
        from news_api import tasks

        with tempfile.TemporaryDirectory() as tmp:
            settings = self._settings(tmp)
            with self.assertRaisesRegex(ValueError, "不属于站点"):
                tasks.execute_extract(
                    {"url": "https://evil.example.net/a", "source": "site"}, settings
                )

    def test_redirect_to_foreign_host_is_rejected(self) -> None:
        import datetime as dt

        from news_api import tasks

        with tempfile.TemporaryDirectory() as tmp:
            settings = self._settings(tmp)
            today = dt.datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
            result = {
                "title": "标题",
                "content": LONG_BODY,
                "publish_time": today,
                "publish_time_source": "xpath",
                "title_source": "gne_default",
                "author": "",
                "images": [],
                "_final_url": "https://evil.example.net/landing",
            }

            def fake_extract(url, *_args, final_url_sink=None, **_kwargs):
                if final_url_sink is not None:
                    final_url_sink.append("https://evil.example.net/landing")
                return result

            with mock.patch.object(
                tasks.url_extract, "extract_article", side_effect=fake_extract
            ), mock.patch.object(tasks, "close_thread_browser"):
                with self.assertRaisesRegex(ValueError, "最终跳转"):
                    tasks.execute_extract(
                        {"url": "https://news.example.com/a", "source": "site"},
                        settings,
                    )
            conn = sqlite3.connect(settings.db_path)
            try:
                count = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(count, 0)

    def test_platform_and_unknown_roots_are_not_merged(self) -> None:
        """托管平台/未知后缀下只接受配置主机及其子域名，不按后缀长度合并。"""
        cases = [
            ("https://a.airline.aero/list", "https://b.airline.aero/x", False),
            ("https://a.airline.aero/list", "https://sub.a.airline.aero/x", True),
            ("https://foo.blogspot.com/list", "https://bar.blogspot.com/x", False),
            ("https://foo.blogspot.com/list", "https://news.foo.blogspot.com/x", True),
            ("https://foo.herokuapp.com/list", "https://bar.herokuapp.com/x", False),
            ("https://www.example.com/list", "https://news.example.com/x", False),
            ("https://www.example.com/list", "https://www.example.com/x", True),
            ("https://www.example.com/list", "https://sub.www.example.com/x", True),
        ]
        for configured, target, expected in cases:
            with self.subTest(configured=configured, target=target):
                source = {"list_url": configured}
                self.assertEqual(
                    news_crawler.url_host_belongs_to_source(target, source), expected
                )

    def test_unknown_multi_part_suffix_is_rejected(self) -> None:
        """公共后缀边界无法可靠判断时只接受配置主机及其子域名。"""
        source = {"list_url": "https://www.foo.co.zz/list"}
        self.assertTrue(
            news_crawler.url_host_belongs_to_source(
                "https://www.foo.co.zz/article", source
            )
        )
        self.assertFalse(
            news_crawler.url_host_belongs_to_source(
                "https://www.evil.co.zz/article", source
            )
        )
        source_br = {"list_url": "https://www.foo.com.br/list"}
        self.assertFalse(
            news_crawler.url_host_belongs_to_source(
                "https://www.evil.com.br/article", source_br
            )
        )
        self.assertFalse(
            news_crawler.url_host_belongs_to_source(
                "https://news.foo.com.br/article", source_br
            )
        )
        self.assertTrue(
            news_crawler.url_host_belongs_to_source(
                "https://sub.www.foo.com.br/article", source_br
            )
        )

    def test_long_multi_part_suffix_is_not_merged(self) -> None:
        """三级公共后缀（如 sp.gov.br）下不同注册主体不能归入同一来源。"""
        source = {"list_url": "https://a.sp.gov.br/list"}
        self.assertFalse(
            news_crawler.url_host_belongs_to_source(
                "https://b.sp.gov.br/article", source
            )
        )
        self.assertTrue(
            news_crawler.url_host_belongs_to_source(
                "https://sub.a.sp.gov.br/article", source
            )
        )
        mof = {"list_url": "https://www.mof.gov.cn/list"}
        self.assertFalse(
            news_crawler.url_host_belongs_to_source(
                "https://nys.mof.gov.cn/article", mof
            )
        )
        self.assertTrue(
            news_crawler.url_host_belongs_to_source(
                "https://www.mof.gov.cn/article", mof
            )
        )

    def test_subdomain_of_configured_site_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = self._settings(tmp)
            today = dt.datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
            result = {
                "title": "标题",
                "content": LONG_BODY,
                "publish_time": today,
                "publish_time_source": "xpath",
                "title_source": "gne_default",
                "author": "",
                "images": [],
            }
            with mock.patch.object(
                tasks.url_extract, "extract_article", return_value=result
            ), mock.patch.object(tasks, "close_thread_browser"):
                summary = tasks.execute_extract(
                    {"url": "https://sub.news.example.com/a", "source": "site"},
                    settings,
                )
            self.assertEqual(summary["status"], "ok")

    def test_same_host_https_redirect_allowed(self) -> None:
        import datetime as dt

        from news_api import tasks

        with tempfile.TemporaryDirectory() as tmp:
            settings = self._settings(tmp)
            today = dt.datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
            result = {
                "title": "标题",
                "content": LONG_BODY,
                "publish_time": today,
                "publish_time_source": "xpath",
                "title_source": "gne_default",
                "author": "",
                "images": [],
            }
            with mock.patch.object(
                tasks.url_extract, "extract_article", return_value=result
            ), mock.patch.object(tasks, "close_thread_browser"):
                summary = tasks.execute_extract(
                    {"url": "http://news.example.com/a", "source": "site"}, settings
                )
            self.assertEqual(summary["status"], "ok")


class ApiArchivePruneTest(unittest.TestCase):
    def test_job_cleanup_prunes_expired_archives(self) -> None:
        import article_archive
        from news_api.jobs import JobManager
        from news_api.settings import Settings

        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            article_id = news_crawler.save_article(
                conn,
                "s",
                "https://e.com/old",
                title="旧文",
                content=LONG_BODY,
                status="ok",
                archive_payload="<html>old</html>",
                archive_kind=article_archive.KIND_RAW_HTML,
            )
            conn.close()
            # 把索引时间改到 400 天前
            old = article_archive._now() - dt.timedelta(days=400)
            check = sqlite3.connect(db_path)
            check.execute(
                "UPDATE article_archives SET created_at = ? WHERE article_id = ?",
                (article_archive._iso(old), article_id),
            )
            check.commit()
            check.close()
            settings = Settings(
                db_path=db_path,
                config_path=str(Path(tmp) / "sources.json"),
                timezone="Asia/Shanghai",
            )
            manager = JobManager(settings)
            try:
                manager._cleanup_finished()
            finally:
                manager.shutdown()
            remaining = article_archive.list_archives(db_path, article_id)
            self.assertEqual(remaining, [])




if __name__ == "__main__":
    unittest.main()
