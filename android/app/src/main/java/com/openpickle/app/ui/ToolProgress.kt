package com.openpickle.app.ui

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** 서버가 `tool.started` 로 보내는 한 건. 화면에는 한 줄로 보인다. */
internal data class ToolProgress(val toolName: String, val text: String) {
    /** 서버가 붙인 설명. 서버는 늘 채워 보내지만, 비면 툴 이름을 그대로 쓴다. */
    val label: String get() = text.trim().ifBlank { toolName }
}

/** 서버 `Step` 이 쓰는 키. 이 밖의 키가 오면 모르는 모양으로 본다. */
private val STEP_KEYS = setOf("action", "ref", "name", "text", "item_id", "item_label", "field")

/**
 * 승인 카드의 `arguments` 가운데 `steps` 를 사람이 읽는 줄로 바꾼다.
 *
 * 서버가 보내는 모양(객체의 배열)과 정확히 맞을 때만 줄을 만든다. 항목 하나라도 모르는
 * 모양이거나 모르는 동작이면 null 을 돌려주고, 부르는 쪽이 기존 JSON 표시를 그대로 쓴다.
 * 승인 카드는 실행할 것을 하나도 빠뜨리면 안 되므로, 알아보지 못한 항목을 버리지 않는다.
 */
internal fun stepLines(key: String, value: JsonElement): List<String>? {
    if (key != "steps") return null
    val steps = value as? JsonArray ?: return null
    if (steps.isEmpty()) return null
    return steps.map { stepLine(it) ?: return null }
}

private fun stepLine(element: JsonElement): String? {
    val step = element as? JsonObject ?: return null
    if (!STEP_KEYS.containsAll(step.keys)) return null
    val action = step.string("action") ?: return null
    val name = step.string("name") ?: return null
    val text = step.string("text")
    return when (action) {
        "fill" -> text?.let { "'$name' 칸에 \"$it\" 입력" }
        "fill_vault" -> {
            val label = step.string("item_label") ?: return null
            val what = if (step.string("field").let { it == null || it == "password" }) "비밀번호" else "값"
            "'$name' 칸에 볼트의 '$label' $what 입력"
        }
        "select" -> text?.let { "'$name'에서 \"$it\" 고르기" }
        "check" -> "'$name' 체크"
        "uncheck" -> "'$name' 체크 풀기"
        "click" -> "'$name' 누르기"
        "enter" -> "'$name' 칸에서 엔터"
        else -> null
    }
}

/** 글자 하나만 받는다. 없거나 글자가 아니면 null. 보이지 않는 글자는 approvalValueText 규칙으로 드러낸다. */
private fun JsonObject.string(key: String): String? {
    val primitive = this[key] as? JsonPrimitive ?: return null
    if (!primitive.isString) return null
    return approvalValueText(primitive).ifBlank { null }
}
