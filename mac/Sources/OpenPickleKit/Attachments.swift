import AVFoundation
import Foundation
import ImageIO
import UniformTypeIdentifiers

/// 서버의 상한과 같다.
public let maxAttachments = 5
private let maxFileBytes = 20 * 1024 * 1024
private let maxScenes = 24

/// 사용자에게 그대로 보일 까닭.
public struct AttachmentProblem: Error, Equatable {
    public let message: String

    init(_ message: String) { self.message = message }
}

/// 길이가 `duration` 밀리초인 영상에서 고르게 뽑을 장면의 시각. 맨 앞은 늘 있다. 짧은 영상은 반 초보다 촘촘히 뽑지 않는다.
func sceneTimes(_ duration: Int) -> [Int] {
    let count = min(max(duration / 500, 1), maxScenes)
    return (0..<count).map { $0 * duration / count }
}

/// 서버가 준 이름을 이 맥의 파일 이름으로 쓴다. 다른 폴더를 가리킬 수 없고 확장자는 남는다.
func localFileName(_ name: String) -> String {
    let clean = String(name.map { "/\\:".contains($0) || $0.unicodeScalars.contains { $0.properties.generalCategory == .control } ? "_" : $0 })
        .trimmingCharacters(in: CharacterSet(charactersIn: " ."))
    guard let dot = clean.lastIndex(of: "."), dot > clean.startIndex, clean.distance(from: dot, to: clean.endIndex) <= 11 else {
        return clean.isEmpty ? "file" : String(clean.prefix(60))
    }
    return String(clean[..<dot].prefix(60) + clean[dot...])
}

/// 그림 파일을 긴 쪽이 `longSide` 를 넘지 않게 읽는다. 찍은 방향대로 바로 세우고, 작은 그림은 키우지 않는다.
public func readPicture(_ source: CGImageSource, longSide: Int) -> CGImage? {
    CGImageSourceCreateThumbnailAtIndex(source, 0, [
        kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceShouldCacheImmediately: true, kCGImageSourceThumbnailMaxPixelSize: longSide,
    ] as CFDictionary)
}

/// 투명한 곳은 희게 칠한다. JPEG 에는 투명이 없어 그대로 바꾸면 검게 나온다. 찍은 곳 같은 정보는 빠진다.
func jpeg(_ image: CGImage, quality: Double) -> Data? {
    guard let space = CGColorSpace(name: CGColorSpace.sRGB), let canvas = CGContext(
        data: nil, width: image.width, height: image.height, bitsPerComponent: 8, bytesPerRow: 0, space: space,
        bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
    ) else { return nil }
    let whole = CGRect(x: 0, y: 0, width: image.width, height: image.height)
    canvas.setFillColor(CGColor(srgbRed: 1, green: 1, blue: 1, alpha: 1))
    canvas.fill(whole)
    canvas.draw(image, in: whole)
    let out = NSMutableData()
    guard let opaque = canvas.makeImage(), let target = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil) else { return nil }
    CGImageDestinationAddImage(target, opaque, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
    return CGImageDestinationFinalize(target) ? out as Data : nil
}

/// 사진은 줄여서 JPEG 으로, 영상은 장면만, 나머지는 그대로 올린다. 어디까지 했는지 `tell` 로 알린다.
public func uploadAttachment(_ file: URL, to api: RuntimeAPI, tell: @Sendable (String) -> Void = { _ in }) async throws -> FileInfo {
    let known = try? file.resourceValues(forKeys: [.contentTypeKey, .isDirectoryKey, .fileSizeKey])
    if known?.isDirectory == true { throw AttachmentProblem("폴더는 보낼 수 없습니다") }
    let type = known?.contentType ?? .data
    // Finder 는 한글 이름을 자모로 풀어 둔다. 그대로 보내면 폰과 서버에서 다른 이름이 된다.
    let name = file.lastPathComponent.precomposedStringWithCanonicalMapping
    if type.conforms(to: .movie) { return try await uploadVideo(file, name: name, to: api, tell: tell) }
    if type.conforms(to: .image), !type.conforms(to: .svg) {
        guard let source = CGImageSourceCreateWithURL(file as CFURL, nil) else { throw AttachmentProblem("사진을 읽지 못했습니다") }
        return try await uploadPicture(source, name: name, to: api)
    }
    if let size = known?.fileSize, size > maxFileBytes { throw AttachmentProblem("파일은 20MB 까지 올릴 수 있습니다") }
    guard let data = try? Data(contentsOf: file) else { throw AttachmentProblem("파일을 읽지 못했습니다") }
    return try await sending { try await api.upload(name: name, mime: type.preferredMIMEType ?? "application/octet-stream", data: data) }
}

/// 붙여 넣은 그림.
public func uploadAttachment(picture data: Data, to api: RuntimeAPI) async throws -> FileInfo {
    guard let source = CGImageSourceCreateWithData(data as CFData, nil) else { throw AttachmentProblem("그림을 읽지 못했습니다") }
    return try await uploadPicture(source, name: "붙여 넣은 그림", to: api)
}

private func uploadPicture(_ source: CGImageSource, name: String, to api: RuntimeAPI) async throws -> FileInfo {
    guard let data = readPicture(source, longSide: 2_048).flatMap({ jpeg($0, quality: 0.9) }) else { throw AttachmentProblem("사진을 읽지 못했습니다") }
    return try await sending { try await api.upload(name: (name as NSString).deletingPathExtension + ".jpg", mime: "image/jpeg", data: data) }
}

private func uploadVideo(_ file: URL, name: String, to api: RuntimeAPI, tell: @Sendable (String) -> Void) async throws -> FileInfo {
    let video = AVURLAsset(url: file)
    guard let length = try? await video.load(.duration), length.isNumeric else { throw AttachmentProblem("영상을 읽지 못했습니다") }
    let duration = Int(length.seconds * 1_000)
    let reader = AVAssetImageGenerator(asset: video)
    reader.appliesPreferredTrackTransform = true
    reader.maximumSize = CGSize(width: 1_024, height: 1_024)
    (reader.requestedTimeToleranceBefore, reader.requestedTimeToleranceAfter) = (.zero, .zero)
    let times = sceneTimes(duration)
    var scenes: [(at: Int, jpeg: Data)] = []
    for (number, at) in times.enumerated() {
        try Task.checkCancellation()
        tell("장면 \(number + 1)/\(times.count)")
        guard let scene = try? await reader.image(at: CMTime(value: Int64(at), timescale: 1_000)).image, let data = jpeg(scene, quality: 0.85) else { continue }
        scenes.append((at, data))
    }
    if scenes.isEmpty { throw AttachmentProblem("영상을 읽지 못했습니다") }
    tell("올리는 중")
    return try await sending { try await api.uploadScenes(name: name, duration: duration, scenes: scenes) }
}

private func sending(_ send: () async throws -> FileInfo) async throws -> FileInfo {
    do {
        return try await send()
    } catch let failure as HTTPFailure {
        throw AttachmentProblem(failure.status == 422 ? failure.message ?? "서버가 파일을 받지 못했습니다" : "서버가 파일을 받지 못했습니다")
    } catch {
        try Task.checkCancellation()
        throw AttachmentProblem("올리지 못했습니다. 연결을 확인하세요")
    }
}

/// 대화에 붙은 파일을 받아 두는 곳. 볼 때 받고, 하루 지난 것은 지운다.
public actor ReceivedFiles {
    private let api: RuntimeAPI
    private let folder: URL
    private var coming: [URL: Task<URL, Error>] = [:]

    public init(api: RuntimeAPI, folder: URL) { (self.api, self.folder) = (api, folder) }

    /// 붙인 영상은 `scene` 번째 장면이다.
    public func local(_ file: FileInfo, scene: Int? = nil) async throws -> URL {
        let inside = folder.appending(path: file.id.filter { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_" || $0 == "-") })
        let place = inside.appending(path: scene.map { "scene-\($0).jpg" } ?? localFileName(file.name))
        if let coming = coming[place] { return try await coming.value }
        if FileManager.default.fileExists(atPath: place.path) { return place }
        let work = Task { [api] in
            try FileManager.default.createDirectory(at: inside, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            try await api.download(file.id, scene: scene, to: place)
            // 밖에서 온 파일로 적어 두어, 열 때 macOS 가 살펴보게 한다.
            var values = URLResourceValues()
            values.quarantineProperties = [kLSQuarantineTypeKey as String: kLSQuarantineTypeOtherDownload as String, kLSQuarantineAgentNameKey as String: "Open Pickle"]
            var target = place
            try? target.setResourceValues(values)
            return place
        }
        coming[place] = work
        defer { coming[place] = nil }
        return try await work.value
    }

    /// 깨진 파일이 남아 있으면 다시 받아도 그 파일을 또 읽는다.
    public func drop(_ place: URL) { try? FileManager.default.removeItem(at: place) }

    public func forget() { try? FileManager.default.removeItem(at: folder) }

    public func clearOld(before: Date = .now.addingTimeInterval(-86_400)) {
        for item in (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.contentModificationDateKey])) ?? [] {
            let changed = try? item.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate
            if let changed, changed < before { try? FileManager.default.removeItem(at: item) }
        }
    }
}
