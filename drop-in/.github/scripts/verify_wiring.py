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
            "Placeholder",
            "demo", "stub", "fake", "scaffold", "mock", "dummy",
            "placeholder")
# Exemptions, each calibrated against the real tree (2026-12-21):
#   * "Scaffold"/"scaffold" — Material3's own composable.
#   * "Placeholder" joined the fragments in round-9 (PlaceholderPlayer /
#     PlayerPlaceholder were evading the scanner), WITH two calibrated
#     exemptions: the lowercase Compose TextField parameter `placeholder`
#     (single lowercase segments are never flagged by the scanner anyway)
#     and the real tree's *_INPUT_PLACEHOLDER hint-copy constants
#     (UI strings, not stub code) via INPUT_PLACEHOLDER_EXEMPT below.
IDENTIFIER_EXEMPT = {"Scaffold", "scaffold", "ScaffoldState"}  # round-14: Material3 own types
# Round-20 (P3): Material3's ScaffoldState + its remember helper — the natural
# variable forms (scaffoldState, rememberScaffoldState) were flagged as
# placeholder compounds while the type form was exempt.
IDENTIFIER_EXEMPT.add("rememberScaffoldState")
IDENTIFIER_EXEMPT.add("scaffoldState")
# Round-9 calibration against the REAL tree: the ai feature's hint-copy
# constants are `INPUT_PLACEHOLDER` (bare) and `*_INPUT_PLACEHOLDER`
# (prefixed) all-caps constants — UI strings, not stub code. All-caps
# constants ending in INPUT_PLACEHOLDER are exempt.
INPUT_PLACEHOLDER_EXEMPT = re.compile(r"[A-Z0-9_]*INPUT_PLACEHOLDER$")


def _lex_kotlin(text: str, drop_templates: bool) -> str:
    """Stack-based Kotlin lexer (Blind-Critic round-9 P2 fix): strips line
    comments, NESTED block comments (Kotlin nests them), string literals,
    RAW strings (triple-quoted, newlines preserved so line numbers never
    shift), and char literals — while RETAINING interpolated template code
    as bare code when drop_templates=False. With drop_templates=True (the
    binding stripper) template content is dropped entirely.

    Round-9 fix vs the round-4 single-pass lexer: a `}` inside a NESTED
    string within a template ("${m["}"]}") no longer desynchronizes the
    brace count — strings (and their own templates) inside template code
    are lexed recursively via the mode STACK, not a flat brace counter.
    Newlines are emitted in every mode so stripped-code line numbers match
    the source exactly (raw strings previously shifted them)."""
    out: list[str] = []
    i, n = 0, len(text)
    # stack frames: 'line' | ('block', depth) | 'str' | 'raw' | 'char'
    #              | ('templ', brace_depth)
    stack: list = []

    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        nxt2 = text[i + 2] if i + 2 < n else ""
        m = stack[-1] if stack else None
        if m is None:  # ---- top-level code
            if c == "/" and nxt == "/":
                stack.append("line"); i += 2; continue
            if c == "/" and nxt == "*":
                stack.append(("block", 1)); i += 2; continue
            if c == '"' and nxt == '"' and nxt2 == '"':
                stack.append("raw"); i += 3; continue
            if c == '"':
                stack.append("str"); i += 1; continue
            if c == "'":
                stack.append("char"); i += 1; continue
            out.append(c); i += 1
        elif m == "line":
            if c == "\n":
                out.append("\n"); stack.pop()
            i += 1
        elif isinstance(m, tuple) and m[0] == "block":
            if c == "/" and nxt == "*":
                stack[-1] = ("block", m[1] + 1); i += 2; continue
            if c == "*" and nxt == "/":
                d = m[1] - 1
                if d == 0:
                    stack.pop()
                else:
                    stack[-1] = ("block", d)
                i += 2; continue
            if c == "\n":
                out.append("\n")
            i += 1
        elif m == "raw":
            if c == '"' and nxt == '"' and nxt2 == '"':
                stack.pop(); i += 3; continue
            if c == "$" and nxt == "{":
                stack.append(("templ", 1))
                if not drop_templates:
                    out.append(" ")
                i += 2; continue
            if c == "$" and (nxt.isalnum() or nxt == "_"):
                j = i + 1
                while j < n and (text[j].isalnum() or text[j] == "_"):
                    if not drop_templates:
                        out.append(text[j])
                    j += 1
                # Round-16 (P3): separator after $var, matching ${...} —
                # "$demo/$count" previously scanned as ONE token 'democount'
                # (flagged) while the equivalent "${demo}${count}" did not.
                if not drop_templates:
                    out.append(" ")
                i = j; continue
            if c == "\n":  # round-9: raw strings keep their newlines
                out.append("\n")
            i += 1
        elif m == "str":
            if c == "\\":
                i += 2; continue
            if c == '"':
                stack.pop(); i += 1; continue
            if c == "$" and nxt == "{":
                stack.append(("templ", 1))
                if not drop_templates:
                    out.append(" ")
                i += 2; continue
            if c == "$" and (nxt.isalnum() or nxt == "_"):
                j = i + 1
                while j < n and (text[j].isalnum() or text[j] == "_"):
                    if not drop_templates:
                        out.append(text[j])
                    j += 1
                # Round-16 (P3): separator after $var, matching ${...} —
                # "$demo/$count" previously scanned as ONE token 'democount'
                # (flagged) while the equivalent "${demo}${count}" did not.
                if not drop_templates:
                    out.append(" ")
                i = j; continue
            i += 1
        elif m == "char":
            # round-10 (P3): full escape-sequence consumption — `\u0041`
            # previously popped the char state after two chars, leaving a
            # phantom open quote that swallowed the next character/newline
            # and shifted line numbers.
            if c == "\\":
                nxt = text[i + 1] if i + 1 < n else ""
                if nxt == "u":
                    i += 6  # \\uXXXX
                else:
                    i += 2
                if i < n and text[i] == "'":
                    i += 1
                stack.pop(); continue
            i += 1
            if i < n and text[i] == "'":
                i += 1
            stack.pop()
        else:  # ('templ', depth) — code inside ${ ... }
            if c == "{":
                stack[-1] = ("templ", m[1] + 1)
                if not drop_templates:
                    out.append(c)
                i += 1; continue
            if c == "}":
                d = m[1] - 1
                if d == 0:
                    stack.pop()
                    if not drop_templates:
                        out.append(" ")
                else:
                    stack[-1] = ("templ", d)
                    if not drop_templates:
                        out.append(c)
                i += 1; continue
            if c == "/" and nxt == "/":
                stack.append("line"); i += 2; continue
            if c == "/" and nxt == "*":
                stack.append(("block", 1)); i += 2; continue
            if c == '"' and nxt == '"' and nxt2 == '"':
                stack.append("raw"); i += 3; continue
            if c == '"':
                stack.append("str"); i += 1; continue
            if c == "'":
                stack.append("char"); i += 1; continue
            if c == "$" and nxt == "{":  # nested template inside template code
                stack.append(("templ", 1)); i += 2; continue
            if drop_templates:
                i += 1; continue
            out.append(c); i += 1
    return "".join(out)


def strip_for_bindings(text: str) -> str:
    """Blind-Critic round-6: the BINDING check must not be satisfied by code
    that only exists inside a string template ("${TsfStore(kv)}") — template
    interpolation is DISPLAY text construction, not container wiring. This
    variant drops template content entirely (identifiers are still scanned
    by the main stripper, which retains them). Round-9: implemented with the
    stack lexer, so nested strings inside templates no longer leak code
    into the binding scan."""
    return _lex_kotlin(text, drop_templates=True)


def strip_comments_and_strings(text: str) -> str:
    """Kotlin-aware lexical stripper (Blind-Critic round-4 fix): removes
    line comments, NESTED block comments (Kotlin nests them), string
    literals, RAW strings (triple-quoted), and char literals -- while
    RETAINING interpolated code inside string templates (the interpolation
    of a template IS code and must be scanned). Retained template
    expressions are re-emitted as bare code; literal text is dropped.
    Round-9: stack-lexer rewrite — nested-template `}` desync fixed,
    raw-string newlines preserved (line numbers exact)."""
    return _lex_kotlin(text, drop_templates=False)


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


# Round-11 (P2): ordinary English words that merely START with a fragment
# ("demonstrate" starts with "demo", "stubborn" with "stub") — exempted from
# the fragment-PREFIX test, together with their inflections via _stems.
ORDINARY_PREFIX_WORDS = {
    "demonstrate", "demonstration", "demonstrative", "demolish",
    "demolition", "demote", "demotion", "demography", "democrat",
    "stubborn", "stubbornness", "stubble", "stubbed",
    "mockery", "mockernut", "mockingbird",
    "scaffolding", "scaffold", "scaffolded",
    "dummying", "fakement",
    # Round-18 (P3): real-tree-plausible ordinary English carrying a
    # fragment interior/edge — flagged by the round-17 interior rule and
    # the round-11 prefix/suffix rules despite the docstring's claim.
    "demographic", "demographics", "demographer", "stubbornly",
}
ORDINARY_STEMS = {w for word in ORDINARY_PREFIX_WORDS for w in _stems(word)}


def scan_identifier_tokens(code: str):
    seen_offsets = set()   # Round-22 (P3): one violation per token — the
    # per-segment edge loop and the prefix loop could both yield the same
    # offset, inflating violation counts.
    """Yield identifier tokens where a placeholder fragment appears —
    (a) as a SEGMENT of a compound identifier (stubPlayer, FakeLyrics,
    DEMO_CATALOG -> [DEMO, CATALOG], StubbedPlayer -> stem 'stub',
    MockingPlayer -> stem 'mock'), or (b) as a bare CAPITALIZED fragment
    type (class Fake / val x: Stub / DEMO), or (c) — round-11 — a
    fragment-PREFIXED compound of ANY case shape (fakeplayer,
    fakeplayerInstance, myFakeplayer, demoplayer), with ordinary English
    words (demonstrate/stubborn/...) exempt. Lowercase single words that are
    not compounds stay unflagged; the exact Material3 composable
    Scaffold/scaffold is exempt. Comments/strings are already stripped."""
    tok_re = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
    frag_set = {f.lower() for f in FRAGMENTS}
    for m in tok_re.finditer(code):
        tok = m.group(0)
        if tok in IDENTIFIER_EXEMPT:
            continue
        # round-9: *_INPUT_PLACEHOLDER constants (UI hint-copy, real tree)
        if tok.isupper() and INPUT_PLACEHOLDER_EXEMPT.search(tok):
            continue
        segments = _segments(tok)
        if not segments:
            continue
        low = tok.lower()
        # ordinary-English exemption (round-11): applies ONLY to the
        # fragment-PREFIX tests below (stubborn/demonstrate...), never to
        # the exact-fragment checks (a bare `Stub` type stays flagged).
        tok_stems = set(_stems(low))
        if len(segments) >= 2:
            stems = [c for s in segments for c in _stems(s)]
            if any(s in frag_set for s in stems):
                if m.start() not in seen_offsets:
                    seen_offsets.add(m.start())
                    yield m.start(), tok
                continue
            # Round-21 (P2): per-segment edge/interior run-on tests —
            # `playerfakeInstance` / `getMyfakeplayerInstance` evaded the
            # exact-stem match while their CamelCase forms were flagged
            # (the exact run-on evasion rounds 11/17 claimed to close).
            for s in segments:
                slow = s.lower()
                if set(_stems(slow)) & ORDINARY_STEMS:
                    continue
                for f in frag_set:
                    if (slow.startswith(f) and len(slow) > len(f) + 2) \
                            or (slow.endswith(f) and len(slow) > len(f) + 2) \
                            or (len(slow) >= 2 * len(f) + 3 and f in slow):
                        if m.start() not in seen_offsets:
                            seen_offsets.add(m.start())
                            yield m.start(), tok
                        break
                else:
                    continue
                break
            # round-11 (P2): per-segment fragment-PREFIX test — a compound
            # segment like Fakeplayer/demoCount/fakeplayer starts with a
            # fragment and continues with a plausible compound remainder.
            # Ordinary English (stubborn/demonstrate) is exempt via stems.
            for seg in [s.lower() for s in segments]:
                if set(_stems(seg)) & ORDINARY_STEMS:
                    continue
                for f in frag_set:
                    if seg.startswith(f) and len(seg) > len(f) + 2:
                        if m.start() not in seen_offsets:
                            seen_offsets.add(m.start())
                            yield m.start(), tok
                        break
                else:
                    continue
                break
            continue
        # single segment (Blind-Critic round-5): flag if the WHOLE identifier
        # is an exact capitalized fragment (Fake, DEMO, MOCK) OR a
        # fragment-prefixed compound written without the CamelCase hump
        # (Fakeplayer, Democatalog, fakeplayer — round-11 extends the prefix
        # test to ALL case shapes) OR a plural/verb form of a fragment
        # (Fakes, Stubbed -> stem 'stub').
        if tok[0].isupper():
            if low in frag_set or any(c in frag_set for c in _stems(tok)):
                if m.start() not in seen_offsets:
                    seen_offsets.add(m.start())
                    yield m.start(), tok
                continue
        # round-11 (P2): lowercase-concat compounds — the prefix test now runs
        # for every case shape (fakeplayer, fakeplayerInstance, demoplayer),
        # with the ORDINARY_STEMS exemption for ordinary English words.
        # Round-12 (P2): leading underscores are stripped first (`_fakeplayer`)
        # and a fragment-SUFFIX test is added on the stripped token
        # (`playerfake`, `playerdemo`) — any fragment EDGE on a compound
        # identifier is placeholder-shaped.
        bare = low.lstrip("_")
        if set(_stems(bare)) & ORDINARY_STEMS:
            continue
        for f in frag_set:
            if bare.startswith(f) and len(bare) > len(f) + 2:
                if m.start() not in seen_offsets:
                    seen_offsets.add(m.start())
                    yield m.start(), tok
                break
            if bare.endswith(f) and len(bare) > len(f) + 2:
                if m.start() not in seen_offsets:
                    seen_offsets.add(m.start())
                    yield m.start(), tok
                break
            # Round-17 (P3): INTERIOR fragment on a run-on single-segment
            # compound (myfakeplayer, playerfakeinstance, getdemoplayer) —
            # the edge tests alone missed these while the CamelCase forms
            # flagged. Long-compound guard (>= len(f)+5 chars around the
            # fragment) keeps ordinary English words (fakery, demographic)
            # outside the trip range; ordinary-stem exemption above still
            # applies first.
            if len(bare) >= len(f) + 5 and f in bare:
                if m.start() not in seen_offsets:
                    seen_offsets.add(m.start())
                    yield m.start(), tok
                break


def load_contract(path: Path = CONTRACT_PATH) -> dict:
    contract = json.loads(path.read_text(encoding="utf-8"))
    # Blind-Critic round-11 (P2): a hollowed contract (bad edit/merge
    # truncation -> {} or missing sections) passed the gate GREEN with
    # both directions of the gate switched off — inconsistent with the
    # fail-closed posture everywhere else. Required top-level keys must
    # be present and non-empty.
    if not isinstance(contract, dict):
        raise ValueError("wiring contract is not a JSON object")
    required_nonempty = ("forbidden_symbols", "required_bindings",
                         "required_manifest_services", "scan_roots")
    hollow = [k for k in required_nonempty if not contract.get(k)]
    if hollow:
        raise ValueError(
            f"wiring contract is hollow — missing/empty: {hollow} "
            f"(a truncated contract must never gate green)")
    # Round-12 (P3): allow_paths must be a LIST of non-empty strings — an
    # empty-string entry (or a string value split into characters) matched
    # EVERY path via startswith(""), silently disabling the negative scan.
    ap = contract.get("allow_paths", [])
    if not isinstance(ap, list) or any((not isinstance(x, str)) or (not x.strip()) for x in ap):
        raise ValueError(
            "wiring contract allow_paths must be a list of non-empty strings "
            "(an empty/short entry would allow-list the whole tree)")
    # Round-13 (P3): directory entries must end with "/" — a truncated
    # entry ("native/feature/core/src/test") also allow-listed a sibling
    # testdata/ tree via raw startswith. Component-boundary matching only.
    # Round-14/15 (P3): directory entries need at least TWO components and
    # a trailing slash — "native" (round-14) and "native/" (round-15) both
    # raw-prefix allow-list an entire tree; single files stay allowed.
    # Round-16 (P2): a legitimate SINGLE-FILE exception (a .kt/.java path)
    # previously RAISED ValueError — "contains '/' and doesn't end in '/'"
    # treated it as a malformed directory entry and crashed the gate.
    # File entries are now valid: exact-match single-file exceptions.
    dirlike = [x for x in ap if x.endswith("/")]
    too_short = [x for x in dirlike if len([c for c in x.rstrip("/").split("/") if c]) < 2]
    filelike = [x for x in ap if "/" in x and not x.endswith("/")]
    bad_files = [x for x in filelike if not (x.endswith(".kt") or x.endswith(".java"))]
    problems = too_short + bad_files
    if problems:
        raise ValueError(
            f"allow_paths entries invalid: {problems} — directory entries need "
            f">=2 path components and a trailing '/'; single-file exceptions "
            f"must end in .kt/.java (exact-match, honored by _allowed)")
    return contract


def _allowed(rel: str, allow: set) -> bool:
    # Round-13 (P3): component-boundary matching — a directory entry
    # "a/b/" must not allow-list "a/btestdata/x" via raw startswith.
    # Round-16 (P2): single-FILE entries (ending .kt/.java) are honored as
    # EXACT matches (one preview-fixture file, not its whole directory).
    for a in allow:
        if a.endswith("/") and rel.startswith(a):
            return True
        if not a.endswith("/") and rel == a:
            return True
    return False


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
        # Blind-Critic round-10 (P2): fail-closed usage validation — a typo'd
        # mode ("constrution") previously fell through to the weakest
        # mention check and could satisfy a binding it was never meant to.
        if mode not in ("construction", "call", "mention"):
            problems.append(
                f"CONTRACT_MALFORMED_USAGE:{symbol or '<empty>'}/usage={mode!r} "
                f"(allowed: construction | call | mention)")
            continue
        sym = re.escape(symbol)
        if mode == "construction":
            # Blind-Critic round-9 (P1): token-adjacency classifier replaces
            # the character-adjacency heuristic. The old form failed BOTH
            # ways: `return TsfStore(kv)` / `by lazy { TsfStore(kv) }` /
            # `val c = if (x) TsfStore(kv) else ...` / `TsfStore<Int>(kv)`
            # were FALSE NEGATIVES (immediate-prev-char must be in `= ( , : > .`
            # and the regex required `Symbol(`), while `x.TsfStore(kv)` and
            # `1 -> TsfStore(kv)` passed via `.`/`>` as FALSE POSITIVES.
            # Classifier now: a construction qualifies iff the Symbol token
            # is followed by optional balanced `<...>` generics and `(`, and
            # the previous SIGNIFICANT TOKEN is a value-context token.
            # Value contexts: assignment `=`, return (incl. return@label),
            # else/&&/|| operator arms, argument commas, paren/bracket/brace
            # expression openings, named-arg colon, when-arm `->`, `by`,
            # `in`/`is`/`as`, infix `to`/`until`/`downTo`/`step`, elvis `?:`.
            # REJECTED: `.` (member call — `x.TsfStore(kv)` is a METHOD CALL,
            # not a construction), `;`/`}` (bare discarded statement), and
            # any unknown identifier (residual floor: user-defined infix
            # operators — documented, policed by the runtime smoke).
            used = _construction_in_value_context(code_no_imports, symbol)
        elif mode == "call":
            # round-9: `::` callable references (`AndroidSqliteDriver::install`)
            # count as call-mode usage.
            # Round-13 (P2): member calls (`x.Sym.init()`) and `fun`
            # declarations (`fun Sym.init() {}`) no longer satisfy a call
            # binding — lookbehind guards the symbol against a preceding
            # dot/word, and `fun`-declaration candidates are excluded.
            used = False
            # Round-20 (P3): qualified invocations — `com.tsf.music.Sym.install()`
            # and safe calls `Sym?.install()` — previously rejected by the
            # dot/word lookbehind; a dot preceded by a lowercase dotted
            # PACKAGE CHAIN is a qualified name, not a member call.
            for m3 in re.finditer(rf"\b{sym}\s*\??\s*\.\w+\s*[\(\{{]", code_no_imports):
                prefix = code_no_imports[max(0, m3.start() - 200): m3.start()].rstrip()
                if not prefix:
                    continue
                # Round-21 (P2): declarations are detected by scanning to the
                # STATEMENT BOUNDARY (the last ;/{/}) — `fun <T> Sym.install()
                # {}` with a type parameter previously satisfied the call
                # binding (the 12-char fun window missed it).
                stmt = re.sub(r"^[^;{}]*$", "", prefix[-60:]) if re.search(r"[;{}]", prefix) else ""
                boundary = max(prefix.rfind(";"), prefix.rfind("{"), prefix.rfind("}"))
                since = prefix[boundary + 1:] if boundary >= 0 else prefix
                # Round-22 (P1): expression-body functions (`fun i() =
                # Sym.install()`) have an '=' between the fun and the symbol —
                # a DECLARATION (`fun <T> Sym.install() {}`) never does.
                if re.search(r"\bfun\b", since) and not re.search(r"=", since):
                    continue   # declaration, not an invocation
                # Round-15 (P2): the PREVIOUS SIGNIFICANT CHARACTER decides —
                # a dot (member call, even across lines/stripped comments)
                # or a word char rejects.
                # Round-21 (P2): a dotted chain qualifies only with >= 3
                # lowercase segments (com.tsf.music.) — the round-20 two-
                # segment rule let `a.b.Sym.install()` member calls pass.
                if prefix[-1] == "." and re.search(r"[a-z]\w*\.[a-z]\w*\.[a-z]\w*(?:\.[a-z]\w*)*\.$", prefix):
                    used = True   # qualified package chain (com.tsf.music.Sym.install())
                    break
                if prefix[-1] == "." or prefix[-1].isalnum() or prefix[-1] == "_":
                    continue  # member call / declaration, not an invocation
                used = True
                break
            if not used:
                used = re.search(rf"(?<![.\w])\b{sym}\s*::\w+", code_no_imports) is not None
        else:
            used = re.search(rf"\b{sym}\b", code_no_imports) is not None
        if not used:
            problems.append(f"MISSING_REQUIRED_BINDING:{symbol} not used in {file} (usage mode: {mode})")
    return problems


# Round-9 (P1-2) value-context token set for the construction classifier.
# NOTE: `{` is NOT blindly accepted — `by lazy { X() }` is a value context
# but `fun f() { X() }` / `if (x) { X() }` are statement contexts. A `{`
# prev-token is accepted only when the lambda-introducer lookback (round-10
# P2: identifier + optional (...) args + value-context token before it)
# puts the lambda itself in a value position. `:` is NOT blanket-accepted
# (round-10 P2: supertype `class C : Base()` over-accepts) — type positions
# are covered by call/mention usage modes instead.
# Round-18 (P2): "&&", "||", "?:", "(", "[" are NO LONGER blanket value
# contexts — a discarded statement `fun f() { flag && X() }`, `x ?: X()`
# or `(X())` previously satisfied a binding. Binary-operator operands
# resolve through the chain HEAD (see _block_value_context); a "(" prev is
# an ARGUMENT position when preceded by a call identifier, else the grouping
# paren's own context decides.
_VALUE_CONTEXT_PREV = {
    "=", "+=", "-=", "*=", "/=", "%=",
    "return", "else", "->", ",",
    "by", "in", "is", "as", "to", "until", "downTo", "step",
    "return@",
}
# Round-16 (P2): scope functions whose plain-dot receiver chains are value
# contexts (`foo.let { X() }`); anything else after `.` is a member CALL.
_SCOPE_INTRODUCERS = {"let", "run", "apply", "also", "with",
                     "takeIf", "takeUnless"}
# Round-11 (P1): multi-character operators are single tokens — the old
# tokenizer split `==` into two `=` tokens so the SECOND `=` became the
# prev-token and `x == TsfStore(kv)` satisfied a construction binding.
# Compound ASSIGNMENTS (+= -= *= /= %=) are value contexts; COMPARISONS
# (== != >= <=) and ranges (..) are NOT.
# Round-20 (P2): '===' is a token — without it 'x === X()' tokenized as
# '==' + '=' and the trailing '=' satisfied a construction binding on a
# discarded identity comparison.
_TOKEN_RE = re.compile(
    r"===|==|!=|>=|<=|\+=|-=|\*=|/=|%=|\.\."
    r"|&&|\|\||\?:|->|::|return@\w+"
    r"|[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|[^\s]"
)


def _construction_in_value_context(code: str, symbol: str) -> bool:
    """True iff `symbol` is constructed (optionally generic `Sym<T>(...)`)
    in a VALUE context: the token immediately before the construction is a
    value-context token (assignment/return/argument/branch arm), NOT `.`
    (member call), `;`/`}` (discarded statement) or file start.
    Round-12 (P2): block contexts resolve RECURSIVELY — `val f = run {
    run { X() } }`, `foo?.let { X() }`, `if (c) run { X() } else y` are
    legitimate value contexts (previously false-negatived)."""
    tokens = [m.group(0) for m in _TOKEN_RE.finditer(code)]
    n = len(tokens)
    for idx, tok in enumerate(tokens):
        if tok != symbol:
            continue
        # Optional balanced generics: Sym<T>( ... )
        j = idx + 1
        if j < n and tokens[j] == "<":
            angle = 1
            j += 1
            while j < n and angle > 0:
                t = tokens[j]
                if t == "<":
                    angle += 1
                elif t == ">":
                    angle -= 1
                elif t in (";", "(") and angle > 0:
                    break  # not a generic clause after all
                j += 1
            if angle != 0 or j >= n or tokens[j] != "(":
                continue  # unbalanced generics or no call — not a construction
        elif j >= n or tokens[j] != "(":
            continue  # bare identifier, not constructed
        if _block_value_context(tokens, idx) == 1:
            return True
    return False


def _chain_value_context(tokens: list, idx: int) -> int:
    """Round-12 (P2): walk a receiver chain backward (`foo?.let`,
    `a.b.c()`, `arr[i]`) to its HEAD and resolve the head's context.
    Round-19 (P1): '.' is skipped directly, so introducer positions after
    ANY receiver tail (identifier, `)`, `]`) resolve through the head —
    `val x = foo().let { X() }`, `val x = arr[0].let { X() }`,
    `val x = foo.bar { X() }`."""
    k = idx
    while k > 0:
        t = tokens[k - 1]
        if t == ".":
            k -= 1
            continue
        if t.isidentifier():
            k -= 1
            while k > 0 and tokens[k - 1] in (".", "?"):
                k -= 2
            continue
        if t == ")":
            depth = 1
            k -= 1
            while k > 0 and depth > 0:
                k -= 1
                if tokens[k] == ")":
                    depth += 1
                elif tokens[k] == "(":
                    depth -= 1
            continue
        if t == "]":
            depth = 1
            k -= 1
            while k > 0 and depth > 0:
                k -= 1
                if tokens[k] == "]":
                    depth += 1
                elif tokens[k] == "[":
                    depth -= 1
            continue
        break
    return _block_value_context(tokens, k)


def _enclosing_block_context(tokens: list, idx: int) -> int:
    """Round-15 (P1): the context of the innermost `{`-block enclosing
    position idx — return@label statements inherit their lambda's context."""
    depth = 0
    j = idx
    while j >= 0:
        t = tokens[j]
        if t == "}":
            depth += 1
        elif t == "{":
            if depth == 0:
                return _block_value_context(tokens, j + 1)
            depth -= 1
        j -= 1
    return 0


def _controlling_kw_context(tokens: list, idx: int, keywords: tuple) -> int:
    """Round-13 (P1): scan backward from the arm keyword's position for its
    CONTROLLING if/when/else and evaluate the controller's own context —
    else/when-arm expressions inherit it.
    Round-16 (P1): the NEAREST-keyword scan matched keywords NESTED inside
    a preceding arm's expression — `if(a) (if(b) x) else X()` resolved
    the WRONG controller (the inner if) and passed a discarded statement,
    while the legitimate `val c = if(a) (if(b) x else y) else X()` failed.
    The scan now SKIPS balanced ()/[]/{} groups, so only a depth-0 keyword
    can be the controller; a keyword at group depth resolves conservatively
    (0) via the arm recursion, never a false accept."""
    j = idx - 1
    balance = 0
    while j >= 0:
        t = tokens[j]
        if balance > 0:
            if t in "([{":
                balance -= 1
            elif t in ")]}":
                balance += 1   # nested closers count — else the matching opener over-closes
            j -= 1
            continue
        if t in ")]}":
            balance += 1
            j -= 1
            continue
        if t in keywords:
            return _block_value_context(tokens, j)
        j -= 1
    return 0


def _block_value_context(tokens: list, idx: int) -> int:
    """Recursive block-context resolution: 1 iff the token at `idx` sits in
    a VALUE context, 0 otherwise, propagating outward through `{`-blocks
    whose lambda/branch context is itself a value. Comparison operators and
    member calls REJECT; unknown contexts return 0 (conservative — the
    runtime smoke is the compensating control)."""
    if idx <= 0:
        return 0
    prev = tokens[idx - 1]
    if prev in ("else", "->"):
        # Round-13 (P1) + round-16 (P1): an else-arm / when-arm inherits the
        # CONTROLLING if/when's context — a statement-position `if (x) a else X()`
        # previously passed (the local `else` token was blindly accepted,
        # letting a build-and-drop construction satisfy a binding).
        # Round-16: the keyword tuple drops "else" — a depth-0 `else` behind
        # an arm is the PREVIOUS ARM'S INTRODUCER, never the controller; the
        # balance-skipping scan resolves the true if/when header.
        return _controlling_kw_context(tokens, idx - 1, ("if", "when"))
    if prev.startswith("return@"):
        # Round-15 (P1): `return@label X()` inherits the enclosing LAMBDA's
        # context — `fun f() { run { return@run X() } }` previously passed
        # (the return@ token was accepted unconditionally). Find the
        # enclosing block opener and evaluate ITS context.
        return _enclosing_block_context(tokens, idx - 1)
    if prev == ";":
        # Round-17 (P2): a construction AFTER a prior statement inside a
        # value block — `by lazy { init(); X() }` — inherits the ENCLOSING
        # block's context; it was blanket-rejected. A statement in a
        # fun/if BLOCK resolves 0 through the same recursion.
        return _enclosing_block_context(tokens, idx - 1)
    if prev == "}":
        # Round-17 (P2): a `}`-ended prior block — the try-block of a
        # try/catch expression reached via the catch recursion
        # (`val b = try { x } catch (e) { X() }`). Resolve the matching
        # opener (walk from BEHIND the closing brace — the first `{` at
        # depth 0 walking backward IS this block's opener), then the
        # INTRODUCER: try/catch/finally constructs take the token before
        # the construct (the try-expression's own context); a lambda/brace
        # introducer takes case-A style.
        depth = 0
        k = idx - 2
        while k >= 0:
            t = tokens[k]
            if t == "}":
                depth += 1
            elif t == "{":
                if depth == 0:
                    break
                depth -= 1
            k -= 1
        if k < 0:
            return 0
        intro = tokens[k - 1] if k >= 1 else ""
        if intro in ("try", "catch", "finally", "if", "when"):
            return _block_value_context(tokens, k - 1)
        if intro and (intro.isidentifier() or intro in _VALUE_CONTEXT_PREV):
            return _block_value_context(tokens, k - 1)
        return _enclosing_block_context(tokens, k + 1)
    if prev in ("&&", "||", "?:", "+", "-", "*", "/", "%"):
        # Round-18 (P2): binary-operator operand — resolve through the chain
        # HEAD: `val x = flag && X()` passes (head flag's context is `=`),
        # the discarded `fun f() { flag && X() }` rejects (fun block).
        j = idx - 2
        while j >= 0 and tokens[j] in ("&&", "||", "?:", "+", "-", "*", "/", "%"):
            j -= 2
        return _block_value_context(tokens, j)
    if prev in ("(", "["):
        # Round-18 (P2): "(" is an ARGUMENT position when the paren is a
        # call's arg list (`foo(X())`); a grouping paren `(X())` resolves
        # its own context.
        # Round-22 (P1): KEYWORD-headed parens (if/when/while/for/catch)
        # are CONDITIONS, not call arg lists — a discarded
        # `if (flag && X()) {}` re-admitted what round-18 rejected. The
        # keyword's own (controlling) context decides; `[` resolves its
        # own context instead of blanket-accepting identifier heads.
        pp = tokens[idx - 2] if idx >= 2 else ""
        if pp in ("if", "when", "while", "for", "catch"):
            return _block_value_context(tokens, idx - 2)
        if prev == "[":
            return _block_value_context(tokens, idx - 1)
        if pp.isidentifier():
            return 1
        return _block_value_context(tokens, idx - 1)
    if prev in _VALUE_CONTEXT_PREV:
        return 1
    if prev.startswith("return@"):
        return 1
    # `?.` safe-call introducer (round-12): `foo?.let { X() }` — resolve
    # through the chain HEAD (identifier, dotted/safe-call suffixes, and
    # call/index results walked backward).
    # Round-20 (P3): a fully-qualified package chain before the symbol
    # (`com.tsf.music.TsfStore(kv)`) is a QUALIFIED CONSTRUCTION — the
    # chain head (all-lowercase dotted segments) resolves like an
    # identifier; a single uppercase receiver stays a member call.
    if prev == ".":
        j = idx - 2
        segs = 0
        while j >= 1 and tokens[j].isidentifier() and tokens[j].islower() and tokens[j - 1] == ".":
            j -= 2
            segs += 1
        if segs >= 1 and j >= 0 and tokens[j].isidentifier() and tokens[j].islower():
            return _block_value_context(tokens, j)
    if prev == "." and idx >= 3 and tokens[idx - 2] == "?":
        return _chain_value_context(tokens, idx - 2)
    # Round-16 (P2): plain `.` receiver scope calls — `val c = foo.let { X() }`
    # / `foo.run { ... }` — resolve through the chain head like the `?.let`
    # form. Only SCOPE-INTRODUCER identifiers at this position walk the
    # chain: the direct `x.TsfStore(kv)` member call (prev == ".", symbol
    # NOT an introducer) still REJECTS below/at the fallthrough.
    if prev == "." and idx >= 2 and tokens[idx] in _SCOPE_INTRODUCERS \
            and tokens[idx - 2].isidentifier():
        return _chain_value_context(tokens, idx - 1)
    # comparisons / ranges REJECT (round-11): `x == X()` is not a binding.
    if prev in ("==", "===", "!=", ">=", "<=", ".."):
        return 0
    if prev == "{":
        k = idx - 2
        if k < 0:
            return 0
        tok_k = tokens[k]
        if tok_k.isidentifier():
            # case A — lambda introducer / block keyword (`by lazy {`,
            # `= run {`, bare `else {`): value iff ITS position is one.
            # Round-19 (P1): an introducer PRECEDED BY '.' (`foo().let {…}`,
            # `arr[0].let {…}`, `foo.bar {…}`) resolves through the RECEIVER
            # chain head — the plain-dot branch only knew identifier tails
            # and a scope-function whitelist, false-failing common wiring.
            if k >= 1 and tokens[k - 1] == ".":
                return _chain_value_context(tokens, k)
            return _block_value_context(tokens, k)
        if tok_k == ")":
            # case B — `{` after a call's `)`: resolve the introducer-with-
            # args (lazy(NONE){}, synchronized(l){}, `if (c) run { ... }`
            # trailing lambda) and recurse through the introducer position.
            depth = 0
            j = k
            while j >= 0:
                t = tokens[j]
                if t == ")":
                    depth += 1
                elif t == "(":
                    depth -= 1
                    if depth == 0:
                        break
                j -= 1
            if j >= 1 and tokens[j - 1].isidentifier():
                return _block_value_context(tokens, j - 1)
            return 0
        if tok_k == "->":
            # Round-15 (P1): a BRACED when-arm `when(x){ 1 -> { X() } }` —
            # the block inherits the controlling when/if's context.
            # Round-16: no "else" in the tuple (previous-arm introducers
            # are not controllers; balance-skipping finds the header).
            return _controlling_kw_context(tokens, k, ("when", "if"))
        # case C — `{` directly preceded by a value token (lambda literal).
        return 1 if tok_k in _VALUE_CONTEXT_PREV or tok_k.startswith("return@") else 0
    if prev == ")":
        # then-arm: `if (x) X()` — accept ONLY when the matching `(` is
        # preceded by `if` (a plain call's `)` then a construction is a
        # discarded statement).
        depth = 0
        k = idx - 1
        while k >= 0:
            t = tokens[k]
            if t == ")":
                depth += 1
            elif t == "(":
                depth -= 1
                if depth == 0:
                    break
            k -= 1
        if k >= 1 and tokens[k - 1] == "if":
            # round-13 (P1): the then-arm inherits the CONTROLLING if's
            # context — previously accepted blindly.
            return _block_value_context(tokens, k - 1)
        return 0
    return 0
def check_manifest_services(manifest_path: Path, contract: dict) -> list[str]:
    """Required services must be REAL enabled <service> elements declared
    INSIDE <application> (XML-parsed: commented-out declarations do not pass;
    non-Android `*service`-suffixed tags do not count; a declared-but-disabled
    service cannot satisfy a required binding). Tolerant of namespace-less
    test fragments by injecting the android namespace."""
    if not manifest_path.exists():
        return [f"manifest missing: {manifest_path}"]
    text = manifest_path.read_text(encoding="utf-8", errors="ignore")
    if "android:" in text and "xmlns:android" not in text:
        # Round-11 (P3): inject into the first <manifest ...> START TAG —
        # the old after-first-'>' insert corrupted fragments whose prolog
        # (<?xml ...?> or a comment) contained '>'.
        import re as _re
        text = _re.sub(r"<manifest\b",
                       '<manifest xmlns:android="http://schemas.android.com/apk/res/android"',
                       text, count=1)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        return [f"manifest unparseable: {e}"]

    def _local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    # Round-12 (P2): the manifest package attr is absent on modern AGP
    # builds — the CONTRACT's manifest_namespace is the app's own namespace
    # for relative-name resolution (same-named services in other packages
    # still rejected).
    # Round-19 (P2): a manifest package attr that DIFFERS from the contract's
    # manifest_namespace is namespace drift — relative declarations then
    # resolve under the manifest's (attacker-chosen) package and satisfied
    # the requirement from the wrong namespace. Fail closed.
    manifest_pkg = (root.get("package") or "").strip()
    contract_ns = (contract.get("manifest_namespace") or "").strip()
    if manifest_pkg and contract_ns and manifest_pkg != contract_ns:
        return [f"MANIFEST_NAMESPACE_DRIFT: manifest package={manifest_pkg!r} != "
                f"contract manifest_namespace={contract_ns!r} — relative service names "
                "would resolve under the wrong namespace; fix the manifest or the contract"]
    namespace = (manifest_pkg or contract_ns)

    declared = set()
    # Round-14 (P3): only the manifest's OWN <application> (a DIRECT child of
    # root) registers services — a nested fake <application> under another
    # element previously counted.
    for el in list(root):
        if _local(el.tag) != "application":
            continue
        for child in el:
            if _local(child.tag) != "service":
                continue
            name = child.get("{http://schemas.android.com/apk/res/android}name",
                             child.get("android:name", ""))
            enabled = child.get("{http://schemas.android.com/apk/res/android}enabled",
                               child.get("android:enabled", ""))
            if name and enabled != "false":
                # Round-15 (P1): a RELATIVE subpackage declaration
                # (.core.audio.PlaybackService) resolves against the
                # namespace — the valid Android form previously
                # false-failed the gate.
                if name.startswith(".") and namespace:
                    declared.add(namespace + name)
                declared.add(name)
    missing = []

    for service in contract.get("required_manifest_services", []):
        # Blind-Critic round-3: exact-name matching — substring matches let
        # NotPlaybackServiceX satisfy a required PlaybackService.
        # Round-12 (P2): same-named services from OTHER packages
        # (com.other.PlaybackService) no longer satisfy the app's own
        # service — a relative name resolves against the manifest package,
        # an absolute name must match exactly.
        # acceptable forms: the fully-qualified contract name, the relative
        # shorthand `.S` (same-manifest resolution), and the resolved
        # `package.S`. A same-named service in ANY OTHER package
        # (com.other.PlaybackService) matches NONE of these; the app's OWN
        # sub-namespaces (package + .*) are acceptable (round-12).
        # Round-13 (P1): EXACT final-component match — the round-12
        # startswith-namespace rule let com.tsf.music.SomeOtherService (or
        # PlaybackServiceX) satisfy the required PlaybackService. A declared
        # service counts ONLY as: the exact FQN, the relative shorthand, the
        # namespace-resolved name, or a same-namespace SUBPACKAGE declaration
        # whose LAST component equals the required service exactly.
        def _ok(d: str) -> bool:
            # Round-22 (P2): a BARE declaration (`android:name="PlaybackService"`)
            # resolves to the DEFAULT package, not the app's service —
            # acceptable only when the contract service is itself bare.
            if d == service:
                return "." not in service
            if d == "." + service:
                return True
            if "." in service:
                return d == service
            if namespace:
                if d == namespace + "." + service:
                    return True
                if d.startswith(namespace + ".") and d.rsplit(".", 1)[-1] == service:
                    return True
            return False
        ok = any(_ok(d) for d in declared)
        if not ok:
            missing.append(f"MISSING_SERVICE:{service} (namespace={namespace!r}; declared {sorted(declared)})")
    return missing


def _strip_gradle_comments(text: str) -> str:
    """Round-12 (P3): string-aware Gradle comment stripper — quoted string
    content is PRESERVED (include args live in strings; a `//` inside a
    string must not truncate the line), comments die, newlines survive."""
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_str:
            if c == "\\" and nxt:
                out.append(c + nxt)
                i += 2
                continue
            if c == '"':
                in_str = False
            out.append(c)
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == "/" and nxt == "*":
            i += 2
            while i < n - 1 and not (text[i] == "*" and text[i + 1] == "/"):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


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
        # Round-12 (P3): the regex strip is not string-aware — a string
        # literal containing `//` truncated the rest of its line and HID
        # unowned includes on the same line. The settings-specific stripper
        # tracks string state (strings are KEPT — include args live in them)
        # while comments die.
        text = _strip_gradle_comments(text)
        # Blind-Critic round-9 (P2): DYNAMIC module structure is FAIL-CLOSED.
        # `listOf(":core:evil").forEach { include(it) }`, `include(m)`,
        # `includeBuild(...)` and `project(":x").projectDir = file(...)` all
        # return ZERO parsed literal includes for the modules they create, so
        # the literal-only parser would pass unowned/effective modules it
        # never saw. Any dynamic form is a violation demanding manual audit.
        for m in re.finditer(r"include\s*\(([^)]*)\)", text):
            args = m.group(1)
            # keep only quoted literals; anything else in the arg list is dynamic.
            # Round-16 (P1): quoted spans CONTAINING '$' are NOT literals —
            # include("$m") / include("${root}:x") are interpolated paths that
            # the old sub-regex stripped wholesale, so they produced neither a
            # module NOR a DYNAMIC_INCLUDE flag (zero gaps for unowned modules).
            leftovers = re.sub(r"['\"][^'\"$]*['\"]\s*,?\s*", "", args).strip().rstrip(",")
            if leftovers:
                missing.append(
                    f"DYNAMIC_INCLUDE:{settings} — non-literal include args "
                    f"({leftovers.strip()[:60]}); module structure must be static "
                    f"for the ownership gate to be sound")
        if re.search(r"\bincludeBuild\s*\(", text):
            missing.append(
                f"DYNAMIC_INCLUDE_BUILD:{settings} — composite build changes the "
                f"effective module graph; ownership must be re-audited manually")
        # Round-14 (P2): apply(from=...) can include() unowned modules from
        # another Gradle file — fail closed like the other dynamic forms.
        if re.search(r"\bapply\s*\(\s*(from\s*=|['\"])", text) or re.search(r"^\s*apply\s*\(", text, re.M):
            missing.append(
                f"DYNAMIC_APPLY:{settings} — apply(from=...) can create modules "
                f"from another file; module structure must be static for the "
                f"ownership gate to be sound")
        if re.search(r"\.projectDir\s*=", text):
            missing.append(
                f"PROJECTDIR_REMAP:{settings} — projectDir remapping moves modules "
                f"off the path-prefix ownership model; ownership must be re-audited manually")
        modules = []
        for m in re.finditer(r"include\s*\(([^)]*)\)", text):
            for q in re.finditer(r"['\"]([^'\"]+)['\"]", m.group(1)):
                mod = q.group(1)
                if "$" in mod:
                    continue  # interpolated path — flagged DYNAMIC_INCLUDE above
                # Round-16 (P1): normalize the optional leading ':' —
                # include("evil") previously produced NO module (and no
                # dynamic flag), passing an unowned module silently.
                modules.append(mod if mod.startswith(":") else ":" + mod)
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
    # Round-19 (P2): every main root ALSO scans its sibling src/debug source
    # set when one exists (opportunistic — absent debug sets are not a
    # violation; the canonical nightly artifact IS the debug APK, so debug
    # overlays are shipped code and placeholder providers there must fail).
    scan_roots = []
    for root in contract.get("scan_roots", ["native/app/src/main"]):
        scan_roots.append(root)
        if root.endswith("/src/main"):
            debug = root[: -len("src/main")] + "src/debug"
            if Path(debug).is_dir():
                scan_roots.append(debug)
    for root in scan_roots:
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
        # Round-9 (P1): every construction context is tested IN ISOLATION —
        # one file per context — so a regression in any single context fails
        # its own assertion (the old combined-file test masked classifier
        # regressions by asserting only the overall pass).
        import tempfile
        def ctx_case(body):
            with tempfile.TemporaryDirectory() as td:
                target = Path(td) / "C.kt"
                target.write_text(body, encoding="utf-8")
                contract = {"required_bindings": [
                    {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
                return check_required_bindings(contract, repo_root=str(Path(td)))
        # positive contexts (each must satisfy ALONE):
        for body in (
            "object C { fun d(): TsfStore { return TsfStore(kv) } }\n",                # return
            "object C { val a by lazy { TsfStore(kv) } }\n",                            # lazy block
            "object C { val a by lazy(NONE) { TsfStore(kv) } }\n",                     # lazy(NONE) block (round-10)
            "object C { val c = if (x) TsfStore(kv) else other }\n",                     # if/else arm
            "object C { fun p() { provide(TsfStore(kv)) } }\n",                         # argument comma/paren
            "object C { val q: TsfStore = TsfStore(kv) }\n",                             # explicit type + assignment
            "object C { val t = \"a\" to TsfStore(kv) }\n",                              # infix to
            "object C { val m = mapOf(1 to TsfStore(kv)) }\n",                           # collection literal
            "object C { val g = TsfStore<Int>(kv) }\n",                                  # generics
            "object C { fun d() = run { return@run TsfStore(kv) } }\n",                 # return@label
            "object C { val w = when (x) { 1 -> TsfStore(kv) else -> other } }\n",       # when arm
            "object C { val e = flag && TsfStore(kv) }\n",                               # && arm
            "object C { val x = provide { TsfStore(kv) } }\n",                           # value-lambda provide (round-10)
            "object C { val x = synchronized(lock) { TsfStore(kv) } }\n",               # value-lambda synchronized (round-10)
        ):
            self.assertEqual(ctx_case(body), [],
                             f"construction context must satisfy alone: {body[:60]}")
        # negative contexts (each must fail ALONE):
        for body in (
            "object C { val g = Outer.TsfStore(kv) }\n",          # member call — NOT a construction
            "fun f() { TsfStore(kv) }\n",                          # bare discarded statement
            "if (x) { TsfStore(kv) }\n",                           # if-block discard
            "fun f() { run { TsfStore(kv) } }\n",                 # statement-position run-lambda (round-10 P2)
            "fun f() { synchronized(lock) { TsfStore(kv) } }\n",  # statement-position synchronized (round-10)
            "object C { val s = \"${TsfStore(kv)}\" }\n",           # template-only = display text
        ):
            self.assertNotEqual(ctx_case(body), [],
                                f"non-binding construction must fail alone: {body[:60]}")

    def test_construction_member_call_and_callable_reference(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "A.kt"
            # `x.TsfStore(kv)` is a METHOD CALL on x, not a construction —
            # must NOT satisfy a construction-mode binding (round-9 P1).
            target.write_text("object A { fun f() { x.TsfStore(kv) } }\n", encoding="utf-8")
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
            self.assertEqual(len(check_required_bindings(contract, repo_root=str(Path(td)))), 1)
            # `::` callable references now count as call-mode usage (round-9).
            target.write_text("val r = AndroidSqliteDriver::install\n", encoding="utf-8")
            contract2 = {"required_bindings": [
                {"file": str(target), "symbol": "AndroidSqliteDriver", "usage": "call"}]}
            self.assertEqual(check_required_bindings(contract2, repo_root=str(Path(td))), [])

    def test_lexer_nested_template_brace_desync(self):
        # Round-9 (P2): `"${m["}"]}"` terminated the old template scanner at
        # the FIRST `}` (inside a nested string), desynchronizing string
        # mode — a FakePlayer() on the next line was MISSED and a real
        # TsfStore(kv) after such a template DISAPPEARED from binding
        # stripping. The stack lexer must handle both.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                'val s = "x${m["}"]}"\n'
                "val p = FakePlayer()\n"
                'val s2 = "y${n["}"]}"\n'
                "val real = TsfStore(kv)\n",
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [],
                                             "forbidden_patterns": [], "allow_paths": []})
            hits = [v["snippet"] for v in vs if v["rule"].startswith("FORBIDDEN_IDENTIFIER")]
            self.assertIn("FakePlayer", hits, "identifier after nested-} template must be scanned")
            # binding stripper must still SEE the real construction after the
            # desync-prone template:
            target = root / "A.kt"
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
            self.assertEqual(check_required_bindings(contract, repo_root=str(td)), [],
                             "real construction after a nested-} template must remain visible")

    def test_lexer_raw_string_newlines_preserve_line_numbers(self):
        # Round-9 (P2): raw-string newlines were dropped, so a symbol on
        # source line 5 was reported on line 2. Stripped line numbers must
        # now match the source exactly.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = (
                "val a = 1\n"                       # 1
                'val r = """raw\n'                   # 2
                "text\n"                             # 3
                "more\n"                             # 4
                '"""\n'                              # 5
                "val b = DemoCatalog.x\n"            # 6
            )
            (root / "A.kt").write_text(src, encoding="utf-8")
            vs = scan_violations(str(root), {"forbidden_symbols": ["DemoCatalog"],
                                             "forbidden_patterns": [], "allow_paths": []})
            self.assertTrue(vs, "symbol after raw string must be detected")
            self.assertEqual(vs[0]["line"], 6,
                             "line number must match the source (raw newlines preserved)")

    def test_placeholder_compounds_flagged_with_exemptions(self):
        # Round-9 (P2): PlaceholderPlayer / PlayerPlaceholder evaded the
        # fragment scanner. Exemptions: *_INPUT_PLACEHOLDER constants and
        # lowercase `placeholder` parameters stay clean.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "class PlaceholderPlayer\n"
                "class PlayerPlaceholder\n"
                "const val SEARCH_INPUT_PLACEHOLDER = \"Search…\"\n"
                "fun f(placeholder: String) = placeholder\n",
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [],
                                             "forbidden_patterns": [], "allow_paths": []})
            hits = {v["snippet"] for v in vs if v["rule"].startswith("FORBIDDEN_IDENTIFIER")}
            self.assertIn("PlaceholderPlayer", hits)
            self.assertIn("PlayerPlaceholder", hits)
            self.assertNotIn("SEARCH_INPUT_PLACEHOLDER", hits)
            self.assertNotIn("placeholder", hits)

    def test_todo_call_flagged(self):
        # Round-9 (P2): bare `TODO()` and `TODO("anything")` shipped past the
        # gate (neither the NotImplementedError symbol nor the raw "wire"
        # pattern matched). The stripped-code `TODO\s*\(` pattern catches
        # every executable TODO call; a TODO mention inside a string stays
        # clean (it is display text, not code).
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "fun a() = TODO()\n"
                "fun b() = TODO(\"anything\")\n"
                "val s = \"mention TODO() in copy\"\n",
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [],
                                             "forbidden_patterns": [r"\bTODO\s*\("],
                                             "allow_paths": []})
            todo_hits = [v for v in vs if v["rule"].startswith("FORBIDDEN_PATTERN")]
            self.assertEqual(len(todo_hits), 2, "both executable TODO calls flagged")
            lines = sorted(v["line"] for v in todo_hits)
            self.assertEqual(lines, [1, 2])

    def test_usage_mode_fail_closed(self):
        # Round-10 (P2): a typo'd usage mode must NOT fall through to the
        # weakest mention check.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "A.kt"
            target.write_text("object A { val x = TsfStore(kv) }\n", encoding="utf-8")
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "TsfStore", "usage": "constrution"}]}
            problems = check_required_bindings(contract, repo_root=str(Path(td)))
            self.assertEqual(len(problems), 1)
            self.assertIn("CONTRACT_MALFORMED_USAGE", problems[0])

    def test_char_unicode_escape_keeps_line_numbers(self):
        # Round-10 (P3): `'\u0041'` previously left a phantom open quote
        # that swallowed the following newline and shifted line numbers.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = "val c = '\\u0041'\nval b = DemoCatalog.x\n"
            (root / "A.kt").write_text(src, encoding="utf-8")
            vs = scan_violations(str(root), {"forbidden_symbols": ["DemoCatalog"],
                                             "forbidden_patterns": [], "allow_paths": []})
            self.assertTrue(vs)
            self.assertEqual(vs[0]["line"], 2,
                             "symbol after a unicode char escape must stay on its source line")

    def test_manifest_service_strictness(self):
        # Round-10 (P3): `<myservice>`-suffixed tags do not count; services
        # must live INSIDE <application>; android:enabled="false" cannot
        # satisfy a required service.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            mp = Path(td) / "AndroidManifest.xml"
            contract = {"required_manifest_services": ["PlaybackService"]}
            base = ('<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
                    '<application>%s</application></manifest>')
            # decoy: wrong tag suffix, right name — must NOT count
            mp.write_text(base % '<myservice android:name=".PlaybackService"/>', encoding="utf-8")
            got = check_manifest_services(mp, contract)
            self.assertEqual(len(got), 1, got)
            self.assertTrue(got[0].startswith("MISSING_SERVICE:PlaybackService"), got)
            # decoy: real service but DISABLED — must NOT count
            mp.write_text(base % '<service android:name=".PlaybackService" android:enabled="false"/>',
                          encoding="utf-8")
            got = check_manifest_services(mp, contract)
            self.assertEqual(len(got), 1, got)
            self.assertTrue(got[0].startswith("MISSING_SERVICE:PlaybackService"), got)
            # decoy: real enabled service OUTSIDE <application> — must NOT count
            mp.write_text('<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
                          '<service android:name=".PlaybackService"/><application/></manifest>',
                          encoding="utf-8")
            got = check_manifest_services(mp, contract)
            self.assertEqual(len(got), 1, got)
            self.assertTrue(got[0].startswith("MISSING_SERVICE:PlaybackService"), got)
            # real: enabled service inside application — counts
            mp.write_text(base % '<service android:name=".PlaybackService"/>', encoding="utf-8")
            self.assertEqual(check_manifest_services(mp, contract), [])

    def test_comparison_operators_reject_compound_assignments_accept(self):
        # Round-11 (P1): `x == TsfStore(kv)` previously satisfied a
        # construction binding (the tokenizer split == into two = tokens);
        # compound assignments remain value contexts.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            def ctx(body):
                target = Path(td) / "C.kt"
                target.write_text(body, encoding="utf-8")
                contract = {"required_bindings": [
                    {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
                return check_required_bindings(contract, repo_root=str(Path(td)))
            self.assertNotEqual(ctx("object C { fun f() { flag == TsfStore(kv) } }\n"), [],
                                "== comparison must NOT satisfy a construction binding")
            self.assertNotEqual(ctx("object C { fun f() { flag >= TsfStore(kv) } }\n"), [],
                                ">= comparison must NOT satisfy a construction binding")
            self.assertEqual(ctx("object C { var t = 0; fun f() { t += TsfStore(kv) } }\n"), [],
                             "+= compound assignment IS a value context")
    def test_lowercase_concat_and_prefix_evasions_flagged(self):
        # Round-11 (P2): fakeplayer / fakeplayerInstance / demoplayer /
        # myFakeplayer evaded the scanner; ordinary English stays exempt.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "val a = fakeplayer()\n"
                "val b = fakeplayerInstance()\n"
                "val c = demoplayer()\n"
                "val d = myFakeplayer()\n"
                "val e = demonstrate()\n"
                "val f = stubborn()\n",
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [],
                                             "forbidden_patterns": [], "allow_paths": []})
            hits = {v["snippet"] for v in vs if v["rule"].startswith("FORBIDDEN_IDENTIFIER")}
            for tok in ("fakeplayer", "fakeplayerInstance", "demoplayer", "myFakeplayer"):
                self.assertIn(tok, hits, f"{tok} must be flagged")
            for tok in ("demonstrate", "stubborn"):
                self.assertNotIn(tok, hits, f"{tok} (ordinary English) must stay exempt")

    def test_hollow_contract_rejected(self):
        # Round-11 (P2): a truncated/hollow contract must never gate green.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            prev = Path.cwd()
            import os
            os.chdir(td)
            try:
                Path(".github/factory").mkdir(parents=True, exist_ok=True)
                Path(".github/factory/wiring-contract.json").write_text("{}", encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_contract(Path(".github/factory/wiring-contract.json"))
            finally:
                os.chdir(prev)

    def test_typed_null_host_patterns_caught(self):
        # Round-11 (P2): `val journeyHost: Host? = null` evaded the
        # name=value null-host patterns (typed Kotlin declarations).
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "val journeyHost: Host? = null\n"
                "fun f(playbackHost: Host? = null)\n",
                encoding="utf-8",
            )
            vs = scan_violations(str(root), {"forbidden_symbols": [],
                                             "forbidden_patterns": [
                                                 r"journeyHost\s*(?::[^=\n]*)?=\s*null",
                                                 r"playbackHost\s*(?::[^=\n]*)?=\s*null"],
                                             "allow_paths": []})
            hits = [v for v in vs if v["rule"].startswith("FORBIDDEN_PATTERN")]
            self.assertEqual(len(hits), 2, "typed null-host declarations must both be flagged")

    def test_manifest_same_namespace_decoys_rejected(self):
        # Round-13 (P1): com.tsf.music.SomeOtherService (and PlaybackServiceX)
        # previously satisfied the required PlaybackService via the
        # startswith-namespace rule.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            mp = Path(td) / "m.xml"
            contract = {"required_manifest_services": ["PlaybackService"],
                        "manifest_namespace": "com.tsf.music"}
            base = '<manifest><application>%s</application></manifest>'
            for decoy in ('<service android:name="com.tsf.music.SomeOtherService"/>',
                          '<service android:name="com.tsf.music.PlaybackServiceX"/>',
                          '<service android:name="com.other.PlaybackService"/>'):
                mp.write_text(base % decoy, encoding="utf-8")
                got = check_manifest_services(mp, contract)
                self.assertEqual(len(got), 1, f"decoy must not satisfy: {decoy}")
            # the real subpackage declaration passes
            mp.write_text(base % '<service android:name="com.tsf.music.core.audio.PlaybackService"/>',
                          encoding="utf-8")
            self.assertEqual(check_manifest_services(mp, contract), [])

    def test_construction_statement_if_when_arms_rejected(self):
        # Round-13 (P1): statement-position if/else/when constructions
        # previously satisfied construction bindings (the arm token was
        # accepted blindly); value-position arms still pass.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            def ctx(body):
                target = Path(td) / "C.kt"
                target.write_text(body, encoding="utf-8")
                contract = {"required_bindings": [
                    {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
                return check_required_bindings(contract, repo_root=str(Path(td)))
            self.assertEqual(ctx("val c = if (x) a else TsfStore(kv)\n"), [])
            self.assertNotEqual(ctx("fun f() { if (x) a else TsfStore(kv) }\n"), [])
            self.assertNotEqual(ctx("fun f() { if (x) TsfStore(kv) }\n"), [])
            self.assertEqual(ctx("val c = if (x) TsfStore(kv) else y\n"), [])
            self.assertEqual(ctx("val w = when (x) { 1 -> TsfStore(kv) else -> o }\n"), [])
            self.assertNotEqual(ctx("fun f() { when (x) { 1 -> TsfStore(kv) } }\n"), [])

    def test_classifier_return_at_and_braced_when_arms(self):
        # Round-15 (P1): statement-position return@label and braced
        # when-arms previously satisfied construction bindings.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            def ctx(body):
                target = Path(td) / "C.kt"
                target.write_text(body, encoding="utf-8")
                contract = {"required_bindings": [
                    {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
                return check_required_bindings(contract, repo_root=str(Path(td)))
            self.assertNotEqual(ctx("fun f() { run { return@run TsfStore(kv) } }\n"), [])
            self.assertEqual(ctx("fun d() = run { return@run TsfStore(kv) }\n"), [])
            self.assertNotEqual(ctx("fun f() { when(x) { 1 -> { TsfStore(kv) } } }\n"), [])
            self.assertEqual(ctx("val w = when(x) { 1 -> { TsfStore(kv) } }\n"), [])

    def test_manifest_relative_subpackage_declared_names(self):
        # Round-15 (P1): `.core.audio.PlaybackService` (relative subpackage)
        # is a valid Android declaration form — it previously false-failed.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            mp = Path(td) / "m.xml"
            contract = {"required_manifest_services": ["PlaybackService"],
                        "manifest_namespace": "com.tsf.music"}
            mp.write_text('<manifest><application><service android:name=".core.audio.PlaybackService"/></application></manifest>',
                          encoding="utf-8")
            self.assertEqual(check_manifest_services(mp, contract), [])

    def test_call_mode_member_calls_and_declarations_rejected(self):
        # Round-13 (P2): x.Sym.init() and fun Sym.init() are not invocations.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "A.kt"
            contract = {"required_bindings": [
                {"file": str(target), "symbol": "AndroidSqliteDriver", "usage": "call"}]}
            target.write_text("val y = x.AndroidSqliteDriver.install()\n", encoding="utf-8")
            self.assertEqual(len(check_required_bindings(contract, repo_root=str(Path(td)))), 1)
            target.write_text("fun AndroidSqliteDriver.install() {}\n", encoding="utf-8")
            self.assertEqual(len(check_required_bindings(contract, repo_root=str(Path(td)))), 1)
            target.write_text("object A { fun i() { AndroidSqliteDriver.install() } }\n", encoding="utf-8")
            self.assertEqual(check_required_bindings(contract, repo_root=str(Path(td))), [])

    def test_ownership_dynamic_includes_fail_closed(self):
        # Round-9 (P2): literal-only include parsing passed dynamic module
        # structures unseen — forEach { include(it) }, includeBuild, and
        # projectDir remaps now FAIL the ownership gate.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            settings = Path(td) / "settings.gradle.kts"
            settings.write_text(
                'include(":app")\n'
                'listOf(":core:evil").forEach { include(it) }\n',
                encoding="utf-8",
            )
            gaps = check_ownership([settings], ["native/app/"], [])
            self.assertTrue(any(g.startswith("DYNAMIC_INCLUDE") for g in gaps),
                            "forEach { include(it) } must fail closed")
            settings.write_text(
                'include(":app")\nincludeBuild("../other")\n', encoding="utf-8")
            gaps = check_ownership([settings], ["native/app/"], [])
            self.assertTrue(any("DYNAMIC_INCLUDE_BUILD" in g for g in gaps))
            settings.write_text(
                'include(":app")\nproject(":app").projectDir = file("x")\n',
                encoding="utf-8")
            gaps = check_ownership([settings], ["native/app/"], [])
            self.assertTrue(any("PROJECTDIR_REMAP" in g for g in gaps))
            # a fully static settings file stays green:
            settings.write_text('include(":app")\n', encoding="utf-8")
            gaps = check_ownership([settings], ["native/app/"], [])
            self.assertEqual(gaps, [])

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
            self.assertEqual(len(got), 1, got)
            self.assertTrue(got[0].startswith("MISSING_SERVICE:PlaybackService"), got)

    def test_manifest_commented_service_declaration_fails(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            m = Path(td) / "AndroidManifest.xml"
            m.write_text(
                '<manifest package="com.tsf.music"><application><!-- <service android:name="com.tsf.music.core.audio.PlaybackService"/> --></application></manifest>',
                encoding="utf-8",
            )
            got = check_manifest_services(m, {"required_manifest_services": ["PlaybackService"]})
            self.assertEqual(len(got), 1, got)
            self.assertTrue(got[0].startswith("MISSING_SERVICE:PlaybackService"), got)

    def test_manifest_real_service_passes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            m = Path(td) / "AndroidManifest.xml"
            m.write_text(
                '<manifest package="com.tsf.music"><application><service android:name="com.tsf.music.core.audio.PlaybackService"/></application></manifest>',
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

    # ---------- round-16 regressions ----------

    def test_nested_controller_if_resolves_correctly(self):
        # Round-16 (P1): the nearest-keyword scan matched if/else NESTED in a
        # preceding arm's expression — the wrong controller decided.
        import tempfile
        CASES = [
            ("val c = if (a) (if (b) x else y) else TsfStore(kv)", True, "legit nested arm"),
            ("if (a) (if (b) x) else TsfStore(kv)", False, "discarded nested statement"),
            ("val h = when (a) { 1 -> (if (b) x) else -> TsfStore(kv) }", True, "when-arm with nested if"),
        ]
        for code, expect, label in CASES:
            with tempfile.TemporaryDirectory() as td:
                target = Path(td) / "C.kt"
                target.write_text(code + "\n", encoding="utf-8")
                contract = {"required_bindings": [
                    {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
                problems = check_required_bindings(contract, repo_root=str(Path(td)))
                got = (len(problems) == 0)
                self.assertEqual(got, expect, f"{label}: expected {expect}, got {'pass' if got else 'fail'} (code: {code!r})")

    def test_plain_dot_receiver_scope_calls(self):
        # Round-16 (P2): `foo.let { X() }` / `foo.run { ... }` are value
        # contexts through the plain-dot receiver chain; `x.TsfStore(kv)`
        # member calls still REJECT.
        import tempfile
        CASES = [
            ("val c = foo.let { TsfStore(kv) }", True, "plain .let receiver"),
            ("val c = foo.run { TsfStore(kv) }", True, "plain .run receiver"),
            ("val z = x.TsfStore(kv)", False, "member call still rejects"),
        ]
        for code, expect, label in CASES:
            with tempfile.TemporaryDirectory() as td:
                target = Path(td) / "C.kt"
                target.write_text(code + "\n", encoding="utf-8")
                contract = {"required_bindings": [
                    {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
                problems = check_required_bindings(contract, repo_root=str(Path(td)))
                got = (len(problems) == 0)
                self.assertEqual(got, expect, f"{label}: expected {expect}, got {'pass' if got else 'fail'} (code: {code!r})")

    def test_allow_paths_single_file_exception(self):
        # Round-16 (P2): a single-file exception (.kt path with no trailing
        # slash) is a valid EXACT-match entry, not a malformed directory.
        import tempfile, os
        with tempfile.TemporaryDirectory() as td:
            prev = os.getcwd()
            os.chdir(td)
            try:
                os.makedirs("native/feature/core/src/main", exist_ok=True)
                Path("native/feature/core/src/main/Preview.kt").write_text(
                    "val p = StubPlayer()\n", encoding="utf-8")
                Path("native/feature/core/src/main/Other.kt").write_text(
                    "val q = StubPlayer()\n", encoding="utf-8")
                contract = {"forbidden_symbols": [], "forbidden_patterns": [],
                            "allow_paths": ["native/feature/core/src/main/Preview.kt"]}
                vs = scan_violations("native/feature/core/src/main", contract)
                files = {v["file"] for v in vs}
                self.assertNotIn("native/feature/core/src/main/Preview.kt", files)
                self.assertIn("native/feature/core/src/main/Other.kt", files)
            finally:
                os.chdir(prev)

    def test_ownership_colonless_and_interpolated_includes(self):
        # Round-16 (P1): include("evil") (no colon) previously produced NO
        # module and NO dynamic flag; include("$m") was stripped as a literal.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            s = Path(td) / "settings.gradle.kts"
            s.write_text('include(":app")\ninclude("evil")\n', encoding="utf-8")
            gaps = check_ownership([s], ["native/app/"], [])
            self.assertTrue(any("UNOWNED_MODULE:evil" in g for g in gaps), gaps)
            s.write_text('include(":app")\ninclude("$m")\n', encoding="utf-8")
            gaps = check_ownership([s], ["native/app/"], [])
            self.assertTrue(any("DYNAMIC_INCLUDE" in g for g in gaps), gaps)
            s.write_text('include(":app")\n', encoding="utf-8")
            gaps = check_ownership([s], ["native/app/"], [])
            self.assertEqual(gaps, [], gaps)

    def test_var_shorthand_interpolation_gets_separator(self):
        # Round-16 (P3): "$demo/$count" scans as TWO tokens (demo, count) —
        # consistent with the "${demo}${count}" form — not one fused token.
        code = strip_comments_and_strings('val t = "$demo/$count"\n')
        self.assertIn("demo", code)
        self.assertIn("count", code)
        self.assertNotIn("democount", code)

    # ---------- round-17 regressions ----------

    def test_statement_continuation_and_catch_arms(self):
        # Round-17 (P2): constructions after a prior statement in a value
        # block and inside catch arms inherit the block/expression context.
        import tempfile
        CASES = [
            ("val a by lazy { init(); TsfStore(kv) }", True, "lazy block with prior statement"),
            ("val b = try { x } catch (e) { TsfStore(kv) }", True, "catch arm"),
            ("fun f() { init(); TsfStore(kv) }", False, "function-body statement"),
            ("fun f() { try { x } catch (e) { TsfStore(kv) } }", False, "discarded try/catch statement"),
        ]
        for code, expect, label in CASES:
            with tempfile.TemporaryDirectory() as td:
                target = Path(td) / "C.kt"
                target.write_text(code + "\n", encoding="utf-8")
                contract = {"required_bindings": [
                    {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
                problems = check_required_bindings(contract, repo_root=str(Path(td)))
                got = (len(problems) == 0)
                self.assertEqual(got, expect, f"{label}: expected {expect}, got {'pass' if got else 'fail'} (code: {code!r})")

    def test_trailing_lambda_receivers_resolve(self):
        # Round-19 (P1): `foo().let {}`, `arr[0].let {}`, `foo.bar {}` are
        # value contexts through the receiver chain head; the direct member
        # construction still rejects.
        import tempfile
        CASES = [
            ("val x = foo().let { TsfStore(kv) }", True, "call-receiver let"),
            ("val x = arr[0].let { TsfStore(kv) }", True, "index-receiver let"),
            ("val x = foo.bar { TsfStore(kv) }", True, "custom trailing lambda"),
            ("val z = x.TsfStore(kv)", False, "member construction rejects"),
            ("fun f() { foo().let { TsfStore(kv) } }", False, "discarded trailing lambda"),
        ]
        for code, expect, label in CASES:
            with tempfile.TemporaryDirectory() as td:
                target = Path(td) / "C.kt"
                target.write_text("object C { " + code + " }\n", encoding="utf-8")
                contract = {"required_bindings": [
                    {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
                problems = check_required_bindings(contract, repo_root=str(Path(td)))
                got = (len(problems) == 0)
                self.assertEqual(got, expect, f"{label}: expected {expect}, got {'pass' if got else 'fail'} (code: {code})")

    def test_operator_and_grouping_discarded_statements_rejected(self):
        # Round-18 (P2): `&&`/`||`/`?:`/grouping-paren predecessors resolve
        # through the chain head / the paren's own context — discarded
        # statement operands no longer satisfy bindings, value-position
        # operands still do.
        import tempfile
        CASES = [
            ("val e = flag && TsfStore(kv)", True, "&& operand in value"),
            ("fun f() { flag && TsfStore(kv) }", False, "discarded && statement"),
            ("val e = x ?: TsfStore(kv)", True, "elvis operand in value"),
            ("fun f() { x ?: TsfStore(kv) }", False, "discarded elvis statement"),
            ("val e = (TsfStore(kv))", True, "grouping in value"),
            ("fun f() { (TsfStore(kv)) }", False, "discarded grouping"),
            ("fun p() { provide(TsfStore(kv)) }", True, "call argument"),
        ]
        for code, expect, label in CASES:
            with tempfile.TemporaryDirectory() as td:
                target = Path(td) / "C.kt"
                target.write_text("object C {\n  " + code + "\n}\n", encoding="utf-8")
                contract = {"required_bindings": [
                    {"file": str(target), "symbol": "TsfStore", "usage": "construction"}]}
                problems = check_required_bindings(contract, repo_root=str(Path(td)))
                got = (len(problems) == 0)
                self.assertEqual(got, expect, f"{label}: expected {expect}, got {'pass' if got else 'fail'} (code: {code})")

    def test_interior_fragment_runon_compounds_flagged(self):
        # Round-17 (P3): run-on single-segment compounds with an INTERIOR
        # fragment (myfakeplayer) are flagged; short ordinary English words
        # stay under the prefix/suffix design rules of round-11 (fakery is
        # ordinary-stem-exempt).
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "A.kt").write_text(
                "val myfakeplayer = 1\nval playerfakeinstance = 2\n", encoding="utf-8")
            vs = scan_violations(str(root), {"forbidden_symbols": [], "forbidden_patterns": [], "allow_paths": []})
            hits = {v["snippet"] for v in vs if v["rule"].startswith("FORBIDDEN_IDENTIFIER")}
            self.assertIn("myfakeplayer", hits, hits)
            self.assertIn("playerfakeinstance", hits, hits)


def run_selftest() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SelfTest)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
