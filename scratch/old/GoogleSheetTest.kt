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
import com.openpickle.app.data.ConnectorClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import kotlinx.coroutines.test.StandardTestDispatcher
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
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

/** Google 연결 시트에서 무엇이 빠졌는지 보고 다시 연결하는 일. */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class GoogleSheetTest {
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

    private val link = "https://example.test/api/v1/connectors/google/start?state=fixture"

    /** 연결 상태는 HTTPS 로만 읽으므로, 서버를 켜지 않고 답을 바로 돌려준다. */
    private fun open(vararg missing: String) {
        val scopes = missing.joinToString { "\"https://www.googleapis.com/auth/$it\"" }
        val status = """{"items":[{"name":"google","configured":true,"connected":true,"account":"me@example.com","missing_scopes":[$scopes],"connected_at":"2026-12-27T00:00:00Z"}]}"""
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            val body = if (chain.request().method == "POST") """{"url":"$link","expires_at":"2026-12-28T00:10:00Z"}""" else status
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("fixture")
                .body(body.toResponseBody("application/json".toMediaType())).build()
        }.build()
        val client = ConnectorClient(ConnectionSettings("https://example.test", "fixture-only"), http)
        compose.setContent { OpenPickleTheme { GoogleSheet(client, {}, {}) } }
        waitFor("me@example.com")
    }

    private fun has(text: String) = compose.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()

    private fun waitFor(text: String) = compose.waitUntil("'$text'", 20_000) { has(text) }

    @Test
    fun `드라이브만 빠졌으면 나머지는 된다고 알리고, 다시 연결하면 브라우저를 연다`() {
        open("drive.readonly")
        assertTrue(has("드라이브 파일 보기"))
        assertTrue(has("일정, 메일, 할 일은 지금도 됩니다."))
        compose.onNode(hasText("다시 연결하기") and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)
        waitFor("브라우저에서 동의를 마치고 돌아오세요.")
        assertEquals(link, shadowOf(compose.activity).nextStartedActivity.dataString)
    }

    @Test
    fun `다른 권한이 빠졌으면 지금도 된다고 하지 않는다`() {
        open("calendar.events", "drive.readonly")
        assertTrue(has("일정 보기와 고치기, 드라이브 파일 보기"))
        assertFalse(has("지금도 됩니다"))
        assertTrue(has("다시 연결하기"))
    }

    @Test
    fun `빠진 것이 없으면 다시 연결하는 단추가 없다`() {
        open()
        assertFalse(has("빠진 권한"))
        assertFalse(has("다시 연결하기"))
    }
}
