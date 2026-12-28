package com.openpickle.app.ui

import android.graphics.Bitmap
import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getAllSemanticsNodes
import androidx.compose.ui.semantics.getOrNull
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.Handover
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.ByteArrayOutputStream
import java.time.Instant
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.json.JSONObject

private object ReviewServer {
    @Volatile var site = "accounts.shop.example"

    /** 자리마다 색이 다르다. 빨강은 x, 초록은 y 다. */
    private val picture = ByteArrayOutputStream().also { out ->
        val pixels = IntArray(420 * 800) { Color.rgb((it % 420) * 255 / 419, (it / 420) * 255 / 799, 128) }
        Bitmap.createBitmap(pixels, 420, 800, Bitmap.Config.ARGB_8888).compress(Bitmap.CompressFormat.JPEG, 98, out)
    }.toByteArray()
    private val http = OkHttpClient.Builder().addInterceptor { chain ->
        val body = chain.request().body
        val b = Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("fixture")
        if (body != null) {
            Log.i("R261", "SENT " + Buffer().also { body.writeTo(it) }.readUtf8())
            Thread.sleep(200)
            b.body("""{"ok":true}""".toResponseBody()).build()
        } else {
            b.header("X-Handover-Site", site).body(picture.toResponseBody()).build()
        }
    }.build()
    val handovers = BrowserHandovers(HandoverClient(ConnectionSettings("https://example.test", "fixture-only"), http), mutableStateOf("h1"), {}).also {
        it.update(Handover("h1", site, "로그인 버튼까지 눌러 로그인해 주세요", "waiting", 420, 800, Instant.now().plusSeconds(6000).toString()))
    }
}

class ReviewActivity : ComponentActivity() {
    private val look = Handler(Looper.getMainLooper())
    private val report = object : Runnable {
        override fun run() {
            runCatching { state() }.onFailure { Log.i("R261", "STATE-ERROR $it") }
            look.postDelayed(this, 300)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        intent.getStringExtra("site")?.let { ReviewServer.site = it }
        setContent { OpenPickleTheme { HandoverScreen(ReviewServer.handovers) } }
        look.post(report)
    }

    override fun onDestroy() {
        look.removeCallbacks(report)
        super.onDestroy()
    }

    private fun state() {
        val holder = findViewById<ViewGroup>(android.R.id.content).getChildAt(0) as ViewGroup
        val root = holder.getChildAt(0) as RootForTest
        val nodes = root.semanticsOwner.getAllSemanticsNodes(mergingEnabled = false)
        fun put(o: JSONObject, name: String, n: SemanticsNode?) {
            val b = n?.boundsInWindow ?: return
            o.put(name, JSONObject().put("l", b.left).put("t", b.top).put("r", b.right).put("b", b.bottom).put("w", n.size.width).put("h", n.size.height))
        }
        fun text(t: String) = nodes.firstOrNull { n -> n.config.getOrNull(SemanticsProperties.Text)?.any { it.text == t } == true }
        val insets = ViewCompat.getRootWindowInsets(holder)
        val o = JSONObject()
        val d = resources.displayMetrics.density
        o.put("d", d).put("font", resources.configuration.fontScale)
        o.put("W", holder.width).put("H", holder.height)
        o.put("ime", insets?.getInsets(WindowInsetsCompat.Type.ime())?.bottom ?: -1)
        o.put("bar", insets?.getInsets(WindowInsetsCompat.Type.systemBars())?.top ?: -1)
        put(o, "site", text(ReviewServer.site))
        put(o, "end", text("끝났어요"))
        put(o, "send", text("입력"))
        put(o, "field", nodes.firstOrNull { it.config.contains(SemanticsActions.SetText) })
        put(o, "page", nodes.firstOrNull { n -> n.config.getOrNull(SemanticsProperties.ContentDescription)?.any { "누른 자리가" in it } == true })
        Log.i("R261", "STATE $o")
    }
}
