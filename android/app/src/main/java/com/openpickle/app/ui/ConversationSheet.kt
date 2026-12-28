package com.openpickle.app.ui

import android.content.ActivityNotFoundException
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.ChatDelete
import com.openpickle.app.data.ChatRecords
import com.openpickle.app.data.RecordFormat
import com.openpickle.app.data.RuntimeHttpException
import com.openpickle.app.data.fileIntent
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.io.File
import java.io.IOException
import kotlinx.coroutines.launch

private enum class ConversationWork { Saving, Sending, Deleting }

private data class ConversationNotice(val text: String, val isError: Boolean)

/** 대화 시트. 채팅의 기록을 파일로 내보내고, 모두 지운다. */
@Composable
internal fun ConversationSheet(records: ChatRecords, onDeleted: () -> Unit, onBack: () -> Unit, onDismiss: () -> Unit) {
    var work by remember { mutableStateOf<ConversationWork?>(null) }
    var confirming by remember { mutableStateOf(false) }
    var notice by remember { mutableStateOf<ConversationNotice?>(null) }
    // 저장할 곳을 고르는 동안 화면을 돌려도 받은 파일을 잃지 않는다.
    var exported by rememberSaveable { mutableStateOf("") }
    var format by rememberSaveable { mutableStateOf(RecordFormat.Text) }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current

    val chooseTarget = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument(format.mime)) { target ->
        if (target == null) {
            File(exported).delete()
        } else {
            work = ConversationWork.Saving
            scope.launch {
                val saved = try {
                    records.save(File(exported), target)
                } finally {
                    work = null
                }
                notice = if (saved) {
                    ConversationNotice("파일로 저장했습니다.", isError = false)
                } else {
                    ConversationNotice("저장하지 못했습니다. 다른 곳을 골라 다시 저장해 주세요.", isError = true)
                }
            }
        }
    }

    fun export(kind: ConversationWork, use: (File) -> Unit) {
        if (work != null) return
        work = kind
        notice = null
        scope.launch {
            try {
                use(records.export(format))
            } catch (_: ActivityNotFoundException) {
                notice = ConversationNotice("이 기기에서 열 수 있는 앱이 없습니다.", isError = true)
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                val signIn = error is RuntimeHttpException && error.status == 401
                notice = ConversationNotice(
                    if (signIn) SIGN_IN else "대화를 받지 못했습니다. 연결을 확인하고 다시 시도해 주세요.", isError = true,
                )
            } finally {
                work = null
            }
        }
    }

    fun delete() {
        if (work != null) return
        work = ConversationWork.Deleting
        notice = null
        scope.launch {
            val result = try {
                records.delete()
            } finally {
                work = null
            }
            confirming = false
            if (result == ChatDelete.Deleted) onDeleted()
            notice = ConversationNotice(deleteText(result), isError = result != ChatDelete.Deleted)
        }
    }

    val deleting = work == ConversationWork.Deleting
    OpenPickleSheet(
        onDismiss = onDismiss,
        onBack = onBack,
        dismissible = !deleting,
        confirm = if (!confirming) null else SheetConfirm(
            question = "대화를 모두 지울까요? 되돌릴 수 없습니다.",
            action = if (deleting) "지우는 중…" else "모두 지우기",
            enabled = !deleting,
            onConfirm = ::delete,
            onCancel = { confirming = false },
            details = listOf(
                "지워지는 것" to "모든 글, 주고받은 사진과 파일",
                "남는 것" to "기억, 스케줄, 볼트, Google 연결, 규칙",
                "서버 백업" to "며칠 더 남을 수 있습니다",
            ),
        ),
        actions = { close -> SecondaryButton("닫기", close, Modifier.weight(1f)) },
    ) {
        SheetTitle("대화")
        Note("지금까지의 대화를 파일 하나로 내보냅니다. 사진과 파일은 이름만 들어갑니다.")
        Row(Modifier.selectableGroup().padding(top = 2.dp), horizontalArrangement = Arrangement.spacedBy(5.dp)) {
            FORMATS.forEach { (kind, label) ->
                val selected = format == kind
                Choice(label, selected, work == null, Modifier.selectable(selected, work == null, Role.RadioButton) { format = kind })
            }
        }
        Note(
            when (format) {
                RecordFormat.Text -> "날짜와 시각, 말한 사람을 적은 글입니다. 폰이나 컴퓨터에서 바로 열어 읽을 수 있습니다."
                RecordFormat.Json -> "서버에 저장된 그대로입니다. 다른 프로그램에 넣을 때 씁니다."
            },
        )
        val receiving = "받는 중…"
        SheetLinkRow(
            R.drawable.ic_download, "파일로 저장",
            onClick = {
                export(ConversationWork.Saving) {
                    exported = it.path
                    chooseTarget.launch(it.name)
                }
            },
            status = receiving.takeIf { work == ConversationWork.Saving },
            enabled = work == null,
        )
        HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
        SheetLinkRow(
            R.drawable.ic_share, "다른 앱으로 보내기",
            onClick = {
                export(ConversationWork.Sending) { context.startActivity(context.fileIntent(it, format.mime, send = true)) }
            },
            status = receiving.takeIf { work == ConversationWork.Sending },
            enabled = work == null,
        )
        HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
        Note("모두 지우면 글과 주고받은 사진, 파일이 서버와 이 폰에서 없어집니다. 대화에서 배운 기억은 남고, 기억에서 따로 지울 수 있습니다. 다른 앱으로 보낸 파일은 이 폰에 하루쯤 남습니다.")
        PlainTextButton("대화 모두 지우기", { confirming = true }, Modifier.offset(x = (-10).dp), enabled = work == null && !confirming)
        notice?.let { SheetNotice(it.text, it.isError, Modifier.padding(top = 4.dp)) }
    }
}

@Composable
private fun Note(text: String) = Text(
    text,
    modifier = Modifier.padding(top = 10.dp, bottom = 6.dp),
    style = MaterialTheme.typography.bodyMedium,
    color = MaterialTheme.colorScheme.onSurfaceVariant,
)

private val FORMATS = listOf(RecordFormat.Text to "글 (.txt)", RecordFormat.Json to "JSON")

private const val SIGN_IN = "설정의 서버 연결에서 토큰을 확인하세요."

private fun deleteText(result: ChatDelete): String = when (result) {
    ChatDelete.Deleted -> "대화를 모두 지웠습니다."
    ChatDelete.Busy -> "하고 있는 일이나 승인을 기다리는 일이 있어 지우지 않았습니다. 끝난 뒤에 다시 지워 주세요."
    ChatDelete.SignInRequired -> SIGN_IN
    ChatDelete.Unavailable -> "지우지 못했습니다. 연결을 확인하고 다시 시도해 주세요."
    ChatDelete.Unconfirmed -> "지워졌는지 확인하지 못했습니다. 채팅에 글이 남아 있으면 다시 지워 주세요."
}
