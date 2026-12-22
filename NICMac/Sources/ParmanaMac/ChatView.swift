import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct ChatView: View {
    @Bindable var client: HarnessClient
    @State private var draft = ""
    @State private var attachedFiles: [String] = []
    @State private var isDropTargeted = false

    var body: some View {
        VStack(spacing: 0) {
            topBar

            if let error = client.connectionError {
                HStack(spacing: 10) {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .foregroundStyle(EleshTheme.danger)
                    Text(error)
                        .font(.caption)
                        .foregroundStyle(EleshTheme.text)
                        .lineLimit(2)
                    Spacer()
                    Button("Locate Folder…") { client.chooseRepoFolder() }
                    Button("Retry") { client.restart() }
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
                .background(EleshTheme.danger.opacity(0.14))
            }

            ScrollViewReader { proxy in
                ScrollView {
                    if client.messages.isEmpty {
                        emptyState
                    } else {
                        LazyVStack(alignment: .leading, spacing: 20) {
                            ForEach(client.messages) { msg in
                                MessageBubble(
                                    message: msg,
                                    isLastAssistant: msg.id == client.messages.last(where: { $0.role == .assistant })?.id,
                                    activeToolName: (msg.isStreaming ? client.activeToolName : nil),
                                    onRegenerate: { client.regenerateLast() },
                                    onRunCode: { code in
                                        client.runSkill("run_python", args: ["code": code])
                                    }
                                )
                                .id(msg.id)
                            }
                        }
                        .frame(maxWidth: 740)
                        .frame(maxWidth: .infinity)
                        .padding(.horizontal, 24)
                        .padding(.vertical, 20)
                    }
                }
                .onChange(of: client.messages.last?.text) { _, _ in
                    if let lastId = client.messages.last?.id {
                        withAnimation(.easeOut(duration: 0.15)) {
                            proxy.scrollTo(lastId, anchor: .bottom)
                        }
                    }
                }
                .onChange(of: client.messages.count) { _, _ in
                    if let lastId = client.messages.last?.id {
                        proxy.scrollTo(lastId, anchor: .bottom)
                    }
                }
            }

            composerBar
        }
        .background(EleshTheme.bg)
        .overlay {
            if isDropTargeted {
                RoundedRectangle(cornerRadius: 14)
                    .stroke(EleshTheme.neon, style: StrokeStyle(lineWidth: 2, dash: [8]))
                    .background(EleshTheme.neon.opacity(0.05))
                    .overlay {
                        VStack(spacing: 8) {
                            Image(systemName: "photo.badge.plus")
                                .font(.largeTitle)
                                .foregroundStyle(EleshTheme.neon)
                            Text("Drop image or file to attach")
                                .font(.headline)
                                .foregroundStyle(EleshTheme.neon)
                        }
                    }
                    .padding(16)
            }
        }
        .onDrop(of: [.fileURL], isTargeted: $isDropTargeted) { providers in
            handleImageDrop(providers)
        }
    }

    private var topBar: some View {
        HStack {
            HStack(spacing: 6) {
                Text(client.status.provider)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(EleshTheme.text)
                if !client.status.model.isEmpty {
                    Text("· \(client.status.model)")
                        .font(.caption)
                        .foregroundStyle(EleshTheme.muted)
                }
            }

            Spacer()

            Button {
                client.verifyMode.toggle()
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: client.verifyMode ? "checkmark.shield.fill" : "checkmark.shield")
                        .font(.system(size: 11))
                    Text("Verify")
                        .font(.caption.weight(.medium))
                }
                .padding(.horizontal, 9)
                .padding(.vertical, 4)
                .foregroundStyle(client.verifyMode ? EleshTheme.bg : EleshTheme.muted)
                .background(client.verifyMode ? EleshTheme.neon : EleshTheme.bg3)
                .clipShape(Capsule())
            }
            .buttonStyle(.plain)
            .help("Parmana Verify Mode: cross-check across models & tools")

            Button {
                client.showCommandPalette = true
            } label: {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 13))
                    .foregroundStyle(EleshTheme.muted)
                    .padding(6)
            }
            .buttonStyle(.plain)
            .help("Command Palette (⌘K)")

            Button {
                client.showInspector.toggle()
            } label: {
                Image(systemName: "sidebar.right")
                    .font(.system(size: 13))
                    .foregroundStyle(client.showInspector ? EleshTheme.neon : EleshTheme.muted)
                    .padding(6)
            }
            .buttonStyle(.plain)
            .help("Toggle Tools & Inspector (⌘I)")
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 10)
    }

    private var emptyState: some View {
        VStack(spacing: 18) {
            Spacer(minLength: 90)

            VStack(spacing: 6) {
                Text("NIC 2.0")
                    .font(.system(size: 32, weight: .bold, design: .rounded))
                    .foregroundStyle(EleshTheme.text)
                Text("Har Bar Naya · Win & Mac")
                    .font(.subheadline)
                    .foregroundStyle(EleshTheme.muted)
            }

            HStack(spacing: 8) {
                QuickChip("Check unread emails") { client.sendMessage("Check my unread emails and summarize the important ones") }
                QuickChip("Send WhatsApp") { client.sendMessage("Open WhatsApp message to ") }
                QuickChip("Check contacts") { client.sendMessage("Search my contacts for ") }
            }
            .padding(.top, 6)

            Spacer()
        }
        .frame(maxWidth: .infinity)
        .padding(32)
    }

    private var composerBar: some View {
        VStack(alignment: .leading, spacing: 8) {
            if !attachedFiles.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(attachedFiles, id: \.self) { file in
                            let ext = (file as NSString).pathExtension.lowercased()
                            let isImg = ["png", "jpg", "jpeg", "webp", "gif", "heic"].contains(ext)
                            HStack(spacing: 6) {
                                Image(systemName: isImg ? "photo.fill" : (ext == "pdf" ? "doc.richtext.fill" : "doc.text.fill"))
                                    .font(.caption)
                                    .foregroundStyle(EleshTheme.neon)
                                Text((file as NSString).lastPathComponent)
                                    .font(.caption)
                                    .foregroundStyle(EleshTheme.text)
                                    .lineLimit(1)
                                Button {
                                    attachedFiles.removeAll { $0 == file }
                                } label: {
                                    Image(systemName: "xmark.circle.fill")
                                        .foregroundStyle(EleshTheme.muted)
                                }
                                .buttonStyle(.plain)
                            }
                            .padding(.horizontal, 10)
                            .padding(.vertical, 4)
                            .background(EleshTheme.bg3)
                            .clipShape(Capsule())
                        }
                    }
                }
            }

            HStack(alignment: .bottom, spacing: 10) {
                Button {
                    pickAttachment()
                } label: {
                    Image(systemName: "plus.circle")
                        .font(.system(size: 20))
                        .foregroundStyle(EleshTheme.muted)
                }
                .buttonStyle(.plain)
                .padding(.bottom, 5)
                .help("Attach PDFs, screenshots, or files")

                TextField("Message NIC 2.0…", text: $draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(.body)
                    .foregroundStyle(EleshTheme.text)
                    .lineLimit(1...6)
                    .padding(.vertical, 6)
                    .onSubmit {
                        submit()
                    }

                if client.isGenerating {
                    Button {
                        client.cancelGeneration()
                    } label: {
                        Image(systemName: "stop.circle.fill")
                            .font(.system(size: 26))
                            .foregroundStyle(EleshTheme.danger)
                    }
                    .buttonStyle(.plain)
                    .help("Stop generating")
                } else {
                    Button {
                        submit()
                    } label: {
                        Image(systemName: "arrow.up.circle.fill")
                            .font(.system(size: 26))
                            .foregroundStyle(canSend ? EleshTheme.neon : EleshTheme.muted.opacity(0.5))
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSend || client.isConnecting)
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 8)
            .background(EleshTheme.bg2)
            .clipShape(RoundedRectangle(cornerRadius: 16))
            .overlay(RoundedRectangle(cornerRadius: 16).stroke(EleshTheme.border))
        }
        .frame(maxWidth: 740)
        .frame(maxWidth: .infinity)
        .padding(.horizontal, 24)
        .padding(.top, 6)
        .padding(.bottom, 16)
    }

    private var canSend: Bool {
        !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !attachedFiles.isEmpty
    }

    private func submit() {
        var text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        let files = attachedFiles
        guard (!text.isEmpty || !files.isEmpty), !client.isGenerating else { return }

        var singleImage: String? = nil
        if files.count == 1,
           ["png", "jpg", "jpeg", "webp", "gif", "heic"].contains((files[0] as NSString).pathExtension.lowercased()),
           !text.isEmpty {
            // Keep path available for attaching if user asks to email it, plus vision analysis
            text += "\n\nAttached image path: \(files[0])"
            singleImage = nil
        } else if !files.isEmpty {
            let pathsBlock = files.map { "- \($0)" }.joined(separator: "\n")
            let promptPrefix = text.isEmpty ? "Inspect these attached files/screenshots:" : text
            text = "\(promptPrefix)\n\nAttached files (use read_file to inspect PDFs/images, and pass comma-separated paths in mail_send attachments):\n\(pathsBlock)"
        }

        draft = ""
        attachedFiles.removeAll()
        client.sendMessage(text, imagePath: singleImage)
    }

    private func pickAttachment() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.pdf, .png, .jpeg, .webP, .gif, .plainText, .sourceCode, .json, .yaml]
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = true
        if panel.runModal() == .OK {
            for url in panel.urls where !attachedFiles.contains(url.path) {
                attachedFiles.append(url.path)
            }
        }
    }

    private func handleImageDrop(_ providers: [NSItemProvider]) -> Bool {
        let fileProviders = providers.filter { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }
        guard !fileProviders.isEmpty else { return false }
        for provider in fileProviders {
            provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                guard let data = item as? Data,
                      let url = URL(dataRepresentation: data, relativeTo: nil) else { return }
                Task { @MainActor in
                    if !self.attachedFiles.contains(url.path) {
                        self.attachedFiles.append(url.path)
                    }
                }
            }
        }
        return true
    }
}

private struct QuickChip: View {
    let title: String
    let action: () -> Void
    @State private var hovered = false

    init(_ title: String, action: @escaping () -> Void) {
        self.title = title
        self.action = action
    }

    var body: some View {
        Button {
            action()
        } label: {
            Text(title)
                .font(.caption)
                .foregroundStyle(hovered ? EleshTheme.neon : EleshTheme.text.opacity(0.85))
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .background(EleshTheme.bg2)
                .clipShape(Capsule())
                .overlay(Capsule().stroke(hovered ? EleshTheme.neon.opacity(0.5) : EleshTheme.border))
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
    }
}

struct MessageBubble: View {
    let message: ChatMessage
    let isLastAssistant: Bool
    var activeToolName: String? = nil
    let onRegenerate: () -> Void
    let onRunCode: (String) -> Void

    @State private var hovered = false
    @State private var copied = false
    @State private var showProofs = false

    var body: some View {
        HStack {
            if message.role == .user { Spacer(minLength: 100) }

            VStack(alignment: .leading, spacing: 6) {
                if let img = message.imagePath {
                    Label((img as NSString).lastPathComponent, systemImage: "photo")
                        .font(.caption)
                        .foregroundStyle(EleshTheme.muted)
                }

                if message.text.isEmpty && message.isStreaming {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small).tint(EleshTheme.neon)
                        Text(activeToolName.map { "Running \($0)…" } ?? "Thinking…")
                            .font(.caption)
                            .foregroundStyle(activeToolName != nil ? EleshTheme.neonDim : EleshTheme.muted)
                    }
                } else {
                    RichMessageContent(text: message.text, onRunCode: onRunCode)
                    if message.isStreaming, let tool = activeToolName {
                        HStack(spacing: 6) {
                            ProgressView().controlSize(.mini).tint(EleshTheme.neon)
                            Text("Running \(tool)…")
                                .font(.caption2.monospaced())
                                .foregroundStyle(EleshTheme.neonDim)
                        }
                    }
                }

                if !message.toolCalls.isEmpty {
                    HStack(spacing: 6) {
                        ForEach(message.toolCalls, id: \.self) { tool in
                            Text("⚙ \(tool)")
                                .font(.caption2.monospaced())
                                .foregroundStyle(EleshTheme.neonDim)
                        }
                    }
                    .padding(.top, 2)
                }

                if !message.proofs.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        Button {
                            showProofs.toggle()
                        } label: {
                            HStack(spacing: 5) {
                                Image(systemName: message.verified ? "checkmark.seal.fill" : "exclamationmark.circle")
                                    .font(.caption2)
                                let okCount = message.proofs.filter(\.verified).count
                                let scoreTxt = message.agreementScore.map { " · \(Int($0 * 100))% consensus" } ?? ""
                                Text("Parmana \(okCount)/\(message.proofs.count) proofs\(scoreTxt)")
                                    .font(.caption2.monospaced())
                                Image(systemName: showProofs ? "chevron.up" : "chevron.down")
                                    .font(.system(size: 9))
                            }
                            .foregroundStyle(message.verified ? EleshTheme.neon : EleshTheme.muted)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(EleshTheme.bg2)
                            .clipShape(Capsule())
                            .overlay(Capsule().stroke(EleshTheme.border))
                        }
                        .buttonStyle(.plain)

                        if showProofs {
                            VStack(alignment: .leading, spacing: 3) {
                                ForEach(message.proofs) { pr in
                                    HStack(spacing: 6) {
                                        Text(pr.verified ? "✓" : "✗")
                                            .foregroundStyle(pr.verified ? EleshTheme.neon : EleshTheme.danger)
                                        Text("\(pr.kind): \(pr.label)")
                                            .foregroundStyle(EleshTheme.text)
                                        Spacer()
                                        Text("\(Int(pr.latencyMs))ms")
                                            .foregroundStyle(EleshTheme.muted)
                                    }
                                    .font(.caption2.monospaced())
                                }
                            }
                            .padding(8)
                            .background(EleshTheme.bg2)
                            .clipShape(RoundedRectangle(cornerRadius: 8))
                            .overlay(RoundedRectangle(cornerRadius: 8).stroke(EleshTheme.border))
                        }
                    }
                    .padding(.top, 2)
                }

                if message.role == .assistant && !message.isStreaming {
                    HStack(spacing: 10) {
                        if let prov = message.provider {
                            Text("\(prov) · \(message.model ?? "")")
                                .foregroundStyle(EleshTheme.muted)
                        }
                        if let ms = message.latencyMs {
                            Text("· \(Int(ms))ms")
                                .foregroundStyle(EleshTheme.muted)
                        }
                        Spacer()

                        if hovered || copied {
                            Button {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(message.text, forType: .string)
                                copied = true
                                Task { @MainActor in
                                    try? await Task.sleep(for: .seconds(1.5))
                                    copied = false
                                }
                            } label: {
                                Label(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc")
                                    .font(.caption2)
                                    .foregroundStyle(copied ? EleshTheme.neon : EleshTheme.muted)
                            }
                            .buttonStyle(.plain)

                            if isLastAssistant {
                                Button {
                                    onRegenerate()
                                } label: {
                                    Label("Retry", systemImage: "arrow.clockwise")
                                        .font(.caption2)
                                        .foregroundStyle(EleshTheme.muted)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                    .font(.caption2)
                    .padding(.top, 2)
                }
            }
            .padding(.horizontal, message.role == .assistant ? 10 : 14)
            .padding(.vertical, message.role == .assistant ? 6 : 10)
            .background(message.role == .user ? EleshTheme.bg3 : (message.role == .error ? EleshTheme.danger.opacity(0.12) : Color.clear))
            .clipShape(RoundedRectangle(cornerRadius: message.role == .assistant ? 0 : 14))
            .onHover { hovered = $0 }

            if message.role != .user { Spacer(minLength: 40) }
        }
    }
}

private struct RichMessageContent: View {
    let text: String
    let onRunCode: (String) -> Void

    private enum Segment: Identifiable {
        case prose(UUID, String)
        case code(UUID, String, String)

        var id: UUID {
            switch self {
            case .prose(let id, _), .code(let id, _, _): return id
            }
        }
    }

    private var segments: [Segment] {
        var result: [Segment] = []
        let lines = text.components(separatedBy: "\n")
        var inCode = false
        var lang = ""
        var buf: [String] = []

        func flushProse() {
            let s = buf.joined(separator: "\n").trimmingCharacters(in: .newlines)
            if !s.isEmpty { result.append(.prose(UUID(), s)) }
            buf.removeAll()
        }

        for line in lines {
            if line.hasPrefix("```") {
                if !inCode {
                    flushProse()
                    inCode = true
                    lang = String(line.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                } else {
                    result.append(.code(UUID(), lang, buf.joined(separator: "\n")))
                    buf.removeAll()
                    inCode = false
                    lang = ""
                }
            } else {
                buf.append(line)
            }
        }
        if !buf.isEmpty {
            if inCode {
                result.append(.code(UUID(), lang, buf.joined(separator: "\n")))
            } else {
                flushProse()
            }
        }
        return result
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(segments) { seg in
                switch seg {
                case .prose(_, let content):
                    markdownText(content)
                        .textSelection(.enabled)
                        .foregroundStyle(EleshTheme.text)
                        .font(.body)
                        .fixedSize(horizontal: false, vertical: true)
                case .code(_, let lang, let code):
                    CodeBlockCard(lang: lang, code: code, onRunCode: onRunCode)
                }
            }
        }
    }

    private func markdownText(_ content: String) -> Text {
        if let attr = try? AttributedString(
            markdown: content,
            options: AttributedString.MarkdownParsingOptions(
                interpretedSyntax: .inlineOnlyPreservingWhitespace
            )
        ) {
            return Text(attr)
        }
        return Text(content)
    }
}

private struct CodeBlockCard: View {
    let lang: String
    let code: String
    let onRunCode: (String) -> Void
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(lang.isEmpty ? "code" : lang)
                    .font(.caption2.monospaced())
                    .foregroundStyle(EleshTheme.muted)
                Spacer()
                if lang.lowercased().contains("py") || lang.isEmpty {
                    Button {
                        onRunCode(code)
                    } label: {
                        Label("Run", systemImage: "play.fill")
                            .font(.caption2)
                            .foregroundStyle(EleshTheme.neon)
                    }
                    .buttonStyle(.plain)
                }
                Button {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(code, forType: .string)
                    copied = true
                    Task { @MainActor in
                        try? await Task.sleep(for: .seconds(1.5))
                        copied = false
                    }
                } label: {
                    Label(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc")
                        .font(.caption2)
                        .foregroundStyle(copied ? EleshTheme.neon : EleshTheme.muted)
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(EleshTheme.bg3)

            ScrollView(.horizontal, showsIndicators: false) {
                Text(code)
                    .font(.caption.monospaced())
                    .foregroundStyle(EleshTheme.text)
                    .textSelection(.enabled)
                    .padding(10)
            }
            .background(EleshTheme.bg2)
        }
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(EleshTheme.border))
    }
}
