"""WP10 crawler retention helper tests (offline, stdlib unittest)."""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import news_crawler
import retention

NOW = dt.datetime(2026, 12, 31, tzinfo=dt.timezone.utc)
OLD = "2025-01-01T00:00:00.000Z"
RECENT = "2026-12-20T00:00:00.000Z"


class RetentionMaintenanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = str(self.root / "news.db")
        conn = news_crawler.init_db(self.db)
        try:
            for run_id, status, started in (
                ("run-old-ok", "succeeded", OLD),
                ("run-old-fail", "failed", OLD),
                ("run-old-running", "running", OLD),
                ("run-recent", "succeeded", RECENT),
            ):
                conn.execute(
                    "INSERT INTO crawl_runs (run_id, trigger, started_at, status, "
                    "created_at, updated_at) VALUES (?, 'manual', ?, ?, ?, ?)",
                    (run_id, started, status, started, started),
                )
            for run_id, source in (
                ("run-old-ok", "a"),
                ("run-old-ok", "b"),
                ("run-old-fail", "a"),
                ("run-old-running", "a"),
                ("run-recent", "a"),
            ):
                conn.execute(
                    "INSERT INTO crawl_run_sources (run_id, source, status) "
                    "VALUES (?, ?, 'ok')",
                    (run_id, source),
                )
            for event_id, status, updated, delivered, dead in (
                ("evt-delivered-old", "delivered", OLD, OLD, None),
                ("evt-superseded-old", "superseded", OLD, None, None),
                ("evt-delivered-recent", "delivered", RECENT, RECENT, None),
                ("evt-pending-old", "pending", OLD, None, None),
                ("evt-inflight-old", "inflight", OLD, None, None),
                ("evt-dead-old", "dead", OLD, None, OLD),
            ):
                conn.execute(
                    "INSERT INTO article_outbox (event_id, article_id, source, "
                    "content_hash, hash_version, article_updated_at, change_kind, "
                    "status, created_at, updated_at, delivered_at, dead_at) "
                    "VALUES (?, ?, 'site', 'sha256:x', 'news-analysis-input-v1', "
                    "?, 'created', ?, ?, ?, ?, ?)",
                    (
                        event_id,
                        "aid-" + event_id,
                        updated,
                        status,
                        updated,
                        updated,
                        delivered,
                        dead,
                    ),
                )
            conn.commit()
        finally:
            conn.close()
        trash = self.root / "archive_trash"
        old_dir = trash / "20200101" / "aa" / "article"
        old_dir.mkdir(parents=True)
        (old_dir / "snap.gz").write_bytes(b"a" * 10)
        (old_dir / "snap.gz.meta.json").write_text("{}", encoding="utf-8")
        new_dir = trash / "20261230" / "bb" / "article"
        new_dir.mkdir(parents=True)
        (new_dir / "keep.gz").write_bytes(b"b" * 5)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _count(self, table: str) -> int:
        conn = news_crawler.init_db(self.db)
        try:
            return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        finally:
            conn.close()

    def _file_sha256(self, path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_dry_run_is_read_only_and_outbox_defaults_disabled(self) -> None:
        before = self._file_sha256(Path(self.db))
        report = retention.run_maintenance(self.db, apply=False, now=NOW)
        self.assertFalse(report["applied"])
        self.assertIsNone(report["backup"])
        self.assertEqual(report["crawl_runs"]["runs"], 2)
        self.assertEqual(report["crawl_runs"]["run_sources"], 3)
        self.assertEqual(report["outbox"]["delivered_superseded"], 0)
        self.assertEqual(report["outbox"]["dead"], 0)
        self.assertEqual(report["archive_trash"]["folders"], 1)
        self.assertEqual(report["archive_trash"]["files"], 2)
        self.assertEqual(report["archive_trash"]["bytes"], 12)
        self.assertEqual(self._count("crawl_runs"), 4)
        self.assertEqual(self._count("crawl_run_sources"), 5)
        self.assertEqual(self._count("article_outbox"), 6)
        self.assertEqual(self._file_sha256(Path(self.db)), before)
        self.assertTrue((self.root / "archive_trash" / "20200101").is_dir())
        # SQLite WAL read-only connections may create/use -shm and an empty
        # -wal sidecar for shared-memory locking; the main DB bytes stay intact.
        # The URI must still reject writes.
        ro = retention._connect(self.db, read_only=True)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                ro.execute("DELETE FROM crawl_runs")
        finally:
            ro.close()

    def test_apply_requires_confirmation_and_creates_restorable_backup(self) -> None:
        before = self._file_sha256(Path(self.db))
        with self.assertRaises(ValueError):
            retention.run_maintenance(self.db, apply=True, now=NOW)
        self.assertEqual(self._count("crawl_runs"), 4)
        self.assertEqual(self._count("article_outbox"), 6)
        self.assertEqual(self._file_sha256(Path(self.db)), before)
        self.assertEqual(list(self.root.glob("*.bak")), [])

        report = retention.run_maintenance(self.db, apply=True, confirm=True, now=NOW)
        self.assertTrue(report["applied"])
        backup = Path(str(report["backup"]))
        self.assertTrue(backup.is_file())
        self.assertTrue(backup.name.startswith("news.db.retention-"))
        # Backup is taken before deletion: it still has all pre-apply rows.
        backup_conn = sqlite3.connect(str(backup))
        try:
            self.assertEqual(
                backup_conn.execute("SELECT COUNT(*) FROM crawl_runs").fetchone()[0], 4
            )
            self.assertEqual(
                backup_conn.execute("SELECT COUNT(*) FROM article_outbox").fetchone()[0],
                6,
            )
        finally:
            backup_conn.close()
        self.assertEqual(report["crawl_runs"]["runs"], 2)
        self.assertEqual(report["crawl_runs"]["run_sources"], 3)
        conn = news_crawler.init_db(self.db)
        try:
            run_ids = {
                str(row[0])
                for row in conn.execute("SELECT run_id FROM crawl_runs")
            }
            source_runs = {
                str(row[0])
                for row in conn.execute("SELECT run_id FROM crawl_run_sources")
            }
        finally:
            conn.close()
        self.assertEqual(run_ids, {"run-old-running", "run-recent"})
        self.assertEqual(source_runs, {"run-old-running", "run-recent"})
        self.assertFalse((self.root / "archive_trash" / "20200101").exists())
        self.assertTrue(
            (
                self.root
                / "archive_trash"
                / "20261230"
                / "bb"
                / "article"
                / "keep.gz"
            ).is_file()
        )
        # Existing backup paths are never overwritten.
        with self.assertRaises(FileExistsError):
            retention.run_maintenance(
                self.db,
                apply=True,
                confirm=True,
                backup_to=backup,
                now=NOW,
            )

    def test_outbox_requires_explicit_windows_and_keeps_active_rows(self) -> None:
        dry = retention.run_maintenance(
            self.db,
            apply=False,
            now=NOW,
            outbox_delivered_days=90,
            outbox_dead_days=90,
            crawl_runs_days=0,
            archive_trash_days=0,
        )
        self.assertEqual(dry["outbox"]["delivered_superseded"], 2)
        self.assertEqual(dry["outbox"]["dead"], 1)
        self.assertEqual(self._count("article_outbox"), 6)

        delivered_only = retention.run_maintenance(
            self.db,
            apply=True,
            confirm=True,
            backup_to=self.root / "backup-delivered.db",
            now=NOW,
            outbox_delivered_days=90,
            outbox_dead_days=0,
            crawl_runs_days=0,
            archive_trash_days=0,
        )
        self.assertEqual(delivered_only["outbox"]["delivered_superseded"], 2)
        self.assertEqual(delivered_only["outbox"]["dead"], 0)
        conn = news_crawler.init_db(self.db)
        try:
            remaining = {
                str(row[0])
                for row in conn.execute("SELECT event_id FROM article_outbox")
            }
        finally:
            conn.close()
        self.assertEqual(
            remaining,
            {
                "evt-delivered-recent",
                "evt-pending-old",
                "evt-inflight-old",
                "evt-dead-old",
            },
        )

        dead_only = retention.run_maintenance(
            self.db,
            apply=True,
            confirm=True,
            backup_to=self.root / "backup-dead.db",
            now=NOW,
            outbox_delivered_days=0,
            outbox_dead_days=90,
            crawl_runs_days=0,
            archive_trash_days=0,
        )
        self.assertEqual(dead_only["outbox"]["dead"], 1)
        remaining_after = self._count("article_outbox")
        self.assertEqual(remaining_after, 3)

    def test_cli_defaults_to_dry_run_and_requires_yes_for_apply(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = retention.main(
                [
                    "--db",
                    self.db,
                    "--now",
                    NOW.isoformat(),
                    "--archive-trash-days",
                    "0",
                ]
            )
        self.assertEqual(code, 0)
        report = json.loads(out.getvalue())
        self.assertFalse(report["applied"])
        self.assertIsNone(report["backup"])
        self.assertEqual(self._count("crawl_runs"), 4)

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rejected = retention.main(
                [
                    "--db",
                    self.db,
                    "--now",
                    NOW.isoformat(),
                    "--apply",
                    "--archive-trash-days",
                    "0",
                ]
            )
        self.assertEqual(rejected, 2)
        self.assertIn("--yes", err.getvalue())
        self.assertEqual(self._count("crawl_runs"), 4)

        backup = self.root / "cli-backup.db"
        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2):
            code2 = retention.main(
                [
                    "--db",
                    self.db,
                    "--now",
                    NOW.isoformat(),
                    "--apply",
                    "--yes",
                    "--backup-to",
                    str(backup),
                    "--outbox-delivered-days",
                    "90",
                    "--outbox-dead-days",
                    "90",
                    "--archive-trash-days",
                    "0",
                ]
            )
        self.assertEqual(code2, 0)
        report2 = json.loads(out2.getvalue())
        self.assertTrue(report2["applied"])
        self.assertEqual(report2["backup"], str(backup))
        self.assertTrue(backup.is_file())
        self.assertEqual(report2["crawl_runs"]["runs"], 2)
        self.assertEqual(self._count("crawl_runs"), 2)
        self.assertEqual(self._count("article_outbox"), 3)

    def test_cli_missing_database_returns_two_without_creating_file(self) -> None:
        missing = self.root / "missing.db"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = retention.main(["--db", str(missing)])
        self.assertEqual(code, 2)
        self.assertFalse(missing.exists())
        self.assertIn("error", err.getvalue())


    def test_apply_rejects_backup_sidecars_and_archive_trash_targets(self) -> None:
        for suffix in ("-wal", "-shm", "-journal"):
            target = Path(self.db + suffix)
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                retention.run_maintenance(
                    self.db,
                    apply=True,
                    confirm=True,
                    backup_to=target,
                    now=NOW,
                    archive_trash_days=0,
                )
            self.assertEqual(self._count("crawl_runs"), 4)
            self.assertEqual(self._count("article_outbox"), 6)

        trash_target = self.root / "archive_trash" / "20200101" / "backup.db"
        with self.assertRaises(ValueError):
            retention.run_maintenance(
                self.db,
                apply=True,
                confirm=True,
                backup_to=trash_target,
                now=NOW,
            )
        self.assertFalse(trash_target.exists())
        self.assertEqual(self._count("crawl_runs"), 4)
        self.assertTrue((self.root / "archive_trash" / "20200101").is_dir())

        sidecar = Path(self.db + "-wal")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = retention.main(
                [
                    "--db",
                    self.db,
                    "--now",
                    NOW.isoformat(),
                    "--apply",
                    "--yes",
                    "--backup-to",
                    str(sidecar),
                    "--archive-trash-days",
                    "0",
                ]
            )
        self.assertEqual(code, 2)
        self.assertEqual(self._count("crawl_runs"), 4)
        self.assertNotIn(str(sidecar), err.getvalue())

        trash_err = io.StringIO()
        with contextlib.redirect_stderr(trash_err):
            code2 = retention.main(
                [
                    "--db",
                    self.db,
                    "--now",
                    NOW.isoformat(),
                    "--apply",
                    "--yes",
                    "--backup-to",
                    str(trash_target),
                    "--archive-trash-days",
                    "0",
                ]
            )
        self.assertEqual(code2, 2)
        self.assertEqual(self._count("crawl_runs"), 4)
        self.assertNotIn(str(trash_target), trash_err.getvalue())
        self.assertFalse(trash_target.exists())

    def test_failure_after_backup_reports_backup_and_preserves_data(self) -> None:
        direct_backup = self.root / "direct-failure-backup.db"
        with mock.patch.object(
            retention, "prune_crawl_runs", side_effect=RuntimeError("boom")
        ):
            with self.assertRaises(retention.MaintenanceError) as caught:
                retention.run_maintenance(
                    self.db,
                    apply=True,
                    confirm=True,
                    backup_to=direct_backup,
                    now=NOW,
                    archive_trash_days=0,
                )
        self.assertEqual(caught.exception.backup, str(direct_backup))
        self.assertTrue(retention._verify_backup(direct_backup))
        self.assertEqual(self._count("crawl_runs"), 4)
        self.assertEqual(self._count("article_outbox"), 6)
        self.assertTrue((self.root / "archive_trash" / "20200101").is_dir())

        cli_backup = self.root / "cli-failure-backup.db"
        err = io.StringIO()
        with mock.patch.object(
            retention, "prune_crawl_runs", side_effect=RuntimeError("boom")
        ), contextlib.redirect_stderr(err):
            code = retention.main(
                [
                    "--db",
                    self.db,
                    "--now",
                    NOW.isoformat(),
                    "--apply",
                    "--yes",
                    "--backup-to",
                    str(cli_backup),
                    "--archive-trash-days",
                    "0",
                ]
            )
        self.assertEqual(code, 2)
        payload = json.loads(err.getvalue())
        self.assertEqual(payload["backup"], str(cli_backup))
        self.assertIn("清理失败", payload["error"])
        self.assertTrue(cli_backup.is_file())
        self.assertTrue(retention._verify_backup(cli_backup))
        self.assertEqual(self._count("crawl_runs"), 4)
        self.assertEqual(self._count("article_outbox"), 6)
        self.assertTrue((self.root / "archive_trash" / "20200101").is_dir())

    def test_backup_verification_runs_before_and_after_deletion(self) -> None:
        backup = self.root / "verify-backup.db"
        with mock.patch.object(retention, "_verify_backup", return_value=False):
            with self.assertRaises(retention.MaintenanceError) as caught:
                retention.run_maintenance(
                    self.db,
                    apply=True,
                    confirm=True,
                    backup_to=backup,
                    now=NOW,
                )
        self.assertEqual(caught.exception.backup, str(backup))
        self.assertTrue(backup.is_file())
        self.assertEqual(self._count("crawl_runs"), 4)
        self.assertTrue((self.root / "archive_trash" / "20200101").is_dir())

        post_backup = self.root / "post-verify-backup.db"
        with mock.patch.object(
            retention, "_verify_backup", side_effect=[True, False]
        ):
            with self.assertRaises(retention.MaintenanceError) as post_caught:
                retention.run_maintenance(
                    self.db,
                    apply=True,
                    confirm=True,
                    backup_to=post_backup,
                    now=NOW,
                    archive_trash_days=0,
                )
        self.assertEqual(post_caught.exception.backup, str(post_backup))
        self.assertEqual(self._count("crawl_runs"), 2)


if __name__ == "__main__":
    unittest.main()
