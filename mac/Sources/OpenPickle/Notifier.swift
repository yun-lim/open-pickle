import AppKit
import OpenPickleKit
@preconcurrency import UserNotifications

/// 답, 승인, 예약 결과를 맥 알림으로 띄우고 지운다. 알림에는 승인 단추를 두지 않는다. 승인은 카드를 보고 눌러야 한다.
@MainActor @Observable
final class Notifier: NSObject, UNUserNotificationCenterDelegate {
    /// macOS 가 알림을 막고 있으면 true.
    private(set) var blocked = false

    /// 채팅을 보고 있는지. 보고 있는 것은 알리지 않는다. 예약 결과는 늘 알린다.
    @ObservationIgnored var watching: () -> Bool = { false }
    /// 누른 알림의 카드나 일로 간다.
    @ObservationIgnored var onOpen: (_ card: String?, _ task: String?) -> Void = { _, _ in }

    @ObservationIgnored private let store: NoticeStore
    @ObservationIgnored private let center = UNUserNotificationCenter.current()
    @ObservationIgnored private var inbox: NoticeInbox?
    @ObservationIgnored private var checking = false
    @ObservationIgnored private var again = false

    init(_ store: NoticeStore) {
        self.store = store
        super.init()
        center.delegate = self
    }

    func follow(_ chat: ChatModel) { inbox = NoticeInbox(api: chat.api, store: store, name: Host.current().localizedName ?? "Mac") }

    /// 연결을 지웠다. 그 서버의 답이 적힌 알림도 치운다.
    func stop() {
        inbox = nil
        center.removeAllDeliveredNotifications()
    }

    func turn(_ on: Bool, chat: ChatModel?) {
        store.enabled = on
        guard on, let chat else { return stop() }
        follow(chat)
        check()
    }

    func refresh() { Task { blocked = await center.notificationSettings().authorizationStatus == .denied } }

    /// 채팅이 보이면 화면에서 볼 수 있는 것의 알림을 치운다.
    func clearSeen() { clear([.approval, .handover, .login, .answer]) }

    func hear(_ event: ServerEvent) {
        switch event.body {
        case .ready, .notification: check()
        case .approvalResolved(let approval): center.removeDeliveredNotifications(withIdentifiers: [approval.id])
        case .handover(let handover) where handover.status != "waiting": center.removeDeliveredNotifications(withIdentifiers: [handover.id])
        case .login(let login) where login.status != "waiting": center.removeDeliveredNotifications(withIdentifiers: [login.id])
        case .conversationDeleted: clear([.reminder, .answer])
        default: break
        }
    }

    private func check() {
        guard store.enabled else { return }
        if checking { return again = true }
        checking = true
        Task {
            repeat {
                again = false
                for attempt in 1...3 {
                    do {
                        try await update()
                        break
                    } catch {
                        try? await Task.sleep(for: .seconds(attempt * 3))
                    }
                }
            } while again
            checking = false
        }
    }

    private func update() async throws {
        guard let inbox else { return }
        // 처음 연결했을 때 한 번 묻는다. 그 뒤로는 시스템 설정에서 바꾼다.
        blocked = try await !center.requestAuthorization(options: [.alert, .sound])
        try await inbox.sync(show)
        let cards = await center.deliveredNotifications().filter { $0.kind != .reminder && $0.kind != .answer }.map(\.request.identifier)
        center.removeDeliveredNotifications(withIdentifiers: Array(try await inbox.ended(Set(cards))))
    }

    private func show(_ notice: Notice) {
        if notice.kind != .reminder, watching() { return }
        let left = notice.expiresAt?.timeIntervalSinceNow
        if let left, left <= 0 { return }
        let content = UNMutableNotificationContent()
        content.title = notice.title
        content.body = replyPlainText(notice.text) + (notice.kind == .handover || notice.kind == .login ? "\n폰에서 이어 해 주세요." : "")
        content.sound = .default
        content.userInfo = ["kind": notice.kind.rawValue, "card": notice.card ?? "", "task": notice.task ?? ""]
        let key = notice.card ?? notice.id
        content.threadIdentifier = notice.card ?? notice.kind.rawValue
        center.add(UNNotificationRequest(identifier: key, content: content, trigger: nil))
        // 시간이 지난 카드의 알림을 남겨 두지 않는다.
        if let left {
            Task { [center] in
                try? await Task.sleep(for: .seconds(left))
                center.removeDeliveredNotifications(withIdentifiers: [key])
            }
        }
    }

    private func clear(_ kinds: Set<Notice.Kind>) {
        Task {
            let shown = await center.deliveredNotifications().filter { $0.kind.map(kinds.contains) == true }
            center.removeDeliveredNotifications(withIdentifiers: shown.map(\.request.identifier))
        }
    }

    // MARK: 누름

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .list, .sound]
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier else { return }
        let info = response.notification.request.content.userInfo
        let (card, task) = (info["card"] as? String, info["task"] as? String)
        await MainActor.run { onOpen(card?.isEmpty == false ? card : nil, task?.isEmpty == false ? task : nil) }
    }
}

extension UNNotification {
    fileprivate var kind: Notice.Kind? { (request.content.userInfo["kind"] as? String).flatMap(Notice.Kind.init) }
}
