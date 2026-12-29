package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.ExperimentalTestApi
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
import java.io.IOException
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
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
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
class RuleSheetTest {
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
    val chain: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private val saved = CopyOnWriteArrayList(listOf(rule("r1", "답은 세 줄 안으로", "앞으로 짧게 답해 줘", true), rule("r2", "존댓말로 답하기", "", false)))
    private val writes = CopyOnWriteArrayList<String>()
    @Volatile private var refusal: Pair<Int, String>? = null
    @Volatile private var checking: CountDownLatch? = null

    /** 쓰기의 답을 잃는다. true 면 서버는 바꾼 뒤다. */
    @Volatile private var lost: Boolean? = null

    /** 목록의 답을 붙잡는다. 화면을 기다리는 20초보다 오래 붙잡아, 답이 오기 전에 보인 글만 본 것으로 친다. */
    @Volatile private var listing: CountDownLatch? = null
    @Volatile private var listFails = false

    private fun rule(id: String, instruction: String, said: String, enabled: Boolean) = JsonObject(
        mapOf(
            "id" to JsonPrimitive(id), "instruction" to JsonPrimitive(instruction),
            "said" to JsonPrimitive(said), "enabled" to JsonPrimitive(enabled),
        ),
    )

    private fun answer(method: String, id: String, body: String): Pair<Int, String> {
        if (method == "GET") {
            listing?.await(90, TimeUnit.SECONDS)
            return if (listFails) 500 to "" else 200 to """{"items":$saved}"""
        }
        writes += "$method $id $body".trim()
        if (lost == false) throw IOException("fixture")
        checking?.await(20, TimeUnit.SECONDS)
        refusal?.let { return it.first to """{"error":{"message":"${it.second}"}}""" }
        val at = saved.indexOfFirst { it.getValue("id").jsonPrimitive.content == id }
        if (at < 0) return 404 to """{"error":{"message":"rule not found"}}"""
        if (method == "DELETE") return (204 to "").also { saved.removeAt(at) }
        saved[at] = JsonObject(saved[at] + Json.parseToJsonElement(body).jsonObject)
        if (lost == true) throw IOException("fixture")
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
        compose.setContent { OpenPickleTheme { RuleSheet(client, {}, {}) } }
    }

    private fun has(text: String) = compose.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()

    private fun waitFor(text: String) = compose.waitUntil("'$text'", 20_000) { has(text) }

    private fun waitForButton(label: String) = compose.waitUntil("'$label' 버튼", 20_000) {
        compose.onAllNodes(hasContentDescription(label) and hasClickAction()).fetchSemanticsNodes().isNotEmpty()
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
    fun `답을 잃으면 새로 읽은 목록을 보고 바뀌었는지 알린다`() {
        open()
        waitFor("답은 세 줄 안으로")
        // 서버에서는 꺼졌다. 목록이 오면 옛 글을 지운다. 남겨 두면 그 글을 믿고 [켜기]를 눌러 도로 켠다.
        lost = true
        val held = CountDownLatch(1)
        listing = held
        press("답은 세 줄 안으로 끄기")
        // 목록이 오기 전에도 바로 알린다. 그때 다시 눌러도 같은 "꺼라"가 간다.
        waitFor("바뀌었는지 확인하지 못했습니다")
        assertEquals(1, held.count)
        assertTrue(compose.onAllNodes(hasContentDescription("답은 세 줄 안으로 끄기")).fetchSemanticsNodes().isNotEmpty())
        held.countDown()
        waitForButton("답은 세 줄 안으로 켜기")
        compose.waitUntil("옛 글이 사라진다", 20_000) { !has("바뀌었는지 확인하지 못했습니다") }
        assertFalse(has("바뀌지 않았습니다"))
        // 서버에서는 그대로다. 다시 누르면 같은 것을 보낸다.
        lost = false
        press("존댓말로 답하기 켜기")
        waitFor("바뀌지 않았습니다. 다시 눌러 주세요.")
        lost = null
        press("존댓말로 답하기 켜기")
        waitForButton("존댓말로 답하기 끄기")
        assertFalse(has("바뀌지 않았습니다"))
        assertEquals(listOf("""PATCH r1 {"enabled":false}""", """PATCH r2 {"enabled":true}""", """PATCH r2 {"enabled":true}"""), writes)
    }

    @Test
    fun `목록도 읽지 못하면 모른다고 두고, 새로고침해 읽은 뒤에 알린다`() {
        open()
        waitFor("답은 세 줄 안으로")
        lost = false
        listFails = true
        press("답은 세 줄 안으로 끄기")
        waitFor("규칙을 확인하지 못했습니다")
        assertTrue(has("바뀌었는지 확인하지 못했습니다"))
        listFails = false
        press("새로고침")
        waitFor("바뀌지 않았습니다. 다시 눌러 주세요.")
        assertTrue(has("답은 세 줄 안으로"))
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
    fun `꺼 둔 규칙을 고칠 때는 켜야 지킨다고 알리고, 저장해도 꺼진 채로 둔다`() {
        open()
        waitFor("존댓말로 답하기")
        press("존댓말로 답하기")
        waitFor("이 규칙 지우기")
        assertEquals(true, has("목록에서 켜야 비서가 이대로 합니다."))
        assertEquals(false, has("다음 답부터"))
        write("존댓말로 짧게 답하기")
        press("저장")
        waitFor("꺼짐")
        assertEquals(true, has("존댓말로 짧게 답하기"))
        assertEquals(1, compose.onAllNodes(hasText("꺼짐")).fetchSemanticsNodes().size)
        assertEquals(listOf("""PATCH r2 {"instruction":"존댓말로 짧게 답하기"}"""), writes)

        press("답은 세 줄 안으로")
        waitFor("비서가 다음 답부터 이대로 합니다.")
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
