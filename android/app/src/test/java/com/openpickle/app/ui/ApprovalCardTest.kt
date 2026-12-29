package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performSemanticsAction
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.data.RuntimeJson
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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

/** 승인 카드에 보이는 것과 TalkBack 이 읽는 것을 본다. 접히는 자리를 재려면 글꼴이 있어야 해서 NATIVE 로 그린다. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class ApprovalCardTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()

    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private val pressed = mutableListOf<String>()
    private val viewed = mutableListOf<String>()

    private fun show(card: String?, isNew: Boolean = false) {
        val approval = """{"id":"a","task_id":"t","tool_name":"gmail_send","summary":"메일 보내기 · 주간 보고","risk":"high",
            "arguments":{"subject":"주간 보고"},"status":"pending","expires_at":"2026-12-28T10:45:00Z","card":$card}"""
        compose.setContent {
            OpenPickleTheme {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    ApprovalCard(
                        RuntimeJson.decodeFromString<ApprovalDto>(approval), ApprovalAvailability.Actionable,
                        Instant.parse("2026-12-28T10:40:19Z"), isNew, { pressed += "승인" }, { pressed += "거절" },
                        onView = { viewed += it.id },
                    )
                }
            }
        }
    }

    private fun card(lines: String) = """{"title":"메일 보내기","effects":["메일이 나감","되돌릴 수 없음"],
        "lines":[$lines],"details":[{"label":"원래 메일 ID","text":"m1","long":false}]}"""

    private fun line(label: String, text: String, long: Boolean) =
        """{"label":"$label","text":"${text.replace("\n", "\\n")}","long":$long}"""

    /** TalkBack 이 하나씩 짚는 것들. */
    private fun read(): List<String> {
        fun walk(node: SemanticsNode): List<String> {
            val said = node.config.getOrNull(SemanticsProperties.ContentDescription).orEmpty() +
                node.config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text }
            val own = if (said.isEmpty()) emptyList() else listOf(said.joinToString(" | "))
            return own + node.children.flatMap(::walk)
        }
        return walk(compose.onRoot().fetchSemanticsNode())
    }

    @Test
    fun `사람이 읽는 줄을 보이고 도구 이름과 위험도는 자세히에 접는다`() {
        show(card(line("받는 사람", "김대리 <kim@example.com>", false) + "," + line("제목", "주간 보고", false)))
        val top = listOf("승인 필요", "메일 보내기", "메일이 나감, 되돌릴 수 없음", "받는 사람 | 김대리 <kim@example.com>", "제목 | 주간 보고")
        val bottom = listOf("04:41 남음", "${Instant.parse("2026-12-28T10:45:00Z").atZone(java.time.ZoneId.systemDefault()).toLocalTime()} 만료", "거절", "승인")
        assertEquals(top + "자세히" + bottom, read())
        compose.onNodeWithText("자세히").performClick()
        val details = listOf("자세히", "도구 | gmail_send", "위험도 | HIGH", "원래 메일 ID | m1")
        assertEquals(top + details + bottom, read())
    }

    @Test
    fun `긴 본문은 앞부분만 보이고 가려진 글자와 링크와 주소의 수를 알린다`() {
        val end = "https://pay.example/transfer 에서 송금하고 boss@example.com 에 알려 주세요."
        val body = (1..20).joinToString("\n") { "${it}번째 줄입니다." } + "\n" + end
        show(card(line("내용", body, true)))
        val folded = read().single { it.startsWith("내용") }
        assertTrue(folded, "1번째 줄" in folded && "20번째 줄" !in folded && "송금" !in folded)
        val hidden = body.substringAfter(folded.removePrefix("내용 | ").trim()).trim()
        assertTrue(hidden, hidden.endsWith(end))
        compose.onNodeWithText("나머지 ${hidden.length}자 보기").performScrollTo()
        compose.onNodeWithText("가려진 링크 1개 · 메일 주소 1개", useUnmergedTree = true).performScrollTo().performClick()
        assertTrue(body in read().single { it.startsWith("내용") })
        compose.onNodeWithText("접기").performScrollTo().performClick()
        assertEquals(folded, read().single { it.startsWith("내용") })
    }

    @Test
    fun `다 보이는 본문에는 펼치는 버튼이 없고, 접지 않는 줄은 길어도 다 보인다`() {
        val people = (1..30).joinToString("\n") { "person$it@example.com" }
        show(card(line("받는 사람", people, false) + "," + line("내용", "10시에 봬요", true)))
        assertTrue("받는 사람 | $people" in read() && "내용 | 10시에 봬요" in read())
        compose.onAllNodes(hasText("나머지", substring = true)).assertCountEquals(0)
    }

    @Test
    fun `밖으로 나갈 사진은 줄 아래에 작게 보이고 누르면 크게 본다`() {
        fun file(id: String, name: String, kind: String) =
            """{"id":"$id","name":"$name","mime":"x/y","size":10,"kind":"$kind","created_at":"2026-12-28T10:00:00Z"}"""
        val files = listOf(file("f1", "앞.jpg", "image"), file("f2", "영수증.pdf", "pdf"), file("f3", "뒤.jpg", "image")).joinToString()
        show(card(line("사이트", "shop.example", false)).dropLast(1) + ""","files":[$files]}""")
        val said = read()
        val at = said.indexOf("사이트 | shop.example")
        assertEquals(listOf("사진 앞.jpg", "사진 뒤.jpg", "자세히"), said.subList(at + 1, at + 4))
        compose.onNodeWithContentDescription("사진 뒤.jpg").performScrollTo().performClick()
        assertEquals(listOf("f3"), viewed)
    }

    /** 새 카드가 뜨고 [millis] 가 지났다. */
    private fun showNew(millis: Long) {
        compose.mainClock.autoAdvance = false
        show("null", isNew = true)
        compose.mainClock.advanceTimeBy(millis)
    }

    @Test
    fun `새 카드는 뜬 직후 손가락으로 누르면 아무 일도 없다`() {
        showNew(500)
        listOf("거절", "승인").forEach { compose.onNodeWithText(it).performClick() }
        // 막는 동안 누른 것이 풀린 뒤에 눌리지도 않는다.
        compose.mainClock.advanceTimeBy(1_000)
        assertEquals(emptyList<String>(), pressed)
    }

    @Test
    fun `새 카드도 잠깐 뒤에는 눌린다`() {
        showNew(750)
        listOf("거절", "승인").forEach { compose.onNodeWithText(it).performClick() }
        compose.mainClock.advanceTimeBy(100)
        assertEquals(listOf("거절", "승인"), pressed)
    }

    @Test
    fun `새 카드도 TalkBack 으로는 바로 눌린다`() {
        showNew(100)
        listOf("거절", "승인").forEach { compose.onNodeWithText(it).performSemanticsAction(SemanticsActions.OnClick) }
        assertEquals(listOf("거절", "승인"), pressed)
    }

    @Test
    fun `서버가 줄을 주지 않으면 도구와 인자를 그대로 보인다`() {
        show("null")
        val said = read()
        assertEquals(listOf("승인 필요, 위험도 HIGH", "메일 보내기 · 주간 보고", "도구 | gmail_send", "subject | 주간 보고"), said.take(4))
        assertFalse("자세히" in said)
        compose.onAllNodesWithText("자세히").assertCountEquals(0)
    }
}
