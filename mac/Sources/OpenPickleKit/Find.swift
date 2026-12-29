import Foundation
import Observation

/// "12월 3일 수요일 오후 3:20"
public func foundTime(_ value: String, now: Date = .now, calendar: Calendar = .current) -> String {
    guard let at = serverTime(value) else { return "" }
    let parts = calendar.dateComponents([.hour, .minute], from: at)
    let hour = parts.hour!
    return "\(dayLabel(at, now: now, calendar: calendar)) \(hour < 12 ? "오전" : "오후") \((hour + 11) % 12 + 1):" + String(format: "%02d", parts.minute!)
}

/// 지난 글 찾기. 적은 말에 맞는 글을 새것부터 이어 읽는다.
@MainActor @Observable
public final class FindModel {
    public enum State: Equatable, Sendable { case idle, searching, more, ended, failed(String) }

    /// 서버가 받는 가장 긴 찾는 말.
    private static let longest = 100

    public private(set) var query = ""
    public private(set) var items: [FoundMessage] = []
    public private(set) var state = State.idle
    public var selected: String?
    /// 찾은 글로 가지 못한 까닭.
    public var problem: String?

    @ObservationIgnored private let chat: ChatModel
    @ObservationIgnored private var cursor: String?
    @ObservationIgnored private var asking: Task<Void, Never>?

    public init(chat: ChatModel) { self.chat = chat }

    private var wanted: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    /// 말을 적는 동안에는 글자마다 묻지 않는다.
    public func search(_ text: String) {
        let before = wanted
        query = String(text.prefix(Self.longest))
        guard wanted != before else { return }
        asking?.cancel()
        (items, selected, cursor, problem) = ([], nil, nil, nil)
        if wanted.isEmpty { state = .idle } else { ask(after: .milliseconds(300)) }
    }

    /// 이어서 더 읽는다. 읽지 못했으면 다시 읽는다.
    public func more() {
        switch state {
        case .more, .failed: ask()
        case .idle, .searching, .ended: break
        }
    }

    /// 고른 줄을 아래나 위로 옮긴다.
    public func move(_ step: Int) {
        guard !items.isEmpty else { return }
        let next = items.firstIndex { $0.id == selected }.map { $0 + step } ?? 0
        selected = items[min(max(next, 0), items.count - 1)].id
    }

    /// 고른 글로 간다. 가도 되면 true. 그사이 승인할 일이 오면 가지 않는다. 옛 글로 옮기면 그 카드가 온 것을 알 수 없다.
    public func open(_ message: String) async -> Bool {
        func cards() -> Set<String> { Set(chat.approvals.map(\.id) + chat.phoneCards.map(\.id)) }
        let before = cards()
        (selected, problem) = (message, nil)
        guard await chat.open(message: message) else {
            problem = "그 자리를 불러오지 못했습니다. 연결을 확인하세요."
            return false
        }
        return cards().isSubset(of: before)
    }

    private func ask(after wait: Duration = .zero) {
        state = .searching
        asking = Task { [weak self, chat, wanted, cursor] in
            if wait > .zero { try? await Task.sleep(for: wait) }
            if Task.isCancelled { return }
            do {
                let page = try await chat.search(wanted, cursor: cursor)
                guard !Task.isCancelled, let self else { return }
                self.items += page.items
                self.cursor = page.nextCursor
                self.state = page.nextCursor == nil ? .ended : .more
            } catch {
                guard !Task.isCancelled, let self else { return }
                let old = [404, 405].contains((error as? HTTPFailure)?.status)
                self.state = .failed(old ? "지금 서버에서는 지난 글을 찾을 수 없습니다. 서버를 업데이트해 주세요." : "불러오지 못했습니다. 연결을 확인하세요.")
            }
        }
    }
}
