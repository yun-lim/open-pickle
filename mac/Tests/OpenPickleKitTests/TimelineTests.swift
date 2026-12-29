import Foundation
import Testing
@testable import OpenPickleKit

/// 폰 앱의 ChatTimelineTest.kt, SkippedHistoryTest.kt, ReplyQuoteTest.kt 와 같은 경우들.

private func at(_ minute: Int) -> Date { serverTime("2026-12-27T01:00:00Z")!.addingTimeInterval(Double(minute) * 60) }

private func msg(_ id: String, _ role: String, _ text: String? = nil, files: [FileInfo]? = nil) -> ChatMessage {
    ChatMessage(id: id, conversationId: "c", role: role, text: text ?? id, attachments: files)
}

private func saved(_ id: String, _ role: String, _ minute: Int, _ text: String? = nil) -> ChatMessage {
    ChatMessage(id: id, conversationId: "c", role: role, text: text ?? id, createdAt: serverText(at(minute)))
}

private func user(_ id: String, _ text: String, _ issue: DeliveryIssue? = nil, minute: Int? = nil) -> ChatBubble {
    ChatBubble(id: id, fromUser: true, text: text, issue: issue, createdAt: minute.map(at))
}

private func reply(_ id: String, _ text: String, minute: Int? = nil) -> ChatBubble {
    ChatBubble(id: id, fromUser: false, text: text, createdAt: minute.map(at))
}

extension [ChatBubble] {
    var ids: [String] { map(\.id) }
}

private let none: [ChatBubble] = []

@Suite struct TimelineTests {
    @Test func 서버_기록에서_사용자의_말과_답만_차례대로_보인다() {
        let merge = none.merging([
            msg("m1", "user"), msg("m2", "tool"), msg("m3", "system"), msg("m4", "assistant"), msg("m5", "assistant", "   "),
        ])
        #expect(merge == HistoryMerge(bubbles: [user("m1", "m1"), reply("m4", "m4")]))
    }

    @Test func 같은_글은_하나만_남고_서버의_글이_이긴다() {
        let merge = [user("m1", "일정"), reply("m4", "오전 10시")].merging([msg("m1", "user", "일정"), msg("m4", "assistant", "오전 10시 회의")])
        #expect(merge.bubbles == [user("m1", "일정"), reply("m4", "오전 10시 회의")])
    }

    @Test func 파일은_그_글에_남고_글_없이_파일만_있어도_된다() {
        let photo = FileInfo(id: "file_1", name: "영수증.jpg", mime: "image/jpeg", size: 1_200, kind: "image")
        let report = FileInfo(id: "file_2", name: "보고서.pdf", mime: "application/pdf", size: 2_621_440, kind: "pdf")
        let twice = [("u-0", photo), ("u-1", report)].map { ChatBubble(id: $0, fromUser: true, text: "", issue: .unconfirmed, files: [$1]) }
        let merge = twice.merging([msg("m1", "user", "", files: [photo]), msg("m2", "assistant", "만들었습니다.", files: [report])])
        #expect(merge.confirmed == ["u-0"])
        #expect(merge.bubbles.ids == ["m1", "m2", "u-1"])
        #expect(merge.bubbles.map(\.files) == [[photo], [report], [report]])
        #expect(none.applyDelta("m2", "만들").finalize("m2", "만들었습니다.", files: [report])[0].files == [report])
    }

    @Test func 보낸_말풍선이_서버의_글이_되고_겹치지_않는다() {
        let merge = [user("u-0", "메일 보내줘", .unconfirmed)].merging([msg("m1", "user", "메일 보내줘"), msg("m2", "assistant", "보냈어요.")])
        #expect(merge == HistoryMerge(bubbles: [user("m1", "메일 보내줘"), reply("m2", "보냈어요.")], confirmed: ["u-0"]))
    }

    @Test func 서버의_글_하나는_말풍선_하나와만_짝짓는다() {
        let merge = [user("u-0", "네"), user("u-1", "네"), user("u-2", "네")].merging([msg("m1", "user", "네"), msg("m2", "user", "네")])
        #expect(merge == HistoryMerge(bubbles: [user("m1", "네"), user("m2", "네"), user("u-2", "네")], confirmed: ["u-0", "u-1"]))
    }

    @Test func 쓰는_중인_답과_보내지_못한_글은_서버_기록_뒤에_남는다() {
        let merge = [user("m1", "질문"), reply("m9", "쓰는 중"), user("u-3", "거절된 글", .rejected)]
            .merging([msg("m1", "user", "질문"), msg("m2", "assistant", "이전 답")])
        #expect(merge.bubbles.ids == ["m1", "m2", "m9", "u-3"])
        #expect(merge.bubbles.last?.issue == .rejected)
    }

    @Test func 이미_알던_같은_글로는_새로_보낸_글을_확인하지_않는다() {
        let server = (1...160).map { msg("m\($0)", "user", "같은 말") }
        let local = server.map { user($0.id, $0.text) } + [user("u-1", "같은 말", .unconfirmed), user("u-2", "같은 말", .rejected)]
        let merge = local.merging(server)
        #expect(merge.bubbles == local)
        #expect(merge.confirmed.isDisjoint(with: ["u-1", "u-2"]))
    }

    @Test func 조각은_이어_붙고_다_쓴_답은_통째로_바뀐다() {
        let arriving = none.applyDelta("m2", "오전 ").applyDelta("m2", "10시")
        #expect(arriving == [reply("m2", "오전 10시")])
        #expect(arriving.finalize("m2", "오전 10시에 회의") == [reply("m2", "오전 10시에 회의")])
    }

    @Test func 앞에서_이어_읽은_글은_최근_글을_다시_읽어도_제자리에_남는다() {
        let bubbles = none.merging([saved("m3", "user", 3), saved("m4", "assistant", 4)], gap: true).bubbles
            .prepending([saved("m1", "user", 1), saved("t", "tool", 2), saved("m3", "user", 3)])
        #expect(bubbles.ids == ["m1", "m3", "m4"])
        let latest = [saved("m4", "assistant", 4), saved("m5", "assistant", 5)]
        #expect(!hasGap(at(4), latest))
        #expect(bubbles.merging(latest).bubbles.ids == ["m1", "m3", "m4", "m5"])
    }

    @Test func 못_본_글이_한_쪽보다_많으면_최근_글부터_다시_잇는다() {
        let local = none.merging([saved("m1", "user", 1), saved("m2", "assistant", 2)]).bubbles + [user("u-1", "보내지 못한 글", .notSent)]
        let latest = [saved("m60", "user", 60), saved("m61", "assistant", 61)]
        #expect(hasGap(at(2), latest))
        #expect(hasGap(nil, latest))
        #expect(local.merging(latest, gap: true).bubbles.ids == ["m60", "m61", "u-1"])
    }

    @Test func 서버에_글이_없으면_읽었던_글만_버린다() {
        let read = [user("m1", "질문", minute: 1), reply("m2", "답", minute: 2)]
        let shown = read + [user("m9", "방금 보낸 글", minute: 9), user("u-1", "보내지 못한 글", .notSent)]
        #expect(shown.dropDeleted(readUntil: at(2)).ids == ["m9", "u-1"])
        #expect(read.dropDeleted(readUntil: nil).ids == ["m1", "m2"], "처음 읽는 것이면 지운 것이 아니다")
    }

    @Test func 하고_있는_맡긴_일의_줄은_늘_남는다() {
        let job = ChatBubble(id: "live-j1", fromUser: false, text: "", createdAt: at(1), taskId: "j1", live: LiveAnswer(since: 0, job: "청소기 비교"))
        #expect([job].merging([saved("m60", "user", 60)], gap: true).bubbles.ids == ["live-j1", "m60"])
        #expect([job].dropDeleted(readUntil: at(2)).ids == ["live-j1"])
    }

    @Test func 앞의_글에_같은_말이_있어도_접수된_것으로_보지_않는다() {
        #expect([user("u-1", "네", .unconfirmed)].prepending([saved("m1", "user", 1, "네")]).ids == ["m1", "u-1"])
        let merge = [user("u-1", "네", .notSent)].merging([saved("m1", "user", 1, "네")])
        #expect(merge.bubbles.ids == ["m1", "u-1"])
        #expect(merge.confirmed.isEmpty)
    }

    @Test func 답이_나오는_중에_예약_결과가_와도_서버_순서와_같다() {
        var bubbles = [user("q", "질문", minute: 1)].applyDelta("a", "답의 ", task: "task_a")
            .finalize("s", "아침 브리핑", at: at(2), task: "task_s").applyDelta("a", "뒷부분", task: "task_a")
        #expect(bubbles.map(\.text) == ["질문", "아침 브리핑", "답의 뒷부분"])
        bubbles = bubbles.finalize("a", "답 전체", at: at(3), task: "task_a")
        #expect(bubbles.ids == ["q", "s", "a"])
        #expect(bubbles.merging([saved("q", "user", 1), saved("s", "assistant", 2), saved("a", "assistant", 3)]).bubbles.ids == bubbles.ids)
    }

    @Test func 중간에_멈춘_답은_새_글_뒤로_밀리지_않는다() {
        let writing = [user("q", "질문", minute: 1)].applyDelta("a", "메일을 보낼", task: "task_a")
        #expect(writing.stopWriting(at: at(2), task: "다른 일").last?.createdAt == nil)
        let bubbles = writing.stopWriting(at: at(2), task: "task_a").finalize("s", "예약 결과", at: at(3))
        #expect(bubbles.merging([saved("q", "user", 1), saved("s", "assistant", 3)]).bubbles.ids == ["q", "a", "s"])
    }

    @Test func 보낸_글이_서버_기록으로_먼저_들어왔으면_하나만_남는다() {
        let known = user("m1", "안녕", minute: 1)
        #expect([user("u-1", "안녕")].confirmSent("u-1", message: "m1", at: at(1)) == [known])
        #expect([known, user("u-1", "안녕")].confirmSent("u-1", message: "m1", at: at(1)) == [known])
    }

    @Test(arguments: [nil, .unconfirmed] as [DeliveryIssue?])
    func 지난_대화의_같은_글을_방금_보낸_글로_보지_않는다(_ issue: DeliveryIssue?) {
        let old = saved("m1", "user", 1, "일정 알려줘")
        var sent = user("u-1", "일정 알려줘", issue)
        sent.sentAfter = at(59)
        let merge = [sent].merging([old], gap: true)
        #expect(merge.bubbles.ids == ["m1", "u-1"])
        #expect(merge.confirmed.isEmpty)
        let landed = [sent].merging([old, saved("m2", "user", 60, "일정 알려줘")], gap: true)
        #expect(landed.bubbles.ids == ["m1", "m2"])
        #expect(landed.confirmed == ["u-1"])
    }

    @Test func 오래_끊긴_사이_다른_기기에서_보낸_같은_글을_내_글로_보지_않는다() {
        final class Uptime { var millis = 5_000 }
        let uptime = Uptime()
        var clock = ServerClock { uptime.millis }
        #expect(clock.now == nil)
        clock.hear(serverText(at(1)))
        clock.hear("")
        #expect(clock.now == at(1))
        // 다섯 시간 끊겨 있다가 "응"을 보냈지만 답을 받지 못했다.
        uptime.millis += 5 * 3_600_000
        let sentAt = at(1).addingTimeInterval(5 * 3_600)
        #expect(clock.now == sentAt)
        let shown = [reply("m1", "어때요?", minute: 1)]
        var lost = newBubble("u-1", "응", shown: shown, serverNow: clock.now)
        lost.issue = .unconfirmed
        let known = [saved("m1", "assistant", 1), saved("m2", "user", 121, "응")]
        let merge = (shown + [lost]).merging(known)
        #expect(merge.bubbles.ids == ["m1", "m2", "u-1"])
        #expect(!merge.confirmed.contains("u-1"))
        // 서버에 닿았으면 어림한 시각이 조금 앞서도 내 글로 본다.
        var mine = saved("m3", "user", 1, "응")
        mine.createdAt = serverText(sentAt.addingTimeInterval(-20))
        #expect((shown + [lost]).merging(known + [mine]).bubbles.ids == ["m1", "m2", "m3"])
        // 시각을 어림하지 못하면 화면에 있는 마지막 글 뒤로 본다.
        #expect(newBubble("u-2", "응", shown: shown).sentAfter == at(1))
        #expect(newBubble("u-3", "응", shown: [], serverNow: sentAt).sentAfter == nil)
    }

    @Test func 보낸_시각의_경계는_백만분의_일_초까지_가린다() {
        var lost = user("u-1", "응", .unconfirmed)
        lost.sentAfter = serverTime("2026-12-27T01:00:00.123456Z")
        var same = saved("m1", "user", 1, "응")
        same.createdAt = "2026-12-27T01:00:00.123456Z"
        #expect([lost].merging([same]).confirmed.isEmpty)
        same.createdAt = "2026-12-27T01:00:00.123457+00:00"
        #expect([lost].merging([same]).confirmed == ["u-1"])
    }

    @Test func 답이_나오는_중에_보내면_그_답이_끝날_때까지_내_글을_보인다() {
        var bubbles = [user("q1", "질문 1", minute: 1)]
        #expect(bubbles.answerInProgress == nil)
        bubbles = bubbles.applyDelta("a1", "긴 답", task: "t1")
        let writing = bubbles.answerInProgress
        #expect(writing == "a1")
        bubbles = bubbles.adding(newBubble("u-2", "질문 2", shown: bubbles))
        #expect(bubbles.sentAbove(answer: writing, cards: false)?.id == "u-2")
        bubbles = bubbles.confirmSent("u-2", message: "q2", at: at(2)).finalize("a1", "긴 답 끝", at: at(3))
        #expect(bubbles.sentAbove(answer: writing, cards: false)?.id == "q2")
        #expect(bubbles.applyDelta("a2", "답 2", task: "t2").sentAbove(answer: writing, cards: false) == nil)
        #expect([user("q1", "질문 1")].sentAbove(answer: nil, cards: false) == nil)
        #expect([user("q1", "질문 1")].sentAbove(answer: nil, cards: true)?.id == "q1")
    }

    @Test func 보낸_말풍선이_없어졌어도_접수되면_다시_보인다() {
        let sent = user("u-1", "안녕")
        let bubbles = [user("m1", "안녕", minute: 1)].applyDelta("a", "네", task: "task_a")
        let confirmed = bubbles.keepSent(sent, message: "m2").confirmSent("u-1", message: "m2", at: at(2))
        #expect(confirmed.ids == ["m1", "m2", "a"])
        #expect(confirmed.keepSent(sent, message: "m2") == confirmed)
        #expect((bubbles + [sent]).keepSent(sent, message: "m2") == bubbles + [sent])
    }

    @Test func 답이_나오는_중에_다음_글을_보내도_다시_읽을_때_순서가_같다() {
        var bubbles = [user("q1", "질문 1", minute: 1)].applyDelta("a1", "답 1", task: "t1").adding(user("u-2", "질문 2"))
        #expect(bubbles.ids == ["q1", "u-2", "a1"])
        bubbles = bubbles.applyDelta("a2", "답 2", task: "t2").confirmSent("u-2", message: "q2", at: at(2))
        #expect(bubbles.ids == ["q1", "q2", "a1", "a2"])
        let asked = [saved("q1", "user", 1), saved("q2", "user", 2)]
        #expect(bubbles.merging(asked).bubbles.ids == bubbles.ids)
        let done = bubbles.finalize("a1", "답 1", at: at(3)).finalize("a2", "답 2", at: at(4))
        #expect(done.merging(asked + [saved("a1", "assistant", 3), saved("a2", "assistant", 4)]).bubbles.ids == done.ids)
        #expect(bubbles.finalize("a2", "답 2", at: at(3)).finalize("a1", "답 1", at: at(4)).ids == ["q1", "q2", "a2", "a1"], "나중 질문의 답이 먼저 끝남")
    }

    @Test func 다시_연결된_뒤_이어지는_답은_그_사이_온_결과_뒤에_남는다() {
        let bubbles = [user("q", "질문", minute: 1)].applyDelta("a", "답의 ", task: "task_a").stopWriting(at: at(1))
            .applyDelta("a", "뒷부분").finalize("s", "예약 결과", at: at(2))
        #expect(bubbles.map(\.text) == ["질문", "예약 결과", "답의 뒷부분"])
        #expect(bubbles.stopWriting(at: at(1)).finalize("a", "답 전체", at: at(3)).ids == ["q", "s", "a"])
    }

    @Test func 다시_연결해_여기까지의_글을_받으면_바꾸고_그_뒤를_잇는다() {
        let asked = [user("q", "질문", minute: 1)]
        for before in [asked, asked.applyDelta("a", "첫째. ", task: "t").stopWriting(at: at(1))] {
            let replaced = before.finalize("a", "첫째. 둘째. ", task: "t")
            #expect(replaced.map(\.text) == ["질문", "첫째. 둘째. "])
            let more = replaced.applyDelta("a", "셋째.", task: "t")
            #expect(more.map(\.text) == ["질문", "첫째. 둘째. 셋째."])
            #expect(more.answerInProgress == "a")
        }
    }

    @Test func 끊긴_사이_쌓인_글은_그동안_글을_보냈어도_건너뛰지_않는다() {
        var mark = ReadMark()
        let read = [user("m1", "질문", minute: 1)]
        mark.lose(read)
        #expect(mark.until == nil)
        mark.catchUp(read, online: true)
        mark.lose(read)
        mark.lose(read + [user("m99", "끊긴 동안 보낸 글", minute: 99)])
        #expect(mark.until == at(1))
        #expect(hasGap(mark.until, [saved("m50", "assistant", 50), saved("m99", "user", 99)]))
        mark.catchUp(read, online: false)
        #expect(!mark.caughtUp)
        #expect(mark.until == at(1))
    }

    @Test func 날짜가_바뀌는_곳에만_날짜를_넣는다() throws {
        var seoul = Calendar(identifier: .gregorian)
        seoul.timeZone = try #require(TimeZone(identifier: "Asia/Seoul"))
        let times = ["2026-12-26T14:59:00Z", "2026-12-26T15:00:00Z", "2026-12-26T23:00:00Z", nil]
        let bubbles = times.enumerated().map { ChatBubble(id: "m\($0)", fromUser: true, text: "글", createdAt: serverTime($1)) }
        let now = try #require(serverTime("2026-12-27T03:00:00Z"))
        let rows = chatRows(bubbles, now: now, calendar: seoul)
        #expect(rows.map { if case .day(_, let label) = $0 { label } else { $0.key } }
            == ["12월 26일 토요일", "chat:m0", "12월 27일 일요일", "chat:m1", "chat:m2", "chat:m3"])
        #expect(dayLabel(try #require(serverTime("2025-12-31T03:00:00Z")), now: now, calendar: seoul) == "2025년 12월 31일 수요일")
    }

    @Test func 앞의_글을_읽지_않은_맡긴_일은_읽을_때까지_보이지_않는다() {
        func job(_ id: String, _ minute: Int) -> ChatBubble {
            ChatBubble(id: id, fromUser: false, text: "", createdAt: at(minute), taskId: id, live: LiveAnswer(since: 0, job: id))
        }
        let all = [job("j1", 1), user("m2", "옛 글", minute: 2), job("j3", 3), job("j5", 5), user("m6", "최근 글", minute: 6), job("j7", 7)]
        func shown(_ after: String?, _ older: Bool) -> [String] {
            chatRows(all, skippedAfter: after, hasOlder: older).compactMap { if case .message(let bubble) = $0 { bubble.id } else { nil } }
        }
        #expect(shown(nil, false) == ["j1", "m2", "j3", "j5", "m6", "j7"])
        #expect(shown(nil, true) == ["m2", "j3", "j5", "m6", "j7"])
        #expect(shown("m2", false) == ["j1", "m2", "m6", "j7"])
    }
}

// MARK: 찾은 옛 글과 최근 글 사이

@Suite struct SkippedHistoryTests {
    /// 다섯 번째마다 툴 기록이라 그리지 않는다.
    private let all = (0..<100).map { saved("m\($0)", $0 % 5 == 4 ? "tool" : $0 % 2 == 0 ? "user" : "assistant", $0) }

    private func shown(_ range: Range<Int>) -> [String] { range.filter { $0 % 5 != 4 }.map { "m\($0)" } }
    private func number(_ id: String) -> Int { Int(id.dropFirst())! }

    private func before(_ id: String?, _ size: Int) -> MessagePage {
        let end = id.map(number) ?? all.count
        let from = max(0, end - size)
        return MessagePage(items: Array(all[from..<end]), nextCursor: from > 0 ? all[from].id : nil)
    }

    private func from(_ id: String, _ size: Int) -> MessagePage {
        let from = number(id), end = min(all.count, from + size)
        return MessagePage(items: Array(all[from..<end]), nextCursor: from > 0 ? id : nil, newerCursor: end < all.count ? all[end].id : nil)
    }

    private func recent(_ size: Int = 10) -> (bubbles: [ChatBubble], cursor: String?) {
        let page = before(nil, size)
        return (none.merging(page.items).bubbles, page.nextCursor)
    }

    @Test func 옛_글은_최근_글_앞에_놓이고_사이는_빈_곳으로_남는다() {
        let (bubbles, cursor) = recent()
        let past = bubbles.openPast(from("m20", 10), skipped: nil, olderCursor: cursor)
        #expect(past.bubbles.ids == shown(20..<30) + shown(90..<100))
        #expect(past.skipped == SkippedHistory(after: "m28", newer: "m30", older: "m90"))
        #expect(past.olderCursor == "m20")
        // 다른 옛 글을 찾아가면 앞서 열어 둔 옛 글을 버린다.
        let second = past.bubbles.openPast(from("m50", 10), skipped: past.skipped, olderCursor: past.olderCursor)
        #expect(second.bubbles.ids == shown(50..<60) + shown(90..<100))
        #expect(second.skipped == SkippedHistory(after: "m58", newer: "m60", older: "m90"))
    }

    @Test func 최근_글까지_닿으면_빈_곳이_없다() {
        let (bubbles, cursor) = recent()
        for (start, size, older) in [("m85", 10, "m85"), ("m80", 10, "m80"), ("m0", 100, nil)] as [(String, Int, String?)] {
            let past = bubbles.openPast(from(start, size), skipped: nil, olderCursor: cursor)
            #expect(past.bubbles.ids == shown(number(start)..<100))
            #expect(past.skipped == nil)
            #expect(past.olderCursor == older)
        }
        #expect(bubbles.openPast(from("m24", 1), skipped: nil, olderCursor: cursor) == PastHistory(bubbles: bubbles, skipped: nil, olderCursor: cursor))
    }

    @Test func 저장되지_않은_글은_맨_뒤에_남는다() throws {
        let (bubbles, cursor) = recent()
        let all = bubbles + [user("u-1", "보내는 중")]
        let past = all.openPast(from("m20", 10), skipped: nil, olderCursor: cursor)
        #expect(past.bubbles.recentOnly(try #require(past.skipped)) == all)
    }

    @Test func 어느_쪽부터_채워도_빠짐과_겹침_없이_이어진다() throws {
        var random = SystemRandomNumberGenerator()
        for _ in 0..<300 {
            let (latest, cursor) = recent(.random(in: 1..<30, using: &random))
            let target = try #require((0..<100).filter { $0 % 5 != 4 }.randomElement(using: &random))
            let past = latest.openPast(from("m\(target)", .random(in: 1..<30, using: &random)), skipped: nil, olderCursor: cursor)
            var (bubbles, skipped) = (past.bubbles, past.skipped)
            var pages = 0
            while let gap = skipped {
                let missing = number(gap.newer)..<number(gap.older)
                #expect(!missing.isEmpty && !bubbles.contains { missing.contains(number($0.id)) }, "\(target)")
                let above = Bool.random(using: &random)
                let size = Int.random(in: 1..<30, using: &random)
                (bubbles, skipped) = bubbles.fillSkipped(gap, above ? from(gap.newer, size) : before(gap.older, size), fromAbove: above)
                pages += 1
                try #require(pages < 200)
            }
            #expect(bubbles.ids == shown(min(target, number(bubbles[0].id))..<100), "\(target)")
        }
    }

    @Test func 빈_곳은_한_줄이고_그_뒤에는_날짜를_다시_보인다() throws {
        let (bubbles, cursor) = recent()
        let past = bubbles.openPast(from("m20", 3), skipped: nil, olderCursor: cursor)
        #expect(chatRows(past.bubbles, skippedAfter: past.skipped?.after).prefix(7).map(\.key)
            == ["day:m20", "chat:m20", "chat:m21", "chat:m22", "skipped", "day:m90", "chat:m90"])
    }
}

// MARK: 인용

@Suite struct QuoteTests {
    private func asked(_ id: String, _ task: String, replyTo: String? = nil, answeredBy: String? = nil) -> ChatBubble {
        ChatBubble(id: id, fromUser: true, text: "질문 \(id)", createdAt: at(1), taskId: task, replyTo: replyTo, answeredBy: answeredBy)
    }

    private func answer(_ id: String, _ task: String?, error: Bool = false) -> ChatBubble {
        ChatBubble(id: id, fromUser: false, text: "답 \(id)", isError: error, createdAt: at(1), taskId: task)
    }

    private func quoted(_ bubbles: ChatBubble...) -> [String: String] { quotes(bubbles).mapValues(\.id) }

    @Test func 답과_질문_사이에_다른_말이_끼었을_때만_질문을_단다() {
        #expect(quoted(asked("q1", "t1"), answer("a1", "t1"), asked("q2", "t2"), answer("a2", "t2")).isEmpty)
        #expect(quoted(asked("q1", "t1"), asked("q2", "t2"), answer("a1", "t1"), answer("a2", "t2")) == ["a1": "q1", "a2": "q2"])
        #expect(quoted(asked("q1", "t1"), answer("r1", "job"), answer("a1", "t1")) == ["a1": "q1"])
        #expect(quoted(asked("q1", "t1"), answer("a1", "t1"), answer("e", nil, error: true), answer("a2", "t1")).isEmpty)
        #expect(quoted(asked("q1", "t1"), asked("q2", "t2"), answer("e", "t1", error: true), answer("a2", "t2")) == ["e": "q1", "a2": "q2"])
        #expect(quoted(asked("q1", "t1"), asked("q2", "t2", answeredBy: "t1"), answer("a1", "t1")).isEmpty)
    }

    @Test func 첫_글자를_기다리는_말풍선에는_달지_않고_멈춘_것에는_단다() {
        var waiting = ChatBubble(id: "live-1", fromUser: false, text: "", taskId: "t1", live: LiveAnswer(since: 0))
        #expect(quoted(asked("q1", "t1"), asked("q2", "t2"), waiting).isEmpty)
        (waiting.createdAt, waiting.live) = (at(1), LiveAnswer(since: 0, phase: .stopped))
        #expect(quoted(asked("q1", "t1"), asked("q2", "t2"), waiting) == ["live-1": "q1"])
    }

    @Test func 답장한_글에는_고른_글을_단다() {
        #expect(quoted(asked("q1", "t1"), answer("a1", "t1"), asked("q2", "t2", replyTo: "a1")) == ["q2": "a1"])
        #expect(quoted(asked("q2", "t2", replyTo: "gone")).isEmpty)
        #expect(Quote(reply("a1", "\n## 오늘 할 일\n- **장보기**")).line == "오늘 할 일")
        #expect(Quote(user("q1", "**별표** 그대로\n둘째 줄")).line == "**별표** 그대로")
        #expect(Quote(ChatBubble(id: "q2", fromUser: true, text: "", files: [FileInfo(id: "f", name: "영수증.jpg", mime: "image/jpeg")])).line == "영수증.jpg")
    }

    @Test func 서버에_저장된_글에만_답장할_수_있다() {
        #expect(answer("a1", "t1").canReply)
        #expect(!reply("a1", "쓰는 중").canReply)
        #expect(!user("u-1", "보내지 못함", .rejected).canReply)
        #expect(!answer("e", "t1", error: true).canReply)
        #expect(!reply("live-1", "", minute: 1).canReply)
    }

    @Test func 합쳐진_말의_일은_따로_답이_없이_끝난다() {
        let bubbles = [asked("q1", "t1"), asked("q2", "t2"), answer("a1", "t1")]
        #expect(bubbles.endedWithoutAnswer(TaskInfo(id: "t2", status: "completed")))
        #expect(!bubbles.endedWithoutAnswer(TaskInfo(id: "t2", status: "running")))
        #expect(!bubbles.endedWithoutAnswer(TaskInfo(id: "t1", status: "completed")))
        #expect(![asked("q1", "t1"), asked("q2", "t2", answeredBy: "t1")].endedWithoutAnswer(TaskInfo(id: "t2", status: "completed")))
        // 받던 글이 있어도 합쳐진 말이면 버린다.
        var partial = answer("a2", "t2")
        partial.createdAt = nil
        let merged = ChatMessage(id: "q2", role: "user", text: "우산도", taskId: "t2", replyToMessageId: "a0", answeredByTaskId: "t1")
        let read = [partial].merging([merged]).bubbles
        #expect(read.ids == ["q2"])
        #expect(read[0].replyTo == "a0" && read[0].answeredBy == "t1")
    }
}
