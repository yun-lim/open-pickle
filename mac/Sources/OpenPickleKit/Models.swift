import Foundation

public enum JSONValue: Codable, Equatable, Sendable {
    case null, bool(Bool), int(Int64), number(Decimal), string(String), array([JSONValue]), object([String: JSONValue])

    public init(from decoder: Decoder) throws {
        let value = try decoder.singleValueContainer()
        if value.decodeNil() { self = .null }
        else if let bool = try? value.decode(Bool.self) { self = .bool(bool) }
        else if let int = try? value.decode(Int64.self) { self = .int(int) }
        else if let number = try? value.decode(Decimal.self) { self = .number(number) }
        else if let string = try? value.decode(String.self) { self = .string(string) }
        else if let array = try? value.decode([JSONValue].self) { self = .array(array) }
        else { self = .object(try value.decode([String: JSONValue].self)) }
    }

    public func encode(to encoder: Encoder) throws {
        var value = encoder.singleValueContainer()
        switch self {
        case .null: try value.encodeNil()
        case .bool(let bool): try value.encode(bool)
        case .int(let int): try value.encode(int)
        case .number(let number): try value.encode(number)
        case .string(let string): try value.encode(string)
        case .array(let array): try value.encode(array)
        case .object(let object): try value.encode(object)
        }
    }

    public var string: String? { if case .string(let text) = self { text } else { nil } }

    public var json: String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return (try? encoder.encode(self)).map { String(decoding: $0, as: UTF8.self) } ?? "?"
    }
}

/// 메시지에 붙은 파일. `width`·`height` 는 그림의 보이는 크기이고, `scenesMs` 는 붙인 영상의 장면이 있는 시각이다.
public struct FileInfo: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public let name: String
    public let mime: String
    public var size: Int64?
    public var kind: String?
    public var width: Int?
    public var height: Int?
    public var durationMs: Int?
    public var scenesMs: [Int]?

    public init(id: String, name: String, mime: String, size: Int64? = nil, kind: String? = nil, width: Int? = nil, height: Int? = nil) {
        (self.id, self.name, self.mime, self.size, self.kind, self.width, self.height) = (id, name, mime, size, kind, width, height)
    }

    public var isImage: Bool { kind == "image" }
    /// 사용자가 붙인 영상. 서버에는 장면만 있다.
    public var isScenes: Bool { kind == "video" && scenesMs?.isEmpty == false }
}

public struct ChatMessage: Codable, Equatable, Sendable {
    public let id: String
    public var conversationId = ""
    public let role: String
    public var text: String
    public var taskId: String?
    public var createdAt = ""
    public var attachments: [FileInfo]?
    public var replyToMessageId: String?
    /// 하던 답에 합쳐진 말이면 그 답의 태스크 id.
    public var answeredByTaskId: String?
}

/// `items` 는 오래된 순이다. `nextCursor` 로 그보다 앞을, `newerCursor` 로 그 뒤를 이어 받는다.
public struct MessagePage: Codable, Equatable, Sendable {
    public var items: [ChatMessage]
    public var nextCursor: String?
    public var newerCursor: String?
}

public struct AcceptedMessage: Codable, Sendable {
    public let messageId: String
    public let conversationId: String
    public let taskId: String
    public let status: String
    public let createdAt: String
}

public struct Conversation: Codable, Sendable {
    public let id: String
    public let updatedAt: String
}

public struct FoundMessage: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public let role: String
    public let text: String
    public let createdAt: String
    public let found: [String]
}

public struct FoundPage: Codable, Sendable {
    public let items: [FoundMessage]
    public let nextCursor: String?
}

public struct TaskInfo: Codable, Equatable, Sendable {
    public let id: String
    public var kind: String?
    public var status: String
    public var conversationId: String?
    public var title: String?
    public var error: String?
    /// 지금까지 한 일과 지금 하는 일(마지막). 하고 있는 태스크를 조회할 때만 온다.
    public var steps: [String]?
    public var createdAt: String?

    public var ended: Bool { ["completed", "failed", "canceled"].contains(status) }
    public var isJob: Bool { kind == "background" }
}

public struct Approval: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public let taskId: String
    public let toolName: String
    public let summary: String
    public let risk: String
    public var arguments: [String: JSONValue]?
    public var status: String
    public var expiresAt: String
    /// 승인받은 일의 결과. 됐는지 서버가 모르면 "unknown" 이다.
    public var execution: String?
    /// 그런 일이 됐는지 사용자가 알려 준 것. "done", "not_done", "redone" 이고 아직이면 nil 이다.
    public var settled: String?
    public var card: ApprovalCard?
}

/// 서버가 사람이 읽게 적은 카드.
public struct ApprovalCard: Codable, Equatable, Sendable {
    public let title: String
    public let effects: [String]
    public let lines: [ApprovalLine]
    public let details: [ApprovalLine]
}

/// `label` 이 비었으면 `text` 만으로 읽히는 문장이고, `long` 이면 접어도 되는 긴 글이다.
public struct ApprovalLine: Codable, Equatable, Sendable {
    public let label: String
    public let text: String
    public var long: Bool?
}

public struct Handover: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public let site: String
    public let reason: String
    public let status: String
    public let expiresAt: String
}

public struct LoginRequest: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    /// 볼트에 저장할 것. `card` 면 결제 카드다.
    public var kind: String?
    public let site: String?
    public let status: String
    public let expiresAt: String
}

public struct OutboxItem: Codable, Sendable {
    public let id: String
    public var kind: String?
    public var title: String?
    public var body: String?
    public var approvalId: String?
    public var payload: [String: JSONValue]?
}

public struct Listed<Item: Codable & Sendable>: Codable, Sendable {
    public let items: [Item]
}

/// `WS /ws/chat` 으로 오는 이벤트. 모르는 것과 읽지 못한 것은 `other` 다.
public struct ServerEvent: Decodable, Sendable {
    public enum Body: Sendable {
        case ready
        case accepted(Message)
        case toolStarted(Tool)
        case delta(Delta)
        case completed(Completed)
        case merged(Merged)
        case task(TaskInfo)
        case approvalRequested(Approval)
        case approvalResolved(Approval)
        case approvalUpdated(Approval)
        case conversationDeleted(String)
        case handover(Handover)
        case login(LoginRequest)
        case notification
        /// 스케줄이 생기거나, 바뀌거나, 지워졌다.
        case schedules
        case failure(Failure)
        case other
    }

    public struct Message: Decodable, Sendable { public let conversationId, taskId, messageId: String }
    public struct Tool: Decodable, Sendable {
        public let conversationId: String
        public let taskId: String?
        public let toolName: String
        public let text: String?
        public let seq: Int?
        var label: String {
            let said = (text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            return said.isEmpty ? toolName : said
        }
    }
    /// `replace` 면 서버가 답을 고쳐 썼거나 여기까지를 한 번에 보낸 것이라, 이어 붙이지 않고 바꾼다.
    public struct Delta: Decodable, Sendable {
        public let conversationId, taskId, messageId, delta: String
        public let replace: Bool?
    }
    public struct Completed: Decodable, Sendable {
        public let conversationId, taskId, messageId, text: String
        public let attachments: [FileInfo]?
    }
    public struct Merged: Decodable, Sendable { public let conversationId, taskId, messageId, answeredByTaskId: String }
    public struct Failure: Decodable, Sendable {
        public let message: String?
        public let taskId: String?
    }

    private struct TaskData: Decodable { let task: TaskInfo }
    private struct ApprovalData: Decodable { let approval: Approval }
    private struct HandoverData: Decodable { let handover: Handover }
    private struct LoginData: Decodable { let login: LoginRequest }
    private struct ConversationData: Decodable { let conversationId: String }
    private enum Key: CodingKey { case type, ts, data }

    public let ts: String
    public let body: Body

    public init(_ body: Body, ts: String = "") { (self.body, self.ts) = (body, ts) }

    public init(from decoder: Decoder) throws {
        let event = try decoder.container(keyedBy: Key.self)
        ts = (try? event.decode(String.self, forKey: .ts)) ?? ""
        func data<T: Decodable>(_ type: T.Type) throws -> T { try event.decode(type, forKey: .data) }
        let read: () throws -> Body = {
            switch try event.decode(String.self, forKey: .type) {
            case "session.ready": .ready
            case "chat.accepted": .accepted(try data(Message.self))
            case "tool.started": .toolStarted(try data(Tool.self))
            case "chat.delta": .delta(try data(Delta.self))
            case "chat.completed": .completed(try data(Completed.self))
            case "chat.merged": .merged(try data(Merged.self))
            case "task.updated": .task(try data(TaskData.self).task)
            case "approval.requested": .approvalRequested(try data(ApprovalData.self).approval)
            case "approval.resolved": .approvalResolved(try data(ApprovalData.self).approval)
            case "approval.updated": .approvalUpdated(try data(ApprovalData.self).approval)
            case "conversation.deleted": .conversationDeleted(try data(ConversationData.self).conversationId)
            case "browser.handover.requested", "browser.handover.updated": .handover(try data(HandoverData.self).handover)
            case "vault.login.requested", "vault.login.updated": .login(try data(LoginData.self).login)
            case "notification.created": .notification
            case "schedule.updated": .schedules
            case "error": .failure(try data(Failure.self))
            default: .other
            }
        }
        body = (try? read()) ?? .other
    }
}

/// 서버가 준 시각. 서버는 백만분의 일 초까지 적고, 보낸 글과 옛 글을 그 차이로 가리므로 그대로 읽는다.
public func serverTime(_ text: String?) -> Date? {
    guard let text, let match = isoTime.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)) else { return nil }
    func part(_ index: Int) -> String? { Range(match.range(at: index), in: text).map { String(text[$0]) } }
    var parts = tm()
    parts.tm_year = Int32(part(1)!)! - 1900
    parts.tm_mon = Int32(part(2)!)! - 1
    parts.tm_mday = Int32(part(3)!)!
    parts.tm_hour = Int32(part(4)!)!
    parts.tm_min = Int32(part(5)!)!
    parts.tm_sec = Int32(part(6) ?? "0")!
    let fraction = part(7).flatMap { Double("0." + $0) } ?? 0
    var offset = 0
    if let sign = part(8) { offset = (sign == "-" ? -1 : 1) * (Int(part(9)!)! * 3600 + Int(part(10)!)! * 60) }
    // 1970년부터 더하면 백만분의 일 초가 Double 의 끝자리에 걸린다. Date 의 기준 시각에서 바로 센다.
    let seconds = timegm(&parts) - offset - Int(Date.timeIntervalBetween1970AndReferenceDate)
    return Date(timeIntervalSinceReferenceDate: Double(seconds) + fraction)
}

private let isoTime = try! NSRegularExpression(
    pattern: #"^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)(?::(\d\d)(?:\.(\d{1,9}))?)?(?:Z|([+-])(\d\d):?(\d\d))$"#
)
