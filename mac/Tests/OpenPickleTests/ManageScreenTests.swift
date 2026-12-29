import AppKit
import FakeServer
import SwiftUI
import Testing
@testable import OpenPickle
@testable import OpenPickleKit

private func at(_ hours: Double) -> String { Date.now.addingTimeInterval(hours * 3_600).ISO8601Format() }

private func filled() -> FakeServer {
    let server = FakeServer()
    let zone = TimeZone.current.identifier
    server.on("GET /schedules", #"""
    {"items":[
      {"id":"s1","title":"아침 브리핑","prompt":"오늘 날씨와 일정을 알려 줘","schedule_type":"weekly","daily_time":"09:00","weekdays":[0,1,2,3,4],"timezone":"\#(zone)","enabled":true,"next_run_at":"\#(at(20))","last_run_at":"\#(at(-4))","last_status":"completed","last_result":"오늘 서울은 맑고 최고 8도입니다.\n일정은 둘입니다.","condition":"비가 온다","stop_when_met":true,"condition_met":false},
      {"id":"s2","title":"환율 확인","prompt":"환율 알려 줘","schedule_type":"interval","interval_seconds":5400,"timezone":"\#(zone)","enabled":true,"next_run_at":"\#(at(1))","last_run_at":"\#(at(-1))","last_status":"failed"},
      {"id":"s3","title":"연말 인사 보내기","prompt":"인사말 써 줘","schedule_type":"once","run_at":"2026-12-31T00:00:00Z","timezone":"\#(zone)","enabled":false}
    ]}
    """#)
    server.on("GET /jobs", #"""
    {"items":[
      {"id":"j1","title":"무선 청소기 비교","status":"running","steps":["웹 검색","후기 읽기","표 만들기"],"created_at":"\#(at(-0.05))"},
      {"id":"j2","title":"강릉 숙소 찾기","status":"completed","line":"세인트존스 호텔이 가장 쌉니다.","message_id":"m1","updated_at":"\#(at(-26))"},
      {"id":"j3","title":"항공권 예약","status":"completed","undone":true,"line":"결제를 승인하지 않아 예약하지 않았습니다.","message_id":"m2","updated_at":"\#(at(-50))"},
      {"id":"j4","title":"보고서 정리","status":"canceled","updated_at":"\#(at(-60))"}
    ]}
    """#)
    server.on("GET /memories", #"""
    {"items":[{"id":"mem1","content":"매운 음식을 못 먹는다","updated_at":"\#(at(-3))"},{"id":"mem2","content":"회의는 되도록 오후에 잡는다. 월요일 오전에는 늘 팀 회의가 있어서 다른 약속을 넣지 않는다.","updated_at":"\#(at(-300))"}]}
    """#)
    server.on("GET /rules", #"""
    {"items":[{"id":"r1","instruction":"답은 세 문장 안으로 한다","said":"앞으로 답은 짧게 해 줘","enabled":true},{"id":"r2","instruction":"금액은 원화로 바꿔 함께 적는다","said":"","enabled":false}]}
    """#)
    server.on("GET /vault/items", #"""
    {"items":[{"id":"vlt_1","kind":"login","label":"cgv-main","domains":["cgv.co.kr","m.cgv.co.kr"],"fields":["username","password"],"login_host":"m.cgv.co.kr","created_at":"\#(at(-200))"},{"id":"vlt_2","kind":"card","label":"생활비 카드","domains":["pay.example.com"],"fields":["number"],"created_at":"\#(at(-900))"}]}
    """#)
    server.on("GET /vault/uses", #"{"items":[{"label":"cgv-main","host":"m.cgv.co.kr","fields":["username","password"],"used_at":"\#(at(-5))"},{"label":null,"host":"shop.example.com","fields":["number"],"used_at":"\#(at(-90))"}]}"#)
    return server
}

@MainActor
private func window(_ manage: ManageModel, dark: Bool = false) -> NSWindow {
    NSApplication.shared.setActivationPolicy(.prohibited)
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 780, height: 700), styleMask: [.titled, .fullSizeContentView], backing: .buffered, defer: false)
    window.isReleasedWhenClosed = false
    window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
    window.contentView = NSHostingView(rootView: ManagePages(manage: manage, onOpenResult: { _ in }).background(Color.ink(Ink.canvas)))
    return window
}

@MainActor
@Test func everyManagePageIsDrawn() async throws {
    let manage = ManageModel(api: filled().api)
    await manage.refresh()
    #expect(ManageModel.Page.allCases.map(manage.summary) == ["3개", "1개 남음", "2개", "1개", "2개"])
    let light = window(manage)
    func draw(_ name: String) async throws {
        try await Task.sleep(for: .milliseconds(250))
        picture(light.contentView, "manage-\(name)")
    }
    for page in ManageModel.Page.allCases {
        manage.page = page
        try await draw(page.rawValue)
    }
    await manage.vault.showUses()
    try await draw("vault-uses")
    manage.vault.hideUses()
    manage.vault.add()
    (manage.vault.edit!.kind, manage.vault.edit!.label) = (.card, "생활비 카드")
    try await draw("vault-add")

    manage.page = .schedules
    manage.schedules.open(manage.schedules.list.items[0])
    try await draw("schedule-weekly")
    manage.schedules.open(nil)
    try await draw("schedule-add")
    manage.schedules.edit!.draft.kind = .interval
    try await draw("schedule-interval")
    manage.page = .rules
    manage.rules.open(manage.rules.list.items[0])
    try await draw("rule-edit")

    let dark = window(manage, dark: true)
    manage.page = .jobs
    try await Task.sleep(for: .milliseconds(250))
    picture(dark.contentView, "manage-jobs-dark")
}

/// 한글을 조합하던 중에 저장해도 마지막 글자까지 간다.
@MainActor
@Test(.focus) func savingKeepsTheLetterBeingComposed() async throws {
    let server = filled()
    server.on("POST /memories", #"{"id":"mem3","content":"안녕하세요"}"#)
    let manage = ManageModel(api: server.api)
    await manage.refresh()
    let window = window(manage)

    func compose(_ text: NSTextView, _ before: String, _ last: String) async throws {
        window.makeFirstResponder(text)
        let none = NSRange(location: NSNotFound, length: 0)
        text.insertText(before, replacementRange: none)
        text.setMarkedText(last, selectedRange: NSRange(location: 1, length: 0), replacementRange: none)
        // 화면이 다시 그려져도 조합하던 글자가 남아 있다.
        try await Task.sleep(for: .milliseconds(100))
        #expect(text.hasMarkedText())
        endComposing(in: window)
        #expect(!text.hasMarkedText())
    }
    func views<Found: NSView>(_ type: Found.Type, _ view: NSView) -> [Found] { ((view as? Found).map { [$0] } ?? []) + view.subviews.flatMap { views(type, $0) } }

    manage.page = .memories
    manage.memories.open(nil)
    try await Task.sleep(for: .milliseconds(300))
    try await compose(try #require(views(NSTextView.self, window.contentView!).first { !$0.isFieldEditor }), "안녕하세", "요")
    await manage.memories.save()
    #expect(server.requests("POST /memories").map(\.body) == [["content": .string("안녕하세요")]])

    manage.page = .schedules
    manage.schedules.open(nil)
    try await Task.sleep(for: .milliseconds(300))
    let field = try #require(views(NSTextField.self, window.contentView!).first { $0.isEditable })
    window.makeFirstResponder(field)
    try await compose(try #require(field.currentEditor() as? NSTextView), "아침 날", "씨")
    #expect(manage.schedules.edit?.draft.title == "아침 날씨")
}
