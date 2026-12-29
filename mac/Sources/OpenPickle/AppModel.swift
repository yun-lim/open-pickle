import AppKit
import Network
import OpenPickleKit
import Security
import SwiftUI

/// 연결한 서버와 그 채팅, 이 맥의 설정. 서버를 바꾸면 앞 서버의 대화와 승인은 남기지 않는다.
@MainActor @Observable
final class AppModel {
    private(set) var settings: ServerSettings?
    private(set) var chat: ChatModel?
    private(set) var files: FileStore?
    private(set) var manage: ManageModel?
    private(set) var shortcut: KeyCombo?
    /// 다른 앱이 먼저 잡아 단축키를 쓸 수 없으면 true.
    private(set) var shortcutTaken = false
    var textScale: CGFloat { didSet { defaults.set(textScale, forKey: "textScale") } }
    var inMenuBar: Bool { didSet { defaults.set(inMenuBar, forKey: "inMenuBar") } }
    var notifies: Bool {
        didSet { notifier?.turn(notifies, chat: chat) }
    }

    @ObservationIgnored let pane = ChatPane()
    @ObservationIgnored let notifier: Notifier?
    /// 단축키를 바꾸거나 끈다. 쓸 수 없으면 false.
    @ObservationIgnored var onShortcut: (KeyCombo?) -> Bool = { _ in true }
    /// 서버에 연결될 때마다 부른다.
    @ObservationIgnored var onReady: () -> Void = {}
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let caches: URL
    @ObservationIgnored private let saved: SavedChat
    @ObservationIgnored private let given: ServerSettings?
    @ObservationIgnored private let network = NWPathMonitor()

    init(environment: [String: String] = ProcessInfo.processInfo.environment) {
        // 개발할 때만 쓴다. 저장해 둔 연결과 설정과 대화를 건드리지 않고 시험 서버에 붙는다.
        if let url = environment["OPEN_PICKLE_URL"], let token = environment["OPEN_PICKLE_API_TOKEN"], let data = environment["OPEN_PICKLE_DATA"] {
            let folder = URL(filePath: data, directoryHint: .isDirectory)
            given = ServerSettings(url: url, token: token)
            defaults = UserDefaults(suiteName: folder.appending(path: "settings").path) ?? .standard
            caches = folder.appending(path: "caches")
            saved = SavedChat(folder: folder)
        } else {
            given = nil
            defaults = .standard
            caches = .cachesDirectory.appending(path: "com.openpickle.mac")
            saved = SavedChat(folder: .applicationSupportDirectory.appending(path: "com.openpickle.mac"))
        }
        textScale = defaults.object(forKey: "textScale") as? CGFloat ?? 1
        inMenuBar = defaults.object(forKey: "inMenuBar") as? Bool ?? true
        shortcut = defaults.data(forKey: "shortcut").map { try? JSONDecoder().decode(KeyCombo.self, from: $0) } ?? .standard
        let store = NoticeStore(defaults)
        notifies = store.enabled
        // 묶지 않고 실행한 앱은 맥 알림을 쓸 수 없다.
        notifier = Bundle.main.bundleIdentifier == nil ? nil : Notifier(store)
    }

    func start() {
        if let given {
            open(given)
        } else if let url = defaults.string(forKey: "serverURL"), let token = Keychain.token(for: url) {
            open(ServerSettings(url: url, token: token))
        }
        // 잠든 사이 끊긴 연결은 한참 뒤에야 끊긴 것으로 보인다. 깨어나면 바로 다시 잇는다.
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.chat?.connect() }
        }
        network.pathUpdateHandler = { [weak self] path in
            guard path.status == .satisfied else { return }
            Task { @MainActor in if let chat = self?.chat, !chat.online, chat.status.tone == .pending { chat.connect() } }
        }
        network.start(queue: .main)
    }

    /// 저장하지 못했으면 그 까닭.
    func save(_ url: String, _ token: String) -> String? {
        guard let url = normalizeServerURL(url), isValidToken(token) else { return "주소와 토큰을 확인하세요." }
        guard Keychain.save(token, for: url) else { return "토큰을 이 맥의 열쇠고리에 저장하지 못했습니다." }
        if let old = settings?.url, old != url { Keychain.remove(old) }
        defaults.set(url, forKey: "serverURL")
        close()
        open(ServerSettings(url: url, token: token))
        return nil
    }

    /// 연결을 지운다. 이 맥에 둔 토큰, 대화, 받은 파일도 지운다.
    func forget() {
        if let url = settings?.url { Keychain.remove(url) }
        defaults.removeObject(forKey: "serverURL")
        close()
    }

    func use(_ shortcut: KeyCombo?) {
        self.shortcut = shortcut
        defaults.set((try? shortcut.map(JSONEncoder().encode)) ?? Data(), forKey: "shortcut")
        listen(true)
    }

    /// 새 단축키를 고르는 동안에는 지금 단축키를 듣지 않는다.
    func listen(_ on: Bool) { shortcutTaken = !onShortcut(on ? shortcut : nil) }

    private func open(_ settings: ServerSettings) {
        guard let api = RuntimeAPI(settings) else { return }
        self.settings = settings
        let chat = ChatModel(api: api, saved: saved)
        chat.onEvent = { [weak self] event in
            self?.notifier?.hear(event)
            switch event.body {
            case .ready: self?.onReady()
            case .schedules: if let list = self?.manage?.schedules.list, list.loaded { Task { await list.refresh() } }
            case .task(let task) where task.isJob: if let list = self?.manage?.jobs.list, list.loaded { Task { await list.refresh() } }
            default: break
            }
        }
        self.chat = chat
        manage = ManageModel(api: api)
        files = FileStore(api: api, folder: caches.appending(path: "attachments"))
        notifier?.follow(chat)
        chat.connect()
    }

    private func close() {
        chat?.close()
        saved.forget()
        files?.forget()
        notifier?.stop()
        pane.finding = false
        (settings, chat, files, manage) = (nil, nil, nil, nil)
    }
}

/// 토큰은 열쇠고리에만 둔다.
enum Keychain {
    private static func item(_ server: String) -> [CFString: Any] {
        [kSecClass: kSecClassGenericPassword, kSecAttrService: "com.openpickle.mac", kSecAttrAccount: server]
    }

    static func token(for server: String) -> String? {
        var found: CFTypeRef?
        let query = item(server).merging([kSecReturnData: true, kSecMatchLimit: kSecMatchLimitOne]) { $1 }
        guard SecItemCopyMatching(query as CFDictionary, &found) == errSecSuccess, let data = found as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    static func save(_ token: String, for server: String) -> Bool {
        let value = [kSecValueData: Data(token.utf8)] as [CFString: Any]
        let status = SecItemUpdate(item(server) as CFDictionary, value as CFDictionary)
        guard status == errSecItemNotFound else { return status == errSecSuccess }
        let fresh = item(server).merging(value) { $1 }.merging([kSecAttrLabel: "Open Pickle", kSecAttrAccessible: kSecAttrAccessibleAfterFirstUnlock]) { $1 }
        return SecItemAdd(fresh as CFDictionary, nil) == errSecSuccess
    }

    static func remove(_ server: String) { SecItemDelete(item(server) as CFDictionary) }
}
