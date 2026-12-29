import Foundation
import Testing
@testable import OpenPickleKit

/// 폰 앱의 LiveAnswerTest.kt 와 같은 경우들. 보내자마자 생기는 비서의 말풍선이 답이 되거나 없어지기까지다.

private func at(_ minute: Int) -> Date { serverTime("2026-12-27T01:00:00Z")!.addingTimeInterval(Double(minute) * 60) }

private func saved(_ id: String, _ role: String, _ minute: Int, _ task: String? = nil, answeredBy: String? = nil) -> ChatMessage {
    ChatMessage(id: id, role: role, text: id, taskId: task, createdAt: serverText(at(minute)), answeredByTaskId: answeredBy)
}

private func question(_ id: String, _ minute: Int? = nil) -> ChatBubble { ChatBubble(id: id, fromUser: true, text: id, createdAt: minute.map(at)) }

private func error(_ task: String?, _ text: String = "[오류] 까닭") -> ChatBubble {
    ChatBubble(id: "err", fromUser: false, text: text, isError: true, createdAt: at(9), taskId: task)
}

private func job(_ id: String, _ status: String = "running") -> TaskInfo { TaskInfo(id: id, kind: "background", status: status, title: "\(id) 비교") }

extension [ChatBubble] {
    fileprivate var lives: [LiveAnswer] { compactMap(\.live) }

    /// 질문 하나를 보내고 접수된 채팅.
    fileprivate func asking(_ sent: String = "u-1", _ task: String = "t1", minute: Int = 1) -> [ChatBubble] {
        adding(question(sent)).startLive(sent, since: 0).confirmSent(sent, message: "q-\(task)", at: at(minute))
            .bindLive(sent, task: task, since: 0, ended: false)
    }

    fileprivate func step(_ task: String, _ doing: String, seq: Int? = nil) -> [ChatBubble] { updateLive(task, since: 0) { $0.start(doing, seq: seq) } }
}

private let none: [ChatBubble] = []

@Suite struct LiveAnswerTests {
    @Test func 보내자마자_말풍선이_생기고_답이_그_자리를_이어받는다() throws {
        let sent = [question("u-1")].startLive("u-1", since: 0)
        let row = try #require(sent.last).rowKey
        #expect(sent.last?.preparing == true)
        var bubbles = sent.bindLive("u-1", task: "t1", since: 0, ended: false).step("t1", "웹 검색")
        #expect(bubbles.last?.live?.doing == "웹 검색")
        bubbles = bubbles.applyDelta("a1", "찾아", task: "t1")
        #expect(bubbles.ids == ["u-1", "a1"])
        #expect(bubbles.last?.rowKey == row)
        #expect(bubbles.last?.live?.done == ["웹 검색"])
        bubbles = bubbles.applyDelta("a1", "봤어요", task: "t1").finalize("a1", "찾아봤어요", at: at(2), task: "t1")
        #expect(bubbles.last?.text == "찾아봤어요")
        #expect(bubbles.last?.rowKey == row)
        #expect(bubbles.last?.live == nil)
        // 서버에서 다시 읽어도 같은 줄이라 읽던 자리가 움직이지 않는다.
        let read = bubbles.confirmSent("u-1", message: "q1", at: at(1)).merging([saved("q1", "user", 1, "t1"), saved("a1", "assistant", 2, "t1")]).bubbles
        #expect(read.ids == ["q1", "a1"])
        #expect(read.last?.rowKey == row)
    }

    @Test func 답을_쓰다가_도구를_쓰면_쓴_글을_두고_그_아래에서_알린다() {
        var bubbles = none.asking().applyDelta("a1", "찾아볼게요.", task: "t1")
        #expect(bubbles.last?.live?.typing == true)
        bubbles = bubbles.step("t1", "웹 검색")
        #expect(bubbles.last?.text == "찾아볼게요.")
        #expect(bubbles.last?.live == LiveAnswer(since: 0, doing: "웹 검색"))
        bubbles = bubbles.step("t1", "웹페이지 읽기").finalize("a1", "고쳐 쓴 답", task: "t1")
        #expect(bubbles.last?.live?.done == ["웹 검색", "웹페이지 읽기"])
        #expect(bubbles.last?.live?.typing == true)
    }

    @Test func 다시_연결할_때마다_같은_일을_또_들어도_한_일로_세지_않는다() {
        let first = LiveAnswer(since: 0).start("웹 검색", seq: 2).start("웹페이지 읽기", seq: 4)
        #expect(first.done == ["웹 검색"] && first.doing == "웹페이지 읽기")
        var back = first
        for _ in 0..<3 {
            back = back.settle().type().start("웹페이지 읽기", seq: 4)
            #expect(back == first)
        }
        #expect(first.start("웹페이지 읽기", seq: 4) == first, "끊기지 않고 또 들음")
        #expect(first.start("웹페이지 읽기", seq: 5).done == ["웹 검색", "웹페이지 읽기"], "같은 툴을 또 시작함")
        #expect(first.settle().start("지도 보기", seq: 4).done == ["웹 검색", "웹페이지 읽기"], "서버가 번호를 새로 셈")
        // 번호가 없으면 들을 때마다 새로 시작한 일이다.
        #expect(LiveAnswer(since: 0).start("웹 검색").start("웹 검색").done == ["웹 검색"])
    }

    @Test func 잇달아_보낸_질문은_말풍선이_하나씩이고_서로의_답을_가져가지_않는다() {
        var bubbles = none.asking().asking("u-2", "t2", minute: 2)
        #expect(bubbles.ids == ["q-t1", "q-t2", "live-u-1", "live-u-2"])
        bubbles = bubbles.step("t2", "날씨 조회")
        #expect(bubbles.lives.map(\.doing) == [nil, "날씨 조회"])
        bubbles = bubbles.applyDelta("a1", "답 1", task: "t1")
        #expect(bubbles.ids == ["q-t1", "q-t2", "a1", "live-u-2"])
        bubbles = bubbles.finalize("a1", "답 1", at: at(3), task: "t1")
        #expect(bubbles.ids == ["q-t1", "q-t2", "a1", "live-u-2"])
        #expect(bubbles.dropLive("t2").ids == ["q-t1", "q-t2", "a1"], "하던 답에 합쳐짐")
        #expect(bubbles.finalize("s", "예약 결과", at: at(4), task: "job").ids == ["q-t1", "q-t2", "a1", "s", "live-u-2"])
    }

    @Test func 응답보다_이벤트가_먼저_와도_말풍선은_하나다() {
        let sent = [question("u-1")].startLive("u-1", since: 0)
        let early = sent.updateLive("t1", since: 9, sending: true) { $0.start("웹 검색") }
        #expect(early.bindLive("u-1", task: "t1", since: 9, ended: false) == early)
        let answered = early.finalize("a1", "답", at: at(2), task: "t1")
        #expect(answered.bindLive("u-1", task: "t1", since: 9, ended: true) == answered)
        #expect(early.dropLive("t1").bindLive("u-1", task: "t1", since: 9, ended: true).ids == ["u-1"], "답 없이 먼저 끝남")
        // 같은 때 다른 기기에서 보낸 글의 태스크를 내 것으로 봤어도 내 말풍선이 따로 생긴다.
        let both = sent.updateLive("other", since: 9, sending: true) { $0 }.bindLive("u-1", task: "t1", since: 9, ended: false)
        #expect(both.map(\.taskId) == [nil, "other", "t1"])
        #expect(Set(both.map(\.rowKey)).count == both.count)
    }

    @Test func 접수되지_않은_글의_말풍선은_없어지고_접수된_것은_남는다() {
        let sent = [question("u-1")].startLive("u-1", since: 0)
        #expect(sent.cancelLive("u-1").ids == ["u-1"])
        let landed = sent.updateLive("t1", since: 0, sending: true) { $0 }
        #expect(landed.cancelLive("u-1") == landed)
    }

    @Test func 승인을_기다렸다가_이어서_하고_한_일은_남는다() {
        var bubbles = none.asking().step("t1", "웹 검색").updateLive("t1", since: 0) { $0.enter(.approval) }
        #expect(bubbles.last?.live == LiveAnswer(since: 0, phase: .approval, done: ["웹 검색"]))
        bubbles = bubbles.updateLive("t1", since: 0) { $0.enter(.working) }
        #expect(bubbles.last?.live == LiveAnswer(since: 0, done: ["웹 검색"]))
        bubbles = bubbles.step("t1", "메일 보내기")
        #expect(bubbles.updateLive("t1", since: 0) { $0.enter(.working) } == bubbles)
    }

    @Test func 실패는_기다리던_자리에서_한_번만_알리고_쓰던_글은_남긴다() {
        let waiting = none.asking().asking("u-2", "t2", minute: 2)
        let failed = waiting.failLive(error("t1"))
        #expect(failed.filter { $0.rowKey == waiting[2].rowKey }.map(\.text) == ["[오류] 까닭"])
        #expect(failed.lives.count == 1)
        #expect(failed.failLive(error("t1")) == failed)
        let writing = none.asking().applyDelta("a1", "쓰던 글", task: "t1").failLive(error("t1"))
        #expect(writing.ids == ["q-t1", "a1", "err"])
        #expect(writing.lives.isEmpty)
        #expect(none.asking().failLive(error(nil)).ids == ["q-t1", "err", "live-u-1"], "태스크를 모르는 오류")
    }

    @Test func 됐는지_모른다고_적힌_답이_있으면_오류로_또_알리지_않는다() {
        let told = none.asking().finalize("a1", "메일 보내기\n됐는지 확인하지 못했습니다. \(unsureSaid)", at: at(2), task: "t1")
        #expect(told.failLive(error("t1")) == told)
        #expect(none.asking().finalize("a1", "찾은 것", at: at(2), task: "t1").failLive(error("t1")).ids == ["q-t1", "a1", "err"])
    }

    @Test func 멈춘_말풍선은_그_자리에_남고_다음_질문이_그_뒤에_온다() {
        let stopped = none.asking().updateLive("t1", since: 0) { $0.enter(.approval) }.stopLive("t1", at: at(2))
        #expect(stopped.last?.live?.phase == .stopped)
        #expect(stopped.asking("u-2", "t2", minute: 3).ids == ["q-t1", "live-u-1", "q-t2", "live-u-2"])
        #expect(stopped.unansweredTasks().isEmpty)
    }

    @Test func 끊긴_사이_저장된_답은_기다리던_말풍선의_자리에_온다() {
        let waiting = none.asking().step("t1", "웹 검색")
        #expect(waiting.stopWriting(at: at(1)) == waiting)
        let read = waiting.merging([saved("q-t1", "user", 1, "t1"), saved("a1", "assistant", 2, "t1")]).bubbles
        #expect(read.ids == ["q-t1", "a1"])
        #expect(read.last?.rowKey == waiting.last?.rowKey)
        #expect(read.lives.isEmpty)
        #expect(waiting.merging([saved("q-t1", "user", 1, "t1")]).bubbles.ids == ["q-t1", "live-u-1"])
    }

    @Test func 다시_연결되면_답이_없는_최근_질문을_서버에_묻는다() {
        func asked(_ messages: ChatMessage...) -> [String] { none.merging(messages).bubbles.unansweredTasks() }
        #expect(none.asking().asking("u-2", "t2", minute: 2).unansweredTasks() == ["t1", "t2"])
        #expect(asked(saved("q1", "user", 1, "t1"), saved("a1", "assistant", 2, "t1"), saved("q2", "user", 3, "t2")) == ["t2"])
        #expect(asked(saved("q1", "user", 1, "t1"), saved("a1", "assistant", 2, "t1")).isEmpty)
        #expect(asked(saved("q1", "user", 1, "t1"), saved("q2", "user", 2, "t2", answeredBy: "t1")) == ["t1"])
        #expect(asked(saved("q1", "user", 1, "t1"), saved("q2", "user", 2, "t2"), saved("a2", "assistant", 3, "t2")) == ["t1"])
        #expect(none.merging((0..<9).map { saved("q\($0)", "user", $0, "t\($0)") }).bubbles.unansweredTasks() == (4...8).map { "t\($0)" })
    }

    @Test func 맡긴_일은_맡긴_자리에_하나씩_있고_대화를_이어_가도_움직이지_않는다() {
        var bubbles = none.asking().showJob(job("j1", "queued"), since: 0, at: at(2)).finalize("a1", "맡았습니다", at: at(3), task: "t1")
            .showJob(job("j2"), since: 0, at: at(4)).asking("u-2", "t2", minute: 5)
        let order = ["q-t1", "live-j1", "a1", "live-j2", "q-t2", "live-u-2"]
        #expect(bubbles.ids == order)
        #expect(bubbles.lives.compactMap(\.job) == ["j1 비교", "j2 비교"])
        bubbles = bubbles.showJob(job("j1"), since: 0, at: at(2)).step("j1", "웹 검색")
            .merging([saved("q-t1", "user", 1, "t1"), saved("a1", "assistant", 3, "t1"), saved("q-t2", "user", 5, "t2")]).bubbles
        #expect(bubbles.ids == order)
        #expect(bubbles[1].live?.doing == "웹 검색")
        #expect(quotes(bubbles).isEmpty)
        #expect(bubbles.unansweredTasks() == ["t2"])
        let latest = [question("q5", 5)].showJob(job("j1"), since: 0, at: at(2))
        #expect(latest.prepending([saved("q1", "user", 1), saved("a3", "assistant", 3)]).ids == ["q1", "live-j1", "a3", "q5"])
    }

    @Test func 맡긴_일이_끝나면_그_줄은_없어지고_결과는_맨_뒤에_온다() {
        let running = none.showJob(job("j1"), since: 0, at: at(1)).asking("u-2", "t2", minute: 2)
        let told = running.finalize("r1", "마쳤습니다", at: at(3), task: "j1")
        #expect(told.ids == ["q-t2", "r1", "live-u-2"])
        #expect(!told.contains { $0.rowKey == running[0].rowKey })
        #expect(told.showJob(job("j1", "completed"), since: 0, at: at(1)) == told)
        #expect(told.showJob(job("j1"), since: 0, at: at(1)) == told, "결과가 온 뒤에 늦게 들은 상태")
        for end in ["canceled", "failed", "completed"] {
            #expect(running.showJob(job("j1", end), since: 0, at: at(1)).ids == ["q-t2", "live-u-2"])
        }
    }

    @Test func 앱을_새로_열면_그때까지_한_일도_보이고_그_뒤에_들은_것은_지우지_않는다() {
        let steps = ["웹 검색", "웹페이지 읽기"]
        let read = LiveAnswer(since: 0).catchUp(steps)
        #expect(read.done == ["웹 검색"] && read.doing == "웹페이지 읽기")
        #expect(read.settle().catchUp(steps) == read)
        let later = read.start("표 만들기")
        #expect(later.catchUp(steps) == later)
        #expect(read.catchUp([]) == read)
        #expect(read.catchUp(nil) == read)
        #expect(read.type().catchUp(steps + ["표 만들기"]).typing)
    }

    @Test func 첫_글자를_기다리는_말풍선은_답으로_세지_않는다() {
        let writing = none.asking().applyDelta("a1", "긴 답", task: "t1")
        let next = writing.asking("u-2", "t2", minute: 2)
        #expect(writing.answerInProgress == "a1")
        #expect(next.sentAbove(answer: "a1", cards: false)?.id == "q-t2")
        #expect(next.applyDelta("a2", "답 2", task: "t2").sentAbove(answer: "a1", cards: false) == nil)
        #expect(none.asking().answerInProgress == nil)
        #expect(none.asking().sentAbove(answer: nil, cards: true)?.id == "q-t1")
    }

    @Test func 말풍선에_보이는_글() {
        let live = LiveAnswer(since: 0)
        #expect(live.text(.online) == "답을 준비하고 있습니다")
        #expect(live.start("웹 검색").text(.online) == "웹 검색")
        #expect(live.enter(.approval).text(.online) == "승인을 기다리고 있습니다.")
        #expect(live.start("웹 검색").text(.connecting) == "서버에 연결하고 있습니다.")
        #expect(live.text(.lost) == "연결이 끊겨 진행 상황을 볼 수 없습니다.")
        #expect(live.enter(.stopped).text(.lost) == "하지 않고 멈췄습니다.")
        #expect([12, 65, 3_725].map(elapsedText) == ["12초", "1분 5초", "1시간 2분"])
    }
}
