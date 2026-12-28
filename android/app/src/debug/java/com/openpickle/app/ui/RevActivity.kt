package com.openpickle.app.ui

import android.content.ClipboardManager
import android.graphics.Rect
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import android.view.FrameMetrics
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.FrameLayout
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getAllSemanticsNodes
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.unit.dp
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.util.concurrent.CopyOnWriteArrayList
import kotlinx.coroutines.delay

private const val TAG = "REV174"

class RevActivity : ComponentActivity() {
    private val frames = CopyOnWriteArrayList<Double>()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val case = intent.getStringExtra("case") ?: "scroll"
        val thread = HandlerThread("frames").apply { start() }
        window.addOnFrameMetricsAvailableListener({ _, m, _ ->
            frames += (m.getMetric(FrameMetrics.ANIMATION_DURATION) + m.getMetric(FrameMetrics.LAYOUT_MEASURE_DURATION) + m.getMetric(FrameMetrics.DRAW_DURATION)) / 1e6
        }, Handler(thread.looper))
        getSystemService(ClipboardManager::class.java).run {
            addPrimaryClipChangedListener { Log.i(TAG, "CLIP [" + primaryClip?.getItemAt(0)?.text.toString().replace("\n", "⏎").replace("\t", "⇥") + "]") }
        }
        if (case == "scroll") setContent { Scrolling() } else if (case.startsWith("stream")) setContent { Streaming(case == "stream-long") } else read(case)
    }

    @androidx.compose.runtime.Composable
    private fun Scrolling() = OpenPickleTheme {
        val bubbles = List(24) { i ->
            if (i % 6 == 3) ChatBubble("b$i", false, RevCases.long, createdAt = java.time.Instant.EPOCH)
            else ChatBubble("b$i", i % 2 == 0, "짧은 글 $i 입니다.", createdAt = java.time.Instant.EPOCH)
        }
        val state = rememberLazyListState()
        Surface(Modifier.fillMaxSize()) {
            LazyColumn(Modifier.systemBarsPadding(), state, contentPadding = PaddingValues(20.dp)) {
                items(bubbles, key = { it.id }, contentType = { it.fromUser }) { b -> BubbleRow(b, onReply = { Log.i(TAG, "REPLY") }) }
            }
        }
        LaunchedEffect(Unit) {
            delay(3_000)
            val heights = sortedMapOf<String, MutableSet<Int>>()
            repeat(6) { round ->
                frames.clear()
                val way = if (round % 2 == 0) 1 else -1
                var moved = 0
                while (if (way > 0) state.canScrollForward else state.canScrollBackward) {
                    withFrameNanos { }
                    state.scrollBy(way * 90f); moved++
                    state.layoutInfo.visibleItemsInfo.forEach { heights.getOrPut(it.key.toString()) { mutableSetOf() } += it.size }
                }
                delay(500)
                val f = frames.toList().sorted()
                Log.i(TAG, "SCROLL round=$round moves=$moved frames=${f.size} p50=%.1f p90=%.1f p99=%.1f max=%.1f over16=%d over50=%d sum=%.0f".format(f[f.size / 2], f[f.size * 9 / 10], f[f.size * 99 / 100], f.last(), f.count { it > 16.6 }, f.count { it > 50 }, f.sum()))
            }
            Log.i(TAG, "HEIGHTS " + heights.filterKeys { it in listOf("b3", "b9", "b15", "b21") } + " 두 가지 넘게 나온 것=" + heights.filterValues { it.size > 1 })
            Log.i(TAG, "SCROLL done")
        }
    }

    /** 앞의 답이 화면에 있는 채로 다음 답이 조각조각 온다. 앱처럼 조각마다 답장 동작을 새로 만든다. */
    @androidx.compose.runtime.Composable
    private fun Streaming(long: Boolean) = OpenPickleTheme {
        val before = androidx.compose.runtime.remember { ChatBubble("before", false, if (long) RevCases.long else RevCases.replies.getValue("wide") + "\n\n" + RevCases.replies.getValue("table-only"), createdAt = java.time.Instant.EPOCH) }
        var text by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
        val state = rememberLazyListState()
        Surface(Modifier.fillMaxSize()) {
            val now = text
            LazyColumn(Modifier.systemBarsPadding(), state, contentPadding = PaddingValues(20.dp)) {
                items(listOf(before, ChatBubble("now", false, now, live = LiveAnswer(0).type())), key = { it.id }) { b ->
                    BubbleRow(b, onReply = if (b.createdAt != null) ({ Log.i(TAG, "REPLY $now") }) else null)
                }
            }
        }
        LaunchedEffect(Unit) {
            delay(2_500); state.scrollToItem(1); state.scrollBy(-700f); delay(1_500)
            repeat(4) { round ->
                text = ""; delay(500); frames.clear(); ReviewCount.clear()
                repeat(80) { text += "조각$it "; delay(48) }
                delay(400)
                val f = frames.toList().sorted()
                Log.i(TAG, "STREAM round=$round frames=${f.size} p50=%.1f p90=%.1f max=%.1f over16=%d sum=%.0f %s 앞의 답 보임=%s".format(f[f.size / 2], f[f.size * 9 / 10], f.last(), f.count { it > 16.6 }, f.sum(), ReviewCount.toString(), state.layoutInfo.visibleItemsInfo.any { it.key == "before" }))
            }
            Log.i(TAG, "STREAM done")
        }
    }

    private fun read(case: String) {
        val root = object : FrameLayout(this) {
            override fun onRequestSendAccessibilityEvent(child: View, event: AccessibilityEvent): Boolean {
                if (event.eventType == AccessibilityEvent.TYPE_VIEW_ACCESSIBILITY_FOCUSED) {
                    val node = (child as ViewGroup).getChildAt(0).accessibilityNodeProvider?.findFocus(AccessibilityNodeInfo.FOCUS_ACCESSIBILITY)
                    val at = Rect().also { node?.getBoundsInScreen(it) }
                    Log.i(TAG, "FOCUS y=${at.top}..${at.bottom} desc=${node?.contentDescription} text=${node?.text?.toString()?.replace("\n", "⏎")} actions=${node?.actionList?.mapNotNull { it.label }}")
                }
                return super.onRequestSendAccessibilityEvent(child, event)
            }
        }
        val view = ComposeView(this)
        var turn by androidx.compose.runtime.mutableStateOf(1)
        root.addView(view.apply {
            setContent {
                LaunchedEffect(Unit) { while (true) { turn = android.provider.Settings.Global.getInt(contentResolver, "rev174_turn", 1); delay(100) } }
                val now = turn
                OpenPickleTheme {
                    Surface(Modifier.fillMaxSize()) {
                        Column(Modifier.systemBarsPadding().padding(20.dp)) {
                            Text("처음")
                            BubbleRow(ChatBubble("a", false, RevCases.replies.getValue(case) + if (now > 1) "\n\n덧붙은 글 $now" else "", createdAt = java.time.Instant.EPOCH), onReply = { Log.i(TAG, "REPLY $now") })
                            Text("마지막")
                        }
                    }
                }
            }
        })
        setContentView(root)
        view.postDelayed({
            val origin = IntArray(2).also(view::getLocationOnScreen)
            (view.getChildAt(0) as RootForTest).semanticsOwner.getAllSemanticsNodes(mergingEnabled = false).forEach { n ->
                val t = n.config.getOrNull(SemanticsProperties.Text)?.joinToString { it.text } ?: return@forEach
                val b = n.boundsInWindow
                Log.i(TAG, "AT ${b.left.toInt()} ${b.top.toInt()} ${b.right.toInt()} ${b.bottom.toInt()} ${t.replace("\n", "⏎")}")
            }
            Log.i(TAG, "AT done ${origin.toList()}")
        }, 2_500)
    }
}
