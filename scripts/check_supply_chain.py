"""news-crawler 供应链门禁检查（离线、只读、stdlib、无 fix）。

校验：
1. Dockerfile 基础镜像 @sha256 固定；pip install 使用 docker/constraints.txt。
2. docker/constraints.txt 全部精确 == 版本、无重复；pyproject 直接依赖（linux 平台）
   都在约束内且版本满足声明。
3. docs/implementation-reports/wp10-news-sbom.cdx.json 记录 constraints 的 sha256，
   组件集合与 constraints 逐一对应（版本/purl/哈希/许可证）；许可证清单存在。

用法：python scripts/check_supply_chain.py [--root REPO] [--json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10（CI 矩阵）
    import tomli as tomllib  # type: ignore[no-redef]

SBOM_REL = Path("docs/implementation-reports/wp10-news-sbom.cdx.json")
LICENSE_DOC_REL = Path("docs/implementation-reports/wp10-news-licenses.md")
CONSTRAINTS_REL = Path("docker/constraints.txt")
EXPECTED_BASE_IMAGE = "python:3.12-slim"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PIN_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;#]+)$")
_SPEC_RE = re.compile(r"^(>=|<=|==|!=|~=|>|<)\s*(.+)$")


def normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_constraints(path: Path) -> list[tuple[str, str]]:
    packages: list[tuple[str, str]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _PIN_RE.match(line)
        if not match:
            raise ValueError(f"{path}:{lineno}: unsupported constraints line")
        packages.append((match.group(1), match.group(2)))
    return packages


def _parse_version(value: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", value)
    return tuple(int(n) for n in nums) if nums else (0,)


def _version_satisfies(version: str, specifier: str) -> bool:
    actual = _parse_version(version)
    for part in specifier.split(","):
        part = part.strip()
        if not part:
            continue
        match = _SPEC_RE.match(part)
        if not match:
            return False
        op, wanted_raw = match.groups()
        wanted = _parse_version(wanted_raw)
        size = max(len(actual), len(wanted))
        left = actual + (0,) * (size - len(actual))
        right = wanted + (0,) * (size - len(wanted))
        if op == "==" and left != right:
            return False
        if op == "!=" and left == right:
            return False
        if op == ">=" and left < right:
            return False
        if op == ">" and left <= right:
            return False
        if op == "<=" and left > right:
            return False
        if op == "<" and left >= right:
            return False
        if op == "~=" and left < right:
            return False
    return True


def _dep_applies_linux(dep: str) -> bool:
    if ";" not in dep:
        return True
    marker = dep.split(";", 1)[1].strip()
    if marker == "sys_platform == 'win32'":
        return False
    return True


def _check_dockerfile(root: Path, failures: list[str]) -> None:
    path = root / "Dockerfile"
    if not path.is_file():
        failures.append("Dockerfile missing")
        return
    text = path.read_text(encoding="utf-8")
    from_lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip().upper().startswith("FROM ")
    ]
    if not from_lines:
        failures.append("Dockerfile has no FROM line")
    for line in from_lines:
        parts = line.split()
        image = parts[1] if len(parts) >= 2 else ""
        if not re.search(r"@sha256:[0-9a-f]{64}$", image):
            failures.append(f"Dockerfile FROM not pinned by digest: {line}")
        if image.split("@")[0] != EXPECTED_BASE_IMAGE:
            failures.append(f"Dockerfile base image is not {EXPECTED_BASE_IMAGE}: {line}")
    if not re.search(
        r"pip install[^\n]*--constraint\s+docker/constraints\.txt", text
    ):
        failures.append("Dockerfile must install with --constraint docker/constraints.txt")
    if "COPY docker/constraints.txt" not in text:
        failures.append("Dockerfile must COPY docker/constraints.txt")


def _check_constraints_and_pyproject(
    root: Path, failures: list[str]
) -> list[tuple[str, str]]:
    constraints_path = root / CONSTRAINTS_REL
    pyproject_path = root / "pyproject.toml"
    packages: list[tuple[str, str]] = []
    if not constraints_path.is_file():
        failures.append("docker/constraints.txt missing")
        return packages
    try:
        packages = parse_constraints(constraints_path)
    except (OSError, ValueError) as exc:
        failures.append(f"docker/constraints.txt invalid: {exc}")
        return packages
    if not packages:
        failures.append("docker/constraints.txt has no pinned packages")
        return packages
    seen: set[str] = set()
    for name, version in packages:
        key = normalize_name(name)
        if key in seen:
            failures.append(f"docker/constraints.txt duplicate package: {name}")
        seen.add(key)
        if not version:
            failures.append(f"docker/constraints.txt missing version: {name}")
    if not pyproject_path.is_file():
        failures.append("pyproject.toml missing")
        return packages
    try:
        pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        failures.append(f"pyproject.toml invalid: {type(exc).__name__}")
        return packages
    project = pyproject.get("project") or {}
    deps: list[str] = list(project.get("dependencies") or [])
    for extra_deps in (project.get("optional-dependencies") or {}).values():
        deps.extend(extra_deps or [])
    by_name = {normalize_name(name): (name, version) for name, version in packages}
    for dep in deps:
        if not _dep_applies_linux(dep):
            continue
        match = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*)$", dep)
        if not match:
            failures.append(f"unsupported dependency declaration: {dep!r}")
            continue
        name, spec = match.group(1), match.group(2).strip()
        pinned = by_name.get(normalize_name(name))
        if pinned is None:
            failures.append(f"direct dependency not pinned in docker/constraints.txt: {name}")
            continue
        if spec and not _version_satisfies(pinned[1], spec):
            failures.append(
                f"constraint {name}=={pinned[1]} does not satisfy pyproject spec {spec!r}"
            )
    return packages


def _check_sbom(
    root: Path, failures: list[str], packages: list[tuple[str, str]]
) -> None:
    sbom_path = root / SBOM_REL
    constraints_path = root / CONSTRAINTS_REL
    if not sbom_path.is_file():
        failures.append(f"SBOM missing: {SBOM_REL.as_posix()}")
        return
    if not (root / LICENSE_DOC_REL).is_file():
        failures.append(f"license list missing: {LICENSE_DOC_REL.as_posix()}")
    try:
        sbom = json.loads(sbom_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        failures.append(f"SBOM invalid JSON: {type(exc).__name__}")
        return
    if not isinstance(sbom, dict):
        failures.append("SBOM must be a JSON object")
        return
    if sbom.get("bomFormat") != "CycloneDX":
        failures.append("SBOM bomFormat must be CycloneDX")
    if not str(sbom.get("specVersion") or "").startswith(("1.5", "1.6")):
        failures.append("SBOM specVersion must be 1.5/1.6")
    metadata = sbom.get("metadata")
    if not isinstance(metadata, dict):
        failures.append("SBOM metadata missing")
        return
    props: dict[str, str] = {}
    for item in metadata.get("properties") or []:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            props[item["name"]] = str(item.get("value") or "")
    expected_sha = sha256_file(constraints_path) if constraints_path.is_file() else ""
    if props.get("wp10:constraints_sha256") != expected_sha:
        failures.append("SBOM wp10:constraints_sha256 does not match docker/constraints.txt")
    component = metadata.get("component")
    if not isinstance(component, dict) or component.get("name") != "news-crawler":
        failures.append("SBOM metadata.component.name must be news-crawler")
    expected = {normalize_name(name): (name, version) for name, version in packages}
    components = sbom.get("components")
    if not isinstance(components, list) or not components:
        failures.append("SBOM components missing")
        return
    seen: set[str] = set()
    for item in components:
        if not isinstance(item, dict):
            failures.append("SBOM component invalid")
            continue
        name = normalize_name(str(item.get("name") or ""))
        if name in seen:
            failures.append(f"SBOM duplicate component: {name}")
            continue
        seen.add(name)
        if name not in expected:
            failures.append(f"SBOM component not in constraints: {name}")
            continue
        original, version = expected[name]
        if item.get("version") != version:
            failures.append(f"SBOM version mismatch for {name}")
        if item.get("purl") != f"pkg:pypi/{original}@{version}":
            failures.append(f"SBOM purl mismatch for {name}")
        hashes = item.get("hashes")
        if not isinstance(hashes, list) or not hashes:
            failures.append(f"SBOM component has no artifact hash: {name}")
        elif any(
            not isinstance(h, dict)
            or h.get("alg") != "SHA-256"
            or not _SHA256_RE.match(str(h.get("content") or ""))
            for h in hashes
        ):
            failures.append(f"SBOM component hash invalid: {name}")
        licenses = item.get("licenses")
        if not isinstance(licenses, list) or not licenses:
            failures.append(f"SBOM component missing license field: {name}")
    for name in sorted(set(expected) - seen):
        failures.append(f"SBOM missing constraint package: {name}")


def check_repo(root: Path) -> list[str]:
    root = root.resolve()
    failures: list[str] = []
    _check_dockerfile(root, failures)
    packages = _check_constraints_and_pyproject(root, failures)
    _check_sbom(root, failures, packages)
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="news-crawler 供应链门禁检查（只读、离线、无 fix）")
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parents[1]),
        help="仓库根目录（默认：本脚本上一级）",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON 摘要")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    failures = check_repo(root)
    if args.json:
        print(json.dumps({"ok": not failures, "root": str(root), "failures": failures}, ensure_ascii=False, indent=2))
    elif failures:
        print("SUPPLY CHAIN CHECK FAILED:")
        for item in failures:
            print(f" - {item}")
    else:
        constraints_sha = sha256_file(root / CONSTRAINTS_REL)
        print(f"SUPPLY CHAIN CHECK OK: constraints sha256={constraints_sha}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
