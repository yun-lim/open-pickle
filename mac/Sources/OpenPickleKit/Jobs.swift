import Foundation
import Observation

/// 비서에게 맡긴 일. 결과 전체는 `messageId` 의 글에 있다.
public struct Job: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public let title: String
    public let status: String
    /// 물어볼 것이 있어 멈춘 채 끝났다. 이때도 `status` 는 completed 다.
    public var asks: Bool?
    /// 하지 못했거나 됐는지 모르는 일이 남았다. 이때도 `status` 는 completed 다.
    public var undone: Bool?
    /// 결과의 첫 문장. 끝내지 못했거나 `undone` 이면 그 까닭이다.
    public var line: String?
    /// 지금까지 한 일과 지금 하는 일(마지막). 하고 있을 때만 온다.
    public var steps: [String]?
    public var messageId: String?
    public var createdAt: String?
    /// 끝났으면 끝난 때다.
    public var updatedAt: String?

    public var ended: Bool { ["completed", "failed", "canceled"].contains(status) }
    public var troubled: Bool { status == "failed" || undone == true }

    public var outcome: String {
        if asks == true { return "물어보고 멈춤" }
        if undone == true { return "못 한 일 있음" }
        return switch status {
        case "completed": "마침"
        case "failed": "끝내지 못함"
        default: "멈춤"
        }
    }

    public func live(open: Bool, stopping: Bool, now: Date = .now) -> LiveAnswer {
        let passed = serverTime(createdAt).map { max(Int(now.timeIntervalSince($0) * 1_000), 0) } ?? 0
        let phase: LivePhase = status == "queued" ? .queued : status == "waiting_approval" ? .approval : .working
        return LiveAnswer(since: uptimeMillis() - passed, phase: phase, open: open, job: title, stopping: stopping).catchUp(steps)
    }
}

@MainActor @Observable
public final class JobsModel {
    public let list: ListModel<Job>
    /// 멈추기를 누른 일.
    public private(set) var stopping: Set<String> = []
    @ObservationIgnored private let api: RuntimeAPI

    init(api: RuntimeAPI) {
        self.api = api
        list = ListModel { await api.list(["jobs"]) }
    }

    /// 맡긴 순서대로.
    public var doing: [Job] { list.items.filter { !$0.ended }.sorted { serverTime($0.createdAt) ?? .distantPast < serverTime($1.createdAt) ?? .distantPast } }
    /// 최근에 끝난 것부터.
    public var ended: [Job] { list.items.filter(\.ended) }

    public func stop(_ job: Job) async {
        guard stopping.insert(job.id).inserted else { return }
        list.notice = nil
        if (try? await api.cancel(task: job.id)) == nil {
            list.tell("멈추지 못했습니다. 다시 눌러 주세요.")
            stopping.remove(job.id)
        }
        await list.refresh()
    }
}
