"""CodeRabbit PR #51 fixes: benchmark busy_timeout, write-amplification, page10 precheck."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "fr_wp1_db_bench.py"


def _clean_env() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("OUTBOX_", "INSIGHT_", "DB_BUSY_", "NEWS_"))
    }


def _run_bench(args: list[str], work_root: str) -> subprocess.CompletedProcess[str]:
    env = _clean_env()
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(SCRIPT), *args, "--work-root", work_root],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        env=env,
    )


def _load_bench_module() -> Any:
    spec = importlib.util.spec_from_file_location("fr_wp1_db_bench_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DbBenchFixTests(unittest.TestCase):
    def test_report_busy_timeout_and_write_amplification_intervals(self) -> None:
        warmup, write_rounds = 1, 2
        with tempfile.TemporaryDirectory() as work_root:
            result = _run_bench(
                [
                    "--rows", "300", "--legacy-rows", "110", "--iterations", "1",
                    "--warmup", str(warmup), "--write-rounds", str(write_rounds),
                    "--label", "cr",
                ],
                work_root,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(Path(work_root).iterdir()), [])
        report = json.loads(result.stdout)
        for section in (
            "initial", "after_reads", "before_batch_writes",
            "after_batch_writes_open", "after_batch_writes_closed",
        ):
            self.assertEqual(
                report["db_size"][section]["busy_timeout_ms"], 30000, section
            )
        legacy = report["legacy_migration"]
        self.assertEqual(legacy["db_size_before"]["busy_timeout_ms"], 30000)
        self.assertEqual(legacy["db_size_after"]["busy_timeout_ms"], 30000)
        self.assertEqual(report["config"]["sqlite_busy_timeout_ms"], 30000)

        amp = report["write_amplification"]
        total_rows = (warmup + write_rounds) * 10
        self.assertEqual(amp["rows_written"], total_rows)
        self.assertEqual(amp["outbox_rows_added"], total_rows)
        self.assertEqual(amp["rounds_included"], warmup + write_rounds)
        expected_bytes = 0
        for index in range(total_rows):
            title = f"fr-wp1 合成写入标题 {index}"
            content = f"fr-wp1 合成写入正文内容 {index}。" * 8
            expected_bytes += len(title.encode("utf-8")) + len(content.encode("utf-8"))
        self.assertEqual(amp["logical_payload_bytes"], expected_bytes)
        self.assertEqual(
            amp["ratio"],
            round(amp["db_plus_wal_growth_bytes"] / expected_bytes, 4),
        )
        # Warmup stays excluded from latency samples.
        self.assertEqual(report["timings_ms"]["batch_write_10"]["samples"], write_rounds)

    def test_insufficient_ok_rows_rejected_before_timing(self) -> None:
        with tempfile.TemporaryDirectory() as work_root:
            result = _run_bench(
                [
                    "--rows", "100", "--legacy-rows", "100", "--iterations", "2",
                    "--warmup", "1", "--write-rounds", "2",
                ],
                work_root,
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("ok", result.stderr)
            self.assertIn("第 10 页", result.stderr)
            self.assertIn("--rows", result.stderr)
            self.assertEqual(list(Path(work_root).iterdir()), [])

    def test_time_call_error_rate_counts_warmup_attempts(self) -> None:
        mod = _load_bench_module()
        calls = {"n": 0}

        def flaky() -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("warmup failure")

        result = mod.time_call(flaky, warmup=2, iterations=2)
        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["samples"], 2)
        self.assertEqual(result["attempts"], 4)
        self.assertEqual(result["error_rate"], 0.25)

    def test_batch_write_error_rate_counts_warmup_attempts(self) -> None:
        mod = _load_bench_module()
        orig_save = mod.news_crawler.save_article
        calls = {"n": 0}

        def flaky_save(*args: Any, **kwargs: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("injected warmup write failure")
            return orig_save(*args, **kwargs)

        with tempfile.TemporaryDirectory() as work_root, mock.patch.object(
            mod.news_crawler, "save_article", side_effect=flaky_save
        ):
            report = mod.run_benchmark(
                seed=mod.DEFAULT_SEED,
                rows_count=300,
                legacy_rows=110,
                iterations=1,
                warmup=2,
                write_rounds=2,
                label="cr-err",
                work_root=Path(work_root),
            )
            self.assertEqual(list(Path(work_root).iterdir()), [])
        batch = report["timings_ms"]["batch_write_10"]
        self.assertEqual(batch["errors"], 1)
        self.assertEqual(batch["samples"], 2)
        self.assertEqual(batch["attempts"], 4)
        self.assertEqual(batch["error_rate"], 0.25)
        query = report["timings_ms"]["list_default"]
        self.assertEqual(query["samples"], 1)
        self.assertEqual(query["attempts"], 3)
        self.assertEqual(query["error_rate"], 0.0)
        amp = report["write_amplification"]
        self.assertEqual(amp["rounds_included"], 3)
        self.assertEqual(amp["rows_written"], 30)
        self.assertEqual(amp["outbox_rows_added"], 30)



if __name__ == "__main__":
    unittest.main()
