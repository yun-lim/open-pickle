package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.time.Instant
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
import org.robolectric.shadows.ShadowMediaMetadataRetriever
import org.robolectric.shadows.util.DataSource

@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "ko-w411dp-h1000dp-420dpi")
class VideoCardPictures {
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

    private fun scene(width: Int, height: Int): Bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888).also {
        val canvas = Canvas(it)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        paint.shader = LinearGradient(0f, 0f, 0f, height.toFloat(), 0xFFFBE3BE.toInt(), 0xFFC98A52.toInt(), Shader.TileMode.CLAMP)
        canvas.drawPaint(paint)
        paint.shader = null
        val r = minOf(width, height) / 7f
        for (i in 0..2) {
            paint.color = 0xFF9A5A28.toInt()
            canvas.drawOval(width * (2 * i + 1) / 6f - r * 1.3f, height * .72f - r, width * (2 * i + 1) / 6f + r * 1.3f, height * .72f + r, paint)
        }
    }

    private fun shoot(name: String) {
        val files = AttachmentFiles(compose.activity, RuntimeApiClient("http://127.0.0.1:9", "fixture-token"))
        fun video(id: String, name: String, size: Long, scene: Bitmap?): FileDto {
            val place = File(compose.activity.cacheDir, "attachments/$id/$name").apply { parentFile!!.mkdirs(); writeBytes(byteArrayOf(1)) }
            scene?.let { ShadowMediaMetadataRetriever.addFrame(DataSource.toDataSource(place.path), 0, it) }
            return FileDto(id, name, "video/mp4", size, "video")
        }
        val wide = video("v1", "빵집 소개.mp4", 6_900_000, scene(1_280, 720))
        val tall = video("v2", "봄 신메뉴 딸기 케이크 세로 영상.mp4", 4_480_000, scene(540, 960))
        val broken = video("v3", "읽지 못한 영상.mp4", 3_355_443, null)
        compose.setContent {
            OpenPickleTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.padding(horizontal = 20.dp)) {
                        fun bubble(id: String, mine: Boolean, text: String, vararg file: FileDto) =
                            ChatBubble(id, mine, text, attachments = file.toList(), createdAt = Instant.EPOCH)
                        BubbleRow(bubble("q", true, "빵집 소개 영상 만들어 줘"), files)
                        BubbleRow(bubble("a", false, "'빵집 소개' 영상을 만들었습니다.", wide), files)
                        BubbleRow(bubble("b", false, "세로로도 만들었습니다.", tall), files)
                        BubbleRow(bubble("c", false, "이 폰이 읽지 못한 영상입니다.", broken), files)
                    }
                }
            }
        }
        compose.waitUntil(5_000) { files.ready(wide, 1_024) != null && files.ready(tall, 1_024) != null }
        Thread.sleep(500)
        compose.waitForIdle()
        val view = compose.activity.window.decorView
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        compose.runOnUiThread { view.draw(Canvas(bitmap)) }
        val out = File("build/video-card").apply { mkdirs() }
        File(out, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        println("#### $name ${bitmap.width}x${bitmap.height}")
    }

    @Test fun light() = shoot("light")
    @Test fun dark() = shoot("dark")
    @Test fun large() = shoot("large")
    @Test fun darklarge() = shoot("dark-large")
}
