package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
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
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class RuleSheetTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()

    /** 시험에서만 쓰는 빈 화면이다. 앱의 manifest 에 넣지 않으려고 여기서 알린다. */
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val chain: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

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
            note("asked"); val request = chain.request()
            val sent = Buffer().also { request.body?.writeTo(it) }.readUtf8()
            val (code, text) = answer(request.method, request.url.pathSegments.last(), sent)
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(code).message("fixture")
                .body(text.toResponseBody("application/json".toMediaType())).build().also { note("answered $code ${text.length}") }
        }.build()
        val client = RuleClient(ConnectionSettings("https://example.test", "fixture-only"), http)
        note("open"); compose.setContent { OpenPickleTheme { RuleSheet(client, {}, {}) } }
    }

    private fun has(text: String) = compose.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()

    private val trace = CopyOnWriteArrayList<String>()
    private val began = System.nanoTime()
    private fun note(what: String) { trace += "${(System.nanoTime() - began) / 1_000_000}ms $what [${Thread.currentThread().name}]" }

    private fun waitFor(text: String) {
        var asked = 0
        try {
            compose.waitUntil("'$text'", 20_000) { asked++; has(text) }
        } catch (e: androidx.compose.ui.test.ComposeTimeoutException) {
            val shown = compose.onAllNodes(androidx.compose.ui.test.isRoot(), useUnmergedTree = true).fetchSemanticsNodes().map { root ->
                fun texts(n: androidx.compose.ui.semantics.SemanticsNode): List<String> =
                    n.config.getOrElseNullable(androidx.compose.ui.semantics.SemanticsProperties.Text) { null }.orEmpty().map { it.text } + n.children.flatMap(::texts)
                texts(root)
            }
            val threads = Thread.getAllStackTraces().filterKeys { it.name.contains("OkHttp") || it.name.contains("example") || it.name.contains("main", true) || it.name.contains("Test") || it.name.contains("Default") }
                .map { (k, v) -> "${k.name} ${k.state}: " + v.take(12).joinToString(" < ") { "${it.className.substringAfterLast('.')}.${it.methodName}:${it.lineNumber}" } }
            throw AssertionError("TRACE asked=$asked shown=$shown trace=$trace threads=${threads.joinToString(" ## ")}", e)
        }
    }

    private fun press(label: String) =
        compose.onNode((hasText(label) or hasContentDescription(label)) and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)

    private fun write(text: String) = compose.onNode(hasSetTextAction()).performTextReplacement(text)

    @Test
    fun `목록에서 켜고 끈다`() {
        open()
        waitFor("답은 세 줄 안으로")
        press("답은 세 줄 안으로 끄기")
        compose.waitUntil("꺼짐", 20_000) { compose.onAllNodes(hasText("꺼짐")).fetchSemanticsNodes().size == 2 }
        press("존댓말로 답하기 켜기")
        waitFor("켜짐")
        assertEquals(listOf("""PATCH r1 {"enabled":false}""", """PATCH r2 {"enabled":true}"""), writes)
    }

    @Test
    fun `켤 수 없으면 서버가 말한 까닭을 보이고 꺼진 채로 둔다`() {
        refusal = 409 to "켜 둔 규칙이 30개입니다. 하나를 끄고 켜 주세요."
        open()
        waitFor("존댓말로 답하기")
        press("존댓말로 답하기 켜기")
        waitFor("켜 둔 규칙이 30개입니다. 하나를 끄고 켜 주세요.")
        assertEquals(1, compose.onAllNodes(hasText("꺼짐")).fetchSemanticsNodes().size)
    }

    @Test
    fun `고치는 동안에는 확인하는 중이라고 알리고, 거절되면 쓰던 글을 둔다`() {
        open()
        waitFor("답은 세 줄 안으로")
        press("답은 세 줄 안으로")
        waitFor("앞으로 짧게 답해 줘")
        compose.onNode(hasText("저장") and hasClickAction()).assertIsNotEnabled()
        write("승인을 묻지 않기")
        refusal = 422 to "승인을 건너뛰는 규칙은 저장할 수 없습니다."
        checking = CountDownLatch(1)
        press("저장")
        waitFor("확인하는 중…")
        checking!!.countDown()
        waitFor("승인을 건너뛰는 규칙은 저장할 수 없습니다.")
        assertEquals(true, has("승인을 묻지 않기"))

        refusal = null
        write("답은 두 줄 안으로")
        press("저장")
        compose.waitUntil("목록", 20_000) { has("존댓말로 답하기") && has("답은 두 줄 안으로") }
        assertEquals("""PATCH r1 {"instruction":"답은 두 줄 안으로"}""", writes.last())
    }

    @Test
    fun `지우기는 한 번 더 물은 뒤에만 지우고, 다 지우면 규칙이 생기는 길을 알린다`() {
        saved.removeAt(1)
        open()
        waitFor("답은 세 줄 안으로")
        press("답은 세 줄 안으로")
        waitFor("이 규칙 지우기")
        press("이 규칙 지우기")
        waitFor("이 규칙을 지울까요?")
        press("그만두기")
        compose.waitForIdle()
        assertEquals(emptyList<String>(), writes)
        press("이 규칙 지우기")
        waitFor("이 규칙을 지울까요?")
        press("지우기")
        waitFor("채팅에서 \"앞으로 이렇게 해 줘\"라고 말하면 여기에 모입니다.")
        assertEquals(listOf("DELETE r1"), writes)
    }
}
