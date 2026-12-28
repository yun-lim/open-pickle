package com.openpickle.app.ui

import android.content.ComponentName
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.SemanticsNodeInteraction
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextInput
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.LoginClient
import com.openpickle.app.data.LoginRequest
import com.openpickle.app.data.VaultInputClient
import com.openpickle.app.data.VaultItem
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.time.Instant
import java.util.concurrent.CopyOnWriteArrayList
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.serialization.json.Json
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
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
import org.robolectric.shadows.ShadowDialog

/** 로그인 카드의 시트와 볼트 항목 고치기. 암호화는 쓰지 않으므로 끈다. 켜 두면 arm64 리눅스에서 시작하지 못한다. */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
class LoginSheetTest {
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
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private val sent = CopyOnWriteArrayList<String>()
    private var reply = "{}"
    private val http = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        sent += "${request.url.pathSegments.last()} " + Buffer().also { request.body!!.writeTo(it) }.readUtf8()
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(200).message("fixture")
            .body(reply.toResponseBody()).build()
    }.build()
    private val expires = Instant.now().plusSeconds(600).toString()
    private val login = LoginRequest(
        "lgn_1", "naver.com", "nid.naver.com", "waiting", expires,
        action = "'아이디', '비밀번호' 칸에 넣고 '로그인' 을(를) 누릅니다",
    )

    private fun button(text: String) = compose.onNode(hasText(text) and hasClickAction())
    private fun SemanticsNodeInteraction.press() = performSemanticsAction(SemanticsActions.OnClick)
    private fun field(label: String) = compose.onNode(hasText(label) and hasSetTextAction())

    private fun open(login: LoginRequest): LoginCards {
        val logins = LoginCards(LoginClient(ConnectionSettings("https://example.test", "fixture-only"), http), mutableStateOf("lgn_1"), {})
        logins.update(login)
        compose.setContent { OpenPickleTheme { LoginSheet(logins) } }
        compose.waitForIdle()
        return logins
    }

    private fun waitForSent() = compose.waitUntil(5_000) { sent.isNotEmpty() }

    private fun isSecure(): Boolean {
        val flags = ShadowDialog.getLatestDialog().window!!.attributes.flags
        return flags and WindowManager.LayoutParams.FLAG_SECURE != 0
    }

    @Test
    fun `사이트와 할 일을 보고 적은 값을 한 번에 저장하고 로그인한다`() {
        val logins = open(login)
        reply = """{"id":"lgn_1","site":"naver.com","host":"nid.naver.com","status":"saved","log_in":true,"expires_at":"$expires"}"""
        assertTrue(isSecure())
        compose.onNodeWithText("naver.com").assertExists()
        compose.onNodeWithText("지금 열린 주소 nid.naver.com").assertExists()
        compose.onNodeWithText("'저장하고 로그인'을 누르면 저장한 뒤 바로 ${login.action}").assertExists()
        button("저장하고 로그인").assertIsNotEnabled()
        field("아이디 또는 이메일").performTextInput("fixture-user")
        button("저장하고 로그인").assertIsNotEnabled()
        field("비밀번호").performTextInput("fixture-password")
        compose.onAllNodesWithText("fixture-password").assertCountEquals(0)
        button("저장하고 로그인").press()
        compose.waitUntil(5_000) { logins.opened == null }
        val (what, body) = sent.single().split(" ", limit = 2)
        assertEquals("save", what)
        assertEquals(
            Json.parseToJsonElement("""{"username":"fixture-user","password":"fixture-password","log_in":true}"""),
            Json.parseToJsonElement(body),
        )
    }

    @Test
    fun `저장만 하면 로그인까지 맡기지 않는다`() {
        open(login)
        field("아이디 또는 이메일").performTextInput("fixture-user")
        field("비밀번호").performTextInput("fixture-password")
        button("저장만 하기").press()
        waitForSent()
        assertTrue(sent.first().contains(""""log_in":false"""))
    }

    @Test
    fun `다른 주소면 경고하고 저장만 할 수 있다`() {
        open(login.copy(itemLabel = "naver.com", action = null, caution = "저장한 곳(nid.naver.com)과 다른 주소입니다"))
        compose.onNodeWithText("저장한 곳(nid.naver.com)과 다른 주소입니다").assertExists()
        compose.onAllNodesWithText("저장하고 로그인").assertCountEquals(0)
        button("저장만 하기").assertIsNotEnabled()
        field("비밀번호").performTextInput("fixture-password")
        button("저장만 하기").assertIsEnabled()
    }

    @Test
    fun `사이트가 빈 카드에는 사이트도 적어 저장만 한다`() {
        val note = "Google로 계속하기는 막힙니다. 그 사이트의 아이디와 비밀번호를 적어 주세요."
        val logins = open(login.copy(site = null, host = null, action = null, note = note))
        reply = """{"id":"lgn_1","site":"github.com","host":null,"status":"saved","log_in":false,"expires_at":"$expires"}"""
        compose.onAllNodesWithText("저장하지 않고 직접 로그인").assertCountEquals(0)
        compose.onNodeWithText("Google로 계속하기는 막힙니다. 그 사이트의 아이디와 비밀번호를 적어 주세요.").assertExists()
        field("아이디 또는 이메일").performTextInput("fixture-user")
        field("비밀번호").performTextInput("fixture-password")
        button("저장만 하기").assertIsNotEnabled()
        field("사이트 주소").performTextInput(" github.com ")
        button("저장만 하기").press()
        compose.waitUntil(5_000) { logins.opened == null }
        assertEquals(
            Json.parseToJsonElement("""{"site":"github.com","username":"fixture-user","password":"fixture-password","log_in":false}"""),
            Json.parseToJsonElement(sent.single().substringAfter(" ")),
        )
    }

    @Test
    fun `Google 에 로그인할 때는 Google 로 계속하지 말라고 적지 않는다`() {
        open(login.copy(site = "google.com", host = "accounts.google.com"))
        compose.onAllNodesWithText("Google로 계속하기", substring = true).assertCountEquals(0)
    }

    @Test
    fun `값을 적지 않아도 직접 로그인할 수 있다`() {
        open(login)
        button("저장하지 않고 직접 로그인").press()
        waitForSent()
        assertEquals("""finish {"result":"direct"}""", sent.first())
    }

    @Test
    fun `시간이 지난 카드에는 적을 수 없다`() {
        open(login.copy(expiresAt = Instant.now().minusSeconds(1).toString()))
        compose.onNodeWithText("시간이 지났거나 이미 끝난 로그인 카드입니다.").assertExists()
        button("저장하지 않고 직접 로그인").assertIsNotEnabled()
    }

    @Test
    fun `저장한 항목은 이름과 호스트를 보여 주고 적은 값만 바꾼다`() {
        reply = """{"id":"vlt_1","kind":"login"}"""
        val item = VaultItem("vlt_1", "login", "cgv-main", listOf("cgv.co.kr"))
        compose.setContent {
            OpenPickleTheme { VaultInputDialog(VaultInputClient("https://example.test", "fixture-only", http), item) {} }
        }
        assertTrue(isSecure())
        compose.onNodeWithText("cgv-main").assertExists()
        compose.onNodeWithText("cgv.co.kr").assertExists()
        assertNotEquals(0, compose.onAllNodesWithText("비밀번호").fetchSemanticsNodes().size)
        button("볼트에 저장").press()
        compose.onNodeWithText("바꿀 값을 적어 주세요.").assertExists()
        assertTrue(sent.isEmpty())
        field("비밀번호").performTextInput("fixture-new")
        button("볼트에 저장").press()
        compose.waitUntil(5_000) { compose.onAllNodesWithText("볼트에 저장했습니다.").fetchSemanticsNodes().isNotEmpty() }
        assertEquals("""vlt_1 {"fields":{"password":"fixture-new"}}""", sent.single())
    }
}
