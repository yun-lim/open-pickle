import AppKit
import SwiftUI

/// 폰 앱(ui/theme/Color.kt)과 같은 색. 색 면은 쓰지 않고, 의미가 있는 색은 글과 점에만 쓴다.
enum Ink {
    static let canvas = dynamic(0xFFFFFF, 0x0C0C0E)
    static let card = dynamic(0xFFFFFF, 0x161618)
    static let subtle = dynamic(0xF6F6F7, 0x1E1E22)
    static let userBubble = dynamic(0xF2F2F4, 0x1E1E22)
    static let primary = dynamic(0x111113, 0xF5F5F7)
    static let secondary = dynamic(0x6E6E73, 0x9C9CA4)
    static let tertiary = dynamic(0x71717A, 0x85858D)
    static let hairline = dynamic(0xE8E8EC, 0x26262A)
    static let hairlineSoft = dynamic(0xF1F1F4, 0x1E1E22)
    static let cta = dynamic(0x111113, 0xF5F5F7)
    static let onCta = dynamic(0xFFFFFF, 0x111113)
    static let sendOff = dynamic(0xF6F6F7, 0x2A2A2F)
    static let success = dynamic(0x1F9D55, 0x30D158)
    static let danger = dynamic(0xC93B2B, 0xF06A5E)
    static let warning = dynamic(0x9A5B00, 0xE0A24A)
    static let minor = dynamic(0xA1A1A6, 0x5E5E66)

    private static func dynamic(_ light: Int, _ dark: Int) -> NSColor {
        func color(_ hex: Int) -> NSColor {
            NSColor(srgbRed: CGFloat(hex >> 16 & 0xFF) / 255, green: CGFloat(hex >> 8 & 0xFF) / 255, blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
        }
        let (light, dark) = (color(light), color(dark))
        return NSColor(name: nil) { $0.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light }
    }
}

extension Color {
    static func ink(_ color: NSColor) -> Color { Color(nsColor: color) }
}

/// 글씨 크기 하나와 그 줄 높이. 보기 메뉴에서 고른 배율을 곱해 쓴다.
struct Typeface: Equatable {
    var size: CGFloat
    var line: CGFloat
    var weight = NSFont.Weight.regular
    var mono = false

    static let body = Typeface(size: 14, line: 22)
    static let user = Typeface(size: 14, line: 21)
    static let heading = Typeface(size: 15.5, line: 23, weight: .bold)
    static let title = Typeface(size: 15, line: 21, weight: .semibold)
    static let detail = Typeface(size: 13, line: 19)
    static let small = Typeface(size: 11.5, line: 16)
    static let code = Typeface(size: 12.5, line: 19, mono: true)

    func scaled(_ scale: CGFloat) -> Typeface { Typeface(size: size * scale, line: (line * scale).rounded(), weight: weight, mono: mono) }
    func weight(_ weight: NSFont.Weight) -> Typeface { Typeface(size: size, line: line, weight: weight, mono: mono) }

    var font: NSFont { mono ? .monospacedSystemFont(ofSize: size, weight: weight) : .systemFont(ofSize: size, weight: weight) }

    /// 한글과 로마자의 높이가 달라도 줄 높이가 같게 하고, 글자를 줄 가운데에 둔다.
    func paragraph() -> NSMutableParagraphStyle {
        let style = NSMutableParagraphStyle()
        style.minimumLineHeight = line
        style.maximumLineHeight = line
        style.lineBreakStrategy = [.hangulWordPriority, .pushOut]
        return style
    }

    var lift: CGFloat {
        let font = font
        return ((line - (font.ascender - font.descender)) / 2).rounded(.down)
    }
}

private struct TextScaleKey: EnvironmentKey { static let defaultValue: CGFloat = 1 }

extension EnvironmentValues {
    var textScale: CGFloat {
        get { self[TextScaleKey.self] }
        set { self[TextScaleKey.self] = newValue }
    }
}

private struct TypefaceModifier: ViewModifier {
    @Environment(\.textScale) private var scale
    let face: Typeface

    func body(content: Content) -> some View {
        let face = face.scaled(scale)
        content.font(Font(face.font)).lineSpacing(max(face.line - (face.font.ascender - face.font.descender + face.font.leading), 0))
    }
}

extension View {
    func type(_ face: Typeface, _ color: NSColor = Ink.primary) -> some View {
        modifier(TypefaceModifier(face: face)).foregroundStyle(Color.ink(color))
    }
}

/// 거절, 닫기처럼 권하지 않는 단추와 승인, 저장처럼 하려는 일의 단추.
struct WideButton: ButtonStyle {
    var primary = false
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .type(.detail.weight(.semibold), primary ? Ink.onCta : Ink.primary)
            .frame(maxWidth: .infinity, minHeight: 36)
            .padding(.horizontal, 14)
            .background(Color.ink(primary ? Ink.cta : Ink.subtle), in: .rect(cornerRadius: 10))
            .opacity(!enabled ? 0.4 : configuration.isPressed ? 0.75 : 1)
            .contentShape(.rect(cornerRadius: 10))
    }
}

struct QuietButton: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .type(.small.weight(.semibold))
            .padding(.horizontal, 8)
            .frame(minHeight: 26)
            .background(Color.ink(Ink.subtle).opacity(configuration.isPressed ? 1 : 0), in: .rect(cornerRadius: 7))
            .opacity(enabled ? 1 : 0.4)
            .contentShape(.rect(cornerRadius: 7))
    }
}

struct IconButton: View {
    let symbol: String
    let label: String
    var size: CGFloat = 14
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: size, weight: .medium)).foregroundStyle(Color.ink(Ink.secondary))
                .frame(width: 30, height: 30).contentShape(.circle)
        }
        .buttonStyle(.plain).help(label).accessibilityLabel(label)
    }
}
