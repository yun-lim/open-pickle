
    private fun r245(name: String, block: (() -> List<String?>, ChatServer) -> Unit) {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        val server = ChatServer()
        try {
            block({ app.getSystemService(NotificationManager::class.java).activeNotifications.map { it.tag } }, server)
        } catch (e: Throwable) {
            println("#### $name STOPPED ${e.toString().take(300)}")
        }
        server.close()
    }

    private fun unseen() = PhoneNotifications(RuntimeEnvironment.getApplication())
        .show(Notice("n1", NoticeKind.Approval, "승인이 필요해요", "메일", approvalId = "a1"))

    private fun rotate(between: () -> Unit) {
        val saved = Bundle()
        activity.pause().stop().saveInstanceState(saved).destroy()
        between()
        activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
    }

    private fun until(met: () -> Boolean): Boolean {
        val end = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (!met() && System.nanoTime() < end) { frames(5); Thread.sleep(5) }
        return met()
    }

    @Test
    fun `r245 A 앱이 꺼져 있을 때 직접 확인 알림을 눌러 연다`() = r245("A cold") { posted, server ->
        val app = RuntimeEnvironment.getApplication()
        server.handOver()
        activity.pause().stop().destroy()
        ConnectionSettingsStore(app).save(ConnectionSettings(server.url, "fixture-only"))
        unseen()
        val tap = Intent(app, MainActivity::class.java).putExtra(PhoneNotifications.EXTRA_HANDOVER_ID, "h1")
        activity = Robolectric.buildActivity(MainActivity::class.java, tap).setup()
        waitFor("대화로 돌아가기")
        frames(30)
        println("#### A cold: opened, visible=${NotificationService.chatVisible} posted=${posted()}")
    }

    @Test
    fun `r245 A2 앱이 뒤에 있을 때 직접 확인 알림을 눌러 연다`() = r245("A2 warm") { posted, server ->
        connect(server)
        frames(30)
        activity.pause().stop()
        server.handOver()
        unseen()
        println("#### A2 warm: before posted=${posted()}")
        activity.restart()
        println("#### A2 warm: after onStart posted=${posted()}")
        activity.newIntent(Intent().putExtra(PhoneNotifications.EXTRA_HANDOVER_ID, "h1")).resume()
        waitFor("대화로 돌아가기")
        frames(30)
        println("#### A2 warm: opened, visible=${NotificationService.chatVisible} posted=${posted()}")
    }

    @Test
    fun `r245 B 돌리는 사이 끝났고 지난 글이 늦다`() = r245("B ended, slow history") { posted, server ->
        server.handOver()
        connect(server)
        waitFor("직접 하기")
        press("직접 하기")
        unseen()
        rotate { server.endHandover("h1"); server.holdRecent() }
        waitFor("시간이 지났거나 이미 끝난 확인입니다.")
        frames(60)
        println("#### B ended, slow history: chat on screen, visible=${NotificationService.chatVisible} posted=${posted()}")
        server.releaseRecent()
        val back = until { NotificationService.chatVisible }
        println("#### B after history: visible=$back posted=${posted()}")
    }

    @Test
    fun `r245 E 다시 열린 화면을 지난 글이 오기 전에 닫는다`() = r245("E closed, slow history") { posted, server ->
        server.handOver()
        connect(server)
        waitFor("직접 하기")
        press("직접 하기")
        unseen()
        rotate { server.holdRecent() }
        waitFor("대화로 돌아가기")
        press("대화로 돌아가기")
        println("#### E closed, slow history: visible=${NotificationService.chatVisible} posted=${posted()}")
        server.releaseRecent()
        println("#### E after history: visible=${until { NotificationService.chatVisible }} posted=${posted()}")
    }

    @Test
    fun `r245 D 돌린 뒤 목록을 읽지 못한다`() = r245("D list refused") { posted, server ->
        server.handOver()
        connect(server)
        waitFor("직접 하기")
        press("직접 하기")
        unseen()
        rotate { server.refuseTasks(1, "/browser/handovers") }
        waitFor("직접 확인할 화면을 불러오지 못했습니다. 앱을 나갔다가 다시 열어 주세요.")
        println("#### D list refused: visible=${until { NotificationService.chatVisible }} posted=${posted()}")
        server.disconnect()
        waitFor("대화로 돌아가기")
        frames(30)
        println("#### D reconnected: reopened, visible=${NotificationService.chatVisible}")
        press("대화로 돌아가기")
        println("#### D closed: visible=${NotificationService.chatVisible}")
    }

    @Test
    fun `r245 C 돌린 뒤 맞추는 도중 연결이 끊긴다`() = r245("C cut while syncing") { posted, server ->
        server.handOver()
        connect(server)
        waitFor("직접 하기")
        press("직접 하기")
        unseen()
        val before = server.connections
        rotate { server.endHandover("h1"); server.holdApprovals() }
        until { server.connections > before && server.log.count { it.endsWith("/approvals") } > 1 }
        server.disconnect()
        frames(60)
        println("#### C cut: visible=${NotificationService.chatVisible} connections=${server.connections - before}")
        server.releaseApprovals()
        println("#### C after: visible=${until { NotificationService.chatVisible }} connections=${server.connections - before}")
    }
