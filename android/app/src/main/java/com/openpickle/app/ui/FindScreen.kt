package com.openpickle.app.ui

import android.app.DatePickerDialog
import android.content.Context
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridScope
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.FoundMessageDto
import com.openpickle.app.data.RuntimeApiClient.SharedFileDto
import com.openpickle.app.data.RuntimeHttpException
import com.openpickle.app.data.VIDEO
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.io.IOException
import java.time.Instant
import java.time.LocalDate
import java.time.YearMonth
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/** 서버가 받는 가장 긴 찾는 말. */
private const val MAX_QUERY = 100
private const val TYPING_MILLIS = 300L
private const val PRELOAD_ITEMS = 9
private const val THUMBNAIL_LONG_SIDE = 512
/** 맞은 부분 앞에 보일 글자 수와, 한 줄로 이은 글의 길이. */
private const val SNIPPET_LEAD = 24
private const val SNIPPET_CHARS = 200

internal const val FIND_OLD_SERVER = "지금 서버에서는 지난 글을 찾을 수 없습니다. 서버를 업데이트해 주세요."

private enum class SharedTab(val label: String, val kinds: List<String>, val none: String) {
    Media("사진·영상", listOf("image", VIDEO), "아직 주고받은 사진과 영상이 없습니다."),
    Files("파일", listOf("pdf", "text"), "아직 주고받은 파일이 없습니다."),
}

/** 찾은 글에서 보일 부분. [marks] 는 [text] 안의 맞은 자리다. */
internal data class FoundSnippet(val text: String, val marks: List<IntRange>)

/** 맞은 부분이 보이게 그 둘레만 한 줄로 잇는다. 비서의 글은 화면에 보이는 대로 굵은 글씨 표시 같은 것을 뺀다. */
internal fun foundSnippet(text: String, fromUser: Boolean, found: List<String>): FoundSnippet {
    val blank = Regex("\\s+")
    val whole = (if (fromUser) text else replyPlainText(text)).replace(blank, " ").trim()
    val words = found.map { it.replace(blank, " ").trim() }.filter { it.isNotEmpty() }
    val first = words.map { whole.indexOf(it) }.filter { it >= 0 }.minOrNull() ?: 0
    var from = if (first <= SNIPPET_LEAD) 0 else first - SNIPPET_LEAD
    if (from > 0 && whole[from].isLowSurrogate()) from++
    var to = minOf(whole.length, from + SNIPPET_CHARS)
    if (to < whole.length && whole[to].isLowSurrogate()) to--
    val cut = (if (from > 0) "…" else "") + whole.substring(from, to).trim() + if (to < whole.length) "…" else ""
    val marks = words.flatMap { word ->
        generateSequence(cut.indexOf(word)) { cut.indexOf(word, it + word.length) }.takeWhile { it >= 0 }.map { it until it + word.length }
    }
    return FoundSnippet(cut, marks)
}

private val timeFormat = DateTimeFormatter.ofPattern("a h:mm", Locale.KOREAN)

/** "12월 3일 수요일 오후 3:20" */
internal fun foundTime(value: String, zone: ZoneId = ZoneId.systemDefault(), today: LocalDate = LocalDate.now(zone)): String {
    val at = serverTime(value)?.atZone(zone) ?: return ""
    return "${dayLabel(at.toLocalDate(), today)} ${timeFormat.format(at)}"
}

/** 같은 달에 주고받은 것끼리 묶는다. 이미 새것부터이므로 차례는 그대로다. */
internal fun byMonth(
    files: List<SharedFileDto>,
    zone: ZoneId = ZoneId.systemDefault(),
    today: LocalDate = LocalDate.now(zone),
): List<Pair<String, List<SharedFileDto>>> =
    files.groupBy { file -> serverTime(file.sentAt)?.atZone(zone)?.let(YearMonth::from) }.map { (month, items) ->
        val label = when {
            month == null -> ""
            month.year == today.year -> "${month.monthValue}월"
            else -> "${month.year}년 ${month.monthValue}월"
        }
        label to items
    }

/** 새것부터 이어 읽는 목록. */
private class Pages<T>(private val read: suspend (cursor: String?) -> Pair<List<T>, String?>) {
    var items by mutableStateOf(emptyList<T>())
        private set
    var ended by mutableStateOf(false)
        private set
    var problem by mutableStateOf<String?>(null)
    private var cursor: String? = null

    suspend fun next() {
        try {
            val (page, more) = read(cursor)
            items = items + page
            cursor = more
            ended = more == null
        } catch (error: Exception) {
            if (error !is IOException && error !is IllegalArgumentException) throw error
            problem = if (error is RuntimeHttpException && error.status in setOf(404, 405)) FIND_OLD_SERVER
            else "불러오지 못했습니다. 연결을 확인하세요."
        }
    }
}

/**
 * 지난 글 찾기 화면. 채팅 위를 모두 덮는다. 말을 적으면 맞는 글이 새것부터 나오고, 적지 않았으면 날짜로 가기와
 * 주고받은 사진·영상, 파일이 보인다. 무엇을 누르든 [onOpen] 으로 채팅의 그 자리로 간다. 가지 못했으면 까닭을 돌려준다.
 * [query] 는 화면을 닫아도 남아, 다시 열면 다른 결과를 이어 볼 수 있다. 이 화면은 승인, 직접 확인, 로그인 카드를 가리므로
 * 기다리는 카드가 있으면([approvalWaiting], [handoverWaiting], [loginWaiting]) 알린다. 승인 카드는 목록 안에 있어
 * [onApproval] 이 그 자리로 옮기고, 나머지 카드는 늘 입력창 위에 있어 이 화면만 닫으면 보인다.
 */
@Composable
internal fun FindScreen(
    api: RuntimeApiClient,
    conversation: suspend () -> String,
    files: AttachmentFiles,
    query: String,
    approvalWaiting: Boolean,
    handoverWaiting: Boolean,
    loginWaiting: Boolean,
    onQuery: (String) -> Unit,
    onOpen: suspend (FoundPlace) -> String?,
    onApproval: () -> Unit,
    onClose: () -> Unit,
) {
    BackHandler(onBack = onClose)
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val focus = LocalFocusManager.current
    var tab by rememberSaveable { mutableStateOf(SharedTab.Media) }
    var opening by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<String?>(null) }
    val wanted = query.trim()
    val found = remember(wanted) {
        Pages { cursor -> api.searchMessages(conversation(), wanted, cursor).let { it.items to it.nextCursor } }
    }
    val shared = remember(tab) {
        Pages { cursor -> api.sharedFiles(conversation(), tab.kinds, cursor).let { it.items to it.nextCursor } }
    }
    val pages = if (wanted.isEmpty()) shared else found
    val grid = rememberLazyGridState()
    // 다른 창이라, 알림을 눌러 이 화면이 닫힐 때 함께 닫지 않으면 채팅을 가린다.
    var picker by remember { mutableStateOf<DatePickerDialog?>(null) }
    DisposableEffect(Unit) { onDispose { picker?.dismiss() } }

    fun open(place: FoundPlace) {
        if (opening) return
        opening = true
        problem = null
        focus.clearFocus()
        scope.launch {
            try {
                problem = onOpen(place)
            } finally {
                opening = false
            }
        }
    }

    LaunchedEffect(pages) {
        problem = null
        grid.scrollToItem(0)
        // 말을 적는 동안에는 글자마다 묻지 않는다.
        if (pages === found) delay(TYPING_MILLIS)
        while (!pages.ended) {
            snapshotFlow {
                val last = grid.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0
                pages.problem == null && last >= pages.items.size - PRELOAD_ITEMS
            }.first { it }
            pages.next()
        }
    }

    Surface(Modifier.fillMaxSize()) {
        Column(Modifier.safeDrawingPadding()) {
            Row(Modifier.fillMaxWidth().padding(top = 6.dp, end = 20.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                IconAction(R.drawable.ic_close, "대화로 돌아가기", onClose)
                QueryField(query, { onQuery(it.take(MAX_QUERY)) }, onDone = { focus.clearFocus() }, Modifier.weight(1f))
            }
            Column(Modifier.padding(horizontal = 20.dp)) {
                if (approvalWaiting) SheetLinkRow(R.drawable.ic_shield, "승인을 기다리는 일이 있습니다", onApproval)
                if (handoverWaiting) SheetLinkRow(R.drawable.ic_shield, "직접 확인을 기다리는 일이 있습니다", onClose)
                if (loginWaiting) SheetLinkRow(R.drawable.ic_lock, "로그인을 기다리는 일이 있습니다", onClose)
            }
            (problem ?: if (opening) "그 자리를 불러오는 중…" else null)?.let {
                Text(
                    it,
                    Modifier.fillMaxWidth().padding(horizontal = 22.dp, vertical = 6.dp)
                        .semantics { liveRegion = LiveRegionMode.Polite },
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            LazyVerticalGrid(
                GridCells.Fixed(3),
                Modifier.fillMaxSize(),
                grid,
                contentPadding = PaddingValues(start = 20.dp, end = 20.dp, bottom = 20.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                if (wanted.isEmpty()) {
                    if (shared.problem != FIND_OLD_SERVER) line("date") {
                        SheetLinkRow(R.drawable.ic_calendar, "날짜로 가기", onClick = {
                            focus.clearFocus()
                            picker = context.pickPastDate { day ->
                                open(FoundPlace(null, day.atStartOfDay(ZoneId.systemDefault()).toInstant()))
                            }
                        })
                    }
                    line("tabs") { Tabs(tab) { tab = it } }
                    byMonth(shared.items).forEach { (month, items) ->
                        line("month:$month") { MonthRow(month) }
                        if (tab == SharedTab.Media) {
                            items(items, key = { it.file.id }, contentType = { "media" }) { Tile(it, files) { open(it.place()) } }
                        } else {
                            items(items, key = { it.file.id }, span = { GridItemSpan(maxLineSpan) }, contentType = { "file" }) {
                                FileRow(it) { open(it.place()) }
                            }
                        }
                    }
                } else {
                    items(found.items, key = { it.id }, span = { GridItemSpan(maxLineSpan) }, contentType = { "found" }) {
                        FoundRow(it) { open(FoundPlace(it.id, serverTime(it.createdAt) ?: Instant.now())) }
                    }
                }
                // 이름을 주면 첫 결과가 위에 붙을 때 목록이 이 줄을 붙들어, 결과가 중간부터 보인다.
                if (!pages.ended || pages.items.isEmpty()) line(null) {
                    EndRow(
                        pages.problem ?: when {
                            !pages.ended -> if (wanted.isEmpty()) "불러오는 중…" else "찾는 중…"
                            wanted.isEmpty() -> tab.none
                            else -> "맞는 글이 없습니다."
                        },
                        onRetry = if (pages.problem == null) null else ({ pages.problem = null }),
                    )
                }
            }
        }
    }
}

private fun SharedFileDto.place() = FoundPlace(messageId, serverTime(sentAt) ?: Instant.now())

private fun LazyGridScope.line(key: String?, content: @Composable () -> Unit) =
    item(key = key, span = { GridItemSpan(maxLineSpan) }, contentType = key?.substringBefore(':')) { content() }

private fun Context.pickPastDate(onPick: (LocalDate) -> Unit): DatePickerDialog {
    val today = LocalDate.now()
    val dialog = DatePickerDialog(
        this, R.style.Theme_OpenPickle_Picker,
        { _, year, month, day -> onPick(LocalDate.of(year, month + 1, day)) },
        today.year, today.monthValue - 1, today.dayOfMonth,
    )
    dialog.datePicker.maxDate = System.currentTimeMillis()
    dialog.show()
    return dialog
}

@Composable
private fun QueryField(value: String, onChange: (String) -> Unit, onDone: () -> Unit, modifier: Modifier) {
    val scheme = MaterialTheme.colorScheme
    val extras = LocalOpenPickleColors.current
    val requester = remember { FocusRequester() }
    var asked by rememberSaveable { mutableStateOf(value.isNotEmpty()) }
    // 처음 열면 바로 적을 수 있게 한다. 앞서 찾던 말이 있으면 키보드가 결과를 가리지 않게 둔다.
    LaunchedEffect(Unit) {
        if (!asked) runCatching { requester.requestFocus() }
        asked = true
    }
    BasicTextField(
        value, onChange,
        modifier.focusRequester(requester).semantics { contentDescription = "찾을 말" },
        singleLine = true,
        textStyle = MaterialTheme.typography.bodyLarge.copy(color = scheme.onSurface),
        cursorBrush = SolidColor(scheme.onSurface),
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
        keyboardActions = KeyboardActions(onSearch = { onDone() }),
        decorationBox = { inner ->
            Row(
                Modifier.fillMaxWidth().heightIn(min = 48.dp).background(extras.surfaceSubtle, MaterialTheme.shapes.medium)
                    .padding(start = 13.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(painterResource(R.drawable.ic_search), null, Modifier.size(17.dp), tint = scheme.onSurfaceVariant)
                Box(Modifier.weight(1f).padding(horizontal = 10.dp), contentAlignment = Alignment.CenterStart) {
                    if (value.isEmpty()) Text(
                        "지난 글 찾기", style = MaterialTheme.typography.bodyLarge, color = scheme.onSurfaceVariant,
                        maxLines = 1, overflow = TextOverflow.Ellipsis,
                    )
                    inner()
                }
                if (value.isNotEmpty()) IconAction(R.drawable.ic_close, "찾을 말 지우기", {
                    onChange("")
                    runCatching { requester.requestFocus() }
                })
            }
        },
    )
}

/** 고른 것은 색이 아니라 진한 테두리와 굵은 글씨로 보인다. */
@Composable
private fun Tabs(selected: SharedTab, onSelect: (SharedTab) -> Unit) {
    val extras = LocalOpenPickleColors.current
    val shape = MaterialTheme.shapes.medium
    Row(Modifier.selectableGroup().padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        SharedTab.entries.forEach { tab ->
            val chosen = tab == selected
            Box(
                Modifier.clip(shape).selectable(chosen, role = Role.Tab) { onSelect(tab) }
                    .background(if (chosen) extras.surfaceSubtle else extras.card)
                    .border(1.dp, if (chosen) MaterialTheme.colorScheme.onSurface else extras.hairline, shape)
                    .heightIn(min = 48.dp).padding(horizontal = 16.dp),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    tab.label, style = MaterialTheme.typography.bodyMedium,
                    fontWeight = if (chosen) FontWeight.SemiBold else FontWeight.Normal,
                )
            }
        }
    }
}

@Composable
private fun MonthRow(label: String) = Text(
    label,
    Modifier.padding(top = 14.dp, bottom = 4.dp).semantics { heading() },
    style = MaterialTheme.typography.labelMedium,
    color = LocalOpenPickleColors.current.inkTertiary,
)

@Composable
private fun FoundRow(message: FoundMessageDto, onOpen: () -> Unit) {
    val fromUser = message.role == "user"
    val snippet = remember(message) { foundSnippet(message.text, fromUser, message.found) }
    val mark = SpanStyle(MaterialTheme.colorScheme.onSurface, fontWeight = FontWeight.SemiBold)
    Column(
        Modifier.fillMaxWidth().clickable(onClickLabel = "그 자리로 가기", role = Role.Button, onClick = onOpen)
            .padding(top = 12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                if (fromUser) "나" else stringResource(R.string.app_name), Modifier.weight(1f),
                style = MaterialTheme.typography.labelMedium,
            )
            Text(foundTime(message.createdAt), style = MaterialTheme.typography.labelMedium, color = LocalOpenPickleColors.current.inkTertiary)
        }
        Text(
            AnnotatedString(snippet.text, snippet.marks.map { AnnotatedString.Range(mark, it.first, it.last + 1) }),
            Modifier.padding(top = 4.dp, bottom = 12.dp),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 3,
            overflow = TextOverflow.Ellipsis,
        )
        HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
    }
}

/** 영상은 커서 첫 장면을 보려고 받지 않는다. 채팅에서 이미 받아 둔 것만 보인다. */
@Composable
private fun Tile(shared: SharedFileDto, files: AttachmentFiles, onOpen: () -> Unit) {
    val extras = LocalOpenPickleColors.current
    val video = shared.file.kind == VIDEO
    val picture = rememberPicture(shared.file, files, THUMBNAIL_LONG_SIDE, wanted = !video)
    Box(
        Modifier.aspectRatio(1f).clip(MaterialTheme.shapes.small).background(extras.surfaceSubtle)
            .clickable(onClickLabel = "그 자리로 가기", role = Role.Button, onClick = onOpen)
            .semantics { contentDescription = "${if (video) "영상" else "사진"}, ${foundTime(shared.sentAt)}" },
        contentAlignment = Alignment.Center,
    ) {
        picture.image?.let { Image(it, null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop) }
        if (video) {
            Box(Modifier.size(36.dp).background(Color.Black.copy(alpha = 0.6f), CircleShape), contentAlignment = Alignment.Center) {
                Icon(painterResource(R.drawable.ic_play), null, Modifier.size(20.dp), tint = Color.White)
            }
        } else if (picture.image == null) {
            Icon(painterResource(R.drawable.ic_photo), null, Modifier.size(22.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun FileRow(shared: SharedFileDto, onOpen: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().heightIn(min = 56.dp)
            .clickable(onClickLabel = "그 자리로 가기", role = Role.Button, onClick = onOpen).padding(vertical = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(painterResource(R.drawable.ic_file), null, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Column(Modifier.weight(1f)) {
            Text(shared.file.name, style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text(
                "${fileLabel(shared.file)} · ${foundTime(shared.sentAt)}",
                style = MaterialTheme.typography.bodySmall, color = LocalOpenPickleColors.current.inkTertiary,
            )
        }
    }
}

@Composable
private fun EndRow(text: String, onRetry: (() -> Unit)?) = Column(
    Modifier.fillMaxWidth().padding(vertical = 24.dp),
    horizontalAlignment = Alignment.CenterHorizontally,
) {
    Text(
        text, Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    if (onRetry != null) PlainTextButton("다시 불러오기", onRetry)
}
