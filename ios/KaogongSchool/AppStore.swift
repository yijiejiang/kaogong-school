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
            errorMessage = error.localizedDescription
        }
    }

    func loadSessions() async {
        do {
            sessions = try await APIClient.shared.sessions()
        } catch {
            errorMessage = error.localizedDescription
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
            errorMessage = error.localizedDescription
        }
    }

    func open(session: SessionSummary) async {
        guard !isStreaming else { return }
        activeSessionId = session.id
        do {
            messages = try await APIClient.shared.messages(sessionId: session.id)
            activeAuthor = messages.last(where: { $0.role == .assistant })?.author ?? "counselor"
        } catch {
            errorMessage = error.localizedDescription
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

    func send(_ text: String, attemptId: String?, continueWith: String? = nil) {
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
        activeAuthor = "counselor"

        streamTask = Task {
            do {
                let stream = await APIClient.shared.streamChat(
                    message: trimmed,
                    sessionId: activeSessionId,
                    attemptId: attemptId ?? activeAttemptId,
                    continueWith: continueWith
                )
                for try await event in stream {
                    handle(event)
                }
            } catch {
                if !Task.isCancelled {
                    errorMessage = error.localizedDescription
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

    static func agentName(_ key: String) -> String {
        switch key {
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
