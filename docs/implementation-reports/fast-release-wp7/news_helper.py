"""Helper executed with the news worktree venv/python to seed synthetic articles and build events."""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.getcwd())
import analysis_contract  # noqa: E402
import news_crawler  # noqa: E402


def main() -> int:
    req = json.loads(sys.stdin.read() or "{}")
    cmd = req.get("cmd")
    if cmd == "init_db":
        conn = news_crawler.init_db(str(req["db"]))
        conn.close()
        print(json.dumps({"ok": True}))
        return 0
    if cmd == "seed_article":
        conn = news_crawler.init_db(str(req["db"]))
        try:
            content = str(req.get("content") or "")
            raw_content = req.get("raw_content")
            if raw_content is None:
                raw_content = content
            aid = news_crawler.save_article(
                conn,
                str(req["source"]),
                str(req["url"]),
                title=str(req.get("title") or ""),
                publish_time=str(req.get("publish_time") or "2026-12-30 10:00:00"),
                timezone=str(req.get("timezone") or "Asia/Shanghai"),
                content=content,
                raw_content=str(raw_content),
                status=str(req.get("status") or "ok"),
                run_id=str(req.get("run_id") or "run-wp7"),
                namespace=str(req.get("namespace") or "news"),
            )
            _rows = conn.execute(
                "SELECT seq, event_id, status, payload_version, content_hash FROM article_outbox "
                "WHERE article_id=? ORDER BY seq",
                (aid,),
            ).fetchall()
            outbox = [
                {"seq": r[0], "event_id": r[1], "status": r[2], "payload_version": r[3], "content_hash": r[4]}
                for r in _rows
            ]
        finally:
            conn.close()
        print(json.dumps({"ok": True, "article_id": aid, "outbox": outbox}, ensure_ascii=False))
        return 0
    if cmd == "build_event":
        aid_hint = str(req.get("article_id") or "")
        source = str(req["source"])
        url = str(req["url"])
        title = str(req["title"])
        content = str(req["content"])
        snap = analysis_contract.compute_analysis_snapshot(
            namespace=str(req.get("namespace") or "news"),
            source=source,
            title=title,
            list_title="",
            content=content,
            raw_content=content,
            publish_time=str(req.get("publish_time") or "2026-12-30 10:00:00"),
            publish_time_utc=str(req.get("publish_time_utc") or "2026-12-30 02:00:00"),
        )
        updated_at = str(req.get("updated_at") or "2026-12-30 10:00:05")
        seq = int(req.get("seq") or 1)
        event = {
            "event_id": str(req["event_id"]),
            "payload_version": 2,
            "namespace": "news",
            "run_id": str(req.get("run_id") or "run-wp7-direct"),
            "origin": "crawl",
            "article_id": aid_hint,
            "source": source,
            "content_hash": snap["content_hash"],
            "hash_version": snap["hash_version"],
            "body_content_hash": news_crawler.content_hash_for(title, content),
            "input_parts": snap["input_parts"],
            "trace_id": req.get("trace_id"),
            "outbox_seq": seq,
            "article": {
                "id": aid_hint,
                "source": source,
                "url": url,
                "title": title,
                "list_title": "",
                "published_at": "2026-12-30 10:00:00",
                "published_at_utc": "2026-12-30 02:00:00",
                "timezone": "Asia/Shanghai",
                "content": content,
                "raw_content": content,
                "body_html": "",
                "content_length": len(content),
                "updated_at": updated_at,
            },
        }
        if req.get("event_schema_version") is not None:
            event["event_schema_version"] = req.get("event_schema_version")
        print(
            json.dumps(
                {"ok": True, "event": event, "content_hash": snap["content_hash"], "input_parts": snap["input_parts"]},
                ensure_ascii=False,
            )
        )
        return 0
    print(json.dumps({"error": f"unknown cmd: {cmd}"}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
