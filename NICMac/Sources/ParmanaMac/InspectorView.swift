import SwiftUI

struct InspectorView: View {
    @Bindable var client: HarnessClient
    @State private var pythonSnippet = "print(sum(i*i for i in range(1, 11)))"
    @State private var mathExpr = "x**2 - 5*x + 6"
    @State private var skillSourceInput = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Text("// HARNESS INSPECTOR")
                        .font(.caption.monospaced().bold())
                        .foregroundStyle(EleshTheme.neon)
                    Spacer()
                    Button {
                        client.showInspector = false
                    } label: {
                        Image(systemName: "xmark")
                            .font(.caption)
                            .foregroundStyle(EleshTheme.muted)
                    }
                    .buttonStyle(.plain)
                }

                // Telemetry Grid
                LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                    telemetryTile(
                        label: "LATENCY",
                        value: client.lastLatencyMs.map { "\(Int($0))ms" } ?? "—",
                        accent: EleshTheme.neon
                    )
                    telemetryTile(
                        label: "TOKENS",
                        value: "\(client.lastTotalTokens)",
                        accent: EleshTheme.blue
                    )
                    telemetryTile(
                        label: "SESSION",
                        value: "\(client.status.sessionTurns) turns",
                        accent: EleshTheme.text
                    )
                    telemetryTile(
                        label: "CHROMA",
                        value: "\(client.status.vectorChunks) vec",
                        accent: EleshTheme.purple
                    )
                }

                // Quick Skill Playground
                VStack(alignment: .leading, spacing: 8) {
                    Text("SKILL SANDBOX")
                        .font(.caption2.monospaced().bold())
                        .foregroundStyle(EleshTheme.muted)

                    VStack(alignment: .leading, spacing: 6) {
                        Text("SymPy Solve")
                            .font(.caption.monospaced())
                            .foregroundStyle(EleshTheme.text)
                        HStack(spacing: 6) {
                            TextField("x**2 - 5*x + 6", text: $mathExpr)
                                .textFieldStyle(.plain)
                                .font(.caption.monospaced())
                                .padding(6)
                                .background(EleshTheme.bg)
                                .clipShape(RoundedRectangle(cornerRadius: 6))
                                .overlay(RoundedRectangle(cornerRadius: 6).stroke(EleshTheme.border))

                            Button("Solve") {
                                client.runSkill("calculator", args: ["expression": mathExpr, "mode": "solve"])
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(EleshTheme.neonDim)
                            .controlSize(.small)
                        }
                    }
                    .padding(10)
                    .eleshCard()

                    VStack(alignment: .leading, spacing: 6) {
                        Text("Python Sandbox (No Secrets)")
                            .font(.caption.monospaced())
                            .foregroundStyle(EleshTheme.text)
                        TextField("Python snippet", text: $pythonSnippet)
                            .textFieldStyle(.plain)
                            .font(.caption.monospaced())
                            .padding(6)
                            .background(EleshTheme.bg)
                            .clipShape(RoundedRectangle(cornerRadius: 6))
                            .overlay(RoundedRectangle(cornerRadius: 6).stroke(EleshTheme.border))

                        HStack {
                            Spacer()
                            Button {
                                client.runSkill("run_python", args: ["code": pythonSnippet])
                            } label: {
                                Label("Run", systemImage: "play.fill")
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(EleshTheme.neonDim)
                            .controlSize(.small)
                            .disabled(client.isRunningSkill)
                        }
                    }
                    .padding(10)
                    .eleshCard()

                    if let res = client.lastSkillResult {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text(res.skill)
                                    .font(.caption2.monospaced().bold())
                                    .foregroundStyle(res.success ? EleshTheme.neon : EleshTheme.danger)
                                Spacer()
                                Text("\(Int(res.latencyMs))ms")
                                    .font(.caption2.monospaced())
                                    .foregroundStyle(EleshTheme.muted)
                            }
                            Text(res.output)
                                .font(.caption.monospaced())
                                .foregroundStyle(EleshTheme.text)
                                .textSelection(.enabled)
                        }
                        .padding(10)
                        .background(EleshTheme.bg)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .overlay(RoundedRectangle(cornerRadius: 8).stroke(res.success ? EleshTheme.neon.opacity(0.45) : EleshTheme.danger.opacity(0.5)))
                    }
                }

                // Quick Benchmark
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("GATEWAY BENCH")
                            .font(.caption2.monospaced().bold())
                            .foregroundStyle(EleshTheme.muted)
                        Spacer()
                        Button(client.isBenchmarking ? "Running…" : "Sim") {
                            client.runBench(sim: true)
                        }
                        .controlSize(.small)
                        .disabled(client.isBenchmarking)
                    }

                    ForEach(client.benchRows) { row in
                        HStack {
                            Text(row.provider)
                                .font(.caption.monospaced().bold())
                                .foregroundStyle(EleshTheme.neon)
                            Spacer()
                            Text("\(Int(row.latencyMs))ms")
                                .font(.caption2.monospaced())
                                .foregroundStyle(EleshTheme.text)
                            Text(row.status)
                                .font(.caption2.monospaced())
                                .foregroundStyle(row.status == "OK" ? EleshTheme.neonDim : EleshTheme.danger)
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 5)
                        .background(EleshTheme.bg2)
                        .clipShape(RoundedRectangle(cornerRadius: 6))
                    }
                }

                // Install SKILL.md + Export Trace
                VStack(alignment: .leading, spacing: 8) {
                    Text("SKILLS & TRACE EXPORT")
                        .font(.caption2.monospaced().bold())
                        .foregroundStyle(EleshTheme.muted)

                    HStack(spacing: 6) {
                        TextField("SKILL.md path or URL", text: $skillSourceInput)
                            .textFieldStyle(.plain)
                            .font(.caption.monospaced())
                            .padding(6)
                            .background(EleshTheme.bg)
                            .clipShape(RoundedRectangle(cornerRadius: 6))
                            .overlay(RoundedRectangle(cornerRadius: 6).stroke(EleshTheme.border))

                        Button("Install") {
                            client.installSkill(source: skillSourceInput)
                            skillSourceInput = ""
                        }
                        .controlSize(.small)
                    }

                    Button {
                        client.exportTrace()
                    } label: {
                        Label("Export Proof Trace (.md)", systemImage: "square.and.arrow.up")
                            .frame(maxWidth: .infinity)
                    }
                    .controlSize(.small)
                    .disabled(client.activeThreadId == nil)

                    if let tracePath = client.exportedTracePath {
                        Text("Saved → \((tracePath as NSString).lastPathComponent)")
                            .font(.caption2.monospaced())
                            .foregroundStyle(EleshTheme.neon)
                            .textSelection(.enabled)
                    }
                }
            }
            .padding(14)
        }
        .frame(width: 270)
        .background(EleshTheme.bg2)
        .overlay(alignment: .leading) {
            Rectangle().fill(EleshTheme.border).frame(width: 1)
        }
    }

    private func telemetryTile(label: String, value: String, accent: Color) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(label)
                .font(.system(size: 9, weight: .bold, design: .monospaced))
                .foregroundStyle(EleshTheme.muted)
            Text(value)
                .font(.system(size: 13, weight: .bold, design: .monospaced))
                .foregroundStyle(accent)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(8)
        .background(EleshTheme.bg)
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(EleshTheme.border))
    }
}
