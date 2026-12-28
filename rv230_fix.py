import sys
root = sys.argv[1] + "/android/app/src/main/java/com/openpickle/app/"
def edit(name, *pairs):
    text = open(root + name, encoding="utf-8").read()
    for old, new in pairs:
        assert text.count(old) == 1, (name, old, text.count(old))
        text = text.replace(old, new)
    open(root + name, "w", encoding="utf-8").write(text)
edit("service/NotificationService.kt",
    ("private fun onScreen(notice: Notice): Boolean = chatVisible && when (notice.kind) {",
     "private fun onScreen(notice: Notice): Boolean = isOpen(notice) || chatVisible && when (notice.kind) {"),
    ("    private fun alarm() =",
     "    /** 지금 연 넘겨받기나 로그인 카드의 알림인지. */\n    private fun isOpen(notice: Notice): Boolean = (notice.handoverId ?: notice.loginId)?.let { it == openedCard } == true\n\n    private fun alarm() ="),
    ("        var chatVisible = false\n",
     "        var chatVisible = false\n\n        /** 사용자가 지금 보고 있는 넘겨받기나 로그인 카드의 id. */\n        @Volatile\n        var openedCard: String? = null\n"))
edit("MainActivity.kt",
    ("    private var chatCovered: Boolean? = null\n",
     "    private var chatCovered: Boolean? = null\n    private var openedCard: String? = null\n"),
    ("        NotificationService.chatVisible = started && chatCovered != true\n",
     "        NotificationService.openedCard = openedCard.takeIf { started }\n        NotificationService.chatVisible = started && chatCovered != true\n"),
    ("                            onCovered = { coveredByChat = it },\n",
     "                            onCovered = { coveredByChat = it },\n                            onCardOpened = {\n                                openedCard = it\n                                updateChatVisible()\n                            },\n"))
edit("ui/ChatScreen.kt",
    ("    onCovered: (Boolean) -> Unit = {},\n", "    onCovered: (Boolean) -> Unit = {},\n    onCardOpened: (String?) -> Unit = {},\n"),
    ("    LaunchedEffect(covered) { onCovered(covered) }\n",
     "    LaunchedEffect(covered) { onCovered(covered) }\n    val openedCard = logins.opened?.id ?: handovers.opened?.id\n    LaunchedEffect(openedCard) { onCardOpened(openedCard) }\n"))
edit("ui/ChatScreen.kt",
    ("        handovers.open(openHandover)\n",
     "        if (handovers.opened == null) handovers.open(openHandover)\n"),
    ("    val covered = viewing != null || handovers.opened != null || logins.opened != null\n",
     "    val covered = viewing != null || handovers.wanted || logins.wanted\n"))
edit("ui/HandoverSession.kt",
    ("    val opened: Handover? get() = waiting.firstOrNull { it.id == openedId.value }\n",
     "    val opened: Handover? get() = waiting.firstOrNull { it.id == openedId.value }\n    val wanted: Boolean get() = openedId.value != null\n"))
edit("ui/LoginCards.kt",
    ("    val opened: LoginRequest? get() = waiting.firstOrNull { it.id == openedId.value }\n",
     "    val opened: LoginRequest? get() = waiting.firstOrNull { it.id == openedId.value }\n    val wanted: Boolean get() = openedId.value != null\n"))
