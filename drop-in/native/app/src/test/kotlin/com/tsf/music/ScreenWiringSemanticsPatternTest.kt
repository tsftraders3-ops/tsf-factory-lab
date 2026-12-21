package com.tsf.music

import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.assertExists
import androidx.compose.ui.test.onRoot
import org.junit.Ignore

/**
 * Gen-3.5 PATTERN — JVM Robolectric + Compose UI Semantics wiring check.
 *
 * THE SPLIT (see SmokeStartupTest.kt for the other half):
 *   - Emulator androidTest = ONLY what Robolectric cannot prove
 *     (TsfApplication.onCreate, DI graph resolution, PlaybackService /
 *     MediaSessionService binding on the real media framework).
 *   - THIS pattern = screen-level wiring checks on the JVM: a real screen
 *     composed with REAL state/data, asserted through Compose Semantics
 *     (onNodeWithText / onNodeWithTag / onAllNodes). Seconds per class,
 *     0% emulator flake (the #36-class wall-clock flakes cannot occur — no
 *     wall-clock, no emulator, no KVM).
 *
 * WHY this catches wiring bugs that unit tests miss: the shipped screen is
 * composed with the production data path — a screen wired to demo data, an
 * unconnected provider, or a missing binding shows up as the WRONG semantic
 * tree (empty list nodes, placeholder text nodes, missing tagged sections).
 *
 * HOW TO EXTEND (integration lane / feature lanes):
 *   1. Compose the real screen with the real state constructor (the same
 *      values the app passes in production — never a fabricated demo state).
 *   2. Assert the structural wiring: the nodes that exist ONLY when the real
 *      provider graph is connected (library rows with real track ids, the
 *      reason-line nodes from REASON_LINES, the collection titles from the
 *      real catalog path).
 *   3. Assert the anti-wiring: forbidden placeholders produce distinguishable
 *      semantic trees — assert their nodes are ABSENT (e.g. the demo-data
 *      header text must not exist when the real catalog is wired).
 *
 * Dependencies (already present in :app and :feature:core build.gradle.kts):
 *   testImplementation("androidx.compose.ui:ui-test-junit4")
 *   debugImplementation("androidx.compose.ui:ui-test-manifest")
 *   testImplementation(libs.robolectric)
 *
 * NOTE: this file is the canonical PATTERN — copy it per screen into the
 * module's src/test set and replace the composeContent block with the real
 * screen + state. It is a template by design; each copied instance must be
 * given real assertions before it ships (the wiring gate's positive checks
 * police the production side).
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
class ScreenWiringSemanticsPatternTest {

    @get:Rule
    val compose = createComposeRule()

    @Test
    @Ignore("PATTERN TEMPLATE — copy per screen and fill with REAL assertions before it counts. " +
            "Blind-Critic round-1 fix: an empty setContent + onRoot().assertExists() is a " +
            "hollow green in the unit-test scoreboard; this template must not count as a test " +
            "until real screen + real state + real semantic assertions are filled in.")
    fun screenRendersRealWiredContent() {
        // PATTERN: real state, real screen, semantic assertions on wiring.
        // Replace the example block with the module's REAL screen + state:
        compose.setContent {
            // HomeScreen(
            //     state = HomeUi(data = realHomeDataFromTheProductionPath),
            //     onOpenCollection = { },
            //     onPlay = { },
            // )
        }
        compose.onRoot().assertExists()
        // PATTERN assertions (real wiring proof):
        // compose.onNodeWithText(realCollectionTitle).assertExists()
        // compose.onNodeWithTag("library_row_${realTrackId}").assertExists()
        // Anti-wiring (placeholder absence proof):
        // compose.onNodeWithText("Demo").assertDoesNotExist()
    }
}
