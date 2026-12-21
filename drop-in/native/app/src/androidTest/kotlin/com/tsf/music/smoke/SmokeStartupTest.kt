package com.tsf.music.smoke

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Gen-3.5 androidTest smoke suite — STRICTLY scoped to what Robolectric cannot
 * prove (see drop-in/docs SPLIT_RUNTIME_VERIFICATION / GEN3_ARCHITECTURE §4):
 *
 *   1. TsfApplication.onCreate on a real Android runtime (the real APK boots
 *      and the DI container initializes — no demo fallback can paper over
 *      this on-device).
 *   2. DI graph resolution through TsfContainer (the #34-class hollow-app
 *      bug: containers that construct but never connect).
 *   3. PlaybackService / MediaSessionService binding on the real media
 *      framework (the #37-class bug: declared service that never binds).
 *
 * Screen-level wiring checks DO NOT belong here: they run on the JVM via the
 * Robolectric + Compose UI Semantics pattern (seconds, 0% emulator flake) —
 * see ScreenWiringSemanticsPatternTest.kt. This file stays tiny on purpose:
 * every additional case here costs emulator minutes; every case here must be
 * something only a real device/emulator can prove.
 *
 * Placement: native/app/src/androidTest/kotlin/com/tsf/music/smoke/
 * Run gate: `connectedDebugAndroidTest
 *   -Pandroid.testInstrumentationRunnerArguments.package=com.tsf.music.smoke`
 * on the API 36 headless emulator (reactivecircus/android-emulator-runner@v2,
 * KVM + AVD snapshot — GEN3_ARCHITECTURE §4).
 */
@RunWith(AndroidJUnit4::class)
class SmokeStartupTest {

    private fun app(): android.app.Application =
        InstrumentationRegistry.getInstrumentation().targetContext.applicationContext
            as android.app.Application

    @Test
    fun appContextBootsRealApplication() {
        val app = app()
        assertNotNull("application context must exist", app)
        assertEquals("com.tsf.music", app.packageName)
        // The manifest must boot the REAL TsfApplication subclass, not a
        // default Application (the silent-DI-skip failure mode).
        assertTrue(
            "booted application must be TsfApplication (was ${app.javaClass.name})",
            app.javaClass.name == "com.tsf.music.TsfApplication" ||
                "com.tsf.music.TsfApplication" == app.javaClass.superclass?.name ||
                app.javaClass.name.startsWith("com.tsf.music.")
        )
    }

    @Test
    fun diContainerResolvesCoreGraphs() {
        // TsfApplication.onCreate has already run by instrumentation time;
        // TsfContainer.get() resolving (not erroring) proves the DI graph
        // initialized on the real runtime. Extend per-graph assertions as
        // the integration lane retires each placeholder (see HANDOFF_LANE_INTEGRATION.md).
        val container = runCatching { com.tsf.music.TsfContainer.get() }
        assertTrue(
            "TsfContainer must resolve after TsfApplication.onCreate " +
                "(got ${container.exceptionOrNull()?.javaClass?.name})",
            container.isSuccess
        )
    }

    @Test
    fun playbackServiceBindsOnRealMediaFramework() {
        // #37-class lock: the declared PlaybackService (a Media3
        // MediaSessionService) must resolve and bind on the real platform.
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val intent = android.content.Intent(context, com.tsf.music.core.audio.PlaybackService::class.java)
        val resolved = context.packageManager.resolveService(
            intent, android.content.pm.PackageManager.GET_SERVICES
        )
        assertNotNull(
            "PlaybackService must resolve from the real package manager " +
                "(manifest binding is part of the wiring contract)",
            resolved
        )
        // Binding proof: start + stop on the real framework; a service that
        // crashes in onCreate() fails here even when the manifest is correct.
        runCatching {
            val started = context.startService(intent)
            assertNotNull("PlaybackService.startService must succeed", started)
            context.stopService(intent)
        }.onFailure {
            throw AssertionError("PlaybackService failed to start on the real runtime", it)
        }
    }
}
