package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.activity.ComponentActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.*
import androidx.compose.ui.semantics.*
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.time.Instant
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
import com.openpickle.app.ui.old.AssistantReplyText as OldReplyText
import com.openpickle.app.ui.old.replyPlainText as oldPlainText

@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class ReadableReviewTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val blankActivity = object : ExternalResource() {
        private var large = false
        override fun apply(base: org.junit.runners.model.Statement, description: org.junit.runner.Description): org.junit.runners.model.Statement {
            large = description.methodName.startsWith("h_")
            return super.apply(base, description)
        }
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
            if (large) RuntimeEnvironment.setFontScale(1.6f)
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private fun say(text: String) = println("#### " + text.replace("\n", "⏎"))

    private val out = File("build/review").apply { mkdirs() }

    private fun picture(name: String) {
        compose.waitForIdle()
        val view = compose.activity.window.decorView
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        compose.runOnUiThread { view.draw(Canvas(bitmap)) }
        File(out, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test
    fun a_strings() {
        listOf(
            "홍**님 예약이 확인됐습니다.",
            "예약자는 홍**",
            "예약자는 홍**입니다.\n감사합니다.",
            "예약자는 kim***@example.com 입니다.",
            "kim***@example.com, lee***@example.com 두 곳으로 보냈습니다.",
            "kim***@example.com, lee***@example.com 두 곳으로 보냈습니다.\n끝",
            "연락처 010-**-1234\n끝",
            "연락처 010-***-1234 로 걸었습니다.\n끝",
            "카드 1234-56**-****-7890 결제\n끝",
            "카드 끝 번호 12**입니다",
            "***-1234 로 온 전화\n끝",
            "| 예약자 | 연락처 |\n|---|---|\n| 홍** | 010-**-1234 |\n| 김**님 | kim***@example.com |\n\n끝",
            "> 홍**님, 주문하신 상품이 도착했습니다.\n\n라고 왔습니다.",
            "> 홍**님 앞\n\n라고 왔습니다.",
            "2**3 은 8 입니다",
            "2**3 은 **8** 입니다.\n끝",
            "2**3 은 8, 3**2 는 9\n끝",
            "거듭제곱은 ** 로 씁니다. 예: `2**3` 은 8 입니다.\n끝",
            "파이썬의 **kwargs 는 이름 붙은 인자입니다.\n끝",
            "src/**/*.kt 를 봤습니다.\n끝",
            "**/*.kt 를 봤습니다.\n끝",
            "별점 ** 입니다.\n끝",
            "**굵게\n이어서** 끝\n끝",
            "[kim***@example.com](https://example.com/a) 로\n끝",
            "공식 계정은 **@tteuntteun** 입니다.",
            "계정은 **@tteuntteun** 이고 값은 **3,000원**입니다.",
            "**중요: 2*3=6** 입니다.",
            "홍**님, 김**님 예약",
        ).forEach {
            say("STR in  : $it")
            say("STR old : ${oldPlainText(it)}")
            say("STR come: ${parseReplyBlocks(it, arriving = true).joinToString("⏎") { b -> when (b) { is ReplyBlock.Prose -> b.spans; is ReplyBlock.Quote -> b.spans; is ReplyBlock.Table -> b.rows.flatten().flatten(); ReplyBlock.Rule -> emptyList() }.joinToString("") { s -> s.text } }}")
            say("STR new : ${replyPlainText(it)}  bold=${parseReplyBlocks(it).filterIsInstance<ReplyBlock.Prose>().flatMap { p -> p.spans }.filter { s -> s.strong || s.style == ReplyStyle.Bold }.map { s -> s.text }}")
        }
    }

    @Test
    fun j_addresses() {
        listOf(
            "https://example.com/guide에서 보십시오.",
            "https://example.com/guide입니다.",
            "(https://example.com/a_(b))에서",
            "**https://example.com/x**에서",
            "https://ko.wikipedia.org/wiki/2024년 문서입니다.",
            "https://ko.wikipedia.org/wiki/서울 문서입니다.",
            "https://ko.wikipedia.org/wiki/서울에서 봤습니다.",
            "https://search.example.com/?q=iPhone케이스 로 찾았습니다.",
            "https://en.wikipedia.org/wiki/Schrodinger's_cat 문서입니다.",
            "https://example.com/a|b 입니다.",
            "[글](https://known.example/cafe**?d=1234)",
            "[글](https://ko.wikipedia.org/wiki/2024년)에서",
            "[글](http://example.com/a) HTTPS://EXAMPLE.com/B 와 ftp://example.com/c javascript:alert(1)",
            "https://name:secret@example.com/ 와 [글](https://name@example.com/)",
        ).forEach {
            say("ADDR in  : $it")
            say("ADDR old : ${com.openpickle.app.ui.old.parseAssistantReply(it).mapNotNull { s -> s.url }}")
            say("ADDR new : ${parseAssistantReply(it).mapNotNull { s -> s.url }} | ${replyPlainText(it)}")
        }
    }

    private val reply = """
        회의는 **내일 오전 10시**로 옮겼습니다. 장소는 그대로이고, 참석자 네 명에게 모두 알렸습니다.

        ## **준비물**

        - **신분증**: 방문증을 받을 때 꼭 필요하니 잊지 말고 챙기십시오. 없으면 들어갈 수 없습니다.
        - 노트북
          - 충전기도 함께 넣으십시오. 회의실에는 콘센트가 두 개뿐입니다.
        1. 정문에서 등록합니다.
        2. 3층으로 올라갑니다.

        > **주의**: 엘리베이터가 공사 중입니다.
        > 계단을 쓰십시오.

        ### 요금
        | 항목 | 요금 |
        |---|---|
        | **주차** | **3,000원** |
        | 커피 | 4,500원 |

        ---
        자세한 것은 **[안내문](https://example.com/guide)**에 있습니다. `A-12` 구역입니다.
    """.trimIndent()

    @Test
    fun b_heights() {
        var text by mutableStateOf("")
        var old = 0
        var new = 0
        compose.setContent {
            OpenPickleTheme {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Box(Modifier.width(379.dp).onSizeChanged { new = it.height }) { AssistantReplyText(text, arriving = true) }
                    Box(Modifier.width(379.dp).onSizeChanged { old = it.height }) { OldReplyText(text) }
                }
            }
        }
        val density = compose.density.density
        var o = 0f; var n = 0f; var os = 0; var ns = 0
        for (end in 1..reply.length) {
            text = reply.take(end)
            compose.waitForIdle()
            val o2 = old / density; val n2 = new / density
            val tail = text.takeLast(14)
            if (o2 < o - 0.5f) { os++; say("H old shrink @$end $o -> $o2 [$tail]") }
            if (n2 < n - 0.5f) { ns++; say("H new shrink @$end $n -> $n2 [$tail]") }
            if (n2 > n + 0.5f || o2 > o + 0.5f) say("H grow @$end old $o->$o2 new $n->$n2 [$tail]")
            o = o2; n = n2
        }
        say("H shrinks old=$os new=$ns final old=$o new=$n")
    }

    private fun long(kind: String): String = buildString {
        var i = 0
        while (length < 10_000) {
            i++
            when (kind) {
                "mixed" -> {
                    append("## ${i}번째 묶음\n\n이 묶음에서는 **중요한 숫자 $i,000원**과 그 까닭을 적습니다. 자세한 것은 [안내 $i](https://example.com/$i)에 있습니다.\n\n")
                    repeat(5) { append("- **항목 $it**: 넘어가는 줄이 생기도록 조금 길게 적은 설명입니다. 두 줄쯤 됩니다.\n") }
                    append("\n")
                }
                "code" -> { if (i == 1) append("```kotlin\n"); append("    val value$i = compute($i)\n") }
                "steps" -> append("${i}. **단계 ${i}**: 화면 위의 단추를 누르고 나서 나오는 목록에서 알맞은 것을 고른 뒤 확인을 누르면 됩니다. 잘 안 되면 처음부터 다시 하십시오.\n")
                "numbers" -> append("${i % 999 + 1}. 짧은 항목입니다\n")
                else -> append("문단 하나로 길게 이어지는 글입니다. ")
            }
        }
    }.take(10_000)

    @Test
    fun c_cost() {
        var text by mutableStateOf("")
        var which by mutableStateOf(0)
        compose.setContent {
            OpenPickleTheme {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Box(Modifier.width(379.dp)) { if (which == 1) AssistantReplyText(text, arriving = true) else if (which == 0) OldReplyText(text) }
                }
            }
        }
        for (kind in listOf("mixed", "code", "steps", "numbers", "plain")) {
            val whole = long(kind)
            repeat(2) { round ->
                for (version in 0..1) {
                    which = version
                    val times = mutableListOf<Double>()
                    for (end in 9_000..whole.length step 10) {
                        val start = System.nanoTime()
                        text = whole.take(end)
                        compose.waitForIdle()
                        times += (System.nanoTime() - start) / 1e6
                    }
                    times.sort()
                    say("C $kind round $round ${if (version == 1) "new" else "old"} frame median=%.1fms p90=%.1fms".format(times[times.size / 2], times[times.size * 9 / 10]))
                }
            }
            val parse = (1..60).map {
                val s = System.nanoTime(); val b = parseReplyBlocks(whole)
                val m = System.nanoTime(); b.filterIsInstance<ReplyBlock.Prose>().forEach { p -> replyParagraphs(p.spans) }
                Pair((m - s) / 1e6, (System.nanoTime() - m) / 1e6)
            }.takeLast(20)
            val oldParse = (1..60).map { val s = System.nanoTime(); com.openpickle.app.ui.old.parseReplyBlocks(whole); (System.nanoTime() - s) / 1e6 }.takeLast(20)
            say("C $kind parse old=%.2f new=%.2f paragraphs=%.2f ms".format(oldParse.average(), parse.map { it.first }.average(), parse.map { it.second }.average()))
        }
    }

    private class Clip : ClipboardManager {
        var got: AnnotatedString? = null
        override fun getText() = got
        override fun setText(annotatedString: AnnotatedString) { got = annotatedString }
    }
    private class Bar : TextToolbar {
        var copy: (() -> Unit)? = null
        override val status = TextToolbarStatus.Hidden
        override fun hide() {}
        override fun showMenu(rect: Rect, onCopyRequested: (() -> Unit)?, onPasteRequested: (() -> Unit)?, onCutRequested: (() -> Unit)?, onSelectAllRequested: (() -> Unit)?) { copy = onCopyRequested }
    }

    @Test
    fun d_copy() {
        val clip = Clip(); val bar = Bar()
        var text by mutableStateOf("")
        var which by mutableStateOf(0)
        compose.setContent {
            CompositionLocalProvider(LocalClipboardManager provides clip, LocalTextToolbar provides bar) {
                OpenPickleTheme {
                    Box(Modifier.width(379.dp).testTag("box")) {
                        key(which, text) { SelectionContainer { if (which == 1) AssistantReplyText(text, arriving = false) else OldReplyText(text) } }
                    }
                }
            }
        }
        listOf(
            "첫 문단입니다.\n둘째 줄입니다.\n\n## 준비물\n- 여권\n- 우산\n\n\n끝입니다.",
            "이렇게 왔습니다.\n> 내일 봅시다.\n> 열 시입니다.\n답을 보낼까요?",
            "표입니다.\n\n| 가 | 나 |\n|---|---|\n| 1 | 2 |\n\n끝입니다.",
        ).forEach { sample ->
            for (version in 0..1) {
                which = version; text = sample; clip.got = null; bar.copy = null
                compose.waitForIdle()
                compose.onNodeWithTag("box").performMouseInput {
                    moveTo(Offset(2f, 20f)); press(); advanceEventTime(50)
                    repeat(10) { step -> moveTo(Offset(2f + (width - 6f) * (step + 1) / 10, 20f + (height - 24f) * (step + 1) / 10)); advanceEventTime(30) }
                    release()
                }
                compose.waitForIdle()
                compose.onNodeWithTag("box").performKeyInput { keyDown(androidx.compose.ui.input.key.Key.CtrlLeft); pressKey(androidx.compose.ui.input.key.Key.C); keyUp(androidx.compose.ui.input.key.Key.CtrlLeft) }
                compose.waitForIdle()
                picture("copy-${if (version == 1) "new" else "old"}-${sample.length}")
                say("COPY ${if (version == 1) "new" else "old"} [${clip.got?.text}]")
            }
        }
    }

    private fun nodes(tag: String) = buildList {
        fun walk(node: SemanticsNode) {
            val said = node.config.getOrNull(SemanticsProperties.Text)?.joinToString("|") { it.text }
            val described = node.config.getOrNull(SemanticsProperties.ContentDescription)
            if (said != null || described != null) add("y=${(node.boundsInRoot.top / compose.density.density).toInt()} ${said ?: described}" + if (node.config.contains(SemanticsProperties.Heading)) " (heading)" else "")
            node.children.forEach(::walk)
        }
        walk(compose.onNodeWithTag(tag, useUnmergedTree = true).fetchSemanticsNode())
    }

    @Test
    fun e_reading_and_pictures() {
        var text by mutableStateOf(reply)
        var which by mutableStateOf(1)
        var scale by mutableStateOf(1f)
        var wide by mutableStateOf(379)
        var dark by mutableStateOf(false)
        compose.setContent {
            val d = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(d.density, scale)) {
                OpenPickleTheme(darkTheme = dark) {
                    Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).verticalScroll(rememberScrollState())) {
                        Box(Modifier.padding(16.dp).width(wide.dp).testTag("reply")) { if (which == 1) AssistantReplyText(text, arriving = false) else OldReplyText(text) }
                    }
                }
            }
        }
        for (version in 0..1) {
            which = version; compose.waitForIdle()
            nodes("reply").forEach { say("READ ${if (version == 1) "new" else "old"} $it") }
            picture("reply-${if (version == 1) "new" else "old"}")
        }
        dark = true; picture("reply-new-dark"); dark = false
        for ((s, w) in listOf(1f to 379, 1.6f to 379, 1.6f to 288, 2f to 288)) {
            scale = s; wide = w; compose.waitForIdle()
            picture("reply-new-$s-$w")
            compose.onAllNodes(hasAnyAncestor(hasTestTag("reply")) and SemanticsMatcher.keyIsDefined(SemanticsActions.GetTextLayoutResult), useUnmergedTree = true)
                .fetchSemanticsNodes().forEach { node ->
                    val got = mutableListOf<TextLayoutResult>()
                    node.config[SemanticsActions.GetTextLayoutResult].action!!(got)
                    val r = got.single()
                    say("LINES $s/$w overflow=${r.hasVisualOverflow} " + (0 until r.lineCount).joinToString(" / ") { l ->
                        val a = r.getLineStart(l); val b = r.getLineEnd(l, true)
                        "%.0f,h%.0f:%s".format(r.getLineLeft(l) / compose.density.density, (r.getLineBottom(l) - r.getLineTop(l)) / compose.density.density, r.layoutInput.text.substring(a, maxOf(a, b)).take(9))
                    })
                }
        }
        scale = 1f; wide = 379
        text = "**[튼튼짐](https://example.com/gym)**은 싸고 **[계정](https://name:secret@example.com/)** **[열기](intent://test)** ## [제목 링크](https://example.org/)\n## [제목 링크](https://example.org/)\n본문입니다.\n### `adb devices`\n본문입니다."
        picture("links-new")
    }

    /** 실제 말풍선(줄어들 때 200ms 로 줄이는 것 포함) 안에서 한 글자씩 왔을 때 높이가 얼마나 줄어드는지. */
    @Test
    fun i_jump() {
        var text by mutableStateOf("")
        var which by mutableStateOf(1)
        var height = 0
        compose.setContent {
            OpenPickleTheme {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    key(which) {
                        AssistantBubble(LiveAnswer(0).type(), written = text.isNotBlank(), LiveLink.Online, still = false, { 0L }, {}, Modifier.width(379.dp).onSizeChanged { height = it.height }) {
                            if (which == 1) AssistantReplyText(text, arriving = true) else OldReplyText(text)
                        }
                    }
                }
            }
        }
        compose.mainClock.autoAdvance = false
        for (every in listOf(48L, 96L, 320L)) for (version in 0..1) {
            text = ""; which = version
            compose.mainClock.advanceTimeBy(1_000)
            var peak = 0f; var last = 0f; var worst = 0f; var drops = 0; val log = mutableListOf<String>()
            for (end in 1..reply.length) {
                text = reply.take(end)
                repeat((every / 16).toInt()) {
                    compose.mainClock.advanceTimeByFrame()
                    compose.waitForIdle()
                    val now = height / compose.density.density
                    if (now < last - 0.5f) { drops++; log += "@$end $last->$now" }
                    peak = maxOf(peak, now); worst = maxOf(worst, peak - now); last = now
                }
            }
            say("JUMP every=${every}ms ${if (version == 1) "new" else "old"} peak=$peak frames going down=$drops, most below peak=${worst}dp ${log.take(14)}")
        }
    }

    @Test
    fun h_phone_large_text() {
        var which by mutableStateOf(1)
        compose.setContent {
            OpenPickleTheme {
                Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).verticalScroll(rememberScrollState())) {
                    Box(Modifier.padding(16.dp).width(328.dp).testTag("reply")) { if (which == 1) AssistantReplyText(reply, arriving = false) else OldReplyText(reply) }
                }
            }
        }
        say("LARGE fontScale=${compose.activity.resources.configuration.fontScale}")
        picture("large-new")
        which = 0
        picture("large-old")
    }

    @Test
    fun f_links() {
        val opened = mutableListOf<String>()
        var which by mutableStateOf(0)
        compose.setContent {
            CompositionLocalProvider(LocalUriHandler provides object : UriHandler { override fun openUri(uri: String) { opened += uri } }) {
                OpenPickleTheme {
                    Box(Modifier.width(379.dp).testTag("box")) {
                        val text = "**[튼튼짐](https://example.com/gym)**이 쌉니다."
                        SelectionContainer { if (which == 1) AssistantReplyText(text, arriving = false) else OldReplyText(text) }
                    }
                }
            }
        }
        for (version in 0..1) {
            which = version; opened.clear(); compose.waitForIdle()
            compose.onNodeWithTag("box").performTouchInput { click(Offset(40f, centerY)) }
            compose.waitForIdle()
            say("LINK ${if (version == 1) "new" else "old"} opened=$opened")
        }
    }

    @Test
    fun g_bubble_with_picture() {
        var bubble by mutableStateOf(ChatBubble("m", false, "", live = LiveAnswer(0)))
        compose.setContent {
            OpenPickleTheme {
                Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).verticalScroll(rememberScrollState()).testTag("reply")) {
                    BubbleRow(bubble, clock = { 0L })
                }
            }
        }
        compose.mainClock.autoAdvance = false
        fun height() = compose.onNodeWithTag("reply").fetchSemanticsNode().children.maxOfOrNull { it.boundsInRoot.bottom }?.div(compose.density.density)
        compose.mainClock.advanceTimeBy(500)
        say("BUB waiting ${nodes("reply")} bottom=${height()}")
        for (part in listOf("#", "##", "## ", "## 결", "## 결론", "## 결론\n", "## 결론\n>", "## 결론\n> 원", "## 결론\n> 원문\n\n끝")) {
            bubble = bubble.copy(text = part, live = LiveAnswer(0).type())
            compose.mainClock.advanceTimeBy(400)
            say("BUB [$part] ${nodes("reply")}")
        }
        bubble = bubble.copy(live = null, attachments = listOf(FileDto("f", "f.png", "image/png", kind = "image", width = 1200, height = 800)), createdAt = Instant.EPOCH)
        compose.mainClock.advanceTimeBy(1000)
        say("BUB done ${nodes("reply")}")
        compose.mainClock.autoAdvance = true
        picture("bubble-with-picture")
    }
}
