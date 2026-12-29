import AppKit

/// 앱 아이콘을 그려 iconset 폴더에 둔다. 말풍선은 폰 앱의 ic_chat 과 같다. 쓰는 법: swift icon.swift AppIcon.iconset
let folder = URL(filePath: CommandLine.arguments[1], directoryHint: .isDirectory)
try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)

func draw(_ pixels: Int) -> Data? {
    guard let bitmap = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
        colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0
    ), let canvas = NSGraphicsContext(bitmapImageRep: bitmap)?.cgContext else { return nil }
    // 1024 칸에 그린다. 왼쪽 위가 0 이다.
    canvas.scaleBy(x: CGFloat(pixels) / 1024, y: -CGFloat(pixels) / 1024)
    canvas.translateBy(x: 0, y: -1024)
    canvas.addPath(CGPath(roundedRect: CGRect(x: 100, y: 100, width: 824, height: 824), cornerWidth: 186, cornerHeight: 186, transform: nil))
    canvas.setFillColor(CGColor(srgbRed: 0x11 / 255, green: 0x11 / 255, blue: 0x13 / 255, alpha: 1))
    canvas.fillPath()
    // 24 칸짜리 말풍선을 가운데에 놓는다.
    canvas.translateBy(x: 512, y: 512)
    canvas.scaleBy(x: 24, y: 24)
    canvas.translateBy(x: -12, y: -12.35)
    canvas.move(to: CGPoint(x: 12, y: 4.5))
    canvas.addArc(tangent1End: CGPoint(x: 20.5, y: 4.5), tangent2End: CGPoint(x: 20.5, y: 10), radius: 2.5)
    canvas.addArc(tangent1End: CGPoint(x: 20.5, y: 16.5), tangent2End: CGPoint(x: 11.5, y: 16.5), radius: 2.5)
    canvas.addLine(to: CGPoint(x: 11.5, y: 16.5))
    canvas.addLine(to: CGPoint(x: 7, y: 20.2))
    canvas.addLine(to: CGPoint(x: 7, y: 16.5))
    canvas.addArc(tangent1End: CGPoint(x: 3.5, y: 16.5), tangent2End: CGPoint(x: 3.5, y: 10), radius: 2.5)
    canvas.addArc(tangent1End: CGPoint(x: 3.5, y: 4.5), tangent2End: CGPoint(x: 12, y: 4.5), radius: 2.5)
    canvas.closePath()
    canvas.setStrokeColor(CGColor(srgbRed: 1, green: 1, blue: 1, alpha: 1))
    canvas.setLineWidth(1.7)
    canvas.setLineJoin(.round)
    canvas.strokePath()
    return bitmap.representation(using: .png, properties: [:])
}

for size in [16, 32, 128, 256, 512] {
    try draw(size)?.write(to: folder.appending(path: "icon_\(size)x\(size).png"))
    try draw(size * 2)?.write(to: folder.appending(path: "icon_\(size)x\(size)@2x.png"))
}
