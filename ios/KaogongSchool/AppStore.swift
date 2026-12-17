import Foundation
import SwiftUI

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

    private var streamTask: Task<Void, Never>?
    private var pendingUI: [String: UIComponent] = [:]
    private var traceMessageId: String?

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
        streamTask?.cancel()
        isStreaming = false
        activeSessionId = nil
        messages = []
        activeAuthor = "counselor"
        pendingUI = [:]
        traceMessageId = nil
        errorMessage = nil
    }

    func setSessionFlag(
        _ session: SessionSummary,
        pinned: Bool? = nil,
        archived: Bool? = nil
    ) async {
        do {
            try await APIClient.shared.updateSessionFlags(
                sessionId: session.id,
                pinned: pinned,
                archived: archived
            )
            await loadSessions()
        } catch {
            errorMessage = Self.friendlyError(error)
        }
    }

    func open(session: SessionSummary) async {
        guard !isStreaming else { return }
        activeSessionId = session.id
        do {
            messages = try await APIClient.shared.messages(sessionId: session.id)
            activeAuthor = messages.last(where: { $0.role == .assistant })?.author ?? "counselor"
        } catch {
            errorMessage = Self.friendlyError(error)
        }
    }

    func stop() {
        streamTask?.cancel()
        streamTask = nil
        isStreaming = false
        finishStreamingMessages()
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
        _ text: String, attemptId: String?, continueWith: String? = nil, useHarness: Bool = false
    ) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !isStreaming else { return }
        if let attemptId, !attemptId.isEmpty {
            activeAttemptId = attemptId
        }
        errorMessage = nil
        pendingUI = [:]
        traceMessageId = nil
        messages.append(ChatMessage(role: .user, author: "user", content: trimmed))
        isStreaming = true
        activeAuthor = useHarness ? "deepseek_harness" : "counselor"

        streamTask = Task {
            do {
                let stream = await APIClient.shared.streamChat(
                    message: trimmed,
                    sessionId: activeSessionId,
                    attemptId: attemptId ?? activeAttemptId,
                    continueWith: continueWith,
                    useHarness: useHarness
                )
                for try await event in stream {
                    handle(event)
                }
            } catch {
                if !Task.isCancelled {
                    errorMessage = Self.friendlyError(error)
                }
            }
            isStreaming = false
            finishStreamingMessages()
            await loadSessions()
        }
    }

    private func handle(_ event: ChatEvent) {
        switch event.type {
        case "session":
            if let id = event.sessionId { activeSessionId = id }
        case "delta":
            let author = event.author ?? "counselor"
            activeAuthor = author
            let chunk = event.text ?? ""
            guard !chunk.isEmpty else { return }
            let index = ensureAssistant(author: author)
            messages[index].content += chunk
        case "message":
            let author = event.author ?? "counselor"
            activeAuthor = author
            let index = ensureAssistant(author: author)
            messages[index].content = event.text ?? messages[index].content
            messages[index].streaming = false
            if let ui = pendingUI.removeValue(forKey: author) {
                messages[index].ui = ui
            }
        case "reasoning":
            pushReasoning(event.text ?? "")
        case "transfer":
            if let to = event.to {
                activeAuthor = to
                var step = TraceStep(id: UUID().uuidString, kind: .transfer)
                step.from = event.from ?? "counselor"
                step.to = to
                step.status = .done
                pushTrace(step)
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
            pushTrace(step)
        case "tool_result":
            guard let name = event.name, !name.isEmpty else { return }
            finishTrace(
                callId: event.callId ?? "",
                name: name,
                status: event.status ?? "done",
                summary: event.summary ?? ""
            )
        case "ui":
            if let component = event.component {
                let author = event.author ?? "counselor"
                if let index = messages.lastIndex(where: { $0.role == .assistant && $0.author == author }) {
                    messages[index].ui = component
                } else {
                    pendingUI[author] = component
                }
            }
        case "error":
            errorMessage = event.message ?? "对话失败"
        default:
            break
        }
    }

    private func ensureAssistant(author: String) -> Int {
        if let index = messages.lastIndex(where: { $0.role == .assistant && $0.author == author && $0.streaming }) {
            return index
        }
        var message = ChatMessage(role: .assistant, author: author, content: "", streaming: true)
        message.ui = pendingUI.removeValue(forKey: author)
        messages.append(message)
        return messages.count - 1
    }

    private func ensureTraceMessage() -> Int {
        if let id = traceMessageId,
           let index = messages.lastIndex(where: { $0.id == id }) {
            return index
        }
        let message = ChatMessage(
            role: .trace,
            author: "system",
            content: "",
            streaming: true
        )
        traceMessageId = message.id
        messages.append(message)
        return messages.count - 1
    }

    private func pushTrace(_ step: TraceStep) {
        let index = ensureTraceMessage()
        messages[index].trace.append(step)
    }

    private func pushReasoning(_ text: String) {
        let content = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !content.isEmpty else { return }
        let index = ensureTraceMessage()
        if let last = messages[index].trace.indices.last,
           messages[index].trace[last].kind == .thinking {
            let existing = messages[index].trace[last].detail
            messages[index].trace[last].detail = existing.isEmpty
                ? content : existing + "\n\n" + content
        } else {
            var step = TraceStep(id: UUID().uuidString, kind: .thinking)
            step.detail = content
            step.status = .done
            messages[index].trace.append(step)
        }
    }

    private func finishTrace(
        callId: String,
        name: String,
        status: String,
        summary: String
    ) {
        let index = ensureTraceMessage()
        let stepStatus: TraceStep.Status = status == "error" ? .error : .done
        if let stepIndex = messages[index].trace.firstIndex(where: { step in
            step.kind == .tool && step.status == .running &&
                (callId.isEmpty ? step.name == name : step.id == callId)
        }) {
            messages[index].trace[stepIndex].status = stepStatus
            messages[index].trace[stepIndex].summary = summary
        } else {
            var step = TraceStep(
                id: callId.isEmpty ? UUID().uuidString : callId,
                kind: .tool
            )
            step.name = name
            step.summary = summary
            step.status = stepStatus
            messages[index].trace.append(step)
        }
    }

    private func finishStreamingMessages() {
        for index in messages.indices {
            if messages[index].streaming {
                messages[index].streaming = false
            }
            if messages[index].role == .trace {
                for stepIndex in messages[index].trace.indices
                where messages[index].trace[stepIndex].status == .running {
                    messages[index].trace[stepIndex].status = .done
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
