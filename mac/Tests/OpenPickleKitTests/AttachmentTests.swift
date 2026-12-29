import AVFoundation
import FakeServer
import Foundation
import ImageIO
import Testing
import UniformTypeIdentifiers
@testable import OpenPickleKit

/// 폰 앱의 AttachmentFilesTest.kt 와 같은 경우들과, 올리고 받는 것.

private func image(_ width: Int, _ height: Int) -> CGImage {
    let canvas = CGContext(
        data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
    )!
    canvas.setFillColor(CGColor(srgbRed: 1, green: 0, blue: 0, alpha: 1))
    canvas.fill(CGRect(x: 0, y: 0, width: width / 2, height: height))
    return canvas.makeImage()!
}

private func png(_ width: Int, _ height: Int) -> Data {
    let out = NSMutableData()
    let target = CGImageDestinationCreateWithData(out, UTType.png.identifier as CFString, 1, nil)!
    CGImageDestinationAddImage(target, image(width, height), nil)
    CGImageDestinationFinalize(target)
    return out as Data
}

/// multipart 본문의 조각들. 머리와 내용이다.
private func parts(_ request: FakeServer.Request) throws -> [(head: String, body: Data)] {
    let type = try #require(request.headers["Content-Type"])
    let boundary = Data("--\(type.components(separatedBy: "boundary=").last!)".utf8)
    var found: [(String, Data)] = []
    var from = try #require(request.data.range(of: boundary)).upperBound
    while let next = request.data.range(of: boundary, in: from..<request.data.endIndex) {
        let part = request.data[from + 2..<next.lowerBound - 2]
        let blank = try #require(part.range(of: Data("\r\n\r\n".utf8)))
        found.append((String(decoding: part[..<blank.lowerBound], as: UTF8.self), Data(part[blank.upperBound...])))
        from = next.upperBound
    }
    return found
}

private let taken = #"{"id":"file_1","name":"x","mime":"image/jpeg","size":3,"kind":"image"}"#

@Suite final class AttachmentTests {
    private let server = FakeServer()
    private let folder = URL.temporaryDirectory.appending(path: "op-mac-test-\(UUID().uuidString)")

    init() throws { try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true) }
    deinit { try? FileManager.default.removeItem(at: folder) }

    private func file(_ name: String, _ data: Data) throws -> URL {
        let place = folder.appending(path: name)
        try data.write(to: place)
        return place
    }

    @Test func 장면은_영상_전체에_고르고_짧은_영상은_적다() {
        #expect(sceneTimes(3_600_000) == (0..<24).map { $0 * 150_000 })
        #expect(sceneTimes(3_000) == [0, 500, 1_000, 1_500, 2_000, 2_500])
        #expect(sceneTimes(300) == [0])
        #expect(sceneTimes(86_400_000).last == 82_800_000)
    }

    @Test func 파일_이름은_폴더를_벗어나지_못하고_확장자를_지닌다() {
        #expect(localFileName("1월 가계부.xlsx") == "1월 가계부.xlsx")
        #expect(localFileName("/../etc/passwd") == "_.._etc_passwd")
        #expect(localFileName("..") == "file")
        #expect(localFileName("a\u{0}b.pdf") == "a_b.pdf")
        let long = localFileName(String(repeating: "가", count: 300) + ".pdf")
        #expect(long.hasSuffix(".pdf") && long.utf8.count <= 255)
        #expect(localFileName(String(repeating: "a", count: 300)).count == 60)
    }

    @Test func 사진은_줄여서_JPEG_으로_올리고_투명한_곳은_희다() async throws {
        server.on("POST /files", taken)
        // Finder 처럼 이름을 자모로 풀어 둔다.
        let photo = try file("영수증.PNG".decomposedStringWithCanonicalMapping, png(4_000, 1_000))
        #expect(try await uploadAttachment(photo, to: server.api).id == "file_1")
        let part = try parts(server.requests("POST /files")[0])[0]
        #expect(part.head.unicodeScalars.elementsEqual("Content-Disposition: form-data; name=\"file\"; filename=\"영수증.jpg\"\r\nContent-Type: image/jpeg".unicodeScalars))
        let sent = try #require(CGImageSourceCreateWithData(part.body as CFData, nil).flatMap { CGImageSourceCreateImageAtIndex($0, 0, nil) })
        #expect(sent.width == 2_048 && sent.height == 512)
        var pixel = [UInt8](repeating: 0, count: 4)
        CGContext(data: &pixel, width: 1, height: 1, bitsPerComponent: 8, bytesPerRow: 4, space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)?
            .draw(sent.cropping(to: CGRect(x: 1_900, y: 250, width: 1, height: 1))!, in: CGRect(x: 0, y: 0, width: 1, height: 1))
        #expect(pixel[0] > 250 && pixel[1] > 250 && pixel[2] > 250)

        _ = try await uploadAttachment(picture: png(20, 10), to: server.api)
        #expect(try parts(server.requests("POST /files")[1])[0].head.contains("붙여 넣은 그림.jpg"))
    }

    @Test func 다른_파일은_그대로_올리고_못_올리는_까닭을_말한다() async throws {
        server.on("POST /files", taken)
        let note = Data("가,나\n1,2\n".utf8)
        _ = try await uploadAttachment(try file("표.csv", note), to: server.api)
        let part = try parts(server.requests("POST /files")[0])[0]
        #expect(part.body == note)
        #expect(part.head.contains("표.csv") && part.head.contains("text/csv"))

        func problem(_ url: URL) async -> String? {
            do { _ = try await uploadAttachment(url, to: server.api) } catch { return (error as? AttachmentProblem)?.message }
            return nil
        }
        #expect(await problem(folder) == "폴더는 보낼 수 없습니다")
        #expect(await problem(try file("깨진.png", note)) == "사진을 읽지 못했습니다")
        #expect(await problem(try file("큰.bin", Data(count: 20 * 1_024 * 1_024 + 1))) == "파일은 20MB 까지 올릴 수 있습니다")
        #expect(server.requests("POST /files").count == 1)
        server.on("POST /files") { _ in (422, #"{"error":{"code":"unsupported","message":"이런 파일은 읽지 못합니다"}}"#) }
        #expect(await problem(try file("a.txt", note)) == "이런 파일은 읽지 못합니다")
        server.on("POST /files") { _ in throw URLError(.networkConnectionLost) }
        #expect(await problem(try file("b.txt", note)) == "올리지 못했습니다. 연결을 확인하세요")
    }

    @Test func 영상은_장면만_올린다() async throws {
        server.on("POST /files/video", taken)
        let movie = folder.appending(path: "산책.mov")
        let writer = try AVAssetWriter(outputURL: movie, fileType: .mov)
        let track = AVAssetWriterInput(mediaType: .video, outputSettings: [AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: 64, AVVideoHeightKey: 64])
        let frames = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: track, sourcePixelBufferAttributes: [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA, kCVPixelBufferWidthKey as String: 64, kCVPixelBufferHeightKey as String: 64,
        ])
        writer.add(track)
        #expect(writer.startWriting())
        writer.startSession(atSourceTime: .zero)
        for frame in 0..<20 {
            while !track.isReadyForMoreMediaData { try await Task.sleep(for: .milliseconds(5)) }
            var buffer: CVPixelBuffer?
            CVPixelBufferPoolCreatePixelBuffer(nil, try #require(frames.pixelBufferPool), &buffer)
            frames.append(try #require(buffer), withPresentationTime: CMTime(value: Int64(frame), timescale: 10))
        }
        writer.endSession(atSourceTime: CMTime(value: 20, timescale: 10))
        track.markAsFinished()
        await writer.finishWriting()

        _ = try await uploadAttachment(movie, to: server.api)
        let sent = try parts(server.requests("POST /files/video")[0])
        func values(_ name: String) -> [String] { sent.filter { $0.head.contains("name=\"\(name)\"") }.map { String(decoding: $0.body, as: UTF8.self) } }
        #expect(values("name") == ["산책.mov"])
        #expect(values("duration_ms") == ["2000"])
        #expect(values("scenes_ms") == ["0", "500", "1000", "1500"])
        #expect(sent.filter { $0.head.contains("name=\"scenes\"") }.allSatisfy { $0.body.starts(with: [0xFF, 0xD8]) })
    }

    @Test func 받은_파일은_한_번만_받고_끊긴_것은_남기지_않는다() async throws {
        let info = FileInfo(id: "file_1", name: "../보고서.txt", mime: "text/plain")
        let received = ReceivedFiles(api: server.api, folder: folder.appending(path: "received"))
        server.on("GET /files/file_1") { _ in throw URLError(.networkConnectionLost) }
        await #expect(throws: (any Error).self) { try await received.local(info) }
        server.on("GET /files/file_1") { _ in
            try await Task.sleep(for: .milliseconds(50))
            return (200, "내용")
        }
        async let (first, second) = (received.local(info), received.local(info))
        let places = try await [first, second, received.local(info)]
        #expect(Set(places).count == 1)
        #expect(places[0].path.hasPrefix(folder.appending(path: "received").path) && places[0].lastPathComponent == "_보고서.txt")
        #expect(try String(contentsOf: places[0], encoding: .utf8) == "내용")
        #expect(server.requests("GET /files/file_1").count == 2)
        #expect(try places[0].resourceValues(forKeys: [.quarantinePropertiesKey]).quarantineProperties != nil, "열 때 macOS 가 살펴본다")
        await received.clearOld()
        #expect(FileManager.default.fileExists(atPath: places[0].path))
        await received.clearOld(before: .now.addingTimeInterval(60))
        #expect(!FileManager.default.fileExists(atPath: places[0].path))
    }
}
