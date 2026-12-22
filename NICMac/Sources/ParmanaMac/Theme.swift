import SwiftUI

enum EleshTheme {
    static let bg = Color(red: 11 / 255, green: 11 / 255, blue: 15 / 255)          // #0b0b0f
    static let bg2 = Color(red: 17 / 255, green: 17 / 255, blue: 24 / 255)         // #111118
    static let bg3 = Color(red: 25 / 255, green: 25 / 255, blue: 35 / 255)         // #191923
    static let neon = Color(red: 0 / 255, green: 255 / 255, blue: 136 / 255)       // #00ff88
    static let neonDim = Color(red: 0 / 255, green: 204 / 255, blue: 106 / 255)    // #00cc6a
    static let blue = Color(red: 88 / 255, green: 150 / 255, blue: 255 / 255)
    static let purple = Color(red: 150 / 255, green: 96 / 255, blue: 255 / 255)
    static let text = Color(red: 235 / 255, green: 235 / 255, blue: 245 / 255)
    static let muted = Color(red: 126 / 255, green: 128 / 255, blue: 155 / 255)
    static let border = Color.white.opacity(0.08)
    static let danger = Color(red: 255 / 255, green: 85 / 255, blue: 110 / 255)
}

struct InteractiveBorderCard: ViewModifier {
    var isHovered: Bool
    var accent: Color = EleshTheme.neon

    func body(content: Content) -> some View {
        content
            .background(EleshTheme.bg2)
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .overlay(
                RoundedRectangle(cornerRadius: 10)
                    .stroke(isHovered ? accent.opacity(0.55) : EleshTheme.border, lineWidth: 1)
            )
            .animation(.easeOut(duration: 0.14), value: isHovered)
    }
}

extension View {
    func eleshCard(hovered: Bool = false, accent: Color = EleshTheme.neon) -> some View {
        modifier(InteractiveBorderCard(isHovered: hovered, accent: accent))
    }
}
