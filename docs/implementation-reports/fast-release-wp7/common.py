"""Shared helpers for WP7 isolated E2E harness (loopback only, temp dirs only)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

WP7_DIR = Path(__file__).resolve().parent
WORKTREE_ROOT = Path(os.environ.get("WP7_WORKTREE_ROOT") or r"E:\news\.agents\worktrees\fast-release-2027-01-01")
NEWS_ROOT = WORKTREE_ROOT / "news"
INSIGHT_ROOT = WORKTREE_ROOT / "news-insight"
WEB_ROOT = WORKTREE_ROOT / "insight-web"
ANDROID_ROOT = WORKTREE_ROOT / "androidapp"
NEWS_PY = Path(r"E:\news\.venv\Scripts\python.exe")
INSIGHT_PY = Path(r"E:\news-insight\.venv\Scripts\python.exe")
NODE = shutil.which("node") or "node"
PORT_MIN = 18700
PORT_MAX = 18799
_used_ports: set[int] = set()

PROXY_KEYS = {
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "FTP_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
    "ftp_proxy",
}
for _proxy_key in list(os.environ):
    if _proxy_key.upper() in {k.upper() for k in PROXY_KEYS}:
        os.environ.pop(_proxy_key, None)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def clean_env(extra: dict[str, Any] | None = None) -> dict[str, str]:
    upper_proxy = {k.upper() for k in PROXY_KEYS}
    env = {k: v for k, v in os.environ.items() if k.upper() not in upper_proxy}
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update({k: str(v) for k, v in extra.items()})
    return env


def drop_env_prefix(env: dict[str, str], prefix: str) -> dict[str, str]:
    """Drop inherited variables whose name starts with prefix (case-insensitive)."""
    wanted = prefix.upper()
    for key in [k for k in env if k.upper().startswith(wanted)]:
        env.pop(key, None)
    return env


def alloc_port() -> int:
    for port in range(PORT_MIN, PORT_MAX + 1):
        if port in _used_ports:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
        _used_ports.add(port)
        return port
    raise RuntimeError(f"no free loopback port in {PORT_MIN}-{PORT_MAX}")


def http_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    raw_body: bytes | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(url)
    if parsed.hostname not in ("127.0.0.1", "localhost"):
        raise RuntimeError(f"refusing non-loopback HTTP target: {parsed.hostname}")
    hdrs = dict(headers or {})
    data: bytes | None = None
    if raw_body is not None:
        data = raw_body
    elif json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            status = int(resp.status)
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = int(exc.code)
        resp_headers = {k.lower(): v for k, v in exc.headers.items()}
    except Exception as exc:  # noqa: BLE001 - connection failures become status 0
        return {"status": 0, "headers": {}, "text": "", "json": None, "error": repr(exc)}
    text = raw.decode("utf-8", "replace")
    parsed_json: Any = None
    if text:
        try:
            parsed_json = json.loads(text)
        except ValueError:
            parsed_json = None
    return {"status": status, "headers": resp_headers, "text": text, "json": parsed_json}


class Service:
    def __init__(self, name: str, cmd: list[str], cwd: Path, env: dict[str, str], log_path: Path):
        self.name = name
        self.log_path = log_path
        self.cmd = cmd
        self.cwd = cwd
        self.env = env
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(log_path, "wb")
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )

    def alive(self) -> bool:
        return self.proc.poll() is None

    def stop(self, wait: float = 12.0) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=wait)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        self._close_log()

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                pass
        self._close_log()

    def _close_log(self) -> None:
        try:
            self._log.close()
        except Exception:
            pass

    def tail(self, chars: int = 1600) -> str:
        try:
            self._log.flush()
        except Exception:
            pass
        try:
            data = self.log_path.read_bytes()
        except OSError:
            return ""
        return data[-chars:].decode("utf-8", "replace")


def wait_http_ok(
    url: str, *, timeout: float = 45.0, service: Service | None = None, headers: dict[str, str] | None = None
) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if service is not None and not service.alive():
            return False
        resp = http_request("GET", url, headers=headers, timeout=3.0)
        if resp["status"] == 200:
            return True
        time.sleep(0.25)
    return False


def start_insight(
    log_dir: Path,
    *,
    tag: str,
    port: int,
    data_dir: Path,
    api_key: str,
    extra_env: dict[str, Any] | None = None,
    stage_mode: str = "off",
    max_body_bytes: int = 65536,
    base_extra: dict[str, Any] | None = None,
) -> Service:
    data_dir.mkdir(parents=True, exist_ok=True)
    models_dir = data_dir / "no-models"
    models_dir.mkdir(parents=True, exist_ok=True)
    env = clean_env(
        {
            "DATA_DIR": str(data_dir),
            "INSIGHT_API_KEY": api_key,
            "INSIGHT_REQUIRE_AUTH": "0",
            "INSIGHT_ADMIN_PASSWORD": "",
            "INSIGHT_ADMIN_USERNAME": "admin",
            "NEWS_SOURCE_MODE": "demo",
            "NEWS_BASE_URL": "http://127.0.0.1:9",
            "NEWS_API_KEY": "",
            "LLM_API_KEY": "",
            "LLM_BASE_URL": "http://127.0.0.1:9",
            "LLM_KILL_SWITCH": "1",
            "EMBEDDING_BACKEND": "none",
            "LOCAL_MODEL_CACHE": str(models_dir),
            "RERANK_ENABLED": "0",
            "SEARCH_MODE": "keyword",
            "STAGE_QUEUE_MODE": stage_mode,
            "INSIGHT_MAX_BODY_BYTES": str(max_body_bytes),
            "STAGE_WORKER_POLL_SECONDS": "0.2",
            "STAGE_HEARTBEAT_SECONDS": "1",
            "STAGE_WORKER_STALE_SECONDS": "30",
            "STAGE_LEASE_SECONDS": "15",
            "STAGE_REAPER_INTERVAL_SECONDS": "5",
            "STAGE_RETRY_BASE_SECONDS": "0.2",
            "STAGE_RETRY_MAX_SECONDS": "1",
            "STAGE_RETRY_JITTER": "0",
            "STAGE_MAX_ATTEMPTS": "2",
        }
    )
    # Host LLM_BUDGET_* must not leak into the isolated main insight process; E11 opts back in via extra_env.
    drop_env_prefix(env, "LLM_BUDGET_")
    if base_extra:
        env.update({k: str(v) for k, v in base_extra.items()})
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})
    cmd = [
        str(INSIGHT_PY),
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--log-level",
        "warning",
    ]
    svc = Service(f"insight-{tag}", cmd, INSIGHT_ROOT, env, log_dir / f"{tag}.log")
    if not wait_http_ok(f"http://127.0.0.1:{port}/health", timeout=60.0, service=svc):
        tail = svc.tail()
        svc.stop()
        raise RuntimeError(f"insight {tag} failed to become healthy: {tail}")
    return svc


def start_fake_llm(
    log_dir: Path, *, tag: str, port: int, state: dict[str, Any] | None = None
) -> tuple[Service, Path, Path]:
    record_path = log_dir / f"fake_llm_{tag}.jsonl"
    state_path = log_dir / f"fake_llm_{tag}.state.json"
    state_path.write_text(json.dumps(state or {}, ensure_ascii=False), encoding="utf-8")
    cmd = [
        str(INSIGHT_PY),
        str(WP7_DIR / "fake_llm.py"),
        "--port",
        str(port),
        "--record",
        str(record_path),
        "--state",
        str(state_path),
    ]
    svc = Service(f"fake-llm-{tag}", cmd, WP7_DIR, clean_env(), log_dir / f"fake_llm_{tag}.log")
    if not wait_http_ok(f"http://127.0.0.1:{port}/health", timeout=20.0, service=svc):
        tail = svc.tail()
        svc.stop()
        raise RuntimeError(f"fake llm {tag} failed: {tail}")
    return svc, record_path, state_path


def fake_control(port: int, payload: dict[str, Any]) -> dict[str, Any]:
    return http_request("POST", f"http://127.0.0.1:{port}/__control", json_body=payload, timeout=5)


def fake_stats(port: int) -> dict[str, Any]:
    return http_request("GET", f"http://127.0.0.1:{port}/__stats", timeout=5)


def start_crawler_api(
    log_dir: Path,
    *,
    tag: str,
    port: int,
    db_path: Path,
    config_path: Path,
    backup_dir: Path,
    api_key: str,
    extra_env: dict[str, Any] | None = None,
) -> Service:
    if not Path(config_path).exists():
        Path(config_path).parent.mkdir(parents=True, exist_ok=True)
        Path(config_path).write_text(json.dumps({"sources": []}, ensure_ascii=False, indent=2), encoding="utf-8")
    env = clean_env(
        {
            "NEWS_DB": str(db_path),
            "NEWS_CONFIG": str(config_path),
            "NEWS_BACKUP_DIR": str(backup_dir),
            "NEWS_API_KEY": api_key,
            "NEWS_REQUIRE_AUTH": "1",
            "NEWS_ALLOW_PRIVATE_URLS": "0",
            "NEWS_OUTBOX_REPLAY_API_ENABLED": "0",
            "NEWS_TIMEZONE": "Asia/Shanghai",
            "CRAWL_LOCK_FILE": str(db_path.parent / ".crawl.lock"),
        }
    )
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})
    cmd = [
        str(NEWS_PY),
        "-m",
        "uvicorn",
        "api:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--log-level",
        "warning",
    ]
    svc = Service(f"crawler-api-{tag}", cmd, NEWS_ROOT, env, log_dir / f"{tag}.log")
    if not wait_http_ok(
        f"http://127.0.0.1:{port}/v1/health", timeout=45.0, service=svc, headers={"X-API-Key": api_key}
    ):
        tail = svc.tail()
        svc.stop()
        raise RuntimeError(f"crawler api {tag} failed to become healthy: {tail}")
    return svc


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout: float = 120.0,
    input_text: str | None = None,
) -> dict[str, Any]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env or clean_env(),
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )
    return {"rc": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr, "cmd": cmd}


def parse_last_json(text: str) -> Any:
    for line in reversed([ln.strip() for ln in text.splitlines() if ln.strip()]):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return None


def seed_insight_users(data_dir: Path, users: list[dict[str, Any]]) -> dict[str, Any]:
    env = clean_env({"DATA_DIR": str(data_dir)})
    proc = subprocess.run(
        [str(INSIGHT_PY), str(WP7_DIR / "seed_insight_users.py")],
        input=json.dumps(users, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        env=env,
        cwd=str(INSIGHT_ROOT),
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError("seed users failed: " + proc.stderr.decode("utf-8", "replace")[-1500:])
    return json.loads(proc.stdout.decode("utf-8", "replace"))


def db_connect(db_path: Path | str, *, read_only: bool = False) -> sqlite3.Connection:
    p = Path(db_path)
    if read_only:
        conn = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=30)
        conn.execute("PRAGMA query_only=ON")
    else:
        conn = sqlite3.connect(str(p), timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
    conn.row_factory = sqlite3.Row
    return conn


def db_rows(db_path: Path | str, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    conn = db_connect(db_path, read_only=True)
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def db_one(db_path: Path | str, sql: str, params: tuple[Any, ...] = ()) -> Any:
    conn = db_connect(db_path, read_only=True)
    try:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row is not None else None
    finally:
        conn.close()


def db_exec(db_path: Path | str, sql: str, params: tuple[Any, ...] = ()) -> int:
    conn = db_connect(db_path)
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        return int(cur.rowcount)
    finally:
        conn.close()


def table_counts(db_path: Path | str) -> dict[str, int]:
    conn = db_connect(db_path, read_only=True)
    try:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        out: dict[str, int] = {}
        for name in names:
            out[name] = int(conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
        return out
    finally:
        conn.close()


def user_version(db_path: Path | str) -> int:
    conn = db_connect(db_path, read_only=True)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def table_columns(db_path: Path | str, table: str) -> list[str]:
    conn = db_connect(db_path, read_only=True)
    try:
        return [str(r[1]) for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]
    finally:
        conn.close()


def table_names(db_path: Path | str) -> list[str]:
    return sorted(table_counts(db_path).keys())


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def git_snapshot(repo: Path) -> dict[str, Any]:
    try:
        head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20)
        branch = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=20
        )
        status = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, timeout=20
        )
        lines = [ln for ln in status.stdout.splitlines() if ln.strip()]
        return {
            "head": head.stdout.strip(),
            "branch": branch.stdout.strip(),
            "dirty_count": len(lines),
            "dirty_sample": lines[:20],
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": repr(exc)}


def safe_json_loads(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


class Recorder:
    def __init__(self, path: Path, meta: dict[str, Any] | None = None):
        self.path = path
        self.meta = meta or {}
        self.results: list[dict[str, Any]] = []

    def check(self, name: str, cond: Any, **detail: Any) -> bool:
        ok = bool(cond)
        self.results.append({"name": name, "ok": ok, "detail": detail})
        return ok

    def equal(self, name: str, actual: Any, expected: Any, **detail: Any) -> bool:
        return self.check(name, actual == expected, actual=actual, expected=expected, **detail)

    def write(self) -> None:
        passed = sum(1 for r in self.results if r["ok"])
        failed = [r for r in self.results if not r["ok"]]
        payload = {
            **self.meta,
            "summary": {"total": len(self.results), "passed": passed, "failed": len(failed)},
            "failures": failed,
            "checks": self.results,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[{self.path.name}] passed={passed} failed={len(failed)} total={len(self.results)}")
        for item in failed:
            print("  FAIL:", item["name"], json.dumps(item["detail"], ensure_ascii=False)[:400])
