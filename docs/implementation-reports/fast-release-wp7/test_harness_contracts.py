"""Regression tests for the WP7 harness contract fixes and frozen-report corrections."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

WP7_DIR = Path(__file__).resolve().parent
REPO_ROOT = WP7_DIR.parents[2]
DOCS = REPO_ROOT / "docs" / "implementation-reports"
HARNESS_FILES = ("run_e2e.py", "common.py", "fake_llm.py", "news_helper.py", "seed_insight_users.py")


def _load_harness() -> tuple[Any, tempfile.TemporaryDirectory[str]]:
    tmp = tempfile.TemporaryDirectory(prefix="wp7-harness-test-")
    dst = Path(tmp.name)
    for name in HARNESS_FILES:
        shutil.copy2(WP7_DIR / name, dst / name)
    spec = importlib.util.spec_from_file_location("wp7_run_e2e", dst / "run_e2e.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load run_e2e.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, tmp


HARNESS, _HARNESS_TMP = _load_harness()


class HarnessReviewRegressionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _probe_args(self, args: list[str]) -> dict[str, Any]:
        harness_dir = self.tmp / "harness"
        harness_dir.mkdir(parents=True, exist_ok=True)
        for name in HARNESS_FILES:
            shutil.copy2(WP7_DIR / name, harness_dir / name)
        code = (
            "import json, sys\n"
            "sys.argv = ['run_e2e.py'] + sys.argv[1:]\n"
            f"sys.path.insert(0, {str(harness_dir)!r})\n"
            "import run_e2e\n"
            "print(json.dumps({'run_id': run_e2e.h.run_id, "
            "'repo_root': run_e2e.ARGS_REPO_ROOT, "
            "'worktree': str(run_e2e.C.WORKTREE_ROOT), "
            "'run_dir': str(run_e2e.h.run_dir)}))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_argparse_equals_and_space_forms_initialize_paths_and_harness(self) -> None:
        root = str(self.tmp)
        eq = self._probe_args([f"--repo-root={root}", "--run-id=probe-eq"])
        sp = self._probe_args(["--repo-root", root, "--run-id", "probe-sp"])
        self.assertEqual(eq["repo_root"], root)
        self.assertEqual(eq["worktree"], root)
        self.assertEqual(eq["run_id"], "probe-eq")
        self.assertTrue(eq["run_dir"].endswith("runs/probe-eq") or eq["run_dir"].endswith("runs\\probe-eq"))
        self.assertEqual(sp["repo_root"], root)
        self.assertEqual(sp["worktree"], root)
        self.assertEqual(sp["run_id"], "probe-sp")
        self.assertTrue(sp["run_dir"].endswith("runs/probe-sp") or sp["run_dir"].endswith("runs\\probe-sp"))

    def test_e13_cli_env_explicitly_disables_embedding(self) -> None:
        env = HARNESS._embedding_disabled_cli_env(self.tmp)
        self.assertEqual(env["DATA_DIR"], str(self.tmp))
        self.assertEqual(env["EMBEDDING_BACKEND"], "none")

    def test_backfill_report_requires_expected_rc_and_structured_fields(self) -> None:
        valid = {
            "rc": 2,
            "json": {
                "status": "unavailable",
                "embedded": 0,
                "skipped": 0,
                "failed": 0,
                "remaining": 2,
                "runtime_available": False,
                "dry_run": False,
                "unavailable_reason": "embedding_backend_disabled",
            },
        }
        ok, detail = HARNESS._validate_backfill_report(
            valid, expected_rc=2, expected_status="unavailable", expected_dry_run=False
        )
        self.assertTrue(ok, detail)
        invalid_cases = [
            {"rc": 2, "json": None},
            {"rc": 0, "json": valid["json"]},
            {"rc": 2, "json": {**valid["json"], "embedded": None}},
            {"rc": 2, "json": {k: v for k, v in valid["json"].items() if k != "remaining"}},
            {"rc": 2, "json": {**valid["json"], "status": "ok"}},
            {"rc": 2, "json": {**valid["json"], "runtime_available": True}},
        ]
        for result in invalid_cases:
            ok, detail = HARNESS._validate_backfill_report(
                result, expected_rc=2, expected_status="unavailable", expected_dry_run=False
            )
            self.assertFalse(ok, result)
            self.assertTrue(detail["issues"], result)
        dry = {
            "rc": 0,
            "json": {
                "status": "dry_run",
                "embedded": 0,
                "skipped": 0,
                "failed": 0,
                "remaining": 2,
                "runtime_available": False,
                "dry_run": True,
                "unavailable_reason": "embedding_runtime_uninitialized",
            },
        }
        ok, detail = HARNESS._validate_backfill_report(
            dry, expected_rc=0, expected_status="dry_run", expected_dry_run=True
        )
        self.assertTrue(ok, detail)

    def test_reconcile_report_requires_categories_and_totals(self) -> None:
        cats = {name: {"count": 0} for name in HARNESS.RECONCILE_REQUIRED_CATEGORIES}
        cats["embedding_missing"]["count"] = 2
        valid = {"dry_run": True, "apply": False, "categories": cats, "totals": {"findings": 2}}
        ok, detail, counts, totals = HARNESS._validate_reconcile_report(valid)
        self.assertTrue(ok, detail)
        self.assertIsNotNone(counts)
        self.assertIsNotNone(totals)
        if counts is None or totals is None:
            self.fail(detail)
        self.assertEqual(counts["embedding_missing"], 2)
        self.assertEqual(totals["findings"], 2)
        invalid_cases = [
            None,
            {},
            {"categories": cats},
            {"totals": {"findings": 2}},
            {"categories": cats, "totals": {}},
            {"categories": cats, "totals": {"findings": 0}},
            {"categories": {k: v for k, v in cats.items() if k != "orphan"}, "totals": {"findings": 2}},
            {"categories": {**cats, "orphan": {}}, "totals": {"findings": 2}},
        ]
        for report in invalid_cases:
            ok, detail, counts, totals = HARNESS._validate_reconcile_report(report)
            self.assertFalse(ok, report)
            self.assertIsNone(counts, report)
            self.assertIsNone(totals, report)
            self.assertTrue(detail["issues"], report)

    def test_start_insight_strips_inherited_llm_budget_but_keeps_case_override(self) -> None:
        common = HARNESS.C
        captured: dict[str, Any] = {}
        orig_service = common.Service
        orig_wait = common.wait_http_ok
        orig_env = os.environ.copy()

        class FakeService:
            def __init__(self, name: str, cmd: list[str], cwd: Path, env: dict[str, str], log_path: Path):
                captured["env"] = env

            def stop(self) -> None:
                pass

        try:
            common.Service = FakeService
            common.wait_http_ok = lambda *args, **kwargs: True
            os.environ["LLM_BUDGET_GLOBAL_HARD"] = "0.5"
            os.environ["llm_budget_daily_hard"] = "2"
            common.start_insight(
                self.tmp / "logs",
                tag="budget-strip",
                port=1,
                data_dir=self.tmp / "data",
                api_key="k",
            )
            env = captured["env"]
            self.assertFalse([k for k in env if k.upper().startswith("LLM_BUDGET_")], env)
            captured.clear()
            common.start_insight(
                self.tmp / "logs",
                tag="budget-e11",
                port=2,
                data_dir=self.tmp / "data2",
                api_key="k",
                extra_env={"LLM_BUDGET_GLOBAL_HARD": "0.00001"},
            )
            self.assertEqual(captured["env"].get("LLM_BUDGET_GLOBAL_HARD"), "0.00001")
        finally:
            common.Service = orig_service
            common.wait_http_ok = orig_wait
            os.environ.clear()
            os.environ.update(orig_env)

    def _run_e17(self, files: dict[str, str]) -> Any:
        res_dir = self.tmp / "app" / "build" / "test-results" / "testDebugUnitTest"
        res_dir.mkdir(parents=True, exist_ok=True)
        for name, xml in files.items():
            (res_dir / name).write_text(xml, encoding="utf-8")
        old_root = HARNESS.C.ANDROID_ROOT
        HARNESS.C.ANDROID_ROOT = self.tmp
        try:
            ctx = HARNESS.CaseCtx("E17", "android contract", self.tmp / "run")
            HARNESS.c_e17(ctx)
            return ctx
        finally:
            HARNESS.C.ANDROID_ROOT = old_root

    @staticmethod
    def _suite(name: str, tests: int, *, skipped: int = 0, failures: int = 0, errors: int = 0) -> str:
        return (
            f'<testsuite name="{name}" tests="{tests}" failures="{failures}" errors="{errors}" skipped="{skipped}" />'
        )

    @staticmethod
    def _checks(ctx: Any) -> dict[str, bool]:
        return {c["name"]: c["ok"] for c in ctx.checks}

    def test_e17_unrelated_suite_only_is_blocked(self) -> None:
        ctx = self._run_e17({"TEST-unrelated.xml": self._suite("UnrelatedTest", 0)})
        self.assertIsNotNone(ctx.blocked)
        checks = self._checks(ctx)
        self.assertFalse(checks["gradle.contract_suites_present"])
        self.assertFalse(checks["gradle.contract_tests_executed"])
        self.assertFalse(checks["gradle.contract_suites_green"])

    def test_e17_all_skipped_contract_suite_is_blocked(self) -> None:
        ctx = self._run_e17({"TEST-contract.xml": self._suite("ContractV2Test", 5, skipped=5)})
        self.assertIsNotNone(ctx.blocked)
        checks = self._checks(ctx)
        self.assertTrue(checks["gradle.contract_suites_present"])
        self.assertFalse(checks["gradle.contract_tests_executed"])
        self.assertFalse(checks["gradle.contract_suites_green"])

    def test_e17_executed_green_contract_suite_passes(self) -> None:
        ctx = self._run_e17({"TEST-contract.xml": self._suite("ContractV2Test", 5, skipped=1)})
        self.assertIsNone(ctx.blocked)
        self.assertTrue(all(self._checks(ctx).values()), ctx.checks)

    def test_e17_failing_contract_suite_is_failed_not_blocked(self) -> None:
        ctx = self._run_e17({"TEST-contract.xml": self._suite("ContractV2Test", 5, skipped=1, failures=1)})
        self.assertIsNone(ctx.blocked)
        checks = self._checks(ctx)
        self.assertFalse(checks["gradle.contract_suites_green"])
        self.assertFalse(checks["gradle.no_failures_in_existing_results"])

    def test_e17_parse_error_is_failed_not_blocked(self) -> None:
        ctx = self._run_e17({"TEST-broken.xml": "<testsuite"})
        self.assertIsNone(ctx.blocked)
        self.assertFalse(self._checks(ctx)["gradle.contract_suites_green"])

    def test_secret_scan_detects_secret_in_logs_and_evidence(self) -> None:
        logs = self.tmp / "logs"
        evidence = self.tmp / "evidence"
        logs.mkdir()
        evidence.mkdir()
        (logs / "a.log").write_text("ok", encoding="utf-8")
        (evidence / "b.json").write_text("leaked SECRET-XYZ here", encoding="utf-8")
        leaked = HARNESS._scan_tree_for_secrets([logs, evidence], ["SECRET-XYZ"])
        self.assertEqual(leaked, ["b.json:secret#0"])

    def _run_post_scan(self, *, leak: bool) -> tuple[int, Any, list[str]]:
        orig_wp7_dir = HARNESS.C.WP7_DIR
        orig_git_snapshot = HARNESS.C.git_snapshot
        orig_h = HARNESS.h
        HARNESS.C.WP7_DIR = self.tmp
        HARNESS.C.git_snapshot = lambda root: {"head": "abc", "dirty_count": 0}
        try:
            h = HARNESS.Harness("post-run-leak" if leak else "post-run-clean")
            HARNESS.h = h
            h.secrets = {"insight_api_key": "TOP-SECRET-VALUE-123"}
            h.state.update({"main_data": h.run_dir / "main_data", "news_db": h.run_dir / "news.db"})
            order: list[str] = []
            h._setup_infra = lambda: order.append("setup")
            h._cleanup = lambda: order.append("cleanup")
            h._write_results = lambda: None

            def last_case(ctx: Any) -> None:
                order.append("E22")
                text = "leaked TOP-SECRET-VALUE-123" if leak else "clean log"
                (h.logs / "e22.log").write_text(text, encoding="utf-8")

            def e20_case(ctx: Any) -> None:
                order.append("E20")
                HARNESS.c_e20(ctx)

            h.cases = [("E22", "last case", last_case), ("E20", "secret scan", e20_case)]
            rc = h.run()
            return rc, h.results, order
        finally:
            HARNESS.C.WP7_DIR = orig_wp7_dir
            HARNESS.C.git_snapshot = orig_git_snapshot
            HARNESS.h = orig_h

    def test_e20_secret_scan_runs_after_cleanup_and_fails_exit_code_on_leak(self) -> None:
        rc, results, order = self._run_post_scan(leak=True)
        self.assertEqual(order, ["setup", "E22", "cleanup", "E20"])
        self.assertEqual(rc, 1)
        e20 = next(r for r in results if r["id"] == "E20")
        self.assertEqual(e20["status"], "failed")
        self.assertEqual(e20["failed_checks"], 1)

    def test_e20_secret_scan_passes_clean_run(self) -> None:
        rc, results, order = self._run_post_scan(leak=False)
        self.assertEqual(order, ["setup", "E22", "cleanup", "E20"])
        self.assertEqual(rc, 0)
        e20 = next(r for r in results if r["id"] == "E20")
        self.assertEqual(e20["status"], "passed")


class DocsReviewRegressionTest(unittest.TestCase):
    def test_manifest_matches_contract_files_and_reported_hash(self) -> None:
        contracts = DOCS / "fast-release-contracts"
        manifest = contracts / "manifest.sha256"
        self.assertIn(b"\r\n", manifest.read_bytes())
        expected: dict[str, str] = {}
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            digest, name = line.split(None, 1)
            expected[name.strip()] = digest
            actual = hashlib.sha256((contracts / name.strip()).read_bytes()).hexdigest()
            self.assertEqual(actual, digest, name)
        self.assertEqual(len(expected), 5)
        wanted = expected["news-insight-schema.json"]
        self.assertEqual(wanted, "2b5fb4a34e3eb9dc872770d82a923e780a067bb89ed9e8cfe4b9c3c1ca103326")
        results = (DOCS / "fast-release-run-execution-results-2027-01-01.md").read_text(encoding="utf-8")
        self.assertIn(wanted, results)
        self.assertNotIn("877770", results)

    def test_manifest_crlf_verification_command_documented(self) -> None:
        readme = (DOCS / "fast-release-contracts" / "README.md").read_text(encoding="utf-8")
        self.assertIn("tr -d '\\r' < manifest.sha256 | sha256sum -c -", readme)
        self.assertIn("tr -d '\\r' < manifest.sha256 | shasum -a 256 -c -", readme)
        self.assertIn("macOS", readme)
        self.assertIn("不改动被校验的快照字节", readme)

    def test_shared_fixtures_baseline_distinguished_from_post_sync_evidence(self) -> None:
        shared = json.loads(
            (DOCS / "fast-release-contracts" / "shared-fixtures-sha256.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            len(shared["comparisons"]["web_contract_v1_vs_authoritative"]["differing_vs_authoritative"]), 4
        )
        self.assertEqual(
            len(shared["comparisons"]["web_contract_v2_vs_authoritative"]["differing_vs_authoritative"]), 10
        )
        readme = (DOCS / "fast-release-contracts" / "README.md").read_text(encoding="utf-8")
        freeze = (DOCS / "fast-release-contract-freeze-2027-01-01.md").read_text(encoding="utf-8")
        results = (DOCS / "fast-release-run-execution-results-2027-01-01.md").read_text(encoding="utf-8")
        for text in (readme, freeze, results):
            self.assertIn("同步前基线", text)
            self.assertIn("E15", text)
            self.assertIn("E16", text)
        for text in (readme, freeze, results):
            line = next(ln for ln in text.splitlines() if "同步前基线" in ln and "E15" in ln)
            self.assertIn("contract-v2", line)
            self.assertIn("v1", line)
            self.assertIn("未", line)
        wp7_results = json.loads((WP7_DIR / "results.json").read_text(encoding="utf-8"))
        by_id = {c["id"]: c for c in wp7_results["cases"]}
        self.assertEqual(by_id["E15"]["status"], "passed")
        self.assertEqual(by_id["E16"]["status"], "passed")

    def test_production_snapshot_uses_schema_diff_not_higher_version(self) -> None:
        text = (DOCS / "fast-release-baseline-evidence" / "production-readonly-snapshot.md").read_text(encoding="utf-8")
        self.assertNotIn("当前代码迁移版本更高", text)
        self.assertIn("与冻结的 `news-insight-schema.json` 新库同为 2", text)
        self.assertIn("30 表/85 索引", text)
        self.assertIn("39 表/113 索引", text)
        self.assertIn("embedding_backfill_state", text)
        self.assertIn("reservation_id", text)
        diff = (DOCS / "fast-release-baseline-evidence" / "insight-schema-diff.txt").read_text(encoding="utf-8")
        self.assertIn("missing_tables (9)", diff)
        self.assertIn("llm_attempts: missing_cols", diff)

    def test_baseline_pytest_stages_and_logs_consistent(self) -> None:
        text = (DOCS / "fast-release-baseline-2027-01-01.md").read_text(encoding="utf-8")
        self.assertIn("1101 passed, 1 failed", text)
        self.assertIn("requirements_lock_sha256 does not match requirements.lock", text)
        self.assertIn("9 passed, 1 failed", text)
        self.assertIn("model_manifest_sha256 does not match MODEL_MANIFEST.json", text)
        self.assertIn("insight-supply-chain-final.txt", text)
        self.assertNotIn("insight-supply-chain-final.log", text)
        log = (DOCS / "fast-release-baseline-evidence" / "insight-supply-chain-final.txt").read_text(encoding="utf-8")
        self.assertIn("10 passed", log)
        self.assertIn("exit_code=0", log)

    def test_change_password_route_matches_frozen_openapi(self) -> None:
        expected = "/v1/au" + "th/" + "change-" + "password"
        freeze = (DOCS / "fast-release-contract-freeze-2027-01-01.md").read_text(encoding="utf-8")
        self.assertNotIn(expected, freeze)
        actual = "/v1/au" + "th/" + "pass" + "word"
        self.assertIn("POST " + actual, freeze)
        openapi = json.loads(
            (DOCS / "fast-release-contracts" / "news-insight-openapi.json").read_text(encoding="utf-8")
        )
        self.assertIn(actual, openapi["paths"])

    def test_contract_tables_escape_pipes(self) -> None:
        draft = (DOCS / "fast-release-baseline-evidence" / "contract-freeze-draft.md").read_text(encoding="utf-8")
        freeze = (DOCS / "fast-release-contract-freeze-2027-01-01.md").read_text(encoding="utf-8")
        escaped_queue = "off\\|enqueue_only\\|worker"
        escaped_engines = "legacy\\|shadow\\|rules"
        for text in (draft, freeze):
            self.assertIn(escaped_queue, text)
            self.assertIn(escaped_engines, text)
            self.assertNotIn("`off|enqueue_only|worker`", text)
            self.assertNotIn("`legacy|shadow|rules`", text)

    def test_wp7_readme_requires_isolated_copy(self) -> None:
        readme = (WP7_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("复制到隔离目录", readme)
        for name in ("run_e2e.py", "common.py", "fake_llm.py", "news_helper.py", "seed_insight_users.py"):
            self.assertIn(name, readme)
        self.assertIn("覆盖已入库的 `results.json`", readme)


if __name__ == "__main__":
    unittest.main()
