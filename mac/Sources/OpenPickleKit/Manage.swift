import Foundation
import Observation

/// 관리 창이 보이는 것들. 서버마다 하나씩 둔다.
@MainActor @Observable
public final class ManageModel {
    public enum Page: String, CaseIterable, Sendable { case schedules, jobs, memories, rules, vault }

    public var page = Page.schedules
    /// 창이 화면에 보이는지. 가려져 있으면 하고 있는 일을 다시 읽지 않는다.
    public var shown = false
    public let schedules: SchedulesModel
    public let jobs: JobsModel
    public let memories: MemoriesModel
    public let rules: RulesModel
    public let vault: VaultModel

    public init(api: RuntimeAPI) {
        (schedules, jobs, memories, rules, vault) = (SchedulesModel(api: api), JobsModel(api: api), MemoriesModel(api: api), RulesModel(api: api), VaultModel(api: api))
    }

    /// 보던 목록을 둔 채 모두 다시 읽는다. 창을 열거나 창으로 돌아올 때 부른다.
    public func refresh() async {
        async let schedules: Void = schedules.list.refresh()
        async let jobs: Void = jobs.list.refresh()
        async let memories: Void = memories.list.refresh()
        async let rules: Void = rules.list.refresh()
        async let vault: Void = vault.list.refresh()
        _ = await (schedules, jobs, memories, rules, vault)
    }

    /// 목록 옆에 보일 지금 상태. 읽지 못했으면 비워 둔다.
    public func summary(_ page: Page) -> String {
        func count(_ number: Int) -> String { number == 0 ? "없음" : "\(number)개" }
        switch page {
        case .schedules: return schedules.list.loaded ? count(schedules.list.items.count) : ""
        case .jobs:
            guard jobs.list.loaded else { return "" }
            return jobs.list.items.isEmpty ? "없음" : jobs.doing.isEmpty ? "모두 끝남" : "\(jobs.doing.count)개 남음"
        case .memories: return memories.list.loaded ? count(memories.list.items.count) : ""
        case .rules:
            guard rules.list.loaded else { return "" }
            let on = rules.list.items.count(where: \.enabled)
            return on == 0 && !rules.list.items.isEmpty ? "모두 꺼짐" : count(on)
        case .vault: return vault.list.loaded ? count(vault.list.items.count) : ""
        }
    }
}
