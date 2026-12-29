import AppKit
import OpenPickleKit
import SwiftUI
import UniformTypeIdentifiers

/// 대화에 붙은 파일을 보이고 연다.
@MainActor @Observable
final class FileStore {
    /// 미리 보기로 띄울 파일.
    var previewing: URL?
    @ObservationIgnored private let received: ReceivedFiles
    @ObservationIgnored private let pictures = NSCache<NSString, NSImage>()

    init(api: RuntimeAPI, folder: URL) {
        received = ReceivedFiles(api: api, folder: folder)
        pictures.totalCostLimit = 48 * 1024 * 1024
        Task { [received] in await received.clearOld() }
    }

    func ready(_ file: FileInfo, longSide: Int) -> NSImage? { pictures.object(forKey: "\(file.id)/\(longSide)" as NSString) }

    func picture(_ file: FileInfo, longSide: Int) async -> NSImage? {
        if let ready = ready(file, longSide: longSide) { return ready }
        guard let place = try? await received.local(file, scene: file.isScenes ? 0 : nil) else { return nil }
        let read = await Task.detached { CGImageSourceCreateWithURL(place as CFURL, nil).flatMap { readPicture($0, longSide: longSide) } }.value
        guard let read else {
            await received.drop(place)
            return nil
        }
        let image = NSImage(cgImage: read, size: .zero)
        pictures.setObject(image, forKey: "\(file.id)/\(longSide)" as NSString, cost: read.bytesPerRow * read.height)
        return image
    }

    func preview(_ file: FileInfo, onProblem: @escaping (String) -> Void) {
        with(file, onProblem) { self.previewing = $0 }
    }

    func open(_ file: FileInfo, onProblem: @escaping (String) -> Void) {
        with(file, onProblem) { if !NSWorkspace.shared.open($0) { onProblem("이 맥에서 열 수 있는 앱이 없습니다.") } }
    }

    func save(_ file: FileInfo, onProblem: @escaping (String) -> Void) {
        with(file, onProblem) { place in
            let panel = NSSavePanel()
            panel.nameFieldStringValue = place.lastPathComponent
            guard panel.runModal() == .OK, let target = panel.url else { return }
            do {
                try? FileManager.default.removeItem(at: target)
                try FileManager.default.copyItem(at: place, to: target)
            } catch {
                onProblem("파일을 저장하지 못했습니다.")
            }
        }
    }

    func forget() {
        pictures.removeAllObjects()
        Task { [received] in await received.forget() }
    }

    private func with(_ file: FileInfo, _ onProblem: @escaping (String) -> Void, _ work: @escaping (URL) -> Void) {
        Task {
            guard let place = try? await received.local(file, scene: file.isScenes ? 0 : nil) else {
                return onProblem("파일을 받지 못했습니다. 연결을 확인하세요.")
            }
            work(place)
        }
    }
}

struct MessageFiles: View {
    let attached: [FileInfo]
    let mine: Bool
    let files: FileStore
    let onReply: (() -> Void)?
    let onProblem: (String) -> Void

    private static let tile: CGFloat = 132

    var body: some View {
        let pictures = attached.filter(\.isImage)
        let others = attached.filter { !$0.isImage }
        VStack(alignment: mine ? .trailing : .leading, spacing: 6) {
            if !mine, pictures.count == 1 {
                let size = Self.fit(pictures[0])
                tile(pictures[0], longSide: 1_024).frame(width: size.width, height: size.height)
            } else {
                ForEach(Array(stride(from: 0, to: pictures.count, by: 4)), id: \.self) { from in
                    HStack(spacing: 6) {
                        ForEach(pictures[from..<min(from + 4, pictures.count)]) { tile($0, longSide: 512).frame(width: Self.tile, height: Self.tile) }
                    }
                }
            }
            ForEach(others) { file in
                Button { files.preview(file, onProblem: onProblem) } label: { FileChip(name: file.name, detail: Self.detail(file), symbol: Self.symbol(file)) }
                    .buttonStyle(.plain).contextMenu { menu(file) }
            }
        }
    }

    private func tile(_ file: FileInfo, longSide: Int) -> some View {
        Button { files.preview(file, onProblem: onProblem) } label: { Picture(file: file, files: files, longSide: longSide) }
            .buttonStyle(.plain).contextMenu { menu(file) }.accessibilityLabel("그림 \(file.name)")
    }

    @ViewBuilder private func menu(_ file: FileInfo) -> some View {
        Button("열기") { files.open(file, onProblem: onProblem) }
        Button("저장…") { files.save(file, onProblem: onProblem) }
        if let onReply { Button("답장", action: onReply) }
    }

    /// 답 안의 그림 하나는 크게 보인다. 크기를 미리 알아, 그림이 와도 목록이 움직이지 않는다.
    static func fit(_ file: FileInfo) -> CGSize {
        let (width, height) = (Double(file.width ?? 0), Double(file.height ?? 0))
        let ratio = width > 0 && height > 0 ? min(max(width / height, 0.25), 6) : 4 / 3
        let wide = min(420, 360 * ratio)
        return CGSize(width: wide.rounded(), height: (wide / ratio).rounded())
    }

    static func detail(_ file: FileInfo) -> String {
        if let length = file.durationMs { return String(format: "%d:%02d", length / 60_000, length / 1_000 % 60) }
        return file.size.map { $0.formatted(.byteCount(style: .file)) } ?? ""
    }

    static func symbol(_ file: FileInfo) -> String { file.kind == "video" ? "film" : "doc" }
}

private struct Picture: View {
    let file: FileInfo
    let files: FileStore
    let longSide: Int
    @State private var image: NSImage?
    @State private var failed = false

    var body: some View {
        ZStack {
            Color.ink(Ink.subtle)
            if let image = image ?? files.ready(file, longSide: longSide) {
                Image(nsImage: image).resizable().scaledToFill()
            } else if failed {
                Label("받지 못했습니다", systemImage: "arrow.clockwise").type(.small, Ink.secondary)
            }
        }
        .frame(minWidth: 0, maxWidth: .infinity, minHeight: 0, maxHeight: .infinity)
        .clipShape(.rect(cornerRadius: 12))
        .contentShape(.rect(cornerRadius: 12))
        .task {
            image = await files.picture(file, longSide: longSide)
            failed = image == nil
        }
    }
}

struct FileChip: View {
    let name: String
    let detail: String
    let symbol: String

    var body: some View {
        HStack(spacing: 9) {
            Image(systemName: symbol).foregroundStyle(Color.ink(Ink.secondary))
            VStack(alignment: .leading, spacing: 0) {
                Text(name).type(.detail).lineLimit(1).truncationMode(.middle)
                if !detail.isEmpty { Text(detail).type(.small, Ink.secondary).lineLimit(1) }
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 6)
        .frame(minHeight: 40).frame(maxWidth: 320, alignment: .leading).fixedSize(horizontal: true, vertical: false)
        .background(Color.ink(Ink.subtle), in: .rect(cornerRadius: 10)).contentShape(.rect(cornerRadius: 10))
    }
}

// MARK: 보내기 전의 파일

struct DraftFile: Identifiable {
    enum Source { case file(URL), picture(Data) }

    let id = UUID()
    let source: Source
    let name: String
    var progress = ""
    var problem: String?
    var uploaded: FileInfo?
}

/// 고른 파일은 바로 올리기 시작해, 보낼 때 기다리지 않게 한다.
@MainActor @Observable
final class DraftBox {
    private(set) var files: [DraftFile] = []
    @ObservationIgnored private let chat: ChatModel
    @ObservationIgnored private var uploads: [UUID: Task<Void, Never>] = [:]

    init(chat: ChatModel) { self.chat = chat }

    var ready: Bool { files.allSatisfy { $0.uploaded != nil } }
    var uploaded: [FileInfo] { files.compactMap(\.uploaded) }

    func add(_ urls: [URL]) { add(urls.map { DraftFile(source: .file($0), name: $0.lastPathComponent.precomposedStringWithCanonicalMapping) }) }
    func add(picture: Data) { add([DraftFile(source: .picture(picture), name: "붙여 넣은 그림")]) }

    private func add(_ added: [DraftFile]) {
        let room = maxAttachments - files.count
        if added.count > room { chat.tell("파일은 한 번에 \(maxAttachments)개까지 보낼 수 있습니다.") }
        files += added.prefix(room)
        added.prefix(room).forEach(upload)
    }

    func upload(_ draft: DraftFile) {
        change(draft.id) { ($0.progress, $0.problem) = ("올리는 중", nil) }
        uploads[draft.id] = Task { [weak self, api = chat.api] in
            do {
                let file = switch draft.source {
                case .file(let url): try await uploadAttachment(url, to: api) { said in
                    Task { @MainActor in self?.change(draft.id) { $0.progress = said } }
                }
                case .picture(let data): try await uploadAttachment(picture: data, to: api)
                }
                self?.change(draft.id) { $0.uploaded = file }
            } catch let problem as AttachmentProblem {
                self?.change(draft.id) { $0.problem = problem.message }
            } catch {}
        }
    }

    func remove(_ draft: DraftFile) {
        uploads.removeValue(forKey: draft.id)?.cancel()
        files.removeAll { $0.id == draft.id }
    }

    func clear() {
        files = []
        uploads = [:]
    }

    private func change(_ id: UUID, _ work: (inout DraftFile) -> Void) {
        if let index = files.firstIndex(where: { $0.id == id }) { work(&files[index]) }
    }
}

struct DraftStrip: View {
    let drafts: DraftBox

    var body: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 6) {
                ForEach(drafts.files) { draft in
                    HStack(spacing: 2) {
                        Button { if draft.problem != nil { drafts.upload(draft) } } label: {
                            FileChip(
                                name: draft.name, detail: draft.problem.map { "\($0) · 다시" } ?? (draft.uploaded == nil ? draft.progress : "준비됨"),
                                symbol: draft.problem == nil ? "doc" : "exclamationmark.circle"
                            )
                        }
                        .buttonStyle(.plain)
                        IconButton(symbol: "xmark", label: "\(draft.name) 빼기", size: 10) { drafts.remove(draft) }
                    }
                }
            }
        }
        .scrollIndicators(.never)
    }
}
