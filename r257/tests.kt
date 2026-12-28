
    private val untold = "알리지 못했습니다. 다시 눌러 주세요."
    private fun allWords() = roots().flatMap { it.semanticsOwner.getAllSemanticsNodes(mergingEnabled = true) }.flatMap { it.words() }

    private fun askAndPress(server: ChatServer, choice: String) {
        connect(server)
        waitFor("실시간 연결됨")
        server.askLogin()
        waitFor("로그인 적기")
        if (choice != "그만두기") press("로그인 적기")
        server.holdLogin()
        press(choice)
        while (server.log.none { it.endsWith("/vault/logins/l1/finish") }) frames(5)
    }

    private fun turn() {
        val saved = Bundle()
        activity.pause().stop().saveInstanceState(saved).destroy()
        activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
    }

    @Test
    fun `r257 서버가 받았다고 이벤트로 먼저 알리면 그 답을 잃어도 알리지 못했다고 하지 않는다`() {
        for (choice in listOf("저장하지 않고 직접 로그인", "그만두기")) for (listed in listOf(true, false)) {
            val done = if (choice == "그만두기") "로그인하지 않기로 했습니다." else "직접 로그인할 화면을 준비하고 있습니다."
            val status = if (choice == "그만두기") "canceled" else "direct"
            val server = ChatServer()
            askAndPress(server, choice)
            if (!listed) server.endLogin("l1", status)
            turn()
            if (listed) {
                waitFor(choice)
                server.endLogin("l1", status)
                waitFor(done)
            } else waitFor("실시간 연결됨")
            server.releaseLogin(ok = false)
            repeat(40) { frames(5); Thread.sleep(5); assertTrue("$choice $listed ${allWords()}", allWords().none { untold in it }) }
            if (choice != "그만두기") { server.handOver(task = "t1"); frames(200); println("#### SEEN event first, listed=$listed opened by itself: ${allWords().any { "대화로 돌아가기" in it }}") }
            server.close()
        }
    }

    @Test
    fun `r257 알리지 못했다고 보인 뒤에 됐다는 이벤트가 오면 그 말이 남지 않는다`() {
        for (choice in listOf("저장하지 않고 직접 로그인", "그만두기")) {
            val done = if (choice == "그만두기") "로그인하지 않기로 했습니다." else "직접 로그인할 화면을 준비하고 있습니다."
            val server = ChatServer()
            askAndPress(server, choice)
            turn()
            waitFor(choice)
            server.releaseLogin(ok = false)
            waitFor(untold)
            server.endLogin("l1", if (choice == "그만두기") "canceled" else "direct")
            waitFor(done)
            frames(60)
            assertTrue("$choice ${allWords()}", allWords().none { untold in it })
            if (choice != "그만두기") { server.handOver(task = "t1"); frames(200); println("#### SEEN event after untold opened by itself: ${allWords().any { "대화로 돌아가기" in it }}") }
            server.close()
        }
    }

    @Test
    fun `r257 다시 눌러 된 뒤에 처음 누른 것이 늦게 실패해도 알리지 않는다`() {
        for (choice in listOf("저장하지 않고 직접 로그인", "그만두기")) {
            val server = ChatServer()
            askAndPress(server, choice)
            val first = server.loginLatch()
            turn()
            waitFor(choice)
            server.freeLogin()
            press(choice)
            waitFor("직접 로그인할 화면을 준비하고 있습니다.")
            server.failLogin()
            first.countDown()
            repeat(40) { frames(5); Thread.sleep(5); assertTrue("$choice ${allWords()}", allWords().none { untold in it }) }
            server.close()
        }
    }

    @Test
    fun `r257 다시 누른 것을 알리는 중에 처음 누른 것이 실패하면`() {
        for (choice in listOf("저장하지 않고 직접 로그인", "그만두기")) {
            val server = ChatServer()
            askAndPress(server, choice)
            val first = server.loginLatch()
            turn()
            waitFor(choice)
            server.holdLogin()
            press(choice)
            while (server.log.count { it.endsWith("/vault/logins/l1/finish") } < 2) frames(5)
            server.failLogin()
            first.countDown()
            var seen = false
            repeat(40) { frames(5); Thread.sleep(5); seen = seen || allWords().any { untold in it } }
            println("#### SEEN while retrying, $choice: $seen")
            server.releaseLogin()
            waitFor("직접 로그인할 화면을 준비하고 있습니다.")
            frames(60)
            assertTrue("$choice ${allWords()}", allWords().none { untold in it })
            server.close()
        }
    }

    @Test
    fun `r257 알리지 못했다는 말을 다른 안내가 덮은 뒤 폰을 다시 돌리면`() {
        val server = ChatServer()
        askAndPress(server, "그만두기")
        turn()
        waitFor("그만두기")
        server.releaseLogin(ok = false)
        waitFor(untold)
        turn()
        waitFor("그만두기")
        frames(60)
        println("#### SEEN after turning again: ${allWords().any { untold in it }}")
        server.close()
    }
