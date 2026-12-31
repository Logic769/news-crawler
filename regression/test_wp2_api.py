"""WP2 API tests: outbox summary/dead/replay endpoints, auth and replay gating."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import uvicorn

import analysis_contract
from news_api.app import create_app
from news_api.settings import Settings
from regression import wp2_test_helpers as h

API_KEY = "wp2-api-secret-key"


def _request(
    base: str, method: str, path: str, payload: dict | None = None, key: str | None = API_KEY
) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("X-API-Key", key)
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8") or "{}"
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def _serve(app) -> tuple[uvicorn.Server, threading.Thread, str]:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not server.started and time.time() < deadline:
        if not thread.is_alive():
            raise AssertionError("API thread exited early")
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, thread, f"http://127.0.0.1:{port}"


def _stop(server: uvicorn.Server, thread: threading.Thread) -> None:
    server.should_exit = True
    thread.join(timeout=10)


class OutboxApiTests(unittest.TestCase):
    def _setup_db(self, tmp: str) -> tuple[str, str, dict[str, str]]:
        db = str(Path(tmp) / "news.db")
        ids = {
            "dead": h.seed(db, url="https://e.com/dead", title="死信标题秘密", content="死信正文秘密"),
            "pending": h.seed(db, url="https://e.com/pending", title="待发", content="待发正文"),
            "delivered": h.seed(db, url="https://e.com/delivered", title="已发", content="已发正文"),
        }
        rows = h.rows(db)
        event_ids = {r["article_id"]: r["event_id"] for r in rows}
        dead_eid = event_ids[ids["dead"]]
        now = analysis_contract.format_utc()
        h.execute(
            db,
            "UPDATE article_outbox SET status = 'dead', attempts = 2, replay_count = 0, "
            "last_error_code = 'http_401', last_error_kind = 'fixable', last_http_status = 401, "
            "payload_bytes = 1234, dead_at = ?, first_attempt_at = ?, "
            "last_error_summary = 'insight reject HTTP 401', updated_at = ? WHERE event_id = ?",
            (now, now, now, dead_eid),
        )
        h.execute(
            db,
            "UPDATE article_outbox SET status = 'delivered', delivered_at = ?, attempts = 1, "
            "updated_at = ? WHERE article_id = ?",
            (now, now, ids["delivered"]),
        )
        h.execute(
            db,
            "INSERT INTO scheduler_state (job_name, updated_at, outbox_route_active, "
            "last_outbox_readiness_json, last_outbox_gate_at) VALUES ('crawl', ?, 0, ?, ?) "
            "ON CONFLICT(job_name) DO UPDATE SET last_outbox_readiness_json = excluded.last_outbox_readiness_json, "
            "last_outbox_gate_at = excluded.last_outbox_gate_at",
            (
                now,
                json.dumps({"ready": False, "checked_at": now,
                            "reasons": ["stage_queue_mode_not_worker"]}),
                now,
            ),
        )
        named = {
            name: event_ids[article_id] for name, article_id in ids.items()
        }
        return db, dead_eid, named

    def _settings(self, tmp: str, db: str, *, enabled: bool) -> Settings:
        config_path = str(Path(tmp) / "sources.json")
        if not Path(config_path).exists():
            Path(config_path).write_text(
                json.dumps({"sources": []}, ensure_ascii=False), encoding="utf-8"
            )
        return Settings(
            db_path=db,
            config_path=config_path,
            api_key=API_KEY,
            require_auth=False,
            timezone="Asia/Shanghai",
            outbox_replay_api_enabled=enabled,
        )

    def test_tdead_11_auth_summary_dead_and_replay_gating(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db, dead_eid, event_ids = self._setup_db(tmp)
            app = create_app(self._settings(tmp, db, enabled=False))
            server, thread, base = _serve(app)
            try:
                # auth: missing / wrong key rejected on all new endpoints
                for method, path, payload in (
                    ("GET", "/v1/outbox/summary", None),
                    ("GET", "/v1/outbox/dead", None),
                    ("POST", "/v1/outbox/replay", {"event_ids": [dead_eid], "dry_run": True}),
                ):
                    status, _ = _request(base, method, path, payload, key=None)
                    self.assertEqual(status, 401, path)
                    status, _ = _request(base, method, path, payload, key="wrong-key")
                    self.assertEqual(status, 401, path)

                status, body = _request(base, "GET", "/v1/outbox/summary")
                self.assertEqual(status, 200)
                data = body["data"]
                self.assertEqual(data["status_counts"]["dead"], 1)
                self.assertEqual(data["status_counts"]["pending"], 1)
                self.assertEqual(data["status_counts"]["delivered"], 1)
                self.assertEqual(data["dead_by_kind"], {"fixable": 1})
                self.assertEqual(data["dead_by_code"], {"http_401": 1})
                self.assertEqual(data["recent_dead_24h"], 1)
                self.assertEqual(data["route_active"], 0)
                self.assertFalse(data["last_gate"]["ready"])
                self.assertEqual(data["last_gate"]["reasons"], ["stage_queue_mode_not_worker"])
                blob = json.dumps(body, ensure_ascii=False)
                for secret in ("死信正文秘密", "死信标题秘密", "https://e.com", API_KEY):
                    self.assertNotIn(secret, blob)

                status, body = _request(base, "GET", "/v1/outbox/dead?limit=50")
                self.assertEqual(status, 200)
                self.assertEqual(len(body["data"]), 1)
                entry = body["data"][0]
                self.assertEqual(set(entry), set(outbox_fields()))
                self.assertEqual(entry["event_id"], dead_eid)
                blob = json.dumps(body, ensure_ascii=False)
                for secret in ("死信正文秘密", "死信标题秘密", "https://e.com"):
                    self.assertNotIn(secret, blob)
                status, body = _request(
                    base, "GET", f"/v1/outbox/dead?event_id={dead_eid}"
                )
                self.assertEqual(status, 200)
                self.assertEqual(len(body["data"]), 1)
                status, body = _request(base, "GET", "/v1/outbox/dead?event_id=missing")
                self.assertEqual(status, 200)
                self.assertEqual(body["data"], [])
                status, _ = _request(base, "GET", "/v1/outbox/dead?limit=0")
                self.assertEqual(status, 422)

                # dry_run always allowed, even when mutation is disabled
                status, body = _request(
                    base,
                    "POST",
                    "/v1/outbox/replay",
                    {"event_ids": [dead_eid], "dry_run": True},
                )
                self.assertEqual(status, 200)
                self.assertTrue(body["data"]["dry_run"])
                self.assertEqual(body["data"]["planned"][0]["event_id"], dead_eid)
                row = next(r for r in h.rows(db) if r["event_id"] == dead_eid)
                self.assertEqual(row["status"], "dead")
                self.assertEqual(row["replay_count"], 0)

                # mutation is 403 by default
                status, body = _request(
                    base,
                    "POST",
                    "/v1/outbox/replay",
                    {"event_ids": [dead_eid], "dry_run": False},
                )
                self.assertEqual(status, 403)
                self.assertIn("error", body)
                row = next(r for r in h.rows(db) if r["event_id"] == dead_eid)
                self.assertEqual(row["status"], "dead")

                status, _ = _request(
                    base, "POST", "/v1/outbox/replay", {"event_ids": [], "dry_run": True}
                )
                self.assertEqual(status, 400)
                status, _ = _request(
                    base,
                    "POST",
                    "/v1/outbox/replay",
                    {"event_ids": [f"e{i}" for i in range(101)], "dry_run": True},
                )
                self.assertEqual(status, 422)
                status, _ = _request(
                    base,
                    "POST",
                    "/v1/outbox/replay",
                    {"event_ids": [dead_eid], "dry_run": True},
                    key=None,
                )
                self.assertEqual(status, 401)
            finally:
                _stop(server, thread)

            # enabled replay API: requeue only, idempotent second call skipped
            app2 = create_app(self._settings(tmp, db, enabled=True))
            server, thread, base = _serve(app2)
            try:
                status, body = _request(
                    base,
                    "POST",
                    "/v1/outbox/replay",
                    {"event_ids": [dead_eid], "dry_run": False},
                )
                self.assertEqual(status, 200)
                self.assertEqual(body["data"]["requeued"], 1)
                row = next(r for r in h.rows(db) if r["event_id"] == dead_eid)
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["replay_count"], 1)
                self.assertIsNone(row["dead_at"])
                self.assertEqual(row["last_error_code"], "http_401")
                self.assertEqual(row["attempts"], 0)
                self.assertIsNotNone(row["last_replay_at"])
                self.assertEqual(row["seq"], 1)
                status, body = _request(
                    base,
                    "POST",
                    "/v1/outbox/replay",
                    {"event_ids": [dead_eid], "dry_run": False},
                )
                self.assertEqual(status, 200)
                self.assertEqual(body["data"]["requeued"], 0)
                self.assertEqual(body["data"]["skipped"][0]["reason"], "not_dead")
                row = next(r for r in h.rows(db) if r["event_id"] == dead_eid)
                self.assertEqual(row["replay_count"], 1)
                # pending/delivered rows are not replayable
                for target in (event_ids["pending"], event_ids["delivered"]):
                    status, body = _request(
                        base,
                        "POST",
                        "/v1/outbox/replay",
                        {"event_ids": [target], "dry_run": True},
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(body["data"]["planned"], [])
                    self.assertEqual(body["data"]["skipped"][0]["reason"], "not_dead")
            finally:
                _stop(server, thread)


def outbox_fields() -> tuple[str, ...]:
    import outbox

    return outbox.DEAD_OBSERVABLE_FIELDS


if __name__ == "__main__":
    unittest.main()
