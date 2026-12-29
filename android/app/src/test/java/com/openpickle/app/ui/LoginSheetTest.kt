package com.openpickle.app.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.ComponentName
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.platform.LocalTextToolbar
import androidx.compose.ui.platform.TextToolbar
import androidx.compose.ui.platform.TextToolbarStatus
import androidx.compose.ui.semantics.SemanticsActions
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
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
class LoginSheetTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()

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
    private var code = 200
    private val http = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        sent += "${request.url.pathSegments.last()} " + Buffer().also { request.body!!.writeTo(it) }.readUtf8()
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(code).message("fixture")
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
    fun `인증 앱 설정 키를 적으면 코드도 넣는다고 알리고 함께 저장한다`() {
        open(login)
        val also = "이어서 인증번호를 물으면 이 키로 만든 인증 앱 코드도 넣습니다"
        compose.onNode(hasText("중요한 계정은 적지 않는 편이 좋습니다", substring = true)).assertExists()
        compose.onAllNodesWithText(also, substring = true).assertCountEquals(0)
        field("아이디 또는 이메일").performTextInput("fixture-user")
        field("비밀번호").performTextInput("fixture-password")
        field("인증 앱 설정 키 (선택)").performTextInput(" FIXTUREKEY ")
        compose.onAllNodesWithText("FIXTUREKEY", substring = true).assertCountEquals(0)
        compose.onNodeWithText("'저장하고 로그인'을 누르면 저장한 뒤 바로 ${login.action}. $also").assertExists()
        button("저장하고 로그인").press()
        waitForSent()
        assertEquals(
            Json.parseToJsonElement("""{"username":"fixture-user","password":"fixture-password","totp":"FIXTUREKEY","log_in":true}"""),
            Json.parseToJsonElement(sent.first().substringAfter(" ")),
        )
    }

    @Test
    fun `저장해 둔 키로 넣는다고 서버가 적었으면 다시 적지 않는다`() {
        val action = "${login.action}. 이어서 인증번호를 물으면 저장해 둔 키로 만든 인증 앱 코드도 넣습니다"
        open(login.copy(itemLabel = "naver.com", action = action))
        field("인증 앱 설정 키 (선택)").performTextInput("FIXTUREKEY")
        compose.onNodeWithText("'저장하고 로그인'을 누르면 저장한 뒤 바로 $action").assertExists()
    }

    @Test
    fun `인증 앱 설정 키 칸에만 붙여넣을 수 있고 복사는 어디서도 못한다`() {
        val menus = mutableListOf<List<Boolean>>()
        val system = object : TextToolbar {
            override val status = TextToolbarStatus.Hidden
            override fun hide() = Unit
            override fun showMenu(
                rect: Rect, onCopyRequested: (() -> Unit)?, onPasteRequested: (() -> Unit)?,
                onCutRequested: (() -> Unit)?, onSelectAllRequested: (() -> Unit)?,
            ) {
                menus += listOf(onCopyRequested, onPasteRequested, onCutRequested).map { it != null }
            }
        }
        compose.setContent {
            OpenPickleTheme {
                CompositionLocalProvider(LocalTextToolbar provides system) {
                    WithoutClipboard {
                        Column {
                            TotpKeyField("fixture", {}, enabled = true)
                            SheetField("fixture", {}, "비밀번호")
                        }
                    }
                }
            }
        }
        RuntimeEnvironment.getApplication().getSystemService(ClipboardManager::class.java)
            .setPrimaryClip(ClipData.newPlainText("", "fixture"))
        for (label in listOf("비밀번호", "인증 앱 설정 키 (선택)")) {
            field(label).performSemanticsAction(SemanticsActions.OnLongClick)
            compose.waitForIdle()
            if (label == "비밀번호") assertTrue(menus.isEmpty())
        }
        assertTrue(menus.isNotEmpty())
        assertEquals(setOf(listOf(false, true, false)), menus.toSet())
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

    private val card = LoginRequest(
        "lgn_1", "shop.example", "pay.shop.example", "waiting", expires,
        action = "'카드번호', '월', '년' 칸에 넣습니다. 버튼은 누르지 않습니다", kind = "card",
    )

    @Test
    fun `결제 카드는 번호와 유효기간만 적고 칸에 넣기까지만 맡긴다`() {
        val logins = open(card)
        reply = """{"id":"lgn_1","kind":"card","site":"shop.example","host":"shop.example","status":"saved","log_in":true,"expires_at":"$expires"}"""
        assertTrue(isSecure())
        compose.onNodeWithText("카드 저장").assertExists()
        compose.onNodeWithText("지금 열린 주소 pay.shop.example").assertExists()
        compose.onNodeWithText("'저장하고 넣기'를 누르면 저장한 뒤 바로 ${card.action}").assertExists()
        compose.onNode(hasText("CVC는 저장하지 않으니 결제할 때 직접 적어 주세요.", substring = true)).assertExists()
        compose.onAllNodes(hasSetTextAction()).assertCountEquals(4)
        val go = button("저장하고 넣기")
        for ((label, value) in listOf("카드 번호" to "4111 1111 1111 1111", "만료 월" to "8", "만료 연도" to "39")) {
            go.assertIsNotEnabled()
            field(label).performTextInput(value)
            compose.onAllNodesWithText(value).assertCountEquals(0)
        }
        go.press()
        compose.waitUntil(5_000) { logins.opened == null }
        val (what, body) = sent.single().split(" ", limit = 2)
        assertEquals("save", what)
        assertEquals(
            Json.parseToJsonElement("""{"number":"4111 1111 1111 1111","exp_month":"8","exp_year":"39","log_in":true}"""),
            Json.parseToJsonElement(body),
        )
    }

    @Test
    fun `가려져 보이지 않는 카드 번호를 잘못 적은 것 같으면 알리고 막지는 않는다`() {
        open(card)
        val doubt = "잘못 적은 숫자가 있는 것 같습니다. 한 번 더 확인해 주세요"
        field("만료 월").performTextInput("8")
        field("만료 연도").performTextInput("39")
        field("카드 번호").performTextInput("411111111111111")
        compose.onAllNodesWithText(doubt).assertCountEquals(0)
        field("카드 번호").performTextInput("2")
        compose.onNodeWithText(doubt).assertExists()
        button("저장하고 넣기").assertIsEnabled()
        for ((number, wrong) in listOf("378282246310005" to false, "378282246310006" to true, "5555 5555 5555 4444" to false)) {
            assertEquals(number, wrong, cardNumberLooksWrong(number))
        }
    }

    @Test
    fun `저장한 카드는 적은 값만 바꾼다`() {
        open(card.copy(itemLabel = "내 카드", action = null))
        compose.onNodeWithText("저장한 카드 고치기").assertExists()
        button("저장만 하기").assertIsNotEnabled()
        field("만료 연도").performTextInput("2041")
        button("저장만 하기").press()
        waitForSent()
        assertEquals("""save {"exp_year":"2041","log_in":false}""", sent.single())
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

    @Test
    fun `저장해 둔 인증 앱 설정 키만 지울 수 있다`() {
        reply = """{"id":"vlt_1","kind":"login"}"""
        val item = VaultItem("vlt_1", "login", "cgv-main", listOf("cgv.co.kr"), fields = listOf("password", "totp", "username"))
        compose.setContent {
            OpenPickleTheme { VaultInputDialog(VaultInputClient("https://example.test", "fixture-only", http), item) {} }
        }
        field("인증 앱 설정 키").performTextInput("FIXTUREKEY")
        button("저장해 둔 설정 키 지우기").press()
        compose.onNodeWithText("저장하면 인증 앱 설정 키를 지웁니다. 그 뒤로는 인증번호를 직접 넣습니다.").assertExists()
        button("설정 키를 지우지 않기").press()
        button("저장해 둔 설정 키 지우기").press()
        button("볼트에 저장").press()
        compose.waitUntil(5_000) { compose.onAllNodesWithText("볼트에 저장했습니다.").fetchSemanticsNodes().isNotEmpty() }
        assertEquals("""vlt_1 {"fields":{},"remove":["totp"]}""", sent.single())
        compose.onAllNodesWithText("저장해 둔 설정 키 지우기").assertCountEquals(0)
    }

    @Test
    fun `읽을 수 없는 설정 키면 까닭을 알린다`() {
        code = 422
        reply = """{"error":{"code":"validation_error","details":{"errors":[{"type":"totp_key","loc":["body"],"msg":"fixture"}]}}}"""
        val item = VaultItem("vlt_1", "login", "cgv-main", listOf("cgv.co.kr"))
        compose.setContent {
            OpenPickleTheme { VaultInputDialog(VaultInputClient("https://example.test", "fixture-only", http), item) {} }
        }
        compose.onAllNodesWithText("저장해 둔 설정 키 지우기").assertCountEquals(0)
        field("인증 앱 설정 키").performTextInput("123456")
        button("볼트에 저장").press()
        compose.waitUntil(5_000) {
            compose.onAllNodesWithText("인증 앱 설정 키로 읽을 수 없어", substring = true).fetchSemanticsNodes().isNotEmpty()
        }
        button("볼트에 저장").assertIsEnabled()
    }
}
