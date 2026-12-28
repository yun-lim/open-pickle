package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getAllSemanticsNodes
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.text.AnnotatedString
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.time.Duration
import java.time.Instant
import java.util.Base64
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
import org.junit.After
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
class FindPictures {
    private val server = PictureServer()
    private lateinit var activity: ActivityController<ComponentActivity>
    private var look = ""

    private fun start(look: String) {
        this.look = look
        if (look == "dark") RuntimeEnvironment.setQualifiers("+night")
        if (look == "large") RuntimeEnvironment.setFontScale(1.6f)
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        activity = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        ShadowChoreographer.setPaused(true)
        ShadowChoreographer.setFrameDelay(Duration.ofMillis(16))
        val api = RuntimeApiClient(server.url, "fixture-token")
        val handovers = HandoverClient(ConnectionSettings(server.url, "fixture-token"))
        activity.get().setContent { OpenPickleTheme { Surface(Modifier.fillMaxSize()) { ChatScreen(api, handovers, {}) } } }
        waitFor("연결") { "실시간 연결됨" in shown() }
        frames(60)
    }

    @After
    fun stop() {
        activity.close()
        server.close()
        shadowOf(Looper.getMainLooper()).idle()
    }

    private fun View.compose(): RootForTest? = this as? ViewRootForTest
        ?: (this as? ViewGroup)?.run { (0 until childCount).firstNotNullOfOrNull { getChildAt(it).compose() } }

    private fun root() = activity.get().window.decorView.compose()!!
    private fun nodes() = root().semanticsOwner.getAllSemanticsNodes(mergingEnabled = true)
    private fun SemanticsNode.words() = config.getOrNull(SemanticsProperties.ContentDescription).orEmpty() +
        config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text }
    private fun shown() = nodes().flatMap { it.words() }
    private fun press(label: String) =
        nodes().filter { n -> n.words().any { it == label || (label.length > 3 && label in it) } }.firstNotNullOf { it.config.getOrNull(SemanticsActions.OnClick) }.action!!()

    private fun frames(count: Int) = repeat(count) {
        shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS)
        root().measureAndLayoutForTest()
        Thread.sleep(2)
    }

    private fun waitFor(what: String, condition: () -> Boolean) {
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (!condition()) {
            check(System.nanoTime() < until) { "$what: ${shown()}" }
            frames(5)
        }
    }

    private fun shoot(name: String, dialog: Boolean = false) {
        val view = activity.get().window.decorView
        val picture = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        view.draw(Canvas(picture))
        if (dialog) {
            val over = ShadowDialog.getLatestDialog().window!!.decorView
            Canvas(picture).apply {
                drawColor(0x99000000.toInt())
                translate((view.width - over.width) / 2f, (view.height - over.height) / 2f)
                over.draw(this)
            }
        }
        val out = File("build/find-pictures").apply { mkdirs() }
        File(out, "$look-$name.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
        println("#### $look-$name ${view.width}x${view.height}")
    }

    private fun type(text: String) =
        nodes().first { "찾을 말" in it.words() }.config[SemanticsActions.SetText].action!!(AnnotatedString(text))

    private fun walk(look: String) {
        start(look)
        shoot("1-chat")
        if (File("build/before").exists()) return
        press("지난 글 찾기")
        waitFor("사진") { shown().any { it.startsWith("사진, ") } }
        frames(120)
        shoot("2-find")
        press("날짜로 가기")
        frames(30)
        shoot("3-date", dialog = true)
        ShadowDialog.getLatestDialog().dismiss()
        press("파일")
        waitFor("파일") { "임대차 계약서.pdf" in shown() }
        frames(30)
        shoot("4-files")
        type("치과 예약")
        frames(5)
        waitFor("결과") { "찾는 중…" !in shown() && "오픈 피클" in shown() && shown().any { "도보 4분" in it } }
        frames(30)
        shoot("5-results")
        press("도보 4분")
        waitFor("자리") { "찾을 말" !in shown() }
        frames(30)
        shoot("6-place")
        frames(200)
        shoot("7-place-after")
        press("지난 글 찾기")
        waitFor("다시 열림") { "찾을 말" in shown() }
        type("하와이")
        server.requestApproval()
        waitFor("없음") { "맞는 글이 없습니다." in shown() && "승인을 기다리는 일이 있습니다" in shown() }
        frames(30)
        shoot("8-none-approval")
    }

    @Test fun light() = walk("light")
    @Test fun dark() = walk("dark")
    @Test fun large() = walk("large")
}

private class PictureServer {
    private class Saved(val id: String, val user: Boolean, val text: String, val at: Instant, val files: String = "") {
        fun json() = """{"id":"$id","conversation_id":"c","role":"${if (user) "user" else "assistant"}","text":"$text","task_id":"t$id","created_at":"$at","attachments":[$files]}"""
    }

    private val socket = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    val url = "http://127.0.0.1:${socket.localPort}"
    @Volatile private var live: Socket? = null
    private val saved = mutableListOf<Saved>()
    private val shared = mutableListOf<Triple<String, String, Pair<String, Instant>>>()

    init {
        val talk = listOf(
            "내일 서울 날씨 어때?" to "내일 서울은 맑고 낮 최고 7도입니다. 아침에는 영하 2도까지 내려갑니다.",
            "이번 주 일정 정리해 줘" to "이번 주 일정입니다.\\n\\n- **화요일** 오후 2시 디자인 회의\\n- **목요일** 오전 11시 고객 미팅\\n- **금요일** 저녁 7시 가족 식사",
            "커피 원두 추천해 줘" to "산미가 적은 것을 좋아하시니 브라질 세하도와 과테말라 안티구아를 추천합니다.",
            "환율 얼마야?" to "오늘 원/달러 환율은 1,392원입니다. 어제보다 4원 내렸습니다.",
        )
        val special = mapOf(
            60 to ("치과 예약 좀 알아봐 줘. 회사 근처로" to "회사에서 걸어서 갈 수 있는 곳은 두 곳입니다.\\n\\n1. **바른치과** 도보 4분, 평일 저녁 8시까지\\n2. **연세미소치과** 도보 7분, 토요일 진료\\n\\n바른치과의 치과 예약은 10월 14일 오후 6시 30분이 비어 있습니다."),
            61 to ("바른치과로 예약해 줘" to "예약했습니다. 10월 14일 수요일 오후 6시 30분, 바른치과입니다. 한 시간 전에 알려 드리겠습니다."),
            130 to ("스케일링 다시 해야 하는데 치과 언제 예약했었지?" to "지난 예약은 10월 14일 바른치과였습니다. 스케일링은 보통 6개월마다 받으니 내년 4월쯤이 좋습니다."),
        )
        val now = Instant.now()
        repeat(200) { n ->
            val (ask, answer) = special[n] ?: talk[n % talk.size]
            val at = now.minusSeconds((200L - n) * 43_200 - 40_000)
            val kind = when { n % 9 == 4 -> "image"; n % 31 == 7 -> "video"; n % 23 == 5 -> "pdf"; else -> null }
            val name = if (kind == "pdf") listOf("임대차 계약서.pdf", "11월 카드 명세서.pdf", "제품 소개서 최종.pdf")[n / 23 % 3] else "사진 $n.png"
            val file = kind?.let { """{"id":"f$n","name":"$name","mime":"${if (it == "pdf") "application/pdf" else if (it == "video") "video/mp4" else "image/png"}","size":${180_000 + n * 900},"kind":"$it","width":900,"height":${if (n % 2 == 0) 600 else 1200}}""" }
            saved += Saved("m${n}q", true, ask, at, if (kind == "image" || kind == "pdf") file!! else "")
            saved += Saved("m${n}a", false, answer, at.plusSeconds(20), if (kind == "video") file!! else "")
            if (file != null) shared += Triple(if (kind == "video") "m${n}a" else "m${n}q", file, kind to at)
        }
        thread(isDaemon = true) {
            runCatching { while (true) socket.accept().let { call -> thread(isDaemon = true) { runCatching { serve(call) } } } }
        }
    }

    fun close() {
        socket.close()
        live?.close()
    }

    private fun picture(n: Int): ByteArray {
        val hue = n * 47f % 360
        val image = Bitmap.createBitmap(900, if (n % 2 == 0) 600 else 1200, Bitmap.Config.ARGB_8888)
        Canvas(image).apply {
            val paint = Paint(Paint.ANTI_ALIAS_FLAG)
            paint.shader = LinearGradient(0f, 0f, 0f, image.height.toFloat(), Color.HSVToColor(floatArrayOf(hue, 0.25f, 0.95f)), Color.HSVToColor(floatArrayOf(hue, 0.55f, 0.55f)), Shader.TileMode.CLAMP)
            drawPaint(paint)
            paint.shader = null
            paint.color = 0xCCFFFFFF.toInt()
            drawCircle(620f, image.height * 0.3f, 90f, paint)
        }
        return ByteArrayOutputStream().also { image.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
    }

    fun requestApproval() = emit(
        "approval.requested",
        """{"approval":{"id":"apr","task_id":"t","tool_name":"send_email","summary":"메일 보내기","risk":"HIGH","status":"pending","expires_at":"2099-01-01T00:00:00Z"}}""",
    )

    @Synchronized
    private fun emit(type: String, data: String) {
        val payload = """{"type":"$type","ts":"${Instant.now()}","data":$data}""".toByteArray()
        val size = if (payload.size < 126) byteArrayOf(payload.size.toByte()) else byteArrayOf(126, (payload.size shr 8).toByte(), payload.size.toByte())
        live?.getOutputStream()?.run { write(byteArrayOf(0x81.toByte()) + size + payload); flush() }
    }

    private fun line(input: InputStream): String = buildString {
        while (true) {
            val next = input.read()
            if (next < 0 || next == '\n'.code) break
            if (next != '\r'.code) append(next.toChar())
        }
    }

    private fun serve(call: Socket) {
        val input = call.getInputStream()
        val (_, target) = line(input).split(' ')
        val headers = generateSequence { line(input).ifEmpty { null } }.associate { it.substringBefore(':').lowercase() to it.substringAfter(':').trim() }
        val path = target.removePrefix("/api/v1").substringBefore('?')
        if (path == "/ws/chat") return stream(call, headers.getValue("sec-websocket-key"))
        val body = String(input.readNBytes(headers["content-length"]?.toInt() ?: 0))
        val query = target.substringAfter('?', "").split('&').map { it.substringBefore('=') to it.substringAfter('=') }
        val answer = when {
            path == "/conversations/main" -> """{"id":"c","updated_at":"${Instant.now()}"}""".toByteArray()
            path.endsWith("/messages") -> messages(query.toMap()).toByteArray()
            path.endsWith("/search") -> search(body).toByteArray()
            path.startsWith("/conversations/") && path.endsWith("/files") -> {
                val kinds = query.filter { it.first == "kind" }.map { it.second }
                val items = shared.reversed().filter { it.third.first in kinds }.joinToString(",") { (id, file, of) -> """{"message_id":"$id","sent_at":"${of.second}","file":$file}""" }
                """{"items":[$items]}""".toByteArray()
            }
            path.startsWith("/files/f") -> picture(path.removePrefix("/files/f").substringBefore('/').toInt())
            else -> """{"items":[]}""".toByteArray()
        }
        call.getOutputStream().run {
            write("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${answer.size}\r\nConnection: close\r\n\r\n".toByteArray() + answer)
            flush()
        }
        call.close()
    }

    private fun messages(query: Map<String, String>): String {
        fun place(id: String) = saved.indexOfFirst { it.id == id }
        val first = query["from_message_id"]?.let(::place)
        val end = if (first != null) minOf(saved.size, first + 50) else query["cursor"]?.let(::place) ?: saved.size
        val from = first ?: maxOf(0, end - 50)
        val next = if (from in 1 until end) "\"${saved[from].id}\"" else null
        val newer = if (first != null && end < saved.size) "\"${saved[end].id}\"" else null
        return """{"items":[${saved.subList(from, end).joinToString(",") { it.json() }}],"next_cursor":$next,"newer_cursor":$newer}"""
    }

    private fun search(body: String): String {
        val words = Regex("\"text\":\"([^\"]*)\"").find(body)!!.groupValues[1].split(' ')
        val items = saved.reversed().filter { m -> words.all { it in m.text } }.joinToString(",") {
            """{"id":"${it.id}","role":"${if (it.user) "user" else "assistant"}","text":"${it.text}","created_at":"${it.at}","found":[${words.joinToString(",") { w -> "\"$w\"" }}]}"""
        }
        return """{"items":[$items]}"""
    }

    private fun stream(call: Socket, key: String) {
        val proof = MessageDigest.getInstance("SHA-1").digest((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").toByteArray())
        call.getOutputStream().run {
            write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${Base64.getEncoder().encodeToString(proof)}\r\n\r\n".toByteArray())
            flush()
        }
        live = call
        emit("session.ready", "{}")
        while (call.getInputStream().read() >= 0) Unit
    }
}
