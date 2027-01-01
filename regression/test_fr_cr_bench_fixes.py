"""CodeRabbit PR #51 fixes: benchmark busy_timeout, write-amplification, page10 precheck."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
