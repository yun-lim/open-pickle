package com.openpickle.app.ui

import android.graphics.Rect as AndroidRect
import android.view.ActionMode
import android.view.Menu
import android.view.MenuItem
import android.view.View
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.platform.LocalTextToolbar
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.TextToolbar
import androidx.compose.ui.platform.TextToolbarStatus
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.RuntimeApiClient.TaskDto
import com.openpickle.app.ui.theme.LocalOpenPickleColors

private const val REPLY = "답장"

/** 다른 글이 가리키는 글 하나. [line] 은 그 글의 첫 줄이다. */
internal data class Quote(val id: String, val line: String)

/** 고른 글은 카메라를 쓰는 동안 앱이 꺼져도 남는다. */
internal val QuoteSaver = listSaver<Quote?, String>(
    save = { quote -> quote?.let { listOf(it.id, it.line) }.orEmpty() },
    restore = { saved -> if (saved.size == 2) Quote(saved[0], saved[1]) else null },
)

internal fun quoteOf(bubble: ChatBubble): Quote {
    val text = if (bubble.fromUser) bubble.text else replyPlainText(bubble.text)
    val line = text.lineSequence().map(String::trim).firstOrNull(String::isNotEmpty)
    return Quote(bubble.id, line ?: bubble.attachments.joinToString { it.name })
}

/** 서버에 저장된 글에만 답장할 수 있다. */
internal fun canReply(bubble: ChatBubble): Boolean =
    bubble.createdAt != null && !bubble.isError && bubble.deliveryIssue == null &&
        (bubble.text.isNotBlank() || bubble.attachments.isNotEmpty())

/** 답이 오지 않았는데 끝난 일인지. 하던 답에 합쳐진 말일 수 있다. 합쳐졌다고 이미 들었으면 아니다. */
internal fun endedWithoutAnswer(bubbles: List<ChatBubble>, task: TaskDto): Boolean = task.status == "completed" &&
    bubbles.none { it.taskId == task.id && (it.answeredBy != null || !it.fromUser && it.createdAt != null) }

/**
 * 글 위에 한 줄로 보일 인용. 열쇠는 인용을 다는 글의 id 다.
 * - 답장한 글에는 고른 글을 단다.
 * - 답과 그 질문 사이에 다른 말이나 답이 끼면 답에 질문을 단다. 오류와 멈춤도 그 질문의 답으로 본다. 맡긴 일의 진행은 답이 아니다.
 * - 나중 말까지 합쳐 답했으면 달지 않는다. 합쳐질지 아직 모르는, 첫 글자를 기다리는 말풍선에도 달지 않는다.
 * - 가리키는 글이 지워졌거나 아직 불러오지 않았으면 달지 않는다.
 */
internal fun quotes(bubbles: List<ChatBubble>): Map<String, Quote> = buildMap {
    val byId = bubbles.associateBy { it.id }
    val merged = bubbles.mapNotNullTo(HashSet()) { it.answeredBy }
    val questions = HashMap<String, Int>()
    bubbles.forEachIndexed { index, bubble ->
        val task = bubble.taskId
        if (bubble.fromUser) {
            bubble.replyTo?.let(byId::get)?.let { put(bubble.id, quoteOf(it)) }
            if (task != null) questions[task] = index
        } else if (task != null && !bubble.preparing && task !in merged) {
            val question = questions[task] ?: return@forEachIndexed
            val apart = bubbles.subList(question + 1, index)
                .any { it.taskId != task && it.live?.job == null && !(it.isError && it.taskId == null) }
            if (apart) put(bubble.id, quoteOf(bubbles[question]))
        }
    }
}

/** 글 위의 인용 한 줄. 누르면 그 글로 간다. */
@Composable
internal fun QuoteLine(quote: Quote, onOpen: (String) -> Unit, modifier: Modifier = Modifier) {
    QuoteText(
        quote, "인용: ${quote.line}",
        modifier
            .clickable(role = Role.Button, onClickLabel = "그 글로 이동") { onOpen(quote.id) }
            .padding(vertical = 6.dp),
    )
}

/** 입력 칸 위에, 지금 어느 글에 답장하는지 보인다. */
@Composable
internal fun ReplyingLine(quote: Quote, onCancel: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().padding(start = 22.dp, end = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        QuoteText(quote, "답장할 글: ${quote.line}", Modifier.weight(1f))
        IconAction(R.drawable.ic_close, "답장 취소", onCancel)
    }
}

@Composable
private fun QuoteText(quote: Quote, spoken: String, modifier: Modifier) {
    val extras = LocalOpenPickleColors.current
    Row(modifier.height(IntrinsicSize.Min)) {
        Box(Modifier.width(2.dp).fillMaxHeight().background(extras.minor))
        Text(
            quote.line,
            modifier = Modifier.padding(start = 8.dp).semantics { contentDescription = spoken },
            style = MaterialTheme.typography.bodySmall,
            color = extras.inkTertiary,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

/** [content] 의 글을 꾹 누르면 뜨는 복사 메뉴에 답장을 더한다. [onReply] 가 없으면 원래 메뉴다. */
@Composable
internal fun ReplyMenu(onReply: (() -> Unit)?, content: @Composable () -> Unit) {
    val view = LocalView.current
    val reply by rememberUpdatedState(onReply)
    val toolbar = remember(view) { ReplyToolbar(view) { reply?.invoke() } }
    val usual = LocalTextToolbar.current
    CompositionLocalProvider(LocalTextToolbar provides if (onReply == null) usual else toolbar, content = content)
}

/** 그릴 때마다 새로 만들어 넘기는 답장 동작을 하나로 붙든다. 그대로 넘기면 바뀐 것이 없는 답의 글과 표도 함께 다시 그린다. */
@Composable
internal fun steadyReply(onReply: (() -> Unit)?): (() -> Unit)? {
    val latest by rememberUpdatedState(onReply)
    return remember<(() -> Unit)?>(onReply == null) { if (onReply == null) null else ({ latest?.invoke() }) }
}

/** 화면 읽기 프로그램은 꾹 눌러 글을 고르기 어려우므로 동작으로도 알린다. */
internal fun Modifier.replyAction(onReply: (() -> Unit)?): Modifier =
    if (onReply == null) this else semantics(mergeDescendants = true) {
        customActions = listOf(CustomAccessibilityAction(REPLY) { onReply(); true })
    }

private class ReplyToolbar(private val view: View, private val onReply: () -> Unit) : TextToolbar {
    private var menu: ActionMode? = null
    private var area = Rect.Zero
    private var copy: (() -> Unit)? = null
    private var selectAll: (() -> Unit)? = null

    override val status get() = if (menu == null) TextToolbarStatus.Hidden else TextToolbarStatus.Shown

    override fun showMenu(
        rect: Rect,
        onCopyRequested: (() -> Unit)?,
        onPasteRequested: (() -> Unit)?,
        onCutRequested: (() -> Unit)?,
        onSelectAllRequested: (() -> Unit)?,
    ) {
        area = rect
        copy = onCopyRequested
        selectAll = onSelectAllRequested
        menu?.invalidate() ?: run { menu = view.startActionMode(Actions(), ActionMode.TYPE_FLOATING) }
    }

    override fun hide() {
        menu?.finish()
        menu = null
    }

    private inner class Actions : ActionMode.Callback2() {
        override fun onCreateActionMode(mode: ActionMode, items: Menu): Boolean = fill(items)

        override fun onPrepareActionMode(mode: ActionMode, items: Menu): Boolean = fill(items)

        private fun fill(items: Menu): Boolean {
            items.clear()
            fun add(id: Int, title: CharSequence, action: () -> Unit) {
                val item = items.add(Menu.NONE, id, Menu.NONE, title)
                item.setShowAsAction(MenuItem.SHOW_AS_ACTION_IF_ROOM)
                item.setOnMenuItemClickListener {
                    action()
                    hide()
                    true
                }
            }
            copy?.let { add(android.R.id.copy, view.context.getText(android.R.string.copy), it) }
            add(android.R.id.button1, REPLY, onReply)
            selectAll?.let { add(android.R.id.selectAll, view.context.getText(android.R.string.selectAll), it) }
            return true
        }

        override fun onActionItemClicked(mode: ActionMode, item: MenuItem) = false

        override fun onDestroyActionMode(mode: ActionMode) {
            menu = null
        }

        override fun onGetContentRect(mode: ActionMode, view: View, outRect: AndroidRect) =
            outRect.set(area.left.toInt(), area.top.toInt(), area.right.toInt(), area.bottom.toInt())
    }
}
