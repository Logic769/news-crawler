"""WP3：/v1/articles/changes 稳定游标、/v1/runs 只读账本与旧 API 兼容回归。"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import analysis_contract
import news_crawler
from news_api.app import create_app
from news_api.db import get_article, query_articles
from news_api.settings import Settings


def _asgi_get(
    app: Any, path: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None
) -> tuple[int, dict[str, Any]]:
    query = urlencode(params or {})
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": query.encode("latin-1"),
        "root_path": "",
        "headers": raw_headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "state": {},
    }
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    asyncio.run(app(scope, receive, send))
    status = int(messages[0]["status"])
    body = b"".join(
        message.get("body", b"")
        for message in messages
        if message.get("type") == "http.response.body"
    )
    return status, json.loads(body.decode("utf-8"))


def _seed(
    db_path: str,
    *,
    url: str,
    title: str = "标题",
    content: str = "正文内容",
    run_id: str | None = None,
    namespace: str = "news",
    status: str = "ok",
) -> str:
    conn = news_crawler.init_db(db_path)
    try:
        return news_crawler.save_article(
            conn,
            "s",
            url,
            title=title,
            publish_time="2026-12-30 10:00:00",
            timezone="Asia/Shanghai",
            content=content,
            status=status,
            run_id=run_id,
            namespace=namespace,
        )
    finally:
        conn.close()


def _settings(db_path: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "db_path": db_path,
        "config_path": str(Path(db_path).parent / "missing-sources.json"),
        "api_key": None,
    }
    values.update(overrides)
    return Settings(**values)


class ChangesCursorTests(unittest.TestCase):
    def test_seq_cursor_no_loss_and_overlap_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            for index in range(5):
                _seed(
                    db_path,
                    url=f"https://e.com/{index}",
                    title=f"标题{index}",
                    content=f"正文{index}",
                    run_id=f"run-{index}",
                )
            app = create_app(_settings(db_path))
            status, body = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": 0, "limit": 2, "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertEqual([row["seq"] for row in body["data"]], [1, 2])
            self.assertEqual(body["meta"]["cursor_kind"], "seq")
            self.assertEqual(body["meta"]["next_cursor"], 2)
            self.assertTrue(body["meta"]["has_more"])
            self.assertEqual(body["meta"]["namespace"], "news")
            self.assertEqual(body["meta"]["payload_version"], 1)
            self.assertNotIn("content", body["data"][0])
            self.assertNotIn("title", body["data"][0])
            status, page2 = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": body["meta"]["next_cursor"], "limit": 2, "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertEqual([row["seq"] for row in page2["data"]], [3, 4])
            self.assertTrue(page2["meta"]["has_more"])
            status, page3 = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": page2["meta"]["next_cursor"], "limit": 2, "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertEqual([row["seq"] for row in page3["data"]], [5])
            self.assertFalse(page3["meta"]["has_more"])
            self.assertEqual(page3["meta"]["next_cursor"], 5)
            status, exhausted = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": 5, "limit": 2, "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(exhausted["data"], [])
            self.assertEqual(exhausted["meta"]["next_cursor"], 5)
            self.assertFalse(exhausted["meta"]["has_more"])
            status, replay = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": 4, "limit": 10, "overlap_events": 1, "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertEqual([row["seq"] for row in replay["data"]], [4, 5])
            self.assertEqual(replay["meta"]["overlap_events"], 1)
            unique = {row["event_id"] for row in body["data"] + page2["data"] + page3["data"]}
            self.assertEqual(len(unique), 5)

    def test_updated_since_keyset_tie_break_overlap_and_legacy_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            ids = {}
            for name in ("a", "b", "c", "d"):
                ids[name] = _seed(
                    db_path,
                    url=f"https://e.com/{name}",
                    title=f"标题{name}",
                    content=f"正文{name}",
                )
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    "UPDATE articles SET updated_at = ? WHERE url = ?",
                    ("2026-01-01 00:00:00", "https://e.com/a"),
                )
                conn.execute(
                    "UPDATE articles SET updated_at = ? WHERE url = ?",
                    ("2026-01-01 00:00:00", "https://e.com/b"),
                )
                conn.execute(
                    "UPDATE articles SET updated_at = ? WHERE url = ?",
                    ("2026-01-01 00:01:00", "https://e.com/c"),
                )
                conn.execute(
                    "UPDATE articles SET updated_at = ?, status = 'old' WHERE url = ?",
                    ("2025-12-31 23:59:30", "https://e.com/d"),
                )
                # 历史行：analysis_hash 为 NULL，读取时按当前契约兜底计算
                conn.execute(
                    "INSERT INTO articles (article_id, source, url, title, publish_time, "
                    "publish_time_utc, timezone, content, raw_content, content_hash, "
                    "status, first_seen_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                    "'ok', ?, ?)",
                    (
                        news_crawler.article_id_for("s", "https://e.com/legacy"),
                        "s",
                        "https://e.com/legacy",
                        "旧行",
                        "2026-01-01 00:00:00",
                        "2025-12-31 16:00:00",
                        "Asia/Shanghai",
                        "旧正文",
                        "",
                        "legacy-body-hash",
                        "2025-12-01 00:00:00",
                        "2025-12-20 00:00:00",
                    ),
                )
                conn.commit()
            finally:
                conn.close()
            app = create_app(_settings(db_path))
            status, first = _asgi_get(
                app,
                "/v1/articles/changes",
                {"updated_since": "2026-01-01 00:00:00", "limit": 2, "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(first["meta"]["cursor_kind"], "updated_at")
            self.assertTrue(first["meta"]["has_more"])
            self.assertEqual(len(first["data"]), 2)
            self.assertEqual(
                [row["article_id"] for row in first["data"]],
                sorted([ids["a"], ids["b"]]),
            )
            self.assertTrue(all(row["content"] is None for row in first["data"]))
            last_key = first["meta"]["last_key"]
            self.assertTrue(all(row["ingested_event_seq"] is not None for row in first["data"]))
            status, second = _asgi_get(
                app,
                "/v1/articles/changes",
                {
                    "updated_since": "2026-01-01 00:00:00",
                    "after_updated_at": last_key["updated_at"],
                    "after_article_id": last_key["article_id"],
                    "limit": 10,
                    "namespace": "news",
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual([row["article_id"] for row in second["data"]], [ids["c"]])
            self.assertFalse(second["meta"]["has_more"])
            combined = [row["article_id"] for row in first["data"] + second["data"]]
            self.assertEqual(len(combined), len(set(combined)))
            self.assertEqual(set(combined), {ids["a"], ids["b"], ids["c"]})
            # 默认 status=ok 不返回 old 行；status=all 返回
            status, all_rows = _asgi_get(
                app,
                "/v1/articles/changes",
                {"updated_since": "2025-12-01 00:00:00", "status": "all", "limit": 50, "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertIn(ids["d"], [row["article_id"] for row in all_rows["data"]])
            old_row = next(row for row in all_rows["data"] if row["article_id"] == ids["d"])
            self.assertIsNone(old_row["content_hash"])
            self.assertIsNone(old_row["hash_version"])
            self.assertIsNone(old_row["analysis_hash"])
            self.assertIn(
                news_crawler.article_id_for("s", "https://e.com/legacy"),
                [row["article_id"] for row in all_rows["data"]],
            )
            # overlap_seconds 把下界回退，吸收同秒/边界更新
            status, narrow = _asgi_get(
                app,
                "/v1/articles/changes",
                {"updated_since": "2026-01-01 00:01:00", "limit": 50, "namespace": "news"},
            )
            self.assertEqual([row["article_id"] for row in narrow["data"]], [ids["c"]])
            status, wide = _asgi_get(
                app,
                "/v1/articles/changes",
                {
                    "updated_since": "2026-01-01 00:01:00",
                    "overlap_seconds": 60,
                    "limit": 50,
                    "namespace": "news",
                },
            )
            self.assertEqual(
                {row["article_id"] for row in wide["data"]},
                {ids["a"], ids["b"], ids["c"]},
            )
            # 历史行兜底计算 content_hash，body_content_hash 映射旧 content_hash
            legacy = next(
                row for row in all_rows["data"]
                if row["article_id"] == news_crawler.article_id_for("s", "https://e.com/legacy")
            )
            expected = analysis_contract.compute_analysis_snapshot(
                namespace="news",
                source="s",
                title="旧行",
                list_title="",
                content="旧正文",
                raw_content="",
                publish_time="2026-01-01 00:00:00",
                publish_time_utc="2025-12-31 16:00:00",
            )["content_hash"]
            self.assertEqual(legacy["content_hash"], expected)
            self.assertEqual(legacy["body_content_hash"], "legacy-body-hash")
            # include_content=true 才返回正文细节
            status, with_content = _asgi_get(
                app,
                "/v1/articles/changes",
                {
                    "updated_since": "2026-01-01 00:00:00",
                    "limit": 1,
                    "include_content": "true",
                    "namespace": "news",
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual(with_content["data"][0]["content"], "正文a")

    def test_seq_mode_include_content_overlap_seconds_and_created_since(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            [
                _seed(db_path, url=f"https://e.com/s{i}", title=f"标题{i}", content=f"正文{i}")
                for i in range(3)
            ]
            now = analysis_contract.utc_now()
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    "UPDATE article_outbox SET created_at = ? WHERE seq = 1",
                    ("2000-01-01T00:00:00.000Z",),
                )
                recent = analysis_contract.format_utc(now - dt.timedelta(seconds=10))
                conn.execute(
                    "UPDATE article_outbox SET created_at = ? WHERE seq IN (2, 3)",
                    (recent,),
                )
                conn.commit()
            finally:
                conn.close()
            app = create_app(_settings(db_path))
            status, body = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": 0, "limit": 1, "include_content": "true", "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(body["data"][0]["content"], "正文0")
            self.assertIn("raw_content", body["data"][0])
            self.assertIn("body_html", body["data"][0])
            status, compact = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": 0, "limit": 1, "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertNotIn("content", compact["data"][0])
            status, all_recent = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": 0, "limit": 10, "overlap_seconds": 60, "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertEqual([row["seq"] for row in all_recent["data"]], [2, 3])
            self.assertIn("created_since", all_recent["meta"])
            status, all_events = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": 0, "limit": 10, "overlap_seconds": 0, "namespace": "news"},
            )
            self.assertEqual([row["seq"] for row in all_events["data"]], [1, 2, 3])
            since = analysis_contract.format_utc(now - dt.timedelta(seconds=60))
            status, filtered = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": 0, "limit": 10, "created_since": since, "namespace": "news"},
            )
            self.assertEqual(status, 200)
            self.assertEqual([row["seq"] for row in filtered["data"]], [2, 3])
            status, _ = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": 0, "created_since": "bad-time"},
            )
            self.assertEqual(status, 400)
            status, _ = _asgi_get(
                app,
                "/v1/articles/changes",
                {
                    "updated_since": "2026-01-01 00:00:00",
                    "created_since": since,
                },
            )
            self.assertEqual(status, 400)

    def test_changes_param_validation_and_auth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            _seed(db_path, url="https://e.com/a", run_id="r")
            app = create_app(_settings(db_path))
            status, body = _asgi_get(
                app,
                "/v1/articles/changes",
                {"cursor": 1, "updated_since": "2026-01-01 00:00:00"},
            )
            self.assertEqual(status, 400)
            self.assertIn("error", body)
            status, _ = _asgi_get(
                app, "/v1/articles/changes", {"updated_since": "not-a-date"}
            )
            self.assertEqual(status, 400)
            status, _ = _asgi_get(
                app, "/v1/articles/changes", {"after_article_id": "abc"}
            )
            self.assertEqual(status, 400)
            status, _ = _asgi_get(app, "/v1/articles/changes", {"limit": 501})
            self.assertEqual(status, 422)
            auth_app = create_app(_settings(db_path, api_key="secret-key"))
            status, _ = _asgi_get(auth_app, "/v1/articles/changes", {"cursor": 0})
            self.assertEqual(status, 401)
            status, body = _asgi_get(
                auth_app,
                "/v1/articles/changes",
                {"cursor": 0},
                headers={"X-API-Key": "secret-key"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(len(body["data"]), 1)


class RunsAndCompatTests(unittest.TestCase):
    def test_runs_endpoint_returns_ledger_without_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            try:
                news_crawler.create_crawl_run(
                    conn,
                    "run-1",
                    namespace="news",
                    trigger="catch_up",
                    schedule_key="2026-12-30T01:00:00.000Z",
                    missed_slots=["2026-12-29T01:00:00.000Z", "2026-12-29T07:00:00.000Z"],
                    planned_sources=1,
                )
                conn.execute(
                    "INSERT INTO crawl_run_sources (run_id, source, status, list_pages, "
                    "stop_reason, entries_seen, processed, counts_json, attempts, "
                    "error_category, error_summary, duration_ms) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        "run-1",
                        "s",
                        "ok",
                        2,
                        "done",
                        3,
                        3,
                        json.dumps({"ok": 3}),
                        1,
                        None,
                        "",
                        120,
                    ),
                )
                conn.commit()
                conn.close()
                conn = news_crawler.init_db(db_path)
                news_crawler.finalize_crawl_run(
                    conn, "run-1", total={"ok": 3}, exit_code=0
                )
            finally:
                conn.close()
            app = create_app(_settings(db_path))
            status, listing = _asgi_get(app, "/v1/runs")
            self.assertEqual(status, 200)
            self.assertEqual(listing["meta"]["total"], 1)
            run = listing["data"][0]
            self.assertEqual(run["run_id"], "run-1")
            self.assertEqual(run["trigger"], "catch_up")
            self.assertEqual(run["status"], "succeeded")
            self.assertEqual(run["counts"], {"ok": 3})
            self.assertEqual(len(run["missed_slots"]), 2)
            status, detail = _asgi_get(app, "/v1/runs/run-1")
            self.assertEqual(status, 200)
            self.assertEqual(len(detail["sources"]), 1)
            self.assertEqual(detail["sources"][0]["counts"], {"ok": 3})
            status, missing = _asgi_get(app, "/v1/runs/missing")
            self.assertEqual(status, 404)
            self.assertIn("error", missing)

    def test_old_articles_contract_unchanged_and_new_fields_additive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            article_id = _seed(
                db_path,
                url="https://e.com/a",
                title="标题A",
                content="正文A",
                run_id="run-a",
            )
            app = create_app(_settings(db_path))
            status, listing = _asgi_get(
                app, "/v1/articles", {"page_size": 10}, headers={}
            )
            self.assertEqual(status, 200)
            self.assertEqual(set(listing["meta"]), {"page", "page_size", "total", "total_pages", "has_next"})
            row = listing["data"][0]
            for key in (
                "id", "source", "url", "title", "list_title", "author",
                "published_at", "published_at_utc", "published_raw",
                "publish_time_source", "publish_time_raw", "list_publish_time",
                "title_source", "deadline", "deadline_raw", "project_status",
                "timezone", "content", "raw_content", "body_html", "content_length",
                "images", "status", "error", "fetched_at", "updated_at",
            ):
                self.assertIn(key, row)
            self.assertIsNone(row["content"])
            self.assertIsNone(row["raw_content"])
            self.assertIsNone(row["body_html"])
            self.assertIsNotNone(row["analysis_hash"])
            self.assertEqual(row["analysis_hash_version"], "news-analysis-input-v1")
            self.assertIsNotNone(row["body_content_hash"])
            self.assertEqual(row["last_run_id"], "run-a")
            self.assertEqual(row["ingested_event_seq"], 1)
            status, detail = _asgi_get(app, f"/v1/articles/{article_id}")
            self.assertEqual(status, 200)
            self.assertEqual(detail["content"], "正文A")
            self.assertEqual(detail["id"], article_id)
            self.assertEqual(detail["analysis_hash"], row["analysis_hash"])
            timezones: dict[str, str] = {}
            data, _meta = query_articles(
                db_path,
                status="ok",
                source=None,
                published_from=None,
                published_to=None,
                deadline_from=None,
                deadline_to=None,
                q=None,
                page=1,
                page_size=10,
                order="published_desc",
                include_content=False,
                timezones=timezones,
                default_tz="Asia/Shanghai",
            )
            self.assertEqual(data[0]["id"], article_id)
            fetched = get_article(
                db_path, article_id, timezones=timezones, default_tz="Asia/Shanghai"
            )
            assert fetched is not None
            self.assertEqual(fetched["content"], "正文A")
            self.assertEqual(fetched["raw_content"], "")


if __name__ == "__main__":
    unittest.main()
