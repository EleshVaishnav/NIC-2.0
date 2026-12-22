import AppKit
import Carbon.HIToolbox
import SwiftUI

@MainActor
final class SpotlightHUDController {
    private var panel: NSPanel?
    private var hotKeyRef: EventHotKeyRef?
    private var eventHandlerRef: EventHandlerRef?
    private weak var client: HarnessClient?

    func install(client: HarnessClient) {
        self.client = client
        registerHotKey()
    }

    func toggle() {
        if let panel, panel.isVisible {
            panel.orderOut(nil)
            return
        }
        show()
    }

    func show() {
        guard let client else { return }
        if panel == nil {
            let hudView = SpotlightHUDView(client: client, onClose: { [weak self] in
                self?.panel?.orderOut(nil)
            })
            let hosting = NSHostingView(rootView: hudView)
            let p = NSPanel(
                contentRect: NSRect(x: 0, y: 0, width: 620, height: 190),
                styleMask: [.nonactivatingPanel, .titled, .fullSizeContentView],
                backing: .buffered,
                defer: false
            )
            p.titleVisibility = .hidden
            p.titlebarAppearsTransparent = true
            p.isFloatingPanel = true
            p.level = .floating
            p.backgroundColor = .clear
            p.isOpaque = false
            p.hasShadow = true
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            p.contentView = hosting
            panel = p
        }

        if let screen = NSScreen.main {
            let sf = screen.visibleFrame
            let size = panel!.frame.size
            let x = sf.midX - size.width / 2
            let y = sf.midY + sf.height * 0.12
            panel!.setFrameOrigin(NSPoint(x: x, y: y))
        }
        panel!.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func registerHotKey() {
        guard hotKeyRef == nil else { return }
        var eventSpec = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        let selfPtr = Unmanaged.passUnretained(self).toOpaque()
        InstallEventHandler(
            GetApplicationEventTarget(),
            { _, _, userData -> OSStatus in
                guard let userData else { return noErr }
                let ctrl = Unmanaged<SpotlightHUDController>.fromOpaque(userData).takeUnretainedValue()
                DispatchQueue.main.async {
                    ctrl.toggle()
                }
                return noErr
            },
            1,
            &eventSpec,
            selfPtr,
            &eventHandlerRef
        )

        let hotKeyID = EventHotKeyID(signature: OSType(0x50524D4E), id: 1) // 'PRMN'
        RegisterEventHotKey(
            UInt32(kVK_Space),
            UInt32(optionKey),
            hotKeyID,
            GetApplicationEventTarget(),
            0,
            &hotKeyRef
        )
    }
}

private struct SpotlightHUDView: View {
    @Bindable var client: HarnessClient
    let onClose: () -> Void

    @State private var query = ""
    @State private var includeClipboard = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Image(systemName: "sparkles")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(EleshTheme.neon)

                TextField("Ask NIC 2.0 anything… (⌥Space)", text: $query)
                    .textFieldStyle(.plain)
                    .font(.system(size: 15))
                    .foregroundStyle(EleshTheme.text)
                    .onSubmit { submit() }

                Button {
                    includeClipboard.toggle()
                } label: {
                    Label("Clipboard", systemImage: includeClipboard ? "doc.on.clipboard.fill" : "doc.on.clipboard")
                        .font(.caption2.monospaced())
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(includeClipboard ? EleshTheme.neon.opacity(0.2) : EleshTheme.bg3)
                        .foregroundStyle(includeClipboard ? EleshTheme.neon : EleshTheme.muted)
                        .clipShape(Capsule())
                }
                .buttonStyle(.plain)

                Button {
                    client.verifyMode.toggle()
                } label: {
                    Text("Verify")
                        .font(.caption2.monospaced().bold())
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(client.verifyMode ? EleshTheme.neon : EleshTheme.bg3)
                        .foregroundStyle(client.verifyMode ? EleshTheme.bg : EleshTheme.muted)
                        .clipShape(Capsule())
                }
                .buttonStyle(.plain)

                Button {
                    onClose()
                } label: {
                    Text("ESC")
                        .font(.caption2.monospaced())
                        .foregroundStyle(EleshTheme.muted)
                }
                .buttonStyle(.plain)
                .keyboardShortcut(.escape, modifiers: [])
            }

            Divider().overlay(EleshTheme.border)

            if let lastAssistant = client.messages.last(where: { $0.role == .assistant }) {
                ScrollView {
                    Text(lastAssistant.text.isEmpty && lastAssistant.isStreaming ? "Thinking…" : lastAssistant.text)
                        .font(.callout)
                        .foregroundStyle(EleshTheme.text)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .textSelection(.enabled)
                }
                .frame(maxHeight: 90)
            } else {
                Text("Press Enter to run via \(client.status.provider) · ⌥Space to toggle anywhere")
                    .font(.caption)
                    .foregroundStyle(EleshTheme.muted)
            }
        }
        .padding(16)
        .background(EleshTheme.bg2)
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(EleshTheme.border, lineWidth: 1))
        .preferredColorScheme(.dark)
    }

    private func submit() {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !client.isGenerating else { return }
        var prompt = trimmed
        if includeClipboard,
           let clip = NSPasteboard.general.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines),
           !clip.isEmpty {
            prompt += "\n\nClipboard context:\n\(String(clip.prefix(3000)))"
        }
        query = ""
        client.sendMessage(prompt)
    }
}
