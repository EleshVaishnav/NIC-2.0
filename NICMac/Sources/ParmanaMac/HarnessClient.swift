import AppKit
import Foundation
import Observation

private final class StdoutLineFramer: @unchecked Sendable {
    private let lock = NSLock()
    private var buffer = Data()

    func push(_ data: Data, dispatch: @escaping @Sendable ([Data]) -> Void) {
        lock.lock()
        buffer.append(data)
        var lines: [Data] = []
        while let newline = buffer.firstIndex(of: 0x0A) {
            let line = Data(buffer[buffer.startIndex..<newline])
            let next = buffer.index(after: newline)
            buffer = next < buffer.endIndex ? Data(buffer[next...]) : Data()
            if !line.isEmpty {
                lines.append(line)
            }
        }
        if !lines.isEmpty {
            DispatchQueue.main.async {
                dispatch(lines)
            }
        }
        lock.unlock()
    }

    func reset() {
        lock.lock()
        buffer.removeAll(keepingCapacity: false)
        lock.unlock()
    }
}

@MainActor
@Observable
final class HarnessClient {
    var status = HarnessStatus()
    var messages: [ChatMessage] = []
    var threads: [ChatThread] = []
    var activeThreadId: String?
    var activeToolName: String?
    var verifyMode: Bool = false
    var routines: [RoutineItem] = []
    var exportedTracePath: String?
    var benchRows: [BenchRow] = []

    var isConnecting = false
    var isBootstrapping = false
    var isGenerating = false
    var isBenchmarking = false
    var isRunningSkill = false
    var showSetupSheet = false
    var showCommandPalette = false
    var showInspector = false
    var connectionError: String?
    var repoPath: String

    var lastLatencyMs: Double?
    var lastTotalTokens: Int = 0
    var lastSkillResult: SkillExecutionResult?

    private var process: Process?
    private var stdinHandle: FileHandle?
    private var stdoutPipe: Pipe?
    private var stderrPipe: Pipe?
    private let stdoutFramer = StdoutLineFramer()
    private var nextRequestId = 1
    private var activeChatMessageId: UUID?
    private var activeChatRequestId: Int?

    init() {
        self.repoPath = HarnessClient.resolveInitialRepoPath()
    }

    static func resolveInitialRepoPath() -> String {
        if let saved = UserDefaults.standard.string(forKey: "NICRepoPath") ?? UserDefaults.standard.string(forKey: "ParmanaRepoPath"),
           FileManager.default.fileExists(atPath: (saved as NSString).appendingPathComponent("main.py")) {
            return saved
        }
        if let bundled = Bundle.main.object(forInfoDictionaryKey: "ParmanaRepoPath") as? String,
           FileManager.default.fileExists(atPath: (bundled as NSString).appendingPathComponent("main.py")) {
            return bundled
        }
        let cwd = FileManager.default.currentDirectoryPath
        if FileManager.default.fileExists(atPath: (cwd as NSString).appendingPathComponent("main.py")) {
            return cwd
        }
        let nicHome = (NSHomeDirectory() as NSString).appendingPathComponent("NIC-2.0")
        if FileManager.default.fileExists(atPath: (nicHome as NSString).appendingPathComponent("main.py")) {
            return nicHome
        }
        return nicHome
    }

    func chooseRepoFolder() {
        let panel = NSOpenPanel()
        panel.title = "Select NIC-2.0 Repository Folder"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url {
            repoPath = url.path
            UserDefaults.standard.set(repoPath, forKey: "NICRepoPath")
            restart()
        }
    }

    func start() {
        guard process == nil else { return }
        connectionError = nil

        let mainPy = (repoPath as NSString).appendingPathComponent("main.py")
        guard FileManager.default.fileExists(atPath: mainPy) else {
            connectionError = "NIC-2.0 not found at \(repoPath). Select the folder in Settings."
            return
        }

        let venvPython = (repoPath as NSString).appendingPathComponent(".venv/bin/python")
        if !FileManager.default.isExecutableFile(atPath: venvPython) {
            bootstrapAndStart()
            return
        }

        launchBridge(pythonPath: venvPython)
    }

    func restart() {
        stop()
        start()
    }

    func stop() {
        stdoutPipe?.fileHandleForReading.readabilityHandler = nil
        stderrPipe?.fileHandleForReading.readabilityHandler = nil
        stdinHandle = nil
        if let proc = process, proc.isRunning {
            proc.terminate()
        }
        process = nil
        stdoutPipe = nil
        stderrPipe = nil
        isConnecting = false
        isGenerating = false
    }

    private func bootstrapAndStart() {
        isBootstrapping = true
        connectionError = nil
        let installScript = (repoPath as NSString).appendingPathComponent("install.sh")
        let repo = repoPath

        Task.detached {
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/bin/bash")
            proc.arguments = [installScript]
            proc.currentDirectoryURL = URL(fileURLWithPath: repo)
            var env = ProcessInfo.processInfo.environment
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
            proc.environment = env

            let errPipe = Pipe()
            proc.standardError = errPipe

            do {
                try proc.run()
                proc.waitUntilExit()
                let exitCode = proc.terminationStatus
                let errText = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                await MainActor.run {
                    self.isBootstrapping = false
                    if exitCode == 0 {
                        let venvPy = (repo as NSString).appendingPathComponent(".venv/bin/python")
                        self.launchBridge(pythonPath: venvPy)
                    } else {
                        self.connectionError = "Installer failed (exit \(exitCode)): \(errText.trimmingCharacters(in: .whitespacesAndNewlines))"
                    }
                }
            } catch {
                await MainActor.run {
                    self.isBootstrapping = false
                    self.connectionError = "Failed to run install.sh: \(error.localizedDescription)"
                }
            }
        }
    }

    private func launchBridge(pythonPath: String) {
        isConnecting = true
        stdoutFramer.reset()

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pythonPath)
        proc.arguments = ["-W", "ignore", "main.py", "bridge"]
        proc.currentDirectoryURL = URL(fileURLWithPath: repoPath)

        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["LOG_LEVEL"] = "ERROR"
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
        proc.environment = env

        let inPipe = Pipe()
        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardInput = inPipe
        proc.standardOutput = outPipe
        proc.standardError = errPipe

        outPipe.fileHandleForReading.readabilityHandler = { [weak self, framer = stdoutFramer] handle in
            let data = handle.availableData
            if data.isEmpty {
                DispatchQueue.main.async {
                    self?.isConnecting = false
                }
                return
            }
            framer.push(data) { lines in
                MainActor.assumeIsolated {
                    self?.consumeStdoutLines(lines)
                }
            }
        }

        proc.terminationHandler = { [weak self] terminated in
            Task { @MainActor in
                guard let self else { return }
                self.stdoutPipe?.fileHandleForReading.readabilityHandler = nil
                self.process = nil
                self.isConnecting = false
                self.isGenerating = false
                if terminated.terminationStatus != 0 && self.connectionError == nil {
                    let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                    let errText = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                    if !errText.isEmpty {
                        self.connectionError = errText
                    }
                }
            }
        }

        do {
            try proc.run()
            self.process = proc
            self.stdinHandle = inPipe.fileHandleForWriting
            self.stdoutPipe = outPipe
            self.stderrPipe = errPipe
        } catch {
            self.isConnecting = false
            self.connectionError = "Could not start Parmana bridge: \(error.localizedDescription)"
        }
    }

    private func consumeStdoutLines(_ lines: [Data]) {
        for lineData in lines {
            guard !lineData.isEmpty,
                  let json = try? JSONSerialization.jsonObject(with: lineData) as? [String: Any] else {
                continue
            }
            handleBridgeEvent(json)
        }
    }

    private func handleBridgeEvent(_ json: [String: Any]) {
        let event = json["event"] as? String ?? ""
        switch event {
        case "status":
            isConnecting = false
            status.provider = json["provider"] as? String ?? status.provider
            status.model = json["model"] as? String ?? status.model
            status.providersLoaded = json["providers_loaded"] as? [String] ?? []
            status.routing = json["routing"] as? [String: String] ?? [:]
            status.skills = json["skills"] as? [String] ?? []
            status.sessionTurns = json["session_turns"] as? Int ?? 0
            status.vectorChunks = json["vector_chunks"] as? Int ?? 0
            status.stream = json["stream"] as? Bool ?? true
            status.envConfigured = json["env_configured"] as? Bool ?? true
            status.activeThreadId = json["active_thread_id"] as? String
            activeThreadId = status.activeThreadId
            status.telegramConfigured = json["telegram_configured"] as? Bool ?? false
            status.telegramRunning = json["telegram_running"] as? Bool ?? false
            status.telegramAllowedIds = json["telegram_allowed_ids"] as? String ?? ""
            if let rawRoutines = json["routines"] as? [[String: Any]] {
                let parsed = parseRoutines(rawRoutines)
                status.routines = parsed
                routines = parsed
            }
            if let um = json["user_memory"] as? String {
                status.userMemory = um
            }
            if let ws = json["workspace"] as? [String: Any] {
                status.soulMd = ws["soul"] as? String ?? status.soulMd
                status.userMd = ws["user"] as? String ?? status.userMd
                status.heartbeatMd = ws["heartbeat"] as? String ?? status.heartbeatMd
            }
            status.gmailEmail = json["gmail_email"] as? String ?? status.gmailEmail
            status.gmailConfigured = json["gmail_configured"] as? Bool ?? status.gmailConfigured
            status.defaultCountryCode = json["default_country_code"] as? String ?? status.defaultCountryCode
            status.waRunning = json["wa_running"] as? Bool ?? status.waRunning
            status.waState = json["wa_state"] as? String ?? status.waState
            status.waHasQr = json["wa_has_qr"] as? Bool ?? status.waHasQr
            status.waAllowedJids = json["wa_allowed_jids"] as? String ?? status.waAllowedJids
            status.waAllowExternal = json["wa_allow_external"] as? Bool ?? status.waAllowExternal
            if let specs = json["provider_specs"] as? [[String: Any]] {
                status.providerSpecs = specs.compactMap { item in
                    guard let id = item["id"] as? String else { return nil }
                    return ProviderSpec(
                        id: id,
                        label: item["label"] as? String ?? id,
                        envVar: item["env_var"] as? String ?? "",
                        hint: item["hint"] as? String ?? "",
                        configured: item["configured"] as? Bool ?? false
                    )
                }
            }
            if !status.envConfigured && messages.isEmpty {
                showSetupSheet = true
            }

        case "threads":
            activeThreadId = json["active_thread_id"] as? String
            if let rows = json["threads"] as? [[String: Any]] {
                threads = rows.compactMap { row in
                    guard let id = row["id"] as? String else { return nil }
                    return ChatThread(
                        id: id,
                        title: row["title"] as? String ?? "New Chat",
                        updatedAt: row["updated_at"] as? Double ?? 0,
                        provider: row["provider"] as? String ?? "",
                        messageCount: row["message_count"] as? Int ?? 0
                    )
                }
            }

        case "thread_loaded":
            guard let thread = json["thread"] as? [String: Any],
                  let tid = thread["id"] as? String else { break }
            activeThreadId = tid
            let rawMsgs = thread["messages"] as? [[String: Any]] ?? []
            messages = rawMsgs.map { item in
                let roleStr = item["role"] as? String ?? "assistant"
                let role: MessageRole = roleStr == "user" ? .user : (roleStr == "error" ? .error : .assistant)
                return ChatMessage(
                    role: role,
                    text: item["text"] as? String ?? "",
                    provider: item["provider"] as? String,
                    model: item["model"] as? String,
                    toolCalls: item["tool_calls"] as? [String] ?? [],
                    proofs: parseProofs(item["proofs"] as? [[String: Any]] ?? []),
                    verified: item["verified"] as? Bool ?? false,
                    agreementScore: item["agreement_score"] as? Double,
                    latencyMs: item["latency_ms"] as? Double,
                    inputTokens: item["input_tokens"] as? Int,
                    outputTokens: item["output_tokens"] as? Int,
                    imagePath: item["image_path"] as? String,
                    isStreaming: false
                )
            }

        case "tool_event":
            if let reqId = json["id"] as? Int,
               let activeReqId = activeChatRequestId,
               reqId != activeReqId {
                return
            }
            let phase = json["phase"] as? String ?? ""
            let tool = json["tool"] as? String ?? ""
            if phase == "start" {
                activeToolName = tool
                if let msgId = activeChatMessageId,
                   let idx = messages.firstIndex(where: { $0.id == msgId }),
                   messages[idx].text.contains("<tool") || messages[idx].text.contains("\"tool\"") {
                    messages[idx].text = ""
                }
            } else if phase == "end" {
                activeToolName = nil
            }

        case "token":
            if let reqId = json["id"] as? Int,
               let activeReqId = activeChatRequestId,
               reqId != activeReqId {
                return
            }
            let delta = json["delta"] as? String ?? ""
            if let msgId = activeChatMessageId,
               let idx = messages.firstIndex(where: { $0.id == msgId }) {
                messages[idx].text += delta
            }

        case "done":
            if let reqId = json["id"] as? Int,
               let activeReqId = activeChatRequestId,
               reqId != activeReqId {
                return
            }
            isGenerating = false
            activeToolName = nil
            if let tid = json["thread_id"] as? String {
                activeThreadId = tid
            }
            let reply = json["reply"] as? String ?? ""
            let provider = json["provider"] as? String
            let model = json["model"] as? String
            let tools = json["tool_calls"] as? [String] ?? []
            let proofs = parseProofs(json["proofs"] as? [[String: Any]] ?? [])
            let verified = json["verified"] as? Bool ?? false
            let agreement = json["agreement_score"] as? Double
            let latency = json["latency_ms"] as? Double
            let inTok = json["input_tokens"] as? Int ?? 0
            let outTok = json["output_tokens"] as? Int ?? 0

            lastLatencyMs = latency
            if (inTok + outTok) > 0 {
                lastTotalTokens += (inTok + outTok)
            }

            if let msgId = activeChatMessageId,
               let idx = messages.firstIndex(where: { $0.id == msgId }) {
                if !reply.isEmpty {
                    messages[idx].text = reply
                }
                messages[idx].provider = provider
                messages[idx].model = model
                messages[idx].toolCalls = tools
                messages[idx].proofs = proofs
                messages[idx].verified = verified
                messages[idx].agreementScore = agreement
                messages[idx].latencyMs = latency
                messages[idx].inputTokens = inTok
                messages[idx].outputTokens = outTok
                messages[idx].isStreaming = false
            }
            activeChatMessageId = nil
            activeChatRequestId = nil
            sendCommand(["cmd": "status"])

        case "routines":
            if let rawRoutines = json["routines"] as? [[String: Any]] {
                let parsed = parseRoutines(rawRoutines)
                status.routines = parsed
                routines = parsed
            }
            if let um = json["user_memory"] as? String {
                status.userMemory = um
            }
            if let ws = json["workspace"] as? [String: Any] {
                status.soulMd = ws["soul"] as? String ?? status.soulMd
                status.userMd = ws["user"] as? String ?? status.userMd
                status.heartbeatMd = ws["heartbeat"] as? String ?? status.heartbeatMd
            }
            status.gmailEmail = json["gmail_email"] as? String ?? status.gmailEmail
            status.gmailConfigured = json["gmail_configured"] as? Bool ?? status.gmailConfigured
            status.defaultCountryCode = json["default_country_code"] as? String ?? status.defaultCountryCode
            status.waRunning = json["wa_running"] as? Bool ?? status.waRunning
            status.waState = json["wa_state"] as? String ?? status.waState
            status.waHasQr = json["wa_has_qr"] as? Bool ?? status.waHasQr
            status.waAllowedJids = json["wa_allowed_jids"] as? String ?? status.waAllowedJids
            status.waAllowExternal = json["wa_allow_external"] as? Bool ?? status.waAllowExternal

        case "routine_result":
            sendCommand(["cmd": "list_routines"])

        case "trace_exported":
            exportedTracePath = json["path"] as? String

        case "skill_result":
            isRunningSkill = false
            lastSkillResult = SkillExecutionResult(
                skill: json["skill"] as? String ?? "skill",
                success: json["success"] as? Bool ?? false,
                output: json["output"] as? String ?? "",
                latencyMs: json["latency_ms"] as? Double ?? 0
            )
            showInspector = true

        case "bench":
            isBenchmarking = false
            if let rows = json["rows"] as? [[String: Any]] {
                benchRows = rows.map { r in
                    BenchRow(
                        provider: r["provider"] as? String ?? "-",
                        model: r["model"] as? String ?? "-",
                        latencyMs: r["latency_ms"] as? Double ?? 0,
                        tokens: r["tokens"] as? String ?? "-",
                        status: r["status"] as? String ?? "-"
                    )
                }
            }

        case "cancelled":
            isGenerating = false
            activeToolName = nil
            if let msgId = activeChatMessageId,
               let idx = messages.firstIndex(where: { $0.id == msgId }) {
                messages[idx].isStreaming = false
                if messages[idx].text.isEmpty {
                    messages[idx].text = "Cancelled."
                }
            }
            activeChatMessageId = nil
            activeChatRequestId = nil

        case "error":
            let errMsg = json["error"] as? String ?? "Unknown error"
            isGenerating = false
            activeToolName = nil
            isBenchmarking = false
            isRunningSkill = false
            if let msgId = activeChatMessageId,
               let idx = messages.firstIndex(where: { $0.id == msgId }) {
                messages[idx] = ChatMessage(id: msgId, role: .error, text: errMsg)
            } else {
                messages.append(ChatMessage(role: .error, text: errMsg))
            }
            activeChatMessageId = nil
            activeChatRequestId = nil

        default:
            break
        }
    }

    @discardableResult
    private func sendCommand(_ payload: [String: Any]) -> Int {
        let reqId = nextRequestId
        nextRequestId += 1
        var dict = payload
        dict["id"] = reqId
        guard let handle = stdinHandle,
              let data = try? JSONSerialization.data(withJSONObject: dict),
              let line = String(data: data, encoding: .utf8) else {
            return reqId
        }
        if let outData = (line + "\n").data(using: .utf8) {
            try? handle.write(contentsOf: outData)
        }
        return reqId
    }

    func sendMessage(_ text: String, imagePath: String? = nil) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (!trimmed.isEmpty || imagePath != nil), !isGenerating else { return }

        messages.append(ChatMessage(role: .user, text: trimmed.isEmpty ? "Analyze attached image" : trimmed, imagePath: imagePath))
        let placeholder = ChatMessage(role: .assistant, text: "", isStreaming: true)
        messages.append(placeholder)
        activeChatMessageId = placeholder.id
        isGenerating = true

        var cmd: [String: Any] = ["cmd": "chat", "message": trimmed]
        if verifyMode {
            cmd["verify"] = true
        }
        if let imagePath {
            cmd["image"] = imagePath
        }
        activeChatRequestId = sendCommand(cmd)
    }

    func cancelGeneration() {
        guard isGenerating else { return }
        sendCommand(["cmd": "cancel"])
    }

    func regenerateLast() {
        guard !isGenerating else { return }
        if let lastUser = messages.last(where: { $0.role == .user }) {
            sendMessage(lastUser.text, imagePath: lastUser.imagePath)
        }
    }

    func runSkill(_ skill: String, args: [String: Any]) {
        isRunningSkill = true
        sendCommand(["cmd": "run_skill", "skill": skill, "args": args])
    }

    func setProvider(_ provider: String, model: String? = nil) {
        var cmd: [String: Any] = ["cmd": "set_provider", "provider": provider]
        if let model, !model.isEmpty {
            cmd["model"] = model
        }
        sendCommand(cmd)
    }

    func setTask(_ task: String) {
        sendCommand(["cmd": "set_task", "task": task])
    }

    func saveSettings(defaultProvider: String, keys: [String: String], stream: Bool) {
        sendCommand([
            "cmd": "save_settings",
            "default_provider": defaultProvider,
            "keys": keys,
            "stream": stream,
        ])
    }

    func clearSession() {
        messages.removeAll()
        activeThreadId = nil
        sendCommand(["cmd": "clear_session"])
    }

    func newThread() {
        messages.removeAll()
        activeThreadId = nil
        sendCommand(["cmd": "new_thread"])
    }

    func loadThread(_ id: String) {
        guard !isGenerating else { return }
        sendCommand(["cmd": "load_thread", "thread_id": id])
    }

    func deleteThread(_ id: String) {
        if activeThreadId == id {
            messages.removeAll()
            activeThreadId = nil
        }
        sendCommand(["cmd": "delete_thread", "thread_id": id])
    }

    func saveTelegram(token: String, allowedIds: String) {
        sendCommand([
            "cmd": "save_telegram",
            "token": token,
            "allowed_user_ids": allowedIds,
        ])
    }

    func toggleTelegram(start: Bool) {
        sendCommand([
            "cmd": "telegram_control",
            "action": start ? "start" : "stop",
        ])
    }

    func toggleRoutine(name: String, enabled: Bool) {
        sendCommand(["cmd": "toggle_routine", "name": name, "enabled": enabled])
    }

    func runRoutine(name: String) {
        sendCommand(["cmd": "run_routine", "name": name])
    }

    func installSkill(source: String) {
        let trimmed = source.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        sendCommand(["cmd": "install_skill", "source": trimmed])
    }

    func exportTrace() {
        exportedTracePath = nil
        sendCommand(["cmd": "export_trace"])
    }

    func consolidateMemory() {
        sendCommand(["cmd": "consolidate_memory"])
    }

    func saveUserMemory(_ content: String) {
        sendCommand(["cmd": "save_user_memory", "content": content])
    }

    func saveWorkspace(file: String, content: String) {
        sendCommand(["cmd": "save_workspace", "file": file, "content": content])
    }

    func runHeartbeatNow() {
        sendCommand(["cmd": "run_heartbeat"])
    }

    func saveMailConfig(
        email: String,
        appPassword: String,
        countryCode: String,
        waAllowedJids: String? = nil
    ) {
        var payload: [String: Any] = [
            "cmd": "save_mail_config",
            "email": email,
            "app_password": appPassword,
            "country_code": countryCode,
        ]
        if let waAllowedJids {
            payload["wa_allowed_jids"] = waAllowedJids
        }
        sendCommand(payload)
    }

    func toggleWaBridge(start: Bool) {
        sendCommand([
            "cmd": "wa_control",
            "action": start ? "start" : "stop",
        ])
    }

    func refreshWaBridgeStatus() {
        sendCommand([
            "cmd": "wa_control",
            "action": "refresh",
        ])
    }

    func relinkWaBridge() {
        sendCommand([
            "cmd": "wa_control",
            "action": "relink",
        ])
    }

    private func parseProofs(_ raw: [[String: Any]]) -> [ProofReceiptItem] {
        raw.map { item in
            ProofReceiptItem(
                kind: item["kind"] as? String ?? "tool",
                label: item["label"] as? String ?? "",
                verified: item["verified"] as? Bool ?? false,
                latencyMs: item["latency_ms"] as? Double ?? 0,
                detail: item["detail"] as? String ?? ""
            )
        }
    }

    private func parseRoutines(_ raw: [[String: Any]]) -> [RoutineItem] {
        raw.compactMap { item in
            guard let name = item["name"] as? String else { return nil }
            return RoutineItem(
                name: name,
                description: item["description"] as? String ?? "",
                schedule: item["schedule"] as? String ?? "",
                watch: item["watch"] as? String ?? "",
                deliver: item["deliver"] as? [String] ?? ["notify"],
                enabled: item["enabled"] as? Bool ?? false,
                lastStatus: item["last_status"] as? String ?? "idle",
                lastPreview: item["last_preview"] as? String ?? ""
            )
        }
    }

    func resetMemory() {
        messages.removeAll()
        activeThreadId = nil
        lastTotalTokens = 0
        lastLatencyMs = nil
        sendCommand(["cmd": "reset_memory"])
    }

    func runBench(sim: Bool) {
        isBenchmarking = true
        sendCommand(["cmd": "bench", "sim": sim])
    }
}
