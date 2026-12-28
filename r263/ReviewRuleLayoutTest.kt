package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.activity.ComponentActivity
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.unit.Density
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.RuleClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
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

@OptIn(ExperimentalTestApi::class, ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34])
class ReviewRuleLayoutTest {
    private val compose = createAndroidComposeRule<ComponentActivity>(StandardTestDispatcher())
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val chain: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private val long = "메일을 요약할 때는 보낸 사람과 날짜를 먼저 적고 " + "중요한 일은 따로 모아 준다 ".repeat(20)
    private val full = "켜 둔 규칙은 30개, 모두 합쳐 1,500자까지입니다. 이것까지 켜면 31개, 1,312자라 저장하지 않았습니다. 끄거나 지울 규칙을 골라 주세요"

    private fun has(m: SemanticsMatcher) = compose.onAllNodes(m).fetchSemanticsNodes().isNotEmpty()
    private fun button(label: String) = (hasText(label) or hasContentDescription(label)) and hasClickAction()
    private fun press(label: String) { compose.onNode(button(label)).performSemanticsAction(SemanticsActions.OnClick); compose.waitForIdle() }

    private fun seen(m: SemanticsMatcher): String {
        val n = compose.onAllNodes(m).fetchSemanticsNodes().firstOrNull() ?: return "없음"
        val d = compose.density.density
        val h = n.boundsInRoot.height / d
        return "%.0f/%.0f".format(h, n.size.height / d) + if (h < n.size.height / d - 1) "!" else ""
    }

    private fun keyboard(dp: Float) {
        val d = compose.density.density
        val insets = WindowInsetsCompat.Builder()
            .setInsets(WindowInsetsCompat.Type.statusBars(), Insets.of(0, (24 * d).toInt(), 0, 0))
            .setInsets(WindowInsetsCompat.Type.ime(), Insets.of(0, 0, 0, (dp * d).toInt()))
            .setVisible(WindowInsetsCompat.Type.ime(), dp > 0).build()
        compose.runOnUiThread { ViewCompat.dispatchApplyWindowInsets(ShadowDialog.getLatestDialog().window!!.decorView, insets) }
        compose.waitForIdle()
    }

    private fun shoot(name: String) = compose.runOnUiThread {
        val view = ShadowDialog.getLatestDialog().window!!.decorView
        val picture = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        Canvas(picture).apply { drawColor(0xFFDDDDDD.toInt()); view.draw(this) }
        File("build/r263").apply { mkdirs() }.resolve("$name.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun all(name: String, font: Float, key: Float) {
        val items = (1..31).joinToString(",") {
            val text = if (it == 1) long.take(300) else "규칙 $it 은 답 끝에 붙인다"
            """{"id":"r$it","instruction":"$text","said":"${if (it == 1) "앞으로 메일은 이렇게 요약해 줘" else ""}","enabled":${it != 31}}"""
        }
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            val get = chain.request().method == "GET"
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(if (get) 200 else 409).message("fixture")
                .body((if (get) """{"items":[$items]}""" else """{"error":{"code":"conflict","message":"$full"}}""").toResponseBody()).build()
        }.build()
        compose.setContent {
            val density = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(density.density, font)) {
                OpenPickleTheme { RuleSheet(RuleClient(ConnectionSettings("https://example.test", "fixture-only"), http), {}, {}) }
            }
        }
        compose.waitUntil("목록", 20_000) { has(hasText("규칙 2 은", substring = true)) }
        keyboard(0f); shoot("$name-x$font-list")
        println("#### $name x$font 목록 | 첫 줄 끄기 ${seen(hasContentDescription(long.take(300) + " 끄기"))} 닫기 ${seen(button("닫기"))}")
        press("규칙 31 은 답 끝에 붙인다 켜기")
        compose.waitUntil("까닭", 20_000) { has(hasText(full)) }
        compose.waitForIdle(); shoot("$name-x$font-full")
        println("#### $name x$font 31번째 켜기 | 까닭 ${seen(hasText(full))}")
        press("규칙 2 은 답 끝에 붙인다")
        compose.waitUntil("고치기", 20_000) { has(hasText("규칙 고치기")) }
        compose.onNode(hasSetTextAction()).performTextReplacement(long.take(300))
        for (k in listOf(0f, key)) {
            keyboard(k)
            println("#### $name x$font 고치기 자판 ${k.toInt()} | 글 칸 ${seen(hasSetTextAction())} 취소 ${seen(button("취소"))} 저장 ${seen(button("저장"))}")
            shoot("$name-x$font-edit-${k.toInt()}")
        }
        keyboard(0f)
        press("저장"); compose.waitUntil("까닭", 20_000) { has(hasText(full)) }; compose.waitForIdle()
        println("#### $name x$font 고치기 거절 | 까닭 ${seen(hasText(full))} 쓰던 글 남음 ${has(hasText(long.take(300)))}")
        press("이 규칙 지우기")
        for (k in listOf(0f, key)) {
            keyboard(k)
            println("#### $name x$font 지우기 물음 자판 ${k.toInt()} | 물음 ${seen(hasText("이 규칙을 지울까요?", substring = true))} 그만두기 ${seen(button("그만두기"))} 지우기 ${seen(button("지우기"))}")
            shoot("$name-x$font-ask-${k.toInt()}")
        }
    }

    @Test @Config(qualifiers = "ko-w320dp-h569dp-xhdpi") fun small1() = all("320x569", 1f, 230f)
    @Test @Config(qualifiers = "ko-w320dp-h569dp-xhdpi") fun small2() = all("320x569", 2f, 230f)
    @Test @Config(qualifiers = "ko-w360dp-h780dp-xxhdpi") fun s25() = all("360x780", 1f, 303f)
    @Test @Config(qualifiers = "ko-w360dp-h780dp-xxhdpi") fun s25Large() = all("360x780", 2f, 303f)
    @Test @Config(qualifiers = "ko-w780dp-h360dp-land-xxhdpi") fun s25Wide() = all("780x360", 1f, 239f)
    @Test @Config(qualifiers = "ko-w780dp-h360dp-land-xxhdpi") fun s25WideLarge() = all("780x360", 2f, 239f)
}
