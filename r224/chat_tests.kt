
    // ---- review224 ----
    private fun log(vararg what: Any?) = println("R224 " + what.joinToString(" | "))

    private fun expandJob(messages: Int, vararg steps: String) {
        server.fill(messages) { "글 $it" to "g${it / 2}" }
        server.startJob("j1", "청소기 비교", *steps)
        open()
        waitFor("보임") { jobs().size == 1 }
        press(jobs().single())
        waitFor("펼침") { "청소기 비교 멈추기" in shown() }
        frames(40)
    }

    private fun stopBox() = nodes().singleOrNull { "청소기 비교 멈추기" in it.words() }?.boundsInRoot

    private fun seen() = "멈추기=${stopBox()?.top} 글=${numbered().map { it.first }.let { "${it.firstOrNull()}..${it.lastOrNull()}" }}"

    private fun touch224(from: Float, distance: Float, hold: Boolean, x: Float = 120f, between: (Int) -> Unit = {}) {
        val view = activity.get().window.decorView
        val start = SystemClock.uptimeMillis()
        fun touch(action: Int, moved: Float) = MotionEvent
            .obtain(start, SystemClock.uptimeMillis(), action, x, from + moved, 0)
            .let { event -> view.dispatchTouchEvent(event).also { event.recycle() } }
        touch(MotionEvent.ACTION_DOWN, 0f)
        repeat(10) {
            frames(1)
            touch(MotionEvent.ACTION_MOVE, distance * (it + 1) / 10)
            between(it)
        }
        if (hold) frames(20)
        touch(MotionEvent.ACTION_UP, distance)
        frames(60)
    }

    private fun stepIn(name: String) {
        server.step("j1", name)
        frames(80)
    }

    private fun dragCase(name: String, steps: Array<String>, inside: Boolean, hold: Boolean, x: Float = 120f) {
        expandJob(40, *steps)
        val stop = stopBox()!!
        log(name, "펼침", seen(), "높이 ${activity.get().window.decorView.height}")
        touch224(if (inside) stop.bottom + 40f else stop.top - 200f, 500f, hold, x)
        log(name, "끌어 내린 뒤", seen(), "넘친 일 ${nodes().filter { node -> node.words().any { it.startsWith("한 일 ") } }.map { it.boundsInRoot.height }}")
        stepIn("새 일 하나")
        log(name, "한 일이 하나 늘어난 뒤", seen())
        stepIn("새 일 둘")
        log(name, "둘 늘어난 뒤", seen())
    }

    @Test fun `r224 a 적은 일 안에서 끌기`() = dragCase("적은 일, 안에서", arrayOf("웹 검색", "찾기"), inside = true, hold = true)
    @Test fun `r224 b 적은 일 밖에서 끌기`() = dragCase("적은 일, 밖에서", arrayOf("웹 검색", "찾기"), inside = false, hold = true)
    @Test fun `r224 c 많은 일 안에서 끌기`() = dragCase("많은 일, 안에서", Array(12) { "한 일 $it" }, inside = true, hold = true)
    @Test fun `r224 c2 많은 일 글 오른쪽에서 끌기`() = dragCase("많은 일, 글 오른쪽에서", Array(12) { "한 일 $it" }, inside = true, hold = true, x = 539f)
    @Test fun `r224 c3 많은 일 조금만 끌기`() {
        expandJob(40, *Array(12) { "한 일 $it" })
        log("조금만", "펼침", seen()); touch224(stopBox()!!.bottom + 40f, 250f, true); log("조금만", "끌어 내린 뒤", seen())
        stepIn("새 일"); log("조금만", "한 일이 하나 늘어난 뒤", seen())
    }
    @Test fun `r224 d 적은 일 안에서 튕기기`() = dragCase("적은 일, 안에서 튕김", arrayOf("웹 검색", "찾기"), inside = true, hold = false)

    @Test fun `r224 e 끄는 중에 일이 늘기`() {
        for (inside in listOf(true, false)) {
            if (inside) expandJob(40, "웹 검색", "찾기") else repeat(4) { touch224(1_800f, -1_500f, true) }
            frames(60)
            val stop = stopBox()!!
            val path = mutableListOf<String>()
            touch224(if (inside) stop.bottom + 40f else stop.top - 200f, 500f, true) {
                if (it == 5) { server.step("j1", "끄는 중 $inside"); frames(20) }
                path += "${stopBox()?.top}"
            }
            log("끄는 중에 일이 늘기", if (inside) "안에서" else "밖에서", "시작 ${stop.top}", path, "끝 ${seen()}")
        }
    }

    @Test fun `r224 f 멈춘 뒤의 자리`() {
        expandJob(40, *Array(8) { "한 일 $it" })
        fun bottom() = numbered().lastOrNull()
        log("멈추기 전", seen())
        server.holdTasks()
        press("청소기 비교 멈추기")
        waitFor("멈추는 중") { shown().any { "멈추고 있습니다" in it } }
        frames(40)
        log("멈추는 중", shown().takeLast(12))
        server.releaseTasks()
        waitFor("멈춤") { "맡기신 일을 멈췄습니다: 청소기 비교" in shown() }
        frames(60)
        val list = nodes().first { SemanticsProperties.VerticalScrollAxisRange in it.config }.boundsInRoot
        val last = nodes().first { "맡기신 일을 멈췄습니다: 청소기 비교" in it.words() }.boundsInRoot
        log("멈춘 뒤", "목록 아래 ${list.bottom}", "마지막 글 아래 ${last.bottom}", "세로로 미는 곳 ${nodes().count { SemanticsProperties.VerticalScrollAxisRange in it.config }}")
    }

    @Test @Config(qualifiers = "w914dp-h411dp-land-420dpi") fun `r224 g 가로 화면`() = wide("가로")
    @Test @Config(qualifiers = "w914dp-h411dp-land-420dpi", fontScale = 1.5f) fun `r224 h 가로 화면 큰 글씨`() = wide("가로 1.5배")
    @Test @Config(qualifiers = "w411dp-h914dp-420dpi", fontScale = 2f) fun `r224 i 세로 화면 가장 큰 글씨`() = wide("세로 2배")

    private fun wide(name: String) {
        for (steps in listOf(1, 9)) {
            if (steps == 1) expandJob(40, "한 일 0") else { for (n in 1..8) stepIn("한 일 $n"); press(jobs().single()); frames(40); press(jobs().single()); frames(40) }
            val list = nodes().first { SemanticsProperties.VerticalScrollAxisRange in it.config }.boundsInRoot
            log(name, "일 $steps", "목록 ${list.top}..${list.bottom}", "멈추기 ${stopBox()}")
        }
        touch224(nodes().first { SemanticsProperties.VerticalScrollAxisRange in it.config }.boundsInRoot.center.y, 300f, true)
        log(name, "300px 끌어 내린 뒤", "멈추기 ${stopBox()}")
    }

    @Test fun `r224 j 화면을 돌리기`() {
        expandJob(6, *Array(5) { "한 일 $it" })
        val land = Configuration(activity.get().resources.configuration).apply { orientation = Configuration.ORIENTATION_LANDSCAPE; screenWidthDp = 914; screenHeightDp = 411 }
        server.disconnect()
        activity.configurationChange(land).visible()
        frames(10, draw = false)
        open()
        waitFor("다시 보임") { jobs().size == 1 }
        frames(40)
        log("돌린 뒤", shown().takeLast(8), "멈추기 ${stopBox()}")
    }

    @Test fun `r224 k 승인 카드가 있는 채로 안에서 끌기`() {
        expandJob(40, *Array(9) { "한 일 $it" })
        server.ask("메일")
        waitFor("카드") { tops("메일 하기").isNotEmpty() }
        frames(60)
        val before = tops("승인")
        for (n in 1..3) stepIn("새 일 $n")
        log("승인 카드", "처음 $before", "일 셋 뒤 ${tops("승인")}", seen())
        stopBox()?.takeIf { it.height > 0 }?.let { touch224(it.bottom + 40f, 400f, true); log("승인 카드", "안에서 끌어 내린 뒤", tops("승인"), seen()); stepIn("또 하나"); log("승인 카드", "일이 늘어난 뒤", tops("승인"), seen()) }
    }

    @Test fun `r224 l 접근성으로 넘친 일 읽기`() {
        expandJob(40, *Array(12) { "한 일 $it" })
        val scrolls = nodes().filter { SemanticsProperties.VerticalScrollAxisRange in it.config }
        log("미는 곳", scrolls.map { it.config[SemanticsProperties.VerticalScrollAxisRange].let { r -> "${r.value()}/${r.maxValue()} 뒤집힘 ${r.reverseScrolling}" } + " ${it.boundsInRoot}" })
        val view = root() as View
        val provider = view.accessibilityNodeProvider
        shadowOf(RuntimeEnvironment.getApplication().getSystemService(android.view.accessibility.AccessibilityManager::class.java)).apply { setEnabled(true); setTouchExplorationEnabled(true) }
        fun steps() = nodes().filter { node -> node.words().any { it.startsWith("한 일 ") } }.map { it.words().first() to it.boundsInRoot.height }
        log("보이는 일", steps())
        val inner = scrolls.lastOrNull { it !== scrolls.first() } ?: return log("안쪽 목록 없음")
        val info = provider?.createAccessibilityNodeInfo(inner.id)
        log("안쪽 정보", info?.isScrollable, info?.className, info?.actionList?.map { it.id }, info?.collectionInfo)
        repeat(4) { log("뒤로 밀기", provider?.performAction(inner.id, android.view.accessibility.AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD, null)); frames(40); log(steps()) }
        val first = nodes().first { "한 일 0" in it.words() }
        log("첫 일의 정보", provider?.createAccessibilityNodeInfo(first.id)?.let { "${it.text} ${it.isVisibleToUser}" })
    }
    @Test fun `r224 p 답을 본 뒤 한 일 위에서 끌어 옮기고 늦은 카드`() {
        for (outside in listOf(false, true)) {
            if (outside) { server.reject("메일"); waitFor("카드 끝") { "메일 하기" !in shown() }; frames(60) } else expandJob(40, "웹 검색", "찾기", "표 만들기", "지도 보기")
            val task = if (outside) "t10" else "t9"
            server.answer(task, "짧은 답 $task")
            waitFor("답") { "짧은 답 $task" in shown() }
            server.loseEvents()
            server.ask(if (outside) "일정" else "메일")
            server.holdApprovals()
            val asked = server.log.count { it == "GET /approvals" }
            server.disconnect()
            openTask = task
            waitFor("답으로 감") { server.log.count { it == "GET /approvals" } > asked && openTask == null }
            frames(40)
            val stop = stopBox()
            log("늦은 카드", if (outside) "밖에서" else "한 일 위에서", "답을 본 자리", seen())
            touch224(if (outside || stop == null) 700f else stop.bottom + 40f, 700f, true)
            log("늦은 카드", "끌어 내린 뒤", seen(), shown().takeLast(8))
            server.releaseApprovals()
            waitFor("연결") { "실시간 연결됨" in shown() }
            for (n in listOf(5, 30, 60)) { frames(n); log("늦은 카드", "카드가 온 뒤 $n", seen(), "승인 ${tops("승인")}", "답 ${tops("짧은 답 $task")}") }
            if (!outside) server.reject("메일") else server.reject("일정")
            frames(80); log("늦은 카드", "카드가 끝난 뒤", seen(), "답 ${tops("짧은 답 $task")}")
        }
    }

    @Test fun `r224 q 맨 아래로 되돌아온 끌기`() {
        expandJob(40, "웹 검색", "찾기", "표 만들기")
        fun end() = nodes().first { SemanticsProperties.VerticalScrollAxisRange in it.config }.config[SemanticsProperties.VerticalScrollAxisRange].let { "${it.value()}/${it.maxValue()}" }
        val stop = stopBox()!!
        log("되돌아옴", "처음", seen(), end())
        touch224(stop.bottom + 40f, 300f, true); log("되돌아옴", "내린 뒤", seen(), end())
        touch224(stopBox()!!.bottom + 40f, -500f, true); log("되돌아옴", "한 일 위에서 올린 뒤", seen(), end())
        for (n in 1..12) { server.answer("z$n", "새 답 $n"); waitFor("$n") { true }; frames(20) }
        log("되돌아옴", "답 12개 뒤", "새 답 12 ${tops("새 답 12")}", end())
    }

    @Test fun `r224 r 승인 카드가 있을 때 한 일 위에서 끌고 승인이 끝남`() {
        expandJob(40, "웹 검색", "찾기", "표 만들기")
        server.ask("메일"); waitFor("카드") { tops("메일 하기").isNotEmpty() }; frames(60)
        log("승인 중 끌기", "처음", seen(), "승인 ${tops("승인")}")
        touch224(stopBox()!!.bottom + 40f, 900f, true)
        log("승인 중 끌기", "끌어 내린 뒤", seen(), "승인 ${tops("승인")}")
        server.reject("메일"); waitFor("끝") { "메일 하기" !in shown() }; frames(80)
        log("승인 중 끌기", "승인이 끝난 뒤", seen())
        stepIn("새 일"); log("승인 중 끌기", "일이 는 뒤", seen())
    }
    // ---- review224 end ----

