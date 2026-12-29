package com.openpickle.app.ui

import android.content.ActivityNotFoundException
import android.net.Uri
import android.os.Build
import androidx.annotation.RequiresApi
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
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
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
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.data.VIDEO
import com.openpickle.app.data.isScenes
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.io.IOException
import java.util.Locale
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/** 대화에 놓을 사진을 읽는 크기(긴 쪽). */
private const val SMALL_LONG_SIDE = 512
private const val LARGE_LONG_SIDE = 1_024
private const val SAVED = "사진첩에 저장했습니다."
/** 영상이 화면에 이만큼 머물면 받기 시작한다. */
private const val STAY_MILLIS = 500L

/** 아직 보내지 않은 파일. [uploaded] 가 있어야 보낼 수 있고, [progress] 는 영상을 어디까지 올렸는지, [problem] 은 올리지 못한 이유다. */
internal data class DraftFile(
    val key: Long,
    val uri: Uri? = null,
    val name: String = "",
    val progress: String = "",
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

internal val FileSaver = Saver<FileDto?, String>(
    save = { file -> file?.let { Json.encodeToString(it) } },
    restore = { Json.decodeFromString<FileDto>(it) },
)

/** 서버는 문서도 글(text)로 보내고 mime 으로만 가린다. 매크로가 든 파일은 ms-word 처럼 온다. */
private val DOCUMENT_TYPES = mapOf(
    "wordprocessingml" to "워드", "ms-word" to "워드",
    "spreadsheetml" to "엑셀", "ms-excel" to "엑셀",
    "presentationml" to "파워포인트", "ms-powerpoint" to "파워포인트",
    "x-hwp" to "한글", "hwp+zip" to "한글",
)

/** 영상 안의 때. 0:07, 12:30, 1:02:03 */
internal fun clockText(millis: Int): String {
    val seconds = millis / 1_000
    val rest = String.format(Locale.ROOT, "%02d", seconds % 60)
    val minutes = seconds / 60
    return if (minutes < 60) "$minutes:$rest" else String.format(Locale.ROOT, "%d:%02d:%s", minutes / 60, minutes % 60, rest)
}

/** "PDF · 1.2MB". 붙인 영상은 원본을 올리지 않으므로 "영상 · 0:42" 처럼 길이를 적는다. */
internal fun fileLabel(file: FileDto): String {
    if (file.isScenes) return "영상 · ${clockText(file.durationMs ?: 0)}"
    val type = when {
        file.kind == "image" -> "사진"
        file.kind == "pdf" -> "PDF"
        file.kind == VIDEO -> "영상"
        file.mime == "text/csv" -> "CSV"
        file.mime == "text/markdown" -> "마크다운"
        else -> DOCUMENT_TYPES.entries.firstOrNull { it.key in file.mime }?.value ?: "글"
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
            "사진, 영상, PDF, 워드·엑셀·한글 같은 문서를 한 번에 5개까지 보낼 수 있습니다. 영상은 소리 없이 장면만 보냅니다.",
            Modifier.padding(top = 4.dp, bottom = 8.dp),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        SheetLinkRow(R.drawable.ic_photo, "사진·영상 고르기", onPhotos)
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
    val video = uploaded?.isScenes == true
    val thumbnail = if (uploaded != null && (video || uploaded.kind == "image")) {
        rememberPicture(uploaded, files, SMALL_LONG_SIDE).image
    } else null
    val progress = draft.progress.takeIf { uploaded == null && draft.problem == null }.orEmpty()
    val state = when {
        draft.problem != null -> "올리지 못함"
        uploaded == null -> setOf("올리는 중", progress).filter { it.isNotEmpty() }.joinToString()
        else -> "올림"
    }
    // 큰 글씨에서도 "장면 24/24" 가 한 줄에 들어간다.
    val wide = 132.dp * LocalDensity.current.fontScale.coerceIn(1f, 1.6f)
    Box(
        Modifier
            .size(width = if (thumbnail != null) 72.dp else wide, height = 72.dp)
            .clip(MaterialTheme.shapes.medium)
            .background(extras.surfaceSubtle),
    ) {
        if (thumbnail != null) {
            Image(thumbnail, "${draft.name}, $state", Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
            if (video) PlayMark(24.dp, Modifier.align(Alignment.Center))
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
                Column {
                    Text(
                        draft.name,
                        Modifier.weight(1f, fill = false),
                        style = MaterialTheme.typography.bodySmall,
                        maxLines = 3,
                        overflow = TextOverflow.Ellipsis,
                    )
                    if (progress.isNotEmpty()) {
                        Text(
                            progress,
                            Modifier.clearAndSetSemantics {},
                            style = MaterialTheme.typography.bodySmall,
                            color = extras.inkTertiary,
                            maxLines = 1,
                        )
                    }
                }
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

/** 그림이 오기 전에 잡아 둘 자리의 가로 ÷ 세로. 아주 길쭉한 그림도 누를 수 있는 크기로 둔다. */
internal fun pictureRatio(file: FileDto): Float {
    val width = file.width ?: 0
    val height = file.height ?: 0
    if (width <= 0 || height <= 0) return 4f / 3
    return (width.toFloat() / height).coerceIn(0.25f, 6f)
}

/**
 * 메시지에 붙은 파일들. 사진은 누르면 크게 보고, 나머지는 이 기기의 다른 앱으로 연다.
 * [large] 이면 한 장뿐인 사진을 자르지 않고 너비에 맞춘다.
 */
@Composable
internal fun MessageFiles(
    attachments: List<FileDto>,
    files: AttachmentFiles?,
    alignment: Alignment.Horizontal,
    onNotice: (String?) -> Unit,
    onView: (FileDto) -> Unit,
    modifier: Modifier = Modifier,
    large: Boolean = false,
    onReply: (() -> Unit)? = null,
) {
    val (photos, others) = attachments.partition { it.kind == "image" }
    Column(modifier, horizontalAlignment = alignment, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        val single = photos.singleOrNull()?.takeIf { large }
        if (single != null) {
            val tallest = (LocalConfiguration.current.screenHeightDp / 2).dp
            Photo(
                single, files, LARGE_LONG_SIDE, ContentScale.Fit, onView, onReply,
                Modifier.heightIn(max = tallest).aspectRatio(pictureRatio(single)),
            )
        } else photos.chunked(2).forEach { pair ->
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                pair.forEach {
                    Photo(it, files, SMALL_LONG_SIDE, ContentScale.Crop, onView, onReply, Modifier.size(132.dp))
                }
            }
        }
        others.forEach { FileCard(it, files, onNotice, onView, onReply) }
    }
}

/** 승인하면 밖으로 나갈 사진들. 이름과 크기는 카드의 줄에 있어 작게만 보이고, 누르면 크게 본다. 가려지는 것이 없게 줄을 바꾼다. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ApprovalPhotos(attachments: List<FileDto>, files: AttachmentFiles?, onView: (FileDto) -> Unit) {
    val photos = attachments.filter { it.kind == "image" }
    if (photos.isEmpty()) return
    FlowRow(
        Modifier.padding(top = 5.dp, bottom = 3.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        photos.forEach { Photo(it, files, SMALL_LONG_SIDE, ContentScale.Crop, onView, null, Modifier.size(72.dp)) }
    }
}

/** 사진이나 파일을 누르면 [label] 대로 하고, 꾹 누르면 그 글에 답장한다. */
@OptIn(ExperimentalFoundationApi::class)
private fun Modifier.openOrReply(label: String, onReply: (() -> Unit)?, onOpen: () -> Unit): Modifier = combinedClickable(
    role = Role.Button, onClickLabel = label, onLongClickLabel = "답장", onLongClick = onReply, onClick = onOpen,
)

@Composable
private fun Photo(
    file: FileDto,
    files: AttachmentFiles?,
    longSide: Int,
    scale: ContentScale,
    onView: (FileDto) -> Unit,
    onReply: (() -> Unit)?,
    modifier: Modifier,
) {
    val extras = LocalOpenPickleColors.current
    val picture = rememberPicture(file, files, longSide)
    val image = picture.image
    Box(
        modifier
            .clip(MaterialTheme.shapes.medium)
            .background(extras.surfaceSubtle)
            .border(1.dp, extras.hairline, MaterialTheme.shapes.medium)
            .openOrReply(if (picture.failed) "다시 받기" else "크게 보기", onReply) {
                if (picture.failed) picture.retry() else onView(file)
            },
        contentAlignment = Alignment.Center,
    ) {
        when {
            image != null -> Image(image, "사진 ${file.name}", Modifier.fillMaxSize(), contentScale = scale)
            picture.failed -> PictureFailed()
            else -> Icon(
                painterResource(R.drawable.ic_photo), "사진 ${file.name}", Modifier.size(22.dp),
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
internal fun PictureFailed() = Text(
    "사진을 받지 못했습니다. 눌러서 다시 받기",
    Modifier.padding(10.dp),
    style = MaterialTheme.typography.bodySmall,
    color = MaterialTheme.colorScheme.onSurfaceVariant,
    textAlign = TextAlign.Center,
)

/**
 * 파일 하나. 영상이면 위에 첫 장면을 두고, 첫 장면을 뽑지 못하면 다른 파일과 같은 모양이다.
 * 붙인 영상은 이 휴대폰의 원본을 열고, 원본이 없으면 [onView] 로 보낸 장면들을 보인다.
 */
@Composable
private fun FileCard(
    file: FileDto,
    files: AttachmentFiles?,
    onNotice: (String?) -> Unit,
    onView: (FileDto) -> Unit,
    onReply: (() -> Unit)?,
) {
    val extras = LocalOpenPickleColors.current
    val isVideo = file.kind == VIDEO
    val opener = if (file.isScenes) rememberOriginal(file, files, onView) else rememberOpener(file, files, onNotice)
    var onScreen by remember(file.id) { mutableStateOf(false) }
    var stayed by remember(file.id) { mutableStateOf(false) }
    // 목록은 곧 보일 칸도 미리 만들고, 대화를 열 때는 맨 위를 잠깐 그린 뒤 내려간다. 화면에 머문 영상만 받는다.
    LaunchedEffect(file.id, onScreen) {
        if (onScreen) {
            delay(STAY_MILLIS)
            stayed = true
        }
    }
    val scene = if (isVideo) rememberPicture(file, files, LARGE_LONG_SIDE, wanted = stayed) else null
    val playable = scene != null && !scene.failed
    Column(
        Modifier
            .widthIn(max = 320.dp)
            .clip(MaterialTheme.shapes.medium)
            .background(extras.card)
            .border(1.dp, extras.hairline, MaterialTheme.shapes.medium)
            .openOrReply("열기", onReply) { opener.start(send = false) },
    ) {
        if (playable) FirstScene(
            scene?.image, opener.busy,
            Modifier.onGloballyPositioned { onScreen = !it.boundsInWindow().isEmpty },
        )
        Row(Modifier.heightIn(min = 56.dp).padding(start = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            if (!playable) {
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
            }
            Column(
                Modifier
                    .weight(1f, fill = playable)
                    .padding(
                        start = if (playable) 0.dp else 10.dp, end = if (file.isScenes) 14.dp else 0.dp,
                        top = 9.dp, bottom = 9.dp,
                    ),
            ) {
                Text(
                    file.name, style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
                Text(fileLabel(file), style = MaterialTheme.typography.bodySmall, color = extras.inkTertiary)
            }
            if (!file.isScenes) {
                if (isVideo && Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    IconAction(R.drawable.ic_download, "${file.name} 사진첩에 저장", rememberSaver(file, files, onNotice))
                }
                IconAction(R.drawable.ic_share, "${file.name} 다른 앱으로 보내기", { opener.start(send = true) })
            }
        }
    }
}

/** 영상의 첫 장면과 재생 표시. 서버가 영상의 비율을 주지 않아 늘 16:9 로 자리를 잡고, 장면을 자르지 않고 넣는다. */
@Composable
private fun FirstScene(scene: ImageBitmap?, busy: Boolean, modifier: Modifier) = Box(
    modifier.fillMaxWidth().aspectRatio(16f / 9).background(LocalOpenPickleColors.current.surfaceSubtle),
    contentAlignment = Alignment.Center,
) {
    if (scene != null) Image(scene, null, Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
    PlayMark(48.dp, busy = busy)
}

@Composable
internal fun PlayMark(size: Dp, modifier: Modifier = Modifier, busy: Boolean = false) = Box(
    modifier.size(size).background(Color.Black.copy(alpha = 0.6f), CircleShape),
    contentAlignment = Alignment.Center,
) {
    if (busy) CircularProgressIndicator(Modifier.size(size * 0.46f), color = Color.White, strokeWidth = 2.dp)
    else Icon(painterResource(R.drawable.ic_play), null, Modifier.size(size * 0.55f), tint = Color.White)
}

internal class Picture(val image: ImageBitmap?, val failed: Boolean, val retry: () -> Unit)

@Composable
internal fun rememberPicture(
    file: FileDto,
    files: AttachmentFiles?,
    longSide: Int,
    wanted: Boolean = true,
    scene: Int = 0,
): Picture {
    var image by remember(file.id, files, scene) { mutableStateOf(files?.ready(file, longSide, scene)) }
    var failed by remember(file.id, files, scene) { mutableStateOf(false) }
    LaunchedEffect(file.id, files, scene, failed, wanted) {
        if (files == null || image != null || failed || !wanted) return@LaunchedEffect
        image = files.picture(file, longSide, scene)
        failed = image == null
    }
    return Picture(image, failed) { failed = false }
}

/** 파일을 받아 다른 앱으로 넘긴다. 받는 동안 [busy] 이고 두 번 눌러도 한 번만 연다. */
internal class Opener(val busy: Boolean, val start: (send: Boolean) -> Unit) {
    fun start(send: Boolean) = start.invoke(send)
}

@Composable
internal fun rememberOpener(file: FileDto, files: AttachmentFiles?, onProblem: (String) -> Unit): Opener {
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

/** 붙인 영상의 원본을 영상 앱으로 연다. 원본이나 열 앱이 없으면 [onMissing] 이 대신 보인다. */
@Composable
private fun rememberOriginal(file: FileDto, files: AttachmentFiles?, onMissing: (FileDto) -> Unit): Opener {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var busy by remember(file.id) { mutableStateOf(false) }
    return Opener(busy) {
        if (files == null || busy) return@Opener
        busy = true
        scope.launch {
            try {
                files.original(file)?.let(context::startActivity) ?: onMissing(file)
            } catch (_: ActivityNotFoundException) {
                onMissing(file)
            } catch (_: SecurityException) {
                onMissing(file)
            } finally {
                busy = false
            }
        }
    }
}

/** 사진첩에 저장하고 결과를 알린다. 화면을 돌린 뒤 또 눌러도 같은 것이 두 개 생기지 않게, 저장을 마친 것은 남긴다. */
@RequiresApi(Build.VERSION_CODES.Q)
@Composable
internal fun rememberSaver(file: FileDto, files: AttachmentFiles?, onNotice: (String?) -> Unit): () -> Unit {
    val scope = rememberCoroutineScope()
    var saved by rememberSaveable { mutableStateOf(false) }
    var saving by remember { mutableStateOf(false) }
    return save@{
        if (files == null || saving) return@save
        if (saved) return@save onNotice(SAVED)
        saving = true
        // 또 실패해도 화면과 화면 읽기 프로그램에 다시 알린다.
        onNotice(null)
        scope.launch {
            try {
                files.saveToPhotos(file)
                saved = true
                onNotice(SAVED)
            } catch (_: IOException) {
                onNotice("사진첩에 저장하지 못했습니다.")
            } finally {
                saving = false
            }
        }
    }
}
