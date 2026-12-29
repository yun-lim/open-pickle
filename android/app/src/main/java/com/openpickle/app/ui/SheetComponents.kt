package com.openpickle.app.ui

import androidx.activity.compose.BackHandler
import androidx.annotation.DrawableRes
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.ModalBottomSheetProperties
import androidx.compose.material3.SheetValue
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.error
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.SecureFlagPolicy
import com.openpickle.app.R
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.tabular
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/** 되돌릴 수 없는 일을 하기 전에 한 번 더 묻는 말과 버튼. */
internal class SheetConfirm(
    val question: String,
    val action: String,
    val enabled: Boolean,
    val onConfirm: () -> Unit,
    val onCancel: () -> Unit,
    /** 무엇을 두고 묻는지 알아볼 수 있게 질문 아래에 보이는 이름과 값. */
    val details: List<Pair<String, String>> = emptyList(),
)

/** 하단 버튼이 바뀐 뒤 같은 자리를 이어 누른 손가락을 무시하는 시간. */
private const val SWAP_GUARD_MS = 600L

/** 방금 나타난 단추를 이어 누른 손가락을 무시한다. TalkBack 은 터치로 누르지 않으므로 막히지 않는다. */
internal fun Modifier.ignoreTouch(ignoring: Boolean) = if (!ignoring) this else pointerInput(Unit) {
    awaitPointerEventScope {
        while (true) awaitPointerEvent(PointerEventPass.Initial).changes.forEach { it.consume() }
    }
}

/** 지금 열린 시트. 저장하는 중이거나 쓰던 글이 있으면([busy]) 알림을 눌러도 닫지 않는다. */
internal class OpenSheet {
    var busy = false
}

internal val LocalOpenSheet = staticCompositionLocalOf { OpenSheet() }

/** 시트가 열린 것으로 기억될 때까지 여는 횟수. 창의 높이가 0이면 몇 번을 열어도 그렇게 되지 않아 끝을 둔다. */
private const val OPEN_TRIES = 5

/** 폰을 가로로 든 것처럼 폭은 넓고 높이는 이보다 낮으면, 키보드가 떠도 쓰는 칸이 보이게 하단 액션을 본문 옆에 둔다. */
private const val LOW_MAX_DP = 480
private val SIDE_ACTIONS_WIDTH = 270.dp

/**
 * v3 시트 공통 셸: 본문은 스크롤하고 하단 액션은 고정한다. 폰을 가로로 들면 액션은 본문 옆에 있다. [confirm] 이 있으면 본문이 길어도 보이도록
 * 하단 액션 자리에서 묻고, 뒤로 가기는 시트를 닫지 않고 묻기만 그만둔다. 두 버튼 줄은 자리가 같으므로
 * 바뀐 직후의 터치는 무시한다. 접근성 동작은 막지 않는다. [unsaved] 는 닫으면 사라질 글이 있는지다.
 * 뒤로 가기와 하단의 닫기 버튼은 [onBack] 을, 바깥을 누르거나 끌어내리는 것은 [onDismiss] 를 부른다.
 *
 * material3 1.3.1은 뒤로 가기 허용 여부를 시트를 만들 때 읽은 값으로 굳힌다. 저장 중에만 닫기를
 * 막아야 하므로 시트 자체의 뒤로 가기는 끄고, 시트 창 안의 BackHandler가 현재 값을 확인한다.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun OpenPickleSheet(
    onDismiss: () -> Unit,
    onBack: () -> Unit = onDismiss,
    dismissible: Boolean = true,
    unsaved: Boolean = false,
    securePolicy: SecureFlagPolicy = SecureFlagPolicy.Inherit,
    confirm: SheetConfirm? = null,
    actions: @Composable RowScope.(close: () -> Unit) -> Unit,
    content: @Composable ColumnScope.() -> Unit,
) {
    val extras = LocalOpenPickleColors.current
    val scope = rememberCoroutineScope()
    val openSheet = LocalOpenSheet.current
    SideEffect { openSheet.busy = !dismissible || unsaved }
    DisposableEffect(openSheet) { onDispose { openSheet.busy = false } }
    val canDismiss by rememberUpdatedState(dismissible)
    val currentOnDismiss by rememberUpdatedState(onDismiss)
    val currentOnBack by rememberUpdatedState(onBack)
    // 닫기 시작했으면 그 뒤에 저장이 시작돼도 끝까지 닫는다. 그때 막으면 시트는 이미 화면 밖이라 빈 창만 앱을 덮는다.
    val confirmValueChange = remember {
        var closing = false
        val confirm = { value: SheetValue ->
            closing = value == SheetValue.Hidden && (closing || canDismiss)
            closing || value != SheetValue.Hidden
        }
        confirm
    }
    val sheetState = rememberModalBottomSheetState(
        skipPartiallyExpanded = true,
        confirmValueChange = confirmValueChange,
    )
    // material3 1.3.1은 시트가 막 다 열린 순간 내용의 높이가 바뀌면 시트를 닫힌 것으로 기억한다. 그러면 다음에
    // 내용이 바뀔 때 시트가 화면 밖으로 사라지고 빈 창만 앱을 덮으므로, 열린 것으로 기억하지 않았으면 다시 연다.
    // 그사이 사용자가 닫으면 show() 가 취소되어 여기도 끝난다.
    LaunchedEffect(sheetState) {
        snapshotFlow { sheetState.targetValue }.first { it != SheetValue.Hidden }
        repeat(OPEN_TRIES) { if (!sheetState.isVisible) sheetState.show() }
    }
    val low = LocalConfiguration.current.run { screenWidthDp >= WIDE_MIN_DP && screenHeightDp < LOW_MAX_DP }
    val close: () -> Unit = {
        if (canDismiss) {
            scope.launch { sheetState.hide() }.invokeOnCompletion { currentOnBack() }
        }
    }

    ModalBottomSheet(
        onDismissRequest = { currentOnDismiss() },
        // 키보드나 큰 글자로 시트가 길어져도 상태 표시줄 아래에서 멈춘다.
        modifier = Modifier.statusBarsPadding(),
        sheetState = sheetState,
        shape = RoundedCornerShape(topStart = 26.dp, topEnd = 26.dp),
        containerColor = extras.card,
        contentColor = MaterialTheme.colorScheme.onSurface,
        scrimColor = MaterialTheme.colorScheme.scrim,
        dragHandle = {
            Box(
                Modifier
                    .padding(top = if (low) 5.dp else 8.dp, bottom = if (low) 5.dp else 10.dp)
                    .size(width = 36.dp, height = 4.dp)
                    .background(extras.sheetHandle, CircleShape),
            )
        },
        properties = ModalBottomSheetProperties(
            securePolicy = securePolicy,
            shouldDismissOnBackPress = false,
        ),
    ) {
        BackHandler {
            if (confirm == null) close() else if (confirm.enabled) confirm.onCancel()
        }
        val asking = confirm != null
        var settled by remember { mutableStateOf(asking) }
        LaunchedEffect(asking) {
            delay(SWAP_GUARD_MS)
            settled = asking
        }
        val question = @Composable {
            if (confirm != null) {
                Column(
                    Modifier.padding(top = 14.dp).semantics(mergeDescendants = true) { liveRegion = LiveRegionMode.Polite },
                    verticalArrangement = Arrangement.spacedBy(3.dp),
                ) {
                    Text(confirm.question, style = MaterialTheme.typography.bodyMedium)
                    confirm.details.forEach { (label, value) ->
                        SheetValueRow(label, value, MaterialTheme.colorScheme.onSurface, maxLines = 3)
                    }
                }
            }
        }
        val buttons = @Composable {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .ignoreTouch(settled != asking)
                    .padding(top = if (low) 0.dp else 14.dp, bottom = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (confirm == null) {
                    actions(close)
                } else {
                    SecondaryButton("그만두기", confirm.onCancel, Modifier.weight(1f), confirm.enabled)
                    PrimaryButton(confirm.action, confirm.onConfirm, Modifier.weight(1.4f), confirm.enabled)
                }
            }
        }
        if (low) {
            Row(Modifier.padding(horizontal = 22.dp), Arrangement.spacedBy(16.dp), Alignment.Bottom) {
                Column(
                    Modifier
                        .weight(1f)
                        .verticalScroll(rememberScrollState())
                        .padding(bottom = 12.dp),
                    content = content,
                )
                Column(Modifier.width(SIDE_ACTIONS_WIDTH)) {
                    // 묻는 말이 길면 이것만 민다. 버튼은 늘 보인다.
                    Column(
                        Modifier
                            .weight(1f, fill = false)
                            .verticalScroll(rememberScrollState()),
                    ) {
                        question()
                        if (asking) Spacer(Modifier.height(14.dp))
                    }
                    buttons()
                }
            }
        } else {
            Column(Modifier.padding(horizontal = 22.dp)) {
                Column(
                    Modifier
                        .weight(1f, fill = false)
                        .verticalScroll(rememberScrollState()),
                    content = content,
                )
                question()
                buttons()
            }
        }
    }
}

@Composable
internal fun SheetTitle(title: String, modifier: Modifier = Modifier) {
    Text(title, style = MaterialTheme.typography.titleLarge, modifier = modifier.semantics { heading() })
}

@Composable
internal fun PrimaryButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    val extras = LocalOpenPickleColors.current
    ActionButton(text, onClick, modifier, enabled, container = extras.cta, contentColor = extras.onCta)
}

@Composable
internal fun SecondaryButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    ActionButton(
        text, onClick, modifier, enabled,
        container = LocalOpenPickleColors.current.surfaceSubtle,
        contentColor = MaterialTheme.colorScheme.onSurface,
    )
}

@Composable
private fun ActionButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier,
    enabled: Boolean,
    container: Color,
    contentColor: Color,
) {
    Button(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.height(46.dp),
        shape = MaterialTheme.shapes.medium,
        colors = ButtonDefaults.buttonColors(
            containerColor = container,
            contentColor = contentColor,
            disabledContainerColor = container.copy(alpha = 0.38f),
            disabledContentColor = contentColor.copy(alpha = 0.55f),
        ),
        elevation = null,
        contentPadding = PaddingValues(horizontal = 12.dp),
    ) {
        Text(text, style = MaterialTheme.typography.labelLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** 화면에 보이는 크기는 작아도 터치 영역은 48dp를 유지하는 텍스트 버튼. */
@Composable
internal fun PlainTextButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    Box(
        modifier = modifier
            .heightIn(min = 48.dp)
            .clip(MaterialTheme.shapes.medium)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = 10.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text,
            style = MaterialTheme.typography.labelLarge,
            color = MaterialTheme.colorScheme.onSurface.copy(alpha = if (enabled) 1f else 0.38f),
        )
    }
}

/**
 * 라벨·입력칸·힌트를 한 입력 요소로 묶어 TalkBack이 함께 읽게 한다.
 * 값은 저장하지 않으며, 호출하는 쪽의 상태만 그대로 표시한다.
 */
@Composable
internal fun SheetField(
    value: String,
    onValueChange: (String) -> Unit,
    label: String,
    modifier: Modifier = Modifier,
    placeholder: String? = null,
    hint: String? = null,
    isError: Boolean = false,
    enabled: Boolean = true,
    singleLine: Boolean = true,
    minLines: Int = 1,
    labelLines: Int = Int.MAX_VALUE,
    visualTransformation: VisualTransformation = VisualTransformation.None,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default,
    trailing: (@Composable () -> Unit)? = null,
) {
    val extras = LocalOpenPickleColors.current
    val scheme = MaterialTheme.colorScheme
    val interactions = remember { MutableInteractionSource() }
    val focused by interactions.collectIsFocusedAsState()
    BasicTextField(
        value = value,
        onValueChange = onValueChange,
        modifier = modifier
            .fillMaxWidth()
            .semantics { if (isError) error(hint ?: label) },
        enabled = enabled,
        singleLine = singleLine,
        minLines = minLines,
        textStyle = MaterialTheme.typography.bodyMedium.copy(color = scheme.onSurface),
        cursorBrush = SolidColor(scheme.onSurface),
        visualTransformation = visualTransformation,
        keyboardOptions = keyboardOptions,
        interactionSource = interactions,
        decorationBox = { innerTextField ->
            Column(Modifier.alpha(if (enabled) 1f else 0.5f)) {
                Text(
                    label,
                    style = MaterialTheme.typography.labelMedium,
                    color = scheme.onSurfaceVariant,
                    maxLines = labelLines,
                    overflow = TextOverflow.Ellipsis,
                )
                Row(
                    modifier = Modifier
                        .padding(top = 5.dp)
                        .fillMaxWidth()
                        .heightIn(min = 44.dp)
                        .border(
                            1.dp,
                            when {
                                isError -> scheme.error
                                focused -> scheme.onSurface
                                else -> extras.hairline
                            },
                            MaterialTheme.shapes.medium,
                        )
                        .padding(
                            start = 13.dp,
                            end = if (trailing == null) 13.dp else 0.dp,
                            top = if (singleLine) 0.dp else 11.dp,
                            bottom = if (singleLine) 0.dp else 11.dp,
                        ),
                    verticalAlignment = if (singleLine) Alignment.CenterVertically else Alignment.Top,
                ) {
                    Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
                        if (value.isEmpty() && placeholder != null) {
                            Text(
                                placeholder,
                                style = MaterialTheme.typography.bodyMedium,
                                color = extras.inkTertiary,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                        innerTextField()
                    }
                    trailing?.invoke()
                }
                hint?.let {
                    Text(
                        it,
                        modifier = Modifier.padding(top = 6.dp),
                        style = MaterialTheme.typography.bodySmall,
                        color = if (isError) scheme.error else extras.inkTertiary,
                    )
                }
            }
        },
    )
}

/** 채팅을 모두 덮는 화면에서, 가려진 채 기다리는 카드를 알린다. 직접 확인, 로그인, 결제 카드는 채팅으로만 돌아가면 보인다. */
@Composable
internal fun WaitingRows(
    approval: Boolean, handover: Boolean, login: Boolean, payment: Boolean, onApproval: () -> Unit, onClose: () -> Unit,
) {
    if (approval) SheetLinkRow(R.drawable.ic_shield, "승인을 기다리는 일이 있습니다", onApproval)
    if (handover) SheetLinkRow(R.drawable.ic_shield, "직접 확인을 기다리는 일이 있습니다", onClose)
    if (login) SheetLinkRow(R.drawable.ic_lock, "로그인을 기다리는 일이 있습니다", onClose)
    if (payment) SheetLinkRow(R.drawable.ic_lock, "카드 정보를 기다리는 일이 있습니다", onClose)
}

/** 구분선 사이에 놓는 48dp 이동 행. [hint] 는 무엇이 있는 곳인지, [status] 는 지금 어떤지다. */
@Composable
internal fun SheetLinkRow(
    @DrawableRes icon: Int,
    text: String,
    onClick: () -> Unit,
    hint: String? = null,
    status: String? = null,
    enabled: Boolean = true,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 48.dp)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(painterResource(icon), null, Modifier.size(17.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.width(10.dp))
        Column(Modifier.weight(1f).padding(vertical = if (hint == null) 0.dp else 8.dp)) {
            Text(text, style = MaterialTheme.typography.bodyMedium)
            hint?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        status?.let {
            Text(
                it,
                Modifier.padding(start = 10.dp, end = 4.dp),
                style = MaterialTheme.typography.bodySmall.tabular(),
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Icon(
            painterResource(R.drawable.ic_chevron_right), null, Modifier.size(16.dp),
            tint = LocalOpenPickleColors.current.minor,
        )
    }
}

/** 의미색은 글자에만 쓰고 배경은 항상 무채색으로 둔다. */
@Composable
internal fun Notice(text: String, color: Color, modifier: Modifier = Modifier) {
    Text(
        text,
        modifier = modifier
            .fillMaxWidth()
            .background(LocalOpenPickleColors.current.surfaceSubtle, MaterialTheme.shapes.medium)
            .padding(horizontal = 12.dp, vertical = 9.dp),
        style = MaterialTheme.typography.bodySmall.copy(lineHeight = 17.sp),
        color = color,
    )
}

@Composable
internal fun IconAction(
    @DrawableRes icon: Int,
    contentDescription: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Box(
        modifier = modifier
            .size(48.dp)
            .clip(CircleShape)
            .clickable(role = Role.Button, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            painterResource(icon), contentDescription, Modifier.size(20.dp),
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

/** 저장 결과나 실패한 이유. 화면 밖이면 보이는 곳까지 스크롤하고, 화면 읽기 프로그램도 바로 읽는다. */
@Composable
internal fun SheetNotice(text: String, isError: Boolean, modifier: Modifier = Modifier) = Notice(
    text,
    if (isError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
    modifier.bringIntoViewOnce(text).semantics { liveRegion = LiveRegionMode.Polite },
)

/** 나타날 때와 [key] 가 바뀔 때 한 번 보이는 곳으로 스크롤한다. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
internal fun Modifier.bringIntoViewOnce(key: Any? = Unit): Modifier {
    val requester = remember { BringIntoViewRequester() }
    LaunchedEffect(key) {
        withFrameNanos {} // 자리를 잡은 뒤에 스크롤한다.
        requester.bringIntoView()
    }
    return bringIntoViewRequester(requester)
}

/** 목록이나 내용 대신 보이는 한 줄 안내. */
@Composable
internal fun SheetMessage(text: String, @DrawableRes icon: Int = R.drawable.ic_alert_circle) {
    Row(
        modifier = Modifier.padding(vertical = 18.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(painterResource(icon), null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(text, style = MaterialTheme.typography.bodyMedium)
    }
}

/** 서버의 답을 기다리는 동안 보이는 움직이지 않는 자리. */
@Composable
internal fun SheetSkeleton(description: String, rows: Int = 3) {
    val block = LocalOpenPickleColors.current.userBubble
    Column(Modifier.fillMaxWidth().semantics { contentDescription = description }) {
        repeat(rows) {
            Column(Modifier.padding(vertical = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Spacer(Modifier.fillMaxWidth(0.6f).height(12.dp).background(block, MaterialTheme.shapes.small))
                Spacer(Modifier.fillMaxWidth(0.4f).height(12.dp).background(block, MaterialTheme.shapes.small))
            }
        }
    }
}

/** 이름과 값 한 줄. */
@Composable
internal fun SheetValueRow(
    label: String,
    value: String,
    color: Color,
    emphasized: Boolean = false,
    maxLines: Int = Int.MAX_VALUE,
) {
    Row {
        Text(
            label,
            modifier = Modifier.widthIn(min = 64.dp).padding(end = 8.dp).alignByBaseline(),
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
        Text(
            value,
            modifier = Modifier.weight(1f).alignByBaseline(),
            style = MaterialTheme.typography.bodyMedium.tabular(),
            fontWeight = if (emphasized) FontWeight.SemiBold else FontWeight.Normal,
            color = color,
            maxLines = maxLines,
            overflow = TextOverflow.Ellipsis,
        )
    }
}
