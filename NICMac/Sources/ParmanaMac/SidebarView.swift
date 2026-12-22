import SwiftUI

struct SidebarView: View {
    @Bindable var client: HarnessClient
    @Environment(\.openSettings) private var openSettings

    private let taskItems: [(id: String, label: String, icon: String)] = [
        ("code", "Code", "chevron.left.forwardslash.chevron.right"),
        ("reasoning", "Reasoning", "brain"),
        ("fast", "Fast", "bolt"),
        ("local", "Local", "desktopcomputer"),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Minimal Brand + New Chat
            HStack(spacing: 8) {
                Circle()
                    .fill(statusColor)
                    .frame(width: 8, height: 8)
                Text("NIC 2.0")
                    .font(.system(size: 14, weight: .bold, design: .monospaced))
                    .foregroundStyle(EleshTheme.text)
                Spacer()
                Button {
                    client.newThread()
                } label: {
                    Image(systemName: "square.and.pencil")
                        .font(.system(size: 13))
                        .foregroundStyle(EleshTheme.muted)
                        .padding(6)
                        .background(EleshTheme.bg3)
                        .clipShape(RoundedRectangle(cornerRadius: 7))
                }
                .buttonStyle(.plain)
                .help("New Chat (⌘N)")
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 14)

            Divider().overlay(EleshTheme.border)

            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    // Clean Provider Selector
                    VStack(alignment: .leading, spacing: 8) {
                        Text("Provider")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(EleshTheme.muted)

                        if client.status.providersLoaded.isEmpty {
                            Text("Connecting…")
                                .font(.caption)
                                .foregroundStyle(EleshTheme.muted)
                        } else {
                            Picker("Provider", selection: Binding(
                                get: { client.status.provider },
                                set: { client.setProvider($0) }
                            )) {
                                ForEach(client.status.providersLoaded, id: \.self) { prov in
                                    Text(prov).tag(prov)
                                }
                            }
                            .labelsHidden()
                            .pickerStyle(.menu)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        }

                        if !client.status.model.isEmpty {
                            Text(client.status.model)
                                .font(.caption2.monospaced())
                                .foregroundStyle(EleshTheme.muted)
                                .lineLimit(1)
                        }
                    }

                    // Clean Task Routing List
                    if !client.status.routing.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("Mode")
                                .font(.caption.weight(.medium))
                                .foregroundStyle(EleshTheme.muted)
                                .padding(.bottom, 2)

                            ForEach(taskItems.filter { client.status.routing[$0.id] != nil }, id: \.id) { item in
                                let target = client.status.routing[item.id] ?? ""
                                let isActive = target == client.status.provider
                                SidebarRow(
                                    title: item.label,
                                    trailing: target,
                                    icon: item.icon,
                                    isActive: isActive
                                ) {
                                    client.setTask(item.id)
                                }
                            }
                        }
                    }

                    // Clean Saved Threads
                    if !client.threads.isEmpty {
                        VStack(alignment: .leading, spacing: 3) {
                            Text("Chats")
                                .font(.caption.weight(.medium))
                                .foregroundStyle(EleshTheme.muted)
                                .padding(.bottom, 2)

                            ForEach(client.threads) { thread in
                                ThreadSidebarRow(
                                    thread: thread,
                                    isActive: thread.id == client.activeThreadId,
                                    onSelect: { client.loadThread(thread.id) },
                                    onDelete: { client.deleteThread(thread.id) }
                                )
                            }
                        }
                    }

                    // Clean Session / Memory Info
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Memory")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(EleshTheme.muted)
                        Text("\(client.status.sessionTurns) turns · \(client.status.vectorChunks) saved")
                            .font(.caption)
                            .foregroundStyle(EleshTheme.text.opacity(0.8))
                    }
                }
                .padding(14)
            }

            Divider().overlay(EleshTheme.border)

            // Clean Footer Actions
            VStack(spacing: 2) {
                SidebarRow(title: "Tools & Sandbox", trailing: "⌘I", icon: "wrench.and.screwdriver", isActive: client.showInspector) {
                    client.showInspector.toggle()
                }
                SidebarRow(title: "Commands", trailing: "⌘K", icon: "command", isActive: false) {
                    client.showCommandPalette = true
                }
                SidebarRow(title: "API Keys & Setup", trailing: "", icon: "key", isActive: false) {
                    client.showSetupSheet = true
                }
                SidebarRow(
                    title: "Settings",
                    trailing: client.status.telegramRunning ? "TG ON" : "⌘,",
                    icon: "gearshape",
                    isActive: false
                ) {
                    openSettings()
                }
            }
            .padding(8)
        }
        .background(EleshTheme.bg2)
        .overlay(alignment: .trailing) {
            Rectangle().fill(EleshTheme.border).frame(width: 1)
        }
    }

    private var statusColor: Color {
        if client.connectionError != nil { return EleshTheme.danger }
        if client.isConnecting || client.isBootstrapping { return .orange }
        return EleshTheme.neon
    }
}

private struct ThreadSidebarRow: View {
    let thread: ChatThread
    let isActive: Bool
    let onSelect: () -> Void
    let onDelete: () -> Void
    @State private var hovered = false

    var body: some View {
        HStack(spacing: 6) {
            Button(action: onSelect) {
                Text(thread.title)
                    .font(.caption)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .foregroundStyle(isActive ? EleshTheme.text : EleshTheme.text.opacity(0.8))
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .buttonStyle(.plain)

            if hovered {
                Button(action: onDelete) {
                    Image(systemName: "xmark")
                        .font(.system(size: 9, weight: .semibold))
                        .foregroundStyle(EleshTheme.muted)
                }
                .buttonStyle(.plain)
                .help("Delete thread")
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .background(isActive ? EleshTheme.bg3 : (hovered ? EleshTheme.bg3.opacity(0.55) : Color.clear))
        .clipShape(RoundedRectangle(cornerRadius: 6))
        .onHover { hovered = $0 }
    }
}

private struct SidebarRow: View {
    let title: String
    let trailing: String
    let icon: String
    let isActive: Bool
    let action: () -> Void
    @State private var hovered = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: icon)
                    .font(.system(size: 12))
                    .foregroundStyle(isActive ? EleshTheme.neon : EleshTheme.muted)
                    .frame(width: 16)
                Text(title)
                    .font(.subheadline)
                    .foregroundStyle(isActive ? EleshTheme.text : EleshTheme.text.opacity(0.85))
                Spacer()
                if !trailing.isEmpty {
                    Text(trailing)
                        .font(.caption2.monospaced())
                        .foregroundStyle(isActive ? EleshTheme.neon : EleshTheme.muted)
                }
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 6)
            .background(isActive ? EleshTheme.bg3 : (hovered ? EleshTheme.bg3.opacity(0.6) : Color.clear))
            .clipShape(RoundedRectangle(cornerRadius: 7))
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
    }
}
