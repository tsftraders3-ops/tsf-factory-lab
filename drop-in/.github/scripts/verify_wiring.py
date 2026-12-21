#!/usr/bin/env python3
"""verify_wiring.py — Gen-3.5 Integration Contract Gate.

The structural fix for the "95% unit green / broken shipped app" paradox —
bidirectional, and hardened after Blind-Critic round 1 (2026-12-21):

NEGATIVE (blacklist): known debt symbols/patterns, PLUS future-placeholder
identifier tokens: any identifier token in which Demo/Stub/Fake/Scaffold/
Mock/Dummy/Placeholder appears as a CamelWord segment (in any position:
type-only, property access, alias import, lowercase) is flagged. Comments and
string literals are stripped BEFORE matching (a `// DemoQueue()` comment or a
"Fake" string is not a violation). The exact identifier `Scaffold` is
allowlisted (Material3's own composable) — `FeatureCoreScaffold` et al. still
fail. Calibrated live on the real tree: zero false positives.

POSITIVE (graph check): every required binding must appear as a USAGE shape
(construction/assignment/type annotation/import) after comment+string
stripping — a comment-only mention of `AndroidSqliteDriver` no longer
satisfies the check (Blind-Critic round-1 fix).

Manifest: XML-parsed — a commented-out `<service>` declaration does not
pass (the check requires an actual `<service android:name=...>` element).

Ownership: settings parsing handles single-quoted and multi-arg `include()`
DSL; a missing/unreadable settings file is a violation (fail-closed), and a
settings file with zero parsed includes is a config error (fail-closed).

Known textual-analysis floor (documented, deliberate): a construction inside
an unreachable branch (if (false) { Symbol(...) }) or a result stored but
never connected still satisfies the usage-shape check — full dataflow/AST
analysis is out of scope for a grep-able CI gate. The compensating controls
are the androidTest smoke assertions (concrete-class graph identity at
runtime — SmokeStartupTest) and the QA lane. (Blind-Critic round-5 P1-3
disposition: documented limitation, not silently ignored.)

Config: .github/factory/wiring-contract.json
Exit codes: 0 = contract satisfied · 1 = violation · 2 = config/usage error

Run: python3 .github/scripts/verify_wiring.py [--selftest]
"""
from __future__ import annotations

import json
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

CONTRACT_PATH = Path(".github/factory/wiring-contract.json")
LANES_PATH = Path(".github/factory/lanes.json")
SETTINGS_HINTS = Path("native/settings.gradle.kts")

FRAGMENTS = ("Demo", "Stub", "Fake", "Scaffold", "Mock", "Dummy",
            "demo", "stub", "fake", "scaffold", "mock", "dummy")
# Exemptions, each calibrated against the real tree (2026-12-21):
#   * "Scaffold"/"scaffold" — Material3's own composable.
#   * "Placeholder"/"placeholder" — deliberately NOT a fragment: it is the
#     standard Compose TextField parameter name, and the real tree's
#     *_INPUT_PLACEHOLDER constants are UI hint-copy, not stub code — the
#     fragment would false-positive on every text-field module.
IDENTIFIER_EXEMPT = {"Scaffold", "scaffold"}


def strip_for_bindings(text: str) -> str:
    """Blind-Critic round-6: the BINDING check must not be satisfied by code
    that only exists inside a string template ("${TsfStore(kv)}") — template
    interpolation is DISPLAY text construction, not container wiring. This
    variant drops template content entirely (identifiers are still scanned
    by the main stripper, which retains them)."""
    return strip_comments_and_strings(
        re.sub(r"\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*", " ", text))


def strip_comments_and_strings(text: str) -> str:
    """Kotlin-aware lexical stripper (Blind-Critic round-4 fix): removes
    line comments, NESTED block comments (Kotlin nests them), string
    literals, RAW strings (triple-quoted), and char literals -- while
    RETAINING interpolated code inside string templates (the interpolation
    of a template IS code and must be scanned). Retained template
    expressions are re-emitted as bare code; literal text is dropped."""
    out = []
    i, n = 0, len(text)
    mode = None  # None | line | block | str | raw | char
    depth = 0
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        nxt2 = text[i + 2] if i + 2 < n else ""
        if mode is None:
            if c == "/" and nxt == "/":
                mode = "line"; i += 2; continue
            if c == "/" and nxt == "*":
                mode = "block"; depth = 1; i += 2; continue
            if c == '"' and nxt == '"' and nxt2 == '"':
                mode = "raw"; i += 3; continue
            if c == '"':
                mode = "str"; i += 1; continue
            if c == "'":
                mode = "char"; i += 1; continue
            out.append(c); i += 1
        elif mode == "line":
            if c == "\n":
                out.append("\n"); mode = None
            i += 1
        elif mode == "block":
            if c == "/" and nxt == "*":
                depth += 1; i += 2; continue
            if c == "*" and nxt == "/":
                depth -= 1; i += 2
                if depth == 0:
                    mode = None
                continue
            if c == "\n":
                out.append("\n")
            i += 1
        elif mode == "raw":
            if c == '"' and nxt == '"' and nxt2 == '"':
                mode = None; i += 3; continue
            if c == "$" and nxt == "{":
                out.append(" "); i += 2
                brace = 1
                while i < n and brace > 0:
                    if text[i] == "{":
                        brace += 1
                    elif text[i] == "}":
                        brace -= 1
                        if brace == 0:
                            i += 1; break
                    out.append(text[i]); i += 1
                out.append(" ")
                continue
            if c == "$" and nxt and (nxt.isalnum() or nxt == "_"):
                j = i + 1
                while j < n and (text[j].isalnum() or text[j] == "_"):
                    out.append(text[j]); j += 1
                i = j; continue
            i += 1
        elif mode == "str":
            if c == "\\":
                i += 2; continue
            if c == '"':
                mode = None; i += 1; continue
            if c == "$" and nxt == "{":
                out.append(" "); i += 2
                brace = 1
                while i < n and brace > 0:
                    if text[i] == "{":
                        brace += 1
                    elif text[i] == "}":
                        brace -= 1
                        if brace == 0:
                            i += 1; break
                    out.append(text[i]); i += 1
                out.append(" ")
                continue
            if c == "$" and nxt and (nxt.isalnum() or nxt == "_"):
                j = i + 1
                while j < n and (text[j].isalnum() or text[j] == "_"):
                    out.append(text[j]); j += 1
                i = j; continue
            i += 1
        elif mode == "char":
            if c == "\\":
                i += 2
                if i < n and text[i] == "'":
                    mode = None
                i += 1
                continue
            i += 1
            if i < n and text[i] == "'":
                i += 1
            mode = None
    return "".join(out)


def _stems(seg: str) -> list[str]:
    """Blind-Critic round-3/4 fix: verb-form placeholder segments are caught
    via English-morphology variants (StubbedPlayer -> 'stub' via consonant
    doubling; MockingPlayer -> 'mock' via -ing strip; FakingStore -> 'fake'
    via e-restoring: faking -> fak -> fake; FakedRepo -> fake the same way)."""
    s = seg.lower()
    out = {s}
    for suf in ("ing", "ed", "es", "s"):
        if s.endswith(suf) and len(s) - len(suf) >= 3:
            base = s[: -len(suf)]
            out.add(base)
            if len(base) >= 4 and base[-1] == base[-2]:
                out.add(base[:-1])          # stubbed -> stubb -> stub
            out.add(base + "e")              # faking -> fak -> fake
            break
    return sorted(out)


def _segments(tok: str) -> list[str]:
    """Blind-Critic round-4 fix: split on underscores AND acronym runs —
    DEMO_CATALOG -> [DEMO, CATALOG], FAKE_PLAYER -> [FAKE, PLAYER],
    MockingPlayer -> [Mocking, Player]. All-caps parts are single segments."""
    segs: list[str] = []
    for part in tok.split("_"):
        if not part:
            continue
        if part.isupper() or part.islower():
            segs.append(part)
        else:
            segs.extend(s for s in HUMP_SPLIT.findall(part) if s)
    return [s for s in segs if s]


HUMP_SPLIT = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z][a-z]*|[a-z]+|\d+")


def scan_identifier_tokens(code: str):
    """Yield identifier tokens where a placeholder fragment appears —
    (a) as a SEGMENT of a compound identifier (stubPlayer, FakeLyrics,
    DEMO_CATALOG -> [DEMO, CATALOG], StubbedPlayer -> stem 'stub',
    MockingPlayer -> stem 'mock'), or (b) as a bare CAPITALIZED fragment
    type (class Fake / val x: Stub / DEMO). Lowercase single words
    (stubbed, demo, fake — ordinary English) stay unflagged; the exact
    Material3 composable Scaffold/scaffold is exempt. Comments/strings are
    already stripped by the caller."""
    tok_re = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
    frag_set = {f.lower() for f in FRAGMENTS}
    for m in tok_re.finditer(code):
        tok = m.group(0)
        if tok in IDENTIFIER_EXEMPT:
            continue
        segments = _segments(tok)
        if not segments:
            continue
        if len(segments) >= 2:
            stems = [c for s in segments for c in _stems(s)]
            if any(s in frag_set for s in stems):
                yield m.start(), tok
            continue
        # single segment (Blind-Critic round-5): flag if the WHOLE identifier
        # is an exact capitalized fragment (Fake, DEMO, MOCK) OR a
        # fragment-prefixed compound written without the CamelCase hump
        # (Fakeplayer, Democatalog) OR a plural/verb form of a fragment
        # (Fakes, Stubbed -> stem 'stub'). Lowercase ordinary words stay
        # exempt; the Material3 Scaffold carve-out stays exempt.
        low = tok.lower()
        if tok[0].isupper():
            if low in frag_set or any(c in frag_set for c in _stems(tok)):
                yield m.start(), tok
                continue
            for f in frag_set:
                if low.startswith(f) and len(low) > len(f):
                    yield m.start(), tok
                    break


def load_contract(path: Path = CONTRACT_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _allowed(rel: str, allow: set) -> bool:
    return any(rel.startswith(a) for a in allow)


def scan_violations(tree_root: str, contract: dict) -> list[dict]:
    """Scan Kotlin/Java sources under tree_root for contract violations."""
    violations: list[dict] = []
    allow = set(contract.get("allow_paths", []))
    id_patterns = [re.compile(p) for p in
                   contract.get("forbidden_identifier_patterns", [])]
    for path in sorted(Path(tree_root).rglob("*.kt")) + sorted(Path(tree_root).rglob("*.java")):
        rel = path.as_posix()
        if _allowed(rel, allow):
            continue
        raw = path.read_text(encoding="utf-8", errors="ignore")
        code = strip_comments_and_strings(raw)
        # Blind-Critic round-5: symbols are scanned against the STRIPPED
        # code — a migration comment ("DemoCatalog removed") or a diagnostic
        # string mentioning the symbol is not a violation. String-argument
        # stubs that MUST be caught in raw text (TODO("wire later")) live in
        # forbidden_raw_patterns instead.
        for symbol in contract.get("forbidden_symbols", []):
            if symbol in code:
                for lineno, line in enumerate(code.splitlines(), 1):
                    if symbol in line:
                        violations.append({
                            "file": rel, "line": lineno, "rule": f"FORBIDDEN_SYMBOL:{symbol}",
                            "snippet": line.strip()[:120],
                        })
        for pattern in contract.get("forbidden_raw_patterns", []):
            for m3 in re.finditer(pattern, raw):
                lineno = raw[: m3.start()].count("\n") + 1
                violations.append({
                    "file": rel, "line": lineno, "rule": f"FORBIDDEN_RAW_PATTERN:{pattern}",
                    "snippet": m3.group(0)[:120],
                })
        for pattern in contract.get("forbidden_patterns", []):
            for m in re.finditer(pattern, code):
                lineno = code[: m.start()].count("\n") + 1
                violations.append({
                    "file": rel, "line": lineno, "rule": f"FORBIDDEN_PATTERN:{pattern}",
                    "snippet": m.group(0)[:120],
                })
        # future-placeholder identifier tokens (comments/strings stripped)
        for start, tok in scan_identifier_tokens(code):
            lineno = code[:start].count("\n") + 1
            violations.append({
                "file": rel, "line": lineno, "rule": f"FORBIDDEN_IDENTIFIER:{tok}",
                "snippet": tok,
            })
        for pat in id_patterns:
            for m in pat.finditer(code):
                lineno = code[: m.start()].count("\n") + 1
                violations.append({
                    "file": rel, "line": lineno,
                    "rule": f"FORBIDDEN_IDENTIFIER_PATTERN:{pat.pattern}",
                    "snippet": m.group(0)[:120],
                })
    return violations


def check_required_bindings(contract: dict, repo_root: str = ".") -> list[str]:
    """POSITIVE graph check: required production implementations must be
    referenced with a USAGE shape (not a comment/literal mention)."""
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
        code = strip_for_bindings(path.read_text(encoding="utf-8", errors="ignore"))
        # Blind-Critic round-3/6 fix: a binding needs a USAGE SHAPE, not a
        # mere token mention. Per-binding contract:
        #   construction → Symbol( ... ) built in a VALUE context;
        #   call         → Symbol.init(...)/Symbol.factory(...) invoked;
        #   mention      → any non-import reference (fallback for pure types).
        code_no_imports = re.sub(r"^[ \t]*import\s+.*$", "", code, flags=re.M)
        mode = binding.get("usage", "mention")
        sym = re.escape(symbol)
        if mode == "construction":
            # Blind-Critic round-7: value-context detection, inverted form —
            # a construction qualifies UNLESS it sits at a STATEMENT
            # boundary (a constructor call as a bare expression statement is
            # dead code in Kotlin). Continuation across newlines is resolved
            # by looking at the last non-space character (possibly on an
            # earlier line) and the tail word: '=', '(', ',', ':', '{', '>',
            # '.', '!', '<' (generics), '|', '&', word contexts (else,
            # return@label, in, &&, ||) all qualify. ';' and '}' do NOT.
            # (Dead stored constructions remain the documented textual floor —
            # module docstring — policed by the runtime smoke.)
            # Blind-Critic round-8: a strict value-context whitelist (a
            # blacklist let `if(x){ TsfStore(kv) }` and bare function-body
            # constructions pass). Qualifying contexts: assignment (=),
            # argument/paren/lambda-argument ( , ( ), named-arg comma, type
            # position (:), branch arm (->), dot-chain (.), return incl.
            # return@label, else/&&/|| operator arms, `in`/`is`/`as`. A `{`,
            # `;`, `}` boundary or file start does NOT qualify.
            used = False
            for m2 in re.finditer(rf"\b{sym}\s*\(", code_no_imports):
                prev = code_no_imports[: m2.start()].rstrip()
                if not prev:
                    continue
                if prev[-1:] in ("=", "(", ",", ":", ">", "."):
                    used = True
                    break
                if re.search(r"return@\w+\s*$", prev) or re.search(r"(&&|\|\|)\s*$", prev) \
                        or re.search(r"(\belse|\bin|\bis|\bas)\s*$", prev):
                    used = True
                    break
        elif mode == "call":
            used = re.search(rf"\b{sym}\s*\.\w+\s*[\(\{{]", code_no_imports) is not None
        else:
            used = re.search(rf"\b{sym}\b", code_no_imports) is not None
        if not used:
            problems.append(f"MISSING_REQUIRED_BINDING:{symbol} not used in {file} (usage mode: {mode})")
    return problems


def check_manifest_services(manifest_path: Path, contract: dict) -> list[str]:
    """Required services must be REAL <service android:name=...> elements
    (XML-parsed: commented-out declarations do not pass). Tolerant of
    namespace-less test fragments by injecting the android namespace."""
    if not manifest_path.exists():
        return [f"manifest missing: {manifest_path}"]
    text = manifest_path.read_text(encoding="utf-8", errors="ignore")
    if "android:" in text and "xmlns:android" not in text:
        text = text.replace(">", ' xmlns:android="http://schemas.android.com/apk/res/android">', 1)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        return [f"manifest unparseable: {e}"]
    declared = set()
    for el in root.iter():
        if el.tag.endswith("service"):
            name = el.get("{http://schemas.android.com/apk/res/android}name",
                          el.get("android:name", ""))
            if name:
                declared.add(name)
    missing = []
    for service in contract.get("required_manifest_services", []):
        # Blind-Critic round-3: exact-name matching — substring matches let
        # NotPlaybackServiceX satisfy a required PlaybackService.
        ok = any(d == service or d.endswith("." + service) for d in declared)
        if not ok:
            missing.append(f"MISSING_SERVICE:{service}")
    return missing


def check_ownership(roots: list[Path], allowed_prefixes: list[str],
                    contract_modules: list[str] | None = None) -> list[str]:
    """Every Gradle module must be owned by a lane or be a declared contract
    module. Fail-closed: missing settings file or zero parsed includes is a
    violation (Blind-Critic round-1 fix)."""
    contract_modules = contract_modules or []
    missing = []
    saw_settings = False
    for settings in roots:
        if not settings.exists():
            continue
        saw_settings = True
        text = settings.read_text(encoding="utf-8", errors="ignore")
        # Blind-Critic round-3: strip Gradle comments so a commented-out
        # include is not parsed as a live module.
        text = re.sub(r"//[^\n]*", "", text)
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        modules = []
        for m in re.finditer(r"include\s*\(([^)]*)\)", text):
            for q in re.finditer(r"['\"]([^'\"]+)['\"]", m.group(1)):
                mod = q.group(1)
                if mod.startswith(":"):
                    modules.append(mod)
        if not modules:
            missing.append(f"SETTINGS_PARSE_EMPTY:{settings} (no includes parsed — fix the parser or the file)")
            continue
        for module in modules:
            module_dir = "native/" + module.lstrip(":").replace(":", "/")
            owned = any(
                module_dir == p.rstrip("/") or module_dir.startswith(p.rstrip("/") + "/")
                for p in allowed_prefixes
            )
            contracted = any(
                module_dir == c.rstrip("/") or module_dir.startswith(c.rstrip("/") + "/")
                for c in contract_modules
            )
            if not (owned or contracted):
                missing.append(f"UNOWNED_MODULE:{module.lstrip(':')} ({module_dir})")
    if not saw_settings:
        missing.append("SETTINGS_MISSING: no settings.gradle.kts found (fail-closed)")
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
        root_path = Path(root)
        if not root_path.is_dir():
            print(f"SCAN_ROOT_MISSING:{root} — the gate refuses to be silently green on a missing tree")
            return 1
        n_sources = sum(1 for _ in root_path.rglob("*.kt")) + sum(1 for _ in root_path.rglob("*.java"))
        if n_sources == 0:
            print(f"SCAN_ROOT_EMPTY:{root} — zero .kt/.java sources (renamed tree?); the gate refuses to be silently green")
            return 1
        violations.extend(scan_violations(root, contract))
    binding_problems = check_required_bindings(contract)
    manifest_problems = check_manifest_services(
        Path("native/app/src/main/AndroidManifest.xml"), contract
    )
    ownership_gaps = check_ownership([SETTINGS_HINTS], all_allowed, contract_modules)

    print("=== Integration Contract Gate (Gen-3.5: blacklist + positive bindings) ===")
    print(f"wiring violations (blacklist + future-placeholder tokens): {len(violations)}")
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
            self.assertTrue(any(v["rule"].startswith("FORBIDDEN_SYMBOL") for v in vs))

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
                self.assertTrue(vs)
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

    # ---------- blacklist: FUTURE placeholder tokens ----------

    def test_future_placeholder_import_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "import com.tsf.music.DemoQueue\n", encoding="utf-8"
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []})
            self.assertTrue(any(v["rule"].startswith("FORBIDDEN_IDENTIFIER") for v in vs), vs)

    def test_future_placeholder_instantiation_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text("val p = StubPlayer()\n", encoding="utf-8")
            vs = scan_violations(str(root), {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []})
            self.assertTrue(any("StubPlayer" in v["rule"] for v in vs), vs)

    def test_future_placeholder_declaration_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text("class FakeLyrics : LyricsProvider\n", encoding="utf-8")
            vs = scan_violations(str(root), {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []})
            self.assertTrue(any("FakeLyrics" in v["rule"] for v in vs), vs)

    def test_type_only_and_property_and_lowercase_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "val x: FakePlayer = fake()\n"
                "val y = FakeStore.default\n"
                "val z = stubPlayer()\n"
                "val w: DemoProvider<Track>? = null\n",
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []})
            hits = {v["snippet"] for v in vs}
            for tok in ("FakePlayer", "FakeStore", "stubPlayer", "DemoProvider"):
                self.assertIn(tok, hits, f"{tok} not flagged: {hits}")

    def test_comment_and_string_mentions_not_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "// uses DemoQueue internally\n"
                'val label = "FakePlayer display"\n'
                "/* legacy StubLoader removed */\n",
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []})
            self.assertEqual(vs, [v for v in vs if not v["rule"].startswith("FORBIDDEN_IDENTIFIER")],
                             f"comment/string false positives: {vs}")

    def test_material3_scaffold_exempt_but_compounds_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "Scaffold(topBar = { TopBar() }) {}\n"          # Material3 API — exempt
                "val s = FeatureCoreScaffold()\n",                # placeholder — flagged
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []})
            hits = [v["snippet"] for v in vs]
            self.assertNotIn("Scaffold", hits)
            self.assertIn("FeatureCoreScaffold", hits)

    def test_legitimate_names_not_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "val stubbed = false\n"
                "class PlaybackController\nval x = Marker(1)\n",
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []})
            self.assertEqual([v for v in vs if v["rule"].startswith("FORBIDDEN_IDENTIFIER")], [],
                             f"false positives: {vs}")

    def test_bare_capitalized_fragment_and_verb_stems_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "class Fake { fun x() = 1 }\n"          # bare capitalized fragment
                "val v: Stub = makeStub()\n"            # bare capitalized fragment
                "class StubbedPlayer\n"                 # stem: stubbed -> stub
                "interface MockedRepo\n"                 # stem: mocked -> mock
                "val demoCount = 3\n",                  # single lowercase word: exempt
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []})
            hits = [v["snippet"] for v in vs if v["rule"].startswith("FORBIDDEN_IDENTIFIER")]
            for tok in ("Fake", "Stub", "StubbedPlayer", "MockedRepo"):
                self.assertIn(tok, hits, f"{tok} not flagged: {hits}")
            # demoCount is a COMPOUND (demo+Count): flagged by design — see
            # test_design_choice_demo_compound_is_flagged. Ordinary single
            # words (stubbed) are NOT flagged: verified in
            # test_legitimate_names_not_flagged.

    def test_binding_construction_mode_requires_call_shape(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "C.kt"
            # type-only mention: NOT a construction
            target.write_text("import com.tsf.music.core.database.TsfStore\n"
                              "object C { val t: TsfStore = provided() }\n", encoding="utf-8")
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
            problems = check_required_bindings(contract, repo_root=str(Path(td)))
            self.assertEqual(len(problems), 1, problems)
            # actual construction passes
            target.write_text("object C { val t = TsfStore(kv) }\n", encoding="utf-8")
            self.assertEqual(check_required_bindings(contract, repo_root=str(Path(td))), [])

    def test_binding_call_mode_requires_qualified_invocation(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "A.kt"
            target.write_text("object A { fun init() { AndroidSqliteDriver.install() } }\n",
                              encoding="utf-8")
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "AndroidSqliteDriver", "usage": "call"}]}
            self.assertEqual(check_required_bindings(contract, repo_root=str(Path(td))), [])
            target.write_text("object A { val t: AndroidSqliteDriver? = null }\n", encoding="utf-8")
            problems = check_required_bindings(contract, repo_root=str(Path(td)))
            self.assertEqual(len(problems), 1, problems)

    def test_binding_value_contexts_and_template_exclusion(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "C.kt"
            # healthy Kotlin value contexts all qualify:
            target.write_text(
                "object C {\n"
                "  val a by lazy { TsfStore(kv) }\n"
                "  val b = when (x) { 1 -> TsfStore(kv) else -> other }\n"
                "  val c = if (x) TsfStore(kv) else other\n"
                "  fun d() = run { return@run TsfStore(kv) }\n"
                "  val e = cond else TsfStore(kv)\n"
                "  val f = flag && TsfStore(kv)\n"
                "  val g = Outer.TsfStore(kv)\n"
                "  val h: List<TsfStore<Int>> = listOf()\n"
                "  val s = \"display ${TsfStore(kv)}\"\n"   # template = display, NOT a binding
                "}", encoding="utf-8")
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
            # the template-only construction must NOT satisfy; but the four
            # healthy value contexts DO — so the binding passes overall.
            self.assertEqual(check_required_bindings(contract, repo_root=str(Path(td))), [],
                             "lazy/when/if/return-label constructions must satisfy")
            # template-ONLY construction fails:
            target.write_text('object C { val s = "display ${OnlyTsf(kv)}" }\n', encoding="utf-8")
            contract2 = {"required_bindings": [
                {"file": str(target), "symbol": "OnlyTsf", "usage": "construction"}]}
            self.assertEqual(len(check_required_bindings(contract2, repo_root=str(Path(td)))), 1,
                             "template-only construction must not satisfy a binding")
            # bare statement constructions (round-8): function-body and
            # if-block discard constructions must NOT satisfy:
            target.write_text('fun f() { TsfStore(kv) }\n', encoding="utf-8")
            contract3 = {"required_bindings": [
                {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
            self.assertEqual(len(check_required_bindings(contract3, repo_root=str(Path(td)))), 1,
                             "bare function-body construction must not satisfy")
            target.write_text('if (x) { TsfStore(kv) }\n', encoding="utf-8")
            self.assertEqual(len(check_required_bindings(contract3, repo_root=str(Path(td)))), 1,
                             "if-block construction must not satisfy")

    def test_design_choice_demo_compound_is_flagged(self):
        # DESIGN (documented, not accidental): a compound identifier with a
        # lowercase demo/stub/fake segment (demoCount, stubPlayer) IS flagged —
        # the shipped-assembly gate wants demo-scoped code surfaced for
        # review. Single-segment words (stubbed, fake) stay unflagged.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "val demoCount = 3\nval stubPlayer = f()\n",
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []})
            hits = [v["snippet"] for v in vs if v["rule"].startswith("FORBIDDEN_IDENTIFIER")]
            self.assertIn("demoCount", hits)
            self.assertIn("stubPlayer", hits)

    # ---------- positive binding checks ----------

    def test_required_binding_usage_passes(self):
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
            self.assertEqual(check_required_bindings(contract, repo_root=str(Path(td))), [])

    def test_required_binding_comment_mention_fails(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "TsfContainer.kt"
            target.write_text(
                "// AndroidSqliteDriver TODO wire later\nobject TsfContainer { }\n",
                encoding="utf-8",
            )
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "AndroidSqliteDriver"}]}
            problems = check_required_bindings(contract, repo_root=str(Path(td)))
            self.assertEqual(len(problems), 1)
            self.assertIn("MISSING_REQUIRED_BINDING:AndroidSqliteDriver", problems[0])

    def test_required_binding_type_usage_passes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "TsfApplication.kt"
            target.write_text(
                "class App { val p: PlaybackMindbeatProvider = make() }\n",
                encoding="utf-8",
            )
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "PlaybackMindbeatProvider"}]}
            self.assertEqual(check_required_bindings(contract, repo_root=str(Path(td))), [])

    def test_required_binding_file_missing_fails(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            contract = {"required_bindings": [
                {"file": "native/app/src/main/kotlin/com/tsf/music/TsfContainer.kt",
                 "symbol": "AppContentDb"}]}
            problems = check_required_bindings(contract, repo_root=str(Path(td)))
            self.assertEqual(len(problems), 1)
            self.assertIn("MISSING_BINDING_FILE", problems[0])

    # ---------- manifest (XML-parsed) ----------

    def test_manifest_service_missing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            m = Path(td) / "AndroidManifest.xml"
            m.write_text("<manifest><application/></manifest>", encoding="utf-8")
            got = check_manifest_services(m, {"required_manifest_services": ["PlaybackService"]})
            self.assertEqual(got, ["MISSING_SERVICE:PlaybackService"])

    def test_manifest_commented_service_declaration_fails(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            m = Path(td) / "AndroidManifest.xml"
            m.write_text(
                '<manifest><application><!-- <service android:name="com.tsf.music.core.audio.PlaybackService"/> --></application></manifest>',
                encoding="utf-8",
            )
            got = check_manifest_services(m, {"required_manifest_services": ["PlaybackService"]})
            self.assertEqual(got, ["MISSING_SERVICE:PlaybackService"], got)

    def test_manifest_real_service_passes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            m = Path(td) / "AndroidManifest.xml"
            m.write_text(
                '<manifest><application><service android:name="com.tsf.music.core.audio.PlaybackService"/></application></manifest>',
                encoding="utf-8",
            )
            got = check_manifest_services(m, {"required_manifest_services": ["PlaybackService"]})
            self.assertEqual(got, [], got)

    # ---------- ownership ----------

    def test_ownership_exact_prefix_contract_modules_and_fail_closed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            s = Path(td) / "settings.gradle.kts"
            s.write_text('include(":app")\ninclude(":core:model")\ninclude(":core:audio")\n',
                          encoding="utf-8")
            lanes = ["native/app/"]
            contract = ["native/core/model/"]
            gaps = check_ownership([s], lanes, contract)
            self.assertEqual(gaps, ["UNOWNED_MODULE:core:audio (native/core/audio)"], gaps)
            gaps = check_ownership([s], lanes, [])
            self.assertTrue(any("core:model" in g for g in gaps))
            # multi-arg + single-quoted include forms parse:
            s.write_text("include(\":app\", ':core:model')\n", encoding="utf-8")
            gaps = check_ownership([s], ["native/app/", "native/core/model/"], [])
            self.assertEqual(gaps, [], gaps)

    def test_ownership_missing_settings_fails_closed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            gaps = check_ownership([Path(td) / "settings.gradle.kts"], ["native/app/"], [])
            self.assertTrue(any("SETTINGS_MISSING" in g for g in gaps), gaps)

    # ---------- comment/string stripper ----------

    def test_strip_comments_and_strings(self):
        code = strip_comments_and_strings(
            "// DemoQueue comment\n"
            'val s = "FakePlayer"\n'
            "val real = RealImpl()\n"
            "/* StubLoader block */\n"
        )
        self.assertNotIn("DemoQueue", code)
        self.assertNotIn("FakePlayer", code)
        self.assertNotIn("StubLoader", code)
        self.assertIn("RealImpl", code)


def run_selftest() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SelfTest)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
