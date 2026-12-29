package com.openpickle.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.SecureFlagPolicy
import com.openpickle.app.R
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.LoginClient
import com.openpickle.app.data.LoginEventData
import com.openpickle.app.data.LoginReply
import com.openpickle.app.data.LoginRequest
import com.openpickle.app.data.RuntimeJson
import com.openpickle.app.data.TOTP
import com.openpickle.app.data.VaultItemKind
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.io.IOException
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement

private const val ENDED = "시간이 지났거나 이미 끝난 로그인 카드입니다."
private const val CARD_ENDED = "시간이 지났거나 이미 끝난 카드 저장입니다."
private const val NOT_OPENED = "로그인 카드를 불러오지 못했습니다. 앱을 나갔다가 다시 열어 주세요."

/** 폰을 돌려 누른 화면이 없어진 뒤에 알리지 못한 까닭. 새로 만든 화면이 보이게 앱에 하나만 둔다. */
private val lost = mutableStateMapOf<Pair<ConnectionSettings, String>, String>()

private val LoginRequest.ended get() = if (isCard) CARD_ENDED else ENDED

/** 로그인이나 결제 카드를 기다리는 카드들과 지금 연 카드. 끝난 것은 [onStatus] 로 한 번만 알린다. */
@Stable
internal class LoginCards(
    val client: LoginClient,
    private val openedId: MutableState<String?>,
    private val onStatus: (String) -> Unit,
    /** 직접 로그인하겠다고 했으면 [direct] 다. 그 태스크가 곧 화면을 넘긴다. 다른 것을 골랐거나 알리지 못했으면 아니다. */
    private val onDirect: (taskId: String?, direct: Boolean) -> Unit = { _, _ -> },
) {
    var waiting by mutableStateOf(emptyList<LoginRequest>())
        private set

    val opened: LoginRequest? get() = waiting.firstOrNull { it.id == openedId.value }

    /** 연 카드가 아직 목록에 없다. 화면을 새로 만든 뒤 목록을 받기 전에 그렇다. */
    val opening: Boolean get() = openedId.value != null && opened == null

    /** 연 카드를 닫은 뒤에 열 것. */
    private var next: String? = null

    /**
     * 알림에서 왔으면 아직 모르는 [id] 일 수 있다. 그때는 [sync] 로 확인되면 열린다.
     * [writing] 이면 다른 카드에 쓰던 글을 잃지 않게, 그것을 닫은 뒤에 연다.
     */
    fun open(id: String, writing: Boolean = false) {
        if (writing && opened != null && opened?.id != id) next = id else openedId.value = id
    }

    fun close() {
        openedId.value = next
        next = null
    }

    /** 앱을 다시 열거나 다시 연결했을 때 놓친 것을 맞춘다. 확인하지 못하면 알던 것을 그대로 둔다. */
    suspend fun sync() {
        do {
            val known = waiting
            val listed = try {
                client.waiting()
            } catch (_: IOException) {
                if (openedId.value != null && opened == null) {
                    close()
                    onStatus(NOT_OPENED)
                }
                return
            }
            // 읽는 사이 이벤트로 바뀌었으면 늦은 목록으로 덮지 않고 다시 읽는다.
            val current = waiting === known
            if (current) {
                waiting = listed
                if (listed.none { it.id == next }) next = null
                if (openedId.value != null && opened == null) {
                    close()
                    onStatus(ENDED)
                }
            }
        } while (!current)
    }

    /** `vault.login.*` 이벤트의 data. */
    fun onEvent(data: JsonObject?) {
        val event = data?.let { runCatching { RuntimeJson.decodeFromJsonElement<LoginEventData>(it) }.getOrNull() }
        if (event != null) update(event.login)
    }

    fun update(login: LoginRequest) {
        if (login.waiting) {
            waiting = waiting.filter { it.id != login.id } + login
            return
        }
        remove(
            login.id,
            if (login.isCard) when (login.status) {
                "saved" -> if (login.logIn) "볼트에 저장했습니다. 비서가 칸에 넣습니다." else "볼트에 저장했습니다. 비서가 이어서 합니다."
                "direct" -> "직접 적을 화면을 준비하고 있습니다."
                "canceled" -> "카드를 저장하지 않기로 했습니다."
                "expired" -> "카드를 적을 시간이 지났습니다."
                else -> CARD_ENDED
            } else when (login.status) {
                "saved" -> if (login.logIn) "볼트에 저장했습니다. 비서가 로그인합니다." else "볼트에 저장했습니다. 비서가 이어서 합니다."
                "direct" -> "직접 로그인할 화면을 준비하고 있습니다."
                "canceled" -> "로그인하지 않기로 했습니다."
                "expired" -> "로그인을 적을 시간이 지났습니다."
                else -> ENDED
            },
        )
    }

    /** 스스로 다시 보내지 않는다. 끝나지 않았으면 그 까닭을 돌려준다. */
    suspend fun save(
        login: LoginRequest, username: String, password: String, logIn: Boolean, site: String? = null, key: String = "",
    ): String? = saving(login) { client.save(login.id, username, password, logIn, site, key) }

    /** 결제 카드의 값([fields])을 저장한다. [fill] 이면 비서가 칸에도 넣는다. */
    suspend fun saveCard(login: LoginRequest, fields: Map<String, String>, fill: Boolean): String? =
        saving(login) { client.saveCard(login.id, fields, fill) }

    private suspend fun saving(login: LoginRequest, send: suspend () -> LoginReply): String? {
        choose(login, direct = false)
        return settle(login, send(), untold = "저장됐는지 확인하지 못했습니다. 다시 눌러도 한 번만 저장합니다.")
    }

    /** 답이 오기 전에 이벤트로 시트가 닫히거나 폰을 돌려도 끝까지 알린다. 그때도 화면이 열리게 [onDirect] 는 보내기 전에 부른다. */
    suspend fun finish(login: LoginRequest, direct: Boolean): String? {
        val caller = currentCoroutineContext().job
        return withContext(NonCancellable) {
            choose(login, direct)
            val problem = settle(login, client.finish(login.id, direct), untold = "알리지 못했습니다. 다시 눌러 주세요.")
            if (problem != null) {
                onDirect(login.taskId, false)
                if (!caller.isActive && waiting.any { it.id == login.id }) lost[client.settings to login.id] = problem
            }
            problem
        }
    }

    private fun choose(login: LoginRequest, direct: Boolean) {
        lost -= client.settings to login.id
        onDirect(login.taskId, direct)
    }

    /** 폰을 돌리기 전에 누른 것을 알리지 못했으면 그 까닭이다. */
    fun problem(login: LoginRequest): String? = lost[client.settings to login.id]

    private fun settle(login: LoginRequest, reply: LoginReply, untold: String): String? {
        when (reply) {
            is LoginReply.Ok -> update(reply.login)
            LoginReply.Ended -> remove(login.id, login.ended)
            LoginReply.SignInRequired -> return "서버 연결 인증을 확인하세요."
            LoginReply.InsecureConnection -> return "HTTPS 서버 연결이 필요합니다."
            is LoginReply.Rejected -> return reply.message ?: "저장하지 못했습니다. 적은 값을 확인하세요."
            LoginReply.Unconfirmed -> return untold
        }
        return null
    }

    private fun remove(id: String, text: String) {
        // 이벤트와 답이 함께 오면 한 번만 알린다.
        if (waiting.none { it.id == id } && openedId.value != id) return
        waiting = waiting.filter { it.id != id }
        if (next == id) next = null
        if (openedId.value == id) close()
        onStatus(text)
    }
}

@Composable
internal fun rememberLoginCards(
    client: LoginClient,
    onStatus: (String) -> Unit,
    onDirect: (taskId: String?, direct: Boolean) -> Unit,
): LoginCards {
    val opened = rememberSaveable { mutableStateOf<String?>(null) }
    return remember(client) { LoginCards(client, opened, onStatus, onDirect) }
}

/** 입력창 위에 놓는 카드. 여럿이면 먼저 온 것부터 하나씩 보인다. */
@Composable
internal fun LoginCardRow(logins: LoginCards, onProblem: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    var canceling by remember { mutableStateOf<String?>(null) }
    val login = logins.waiting.firstOrNull() ?: return
    val lost = logins.problem(login)
    LaunchedEffect(lost) { if (lost != null) onProblem(lost) }
    LoginCard(
        login = login,
        remaining = remainingTime(login.expiresAt),
        others = logins.waiting.size - 1,
        canceling = canceling == login.id,
        onOpen = { logins.open(login.id) },
        onCancel = {
            canceling = login.id
            scope.launch {
                logins.finish(login, direct = false)?.let(onProblem)
                canceling = null
            }
        },
    )
}

@Composable
internal fun LoginCard(
    login: LoginRequest,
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
            Icon(painterResource(R.drawable.ic_lock), null, Modifier.size(13.dp), tint = quiet)
            Text(
                when {
                    login.isCard -> if (login.itemLabel != null) CARD_WORDS.fix else "카드 정보 필요"
                    login.itemLabel != null -> LOGIN_WORDS.fix
                    login.site == null -> LOGIN_WORDS.title
                    else -> "로그인 필요"
                },
                Modifier.weight(1f).padding(horizontal = 5.dp).semantics { liveRegion = LiveRegionMode.Polite },
                style = MaterialTheme.typography.labelSmall,
                fontWeight = FontWeight.SemiBold,
                color = quiet,
            )
            RemainingTime(remaining)
        }
        SiteLines(login, Modifier.padding(top = 4.dp))
        NoGoogleLogin(login)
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
            PrimaryButton(if (login.isCard) "카드 적기" else "로그인 적기", onOpen, Modifier.weight(1f), !canceling && remaining != null)
        }
    }
}

/** 사이트와 지금 열린 주소. rn 과 m, l 과 1 이 달라 보이도록 글자마다 폭이 같은 글꼴로 적는다. */
@Composable
private fun SiteLines(login: LoginRequest, modifier: Modifier = Modifier) = Column(modifier) {
    if (login.site == null) {
        Text("어느 사이트의 로그인인지도 적어 주세요", style = MaterialTheme.typography.titleMedium)
        return@Column
    }
    val mono = FontFamily.Monospace
    Text(login.site, style = MaterialTheme.typography.titleMedium.copy(fontFamily = mono))
    if (login.host != login.site) {
        Text(
            "지금 열린 주소 ${login.host}",
            Modifier.padding(top = 2.dp),
            style = MaterialTheme.typography.bodySmall.copy(fontFamily = mono),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
    login.caution?.let { Notice(it, MaterialTheme.colorScheme.error, Modifier.padding(top = 8.dp)) }
}

/** Google 은 서버의 브라우저에서 로그인을 막는다. 다른 사이트에 Google 계정으로 들어가던 사용자가 헛걸음하지 않게 한다. 글은 서버가 적는다. */
@Composable
private fun NoGoogleLogin(login: LoginRequest) {
    if (login.note.isEmpty()) return
    Text(
        login.note,
        Modifier.padding(top = 4.dp),
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

/** 연 로그인이나 결제 카드. 연 것이 없으면 아무것도 그리지 않는다. */
@Composable
internal fun LoginSheet(logins: LoginCards) {
    val login = logins.opened ?: return
    key(login.id) { if (login.isCard) CardInput(login, logins) else LoginInput(login, logins) }
}

@Composable
private fun LoginInput(login: LoginRequest, logins: LoginCards) {
    // 저장된 화면 상태에 비밀이 남지 않게 rememberSaveable 을 쓰지 않는다.
    var site by remember { mutableStateOf("") }
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var key by remember { mutableStateOf("") }
    val fixing = login.itemLabel != null
    SaveSheet(
        login, logins,
        words = LOGIN_WORDS,
        unsaved = site.isNotEmpty() || username.isNotEmpty() || password.isNotEmpty() || key.isNotEmpty(),
        filled = password.isNotEmpty() && (fixing || username.isNotBlank()) && (login.site != null || site.isNotBlank()),
        save = { logIn ->
            logins.save(login, username.trim(), password, logIn, site.trim().takeIf { login.site == null }, key.trim())
        },
        // 저장해 둔 키가 있으면 서버가 이미 적었다.
        also = "이어서 인증번호를 물으면 이 키로 만든 인증 앱 코드도 넣습니다"
            .takeIf { key.isNotBlank() && login.action?.contains(TOTP.used) == false },
    ) { open ->
        if (login.site == null) {
            SheetField(
                value = site,
                onValueChange = { site = it.take(2_000) },
                label = "사이트 주소",
                modifier = noClipboardWrites,
                placeholder = "github.com",
                enabled = open,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
            )
        }
        SecretField(
            username, { username = it }, "아이디 또는 이메일", open,
            hint = if (fixing) "비워 두면 저장해 둔 아이디를 그대로 씁니다" else null,
        )
        SecretField(password, { password = it }, "비밀번호", open)
        TotpKeyField(key, { key = it }, open)
    }
}

/** 결제 카드의 번호와 유효기간을 적는 시트. CVC 는 묻지 않는다. */
@Composable
private fun CardInput(login: LoginRequest, logins: LoginCards) {
    // 저장된 화면 상태에 비밀이 남지 않게 rememberSaveable 을 쓰지 않는다.
    var fields by remember { mutableStateOf(emptyMap<String, String>()) }
    val fixing = login.itemLabel != null
    val written = fields.filterValues { it.isNotBlank() }
    val looksWrong = cardNumberLooksWrong(fields["number"].orEmpty())
    SaveSheet(
        login, logins,
        words = CARD_WORDS,
        unsaved = fields.values.any { it.isNotEmpty() },
        filled = if (fixing) written.isNotEmpty() else VaultItemKind.Card.fields.all { !it.required || it.name in written },
        save = { fill -> logins.saveCard(login, written.mapValues { it.value.trim() }, fill) },
    ) { open ->
        @Composable
        fun field(name: String, modifier: Modifier = Modifier, hint: String? = null) {
            val field = VaultItemKind.Card.fields.first { it.name == name }
            SecretField(
                fields[name].orEmpty(), { fields = fields + (name to it) },
                field.label + if (field.required || fixing) "" else " (선택)",
                open, modifier, hint, if (name == "holder") KeyboardType.Password else KeyboardType.NumberPassword,
            )
        }
        if (fixing) {
            Text(
                "바꿀 값만 적으세요. 비워 두면 저장해 둔 값을 그대로 씁니다.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        field("number", hint = if (looksWrong) "잘못 적은 숫자가 있는 것 같습니다. 한 번 더 확인해 주세요" else null)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            field("exp_month", Modifier.weight(1f))
            field("exp_year", Modifier.weight(1f))
        }
        field("holder")
    }
}

/**
 * 다 적은 카드 번호의 검사 숫자가 맞지 않는지. 번호가 가려져 있어 잘못 적어도 보이지 않는다.
 * 국내 전용 카드가 모두 지키는지 알 수 없어 알리기만 하고 막지 않는다.
 */
internal fun cardNumberLooksWrong(text: String): Boolean {
    val digits = text.filter(Char::isDigit)
    val amex = digits.length == 15 && (digits.startsWith("34") || digits.startsWith("37"))
    if (digits.length < 16 && !amex) return false
    val sum = digits.reversed().mapIndexed { place, digit ->
        val number = digit.digitToInt() * (1 + place % 2)
        number / 10 + number % 10
    }.sum()
    return sum % 10 != 0
}

/** 값을 가려 적는 칸. 복사하지 못한다. */
@Composable
private fun SecretField(
    value: String,
    onValueChange: (String) -> Unit,
    label: String,
    enabled: Boolean,
    modifier: Modifier = Modifier,
    hint: String? = null,
    keyboard: KeyboardType = KeyboardType.Password,
) = SheetField(
    value = value,
    onValueChange = { onValueChange(it.take(8_000)) },
    label = label,
    modifier = modifier.then(noClipboardWrites),
    hint = hint,
    enabled = enabled,
    visualTransformation = PasswordVisualTransformation(),
    keyboardOptions = KeyboardOptions(keyboardType = keyboard, autoCorrectEnabled = false),
)

/** 로그인과 결제 카드가 함께 쓰는 시트. [save] 는 끝나지 않았으면 그 까닭을 돌려준다. [also] 는 바로 할 일에 이어지는 일이다. */
@Composable
private fun SaveSheet(
    login: LoginRequest,
    logins: LoginCards,
    words: Words,
    unsaved: Boolean,
    filled: Boolean,
    save: suspend (now: Boolean) -> String?,
    also: String? = null,
    fields: @Composable (open: Boolean) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var sending by remember { mutableStateOf<String?>(null) }
    var problem by remember { mutableStateOf<String?>(null) }
    val remaining = remainingTime(login.expiresAt)
    val open = sending == null && remaining != null && logins.client.secure

    fun send(what: String, request: suspend () -> String?) {
        if (sending != null) return
        sending = what
        problem = null
        scope.launch {
            try {
                problem = request()
            } finally {
                sending = null
            }
        }
    }

    OpenPickleSheet(
        onDismiss = logins::close,
        dismissible = sending == null,
        unsaved = unsaved,
        securePolicy = SecureFlagPolicy.SecureOn,
        actions = { close ->
            val now = login.action != null
            val button = if (now) words.now else SAVE_ONLY
            SecondaryButton("닫기", close, Modifier.weight(1f), sending == null)
            PrimaryButton(label(button, sending), { send(button) { save(now) } }, Modifier.weight(1.45f), open && filled)
        },
    ) {
        // 시트는 창이 따로라 입력 칸이 있는 곳에서 복사와 붙여넣기를 막는다.
        WithoutClipboard {
            Column {
                SecureCaption()
                SheetTitle(if (login.itemLabel != null) words.fix else words.title, Modifier.padding(top = 4.dp))
                SiteLines(login, Modifier.padding(top = 8.dp))
                Text(
                    "이 사이트에서만 쓸 수 있게 서버의 볼트에 암호화해 저장합니다. 비서는 값을 보지 못합니다.${words.more}",
                    Modifier.padding(top = 8.dp),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                NoGoogleLogin(login)
                when {
                    !logins.client.secure -> Notice(
                        "서버를 HTTPS로 설정해야 저장할 수 있습니다.", MaterialTheme.colorScheme.error, Modifier.padding(top = 8.dp),
                    )
                    remaining == null -> Notice(login.ended, MaterialTheme.colorScheme.error, Modifier.padding(top = 8.dp))
                }
                Column(Modifier.padding(top = 14.dp), verticalArrangement = Arrangement.spacedBy(11.dp)) {
                    fields(open)
                    Text(
                        login.action?.let { "${words.pressing} 누르면 저장한 뒤 바로 $it${also?.let { ". $it" }.orEmpty()}" }
                            ?: "저장만 합니다. 칸에 넣기 전에 승인 카드로 다시 묻습니다.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    (problem ?: logins.problem(login).takeIf { sending == null })?.let { SheetNotice(it, isError = true) }
                }
                Column(Modifier.padding(top = 4.dp).offset(x = (-10).dp)) {
                    if (login.action != null) {
                        PlainTextButton(label(SAVE_ONLY, sending), { send(SAVE_ONLY) { save(false) } }, enabled = open && filled)
                    }
                    // 사이트가 비어 있으면 열어 둔 화면도 없다.
                    if (login.site != null) {
                        PlainTextButton(
                            if (sending == words.direct) "알리는 중…" else words.direct,
                            { send(words.direct) { logins.finish(login, direct = true) } },
                            enabled = sending == null && remaining != null,
                        )
                    }
                }
            }
        }
    }
}

/** 저장할 것마다 다른 말. [pressing] 은 [now] 단추를 가리키는 말이다. */
private class Words(
    val title: String, val fix: String, val now: String, val pressing: String, val direct: String, val more: String = "",
)

private val LOGIN_WORDS = Words(
    "로그인 저장", "저장한 로그인 고치기", "저장하고 로그인", "'저장하고 로그인'을", "저장하지 않고 직접 로그인",
)
private val CARD_WORDS = Words(
    "카드 저장", "저장한 카드 고치기", "저장하고 넣기", "'저장하고 넣기'를", "저장하지 않고 직접 적기",
    " CVC는 저장하지 않으니 결제할 때 직접 적어 주세요.",
)
private const val SAVE_ONLY = "저장만 하기"

private fun label(button: String, sending: String?) = if (sending == button) "저장 중…" else button
