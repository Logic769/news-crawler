"""WP3：v13 迁移、analysis_hash 契约与 save_article/outbox 同事务回归。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import analysis_contract
import news_crawler
from news_api.db import read_connection

V12_ARTICLE_COLUMNS = [
    "article_id", "source", "url", "list_title", "title", "publish_time",
    "publish_time_utc", "publish_time_source", "publish_time_raw",
    "list_publish_time", "title_source", "deadline", "deadline_raw",
    "project_status", "timezone", "author", "content", "content_length",
    "content_hash", "raw_content", "body_html", "images", "status", "error",
    "first_seen_at", "updated_at",
]


def _make_v12_db(db_path: str) -> None:
    conn = news_crawler.init_db(db_path)
    conn.close()
    raw = sqlite3.connect(db_path)
    try:
        cols = ", ".join(V12_ARTICLE_COLUMNS)
        raw.executescript(
            f"""
            ALTER TABLE articles RENAME TO articles_v13;
            CREATE TABLE articles (
                article_id TEXT, source TEXT NOT NULL, url TEXT NOT NULL,
                list_title TEXT, title TEXT, publish_time TEXT,
                publish_time_utc TEXT, publish_time_source TEXT,
                publish_time_raw TEXT, list_publish_time TEXT, title_source TEXT,
                deadline TEXT, deadline_raw TEXT, project_status TEXT,
                timezone TEXT, author TEXT, content TEXT, content_length INTEGER,
                content_hash TEXT, raw_content TEXT, body_html TEXT, images TEXT,
                status TEXT NOT NULL, error TEXT, first_seen_at TEXT,
                updated_at TEXT, PRIMARY KEY (source, url)
            );
            INSERT INTO articles ({cols}) SELECT {cols} FROM articles_v13;
            DROP TABLE articles_v13;
            DROP TABLE IF EXISTS crawl_runs;
            DROP TABLE IF EXISTS crawl_run_sources;
            DROP TABLE IF EXISTS crawl_source_state;
            DROP TABLE IF EXISTS scheduler_state;
            DROP TABLE IF EXISTS article_outbox;
            """
        )
        raw.execute(
            "INSERT INTO articles (article_id, source, url, title, content, status, "
            "first_seen_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("abc", "legacy", "https://e.com/legacy", "旧标题", "旧正文", "ok",
             "2026-01-01 00:00:00", "2026-01-01 00:00:00"),
        )
        raw.execute("PRAGMA user_version = 12")
        raw.commit()
    finally:
        raw.close()


class MigrationV13Tests(unittest.TestCase):
    def test_v12_database_upgrades_idempotently_and_is_read_only_friendly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "v12.db")
            _make_v12_db(db_path)
            self.assertEqual(news_crawler.SCHEMA_VERSION, 14)
            for _ in range(2):
                conn = news_crawler.init_db(db_path)
                try:
                    self.assertEqual(
                        conn.execute("PRAGMA user_version").fetchone()[0], 14
                    )
                    columns = {
                        row[1] for row in conn.execute("PRAGMA table_info(articles)")
                    }
                    self.assertTrue(
                        {"analysis_hash", "analysis_hash_version", "last_run_id"}
                        <= columns,
                    )
                    tables = {
                        row[0] for row in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        )
                    }
                    self.assertTrue(
                        {"crawl_runs", "crawl_run_sources", "crawl_source_state",
                         "scheduler_state", "article_outbox"} <= tables,
                    )
                    indexes = {
                        row[0] for row in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'index'"
                        )
                    }
                    self.assertTrue(
                        {"idx_articles_updated_keyset", "idx_articles_analysis_hash",
                         "idx_article_outbox_active", "idx_article_outbox_pending",
                         "idx_article_outbox_article", "idx_crawl_runs_started",
                         "idx_crawl_run_sources_source",
                         "idx_articles_status_deadline",
                         "idx_articles_status_deadline_asc",
                         "idx_articles_status_utc",
                         "idx_articles_status_utc_legacy",
                         "idx_articles_source_utc_status",
                         "idx_articles_source_legacy_utc_status"} <= indexes,
                    )
                    row = conn.execute(
                        "SELECT title, analysis_hash, last_run_id FROM articles "
                        "WHERE url = 'https://e.com/legacy'"
                    ).fetchone()
                    self.assertEqual(row[0], "旧标题")
                    self.assertIsNone(row[1])
                    self.assertIsNone(row[2])
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0], 1)
                finally:
                    conn.close()
            with read_connection(db_path) as ro:
                self.assertEqual(ro.execute("SELECT COUNT(*) FROM articles").fetchone()[0], 1)
                self.assertEqual(ro.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 0)
                self.assertEqual(ro.execute("SELECT COUNT(*) FROM crawl_runs").fetchone()[0], 0)

    def test_active_outbox_unique_index_only_blocks_pending_or_inflight(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = news_crawler.init_db(str(Path(tmp) / "x.db"))
            try:
                insert_sql = (
                    "INSERT INTO article_outbox (event_id, namespace, run_id, origin, "
                    "article_id, source, content_hash, hash_version, input_parts_json, "
                    "article_updated_at, change_kind, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                )
                values = [
                    "e1", "news", "r", "crawl", "a1", "s", "sha256:aaa",
                    "news-analysis-input-v1", "{}", "2026-01-01 00:00:00", "created",
                    "pending", "2026-01-01T00:00:00.000Z", "2026-01-01T00:00:00.000Z",
                ]
                conn.execute(insert_sql, values)
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(insert_sql, ["e2", *values[1:]])
                conn.execute("UPDATE article_outbox SET status = 'delivered' WHERE event_id = 'e1'")
                conn.execute(insert_sql, ["e2", *values[1:]])
                conn.commit()
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 2
                )
            finally:
                conn.close()


class AnalysisContractTests(unittest.TestCase):
    def test_canonical_hash_and_input_parts(self) -> None:
        payload = {
            "v": 1,
            "namespace": "news",
            "source": "s",
            "title": "列表标题",
            "body": "原始正文\n第二段",
            "published_at": "2026-01-01 10:00:00",
            "published_at_utc": "2026-01-01 02:00:00",
        }
        canonical = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        expected = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        snapshot = analysis_contract.compute_analysis_snapshot(
            namespace="news",
            source="s",
            title="",
            list_title="列表标题",
            content="归一正文",
            raw_content="原始正文\n第二段",
            publish_time="2026-01-01 10:00:00",
            publish_time_utc="2026-01-01 02:00:00",
        )
        self.assertEqual(snapshot["content_hash"], expected)
        self.assertEqual(snapshot["hash_version"], "news-analysis-input-v1")
        self.assertEqual(
            set(snapshot["input_parts"]),
            {"title", "body", "published_at", "source"},
        )
        for value in snapshot["input_parts"].values():
            self.assertTrue(value.startswith("sha256:"))
        self.assertNotIn("原始正文", json.dumps(snapshot, ensure_ascii=False))
        # raw_content 优先；为空时回退 content；namespace 参与 hash
        fallback = analysis_contract.compute_analysis_snapshot(
            namespace="news",
            source="s",
            title="",
            list_title="列表标题",
            content="原文",
            raw_content="",
            publish_time="2026-01-01 10:00:00",
            publish_time_utc="2026-01-01 02:00:00",
        )
        other_ns = analysis_contract.compute_analysis_snapshot(
            namespace="other",
            source="s",
            title="",
            list_title="列表标题",
            content="原文",
            raw_content="",
            publish_time="2026-01-01 10:00:00",
            publish_time_utc="2026-01-01 02:00:00",
        )
        self.assertNotEqual(fallback["content_hash"], other_ns["content_hash"])
        self.assertEqual(fallback["input_parts"]["title"], snapshot["input_parts"]["title"])
        self.assertNotEqual(fallback["input_parts"]["body"], snapshot["input_parts"]["body"])

    def test_sanitize_error_summary_strips_urls_and_secrets(self) -> None:
        text = analysis_contract.sanitize_error_summary(
            "HTTP 500 https://insight.local/v1/ingest?token=abc api_key=SECRET 正文内容"
        )
        self.assertNotIn("https://", text)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("token=abc", text)
        self.assertIn("正文内容", text)


class SaveArticleOutboxTests(unittest.TestCase):
    def test_dead_or_superseded_event_allows_same_hash_reemit_delivered_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = news_crawler.init_db(str(Path(tmp) / "x.db"))
            try:
                news_crawler.save_article(
                    conn, "s", "https://e.com/dead", title="标题", content="正文",
                    status="ok", namespace="news",
                )
                first = conn.execute(
                    "SELECT event_id FROM article_outbox ORDER BY seq"
                ).fetchone()[0]
                conn.execute("UPDATE article_outbox SET status = 'dead'")
                conn.commit()
                news_crawler.save_article(
                    conn, "s", "https://e.com/dead", title="标题", content="正文",
                    status="ok", namespace="news",
                )
                rows = conn.execute(
                    "SELECT event_id, status FROM article_outbox ORDER BY seq"
                ).fetchall()
                self.assertEqual(len(rows), 2)
                self.assertNotEqual(rows[1][0], first)
                self.assertEqual(rows[1][1], "pending")
                # delivered 存在时同 hash 不再重发
                conn.execute("UPDATE article_outbox SET status = 'delivered' WHERE seq = 2")
                conn.commit()
                news_crawler.save_article(
                    conn, "s", "https://e.com/dead", title="标题", content="正文",
                    status="ok", namespace="news",
                )
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 2
                )
                # superseded 也不阻止必要重发（尚无 delivered）
                news_crawler.save_article(
                    conn, "s", "https://e.com/sup", title="标题2", content="正文2",
                    status="ok", namespace="news",
                )
                conn.execute(
                    "UPDATE article_outbox SET status = 'superseded' WHERE article_id = "
                    "(SELECT article_id FROM articles WHERE url = 'https://e.com/sup')",
                )
                conn.commit()
                news_crawler.save_article(
                    conn, "s", "https://e.com/sup", title="标题2", content="正文2",
                    status="ok", namespace="news",
                )
                sup_rows = conn.execute(
                    "SELECT status FROM article_outbox WHERE article_id = "
                    "(SELECT article_id FROM articles WHERE url = 'https://e.com/sup') "
                    "ORDER BY seq"
                ).fetchall()
                self.assertEqual([row[0] for row in sup_rows], ["superseded", "pending"])
            finally:
                conn.close()

    def test_save_article_writes_analysis_hash_and_pointer_only_outbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = news_crawler.init_db(str(Path(tmp) / "x.db"))
            try:
                article_id = news_crawler.save_article(
                    conn,
                    "s",
                    "https://e.com/a",
                    title="秘密标题ABC",
                    publish_time="2026-12-30 10:00:00",
                    timezone="Asia/Shanghai",
                    content="正文内容第一段",
                    raw_content="正文内容第一段\n第二段",
                    status="ok",
                    run_id="run-1",
                    namespace="news",
                )
                expected = analysis_contract.compute_analysis_snapshot(
                    namespace="news",
                    source="s",
                    title="秘密标题ABC",
                    list_title="",
                    content="正文内容第一段",
                    raw_content="正文内容第一段\n第二段",
                    publish_time="2026-12-30 10:00:00",
                    publish_time_utc="2026-12-30 02:00:00",
                )
                article = conn.execute(
                    "SELECT analysis_hash, analysis_hash_version, last_run_id, content_hash "
                    "FROM articles WHERE article_id = ?",
                    (article_id,),
                ).fetchone()
                self.assertEqual(article[0], expected["content_hash"])
                self.assertEqual(article[1], "news-analysis-input-v1")
                self.assertEqual(article[2], "run-1")
                self.assertNotEqual(article[3], expected["content_hash"])
                row = conn.execute("SELECT * FROM article_outbox").fetchone()
                columns = [d[0] for d in conn.execute("SELECT * FROM article_outbox").description]
                record = dict(zip(columns, row, strict=False))
                self.assertEqual(record["origin"], "crawl")
                self.assertEqual(record["run_id"], "run-1")
                self.assertEqual(record["article_id"], article_id)
                self.assertEqual(record["content_hash"], expected["content_hash"])
                self.assertEqual(record["hash_version"], "news-analysis-input-v1")
                self.assertEqual(record["change_kind"], "created")
                self.assertEqual(record["status"], "pending")
                self.assertEqual(record["body_content_hash"], article[3])
                self.assertEqual(json.loads(record["input_parts_json"]), expected["input_parts"])
                serialized = json.dumps(record, ensure_ascii=False)
                self.assertNotIn("秘密标题ABC", serialized)
                self.assertNotIn("正文内容第一段", serialized)
                first_event_id = record["event_id"]
                # 同一 hash 的 pending 事件原地更新时复用 event_id
                news_crawler.save_article(
                    conn,
                    "s",
                    "https://e.com/a",
                    title="秘密标题ABC",
                    publish_time="2026-12-30 10:00:00",
                    timezone="Asia/Shanghai",
                    content="正文内容第一段",
                    raw_content="正文内容第一段\n第二段",
                    status="ok",
                    run_id="run-pending",
                    namespace="news",
                )
                pending_rows = conn.execute(
                    "SELECT event_id FROM article_outbox ORDER BY seq"
                ).fetchall()
                self.assertEqual(len(pending_rows), 1)
                self.assertEqual(pending_rows[0][0], first_event_id)
                conn.execute(
                    "UPDATE article_outbox SET status = 'delivered', delivered_at = ?",
                    ("2026-12-30T00:00:00.000Z",),
                )
                conn.commit()
                # 相同 hash 重复保存：不产生第二个事件，仅刷新 last_run_id。
                news_crawler.save_article(
                    conn,
                    "s",
                    "https://e.com/a",
                    title="秘密标题ABC",
                    publish_time="2026-12-30 10:00:00",
                    timezone="Asia/Shanghai",
                    content="正文内容第一段",
                    raw_content="正文内容第一段\n第二段",
                    status="ok",
                    run_id="run-2",
                    namespace="news",
                )
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 1
                )
                self.assertEqual(
                    conn.execute(
                        "SELECT last_run_id FROM articles WHERE article_id = ?", (article_id,)
                    ).fetchone()[0],
                    "run-2",
                )
                # 内容变化：产生 changed 事件；pending 期间重复保存只更新同一 active 行。
                news_crawler.save_article(
                    conn,
                    "s",
                    "https://e.com/a",
                    title="秘密标题ABC",
                    publish_time="2026-12-30 10:00:00",
                    timezone="Asia/Shanghai",
                    content="正文内容第一段",
                    raw_content="正文内容第一段\n第三段",
                    status="ok",
                    run_id="run-3",
                    namespace="news",
                )
                rows = conn.execute(
                    "SELECT seq, change_kind, status, content_hash, event_id "
                    "FROM article_outbox ORDER BY seq"
                ).fetchall()
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[1][1], "changed")
                self.assertNotEqual(rows[0][3], rows[1][3])
                self.assertEqual(rows[0][4], first_event_id)
                self.assertNotEqual(rows[1][4], rows[0][4])
                news_crawler.save_article(
                    conn,
                    "s",
                    "https://e.com/a",
                    title="秘密标题ABC",
                    publish_time="2026-12-30 10:00:00",
                    timezone="Asia/Shanghai",
                    content="正文内容第一段",
                    raw_content="正文内容第一段\n第三段",
                    status="ok",
                    run_id="run-4",
                    namespace="news",
                )
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 2
                )
                # 非 ok 状态不发事件，也不改写已有 analysis_hash
                before_hash = conn.execute(
                    "SELECT analysis_hash FROM articles WHERE article_id = ?", (article_id,)
                ).fetchone()[0]
                news_crawler.save_article(
                    conn,
                    "s",
                    "https://e.com/a",
                    content="旧状态正文",
                    status="old",
                    namespace="news",
                )
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 2
                )
                self.assertEqual(
                    conn.execute(
                        "SELECT analysis_hash FROM articles WHERE article_id = ?", (article_id,)
                    ).fetchone()[0],
                    before_hash,
                )
                # 新的非 ok 行不生成 outbox
                news_crawler.save_article(
                    conn, "s", "https://e.com/old", title="旧", content="旧", status="old",
                    namespace="news",
                )
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 2
                )
            finally:
                conn.close()

    def test_commit_false_rollback_and_failure_injection_keep_article_outbox_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = news_crawler.init_db(str(Path(tmp) / "x.db"))
            try:
                conn.execute("BEGIN")
                news_crawler.save_article(
                    conn, "s", "https://e.com/rollback", title="t", content="c",
                    status="ok", commit=False, namespace="news",
                )
                conn.rollback()
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0], 0)
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 0
                )
                news_crawler.save_article(
                    conn, "s", "https://e.com/keep", title="旧", content="旧正文",
                    status="ok", namespace="news",
                )
                with mock.patch.object(
                    analysis_contract,
                    "compute_analysis_snapshot",
                    side_effect=RuntimeError("boom"),
                ):
                    with self.assertRaises(RuntimeError):
                        news_crawler.save_article(
                            conn, "s", "https://e.com/keep", title="新", content="新正文",
                            status="ok", namespace="news",
                        )
                row = conn.execute(
                    "SELECT title, content FROM articles WHERE url = 'https://e.com/keep'"
                ).fetchone()
                self.assertEqual(row, ("旧", "旧正文"))
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0], 1
                )
            finally:
                conn.close()

    def test_project_listing_refresh_updates_hash_and_outbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = news_crawler.init_db(str(Path(tmp) / "x.db"))
            try:
                news_crawler.save_article(
                    conn, "proj", "https://e.com/p", title="旧标题", status="ok",
                    namespace="news",
                )
                conn.execute("UPDATE article_outbox SET status = 'delivered'")
                conn.commit()
                old_hash = conn.execute(
                    "SELECT analysis_hash FROM articles WHERE url = 'https://e.com/p'"
                ).fetchone()[0]
                cutoff = news_crawler.parse_datetime(
                    "2020-01-01", None, "Asia/Shanghai"
                )
                assert cutoff is not None
                status = news_crawler._refresh_project_listing(
                    conn,
                    "proj",
                    "https://e.com/p",
                    "新标题",
                    "",
                    None,
                    "",
                    "",
                    cutoff,
                    "Asia/Shanghai",
                    False,
                    run_id="run-proj",
                    namespace="news",
                )
                self.assertEqual(status, "ok")
                rows = conn.execute(
                    "SELECT content_hash, change_kind FROM article_outbox ORDER BY seq"
                ).fetchall()
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[1][1], "changed")
                self.assertEqual(rows[0][0], old_hash)
                latest = conn.execute(
                    "SELECT analysis_hash, last_run_id FROM articles WHERE url = 'https://e.com/p'"
                ).fetchone()
                self.assertEqual(rows[1][0], latest[0])
                self.assertNotEqual(latest[0], old_hash)
                self.assertEqual(latest[1], "run-proj")
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
