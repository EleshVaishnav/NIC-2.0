import Foundation

enum MessageRole: String, Sendable {
    case user
    case assistant
    case error
}

struct ProofReceiptItem: Identifiable, Sendable, Hashable {
    let id = UUID()
    let kind: String
    let label: String
    let verified: Bool
    let latencyMs: Double
    let detail: String
}

struct RoutineItem: Identifiable, Sendable, Hashable {
    var id: String { name }
    let name: String
    let description: String
    let schedule: String
    let watch: String
    let deliver: [String]
    var enabled: Bool
    let lastStatus: String
    let lastPreview: String
}

struct ChatMessage: Identifiable, Sendable {
    let id: UUID
    let role: MessageRole
    var text: String
    var provider: String?
    var model: String?
    var toolCalls: [String]
    var proofs: [ProofReceiptItem]
    var verified: Bool
    var agreementScore: Double?
    var latencyMs: Double?
    var inputTokens: Int?
    var outputTokens: Int?
    var imagePath: String?
    var isStreaming: Bool

    init(
        id: UUID = UUID(),
        role: MessageRole,
        text: String,
        provider: String? = nil,
        model: String? = nil,
        toolCalls: [String] = [],
        proofs: [ProofReceiptItem] = [],
        verified: Bool = false,
        agreementScore: Double? = nil,
        latencyMs: Double? = nil,
        inputTokens: Int? = nil,
        outputTokens: Int? = nil,
        imagePath: String? = nil,
        isStreaming: Bool = false
    ) {
        self.id = id
        self.role = role
        self.text = text
        self.provider = provider
        self.model = model
        self.toolCalls = toolCalls
        self.proofs = proofs
        self.verified = verified
        self.agreementScore = agreementScore
        self.latencyMs = latencyMs
        self.inputTokens = inputTokens
        self.outputTokens = outputTokens
        self.imagePath = imagePath
        self.isStreaming = isStreaming
    }
}

struct ProviderSpec: Identifiable, Sendable, Hashable {
    let id: String
    let label: String
    let envVar: String
    let hint: String
    var configured: Bool
}

struct BenchRow: Identifiable, Sendable {
    let id = UUID()
    let provider: String
    let model: String
    let latencyMs: Double
    let tokens: String
    let status: String
}

struct ChatThread: Identifiable, Sendable, Hashable {
    let id: String
    let title: String
    let updatedAt: Double
    let provider: String
    let messageCount: Int
}

struct SkillExecutionResult: Sendable {
    let skill: String
    let success: Bool
    let output: String
    let latencyMs: Double
}

struct HarnessStatus: Sendable {
    var provider: String = "gemini"
    var model: String = ""
    var providersLoaded: [String] = []
    var routing: [String: String] = [:]
    var skills: [String] = []
    var sessionTurns: Int = 0
    var vectorChunks: Int = 0
    var stream: Bool = true
    var envConfigured: Bool = true
    var providerSpecs: [ProviderSpec] = []
    var activeThreadId: String? = nil
    var telegramConfigured: Bool = false
    var telegramRunning: Bool = false
    var telegramAllowedIds: String = ""
    var routines: [RoutineItem] = []
    var userMemory: String = ""
    var soulMd: String = ""
    var userMd: String = ""
    var heartbeatMd: String = ""
    var gmailEmail: String = ""
    var gmailConfigured: Bool = false
    var defaultCountryCode: String = "91"
    var waRunning: Bool = false
    var waState: String = "offline"
    var waHasQr: Bool = false
    var waAllowedJids: String = ""
    var waAllowExternal: Bool = false
}
