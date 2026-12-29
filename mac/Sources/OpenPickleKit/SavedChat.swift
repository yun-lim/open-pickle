import Foundation

/// 마지막 대화를 이 맥에 두어, 켜자마자 보이게 한다. 본인만 읽을 수 있는 파일 하나다.
public final class SavedChat: Sendable {
    private struct Contents: Codable {
        let server: String
        let messages: [ChatMessage]
    }

    private let file: URL
    private let writing = DispatchQueue(label: "com.openpickle.mac.saved-chat", qos: .utility)

    public init(folder: URL) { file = folder.appending(path: "last-chat.json") }

    /// 다른 서버의 대화면 nil.
    func load(server: String) -> [ChatMessage]? {
        guard let data = try? Data(contentsOf: file), let held = try? JSONDecoder().decode(Contents.self, from: data) else { return nil }
        return held.server == server ? held.messages : nil
    }

    func save(_ messages: [ChatMessage], server: String) {
        writing.async { [file] in
            guard let data = try? JSONEncoder().encode(Contents(server: server, messages: messages)) else { return }
            let folder = file.deletingLastPathComponent()
            try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            // 옮기기 전에 권한부터 좁혀, 잠깐이라도 다른 사용자가 읽을 수 없게 한다.
            let fresh = folder.appending(path: "last-chat.new")
            guard FileManager.default.createFile(atPath: fresh.path, contents: data, attributes: [.posixPermissions: 0o600]) else { return }
            _ = rename(fresh.path, file.path)
        }
    }

    public func forget() { writing.async { [file] in try? FileManager.default.removeItem(at: file) } }

    func finishWriting() { writing.sync {} }
}

extension ChatMessage {
    init(_ bubble: ChatBubble) {
        self.init(
            id: bubble.id, role: bubble.fromUser ? "user" : "assistant", text: bubble.text, taskId: bubble.taskId,
            createdAt: bubble.createdAt.map(serverText) ?? "", attachments: bubble.files.isEmpty ? nil : bubble.files,
            replyToMessageId: bubble.replyTo, answeredByTaskId: bubble.answeredBy
        )
    }
}

func serverText(_ date: Date) -> String {
    let whole = date.timeIntervalSinceReferenceDate.rounded(.down)
    let micros = Int(((date.timeIntervalSinceReferenceDate - whole) * 1_000_000).rounded())
    var seconds = time_t(whole) + time_t(Date.timeIntervalBetween1970AndReferenceDate) + micros / 1_000_000
    var parts = tm()
    gmtime_r(&seconds, &parts)
    return String(
        format: "%04d-%02d-%02dT%02d:%02d:%02d.%06dZ",
        parts.tm_year + 1900, parts.tm_mon + 1, parts.tm_mday, parts.tm_hour, parts.tm_min, parts.tm_sec, Int32(micros % 1_000_000)
    )
}
