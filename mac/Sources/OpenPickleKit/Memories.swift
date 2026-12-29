import Foundation
import Observation

public struct Memory: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public var content: String
    public var createdAt: String?
    public var updatedAt: String?
}

/// "앞으로 이렇게 해 줘"라고 해서 비서가 지키는 규칙. `said` 는 그때 한 말이고, 그 대화를 지웠으면 비어 있다.
public struct Rule: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public var instruction: String
    public var said: String?
    public var enabled: Bool
}

/// 서버가 저장하는 모양. 줄바꿈과 연속 공백은 한 칸으로 줄인다.
func singleLine(_ text: String) -> String { text.split(whereSeparator: \.isWhitespace).joined(separator: " ") }

@MainActor @Observable
public final class MemoriesModel {
    public struct Edit: Sendable {
        /// nil 이면 새로 추가한다.
        public let memory: Memory?
        public var text: String
        /// 추가를 열 때 이미 있던 기억.
        var known: Set<String> = []
        /// 추가하려고 보냈지만 저장됐는지 모르는 글.
        var tried: [[String: JSONValue]] = []

        public var changed: Bool { text != memory?.content ?? "" }
        public var problem: String? { lengthNotice(singleLine(text), 500) }
        public var ready: Bool { changed && !text.isBlank && problem == nil }
    }

    public let list: ListModel<Memory>
    public var edit: Edit?
    /// 찾는 말. 서버의 목록에는 찾기가 없어 이 맥에서 찾는다.
    public var query = ""
    @ObservationIgnored private let api: RuntimeAPI

    init(api: RuntimeAPI) {
        self.api = api
        list = ListModel { await api.list(["memories"]) }
    }

    public var found: [Memory] {
        let wanted = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return wanted.isEmpty ? list.items : list.items.filter { $0.content.localizedCaseInsensitiveContains(wanted) }
    }

    public func open(_ memory: Memory?) {
        edit = Edit(memory: memory, text: memory?.content ?? "", known: Set(list.items.map(\.id)))
        list.notice = nil
    }

    public func close() async {
        let unsure = edit?.tried.isEmpty == false
        (edit, list.notice) = (nil, nil)
        if unsure { await list.refresh() }
    }

    public func save() async {
        guard let edit, edit.ready, !list.busy else { return }
        let body = ["content": JSONValue.string(singleLine(edit.text))]
        if edit.memory == nil { self.edit?.tried.append(body) }
        let outcome = await send("저장됐는지 확인하지 못했습니다. 연결을 확인하고 다시 저장해 주세요.", "저장하지 못했습니다. 다시 시도해 주세요.") {
            if let memory = edit.memory { return await self.update(memory.id, body) }
            let same: @Sendable (Memory, [String: JSONValue]) -> Bool = { .string(singleLine($0.content)) == $1["content"] }
            return await self.api.create(["memories"], body, known: edit.known, tried: edit.tried, same: same) { made in
                same(made, body) ? .saved(made) : await self.update(made.id, body)
            }
        }
        guard case .saved = outcome else { return }
        // 추가한 기억이 남아 있는 찾는 말에 가려지지 않게 한다.
        if edit.memory == nil { query = "" }
        self.edit = nil
    }

    private func update(_ id: String, _ body: [String: JSONValue]) async -> WriteOutcome<Memory> { await api.write("PATCH", ["memories", id], body) }

    public func delete(_ memory: Memory) async {
        let outcome = await send("지워졌는지 확인하지 못했습니다. 다시 시도해 주세요.", "지우지 못했습니다. 다시 시도해 주세요.") {
            await self.api.write("DELETE", ["memories", memory.id])
        }
        guard case .done = outcome else { return }
        edit = nil
        list.remove(memory.id)
    }

    private func send(_ unconfirmed: String, _ failed: String, _ call: () async -> WriteOutcome<Memory>) async -> WriteOutcome<Memory>? {
        let outcome = await list.send(Words(gone: "이 기억은 이미 지워졌습니다.", failed: failed, unconfirmed: unconfirmed), call)
        if case .gone = outcome {
            edit = nil
            await list.refresh()
        }
        return outcome
    }
}

/// 새 규칙은 채팅에서 한 말로만 생긴다. 여기서는 켜고 끄고, 고치고, 지운다.
@MainActor @Observable
public final class RulesModel {
    public struct Edit: Sendable {
        public let rule: Rule
        public var text: String

        public var changed: Bool { singleLine(text) != rule.instruction }
        public var problem: String? { lengthNotice(singleLine(text), 300) }
        public var ready: Bool { changed && !text.isBlank && problem == nil }
    }

    public let list: ListModel<Rule>
    public var edit: Edit?
    @ObservationIgnored private let api: RuntimeAPI

    init(api: RuntimeAPI) {
        self.api = api
        list = ListModel { await api.list(["rules"]) }
    }

    public func open(_ rule: Rule) {
        edit = Edit(rule: rule, text: rule.instruction)
        list.notice = nil
    }

    public func close() { (edit, list.notice) = (nil, nil) }

    /// 서버가 모델에 물어 지킬 수 있는 규칙인지 확인하느라 20초쯤 걸릴 수 있다.
    public func save() async {
        guard let edit, edit.ready else { return }
        let outcome = await send("저장됐는지 확인하지 못했습니다. 연결을 확인하고 다시 저장해 주세요.", "저장하지 못했습니다. 다시 시도해 주세요.") {
            await self.api.write("PATCH", ["rules", edit.rule.id], ["instruction": .string(singleLine(edit.text))], timeout: 60)
        }
        if case .saved = outcome { self.edit = nil }
    }

    public func toggle(_ rule: Rule) async {
        let outcome = await send("바뀌었는지 확인하지 못했습니다. 새로고침해 확인해 주세요.", "규칙을 바꾸지 못했습니다. 다시 시도해 주세요.") {
            await self.api.write("PATCH", ["rules", rule.id], ["enabled": .bool(!rule.enabled)])
        }
        guard case .unconfirmed = outcome else { return }
        await list.refresh()
        guard !list.stale else { return }
        switch list.items.first(where: { $0.id == rule.id })?.enabled {
        case nil: list.tell("이미 지워진 규칙입니다.")
        case rule.enabled: list.tell("바뀌지 않았습니다. 다시 눌러 주세요.")
        default: list.notice = nil
        }
    }

    public func delete(_ rule: Rule) async {
        let outcome = await send("지워졌는지 확인하지 못했습니다. 다시 시도해 주세요.", "지우지 못했습니다. 다시 시도해 주세요.") {
            await self.api.write("DELETE", ["rules", rule.id])
        }
        guard case .done = outcome else { return }
        edit = nil
        list.remove(rule.id)
    }

    private func send(_ unconfirmed: String, _ failed: String, _ call: () async -> WriteOutcome<Rule>) async -> WriteOutcome<Rule>? {
        let outcome = await list.send(Words(gone: "이미 지워진 규칙입니다.", failed: failed, unconfirmed: unconfirmed), call)
        if case .gone = outcome {
            edit = nil
            await list.refresh()
        }
        return outcome
    }
}
