package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.ui.theme.OpenPickleTheme
import kotlinx.coroutines.test.StandardTestDispatcher
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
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

/** 설정의 줄이 서버의 답에 따라 보이는지. 규칙은 HTTPS 로만 읽어, 서버를 켜지 않고 답을 바로 돌려준다. */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class SettingsSheetsTest {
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

    /** 규칙의 목록에만 [rules] 로 답하는 서버의 설정을 연다. 맡긴 일을 읽는 연결은 바로 거절된다. */
    private fun open(rules: Int) {
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            val code = if (chain.request().url.encodedPath.endsWith("/rules")) rules else 200
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(code).message("fixture")
                .body("""{"items":[]}""".toResponseBody("application/json".toMediaType())).build()
        }.build()
        val saved = ConnectionSettings("https://127.0.0.1:1", "fixture-only")
        compose.setContent {
            OpenPickleTheme { SettingsSheets(SettingsPage.Home, saved, {}, {}, {}, {}, http) {} }
        }
    }

    private fun count(text: String) = compose.onAllNodes(hasText(text)).fetchSemanticsNodes().size

    @Test
    fun `규칙이 없던 때의 서버면 규칙 줄이 없다`() {
        open(rules = 404)
        compose.waitUntil("규칙 줄이 사라짐", 20_000) { count("스케줄") == 1 && count("규칙") == 0 }
        assertTrue("기억 줄은 그대로다", count("기억") == 1)
    }

    @Test
    fun `규칙을 읽지 못한 것뿐이면 줄을 숨기지 않는다`() {
        open(rules = 500)
        compose.waitUntil("다른 줄을 읽음", 20_000) { count("없음") == 3 }
        assertTrue("규칙 줄은 그대로다", count("규칙") == 1)
    }
}
