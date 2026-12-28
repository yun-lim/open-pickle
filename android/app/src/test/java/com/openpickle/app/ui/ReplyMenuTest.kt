package com.openpickle.app.ui

import android.content.ComponentName
import android.content.Context
import android.view.ActionMode
import android.view.Menu
import android.view.View
import android.widget.PopupMenu
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.platform.LocalTextToolbar
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.TextToolbar
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.click
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.time.Instant
import org.junit.Assert.assertEquals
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

/** 말풍선을 꾹 눌렀을 때 뜨는 메뉴와 인용 줄. 실제로 꾹 누르는 것은 Robolectric 의 돋보기가 멈춰 여기서 보지 못한다. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
class ReplyMenuTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    /** 뜬 메뉴를 화면에 그리지 않고 받아 둔다. */
    private class MenuView(context: Context) : View(context) {
        var menu: Menu? = null

        override fun startActionMode(callback: ActionMode.Callback, type: Int): ActionMode {
            val shown = PopupMenu(context, this).menu
            return object : ActionMode() {
                init {
                    callback.onCreateActionMode(this, shown)
                    this@MenuView.menu = shown
                }
                override fun finish() {
                    this@MenuView.menu = null
                    callback.onDestroyActionMode(this)
                }
                override fun invalidate() { callback.onPrepareActionMode(this, shown) }
                override fun getMenu() = shown
                override fun setTitle(title: CharSequence?) = Unit
                override fun setTitle(resId: Int) = Unit
                override fun setSubtitle(subtitle: CharSequence?) = Unit
                override fun setSubtitle(resId: Int) = Unit
                override fun setCustomView(view: View?) = Unit
                override fun getTitle(): CharSequence = ""
                override fun getSubtitle(): CharSequence = ""
                override fun getCustomView(): View? = null
                override fun getMenuInflater() = PopupMenu(context, this@MenuView).menuInflater
            }
        }

        fun titles() = menu?.let { shown -> (0 until shown.size()).map { shown.getItem(it).title.toString() } }
        fun choose(title: String) = menu!!.let { shown ->
            shown.performIdentifierAction((0 until shown.size()).map(shown::getItem).first { it.title == title }.itemId, 0)
        }
    }

    private lateinit var view: MenuView
    private lateinit var toolbar: TextToolbar
    private val done = mutableListOf<String>()

    /** 글을 골랐을 때 Compose 가 하는 대로 메뉴를 띄운다. */
    private fun select(onReply: (() -> Unit)?) {
        view = MenuView(compose.activity)
        compose.setContent {
            CompositionLocalProvider(LocalView provides view) {
                ReplyMenu(onReply) { toolbar = LocalTextToolbar.current }
            }
        }
        compose.runOnIdle {
            toolbar.showMenu(Rect.Zero, onCopyRequested = { done += "복사" }, onSelectAllRequested = { done += "모두 선택" })
        }
    }

    @Test
    fun `복사와 답장이 함께 있고 고르면 닫힌다`() {
        select { done += "답장" }
        for (title in listOf("복사", "답장", "모두 선택")) compose.runOnIdle {
            if (view.titles() == null) toolbar.showMenu(Rect.Zero, { done += "복사" }, null, null, { done += "모두 선택" })
            assertEquals(listOf("복사", "답장", "모두 선택"), view.titles())
            view.choose(title)
            assertEquals(title, done.last())
            assertEquals(null, view.titles())
        }
        assertEquals(3, done.size)
    }

    @Test
    fun `모두 고른 뒤에는 모두 선택이 빠진다`() {
        select {}
        compose.runOnIdle {
            toolbar.showMenu(Rect.Zero, onCopyRequested = {})
            assertEquals(listOf("복사", "답장"), view.titles())
            toolbar.hide()
            assertEquals(null, view.titles())
        }
    }

    @Test
    fun `답장할 수 없는 글에는 원래 메뉴가 뜬다`() {
        select(null)
        compose.runOnIdle { assertEquals(null, view.titles()) }
    }

    /** 화면 읽기 프로그램이 읽는 말. 설명이 있으면 글 대신 읽고, 묶인 것은 안에 있는 것까지 읽는다. */
    private fun SemanticsNode.spoken(): List<String> =
        ((config.getOrNull(SemanticsProperties.ContentDescription) ?: config.getOrNull(SemanticsProperties.Text)?.map { it.text }).orEmpty() +
            children.flatMap { it.spoken() }).filter { it.isNotEmpty() }

    @Test
    fun `답은 보이는 순서로 읽히고 어느 조각에서나 답장한다`() {
        val answer = "두 건입니다.\n> 홍**님\n\n| 받는 분 | 도착 | 비고 |\n|---|---|---|\n| 김** | 12월 29일 | |\n\n끝입니다."
        compose.setContent {
            OpenPickleTheme { BubbleRow(ChatBubble("a", false, answer), onReply = { done += "답장" }) }
        }
        val read = compose.onAllNodes(SemanticsMatcher.keyIsDefined(SemanticsActions.CustomActions)).fetchSemanticsNodes()
        assertEquals(
            listOf("두 건입니다.", "홍**님", "받는 분, 도착, 비고", "받는 분 김**, 도착 12월 29일", "끝입니다."),
            read.map { node ->
                compose.onNode(SemanticsMatcher("${node.id}") { it.id == node.id }, useUnmergedTree = true).fetchSemanticsNode().spoken().joinToString()
            },
        )
        compose.runOnIdle { read.forEach { it.config[SemanticsActions.CustomActions].single().action() } }
        assertEquals(read.map { "답장" }, done)
    }

    @Test
    fun `답장 동작이 바뀌면 바뀐 것을 부른다`() {
        var turn by mutableIntStateOf(1)
        compose.setContent {
            val now = turn
            OpenPickleTheme { BubbleRow(ChatBubble("a", false, "답"), onReply = { done += "답장 $now" }) }
        }
        compose.runOnIdle { turn = 2 }
        val actions = compose.onNode(SemanticsMatcher.keyIsDefined(SemanticsActions.CustomActions)).fetchSemanticsNode().config
        compose.runOnIdle { actions[SemanticsActions.CustomActions].single().action() }
        assertEquals(listOf("답장 2"), done)
    }

    @Test
    fun `인용 줄을 누르면 그 글로 간다`() {
        compose.setContent {
            OpenPickleTheme {
                BubbleRow(
                    ChatBubble("a1", false, "비가 옵니다", createdAt = Instant.parse("2026-12-27T01:00:00Z")),
                    quote = Quote("q1", "우산 챙길까"),
                    onOpenQuote = { done += it },
                )
            }
        }
        compose.onNodeWithContentDescription("인용: 우산 챙길까").performClick()
        assertEquals(listOf("q1"), done)
    }

    @Test
    fun `사진을 누르면 크게 보고 꾹 누르면 답장한다`() {
        val photos = listOf("비서.png" to false, "나.png" to true)
        compose.setContent {
            OpenPickleTheme {
                Column {
                    for ((name, mine) in photos) BubbleRow(
                        ChatBubble(
                            name, mine, "", createdAt = Instant.parse("2026-12-27T01:00:00Z"),
                            attachments = listOf(FileDto(name, name, "image/png", kind = "image", width = 1_536, height = 512)),
                        ),
                        onView = { done += "보기 ${it.name}" },
                        onReply = { done += "답장 $name" },
                    )
                }
            }
        }
        for ((name) in photos) {
            compose.onNodeWithContentDescription("사진 $name").performTouchInput { click() }
            compose.onNodeWithContentDescription("사진 $name").performTouchInput { longClick() }
        }
        assertEquals(listOf("보기 비서.png", "답장 비서.png", "보기 나.png", "답장 나.png"), done)
    }
}
