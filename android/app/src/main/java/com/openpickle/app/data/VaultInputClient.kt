package com.openpickle.app.data

import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okio.BufferedSink
import java.io.IOException
import kotlin.coroutines.resume

/** [used] 는 사이트에 넣은 기록에서 부르는 이름이다. */
internal data class VaultField(val name: String, val label: String, val required: Boolean = true, val used: String = label)

/** 인증 앱 설정 키. 사이트에는 키가 아니라 그때의 코드를 넣는다. */
internal val TOTP = VaultField("totp", "인증 앱 설정 키", required = false, used = "인증 앱 코드")

internal enum class VaultItemKind(val apiName: String, val label: String, val fields: List<VaultField>) {
    Login("login", "웹 로그인", listOf(VaultField("username", "로그인 ID"), VaultField("password", "비밀번호"), TOTP)),
    Card("card", "카드", listOf(VaultField("number", "카드 번호"), VaultField("exp_month", "만료 월"),
        VaultField("exp_year", "만료 연도"), VaultField("holder", "카드 명의", required = false))),
    Address("address", "주소", listOf(VaultField("name", "받는 사람"), VaultField("line1", "주소"),
        VaultField("line2", "상세 주소", required = false), VaultField("city", "도시", required = false),
        VaultField("region", "지역", required = false), VaultField("postal_code", "우편번호", required = false),
        VaultField("country", "국가", required = false), VaultField("phone", "전화번호", required = false))),
    Secret("secret", "비밀 키", listOf(VaultField("value", "비밀 키 값"))),
}

@Serializable
internal class VaultItemInput private constructor(
    val label: String,
    val kind: String,
    val domains: List<String>,
    private val fields: Map<String, String>,
) {
    override fun toString(): String = "VaultItemInput(redacted)"

    companion object {
        fun create(kind: VaultItemKind, label: String, hosts: String, fields: Map<String, String>): VaultItemInput? {
            val title = label.trim()
            if (title.length !in 1..100) return null
            val domains = parseVaultDomains(hosts) ?: return null
            val recognized = kind.fields.associateBy { it.name }
            if (fields.keys.any { it !in recognized }) return null
            if (kind.fields.any { it.required && fields[it.name].isNullOrBlank() }) return null
            if (fields.values.any { it.length > 8_000 }) return null
            return VaultItemInput(title, kind.apiName, domains, fields.filterValues { it.isNotBlank() })
        }
    }
}

/** 저장한 항목에서 바꿀 값과 지울 선택 값([remove]). 비워 둔 것은 보내지 않아 그대로 남는다. */
@Serializable
internal class VaultItemChange private constructor(
    private val fields: Map<String, String>,
    private val remove: Set<String> = emptySet(),
) {
    override fun toString(): String = "VaultItemChange(redacted)"

    companion object {
        fun create(kind: VaultItemKind, fields: Map<String, String>, remove: Set<String> = emptySet()): VaultItemChange? {
            val known = kind.fields.map { it.name }
            val written = fields.filterValues { it.isNotBlank() }
            if (written.isEmpty() && remove.isEmpty()) return null
            if (written.any { (name, value) -> name !in known || value.length > 8_000 }) return null
            return VaultItemChange(written, remove)
        }
    }
}

private val hostLabel = Regex("[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")

internal fun parseVaultDomains(text: String): List<String>? {
    val domains = text.split(',', '\n').map { it.trim() }.filter { it.isNotEmpty() }
    if (domains.size !in 1..20 || domains.any { host ->
            host.length > 253 || host.split('.').any { !hostLabel.matches(it) }
        }) return null
    return domains.map { it.lowercase() }.distinct()
}

internal fun vaultItemsEndpoint(runtimeUrl: String): HttpUrl? {
    val url = runtimeUrl.toHttpUrlOrNull() ?: return null
    if (!url.isHttps || url.username.isNotEmpty() || url.password.isNotEmpty() || url.query != null || url.fragment != null) return null
    return url.newBuilder().encodedPath(url.encodedPath.trimEnd('/') + "/api/v1/vault/items").build()
}

internal enum class VaultSave {
    Saved, SignInRequired, Invalid, Unavailable, Unconfirmed,

    /** 고치려던 항목이 이미 지워졌다. */
    Gone,

    /** 인증 앱 설정 키로 읽을 수 없는 값이라 서버가 저장하지 않았다. */
    WrongKey,
}

/** 고친 항목의 이름표가 돌아와야만 고쳤다고 한다. */
internal fun classifyVaultUpdate(status: Int, body: String, id: String): VaultSave = when (status) {
    200 -> {
        val changed = runCatching { Json.parseToJsonElement(body) as? JsonObject }.getOrNull()
        if ((changed?.get("id") as? JsonPrimitive)?.content == id) VaultSave.Saved else VaultSave.Unconfirmed
    }
    201 -> VaultSave.Unconfirmed
    404 -> VaultSave.Gone
    405 -> VaultSave.Unavailable
    else -> classifyVaultSave(status, body)
}

internal fun classifyVaultSave(status: Int, body: String = "", expectedKind: String = ""): VaultSave {
    val data = if (status in RECEIPTS) runCatching { Json.parseToJsonElement(body) as? JsonObject }.getOrNull() else null
    fun field(obj: JsonObject?, name: String) = (obj?.get(name) as? JsonPrimitive)?.content
    return when (status) {
        201 -> if (field(data, "id")?.startsWith("vlt_") == true && field(data, "kind") == expectedKind) VaultSave.Saved else VaultSave.Unconfirmed
        401, 403 -> VaultSave.SignInRequired
        400, 422 -> if (isWrongKey(data)) VaultSave.WrongKey else VaultSave.Invalid
        404 -> VaultSave.Unavailable
        503 -> if (field(data, "code") == "vault_disabled" || field(data, "detail") == "vault_disabled" ||
            field(data?.get("detail") as? JsonObject, "code") == "vault_disabled" ||
            field(data?.get("error") as? JsonObject, "code") == "vault_disabled") VaultSave.Unavailable else VaultSave.Unconfirmed
        else -> VaultSave.Unconfirmed
    }
}

private fun isWrongKey(data: JsonObject?): Boolean = runCatching {
    val errors = data!!.getValue("error").jsonObject.getValue("details").jsonObject.getValue("errors").jsonArray
    errors.any { it.jsonObject["type"] == JsonPrimitive("totp_key") }
}.getOrDefault(false)

private val JSON = "application/json; charset=utf-8".toMediaType()

/** 본문을 읽어야 결과를 아는 응답. */
private val RECEIPTS = setOf(200, 201, 422, 503)

/** A distinct, explicit channel. Never sends through chat and never copies a value into an error. */
internal class VaultInputClient(
    runtimeUrl: String,
    private val apiToken: String,
    client: OkHttpClient = OkHttpClient(),
) {
    private val endpoint = vaultItemsEndpoint(runtimeUrl)
    val host: String? = endpoint?.host
    private val http = client.newBuilder()
        .retryOnConnectionFailure(false)
        .freshConnections()
        .followRedirects(false)
        .build()

    suspend fun save(item: VaultItemInput): VaultSave =
        send("POST", endpoint, Json.encodeToString(item)) { code, body -> classifyVaultSave(code, body, item.kind) }

    /** 적은 필드만 바꾼다. 이름과 허용 호스트는 그대로다. */
    suspend fun update(id: String, change: VaultItemChange): VaultSave {
        val item = endpoint?.newBuilder()?.addPathSegment(id)?.build()
        return send("PATCH", item, Json.encodeToString(change)) { code, body -> classifyVaultUpdate(code, body, id) }
    }

    private suspend fun send(
        method: String,
        destination: HttpUrl?,
        json: String,
        classify: (Int, String) -> VaultSave,
    ): VaultSave = suspendCancellableCoroutine { continuation ->
        if (destination == null) {
            continuation.resume(VaultSave.Unavailable)
            return@suspendCancellableCoroutine
        }
        val payload = json.toRequestBody(JSON)
        val request = Request.Builder().url(destination)
            .header("Authorization", "Bearer $apiToken")
            .method(method, object : RequestBody() {
                override fun contentType() = JSON
                override fun contentLength() = payload.contentLength()
                override fun isOneShot() = true
                override fun writeTo(sink: BufferedSink) = payload.writeTo(sink)
            })
            .build()
        val call = http.newCall(request)
        continuation.invokeOnCancellation { call.cancel() }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, error: IOException) {
                if (continuation.isActive) continuation.resume(VaultSave.Unconfirmed)
            }

            override fun onResponse(call: Call, response: Response) {
                response.use {
                    // Inspect only the receipt fields; never show or log a response that could echo values.
                    val result = runCatching {
                        val body = if (it.code in RECEIPTS) it.peekBody(8_192).string() else ""
                        classify(it.code, body)
                    }.getOrDefault(VaultSave.Unconfirmed)
                    if (continuation.isActive) continuation.resume(result)
                }
            }
        })
    }
}
