"""WP10 news-crawler 供应链门禁测试（离线、stdlib unittest）。"""

from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "check_supply_chain.py"


def _load_checker() -> Any:
    spec = importlib.util.spec_from_file_location("news_check_supply_chain", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load supply chain checker")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _copy_repo(dest: Path) -> Path:
    for rel in (
        "Dockerfile",
        "docker/constraints.txt",
        "pyproject.toml",
        "docs/implementation-reports/wp10-news-sbom.cdx.json",
        "docs/implementation-reports/wp10-news-licenses.md",
    ):
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, target)
    return dest


class SupplyChainCheckTest(unittest.TestCase):
    csc: Any

    @classmethod
    def setUpClass(cls) -> None:
        cls.csc = _load_checker()

    def test_repo_passes(self) -> None:
        self.assertEqual(self.csc.check_repo(REPO_ROOT), [])

    def test_floating_from_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_repo(Path(tmp))
            dockerfile = root / "Dockerfile"
            text = dockerfile.read_text(encoding="utf-8")
            pinned = [
                line for line in text.splitlines() if line.strip().startswith("FROM ")
            ][0]
            image = pinned.split()[1]
            dockerfile.write_text(
                text.replace(pinned, f"FROM {image.split('@')[0]}"), encoding="utf-8"
            )
            failures = self.csc.check_repo(root)
            self.assertTrue(any("not pinned by digest" in f for f in failures))

    def test_constraints_need_digest_and_constraint_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_repo(Path(tmp))
            dockerfile = root / "Dockerfile"
            text = dockerfile.read_text(encoding="utf-8")
            dockerfile.write_text(
                text.replace("--constraint docker/constraints.txt", ""), encoding="utf-8"
            )
            failures = self.csc.check_repo(root)
            self.assertTrue(any("--constraint" in f for f in failures))

    def test_missing_constraint_and_spec_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_repo(Path(tmp))
            constraints = root / "docker" / "constraints.txt"
            text = constraints.read_text(encoding="utf-8")
            constraints.write_text(text.replace("lxml==6.1.0\n", ""), encoding="utf-8")
            failures = self.csc.check_repo(root)
            self.assertTrue(any("lxml" in f and "not pinned" in f for f in failures))
            self.assertTrue(any("constraints_sha256" in f for f in failures))

        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_repo(Path(tmp))
            pyproject = root / "pyproject.toml"
            pyproject.write_text(
                pyproject.read_text(encoding="utf-8").replace("lxml>=6.1.0", "lxml>=99.0"),
                encoding="utf-8",
            )
            failures = self.csc.check_repo(root)
            self.assertTrue(any("does not satisfy" in f for f in failures))

    def test_sbom_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_repo(Path(tmp))
            sbom_path = root / "docs" / "implementation-reports" / "wp10-news-sbom.cdx.json"
            data = json.loads(sbom_path.read_text(encoding="utf-8"))
            data["components"][0]["version"] = "0.0.0"
            data["components"].pop()
            sbom_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            failures = self.csc.check_repo(root)
            self.assertTrue(any("SBOM version mismatch" in f for f in failures))
            self.assertTrue(any("SBOM missing constraint package" in f for f in failures))


if __name__ == "__main__":
    unittest.main()
