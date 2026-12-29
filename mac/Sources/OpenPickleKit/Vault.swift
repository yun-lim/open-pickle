import Foundation
import Observation

public struct VaultField: Equatable, Sendable, Identifiable {
    public let id: String
    public let label: String
    public var required = true
}

public enum VaultKind: String, CaseIterable, Sendable {
    case login, card, address, secret

    public var label: String {
        switch self {
        case .login: "웹 로그인"
        case .card: "카드"
        case .address: "주소"
        case .secret: "비밀 키"
        }
    }

    public var fields: [VaultField] {
        switch self {
        case .login: [VaultField(id: "username", label: "로그인 ID"), VaultField(id: "password", label: "비밀번호")]
        case .card: [
            VaultField(id: "number", label: "카드 번호"), VaultField(id: "exp_month", label: "만료 월"),
            VaultField(id: "exp_year", label: "만료 연도"), VaultField(id: "holder", label: "카드 명의", required: false),
        ]
        case .address: [
            VaultField(id: "name", label: "받는 사람"), VaultField(id: "line1", label: "주소"),
            VaultField(id: "line2", label: "상세 주소", required: false), VaultField(id: "city", label: "도시", required: false),
            VaultField(id: "region", label: "지역", required: false), VaultField(id: "postal_code", label: "우편번호", required: false),
            VaultField(id: "country", label: "국가", required: false), VaultField(id: "phone", label: "전화번호", required: false),
        ]
        case .secret: [VaultField(id: "value", label: "비밀 키 값")]
        }
    }
}

/// 볼트에 저장한 항목. 서버는 값을 돌려주지 않는다.
public struct VaultItem: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public let kind: String
    public let label: String
    public let domains: [String]
    public var createdAt: String?
    /// 로그인 카드로 저장했으면 그때 열린 페이지의 호스트.
    public var loginHost: String?

    /// 앱이 모르는 유형이면 nil 이다.
    public var known: VaultKind? { VaultKind(rawValue: kind) }
}

/// 비서가 항목을 사이트에 넣은 기록 하나. 값은 오지 않는다.
public struct VaultUse: Codable, Equatable, Sendable {
    /// 지운 항목이면 nil 이다.
    public var label: String?
    public let host: String
    public let fields: [String]
    public var usedAt: String?

    public var fieldsText: String {
        let known = VaultKind.allCases.flatMap(\.fields)
        return fields.map { name in known.first { $0.id == name }?.label ?? name }.joined(separator: ", ")
    }
}

/// 값을 보낸 결과. 서버의 말에는 적은 값이 섞여 있을 수 있어 보이지 않는다.
public enum VaultSave: Equatable, Sendable {
    case saved, signInRequired, invalid, unsupported, gone, unconfirmed
}

/// 쉼표나 줄바꿈으로 나눈 호스트 이름들. 하나라도 호스트 이름이 아니면 nil 이다.
func vaultHosts(_ text: String) -> [String]? {
    let hosts = text.split { $0 == "," || $0.isNewline }.map { $0.trimmingCharacters(in: .whitespaces).lowercased() }.filter { !$0.isEmpty }
    let label = /[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?/
    guard (1...20).contains(hosts.count), hosts.allSatisfy({ host in
        host.count <= 253 && host.split(separator: ".", omittingEmptySubsequences: false).allSatisfy { $0.wholeMatch(of: label) != nil }
    }) else { return nil }
    return hosts.unique()
}

extension RuntimeAPI {
    /// 볼트의 값은 암호화한 연결이나 이 맥 안으로만 보낸다.
    public var carriesSecrets: Bool {
        guard let parts = URLComponents(string: settings.url) else { return false }
        return parts.scheme == "https" || ["localhost", "127.0.0.1"].contains(parts.host)
    }

    /// 새로 만들었다는 영수증이 와야만 저장했다고 한다.
    func addVault(_ kind: VaultKind, label: String, hosts: [String], fields: [String: String]) async -> VaultSave {
        await vault("POST", [], ["label": .string(label), "kind": .string(kind.rawValue), "domains": .array(hosts.map(JSONValue.string)), "fields": .object(fields.mapValues(JSONValue.string))]) { status, said in
            guard status == 201, said?["id"]?.string?.hasPrefix("vlt_") == true, said?["kind"]?.string == kind.rawValue else { return nil }
            return .saved
        }
    }

    /// 적은 값만 바꾼다. 고친 항목의 이름표가 돌아와야만 고쳤다고 한다.
    func fixVault(_ id: String, fields: [String: String]) async -> VaultSave {
        await vault("PATCH", [id], ["fields": .object(fields.mapValues(JSONValue.string))]) { status, said in
            switch status {
            case 200 where said?["id"]?.string == id: .saved
            case 404: .gone
            case 405: .unsupported
            default: nil
            }
        }
    }

    private func vault(
        _ method: String, _ path: [String], _ body: [String: JSONValue], _ receipt: (Int, [String: JSONValue]?) -> VaultSave?
    ) async -> VaultSave {
        guard carriesSecrets else { return .unsupported }
        guard let (status, data) = try? await answer(method, ["vault", "items"] + path, body) else { return .unconfirmed }
        if let result = receipt(status, try? JSONDecoder().decode([String: JSONValue].self, from: data)) { return result }
        switch status {
        case 401, 403: return .signInRequired
        case 400, 422: return .invalid
        case 404: return .unsupported
        case 503 where HTTPFailure(status: status, body: data).code == "vault_disabled": return .unsupported
        default: return .unconfirmed
        }
    }
}

@MainActor @Observable
public final class VaultModel {
    public struct Edit: Sendable, CustomStringConvertible {
        /// nil 이면 새로 저장한다. 고칠 때는 적은 값만 바뀐다.
        public let item: VaultItem?
        public var kind: VaultKind { didSet { if kind != oldValue { values = [:] } } }
        public var label = ""
        public var hosts = ""
        public var values: [String: String] = [:]
        public fileprivate(set) var saving = false
        public fileprivate(set) var result: VaultSave?

        public var description: String { "VaultModel.Edit(redacted)" }

        /// 저장했거나 저장됐는지 모른다. 다시 보내면 같은 것이 둘이 될 수 있다. 고치기는 다시 보내도 같다.
        public var blocked: Bool { saving || result == .saved || item == nil && result == .unconfirmed }
        public var changed: Bool { result != .saved && (!label.isEmpty || !hosts.isEmpty || !written.isEmpty) }

        public var notice: ListNotice? {
            switch result {
            case .signInRequired: ListNotice(text: "서버 연결 인증을 확인하세요.")
            case .invalid: ListNotice(text: "서버가 받지 않았습니다. 필수 항목과 허용 호스트를 확인하고 값을 다시 입력하세요.")
            case .unsupported: ListNotice(text: "이 서버에서 볼트를 사용할 수 없습니다.")
            case .unconfirmed where item == nil:
                ListNotice(text: "저장 결과를 확인하지 못했습니다. 다시 저장하면 같은 항목이 둘이 될 수 있습니다. 취소를 눌러 목록에 있는지 먼저 확인하세요.")
            case .unconfirmed: ListNotice(text: "저장됐는지 확인하지 못했습니다. 다시 저장해도 됩니다.")
            case .saved, .gone, nil: nil
            }
        }

        fileprivate var written: [String: String] { values.filter { !$0.value.isBlank } }
        fileprivate var title: String { label.trimmingCharacters(in: .whitespacesAndNewlines) }

        /// 무엇을 더 적어야 하는지.
        public var problem: String? {
            if written.values.contains(where: { $0.unicodeScalars.count > 8_000 }) { return "값은 8000자까지 적을 수 있습니다." }
            if item != nil { return written.isEmpty ? "바꿀 값을 적어 주세요." : nil }
            if title.isEmpty { return "이름을 적어 주세요." }
            if let long = lengthNotice(title, 100) { return "이름은 \(long)" }
            if vaultHosts(hosts) == nil { return "허용 호스트를 example.com 처럼 적어 주세요. 여럿이면 쉼표로 나눕니다." }
            return kind.fields.first { $0.required && written[$0.id] == nil }.map { "\($0.label)\(endsInVowel($0.label) ? "를" : "을") 적어 주세요." }
        }
    }

    public let list: ListModel<VaultItem>
    public var edit: Edit?
    /// 쓴 기록. nil 이면 보고 있지 않다.
    public private(set) var uses: ListState<VaultUse>?
    public let secure: Bool
    @ObservationIgnored private let api: RuntimeAPI

    init(api: RuntimeAPI) {
        (self.api, secure) = (api, api.carriesSecrets)
        list = ListModel { api.carriesSecrets ? await api.list(["vault", "items"]) : .unsupported }
    }

    public func add() {
        edit = Edit(item: nil, kind: .login)
        list.notice = nil
    }

    public func fix(_ item: VaultItem) {
        guard let kind = item.known else { return }
        edit = Edit(item: item, kind: kind)
        list.notice = nil
    }

    /// 적던 값을 버린다. 저장됐는지 모르는 채로 닫아도 목록에서 바로 확인할 수 있게 다시 읽는다.
    public func close() async {
        let sent = edit?.result != nil
        (edit, list.notice) = (nil, nil)
        if sent { await list.refresh() }
    }

    public func save() async {
        guard let edit, !edit.blocked, edit.problem == nil else { return }
        self.edit?.saving = true
        let result = if let item = edit.item {
            await api.fixVault(item.id, fields: edit.written)
        } else {
            await api.addVault(edit.kind, label: edit.title, hosts: vaultHosts(edit.hosts) ?? [], fields: edit.written)
        }
        self.edit?.saving = false
        self.edit?.result = result
        // 값은 보낸 뒤에 이 맥에 남기지 않는다. 받지 않았거나 고치기의 결과를 모르면 고쳐서 다시 보낼 수 있게 둔다.
        if result == .saved || self.edit?.blocked == true { self.edit?.values = [:] }
        if result == .saved || result == .gone {
            let label = edit.item?.label ?? edit.title
            self.edit = nil
            list.tell(result == .saved ? "'\(label)' 항목을 저장했습니다." : "이미 지워진 항목입니다.", isError: result == .gone)
            await list.refresh()
        }
    }

    public func delete(_ item: VaultItem) async {
        let words = Words(
            gone: "이미 지워진 항목입니다.", failed: "지우지 못했습니다. 다시 시도해 주세요.",
            unconfirmed: "지워졌는지 확인하지 못했습니다. 목록에 남아 있으면 다시 지워 주세요."
        )
        let outcome = await list.send(words) { await self.api.write("DELETE", ["vault", "items", item.id]) }
        if case .done = outcome {
            list.remove(item.id)
            list.tell("'\(item.label)' 항목을 지웠습니다.", isError: false)
        } else {
            await list.refresh()
        }
    }

    public func showUses() async {
        uses = .loading
        list.notice = nil
        let read: ListState<VaultUse> = await api.list(["vault", "uses"])
        if uses != nil { uses = read }
    }

    public func hideUses() { uses = nil }
}

/// 받침이 없는 말인지. 로마자는 ID 처럼 읽히는 것만 쓴다.
private func endsInVowel(_ word: String) -> Bool {
    guard let last = word.unicodeScalars.last?.value else { return false }
    return (0xAC00...0xD7A3).contains(last) ? (last - 0xAC00) % 28 == 0 : true
}
