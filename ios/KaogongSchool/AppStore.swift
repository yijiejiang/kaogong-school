import Foundation
import SwiftUI

@MainActor
private final class StreamContext {
    var key: String
    var pendingUI: [String: UIComponent] = [:]
    var traceMessageId: String?

    init(key: String) {
        self.key = key
    }
}

@MainActor
final class AppStore: ObservableObject {
    @Published var settings: SettingsBundle?
    @Published var sessions: [SessionSummary] = []
    @Published var messages: [ChatMessage] = []
    @Published var activeSessionId: String?
    @Published var activeAuthor = "counselor"
    @Published var isStreaming = false
    @Published var errorMessage: String?
    /// 从报告页跳到对话时携带，让改卷老师知道学生问的是哪一份卷子
    @Published var activeAttemptId: String?
    /// 跨 tab 跳转：报告页要求打开对话
    @Published var requestedTab = 0
    @Published var pendingQuestion: String?

    private var threads: [String: [ChatMessage]] = [:]
    private var busySessions: Set<String> = []
    private var streamTasks: [String: Task<Void, Never>] = [:]
    private var threadAuthors: [String: String] = [:]

    func bootstrap() async {
        await loadSettings()
        await loadSessions()
    }

    func loadSettings() async {
        do {
            settings = try await APIClient.shared.settings()
        } catch {
            errorMessage = Self.friendlyError(error)
        }
    }

    func loadSessions() async {
        do {
            sessions = try await APIClient.shared.sessions()
        } catch {
            errorMessage = Self.friendlyError(error)
        }
    }

    func newChat() {
        activeSessionId = nil
        messages = []
        activeAuthor = "counselor"
        isStreaming = false
        errorMessage = nil
    }

    func setSessionFlag(
        _ session: SessionSummary,
        pinned: Bool? = nil,
        archived: Bool? = nil,
        title: String? = nil
    ) async {
        do {
            try await APIClient.shared.updateSessionFlags(
                sessionId: session.id,
                pinned: pinned,
                archived: archived,
                title: title
            )
            await loadSessions()
        } catch {
            errorMessage = Self.friendlyError(error)
        }
    }

    func open(session: SessionSummary) async {
        activeSessionId = session.id
        errorMessage = nil
        if busySessions.contains(session.id) {
            publishActive()
            activeAuthor = threadAuthors[session.id]
                ?? messages.last(where: { $0.role == .assistant })?.author
                ?? "counselor"
            return
        }
        publishActive()
        do {
            let history = try await APIClient.shared.messages(sessionId: session.id)
            guard activeSessionId == session.id else { return }
            threads[session.id] = history
            messages = history
            isStreaming = false
            activeAuthor = history.last(where: { $0.role == .assistant })?.author ?? "counselor"
            threadAuthors[session.id] = activeAuthor
        } catch {
            if activeSessionId == session.id {
                errorMessage = Self.friendlyError(error)
            }
        }
    }

    func stop() {
        guard let key = activeSessionId else { return }
        streamTasks[key]?.cancel()
        streamTasks.removeValue(forKey: key)
        busySessions.remove(key)
        finishStreamingMessages(key)
        publishActive()
    }

    func send(_ text: String) {
        send(text, attemptId: nil)
    }

    /// 续接上一位老师：跳过辅导员分诊。
    func send(_ text: String, continueWith: String) {
        send(text, attemptId: nil, continueWith: continueWith)
    }

    /// 报告页调用：切到对话、带上 attempt、并自动提问。
    func askAboutAttempt(_ text: String, attemptId: String) {
        activeAttemptId = attemptId
        pendingQuestion = text
        requestedTab = 0
    }

    func send(
        _ text: String,
        attemptId: String?,
        continueWith: String? = nil,
        useHarness: Bool = false,
        page: String? = nil,
        materialId: String? = nil,
        materialIds: [String] = [],
        examId: String? = nil,
        quote: ChatQuote? = nil
    ) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if let active = activeSessionId, busySessions.contains(active) { return }
        let activeQuote = quote.flatMap {
            $0.excerpt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : $0
        }
        if let attemptId, !attemptId.isEmpty {
            activeAttemptId = attemptId
        }
        let existingSessionId = activeSessionId.flatMap {
            $0.hasPrefix("draft-") ? nil : $0
        }
        let sessionKey = activeSessionId ?? "draft-\(UUID().uuidString)"
        if activeSessionId == nil {
            activeSessionId = sessionKey
        }
        errorMessage = nil
        let context = StreamContext(key: sessionKey)
        busySessions.insert(sessionKey)
        mutateThread(sessionKey) { thread in
            var message = ChatMessage(role: .user, author: "user", content: trimmed)
            message.quote = activeQuote
            thread.append(message)
        }
        isStreaming = true
        let initialAuthor = useHarness ? "deepseek_harness" : "counselor"
        activeAuthor = initialAuthor
        threadAuthors[sessionKey] = initialAuthor
        let requestAttempt = attemptId ?? activeAttemptId

        let task = Task { [weak self] in
            guard let self else { return }
            do {
                let stream = await APIClient.shared.streamChat(
                    message: trimmed,
                    sessionId: existingSessionId,
                    attemptId: requestAttempt,
                    continueWith: continueWith,
                    useHarness: useHarness,
                    page: page,
                    materialId: materialId,
                    materialIds: materialIds,
                    examId: examId,
                    quote: activeQuote
                )
                for try await event in stream {
                    self.handle(event, context: context)
                }
            } catch {
                if !Task.isCancelled {
                    self.reportError(Self.friendlyError(error), context: context)
                }
            }
            self.busySessions.remove(context.key)
            self.finishStreamingMessages(context.key)
            self.streamTasks.removeValue(forKey: context.key)
            if self.activeSessionId == context.key {
                self.publishActive()
            }
            await self.loadSessions()
        }
        streamTasks[sessionKey] = task
    }

    private func publishActive() {
        guard let key = activeSessionId else {
            messages = []
            isStreaming = false
            return
        }
        messages = threads[key] ?? []
        isStreaming = busySessions.contains(key)
    }

    private func mutateThread(_ key: String, _ body: (inout [ChatMessage]) -> Void) {
        var thread = threads[key] ?? []
        body(&thread)
        threads[key] = thread
        if activeSessionId == key {
            messages = thread
            isStreaming = busySessions.contains(key)
        }
    }

    private func reportError(_ message: String, context: StreamContext) {
        if activeSessionId == context.key {
            errorMessage = message
        } else {
            mutateThread(context.key) { thread in
                thread.append(
                    ChatMessage(role: .system, author: "system", content: message)
                )
            }
        }
    }

    private func handle(_ event: ChatEvent, context: StreamContext) {
        switch event.type {
        case "session":
            moveThread(from: context.key, to: event.sessionId ?? "", context: context)
        case "delta":
            let author = event.author ?? "counselor"
            if activeSessionId == context.key {
                activeAuthor = author
                threadAuthors[context.key] = author
            }
            let chunk = event.text ?? ""
            guard !chunk.isEmpty else { return }
            let index = ensureAssistant(author: author, context: context)
            mutateThread(context.key) { thread in
                if index < thread.count {
                    thread[index].content += chunk
                }
            }
        case "message":
            let author = event.author ?? "counselor"
            if activeSessionId == context.key {
                activeAuthor = author
                threadAuthors[context.key] = author
            }
            let index = ensureAssistant(author: author, context: context)
            mutateThread(context.key) { thread in
                guard index < thread.count else { return }
                thread[index].content = event.text ?? thread[index].content
                thread[index].streaming = false
                if let ui = context.pendingUI.removeValue(forKey: author) {
                    thread[index].ui = ui
                }
            }
        case "reasoning":
            pushReasoning(event.text ?? "", context: context)
        case "transfer":
            if let to = event.to {
                if activeSessionId == context.key {
                    activeAuthor = to
                    threadAuthors[context.key] = to
                }
                var step = TraceStep(id: UUID().uuidString, kind: .transfer)
                step.from = event.from ?? "counselor"
                step.to = to
                step.status = .done
                pushTrace(step, context: context)
            }
        case "tool_call":
            guard let name = event.name, !name.isEmpty else { return }
            let callId = event.callId ?? ""
            var step = TraceStep(
                id: callId.isEmpty ? UUID().uuidString : callId,
                kind: .tool
            )
            step.name = name
            step.detail = event.detail ?? ""
            pushTrace(step, context: context)
        case "tool_result":
            guard let name = event.name, !name.isEmpty else { return }
            finishTrace(
                callId: event.callId ?? "",
                name: name,
                status: event.status ?? "done",
                summary: event.summary ?? "",
                context: context
            )
        case "ui":
            if let component = event.component {
                let author = event.author ?? "counselor"
                if activeSessionId == context.key {
                    activeAuthor = author
                }
                var pending = false
                mutateThread(context.key) { thread in
                    if let index = thread.lastIndex(where: {
                        $0.role == .assistant && $0.author == author
                    }) {
                        thread[index].ui = component
                    } else {
                        pending = true
                    }
                }
                if pending {
                    context.pendingUI[author] = component
                }
            }
        case "error":
            reportError(event.message ?? "对话失败", context: context)
        default:
            break
        }
    }

    private func moveThread(from oldKey: String, to newKey: String, context: StreamContext) {
        guard !newKey.isEmpty, oldKey != newKey else { return }
        context.key = newKey
        if let thread = threads.removeValue(forKey: oldKey) {
            threads[newKey] = thread
        }
        if busySessions.remove(oldKey) != nil {
            busySessions.insert(newKey)
        }
        if let task = streamTasks.removeValue(forKey: oldKey) {
            streamTasks[newKey] = task
        }
        if let author = threadAuthors.removeValue(forKey: oldKey) {
            threadAuthors[newKey] = author
        }
        if activeSessionId == oldKey {
            activeSessionId = newKey
            publishActive()
        }
    }

    private func ensureAssistant(author: String, context: StreamContext) -> Int {
        var found: Int?
        mutateThread(context.key) { thread in
            if let index = thread.lastIndex(where: {
                $0.role == .assistant && $0.author == author && $0.streaming
            }) {
                found = index
                return
            }
            var message = ChatMessage(
                role: .assistant, author: author, content: "", streaming: true
            )
            message.ui = context.pendingUI.removeValue(forKey: author)
            thread.append(message)
            found = thread.count - 1
        }
        return found ?? 0
    }

    private func ensureTraceMessage(context: StreamContext) -> Int {
        var found: Int?
        mutateThread(context.key) { thread in
            if let id = context.traceMessageId,
               let index = thread.lastIndex(where: { $0.id == id }) {
                found = index
                return
            }
            let message = ChatMessage(
                role: .trace,
                author: "system",
                content: "",
                streaming: true
            )
            context.traceMessageId = message.id
            thread.append(message)
            found = thread.count - 1
        }
        return found ?? 0
    }

    private func pushTrace(_ step: TraceStep, context: StreamContext) {
        let index = ensureTraceMessage(context: context)
        mutateThread(context.key) { thread in
            if index < thread.count {
                thread[index].trace.append(step)
            }
        }
    }

    private func pushReasoning(_ text: String, context: StreamContext) {
        let content = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !content.isEmpty else { return }
        let index = ensureTraceMessage(context: context)
        mutateThread(context.key) { thread in
            guard index < thread.count else { return }
            if let last = thread[index].trace.indices.last,
               thread[index].trace[last].kind == .thinking {
                let existing = thread[index].trace[last].detail
                thread[index].trace[last].detail = existing.isEmpty
                    ? content : existing + "\n\n" + content
            } else {
                var step = TraceStep(id: UUID().uuidString, kind: .thinking)
                step.detail = content
                step.status = .done
                thread[index].trace.append(step)
            }
        }
    }

    private func finishTrace(
        callId: String,
        name: String,
        status: String,
        summary: String,
        context: StreamContext
    ) {
        let index = ensureTraceMessage(context: context)
        let stepStatus: TraceStep.Status = status == "error" ? .error : .done
        mutateThread(context.key) { thread in
            guard index < thread.count else { return }
            if let stepIndex = thread[index].trace.firstIndex(where: { step in
                step.kind == .tool && step.status == .running &&
                    (callId.isEmpty ? step.name == name : step.id == callId)
            }) {
                thread[index].trace[stepIndex].status = stepStatus
                thread[index].trace[stepIndex].summary = summary
            } else {
                var step = TraceStep(
                    id: callId.isEmpty ? UUID().uuidString : callId,
                    kind: .tool
                )
                step.name = name
                step.summary = summary
                step.status = stepStatus
                thread[index].trace.append(step)
            }
        }
    }

    private func finishStreamingMessages(_ key: String) {
        mutateThread(key) { thread in
            for index in thread.indices {
                if thread[index].streaming {
                    thread[index].streaming = false
                }
                if thread[index].role == .trace {
                    for stepIndex in thread[index].trace.indices
                    where thread[index].trace[stepIndex].status == .running {
                        thread[index].trace[stepIndex].status = .done
                    }
                }
            }
        }
    }

    nonisolated static func friendlyError(_ error: Error) -> String {
        guard let urlError = error as? URLError else {
            return error.localizedDescription
        }
        let base = APIClient.shared.baseURLString
        switch urlError.code {
        case .cannotFindHost:
            return "找不到服务器（\(base)）。Tailscale 域名需要 iPad 先登录同一个 Tailscale；"
                + "同一 Wi-Fi 下可以改用 Mac 的局域网地址，并用 make backend-lan 启动后端。"
        case .cannotConnectToHost:
            return "连不上服务器（\(base)）。确认后端已启动、端口一致；"
                + "局域网访问需要 make backend-lan。"
        case .notConnectedToInternet:
            return "设备没有联网。"
        case .timedOut:
            return "连接超时（\(base)），检查网络或后端是否卡住。"
        case .networkConnectionLost:
            return "网络连接中断，稍后再试。"
        case .secureConnectionFailed, .serverCertificateUntrusted,
             .serverCertificateHasBadDate, .serverCertificateNotYetValid,
             .serverCertificateHasUnknownRoot, .clientCertificateRejected:
            return "安全连接失败（\(base)）。如果是 Tailscale 或反向代理地址，"
                + "检查 https 证书是否有效、Tailscale 是否在线。"
        default:
            return "\(error.localizedDescription)（\(base)）"
        }
    }

    static func agentName(_ key: String) -> String {
        switch key {
        case "deepseek_harness": return "DeepSeek Harness"
        case "supervisor": return "学习督导"
        case "examiner": return "出卷老师"
        case "grader": return "改卷老师"
        case "tutor": return "答疑老师"
        case "collector": return "资料搜集"
        case "organizer": return "资料整理"
        case "knowledge": return "答疑老师"
        default: return "辅导员"
        }
    }
}
