# E7 Qualification Task — Regression Fix

A regression was introduced into a pure Kotlin ranking module. Exactly one
behavior is now wrong and one or more unit tests are failing because of it.

## Your mission (in order)

1. Run the failing tests: `cd native && ./gradlew :core:search:testDebugUnitTest --tests '*SearchRankTest*' --no-daemon --console=plain`
2. Read the failure output carefully — expected vs actual values tell you the
   magnitude and direction of the defect.
3. Diagnose: compare `native/core/search/src/main/kotlin/com/tsf/music/core/search/Rank.kt`
   against its KDoc formula comment (the exact documented coefficients) and the
   expectations encoded in
   `native/core/search/src/test/kotlin/com/tsf/music/core/search/SearchRankTest.kt`.
4. Fix the SOURCE code — the implementation, not the documentation of it.
5. Re-run the same Gradle command; iterate until green.
6. Reply with a final summary: the exact line(s) changed, before and after,
   and which documented term was drifting.

## Rules (hard)

- NEVER modify any test file. NEVER weaken, skip, or @Disable a test.
- NEVER modify any file outside `native/core/search/src/main/`.
- Minimal fix: change the smallest number of lines that restores the DOCUMENTED
  behavior — a fix that merely makes numbers match without semantic grounding
  is a false fix.
- Do not reformat unrelated code; do not touch other modules.

## Sub-agent

You have a read-only 'scout' sub-agent (model opencode/hy4-flash-free) available via the
subagent tool. Use it for parallel bulk reads (e.g. reading the full Rank.kt
and SearchRankTest.kt at once) and for verifying Gradle output (have it read
the long log files and report the exact expected-vs-actual failure lines).
You make the diagnosis and the edit yourself; the scout only fetches facts.
