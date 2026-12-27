package com.openpickle.app.ui

import android.content.ActivityNotFoundException
import android.net.Uri
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.Saver
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.io.IOException
import java.util.Locale
import kotlinx.coroutines.launch
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/** 아직 보내지 않은 파일. [uploaded] 가 있어야 보낼 수 있고, [problem] 은 올리지 못한 이유다. */
internal data class DraftFile(
    val key: Long,
    val uri: Uri? = null,
    val name: String = "",
    val uploaded: FileDto? = null,
    val problem: String? = null,
)

/** 카메라를 쓰는 동안 앱이 꺼져도 이미 올린 파일을 잃지 않는다. */
internal val DraftFilesSaver = Saver<List<DraftFile>, String>(
    save = { drafts -> Json.encodeToString(drafts.mapNotNull { it.uploaded }) },
    restore = { saved ->
        Json.decodeFromString<List<FileDto>>(saved)
            .mapIndexed { index, file -> DraftFile(-1L - index, name = file.name, uploaded = file) }
    },
)

/** "PDF · 1.2MB" */
internal fun fileLabel(file: FileDto): String {
    val type = when {
        file.kind == "image" -> "사진"
        file.kind == "pdf" -> "PDF"
        file.mime.endsWith("spreadsheetml.sheet") -> "엑셀"
        file.mime == "text/csv" -> "CSV"
        file.mime == "text/markdown" -> "마크다운"
        else -> "글"
    }
    val size = when {
        file.size >= 1024 * 1024 -> String.format(Locale.ROOT, "%.1fMB", file.size / (1024.0 * 1024.0))
        else -> "${(file.size + 1023) / 1024}KB"
    }
    return "$type · $size"
}

@Composable
internal fun AttachSheet(onPhotos: () -> Unit, onCamera: () -> Unit, onFiles: () -> Unit, onDismiss: () -> Unit) {
    OpenPickleSheet(
        onDismiss = onDismiss,
        actions = { close -> SecondaryButton("닫기", close, Modifier.weight(1f)) },
    ) {
        SheetTitle("파일 첨부")
        Text(
            "사진, PDF, 글 파일을 한 번에 5개까지 보낼 수 있습니다.",
            Modifier.padding(top = 4.dp, bottom = 8.dp),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        SheetLinkRow(R.drawable.ic_photo, "사진 고르기", onPhotos)
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
        SheetLinkRow(R.drawable.ic_camera, "사진 찍기", onCamera)
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
        SheetLinkRow(R.drawable.ic_file, "파일 고르기", onFiles)
    }
}

/** 입력창 위에 놓는 보낼 파일들. */
@Composable
internal fun DraftStrip(
    drafts: List<DraftFile>,
    files: AttachmentFiles?,
    onRemove: (DraftFile) -> Unit,
    onRetry: (DraftFile) -> Unit,
) {
    Column(Modifier.padding(start = 12.dp, end = 12.dp, top = 10.dp)) {
        Row(
            Modifier.horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            drafts.forEach { DraftTile(it, files) { onRemove(it) } }
        }
        drafts.firstOrNull { it.problem != null }?.let { draft ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "${draft.name}: ${draft.problem}",
                    Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite },
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                )
                if (draft.uri != null) PlainTextButton("다시 올리기", { onRetry(draft) })
            }
        }
    }
}

@Composable
private fun DraftTile(draft: DraftFile, files: AttachmentFiles?, onRemove: () -> Unit) {
    val extras = LocalOpenPickleColors.current
    val uploaded = draft.uploaded
    val thumbnail = if (uploaded?.kind == "image") rememberThumbnail(uploaded, files) else null
    val state = when {
        draft.problem != null -> "올리지 못함"
        uploaded == null -> "올리는 중"
        else -> "올림"
    }
    Box(
        Modifier
            .size(width = if (thumbnail != null) 72.dp else 132.dp, height = 72.dp)
            .clip(MaterialTheme.shapes.medium)
            .background(extras.surfaceSubtle),
    ) {
        if (thumbnail != null) {
            Image(thumbnail, "${draft.name}, $state", Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        } else {
            Row(
                Modifier
                    .fillMaxSize()
                    .padding(start = 10.dp, end = 30.dp)
                    .semantics(mergeDescendants = true) { contentDescription = state },
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                when {
                    draft.problem != null -> Icon(
                        painterResource(R.drawable.ic_alert_circle), null, Modifier.size(18.dp),
                        tint = MaterialTheme.colorScheme.error,
                    )
                    uploaded == null -> CircularProgressIndicator(
                        Modifier.size(18.dp), color = MaterialTheme.colorScheme.onSurfaceVariant, strokeWidth = 2.dp,
                    )
                    else -> Icon(
                        painterResource(R.drawable.ic_file), null, Modifier.size(18.dp),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Text(
                    draft.name,
                    style = MaterialTheme.typography.bodySmall,
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
        Box(
            Modifier
                .align(Alignment.TopEnd)
                .size(36.dp)
                .clickable(role = Role.Button, onClick = onRemove),
            contentAlignment = Alignment.TopEnd,
        ) {
            Box(
                Modifier.padding(5.dp).size(20.dp).background(Color.Black.copy(alpha = 0.6f), CircleShape),
                contentAlignment = Alignment.Center,
            ) {
                Icon(painterResource(R.drawable.ic_close), "${draft.name} 빼기", Modifier.size(12.dp), tint = Color.White)
            }
        }
    }
}

/** 메시지에 붙은 파일들. 누르면 이 기기의 다른 앱으로 연다. */
@Composable
internal fun MessageFiles(
    attachments: List<FileDto>,
    files: AttachmentFiles?,
    alignment: Alignment.Horizontal,
    onProblem: (String) -> Unit,
    modifier: Modifier = Modifier,
    onReply: (() -> Unit)? = null,
) {
    val (photos, others) = attachments.partition { it.kind == "image" }
    Column(modifier, horizontalAlignment = alignment, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        photos.chunked(2).forEach { pair ->
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                pair.forEach { PhotoTile(it, files, onProblem, onReply) }
            }
        }
        others.forEach { FileCard(it, files, onProblem, onReply) }
    }
}

/** 파일을 누르면 열고, 꾹 누르면 그 글에 답장한다. */
@OptIn(ExperimentalFoundationApi::class)
private fun Modifier.openOrReply(onReply: (() -> Unit)?, onOpen: () -> Unit): Modifier = combinedClickable(
    role = Role.Button, onClickLabel = "열기", onLongClickLabel = "답장", onLongClick = onReply, onClick = onOpen,
)

@Composable
private fun PhotoTile(file: FileDto, files: AttachmentFiles?, onProblem: (String) -> Unit, onReply: (() -> Unit)?) {
    val extras = LocalOpenPickleColors.current
    val opener = rememberOpener(file, files, onProblem)
    val thumbnail = rememberThumbnail(file, files)
    Box(
        Modifier
            .size(132.dp)
            .clip(MaterialTheme.shapes.medium)
            .background(extras.surfaceSubtle)
            .border(1.dp, extras.hairline, MaterialTheme.shapes.medium)
            .openOrReply(onReply) { opener.start(send = false) },
        contentAlignment = Alignment.Center,
    ) {
        if (thumbnail != null) {
            Image(thumbnail, "사진 ${file.name}", Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        } else {
            Icon(
                painterResource(R.drawable.ic_photo), "사진 ${file.name}", Modifier.size(22.dp),
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun FileCard(file: FileDto, files: AttachmentFiles?, onProblem: (String) -> Unit, onReply: (() -> Unit)?) {
    val extras = LocalOpenPickleColors.current
    val opener = rememberOpener(file, files, onProblem)
    Row(
        Modifier
            .widthIn(max = 320.dp)
            .heightIn(min = 56.dp)
            .clip(MaterialTheme.shapes.medium)
            .background(extras.card)
            .border(1.dp, extras.hairline, MaterialTheme.shapes.medium)
            .openOrReply(onReply) { opener.start(send = false) }
            .padding(start = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (opener.busy) {
            CircularProgressIndicator(
                Modifier.size(20.dp), color = MaterialTheme.colorScheme.onSurfaceVariant, strokeWidth = 2.dp,
            )
        } else {
            Icon(
                painterResource(R.drawable.ic_file), null, Modifier.size(20.dp),
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Column(Modifier.weight(1f, fill = false).padding(start = 10.dp, top = 9.dp, bottom = 9.dp)) {
            Text(
                file.name, style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
            Text(fileLabel(file), style = MaterialTheme.typography.bodySmall, color = extras.inkTertiary)
        }
        IconAction(R.drawable.ic_share, "${file.name} 다른 앱으로 보내기", { opener.start(send = true) })
    }
}

@Composable
private fun rememberThumbnail(file: FileDto, files: AttachmentFiles?): ImageBitmap? {
    var bitmap by remember(file.id) { mutableStateOf<ImageBitmap?>(null) }
    LaunchedEffect(file.id, files) { bitmap = files?.thumbnail(file) }
    return bitmap
}

/** 파일을 받아 다른 앱으로 넘긴다. 받는 동안 [busy] 이고 두 번 눌러도 한 번만 연다. */
private class Opener(val busy: Boolean, val start: (send: Boolean) -> Unit) {
    fun start(send: Boolean) = start.invoke(send)
}

@Composable
private fun rememberOpener(file: FileDto, files: AttachmentFiles?, onProblem: (String) -> Unit): Opener {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var busy by remember(file.id) { mutableStateOf(false) }
    return Opener(busy) { send ->
        if (files == null || busy) return@Opener
        busy = true
        scope.launch {
            try {
                context.startActivity(files.intent(file, send))
            } catch (_: IOException) {
                onProblem("파일을 받지 못했습니다. 연결을 확인하세요.")
            } catch (_: ActivityNotFoundException) {
                onProblem("이 파일을 열 앱이 없습니다. 보내기로 다른 앱에 저장할 수 있습니다.")
            } finally {
                busy = false
            }
        }
    }
}
