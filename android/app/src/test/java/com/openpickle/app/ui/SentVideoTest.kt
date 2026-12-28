package com.openpickle.app.ui

import android.content.ComponentName
import android.content.ContentProvider
import android.content.ContentValues
import android.content.Intent
import android.database.MatrixCursor
import android.graphics.Bitmap
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeLeft
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.AttachmentProblem
import com.openpickle.app.data.ChatDelete
import com.openpickle.app.data.ChatRecords
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.data.sceneTimes
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.io.FileNotFoundException
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.SocketTimeoutException
import java.time.Instant
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.withContext
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowMediaMetadataRetriever
import org.robolectric.shadows.util.DataSource

private const val NAME = "산책.mp4"

/** 붙여 보낸 영상. 서버에는 장면만 가고 원본은 이 휴대폰에 남는다. 장면은 Robolectric 이 영상을 읽지 못해 정해 준 것을 쓴다. */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
class SentVideoTest {
    /** 앱처럼 다른 스레드에서 온 답을 화면 스레드에서 받는다. 기본값이면 답이 온 스레드가 상태를 바꿔, 그리는 중에 온 답이 화면에 나오지 않는다. */
    private val compose = createAndroidComposeRule<ComponentActivity>(StandardTestDispatcher())
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private class Request(val line: String, val body: String)

    private val requests = CopyOnWriteArrayList<Request>()
    private val server = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private val sent = FileDto("v1", NAME, "video/mp4", 900, "video", 1_024, 576, 42_000, listOf(0, 14_000, 28_000))
    private val picked = Uri.parse("content://picked/video/7")
    private val gallery = Robolectric.setupContentProvider(Gallery::class.java, "picked")
    /** Compose 의 시험 도구는 파일을 읽던 스레드에서 더한다. 앱에서는 늘 메인 스레드다. */
    private val viewed = CopyOnWriteArrayList<String>()

    init {
        thread(isDaemon = true) {
            runCatching { while (true) server.accept().use { answer(it.getInputStream().buffered(), it.getOutputStream()) } }
        }
    }

    private fun answer(input: InputStream, output: java.io.OutputStream) {
        val head = buildString { while (!endsWith("\r\n\r\n")) append(input.read().toChar()) }
        val length = Regex("(?i)content-length: (\\d+)").find(head)?.groupValues?.get(1)?.toInt() ?: 0
        requests += Request(head.lineSequence().first(), String(input.readNBytes(length), Charsets.UTF_8))
        if ("/scenes/" in head.lineSequence().first()) {
            output.write("HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray())
            return
        }
        val reply = """{"id":"v1","name":"$NAME","mime":"video/mp4","size":900,"kind":"video","duration_ms":42000,"scenes_ms":[0,14000,28000]}"""
        output.write("HTTP/1.1 200 OK\r\nContent-Length: ${reply.toByteArray().size}\r\nConnection: close\r\n\r\n$reply".toByteArray())
    }

    @After
    fun stop() = server.close()

    /** 앱을 새로 켤 때마다 새로 만들어진다. */
    private fun files() = AttachmentFiles(compose.activity, api())

    private fun api() = RuntimeApiClient("http://127.0.0.1:${server.localPort}", "fixture-token")

    private fun giveScenes(durationMs: Int, times: List<Int> = sceneTimes(durationMs)) {
        val source = DataSource.toDataSource(compose.activity, picked)
        ShadowMediaMetadataRetriever.addMetadata(source, MediaMetadataRetriever.METADATA_KEY_DURATION, "$durationMs")
        times.forEach {
            ShadowMediaMetadataRetriever.addScaledFrame(
                source, it * 1_000L, 1_024, 1_024, Bitmap.createBitmap(1_024, 576, Bitmap.Config.ARGB_8888),
            )
        }
    }

    private fun upload() = runBlocking { files().upload(picked) }

    private fun card(files: AttachmentFiles) {
        compose.setContent {
            OpenPickleTheme {
                BubbleRow(
                    ChatBubble("m", true, "", attachments = listOf(sent), createdAt = Instant.EPOCH),
                    files,
                    onView = { viewed += it.id },
                )
            }
        }
        compose.onNodeWithText(NAME).performClick()
    }

    private fun opened(): Intent? = shadowOf(compose.activity.application).nextStartedActivity

    @Test
    fun `원본은 두고 고르게 뽑은 장면만 시각과 함께 보낸다`() {
        giveScenes(42_000)
        assertEquals(sent.copy(width = null, height = null), upload())
        val request = requests.single()
        assertEquals("POST /api/v1/files/video HTTP/1.1", request.line)
        val fields = Regex("name=\"(\\w+)\"\r\n(?:[^\r]+\r\n)*\r\n([^\r]*)").findAll(request.body)
            .map { it.groupValues[1] to it.groupValues[2] }.toList()
        assertEquals(listOf("name" to NAME, "duration_ms" to "42000"), fields.take(2))
        assertEquals((0 until 24).map { "${it * 1_750}" }, fields.filter { it.first == "scenes_ms" }.map { it.second })
        assertEquals(24, Regex("name=\"scenes\"; filename=\"\\d+.jpg\"\r\nContent-Type: image/jpeg").findAll(request.body).count())
        assertTrue("원본은 보내지 않는다", Gallery.ORIGINAL !in request.body)
    }

    @Test
    fun `사진 고르기가 이름 대신 준 번호는 보이지 않는다`() {
        Robolectric.setupContentProvider(Gallery::class.java, "media")
        val names = listOf("content://media/picker/0/com.android.providers.media.photopicker/media/22", "content://media/external/video/media/22")
            .map { runBlocking { files().describe(Uri.parse(it)).name } }
        assertEquals(listOf("영상.mp4", NAME), names)
    }

    @Test
    fun `읽지 못한 장면은 빼고 하나도 읽지 못하면 까닭을 말한다`() {
        giveScenes(42_000, listOf(0, 1_750))
        upload()
        assertEquals(listOf("0", "1750"), Regex("name=\"scenes_ms\"\r\n(?:[^\r]+\r\n)*\r\n(\\d+)").findAll(requests.single().body).map { it.groupValues[1] }.toList())
        ShadowMediaMetadataRetriever.reset()
        assertEquals("영상을 읽지 못했습니다", assertThrows(AttachmentProblem::class.java) { upload() }.message)
        assertEquals("다시 보내지 않는다", 1, requests.size)
    }

    @Test
    fun `몇 번째 장면인지 알리고, 그만두면 남은 장면을 뽑지도 보내지도 않는다`() {
        giveScenes(42_000)
        val told = CopyOnWriteArrayList<String>()
        runBlocking { files().upload(picked) { told += it } }
        assertEquals((1..24).map { "장면 $it/24" } + "올리는 중", told)

        told.clear()
        val failed = runBlocking {
            runCatching {
                coroutineScope {
                    files().upload(picked) {
                        told += it
                        if (it == "장면 3/24") cancel()
                    }
                }
            }.exceptionOrNull()
        }
        assertTrue("$failed", failed is CancellationException)
        assertEquals(listOf("장면 1/24", "장면 2/24", "장면 3/24"), told)
        assertEquals("앞의 것만 보냈다", 1, requests.size)
    }

    @Test
    fun `올리는 중에 그만두면 서버와 이은 연결을 끊는다`() {
        giveScenes(42_000)
        ServerSocket(0, 1, InetAddress.getByName("127.0.0.1")).use { slow ->
            slow.soTimeout = 20_000
            val files = AttachmentFiles(compose.activity, RuntimeApiClient("http://127.0.0.1:${slow.localPort}", "fixture-token"))
            runBlocking {
                val upload = launch { files.upload(picked) }
                withContext(Dispatchers.IO) { slow.accept() }.use { connection ->
                    connection.soTimeout = 5_000
                    upload.cancelAndJoin()
                    val ended = runCatching { connection.getInputStream().readAllBytes() }.exceptionOrNull()
                    assertTrue("답을 기다리며 이어져 있다", ended !is SocketTimeoutException)
                }
            }
        }
    }

    @Test
    fun `누르면 앱을 다시 켠 뒤에도 이 휴대폰의 원본을 영상 앱으로 연다`() {
        giveScenes(42_000)
        upload()
        assertEquals(listOf(picked), compose.activity.contentResolver.persistedUriPermissions.map { it.uri })
        card(files())
        compose.onNodeWithText("영상 · 0:42").assertExists()
        var intent: Intent? = null
        compose.waitUntil(5_000) { opened()?.also { intent = it } != null }
        assertEquals(Intent.ACTION_VIEW to picked, intent!!.action to intent!!.data)
        assertEquals("video/mp4", intent!!.type)
        assertTrue(intent!!.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0)
        assertEquals(emptyList<String>(), viewed)
        listOf("저장", "보내기").forEach {
            compose.onAllNodesWithContentDescription(it, substring = true).fetchSemanticsNodes().let { found -> assertEquals(it, 0, found.size) }
        }
    }

    @Test
    fun `원본을 지웠으면 보낸 장면을 보인다`() {
        giveScenes(42_000)
        upload()
        gallery.original.delete()
        card(files())
        compose.waitUntil(5_000) { viewed == listOf("v1") }
        assertNull(opened())
    }

    @Test
    fun `원본을 가진 앱이 오류를 내도 보낸 장면을 보인다`() {
        giveScenes(42_000)
        upload()
        gallery.broken = true
        card(files())
        compose.waitUntil(5_000) { viewed == listOf("v1") }
        assertNull(opened())
    }

    @Test
    fun `대화를 지우면 원본이 있는 자리와 읽을 권한을 지우고, 원본은 그대로 둔다`() {
        giveScenes(42_000)
        val ways = mapOf<String, suspend () -> Unit>(
            "채팅 화면" to { files().forget() },
            "설정" to { assertEquals(ChatDelete.Deleted, ChatRecords(compose.activity, api()).delete()) },
        )
        for ((way, delete) in ways) {
            upload()
            assertEquals(way, picked, runBlocking { files().original(sent) }?.data)
            runBlocking { delete() }
            assertNull(way, runBlocking { files().original(sent) })
            assertEquals(way, 0, compose.activity.contentResolver.persistedUriPermissions.size)
            assertTrue(way, gallery.original.exists())
        }
    }

    @Test
    fun `다른 휴대폰에서 보낸 영상이면 보낸 장면을 보인다`() {
        card(files())
        compose.waitUntil(5_000) { viewed == listOf("v1") }
        assertNull(opened())
    }

    @Test
    fun `영상을 열 앱이 없어도 보낸 장면을 보인다`() {
        giveScenes(42_000)
        upload()
        shadowOf(compose.activity.application).checkActivities(true)
        card(files())
        compose.waitUntil(5_000) { viewed == listOf("v1") }
    }

    @Test
    fun `장면은 시각과 함께 한 장씩 넘겨 보고 볼 때 받는다`() {
        compose.setContent { OpenPickleTheme { ScenesScreen(sent, files()) {} } }
        compose.onNodeWithText("0:00 · 장면 1/3").assertExists()
        compose.waitUntil(5_000) { requests.map { it.line } == listOf("GET /api/v1/files/v1/scenes/0 HTTP/1.1") }
        compose.onRoot().performTouchInput { swipeLeft() }
        compose.onNodeWithText("0:14 · 장면 2/3").assertExists()
        compose.waitUntil(5_000) { requests.any { it.line == "GET /api/v1/files/v1/scenes/1 HTTP/1.1" } }
    }

    class Gallery : ContentProvider() {
        val original: File = File.createTempFile("original", ".mp4").apply { writeText(ORIGINAL); deleteOnExit() }
        var broken = false

        override fun onCreate() = true
        override fun getType(uri: Uri) = "video/mp4"
        override fun query(uri: Uri, columns: Array<String>?, where: String?, args: Array<String>?, order: String?) =
            MatrixCursor(arrayOf(OpenableColumns.DISPLAY_NAME)).apply { addRow(arrayOf(NAME)) }
        override fun insert(uri: Uri, values: ContentValues?) = null
        override fun delete(uri: Uri, where: String?, args: Array<String>?) = 0
        override fun update(uri: Uri, values: ContentValues?, where: String?, args: Array<String>?) = 0
        override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
            check(!broken)
            if (!original.exists()) throw FileNotFoundException()
            return ParcelFileDescriptor.open(original, ParcelFileDescriptor.MODE_READ_ONLY)
        }

        companion object {
            const val ORIGINAL = "영상의 원본"
        }
    }
}
