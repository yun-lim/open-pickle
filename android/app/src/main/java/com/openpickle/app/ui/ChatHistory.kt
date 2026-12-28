package com.openpickle.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeHttpException
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.time.Instant

/** 지난 대화를 읽지 못한 까닭. [status] 는 연결 상태 줄, [explanation] 은 빈 화면에 보인다. */
internal enum class HistoryProblem(val status: String, val explanation: String) {
    OldServer("서버 업데이트 필요", "지금 서버에서는 채팅을 열 수 없습니다. 서버를 업데이트한 뒤 다시 연결해 주세요."),
    Failed("대화를 불러오지 못했습니다", "지난 대화를 불러오지 못했습니다. 다시 연결해 주세요."),
}

/** 채팅을 열기도 전에 404 면 하나뿐인 채팅이 없던 서버다. 대화 삭제 API 만 있는 서버는 같은 주소에 405 로 답한다. */
internal fun historyProblem(error: Exception, chatOpened: Boolean): HistoryProblem =
    if (!chatOpened && error is RuntimeHttpException && error.status in setOf(404, 405)) {
        HistoryProblem.OldServer
    } else {
        HistoryProblem.Failed
    }

/** 최근 글. 대화를 모두 지우면 채팅([id])도 없어지므로, 그때는 다시 열어 새 채팅을 읽는다. */
internal suspend fun RuntimeApiClient.latestMessages(id: String, limit: Int): RuntimeApiClient.ChatMessageList = try {
    listMessages(id, limit)
} catch (error: RuntimeHttpException) {
    if (error.status != 404) throw error
    listMessages(mainConversation().id, limit)
}

/**
 * 글도 승인 카드도 없을 때 가운데에 보일 글. 앞의 글이 더 있으면(최근 기록이 모두 툴 기록일 때) null 이고,
 * 그때는 목록을 그려 앞의 글을 이어 읽는다.
 */
internal fun emptyChatText(loaded: Boolean, reading: Boolean, problem: HistoryProblem?, hasOlder: Boolean): String? = when {
    hasOlder -> null
    loaded -> "메시지를 입력해 대화를 시작하세요."
    problem != null -> problem.explanation
    reading -> "지난 대화를 불러오는 중…"
    else -> ""
}

/** 어디까지 빠짐없이 읽었는지. */
internal class ReadMark {
    /** 이때까지는 빠짐없이 읽었다. 아직 읽은 적이 없으면 null 이다. */
    var until: Instant? = null
        private set
    var caughtUp = false
        private set

    /** 이제부터 놓치는 글이 있을 수 있다. 이 뒤에 보낸 글은 읽은 것으로 세지 않는다. */
    fun lose(bubbles: List<ChatBubble>) {
        if (caughtUp) until = bubbles.mapNotNull { it.createdAt }.maxOrNull()
        caughtUp = false
    }

    /** 최근 글까지 읽었다. 읽는 사이 연결이 끊겼으면([online] 이 false) 지금 있는 글까지만 읽은 것이다. */
    fun catchUp(bubbles: List<ChatBubble>, online: Boolean) {
        caughtUp = true
        if (!online) lose(bubbles)
    }
}

/** 목록을 읽는 사이 이벤트가 와서 [version] 이 바뀌었으면, 늦은 목록으로 덮지 않도록 다시 읽는다. */
internal suspend fun <T> readSettled(version: () -> Int, read: suspend () -> T): T {
    while (true) {
        val before = version()
        val listed = read()
        if (version() == before) return listed
    }
}

/** 날짜가 바뀌는 곳에 두는 줄. */
@Composable
internal fun DayRow(label: String) {
    Text(
        label,
        modifier = Modifier.fillMaxWidth().padding(top = 18.dp),
        style = MaterialTheme.typography.labelMedium,
        color = LocalOpenPickleColors.current.inkTertiary,
        textAlign = TextAlign.Center,
    )
}

/** 앞의 글이 더 있을 때 목록 맨 위에 두는 줄. */
@Composable
internal fun OlderMessagesRow(failed: Boolean, onRetry: () -> Unit) {
    Column(
        modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Text(
            if (failed) "앞의 대화를 불러오지 못했습니다." else "앞의 대화를 불러오는 중…",
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
        if (failed) PlainTextButton("다시 불러오기", onRetry)
    }
}
