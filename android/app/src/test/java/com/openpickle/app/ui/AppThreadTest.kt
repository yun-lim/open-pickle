package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.activity.compose.setContent
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.semantics.SemanticsActions
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.RuleClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode

/** 규칙 시트에서 보고, 켜고 끄고, 고치고, 지우는 일. */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class AppThreadTest {
    /** 앱처럼 다른 스레드에서 온 답을 화면 스레드에서 받는다. 기본값이면 답이 온 스레드가 상태를 바꿔, 그리는 중에 온 답이 화면에 나오지 않는다. */
    private val compose = createAndroidComposeRule<ComponentActivity>(StandardTestDispatcher())

    /** 시험에서만 쓰는 빈 화면이다. 앱의 manifest 에 넣지 않으려고 여기서 알린다. */
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val chain = blankActivity

    private val saved = CopyOnWriteArrayList(listOf(rule("r1", "답은 세 줄 안으로", "앞으로 짧게 답해 줘", true), rule("r2", "존댓말로 답하기", "", false)))
    private val writes = CopyOnWriteArrayList<String>()
    @Volatile private var refusal: Pair<Int, String>? = null
    @Volatile private var checking: CountDownLatch? = null

    private fun rule(id: String, instruction: String, said: String, enabled: Boolean) = JsonObject(
        mapOf(
            "id" to JsonPrimitive(id), "instruction" to JsonPrimitive(instruction),
            "said" to JsonPrimitive(said), "enabled" to JsonPrimitive(enabled),
        ),
    )

    private fun answer(method: String, id: String, body: String): Pair<Int, String> {
        if (method == "GET") return 200 to """{"items":$saved}"""
        writes += "$method $id $body".trim()
        checking?.await(20, TimeUnit.SECONDS)
        refusal?.let { return it.first to """{"error":{"message":"${it.second}"}}""" }
        val at = saved.indexOfFirst { it.getValue("id").jsonPrimitive.content == id }
        if (at < 0) return 404 to """{"error":{"message":"rule not found"}}"""
        if (method == "DELETE") return (204 to "").also { saved.removeAt(at) }
        saved[at] = JsonObject(saved[at] + Json.parseToJsonElement(body).jsonObject)
        return 200 to saved[at].toString()
    }

    private fun open() {
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            val request = chain.request()
            val sent = Buffer().also { request.body?.writeTo(it) }.readUtf8()
            val (code, text) = answer(request.method, request.url.pathSegments.last(), sent)
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(code).message("fixture")
                .body(text.toResponseBody("application/json".toMediaType())).build()
        }.build()
        val client = RuleClient(ConnectionSettings("https://example.test", "fixture-only"), http)
        val screen = org.robolectric.Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val threads = CopyOnWriteArrayList<String>()
        val watching = androidx.compose.runtime.snapshots.Snapshot.registerGlobalWriteObserver {
            if ((it as? androidx.compose.runtime.State<*>)?.value is com.openpickle.app.data.RuleListState) threads += Thread.currentThread().name
        }
        with(screen.get()) { setContent { OpenPickleTheme { RuleSheet(client, {}, {}) } } }
        val until = System.nanoTime() + 20_000_000_000
        while (threads.isEmpty() && System.nanoTime() < until) { shadowOf(android.os.Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(16)); Thread.sleep(2) }
        watching.dispose(); screen.close()
        println("RACE app writes on $threads")
        assertEquals(listOf("SDK 34 Main Thread"), threads.map { it.substringBefore(" @") })
    }

    private fun has(text: String) = compose.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()

    private fun waitFor(text: String) = compose.waitUntil("'$text'", 20_000) { has(text) }

    private fun press(label: String) =
        compose.onNode((hasText(label) or hasContentDescription(label)) and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)

    private fun write(text: String) = compose.onNode(hasSetTextAction()).performTextReplacement(text)

    @Test fun t00() = open()
    @Test fun t01() = open()
    @Test fun t02() = open()
    @Test fun t03() = open()
    @Test fun t04() = open()
    @Test fun t05() = open()
    @Test fun t06() = open()
    @Test fun t07() = open()
    @Test fun t08() = open()
    @Test fun t09() = open()
    @Test fun t10() = open()
    @Test fun t11() = open()
    @Test fun t12() = open()
    @Test fun t13() = open()
    @Test fun t14() = open()
    @Test fun t15() = open()
    @Test fun t16() = open()
    @Test fun t17() = open()
    @Test fun t18() = open()
    @Test fun t19() = open()
}
