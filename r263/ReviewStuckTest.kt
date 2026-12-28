package com.openpickle.app.ui

import android.content.ComponentName
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getAllSemanticsNodes
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.AndroidComposeTestRule
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.RuleClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.concurrent.thread
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.test.StandardTestDispatcher
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowDialog

internal class Probe {
    @Volatile var shown = "아직"
    @Volatile var writer = "?"
    private val composing = CountDownLatch(1)
    private val answered = CountDownLatch(1)
    private var first = true

    private suspend fun answer(): String = suspendCancellableCoroutine { waiting ->
        thread(name = "server") {
            composing.await(10, TimeUnit.SECONDS)
            waiting.resume("답이 왔다")
            answered.countDown()
        }
    }

    /** 시트의 창이 처음 그려지는 바로 그때 답이 온다. */
    @Composable
    fun Screen() {
        var state by remember { mutableStateOf<String?>(null) }
        LaunchedEffect(Unit) { answer().let { writer = Thread.currentThread().name; state = it } }
        OpenPickleSheet(onDismiss = {}, actions = {}) {
            val now = state
            shown = now ?: "받는 중"
            Text(shown)
            if (first) {
                first = false
                composing.countDown()
                answered.await(3, TimeUnit.SECONDS)
            }
        }
    }
}

private fun blank() = object : ExternalResource() {
    override fun before() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
    }
}

private fun client(wait: Long, name: String) = RuleClient(
    ConnectionSettings("https://example.test", "fixture-only"),
    OkHttpClient.Builder().addInterceptor { chain ->
        Thread.sleep(wait)
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("fixture")
            .body("""{"items":[{"id":"r","instruction":"$name"}]}""".toResponseBody()).build()
    }.build(),
)

private fun openMany(what: String, compose: AndroidComposeTestRule<*, ComponentActivity>) {
    var round by mutableIntStateOf(0)
    compose.setContent { OpenPickleTheme { key(round) { if (round > 0) RuleSheet(remember { client(round * 3L % 90, "규칙 $round 번") }, {}, {}) } } }
    val stuck = (1..150).filter { n ->
        compose.runOnUiThread { round = n }
        runCatching { compose.waitUntil("규칙", 3_000) { compose.onAllNodes(hasText("규칙 $n 번")).fetchSemanticsNodes().isNotEmpty() } }.isFailure
    }
    println("#### $what 규칙 시트를 150번 열어 멈춘 것 ${stuck.size}번 $stuck")
}

private fun openOnce(what: String, compose: AndroidComposeTestRule<*, ComponentActivity>) {
    val probe = Probe()
    compose.setContent { OpenPickleTheme { probe.Screen() } }
    val seen = runCatching { compose.waitUntil("답", 10_000) { probe.shown == "답이 왔다" } }.isSuccess
    println("#### $what 화면 '${probe.shown}' (10초 안에 바뀜 $seen), 값을 쓴 스레드 '${probe.writer}'")
}

@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class ReviewStuckNowTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    @get:Rule val chain: RuleChain = RuleChain.outerRule(blank()).around(compose)
    @Test fun probe() = openOnce("지금 규칙", compose)
    
}

@OptIn(ExperimentalTestApi::class, ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class ReviewStuckFixedTest {
    private val compose = createAndroidComposeRule<ComponentActivity>(StandardTestDispatcher())
    @get:Rule val chain: RuleChain = RuleChain.outerRule(blank()).around(compose)
    @Test fun probe() = openOnce("StandardTestDispatcher", compose)
    @Test fun many() = openMany("StandardTestDispatcher", compose)
}

/** 시험 규칙 없이 앱과 같은 방식으로 그린다. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
@OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)
class ReviewStuckAppTest {
    @get:Rule val rule = blank()

    @Test
    fun probe() {
        val probe = Probe()
        val activity = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        activity.get().setContent { OpenPickleTheme { probe.Screen() } }
        val until = System.nanoTime() + 10_000_000_000
        while (probe.shown != "답이 왔다" && System.nanoTime() < until) {
            shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS)
            Thread.sleep(2)
        }
        println("#### 앱과 같은 방식 화면 '${probe.shown}', 값을 쓴 스레드 '${probe.writer}', 메인 '${Looper.getMainLooper().thread.name}'")
    }

    /** 앱과 같은 방식으로 규칙 시트를 여러 번 연다. */
    @Test
    fun many() {
        val activity = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        var round by mutableIntStateOf(0)
        activity.get().setContent { OpenPickleTheme { key(round) { if (round > 0) RuleSheet(remember { client(round * 3L % 90, "규칙 $round 번") }, {}, {}) } } }
        fun has(text: String) = ShadowDialog.getShownDialogs().filter { it.isShowing }.mapNotNull { it.window!!.decorView.root() }
            .any { root -> root.semanticsOwner.getAllSemanticsNodes(true).any { n -> n.config.getOrNull(SemanticsProperties.Text).orEmpty().any { it.text == text } } }
        val stuck = (1..150).filter { n ->
            round = n
            val until = System.nanoTime() + 3_000_000_000
            while (!has("규칙 $n 번") && System.nanoTime() < until) { shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS); Thread.sleep(1) }
            !has("규칙 $n 번")
        }
        println("#### 앱과 같은 방식 규칙 시트를 150번 열어 멈춘 것 ${stuck.size}번 $stuck")
    }

    private fun View.root(): RootForTest? = this as? ViewRootForTest
        ?: (this as? ViewGroup)?.run { (0 until childCount).firstNotNullOfOrNull { getChildAt(it).root() } }
}
