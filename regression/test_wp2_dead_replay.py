"""WP2 crawler side: dead observability, classified 4xx, immutable seq and replay.

Covers design matrix T-DEAD-01..09 (crawler) with local mock servers only.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

import news_crawler
import outbox
from regression import wp2_test_helpers as h


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    parser = news_crawler.build_parser()
    args = parser.parse_args(argv)
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = int(args.func(args) or 0)
    return code, stdout.getvalue(), stderr.getvalue()


NOW = dt.datetime(2026, 2, 1, tzinfo=dt.timezone.utc)


class DeadObservabilityTests(unittest.TestCase):
    def test_tdead_01_dead_fields_for_all_dead_paths_and_observable_views(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            aid = h.seed(db, url="https://e.com/a", title="标题甲", content="正文秘密-401")
            server.post_handler = lambda payload, raw: (401, {}, {"code": 401, "msg": "no"})
            outbox.drain_outbox(db, h.make_config(server.url(), max_attempts=5), now=NOW)
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "dead")
            self.assertEqual(row["last_error_code"], "http_401")
            self.assertEqual(row["last_error_kind"], "fixable")
            self.assertEqual(row["last_http_status"], 401)
            self.assertIsNotNone(row["dead_at"])
            self.assertIsNotNone(row["first_attempt_at"])
            self.assertGreater(row["payload_bytes"], 0)
            self.assertIn("401", row["last_error_summary"] or "dead")
            # observable fields only; no body/title/url leak
            dead_list = outbox.list_dead_events(db)
            self.assertEqual(len(dead_list), 1)
            self.assertEqual(set(dead_list[0]), set(outbox.DEAD_OBSERVABLE_FIELDS))
            blob = json.dumps(dead_list, ensure_ascii=False)
            for forbidden in ("正文秘密", "标题甲", "https://e.com"):
                self.assertNotIn(forbidden, blob)
            summary = outbox.outbox_summary(db, now=NOW + dt.timedelta(hours=1))
            self.assertEqual(summary["status_counts"]["dead"], 1)
            self.assertEqual(summary["dead_by_kind"], {"fixable": 1})
            self.assertEqual(summary["dead_by_code"], {"http_401": 1})
            self.assertEqual(summary["recent_dead_24h"], 1)
            self.assertEqual(summary["route_active"], 0)
            self.assertIsNone(summary["last_gate"])
            self.assertEqual(aid, row["article_id"])

        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            event_id = h.rows(db)[0]["event_id"]
            server.post_handler = lambda payload, raw: (
                200,
                {},
                {
                    "code": 0,
                    "msg": "ok",
                    "data": {
                        "results": [
                            {
                                "event_id": event_id,
                                "status": "rejected",
                                "reason": "hash_mismatch",
                            }
                        ]
                    },
                },
            )
            summary = outbox.drain_outbox(db, h.make_config(server.url()))
            row = h.rows(db)[0]
            self.assertEqual(summary["dead_by_kind"]["permanent"], 1)
            self.assertEqual(row["last_error_code"], "rejected_hash_mismatch")
            self.assertEqual(row["last_error_kind"], "permanent")
            self.assertEqual(row["last_http_status"], 200)
            self.assertIsNotNone(row["dead_at"])

        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            server.post_handler = lambda payload, raw: (500, {}, {"code": 500})
            cfg = h.make_config(server.url(), max_attempts=2)
            first = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(first["retried"], 1)
            second = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=10))
            self.assertEqual(second["dead"], 1)
            row = h.rows(db)[0]
            self.assertEqual(row["last_error_code"], "http_500")
            self.assertEqual(row["last_error_kind"], "retryable_exhausted")
            self.assertEqual(row["last_http_status"], 500)
            self.assertIsNotNone(row["dead_at"])

    def test_outbox_summary_ages_and_last_gate_and_local_dead(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight():
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/p", title="p", content="p")
            h.seed(db, url="https://e.com/d", title="d", content="d")
            h.seed(db, url="https://e.com/x", title="x", content="x")
            # first article local dead via hard limit; keep others pending
            h.execute(db, "UPDATE article_outbox SET created_at = ? WHERE seq = 1",
                      ("2026-01-31T22:30:00.000Z",))
            h.execute(
                db,
                "UPDATE scheduler_state SET last_outbox_readiness_json = ? WHERE job_name = 'crawl'",
                (json.dumps({"ready": False, "checked_at": "2026-01-31T23:00:00.000Z",
                             "reasons": ["stage_queue_mode_not_worker"]}),),
            )
            if not h.rows(db, "scheduler_state", order="job_name"):
                h.execute(
                    db,
                    "INSERT INTO scheduler_state (job_name, updated_at, last_outbox_readiness_json) "
                    "VALUES ('crawl', ?, ?)",
                    ("2026-01-31T23:00:00.000Z", json.dumps({"ready": True, "reasons": []})),
                )
            summary = outbox.outbox_summary(db, now=NOW)
            self.assertEqual(summary["status_counts"]["pending"], 3)
            self.assertEqual(summary["oldest_pending_age_seconds"], 5400)
            self.assertIsNotNone(summary["last_gate"])
            self.assertNotIn("test-key", json.dumps(summary))

    def test_local_hard_limit_double_size_and_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", title="a", content="x" * 3000)
            summary = outbox.drain_outbox(
                db, h.make_config(server.url(), max_batch_bytes=4096, max_event_bytes=2048)
            )
            self.assertEqual(summary["dead"], 1)
            self.assertEqual(summary["dead_by_kind"]["permanent"], 1)
            self.assertEqual(summary["dead_by_code"], {"event_too_large": 1})
            row = h.rows(db)[0]
            self.assertEqual(row["last_error_code"], "event_too_large")
            self.assertEqual(row["last_error_kind"], "permanent")
            self.assertIsNone(row["last_http_status"])
            self.assertGreater(row["payload_bytes"], 2048)
            self.assertIsNotNone(row["dead_at"])


    def test_invalid_namespace_local_dead_has_fields_and_summary_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", content="namespace body")
            h.execute(db, "UPDATE article_outbox SET namespace = ? WHERE seq = 1", ("bad namespace!",))
            summary = outbox.drain_outbox(db, h.make_config(server.url()))
            self.assertEqual(summary["errors"], [])
            self.assertEqual(summary["dead"], 1)
            self.assertEqual(summary["dead_by_kind"], {"fixable": 0, "permanent": 1, "retryable_exhausted": 0})
            self.assertEqual(summary["dead_by_code"], {"invalid_namespace": 1})
            self.assertEqual(server.requests, [])
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "dead")
            self.assertEqual(row["last_error_code"], "invalid_namespace")
            self.assertEqual(row["last_error_kind"], "permanent")
            self.assertIsNotNone(row["dead_at"])
            self.assertIsNotNone(row["payload_bytes"])
            self.assertGreater(row["payload_bytes"], 0)
            self.assertIsNone(row["last_http_status"])
            self.assertIsNotNone(row["last_error_summary"])


class ReplayTests(unittest.TestCase):
    def _make_dead_401(self, db: str, server: h.MockInsight, *, content: str = "正文") -> str:
        h.seed(db, content=content)
        server.post_handler = lambda payload, raw: (401, {}, {"code": 401, "msg": "no"})
        outbox.drain_outbox(db, h.make_config(server.url(), max_attempts=5))
        return str(h.rows(db)[0]["event_id"])

    def test_tdead_02_dry_run_replay_and_list_dead_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            event_id = self._make_dead_401(db, server)
            before = h.rows(db)
            posts_before = len(server.requests)
            plan = outbox.plan_replay_dead(db, event_ids=[event_id])
            self.assertTrue(plan["dry_run"])
            self.assertEqual(plan["planned"][0]["event_id"], event_id)
            self.assertTrue(plan["planned"][0]["snapshot_matches"])
            self.assertEqual(plan["planned"][0]["action"], "requeue")
            code, stdout, _stderr = _run_cli(
                ["drain-outbox", "--db", db, "--replay-dead", "--dry-run", "--event-id", event_id]
            )
            self.assertEqual(code, 0)
            cli_plan = json.loads(stdout)
            self.assertTrue(cli_plan["dry_run"])
            self.assertEqual(cli_plan["planned"][0]["event_id"], event_id)
            code, stdout, _ = _run_cli(["drain-outbox", "--db", db, "--list-dead"])
            self.assertEqual(code, 0)
            listed = json.loads(stdout)
            self.assertEqual(listed["count"], 1)
            self.assertEqual(listed["dead"][0]["event_id"], event_id)
            self.assertEqual(h.rows(db), before)
            self.assertEqual(len(server.requests), posts_before)

    def test_tdead_03_targeted_event_id_replay_minimal_scope_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            for name in ("dead-1", "dead-2", "dead-3", "pending", "delivered"):
                h.seed(db, url=f"https://e.com/{name}", title=name, content=f"c-{name}")

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                results = []
                for event in payload.get("events", []):
                    title = event["article"]["title"]
                    if title.startswith("dead"):
                        results.append({"event_id": event["event_id"], "status": "rejected",
                                        "reason": "unsupported_hash_version"})
                    elif title == "pending":
                        results.append({"event_id": event["event_id"], "status": "retryable",
                                        "reason": "temporary"})
                    else:
                        results.append({"event_id": event["event_id"], "status": "accepted"})
                return 200, {}, {"code": 0, "msg": "ok", "data": {"results": results}}

            server.post_handler = handler
            summary = outbox.drain_outbox(db, h.make_config(server.url(), max_attempts=3))
            self.assertEqual((summary["dead"], summary["retried"], summary["delivered"]), (3, 1, 1))
            dead_rows = [r for r in h.rows(db) if r["status"] == "dead"]
            self.assertEqual(len(dead_rows), 3)
            dead_rows.sort(key=lambda r: r["seq"])
            d1, d2, d3 = [r["event_id"] for r in dead_rows]
            pending_row = next(r for r in h.rows(db) if r["status"] == "pending")
            delivered_row = next(r for r in h.rows(db) if r["status"] == "delivered")
            # keep pending not due during later drains
            h.execute(db, "UPDATE article_outbox SET next_attempt_at = ? WHERE event_id = ?",
                      ("2099-01-01T00:00:00.000Z", pending_row["event_id"]))

            # no event-id and no --all-dead -> exit 2, no mutations
            before = h.rows(db)
            code, _stdout, stderr = _run_cli(["drain-outbox", "--db", db, "--replay-dead"])
            self.assertEqual(code, 2)
            self.assertIn("--event-id", stderr)
            self.assertEqual(h.rows(db), before)

            plan_all = outbox.plan_replay_dead(db, all_dead=True)
            self.assertEqual({p["event_id"] for p in plan_all["planned"]}, {d1, d2, d3})

            # requeue D1 only via library
            res1 = outbox.replay_dead_events(db, event_ids=[d1], dry_run=False, now=NOW)
            self.assertEqual(res1["requeued"], 1)
            rows_by_id = {r["event_id"]: r for r in h.rows(db)}
            self.assertEqual(rows_by_id[d1]["status"], "pending")
            self.assertEqual(rows_by_id[d1]["attempts"], 0)
            self.assertEqual(rows_by_id[d1]["replay_count"], 1)
            self.assertEqual(rows_by_id[d1]["last_replay_at"],
                             "2026-02-01T00:00:00.000Z")
            self.assertIsNone(rows_by_id[d1]["dead_at"])
            self.assertEqual(rows_by_id[d1]["last_error_code"],
                             "rejected_unsupported_hash_version")
            self.assertEqual(rows_by_id[d2]["status"], "dead")
            self.assertEqual(rows_by_id[d2]["replay_count"], 0)
            self.assertEqual(rows_by_id[d3]["status"], "dead")
            self.assertEqual(rows_by_id[pending_row["event_id"]]["status"], "pending")
            self.assertEqual(rows_by_id[pending_row["event_id"]]["replay_count"], 0)
            self.assertEqual(rows_by_id[delivered_row["event_id"]]["status"], "delivered")
            # park D1 so only the CLI-replayed D3 is drained below
            h.execute(db, "UPDATE article_outbox SET next_attempt_at = ? WHERE event_id = ?",
                      ("2099-01-01T00:00:00.000Z", d1))

            code, stdout, _ = _run_cli(
                ["drain-outbox", "--db", db, "--replay-dead", "--event-id", d2, "--requeue-only"]
            )
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(stdout)["requeued"], 1)
            h.execute(db, "UPDATE article_outbox SET next_attempt_at = ? WHERE event_id = ?",
                      ("2099-01-01T00:00:00.000Z", d2))

            posted: list[str] = []
            server.requests.clear()

            def handler_ok(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                posted.extend(e["event_id"] for e in payload.get("events", []))
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler_ok
            code, stdout, _ = _run_cli(
                ["drain-outbox", "--db", db, "--replay-dead", "--event-id", d3,
                 "--insight-url", server.url(), "--event-schema", "v1"]
            )
            self.assertEqual(code, 0)
            out = json.loads(stdout)
            self.assertEqual(out["requeued"], 1)
            self.assertEqual(out["drain"]["delivered"], 1)
            self.assertEqual(posted, [d3])
            rows_by_id = {r["event_id"]: r for r in h.rows(db)}
            self.assertEqual(rows_by_id[d3]["status"], "delivered")
            self.assertEqual(rows_by_id[d3]["replay_count"], 1)
            self.assertEqual(rows_by_id[d3]["attempts"], 1)
            self.assertEqual(rows_by_id[d1]["status"], "pending")
            self.assertEqual(rows_by_id[d2]["status"], "pending")
            self.assertEqual(rows_by_id[delivered_row["event_id"]]["replay_count"], 0)

    def test_tdead_04_replay_idempotent_same_event_and_no_duplicate_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            event_id = self._make_dead_401(db, server)
            original = h.rows(db)[0]
            self.assertEqual(len(server.requests), 1)
            server.requests.clear()

            def duplicate_handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                return 200, {}, {
                    "code": 0,
                    "msg": "ok",
                    "data": {
                        "results": [
                            {"event_id": e["event_id"], "status": "duplicate",
                             "reason": "duplicate_seq_generation"}
                            for e in payload.get("events", [])
                        ]
                    },
                }

            server.post_handler = duplicate_handler
            self.assertEqual(
                outbox.replay_dead_events(db, event_ids=[event_id], dry_run=False, now=NOW)["requeued"],
                1,
            )
            drained = outbox.drain_outbox(db, h.make_config(server.url()), now=NOW)
            self.assertEqual(drained["delivered"], 1)
            self.assertEqual(len(server.requests), 1)
            event = server.requests[0]["body"]["events"][0]
            self.assertEqual(event["event_id"], original["event_id"])
            self.assertEqual(event["outbox_seq"], original["seq"])
            self.assertEqual(event["content_hash"], original["content_hash"])
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "delivered")
            self.assertEqual(row["replay_count"], 1)
            self.assertEqual(row["attempts"], 1)
            self.assertIsNone(row["dead_at"])
            # repeated replay is a no-op (already delivered)
            plan = outbox.plan_replay_dead(db, event_ids=[event_id])
            self.assertEqual(plan["planned"], [])
            self.assertEqual(plan["skipped"][0]["reason"], "not_dead")
            again = outbox.replay_dead_events(db, event_ids=[event_id], dry_run=False, now=NOW)
            self.assertEqual(again["requeued"], 0)
            self.assertEqual(len(server.requests), 1)
            self.assertEqual(h.rows(db)[0]["replay_count"], 1)

    def test_tdead_05_replay_skips_changed_snapshot_and_not_ok_article(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            event_id = self._make_dead_401(db, server, content="旧正文")
            before = h.rows(db)[0]
            h.execute(db, "UPDATE articles SET content = ?, raw_content = ? WHERE article_id = ?",
                      ("新正文", "新正文", before["article_id"]))
            plan = outbox.plan_replay_dead(db, event_ids=[event_id])
            self.assertEqual(plan["planned"], [])
            self.assertEqual(plan["skipped"][0]["reason"], "skipped_snapshot_changed")
            res = outbox.replay_dead_events(db, event_ids=[event_id], dry_run=False, now=NOW)
            self.assertEqual(res["requeued"], 0)
            self.assertEqual(res["skipped"][0]["reason"], "skipped_snapshot_changed")
            after = h.rows(db)[0]
            self.assertEqual(after["status"], "dead")
            self.assertEqual(after["seq"], before["seq"])
            self.assertEqual(after["event_id"], before["event_id"])
            self.assertEqual(after["content_hash"], before["content_hash"])
            self.assertEqual(len(h.rows(db)), 1)
            self.assertEqual(len(server.requests), 1)
            h.execute(db, "UPDATE articles SET status = 'error' WHERE article_id = ?",
                      (before["article_id"],))
            self.assertEqual(
                outbox.plan_replay_dead(db, event_ids=[event_id])["skipped"][0]["reason"],
                "skipped_article_not_ok",
            )
            missing = outbox.plan_replay_dead(db, event_ids=["does-not-exist"])
            self.assertEqual(missing["skipped"][0]["reason"], "not_found")

    def test_tdead_06_conflict_and_too_large_replay_behaviour(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            event_id = h.rows(db)[0]["event_id"]
            server.post_handler = lambda payload, raw: (
                200, {}, {
                    "code": 0, "msg": "ok",
                    "data": {"results": [{"event_id": event_id, "status": "conflict",
                                          "reason": "outbox_seq_content_conflict"}]},
                },
            )
            outbox.drain_outbox(db, h.make_config(server.url()))
            dead = h.rows(db)[0]
            self.assertEqual(dead["last_error_code"], "seq_content_conflict")
            self.assertEqual(dead["last_error_kind"], "permanent")
            plan = outbox.plan_replay_dead(db, event_ids=[event_id])
            self.assertTrue(plan["planned"][0]["requires_new_seq"])
            outbox.replay_dead_events(db, event_ids=[event_id], dry_run=False, now=NOW)
            again = outbox.drain_outbox(db, h.make_config(server.url()), now=NOW)
            self.assertEqual(again["dead"], 1)
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "dead")
            self.assertEqual(row["last_error_code"], "seq_content_conflict")
            self.assertEqual(row["seq"], dead["seq"])
            self.assertEqual(row["event_id"], dead["event_id"])
            self.assertEqual(row["replay_count"], 1)

        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db, content="x" * 3000)
            small = h.make_config(server.url(), max_batch_bytes=4096, max_event_bytes=2048)
            outbox.drain_outbox(db, small, now=NOW)
            dead = h.rows(db)[0]
            self.assertEqual(dead["last_error_code"], "event_too_large")
            self.assertEqual(len(server.requests), 0)
            outbox.replay_dead_events(db, event_ids=[dead["event_id"]], dry_run=False, now=NOW)
            still = outbox.drain_outbox(db, small, now=NOW)
            self.assertEqual(still["dead"], 1)
            self.assertEqual(len(server.requests), 0)
            self.assertEqual(h.rows(db)[0]["status"], "dead")
            big = h.make_config(server.url(), max_batch_bytes=8192, max_event_bytes=8192)
            outbox.replay_dead_events(db, event_ids=[dead["event_id"]], dry_run=False, now=NOW)
            ok = outbox.drain_outbox(db, big, now=NOW)
            self.assertEqual(ok["delivered"], 1)
            self.assertEqual(len(server.requests), 1)
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "delivered")
            self.assertEqual(row["seq"], dead["seq"])
            self.assertEqual(row["event_id"], dead["event_id"])
            self.assertEqual(row["replay_count"], 2)

    def test_tdead_07_concurrent_replay_cas_only_one_requeue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            event_id = self._make_dead_401(db, server)
            barrier = threading.Barrier(2)
            results: list[dict[str, Any]] = []

            def worker() -> None:
                barrier.wait(timeout=10)
                results.append(
                    outbox.replay_dead_events(db, event_ids=[event_id], dry_run=False, now=NOW)
                )

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=15)
            self.assertEqual(len(results), 2)
            self.assertEqual(sorted(r["requeued"] for r in results), [0, 1])
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["replay_count"], 1)
            loser = next(r for r in results if r["requeued"] == 0)
            self.assertTrue(any(s["reason"] == "not_dead" for s in loser["skipped"]))


class ReplayDrainScopeTests(unittest.TestCase):
    def test_replay_dead_default_drain_is_regular_drain_with_all_due_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/dead", title="dead", content="dead content")
            h.seed(db, url="https://e.com/pending", title="pending", content="pending content")
            rows = h.rows(db)
            dead_id = rows[0]["event_id"]
            pending_event_id = rows[1]["event_id"]

            def initial_handler(
                payload: dict[str, Any], raw: bytes
            ) -> tuple[int, dict[str, str], Any]:
                results = []
                for event in payload.get("events", []):
                    if event["event_id"] == dead_id:
                        results.append(
                            {"event_id": dead_id, "status": "rejected",
                             "reason": "unsupported_hash_version"}
                        )
                    else:
                        results.append(
                            {"event_id": event["event_id"], "status": "retryable",
                             "reason": "temporary"}
                        )
                return 200, {}, {"code": 0, "msg": "ok", "data": {"results": results}}

            server.post_handler = initial_handler
            summary = outbox.drain_outbox(db, h.make_config(server.url(), max_attempts=5))
            self.assertEqual((summary["dead"], summary["retried"]), (1, 1))
            # 另一条 pending 置为到期，模拟库中已有的其它待发事件
            h.execute(
                db,
                "UPDATE article_outbox SET next_attempt_at = NULL, attempts = 0 WHERE event_id = ?",
                (pending_event_id,),
            )
            server.requests.clear()
            server.post_handler = None
            code, stdout, _ = _run_cli(
                [
                    "drain-outbox", "--db", db, "--replay-dead", "--event-id", dead_id,
                    "--insight-url", server.url(), "--event-schema", "v1",
                ]
            )
            self.assertEqual(code, 0)
            out = json.loads(stdout)
            self.assertEqual(out["requeued"], 1)
            self.assertEqual(out["drain_scope"], "all_due_pending")
            self.assertEqual(out["drain"]["delivered"], 2)
            sent_ids = {
                e["event_id"] for req in server.requests for e in req["body"]["events"]
            }
            self.assertEqual(sent_ids, {dead_id, pending_event_id})
            statuses = {r["event_id"]: r["status"] for r in h.rows(db)}
            self.assertEqual(statuses[dead_id], "delivered")
            self.assertEqual(statuses[pending_event_id], "delivered")


class FourXxClassificationTests(unittest.TestCase):
    def _drain_status(
        self,
        status: int,
        *,
        body: Any = None,
        headers: dict[str, str] | None = None,
        max_attempts: int = 3,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            event_id = h.rows(db)[0]["event_id"]
            payload_body = body
            if callable(body):
                payload_body = body(event_id)
            if payload_body is None:
                payload_body = {"code": status, "msg": "rejected"}
            server.post_handler = lambda payload, raw: (status, headers or {}, payload_body)
            summary = outbox.drain_outbox(
                db, h.make_config(server.url(), max_attempts=max_attempts), now=NOW
            )
            return summary, h.rows(db)[0], {"event_id": event_id, "server": server}

    def test_tdead_08_http_status_classification_matrix(self) -> None:
        for status, expected_kind in (
            (400, "permanent"),
            (401, "fixable"),
            (403, "fixable"),
            (404, "fixable"),
            (405, "fixable"),
            (402, "fixable"),
            (406, "fixable"),
            (410, "fixable"),
            (411, "fixable"),
            (415, "fixable"),
            (418, "fixable"),
            (423, "fixable"),
            (451, "fixable"),
        ):
            with self.subTest(status=status):
                summary, row, _ = self._drain_status(status, max_attempts=5)
                self.assertEqual(row["status"], "dead")
                self.assertEqual(row["last_error_code"], f"http_{status}")
                self.assertEqual(row["last_error_kind"], expected_kind)
                self.assertEqual(row["last_http_status"], status)
                self.assertEqual(summary["dead_by_kind"][expected_kind], 1)
                self.assertEqual(summary["retried"], 0)
        for status in (408, 425):
            with self.subTest(status=status):
                summary, row, _ = self._drain_status(status, max_attempts=5)
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["last_error_code"], f"http_{status}")
                self.assertEqual(row["last_http_status"], status)
                self.assertIsNotNone(row["next_attempt_at"])
                self.assertEqual(summary["retried"], 1)
        summary, row, _ = self._drain_status(
            429, headers={"Retry-After": "30"}, max_attempts=5
        )
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["last_error_code"], "http_429")
        self.assertEqual(
            row["next_attempt_at"],
            "2026-02-01T00:00:30.000Z",
        )
        # 5xx exhausts max_attempts -> dead retryable_exhausted
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            server.post_handler = lambda payload, raw: (500, {}, {"code": 500})
            cfg = h.make_config(server.url(), max_attempts=2)
            first = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(first["retried"], 1)
            second = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=10))
            self.assertEqual(second["dead"], 1)
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "dead")
            self.assertEqual(row["last_error_code"], "http_500")
            self.assertEqual(row["last_error_kind"], "retryable_exhausted")

        summary, row, _ = self._drain_status(409)
        self.assertEqual(row["status"], "dead")
        self.assertEqual(row["last_error_code"], "http_409")
        self.assertEqual(row["last_error_kind"], "fixable")
        summary, row, _ = self._drain_status(422)
        self.assertEqual(row["status"], "dead")
        self.assertEqual(row["last_error_code"], "http_422")
        self.assertEqual(row["last_error_kind"], "fixable")

        def results_422(reason: str) -> Any:
            def build(event_id: str) -> dict[str, Any]:
                return {
                    "code": 42202,
                    "msg": "bad",
                    "data": {
                        "results": [
                            {"event_id": event_id, "status": "rejected", "reason": reason}
                        ]
                    },
                }
            return build

        for reason, kind in (
            ("unsupported_payload_version", "fixable"),
            ("unsupported_hash_version", "fixable"),
            ("invalid_event", "permanent"),
            ("invalid_outbox_seq", "permanent"),
        ):
            with self.subTest(reason=reason):
                summary, row, _ = self._drain_status(422, body=results_422(reason))
                self.assertEqual(row["status"], "dead")
                self.assertEqual(row["last_error_code"], f"rejected_{reason}")
                self.assertEqual(row["last_error_kind"], kind)

        for reason, code in (
            ("outbox_seq_content_conflict", "seq_content_conflict"),
            ("event_id_payload_conflict", "event_id_payload_conflict"),
        ):
            with self.subTest(conflict=reason):
                summary, row, _ = self._drain_status(
                    200,
                    body=lambda event_id, reason=reason: {
                        "code": 0,
                        "msg": "ok",
                        "data": {"results": [{"event_id": event_id, "status": "conflict",
                                              "reason": reason}]},
                    },
                )
                self.assertEqual(row["status"], "dead")
                self.assertEqual(row["last_error_code"], code)
                self.assertEqual(row["last_error_kind"], "permanent")


class StaleSnapshotImmutabilityTests(unittest.TestCase):
    def test_tdead_09_first_attempt_refresh_in_place_then_already_attempted_new_seq(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            article_id = h.seed(db, content="旧正文")
            old = h.rows(db)[0]
            h.execute(db, "UPDATE articles SET content = ?, updated_at = ? WHERE article_id = ?",
                      ("新正文", "2026-12-30 12:00:00", article_id))
            summary = outbox.drain_outbox(db, h.make_config(server.url()))
            self.assertEqual(summary["delivered"], 1)
            rows = h.rows(db)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["seq"], old["seq"])
            self.assertEqual(rows[0]["status"], "delivered")
            sent = server.requests[0]["body"]["events"][0]
            self.assertEqual(sent["article"]["content"], "新正文")
            self.assertNotEqual(sent["event_id"], old["event_id"])

        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            article_id = h.seed(db, content="版本A")
            server.post_handler = lambda payload, raw: (500, {}, {"code": 500})
            cfg = h.make_config(server.url(), max_attempts=3)
            first = outbox.drain_outbox(db, cfg, now=NOW)
            self.assertEqual(first["retried"], 1)
            old = h.rows(db)[0]
            self.assertEqual(old["status"], "pending")
            self.assertEqual(old["attempts"], 1)
            old_hash = old["content_hash"]
            server.post_handler = None
            h.execute(db, "UPDATE articles SET content = ?, raw_content = ?, updated_at = ? WHERE article_id = ?",
                      ("版本B", "版本B", "2026-12-30 13:00:00", article_id))
            second = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=10))
            self.assertEqual(second["superseded"], 1)
            self.assertEqual(second["delivered"], 0)
            # no request carried the stale seq with a new hash
            for req in server.requests:
                for event in req["body"].get("events", []):
                    if event["article_id"] == article_id and event.get("outbox_seq") == old["seq"]:
                        self.assertEqual(event["content_hash"], old_hash)
            rows = h.rows(db)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["seq"], old["seq"])
            self.assertEqual(rows[0]["status"], "superseded")
            self.assertEqual(rows[0]["last_error_code"], "superseded_by_snapshot_change")
            self.assertEqual(rows[0]["content_hash"], old_hash)
            self.assertEqual(rows[1]["status"], "pending")
            self.assertGreater(rows[1]["seq"], rows[0]["seq"])
            new_hash = rows[1]["content_hash"]
            self.assertNotEqual(new_hash, old_hash)
            requests_before = len(server.requests)
            third = outbox.drain_outbox(db, cfg, now=NOW + dt.timedelta(seconds=20))
            self.assertEqual(third["delivered"], 1)
            self.assertEqual(len(server.requests), requests_before + 1)
            sent = server.requests[-1]["body"]["events"][0]
            self.assertEqual(sent["content_hash"], new_hash)
            self.assertEqual(sent["outbox_seq"], rows[1]["seq"])
            self.assertEqual(h.rows(db)[1]["status"], "delivered")

        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            # replay_count > 0 also forbids same-seq mutation
            db = str(Path(tmp) / "news.db")
            article_id = h.seed(db, content="版本A")
            server.post_handler = lambda payload, raw: (401, {}, {"code": 401})
            outbox.drain_outbox(db, h.make_config(server.url()))
            dead = h.rows(db)[0]
            outbox.replay_dead_events(db, event_ids=[dead["event_id"]], dry_run=False, now=NOW)
            h.execute(db, "UPDATE articles SET content = ? WHERE article_id = ?",
                      ("版本B", article_id))
            server.post_handler = None
            summary = outbox.drain_outbox(db, h.make_config(server.url()), now=NOW)
            self.assertEqual(summary["superseded"], 1)
            rows = h.rows(db)
            self.assertEqual(rows[0]["status"], "superseded")
            self.assertEqual(rows[0]["last_error_code"], "superseded_by_snapshot_change")
            self.assertEqual(rows[1]["status"], "pending")
            self.assertGreater(rows[1]["seq"], rows[0]["seq"])
            self.assertEqual(rows[1]["replay_count"], 0)


if __name__ == "__main__":
    unittest.main()
