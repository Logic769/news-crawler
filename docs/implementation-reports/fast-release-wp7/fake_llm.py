"""Local fake OpenAI-compatible /chat/completions server for WP7 (loopback only)."""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

LOCK = threading.Lock()
RECORD_PATH: Path
STATE_PATH: Path
STATS: dict[str, Any] = {
    "requests": 0,
    "by_schema": {},
    "by_status": {},
    "in_flight": 0,
    "max_in_flight": 0,
    "started_at": time.time(),
}


def load_state() -> dict[str, Any]:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict[str, Any]) -> None:
    try:
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STATE_PATH)
    except Exception:
        pass


def append_record(entry: dict[str, Any]) -> None:
    try:
        with LOCK:
            with open(RECORD_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def detect_schema(system: str, user: str) -> str:
    if "同时完成两个维度" in system:
        return "classify_combined"
    if "预设大类" in system and "归类" in system:
        return "classify_category"
    if "预设行业" in system:
        return "classify_industry"
    if "标签id" in system or "可选标签" in user:
        return "tags"
    if "value_score" in system:
        return "value"
    if "字段名" in system or '"fields"' in system:
        return "extract"
    if '"score"' in system or "'score'" in system:
        return "relevance"
    return "unknown"


def build_content(schema: str, system: str, user: str, state: dict[str, Any]) -> dict[str, Any]:
    override = (state.get("responses") or {}).get(schema)
    if isinstance(override, dict):
        return override
    if schema == "classify_combined":
        return {
            "category": {"id": "project_application", "confidence": 0.9, "evidence": "合成测试文章包含项目申报关键词"},
            "industry": {"id": "next_gen_it", "confidence": 0.86, "evidence": "合成测试文章包含新一代信息技术关键词"},
        }
    if schema == "classify_category":
        return {"category": "project_application", "confidence": 0.9, "evidence": "合成证据"}
    if schema == "classify_industry":
        return {"industry": "next_gen_it", "confidence": 0.86, "evidence": "合成证据"}
    if schema == "tags":
        match = re.search(r"^- ([a-z0-9_]+)（", user, re.M)
        tag_id = match.group(1) if match else ""
        tags = [{"id": tag_id, "confidence": 0.9, "evidence": "合成证据"}] if tag_id else []
        return {"tags": tags}
    if schema == "relevance":
        return {"score": 82, "reason": "合成测试文章与申报政策高度相关"}
    if schema == "extract":
        return {"fields": {}}
    if schema == "value":
        return {
            "category_fit": 80,
            "suggested_category": "project_application",
            "value_score": 72,
            "reason": "合成价值评估",
            "evidence": "合成证据",
        }
    return {"ok": True}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send(self, status: int, payload: dict[str, Any], extra_headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(raw)
        except Exception:
            pass

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/health"):
            self._send(200, {"ok": True})
            return
        if self.path.startswith("/__stats"):
            with LOCK:
                self._send(200, dict(STATS))
            return
        self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            body = {}
        if self.path.startswith("/__control"):
            state = load_state()
            if isinstance(body, dict):
                state.update(body)
                save_state(state)
            self._send(200, {"ok": True, "state": state})
            return
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send(404, {"error": "not_found"})
            return
        state = load_state()
        messages = body.get("messages") if isinstance(body, dict) else []
        system = ""
        user_parts: list[str] = []
        if isinstance(messages, list):
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                content = msg.get("content")
                if isinstance(content, list):
                    content = " ".join(str(x.get("text", "")) for x in content if isinstance(x, dict))
                content = str(content or "")
                if msg.get("role") == "system":
                    system += content + "\n"
                else:
                    user_parts.append(content)
        user = "\n".join(user_parts)
        schema = detect_schema(system, user)
        seq = 0
        with LOCK:
            STATS["requests"] += 1
            seq = STATS["requests"]
            STATS["by_schema"][schema] = int(STATS["by_schema"].get(schema, 0)) + 1
            STATS["in_flight"] += 1
            STATS["max_in_flight"] = max(int(STATS["max_in_flight"]), int(STATS["in_flight"]))
        entry = {
            "seq": seq,
            "ts": round(time.time(), 3),
            "schema": schema,
            "model": str(body.get("model") if isinstance(body, dict) else ""),
            "has_auth": bool(self.headers.get("Authorization")),
            "stream": bool(body.get("stream")) if isinstance(body, dict) else False,
            "system_chars": len(system),
            "user_chars": len(user),
        }
        try:
            delay = float(state.get("delay_seconds") or 0)
            if delay > 0:
                time.sleep(delay)
            mode = str(state.get("mode") or "ok")
            fail_first = int(state.get("fail_first") or 0)
            if fail_first > 0:
                fail_first -= 1
                state["fail_first"] = fail_first
                save_state(state)
                mode = str(state.get("fail_mode") or "503")
            if mode == "503":
                entry.update({"status": 503})
                append_record(entry)
                self._send(503, {"error": {"message": "synthetic upstream unavailable", "type": "server_error"}})
                return
            if mode == "429":
                entry.update({"status": 429})
                append_record(entry)
                self._send(
                    429,
                    {"error": {"message": "synthetic rate limited", "type": "rate_limit"}},
                    {"Retry-After": str(state.get("retry_after") or 1)},
                )
                return
            if mode == "400":
                entry.update({"status": 400})
                append_record(entry)
                self._send(400, {"error": {"message": "synthetic invalid request", "type": "invalid_request_error"}})
                return
            if mode == "invalid_json":
                entry.update({"status": 200, "content": "invalid_json"})
                append_record(entry)
                content_text = "not-json-at-all"
            else:
                obj = build_content(schema, system, user, state)
                content_text = json.dumps(obj, ensure_ascii=False)
                entry.update({"status": 200})
                append_record(entry)
            usage = {
                "prompt_tokens": max(1, (len(system) + len(user)) // 4),
                "completion_tokens": max(1, len(content_text) // 4),
                "total_tokens": max(2, (len(system) + len(user) + len(content_text)) // 4),
            }
            payload = {
                "id": f"chatcmpl-fake-{seq}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": str(body.get("model") if isinstance(body, dict) else "fake-model"),
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": content_text}, "finish_reason": "stop"}
                ],
                "usage": usage,
            }
            self._send(200, payload)
        finally:
            with LOCK:
                STATS["in_flight"] = max(0, int(STATS["in_flight"]) - 1)
                STATS["by_status"][str(entry.get("status", 0))] = (
                    int(STATS["by_status"].get(str(entry.get("status", 0)), 0)) + 1
                )


def main() -> int:
    global RECORD_PATH, STATE_PATH
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--record", required=True)
    parser.add_argument("--state", required=True)
    args = parser.parse_args()
    RECORD_PATH = Path(args.record)
    STATE_PATH = Path(args.state)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
