import AppKit
import Carbon.HIToolbox

/// 어느 앱을 쓰고 있든 듣는 단축키. 손쉬운 사용 권한이 없어도 된다.
struct KeyCombo: Codable, Equatable {
    var code: UInt16
    var flags: UInt

    /// Alfred(⌥Space), Spotlight(⌘Space), 입력 소스 바꾸기(⌃Space, ⌃⌥Space)와 겹치지 않는다.
    static let standard = KeyCombo(code: UInt16(kVK_ANSI_P), flags: NSEvent.ModifierFlags([.control, .option]).rawValue)

    private static let used: NSEvent.ModifierFlags = [.command, .control, .option, .shift]

    init(code: UInt16, flags: UInt) { (self.code, self.flags) = (code, flags) }

    /// 글자를 치는 키와 헷갈리지 않게 ⌘, ⌃, ⌥ 가운데 하나는 있어야 한다.
    init?(_ event: NSEvent) {
        let flags = event.modifierFlags.intersection(Self.used)
        guard !flags.isDisjoint(with: [.command, .control, .option]) else { return nil }
        self.init(code: event.keyCode, flags: flags.rawValue)
    }

    private var modifiers: NSEvent.ModifierFlags { NSEvent.ModifierFlags(rawValue: flags) }

    fileprivate var carbon: UInt32 {
        [(NSEvent.ModifierFlags.command, cmdKey), (.control, controlKey), (.option, optionKey), (.shift, shiftKey)]
            .reduce(0) { modifiers.contains($1.0) ? $0 | UInt32($1.1) : $0 }
    }

    var label: String {
        let marks = [(NSEvent.ModifierFlags.control, "⌃"), (.option, "⌥"), (.shift, "⇧"), (.command, "⌘")]
        return marks.filter { modifiers.contains($0.0) }.map(\.1).joined() + Self.name(code)
    }

    private static let names = [
        kVK_Space: "Space", kVK_Return: "↩", kVK_Tab: "⇥", kVK_Delete: "⌫", kVK_Escape: "⎋", kVK_LeftArrow: "←", kVK_RightArrow: "→",
        kVK_UpArrow: "↑", kVK_DownArrow: "↓", kVK_F1: "F1", kVK_F2: "F2", kVK_F3: "F3", kVK_F4: "F4", kVK_F5: "F5", kVK_F6: "F6",
        kVK_F7: "F7", kVK_F8: "F8", kVK_F9: "F9", kVK_F10: "F10", kVK_F11: "F11", kVK_F12: "F12",
    ]

    /// 한글을 치고 있어도 영문 자판의 글자로 적는다.
    private static func name(_ code: UInt16) -> String {
        if let known = names[Int(code)] { return known }
        guard let source = TISCopyCurrentASCIICapableKeyboardLayoutInputSource()?.takeRetainedValue(),
              let raw = TISGetInputSourceProperty(source, kTISPropertyUnicodeKeyLayoutData) else { return "?" }
        let layout = Unmanaged<CFData>.fromOpaque(raw).takeUnretainedValue() as Data
        var dead: UInt32 = 0
        var length = 0
        var typed = [UniChar](repeating: 0, count: 4)
        layout.withUnsafeBytes { bytes in
            _ = UCKeyTranslate(
                bytes.bindMemory(to: UCKeyboardLayout.self).baseAddress, code, UInt16(kUCKeyActionDisplay), 0, UInt32(LMGetKbdType()),
                OptionBits(kUCKeyTranslateNoDeadKeysBit), &dead, typed.count, &length, &typed
            )
        }
        return length > 0 ? String(utf16CodeUnits: typed, count: length).uppercased() : "?"
    }
}

@MainActor
final class HotKey {
    var onPress: () -> Void = {}
    private var key: EventHotKeyRef?
    private var handler: EventHandlerRef?

    init() {
        var pressed = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, me in
            guard let me else { return OSStatus(eventNotHandledErr) }
            let hotKey = Unmanaged<HotKey>.fromOpaque(me).takeUnretainedValue()
            MainActor.assumeIsolated { hotKey.onPress() }
            return noErr
        }, 1, &pressed, Unmanaged.passUnretained(self).toOpaque(), &handler)
    }

    isolated deinit {
        set(nil)
        if let handler { RemoveEventHandler(handler) }
    }

    /// 다른 앱이 먼저 잡아 쓸 수 없으면 false.
    @discardableResult
    func set(_ combo: KeyCombo?) -> Bool {
        if let key { UnregisterEventHotKey(key) }
        key = nil
        guard let combo else { return true }
        let id = EventHotKeyID(signature: OSType(0x4F_50_4B_4C), id: 1)
        return RegisterEventHotKey(UInt32(combo.code), combo.carbon, id, GetApplicationEventTarget(), 0, &key) == noErr
    }
}
