package com.openpickle.app.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.openpickle.app.R
import com.openpickle.app.data.JobListState
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.JobDto
import com.openpickle.app.data.momentText
import com.openpickle.app.data.readJobs
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.tabular
import java.io.IOException
import java.time.ZonedDateTime
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * 맡긴 일 시트. 하고 있는 일은 채팅과 같은 진행 줄로 보이고 거기서 멈춘다. 끝난 일을 누르면 채팅의 그 결과로 간다
 * ([onOpenResult] 에 결과의 글 id 를 준다).
 */
@Composable
internal fun JobSheet(api: RuntimeApiClient, onOpenResult: (String) -> Unit, onBack: () -> Unit, onDismiss: () -> Unit) {
    var generation by remember(api) { mutableIntStateOf(0) }
    var state by remember(api) { mutableStateOf<JobListState?>(null) }
    var link by remember { mutableStateOf(LiveLink.Online) }
    var opened by remember { mutableStateOf(emptySet<String>()) }
    var stopping by remember { mutableStateOf(emptySet<String>()) }
    var notice by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val (ended, unfinished) = (state as? JobListState.Available)?.items.orEmpty().partition { it.ended }
    val doing = unfinished.sortedBy { it.createdAt }

    LaunchedEffect(api, generation) { state = api.readJobs() }

    /** 보던 목록을 둔 채 다시 읽는다. 읽지 못하면 그대로 두고, 진행이 멈춰 보이지 않게 연결 중이라고 알린다. */
    suspend fun reread() {
        val listed = api.readJobs()
        link = if (listed is JobListState.Available) LiveLink.Online else LiveLink.Connecting
        if (listed is JobListState.Available) state = listed
    }

    val working = doing.isNotEmpty()
    val lifecycle = LocalLifecycleOwner.current
    LaunchedEffect(api, working, lifecycle) {
        // 앱을 나가 있는 동안에는 읽지 않는다.
        if (working) lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                delay(5_000)
                reread()
            }
        }
    }

    fun stop(job: JobDto) {
        stopping += job.id
        notice = null
        scope.launch {
            try {
                api.cancelTask(job.id)
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                notice = "멈추지 못했습니다. 다시 눌러 주세요."
                stopping -= job.id
            }
            reread()
        }
    }

    OpenPickleSheet(
        onDismiss = onDismiss,
        onBack = onBack,
        actions = { close -> PrimaryButton("닫기", close, Modifier.weight(1f)) },
    ) {
        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
            SheetTitle("맡긴 일", Modifier.weight(1f))
            if (state is JobListState.Available || state == JobListState.Unavailable) {
                IconAction(R.drawable.ic_refresh, "새로고침", {
                    state = null
                    notice = null
                    generation++
                }, Modifier.offset(x = 14.dp))
            }
        }
        Text(
            "뒤에서 하는 일과 그 결과 · 끝난 일을 누르면 결과로 갑니다",
            modifier = Modifier.padding(bottom = 10.dp),
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
        notice?.let { SheetNotice(it, isError = true, Modifier.padding(bottom = 10.dp)) }
        HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
        when (state) {
            null -> SheetSkeleton("맡긴 일을 확인하는 중…")
            JobListState.Unsupported -> SheetMessage("이 서버에는 맡긴 일 목록이 없습니다. 서버를 업데이트해 주세요.")
            JobListState.SignInRequired -> SheetMessage("목록을 읽을 수 없습니다. 서버 주소와 토큰을 확인하세요.")
            JobListState.Unavailable -> SheetMessage("맡긴 일을 확인하지 못했습니다. 새로고침해 보세요.")
            is JobListState.Available -> {
                if (doing.isEmpty() && ended.isEmpty()) SheetMessage("맡긴 일이 없습니다.", R.drawable.ic_job)
                if (doing.isNotEmpty()) {
                    GroupTitle("지금 하는 일")
                    doing.forEach { job ->
                        AssistantBubble(
                            live = job.live(open = job.id in opened, stopping = job.id in stopping),
                            written = false,
                            link = link,
                            still = false,
                            clock = System::currentTimeMillis,
                            onToggleSteps = { opened = if (job.id in opened) opened - job.id else opened + job.id },
                            modifier = Modifier.padding(bottom = 8.dp),
                            onStop = { stop(job) },
                        ) {}
                    }
                }
                if (ended.isNotEmpty()) {
                    GroupTitle("끝난 일")
                    val now = ZonedDateTime.now()
                    ended.forEachIndexed { index, job ->
                        if (index > 0) HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
                        EndedJobRow(job, now, job.messageId?.let { id -> { onOpenResult(id) } })
                    }
                }
            }
        }
    }
}

private fun JobDto.live(open: Boolean, stopping: Boolean) = LiveAnswer(
    since = serverTime(createdAt)?.toEpochMilli() ?: System.currentTimeMillis(),
    phase = when (status) {
        "queued" -> LivePhase.Queued
        "waiting_approval" -> LivePhase.Approval
        else -> LivePhase.Working
    },
    open = open,
    job = title,
    stopping = stopping,
).catchUp(steps)

private fun JobDto.outcome(): String = when {
    asks -> "물어보고 멈춤"
    undone -> "못 한 일 있음"
    status == "completed" -> "마침"
    status == "failed" -> "끝내지 못함"
    else -> "멈춤"
}

@Composable
private fun GroupTitle(text: String) {
    Text(
        text,
        Modifier.padding(top = 14.dp, bottom = 6.dp).semantics { heading() },
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

/** 끝난 일 하나. 결과의 글이 없으면([onOpen] 이 null) 누를 수 없다. */
@Composable
private fun EndedJobRow(job: JobDto, now: ZonedDateTime, onOpen: (() -> Unit)?) {
    val scheme = MaterialTheme.colorScheme
    val press = if (onOpen == null) Modifier else {
        Modifier.clickable(onClickLabel = "결과 보기", role = Role.Button, onClick = onOpen)
    }
    Row(
        Modifier.fillMaxWidth().then(press).padding(vertical = 12.dp),
        Arrangement.spacedBy(10.dp), Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f), Arrangement.spacedBy(3.dp)) {
            Text(job.title, style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
            job.line?.let {
                Text(
                    replyPlainText(it), style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
            val outcome = buildAnnotatedString {
                val color = if (job.status == "failed" || job.undone) scheme.error else scheme.onSurfaceVariant
                withStyle(SpanStyle(color)) { append(job.outcome()) }
                momentText(job.updatedAt, now)?.let { append(" · $it") }
            }
            Text(outcome, style = MaterialTheme.typography.bodySmall.tabular(), color = LocalOpenPickleColors.current.inkTertiary)
        }
        if (onOpen != null) {
            Icon(painterResource(R.drawable.ic_chevron_right), null, Modifier.size(16.dp), tint = LocalOpenPickleColors.current.minor)
        }
    }
}
