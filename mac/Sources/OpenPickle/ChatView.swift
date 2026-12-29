import OpenPickleKit
import QuickLook
import SwiftUI

struct ChatView: View {
    let chat: ChatModel
    @Bindable var files: FileStore
    let pane: ChatPane
    @State private var drafts: DraftBox
    @State private var find: FindModel

    init(chat: ChatModel, files: FileStore, pane: ChatPane) {
        (self.chat, self.files, self.pane) = (chat, files, pane)
        _drafts = State(initialValue: DraftBox(chat: chat))
        _find = State(initialValue: FindModel(chat: chat))
    }

    var body: some View {
        VStack(spacing: 0) {
            StatusLine(chat: chat)
            if pane.finding {
                FindPanel(find: find, onOpen: go, onClose: { pane.finding = false }).frame(maxWidth: 740).padding(.horizontal, 14).padding(.vertical, 6)
            }
            ZStack {
                MessageList(chat: chat, files: files, pane: pane)
                if let empty = chat.emptyText {
                    Text(empty).type(.detail, Ink.secondary).multilineTextAlignment(.center).padding(.horizontal, 24)
                }
            }
            .overlay(alignment: .bottomTrailing) { if pane.awayFromEnd { EndButton { pane.list?.goToEnd() }.padding(14) } }
            ChatFooter(chat: chat, drafts: drafts, pane: pane).frame(maxWidth: 740).padding(.horizontal, 14).padding(.bottom, 14)
        }
        .frame(minWidth: 380, minHeight: 320)
        .background(Color.ink(Ink.canvas))
        .dropDestination(for: URL.self) { urls, _ in
            let dropped = urls.filter(\.isFileURL)
            drafts.add(dropped)
            return !dropped.isEmpty
        }
        .quickLookPreview($files.previewing)
        .onAppear {
            pane.composer?.focus()
            pane.onCancel = { [chat] in chat.reply(to: nil) }
        }
        .onChange(of: pane.finding) { _, finding in if !finding { pane.composer?.focus() } }
    }

    private func go(_ found: FoundMessage) {
        Task {
            if await find.open(found.id) { pane.list?.go(to: found.id, mark: true) } else if find.problem == nil { pane.finding = false }
        }
    }
}

/// 입력 칸과, 그 위에 뜨는 안내들.
struct ChatFooter: View {
    let chat: ChatModel
    let drafts: DraftBox
    let pane: ChatPane
    var framed = true
    var onSent: () -> Void = {}

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(chat.phoneCards) { PhoneCardLine(card: $0) }
            if let notice = chat.notice { Text(notice).type(.small, Ink.tertiary).padding(.horizontal, 6) }
            if let draft = chat.failedDraft { FailedDraftCard(chat: chat, issue: draft.issue) }
            if let quote = chat.replyingTo {
                HStack {
                    QuoteText(quote: quote).accessibilityLabel("답장할 글: \(quote.line)")
                    Spacer()
                    IconButton(symbol: "xmark", label: "답장 취소", size: 11) { chat.reply(to: nil) }
                }
                .padding(.leading, 6)
            }
            Composer(chat: chat, drafts: drafts, pane: pane, framed: framed, onSent: onSent)
        }
    }
}

/// 잘 연결되어 있으면 아무것도 보이지 않는다.
struct StatusLine: View {
    let chat: ChatModel

    var body: some View {
        if chat.status.tone != .connected || chat.canRetryNow {
            HStack(spacing: 8) {
                Circle().fill(Color.ink(chat.status.tone == .failed ? Ink.danger : Ink.warning)).frame(width: 6, height: 6)
                Text(chat.status.label).type(.small, Ink.secondary).lineLimit(2)
                Spacer(minLength: 0)
                if chat.canRetryNow { Button("다시 연결") { chat.connect() }.buttonStyle(QuietButton()) }
            }
            .frame(minHeight: 26).padding(.horizontal, 20)
            .accessibilityElement(children: .combine)
        }
    }
}

private struct EndButton: View {
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: "arrow.down").font(.system(size: 13, weight: .semibold)).foregroundStyle(Color.ink(Ink.primary))
                .frame(width: 32, height: 32).background(Color.ink(Ink.card), in: .circle)
                .overlay { Circle().strokeBorder(Color.ink(Ink.hairline)) }.shadow(color: .black.opacity(0.1), radius: 6, y: 2)
        }
        .buttonStyle(.plain).help("맨 아래로").accessibilityLabel("맨 아래로")
    }
}

/// 브라우저 넘겨받기와 로그인은 아직 이 맥에서 할 수 없다. 숨기지 않고 어디서 할지 알린다.
private struct PhoneCardLine: View {
    let card: PhoneCard

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: "iphone").foregroundStyle(Color.ink(Ink.secondary))
            VStack(alignment: .leading, spacing: 2) {
                Text(card.title).type(.detail.weight(.semibold))
                if !card.reason.isEmpty { Text(card.reason).type(.small, Ink.secondary) }
                TimelineView(.periodic(from: .now, by: 1)) { context in
                    let left = ApprovalExpiry(card.expiresAt, now: context.date).map { $0.remaining.map { " · \($0) 남음" } ?? " · 시간이 지났습니다" } ?? ""
                    Text("폰에서 이어 해 주세요\(left)").type(.small, Ink.secondary).monospacedDigit()
                }
            }
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(Color.ink(Ink.card), in: .rect(cornerRadius: 14))
        .overlay { RoundedRectangle(cornerRadius: 14).strokeBorder(Color.ink(Ink.hairline)) }
        .accessibilityElement(children: .combine)
    }
}

private struct FailedDraftCard: View {
    let chat: ChatModel
    let issue: DeliveryIssue

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: "exclamationmark.circle").foregroundStyle(Color.ink(issue == .unconfirmed ? Ink.warning : Ink.danger))
            Text(text).type(.detail).frame(maxWidth: .infinity, alignment: .leading)
            Button("삭제") { chat.forgetFailedDraft() }.buttonStyle(QuietButton())
            Button("재시도") { chat.retryFailedDraft() }.buttonStyle(QuietButton()).disabled(chat.sending)
        }
        .padding(12)
        .background(Color.ink(Ink.card), in: .rect(cornerRadius: 14))
        .overlay { RoundedRectangle(cornerRadius: 14).strokeBorder(Color.ink(Ink.hairline)) }
    }

    private var text: String {
        switch issue {
        case .rejected: "서버가 요청을 거절했습니다. 연결 또는 내용을 확인한 뒤 다시 보낼 수 있습니다."
        case .notSent: "채팅을 열지 못해 보내지 않았습니다. 연결을 확인한 뒤 다시 보낼 수 있습니다."
        case .unconfirmed: "전송 결과를 확인하지 못했습니다. 이미 접수됐을 수 있습니다. 다시 보내면 중복 접수될 수 있습니다."
        }
    }
}
