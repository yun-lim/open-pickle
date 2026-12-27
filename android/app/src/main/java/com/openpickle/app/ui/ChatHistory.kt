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
import com.openpickle.app.data.RuntimeHttpException
import com.openpickle.app.ui.theme.LocalOpenPickleColors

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
