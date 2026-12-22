import SwiftUI

struct SetupSheet: View {
    @Bindable var client: HarnessClient
    @Environment(\.dismiss) private var dismiss

    @State private var selectedProvider = "gemini"
    @State private var apiKey = ""

    private var selectedSpec: ProviderSpec? {
        client.status.providerSpecs.first(where: { $0.id == selectedProvider })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 10) {
                Image(systemName: "terminal.fill")
                    .font(.title2)
                    .foregroundStyle(EleshTheme.neon)
                VStack(alignment: .leading, spacing: 2) {
                    Text("NIC 2.0 // SETUP")
                        .font(.title3.monospaced().bold())
                        .foregroundStyle(EleshTheme.neon)
                    Text("Pick your AI provider and save your API key locally into .env")
                        .font(.caption.monospaced())
                        .foregroundStyle(EleshTheme.muted)
                }
            }

            Picker("Provider", selection: $selectedProvider) {
                ForEach(client.status.providerSpecs) { spec in
                    Text(spec.label).tag(spec.id)
                }
            }
            .pickerStyle(.menu)
            .tint(EleshTheme.neon)

            if let spec = selectedSpec {
                if !spec.envVar.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(spec.envVar)
                            .font(.caption.monospaced())
                            .foregroundStyle(EleshTheme.muted)
                        SecureField("Paste your \(spec.id) API key", text: $apiKey)
                            .textFieldStyle(.roundedBorder)
                        if !spec.hint.isEmpty {
                            Text(spec.hint)
                                .font(.caption2.monospaced())
                                .foregroundStyle(EleshTheme.muted)
                                .textSelection(.enabled)
                        }
                    }
                } else {
                    Label(spec.hint, systemImage: "desktopcomputer")
                        .font(.caption.monospaced())
                        .foregroundStyle(EleshTheme.neonDim)
                }
            }

            HStack {
                Button("Skip for Now") { dismiss() }
                Spacer()
                Button("Save & Launch") {
                    var keys: [String: String] = [:]
                    if let envVar = selectedSpec?.envVar, !envVar.isEmpty {
                        keys[envVar] = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
                    }
                    client.saveSettings(
                        defaultProvider: selectedProvider,
                        keys: keys,
                        stream: client.status.stream
                    )
                    dismiss()
                }
                .buttonStyle(.borderedProminent)
                .tint(EleshTheme.neonDim)
                .disabled(selectedSpec?.envVar.isEmpty == false && apiKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && selectedSpec?.configured == false)
            }
        }
        .padding(22)
        .frame(width: 480)
        .background(EleshTheme.bg2)
        .onAppear {
            if client.status.providerSpecs.contains(where: { $0.id == client.status.provider }) {
                selectedProvider = client.status.provider
            }
        }
    }
}
