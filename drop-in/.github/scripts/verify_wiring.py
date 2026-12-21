#!/usr/bin/env python3
"""verify_wiring.py — Gen-3.5 Integration Contract Gate.

The structural fix for the "95% unit green / broken shipped app" paradox —
now bidirectional:

NEGATIVE (blacklist): fails the integration publish if the shipped :app
assembly contains forbidden placeholder wiring (DemoCatalog, scaffold anchors,
null hosts, demo-data providers) — the KNOWN debt names.

POSITIVE (graph check): fails if the shipped assembly does NOT reference the
required production implementations — if `TsfContainer`/`TsfApp`/
`TsfApplication` skip their real provider graphs, the app is silently hollow
even though no blacklist symbol appears. Required bindings live in
`.github/factory/wiring-contract.json:required_bindings`.

FUTURE-PROOF (pattern blacklist): any file under the scan roots that imports,
declares, instantiates, or calls an identifier matching *Demo*/*Stub*/*Fake*/
*Scaffold* fails the gate — catching placeholders invented TOMORROW, not just
yesterday's names. Calibrated 2026-12-21 against the real tree: zero hits on
legitimate code, so every future hit is real debt.

Also checks: required services present in the manifest, and every Gradle
module owned by some lane contract.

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

# Gen-3.5 future-placeholder patterns: import / declaration / call sites of
# any identifier containing Demo, Stub, Fake, or Scaffold. These are NOT tied
# to yesterday's names — a worker inventing "DemoQueue" or "StubPlayer"
# tomorrow gets caught the same night.
DEFAULT_IDENTIFIER_PATTERNS = [
    r"import\s+[a-zA-Z0-9_.]*(Demo|Stub|Fake|Scaffold)[A-Za-z0-9]*",
    r"\b(class|object|interface|fun)\s+[A-Za-z0-9]*(Demo|Stub|Fake|Scaffold)[A-Za-z0-9]*\b",
    r"\b[A-Za-z0-9]*(Demo|Stub|Fake|Scaffold)[A-Za-z0-9]*\s*\(",
]


def load_contract(path: Path = CONTRACT_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _allowed(rel: str, allow: set[str]) -> bool:
    return any(rel.startswith(a) for a in allow)


def scan_violations(tree_root: str, contract: dict) -> list[dict]:
    """Scan Kotlin sources under tree_root for contract violations."""
    violations: list[dict] = []
    allow = set(contract.get("allow_paths", []))
    id_patterns = [re.compile(p) for p in
                    contract.get("forbidden_identifier_patterns", DEFAULT_IDENTIFIER_PATTERNS)]
    for path in sorted(Path(tree_root).rglob("*.kt")):
        rel = path.as_posix()
        if _allowed(rel, allow):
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
        # future-placeholder identifier patterns
        for pat in id_patterns:
            for m in pat.finditer(text):
                lineno = text[: m.start()].count("\n") + 1
                violations.append({
                    "file": rel, "line": lineno,
                    "rule": f"FORBIDDEN_IDENTIFIER:{pat.pattern}",
                    "snippet": m.group(0)[:120],
                })
    return violations


def check_required_bindings(contract: dict, repo_root: str = ".") -> list[str]:
    """POSITIVE graph check: the shipped assembly must reference the required
    production implementations. A missing binding means the container skipped
    a real provider graph — a hollow-app bug no blacklist can see."""
    problems: list[str] = []
    for binding in contract.get("required_bindings", []):
        file = binding.get("file", "")
        symbol = binding.get("symbol", "")
        if not file or not symbol:
            problems.append(f"CONTRACT_MALFORMED_BINDING:{file or '<empty>'}/{symbol or '<empty>'}")
            continue
        path = Path(repo_root) / file
        if not path.exists():
            problems.append(f"MISSING_BINDING_FILE:{file} (required symbol {symbol})")
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if symbol not in text:
            problems.append(f"MISSING_REQUIRED_BINDING:{symbol} not referenced in {file}")
    return problems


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


def check_ownership(roots: list[Path], allowed_prefixes: list[str],
                    contract_modules: list[str] | None = None) -> list[str]:
    """Every Gradle module directory must be covered by some lane contract OR
    be an explicitly declared contract module (owned via the
    lane:contract-request process, not direct lane edits). Fail-closed: an
    unlisted module is a gap, not a silent pass."""
    contract_modules = contract_modules or []
    missing = []
    for settings in roots:
        if not settings.exists():
            continue
        text = settings.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'include\(":(.+?)"\)', text):
            module = m.group(1)
            module_dir = "native/" + module.replace(":", "/")
            owned = any(
                module_dir == p.rstrip("/") or module_dir.startswith(p.rstrip("/") + "/")
                for p in allowed_prefixes
            )
            contracted = any(
                module_dir == c.rstrip("/") or module_dir.startswith(c.rstrip("/") + "/")
                for c in contract_modules
            )
            if not (owned or contracted):
                missing.append(f"UNOWNED_MODULE:{module} ({module_dir})")
    return missing


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return run_selftest()
    contract = load_contract()
    lanes = json.loads(LANES_PATH.read_text(encoding="utf-8"))

    all_allowed = [p for role in lanes.get("roles", []) for p in role.get("allowed_paths", [])]
    contract_modules = lanes.get("contract_modules", [])

    violations = []
    for root in contract.get("scan_roots", ["native/app/src/main"]):
        violations.extend(scan_violations(root, contract))
    binding_problems = check_required_bindings(contract)
    manifest_problems = check_manifest_services(
        Path("native/app/src/main/AndroidManifest.xml"), contract
    )
    ownership_gaps = check_ownership([SETTINGS_HINTS], all_allowed, contract_modules)

    print("=== Integration Contract Gate (Gen-3.5: blacklist + positive bindings) ===")
    print(f"wiring violations (blacklist + future-placeholder patterns): {len(violations)}")
    for v in violations[:20]:
        print(f"  {v['file']}:{v['line']} [{v['rule']}] {v['snippet']}")
    if len(violations) > 20:
        print(f"  ... {len(violations) - 20} more")
    print(f"positive binding problems (required production impls): {len(binding_problems)}")
    for p in binding_problems:
        print(f"  {p}")
    print(f"manifest problems: {len(manifest_problems)}")
    for p in manifest_problems:
        print(f"  {p}")
    print(f"ownership gaps: {len(ownership_gaps)}")
    for g in ownership_gaps:
        print(f"  {g}")

    if violations or binding_problems or manifest_problems or ownership_gaps:
        print("WIRING GATE: FAIL")
        return 1
    print("WIRING GATE: PASS")
    return 0


class SelfTest(unittest.TestCase):
    """Bidirectional selftest: every check must fail when it should fail and
    pass when it should pass — false negatives AND false positives are bugs."""

    # ---------- blacklist: known names ----------

    def test_forbidden_symbol_detected(self):
        import tempfile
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

    # ---------- blacklist: FUTURE placeholder names (the Gen-3.5 addition) ----------

    def test_future_placeholder_import_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "import com.tsf.music.DemoQueue\n", encoding="utf-8"
            )
            contract = {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []}
            vs = scan_violations(str(root), contract)
            self.assertTrue(any(v["rule"].startswith("FORBIDDEN_IDENTIFIER") for v in vs),
                            f"future import not caught: {vs}")

    def test_future_placeholder_instantiation_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "val player = StubPlayer()\n", encoding="utf-8"
            )
            contract = {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []}
            vs = scan_violations(str(root), contract)
            self.assertTrue(any(v["rule"].startswith("FORBIDDEN_IDENTIFIER") for v in vs),
                            f"future instantiation not caught: {vs}")

    def test_future_placeholder_declaration_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "class FakeLyrics : LyricsProvider\n", encoding="utf-8"
            )
            contract = {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []}
            vs = scan_violations(str(root), contract)
            self.assertTrue(any(v["rule"].startswith("FORBIDDEN_IDENTIFIER") for v in vs),
                            f"future declaration not caught: {vs}")

    def test_legitimate_names_not_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # words containing the fragments inside ordinary identifiers must
            # NOT trip the patterns (no identifier starts uppercase+fragment
            # as its own CamelWord, no import/call shape).
            (root / "A.kt").write_text(
                "val demoCount = 3\nval stubbed = false\n"
                "class PlaybackController\nval x = Placeholder(1)\n",
                encoding="utf-8",
            )
            contract = {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []}
            vs = scan_violations(str(root), contract)
            self.assertEqual(vs, [], f"false positives: {vs}")

    # ---------- positive binding checks (the Gen-3.5 addition) ----------

    def test_required_binding_present_passes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "TsfContainer.kt"
            target.write_text(
                "import com.tsf.music.core.database.AndroidSqliteDriver\n"
                "object TsfContainer { val db = AndroidSqliteDriver() }\n",
                encoding="utf-8",
            )
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "AndroidSqliteDriver"}]}
            self.assertEqual(check_required_bindings(contract, repo_root=str(Path(td))),
                             [], "present binding must pass")

    def test_required_binding_missing_fails(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "TsfContainer.kt"
            target.write_text("object TsfContainer { }\n", encoding="utf-8")
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "PlaybackMindbeatProvider"}]}
            problems = check_required_bindings(contract, repo_root=str(Path(td)))
            self.assertEqual(len(problems), 1)
            self.assertIn("MISSING_REQUIRED_BINDING:PlaybackMindbeatProvider", problems[0])

    def test_required_binding_file_missing_fails(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            contract = {"required_bindings": [
                {"file": "native/app/src/main/kotlin/com/tsf/music/TsfContainer.kt",
                 "symbol": "AppContentDb"}]}
            problems = check_required_bindings(contract, repo_root=str(Path(td)))
            self.assertEqual(len(problems), 1)
            self.assertIn("MISSING_BINDING_FILE", problems[0])

    def test_ownership_exact_prefix_and_contract_modules(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            s = Path(td) / "settings.gradle.kts"
            s.write_text('include(":app")\ninclude(":core:model")\ninclude(":core:audio")\n',
                          encoding="utf-8")
            lanes = ["native/app/"]
            contract = ["native/core/model/"]
            gaps = check_ownership([s], lanes, contract)
            # :app covered by the exact-prefix rule, :core:model by contract
            # modules — only the deliberately-unowned :core:audio may gap.
            self.assertEqual(gaps, ["UNOWNED_MODULE:core:audio (native/core/audio)"],
                             f"exact-prefix ownership bug: {gaps}")
            gaps = check_ownership([s], lanes, [])
            self.assertIn("UNOWNED_MODULE:core:model", " ".join(gaps))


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
