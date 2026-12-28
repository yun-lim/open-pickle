package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.VaultInputClient
import com.openpickle.app.data.VaultListClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import kotlinx.coroutines.test.StandardTestDispatcher
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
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

/** 볼트 시트에서 카드와 계정을 쓴 기록을 여는 일. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class VaultUsesSheetTest {
    /** 기본 규칙은 답이 온 HTTP 스레드에서 화면의 값을 바꿔, 바뀐 것을 가끔 놓친다. */
    @OptIn(ExperimentalTestApi::class)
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

    /** 볼트는 HTTPS 로만 읽으므로, 서버를 켜지 않고 답을 바로 돌려준다. 저장한 항목은 없다. */
    private fun open(code: Int, uses: String, items: Int = 200) {
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            val history = chain.request().url.encodedPath.endsWith("/uses")
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
                .code(if (history) code else items).message("fixture")
                .body((if (history) uses else """{"items":[]}""").toResponseBody("application/json".toMediaType())).build()
        }.build()
        val client = VaultListClient(ConnectionSettings("https://example.test", "fixture-only"), http)
        val input = VaultInputClient("https://example.test", "fixture-only", http)
        compose.setContent { OpenPickleTheme { VaultSheet(client, input, {}, {}) } }
    }

    private fun has(text: String) = compose.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()

    private fun waitFor(text: String) = compose.waitUntil("'$text'", 20_000) { has(text) }

    private fun openUses() {
        waitFor("쓴 기록 보기")
        compose.onNode(hasText("쓴 기록 보기") and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)
    }

    @Test
    fun `항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
        open(200, """{"items":[
            {"item_id":"v1","label":"신한 카드","host":"pay.shop.example","fields":["number","exp_month"],"used_at":"2025-12-27T00:00:00Z"},
            {"item_id":"v2","label":null,"host":"nid.naver.com","fields":["username","password"],"used_at":"2025-12-26T00:00:00Z"}]}""")
        waitFor("저장한 항목이 없습니다.")
        openUses()
        waitFor("신한 카드")
        for (text in listOf("pay.shop.example", "카드 번호, 만료 월", "2025년 12월", "지운 항목", "nid.naver.com", "로그인 ID, 비밀번호")) {
            assertTrue(text, has(text))
        }
    }

    @Test
    fun `쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }
}
