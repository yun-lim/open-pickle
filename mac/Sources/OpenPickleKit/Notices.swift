import Foundation

/// 맥 알림으로 띄울 내용.
public struct Notice: Equatable, Sendable {
    public enum Kind: String, Sendable { case approval, handover, login, reminder, answer }

    public let id: String
    public let kind: Kind
    public let title: String
    public let text: String
    /// 승인, 직접 확인, 로그인 카드의 id.
    public var card: String?
    /// 이 알림을 만든 일. 알림을 누르면 채팅에서 같은 일의 답으로 간다.
    public var task: String?
    public var expiresAt: Date?
}

/// 알림을 받을지와 어디까지 받았는지. 서버가 바뀌면 처음부터 다시 센다.
@MainActor
public final class NoticeStore {
    private let defaults: UserDefaults

    public init(_ defaults: UserDefaults) { self.defaults = defaults }

    /// 다시 켜면 꺼 둔 동안 쌓인 알림은 건너뛰고 그 뒤에 온 것부터 받는다.
    public var enabled: Bool {
        get { defaults.object(forKey: "notices") as? Bool ?? true }
        set {
            defaults.set(newValue, forKey: "notices")
            defaults.removeObject(forKey: "noticeServer")
        }
    }

    var device: String {
        if let known = defaults.string(forKey: "noticeDevice") { return known }
        let fresh = "mac-\(UUID().uuidString.lowercased())"
        defaults.set(fresh, forKey: "noticeDevice")
        return fresh
    }

    func use(server: String) {
        guard defaults.string(forKey: "noticeServer") != server else { return }
        defaults.set(server, forKey: "noticeServer")
        for key in ["noticeCursor", "noticeStarted", "noticeRegistered"] { defaults.removeObject(forKey: key) }
    }

    var cursor: String? {
        get { defaults.string(forKey: "noticeCursor") }
        set { defaults.set(newValue, forKey: "noticeCursor") }
    }

    var started: Bool {
        get { defaults.bool(forKey: "noticeStarted") }
        set { defaults.set(newValue, forKey: "noticeStarted") }
    }

    var registered: Bool {
        get { defaults.bool(forKey: "noticeRegistered") }
        set { defaults.set(newValue, forKey: "noticeRegistered") }
    }
}

/// 서버에 이 맥의 몫으로 쌓인 알림(outbox)에서 아직 받지 않은 것을 꺼낸다.
/// WebSocket 이벤트는 새 알림이 있다는 신호로만 쓰므로, 연결이 끊긴 동안 생긴 알림도 빠지지 않는다.
@MainActor
public final class NoticeInbox {
    static let page = 50

    private let api: RuntimeAPI
    private let store: NoticeStore
    private let name: String

    /// `name` 은 서버의 기기 목록에 적힐 이 맥의 이름이다.
    public init(api: RuntimeAPI, store: NoticeStore, name: String) {
        (self.api, self.store, self.name) = (api, store, name)
        store.use(server: api.settings.url)
    }

    public func sync(_ show: (Notice) -> Void) async throws {
        if !store.registered {
            try await api.register(device: store.device, name: name)
            store.registered = true
        }
        // 알림을 처음 켰을 때 지난 알림을 한꺼번에 띄우지 않는다.
        let catchingUp = !store.started
        while true {
            let items = try await api.outbox(device: store.device, since: store.cursor, limit: Self.page)
            if !catchingUp, !items.isEmpty {
                let approvals = items.contains { $0.approvalId != nil } ? try await api.pendingApprovals() : []
                let handovers = items.contains { $0.kind == "browser_handover" } ? try await api.handovers() : []
                let logins = items.contains { $0.kind == "vault_login" } ? try await api.logins() : []
                items.compactMap { notice($0, approvals, handovers, logins) }.forEach(show)
            }
            if let last = items.last { store.cursor = last.id }
            if items.count < Self.page { break }
        }
        store.started = true
    }

    /// 알림이 떠 있는 카드 가운데 이미 끝난 것. 연결이 끊긴 사이 다른 기기에서 끝내면 이벤트를 받지 못한다.
    public func ended(_ cards: Set<String>) async throws -> Set<String> {
        if cards.isEmpty { return [] }
        let approvals = try await api.pendingApprovals().map(\.id)
        let handovers = try await api.handovers().filter { $0.status == "waiting" }.map(\.id)
        let logins = try await api.logins().filter { $0.status == "waiting" }.map(\.id)
        return cards.subtracting(approvals + handovers + logins)
    }

    /// 이미 끝났거나 시간이 지난 카드는 알리지 않는다.
    private func notice(_ item: OutboxItem, _ approvals: [Approval], _ handovers: [Handover], _ logins: [LoginRequest]) -> Notice? {
        func said(_ key: String) -> String? { item.payload?[key]?.string }
        func card(_ kind: Notice.Kind, _ id: String, _ expiresAt: String) -> Notice {
            Notice(id: item.id, kind: kind, title: item.title ?? "", text: item.body ?? "", card: id, expiresAt: serverTime(expiresAt))
        }
        if item.kind == "browser_handover" {
            return handovers.first { $0.id == said("handover_id") && $0.status == "waiting" }.map { card(.handover, $0.id, $0.expiresAt) }
        }
        if item.kind == "vault_login" {
            return logins.first { $0.id == said("login_id") && $0.status == "waiting" }.map { card(.login, $0.id, $0.expiresAt) }
        }
        if let id = item.approvalId { return approvals.first { $0.id == id }.map { card(.approval, $0.id, $0.expiresAt) } }
        let title = item.title ?? ""
        let prefix = "스케줄 · "
        return Notice(
            id: item.id, kind: said("schedule_id") == nil ? .answer : .reminder,
            title: title.hasPrefix(prefix) ? String(title.dropFirst(prefix.count)) : title, text: item.body ?? "", task: said("task_id")
        )
    }
}
