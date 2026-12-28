package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.VaultInputClient
import com.openpickle.app.data.VaultListClient
import com.openpickle.app.ui.theme.OpenPickleTheme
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
@OptIn(androidx.compose.ui.test.ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class VaultUsesSheetTest {
    private val compose = createAndroidComposeRule<ComponentActivity>(kotlinx.coroutines.test.StandardTestDispatcher())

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
            Thread.sleep(at++ % 13L)
            val history = chain.request().url.encodedPath.endsWith("/uses")
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
                .code(if (history) code else items).message("fixture")
                .body((if (history) uses else """{"items":[]}""").toResponseBody("application/json".toMediaType())).build()
        }.build()
        val client = VaultListClient(ConnectionSettings("https://example.test", "fixture-only"), http)
        val input = VaultInputClient("https://example.test", "fixture-only", http)
        compose.setContent { OpenPickleTheme { VaultSheet(client, input, {}, {}) } }
    }

    private companion object { var at = 0 }

    private fun has(text: String) = compose.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()

    private fun waitFor(text: String) = compose.waitUntil("'$text'", 20_000) { has(text) }

    private fun openUses() {
        waitFor("쓴 기록 보기")
        compose.onNode(hasText("쓴 기록 보기") and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)
    }

    @Test
    fun `0 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `0 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `0 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `0 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `1 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `1 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `1 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `1 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `2 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `2 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `2 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `2 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `3 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `3 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `3 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `3 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `4 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `4 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `4 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `4 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `5 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `5 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `5 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `5 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `6 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `6 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `6 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `6 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `7 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `7 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `7 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `7 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `8 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `8 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `8 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `8 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `9 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `9 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `9 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `9 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `10 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `10 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `10 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `10 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `11 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `11 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `11 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `11 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `12 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `12 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `12 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `12 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `13 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `13 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `13 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `13 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `14 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `14 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `14 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `14 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `15 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `15 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `15 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `15 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `16 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `16 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `16 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `16 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `17 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `17 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `17 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `17 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `18 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `18 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `18 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `18 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `19 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `19 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `19 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `19 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `20 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `20 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `20 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `20 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `21 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `21 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `21 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `21 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `22 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `22 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `22 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `22 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `23 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `23 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `23 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `23 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }

    @Test
    fun `24 항목을 모두 지웠어도 언제 어느 사이트에 무엇을 넣었는지 보인다`() {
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
    fun `24 쓴 적이 없으면 그렇다고 한다`() {
        open(200, """{"items":[]}""")
        openUses()
        waitFor("아직 쓴 적이 없습니다.")
    }

    @Test
    fun `24 기록을 읽지 못하면 쓴 적이 없다고 하지 않는다`() {
        open(500, "{}")
        openUses()
        waitFor("쓴 기록을 확인하지 못했습니다.")
        assertFalse(has("아직 쓴 적이 없습니다."))
    }

    @Test
    fun `24 볼트를 쓸 수 없으면 기록을 여는 단추가 없다`() {
        open(200, """{"items":[]}""", items = 404)
        waitFor("이 서버에서 볼트를 사용할 수 없습니다.")
        assertFalse(has("쓴 기록 보기"))
    }
}
