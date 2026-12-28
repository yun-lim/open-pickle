package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import android.view.View
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.time.Instant
import java.util.concurrent.TimeUnit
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
class OfficeLabelPictures {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val look = object : ExternalResource() {
        private var name = ""
        override fun apply(base: org.junit.runners.model.Statement, description: org.junit.runner.Description): org.junit.runners.model.Statement {
            name = description.methodName
            return super.apply(base, description)
        }
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
            if (name.contains("dark")) RuntimeEnvironment.setQualifiers("+night")
            if (name.contains("large")) RuntimeEnvironment.setFontScale(1.6f)
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(look).around(compose)

    private var sheet by mutableStateOf(false)

    private fun frames(count: Int) = repeat(count) {
        compose.mainClock.advanceTimeByFrame()
        shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS)
    }

    private fun draw(view: View, on: Bitmap) = compose.runOnUiThread { view.draw(Canvas(on)) }

    private fun shoot(name: String) {
        val files = AttachmentFiles(compose.activity, RuntimeApiClient("http://127.0.0.1:9", "fixture-token"))
        val xml = "application/vnd.openxmlformats-officedocument."
        fun file(name: String, mime: String, size: Long) = FileDto(name, name, mime, size, "text")
        compose.mainClock.autoAdvance = false
        compose.setContent {
            OpenPickleTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.padding(horizontal = 20.dp)) {
                        BubbleRow(
                            ChatBubble(
                                "q", true, "이 파일들 읽고 정리해 줘", createdAt = Instant.EPOCH,
                                attachments = listOf(
                                    file("계약서 초안.docx", "${xml}wordprocessingml.document", 32_768),
                                    file("매출 정리.xlsx", "${xml}spreadsheetml.sheet", 48_000),
                                    file("봄 신메뉴 소개.pptx", "${xml}presentationml.presentation", 3_355_443),
                                    file("지원사업 신청서.hwpx", "application/hwp+zip", 81_920),
                                    file("공고문.hwp", "application/x-hwp", 120_000),
                                ),
                            ),
                            files,
                        )
                        BubbleRow(
                            ChatBubble(
                                "a", false, "표로 정리했습니다.", createdAt = Instant.EPOCH,
                                attachments = listOf(file("메모.txt", "text/plain", 1_024)),
                            ),
                            files,
                        )
                    }
                }
                if (sheet) AttachSheet({}, {}, {}, { sheet = false })
            }
        }
        frames(30)
        val view = compose.activity.window.decorView
        val cards = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        draw(view, cards)
        val open = cards.copy(Bitmap.Config.ARGB_8888, true)
        sheet = true
        frames(100)
        val dialog = ShadowDialog.getLatestDialog().window!!.decorView
        draw(dialog, open)
        println("#### $name view ${view.width}x${view.height} dialog ${dialog.width}x${dialog.height}")
        val both = Bitmap.createBitmap(view.width * 2 + 40, view.height, Bitmap.Config.ARGB_8888)
        Canvas(both).apply {
            drawColor(0xFF808080.toInt())
            drawBitmap(cards, 0f, 0f, null)
            drawBitmap(open, view.width + 40f, 0f, null)
        }
        val out = File("build/office-labels").apply { mkdirs() }
        File(out, "$name.png").outputStream().use { both.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test fun light() = shoot("light")
    @Test fun dark() = shoot("dark")
    @Test fun large() = shoot("large")
}
