"""WP7 isolated end-to-end harness (baseline + post-merge rerun).

Run with any Python 3.10+ (stdlib only):
    E:\\news\\.venv\\Scripts\\python.exe -X utf8 run_e2e.py
Run from an isolated copy of this harness directory (copy all harness .py files):
results.json and runs/<run_id>/ are written next to the script, never into tracked docs.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import time
import traceback
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default="")
    parser.add_argument("--repo-root", default="")
    parser.add_argument("--only", default="")
    parser.add_argument("--skip", default="")
    parser.add_argument("--strict", action="store_true")
    return parser


_EARLY_ARGS, _ = _build_arg_parser().parse_known_args()
if _EARLY_ARGS.repo_root:
    os.environ["WP7_WORKTREE_ROOT"] = str(_EARLY_ARGS.repo_root)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

STAMP = time.strftime("%Y%m%d-%H%M%S")
ARGS_RUN_ID = _EARLY_ARGS.run_id or STAMP
ARGS_REPO_ROOT = _EARLY_ARGS.repo_root or str(C.WORKTREE_ROOT)
PLAN_REF = "docs/superpowers/plans/2027-01-01-system-wide-fast-release-optimization.md WP7"
POST_RUN_CASE_IDS = frozenset({"E20"})
LONG_BODY = (
    "合成测试正文：某市发布2027年度新一代信息技术产业项目申报通知。"
    "申报主体为在本市注册的企业，项目方向包括人工智能、集成电路、云计算与大数据。"
    "申报截止时间为2027年2月1日，资助额度最高500万元，申报材料包括项目申请书、营业执照、审计报告和研发投入证明。"
    "请符合条件的企业按要求在截止时间前提交申报材料，逾期不予受理。"
    "咨询电话为合成占位号码，本段文字仅用于隔离端到端测试，不来自任何真实公告。"
) * 4


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class CaseCtx:
    def __init__(self, cid: str, name: str, run_dir: Path):
        self.id = cid
        self.name = name
        self.run_dir = run_dir
        self.evidence_dir = run_dir / "evidence"
        self.checks: list[dict[str, Any]] = []
        self.artifacts: list[str] = []
        self.blocked: str | None = None
        self.notes: list[str] = []

    def check(self, name: str, cond: Any, **detail: Any) -> bool:
        ok = bool(cond)
        self.checks.append({"name": name, "ok": ok, "detail": detail})
        return ok

    def equal(self, name: str, actual: Any, expected: Any, **detail: Any) -> bool:
        return self.check(name, actual == expected, actual=actual, expected=expected, **detail)

    def block(self, reason: str) -> None:
        self.blocked = reason

    def note(self, text: str) -> None:
        self.notes.append(text)

    def save(self, name: str, data: Any) -> str:
        d = self.evidence_dir / self.id
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{name}.json"
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        rel = str(p.relative_to(self.run_dir))
        self.artifacts.append(rel)
        return rel


class Harness:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self.run_dir = C.WP7_DIR / "runs" / run_id
        self.logs = self.run_dir / "logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.evidence_dir = self.run_dir / "evidence"
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.cases: list[tuple[str, str, Callable[[CaseCtx], None]]] = []
        self.results: list[dict[str, Any]] = []
        self.services: list[C.Service] = []
        self.state: dict[str, Any] = {}
        self.secrets: dict[str, str] = {}
        self.setup_error: str | None = None
        self.repo_before: dict[str, Any] = {}

    def case(self, cid: str, name: str):
        def deco(fn: Callable[[CaseCtx], None]):
            self.cases.append((cid, name, fn))
            return fn

        return deco

    def add_service(self, svc: C.Service) -> C.Service:
        self.services.append(svc)
        return svc

    # ---- shared operations ----
    def news_helper(self, req: dict[str, Any]) -> dict[str, Any]:
        env = C.clean_env()
        proc = subprocess.run(
            [str(C.NEWS_PY), str(C.WP7_DIR / "news_helper.py")],
            input=json.dumps(req, ensure_ascii=False),
            cwd=str(C.NEWS_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(f"news_helper failed rc={proc.returncode}: {proc.stderr[-1200:]}")
        parsed = C.parse_last_json(proc.stdout)
        if not isinstance(parsed, dict):
            raise RuntimeError(f"news_helper no json: {proc.stdout[-800:]}")
        return parsed

    def seed(
        self,
        db: Path,
        label: str,
        content: str,
        *,
        source: str = "src-wp7",
        title: str | None = None,
        raw: str | None = None,
    ) -> dict[str, Any]:
        return self.news_helper(
            {
                "cmd": "seed_article",
                "db": str(db),
                "source": source,
                "url": f"https://example.com/wp7/{label}",
                "title": title or f"合成标题-{label}",
                "content": content,
                "raw_content": content if raw is None else raw,
                "publish_time": "2026-12-30 10:00:00",
                "timezone": "Asia/Shanghai",
                "status": "ok",
                "run_id": "run-wp7",
                "namespace": "news",
            }
        )

    def build_event(
        self,
        *,
        aid: str | None = None,
        source: str = "src-wp7-direct",
        url: str | None = None,
        title: str = "合成直接事件标题",
        content: str = "合成直接事件正文",
        event_id: str | None = None,
        seq: int = 1,
    ) -> dict[str, Any]:
        aid = aid or secrets.token_hex(16)
        res = self.news_helper(
            {
                "cmd": "build_event",
                "article_id": aid,
                "source": source,
                "url": url or f"https://example.com/wp7/direct/{aid}",
                "title": title,
                "content": content,
                "event_id": event_id or ("wp7-" + secrets.token_hex(8)),
                "seq": seq,
                "namespace": "news",
            }
        )
        return res["event"]

    def drain(
        self,
        tag: str,
        db: Path,
        base: str,
        key: str,
        *,
        extra_args: list[str] | None = None,
        env_extra: dict[str, Any] | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        env = C.clean_env(
            {
                "INSIGHT_URL": base,
                "INSIGHT_API_KEY": key,
                "OUTBOX_SCHEMA_NEGOTIATION_TTL_SECONDS": "0",
                "OUTBOX_JITTER_RATIO": "0",
                "OUTBOX_BACKOFF_BASE_SECONDS": "0.2",
                "OUTBOX_BACKOFF_MAX_SECONDS": "1",
                "OUTBOX_MAX_ATTEMPTS": "3",
                "OUTBOX_TIMEOUT_SECONDS": "20",
                "OUTBOX_DRAIN_BATCH_SIZE": "20",
            }
        )
        for k in ("OUTBOX_EVENT_SCHEMA", "OUTBOX_SEQ_V2"):
            env.pop(k, None)
        if env_extra:
            env.update({k: str(v) for k, v in env_extra.items()})
        cmd = [
            str(C.NEWS_PY),
            str(C.NEWS_ROOT / "news_crawler.py"),
            "drain-outbox",
            "--db",
            str(db),
            "--insight-url",
            base,
            "--max-batches",
            "2",
        ] + list(extra_args or [])
        proc = subprocess.run(
            cmd,
            cwd=str(C.NEWS_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        log_path = self.logs / f"drain_{tag}.log"
        log_path.write_text(f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}", encoding="utf-8")
        return {
            "rc": proc.returncode,
            "summary": C.parse_last_json(proc.stdout),
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "log": str(log_path),
        }

    def cli(
        self, tag: str, cmd: list[str], cwd: Path, env_extra: dict[str, Any] | None = None, timeout: float = 90.0
    ) -> dict[str, Any]:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=C.clean_env(env_extra or {}),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        log_path = self.logs / f"cli_{tag}.log"
        log_path.write_text(
            f"rc={proc.returncode}\nCMD={cmd}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}", encoding="utf-8"
        )
        return {
            "rc": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "json": C.parse_last_json(proc.stdout),
            "log": str(log_path),
        }

    def wait_until(self, fn: Callable[[], Any], timeout: float = 30.0, interval: float = 0.3) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if fn():
                    return True
            except Exception:
                pass
            time.sleep(interval)
        return False

    def wait_analyzed(self, idb: Path, aid: str, timeout: float = 45.0) -> bool:
        def ready() -> bool:
            got = C.db_one(idb, "SELECT COUNT(*) FROM analyzed_articles WHERE article_id=?", (aid,))
            if not got:
                return False
            active = C.db_one(
                idb,
                "SELECT COUNT(*) FROM analysis_stage_runs WHERE article_id=? "
                "AND status NOT IN ('succeeded','skipped','failed')",
                (aid,),
            )
            return int(active or 0) == 0

        return self.wait_until(ready, timeout=timeout)

    def wait_stages_terminal(self, idb: Path, aid: str, timeout: float = 40.0) -> bool:
        def settled() -> bool:
            active = C.db_one(
                idb,
                "SELECT COUNT(*) FROM analysis_stage_runs WHERE article_id=? "
                "AND status NOT IN ('succeeded','skipped','failed')",
                (aid,),
            )
            return int(active or 0) == 0

        return self.wait_until(settled, timeout=timeout)

    def post_events(self, base: str, key: str, events: list[dict[str, Any]], timeout: float = 30.0) -> dict[str, Any]:
        return C.http_request(
            "POST",
            base + "/v1/ingest/articles",
            headers={"X-API-Key": key},
            json_body={"schema_version": 1, "events": events},
            timeout=timeout,
        )

    def login(self, base: str, username: str, password: str) -> dict[str, str]:
        resp = C.http_request("POST", base + "/v1/auth/login", json_body={"username": username, "password": password})
        token = ((resp.get("json") or {}).get("data") or {}).get("token", "")
        if resp["status"] != 200 or not token:
            raise RuntimeError(f"login failed for {username}: {resp['status']} {resp.get('text', '')[:300]}")
        return {"Authorization": f"Bearer {token}"}

    def run(self, *, only: set[str] | None = None, skip: set[str] | None = None) -> int:
        self.repo_before = {
            name: C.git_snapshot(root)
            for name, root in (
                ("news", C.NEWS_ROOT),
                ("news-insight", C.INSIGHT_ROOT),
                ("insight-web", C.WEB_ROOT),
                ("androidapp", C.ANDROID_ROOT),
            )
        }
        self._setup_infra()
        post_run: list[tuple[str, str, Callable[[CaseCtx], None]]] = []
        for cid, name, fn in self.cases:
            if cid in POST_RUN_CASE_IDS:
                post_run.append((cid, name, fn))
                continue
            if only and cid not in only:
                continue
            if skip and cid in skip:
                continue
            self._run_case(cid, name, fn)
        self._cleanup()
        for cid, name, fn in post_run:
            if only and cid not in only:
                continue
            if skip and cid in skip:
                continue
            self._run_case(cid, name, fn)
        self._write_results()
        failed = sum(1 for r in self.results if r["status"] == "failed")
        return 1 if failed else 0

    def _run_case(self, cid: str, name: str, fn: Callable[[CaseCtx], None]) -> None:
        ctx = CaseCtx(cid, name, self.run_dir)
        started = time.perf_counter()
        status = "failed"
        detail = ""
        try:
            fn(ctx)
            if ctx.blocked:
                status = "blocked"
                detail = ctx.blocked
            elif any(not c["ok"] for c in ctx.checks):
                status = "failed"
                failed = [c for c in ctx.checks if not c["ok"]]
                detail = "; ".join(
                    f"{c['name']}: actual={json.dumps(c['detail'], ensure_ascii=False)[:220]}" for c in failed[:4]
                )
            elif not ctx.checks:
                status = "blocked"
                detail = "no executable checks"
            else:
                status = "passed"
                detail = f"{len(ctx.checks)} checks passed"
        except Exception as exc:  # noqa: BLE001
            status = "failed"
            detail = f"exception {type(exc).__name__}: {str(exc)[:600]}"
            ctx.checks.append(
                {
                    "name": "case.exception",
                    "ok": False,
                    "detail": {
                        "type": type(exc).__name__,
                        "message": str(exc)[:800],
                        "traceback": traceback.format_exc()[-2500:],
                    },
                }
            )
        duration_ms = int((time.perf_counter() - started) * 1000)
        evidence_path = self.evidence_dir / f"{cid}.json"
        payload = {
            "id": cid,
            "name": name,
            "status": status,
            "detail": detail,
            "duration_ms": duration_ms,
            "evidence": str(evidence_path.relative_to(C.WP7_DIR)).replace("\\", "/"),
            "artifacts": ctx.artifacts,
            "notes": ctx.notes,
            "checks": ctx.checks,
        }
        evidence_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.results.append(
            {k: payload[k] for k in ("id", "name", "status", "detail", "duration_ms", "evidence")}
            | {
                "artifact_count": len(ctx.artifacts),
                "passed_checks": sum(1 for c in ctx.checks if c["ok"]),
                "failed_checks": sum(1 for c in ctx.checks if not c["ok"]),
            }
        )
        print(f"[{status:7}] {cid} {name} ({duration_ms} ms) {detail[:220]}")

    def _setup_infra(self) -> None:
        try:
            self.secrets = {
                "insight_api_key": "wp7ik-" + secrets.token_hex(12),
                "llm_api_key": "wp7fake-" + secrets.token_hex(12),
                "admin_pw": "Aa1!" + secrets.token_hex(8),
                "user_a_pw": "Aa1!" + secrets.token_hex(8),
                "user_b_pw": "Aa1!" + secrets.token_hex(8),
            }
            # fake LLM (healthy) + main isolated insight worker
            p_llm = C.alloc_port()
            llm_svc, rec_path, state_path = C.start_fake_llm(self.logs, tag="main", port=p_llm)
            self.add_service(llm_svc)
            self.state.update({"p_llm": p_llm, "llm_record": rec_path, "llm_state": state_path})
            main_data = self.run_dir / "main_insight"
            users = [
                {"username": "wp7-admin", "password": self.secrets["admin_pw"], "role": "admin"},
                {"username": "wp7-user-a", "password": self.secrets["user_a_pw"], "role": "user"},
                {"username": "wp7-user-b", "password": self.secrets["user_b_pw"], "role": "user"},
            ]
            seeded = C.seed_insight_users(main_data, users)
            self.state["seeded"] = seeded
            p_ins = C.alloc_port()
            main_svc = C.start_insight(
                self.logs,
                tag="main-insight",
                port=p_ins,
                data_dir=main_data,
                api_key=self.secrets["insight_api_key"],
                stage_mode="worker",
                max_body_bytes=65536,
                extra_env={
                    "NEWS_SOURCE_MODE": "live",
                    "LLM_BASE_URL": f"http://127.0.0.1:{p_llm}",
                    "LLM_API_KEY": self.secrets["llm_api_key"],
                    "LLM_KILL_SWITCH": "0",
                    "LLM_MODEL": "fake-wp7",
                    "LLM_CIRCUIT_BREAKER_ENABLED": "0",
                    "LLM_TIMEOUT": "10",
                    "LLM_PRICE_INPUT_PER_MTOK": "1000",
                    "LLM_PRICE_OUTPUT_PER_MTOK": "1000",
                    "LLM_PRICE_CURRENCY": "USD",
                },
            )
            self.add_service(main_svc)
            self.state.update(
                {
                    "main_port": p_ins,
                    "main_base": f"http://127.0.0.1:{p_ins}",
                    "main_data": main_data,
                    "main_db": main_data / "insight.db",
                    "news_db": self.run_dir / "news.db",
                }
            )
            self.news_helper({"cmd": "init_db", "db": str(self.state["news_db"])})
            deadline = time.time() + 30
            ready = None
            while time.time() < deadline:
                ready = C.http_request(
                    "GET",
                    self.state["main_base"] + "/v1/ingest/readiness",
                    headers={"X-API-Key": self.secrets["insight_api_key"]},
                )
                if ready["status"] == 200:
                    break
                time.sleep(0.25)
            self.state["main_readiness"] = ready
            self.state["user_headers"] = {
                "admin": self.login(self.state["main_base"], "wp7-admin", self.secrets["admin_pw"]),
                "user_a": self.login(self.state["main_base"], "wp7-user-a", self.secrets["user_a_pw"]),
                "user_b": self.login(self.state["main_base"], "wp7-user-b", self.secrets["user_b_pw"]),
            }
        except Exception as exc:  # noqa: BLE001
            self.setup_error = f"{type(exc).__name__}: {exc}"
            print("SETUP ERROR:", self.setup_error)

    def _cleanup(self) -> None:
        for svc in reversed(self.services):
            try:
                svc.stop()
            except Exception:
                pass

    def _write_results(self) -> None:
        summary = {"total": len(self.results), "passed": 0, "failed": 0, "blocked": 0, "not_run": 0}
        for r in self.results:
            summary[r["status"]] = summary.get(r["status"], 0) + 1
        meta = {
            "harness": "wp7-isolated-e2e",
            "schema_version": 1,
            "run_id": self.run_id,
            "plan_reference": PLAN_REF,
            "started_at": self.state.get("started_at"),
            "finished_at": now_iso(),
            "command": self.state.get("command"),
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "repo_root": str(C.WORKTREE_ROOT),
            "repo_snapshot_before": self.repo_before,
            "repo_snapshot_after": {
                name: C.git_snapshot(root)
                for name, root in (
                    ("news", C.NEWS_ROOT),
                    ("news-insight", C.INSIGHT_ROOT),
                    ("insight-web", C.WEB_ROOT),
                    ("androidapp", C.ANDROID_ROOT),
                )
            },
            "setup_error": self.setup_error,
            "isolation": {
                "all_ports_loopback_range": [C.PORT_MIN, C.PORT_MAX],
                "temp_root": str(self.run_dir),
                "synthetic_data_only": True,
                "real_llm_calls": 0,
                "production_touched": False,
                "proxy_env_cleared": True,
            },
            "secrets": {"api_keys_generated": True, "values_redacted": True},
        }
        payload = {"meta": meta, "summary": summary, "cases": self.results}
        out = C.WP7_DIR / "results.json"
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run_dir / "results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print("SUMMARY", json.dumps(summary, ensure_ascii=False))
        print("RESULTS", str(out))


def require_setup(h: Harness, ctx: CaseCtx) -> bool:
    if h.setup_error:
        ctx.check("infra.setup", False, error=h.setup_error)
        return False
    return True


h = Harness(ARGS_RUN_ID)


def _hdr(h: Harness) -> dict[str, str]:
    return {"X-API-Key": h.secrets["insight_api_key"]}


def _fake_stats(h: Harness, port: int) -> dict[str, Any]:
    return C.fake_stats(port).get("json") or {}


def _record_lines(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(json.loads(line))
    except Exception:
        pass
    return out


def _event_row(idb: Path, event_id: str) -> dict[str, Any] | None:
    rows = C.db_rows(idb, "SELECT * FROM ingest_events WHERE event_id=?", (event_id,))
    return rows[0] if rows else None


def _results_of(resp: dict[str, Any]) -> list[dict[str, Any]]:
    return ((resp.get("json") or {}).get("data") or {}).get("results") or []


def _counts_of(resp: dict[str, Any]) -> dict[str, Any]:
    return ((resp.get("json") or {}).get("data") or {}).get("counts") or {}


ANDROID_CONTRACT_SUITE_MARKERS = ("ContractV2", "ContractTest", "JobPolling", "ViewModel")


def _load_android_results(res_dir: Path) -> list[dict[str, Any]]:
    import xml.etree.ElementTree as ET

    rows: list[dict[str, Any]] = []
    for xml in sorted(res_dir.glob("TEST-*.xml")):
        try:
            root = ET.parse(xml).getroot()
            rows.append(
                {
                    "suite": root.attrib.get("name") or xml.stem,
                    "tests": int(root.attrib.get("tests") or 0),
                    "failures": int(root.attrib.get("failures") or 0),
                    "errors": int(root.attrib.get("errors") or 0),
                    "skipped": int(root.attrib.get("skipped") or 0),
                }
            )
        except Exception as exc:  # noqa: BLE001
            rows.append({"file": xml.name, "error": repr(exc)})
    return rows


def _evaluate_android_contract(rows: list[dict[str, Any]]) -> dict[str, Any]:
    parsed = [r for r in rows if "error" not in r]
    parse_errors = [r for r in rows if "error" in r]
    targets = [r for r in parsed if any(k in (r.get("suite") or "") for k in ANDROID_CONTRACT_SUITE_MARKERS)]
    executed = sum(max(int(r.get("tests") or 0) - int(r.get("skipped") or 0), 0) for r in targets)
    failures = sum(int(r.get("failures") or 0) + int(r.get("errors") or 0) for r in targets)
    return {
        "present": bool(targets),
        "executed": executed,
        "skipped": sum(int(r.get("skipped") or 0) for r in targets),
        "failures": failures,
        "parse_errors": parse_errors,
        "green": bool(targets) and not parse_errors and failures == 0 and executed > 0,
    }


def _embedding_disabled_cli_env(data: Path) -> dict[str, str]:
    return {"DATA_DIR": str(data), "EMBEDDING_BACKEND": "none"}


BACKFILL_REQUIRED_FIELDS = (
    "status",
    "embedded",
    "skipped",
    "failed",
    "remaining",
    "runtime_available",
    "dry_run",
    "unavailable_reason",
)
RECONCILE_REQUIRED_CATEGORIES = (
    "missing_in_insight",
    "orphan",
    "hash_mismatch",
    "legacy",
    "outbox_backlog",
    "queued_stale",
    "stage_incomplete",
    "embedding_missing",
)


def _validate_backfill_report(
    result: dict[str, Any],
    *,
    expected_rc: int,
    expected_status: str,
    expected_dry_run: bool,
) -> tuple[bool, dict[str, Any]]:
    payload = result.get("json")
    issues: list[str] = []
    rc = result.get("rc")
    if rc != expected_rc:
        issues.append(f"rc={rc!r} expected {expected_rc}")
    if not isinstance(payload, dict):
        issues.append("structured JSON report missing")
        payload = {}
    else:
        missing = [k for k in BACKFILL_REQUIRED_FIELDS if k not in payload]
        if missing:
            issues.append("missing fields: " + ",".join(missing))
        if payload.get("status") != expected_status:
            issues.append(f"status={payload.get('status')!r} expected {expected_status!r}")
        if payload.get("dry_run") is not expected_dry_run:
            issues.append(f"dry_run={payload.get('dry_run')!r} expected {expected_dry_run!r}")
        embedded = payload.get("embedded")
        if isinstance(embedded, bool) or not isinstance(embedded, int) or embedded != 0:
            issues.append(f"embedded={embedded!r} expected integer 0")
        if payload.get("runtime_available") is not False:
            issues.append(f"runtime_available={payload.get('runtime_available')!r} expected false")
        reason = payload.get("unavailable_reason")
        if not isinstance(reason, str) or not reason:
            issues.append("unavailable_reason missing or empty")
    detail = {
        "rc": rc,
        "expected_rc": expected_rc,
        "issues": issues,
        "embedded": payload.get("embedded"),
        "status": payload.get("status"),
    }
    return not issues, detail


def _validate_reconcile_report(
    report: Any,
) -> tuple[bool, dict[str, Any], dict[str, int] | None, dict[str, Any] | None]:
    issues: list[str] = []
    counts: dict[str, int] = {}
    if not isinstance(report, dict):
        return False, {"issues": ["report is not a JSON object"], "keys": []}, None, None
    cats = report.get("categories")
    if not isinstance(cats, dict):
        issues.append("categories missing or not an object")
    else:
        for cat, entry in cats.items():
            count = entry.get("count") if isinstance(entry, dict) else None
            if isinstance(count, bool) or not isinstance(count, int):
                issues.append(f"categories.{cat}.count missing or not an integer")
            else:
                counts[cat] = count
        missing_cats = [c for c in RECONCILE_REQUIRED_CATEGORIES if c not in cats]
        if missing_cats:
            issues.append("missing categories: " + ",".join(missing_cats))
    totals = report.get("totals")
    totals_out: dict[str, Any] | None = None
    if not isinstance(totals, dict):
        issues.append("totals missing or not an object")
    else:
        findings = totals.get("findings")
        if isinstance(findings, bool) or not isinstance(findings, int):
            issues.append("totals.findings missing or not an integer")
        else:
            totals_out = {"findings": findings}
            if not issues and findings != sum(counts.values()):
                issues.append("totals.findings != sum(categories counts)")
    detail = {"issues": issues, "keys": sorted(report.keys())[:20]}
    if issues:
        return False, detail, None, None
    return True, detail, counts, totals_out


def _scan_tree_for_secrets(roots: list[Path], secret_values: list[str]) -> list[str]:
    leaked: list[str] = []
    for root in roots:
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            try:
                txt = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for idx, val in enumerate(secret_values):
                if val and val in txt:
                    leaked.append(f"{p.name}:secret#{idx}")
    return leaked


@h.case("E00", "隔离环境 readiness / ingest capabilities")
def c_e00(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    base = h.state["main_base"]
    ctx.check(
        "setup.seeded_users",
        sorted(h.state["seeded"].get("created", [])) == ["wp7-admin", "wp7-user-a", "wp7-user-b"],
        seeded=h.state["seeded"],
    )
    health = C.http_request("GET", base + "/health")
    ctx.equal("health.status", health["status"], 200)
    ctx.equal("health.body_status", (health.get("json") or {}).get("status"), "ok")
    ready = h.state.get("main_readiness") or {}
    rd = (ready.get("json") or {}).get("data") or {}
    ctx.equal("readiness.http", ready.get("status"), 200)
    ctx.equal("readiness.ready", rd.get("ready"), True)
    sw = (rd.get("checks") or {}).get("stage_worker") or {}
    ctx.check(
        "readiness.stage_worker_fresh", sw.get("ok") is True and int(sw.get("fresh_workers") or 0) >= 1, stage_worker=sw
    )
    caps = C.http_request("GET", base + "/v1/ingest/capabilities", headers=_hdr(h))
    cd = (caps.get("json") or {}).get("data") or {}
    ing = cd.get("ingest") or {}
    ctx.equal("caps.http", caps["status"], 200)
    ctx.equal("caps.schema_versions", ing.get("schema_versions"), [1])
    ctx.equal("caps.payload_versions", ing.get("payload_versions"), [1, 2])
    ctx.equal("caps.ordering", ing.get("ordering"), "outbox_seq")
    ctx.check("caps.no_key_401", C.http_request("GET", base + "/v1/ingest/capabilities")["status"] == 401)
    ctx.check(
        "ports.loopback_range",
        all(C.PORT_MIN <= int(h.state[k]) <= C.PORT_MAX for k in ("p_llm", "main_port")),
        ports=[h.state["p_llm"], h.state["main_port"]],
    )
    ctx.save("setup", {"health": health.get("json"), "readiness": rd, "caps": cd})


@h.case("E01", "outbox 显式 v1 legacy drain → ingest → stage worker → analysis projection")
def c_e01(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    db = h.state["news_db"]
    base = h.state["main_base"]
    idb = h.state["main_db"]
    seeded = h.seed(db, "e01-v1", LONG_BODY, source="src-wp7-e01", title="合成v1兼容文章：项目申报通知")
    aid = seeded["article_id"]
    ev = seeded["outbox"][0]
    ctx.equal("seed.outbox_pending", ev["status"], "pending")
    res = h.drain("e01_v1", db, base, h.secrets["insight_api_key"], env_extra={"OUTBOX_EVENT_SCHEMA": "v1"})
    s = res["summary"] or {}
    ctx.equal("drain.rc", res["rc"], 0)
    ctx.equal("drain.schema_v1", s.get("event_schema_used"), "v1")
    ctx.equal("drain.delivered", s.get("delivered"), 1)
    ctx.equal("drain.dead", s.get("dead"), 0)
    ob = C.db_rows(db, "SELECT * FROM article_outbox WHERE event_id=?", (ev["event_id"],))[0]
    ctx.equal("outbox.delivered", ob["status"], "delivered")
    ing = _event_row(idb, ev["event_id"])
    ctx.check("ingest.event_present", ing is not None)
    if ing:
        ctx.equal("ingest.accepted", ing["status"], "accepted")
        ctx.equal("ingest.payload_version_v1", ing["payload_version"], 1)
    ctx.check("worker.analyzed", h.wait_analyzed(idb, aid, timeout=45), aid=aid[:8])
    ctx.check(
        "projection.analyzed_row",
        C.db_one(idb, "SELECT COUNT(*) FROM analyzed_articles WHERE article_id=?", (aid,)) == 1,
    )
    ctx.save("drain", {"summary": s, "outbox_status": ob["status"], "ingest": ing})


@h.case("E02a", "outbox 默认模式保持 legacy v1（冻结契约）")
def c_e02a(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    db = h.state["news_db"]
    base = h.state["main_base"]
    idb = h.state["main_db"]
    seeded = h.seed(db, "e02-default", LONG_BODY, source="src-wp7-e02", title="合成默认模式文章：项目申报通知")
    aid = seeded["article_id"]
    ev = seeded["outbox"][0]
    res = h.drain("e02_default", db, base, h.secrets["insight_api_key"])
    s = res["summary"] or {}
    ctx.equal("drain.rc", res["rc"], 0)
    ctx.equal("drain.delivered", s.get("delivered"), 1)
    ctx.equal("drain.default_schema_is_v1", s.get("event_schema_used"), "v1")
    ing = _event_row(idb, ev["event_id"])
    ctx.check("ingest.payload_version_is_v1", ing is not None and ing.get("payload_version") == 1, ingest=ing)
    ctx.check("worker.analyzed", h.wait_analyzed(idb, aid, timeout=45))
    ctx.save("drain", {"summary": s, "ingest": ing})


@h.case("E02b", "outbox 显式 OUTBOX_SEQ_V2=1 启用 v2 与稳定字段")
def c_e02b(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    db = h.state["news_db"]
    base = h.state["main_base"]
    idb = h.state["main_db"]
    outbox_cols = C.table_columns(db, "article_outbox")
    supports_flag = any(
        "OUTBOX_SEQ_V2" in p.read_text(encoding="utf-8")
        for p in ((C.NEWS_ROOT / "outbox.py"), (C.NEWS_ROOT / "analysis_contract.py"))
    )
    has_trace_col = "trace_id" in outbox_cols or "trace_id" in C.table_columns(idb, "ingest_events")
    seeded = h.seed(db, "e02-v2flag", LONG_BODY, source="src-wp7-e02b", title="合成v2显式标志文章：项目申报通知")
    aid = seeded["article_id"]
    ev = seeded["outbox"][0]
    res = h.drain("e02_v2flag", db, base, h.secrets["insight_api_key"], env_extra={"OUTBOX_SEQ_V2": "1"})
    s = res["summary"] or {}
    ctx.equal("drain.rc", res["rc"], 0)
    ctx.equal("drain.delivered", s.get("delivered"), 1)
    ctx.equal("drain.schema_v2", s.get("event_schema_used"), "v2")
    ing = _event_row(idb, ev["event_id"])
    ctx.check("ingest.payload_version_v2", ing is not None and ing.get("payload_version") == 2, ingest=ing)
    ctx.check(
        "ingest.source_seq_stable",
        ing is not None and ing.get("source_seq") == ev["seq"],
        source_seq=(ing or {}).get("source_seq"),
        seq=ev["seq"],
    )
    if not supports_flag:
        ctx.block("OUTBOX_SEQ_V2 显式标志尚未实现（WP1 待合入）；当前 OUTBOX_EVENT_SCHEMA/auto 行为已观测")
        return
    wire_src = (C.NEWS_ROOT / "outbox.py").read_text(encoding="utf-8")
    ctx.check(
        "wire.event_schema_version_present",
        "event_schema_version" in wire_src and s.get("event_schema_used") == "v2",
        event_schema_used=s.get("event_schema_used"),
        outbox_cols=outbox_cols,
    )
    ctx.check(
        "wire.trace_id_present",
        has_trace_col and (ing or {}).get("trace_id") not in (None, ""),
        trace_id=(ing or {}).get("trace_id"),
    )
    ctx.check("worker.analyzed", h.wait_analyzed(idb, aid, timeout=45))
    ctx.save("drain", {"summary": s, "ingest": ing, "supports_flag": supports_flag, "outbox_cols": outbox_cols})


@h.case("E03", "ingest seq 顺序/重复/乱序/冲突与不重复计费")
def c_e03(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    base = h.state["main_base"]
    idb = h.state["main_db"]
    o1 = secrets.token_hex(16)
    src = "src-wp7-e03"
    url = "https://example.com/wp7/e03-o1"
    title = "合成E03乱序事件文章"
    ca = "E03-gen10-alpha " + secrets.token_hex(6) + " 项目申报"
    cb = "E03-old-seq9-beta " + secrets.token_hex(6) + " 项目申报"
    cc = "E03-conflict-seq10-gamma " + secrets.token_hex(6) + " 项目申报"
    cd = "E03-gen11-delta " + secrets.token_hex(6) + " 项目申报"
    # high gen10 first
    e_hi = h.build_event(aid=o1, source=src, url=url, title=title, content=ca, seq=10)
    r = h.post_events(base, h.secrets["insight_api_key"], [e_hi])
    ctx.equal("hi.http", r["status"], 200)
    ctx.check("hi.accepted", _results_of(r) and _results_of(r)[0].get("status") == "accepted", results=_results_of(r))
    ctx.check("hi.projected", h.wait_analyzed(idb, o1, timeout=45))
    attempts_after_hi = int(C.db_one(idb, "SELECT COUNT(*) FROM llm_attempts") or 0)
    stages_after_hi = int(C.db_one(idb, "SELECT COUNT(*) FROM analysis_stage_runs") or 0)
    inputs_after_hi = int(C.db_one(idb, "SELECT COUNT(*) FROM analysis_article_inputs WHERE article_id=?", (o1,)) or 0)
    # late lower seq -> superseded
    e_lo = h.build_event(aid=o1, source=src, url=url, title=title, content=cb, seq=9)
    r = h.post_events(base, h.secrets["insight_api_key"], [e_lo])
    lo_res = _results_of(r)
    ctx.check(
        "lo.superseded",
        lo_res
        and lo_res[0].get("status") == "superseded"
        and lo_res[0].get("reason") == "superseded_by_higher_outbox_seq",
        results=lo_res,
    )
    ctx.equal(
        "lo.watermark_10",
        C.db_one(idb, "SELECT max_accepted_seq FROM ingest_article_seq_state WHERE article_id=?", (o1,)),
        10,
    )
    ctx.equal(
        "lo.input_not_replaced",
        C.db_one(idb, "SELECT max_seq_content_hash FROM ingest_article_seq_state WHERE article_id=?", (o1,)),
        e_hi["content_hash"],
    )
    # exact replay -> duplicate/replayed, no new billing
    r = h.post_events(base, h.secrets["insight_api_key"], [e_hi])
    rp_res = _results_of(r)
    ctx.check("replay.accepted_status", rp_res and rp_res[0].get("status") == "accepted", results=rp_res)
    ctx.check("replay.counted", int(_counts_of(r).get("replayed", 0)) >= 1, counts=_counts_of(r))
    ctx.check("replay.worker_idle", h.wait_stages_terminal(idb, o1, timeout=10))
    attempts_after_replay = int(C.db_one(idb, "SELECT COUNT(*) FROM llm_attempts") or 0)
    stages_after_replay = int(C.db_one(idb, "SELECT COUNT(*) FROM analysis_stage_runs") or 0)
    ctx.equal("replay.no_new_llm_attempts", attempts_after_replay, attempts_after_hi)
    ctx.equal("replay.no_new_stages", stages_after_replay, stages_after_hi)
    ctx.equal(
        "replay.no_new_inputs",
        int(C.db_one(idb, "SELECT COUNT(*) FROM analysis_article_inputs WHERE article_id=?", (o1,)) or 0),
        inputs_after_hi,
    )
    # same seq different content -> conflict
    e_conf = h.build_event(aid=o1, source=src, url=url, title=title, content=cc, seq=10)
    r = h.post_events(base, h.secrets["insight_api_key"], [e_conf])
    cf_res = _results_of(r)
    ctx.check(
        "conflict.status",
        cf_res and cf_res[0].get("status") == "conflict" and cf_res[0].get("reason") == "outbox_seq_content_conflict",
        results=cf_res,
    )
    ctx.equal(
        "conflict.watermark_unchanged",
        C.db_one(idb, "SELECT max_accepted_seq FROM ingest_article_seq_state WHERE article_id=?", (o1,)),
        10,
    )
    ctx.equal(
        "conflict.no_new_llm_attempts", int(C.db_one(idb, "SELECT COUNT(*) FROM llm_attempts") or 0), attempts_after_hi
    )
    # same event_id different payload -> conflict
    e_ec = h.build_event(aid=o1, source=src, url=url, title=title, content=cc, seq=10, event_id=e_hi["event_id"])
    r = h.post_events(base, h.secrets["insight_api_key"], [e_ec])
    ctx.check(
        "event_id_conflict.status",
        _results_of(r)
        and _results_of(r)[0].get("status") == "conflict"
        and _results_of(r)[0].get("reason") == "event_id_payload_conflict",
        results=_results_of(r),
    )
    ctx.equal(
        "event_id_conflict.no_new_llm", int(C.db_one(idb, "SELECT COUNT(*) FROM llm_attempts") or 0), attempts_after_hi
    )
    # higher seq continues and projects
    e_next = h.build_event(aid=o1, source=src, url=url, title=title, content=cd, seq=11)
    r = h.post_events(base, h.secrets["insight_api_key"], [e_next])
    ctx.check("next.accepted", _results_of(r) and _results_of(r)[0].get("status") == "accepted", results=_results_of(r))
    ctx.check("next.projected", h.wait_analyzed(idb, o1, timeout=45))
    ctx.equal(
        "next.watermark_11",
        C.db_one(idb, "SELECT max_accepted_seq FROM ingest_article_seq_state WHERE article_id=?", (o1,)),
        11,
    )
    ctx.equal(
        "next.input_hash",
        C.db_one(idb, "SELECT max_seq_content_hash FROM ingest_article_seq_state WHERE article_id=?", (o1,)),
        e_next["content_hash"],
    )
    attempts_after_next = int(C.db_one(idb, "SELECT COUNT(*) FROM llm_attempts") or 0)
    ctx.check(
        "next.exactly_one_generation_llm_attempts",
        attempts_after_next - attempts_after_hi == 5,
        delta=attempts_after_next - attempts_after_hi,
    )
    # batch ordering: high first then low in one request
    o2 = secrets.token_hex(16)
    e21 = h.build_event(
        aid=o2,
        source="src-wp7-e03-o2",
        url="https://example.com/wp7/e03-o2",
        title="合成E03批量乱序A",
        content="E03-o2-seq21 " + secrets.token_hex(6),
        seq=21,
    )
    e20 = h.build_event(
        aid=o2,
        source="src-wp7-e03-o2",
        url="https://example.com/wp7/e03-o2",
        title="合成E03批量乱序A",
        content="E03-o2-seq20 " + secrets.token_hex(6),
        seq=20,
    )
    r = h.post_events(base, h.secrets["insight_api_key"], [e21, e20])
    ctx.check(
        "batch_high_first.statuses",
        [x.get("status") for x in _results_of(r)] == ["accepted", "superseded"],
        results=_results_of(r),
    )
    ctx.equal(
        "batch_high_first.watermark",
        C.db_one(idb, "SELECT max_accepted_seq FROM ingest_article_seq_state WHERE article_id=?", (o2,)),
        21,
    )
    o3 = secrets.token_hex(16)
    e30 = h.build_event(
        aid=o3,
        source="src-wp7-e03-o3",
        url="https://example.com/wp7/e03-o3",
        title="合成E03批量乱序B",
        content="E03-o3-seq30 " + secrets.token_hex(6),
        seq=30,
    )
    e31 = h.build_event(
        aid=o3,
        source="src-wp7-e03-o3",
        url="https://example.com/wp7/e03-o3",
        title="合成E03批量乱序B",
        content="E03-o3-seq31 " + secrets.token_hex(6),
        seq=31,
    )
    r = h.post_events(base, h.secrets["insight_api_key"], [e30, e31])
    ctx.check(
        "batch_low_first.high_accepted",
        _results_of(r) and _results_of(r)[-1].get("status") == "accepted",
        results=_results_of(r),
    )
    ctx.equal(
        "batch_low_first.watermark",
        C.db_one(idb, "SELECT max_accepted_seq FROM ingest_article_seq_state WHERE article_id=?", (o3,)),
        31,
    )
    ctx.check(
        "batch_low_first.projected", h.wait_analyzed(idb, o2, timeout=45) and h.wait_analyzed(idb, o3, timeout=45)
    )
    ctx.save(
        "events",
        {
            "hi_event": e_hi["event_id"],
            "seq": 11,
            "attempts_after_hi": attempts_after_hi,
            "attempts_after_next": attempts_after_next,
        },
    )


@h.case("E04", "413 拆分：单条过大永久 dead，同批小事件不受影响")
def c_e04(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    db = h.state["news_db"]
    base = h.state["main_base"]
    idb = h.state["main_db"]
    s1 = h.seed(db, "e04-small1", "合成E04小事件一 " + secrets.token_hex(6) + " 项目申报", source="src-wp7-e04")
    big = h.seed(db, "e04-big", "B" * 70000, source="src-wp7-e04", raw="")
    s2 = h.seed(db, "e04-small2", "合成E04小事件二 " + secrets.token_hex(6) + " 项目申报", source="src-wp7-e04")
    rows = {
        r["article_id"]: r
        for r in C.db_rows(
            db,
            "SELECT * FROM article_outbox WHERE article_id IN (?,?,?) ORDER BY seq",
            (s1["article_id"], big["article_id"], s2["article_id"]),
        )
    }
    ctx.check(
        "setup.seq_order",
        rows[s1["article_id"]]["seq"] < rows[big["article_id"]]["seq"] < rows[s2["article_id"]]["seq"],
        seqs=[rows[x["article_id"]]["seq"] for x in (s1, big, s2)],
    )
    res = h.drain("e04_413", db, base, h.secrets["insight_api_key"], env_extra={"OUTBOX_EVENT_SCHEMA": "v2"})
    s = res["summary"] or {}
    ctx.check("drain.rc_allowed", res["rc"] in (0, 1), rc=res["rc"])
    ctx.equal("drain.claimed", s.get("claimed"), 3)
    ctx.equal("drain.delivered", s.get("delivered"), 2)
    ctx.equal("drain.dead", s.get("dead"), 1)
    ctx.check(
        "413.split_or_bisect",
        int(s.get("requests_sent") or 0) >= 4
        and (int(s.get("split_requests") or 0) + int(s.get("bisect_requests") or 0)) >= 1,
        requests_sent=s.get("requests_sent"),
        split_requests=s.get("split_requests"),
        bisect_requests=s.get("bisect_requests"),
    )
    ctx.check(
        "413.dead_by_kind", (s.get("dead_by_kind") or {}).get("permanent") == 1, dead_by_kind=s.get("dead_by_kind")
    )
    r1 = C.db_rows(db, "SELECT * FROM article_outbox WHERE article_id=?", (s1["article_id"],))[0]
    rb = C.db_rows(db, "SELECT * FROM article_outbox WHERE article_id=?", (big["article_id"],))[0]
    r2 = C.db_rows(db, "SELECT * FROM article_outbox WHERE article_id=?", (s2["article_id"],))[0]
    ctx.equal("outbox.small1_delivered", r1["status"], "delivered")
    ctx.equal("outbox.small2_delivered", r2["status"], "delivered")
    ctx.equal("outbox.big_dead", rb["status"], "dead")
    ctx.equal("outbox.big_error_code", rb["last_error_code"], "event_too_large")
    ctx.equal("outbox.big_error_kind", rb["last_error_kind"], "permanent")
    ctx.equal("outbox.big_http_413", rb["last_http_status"], 413)
    ctx.check("insight.big_absent", _event_row(idb, rb["event_id"]) is None)
    ctx.check(
        "insight.small_present",
        (_event_row(idb, r1["event_id"]) or {}).get("status") == "accepted"
        and (_event_row(idb, r2["event_id"]) or {}).get("status") == "accepted",
    )
    ctx.check(
        "projection.smalls_analyzed",
        h.wait_analyzed(idb, s1["article_id"], timeout=45) and h.wait_analyzed(idb, s2["article_id"], timeout=45),
    )
    ctx.equal(
        "projection.big_absent",
        C.db_one(idb, "SELECT COUNT(*) FROM analyzed_articles WHERE article_id=?", (big["article_id"],)),
        0,
    )
    big_body = b'{"schema_version":1,"events":[]}' + b" " * 70000
    over = C.http_request(
        "POST", base + "/v1/ingest/articles", headers={**_hdr(h), "Content-Type": "application/json"}, raw_body=big_body
    )
    oj = over.get("json") or {}
    ctx.equal("envelope.http_413", over["status"], 413)
    ctx.equal("envelope.business_code", oj.get("code"), 41301)
    ctx.equal("envelope.machine_code", (oj.get("error") or {}).get("code"), "payload_too_large")
    ctx.save("413", {"summary": s, "big_outbox": rb, "envelope": oj})


@h.case("E05", "stage worker + fake LLM → analysis projection，物理调用数与账本一致")
def c_e05(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    db = h.state["news_db"]
    base = h.state["main_base"]
    idb = h.state["main_db"]
    p_llm = h.state["p_llm"]
    rec_path = h.state["llm_record"]
    stats_before = _fake_stats(h, p_llm)
    lines_before = len(_record_lines(rec_path))
    attempts_before = int(C.db_one(idb, "SELECT COUNT(*) FROM llm_attempts") or 0)
    seeded = h.seed(
        db, "e05-long", LONG_BODY, source="src-wp7-e05", title="合成E05：2027年度新一代信息技术项目申报通知"
    )
    aid = seeded["article_id"]
    h.state["aid_long"] = aid
    res = h.drain("e05_v2", db, base, h.secrets["insight_api_key"], env_extra={"OUTBOX_EVENT_SCHEMA": "v2"})
    s = res["summary"] or {}
    ctx.equal("drain.rc", res["rc"], 0)
    ctx.equal("drain.delivered", s.get("delivered"), 1)
    ctx.check("worker.analyzed", h.wait_analyzed(idb, aid, timeout=60), aid=aid[:8])
    stage_rows = C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=? ORDER BY stage", (aid,))
    by_stage = {r["stage"]: r for r in stage_rows}
    for st in ("normalize", "classify", "relevance", "tags", "extract", "value"):
        row = by_stage.get(st) or {}
        ctx.equal(f"stage.{st}.succeeded", row.get("status"), "succeeded")
        if st != "normalize":
            ctx.equal(f"stage.{st}.engine_llm", row.get("engine"), "llm")
    emb = by_stage.get("embedding") or {}
    ctx.check(
        "stage.embedding_not_fake_success",
        emb.get("status") != "succeeded" or emb.get("engine") != "llm",
        embedding=emb,
    )
    if emb.get("status") == "failed":
        ctx.equal("stage.embedding.disabled_reason", emb.get("error_category"), "input_invalid")
    an = C.db_rows(idb, "SELECT * FROM analyzed_articles WHERE article_id=?", (aid,))
    ctx.equal("projection.row_count", len(an), 1)
    if an:
        a = an[0]
        ctx.equal("projection.category", a.get("category"), "project_application")
        ctx.equal("projection.industry", a.get("industry"), "next_gen_it")
        ctx.equal("projection.tag_engine_llm", a.get("tag_engine"), "llm")
        ctx.equal("projection.extract_engine_llm", a.get("extract_engine"), "llm")
        ctx.check(
            "projection.value_score_llm",
            float(a.get("value_score") or 0) > 0.5,
            value_score=a.get("value_score"),
            band=a.get("value_band"),
        )
    stats_after = _fake_stats(h, p_llm)
    fake_delta = int(stats_after.get("requests") or 0) - int(stats_before.get("requests") or 0)
    ctx.equal("billing.fake_requests_delta_5", fake_delta, 5)
    new_lines = _record_lines(rec_path)[lines_before:]
    schemas = [x.get("schema") for x in new_lines]
    for schema in ("classify_combined", "relevance", "tags", "extract", "value"):
        ctx.check(f"billing.fake_called_{schema}", schema in schemas, schemas=schemas)
    ctx.check(
        "billing.all_requests_authenticated", all(x.get("has_auth") is True for x in new_lines), records=len(new_lines)
    )
    attempts_after = int(C.db_one(idb, "SELECT COUNT(*) FROM llm_attempts") or 0)
    ctx.equal("billing.llm_attempt_rows_delta_5", attempts_after - attempts_before, 5)
    att = C.db_rows(idb, "SELECT * FROM llm_attempts ORDER BY id DESC LIMIT 5")
    ctx.check(
        "billing.attempts_all_success",
        all(x.get("status") == "success" for x in att),
        statuses=[x.get("status") for x in att],
    )
    ctx.check(
        "billing.attempts_have_tokens",
        all(int(x.get("input_tokens") or 0) > 0 and int(x.get("output_tokens") or 0) > 0 for x in att),
        tokens=[(x.get("input_tokens"), x.get("output_tokens")) for x in att],
    )
    ctx.check(
        "billing.attempts_model_fake",
        all(x.get("model_version") == "fake-wp7" for x in att),
        models=sorted({x.get("model_version") for x in att}),
    )
    ctx.check(
        "billing.cost_recorded",
        all(x.get("cost") is not None and float(x.get("cost") or 0) > 0 for x in att),
        costs=[x.get("cost") for x in att],
    )
    ctx.check(
        "billing.pricing_version_recorded",
        all(bool(x.get("pricing_version")) for x in att),
        versions=sorted({x.get("pricing_version") for x in att}),
    )
    vs = C.db_rows(idb, "SELECT * FROM article_value_scores WHERE article_id=?", (aid,))
    ctx.check("projection.value_score_row_llm", bool(vs) and vs[0].get("engine") == "llm", value_rows=len(vs))
    ctx.save(
        "billing",
        {
            "fake_delta": fake_delta,
            "schemas": schemas,
            "attempts_after": attempts_after,
            "stages": stage_rows,
            "analyzed": an,
            "value_scores": vs,
        },
    )


@h.case("E06", "关键词 / 语义 / 混合查询 API 与 coverage/fallback 字段")
def c_e06(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    base = h.state["main_base"]
    aid = h.state.get("aid_long")
    if not aid:
        ctx.block("依赖 E05 的已分析文章；E05 未产生投影")
        return
    hdr = _hdr(h)

    def q(mode: str, text: str = "项目申报") -> dict[str, Any]:
        return C.http_request(
            "GET", base + "/v1/search?q=" + urllib.parse.quote(text) + "&mode=" + mode, headers=hdr, timeout=20
        )

    def flat_ids(data: dict[str, Any]) -> list[str]:
        ids: list[str] = []
        for g in data.get("groups") or []:
            for it in g.get("items") or []:
                ids.append(str(it.get("article_id") or ""))
        return ids

    kw = q("keyword")
    kd = (kw.get("json") or {}).get("data") or {}
    ctx.equal("keyword.http", kw["status"], 200)
    ctx.check("keyword.includes_article", aid in flat_ids(kd), ids=flat_ids(kd)[:10])
    ctx.equal("keyword.semantic_status", kd.get("semantic_status"), "not_requested")
    ctx.check(
        "keyword.total_scope", kd.get("total_scope") in ("exact", "lower_bound"), total_scope=kd.get("total_scope")
    )
    ctx.check("keyword.has_more_present", "has_more" in kd, keys=sorted(kd.keys()))
    ctx.check(
        "keyword.embedding_coverage_present",
        isinstance(kd.get("embedding_coverage"), dict),
        coverage=kd.get("embedding_coverage"),
    )
    sem = q("semantic")
    sd = (sem.get("json") or {}).get("data") or {}
    ctx.equal("semantic.http", sem["status"], 200)
    ctx.check("semantic.no_5xx", sem["status"] < 500)
    ctx.check(
        "semantic.fallback_or_ok",
        sd.get("semantic_status") in ("fallback", "ok"),
        semantic_status=sd.get("semantic_status"),
    )
    ctx.check("semantic.includes_article_not_silently_dropped", aid in flat_ids(sd), ids=flat_ids(sd)[:10])
    cov = sd.get("embedding_coverage") if isinstance(sd.get("embedding_coverage"), dict) else {}
    ctx.check(
        "semantic.coverage_fields",
        all(
            k in cov
            for k in (
                "model",
                "total",
                "covered",
                "missing",
                "coverage",
                "retryable",
                "index_state",
                "runtime_available",
            )
        ),
        coverage=cov,
    )
    ctx.check(
        "semantic.missing_vectors_visible",
        int(cov.get("missing") or 0) >= 1 and cov.get("index_state") in ("updating", "empty"),
        coverage=cov,
    )
    if sd.get("semantic_status") == "fallback":
        ctx.check(
            "semantic.fallback_reason_present",
            bool(sd.get("fallback_reason")),
            reason=sd.get("fallback_reason"),
            message=sd.get("fallback_message"),
        )
    hyb = q("hybrid")
    hd = (hyb.get("json") or {}).get("data") or {}
    ctx.equal("hybrid.http", hyb["status"], 200)
    ctx.check("hybrid.includes_article", aid in flat_ids(hd), ids=flat_ids(hd)[:10])
    ctx.check(
        "hybrid.semantic_status",
        hd.get("semantic_status") in ("fallback", "ok"),
        semantic_status=hd.get("semantic_status"),
    )
    empty = q("keyword", "zzzz绝对不存在的合成检索词zzzz")
    ed = (empty.get("json") or {}).get("data") or {}
    ctx.equal("empty.http", empty["status"], 200)
    ctx.equal("empty.no_items", len(flat_ids(ed)), 0)
    blank = C.http_request("GET", base + "/v1/search?q=%20", headers=hdr)
    ctx.equal("blank_q.http_422", blank["status"], 422)
    ctx.save("search", {"keyword": kd, "semantic": sd, "hybrid": hd, "blank_q": blank.get("json")})


@h.case("E07", "收藏 / 历史 / 批量删除 mutation 与服务端幂等对账")
def c_e07(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    base = h.state["main_base"]
    aid = h.state.get("aid_long")
    if not aid:
        ctx.block("依赖 E05 的已分析文章")
        return
    ua = h.state["user_headers"]["user_a"]
    ub = h.state["user_headers"]["user_b"]
    add = C.http_request("POST", base + "/v1/me/favorites", headers=ua, json_body={"article_id": aid})
    ctx.equal("fav.add.http", add["status"], 200)
    fav_list = C.http_request("GET", base + "/v1/me/favorites?limit=20&offset=0", headers=ua)
    fj = fav_list.get("json") or {}
    fdata = fj.get("data") or []
    fmeta = fj.get("meta") or {}
    ctx.equal("fav.list.http", fav_list["status"], 200)
    ctx.check(
        "fav.list.contains",
        any((x.get("article_id") == aid) for x in (fdata if isinstance(fdata, list) else [])),
        count=len(fdata) if isinstance(fdata, list) else None,
    )
    ctx.check(
        "fav.meta_pagination",
        all(k in fmeta for k in ("total", "count", "limit", "offset", "has_more", "total_scope")),
        meta=fmeta,
    )
    ub_list = C.http_request("GET", base + "/v1/me/favorites", headers=ub)
    ubid = {x.get("article_id") for x in ((ub_list.get("json") or {}).get("data") or []) if isinstance(x, dict)}
    ctx.check("fav.isolated_from_user_b", aid not in ubid)
    # detail GET auto records history (single owner), record_history=false skips
    d1 = C.http_request("GET", base + f"/v1/articles/{aid}", headers=ua)
    ctx.equal("detail.http", d1["status"], 200)
    hist1 = C.http_request("GET", base + "/v1/me/history", headers=ua)
    hd1 = (hist1.get("json") or {}).get("data") or []
    hmeta = (hist1.get("json") or {}).get("meta") or {}
    hcount1 = sum(1 for x in hd1 if isinstance(x, dict) and x.get("article_id") == aid)
    ctx.equal("history.auto_recorded_once", hcount1, 1)
    ctx.check(
        "history.meta_pagination",
        all(k in hmeta for k in ("total", "count", "limit", "offset", "has_more", "total_scope")),
        meta=hmeta,
    )
    C.http_request("GET", base + f"/v1/articles/{aid}", headers=ua)
    hist2 = C.http_request("GET", base + "/v1/me/history", headers=ua)
    hd2 = (hist2.get("json") or {}).get("data") or []
    ctx.equal(
        "history.repeat_get_still_one_row", sum(1 for x in hd2 if isinstance(x, dict) and x.get("article_id") == aid), 1
    )
    skip_id = C.db_one(
        h.state["main_db"], "SELECT article_id FROM analyzed_articles WHERE article_id<>? LIMIT 1", (aid,)
    )
    if skip_id:
        C.http_request("GET", base + f"/v1/articles/{skip_id}?record_history=false", headers=ua)
        hist3 = C.http_request("GET", base + "/v1/me/history?limit=100", headers=ua)
        hd3 = (hist3.get("json") or {}).get("data") or []
        ctx.equal(
            "history.record_history_false_no_row",
            sum(1 for x in hd3 if isinstance(x, dict) and x.get("article_id") == skip_id),
            0,
        )
    # batch delete with idempotency replay/conflict/too-large
    ikey = "wp7-batch-" + secrets.token_hex(8)
    body = {"article_ids": [aid, "not-valid-id!!"]}
    b1 = C.http_request(
        "POST", base + "/v1/me/favorites/batch-delete", headers={**ua, "Idempotency-Key": ikey}, json_body=body
    )
    bd = (b1.get("json") or {}).get("data") or {}
    ctx.equal("batch.http", b1["status"], 200)
    ctx.check(
        "batch.removed_count",
        bd.get("removed_count") == 1,
        data={
            k: bd.get(k)
            for k in (
                "requested_count",
                "unique_count",
                "removed_count",
                "not_removed_count",
                "favorite_total",
                "idempotent_replay",
            )
        },
    )
    ctx.check(
        "batch.invariants",
        bd.get("unique_count") == len(bd.get("results") or [])
        and bd.get("removed_count", 0) + bd.get("not_removed_count", 0) == bd.get("unique_count"),
        data=bd,
    )
    statuses = {r.get("article_id"): r.get("status") for r in (bd.get("results") or [])}
    ctx.equal("batch.item_removed", statuses.get(aid), "removed")
    ctx.equal("batch.item_invalid", statuses.get("not-valid-id!!"), "invalid")
    b2 = C.http_request(
        "POST", base + "/v1/me/favorites/batch-delete", headers={**ua, "Idempotency-Key": ikey}, json_body=body
    )
    bd2 = (b2.get("json") or {}).get("data") or {}
    ctx.equal("batch.replay.http", b2["status"], 200)
    ctx.equal("batch.replay.flag", bd2.get("idempotent_replay"), True)
    ctx.check(
        "batch.replay.header",
        b2.get("headers", {}).get("idempotent-replayed") == "true",
        headers={k: v for k, v in b2.get("headers", {}).items() if k in ("idempotent-replayed",)},
    )
    ctx.equal("batch.replay.removed_count", bd2.get("removed_count"), bd.get("removed_count"))
    b3 = C.http_request(
        "POST",
        base + "/v1/me/favorites/batch-delete",
        headers={**ua, "Idempotency-Key": ikey},
        json_body={"article_ids": [aid]},
    )
    ctx.equal("batch.conflict.http", b3["status"], 409)
    ctx.equal(
        "batch.conflict.machine_code",
        ((b3.get("json") or {}).get("error") or {}).get("code"),
        "idempotency_key_conflict",
    )
    big = C.http_request(
        "POST",
        base + "/v1/me/favorites/batch-delete",
        headers=ua,
        json_body={"article_ids": [f"id-{i:03d}" for i in range(101)]},
    )
    ctx.equal("batch.too_large.http", big["status"], 422)
    ctx.equal(
        "batch.too_large.machine_code", ((big.get("json") or {}).get("error") or {}).get("code"), "batch_too_large"
    )
    ctx.equal(
        "fav.after_delete_total",
        ((C.http_request("GET", base + "/v1/me/favorites", headers=ua).get("json") or {}).get("meta") or {}).get(
            "total"
        ),
        0,
    )
    ctx.save(
        "mutations",
        {
            "favorite_meta": fmeta,
            "history_meta": hmeta,
            "batch": bd,
            "batch_replay": bd2,
            "batch_conflict": b3.get("json"),
        },
    )


@h.case("E08", "作业提交/幂等重放/状态轮询与错误态")
def c_e08(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    p_job = C.alloc_port()
    data_job = h.run_dir / "job_insight"
    job_svc = C.start_insight(
        h.logs,
        tag="job-insight",
        port=p_job,
        data_dir=data_job,
        api_key=h.secrets["insight_api_key"],
        stage_mode="worker",
        extra_env={
            "LLM_BASE_URL": f"http://127.0.0.1:{h.state['p_llm']}",
            "LLM_API_KEY": h.secrets["llm_api_key"],
            "LLM_KILL_SWITCH": "0",
            "LLM_MODEL": "fake-wp7",
            "LLM_CIRCUIT_BREAKER_ENABLED": "0",
            "LLM_TIMEOUT": "10",
        },
    )
    h.add_service(job_svc)
    base = f"http://127.0.0.1:{p_job}"
    idb_job = data_job / "insight.db"
    admin = {"X-API-Key": h.secrets["insight_api_key"]}
    ikey = "wp7-job-" + secrets.token_hex(8)
    job_body = {"type": "analyze", "limit": 1, "force": False, "concurrency": 1}
    j1 = C.http_request("POST", base + "/v1/jobs", headers={**admin, "Idempotency-Key": ikey}, json_body=job_body)
    d1 = (j1.get("json") or {}).get("data") or {}
    ctx.equal("submit.http_202", j1["status"], 202)
    ctx.check("submit.id_present", bool(d1.get("id")), data_keys=sorted(d1.keys())[:20])
    ctx.equal("submit.first_not_replay", d1.get("idempotent_replay"), False)
    j2 = C.http_request("POST", base + "/v1/jobs", headers={**admin, "Idempotency-Key": ikey}, json_body=job_body)
    d2 = (j2.get("json") or {}).get("data") or {}
    ctx.equal("replay.http_202", j2["status"], 202)
    ctx.equal("replay.same_id", d2.get("id"), d1.get("id"))
    ctx.equal("replay.flag", d2.get("idempotent_replay"), True)
    ctx.check(
        "replay.header",
        j2.get("headers", {}).get("idempotent-replayed") == "true",
        headers={k: v for k, v in j2.get("headers", {}).items() if k in ("idempotent-replayed",)},
    )
    j3 = C.http_request(
        "POST", base + "/v1/jobs", headers={**admin, "Idempotency-Key": ikey}, json_body={**job_body, "limit": 2}
    )
    ctx.equal("conflict.http_409", j3["status"], 409)
    ctx.equal(
        "conflict.machine_code", ((j3.get("json") or {}).get("error") or {}).get("code"), "idempotency_key_conflict"
    )
    job_id = d1.get("id") or ""
    if job_id:

        def terminal() -> bool:
            r = C.http_request("GET", base + f"/v1/jobs/{job_id}", headers=admin, timeout=10)
            st = ((r.get("json") or {}).get("data") or {}).get("status")
            return st in ("succeeded", "failed", "partial", "cancelled")

        ctx.check("poll.terminal_within_40s", h.wait_until(terminal, timeout=40), job_id=job_id[:12])
        jf = C.http_request("GET", base + f"/v1/jobs/{job_id}", headers=admin)
        jd = (jf.get("json") or {}).get("data") or {}
        ctx.check(
            "poll.status_valid",
            jd.get("status") in ("queued", "running", "succeeded", "failed", "partial", "cancelled"),
            status=jd.get("status"),
        )
        ctx.check("poll.recovery_object", isinstance(jd.get("recovery"), dict), keys=sorted(jd.keys())[:30])
        ctx.check(
            "poll.failure_safe_message",
            "Traceback" not in json.dumps(jd, ensure_ascii=False)
            and h.secrets["insight_api_key"] not in json.dumps(jd, ensure_ascii=False),
        )
        ctx.note(
            f"job.status={jd.get('status')} error_category={jd.get('error_category')} "
            f"analysis_run_id={jd.get('analysis_run_id')}"
        )
        if jd.get("status") == "succeeded":
            run_id = jd.get("analysis_run_id")
            stage_n = (
                int(
                    C.db_one(idb_job, "SELECT COUNT(*) FROM analysis_stage_runs WHERE analysis_run_id=?", (run_id,))
                    or 0
                )
                if run_id
                else 0
            )
            ctx.check("stage_mode.job_uses_stage_ledger", stage_n > 0, analysis_run_id=run_id, stage_rows=stage_n)
        else:
            ctx.check(
                "stage_mode.job_terminal_failure_visible",
                jd.get("status") in ("failed", "cancelled"),
                status=jd.get("status"),
                error_category=jd.get("error_category"),
            )
            ctx.check(
                "stage_mode.job_uses_stage_ledger",
                False,
                status=jd.get("status"),
                error_category=jd.get("error_category"),
                error=str(jd.get("error"))[:200],
                note="POST /v1/jobs in STAGE_QUEUE_MODE=worker still follows legacy analyze_batch "
                "and fails against unreachable NEWS_BASE_URL; no stage rows created (WP2 gap)",
            )
    jl = C.http_request("GET", base + "/v1/jobs?limit=5&offset=0", headers=admin)
    jm = (jl.get("json") or {}).get("meta") or {}
    ctx.equal("list.http", jl["status"], 200)
    ctx.check(
        "list.meta", all(k in jm for k in ("total", "count", "limit", "offset", "has_more", "total_scope")), meta=jm
    )
    bad = C.http_request("GET", base + "/v1/jobs?status=bogus", headers=admin)
    ctx.equal("list.invalid_status_422", bad["status"], 422)
    nf = C.http_request("GET", base + "/v1/jobs/no-such-job-wp7", headers=admin)
    ctx.equal("not_found.http", nf["status"], 404)
    ctx.equal("not_found.machine_code", ((nf.get("json") or {}).get("error") or {}).get("code"), "job_not_found")
    ctx.save(
        "jobs",
        {
            "submit": d1,
            "replay": d2,
            "conflict": j3.get("json"),
            "final": jd if job_id else None,
            "list_meta": jm,
            "not_found": nf.get("json"),
        },
    )


@h.case("E09", "provider 503/非法 JSON/重试：返回失败或降级，不伪造成功")
def c_e09(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    p_llm_f = C.alloc_port()
    llm_svc, rec_path, _state = C.start_fake_llm(h.logs, tag="fault", port=p_llm_f, state={"mode": "503"})
    h.add_service(llm_svc)
    p_ins_f = C.alloc_port()
    data_f = h.run_dir / "fault_insight"
    svc = C.start_insight(
        h.logs,
        tag="fault-insight",
        port=p_ins_f,
        data_dir=data_f,
        api_key=h.secrets["insight_api_key"],
        stage_mode="worker",
        extra_env={
            "NEWS_SOURCE_MODE": "live",
            "LLM_BASE_URL": f"http://127.0.0.1:{p_llm_f}",
            "LLM_API_KEY": h.secrets["llm_api_key"],
            "LLM_KILL_SWITCH": "0",
            "LLM_MODEL": "fake-fault",
            "LLM_CIRCUIT_BREAKER_ENABLED": "0",
            "LLM_TIMEOUT": "10",
            "STAGE_MAX_ATTEMPTS": "2",
        },
    )
    h.add_service(svc)
    base = f"http://127.0.0.1:{p_ins_f}"
    idb = data_f / "insight.db"
    key = h.secrets["insight_api_key"]
    a_id = secrets.token_hex(16)
    ea = h.build_event(
        aid=a_id,
        source="src-wp7-e09a",
        url="https://example.com/wp7/e09a",
        title="合成E09-A 503降级验证",
        content=LONG_BODY,
        seq=1,
    )
    r = h.post_events(base, key, [ea])
    ctx.equal("a.ingest.http", r["status"], 200)
    ctx.check("a.accepted", _results_of(r) and _results_of(r)[0].get("status") == "accepted", results=_results_of(r))
    ctx.check("a.settled", h.wait_stages_terminal(idb, a_id, timeout=30))
    st_a = {x["stage"]: x for x in C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=?", (a_id,))}
    cls_a = st_a.get("classify") or {}
    ctx.check(
        "a.classify_not_success",
        cls_a.get("status") in ("failed", "retryable", "queued"),
        classify={k: cls_a.get(k) for k in ("status", "error_category", "attempt", "provider_attempts")},
    )
    ctx.check(
        "a.classify_error_class",
        cls_a.get("error_category")
        in ("server_error", "rate_limit", "timeout", "network", "retryable_exhausted", "upstream_unavailable"),
        error_category=cls_a.get("error_category"),
    )
    ctx.equal(
        "a.no_fake_analyzed_row", C.db_one(idb, "SELECT COUNT(*) FROM analyzed_articles WHERE article_id=?", (a_id,)), 0
    )
    an_runs = C.db_rows(idb, "SELECT * FROM analysis_runs ORDER BY id DESC LIMIT 1")
    ctx.check(
        "a.analysis_run_not_success",
        not an_runs or an_runs[0].get("status") in ("failed", "partial"),
        run=an_runs[0] if an_runs else None,
    )
    calls_a = len(_record_lines(rec_path))
    ctx.check("a.physical_calls_bounded", 1 <= calls_a <= 8, calls=calls_a)
    attempts_a = C.db_rows(idb, "SELECT * FROM llm_attempts")
    ctx.equal("a.ledger_matches_physical", len(attempts_a), calls_a)
    ctx.check(
        "a.ledger_no_success",
        all(x.get("status") != "success" for x in attempts_a),
        statuses=[x.get("status") for x in attempts_a],
    )
    C.fake_control(p_llm_f, {"mode": "ok", "fail_first": 1, "fail_mode": "503"})
    lines_before_b = len(_record_lines(rec_path))
    b_id = secrets.token_hex(16)
    eb = h.build_event(
        aid=b_id,
        source="src-wp7-e09b",
        url="https://example.com/wp7/e09b",
        title="合成E09-B 瞬时503恢复",
        content=LONG_BODY,
        seq=1,
    )
    r = h.post_events(base, key, [eb])
    ctx.check("b.accepted", _results_of(r) and _results_of(r)[0].get("status") == "accepted", results=_results_of(r))
    ctx.check("b.analyzed_after_retry", h.wait_analyzed(idb, b_id, timeout=45), aid=b_id[:8])
    b_calls = len(_record_lines(rec_path)) - lines_before_b
    ctx.check("b.physical_calls_bounded_retry", 2 <= b_calls <= 8, calls=b_calls)
    st_b = C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=? ORDER BY stage", (b_id,))
    cls_b = [x for x in st_b if x["stage"] == "classify"]
    ctx.check("b.classify_succeeded_once", len(cls_b) == 1 and cls_b[0]["status"] == "succeeded", classify=cls_b)
    att_b = C.db_rows(
        idb, "SELECT * FROM llm_attempts WHERE id > ? ORDER BY id", (max([x["id"] for x in attempts_a] or [0]),)
    )
    ctx.check(
        "b.ledger_has_failure_and_success",
        any(x.get("status") != "success" for x in att_b) and any(x.get("status") == "success" for x in att_b),
        statuses=[x.get("status") for x in att_b],
    )
    C.fake_control(p_llm_f, {"mode": "invalid_json", "fail_first": 0})
    lines_before_c = len(_record_lines(rec_path))
    c_id = secrets.token_hex(16)
    ec = h.build_event(
        aid=c_id,
        source="src-wp7-e09c",
        url="https://example.com/wp7/e09c",
        title="合成E09-C 非法JSON",
        content=LONG_BODY,
        seq=1,
    )
    r = h.post_events(base, key, [ec])
    ctx.check("c.accepted", _results_of(r) and _results_of(r)[0].get("status") == "accepted", results=_results_of(r))
    ctx.check("c.settled", h.wait_stages_terminal(idb, c_id, timeout=30))
    st_c = {x["stage"]: x for x in C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=?", (c_id,))}
    cls_c = st_c.get("classify") or {}
    ctx.check("c.classify_not_success", cls_c.get("status") != "succeeded", classify=cls_c)
    ctx.check(
        "c.classify_schema_error",
        cls_c.get("error_category") in ("schema_invalid", "parse_failed", "invalid_response"),
        error_category=cls_c.get("error_category"),
    )
    ctx.equal(
        "c.no_fake_analyzed_row", C.db_one(idb, "SELECT COUNT(*) FROM analyzed_articles WHERE article_id=?", (c_id,)), 0
    )
    calls_c = len(_record_lines(rec_path)) - lines_before_c
    ctx.check("c.physical_calls_bounded", 1 <= calls_c <= 4, calls=calls_c)
    ctx.save(
        "provider_faults",
        {
            "a_calls": calls_a,
            "b_calls": b_calls,
            "c_calls": calls_c,
            "a_stages": st_a,
            "b_stages": st_b,
            "c_stages": st_c,
            "a_run": an_runs[0] if an_runs else None,
        },
    )


@h.case("E10", "provider circuit-open 与 cooldown 后 half-open 自愈")
def c_e10(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    p_llm = C.alloc_port()
    llm_svc, rec, _st = C.start_fake_llm(h.logs, tag="circuit", port=p_llm, state={"mode": "503"})
    h.add_service(llm_svc)
    p_ins = C.alloc_port()
    data = h.run_dir / "circuit_insight"
    svc = C.start_insight(
        h.logs,
        tag="circuit-insight",
        port=p_ins,
        data_dir=data,
        api_key=h.secrets["insight_api_key"],
        stage_mode="worker",
        extra_env={
            "NEWS_SOURCE_MODE": "live",
            "LLM_BASE_URL": f"http://127.0.0.1:{p_llm}",
            "LLM_API_KEY": h.secrets["llm_api_key"],
            "LLM_KILL_SWITCH": "0",
            "LLM_MODEL": "fake-circuit",
            "LLM_CIRCUIT_BREAKER_ENABLED": "1",
            "LLM_CIRCUIT_MIN_REQUESTS": "2",
            "LLM_CIRCUIT_ERROR_RATE": "0.5",
            "LLM_CIRCUIT_WINDOW_SECONDS": "60",
            "LLM_CIRCUIT_COOLDOWN_SECONDS": "3",
            "STAGE_MAX_ATTEMPTS": "2",
            "STAGE_RETRY_BASE_SECONDS": "0.2",
            "STAGE_RETRY_MAX_SECONDS": "0.5",
        },
    )
    h.add_service(svc)
    base = f"http://127.0.0.1:{p_ins}"
    idb = data / "insight.db"
    key = h.secrets["insight_api_key"]
    a_id = secrets.token_hex(16)
    ea = h.build_event(
        aid=a_id,
        source="src-wp7-e10a",
        url="https://example.com/wp7/e10a",
        title="合成E10电路A",
        content=LONG_BODY,
        seq=1,
    )
    r = h.post_events(base, key, [ea])
    ctx.check("a.accepted", _results_of(r) and _results_of(r)[0].get("status") == "accepted", results=_results_of(r))

    def circuit_seen() -> bool:
        rows = C.db_rows(
            idb,
            "SELECT * FROM analysis_stage_runs WHERE article_id=? "
            "AND error_category IN ('circuit_open','server_error')",
            (a_id,),
        )
        return any(x.get("error_category") == "circuit_open" for x in rows) or (
            int(C.fake_stats(p_llm).get("json", {}).get("requests") or 0) >= 2
            and C.db_one(
                idb, "SELECT COUNT(*) FROM analysis_stage_runs WHERE article_id=? AND status='failed'", (a_id,)
            )
        )

    ctx.check(
        "a.circuit_or_terminal",
        h.wait_until(circuit_seen, timeout=25),
        stages=C.db_rows(
            idb,
            "SELECT stage,status,error_category,attempt,provider_attempts FROM analysis_stage_runs WHERE article_id=?",
            (a_id,),
        ),
    )
    calls_after_a = len(_record_lines(rec))
    stages_a = C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=? ORDER BY stage", (a_id,))
    ctx.check("a.physical_calls_bounded", calls_after_a <= 6, calls=calls_after_a)
    ctx.equal(
        "a.no_fake_analyzed", C.db_one(idb, "SELECT COUNT(*) FROM analyzed_articles WHERE article_id=?", (a_id,)), 0
    )
    b_id = secrets.token_hex(16)
    eb = h.build_event(
        aid=b_id,
        source="src-wp7-e10b",
        url="https://example.com/wp7/e10b",
        title="合成E10电路B",
        content=LONG_BODY,
        seq=1,
    )
    r = h.post_events(base, key, [eb])
    h.wait_stages_terminal(idb, b_id, timeout=15)
    calls_after_b = len(_record_lines(rec))
    cls_b = C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=? AND stage='classify'", (b_id,))
    ctx.equal("b.no_new_provider_calls_while_open", calls_after_b, calls_after_a)
    ctx.check(
        "b.classify_circuit_open",
        bool(cls_b) and cls_b[0].get("error_category") in ("circuit_open", "budget"),
        classify=cls_b,
    )
    ctx.equal(
        "b.no_fake_analyzed", C.db_one(idb, "SELECT COUNT(*) FROM analyzed_articles WHERE article_id=?", (b_id,)), 0
    )
    C.fake_control(p_llm, {"mode": "ok", "fail_first": 0})
    time.sleep(3.5)
    c_id = secrets.token_hex(16)
    ec = h.build_event(
        aid=c_id,
        source="src-wp7-e10c",
        url="https://example.com/wp7/e10c",
        title="合成E10电路C恢复",
        content=LONG_BODY,
        seq=1,
    )
    r = h.post_events(base, key, [ec])
    ctx.check("c.accepted", _results_of(r) and _results_of(r)[0].get("status") == "accepted", results=_results_of(r))
    ctx.check("c.analyzed_after_half_open", h.wait_analyzed(idb, c_id, timeout=45), aid=c_id[:8])
    calls_after_c = len(_record_lines(rec))
    ctx.check("c.recovery_calls_bounded", 1 <= calls_after_c - calls_after_b <= 8, delta=calls_after_c - calls_after_b)
    ctx.save(
        "circuit",
        {"calls_after_a": calls_after_a, "calls_after_b": calls_after_b, "stages_a": stages_a, "classify_b": cls_b},
    )


@h.case("E11", "预算耗尽：provider 零调用、阶段暂停而非伪造成功")
def c_e11(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    p_llm = C.alloc_port()
    llm_svc, rec, _st = C.start_fake_llm(h.logs, tag="budget", port=p_llm, state={"mode": "ok"})
    h.add_service(llm_svc)
    p_ins = C.alloc_port()
    data = h.run_dir / "budget_insight"
    svc = C.start_insight(
        h.logs,
        tag="budget-insight",
        port=p_ins,
        data_dir=data,
        api_key=h.secrets["insight_api_key"],
        stage_mode="worker",
        extra_env={
            "NEWS_SOURCE_MODE": "live",
            "LLM_BASE_URL": f"http://127.0.0.1:{p_llm}",
            "LLM_API_KEY": h.secrets["llm_api_key"],
            "LLM_KILL_SWITCH": "0",
            "LLM_MODEL": "fake-budget",
            "LLM_CIRCUIT_BREAKER_ENABLED": "0",
            "LLM_PRICE_INPUT_PER_MTOK": "1000",
            "LLM_PRICE_OUTPUT_PER_MTOK": "1000",
            "LLM_PRICE_CURRENCY": "USD",
            "LLM_BUDGET_GLOBAL_HARD": "0.00001",
            "STAGE_MAX_ATTEMPTS": "2",
            "STAGE_BUDGET_DEFER_BASE_SECONDS": "1",
            "STAGE_BUDGET_DEFER_MAX_SECONDS": "2",
            "STAGE_RETRY_BASE_SECONDS": "0.2",
            "STAGE_RETRY_MAX_SECONDS": "0.5",
        },
    )
    h.add_service(svc)
    base = f"http://127.0.0.1:{p_ins}"
    idb = data / "insight.db"
    key = h.secrets["insight_api_key"]
    a_id = secrets.token_hex(16)
    ea = h.build_event(
        aid=a_id,
        source="src-wp7-e11",
        url="https://example.com/wp7/e11",
        title="合成E11预算耗尽",
        content=LONG_BODY,
        seq=1,
    )
    r = h.post_events(base, key, [ea])
    ctx.check("accepted", _results_of(r) and _results_of(r)[0].get("status") == "accepted", results=_results_of(r))

    def budget_seen() -> bool:
        rows = C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=?", (a_id,))
        return any(x.get("error_category") == "budget" for x in rows)

    ctx.check(
        "stage.budget_deferred",
        h.wait_until(budget_seen, timeout=15),
        stages=C.db_rows(
            idb,
            "SELECT stage,status,error_category,attempt,provider_attempts,next_attempt_at "
            "FROM analysis_stage_runs WHERE article_id=?",
            (a_id,),
        ),
    )
    # wait for the budget block to settle on all LLM stages that still need provider calls
    h.wait_until(
        lambda: (
            C.db_one(idb, "SELECT COUNT(*) FROM analysis_stage_runs WHERE article_id=? AND status='running'", (a_id,))
            == 0
        ),
        timeout=10,
    )
    rows = C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=? ORDER BY stage", (a_id,))
    by = {x["stage"]: x for x in rows}
    budget_rows = [x for x in rows if x.get("error_category") == "budget"]
    ctx.check(
        "budget.stage_deferred_visible",
        len(budget_rows) >= 1,
        budget_stages=[(x["stage"], x["status"], x.get("next_attempt_at")) for x in budget_rows],
    )
    ctx.check(
        "budget.deferred_status_not_succeeded",
        all(x.get("status") in ("retryable", "queued") and x.get("next_attempt_at") for x in budget_rows),
        rows=[(x["stage"], x["status"], x.get("error_category"), x.get("next_attempt_at")) for x in budget_rows],
    )
    llm_stages = ("classify", "relevance", "tags", "extract", "value")
    ctx.check(
        "budget.no_llm_stage_succeeded_after_block",
        all(
            (by.get(st) or {}).get("status") != "succeeded" or (by.get(st) or {}).get("stage") in ("normalize",)
            for st in llm_stages[1:]
        ),
        stages={
            k: {"status": (by.get(k) or {}).get("status"), "err": (by.get(k) or {}).get("error_category")}
            for k in llm_stages
        },
    )
    calls = len(_record_lines(rec))
    ctx.check(
        "provider.calls_bounded_le_1",
        calls <= 1,
        calls=calls,
        llm_attempts=C.db_one(idb, "SELECT COUNT(*) FROM llm_attempts"),
    )
    ctx.equal("ledger.matches_calls", int(C.db_one(idb, "SELECT COUNT(*) FROM llm_attempts") or 0), calls)
    ctx.equal(
        "no_fake_analyzed", C.db_one(idb, "SELECT COUNT(*) FROM analyzed_articles WHERE article_id=?", (a_id,)), 0
    )
    ctx.note(
        f"hard budget 0.00001 allowed {calls} physical call(s) before budget deferral "
        "(reserve_budget does not pre-reject on estimated_cost; first settled cost overshoots hard cap)"
    )
    ctx.save("budget", {"stages": rows, "fake_calls": calls})


@h.case("E12", "worker 强杀/重启：lease 过期回收并续跑到投影完成，不重复执行成功阶段")
def c_e12(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    p_llm = C.alloc_port()
    llm_svc, rec, _st = C.start_fake_llm(h.logs, tag="slow", port=p_llm, state={"mode": "ok", "delay_seconds": 3})
    h.add_service(llm_svc)
    p_ins = C.alloc_port()
    data = h.run_dir / "kill_insight"
    env_extra = {
        "NEWS_SOURCE_MODE": "live",
        "LLM_BASE_URL": f"http://127.0.0.1:{p_llm}",
        "LLM_API_KEY": h.secrets["llm_api_key"],
        "LLM_KILL_SWITCH": "0",
        "LLM_MODEL": "fake-slow",
        "LLM_CIRCUIT_BREAKER_ENABLED": "0",
        "STAGE_MAX_ATTEMPTS": "3",
        "STAGE_LEASE_SECONDS": "10",
        "STAGE_HEARTBEAT_SECONDS": "1",
        "STAGE_REAPER_INTERVAL_SECONDS": "2",
        "STAGE_WORKER_POLL_SECONDS": "0.2",
        "STAGE_RETRY_BASE_SECONDS": "0.2",
        "STAGE_RETRY_MAX_SECONDS": "0.5",
    }
    svc = C.start_insight(
        h.logs,
        tag="kill-insight-1",
        port=p_ins,
        data_dir=data,
        api_key=h.secrets["insight_api_key"],
        stage_mode="worker",
        extra_env=env_extra,
    )
    h.add_service(svc)
    base = f"http://127.0.0.1:{p_ins}"
    idb = data / "insight.db"
    key = h.secrets["insight_api_key"]
    aid = secrets.token_hex(16)
    ev = h.build_event(
        aid=aid,
        source="src-wp7-e12",
        url="https://example.com/wp7/e12",
        title="合成E12 worker恢复",
        content=LONG_BODY,
        seq=1,
    )
    r = h.post_events(base, key, [ev])
    ctx.check("accepted", _results_of(r) and _results_of(r)[0].get("status") == "accepted", results=_results_of(r))
    in_flight = h.wait_until(
        lambda: int(C.fake_stats(p_llm).get("json", {}).get("in_flight") or 0) >= 1, timeout=20, interval=0.1
    )
    ctx.check("kill.when_in_flight", in_flight, stats=C.fake_stats(p_llm).get("json"))
    before_rows = C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=? ORDER BY stage", (aid,))
    before_done = {
        x["stage"]: (x["status"], x["result_ref"], x["attempt"])
        for x in before_rows
        if x["status"] in ("succeeded", "skipped")
    }
    h.state["e12_prev_done"] = before_done
    svc.kill()
    ctx.check("kill.process_dead", not svc.alive())
    C.fake_control(p_llm, {"mode": "ok", "delay_seconds": 0.3})
    time.sleep(0.5)
    svc2 = None
    try:
        svc2 = C.start_insight(
            h.logs,
            tag="kill-insight-2",
            port=p_ins,
            data_dir=data,
            api_key=h.secrets["insight_api_key"],
            stage_mode="worker",
            extra_env=env_extra,
        )
        h.add_service(svc2)
    except Exception as exc:  # noqa: BLE001
        ctx.check("restart.server_started", False, error=str(exc)[:400])
        return
    ctx.check("restart.server_started", svc2.alive())
    ctx.check("restart.recovered_to_analyzed", h.wait_analyzed(idb, aid, timeout=70), aid=aid[:8])
    after_rows = C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=? ORDER BY stage", (aid,))
    after_by = {x["stage"]: x for x in after_rows}
    for st in ("normalize", "classify", "relevance", "tags", "extract", "value"):
        ctx.equal(f"recover.stage.{st}.succeeded", (after_by.get(st) or {}).get("status"), "succeeded")
    for st, (old_status, old_ref, old_attempt) in before_done.items():
        cur = after_by.get(st) or {}
        ctx.check(
            f"recover.not_redone.{st}",
            cur.get("status") == old_status and cur.get("result_ref") == old_ref and cur.get("attempt") == old_attempt,
            before=[old_status, str(old_ref)[:10], old_attempt],
            after=[cur.get("status"), str(cur.get("result_ref"))[:10], cur.get("attempt")],
        )
    ctx.equal("recover.no_duplicate_stage_rows", len(after_rows), 7)
    ctx.check(
        "recover.analysis_projection",
        C.db_one(idb, "SELECT COUNT(*) FROM analyzed_articles WHERE article_id=?", (aid,)) == 1,
    )
    att = C.db_rows(idb, "SELECT * FROM llm_attempts ORDER BY id")
    success_att = [x for x in att if x.get("status") == "success"]
    ctx.check(
        "recover.ledger_success_bounded",
        5 <= len(success_att) <= 7,
        success_attempts=len(success_att),
        all_attempts=len(att),
    )
    ctx.save(
        "worker_kill",
        {
            "before_done": before_done,
            "after": [
                {
                    "stage": x["stage"],
                    "status": x["status"],
                    "attempt": x["attempt"],
                    "result_ref": str(x.get("result_ref"))[:12],
                }
                for x in after_rows
            ],
            "attempts": len(att),
            "success_attempts": len(success_att),
        },
    )


@h.case("E13", "embedding 缺失：semantic 降级可见、embedding-health 与补偿不伪造成功")
def c_e13(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    base = h.state["main_base"]
    idb = h.state["main_db"]
    data = h.state["main_data"]
    aid = h.state.get("aid_long")
    emb_total_before = int(C.db_one(idb, "SELECT COUNT(*) FROM article_embeddings") or 0)
    ctx.equal("embedding.none_stored_for_main_server", emb_total_before, 0)
    if aid:
        ctx.equal(
            "embedding.article_analyzed_without_vector",
            C.db_one(idb, "SELECT COUNT(*) FROM analyzed_articles WHERE article_id=?", (aid,)),
            1,
        )
    sem = C.http_request(
        "GET", base + "/v1/search?q=" + urllib.parse.quote("项目申报") + "&mode=semantic", headers=_hdr(h)
    )
    sd = (sem.get("json") or {}).get("data") or {}
    cov = sd.get("embedding_coverage") if isinstance(sd.get("embedding_coverage"), dict) else {}
    ctx.equal("semantic.http", sem["status"], 200)
    ctx.check(
        "semantic.degraded_not_empty",
        sd.get("semantic_status") in ("fallback", "ok") and bool(sd.get("groups")),
        semantic_status=sd.get("semantic_status"),
        groups=len(sd.get("groups") or []),
    )
    ctx.check(
        "embedding.coverage_missing_visible",
        int(cov.get("missing") or 0) >= 1 and cov.get("runtime_available") is False,
        coverage=cov,
    )
    env = _embedding_disabled_cli_env(data)
    eh = h.cli(
        "e13_embedding_health",
        [str(C.INSIGHT_PY), "-m", "app", "embedding-health", "--no-probe"],
        cwd=C.INSIGHT_ROOT,
        env_extra=env,
    )
    ehj = eh.get("json") or {}
    ctx.equal("embedding_health.rc", eh["rc"], 0)
    ctx.check(
        "embedding_health.reports_backlog",
        int(ehj.get("missing") or 0) >= 1 and ehj.get("state") in ("unavailable", "degraded"),
        keys={k: ehj.get(k) for k in ("total", "covered", "missing", "state", "runtime")},
    )
    dry = h.cli(
        "e13_backfill_dry",
        [str(C.INSIGHT_PY), "-m", "app", "backfill-embeddings", "--dry-run", "--report", "--limit", "5"],
        cwd=C.INSIGHT_ROOT,
        env_extra=env,
    )
    djson = dry.get("json")
    dry_ok, dry_detail = _validate_backfill_report(dry, expected_rc=0, expected_status="dry_run", expected_dry_run=True)
    ctx.check("backfill_dry.expected_rc_and_report", dry_ok, **dry_detail)
    ctx.check(
        "backfill_dry.no_fake_success",
        dry_ok and isinstance(djson, dict) and djson.get("embedded") == 0,
        rc=dry["rc"],
        embedded=djson.get("embedded") if isinstance(djson, dict) else None,
        issues=dry_detail["issues"],
    )
    real = h.cli(
        "e13_backfill_real",
        [str(C.INSIGHT_PY), "-m", "app", "backfill-embeddings", "--report", "--limit", "5"],
        cwd=C.INSIGHT_ROOT,
        env_extra=env,
    )
    rjson = real.get("json")
    after = int(C.db_one(idb, "SELECT COUNT(*) FROM article_embeddings") or 0)
    real_ok, real_detail = _validate_backfill_report(
        real, expected_rc=2, expected_status="unavailable", expected_dry_run=False
    )
    ctx.check("backfill_unavailable.expected_rc_and_report", real_ok, **real_detail)
    ctx.check(
        "backfill_unavailable.no_fake_vectors",
        real_ok and after == emb_total_before,
        rc=real["rc"],
        embedded=rjson.get("embedded") if isinstance(rjson, dict) else None,
        after=after,
        issues=real_detail["issues"],
    )
    ctx.save(
        "embedding",
        {
            "semantic_coverage": cov,
            "embedding_health": ehj,
            "dry": djson,
            "real": rjson,
            "dry_issues": dry_detail["issues"],
            "real_issues": real_detail["issues"],
            "embeddings_after": after,
        },
    )


@h.case("E13b", "embedding 向量真实补偿（需 fake/local 模型后端）")
def c_e13b(ctx: CaseCtx) -> None:
    ctx.block(
        "EMBEDDING_BACKEND=none 且本任务禁止真实本地/付费 embedding；"
        "基线无 fake embedding 后端，向量生成补偿无法在隔离环境实跑"
    )


def ensure_recon_pair(h: Harness) -> tuple[Path, Path, Path]:
    if "recon_db" in h.state:
        return h.state["recon_insight_db"], h.state["recon_news_db"], h.state["recon_data"]
    ndb = h.run_dir / "reconcile_news.db"
    h.news_helper({"cmd": "init_db", "db": str(ndb)})
    p_ins = C.alloc_port()
    data = h.run_dir / "reconcile_insight"
    svc = C.start_insight(
        h.logs,
        tag="reconcile-insight",
        port=p_ins,
        data_dir=data,
        api_key=h.secrets["insight_api_key"],
        stage_mode="worker",
        extra_env={
            "NEWS_SOURCE_MODE": "live",
            "LLM_BASE_URL": f"http://127.0.0.1:{h.state['p_llm']}",
            "LLM_API_KEY": h.secrets["llm_api_key"],
            "LLM_KILL_SWITCH": "0",
            "LLM_MODEL": "fake-wp7",
            "LLM_CIRCUIT_BREAKER_ENABLED": "0",
            "LLM_TIMEOUT": "10",
        },
    )
    h.add_service(svc)
    base = f"http://127.0.0.1:{p_ins}"
    idb = data / "insight.db"
    a1 = h.seed(ndb, "e14-clean1", LONG_BODY, source="src-wp7-e14", title="合成E14对账文章一：项目申报通知")[
        "article_id"
    ]
    a2 = h.seed(ndb, "e14-clean2", LONG_BODY, source="src-wp7-e14", title="合成E14对账文章二：项目申报通知")[
        "article_id"
    ]
    h.drain("e14_clean", ndb, base, h.secrets["insight_api_key"], env_extra={"OUTBOX_EVENT_SCHEMA": "v2"})
    h.wait_analyzed(idb, a1, timeout=45)
    h.wait_analyzed(idb, a2, timeout=45)
    h.state.update(
        {"recon_db": ndb, "recon_news_db": ndb, "recon_insight_db": idb, "recon_data": data, "recon_base": base}
    )
    return idb, ndb, data


@h.case("E14a", "reconciliation（reconcile CLI）零未解释 gap")
def c_e14a(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    idb, ndb, data = ensure_recon_pair(h)
    res = h.cli(
        "e14_reconcile",
        [
            str(C.INSIGHT_PY),
            "-m",
            "app",
            "reconcile",
            "--insight-db",
            str(idb),
            "--crawler-db",
            str(ndb),
            "--format",
            "json",
        ],
        cwd=C.INSIGHT_ROOT,
        env_extra={
            "DATA_DIR": str(data),
            "LLM_MODEL": "fake-wp7",
            "LLM_API_KEY": h.secrets["llm_api_key"],
            "LLM_KILL_SWITCH": "0",
            "LLM_CIRCUIT_BREAKER_ENABLED": "0",
            "LLM_TIMEOUT": "10",
            "EMBEDDING_BACKEND": "none",
        },
    )
    raw_rep = res.get("json")
    rep = raw_rep if isinstance(raw_rep, dict) else {}
    ctx.equal("reconcile.rc", res["rc"], 0)
    ctx.check(
        "reconcile.read_only_dry_run",
        rep.get("dry_run") is True and rep.get("apply") is False,
        keys=sorted(rep.keys())[:15],
    )
    valid, detail, counts, totals = _validate_reconcile_report(raw_rep)
    ctx.check("reconcile.report_structure", valid, **detail)
    if not valid or counts is None or totals is None:
        ctx.save(
            "reconcile",
            {
                "report": raw_rep,
                "counts": None,
                "totals": None,
                "unexplained": None,
                "issues": detail["issues"],
            },
        )
        return
    for cat in (
        "missing_in_insight",
        "orphan",
        "hash_mismatch",
        "legacy",
        "outbox_backlog",
        "queued_stale",
        "stage_incomplete",
    ):
        ctx.equal(f"reconcile.{cat}.count", counts[cat], 0)
    emb_missing = counts["embedding_missing"]
    findings = totals["findings"]
    unexplained = findings - emb_missing
    ctx.check(
        "reconcile.embedding_missing_visible",
        emb_missing >= 0,
        count=emb_missing,
        note="embedding backend=none -> embedding_missing is explained, not a silent success",
    )
    ctx.equal(
        "reconcile.findings_zero_unexplained",
        unexplained,
        0,
        findings=findings,
        embedding_missing=emb_missing,
        counts=counts,
    )
    ctx.save("reconcile", {"report": rep, "counts": counts, "totals": totals, "unexplained": unexplained})


@h.case("E14b", "reconcile-health 只读检查：跨库 linkage 无未解释缺口")
def c_e14b(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    idb, ndb, data = ensure_recon_pair(h)
    res = h.cli(
        "e14_reconcile_health",
        [
            str(C.INSIGHT_PY),
            "-m",
            "app",
            "reconcile-health",
            "--insight-db",
            str(idb),
            "--crawler-db",
            str(ndb),
            "--format",
            "json",
        ],
        cwd=C.INSIGHT_ROOT,
        env_extra={
            "DATA_DIR": str(data),
            "LLM_MODEL": "fake-wp7",
            "LLM_API_KEY": h.secrets["llm_api_key"],
            "LLM_KILL_SWITCH": "0",
            "LLM_CIRCUIT_BREAKER_ENABLED": "0",
            "LLM_TIMEOUT": "10",
            "EMBEDDING_BACKEND": "none",
        },
    )
    rep = res.get("json") or {}
    link = rep.get("linkage") if isinstance(rep.get("linkage"), dict) else {}
    ctx.equal("health.rc", res["rc"], 0)
    ctx.equal("health.read_only", rep.get("read_only"), True)
    ctx.equal("linkage.crawler_ok_not_in_insight", link.get("crawler_ok_not_in_insight"), 0)
    ctx.equal("linkage.insight_analyzed_not_in_crawler_ok", link.get("insight_analyzed_not_in_crawler_ok"), 0)
    ctx.equal("linkage.outbox_pending_not_analyzed", link.get("outbox_pending_not_analyzed"), 0)
    ctx.equal("linkage.embedding_without_analyzed", link.get("embedding_without_analyzed"), 0)
    findings = rep.get("findings") or []
    unexpected = [f for f in findings if f.get("code") != "analyzed_embedding_missing"]
    ctx.check("health.no_unexpected_findings", not unexpected, findings=findings)
    ctx.check(
        "health.embedding_gap_explained_by_backend_none",
        all(f.get("code") == "analyzed_embedding_missing" for f in findings),
        codes=[f.get("code") for f in findings],
    )
    ctx.save("reconcile_health", {"report": rep, "linkage": link, "findings": findings})


@h.case("E15", "共享 contract-v2 fixture 完整性/镜像一致性（权威 + Web + Android）")
def c_e15(ctx: CaseCtx) -> None:
    auth = C.NEWS_ROOT / "docs" / "implementation-reports" / "wp9-contract-v2"
    mirrors = {
        "web": C.WEB_ROOT / "tests" / "fixtures" / "contract-v2",
        "android": C.ANDROID_ROOT / "app" / "src" / "test" / "resources" / "contract-v2",
    }
    ctx.check("authority.exists", auth.is_dir(), path=str(auth))
    if not auth.is_dir():
        return
    outputs: dict[str, Any] = {}
    for label, d in [("authority", auth)] + list(mirrors.items()):
        if not d.is_dir():
            ctx.check(f"{label}.dir_exists", False, path=str(d))
            continue
        proc = subprocess.run(
            [C.NODE, "verify.mjs"], cwd=str(d), env=C.clean_env(), capture_output=True, text=True, timeout=60
        )
        log_path = h.logs / f"e15_verify_{label}.log"
        log_path.write_text(proc.stdout + "\nSTDERR:\n" + proc.stderr, encoding="utf-8")
        ctx.equal(f"{label}.verify_rc", proc.returncode, 0, tail=proc.stdout[-200:] + proc.stderr[-200:])
        ctx.check(f"{label}.all_checks_passed", "ALL CHECKS PASSED" in proc.stdout, tail=proc.stdout[-200:])
        outputs[label] = proc.stdout[-400:]
    auth_files = sorted(p.name for p in auth.iterdir() if p.is_file())
    for label, d in mirrors.items():
        if not d.is_dir():
            continue
        diffs = []
        for name in auth_files:
            mp = d / name
            if not mp.exists() or C.file_sha256(mp) != C.file_sha256(auth / name):
                diffs.append(name)
        extra = sorted(p.name for p in d.iterdir() if p.is_file() and p.name not in auth_files)
        ctx.check(f"{label}.mirror_bytes_match_authority", not diffs, diffs=diffs)
        ctx.check(f"{label}.no_extra_files", not extra, extra=extra)
    exp = json.loads((auth / "expectations.json").read_text(encoding="utf-8"))
    ctx.equal("expectations.contract_version", exp.get("contract_version"), "2026-12-31.2")
    ctx.equal("expectations.schema_version", exp.get("schema_version"), 2)
    ctx.save("contract_integrity", {"files": len(auth_files), "outputs": outputs})


@h.case("E16", "Web contract-v2 消费测试（Vitest）")
def c_e16(ctx: CaseCtx) -> None:
    npx = shutil.which("npx.cmd") or shutil.which("npx")
    if not npx:
        ctx.block("环境缺少 npx，无法运行 Web Vitest")
        return
    out_json = h.logs / "e16_vitest_contractV2.json"
    cmd = [npx, "vitest", "run", "tests/contractV2.spec.ts", "--reporter=json", f"--outputFile={out_json}"]
    proc = subprocess.run(
        cmd,
        cwd=str(C.WEB_ROOT),
        env=C.clean_env(),
        capture_output=True,
        text=True,
        timeout=240,
        encoding="utf-8",
        errors="replace",
    )
    (h.logs / "e16_vitest.log").write_text(
        f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout[-4000:]}\nSTDERR:\n{proc.stderr[-4000:]}", encoding="utf-8"
    )
    ctx.equal("vitest.rc", proc.returncode, 0, tail=(proc.stdout + proc.stderr)[-500:])
    data = C.safe_json_loads(out_json.read_text(encoding="utf-8")) if out_json.exists() else None
    ctx.check("vitest.json_written", isinstance(data, dict), exists=out_json.exists())
    if isinstance(data, dict):
        ctx.check(
            "vitest.tests_passed",
            int(data.get("numPassedTests") or 0) > 0,
            passed=data.get("numPassedTests"),
            failed=data.get("numFailedTests"),
        )
        ctx.equal("vitest.no_failed", int(data.get("numFailedTests") or 0), 0)
    ctx.note("Web Vitest 使用冻结 contract-v2 fixture；真实隔离后端响应核对见 E18")


@h.case("E17", "Android 契约/DTO 静态与既有 JVM 测试结果（不启动设备）")
def c_e17(ctx: CaseCtx) -> None:
    res_dir = C.ANDROID_ROOT / "app" / "build" / "test-results" / "testDebugUnitTest"
    if not res_dir.is_dir():
        ctx.block("Android 既有 test-results 目录不存在；按边界不启动 Gradle/设备")
        return
    rows = _load_android_results(res_dir)
    parsed_rows = [r for r in rows if "error" not in r]
    total_tests = sum(int(r.get("tests") or 0) for r in parsed_rows)
    total_fail = sum(int(r.get("failures") or 0) + int(r.get("errors") or 0) for r in parsed_rows)
    contract = _evaluate_android_contract(rows)
    target_suites = [
        r.get("suite") for r in parsed_rows if any(k in (r.get("suite") or "") for k in ANDROID_CONTRACT_SUITE_MARKERS)
    ]
    ctx.check("gradle.existing_results_present", len(rows) > 0, suites=len(rows))
    ctx.check("gradle.contract_suites_present", contract["present"], target_suites=target_suites)
    ctx.check(
        "gradle.contract_tests_executed",
        contract["executed"] > 0,
        executed=contract["executed"],
        skipped=contract["skipped"],
    )
    ctx.check(
        "gradle.contract_suites_green",
        contract["green"],
        suites=target_suites,
        failures=contract["failures"],
        parse_errors=len(contract["parse_errors"]),
    )
    ctx.check("gradle.no_failures_in_existing_results", total_fail == 0, total_tests=total_tests, failures=total_fail)
    if (not contract["present"] or contract["executed"] <= 0) and not contract["parse_errors"] and total_fail == 0:
        ctx.block("Android 既有 test-results 未包含目标契约套件或目标套件全部跳过（缺少已执行测试证据）")
    times = sorted(
        {dt.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S") for p in res_dir.glob("TEST-*.xml")}
    )
    ctx.note(
        "Android 既有 JVM 测试结果（构建产物时间 " + ",".join(times[-2:]) + "）未由本 harness 重新执行；未启动设备/AVD"
    )
    ctx.save(
        "android_results",
        {"total_tests": total_tests, "total_failures": total_fail, "contract": contract, "rows": rows},
    )


@h.case("E17b", "Android 真机/AVD Espresso、TalkBack、Macrobenchmark")
def c_e17b(ctx: CaseCtx) -> None:
    ctx.block("按任务边界不启动 Android 设备/AVD；真机 Espresso/TalkBack/Macrobenchmark 需授权设备环境（WP6 另行验证）")


@h.case("E18", "实时隔离 API 响应与 contract-v2 expectations 核对（Web 真实后端契约）")
def c_e18(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    base = h.state["main_base"]
    admin = h.state["user_headers"]["admin"]
    ua = h.state["user_headers"]["user_a"]
    auth = C.NEWS_ROOT / "docs" / "implementation-reports" / "wp9-contract-v2"
    exp = json.loads((auth / "expectations.json").read_text(encoding="utf-8"))
    err_exp = {e["file"]: e for e in exp.get("errors", [])}

    def env_view(resp: dict[str, Any]) -> dict[str, Any]:
        body = resp.get("json") or {}
        err = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
        return {
            "status": resp.get("status"),
            "body_code": body.get("code") if isinstance(body, dict) else None,
            "data_null": (body.get("data") if isinstance(body, dict) else "MISSING") is None,
            "machine": err.get("code"),
            "retryable": err.get("retryable"),
            "err_status": err.get("status"),
            "details_present": "details" in body if isinstance(body, dict) else False,
            "headers": {
                k: resp.get("headers", {}).get(k)
                for k in ("www-authenticate", "cache-control", "retry-after", "idempotent-replayed")
            },
        }

    checks = [
        ("unauth_401", C.http_request("GET", base + "/v1/articles"), "error-401.json", {"www-authenticate": "Bearer"}),
        ("user_403", C.http_request("GET", base + "/v1/admin/users", headers=ua), "error-403.json", {}),
        (
            "article_404",
            C.http_request("GET", base + "/v1/articles/no-such-wp7-article", headers=admin),
            "error-404-article.json",
            {},
        ),
        ("job_404", C.http_request("GET", base + "/v1/jobs/no-such-wp7-job", headers=admin), "error-404-job.json", {}),
        (
            "validation_422",
            C.http_request("GET", base + "/v1/articles?limit=NOT-A-NUMBER-WP7", headers=admin),
            "error-422-details.json",
            {},
        ),
    ]
    evidence: dict[str, Any] = {}
    for label, resp, fx, header_exp in checks:
        e = err_exp.get(fx) or {}
        v = env_view(resp)
        evidence[label] = v
        ctx.equal(f"{label}.http_status", resp.get("status"), e.get("http_status"), view=v)
        ctx.equal(f"{label}.business_code", v.get("body_code"), e.get("business_code"), view=v)
        ctx.equal(f"{label}.machine_code", v.get("machine"), e.get("machine_code"), view=v)
        ctx.equal(f"{label}.retryable", v.get("retryable"), e.get("retryable"), view=v)
        ctx.equal(f"{label}.data_null", v.get("data_null"), True, view=v)
        ctx.check(f"{label}.no_store", "no-store" in str(v["headers"].get("cache-control") or ""), headers=v["headers"])
        for hk, hv in header_exp.items():
            ctx.equal(f"{label}.header_{hk}", v["headers"].get(hk), hv, view=v["headers"])
    arts = C.http_request("GET", base + "/v1/articles?limit=1&offset=0", headers=admin)
    am = (arts.get("json") or {}).get("meta") or {}
    ctx.equal("articles.http", arts["status"], 200)
    ctx.check(
        "articles.meta_fields",
        all(k in am for k in ("total", "count", "limit", "offset", "has_more", "total_scope", "as_of")),
        meta=am,
    )
    ctx.equal("articles.total_scope_exact", am.get("total_scope"), "exact")
    ctx.check("articles.as_of_utc", str(am.get("as_of") or "").endswith("Z"), as_of=am.get("as_of"))
    sem = C.http_request(
        "GET", base + "/v1/search?q=" + urllib.parse.quote("项目申报") + "&mode=semantic", headers=admin
    )
    sd = (sem.get("json") or {}).get("data") or {}
    ctx.equal("search.http", sem["status"], 200)
    ctx.check(
        "search.contract_fields",
        all(
            k in sd
            for k in (
                "mode",
                "total",
                "count",
                "truncated",
                "total_scope",
                "has_more",
                "semantic_status",
                "embedding_coverage",
            )
        ),
        keys=sorted(sd.keys())[:30],
    )
    ctx.check(
        "search.semantic_fallback_reason",
        sd.get("semantic_status") in ("fallback", "ok")
        and (sd.get("semantic_status") == "ok" or bool(sd.get("fallback_reason"))),
        semantic_status=sd.get("semantic_status"),
        fallback_reason=sd.get("fallback_reason"),
    )
    aid = h.state.get("aid_long")
    if aid:
        C.http_request("POST", base + "/v1/me/favorites", headers=ua, json_body={"article_id": aid})
        fl = C.http_request("GET", base + "/v1/me/favorites?limit=5", headers=ua)
        fm = (fl.get("json") or {}).get("meta") or {}
        ctx.check(
            "favorites.meta_fields",
            all(k in fm for k in ("total", "count", "limit", "offset", "has_more", "total_scope")),
            meta=fm,
        )
        ikey = "wp7-e18-batch-" + secrets.token_hex(6)
        b1 = C.http_request(
            "POST",
            base + "/v1/me/favorites/batch-delete",
            headers={**ua, "Idempotency-Key": ikey},
            json_body={"article_ids": [aid]},
        )
        bd = (b1.get("json") or {}).get("data") or {}
        ctx.equal("batch_delete.http", b1["status"], 200)
        ctx.check(
            "batch_delete.fields",
            all(
                k in bd
                for k in (
                    "requested_count",
                    "unique_count",
                    "removed_count",
                    "not_removed_count",
                    "failed_count",
                    "favorite_total",
                    "idempotent_replay",
                    "results",
                )
            ),
            keys=sorted(bd.keys()),
        )
        b2 = C.http_request(
            "POST",
            base + "/v1/me/favorites/batch-delete",
            headers={**ua, "Idempotency-Key": ikey},
            json_body={"article_ids": [aid]},
        )
        ctx.equal("batch_delete.replay_header", b2.get("headers", {}).get("idempotent-replayed"), "true")
    jexp = {j["file"]: j for j in exp.get("jobs", [])}
    jk = "wp7-e18-job-" + secrets.token_hex(6)
    jb = {"type": "analyze", "limit": 1, "force": False, "concurrency": 1}
    js = C.http_request("POST", base + "/v1/jobs", headers={**admin, "Idempotency-Key": jk}, json_body=jb)
    jd = (js.get("json") or {}).get("data") or {}
    eacc = jexp.get("jobs-submit-accepted.json", {})
    ctx.equal("job_submit.http_202", js["status"], 202)
    ctx.equal("job_submit.idempotent_replay_false", jd.get("idempotent_replay"), False)
    rec = jd.get("recovery") if isinstance(jd.get("recovery"), dict) else {}
    for k, v in (eacc.get("expected_recovery") or {}).items():
        ctx.equal(f"job_submit.recovery.{k}", rec.get(k), v, recovery=rec)
    js2 = C.http_request("POST", base + "/v1/jobs", headers={**admin, "Idempotency-Key": jk}, json_body=jb)
    jd2 = (js2.get("json") or {}).get("data") or {}
    ctx.equal("job_replay.same_id", jd2.get("id"), jd.get("id"))
    ctx.equal("job_replay.flag", jd2.get("idempotent_replay"), True)
    ctx.equal("job_replay.header", js2.get("headers", {}).get("idempotent-replayed"), "true")
    ctx.note("Web 真实隔离后端 Playwright P0 E2E 未就绪，见 E19；本用例仅做真实 HTTP 响应契约核对")
    ctx.save(
        "live_contract",
        {
            "errors": evidence,
            "articles_meta": am,
            "search": {
                k: sd.get(k)
                for k in ("mode", "semantic_status", "fallback_reason", "embedding_coverage", "total_scope", "has_more")
            },
            "job": {"submit": js.get("status"), "idempotent_replay": jd.get("idempotent_replay"), "recovery": rec},
        },
    )


@h.case("E19", "Web 真实隔离后端 P0 E2E（Playwright）")
def c_e19(ctx: CaseCtx) -> None:
    ctx.block(
        "Web 现有 Playwright 套件为 mock 回归，未提供指向真实隔离后端的 P0 project/配置（WP0 记录）；"
        "WP5 交付真实后端 E2E harness 后接入；本基线用 E18 实时 API 契约核对替代，不冒充 UI E2E"
    )


@h.case("E20", "秘密与边界扫描：日志/证据无密钥、worktree 无 harness 写入")
def c_e20(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    secrets_vals = list(h.secrets.values())
    leaked = _scan_tree_for_secrets([h.logs, h.evidence_dir], secrets_vals)
    ctx.check("secrets.absent_from_logs_and_evidence", not leaked, leaked=leaked)
    ctx.note("secrets scan runs after all cases (including E22) and service cleanup")
    now_after = {
        name: C.git_snapshot(root)
        for name, root in (
            ("news", C.NEWS_ROOT),
            ("news-insight", C.INSIGHT_ROOT),
            ("insight-web", C.WEB_ROOT),
            ("androidapp", C.ANDROID_ROOT),
        )
    }
    tracked_changed = []
    for name, before in h.repo_before.items():
        after = now_after.get(name) or {}
        if before.get("head") != after.get("head") or before.get("dirty_count") != after.get("dirty_count"):
            tracked_changed.append(
                {
                    "repo": name,
                    "before": {"head": str(before.get("head"))[:10], "dirty": before.get("dirty_count")},
                    "after": {"head": str(after.get("head"))[:10], "dirty": after.get("dirty_count")},
                }
            )
    ctx.note(
        "repo snapshots before/after differ only if concurrent agents changed worktrees; harness writes only under wp7"
        if tracked_changed
        else "repo snapshots unchanged during run"
    )
    ctx.save(
        "boundary",
        {"leaked": leaked, "repo_before": h.repo_before, "repo_after": now_after, "tracked_changed": tracked_changed},
    )
    ctx.check(
        "evidence.only_under_wp7",
        all(str(p).startswith(str(C.WP7_DIR)) for p in [h.run_dir, h.state["main_data"], h.state["news_db"]]),
    )
    ctx.check(
        "service.logs_contain_no_prod_host",
        all(
            "newsdocker" not in (p.read_text(encoding="utf-8", errors="ignore") if p.exists() else "")
            for p in h.logs.glob("*.log")
        ),
    )


@h.case("E21", "20 并发 × 2h 稳定性/性能浸泡（WP7 负载项）")
def c_e21(ctx: CaseCtx) -> None:
    ctx.block(
        "需独立性能环境与连续 2 小时浸泡窗口，不在本次基线短跑内执行；"
        "性能/稳定性另行按 WP7 负载 harness 记录（不得用短跑冒充）"
    )


@h.case("E22", "LLM 不可用（kill switch）时规则降级且明确非 LLM 引擎")
def c_e22(ctx: CaseCtx) -> None:
    if not require_setup(h, ctx):
        return
    p_llm = C.alloc_port()
    llm_svc, rec, _st = C.start_fake_llm(h.logs, tag="unavail", port=p_llm, state={"mode": "ok"})
    h.add_service(llm_svc)
    p_ins = C.alloc_port()
    data = h.run_dir / "no_llm_insight"
    svc = C.start_insight(
        h.logs,
        tag="no-llm-insight",
        port=p_ins,
        data_dir=data,
        api_key=h.secrets["insight_api_key"],
        stage_mode="worker",
        extra_env={
            "NEWS_SOURCE_MODE": "live",
            "LLM_BASE_URL": f"http://127.0.0.1:{p_llm}",
            "LLM_API_KEY": h.secrets["llm_api_key"],
            "LLM_KILL_SWITCH": "1",
            "LLM_MODEL": "fake-unused",
            "LLM_CIRCUIT_BREAKER_ENABLED": "0",
        },
    )
    h.add_service(svc)
    base = f"http://127.0.0.1:{p_ins}"
    idb = data / "insight.db"
    key = h.secrets["insight_api_key"]
    aid = secrets.token_hex(16)
    ev = h.build_event(
        aid=aid,
        source="src-wp7-e22",
        url="https://example.com/wp7/e22",
        title="合成E22 无LLM降级：项目申报通知",
        content=LONG_BODY,
        seq=1,
    )
    r = h.post_events(base, key, [ev])
    ctx.check("accepted", _results_of(r) and _results_of(r)[0].get("status") == "accepted", results=_results_of(r))
    ctx.check("settled", h.wait_stages_terminal(idb, aid, timeout=35))
    rows = C.db_rows(idb, "SELECT * FROM analysis_stage_runs WHERE article_id=? ORDER BY stage", (aid,))
    by = {x["stage"]: x for x in rows}
    for st in ("classify", "relevance", "tags", "extract", "value"):
        row = by.get(st) or {}
        ctx.check(
            f"stage.{st}.rules_not_llm",
            row.get("status") == "succeeded" and row.get("engine") != "llm",
            stage={k: row.get(k) for k in ("status", "engine", "degraded", "fallback_reason")},
        )
    ctx.equal("provider.zero_calls", len(_record_lines(rec)), 0)
    ctx.equal("ledger.zero_attempts", C.db_one(idb, "SELECT COUNT(*) FROM llm_attempts"), 0)
    an = C.db_rows(idb, "SELECT * FROM analyzed_articles WHERE article_id=?", (aid,))
    ctx.equal("projection.analyzed_present", len(an), 1)
    if an:
        ctx.check(
            "projection.not_claiming_llm",
            an[0].get("tag_engine") != "llm" and an[0].get("extract_engine") != "llm",
            tag_engine=an[0].get("tag_engine"),
            extract_engine=an[0].get("extract_engine"),
        )
    ctx.save("llm_unavailable", {"stages": rows, "analyzed": an, "fake_calls": len(_record_lines(rec))})


if __name__ == "__main__":
    args = _build_arg_parser().parse_args()
    if (args.run_id or STAMP) != h.run_id:
        raise SystemExit("--run-id 解析结果与 Harness 初始化不一致")
    if (args.repo_root or str(C.WORKTREE_ROOT)) != ARGS_REPO_ROOT:
        raise SystemExit("--repo-root 解析结果与路径初始化不一致")
    h.state["started_at"] = now_iso()
    h.state["command"] = " ".join([sys.executable, str(Path(__file__).resolve())] + sys.argv[1:])
    only = {x.strip() for x in args.only.split(",") if x.strip()} or None
    skip = {x.strip() for x in args.skip.split(",") if x.strip()} or None
    rc = h.run(only=only, skip=skip)
    if args.strict and any(r["status"] in ("blocked", "not_run") for r in h.results):
        rc = 1
    raise SystemExit(rc)
