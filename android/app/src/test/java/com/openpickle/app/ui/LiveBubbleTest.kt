package com.openpickle.app.ui

import android.content.ComponentName
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.MotionDurationScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasScrollAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.unit.dp
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.util.concurrent.TimeUnit
import kotlin.math.abs
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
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

/** 답을 준비하던 말풍선이 답으로 바뀌는 동안을 한 프레임씩 보고, TalkBack 이 읽을 것을 본다. */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class LiveBubbleTest {
    private class Motion : MotionDurationScale {
        override var scaleFactor by mutableFloatStateOf(1f)
    }

    private val motion = Motion()
    private val compose = createAndroidComposeRule<ComponentActivity>(motion)

    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private var now = 0L
    private var link by mutableStateOf(LiveLink.Online)
    private var still by mutableStateOf(false)
    private var live by mutableStateOf<LiveAnswer?>(LiveAnswer(0))
    private var text by mutableStateOf("")
    private var stops = 0

    private fun show() {
        compose.mainClock.autoAdvance = false
        compose.setContent {
            OpenPickleTheme {
                Column {
                    BubbleRow(
                        ChatBubble("a", false, text, live = live), link = link, still = still, clock = { now },
                        onToggleSteps = { live = live?.run { copy(open = !open) } },
                        onStop = { stops++; live = live?.copy(stopping = true) },
                    )
                    Text("다음 줄")
                }
            }
        }
        frames(30)
    }

    private fun frames(count: Int) = repeat(count) {
        now += 16
        compose.mainClock.advanceTimeByFrame()
        shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS)
    }

    private fun below() = compose.onNode(hasText("다음 줄")).fetchSemanticsNode().positionInRoot.y

    private fun said(text: String) = compose.onNode(hasContentDescription(text)).fetchSemanticsNode().config

    /** 바뀐 뒤 아래 줄의 자리를 프레임마다 적는다. */
    private fun path(change: () -> Unit): List<Float> {
        val from = below()
        change()
        return listOf(from) + List(30) { frames(1); below() }
    }

    @Test
    fun `첫 글자가 오면 높이가 튀지 않고 줄어든다`() {
        show()
        live = live?.start("웹 검색")?.start("웹페이지 읽기")?.copy(open = true)
        frames(30)
        val path = path { live = live?.type(); text = "첫 글자" }
        val moves = path.zipWithNext { a, b -> b - a }
        val total = path.first() - path.last()
        assertTrue(path.toString(), total > 0 && moves.all { it <= 0.5f })
        assertTrue(path.toString(), moves.all { abs(it) < total / 3 })
    }

    @Test
    fun `첫 글자가 오면 멈추기가 들어갈 만큼만 한 번 늘어난다`() {
        show()
        val path = path { live = live?.type(); text = "첫 글자" }
        assertEquals(path.toString(), 1, path.zipWithNext().count { (a, b) -> a != b })
    }

    @Test
    fun `닫히지 않은 굵은 표시는 글이 나오는 동안만 감춘다`() {
        show()
        live = live?.type(); text = "예약자는 홍**님"; frames(30)
        compose.onNode(hasText("예약자는 홍님")).assertExists()
        live = live?.enter(LivePhase.Stopped); frames(30)
        compose.onNode(hasText("예약자는 홍**님")).assertExists()
    }

    @Test
    fun `승인 카드가 있거나 애니메이션을 껐으면 한 번에 바뀐다`() {
        show()
        for (cut in listOf({ still = true }, { still = false; motion.scaleFactor = 0f })) {
            text = ""; live = LiveAnswer(0); cut(); frames(30)
            val path = path { live = live?.type(); text = "첫 글자" }
            assertEquals(path.toString(), 1, path.zipWithNext().count { (a, b) -> a != b })
        }
    }

    @Test
    fun `승인 카드가 있으면 하는 일이 길어도 한 줄이고 지난 시간이 붙어도 아래가 밀리지 않는다`() {
        show()
        val one = below()
        // 이 시험은 글자 폭을 재지 않으므로 줄바꿈으로 두 줄을 만든다.
        live = live?.start("웹페이지 읽기 ·\nexample.com"); frames(20)
        assertTrue("두 줄까지 보인다", below() > one)
        still = true; frames(20)
        assertEquals(one, below())
        now += 15_000; frames(80)
        assertEquals(one, below())
    }

    @Test
    fun `움직이거나 도구가 바뀔 때는 읽지 않고 기다리거나 멈출 때만 알린다`() {
        show()
        assertNull(said("답을 준비하고 있습니다").getOrNull(SemanticsProperties.LiveRegion))
        live = live?.start("웹 검색"); frames(1_200)
        // 지난 시간은 보이지만 1초마다 바뀌는 글을 읽을 거리로 내놓지 않는다.
        val line = said("지금 웹 검색")
        assertNull(line.getOrNull(SemanticsProperties.LiveRegion))
        assertNull(line.getOrNull(SemanticsProperties.Text))
        now += 60_000; frames(80)
        said("지금 웹 검색, 1분 지남")

        live = live?.enter(LivePhase.Approval); frames(20)
        assertEquals(LiveRegionMode.Polite, said("승인을 기다리고 있습니다.").getOrNull(SemanticsProperties.LiveRegion))
        link = LiveLink.Connecting; frames(20)
        assertEquals(LiveRegionMode.Polite, said("서버에 연결하고 있습니다.").getOrNull(SemanticsProperties.LiveRegion))
    }

    @Test
    fun `누르면 지금까지 한 일을 펼치고 다시 누르면 접는다`() {
        show()
        assertNull(said("답을 준비하고 있습니다").getOrNull(SemanticsActions.OnClick))
        live = live?.start("날씨 조회")?.start("웹 검색"); frames(20)
        val steps = { compose.onAllNodes(hasText("날씨 조회")).fetchSemanticsNodes().size }
        assertEquals("접힘", said("지금 웹 검색").getOrNull(SemanticsProperties.StateDescription))
        assertEquals(0, steps())
        compose.onNode(hasContentDescription("지금 웹 검색")).performSemanticsAction(SemanticsActions.OnClick); frames(20)
        assertEquals("펼침", said("지금 웹 검색").getOrNull(SemanticsProperties.StateDescription))
        assertEquals(1, steps())
        compose.onNode(hasContentDescription("지금 웹 검색")).performSemanticsAction(SemanticsActions.OnClick); frames(20)
        assertEquals(0, steps())
    }

    private fun shows(text: String) = compose.onAllNodes(hasContentDescription(text)).fetchSemanticsNodes().isNotEmpty()

    @Test
    fun `답은 준비하거나 쓰는 동안 언제든 한 번 눌러 멈춘다`() {
        show()
        for (state in listOf(LiveAnswer(0), LiveAnswer(0).start("웹 검색"), LiveAnswer(0, LivePhase.Approval), LiveAnswer(0).type())) {
            live = state; text = if (state.typing) "쓰는 중" else ""; stops = 0; frames(30)
            compose.onNode(hasContentDescription("답 멈추기")).performSemanticsAction(SemanticsActions.OnClick); frames(30)
            assertEquals(1, stops)
            assertEquals(LiveRegionMode.Polite, said("멈추고 있습니다.").getOrNull(SemanticsProperties.LiveRegion))
            assertFalse("두 번 누르지 못한다", shows("답 멈추기"))
        }
        live = LiveAnswer(0, LivePhase.Stopped); frames(30)
        assertFalse(shows("답 멈추기"))
        live = null; text = "다 쓴 답"; frames(30)
        assertFalse(shows("답 멈추기"))
    }

    @Test
    fun `맡긴 일은 펼친 뒤에만 멈추기가 보이고 이름과 하는 일을 함께 읽는다`() {
        live = LiveAnswer(0, job = "청소기 비교")
        show()
        said("맡긴 일 청소기 비교, 준비하고 있습니다")
        live = live?.start("날씨 조회")?.start("웹 검색"); frames(20)
        assertFalse(shows("청소기 비교 멈추기"))
        compose.onNode(hasContentDescription("맡긴 일 청소기 비교, 지금 웹 검색")).performSemanticsAction(SemanticsActions.OnClick); frames(20)
        compose.onNode(hasText("날씨 조회")).assertExists()
        compose.onNode(hasContentDescription("청소기 비교 멈추기")).performSemanticsAction(SemanticsActions.OnClick)
        assertEquals(1, stops)
        live = LiveAnswer(0, LivePhase.Queued, job = "청소기 비교"); frames(20)
        assertNull(said("맡긴 일 청소기 비교, 순서를 기다리고 있습니다.").getOrNull(SemanticsProperties.LiveRegion))
    }

    /** 단추와 아래 줄의 자리. 글의 높이를 픽셀로 맞추며 생기는 1픽셀은 움직인 것이 아니다. */
    private fun assertSteady(stop: String, changes: Int, change: (Int) -> Unit) {
        fun places() = compose.onNode(hasContentDescription(stop)).fetchSemanticsNode().boundsInRoot.run { listOf(left, top, right, bottom, below()) }
        val before = places()
        for (number in 1..changes) {
            change(number); frames(20)
            assertTrue("$number: $before ${places()}", before.zip(places()).all { (a, b) -> abs(a - b) <= 1f })
        }
    }

    /** 목록이 맨 아래에 붙어 있으면 아래 줄이, 아니면 위가 그대로다. 둘 다 그대로여야 어느 쪽이든 단추가 움직이지 않는다. */
    @Test
    fun `펼쳐 둔 동안 한 일이 늘거나 하는 일이 두 줄이 되어도 멈추기가 움직이지 않는다`() {
        for (before in listOf(0, 2, 9)) {
            live = (1..before).fold(LiveAnswer(0, job = "청소기 비교")) { live, step -> live.start("한 일 $step") }
            if (before == 0) show()
            live = live?.copy(open = true); frames(30)
            assertSteady("청소기 비교 멈추기", changes = 10) { live = live?.start(if (it % 3 == 0) "웹페이지 읽기 ·\nexample.com" else "할 일 $it") }
            live = null; frames(30)
        }
    }

    @Test
    fun `답을 준비하는 동안 하는 일의 글이 짧거나 길어도 멈추기가 움직이지 않는다`() {
        show()
        assertSteady("답 멈추기", changes = 3) { live = live?.start(listOf("웹 검색", "웹페이지 읽기 · example.com", "찾기")[it - 1]) }
    }

    /** 바탕이 보이는 동안 너비가 바뀌면 넓었던 말풍선이 좁아지며 튄다. */
    @Test
    fun `멈추기가 없어지거나 답이 와도 바탕이 걷힐 때까지 말풍선의 너비가 그대로다`() {
        var width = 0
        compose.mainClock.autoAdvance = false
        compose.setContent {
            OpenPickleTheme {
                AssistantBubble(live, text.isNotEmpty(), link, still, { now }, {}, Modifier.onSizeChanged { width = it.width }, onStop = {}) { Text(text) }
            }
        }
        frames(30)
        val full = width
        for (end in listOf<() -> Unit>({ live = live?.type() }, { live = null })) {
            live = LiveAnswer(0).start("웹 검색"); text = ""; frames(30)
            assertEquals(full, width)
            live = live?.copy(stopping = true); frames(30)
            assertEquals("멈추는 중", full, width)
            live = live?.copy(stopping = false); frames(30)
            end(); text = "네"
            assertEquals("답이 온 뒤", List(10) { full }, List(10) { frames(1); width })
            frames(20)
            assertTrue("바탕이 걷히면 답의 글만큼이다: $width", width < full / 2)
        }
    }

    @Test
    @Config(qualifiers = "w320dp-h640dp-420dpi", fontScale = 2f)
    fun `좁은 화면에서 글씨가 커도 글이 멈추기에 가려지지 않는다`() {
        live = LiveAnswer(0, job = "아주 긴 이름을 가진 동네 도서관 휴관일과 주차 비교 조사", open = true)
        show()
        now += 90_000
        for (step in listOf("웹페이지 읽기 · www.example.com", "상영 시간표 읽기", "찾기")) { live = live?.start(step); frames(80) }
        fun place(text: String) = compose.onNode(hasContentDescription(text, substring = true) or hasText(text)).fetchSemanticsNode().boundsInRoot
        val stop = place("비교 조사 멈추기")
        assertTrue("줄 $stop", place("지금 찾기").right <= stop.left && stop.right <= compose.activity.window.decorView.width)
        assertTrue("한 일 $stop", place("상영 시간표 읽기").top >= stop.bottom)
    }

    @Test
    fun `멈춘 뒤에는 잡아 둔 높이를 풀어 빈 줄을 남기지 않는다`() {
        show()
        live = live?.start("날씨 조회")?.start("웹 검색")?.copy(open = true); frames(30)
        val held = below()
        live = live?.enter(LivePhase.Stopped); frames(60)
        val last = compose.onNode(hasText("웹 검색")).fetchSemanticsNode().boundsInRoot.bottom
        assertTrue("$held ${below()} $last", below() < held && with(compose.density) { (below() - last).toDp() } < 16.dp)
    }

    @Test
    fun `새로 한 일이 보이고 넘친 일은 밀어 올려 본다`() {
        live = LiveAnswer(0, job = "청소기 비교", open = true)
        show()
        fun seen(text: String) = compose.onNode(hasText(text)).fetchSemanticsNode().run { boundsInRoot.height >= size.height - 1 }
        assertTrue(seen("아직 끝낸 일이 없습니다."))
        for (step in 1..9) { live = live?.start("한 일 $step"); frames(20) }
        assertTrue(seen("한 일 8") && !seen("한 일 1"))
        compose.onNode(hasScrollAction()).fetchSemanticsNode().config[SemanticsActions.ScrollBy].action!!(0f, 1_000f); frames(60)
        assertTrue(seen("한 일 1") && !seen("한 일 8"))
        live = live?.start("한 일 10"); frames(20)
        assertFalse("읽는 동안 맨 아래로 끌려가지 않는다", seen("한 일 9"))
    }

    @Test
    fun `점은 물결처럼 이어서 움직인다`() {
        val path = (0..1_000).map { dotLift(it / 1_000f, 1) }
        assertTrue(path.all { it in 0f..1f })
        assertTrue(path.zipWithNext { a, b -> abs(b - a) }.max() < 0.01f)
        assertEquals(path.first(), path.last(), 0.001f)
    }
}
