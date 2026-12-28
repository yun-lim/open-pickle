package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Surface
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.*
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.time.Instant
import java.util.TimeZone
import java.util.concurrent.TimeUnit
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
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

@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
class LoginShots {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val blank = object : ExternalResource() {
        override fun before() {
            TimeZone.setDefault(TimeZone.getTimeZone("Asia/Seoul"))
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }
    @get:Rule val rules: RuleChain = RuleChain.outerRule(blank).around(compose)

    private val list = """{"items":[
        {"id":"vlt_1","kind":"login","label":"naver.com","domains":["naver.com"],"fields":["password","username"],"login_host":"nid.naver.com","created_at":"2026-12-27T02:00:00Z"},
        {"id":"vlt_2","kind":"card","label":"생활비 카드","domains":["cgv.co.kr"],"fields":["number"],"created_at":"2026-12-26T02:00:00Z"}]}"""
    private val http = OkHttpClient.Builder().addInterceptor { chain ->
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("ok").body(list.toResponseBody()).build()
    }.build()
    private val settings = ConnectionSettings("https://pickle.example.ts.net", "fixture-only")
    private fun login() = LoginRequest(
        "lgn_1", "naver.com", "nid.naver.com", "waiting", Instant.now().plusSeconds(583).toString(),
        action = "'아이디', '비밀번호' 칸에 넣고 '로그인' 을(를) 누릅니다",
    )
    private fun fake() = login().copy(
        site = "rnicrosoft.com", host = "login.rnicrosoft.com",
        caution = "microsoft.com 과 이름이 비슷하지만 다른 사이트입니다",
    )
    private fun moved() = login().copy(
        site = "shop.example", host = "store-b.shop.example", itemLabel = "shop.example", action = null,
        caution = "저장한 곳(store-a.shop.example)과 다른 주소입니다",
    )
    private fun cards(login: LoginRequest) = LoginCards(LoginClient(settings, http), mutableStateOf("lgn_1"), {}).also { it.update(login) }

    private fun type(label: String, text: String) =
        compose.onNode(hasText(label) and hasSetTextAction()).performTextInput(text)

    private fun shoot(name: String, fill: () -> Unit = {}, content: @Composable () -> Unit) {
        val out = File(System.getenv("SHOT_DIR")!!).apply { mkdirs() }
        var look by mutableStateOf<Triple<String, Boolean, Float>?>(null)
        compose.setContent {
            look?.let { (id, dark, scale) ->
                key(id) {
                    CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, scale)) {
                        OpenPickleTheme(dark) { Surface(Modifier.fillMaxSize()) { content() } }
                    }
                }
            }
        }
        for (next in listOf(Triple("light", false, 1f), Triple("dark", true, 1f), Triple("large", false, 2f))) {
            compose.runOnIdle { look = null }
            compose.waitForIdle()
            compose.runOnIdle { look = next }
            repeat(80) { compose.mainClock.advanceTimeByFrame(); shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS) }
            Thread.sleep(300)
            repeat(40) { compose.mainClock.advanceTimeByFrame(); shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS) }
            compose.waitForIdle()
            fill()
            compose.waitForIdle()
            compose.runOnUiThread {
                val base = compose.activity.window.decorView
                val image = Bitmap.createBitmap(base.width, base.height, Bitmap.Config.ARGB_8888)
                val canvas = Canvas(image)
                base.draw(canvas)
                ShadowDialog.getShownDialogs().filter { it.isShowing }.forEach { it.window!!.decorView.draw(canvas) }
                File(out, "$name-${next.first}.png").outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }
            }
            println("#### $name-${next.first}")
        }
    }

    private fun fillLogin() {
        type("아이디 또는 이메일", "pickle.user")
        type("비밀번호", "fixture-1234")
    }

    @Test fun card() = shoot("card") {
        Column(Modifier.fillMaxWidth().padding(vertical = 16.dp)) {
            LoginCard(login(), "9:43", onOpen = {}, onCancel = {})
            LoginCard(fake(), "9:43", onOpen = {}, onCancel = {})
        }
    }
    @Test fun sheet() = shoot("sheet", ::fillLogin) { val c = remember { cards(login()) }; LoginSheet(c) }
    @Test fun lookalike() = shoot("lookalike") { val c = remember { cards(fake()) }; LoginSheet(c) }
    @Test fun moved_host() = shoot("moved") { val c = remember { cards(moved()) }; LoginSheet(c) }
    @Test fun vault() = shoot("vault") { VaultSheet(remember { VaultListClient(settings, http) }, remember { VaultInputClient(settings.runtimeUrl, settings.apiToken, http) }) {} }
    @Test fun fix() = shoot("fix") {
        VaultInputDialog(remember { VaultInputClient(settings.runtimeUrl, settings.apiToken, http) }, VaultItem("vlt_1", "login", "naver.com", listOf("naver.com"))) {}
    }
}
