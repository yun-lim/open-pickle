package com.openpickle.app

import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getAllSemanticsNodes
import androidx.compose.ui.semantics.getOrNull
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.ConnectionSettingsStore
import com.openpickle.app.data.NotificationSettingsStore
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.time.Duration
import java.time.Instant
import java.util.Base64
import java.util.TimeZone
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
class DrivePictures {
    private val server = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private lateinit var activity: ActivityController<MainActivity>
    private val now = Instant.now()
    @Volatile private var missing = "\"https://www.googleapis.com/auth/drive.readonly\""

    private fun message(id: String, role: String, text: String, ago: Long, task: String = "t-$id") =
        """{"id":"$id","conversation_id":"c","role":"$role","text":"$text","task_id":"$task","created_at":"${now.minusSeconds(ago)}"}"""

    private val recent = (1..8).flatMap {
        listOf(message("u$it", "user", "내일 할 일 ${it}번 알려 줘", 5_000L - it * 100), message("v$it", "assistant", "${it}번은 오전 회의 준비입니다. 자료는 어제 보낸 파일에 있습니다.", 4_990L - it * 100))
    }

    init {
        thread(isDaemon = true) { runCatching { while (true) server.accept().let { call -> thread(isDaemon = true) { runCatching { serve(call) } } } } }
    }

    private fun serve(call: Socket) {
        val lines = call.getInputStream().bufferedReader()
        val path = lines.readLine().split(' ')[1]
        val headers = generateSequence { lines.readLine().ifEmpty { null } }.associate { it.substringBefore(':').lowercase() to it.substringAfter(':').trim() }
        val out = call.getOutputStream()
        if ("/ws/" in path) {
            val proof = MessageDigest.getInstance("SHA-1").digest((headers.getValue("sec-websocket-key") + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").toByteArray())
            out.write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${Base64.getEncoder().encodeToString(proof)}\r\n\r\n".toByteArray())
            val payload = """{"type":"session.ready","ts":"${Instant.now()}","data":{}}""".toByteArray()
            out.write(byteArrayOf(0x81.toByte(), payload.size.toByte()) + payload); out.flush()
            Thread.sleep(600_000); return
        }
        val one = """{"items":[{"id":"x1","title":"아침 날씨","content":"매운 음식을 잘 못 먹는다","schedule_type":"daily","enabled":true,"timezone":"Asia/Seoul"}]}"""
        val body = when {
            path.endsWith("/conversations/main") -> """{"id":"c","updated_at":"$now"}"""
            path.endsWith("/connectors") -> """{"items":[{"name":"google","title":"Google","configured":true,"connected":true,"account":"minji.kim@example.com","missing_scopes":[$missing],"connected_at":"2026-12-26T09:00:00Z"}]}"""
            "/messages" in path -> """{"items":[${recent.joinToString()}],"next_cursor":"u1"}"""
            path.endsWith("/schedules") || path.endsWith("/memories") -> one
            else -> """{"items":[]}"""
        }.toByteArray()
        out.write("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n".toByteArray() + body)
        out.flush(); call.close()
    }

    private fun View.compose(): RootForTest? = this as? ViewRootForTest
        ?: (this as? ViewGroup)?.run { (0 until childCount).firstNotNullOfOrNull { getChildAt(it).compose() } }

    private fun dialogs() = ShadowDialog.getShownDialogs().filter { it.isShowing }.map { it.window!!.decorView }
    private fun roots() = (listOf(activity.get().window.decorView) + dialogs()).mapNotNull { it.compose() }
    private fun nodes() = roots().flatMap { it.semanticsOwner.getAllSemanticsNodes(mergingEnabled = true) }
    private fun SemanticsNode.words() = config.getOrNull(SemanticsProperties.ContentDescription).orEmpty() + config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text }

    private fun frames(count: Int) = repeat(count) {
        shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS)
        roots().forEach { it.measureAndLayoutForTest() }
        Thread.sleep(4)
    }

    private fun press(label: String): Boolean {
        val button = nodes().filter { n -> n.words().any { label in it } }.firstNotNullOfOrNull { it.config.getOrNull(SemanticsActions.OnClick) }
        button?.action?.invoke(); frames(90)
        if (button == null) println("#### no '$label' in ${nodes().flatMap { it.words() }}")
        return button != null
    }

    private fun shoot(name: String) {
        val view = activity.get().window.decorView
        val picture = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        view.draw(Canvas(picture))
        for (over in dialogs()) Canvas(picture).apply { drawColor(0x66000000); over.draw(this) }
        val out = File("build/drive-pictures").apply { mkdirs() }
        File(out, "$name.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
        println("#### $name")
    }

    private fun all(look: String) {
        TimeZone.setDefault(TimeZone.getTimeZone("Asia/Seoul"))
        if (look == "dark") RuntimeEnvironment.setQualifiers("+night")
        if (look == "large") RuntimeEnvironment.setFontScale(1.6f)
        val app = RuntimeEnvironment.getApplication()
        ConnectionSettingsStore(app).save(ConnectionSettings("http://127.0.0.1:${server.localPort}", "fixture-only"))
        NotificationSettingsStore(app).asked = true
        activity = Robolectric.buildActivity(MainActivity::class.java).setup()
        ShadowChoreographer.setPaused(true)
        ShadowChoreographer.setFrameDelay(Duration.ofMillis(16))
        frames(200)
        press("설정"); frames(100); shoot("$look-1-settings")
        press("Google 연결"); frames(100); shoot("$look-2-missing")
        missing = ""
        press("새로고침"); frames(100); shoot("$look-3-all")
        press("연결 해제"); frames(40); shoot("$look-4-disconnect")
    }

    @Test fun light() = all("light")
    @Test fun dark() = all("dark")
    @Test fun large() = all("large")
}
