package com.openpickle.app.ui

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive

/** 서버가 `tool.started` 로 보내는 한 건. 화면에는 한 줄로 보인다. */
internal data class ToolProgress(val toolName: String, val text: String) {
    /** 서버가 붙인 설명이 비면 툴 이름을 사람이 읽는 말로 바꿔 쓴다. */
    val label: String get() = text.trim().ifBlank { toolLabel(toolName) }
}

/** 툴 이름을 화면에 보일 말로. 모르는 툴은 이름 그대로 둔다. */
internal fun toolLabel(toolName: String): String = when (toolName) {
    "browser_open_url" -> "웹페이지 읽기"
    "browser_act" -> "브라우저 조작"
    "web_search" -> "웹 검색"
    "get_weather" -> "날씨 확인"
    "memory_save" -> "기억 저장"
    "memory_search" -> "기억 찾기"
    "memory_forget" -> "기억 삭제"
    "send_mail" -> "메일 보내기"
    "read_file" -> "파일 읽기"
    "create_file" -> "파일 만들기"
    "create_schedule" -> "스케줄 만들기"
    else -> toolName
}

/**
 * 승인 카드의 `arguments` 가운데 `steps` 를 사람이 읽는 줄로 바꾼다.
 * 배열이 아니거나 다른 키면 null 을 돌려주고, 부르는 쪽이 기존 방식대로 보여 준다.
 */
internal fun stepLines(key: String, value: JsonElement): List<String>? {
    if (key != "steps") return null
    val array = value as? JsonArray ?: return null
    val lines = array.mapNotNull { element ->
        (element as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim()?.ifEmpty { null }
    }
    return lines.ifEmpty { null }
}
