import Foundation
import Observation

/// 관리 창의 목록 하나. `unsupported` 는 그 기능이 없거나 꺼진 서버다.
public enum ListState<Item: Sendable>: Sendable {
    case loading, items([Item]), unsupported, signInRequired, unavailable
}

/// 목록의 하나를 만들고, 고치고, 지운 결과. `gone` 은 이미 지워진 것이고, `unconfirmed` 는 서버가 처리했는지 모르는 것이다.
public enum WriteOutcome<Item: Sendable>: Sendable {
    case saved(Item), done, gone, rejected(String), signInRequired, unconfirmed, unavailable
}

public struct ListNotice: Equatable, Sendable {
    public let text: String
    public var isError = true
}

/// 하지 못했을 때의 말. 까닭을 서버가 적어 주었으면 그 말을 보인다.
struct Words {
    let gone: String
    let failed: String
    let unconfirmed: String
}

@MainActor @Observable
public final class ListModel<Item: Codable & Sendable & Identifiable> where Item.ID == String {
    public private(set) var state = ListState<Item>.loading
    /// 바꾸는 중이다. 한 번에 하나만 보낸다.
    public private(set) var busy = false
    /// 보던 목록을 다시 읽지 못했다.
    public private(set) var stale = false
    public var notice: ListNotice?

    @ObservationIgnored private let read: @Sendable () async -> ListState<Item>
    @ObservationIgnored private var changes = 0

    init(read: @escaping @Sendable () async -> ListState<Item>) { self.read = read }

    public var items: [Item] { if case .items(let items) = state { items } else { [] } }
    public var loaded: Bool { if case .items = state { true } else { false } }

    public func load() async {
        state = .loading
        notice = nil
        await refresh()
    }

    /// 보던 목록을 둔 채 다시 읽는다. 읽지 못하면 그대로 둔다.
    public func refresh() async {
        var next: ListState<Item>
        var before: Int
        // 읽는 사이에 바꾼 것이 있으면 그 전의 목록일 수 있다.
        repeat {
            before = changes
            next = await read()
        } while before != changes
        if case .items = next { stale = false } else if loaded { return stale = true }
        state = next
    }

    @discardableResult
    func send(_ words: Words, _ call: () async -> WriteOutcome<Item>) async -> WriteOutcome<Item>? {
        guard !busy else { return nil }
        (busy, notice) = (true, nil)
        let outcome = await call()
        changes += 1
        busy = false
        switch outcome {
        case .saved(let item): put(item)
        case .done: break
        case .gone: tell(words.gone)
        case .rejected(let why): tell(why)
        case .signInRequired: tell("서버 주소와 토큰을 확인하세요.")
        case .unconfirmed: tell(words.unconfirmed)
        case .unavailable: tell(words.failed)
        }
        return outcome
    }

    func tell(_ text: String, isError: Bool = true) { notice = ListNotice(text: text, isError: isError) }

    func put(_ item: Item) {
        guard case .items(var items) = state else { return }
        if let index = items.firstIndex(where: { $0.id == item.id }) { items[index] = item } else { items.insert(item, at: 0) }
        state = .items(items)
    }

    func remove(_ id: String) {
        guard case .items(let items) = state else { return }
        state = .items(items.filter { $0.id != id })
    }
}

extension RuntimeAPI {
    /// 서버에 중복을 막는 키가 없다. 만들어졌는지 모르면 다시 보내지 않고, 목록에 `known` 에 없던 것이 생겼는지 본다.
    /// 앞서 보내고 결과를 모르는 것(`tried`)이 있으면 그것부터 찾고, 이미 만들어졌으면 `fix` 로 지금 값에 맞춘다.
    func create<Item: Codable & Sendable & Identifiable>(
        _ path: [String], _ body: [String: JSONValue], known: Set<String>, tried: [[String: JSONValue]],
        same: @Sendable (Item, [String: JSONValue]) -> Bool, fix: @Sendable (Item) async -> WriteOutcome<Item>
    ) async -> WriteOutcome<Item> where Item.ID == String {
        func made(_ items: [Item], _ sent: [[String: JSONValue]]) -> Item? { items.first { item in !known.contains(item.id) && sent.contains { same(item, $0) } } }
        if !tried.isEmpty {
            let listed: ListState<Item> = await list(path)
            switch listed {
            case .items(let items): if let item = made(items, tried) { return await fix(item) }
            case .signInRequired: return .signInRequired
            default: return .unconfirmed
            }
        }
        let outcome: WriteOutcome<Item> = await write("POST", path, body)
        switch outcome {
        case .unconfirmed, .unavailable:
            guard case .items(let items) = await list(path) as ListState<Item> else { return .unconfirmed }
            return made(items, [body]).map { .saved($0) } ?? outcome
        default: return outcome
        }
    }
}
