import AppKit
import SwiftUI

@main
struct ParmanaApp: App {
    @State private var client = HarnessClient()
    @State private var hudController = SpotlightHUDController()

    var body: some Scene {
        WindowGroup("NIC 2.0") {
            ZStack {
                NavigationSplitView {
                    SidebarView(client: client)
                        .navigationSplitViewColumnWidth(min: 200, ideal: 225, max: 260)
                } detail: {
                    HStack(spacing: 0) {
                        ChatView(client: client)
                        if client.showInspector {
                            InspectorView(client: client)
                                .transition(.move(edge: .trailing))
                        }
                    }
                    .animation(.easeOut(duration: 0.18), value: client.showInspector)
                }
                .preferredColorScheme(.dark)
                .tint(EleshTheme.neon)

                if client.showCommandPalette {
                    CommandPaletteView(client: client, isPresented: $client.showCommandPalette)
                }
            }
            .frame(minWidth: 1020, minHeight: 640)
            .sheet(isPresented: $client.showSetupSheet) {
                SetupSheet(client: client)
                    .preferredColorScheme(.dark)
            }
            .onAppear {
                NSApp.setActivationPolicy(.regular)
                NSApp.activate(ignoringOtherApps: true)
                client.start()
                hudController.install(client: client)
            }
        }
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("New Chat") {
                    client.newThread()
                }
                .keyboardShortcut("n", modifiers: .command)

                Button("Command Palette") {
                    client.showCommandPalette.toggle()
                }
                .keyboardShortcut("k", modifiers: .command)

                Button("Toggle Harness Inspector") {
                    client.showInspector.toggle()
                }
                .keyboardShortcut("i", modifiers: .command)

                Button("Toggle Spotlight HUD (⌥Space)") {
                    hudController.toggle()
                }
            }
        }

        Settings {
            SettingsView(client: client)
                .preferredColorScheme(.dark)
        }

        MenuBarExtra("Parmana", systemImage: "sparkles") {
            Button("Spotlight HUD (⌥Space)") {
                hudController.toggle()
            }
            Button("Open Main Window") {
                NSApp.activate(ignoringOtherApps: true)
            }
            Button(client.verifyMode ? "Verify Mode: ON" : "Verify Mode: OFF") {
                client.verifyMode.toggle()
            }
            Divider()
            Button("Quit Parmana") {
                NSApp.terminate(nil)
            }
        }
    }
}
