
    @Test
    fun `폰을 돌리는 사이 끝났으면 지난 글이 늦어도 채팅이 보이는 것으로 본다`() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        fun posted() = app.getSystemService(NotificationManager::class.java).activeNotifications.map { it.tag }
        val server = ChatServer()
        server.handOver()
        connect(server)
        waitFor("직접 하기")
        press("직접 하기")
        PhoneNotifications(app).show(Notice("n1", NoticeKind.Approval, "승인이 필요해요", "메일", approvalId = "a1"))
        val saved = Bundle()
        activity.pause().stop().saveInstanceState(saved).destroy()
        server.endHandover("h1")
        server.holdRecent()
        activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
        waitFor("시간이 지났거나 이미 끝난 확인입니다.")
        frames(30)
        assertTrue(NotificationService.chatVisible)
        assertEquals(emptyList<String>(), posted())
        server.releaseRecent()
        server.close()
    }

    @Test
    fun `앱이 꺼져 있을 때 직접 확인 알림으로 열어도 보지 못한 승인 알림은 남는다`() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        fun posted() = app.getSystemService(NotificationManager::class.java).activeNotifications.map { it.tag }
        val server = ChatServer()
        server.handOver()
        activity.pause().stop().destroy()
        ConnectionSettingsStore(app).save(ConnectionSettings(server.url, "fixture-only"))
        PhoneNotifications(app).show(Notice("n1", NoticeKind.Approval, "승인이 필요해요", "메일", approvalId = "a1"))
        val tap = Intent(app, MainActivity::class.java).putExtra(PhoneNotifications.EXTRA_HANDOVER_ID, "h1")
        activity = Robolectric.buildActivity(MainActivity::class.java, tap).setup()
        waitFor("대화로 돌아가기")
        frames(30)
        assertEquals(listOf("a1"), posted())
        server.close()
    }
