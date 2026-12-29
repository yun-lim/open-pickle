import AppKit
import Network
import OpenPickleKit
import Security
import SwiftUI

/// 연결한 서버와 그 채팅. 서버를 바꾸면 앞 서버의 대화와 승인은 남기지 않는다.
@MainActor @Observable
final class AppModel {
    private(set) var settings: ServerSettings?
    private(set) var chat: ChatModel?
    private(set) var files: FileStore?
    var textScale: CGFloat { didSet { defaults.set(textScale, forKey: "textScale") } }

    @ObservationIgnored let pane = ChatPane()
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let support: URL
    @ObservationIgnored private let caches: URL
    @ObservationIgnored private let network = NWPathMonitor()

    init(defaults: UserDefaults = .standard, environment: [String: String] = ProcessInfo.processInfo.environment) {
        self.defaults = defaults
        textScale = defaults.object(forKey: "textScale") as? CGFloat ?? 1
        // 개발할 때만 쓴다. 저장해 둔 연결과 대화를 건드리지 않고 시험 서버에 붙는다.
        if let url = environment["OPEN_PICKLE_URL"], let token = environment["OPEN_PICKLE_API_TOKEN"], let data = environment["OPEN_PICKLE_DATA"] {
            support = URL(filePath: data, directoryHint: .isDirectory)
            caches = support.appending(path: "caches")
            open(ServerSettings(url: url, token: token))
        } else {
            support = .applicationSupportDirectory.appending(path: "com.openpickle.mac")
            caches = .cachesDirectory.appending(path: "com.openpickle.mac")
            if let url = defaults.string(forKey: "serverURL"), let token = Keychain.token(for: url) { open(ServerSettings(url: url, token: token)) }
        }
        let center = NSWorkspace.shared.notificationCenter
        // 잠든 사이 끊긴 연결은 한참 뒤에야 끊긴 것으로 보인다. 깨어나면 바로 다시 잇는다.
        center.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.chat?.connect() }
        }
        network.pathUpdateHandler = { [weak self] path in
            guard path.status == .satisfied else { return }
            Task { @MainActor in if let chat = self?.chat, !chat.online, chat.status.tone == .pending { chat.connect() } }
        }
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

    private func open(_ settings: ServerSettings) {
        guard let api = RuntimeAPI(settings) else { return }
        self.settings = settings
        let chat = ChatModel(api: api, saved: SavedChat(folder: support))
        self.chat = chat
        files = FileStore(api: api, folder: caches.appending(path: "attachments"))
        chat.connect()
        if network.queue == nil { network.start(queue: .main) }
    }

    private func close() {
        chat?.close()
        SavedChat(folder: support).forget()
        files?.forget()
        (settings, chat, files) = (nil, nil, nil)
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
