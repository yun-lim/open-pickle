package com.openpickle.app.machub

/** 카드의 한 줄. [label] 은 고정 문구, [value] 는 서명되는 사실에서 온 값이다. */
internal data class CardRow(val label: String, val value: String, val mono: Boolean = false)

/** 승인 카드에 그리는 것 전부. 검사를 마친 [PreparedApproval] 에서만 만든다. */
internal class MacCard(
    val title: String,
    val rows: List<CardRow>,
    /** 창 제목·버튼 이름처럼 앱이나 웹 페이지가 쓴 글. 맥이 확인한 사실이 아니다. */
    val screenRows: List<CardRow>,
    val reasons: List<String>,
    val cautions: List<String>,
    val crop: ByteArray?,
)

private const val FINGERPRINT_CHARS = 12

internal fun buildMacCard(prepared: PreparedApproval): MacCard = CardBuilder(prepared.facts, prepared.action).run {
    val title = when (prepared.kind) {
        ApprovalKind.Element -> element()
        ApprovalKind.Navigation -> navigation()
        ApprovalKind.Menu -> menu()
        ApprovalKind.Mcp -> mcp()
    }
    card(title, prepared.crop.takeIf { prepared.kind == ApprovalKind.Element })
}

private class CardBuilder(private val facts: Map<String, Any?>, private val action: Map<String, Any?>) {
    private val rows = mutableListOf<CardRow>()
    private val screenRows = mutableListOf<CardRow>()
    private val cautions = linkedSetOf<String>()

    private fun shown(raw: String): String {
        val visible = visualize(raw)
        visible.warnings.forEach { cautions += it.text }
        return visible.text
    }

    private fun row(label: String, raw: String, mono: Boolean = false) {
        rows += CardRow(label, shown(raw), mono)
    }

    private fun screenRow(label: String, raw: String) {
        if (raw.isNotEmpty()) screenRows += CardRow(label, shown(raw))
    }

    private fun fact(name: String): String = facts[name] as String

    private fun strings(source: Any?): List<String> = (source as List<*>).map { it as String }

    fun card(title: String, crop: ByteArray?): MacCard {
        row("맥", fact("executor_node_id"), mono = true)
        if (facts["tainted"] == true) {
            val sources = strings(facts["taint_sources"]).map(TAINT_SOURCE_TEXT::getValue)
            cautions += "외부에서 읽은 내용의 영향을 받은 요청입니다" +
                if (sources.isEmpty()) "." else ": ${sources.joinToString(", ")}"
        }
        return MacCard(
            title = title,
            rows = rows,
            screenRows = screenRows,
            reasons = strings(facts["sink_reasons"]).map(SINK_REASON_TEXT::getValue),
            cautions = cautions.toList(),
            crop = crop,
        )
    }

    private fun addressCautions(url: NavigationUrl) {
        if (url.scheme == "http") cautions += "암호화되지 않은 주소(http)입니다. 오가는 내용을 남이 볼 수 있습니다."
        if (url.host.split(".").any { it.startsWith("xn--") }) {
            cautions += "다른 글자로 보일 수 있는 주소(xn--)입니다. 아는 주소와 비교하세요."
        }
        if (url.isIpAddress) cautions += "이름 없는 숫자 주소(IP)입니다."
        if (url.port != null && url.port != if (url.scheme == "https") 443 else 80) cautions += "기본 포트가 아닙니다."
    }

    /** 앱 이름은 폰 안의 표에서만 찾고, 서명된 번들 id 를 항상 함께 보여 준다. */
    private fun app(): String {
        val bundleId = fact("app_bundle_id")
        val name = MAC_APP_NAMES[bundleId].takeIf { facts["surface"] == "host" }
        name?.let { row("앱", it) }
        row(if (name == null) "앱" else "앱 식별자", bundleId, mono = true)
        return name ?: shown(bundleId)
    }

    fun navigation(): String {
        val url = checkNotNull(parseNavigationUrl(fact("url")))
        row("사이트", url.host, mono = true)
        row("전체 주소", url.url, mono = true)
        addressCautions(url)
        return "${url.host} — ${ACTION_HEADLINE.getValue("open_url")}"
    }

    fun menu(): String {
        val name = app()
        // 메뉴 제목은 앱이 정한 글이라 구분 기호로 이어 붙이지 않고 한 단계씩 따로 그린다.
        strings(facts["menu_path"]).forEachIndexed { i, title -> row(if (i == 0) "메뉴" else "하위 메뉴", title) }
        row("누를 항목", fact("ax_label"))
        return "$name — $MENU_HEADLINE"
    }

    fun mcp(): String {
        val task = asObject(facts["agent_task"])
        if (task != null) {
            row("작업", task["project"] as String)
            row("폴더", task["folder"] as String, mono = true)
            row("실행 도구", AGENT_ENGINE_TEXT.getValue(task["engine"] as String))
            row("지시문", "${task["instruction_bytes"]}바이트 · 지문 ${(task["instruction_sha256"] as String).take(FINGERPRINT_CHARS)}")
        }
        val server = fact("server_id")
        val tool = fact("tool_name")
        row("서버", server, mono = true)
        row("도구", tool, mono = true)
        row("격리", MCP_ISOLATION_TEXT.getValue(fact("isolation")))
        row("인자", "${facts["args_bytes"]}바이트 · 지문 ${fact("args_sha256").take(FINGERPRINT_CHARS)}")
        cautions += "인자 내용은 폰에 오지 않습니다. 크기와 지문만 보입니다."
        return if (task != null) "${shown(task["project"] as String)} — $AGENT_HEADLINE" else "$server · $tool — $MCP_HEADLINE"
    }

    fun element(): String {
        val headline = ACTION_HEADLINE.getValue(action["kind"] as String)
        val name = app()
        val onPhone = "device_id" in facts
        if (facts["surface"] != "host") row("실행 위치", SURFACE_LABEL.getValue(fact("surface")))
        listOf("vm_id" to "가상 머신", "device_id" to "기기").forEach { (key, label) ->
            (facts[key] as String?)?.let { row(label, it, mono = true) }
        }
        val site = (facts["web_origin"] as String?)?.let { origin ->
            row("사이트", origin, mono = true)
            parseNavigationUrl(origin)?.also(::addressCautions)
        }
        details()
        screenRow(if (onPhone) "화면 이름" else "창 제목", fact("window_title"))
        screenRow("요소 이름", fact("ax_label"))
        screenRow("요소 종류", fact("ax_role"))
        if (facts["secure_field"] == true) cautions += "보안 입력칸입니다."
        return if (site == null) "$name — $headline" else "$name · ${site.host}에서 $headline"
    }

    /** 서명되는 동작의 세부. 입력할 글과 명령 인자는 줄이지 않고 모두 보여 준다. */
    private fun details() {
        when (action["kind"]) {
            "ax_set_value" -> typed("value", "value_len")
            "ax_focus_type" -> typed("text", "text_len")
            "phone_type" -> {
                typed("text", "text_len")
                row("입력 후 전송", if (action["submit"] == true) "예" else "아니오")
            }
            "vm_type" -> row("입력할 글", action["text"] as String)
            "ax_focus_keys", "vm_keys" -> row("보낼 키", (action["keys"] as List<*>).joinToString(", ") { chord(asObject(it)!!) })
            "vm_click" -> {
                row("버튼", if (action["button"] == "left") "왼쪽" else "오른쪽")
                row("횟수", "${action["click_count"]}")
                point()
            }
            "vm_scroll" -> {
                row("스크롤 양", "${action["dy"]}")
                point()
            }
            "vm_open_url" -> {
                val url = action["url"] as String
                row("열 주소", url, mono = true)
                parseNavigationUrl(url)?.let(::addressCautions)
            }
            "vm_launch_app" -> row("실행할 앱", action["bundle_id"] as String, mono = true)
            "phone_launch_app" -> row("실행할 앱", action["package"] as String, mono = true)
            "shell" -> {
                strings(action["argv"]).forEachIndexed { i, part -> row(if (i == 0) "명령" else "인자 $i", part, mono = true) }
                row("실행 폴더", action["cwd"] as String, mono = true)
                row("허용 폴더", asObject(action["sandbox"])!!["allowlist_root"] as String, mono = true)
                row("네트워크", "차단")
            }
            "clipboard_paste" -> row("붙여넣을 내용", "클립보드 내용은 이 화면에 보이지 않습니다")
            "file_export" -> {
                val destination = asObject(action["dest"])!!
                row("내보낼 파일", action["src_path"] as String, mono = true)
                row("보낼 곳", destination["ref"] as String, mono = true)
                row("보낼 곳 종류", if (destination["kind"] == "share") "공유" else "경로")
            }
            "phone_tap" -> point()
            "phone_swipe" -> {
                row("방향", SWIPE_DIRECTION_TEXT.getValue(action["direction"] as String))
                row("거리", "화면의 ${action["distance_permille"]}‰")
            }
        }
    }

    private fun typed(textKey: String, lengthKey: String) {
        row(
            "입력할 글",
            if (action["secure_field"] == true) "가려짐 — 보안 입력칸 (${action[lengthKey]}자)" else action[textKey] as String,
        )
    }

    private fun point() {
        val point = asObject(action["point"])!!
        row("위치", "${point["x"]}, ${point["y"]}")
    }

    private fun chord(chord: Map<String, Any?>): String =
        (strings(chord["modifiers"]).map(MODIFIER_TEXT::getValue) + chord["key"] as String).joinToString("+")
}
