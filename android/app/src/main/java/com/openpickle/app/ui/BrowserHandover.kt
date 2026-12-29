package com.openpickle.app.ui

import android.app.Activity
import android.content.ContextWrapper
import android.content.res.Configuration
import android.graphics.BitmapFactory
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.isCtrlPressed
import androidx.compose.ui.input.key.isMetaPressed
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.InterceptPlatformTextInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalTextToolbar
import androidx.compose.ui.platform.PlatformTextInputMethodRequest
import androidx.compose.ui.platform.TextToolbar
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.unit.toSize
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.openpickle.app.R
import com.openpickle.app.data.Handover
import com.openpickle.app.data.HandoverInput
import com.openpickle.app.data.PageKey
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.tabular
import java.time.Instant
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** 입력창 위에 놓는 카드. 여럿이면 먼저 온 것부터 하나씩 보인다. */
@Composable
internal fun HandoverCards(handovers: BrowserHandovers) {
    val scope = rememberCoroutineScope()
    var canceling by remember { mutableStateOf<String?>(null) }
    val handover = handovers.waiting.firstOrNull() ?: return
    HandoverCard(
        handover = handover,
        remaining = remainingTime(handover.expiresAt),
        others = handovers.waiting.size - 1,
        canceling = canceling == handover.id || handovers.sessions.finishing(handover.id),
        onOpen = { handovers.open(handover.id) },
        onCancel = {
            canceling = handover.id
            scope.launch {
                handovers.cancel(handover)
                canceling = null
            }
        },
    )
}

@Composable
internal fun HandoverCard(
    handover: Handover,
    remaining: String?,
    others: Int = 0,
    canceling: Boolean = false,
    onOpen: () -> Unit,
    onCancel: () -> Unit,
) {
    val extras = LocalOpenPickleColors.current
    val quiet = MaterialTheme.colorScheme.onSurfaceVariant
    Column(
        Modifier
            .padding(start = 16.dp, end = 16.dp, bottom = 8.dp)
            .fillMaxWidth()
            .background(extras.card, MaterialTheme.shapes.large)
            .border(1.dp, extras.hairline, MaterialTheme.shapes.large)
            .padding(start = 16.dp, top = 13.dp, end = 16.dp, bottom = 12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(painterResource(R.drawable.ic_shield), null, Modifier.size(13.dp), tint = quiet)
            Text(
                "직접 확인 필요",
                Modifier.weight(1f).padding(horizontal = 5.dp).semantics { liveRegion = LiveRegionMode.Polite },
                style = MaterialTheme.typography.labelSmall,
                fontWeight = FontWeight.SemiBold,
                color = quiet,
            )
            RemainingTime(remaining)
        }
        Text(handover.site, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.titleMedium)
        Text(handover.reason, Modifier.padding(top = 2.dp), style = MaterialTheme.typography.bodyMedium)
        HandoverNote(handover, Modifier.padding(top = 4.dp))
        if (others > 0) {
            Text(
                "이 밖에 ${others}건이 더 기다리고 있습니다.",
                Modifier.padding(top = 4.dp),
                style = MaterialTheme.typography.bodySmall,
                color = extras.inkTertiary,
            )
        }
        Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SecondaryButton(if (canceling) "알리는 중…" else "그만두기", onCancel, Modifier.weight(1f), !canceling)
            PrimaryButton("직접 하기", onOpen, Modifier.weight(1f), !canceling && remaining != null)
        }
    }
}

/** 이 화면에서 막히는 길과 다른 길. 로그인을 해 보기 전에 알 수 있게 카드와 화면에 모두 보인다. */
@Composable
private fun HandoverNote(handover: Handover, modifier: Modifier = Modifier) {
    if (handover.note.isEmpty()) return
    Text(
        handover.note,
        modifier.semantics { liveRegion = LiveRegionMode.Polite },
        style = MaterialTheme.typography.bodySmall,
        color = LocalOpenPickleColors.current.warning,
    )
}

@Composable
internal fun RemainingTime(remaining: String?) = Text(
    if (remaining == null) "시간 지남" else "$remaining 남음",
    style = MaterialTheme.typography.labelLarge.copy(fontSize = 13.sp).tabular(),
    color = if (remaining == null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
)

/** 1초마다 다시 센다. 시간이 지났으면 null 이다. */
@Composable
internal fun remainingTime(expiresAt: String): String? {
    val now by produceState(Instant.now()) {
        while (true) {
            delay(1_000)
            value = Instant.now()
        }
    }
    return approvalExpiry(expiresAt, now)?.remaining
}

/** 사용자가 연 브라우저 화면. 채팅 위를 모두 덮고, 연 것이 없으면 아무것도 그리지 않는다. */
@Composable
internal fun HandoverScreen(handovers: BrowserHandovers) {
    val handover = handovers.opened ?: return
    key(handover.id) {
        val session = remember { handovers.sessions.find(handovers.client, handover.id) }
        DisposableEffect(session) {
            handovers.sessions.show(session)
            onDispose { handovers.sessions.hide(session) }
        }
        val lifecycle = LocalLifecycleOwner.current
        LaunchedEffect(session, lifecycle) { lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) { session.watch() } }
        SecureWindow()
        BackHandler { handovers.close() }
        val site = session.frame?.site?.ifEmpty { "주소가 없는 화면" } ?: handover.site
        val focus = LocalFocusManager.current
        LaunchedEffect(focus) { focus.clearFocus() }
        val ime = WindowInsets.ime
        val density = LocalDensity.current
        // 버튼을 숨기는 것과 그림 크기를 정하는 것이 같은 값을 봐야 한다.
        val typing by remember(ime, density) { derivedStateOf { ime.getBottom(density) > 0 } }

        val secure = handovers.client.secure
        val wide = LocalConfiguration.current.run {
            orientation == Configuration.ORIENTATION_LANDSCAPE && screenWidthDp >= WIDE_MIN_DP
        }

        val header = @Composable {
            ScreenHeader(handover, site, session, onClose = { handovers.close() })
            // 글을 쓰는 동안에는 화면을 볼 자리를 먼저 남긴다.
            if (!typing) HandoverNote(handover, Modifier.padding(start = 16.dp, end = 16.dp, bottom = 8.dp))
        }
        val page = @Composable { modifier: Modifier ->
            Box(modifier.background(LocalOpenPickleColors.current.surfaceSubtle), contentAlignment = Alignment.Center) {
                if (secure) {
                    Page(handover, site, session, typing)
                } else {
                    Notice(
                        "서버를 HTTPS로 설정해야 직접 할 수 있습니다. 비밀번호가 새지 않도록 화면과 입력을 막았습니다.",
                        MaterialTheme.colorScheme.error,
                        Modifier.padding(16.dp),
                    )
                }
            }
        }
        val line = MaterialTheme.colorScheme.outlineVariant
        Surface(Modifier.fillMaxSize()) {
            if (wide) {
                // 폰을 가로로 들면 높이가 모자란다. 페이지가 높이를 다 쓰게 나머지를 옆에 둔다.
                Row(Modifier.safeDrawingPadding()) {
                    Column(Modifier.weight(1f).fillMaxHeight()) {
                        // 키보드가 뜨면 옆에는 입력 칸만 들어간다. 비밀번호를 쓰는 곳이 늘 보이게 주소는 페이지 위에 둔다.
                        if (typing) SiteLine(site, session)
                        page(Modifier.weight(1f).fillMaxWidth())
                    }
                    VerticalDivider(color = line)
                    Column(Modifier.width(SIDE_WIDTH).fillMaxHeight()) {
                        // 자리가 모자라면 위쪽만 민다. 글을 쓰는 칸과 끝내는 단추는 늘 보인다.
                        val scroll = rememberScrollState()
                        // 주소가 바뀌거나 막히면 밀어 둔 것을 되돌려 보인다.
                        LaunchedEffect(site, session.problem ?: session.notice) { scroll.animateScrollTo(0) }
                        BoxWithConstraints(Modifier.weight(1f)) {
                            // 태블릿처럼 키보드가 떠도 자리가 남으면 "다음 칸" 과 "엔터" 를 그대로 둔다.
                            val roomy = !typing || maxHeight >= PAGE_BUTTONS_ROOM
                            Column(Modifier.verticalScroll(scroll)) {
                                if (!typing) header()
                                if (secure && roomy) PageButtons(session, typing, wide = true)
                            }
                        }
                        Controls(site, session, secure, typing)
                    }
                }
            } else {
                Column(Modifier.safeDrawingPadding()) {
                    header()
                    HorizontalDivider(color = line)
                    page(Modifier.weight(1f).fillMaxWidth())
                    HorizontalDivider(color = line)
                    if (secure) PageButtons(session, typing, wide = false)
                    Controls(site, session, secure, typing)
                }
            }
        }
    }
}

/** 화면이 떠 있는 동안 캡처와 최근 앱 미리보기를 막는다. */
@Composable
private fun SecureWindow() {
    val context = LocalContext.current
    DisposableEffect(context) {
        val window = generateSequence(context) { (it as? ContextWrapper)?.baseContext }
            .filterIsInstance<Activity>().firstOrNull()?.window
        window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        onDispose { window?.clearFlags(WindowManager.LayoutParams.FLAG_SECURE) }
    }
}

@Composable
private fun ScreenHeader(handover: Handover, site: String, session: HandoverSession, onClose: () -> Unit) {
    val trouble = session.problem ?: session.notice
    Row(Modifier.fillMaxWidth().padding(end = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        IconAction(R.drawable.ic_close, "대화로 돌아가기", onClose)
        Column(Modifier.weight(1f).padding(vertical = 6.dp, horizontal = 4.dp)) {
            // 비밀번호를 넣을 곳이므로 주소는 줄이지 않고 다 보인다.
            Text(site, Modifier.semantics { heading() }, style = MaterialTheme.typography.titleSmall)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    trouble ?: handover.reason,
                    Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite },
                    style = MaterialTheme.typography.bodySmall,
                    color = if (trouble == null) MaterialTheme.colorScheme.onSurfaceVariant
                    else LocalOpenPickleColors.current.warning,
                )
                RemainingTime(remainingTime(handover.expiresAt))
            }
        }
    }
}

/** 가로에서 글을 쓰는 동안의 주소. 페이지를 볼 자리가 남게 막힌 까닭만 함께 보인다. */
@Composable
private fun SiteLine(site: String, session: HandoverSession) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 2.dp)) {
        Text(site, Modifier.semantics { heading() }, style = MaterialTheme.typography.titleSmall)
        (session.problem ?: session.notice)?.let {
            Text(
                it,
                Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                style = MaterialTheme.typography.bodySmall,
                color = LocalOpenPickleColors.current.warning,
            )
        }
    }
}

private class Shown(val frame: Frame, val image: ImageBitmap)

@Composable
private fun Page(handover: Handover, site: String, session: HandoverSession, typing: Boolean) {
    var shown by remember { mutableStateOf<Shown?>(null) }
    var view by remember { mutableStateOf(PageView(handover.width, handover.height)) }
    var touched by remember { mutableStateOf<Offset?>(null) }
    var touching by remember { mutableStateOf(false) }
    // 손가락이 지나간 자리. 화면은 조금 늦게 바뀌므로 다음 그림이 올 때까지 보인다.
    var trail by remember { mutableStateOf<Pair<Offset, Offset>?>(null) }
    LaunchedEffect(session.frame) {
        val frame = session.frame ?: return@LaunchedEffect
        val image = withContext(Dispatchers.Default) { BitmapFactory.decodeByteArray(frame.jpeg, 0, frame.jpeg.size) }
        if (image != null) shown = Shown(frame, image.asImageBitmap())
        if (!touching && session.isCurrent(frame)) trail = null
    }
    val image = shown?.image
    if (image == null) {
        Text(
            "화면을 받고 있습니다…",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        return
    }
    val line = LocalOpenPickleColors.current.cta
    val casing = LocalOpenPickleColors.current.onCta
    Canvas(
        Modifier
            .fillMaxSize()
            .clipToBounds()
            .onSizeChanged { view = view.resized(it.toSize(), touched, typing) }
            .semantics { contentDescription = "$site 화면. 누른 자리가 그대로 눌립니다." }
            .pointerInput(session) {
                awaitEachGesture {
                    val down = awaitFirstDown()
                    val seen = shown?.frame
                    touching = true
                    val touch = try {
                        awaitTouch(
                            down,
                            onPinch = {
                                trail = null
                                view = view.zoomed(it.calculateCentroid(useCurrent = false), it.calculatePan(), it.calculateZoom())
                            },
                            onDrag = { from, to -> if (session.ready && session.isCurrent(seen)) trail = from to to },
                        )
                    } finally {
                        touching = false
                    }
                    if (touch == null) {
                        trail = null
                        return@awaitEachGesture
                    }
                    val input = view.input(touch.from, touch.to, touch.swipe) ?: return@awaitEachGesture
                    if (session.send(input, seen) && input is HandoverInput.Tap) {
                        touched = Offset(input.x, input.y)
                        trail = touch.to to touch.to
                    }
                }
            },
    ) {
        drawImage(
            image,
            dstOffset = IntOffset(view.origin.x.toInt(), view.origin.y.toInt()),
            dstSize = IntSize(view.size.width.toInt(), view.size.height.toInt()),
            alpha = if (session.problem == null) 1f else 0.4f,
        )
        trail?.let { (from, to) ->
            drawLine(casing, from, to, 14.dp.toPx(), StrokeCap.Round)
            drawLine(line, from, to, 8.dp.toPx(), StrokeCap.Round)
        }
    }
}

/** 페이지를 움직이는 단추들. [wide] 면 여러 줄로 놓는다. */
@Composable
private fun PageButtons(session: HandoverSession, typing: Boolean, wide: Boolean) {
    // 글자를 크게 쓰면 자리가 모자란다. 화면을 볼 자리를 먼저 남긴다.
    val roomy = LocalDensity.current.fontScale < 1.5f
    Column(Modifier.padding(horizontal = 16.dp)) {
        if (roomy && !typing) {
            Text(
                "위아래로 밀면 스크롤, 옆으로 밀면 끌기, 두 손가락으로 확대",
                Modifier.fillMaxWidth().padding(top = 6.dp),
                style = MaterialTheme.typography.bodySmall,
                color = LocalOpenPickleColors.current.inkTertiary,
                textAlign = TextAlign.Center,
            )
        }
        if (wide) {
            PAGE_BUTTONS.chunked(if (roomy) 3 else 2).forEach { row ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    row.forEach { (text, input) -> PageButton(text, session, input, Modifier.weight(1f)) }
                }
            }
        } else if (roomy || !typing) {
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), Arrangement.SpaceBetween) {
                PAGE_BUTTONS.forEach { (text, input) -> PageButton(text, session, input) }
            }
        }
    }
}

@Composable
private fun Controls(site: String, session: HandoverSession, secure: Boolean, typing: Boolean) {
    // 비밀번호일 수 있다. rememberSaveable 로 바꾸면 글이 기기에 저장된다.
    var text by remember { mutableStateOf("") }
    var visible by remember { mutableStateOf(false) }
    // 앞 사이트에 쓰던 글이 새 사이트로 가지 않게 한다.
    LaunchedEffect(site) {
        if (text.isEmpty()) return@LaunchedEffect
        text = ""
        session.notice = "사이트가 바뀌어 쓰던 글을 지웠습니다. 주소를 확인하고 다시 써 주세요."
    }
    Column(Modifier.padding(horizontal = 16.dp)) {
        if (secure) {
            Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                PrivateTextInput {
                    SheetField(
                        value = text,
                        onValueChange = { text = it.take(MAX_TEXT) },
                        label = "입력할 글 · 저장하지 않습니다",
                        labelLines = if (typing) 1 else Int.MAX_VALUE,
                        modifier = Modifier.weight(1f).onPreviewKeyEvent {
                            (it.isCtrlPressed || it.isMetaPressed) && (it.key == Key.C || it.key == Key.X)
                        },
                        placeholder = "화면에서 칸을 누른 뒤 쓰세요",
                        enabled = !session.finishing,
                        visualTransformation = if (visible) VisualTransformation.None else PasswordVisualTransformation(),
                        // 비밀번호 자판에서는 한글을 쓸 수 없는 기기가 많다. 글을 보이게 하면 보통 자판으로 바꾼다.
                        keyboardOptions = KeyboardOptions(
                            keyboardType = if (visible) KeyboardType.Text else KeyboardType.Password,
                            autoCorrectEnabled = false,
                        ),
                        trailing = {
                            IconAction(R.drawable.ic_eye, if (visible) "글 숨기기" else "글 표시", { visible = !visible })
                        },
                    )
                }
                PrimaryButton(
                    "입력",
                    onClick = { if (session.send(HandoverInput.Text(text))) text = "" },
                    enabled = session.ready && text.isNotEmpty(),
                )
            }
        }
        if (!typing) {
            Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                SecondaryButton("그만두기", { session.finish(done = false) }, Modifier.weight(1f), !session.finishing)
                PrimaryButton(
                    if (session.finishing) "알리는 중…" else "끝났어요",
                    { session.finish(done = true) },
                    Modifier.weight(1f),
                    enabled = secure && !session.finishing,
                )
            }
        }
        Box(Modifier.size(8.dp))
    }
}

@Composable
private fun PageButton(text: String, session: HandoverSession, input: HandoverInput, modifier: Modifier = Modifier) =
    PlainTextButton(text, { session.send(input) }, modifier, enabled = session.ready)

/** 쓴 글을 자판이 배우거나 클립보드로 복사하지 않게 한다. 인증 코드를 옮길 수 있게 붙여넣기는 둔다. */
@OptIn(ExperimentalComposeUiApi::class)
@Composable
internal fun PrivateTextInput(content: @Composable () -> Unit) {
    val system = LocalTextToolbar.current
    val pasteOnly = remember(system) {
        object : TextToolbar by system {
            override fun showMenu(
                rect: Rect,
                onCopyRequested: (() -> Unit)?,
                onPasteRequested: (() -> Unit)?,
                onCutRequested: (() -> Unit)?,
                onSelectAllRequested: (() -> Unit)?,
            ) = system.showMenu(rect, null, onPasteRequested, null, onSelectAllRequested)
        }
    }
    InterceptPlatformTextInput({ request, next ->
        next.startInputMethod(
            PlatformTextInputMethodRequest { info ->
                request.createInputConnection(info).also {
                    info.imeOptions = info.imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
                }
            },
        )
    }) {
        CompositionLocalProvider(LocalTextToolbar provides pasteOnly, content = content)
    }
}

private const val MAX_TEXT = 2_000

/** 이보다 좁으면 가로가 길어도 옆에 나란히 두지 않는다. 화면을 위아래로 나눠 쓸 때가 그렇다. */
internal const val WIDE_MIN_DP = 600
private val SIDE_WIDTH = 320.dp

/** 페이지를 움직이는 단추 세 줄이 다 들어가는 높이. */
private val PAGE_BUTTONS_ROOM = 150.dp

private val PAGE_BUTTONS = listOf<Pair<String, HandoverInput>>(
    "뒤로 가기" to HandoverInput.Back,
    "위로" to HandoverInput.Scroll(-0.6f),
    "아래로" to HandoverInput.Scroll(0.6f),
    "다음 칸" to HandoverInput.Key(PageKey.Tab),
    "엔터" to HandoverInput.Key(PageKey.Enter),
    "지우기" to HandoverInput.Key(PageKey.Backspace),
)
