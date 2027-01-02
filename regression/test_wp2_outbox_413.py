"""WP2 crawler side: real UTF-8 byte batching, hard limits, 413 bisect, schema negotiation.

Covers design matrix T-413-01..09 (crawler) and T-DEAD-10 (negotiation) plus the
v13->v14 additive migration. All HTTP targets are local mocks only.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import news_crawler
import outbox
from regression import wp2_test_helpers as h


class Outbox413Tests(unittest.TestCase):
    def test_t413_01_two_5mib_events_split_into_two_requests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", title="A", content="a" * (5 * 1024 * 1024))
            h.seed(db, url="https://e.com/b", title="B", content="b" * (5 * 1024 * 1024))
            summary = outbox.drain_outbox(db, h.make_config(server.url(), max_attempts=2))
            self.assertEqual(summary["delivered"], 2)
            self.assertEqual(summary["dead"], 0)
            self.assertEqual(summary["requests_sent"], 2)
            self.assertEqual(len(server.requests), 2)
            for req in server.requests:
                events = req["body"]["events"]
                self.assertEqual(len(events), 1)
                self.assertLessEqual(len(req["raw"]), 6 * 1024 * 1024)
                self.assertLessEqual(len(req["raw"]), 8 * 1024 * 1024)
                self.assertEqual(req["content_length"], len(req["raw"]))
            self.assertEqual([r["status"] for r in h.rows(db)], ["delivered", "delivered"])
            self.assertTrue(all(r["attempts"] == 1 for r in h.rows(db)))

    def test_t413_02_oversize_large_plus_small_batch_only_large_dead(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            big_id = h.seed(db, url="https://e.com/big", title="big", content="x" * 7000)
            h.seed(db, url="https://e.com/small1", title="s1", content="yy")
            h.seed(db, url="https://e.com/small2", title="s2", content="zz")

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                if any(e.get("article_id") == big_id for e in payload.get("events", [])):
                    return 413, {}, {"code": 41301, "msg": "too large", "data": None}
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler
            summary = outbox.drain_outbox(
                db, h.make_config(server.url(), max_batch_bytes=8192, max_event_bytes=8192)
            )
            self.assertEqual(summary["delivered"], 2)
            self.assertEqual(summary["dead"], 1)
            self.assertEqual(summary["dead_by_kind"]["permanent"], 1)
            self.assertEqual(summary["dead_by_code"], {"event_too_large": 1})
            self.assertEqual(summary["http_413_single"], 1)
            self.assertEqual(len(server.requests), 2)
            big_row = next(r for r in h.rows(db) if r["article_id"] == big_id)
            self.assertEqual(big_row["status"], "dead")
            self.assertEqual(big_row["last_error_code"], "event_too_large")
            self.assertEqual(big_row["last_error_kind"], "permanent")
            self.assertEqual(big_row["last_http_status"], 413)
            self.assertIsNotNone(big_row["dead_at"])
            self.assertGreater(big_row["payload_bytes"], 7000)
            others = [r for r in h.rows(db) if r["article_id"] != big_id]
            self.assertEqual([r["status"] for r in others], ["delivered", "delivered"])

    def test_t413_03_local_hard_limit_dead_without_http(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            big_id = h.seed(db, url="https://e.com/big", title="big", content="x" * 3000)
            small_id = h.seed(db, url="https://e.com/small", title="small", content="ok")
            summary = outbox.drain_outbox(
                db, h.make_config(server.url(), max_batch_bytes=4096, max_event_bytes=2048)
            )
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["dead"], 1)
            self.assertEqual(summary["requests_sent"], 1)
            self.assertEqual(len(server.requests), 1)
            sent_ids = [e["article_id"] for e in server.requests[0]["body"]["events"]]
            self.assertEqual(sent_ids, [small_id])
            rows = {r["article_id"]: r for r in h.rows(db)}
            big = rows[big_id]
            self.assertEqual(big["status"], "dead")
            self.assertEqual(big["last_error_code"], "event_too_large")
            self.assertEqual(big["last_error_kind"], "permanent")
            self.assertIsNone(big["last_http_status"])
            self.assertGreater(big["payload_bytes"], 2048)
            self.assertIsNotNone(big["dead_at"])
            self.assertEqual(rows[small_id]["status"], "delivered")

    def test_t413_04_413_bisect_success_three_requests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            for idx in range(4):
                h.seed(db, url=f"https://e.com/{idx}", title=f"t{idx}", content="a" * (400 * 1024))
            limit = 1024 * 1024

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                if len(raw) > limit:
                    return 413, {}, {"code": 41301, "msg": "too large", "data": None}
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler
            summary = outbox.drain_outbox(db, h.make_config(server.url()))
            self.assertEqual(summary["delivered"], 4)
            self.assertEqual(summary["dead"], 0)
            self.assertEqual(summary["requests_sent"], 3)
            self.assertEqual(summary["bisect_requests"], 2)
            self.assertEqual(len(server.requests), 3)
            self.assertGreater(len(server.requests[0]["raw"]), limit)
            for req in server.requests[1:]:
                self.assertLessEqual(len(req["raw"]), limit)
                self.assertEqual(len(req["body"]["events"]), 2)
            rows = h.rows(db)
            self.assertTrue(all(r["status"] == "delivered" for r in rows))
            # bisection never double-increments attempts
            self.assertTrue(all(r["attempts"] == 1 for r in rows))

    def test_t413_05_deep_bisect_eight_events_15_requests_and_lease_renewal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            for idx in range(8):
                h.seed(db, url=f"https://e.com/{idx}", title=f"t{idx}", content=f"c{idx}")

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                if len(payload.get("events", [])) > 1:
                    return 413, {}, {"code": 41301, "msg": "too large", "data": None}
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler
            claim_now = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)
            initial_lease = "2020-01-01T00:01:00.000Z"
            orig_post = outbox._post_batch
            posted_seq_sets: list[list[int]] = []

            def spy_post(config: Any, payloads: list[dict[str, Any]]) -> dict[str, Any]:
                seqs = [int(payload["outbox_seq"]) for payload in payloads]
                conn = sqlite3.connect(db)
                try:
                    lease_rows = conn.execute(
                        f"SELECT seq, lease_until FROM article_outbox "
                        f"WHERE seq IN ({','.join('?' * len(seqs))})",
                        seqs,
                    ).fetchall()
                finally:
                    conn.close()
                self.assertEqual(len(lease_rows), len(seqs))
                for _seq, lease_until in lease_rows:
                    self.assertIsNotNone(lease_until)
                    self.assertGreater(str(lease_until), initial_lease)
                posted_seq_sets.append(seqs)
                return orig_post(config, payloads)

            with mock.patch.object(
                outbox, "_renew_leases", wraps=outbox._renew_leases
            ) as renew, mock.patch.object(outbox, "_post_batch", side_effect=spy_post):
                summary = outbox.drain_outbox(
                    db, h.make_config(server.url()), now=claim_now
                )
            self.assertEqual(summary["delivered"], 8)
            self.assertEqual(summary["dead"], 0)
            self.assertEqual(summary["requests_sent"], 15)
            self.assertEqual(len(server.requests), 15)
            self.assertEqual(renew.call_count, 15)
            # 每次子请求前 lease_until 都在 DB 中被实际续期（注入时钟 2020 → 真实时钟续租）
            self.assertEqual(len(posted_seq_sets), 15)
            self.assertTrue(all(r["attempts"] == 1 for r in h.rows(db)))
            self.assertTrue(all(r["status"] == "delivered" for r in h.rows(db)))

    def test_t413_06_single_still_413_only_that_event_dead(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            big_id = h.seed(db, url="https://e.com/big", title="big", content="a" * (1500 * 1024))
            h.seed(db, url="https://e.com/b", title="b", content="small b")
            h.seed(db, url="https://e.com/c", title="c", content="small c")

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                if any(e.get("article_id") == big_id for e in payload.get("events", [])):
                    return 413, {}, {"code": 41301, "msg": "too large", "data": None}
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler
            summary = outbox.drain_outbox(db, h.make_config(server.url()))
            self.assertEqual(summary["delivered"], 2)
            self.assertEqual(summary["dead"], 1)
            self.assertEqual(summary["http_413_single"], 1)
            # initial 3-event batch 413 + single [A] 413 + sibling [B,C] 200
            self.assertEqual(summary["requests_sent"], 3)
            self.assertEqual(len(server.requests), 3)
            rows = {r["article_id"]: r for r in h.rows(db)}
            big = rows[big_id]
            self.assertEqual(big["status"], "dead")
            self.assertEqual(big["last_error_code"], "event_too_large")
            self.assertEqual(big["last_error_kind"], "permanent")
            self.assertEqual(big["last_http_status"], 413)
            self.assertEqual(
                [r["status"] for r in rows.values() if r["article_id"] != big_id],
                ["delivered", "delivered"],
            )

    def test_t413_07_mixed_5xx_in_bisect_sub_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            a_id = h.seed(db, url="https://e.com/a", title="a", content="a")
            b_id = h.seed(db, url="https://e.com/b", title="b", content="b")
            h.seed(db, url="https://e.com/c", title="c", content="c")
            h.seed(db, url="https://e.com/d", title="d", content="d")
            fail_ids = {a_id, b_id}

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                events = payload.get("events", [])
                if len(events) > 2:
                    return 413, {}, {"code": 41301, "msg": "too large", "data": None}
                if any(e.get("article_id") in fail_ids for e in events):
                    return 500, {}, {"code": 500, "msg": "boom"}
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler
            summary = outbox.drain_outbox(db, h.make_config(server.url(), max_attempts=3))
            self.assertEqual(summary["delivered"], 2)
            self.assertEqual(summary["retried"], 2)
            self.assertEqual(summary["dead"], 0)
            self.assertEqual(summary["requests_sent"], 3)
            rows = {r["article_id"]: r for r in h.rows(db)}
            for aid in fail_ids:
                self.assertEqual(rows[aid]["status"], "pending")
                self.assertEqual(rows[aid]["last_error_code"], "http_500")
                self.assertEqual(rows[aid]["last_http_status"], 500)
                self.assertEqual(rows[aid]["attempts"], 1)
                self.assertIsNotNone(rows[aid]["next_attempt_at"])
            for row in rows.values():
                if row["article_id"] not in fail_ids:
                    self.assertEqual(row["status"], "delivered")
                    self.assertEqual(row["attempts"], 1)

    def test_t413_08_utf8_escaped_byte_accounting(self) -> None:
        payload_chunk = ("中文😀\"\\\n" * 80)
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", title="中文标题", content=payload_chunk)
            h.seed(db, url="https://e.com/b", title="中文标题", content=payload_chunk)
            summary = outbox.drain_outbox(
                db, h.make_config(server.url(), max_batch_bytes=4096, max_event_bytes=4096)
            )
            self.assertEqual(summary["delivered"], 2)
            self.assertEqual(summary["dead"], 0)
            self.assertEqual(len(server.requests), 2)
            for req in server.requests:
                events = req["body"]["events"]
                self.assertEqual(len(events), 1)
                self.assertEqual(req["content_length"], len(req["raw"]))
                self.assertEqual(len(req["raw"]), outbox._batch_bytes(events))
                self.assertLessEqual(len(req["raw"]), 4096)
                self.assertGreater(len(req["raw"]), len(json_dump_chars(events)))
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", title="中文标题", content=payload_chunk)
            summary = outbox.drain_outbox(
                db, h.make_config(server.url(), max_batch_bytes=4096, max_event_bytes=2048)
            )
            self.assertEqual(summary["requests_sent"], 0)
            self.assertEqual(len(server.requests), 0)
            self.assertEqual(summary["dead"], 1)
            row = h.rows(db)[0]
            self.assertEqual(row["last_error_code"], "event_too_large")
            self.assertGreater(row["payload_bytes"], 2048)

    def test_t413_09_all_claimed_filtered_sends_no_http(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            article_id = h.seed(db, url="https://e.com/a", title="a", content="v1")
            h.seed(db, url="https://e.com/a", title="a", content="v2")
            h.execute(db, "UPDATE articles SET status = 'error' WHERE article_id = ?", (article_id,))
            summary = outbox.drain_outbox(db, h.make_config(server.url()))
            self.assertEqual(summary["claimed"], 2)
            self.assertEqual(summary["superseded"], 2)
            self.assertEqual(summary["delivered"], 0)
            self.assertEqual(summary["requests_sent"], 0)
            self.assertEqual(server.requests, [])
            codes = [r["last_error_code"] for r in h.rows(db)]
            self.assertIn("article_not_ok", codes)
            self.assertTrue(
                all(code in ("article_not_ok", "superseded_by_later_event") for code in codes)
            )


def json_dump_chars(events: list[dict[str, Any]]) -> str:
    import json

    return json.dumps({"schema_version": 1, "events": events}, ensure_ascii=False, separators=(",", ":"))


class SchemaNegotiationTests(unittest.TestCase):
    def test_auto_against_old_receiver_falls_back_to_v1_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            server.capabilities_status = 404
            server.capabilities_body = "not found"
            summary = outbox.drain_outbox(db, h.make_config(server.url()))
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["event_schema_used"], "v1")
            self.assertEqual(len(server.requests), 1)
            event = server.requests[0]["body"]["events"][0]
            self.assertEqual(event["payload_version"], 1)
            self.assertNotIn("outbox_seq", event)
            caps_paths = [r["path"] for r in server.get_requests]
            self.assertIn("/v1/ingest/capabilities", caps_paths)

    def test_auto_against_v2_receiver_sends_payload_version_2_with_outbox_seq(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            summary = outbox.drain_outbox(db, h.make_config(server.url()))
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["event_schema_used"], "v2")
            event = server.requests[0]["body"]["events"][0]
            self.assertEqual(event["payload_version"], 2)
            self.assertEqual(event["outbox_seq"], h.rows(db)[0]["seq"])

    def test_forced_v2_against_old_receiver_aborts_without_claim_or_dead(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            server.capabilities_status = 404
            server.capabilities_body = "not found"
            summary = outbox.drain_outbox(
                db, h.make_config(server.url(), event_schema="v2")
            )
            self.assertEqual(summary["errors"][0]["code"], "receiver_supports_v1_only")
            self.assertEqual(summary["claimed"], 0)
            self.assertEqual(summary["dead"], 0)
            self.assertEqual(server.requests, [])
            row = h.rows(db)[0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 0)

    def test_capability_auth_or_5xx_or_invalid_aborts_round_without_claim(self) -> None:
        for status, body, expected in (
            (401, {"code": 401}, "capability_auth_failed"),
            (403, {"code": 403}, "capability_auth_failed"),
            (405, {"code": 405}, None),  # 405 alone is old receiver -> v1 (tested separately)
            (500, {"code": 500}, "capability_probe_http_500"),
            (501, {"code": 501}, "capability_probe_http_501"),
            (502, {"code": 502}, "capability_probe_http_502"),
            (503, {"code": 503}, "capability_probe_http_503"),
            (200, "not-json", "capability_invalid_response"),
        ):
            with (
                self.subTest(status=status, expected=expected),
                tempfile.TemporaryDirectory() as tmp,
                h.mock_insight() as server,
            ):
                db = str(Path(tmp) / "news.db")
                h.seed(db)
                server.capabilities_status = status
                server.capabilities_body = body
                summary = outbox.drain_outbox(db, h.make_config(server.url()))
                if expected is None:
                    # 405 Not Allowed == old receiver without GET endpoint -> v1
                    self.assertEqual(summary["errors"], [])
                    self.assertEqual(summary["delivered"], 1)
                    self.assertEqual(summary["event_schema_used"], "v1")
                    self.assertEqual(
                        server.requests[0]["body"]["events"][0]["payload_version"], 1
                    )
                    continue
                self.assertEqual(summary["errors"][0]["code"], expected)
                self.assertEqual(summary["claimed"], 0)
                self.assertEqual(summary["dead"], 0)
                self.assertEqual(server.requests, [])
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["attempts"], 0)

    def test_malformed_200_capabilities_fail_closed_no_claim_no_send(self) -> None:
        malformed: tuple[dict[str, Any], ...] = (
            {"data": {"ingest": {"payload_versions": "2"}}},
            {"data": {"ingest": {"payload_versions": []}}},
            {"data": {"ingest": {}}},
            {"data": {"ingest": {"payload_versions": [1, True]}}},
            {"data": {"ingest": {"payload_versions": ["2"]}}},
            {"data": {"ingest": {"payload_versions": None}}},
            {"data": {"ingest": "bad"}},
            {"data": "bad"},
            {"data": None},
        )
        for index, body in enumerate(malformed):
            with (
                self.subTest(case=index, body=body),
                tempfile.TemporaryDirectory() as tmp,
                h.mock_insight() as server,
            ):
                db = str(Path(tmp) / "news.db")
                h.seed(db)
                server.capabilities_status = 200
                server.capabilities_body = body
                summary = outbox.drain_outbox(db, h.make_config(server.url()))
                self.assertEqual(summary["errors"][0]["code"], "capability_invalid_response")
                self.assertEqual(summary["claimed"], 0)
                self.assertEqual(summary["dead"], 0)
                self.assertEqual(summary["delivered"], 0)
                self.assertEqual(server.requests, [])
                row = h.rows(db)[0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["attempts"], 0)

    def test_capability_v1_only_or_missing_ingest_field_falls_back_to_v1(self) -> None:
        for body in (
            {"data": {"ingest": {"payload_versions": [1]}}},
            {"data": {"ingest": {"payload_versions": [1, 3]}}},
            {"data": {"service": "news-insight"}},  # 200 without ingest field: legacy
            {"service": "news-insight"},
        ):
            with (
                self.subTest(body=body),
                tempfile.TemporaryDirectory() as tmp,
                h.mock_insight() as server,
            ):
                db = str(Path(tmp) / "news.db")
                h.seed(db)
                server.capabilities_status = 200
                server.capabilities_body = body
                summary = outbox.drain_outbox(db, h.make_config(server.url()))
                self.assertEqual(summary["errors"], [])
                self.assertEqual(summary["delivered"], 1)
                self.assertEqual(summary["event_schema_used"], "v1")
                event = server.requests[0]["body"]["events"][0]
                self.assertEqual(event["payload_version"], 1)
                self.assertNotIn("outbox_seq", event)

    def test_auto_422_unsupported_payload_version_downgrades_once_to_v1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db)
            calls = {"n": 0}

            def handler(payload: dict[str, Any], raw: bytes) -> tuple[int, dict[str, str], Any]:
                calls["n"] += 1
                events = payload.get("events", [])
                if calls["n"] == 1:
                    return 422, {}, {
                        "code": 42202,
                        "msg": "unsupported",
                        "data": {
                            "results": [
                                {
                                    "event_id": e.get("event_id"),
                                    "status": "rejected",
                                    "reason": "unsupported_payload_version",
                                }
                                for e in events
                            ]
                        },
                    }
                return 200, {}, h.accepted_results(payload)

            server.post_handler = handler
            summary = outbox.drain_outbox(db, h.make_config(server.url(), schema_negotiation_ttl=300))
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["dead"], 0)
            self.assertEqual(summary["retried"], 0)
            self.assertEqual(summary["event_schema_used"], "v1_fallback")
            self.assertEqual(len(server.requests), 2)
            self.assertEqual(server.requests[0]["body"]["events"][0]["payload_version"], 2)
            self.assertEqual(server.requests[1]["body"]["events"][0]["payload_version"], 1)
            self.assertNotIn("outbox_seq", server.requests[1]["body"]["events"][0])
            self.assertEqual(h.rows(db)[0]["attempts"], 1)
            self.assertEqual(h.rows(db)[0]["status"], "delivered")

    def test_capability_negotiation_result_is_cached_within_ttl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, h.mock_insight() as server:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", content="a")
            cfg = h.make_config(server.url(), schema_negotiation_ttl=300)
            outbox.drain_outbox(db, cfg)
            h.seed(db, url="https://e.com/b", content="b")
            outbox.drain_outbox(db, cfg)
            caps_gets = [r for r in server.get_requests if r["path"] == "/v1/ingest/capabilities"]
            self.assertEqual(len(caps_gets), 1)
            self.assertEqual(len(server.requests), 2)


class MigrationV14Tests(unittest.TestCase):
    def test_fresh_db_has_v14_columns_index_and_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            conn = news_crawler.init_db(db)
            try:
                self.assertEqual(news_crawler.SCHEMA_VERSION, 14)
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 14)
                outbox_cols = {
                    row[1] for row in conn.execute("PRAGMA table_info(article_outbox)")
                }
                for name in (
                    "first_attempt_at",
                    "last_error_kind",
                    "last_http_status",
                    "payload_bytes",
                    "dead_at",
                    "replay_count",
                    "last_replay_at",
                ):
                    self.assertIn(name, outbox_cols)
                scheduler_cols = {
                    row[1] for row in conn.execute("PRAGMA table_info(scheduler_state)")
                }
                for name in (
                    "outbox_route_active",
                    "last_outbox_readiness_json",
                    "last_outbox_gate_at",
                ):
                    self.assertIn(name, scheduler_cols)
                indexes = {
                    row[0]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
                }
                self.assertIn("idx_article_outbox_dead", indexes)
            finally:
                conn.close()

    def test_v13_marked_db_rebuilds_index_backfills_dead_at_and_keeps_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "news.db")
            h.seed(db, url="https://e.com/a", content="legacy")
            updated = "2026-01-02T03:04:05.000Z"
            h.execute(
                db,
                "UPDATE article_outbox SET status = 'dead', attempts = 2, updated_at = ?, "
                "dead_at = NULL WHERE seq = 1",
                (updated,),
            )
            h.execute(
                db,
                "INSERT INTO scheduler_state (job_name, last_scheduled_for, updated_at) "
                "VALUES ('crawl', '2026-01-01T00:00:00.000Z', ?) "
                "ON CONFLICT(job_name) DO UPDATE SET last_scheduled_for = excluded.last_scheduled_for",
                (updated,),
            )
            h.execute(db, "DROP INDEX idx_article_outbox_dead")
            h.execute(db, "PRAGMA user_version = 13")
            conn = news_crawler.init_db(db)
            try:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 14)
                indexes = {
                    row[0]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
                }
                self.assertIn("idx_article_outbox_dead", indexes)
                outbox_row = conn.execute(
                    "SELECT dead_at, replay_count, last_error_kind FROM article_outbox WHERE seq = 1"
                ).fetchone()
                self.assertEqual(outbox_row[0], updated)
                self.assertEqual(outbox_row[1], 0)
                self.assertIsNone(outbox_row[2])
                state = conn.execute(
                    "SELECT last_scheduled_for, outbox_route_active, last_outbox_readiness_json, "
                    "last_outbox_gate_at FROM scheduler_state WHERE job_name = 'crawl'"
                ).fetchone()
                self.assertEqual(state[0], "2026-01-01T00:00:00.000Z")
                self.assertEqual(state[1], 0)
                self.assertIsNone(state[2])
                self.assertIsNone(state[3])
            finally:
                conn.close()

    def test_real_v13_shaped_old_tables_get_altered_not_recreated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "v13-shape.db")
            # 先用当前 init_db 建库，再把 article_outbox / scheduler_state 换成
            # 真正的 v13 旧形状表（不含 7+3 新列）并保留旧行，验证 ALTER 分支。
            conn = news_crawler.init_db(db)
            try:
                conn.executescript(
                    """
                    DROP INDEX IF EXISTS idx_article_outbox_pending;
                    DROP INDEX IF EXISTS idx_article_outbox_article;
                    DROP INDEX IF EXISTS idx_article_outbox_active;
                    DROP INDEX IF EXISTS idx_article_outbox_dead;
                    ALTER TABLE article_outbox RENAME TO article_outbox_v14_backup;
                    CREATE TABLE article_outbox (
                        seq               INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_id          TEXT NOT NULL UNIQUE,
                        namespace         TEXT NOT NULL DEFAULT 'news',
                        run_id            TEXT,
                        origin            TEXT NOT NULL DEFAULT 'crawl',
                        article_id        TEXT NOT NULL,
                        source            TEXT NOT NULL,
                        content_hash      TEXT NOT NULL,
                        hash_version      TEXT NOT NULL,
                        body_content_hash TEXT,
                        input_parts_json  TEXT NOT NULL DEFAULT '{}',
                        article_updated_at TEXT NOT NULL,
                        change_kind       TEXT NOT NULL,
                        payload_version   INTEGER NOT NULL DEFAULT 1,
                        status            TEXT NOT NULL DEFAULT 'pending',
                        attempts          INTEGER NOT NULL DEFAULT 0,
                        next_attempt_at   TEXT,
                        lease_owner       TEXT,
                        lease_until       TEXT,
                        last_error_code   TEXT,
                        last_error_summary TEXT,
                        created_at        TEXT NOT NULL,
                        updated_at        TEXT NOT NULL,
                        delivered_at      TEXT
                    );
                    INSERT INTO article_outbox (
                        event_id, namespace, run_id, origin, article_id, source,
                        content_hash, hash_version, body_content_hash, input_parts_json,
                        article_updated_at, change_kind, payload_version, status,
                        attempts, last_error_code, created_at, updated_at
                    ) VALUES (
                        'legacy-event-1', 'news', 'run-old', 'crawl', 'art-old', 's',
                        'sha256:old', 'news-analysis-input-v1', 'body-old', '{}',
                        '2026-01-01 00:00:00', 'changed', 1, 'dead',
                        2, 'http_409', '2026-01-01T00:00:00.000Z', '2026-01-02T03:04:05.000Z'
                    );
                    ALTER TABLE scheduler_state RENAME TO scheduler_state_v14_backup;
                    CREATE TABLE scheduler_state (
                        job_name              TEXT PRIMARY KEY,
                        last_scheduled_for    TEXT,
                        last_started_at       TEXT,
                        last_finished_at      TEXT,
                        last_run_id           TEXT,
                        next_retry_at         TEXT,
                        consecutive_failures  INTEGER NOT NULL DEFAULT 0,
                        updated_at            TEXT NOT NULL
                    );
                    INSERT INTO scheduler_state (
                        job_name, last_scheduled_for, last_run_id, updated_at
                    ) VALUES (
                        'crawl', '2026-01-01T00:00:00.000Z', 'run-old', '2026-01-02T00:00:00.000Z'
                    );
                    DROP TABLE article_outbox_v14_backup;
                    DROP TABLE scheduler_state_v14_backup;
                    PRAGMA user_version = 13;
                    """
                )
                conn.commit()
            finally:
                conn.close()
            migrated = news_crawler.init_db(db)
            try:
                self.assertEqual(migrated.execute("PRAGMA user_version").fetchone()[0], 14)
                outbox_cols = {
                    row[1] for row in migrated.execute("PRAGMA table_info(article_outbox)")
                }
                self.assertTrue(
                    {
                        "first_attempt_at",
                        "last_error_kind",
                        "last_http_status",
                        "payload_bytes",
                        "dead_at",
                        "replay_count",
                        "last_replay_at",
                    }
                    <= outbox_cols
                )
                sched_cols = {
                    row[1] for row in migrated.execute("PRAGMA table_info(scheduler_state)")
                }
                self.assertTrue(
                    {
                        "outbox_route_active",
                        "last_outbox_readiness_json",
                        "last_outbox_gate_at",
                    }
                    <= sched_cols
                )
                indexes = {
                    row[0]
                    for row in migrated.execute(
                        "SELECT name FROM sqlite_master WHERE type='index'"
                    )
                }
                self.assertTrue(
                    {
                        "idx_article_outbox_dead",
                        "idx_article_outbox_pending",
                        "idx_article_outbox_article",
                        "idx_article_outbox_active",
                    }
                    <= indexes
                )
                legacy = migrated.execute(
                    "SELECT status, attempts, last_error_code, dead_at, replay_count, "
                    "last_error_kind, payload_bytes FROM article_outbox WHERE seq = 1"
                ).fetchone()
                self.assertEqual(legacy[0], "dead")
                self.assertEqual(legacy[1], 2)
                self.assertEqual(legacy[2], "http_409")
                self.assertEqual(legacy[3], "2026-01-02T03:04:05.000Z")
                self.assertEqual(legacy[4], 0)
                self.assertIsNone(legacy[5])
                self.assertIsNone(legacy[6])
                sched = migrated.execute(
                    "SELECT last_scheduled_for, last_run_id, outbox_route_active, "
                    "last_outbox_readiness_json, last_outbox_gate_at FROM scheduler_state "
                    "WHERE job_name = 'crawl'"
                ).fetchone()
                self.assertEqual(sched[0], "2026-01-01T00:00:00.000Z")
                self.assertEqual(sched[1], "run-old")
                self.assertEqual(sched[2], 0)
                self.assertIsNone(sched[3])
                self.assertIsNone(sched[4])
            finally:
                migrated.close()


if __name__ == "__main__":
    unittest.main()
