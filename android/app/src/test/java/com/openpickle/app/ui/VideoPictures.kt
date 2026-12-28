package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.time.Duration
import java.time.Instant
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowChoreographer
import org.robolectric.shadows.ShadowDialog

@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
@OptIn(ExperimentalComposeUiApi::class)
class VideoPictures {
    private val server = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private lateinit var activity: ActivityController<ComponentActivity>
    private var look = ""
    private fun video(id: String, name: String, wide: Boolean, ms: Int, count: Int = 24) = FileDto(
        id, name, "video/mp4", 900, "video", if (wide) 1024 else 576, if (wide) 576 else 1024, ms, List(count) { it * ms / count },
    )
    private val walk = video("walk", "20261228_141503.mp4", true, 42_000)
    private val tall = video("tall", "세탁기 소리.mp4", false, 754_000)

    init {
        thread(isDaemon = true) {
            runCatching {
                while (true) server.accept().use { call ->
                    val request = call.getInputStream().bufferedReader()
                    val path = request.readLine().split(' ')[1]
                    while (!request.readLine().isNullOrEmpty()) Unit
                    val (id, scene) = Regex("/files/(\\w+)/scenes/(\\d+)").find(path)!!.destructured
                    val body = File("../../video-scenes/$id-$scene.jpg").readBytes()
                    call.getOutputStream().write("HTTP/1.1 200 OK\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n".toByteArray() + body)
                }
            }
        }
    }

    private fun View.compose(): RootForTest? = this as? ViewRootForTest
        ?: (this as? ViewGroup)?.run { (0 until childCount).firstNotNullOfOrNull { getChildAt(it).compose() } }

    private fun frames(count: Int) = repeat(count) {
        shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS)
        activity.get().window.decorView.compose()?.measureAndLayoutForTest()
        Thread.sleep(4)
    }

    private fun shoot(name: String, dialog: Boolean = false, content: @Composable (AttachmentFiles) -> Unit) {
        val files = AttachmentFiles(activity.get(), RuntimeApiClient("http://127.0.0.1:${server.localPort}", "fixture-token"))
        activity.get().setContent { OpenPickleTheme { Surface(Modifier.fillMaxSize()) { content(files) } } }
        frames(160)
        val view = activity.get().window.decorView
        val picture = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        view.draw(Canvas(picture))
        if (dialog) {
            val over = ShadowDialog.getLatestDialog().window!!.decorView
            Canvas(picture).apply {
                drawColor(0x66000000)
                over.draw(this)
            }
        }
        val out = File("build/video-pictures").apply { mkdirs() }
        File(out, "$look-$name.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
        println("#### $look-$name")
    }

    private fun all(look: String) {
        this.look = look
        if (look == "dark") RuntimeEnvironment.setQualifiers("+night")
        if (look == "large") RuntimeEnvironment.setFontScale(1.6f)
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        activity = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        // 그림을 여러 스레드가 한꺼번에 처음 읽으면 네이티브가 죽을 때가 있어, 먼저 한 장 읽는다.
        android.graphics.ImageDecoder.decodeBitmap(android.graphics.ImageDecoder.createSource(File("../../video-scenes/walk-0.jpg")))
        ShadowChoreographer.setPaused(true)
        ShadowChoreographer.setFrameDelay(Duration.ofMillis(16))
        val at = Instant.parse("2026-12-28T05:15:00Z")
        shoot("chat") { files ->
            Column(Modifier.padding(horizontal = 20.dp, vertical = 40.dp)) {
                BubbleRow(ChatBubble("a", true, "여기 나온 가게 이름 뭐야?", attachments = listOf(walk), createdAt = at), files)
                BubbleRow(ChatBubble("b", false, "0:12쯤 간판에 '바른빵집'이라고 적혀 있습니다. 장면 8장만 보고 답했습니다.", createdAt = at), files)
                BubbleRow(ChatBubble("c", true, "", attachments = listOf(tall), createdAt = at), files)
            }
        }
        shoot("draft") { files ->
            Column(Modifier.fillMaxSize().padding(top = 300.dp), verticalArrangement = Arrangement.spacedBy(20.dp)) {
                DraftStrip(
                    listOf(DraftFile(1, name = walk.name, uploaded = walk), DraftFile(2, name = tall.name), DraftFile(3, name = tall.name, uploaded = tall)),
                    files, {}, {},
                )
                DraftStrip(listOf(DraftFile(4, name = "20261228_141503.mp4", problem = "영상을 읽지 못했습니다")), files, {}, {})
            }
        }
        shoot("scenes") { files -> Box(Modifier.fillMaxSize()) { ScenesScreen(walk, files) {} } }
        shoot("scenes-tall") { files -> Box(Modifier.fillMaxSize()) { ScenesScreen(tall, files) {} } }
        shoot("sheet", dialog = true) { AttachSheet({}, {}, {}, {}) }
    }

    @Test fun light() = all("light")
    @Test fun dark() = all("dark")
    @Test fun large() = all("large")
}
