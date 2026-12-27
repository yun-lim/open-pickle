import pathlib, sys
app = pathlib.Path('android/app/src')
ui = app / 'main/java/com/openpickle/app/ui'
test = app / 'test/java/com/openpickle/app/ui/ChatScreenTest.kt'
def sub(p, a, b):
    s = p.read_text()
    assert s.count(a) == 1, (p.name, a, s.count(a))
    p.write_text(s.replace(a, b))
screen, live, what = ui / 'ChatScreen.kt', ui / 'LiveAnswer.kt', sys.argv[1]
if what == 'repeat':
    sub(test, '@RunWith(RobolectricTestRunner::class)', '@RunWith(org.robolectric.ParameterizedRobolectricTestRunner::class)')
    sub(test, 'class ChatScreenTest {', '''class ChatScreenTest(private val turn: Int) {
    companion object {
        @JvmStatic
        @org.robolectric.ParameterizedRobolectricTestRunner.Parameters
        fun turns() = (1..15).map { arrayOf<Any>(it) }
    }
''')
if what in ('bind', 'single'):
    sub(live, 'bubbles.any { it.taskId == taskId && (!it.fromUser || it.answeredBy != null) }', 'bubbles.any { it.answers(taskId) }')
if what == 'single':
    sub(screen, 'if (task.status in ENDED) endedTasks += task.id', 'if (task.status in ENDED) { endedTasks.clear(); endedTasks += task.id }')
    sub(screen, 'endedTasks += d.taskId', 'Unit')
if what == 'session': sub(screen, ' || sessions != session', '')
if what == 'merged': sub(screen, '"chat.merged" ->', '"chat.merged.off" ->')
if what == 'missed': sub(screen, 'if (endedWithoutAnswer(bubbles, d.task)) scope.launch { syncHistory() }', '')
if what == 'jump': sub(screen, 'if (now >= 0 && now != index) listState.scrollToItem(now)', '')
