package com.openpickle.app.ui

import android.content.ComponentName
import android.content.ContentProvider
import android.content.ContentUris
import android.content.ContentValues
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.os.ParcelFileDescriptor
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.time.Instant
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread
import kotlinx.coroutines.test.StandardTestDispatcher
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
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

private const val NAME = "빵집 소개.mp4"
private const val WITH_SCENE = 180f + 56f

/** 대화에 붙은 영상 카드. 첫 장면은 Robolectric 이 영상을 읽지 못해 정해 준 것을 쓴다. */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
class VideoCardTest {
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

    private val clip = "영상".toByteArray()
    private val asked = AtomicInteger()
    private val server = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private val video = FileDto("v1", NAME, "video/mp4", 3_355_443, "video")
    private val notices = mutableListOf<String?>()
    private val files by lazy {
        AttachmentFiles(compose.activity, RuntimeApiClient("http://127.0.0.1:${server.localPort}", "fixture-token"))
    }
    private val received by lazy { File(compose.activity.cacheDir, "attachments/v1/$NAME") }

    init {
        thread(isDaemon = true) {
            runCatching {
                while (true) server.accept().use { call ->
                    val request = call.getInputStream().bufferedReader()
                    while (!request.readLine().isNullOrEmpty()) Unit
                    asked.incrementAndGet()
                    call.getOutputStream().run {
                        write("HTTP/1.1 200 OK\r\nContent-Length: ${clip.size}\r\nConnection: close\r\n\r\n".toByteArray())
                        write(clip)
                    }
                }
            }
        }
    }

    @After
    fun stop() = server.close()

    private fun giveScene() = ShadowMediaMetadataRetriever.addFrame(
        DataSource.toDataSource(received.path), 0, Bitmap.createBitmap(1_280, 720, Bitmap.Config.ARGB_8888),
    )

    private fun show(files: AttachmentFiles?, above: Int = 0) = compose.setContent {
        OpenPickleTheme {
            Column(Modifier.height(600.dp).verticalScroll(rememberScrollState())) {
                Spacer(Modifier.height(above.dp))
                Answer(files)
            }
        }
    }

    @Composable
    private fun Answer(files: AttachmentFiles?) = BubbleRow(
        ChatBubble("m", false, "만들었습니다", attachments = listOf(video), createdAt = Instant.EPOCH),
        files,
        onNotice = { notices += it },
    )

    private fun card() = compose.onNodeWithText(NAME)

    private fun height() = card().fetchSemanticsNode().size.height / compose.density.density

    @Test
    fun `첫 장면이 오기 전부터 자리를 잡아 아래의 글이 밀리지 않는다`() {
        show(files = null)
        assertEquals(WITH_SCENE, height(), 1f)
    }

    @Test
    fun `받은 영상의 첫 장면을 그 자리에 넣고 누르면 다른 앱으로 연다`() {
        giveScene()
        show(files)
        compose.waitUntil(5_000) { files.ready(video, 1_024) != null }
        compose.waitForIdle()
        assertEquals(WITH_SCENE, height(), 1f)
        assertEquals(1_024 to 576, files.ready(video, 1_024)!!.run { width to height })

        card().performClick()
        val app = shadowOf(compose.activity.application)
        var opened: Intent? = null
        compose.waitUntil(5_000) { app.nextStartedActivity?.also { opened = it } != null }
        assertEquals(Intent.ACTION_VIEW to "video/mp4", opened!!.action to opened!!.type)
        assertEquals("열 때는 다시 받지 않는다", 1, asked.get())
    }

    @Test
    fun `첫 장면을 뽑지 못하면 다른 파일과 같은 칸이고 받은 영상은 남는다`() {
        show(files)
        compose.waitUntil(5_000) { height() < 100 }
        assertArrayEquals(clip, received.readBytes())
    }

    @Test
    fun `영상은 화면에 나온 뒤에 받는다`() {
        giveScene()
        show(files, above = 900)
        compose.waitForIdle()
        Thread.sleep(300)
        assertEquals(0, asked.get())
        card().performScrollTo()
        compose.waitUntil(5_000) { files.ready(video, 1_024) != null }
        assertEquals(1, asked.get())
    }

    @Test
    fun `대화를 열 때 화면을 잠깐 지나간 영상은 받지 않는다`() {
        var passing by mutableStateOf(true)
        compose.mainClock.autoAdvance = false
        compose.setContent { OpenPickleTheme { if (passing) Answer(files) } }
        compose.mainClock.advanceTimeBy(300)
        passing = false
        compose.mainClock.advanceTimeBy(2_000)
        compose.mainClock.autoAdvance = true
        compose.waitForIdle()
        Thread.sleep(300)
        assertEquals(0, asked.get())
    }

    @Test
    fun `영상은 사진첩의 영상으로 한 번만 저장한다`() {
        val album = Robolectric.setupContentProvider(Album::class.java, "media")
        giveScene()
        show(files)
        val save = compose.onNodeWithContentDescription("$NAME 사진첩에 저장")
        save.performClick()
        compose.waitUntil(5_000) { notices.lastOrNull() != null }
        save.performClick()
        compose.waitForIdle()
        assertEquals(listOf(null, "사진첩에 저장했습니다.", "사진첩에 저장했습니다."), notices)
        val (uri, row) = album.rows.single()
        assertTrue(uri.toString(), uri.path!!.endsWith("/video/media"))
        assertEquals("Movies/오픈 피클", row.getAsString("relative_path"))
        assertEquals(NAME to 0, row.getAsString("_display_name") to row.getAsInteger("is_pending"))
        assertArrayEquals(clip, album.target.readBytes())
    }

    class Album : ContentProvider() {
        val rows = CopyOnWriteArrayList<Pair<Uri, ContentValues>>()
        val target: File = File.createTempFile("album", ".mp4").apply { deleteOnExit() }

        override fun onCreate() = true
        override fun getType(uri: Uri) = "video/mp4"
        override fun query(uri: Uri, columns: Array<String>?, where: String?, args: Array<String>?, order: String?) = null
        override fun delete(uri: Uri, where: String?, args: Array<String>?) = 0
        override fun insert(uri: Uri, values: ContentValues?): Uri {
            rows += uri to ContentValues(values)
            return ContentUris.withAppendedId(uri, 1)
        }

        override fun update(uri: Uri, values: ContentValues?, where: String?, args: Array<String>?): Int {
            rows.last().second.putAll(values)
            return 1
        }

        override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor =
            ParcelFileDescriptor.open(target, ParcelFileDescriptor.MODE_WRITE_ONLY)
    }
}
