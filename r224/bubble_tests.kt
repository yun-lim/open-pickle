
    // ---- review224 ----
    private fun log(vararg what: Any?) = println("R224 " + what.joinToString(" | "))

    @Test fun `r224 m 펼친 답이 멈췄을 때`() {
        show()
        for (steps in listOf(1, 2, 9)) {
            live = (1..steps).fold(LiveAnswer(0)) { live, step -> live.start("한 일 $step") }.copy(open = true); frames(40)
            val working = below()
            live = live?.enter(LivePhase.Stopped); frames(60)
            val open = below(); live = live?.copy(open = false); frames(60)
            log("멈춘 답, 한 일 $steps", "하는 중 $working", "멈춘 뒤 펼침 $open", "접음 ${below()}")
            live = null; frames(30)
        }
    }

    @Test fun `r224 n 표나 사진이 든 답으로 바뀔 때`() {
        val table = "표로 정리했습니다.\n\n| 이름 | 가격 | 무게 |\n|---|---|---|\n| 가나다 | 10,000원 | 1kg |\n| 라마바 | 20,000원 | 2kg |"
        val photo = com.openpickle.app.data.RuntimeApiClient.FileDto("p1", "사진.jpg", "image/jpeg", 900, "image", 1_024, 768)
        var files by mutableStateOf(emptyList<com.openpickle.app.data.RuntimeApiClient.FileDto>())
        compose.mainClock.autoAdvance = false
        compose.setContent {
            OpenPickleTheme { Column { BubbleRow(ChatBubble("a", false, text, live = live, attachments = files), link = link, clock = { now }, onStop = {}); Text("다음 줄") } }
        }
        frames(30)
        for ((name, change) in listOf<Pair<String, () -> Unit>>(
            "표, 이어서 옴" to { live = live?.type(); text = table }, "표, 한 번에 끝" to { live = null; text = table },
            "짧은 답" to { live = null; text = "네" }, "사진만" to { live = null; files = listOf(photo) }, "글과 사진" to { live = null; text = "그렸습니다."; files = listOf(photo) },
        )) {
            live = LiveAnswer(0).start("웹 검색").start("찾기"); text = ""; files = emptyList(); frames(40)
            val path = path(change)
            val label = if (files.isNotEmpty()) hasContentDescription("사진", substring = true) else hasText(if (text == "네") "네" else "가나다", substring = true)
            val places = mutableListOf<String>()
            live = LiveAnswer(0).start("웹 검색").start("찾기"); text = ""; files = emptyList(); frames(40)
            change()
            repeat(20) { frames(1); places += runCatching { compose.onAllNodes(label).fetchSemanticsNodes().first().boundsInRoot.let { "${it.left.toInt()},${it.right.toInt()}" } }.getOrElse { "-" } }
            log(name, "아래 줄", path.map { it.toInt() }, "표나 글의 좌우", places.distinct())
        }
    }

    @Test fun `r224 o 읽는 동안 새 일이 올 때`() {
        live = (0..12).fold(LiveAnswer(0, job = "청소기 비교", open = true)) { live, step -> live.start("한 일 $step") }
        show()
        val scroll = runCatching { compose.onNode(hasScrollAction()).fetchSemanticsNode() }.getOrNull() ?: return log("안쪽 목록 없음")
        scroll.config[SemanticsActions.ScrollBy].action!!(0f, 10_000f); frames(60)
        fun top(text: String) = compose.onNode(hasText(text)).fetchSemanticsNode().boundsInRoot.let { "${it.top.toInt()} 높이 ${it.height.toInt()}" }
        log("맨 위로 민 뒤", top("한 일 0"), top("한 일 3"))
        repeat(3) { live = live?.start("새 일 $it"); frames(30); log("새 일 $it 뒤", top("한 일 0"), top("한 일 3")) }
    }

    @Test fun `r224 p 접고 펼칠 때 너비와 높이`() {
        var size = ""
        live = LiveAnswer(0, job = "청소기 비교").start("웹 검색").start("찾기")
        compose.mainClock.autoAdvance = false
        compose.setContent { OpenPickleTheme { AssistantBubble(live, false, link, still, { now }, {}, Modifier.onSizeChanged { size = "${it.width}x${it.height}" }, onStop = {}) {} } }
        frames(30)
        val path = mutableListOf(size)
        live = live?.copy(open = true); repeat(20) { frames(1); path += size }
        path += "접음"; live = live?.copy(open = false); repeat(20) { frames(1); path += size }
        log("접고 펼칠 때", path.fold(listOf<String>()) { all, one -> if (all.lastOrNull() == one) all else all + one })
    }
    // ---- review224 end ----

