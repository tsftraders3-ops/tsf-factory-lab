#!/usr/bin/env python3
"""verify_wiring.py — Gen-3 Integration Contract Gate.

The structural fix for the "95% unit green / broken shipped app" paradox:
fails the integration publish if the shipped :app assembly contains forbidden
placeholder wiring (DemoCatalog, scaffold anchors, null hosts, demo-data
providers), if required services are missing from the manifest, or if any
Gradle module is owned by no lane contract.

Config: .github/factory/wiring-contract.json
Exit codes: 0 = contract satisfied · 1 = violation · 2 = config/usage error

Run: python3 .github/scripts/verify_wiring.py [--selftest]
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

CONTRACT_PATH = Path(".github/factory/wiring-contract.json")
LANES_PATH = Path(".github/factory/lanes.json")
SETTINGS_HINTS = Path("native/settings.gradle.kts")


def load_contract(path: Path = CONTRACT_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def scan_violations(tree_root: str, contract: dict) -> list[dict]:
    """Scan Kotlin sources under tree_root for contract violations."""
    violations: list[dict] = []
    allow = set(contract.get("allow_paths", []))
    for path in sorted(Path(tree_root).rglob("*.kt")):
        rel = path.as_posix()
        if any(rel.startswith(a) for a in allow):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for symbol in contract.get("forbidden_symbols", []):
            if symbol in text:
                for lineno, line in enumerate(text.splitlines(), 1):
                    if symbol in line:
                        violations.append({
                            "file": rel, "line": lineno, "rule": f"FORBIDDEN_SYMBOL:{symbol}",
                            "snippet": line.strip()[:120],
                        })
        for pattern in contract.get("forbidden_patterns", []):
            for m in re.finditer(pattern, text):
                lineno = text[: m.start()].count("\n") + 1
                violations.append({
                    "file": rel, "line": lineno, "rule": f"FORBIDDEN_PATTERN:{pattern}",
                    "snippet": text[m.start(): m.end()][:120],
                })
    return violations


def check_manifest_services(manifest_path: Path, contract: dict) -> list[str]:
    """Required services must appear in the :app manifest."""
    if not manifest_path.exists():
        return [f"manifest missing: {manifest_path}"]
    text = manifest_path.read_text(encoding="utf-8", errors="ignore")
    missing = []
    for service in contract.get("required_manifest_services", []):
        if service not in text:
            missing.append(f"MISSING_SERVICE:{service}")
    return missing


def check_ownership(roots: list[Path], allowed_prefixes: list[str]) -> list[str]:
    """Every Gradle module directory must be covered by some lane contract."""
    missing = []
    for settings in roots:
        if not settings.exists():
            continue
        text = settings.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'include\(":(.+?)"\)', text):
            module = m.group(1)
            module_dir = "native/" + module.replace(":", "/")
            if not any(module_dir.startswith(p.rstrip("/") + "/") for p in allowed_prefixes):
                missing.append(f"UNOWNED_MODULE:{module} ({module_dir})")
    return missing


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return run_selftest()
    contract = load_contract()
    lanes = json.loads(LANES_PATH.read_text(encoding="utf-8"))

    all_allowed = [p for role in lanes.get("roles", []) for p in role.get("allowed_paths", [])]

    violations = []
    for root in contract.get("scan_roots", ["native/app/src/main"]):
        violations.extend(scan_violations(root, contract))
    manifest_problems = check_manifest_services(
        Path("native/app/src/main/AndroidManifest.xml"), contract
    )
    ownership_gaps = check_ownership([SETTINGS_HINTS], all_allowed)

    print("=== Integration Contract Gate ===")
    print(f"wiring violations: {len(violations)}")
    for v in violations[:20]:
        print(f"  {v['file']}:{v['line']} [{v['rule']}] {v['snippet']}")
    print(f"manifest problems: {len(manifest_problems)}")
    for p in manifest_problems:
        print(f"  {p}")
    print(f"ownership gaps: {len(ownership_gaps)}")
    for g in ownership_gaps:
        print(f"  {g}")

    if violations or manifest_problems or ownership_gaps:
        print("WIRING GATE: FAIL")
        return 1
    print("WIRING GATE: PASS")
    return 0


class SelfTest(unittest.TestCase):
    def test_forbidden_symbol_detected(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "app"
            (root / "src").mkdir(parents=True)
            (root / "src" / "A.kt").write_text(
                "val x = DemoCatalog.tracks\n", encoding="utf-8"
            )
            contract = {"forbidden_symbols": ["DemoCatalog"], "forbidden_patterns": [],
                        "allow_paths": []}
            vs = scan_violations(str(root), contract)
            self.assertEqual(len(vs), 1)
            self.assertIn("FORBIDDEN_SYMBOL:DemoCatalog", vs[0]["rule"])

    def test_allow_path_bypasses(self):
        import tempfile, os
        # Production semantics: scan_roots and allow_paths are repo-relative.
        # (Selftest originally passed an absolute root and mismatched the
        # relative allow list — the failure taught us to keep both relative.)
        with tempfile.TemporaryDirectory() as td:
            prev = os.getcwd()
            os.chdir(td)
            try:
                root = "app"
                os.makedirs("app/src", exist_ok=True)
                Path("app/src/A.kt").write_text(
                    "val x = DemoCatalog.tracks\n", encoding="utf-8"
                )
                contract = {"forbidden_symbols": ["DemoCatalog"],
                            "forbidden_patterns": [], "allow_paths": []}
                vs = scan_violations(root, contract)
                self.assertEqual(len(vs), 1)  # not allowed yet
                contract["allow_paths"] = ["app/"]
                vs = scan_violations(root, contract)
                self.assertEqual(vs, [])
            finally:
                os.chdir(prev)

    def test_null_host_pattern(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text("val journeyHost = null\n", encoding="utf-8")
            contract = {"forbidden_symbols": [],
                        "forbidden_patterns": [r"journeyHost\s*=\s*null"],
                        "allow_paths": []}
            vs = scan_violations(str(root), contract)
            self.assertEqual(len(vs), 1)

    def test_manifest_service_missing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            m = Path(td) / "AndroidManifest.xml"
            m.write_text("<manifest><application/></manifest>", encoding="utf-8")
            got = check_manifest_services(m, {"required_manifest_services": ["PlaybackService"]})
            self.assertEqual(got, ["MISSING_SERVICE:PlaybackService"])


def run_selftest() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SelfTest)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
