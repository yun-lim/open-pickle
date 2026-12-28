package com.openpickle.app.data

import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Debug
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.util.Log
import androidx.core.content.FileProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.io.RandomAccessFile
import java.net.InetAddress
import java.net.ServerSocket
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.runBlocking
import org.junit.Test
import org.junit.runner.RunWith

/** 검토용: 크거나 깨진 영상을 앱이 올리는 길(AttachmentFiles.upload)에 그대로 넣는다. */
@RunWith(AndroidJUnit4::class)
class RvVideoTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context = instrumentation.targetContext
    private val bodies = CopyOnWriteArrayList<ByteArray>()
    private val ids = AtomicInteger()
    private val server = ServerSocket(0, 20, InetAddress.getByName("127.0.0.1"))
    private val home = File(context.cacheDir, "attachments/rv").apply { deleteRecursively(); mkdirs() }

    private fun say(text: String) = Log.i("RV", text)

    private fun serve() = thread(isDaemon = true) {
        while (true) {
            val socket = server.accept()
            thread(isDaemon = true) {
                runCatching {
                    socket.use {
                        val input = it.getInputStream().buffered()
                        val head = buildString { while (!endsWith("\r\n\r\n")) append(input.read().toChar()) }
                        val length = Regex("(?i)content-length: (\\d+)").find(head)!!.groupValues[1].toInt()
                        val body = ByteArray(length); var at = 0
                        while (at < length) { val n = input.read(body, at, length - at); if (n < 0) break; at += n }
                        bodies += body
                        val reply = """{"id":"v${ids.incrementAndGet()}","name":"v.mp4","mime":"video/mp4","size":9,"kind":"video","duration_ms":1000,"scenes_ms":[0]}""".toByteArray()
                        it.getOutputStream().apply { write("HTTP/1.1 201 Created\r\nContent-Length: ${reply.size}\r\nConnection: close\r\n\r\n".toByteArray()); write(reply); flush() }
                    }
                }.onFailure { say("server: $it") }
            }
        }
    }

    private fun fetch(name: String): File = File(home, name).also { target ->
        ParcelFileDescriptor.AutoCloseInputStream(instrumentation.uiAutomation.executeShellCommand("cat /data/local/tmp/rv/$name")).use { from ->
            target.outputStream().use { from.copyTo(it, 1 shl 20) }
        }
    }

    private fun uri(file: File): Uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)

    private fun scenesIn(body: ByteArray) = Regex("name=\"scenes_ms\"\r\n(?:[^\r]+\r\n)*\r\n(\\d+)").findAll(String(body, Charsets.ISO_8859_1)).map { it.groupValues[1].toInt() }.toList()

    /** 끝날 때까지 기다리되 [limit]초가 넘으면 멈춘 것으로 본다. 그동안 화면 스레드가 가장 오래 멈춘 때도 잰다. */
    private fun timed(name: String, limit: Int, work: () -> String): Boolean {
        val main = Handler(Looper.getMainLooper()); var last = SystemClock.uptimeMillis(); var gap = 0L; var on = true
        val beat = object : Runnable { override fun run() { val now = SystemClock.uptimeMillis(); gap = maxOf(gap, now - last); last = now; if (on) main.postDelayed(this, 20) } }
        main.post(beat)
        var result = ""; val began = SystemClock.elapsedRealtime()
        val runner = thread { result = try { work() } catch (error: Throwable) { "${if (error is AttachmentProblem) "안내" else "안 잡힌 오류 <<<"}: ${error.javaClass.simpleName}: ${error.message}" } }
        runner.join(limit * 1_000L); on = false
        val seconds = (SystemClock.elapsedRealtime() - began) / 1_000.0
        say("#### $name | ${if (runner.isAlive) "끝나지 않음 <<<" else result} | %.1f초 | 화면 최대 멈춤 ${gap}ms | 메모리 ${Debug.getPss() / 1024}MB".format(seconds))
        return !runner.isAlive
    }

    @Test
    fun all() {
        serve()
        val files = AttachmentFiles(context, RuntimeApiClient("http://127.0.0.1:${server.localPort}", "t"))
        fun send(name: String, source: Uri, limit: Int = 420) = timed(name, limit) {
            val before = bodies.size
            runBlocking { files.upload(source) }
            val body = bodies.drop(before).firstOrNull() ?: return@timed "요청 없음"
            val at = scenesIn(body); "보냄 장면 ${at.size}장 ${at.take(3)}..${at.lastOrNull()} ${body.size / 1024}KB"
        }
        val names = InstrumentationRegistry.getArguments().getString("clips")!!.split(",")
        for (name in names) {
            val file = fetch(name); say("$name ${file.length() / 1024}KB"); val before = bodies.size
            send(name, uri(file))
            if (name == "loc.mp4") {
                val reader = MediaMetadataRetriever(); reader.setDataSource(file.path)
                val where = reader.extractMetadata(MediaMetadataRetriever.METADATA_KEY_LOCATION); reader.release()
                val said = bodies.drop(before).joinToString("") { String(it, Charsets.ISO_8859_1) }
                say("#### 위치 | 영상에 적힌 곳 $where | 보낸 것에 위치 ${"37.56" in said} | Exif ${"Exif" in said} | 원본 자리 ${"content://" in said || "attachments/rv" in said}")
                RandomAccessFile(file, "rw").use { big ->
                    val end = big.length(); val more = 5L * 1024 * 1024 * 1024
                    big.seek(end); big.writeInt(1); big.write("free".toByteArray()); big.writeLong(more); big.setLength(end + more)
                }
                say("5GB 로 늘림 ${file.length()}"); send("5GB 파일", uri(file))
                file.delete()
                send("고른 뒤 지운 영상", uri(file))
            }
            if (name == "4k20m.mp4") {
                timed("4K 20분 다섯 개를 한꺼번에", 900) {
                    val before5 = bodies.size
                    val ends = runBlocking { List(5) { async(Dispatchers.Main) { runCatching { files.upload(uri(file)) }.exceptionOrNull() } }.awaitAll() }
                    "실패 ${ends.count { it != null }} ${ends.filterNotNull().map { "${it.javaClass.simpleName}:${it.message}" }.distinct()} 장면 ${bodies.drop(before5).map { scenesIn(it).size }}"
                }
            }
            file.delete()
        }
        say("#### 끝")
    }
}
