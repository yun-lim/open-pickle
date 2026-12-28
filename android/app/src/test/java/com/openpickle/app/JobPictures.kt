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
class JobPictures {
    private val server = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private lateinit var activity: ActivityController<MainActivity>
    private val now = Instant.now()

    private fun job(id: String, title: String, status: String, ago: Long, line: String? = null, asks: Boolean = false, undone: Boolean = false, message: Boolean = true, steps: List<String> = emptyList()): String {
        fun q(s: String?) = s?.let { "\"$it\"" }
        val at = now.minusSeconds(ago)
        return """{"id":"$id","title":"$title","status":"$status","asks":$asks,"undone":$undone,"line":${q(line)},"steps":[${steps.joinToString { "\"$it\"" }}],"message_id":${q("r-$id".takeIf { message })},"created_at":"$at","updated_at":"$at"}"""
    }

    private val jobs = listOf(
        job("j1", "무선 청소기 비교", "running", 134, message = false, steps = listOf("웹 검색", "웹페이지 읽기", "웹 검색")),
        job("j2", "김대리에게 견적서 보내기", "waiting_approval", 400, message = false),
        job("a", "강릉 숙소 찾기", "completed", 70_000, "**세인트존스 호텔**이 2박 31만 원으로 가장 쌉니다."),
        job("u", "거래처 세 곳에 메일 보내기", "completed", 75_000, "⚠️ 메일 보내기: 일부는 승인하지 않아 하지 않음", undone = true),
        job("b", "부모님 선물 고르기", "completed", 80_000, "예산은 얼마까지인가요?", asks = true),
        job("c", "이번 달 카드값 표로 정리", "failed", 86_000, "카드사 페이지가 열리지 않아 금액을 읽지 못했습니다."),
        job("d", "회의록 요약", "canceled", 170_000),
        job("e", "제주 3박 4일 일정", "completed", 260_000, "첫날은 동쪽, 둘째 날은 한라산을 넣었습니다."),
    )

    private fun message(id: String, role: String, text: String, ago: Long, task: String = "t-$id") =
        """{"id":"$id","conversation_id":"c","role":"$role","text":"$text","task_id":"$task","created_at":"${now.minusSeconds(ago)}"}"""

    private val old = listOf(
        message("q1", "user", "강릉에서 이번 주말에 묵을 곳 좀 찾아 줘. 바다 보이는 데로", 71_000),
        message("s1", "assistant", "강릉 숙소를 찾아보겠습니다. 다 되면 여기에 올리고 알려 드릴게요.", 70_990),
        message("r-a", "assistant", "맡기신 일을 마쳤습니다: 강릉 숙소 찾기\\n\\n**세인트존스 호텔**이 2박 31만 원으로 가장 쌉니다. 세 곳 모두 바다가 보입니다.\\n\\n- 세인트존스 호텔: 31만 원, 해변 앞\\n- 스카이베이 경포: 38만 원, 옥상 수영장\\n- 씨마크 호텔: 72만 원, 아침 포함", 70_000, "a"),
        message("q2", "user", "세인트존스가 좋겠다. 체크인은 몇 시야?", 69_000),
        message("s2", "assistant", "오후 3시부터입니다. 짐은 그 전에도 맡길 수 있습니다.", 68_990),
    )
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
            path.endsWith("/jobs") -> """{"items":[${jobs.joinToString()}]}"""
            "from_message_id=r-a" in path -> """{"items":[${old.drop(2).joinToString()}],"next_cursor":"r-a","newer_cursor":"u1"}"""
            "from_message_id" in path -> """{"items":[${recent.joinToString()}]}"""
            "cursor=r-a" in path -> """{"items":[${old.take(2).joinToString()}]}"""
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
        val out = File("build/job-pictures").apply { mkdirs() }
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
        if (!press("맡긴 일")) return
        frames(100); shoot("$look-2-jobs")
        press("맡긴 일 무선 청소기 비교"); shoot("$look-3-open")
        press("강릉 숙소 찾기"); frames(40); shoot("$look-4-result")
    }

    @Test fun light() = all("light")
    @Test fun dark() = all("dark")
    @Test fun large() = all("large")
}
