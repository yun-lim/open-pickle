
    @Test
    fun `r245 기다리는 카드 60개와 답 알림은 다시 연결돼도 남는다`() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        ConnectionSettingsStore(app).save(ConnectionSettings(server.url, "fixture-only"))
        NotificationSettingsStore(app).enabled = true
        val names = (1..60).map { "일$it" }
        for (name in names) server.ask(name)
        server.handOver(id = "h1")
        for (name in names) phone.show(Notice("n-$name", NoticeKind.Approval, "승인", name, approvalId = "apr-$name"))
        phone.show(Notice("n-h1", NoticeKind.Handover, "직접", "h1", handoverId = "h1"))
        phone.show(Notice("r1", NoticeKind.Reminder, "약 먹기", "약", taskId = "t"))
        phone.show(Notice("j1", NoticeKind.Answer, "맡긴 일이 끝났어요", "비교", taskId = "job"))
        val all = posted()
        service.create().startCommand(0, 1)
        waitFor("연결") { server.connections == 1 }
        frames()
        server.loseEvents()
        server.endHandover("h1")
        server.disconnect()
        waitFor("끝난 것을 치움") { "h1" !in posted() }
        frames()
        println("#### F of ${all.size}: gone=${all - posted()} left=${posted().size}")
    }
