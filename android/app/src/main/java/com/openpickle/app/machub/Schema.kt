package com.openpickle.app.machub

/**
 * 맥헙 프로토콜 스키마 검사기. `resources/machub/schema.json` 은 맥헙 `protocol/schema` 에서 이 앱이 읽는
 * 정의만 추린 것이다. 이 스키마가 쓰는 JSON Schema 키워드만 지원하고 모르는 키워드가 있으면 실패한다.
 */
internal object Schema {
    private val definitions: Map<String, Any?> by lazy {
        val stream = checkNotNull(Schema::class.java.getResourceAsStream("/machub/schema.json")) { "schema missing" }
        checkNotNull(asObject(parseStrict(stream.use { it.readBytes().toString(Charsets.UTF_8) })))
    }
    private val patterns = java.util.concurrent.ConcurrentHashMap<String, Regex>()

    /** [value] 가 정의 [name] 에 맞으면 객체로 돌려준다. 맞지 않으면 null 이다. */
    fun validated(name: String, value: Any?): Map<String, Any?>? =
        asObject(value)?.takeIf { isValid(definition(name), it) }

    fun matches(name: String, value: Any?): Boolean = isValid(definition(name), value)

    private fun definition(name: String): Map<String, Any?> =
        checkNotNull(asObject(definitions[name])) { "unknown schema $name" }

    private fun isValid(schema: Map<String, Any?>, value: Any?): Boolean = schema.all { (keyword, rule) ->
        when (keyword) {
            "\$ref" -> isValid(definition(rule as String), value)
            "type" -> hasType(rule as String, value)
            "const" -> value == rule
            "enum" -> value in (rule as List<*>)
            "oneOf" -> (rule as List<*>).count { isValid(checkNotNull(asObject(it)), value) } == 1
            "minimum" -> value !is Long || value >= rule as Long
            "maximum" -> value !is Long || value <= rule as Long
            "minLength" -> value !is String || codePoints(value) >= rule as Long
            "maxLength" -> value !is String || codePoints(value) <= rule as Long
            "x-max-utf8-bytes" -> value !is String || utf8(value).size <= rule as Long
            // 모든 pattern 은 ^…$ 이다. matches 로 전체를 비교해 끝의 줄바꿈도 허용하지 않는다.
            "pattern" -> value !is String || patterns.getOrPut(rule as String) { Regex(rule) }.matches(value)
            "minItems" -> value !is List<*> || value.size >= rule as Long
            "maxItems" -> value !is List<*> || value.size <= rule as Long
            "items" -> value !is List<*> || value.all { isValid(checkNotNull(asObject(rule)), it) }
            "required" -> value !is Map<*, *> || (rule as List<*>).all { it in value }
            "properties" -> value !is Map<*, *> || checkNotNull(asObject(rule)).all { (key, property) ->
                key !in value || isValid(checkNotNull(asObject(property)), value[key])
            }
            "additionalProperties" -> {
                check(rule == false)
                value !is Map<*, *> || value.keys.all { it in asObject(schema["properties"]).orEmpty() }
            }
            else -> error("unsupported schema keyword $keyword")
        }
    }

    private fun hasType(type: String, value: Any?): Boolean = when (type) {
        "object" -> value is Map<*, *>
        "array" -> value is List<*>
        "string" -> value is String
        "integer" -> value is Long
        "boolean" -> value is Boolean
        else -> error("unsupported schema type $type")
    }

    private fun codePoints(value: String): Long = value.codePointCount(0, value.length).toLong()
}
