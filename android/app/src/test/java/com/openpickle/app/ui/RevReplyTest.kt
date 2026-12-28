package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.activity.ComponentActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.*
import androidx.compose.ui.semantics.*
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.time.Instant
import kotlin.random.Random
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

@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class RevReplyTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private fun say(text: String) = println("#### " + text.replace("\n", "⏎").replace("\t", "⇥"))
    private val out = File("build/review").apply { mkdirs() }

    private fun picture(name: String) {
        compose.waitForIdle()
        val view = compose.activity.window.decorView
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        compose.runOnUiThread { view.draw(Canvas(bitmap)) }
        File(out, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private class Clip : ClipboardManager {
        var got: AnnotatedString? = null
        override fun getText() = got
        override fun setText(annotatedString: AnnotatedString) { got = annotatedString }
    }

    private val clip = Clip()
    private var case by mutableStateOf("")
    private var bubble by mutableStateOf(ChatBubble("a", false, ""))
    private var scale by mutableStateOf(1f)
    private var wide by mutableStateOf(371)
    private var replyable by mutableStateOf(true)
    private var replied = 0
    private val sizes = mutableListOf<Int>()

    private fun show() = compose.setContent {
        val density = LocalDensity.current
        CompositionLocalProvider(LocalClipboardManager provides clip, LocalDensity provides Density(density.density, scale)) {
            OpenPickleTheme {
                Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).verticalScroll(rememberScrollState())) {
                    Box(Modifier.padding(20.dp).width(wide.dp).onSizeChanged { sizes += it.height }.testTag("reply")) {
                        key(case, scale, wide) { BubbleRow(bubble, onReply = if (replyable) ({ replied++ }) else null) }
                    }
                }
            }
        }
    }

    private fun set(name: String, text: String = RevCases.replies.getValue(name)) {
        case = name; bubble = ChatBubble("a", false, text, createdAt = Instant.EPOCH); sizes.clear(); compose.waitForIdle()
    }

    private fun box(word: String) = compose.onAllNodes(hasText(word, substring = true), useUnmergedTree = true).fetchSemanticsNodes().first().boundsInRoot

    private fun at(word: String, x: Float, y: Float = .5f, dx: Float = 0f, dy: Float = 0f): Offset {
        val b = box(word); val d = compose.density.density
        return Offset(b.left + b.width * x + dx * d, b.top + b.height * y + dy * d)
    }

    private fun drag(from: Offset, to: Offset): String? {
        clip.got = null
        compose.onRoot().performMouseInput {
            moveTo(from); press(); advanceEventTime(50)
            repeat(8) { moveTo(from + (to - from) * ((it + 1) / 8f)); advanceEventTime(30) }
            release()
        }
        compose.waitForIdle()
        compose.onRoot().performKeyInput { withKeyDown(Key.CtrlLeft) { pressKey(Key.C) } }
        compose.waitForIdle()
        val got = clip.got?.text
        case += "+"; compose.waitForIdle()
        return got
    }

    @Test
    fun a_copy() {
        show()
        for (s in listOf(1f, 2f)) {
            scale = s
            fun go(name: String, what: String, from: () -> Offset, to: () -> Offset) {
                set(name)
                say("COPY x$s $name / $what → [${drag(from(), to())}]")
            }
            go("table-then-prose", "모두", { at("앞글", 0f, .1f, .5f) }, { at("뒷글", 1f, .9f, 4f) })
            go("table-then-prose", "거꾸로 모두", { at("뒷글", 1f, .9f, 4f) }, { at("앞글", 0f, .1f, .5f) })
            go("table-then-prose", "앞글 가운데에서 표 가운데까지", { at("앞글", .3f) }, { at("가나", .6f) })
            go("table-then-prose", "표 가운데에서 뒷글까지", { at("시각", 0f, .5f, .5f) }, { at("뒷글", 1f, .9f, 4f) })
            go("table-then-prose", "표 끝 칸에서 표 끝까지", { at("가나", 0f, .5f, .5f) }, { at("열시", 0f, .5f, 200f) })
            go("table-only", "모두", { at("받는 분", 0f, .1f, .5f) }, { at("12월 31일", 1f, .9f, 1f) })
            go("table-only", "한 칸 안에서", { at("12월 29일", 0f, .5f, .5f) }, { at("12월 29일", 0f, .5f, 30f * s) })
            go("table-only", "첫 칸 하나, 칸 끝까지", { at("이**님", 0f, .5f, .5f) }, { at("이**님", 1f, .5f, -1f) })
            go("table-only", "첫 칸 하나, 칸 사이까지 끌어서", { at("이**님", 0f, .5f, .5f) }, { at("이**님", 1f, .5f, 5f) })
            go("table-only", "둘째 칸 하나, 왼쪽 칸 사이까지 끌어서", { at("12월 29일", 0f, .5f, 40f * s) }, { at("12월 29일", 0f, .5f, -5f) })
            go("table-only", "끝 칸 하나, 오른쪽 끝을 지나서", { at("12월 29일", 0f, .5f, .5f) }, { at("12월 29일", 1f, .5f, 6f) })
            go("table-only", "둘째 칸에서 아랫줄 둘째 칸까지", { at("12월 29일", 0f, .5f, .5f) }, { at("12월 31일", 1f, .5f, -1f) })
            go("blank-cells", "모두", { at("이름", 0f, .1f, .5f) }, { at("끝칸", 1f, .9f, 1f) })
            go("fewer-and-more", "모두", { at("하나", 0f, .1f, .5f) }, { at("아아", 1f, .9f, 200f) })
            go("one-column", "모두", { at("이름", 0f, .1f, .5f) }, { at("다라", 1f, .9f, 1f) })
            go("two-tables", "모두", { at("이름", 0f, .1f, .5f) }, { at("천원", 1f, .9f, 1f) })
            go("rule-between", "모두", { at("앞글", 0f, .1f, .5f) }, { at("뒷글", 1f, .9f, 4f) })
            go("quote-first", "인용 글자에서 모두", { at("원문", 0f, .1f, 14f) }, { at("답입니다", 1f, .9f, 4f) })
            go("quote-first", "답에서 거꾸로 인용까지", { at("답입니다", .5f) }, { at("원문", 0f, .1f, 14f) })
            go("quote-only", "모두", { at("원문", 0f, .5f, 14f) }, { at("원문", 1f, .9f, 1f) })
            go("quote-first", "모두", { at("원문", 0f, .1f, .5f) }, { at("답입니다", 1f, .9f, 4f) })
            go("link-cell", "모두", { at("이름", 0f, .1f, .5f) }, { at("example.com/b", 1f, .9f, 1f) })
            go("two-line-cell", "모두", { at("앞글", 0f, .1f, .5f) }, { at("뒷글", 1f, .9f, 4f) })
            go("long-cell", "모두", { at("앞글", 0f, .1f, .5f) }, { at("뒷글", 1f, .9f, 4f) })
            go("long-cell", "긴 칸 끝줄에서 그 칸 처음으로", { at("이 칸은", .4f, .9f) }, { at("이 칸은", 0f, .1f, .5f) })
            go("long-cell", "긴 칸 끝줄에서 다음 줄 첫 칸까지", { at("이 칸은", .1f, .9f) }, { at("다라", 1f, .5f, -1f) })
            go("wide", "모두", { at("넓은 표입니다", 0f, .1f, .5f) }, { at("넓은 표 끝", 1f, .9f, 4f) })
            go("wide", "가로로 민 뒤 모두", {
                compose.onNode(SemanticsMatcher.keyIsDefined(SemanticsProperties.HorizontalScrollAxisRange)).performSemanticsAction(SemanticsActions.ScrollBy) { it(500f, 0f) }
                compose.waitForIdle(); at("넓은 표입니다", 0f, .1f, .5f)
            }, { at("넓은 표 끝", 1f, .9f, 4f) })
            go("mixed", "모두", { at("두 건", 0f, .1f, .5f) }, { at("끝입니다", 1f, .9f, 4f) })
        }
    }

    /** 아래에서 위로 고를 때. */
    @Test
    fun h_upward() {
        show()
        for (s in listOf(1f, 2f)) { scale = s; upward("x$s") }
    }

    private fun upward(size: String) {
        fun go(name: String, what: String, from: () -> Offset, to: () -> Offset) {
            set(name)
            say("UP $size $name / $what → [${drag(from(), to())}]")
        }
        go("table-only", "끝 칸에서 제목 첫 칸까지", { at("12월 31일", 0f, .5f, 50f) }, { at("받는 분", 0f, .5f, .5f) })
        go("table-only", "끝줄 첫 칸 가운데에서 김** 까지", { at("이**님", 0f, .5f, 18f) }, { at("김**", 0f, .5f, .5f) })
        go("table-only", "끝줄 첫 칸 처음에서 김** 까지", { at("이**님", 0f, .5f, .5f) }, { at("김**", 0f, .5f, .5f) })
        go("table-only", "끝줄 첫 칸 처음에서 12월 29일 가운데까지", { at("이**님", 0f, .5f, .5f) }, { at("12월 29일", 0f, .5f, 20f) })
        go("table-only", "같은 줄 오른쪽에서 왼쪽", { at("12월 29일", 0f, .5f, 50f) }, { at("김**", 0f, .5f, .5f) })
        go("table-only", "같은 줄 왼쪽에서 오른쪽", { at("김**", 0f, .5f, .5f) }, { at("12월 29일", 0f, .5f, 50f) })
        go("table-then-prose", "뒷글에서 이름까지", { at("뒷글", .5f) }, { at("이름", 0f, .5f, .5f) })
        go("table-then-prose", "뒷글에서 앞글까지", { at("뒷글", .5f) }, { at("앞글", 0f, .5f, .5f) })
        go("blank-cells", "끝칸에서 이름까지", { at("끝칸", 0f, .5f, 20f) }, { at("이름", 0f, .5f, .5f) })
        go("two-line-cell", "짧다에서 둘줄까지", { at("짧다", 0f, .5f, 20f) }, { at("첫줄", 0f, .8f, .5f) })
        go("two-line-cell", "짧다에서 첫줄까지", { at("짧다", 0f, .5f, 20f) }, { at("첫줄", 0f, .2f, .5f) })
        go("two-line-cell", "뒷글에서 둘줄까지", { at("뒷글", .5f) }, { at("첫줄", 0f, .8f, .5f) })
        go("long-first", "끝값에서 긴 칸 끝줄까지", { at("끝값", 0f, .5f, 20f) }, { at("이 첫 칸은", 0f, .9f, .5f) })
        go("long-first", "끝값에서 긴 칸 첫 줄까지", { at("끝값", 0f, .5f, 20f) }, { at("이 첫 칸은", 0f, .1f, .5f) })
        go("long-first", "내려가기: 긴 칸 첫 줄에서 끝값까지", { at("이 첫 칸은", 0f, .1f, .5f) }, { at("끝값", 0f, .5f, 20f) })
        go("long-first", "내려가기: 긴 칸 끝줄에서 끝값까지", { at("이 첫 칸은", 0f, .9f, .5f) }, { at("끝값", 0f, .5f, 20f) })
        go("wide", "아래에서 위로", { at("넓은 표 끝", .5f) }, { at("넓은 표입니다", 0f, .5f, .5f) })
    }

    /** 답장 동작을 붙든 뒤 글이 바뀌거나, 답이 바뀌거나, 목록의 자리가 다른 답에 쓰일 때. */
    @Test
    fun i_stale() {
        val done = mutableListOf<String>()
        var list by mutableStateOf(listOf<ChatBubble>())
        var reply by mutableStateOf(true)
        val state = LazyListState()
        compose.setContent {
            OpenPickleTheme {
                LazyColumn(Modifier.fillMaxSize(), state) {
                    items(list, key = { it.id }, contentType = { it.fromUser }) { b ->
                        BubbleRow(b, onReply = if (reply) ({ done += b.id + ":" + b.text.replace("\n", "/").takeLast(24) }) else null)
                    }
                }
            }
        }
        val has = SemanticsMatcher.keyIsDefined(SemanticsActions.CustomActions)
        fun now() = compose.onAllNodes(has).fetchSemanticsNodes().flatMap { it.config[SemanticsActions.CustomActions] }
        fun call(actions: List<CustomAccessibilityAction>): List<String> { done.clear(); compose.runOnIdle { actions.forEach { it.action() } }; compose.waitForIdle(); return done.distinct() }
        val table = "\n\n| 가 | 나 |\n|---|---|\n| 다 | 라 |"
        fun b(id: String, text: String) = ChatBubble(id, false, text, createdAt = Instant.EPOCH)
        list = listOf(b("a", "첫 글$table")); compose.waitForIdle()
        val held = now(); say("STALE 처음 ${call(held)}")
        list = listOf(b("a", "첫 글$table\n\n자란 글")); compose.waitForIdle()
        say("STALE 글이 자란 뒤, 전에 붙든 동작 ${call(held)} 새로 읽은 동작 ${call(now())}")
        list = listOf(b("a", "아주 다른 글")); compose.waitForIdle()
        say("STALE 글이 바뀐 뒤, 전에 붙든 동작 ${call(held)} 새로 읽은 동작 ${call(now())}")
        reply = false; compose.waitForIdle(); say("STALE 답장할 수 없을 때 동작 수 ${now().size}, 전에 붙든 동작 ${call(held)}")
        list = listOf(b("a", "다시 바뀐 글")); reply = true; compose.waitForIdle(); say("STALE 다시 답장할 수 있을 때 ${call(now())}")
        list = List(300) { b("n$it", "답 $it$table") }; compose.waitForIdle()
        var bad = 0; var seen = 0
        for (at in listOf(0, 40, 80, 41, 200, 199, 3, 0, 250, 100)) {
            compose.runOnIdle { kotlinx.coroutines.runBlocking { state.scrollToItem(at) } }; compose.waitForIdle()
            val visible = state.layoutInfo.visibleItemsInfo.map { it.key as String }
            val got = call(now()).map { it.substringBefore(":") }; seen += got.size
            if (!visible.containsAll(got) || got.isEmpty()) { bad++; say("STALE 자리 $at 보임=$visible 답장=$got") }
        }
        list = listOf(b("new", "맨 위에 낀 답$table")) + list; compose.runOnIdle { kotlinx.coroutines.runBlocking { state.scrollToItem(0) } }; compose.waitForIdle()
        say("STALE 목록에서 자리를 돌려 쓸 때 본 답=$seen 틀림=$bad, 위에 낀 뒤 ${call(now()).map { it.substringBefore(":") }}")
    }

    @Test
    fun b_spoken() {
        show()
        fun words(node: SemanticsNode): String = "말=${node.config.getOrNull(SemanticsProperties.ContentDescription)} 글=${node.config.getOrNull(SemanticsProperties.Text)?.map { it.text }}"
        fun list(name: String) {
            val all = mutableListOf<SemanticsNode>()
            fun walk(n: SemanticsNode) { all += n; n.children.forEach(::walk) }
            walk(compose.onNodeWithTag("reply").fetchSemanticsNode())
            all.drop(1).forEach { n ->
                val actions = n.config.getOrNull(SemanticsActions.CustomActions)?.map { it.label }
                val has = n.config.contains(SemanticsProperties.Text) || n.config.contains(SemanticsProperties.ContentDescription)
                if (has || actions != null || n.config.contains(SemanticsActions.OnClick))
                    say("SPOKEN $name y=${n.boundsInRoot.top.toInt()}..${n.boundsInRoot.bottom.toInt()} 답장=${actions ?: "-"} ${words(n)}")
            }
            replied = 0
            compose.runOnUiThread { all.forEach { n -> n.config.getOrNull(SemanticsActions.CustomActions)?.forEach { it.action() } } }
            say("SPOKEN $name 답장된 수=$replied")
        }
        for (name in RevCases.replies.keys) { set(name); list(name) }
        case = "error"; bubble = ChatBubble("a", false, "[오류] 답을 만들지 못했습니다.", isError = true, createdAt = Instant.EPOCH); replyable = false; compose.waitForIdle(); list("error")
        replyable = true
        case = "file-only"; bubble = ChatBubble("a", false, "", createdAt = Instant.EPOCH, attachments = listOf(com.openpickle.app.data.RuntimeApiClient.FileDto("f", "a.pdf", "application/pdf", kind = "file"))); compose.waitForIdle(); list("file-only")
    }

    /** 답이 한 글자씩 오는 동안. */
    @Test
    fun c_growing() {
        show()
        for ((name, reply) in RevCases.replies) {
            val heights = mutableListOf<Int>()
            case = "grow-$name"
            for (typing in listOf(true, false)) for (end in 0..reply.length) {
                bubble = ChatBubble("a", false, reply.take(end), live = if (typing) LiveAnswer(0).type() else null, createdAt = if (typing) null else Instant.EPOCH)
                replyable = !typing
                compose.waitForIdle()
                heights += compose.onNodeWithTag("reply").fetchSemanticsNode().size.height
            }
            say("GROW $name ${heights.hashCode()} n=${heights.size} last=${heights.last()}")
        }
    }

    @Test
    fun d_layout() {
        show()
        for (s in listOf(1f, 1.6f, 2f)) for (w in listOf(371, 288)) {
            scale = s; wide = w
            for (name in RevCases.replies.keys) {
                set("$name", RevCases.replies.getValue(name)); case = "$name-$s-$w"; compose.waitForIdle()
                compose.onAllNodes(hasAnyAncestor(hasTestTag("reply")) and SemanticsMatcher.keyIsDefined(SemanticsProperties.Text), useUnmergedTree = true).fetchSemanticsNodes().forEachIndexed { i, n ->
                    val b = n.boundsInRoot
                    val lines = mutableListOf<androidx.compose.ui.text.TextLayoutResult>().also { n.config.getOrNull(SemanticsActions.GetTextLayoutResult)?.action?.invoke(it) }.firstOrNull()?.lineCount
                    say("LAY x$s w$w $name #$i ${n.positionInRoot.x.toInt()} ${n.positionInRoot.y.toInt()} h${n.size.height} lines=$lines ${n.config[SemanticsProperties.Text].joinToString { it.text }.take(14)}")
                }
                say("LAY x$s w$w $name all h=${compose.onNodeWithTag("reply").fetchSemanticsNode().size.height} sizes=${sizes.distinct()}")
                if (name in listOf("mixed", "wide", "long-cell", "blank-cells")) picture("lay-$name-$s-$w")
            }
        }
    }

    @Test
    fun e_fuzz() {
        val bits = listOf("|", "|", "|", "-", "---", ":", " ", "\n", "\n", "가", "ab", "\\", "\\|", "**", "`", "```", ">", "<br>", "#", "[a](https://e.kr/a|b)", "| 가 | 나 |\n|---|---|\n")
        var tables = 0; var bad = 0
        repeat(400_000) { seed ->
            val r = Random(seed); val text = buildString { repeat(r.nextInt(4, 40)) { append(bits[r.nextInt(bits.size)]) } }
            for (arriving in listOf(true, false)) parseReplyBlocks(text, arriving).filterIsInstance<ReplyBlock.Table>().forEach { t ->
                tables++
                val n = t.rows.firstOrNull()?.size ?: 0
                if (n == 0 || t.rows.any { it.size != n }) { bad++; if (bad < 5) say("FUZZ bad [$text]") }
            }
        }
        var least = Float.MAX_VALUE
        repeat(300_000) { seed ->
            val r = Random(seed); val n = r.nextInt(1, 9)
            val words = List(n) { 12 + r.nextFloat() * 400 }; val lines = words.map { it + r.nextFloat() * 600 }
            least = minOf(least, columnWidths(words, lines, 40 + r.nextFloat() * 900).min())
        }
        say("FUZZ tables=$tables bad=$bad 가장 좁은 칸=$least")
    }

    @Test
    fun f_cost() {
        var shown by mutableStateOf(0)
        var tick by mutableStateOf(0)
        val seen = mutableListOf<Int>()
        compose.setContent {
            OpenPickleTheme {
                LazyColumn(Modifier.fillMaxSize()) {
                    items(shown, key = { it }) { BubbleRow(ChatBubble("a", false, RevCases.long, createdAt = Instant.EPOCH), onReply = { replied++ }) }
                }
                if (tick < 0) Box(Modifier)
            }
        }
        val times = mutableListOf<Double>()
        repeat(60) {
            shown = 0; compose.waitForIdle()
            val start = System.nanoTime(); shown = 1; compose.waitForIdle(); times += (System.nanoTime() - start) / 1e6
        }
        val last = times.drop(20).sorted()
        say("COST 긴 답 처음 그리기 중앙값=%.1fms p90=%.1fms".format(last[last.size / 2], last[last.size * 9 / 10]))
    }

    /** 긴 답을 끌어 고르는 동안 한 번 움직일 때 드는 시간. */
    @Test
    fun g_drag_cost() {
        show(); set("long", RevCases.long)
        val top = at("1번째 표", 0f, .5f, 1f)
        val times = mutableListOf<Double>()
        repeat(3) { round ->
            compose.onRoot().performMouseInput { moveTo(top); press(); advanceEventTime(50) }
            repeat(60) { i ->
                val start = System.nanoTime()
                compose.onRoot().performMouseInput { moveTo(Offset(top.x + 200f, top.y + 30f * (i + 1))); advanceEventTime(16) }
                compose.waitForIdle(); if (round > 0) times += (System.nanoTime() - start) / 1e6
            }
            compose.onRoot().performMouseInput { release() }
            compose.waitForIdle()
        }
        times.sort()
        picture("drag-long")
        say("DRAG 한 번 움직일 때 중앙값=%.1fms p90=%.1fms".format(times[times.size / 2], times[times.size * 9 / 10]))
    }
}
