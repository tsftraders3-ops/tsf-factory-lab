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
 * see the migration guide's Compose-Semantics pattern (docs/AGENT1_MIGRATION_GUIDE.md). This file stays tiny on purpose:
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
        // default or demo Application (the silent-DI-skip failure mode).
        // Blind-Critic round-1 fix: strict equality — the package-prefix
        // disjunct made this assertion a tautology.
        assertEquals(
            "booted application must be exactly TsfApplication (was ${app.javaClass.name})",
            com.tsf.music.TsfApplication::class.java,
            app.javaClass,
        )
    }

    @Test
    fun diContainerResolvesCoreGraphs() {
        // TsfApplication.onCreate has already run by instrumentation time;
        // TsfContainer.get() resolving (not erroring) proves the DI graph
        // initialized on the real runtime, and audioGraph() resolving the
        // concrete TsfAudioGraph proves the core graph is ASSEMBLED — not a
        // hollow container (extend per-graph as the integration lane retires
        // each placeholder; see HANDOFF_LANE_INTEGRATION.md).
        val runtime = runCatching { com.tsf.music.TsfContainer.get() }
        assertTrue(
            "TsfContainer must resolve after TsfApplication.onCreate " +
                "(got ${runtime.exceptionOrNull()?.javaClass?.name})",
            runtime.isSuccess,
        )
        // Blind-Critic round-2: isSuccess alone passes for a hollow container
        // returning a stub object — assert the CONCRETE classes.
        val rt = runtime.getOrNull()
        assertNotNull("TsfContainer.get() must return a non-null Runtime", rt)
        assertEquals(
            "Runtime must be the concrete TsfContainer.Runtime (was ${rt?.javaClass?.name})",
            com.tsf.music.TsfContainer.Runtime::class.java,
            rt?.javaClass,
        )
        val graph = runCatching { com.tsf.music.TsfContainer.audioGraph() }
        assertTrue(
            "TsfContainer.audioGraph() must resolve (got ${graph.exceptionOrNull()?.javaClass?.name})",
            graph.isSuccess,
        )
        val g = graph.getOrNull()
        assertNotNull("audioGraph() must return a non-null graph", g)
        assertEquals(
            "audioGraph() must return the concrete TsfAudioGraph (was ${g?.javaClass?.name})",
            com.tsf.music.TsfAudioGraph::class.java,
            g?.javaClass,
        )
        // Blind-Critic round-11 (P2): concrete holder class identity alone
        // passes for a HOLLOW graph — a TsfAudioGraph constructed around
        // stub/null providers (the #34-class hollow-app bug) stays green if
        // only the holder is checked. Every declared field of the resolved
        // graph must be non-null: a null-provider graph fails HERE.
        // Round-12 (P2): a reflective-access FAILURE on a field counts as a
        // hollow field (the runCatching previously swallowed it silently),
        // Round-17 (P2): the walk covers the SUPERCLASS CHAIN — fields
        // declared on supertypes were never checked, so a graph whose
        // providers live in a base class passed hollow. Each field's RUNTIME
        // class is also asserted concrete (non-interface, non-abstract):
        // a stub/no-op implementation class satisfies null-checks but not
        // concreteness.

        val hollow = mutableListOf<String>()
        var k: Class<*>? = g!!.javaClass
        val seen = mutableSetOf<String>()
        while (k != null) {
            for (f in k.declaredFields) {
                // Round-22 (P2): STATIC/companion/synthetic fields are not
                // provider instances (a Companion field false-failed
                // legitimate graphs); function-typed fields are callbacks,
                // not providers.
                if (java.lang.reflect.Modifier.isStatic(f.modifiers) || f.isSynthetic) continue
                if (!seen.add("${k.name}.${f.name}")) continue
                runCatching {
                    f.isAccessible = true
                    var v = f.get(g)
                    if (v is kotlin.Function<*>) return@runCatching   // callback field — not a provider
                    // Round-18 (P2): FORCE lazy-delegate wrappers — a Lazy
                    // field's initializer never ran otherwise, so a hollow
                    // lazy provider passed as a non-null wrapper.
                    if (v is kotlin.Lazy<*>) v = v.value
                    if (v == null) {
                        hollow.add("${f.name} (null)")
                    } else {
                        val vc = v.javaClass
                        // Round-22 (P2): stub names match on the SIMPLE
                        // name segments (raw \$-containing names false-fail
                        // nested production classes like Graph\$Provider).
                        val simple = vc.simpleName.ifEmpty { vc.name.substringAfterLast('.') }
                        val segs = simple.split(Regex("(?<=[a-z])(?=[A-Z])|_"))
                        // Round-21 (P2): anonymous/synthetic/lambda classes and
                        // NoOp/Empty/Null/Dummy/Placeholder-named stubs fail.
                        if (vc.isInterface || java.lang.reflect.Modifier.isAbstract(vc.modifiers)
                            || vc.isAnonymousClass
                            || simple.startsWith("kotlin.jvm.functions") || simple.contains("Lambda")
                            || segs.any { s -> listOf("Stub", "Fake", "Demo", "Scaffold", "Mock", "NoOp", "Empty", "Null", "Dummy", "Placeholder").any { it == s } }) {
                            hollow.add("${f.name} (${vc.name} is not a concrete production provider class)")
                        }
                    }
                }.onFailure { hollow.add("${f.name} (reflective access failed: ${it.javaClass.simpleName})") }
            }
            k = k.superclass
        }
        assertTrue(
            "TsfAudioGraph fields must be non-null CONCRETE implementations (hollow graph: ${hollow.joinToString()})",
            hollow.isEmpty(),
        )
    }

    @Test
    fun playbackServiceBindsOnRealMediaFramework() {
        // #37-class lock: the declared PlaybackService (a Media3
        // MediaSessionService) must resolve and bind on the real platform.
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val intent = android.content.Intent(context, com.tsf.music.core.audio.PlaybackService::class.java)
        // Blind-Critic round-10 (P1): a correctly wired Media3
        // MediaSessionService returns its session binder ONLY for the
        // SERVICE_INTERFACE action; an action-less component bind falls
        // through to a null binder and fails this smoke on latch grounds
        // rather than real binding failure. Set the real action.
        intent.action = androidx.media3.session.MediaSessionService.SERVICE_INTERFACE
        val resolved = context.packageManager.resolveService(
            intent, android.content.pm.PackageManager.GET_SERVICES
        )
        assertNotNull(
            "PlaybackService must resolve from the real package manager " +
                "(manifest binding is part of the wiring contract)",
            resolved
        )
        // Binding proof (Blind-Critic round-3): a REAL bindService with a
        // ServiceConnection latch — start+stop raced onCreate and proved
        // nothing about binding. A service that crashes in onCreate, or
        // returns a null binder, fails HERE.
        val latch = java.util.concurrent.CountDownLatch(1)
        var gotBinder: android.os.IBinder? = null
        val connection = object : android.content.ServiceConnection {
            override fun onServiceConnected(name: android.content.ComponentName, binder: android.os.IBinder) {
                gotBinder = binder
                latch.countDown()
            }
            override fun onServiceDisconnected(name: android.content.ComponentName) {}
        }
        try {
            val bindingOk = context.bindService(intent, connection, android.content.Context.BIND_AUTO_CREATE)
            assertTrue("bindService must accept the PlaybackService intent", bindingOk)
            assertTrue(
                "service connection must be delivered within 10s",
                latch.await(10, java.util.concurrent.TimeUnit.SECONDS),
            )
            assertNotNull("a real binder must be delivered on connect", gotBinder)
            // Round-12 (P2): a non-null binder that is not an android.os.Binder must fail — a stub onBind returning
            // a dummy object passes a non-null check while proving nothing about the media session.
            assertTrue(
                "the delivered binder must be a real android.os.Binder for the SERVICE_INTERFACE action " +
                    "(was ${gotBinder?.javaClass?.name})",
                gotBinder is android.os.Binder,
            )
            // Round-13 (P3): the binder's interface descriptor must carry the
            // Media3 session identity — a plain `object : Binder() {}` dummy
            // from a stub onBind passes the type check while proving nothing.
            // (If the media3 version changes its descriptor, the R2 smoke
            // calibration updates this string.)
            val descriptor = runCatching { gotBinder!!.interfaceDescriptor }.getOrNull()
            assertTrue(
                "binder interfaceDescriptor must carry the media3 session identity " +
                    "(was ${descriptor?.take(80)})",
                descriptor?.contains("media3", ignoreCase = true) == true,
            )
        } finally {
            runCatching { context.unbindService(connection) }
        }
    }
}
