"""WP8 minimal security hardening regressions: archive nosniff + config backup chmod 0600."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import article_archive
import news_crawler
from news_api import config_store
from news_api.app import create_app
from news_api.settings import Settings


def _asgi_raw(app, path: str):
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "root_path": "",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "state": {},
    }
    messages = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    asyncio.run(app(scope, receive, send))
    status = int(messages[0]["status"])
    headers = {}
    for key, value in messages[0].get("headers", []):
        headers[key.decode("latin-1").lower()] = value.decode("latin-1")
    body = b"".join(m.get("body", b"") for m in messages if m.get("type") == "http.response.body")
    return status, headers, body


class ArchiveDownloadHardeningTest(unittest.TestCase):
    def test_archive_download_sets_nosniff_and_keeps_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db_path)
            try:
                article_id = news_crawler.save_article(
                    conn,
                    "s",
                    "https://example.invalid/a",
                    title="t",
                    publish_time="2026-12-30 10:00:00",
                    timezone="Asia/Shanghai",
                    content="body",
                    status="ok",
                )
                payload = "<html><body>safe archive</body></html>"
                article_archive.archive_article(
                    conn,
                    article_id=article_id,
                    source="s",
                    url="https://example.invalid/a",
                    payload=payload,
                    kind="raw_html",
                    db_path=db_path,
                )
            finally:
                conn.close()
            archive_id = article_archive.list_archives(db_path, article_id)[0]["id"]
            app = create_app(
                Settings(
                    db_path=db_path,
                    config_path=str(Path(tmp) / "missing-sources.json"),
                    api_key=None,
                )
            )
            status, headers, body = _asgi_raw(app, f"/v1/archives/{archive_id}")
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("x-content-type-options"), "nosniff")
            self.assertEqual(body.decode("utf-8"), payload)


class ConfigBackupHardeningTest(unittest.TestCase):
    def test_config_backup_is_chmod_0600(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "sources.local.json"
            cfg.write_text(json.dumps({"workers": 1, "sources": []}), encoding="utf-8")
            backups = Path(tmp) / "backups"
            with mock.patch.dict(os.environ, {"NEWS_BACKUP_DIR": str(backups)}):
                with mock.patch.object(config_store.os, "chmod") as chmod_mock:
                    config_store.create_site(
                        cfg,
                        {
                            "name": "site-a",
                            "list_url": "https://example.com/list",
                            "item_xpath": "//article",
                        },
                    )
            backup_files = list(backups.glob("sources_local_*.json"))
            self.assertEqual(len(backup_files), 1)
            chmod_calls = [
                (Path(call.args[0]), call.args[1])
                for call in chmod_mock.call_args_list
                if len(call.args) >= 2
            ]
            # Each generated backup must be the chmod target with 0600; only
            # checking the mode would accept chmod(源配置, 0o600) by mistake.
            for backup_path in backup_files:
                self.assertIn((backup_path, 0o600), chmod_calls)
            self.assertFalse(
                any(
                    target.resolve() == cfg.resolve() and mode == 0o600
                    for target, mode in chmod_calls
                ),
                chmod_calls,
            )


if __name__ == "__main__":
    unittest.main()
