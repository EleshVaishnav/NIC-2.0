import SwiftUI

struct PaletteAction: Identifiable {
    let id = UUID()
    let title: String
    let subtitle: String
    let icon: String
    let badge: String
    let run: () -> Void
}

struct CommandPaletteView: View {
    @Bindable var client: HarnessClient
    @Binding var isPresented: Bool
    @Environment(\.openSettings) private var openSettings

    @State private var query = ""
    @State private var hoveredId: UUID?

    private var actions: [PaletteAction] {
        var list: [PaletteAction] = [
            PaletteAction(title: "New Chat", subtitle: "Clear session window and start fresh", icon: "square.and.pencil", badge: "⌘N") {
                client.clearSession()
            },
            PaletteAction(title: "Toggle Harness Inspector", subtitle: "Show/hide live telemetry & skill sandbox", icon: "sidebar.right", badge: "⌘I") {
                client.showInspector.toggle()
            },
            PaletteAction(title: "Setup Provider & API Key", subtitle: "Configure .env credentials", icon: "key.fill", badge: "SETUP") {
                client.showSetupSheet = true
            },
            PaletteAction(title: "Open Settings", subtitle: "Providers, memory, and benchmark", icon: "gearshape", badge: "⌘,") {
                openSettings()
            },
            PaletteAction(title: "Run Provider Benchmark (Sim)", subtitle: "Measure simulated multi-provider latency", icon: "gauge.with.dots.needle.67percent", badge: "BENCH") {
                client.showInspector = true
                client.runBench(sim: true)
            },
            PaletteAction(title: "Run Python Sandbox Self-Test", subtitle: "Verify isolated run_python skill", icon: "terminal", badge: "SKILL") {
                client.runSkill("run_python", args: ["code": "import sys; print('Parmana Sandbox OK · Python', sys.version.split()[0])"])
            },
        ]

        for (task, prov) in client.status.routing.sorted(by: { $0.key < $1.key }) {
            list.append(PaletteAction(
                title: "Route Task: \(task)",
                subtitle: "Switch active provider → \(prov)",
                icon: "arrow.triangle.branch",
                badge: "TASK"
            ) {
                client.setTask(task)
            })
        }

        for prov in client.status.providersLoaded {
            list.append(PaletteAction(
                title: "Switch Provider: \(prov)",
                subtitle: prov == client.status.provider ? "Currently active" : "Activate \(prov) backend",
                icon: "cpu",
                badge: prov == client.status.provider ? "ACTIVE" : "LLM"
            ) {
                client.setProvider(prov)
            })
        }

        return list
    }

    private var filtered: [PaletteAction] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if q.isEmpty { return actions }
        return actions.filter {
            $0.title.lowercased().contains(q) ||
            $0.subtitle.lowercased().contains(q) ||
            $0.badge.lowercased().contains(q)
        }
    }

    var body: some View {
        ZStack {
            Color.black.opacity(0.6)
                .ignoresSafeArea()
                .onTapGesture {
                    isPresented = false
                }

            VStack(spacing: 0) {
                HStack(spacing: 10) {
                    Image(systemName: "magnifyingglass")
                        .foregroundStyle(EleshTheme.neon)
                    TextField("Type a command, provider, or task…", text: $query)
                        .textFieldStyle(.plain)
                        .font(.system(.body, design: .monospaced))
                        .foregroundStyle(EleshTheme.text)
                        .onSubmit {
                            if let first = filtered.first {
                                first.run()
                                isPresented = false
                            }
                        }
                    Text("ESC")
                        .font(.caption2.monospaced())
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(EleshTheme.bg3)
                        .foregroundStyle(EleshTheme.muted)
                        .clipShape(RoundedRectangle(cornerRadius: 4))
                }
                .padding(14)
                .background(EleshTheme.bg2)

                Divider().overlay(EleshTheme.border)

                ScrollView {
                    LazyVStack(spacing: 4) {
                        ForEach(filtered.prefix(12)) { item in
                            Button {
                                item.run()
                                isPresented = false
                            } label: {
                                HStack(spacing: 10) {
                                    Image(systemName: item.icon)
                                        .foregroundStyle(EleshTheme.neon)
                                        .frame(width: 20)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(item.title)
                                            .font(.system(.subheadline, design: .monospaced).bold())
                                            .foregroundStyle(EleshTheme.text)
                                        Text(item.subtitle)
                                            .font(.caption)
                                            .foregroundStyle(EleshTheme.muted)
                                    }
                                    Spacer()
                                    Text(item.badge)
                                        .font(.caption2.monospaced().bold())
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 2)
                                        .background(EleshTheme.neon.opacity(0.12))
                                        .foregroundStyle(EleshTheme.neon)
                                        .clipShape(RoundedRectangle(cornerRadius: 4))
                                }
                                .padding(.horizontal, 12)
                                .padding(.vertical, 8)
                                .background(hoveredId == item.id ? EleshTheme.bg3 : Color.clear)
                                .clipShape(RoundedRectangle(cornerRadius: 8))
                            }
                            .buttonStyle(.plain)
                            .onHover { inside in
                                hoveredId = inside ? item.id : nil
                            }
                        }
                    }
                    .padding(8)
                }
                .frame(maxHeight: 360)
                .background(EleshTheme.bg)
            }
            .frame(width: 560)
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(EleshTheme.neon.opacity(0.5), lineWidth: 1))
            .shadow(color: EleshTheme.neon.opacity(0.18), radius: 24, x: 0, y: 12)
        }
    }
}
