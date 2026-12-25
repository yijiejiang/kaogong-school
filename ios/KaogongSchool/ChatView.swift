import AVFoundation
import SwiftUI
import UIKit
import UniformTypeIdentifiers

final class SpeechReader: NSObject, ObservableObject, AVSpeechSynthesizerDelegate {
    @Published var speakingId: String?
    private var synthesizer: AVSpeechSynthesizer?

    private func engine() -> AVSpeechSynthesizer {
        if let synthesizer {
            return synthesizer
        }
        let created = AVSpeechSynthesizer()
        created.delegate = self
        synthesizer = created
        return created
    }

    func toggle(id: String, text: String) {
        let synthesizer = engine()
        if speakingId == id {
            synthesizer.stopSpeaking(at: .immediate)
            speakingId = nil
            return
        }
        synthesizer.stopSpeaking(at: .immediate)
        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = AVSpeechSynthesisVoice(language: "zh-CN")
        utterance.rate = 0.5
        speakingId = id
        synthesizer.speak(utterance)
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        speakingId = nil
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) {
        speakingId = nil
    }
}

@MainActor
final class VoiceRecorder: NSObject, ObservableObject {
    @Published var isRecording = false
    @Published var isTranscribing = false
    @Published var error: String?

    private var recorder: AVAudioRecorder?
    private var fileURL: URL?

    func start() async {
        error = nil
        let granted = await withCheckedContinuation { continuation in
            AVAudioApplication.requestRecordPermission { allowed in
                continuation.resume(returning: allowed)
            }
        }
        guard granted else {
            error = "没有麦克风权限，请到系统设置里允许考公私塾使用麦克风。"
            return
        }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .default)
            try session.setActive(true)
            let url = FileManager.default.temporaryDirectory
                .appendingPathComponent("voice-\(UUID().uuidString).m4a")
            let settings: [String: Any] = [
                AVFormatIDKey: Int(kAudioFormatMPEG4AAC),
                AVSampleRateKey: 16000,
                AVNumberOfChannelsKey: 1,
                AVEncoderAudioQualityKey: AVAudioQuality.high.rawValue,
            ]
            let recorder = try AVAudioRecorder(url: url, settings: settings)
            recorder.record()
            self.recorder = recorder
            fileURL = url
            isRecording = true
        } catch {
            self.error = "无法开始录音：\(error.localizedDescription)"
        }
    }

    func stop() -> URL? {
        recorder?.stop()
        recorder = nil
        isRecording = false
        try? AVAudioSession.sharedInstance().setActive(
            false,
            options: .notifyOthersOnDeactivation
        )
        let url = fileURL
        fileURL = nil
        return url
    }

    func cancel() {
        recorder?.stop()
        recorder = nil
        isRecording = false
        if let url = fileURL {
            try? FileManager.default.removeItem(at: url)
        }
        fileURL = nil
        try? AVAudioSession.sharedInstance().setActive(
            false,
            options: .notifyOthersOnDeactivation
        )
    }
}

struct ChatView: View {
    @EnvironmentObject private var store: AppStore
    @StateObject private var speech = SpeechReader()
    @StateObject private var voice = VoiceRecorder()
    @State private var input = ""
    @State private var quote: ChatQuote?
    @State private var useHarness = false
    @State private var showSessions = false
    @State private var showImporter = false
    @State private var uploading = false
    @State private var uploadError: String?
    @State private var voiceError: String?
    @State private var mentions: [MaterialItem] = []
    @State private var showMentionPicker = false
    @State private var mentionPickerQuery = ""
    @State private var suppressedMentionPosition: Int?

    private let quickPrompts = [
        "我最近学得怎么样？帮我看看学情。",
        "帮我出一套资料分析小卷。",
        "根据我目前的情况，帮我安排本周的学习计划。",
        "资料分析速算技巧有哪些？",
    ]

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                header
                    .onChange(of: store.pendingQuestion) { _, question in
                        guard let question, !question.isEmpty else { return }
                        store.pendingQuestion = nil
                        store.send(question, attemptId: store.activeAttemptId)
                    }
                if let error = store.errorMessage {
                    Text(error)
                        .font(.caption)
                        .foregroundStyle(Color.red)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal)
                        .padding(.vertical, 6)
                        .background(Color.red.opacity(0.08))
                }
                messages
                inputBar
                    .sheet(isPresented: $showMentionPicker, onDismiss: {
                        suppressedMentionPosition = trailingMentionOffset(input)
                    }) {
                        MaterialMentionPicker(query: $mentionPickerQuery) { item in
                            applyMention(item)
                        }
                    }
            }
            .onChange(of: store.activeSessionId) { _, _ in
                useHarness = false
                quote = nil
            }
            .background(Theme.background.ignoresSafeArea())
            .navigationTitle("考公私塾")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button {
                        showSessions = true
                    } label: {
                        Image(systemName: "list.bullet")
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        store.newChat()
                        quote = nil
                    } label: {
                        Image(systemName: "square.and.pencil")
                    }
                }
            }
            .sheet(isPresented: $showSessions) {
                SessionsSheet()
                    .environmentObject(store)
            }
            .fileImporter(
                isPresented: $showImporter,
                allowedContentTypes: [.pdf, .plainText, .image, .audio, .movie, .data],
                allowsMultipleSelection: false
            ) { result in
                switch result {
                case .success(let urls):
                    if let url = urls.first { Task { await upload(url) } }
                case .failure(let failure):
                    uploadError = failure.localizedDescription
                }
            }
            .alert("上传失败", isPresented: Binding(
                get: { uploadError != nil },
                set: { if !$0 { uploadError = nil } }
            )) {
                Button("好", role: .cancel) {}
            } message: {
                Text(uploadError ?? "")
            }
            .alert("语音输入失败", isPresented: Binding(
                get: { voiceError != nil },
                set: { if !$0 { voiceError = nil } }
            )) {
                Button("好", role: .cancel) {}
            } message: {
                Text(voiceError ?? "")
            }
            .onDisappear {
                if voice.isRecording {
                    voice.cancel()
                }
            }
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            ZStack {
                Circle().fill(Theme.accentSoft)
                Text(String(AppStore.agentName(store.activeAuthor).prefix(1)))
                    .font(.subheadline.bold())
                    .foregroundStyle(Theme.accent)
            }
            .frame(width: 38, height: 38)

            VStack(alignment: .leading, spacing: 2) {
                Text(AppStore.agentName(store.activeAuthor))
                    .font(.subheadline.bold())
                Text("辅导员主入口，会自动转接给合适的老师")
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
            }
            Spacer()
            if let settings = store.settings {
                Text(settings.profile.name)
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
                if settings.server.mockMode {
                    Text("演示")
                        .font(.caption2.bold())
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(Theme.accentSoft)
                        .foregroundStyle(Theme.accent)
                        .clipShape(Capsule())
                }
            }
            NavigationLink {
                NotificationsView()
            } label: {
                Image(systemName: "bell")
                    .font(.subheadline)
                    .foregroundStyle(Theme.muted)
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(Theme.paper)
        .overlay(alignment: .bottom) {
            Rectangle().fill(Theme.line).frame(height: 1)
        }
    }

    @State private var stickToBottom = true

    /// 最近一条专家回答的作者。辅导员默认就是入口，不需要续问按钮。
    private var lastSpecialist: String? {
        for message in store.messages.reversed() {
            guard message.role == .assistant, !message.content.isEmpty else { continue }
            if message.streaming { return nil }
            let author = message.author
            if author == "counselor" || author == "deepseek_harness" || author.isEmpty {
                return nil
            }
            return author
        }
        return nil
    }

    private var messages: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(spacing: 14) {
                    if store.messages.isEmpty {
                        emptyState
                    }
                    ForEach(store.messages) { message in
                        MessageRow(
                            message: message,
                            speech: speech,
                            sessionId: store.activeSessionId ?? "",
                            onQuote: { next in quote = next },
                            onJumpQuote: { target in
                                if let id = jumpTarget(for: target, in: store.messages) {
                                    withAnimation { proxy.scrollTo(id, anchor: .center) }
                                }
                            }
                        )
                            .id(message.id)
                    }
                    if let teacher = lastSpecialist {
                        HStack {
                            Spacer()
                            Button {
                                store.send("继续请教", continueWith: teacher)
                            } label: {
                                Text("继续问\(AppStore.agentName(teacher))")
                                    .font(.caption2)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 6)
                                    .background(Theme.paper)
                                    .foregroundStyle(Theme.muted)
                                    .overlay(Capsule().stroke(Theme.line))
                                    .clipShape(Capsule())
                            }
                            .buttonStyle(.plain)
                            Spacer()
                        }
                    }
                    Color.clear.frame(height: 1).id("bottom")
                }
                .padding(.horizontal)
                .padding(.vertical, 14)
            }
            // 用户手指一碰就停止自动跟随，这样往上翻历史不会被拽回来
            .simultaneousGesture(
                DragGesture(minimumDistance: 8)
                    .onChanged { value in
                        if value.translation.height > 0 { stickToBottom = false }
                    }
            )
            .onChange(of: store.messages.count) {
                stickToBottom = true
                withAnimation { proxy.scrollTo("bottom", anchor: .bottom) }
            }
            // 流式回答时只在用户本来就贴着底部时才跟随，
            // 否则往上翻历史会被一直拽回来
            .onChange(of: store.messages.last?.content.count) {
                guard stickToBottom else { return }
                proxy.scrollTo("bottom", anchor: .bottom)
            }
        }
    }

    private var emptyState: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("今天想学点什么？")
                .font(.title3.bold())
            Text("可以直接问学习方法、看学情、出小卷、排计划，或者上传资料后让我基于资料回答。")
                .font(.subheadline)
                .foregroundStyle(Theme.muted)

            ForEach(quickPrompts, id: \.self) { prompt in
                Button {
                    store.send(prompt)
                } label: {
                    HStack {
                        Text(prompt)
                            .font(.subheadline)
                            .multilineTextAlignment(.leading)
                        Spacer()
                        Image(systemName: "arrow.up.right")
                            .font(.caption)
                    }
                    .padding(12)
                    .background(Theme.paper)
                    .overlay(
                        RoundedRectangle(cornerRadius: 12).stroke(Theme.line)
                    )
                    .clipShape(RoundedRectangle(cornerRadius: 12))
                }
                .buttonStyle(.plain)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.top, 20)
    }

    private func jumpTarget(for target: ChatQuote, in messages: [ChatMessage]) -> String? {
        if !target.messageId.isEmpty,
           messages.contains(where: { $0.id == target.messageId }) {
            return target.messageId
        }
        let trimmed = target.excerpt.trimmingCharacters(in: .whitespacesAndNewlines)
        let probe = String(trimmed.prefix(120))
        guard !probe.isEmpty else { return nil }
        if let exact = messages.reversed().first(where: { $0.content.contains(probe) }) {
            return exact.id
        }
        return messages.reversed().first(where: { message in
            let content = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
            return !content.isEmpty && content.count <= 120 && probe.contains(content)
        })?.id
    }

    private var inputBar: some View {
        VStack(spacing: 6) {
            if let activeQuote = quote {
                HStack(alignment: .top, spacing: 6) {
                    Image(systemName: "quote.opening")
                        .font(.caption2)
                        .foregroundStyle(Color(red: 0.69, green: 0.51, blue: 0.27))
                        .padding(.top, 2)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("引用 \(quoteAuthorLabel(activeQuote.author)) · 针对这条内容追问")
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(Color(red: 0.54, green: 0.42, blue: 0.14))
                        Text(activeQuote.excerpt)
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                            .lineLimit(2)
                            .multilineTextAlignment(.leading)
                    }
                    Spacer(minLength: 0)
                    Button {
                        quote = nil
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.caption)
                            .foregroundStyle(Theme.muted)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("取消引用")
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 8)
                .background(Color(red: 1.0, green: 0.98, blue: 0.94))
                .overlay(
                    RoundedRectangle(cornerRadius: 12).stroke(
                        Color(red: 0.89, green: 0.84, blue: 0.76)
                    )
                )
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .padding(.horizontal)
            }

            HStack(spacing: 8) {
                Button {
                    mentionPickerQuery = ""
                    suppressedMentionPosition = nil
                    showMentionPicker = true
                } label: {
                    Text(mentions.isEmpty ? "@资料" : "@资料 \(mentions.count)")
                        .font(.caption.weight(.semibold))
                        .padding(.horizontal, 10)
                        .frame(minHeight: 32)
                        .foregroundStyle(mentions.isEmpty ? Theme.muted : Theme.accent)
                        .background(
                            mentions.isEmpty ? Theme.background : Theme.accentSoft,
                            in: Capsule()
                        )
                }
                .buttonStyle(.plain)
                .accessibilityHint("选择要引用的资料，提问时按需检索资料内容")

                Button {
                    useHarness.toggle()
                } label: {
                    Text(useHarness ? "已选 @DeepSeek Harness" : "@DeepSeek Harness")
                        .font(.caption.weight(.semibold))
                        .padding(.horizontal, 10)
                        .frame(minHeight: 32)
                        .foregroundStyle(useHarness ? Theme.onAccent : Theme.muted)
                        .background(useHarness ? Theme.accent : Theme.background, in: Capsule())
                }
                .buttonStyle(.plain)
                .disabled(store.isStreaming)
                .accessibilityAddTraits(useHarness ? .isSelected : [])
                .accessibilityHint("将下一条消息和相关业务数据交给 DeepSeek Harness")

                Spacer(minLength: 0)
            }
            .padding(.horizontal)

            if !mentions.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(mentions) { item in
                            HStack(spacing: 4) {
                                Text("@\(item.title)")
                                    .font(.caption2)
                                    .lineLimit(1)
                                Button {
                                    removeMention(item)
                                } label: {
                                    Image(systemName: "xmark.circle.fill")
                                        .font(.caption2)
                                        .foregroundStyle(Theme.muted)
                                }
                                .buttonStyle(.plain)
                                .accessibilityLabel("移除 \(item.title)")
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(Theme.paper, in: Capsule())
                            .overlay(Capsule().stroke(Theme.line))
                        }
                    }
                    .padding(.horizontal)
                }
            }

            if voice.isRecording {
                HStack(spacing: 6) {
                    Circle()
                        .fill(Color.red)
                        .frame(width: 6, height: 6)
                    Text("正在录音，再点一次麦克风结束")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                    Spacer()
                }
                .padding(.horizontal)
            }

            HStack(alignment: .bottom, spacing: 8) {
                Button {
                    showImporter = true
                } label: {
                    Group {
                        if uploading {
                            ProgressView()
                        } else {
                            Image(systemName: "paperclip")
                        }
                    }
                    .frame(width: 36, height: 40)
                    .foregroundStyle(Theme.muted)
                }
                .disabled(uploading)

                Button {
                    Task { await toggleVoice() }
                } label: {
                    Group {
                        if voice.isTranscribing {
                            ProgressView()
                        } else {
                            Image(
                                systemName: voice.isRecording
                                    ? "stop.circle.fill" : "mic"
                            )
                        }
                    }
                    .frame(width: 36, height: 40)
                    .foregroundStyle(
                        voice.isRecording ? Color.red : Theme.muted
                    )
                }
                .disabled(voice.isTranscribing)

                TextField(
                    useHarness ? "交给 DeepSeek Harness 的问题…" : "问辅导员，或者输入 @ 引用资料…",
                    text: $input, axis: .vertical
                )
                    .lineLimit(1...4)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 10)
                    .background(Theme.paper)
                    .clipShape(RoundedRectangle(cornerRadius: 16))
                    .overlay(
                        RoundedRectangle(cornerRadius: 16).stroke(Theme.line)
                    )
                    .onChange(of: input) { _, newValue in
                        handleInputChange(newValue)
                    }

                if store.isStreaming {
                    Button {
                        store.stop()
                    } label: {
                        Image(systemName: "stop.fill")
                            .frame(width: 40, height: 40)
                            .background(Theme.solid)
                            .foregroundStyle(Theme.onSolid)
                            .clipShape(RoundedRectangle(cornerRadius: 14))
                    }
                } else {
                    Button {
                        let text = input
                        let activeMentions = mentions.filter { text.contains("@\($0.title)") }
                        let activeQuote = quote
                        input = ""
                        mentions = []
                        quote = nil
                        suppressedMentionPosition = nil
                        mentionPickerQuery = ""
                        store.send(
                            text,
                            attemptId: nil,
                            useHarness: useHarness,
                            materialIds: activeMentions.map(\.id),
                            quote: activeQuote
                        )
                        useHarness = false
                    } label: {
                        Image(systemName: "arrow.up")
                            .frame(width: 40, height: 40)
                            .background(
                                input.trimmingCharacters(in: .whitespaces).isEmpty
                                    ? Theme.line : Theme.accent
                            )
                            .foregroundStyle(
                                input.trimmingCharacters(in: .whitespaces).isEmpty
                                    ? Theme.muted : Theme.onAccent
                            )
                            .clipShape(RoundedRectangle(cornerRadius: 14))
                    }
                    .disabled(input.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 8)
        }
        .background(Theme.paper)
    }

    private func trailingMentionRange(_ text: String) -> Range<String.Index>? {
        guard let at = text.lastIndex(of: "@") else { return nil }
        let tail = text[text.index(after: at)...]
        guard !tail.contains(where: { $0.isWhitespace }) else { return nil }
        return at..<text.endIndex
    }

    private func trailingMentionOffset(_ text: String) -> Int? {
        guard let range = trailingMentionRange(text) else { return nil }
        return text.distance(from: text.startIndex, to: range.lowerBound)
    }

    private func handleInputChange(_ text: String) {
        guard let range = trailingMentionRange(text) else {
            suppressedMentionPosition = nil
            return
        }
        let position = text.distance(from: text.startIndex, to: range.lowerBound)
        if position == suppressedMentionPosition { return }
        suppressedMentionPosition = nil
        mentionPickerQuery = String(text[range].dropFirst())
        if !showMentionPicker {
            showMentionPicker = true
        }
    }

    private func applyMention(_ item: MaterialItem) {
        if let range = trailingMentionRange(input) {
            input.replaceSubrange(range, with: "@\(item.title) ")
        } else {
            let prefix = input.isEmpty || input.hasSuffix(" ") || input.hasSuffix("\n") ? "" : " "
            input += "\(prefix)@\(item.title) "
        }
        if !mentions.contains(where: { $0.id == item.id }) {
            mentions.append(item)
        }
        suppressedMentionPosition = nil
        mentionPickerQuery = ""
    }

    private func removeMention(_ item: MaterialItem) {
        mentions.removeAll { $0.id == item.id }
        let token = "@\(item.title)"
        input = input
            .replacingOccurrences(of: "\(token) ", with: "")
            .replacingOccurrences(of: token, with: "")
    }

    private func toggleVoice() async {
        if voice.isRecording {
            guard let url = voice.stop() else { return }
            voice.isTranscribing = true
            defer {
                voice.isTranscribing = false
                try? FileManager.default.removeItem(at: url)
            }
            do {
                let data = try Data(contentsOf: url)
                let text = try await APIClient.shared.transcribeAudio(
                    data: data,
                    filename: url.lastPathComponent,
                    mimeType: "audio/m4a"
                )
                guard !text.isEmpty else {
                    voiceError = "没有识别到语音内容，再说一次试试。"
                    return
                }
                input = input.isEmpty ? text : "\(input) \(text)"
            } catch {
                voiceError = AppStore.friendlyError(error)
            }
        } else {
            await voice.start()
            if let error = voice.error {
                voiceError = error
            }
        }
    }

    private func upload(_ url: URL) async {
        uploading = true
        defer { uploading = false }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        do {
            let data = try Data(contentsOf: url)
            let type = UTType(filenameExtension: url.pathExtension)
            let material = try await APIClient.shared.uploadMaterial(
                data: data,
                filename: url.lastPathComponent,
                mimeType: type?.preferredMIMEType ?? "application/octet-stream"
            )
            store.send("我上传了资料《\(material.title)》，请资料搜集老师帮我确认入库结果。")
        } catch {
            uploadError = error.localizedDescription
        }
    }
}

@MainActor
private func quoteAuthorLabel(_ author: String) -> String {
    if author.isEmpty { return "之前的回答" }
    if author == "user" { return "我" }
    return AppStore.agentName(author)
}

private func quoteExcerpt(_ text: String, limit: Int = 1000) -> String {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard trimmed.count > limit else { return trimmed }
    return String(trimmed.prefix(limit)).trimmingCharacters(in: .whitespacesAndNewlines) + "…"
}

private struct QuoteCardView: View {
    let quote: ChatQuote
    let onTap: () -> Void

    var body: some View {
        Button(action: onTap) {
            HStack(alignment: .top, spacing: 6) {
                Image(systemName: "quote.opening")
                    .font(.caption2)
                    .foregroundStyle(Color(red: 0.69, green: 0.51, blue: 0.27))
                    .padding(.top, 2)
                VStack(alignment: .leading, spacing: 2) {
                    Text("引用 \(quoteAuthorLabel(quote.author))")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(Color(red: 0.54, green: 0.42, blue: 0.14))
                    Text(quote.excerpt)
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 9)
            .padding(.vertical, 6)
            .background(Color(red: 1.0, green: 0.98, blue: 0.94))
            .overlay(
                RoundedRectangle(cornerRadius: 10).stroke(
                    Color(red: 0.89, green: 0.84, blue: 0.76)
                )
            )
            .clipShape(RoundedRectangle(cornerRadius: 10))
        }
        .buttonStyle(.plain)
        .accessibilityHint("点击定位到原消息")
    }
}

private struct MessageRow: View {
    private enum FavoriteState: Equatable {
        case idle, saving, done, failed
    }

    let message: ChatMessage
    @ObservedObject var speech: SpeechReader
    let sessionId: String
    let onQuote: (ChatQuote) -> Void
    let onJumpQuote: (ChatQuote) -> Void
    @State private var favoriteState: FavoriteState = .idle
    @State private var copied = false

    var body: some View {
        switch message.role {
        case .trace:
            TraceCardView(message: message)
                .padding(.leading, 40)
        case .system:
            Text(message.content)
                .font(.caption2)
                .foregroundStyle(Theme.muted)
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(Theme.line.opacity(0.45))
                .clipShape(Capsule())
                .frame(maxWidth: .infinity)
        case .user:
            VStack(alignment: .trailing, spacing: 4) {
                if let quote = message.quote {
                    QuoteCardView(quote: quote) {
                        onJumpQuote(quote)
                    }
                }
                Text(message.content)
                    .font(.subheadline)
                    .foregroundStyle(Theme.onSolid)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(Theme.solid)
                    .clipShape(RoundedRectangle(cornerRadius: 16))
                if !message.content.isEmpty {
                    HStack(spacing: 10) {
                        Button {
                            copyMessage()
                        } label: {
                            Label(
                                copied ? "已复制" : "复制",
                                systemImage: copied ? "checkmark" : "doc.on.doc"
                            )
                            .font(.caption2)
                            .foregroundStyle(copied ? Theme.accent : Theme.muted)
                        }
                        .buttonStyle(.plain)
                        Button {
                            onQuote(ChatQuote(
                                messageId: message.id,
                                author: message.author,
                                excerpt: quoteExcerpt(message.content)
                            ))
                        } label: {
                            Label("引用", systemImage: "quote.opening")
                                .font(.caption2)
                                .foregroundStyle(Theme.muted)
                        }
                        .buttonStyle(.plain)
                        .accessibilityHint("引用这条消息，在后面接着问")
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .trailing)
        case .assistant:
            HStack(alignment: .top, spacing: 10) {
                ZStack {
                    Circle().fill(Theme.accentSoft)
                    Text(String(AppStore.agentName(message.author).prefix(1)))
                        .font(.caption.bold())
                        .foregroundStyle(Theme.accent)
                }
                .frame(width: 30, height: 30)

                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Text(AppStore.agentName(message.author))
                            .font(.caption2.bold())
                            .foregroundStyle(Theme.ink)
                        if message.streaming {
                            Text("正在输入…")
                                .font(.caption2)
                                .foregroundStyle(Theme.accent)
                        } else if !message.content.isEmpty {
                            Button {
                                speech.toggle(id: message.id, text: message.content)
                            } label: {
                                Label(
                                    speech.speakingId == message.id ? "停止" : "朗读",
                                    systemImage: speech.speakingId == message.id
                                        ? "speaker.slash" : "speaker.wave.2"
                                )
                                .font(.caption2)
                                .foregroundStyle(Theme.muted)
                            }
                            Button {
                                copyMessage()
                            } label: {
                                Label(
                                    copied ? "已复制" : "复制",
                                    systemImage: copied ? "checkmark" : "doc.on.doc"
                                )
                                .font(.caption2)
                                .foregroundStyle(copied ? Theme.accent : Theme.muted)
                            }
                            .buttonStyle(.plain)
                            .accessibilityHint("复制整条回答")
                            Button {
                                onQuote(ChatQuote(
                                    messageId: message.id,
                                    author: message.author,
                                    excerpt: quoteExcerpt(message.content)
                                ))
                            } label: {
                                Label("引用", systemImage: "quote.opening")
                                    .font(.caption2)
                                    .foregroundStyle(Theme.muted)
                            }
                            .buttonStyle(.plain)
                            .accessibilityHint("引用这条回答，在后面接着问")
                            Button {
                                Task { await favorite() }
                            } label: {
                                Label(
                                    favoriteLabel,
                                    systemImage: favoriteState == .done
                                        ? "bookmark.fill" : "bookmark"
                                )
                                .font(.caption2)
                                .foregroundStyle(
                                    favoriteState == .failed ? .red
                                        : favoriteState == .done ? Theme.accent : Theme.muted
                                )
                            }
                            .disabled(favoriteState == .saving || favoriteState == .done)
                        }
                    }

                    if message.content.isEmpty && message.streaming {
                        ProgressView()
                            .controlSize(.small)
                    } else if !message.content.isEmpty {
                        MarkdownText(content: message.content)
                            .padding(12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(Theme.paper)
                            .overlay(
                                RoundedRectangle(cornerRadius: 14).stroke(Theme.line)
                            )
                            .clipShape(RoundedRectangle(cornerRadius: 14))
                    }

                    if let ui = message.ui, ui.type == "exam_card" {
                        ExamCardView(ui: ui)
                    }
                }
            }
        }
    }

    private var favoriteLabel: String {
        switch favoriteState {
        case .idle: return "收藏知识"
        case .saving: return "收藏中"
        case .done: return "已收藏"
        case .failed: return "收藏失败"
        }
    }

    private func copyMessage() {
        guard !message.content.isEmpty else { return }
        UIPasteboard.general.string = message.content
        copied = true
        Task {
            try? await Task.sleep(for: .milliseconds(1500))
            copied = false
        }
    }

    private func favorite() async {
        guard !message.content.isEmpty, favoriteState != .saving else { return }
        favoriteState = .saving
        do {
            _ = try await APIClient.shared.createFavoriteKnowledge(
                content: message.content,
                source: "chat",
                author: message.author,
                sessionId: sessionId,
                messageId: message.id
            )
            favoriteState = .done
        } catch {
            favoriteState = .failed
        }
    }
}

private struct TraceCardView: View {
    let message: ChatMessage
    @State private var expanded = true

    private struct DisplayStep: Identifiable {
        let id: String
        let step: TraceStep
        let thinkingLabel: String
    }

    private var displaySteps: [DisplayStep] {
        let thinking = message.trace.filter { $0.kind == .thinking }
        guard thinking.count > 1, let latest = thinking.last else {
            return message.trace.map {
                DisplayStep(id: $0.id, step: $0, thinkingLabel: "思考过程")
            }
        }
        let older = thinking.dropLast()
        let combined = older
            .map { $0.detail.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
            .joined(separator: "\n\n————\n\n")
        var history = TraceStep(id: "thinking-history", kind: .thinking)
        history.detail = combined
        history.status = .done
        var inserted = false
        var result: [DisplayStep] = []
        for step in message.trace {
            if step.kind == .thinking {
                if step.id == latest.id {
                    result.append(DisplayStep(
                        id: step.id, step: step, thinkingLabel: "最新思考过程"
                    ))
                } else if !inserted {
                    inserted = true
                    result.append(DisplayStep(
                        id: history.id,
                        step: history,
                        thinkingLabel: "历史思考过程 · \(older.count) 段"
                    ))
                }
                continue
            }
            result.append(DisplayStep(
                id: step.id, step: step, thinkingLabel: "思考过程"
            ))
        }
        return result
    }

    private var traceTitle: String {
        let hasThinking = message.trace.contains { $0.kind == .thinking }
        let hasAction = message.trace.contains { $0.kind != .thinking }
        if hasThinking && hasAction { return "思考与执行过程" }
        if hasThinking { return "思考过程" }
        return "执行过程"
    }

    var body: some View {
        DisclosureGroup(isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(displaySteps) { item in
                    TraceStepRow(step: item.step, thinkingLabel: item.thinkingLabel)
                }
            }
            .padding(.top, 6)
        } label: {
            HStack(spacing: 6) {
                if message.streaming {
                    ProgressView().controlSize(.mini)
                } else {
                    Image(systemName: "checkmark.circle.fill")
                        .foregroundStyle(Theme.accent)
                }
                Text(traceTitle)
                    .font(.caption2.bold())
                let actionCount = message.trace.filter { $0.kind != .thinking }.count
                if actionCount > 0 {
                    Text("\(actionCount) 步")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }
            }
        }
        .padding(10)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .onChange(of: message.streaming) { _, streaming in
            if !streaming {
                expanded = false
            }
        }
    }
}

private struct TraceStepRow: View {
    let step: TraceStep
    var thinkingLabel: String = "思考过程"
    @State private var expanded = false

    private static let labels: [String: String] = [
        "web_search": "联网搜索",
        "read_web_page": "读取网页",
        "import_url": "导入网页",
        "search_materials": "检索资料库",
        "search_knowledge": "检索知识库",
        "search_material_chunks": "检索资料内容",
        "save_favorite_knowledge": "收藏知识",
        "list_materials": "查看资料",
        "reindex_material": "重新索引",
        "generate_exam": "生成试卷",
        "get_latest_attempt_report": "读取试卷报告",
        "get_study_snapshot": "读取学情",
        "generate_study_plan": "生成学习计划",
        "get_student_context": "读取学生画像",
        "list_skill_catalog": "查看技能目录",
        "find_skills": "查找技能",
        "get_skill_detail": "读取技能",
        "load_module_skills": "读取模块技能",
        "get_skill_overview": "查看技能掌握度",
        "get_knowledge_card": "查看知识卡片",
        "list_knowledge_tree": "查看知识树",
        "save_knowledge": "保存知识",
        "save_skill": "保存技能",
        "get_material_overview": "查看资料状态",
        "get_paper_set_detail": "查看套卷详情",
        "read_material_pages": "读取题本页面",
        "locate_answer_book_pages": "定位答案册页面",
        "read_answer_book_pages": "读取答案册页面",
        "read_answer_book_for_set": "读取套卷答案页",
        "save_paper_set_answers": "保存套卷答案",
        "list_review_questions": "查看待复核题",
        "get_question_detail": "查看题目详情",
        "lookup_question_answers": "查答案表",
        "review_question": "复核题目",
        "review_questions_batch": "批量复核题目",
        "repair_question_context": "补读作答条件",
        "save_question_context": "保存作答材料",
        "recrop_question": "重裁题图",
        "inspect_question_image": "检查题图",
        "reverify_paper_set": "重新复核套卷",
    ]

    private static let webTools: Set<String> = [
        "web_search", "read_web_page", "import_url",
    ]

    private static func pretty(_ text: String) -> String {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let data = trimmed.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data),
              JSONSerialization.isValidJSONObject(object),
              let pretty = try? JSONSerialization.data(
                  withJSONObject: object, options: [.prettyPrinted, .sortedKeys]
              ),
              let string = String(data: pretty, encoding: .utf8) else {
            return text
        }
        return string
    }

    var body: some View {
        if step.kind == .thinking {
            VStack(alignment: .leading, spacing: 0) {
                Button {
                    expanded.toggle()
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "sparkles")
                        Text(thinkingLabel).font(.caption2.bold())
                        Spacer(minLength: 4)
                        Image(systemName: "chevron.down")
                            .font(.system(size: 9, weight: .semibold))
                            .rotationEffect(.degrees(expanded ? 180 : 0))
                    }
                    .foregroundStyle(Theme.muted)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 6)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                if expanded {
                    Divider()
                    Group {
                        if step.detail.count > 500 {
                            ScrollView(.vertical) {
                                thinkingText
                            }
                            .frame(maxHeight: 200)
                        } else {
                            thinkingText
                        }
                    }
                    .padding(8)
                }
            }
            .background(Theme.paper)
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.line))
            .clipShape(RoundedRectangle(cornerRadius: 8))
        } else if step.kind == .transfer {
            HStack(alignment: .top, spacing: 6) {
                Image(systemName: "arrow.right")
                    .foregroundStyle(Theme.muted)
                Text("\(AppStore.agentName(step.from)) → \(AppStore.agentName(step.to))")
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
                Spacer(minLength: 4)
                statusIcon
            }
        } else {
            VStack(alignment: .leading, spacing: 0) {
                Button {
                    expanded.toggle()
                } label: {
                    HStack(spacing: 6) {
                        Image(
                            systemName: Self.webTools.contains(step.name)
                                ? "globe" : "wrench.and.screwdriver"
                        )
                        .foregroundStyle(Theme.muted)
                        Text(step.name.isEmpty ? "tool" : step.name)
                            .font(.system(.caption2, design: .monospaced).weight(.semibold))
                            .lineLimit(1)
                        if let label = Self.labels[step.name] {
                            Text(label)
                                .font(.caption2)
                                .foregroundStyle(Theme.muted)
                                .lineLimit(1)
                        }
                        Spacer(minLength: 4)
                        statusIcon
                        Image(systemName: "chevron.down")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(Theme.muted)
                            .rotationEffect(.degrees(expanded ? 180 : 0))
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 6)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                if expanded {
                    Divider()
                    VStack(alignment: .leading, spacing: 6) {
                        if !step.detail.isEmpty {
                            payloadBlock(
                                title: "参数", text: Self.pretty(step.detail), isError: false
                            )
                        }
                        if !step.summary.isEmpty {
                            payloadBlock(
                                title: step.status == .error ? "错误" : "结果",
                                text: Self.pretty(step.summary),
                                isError: step.status == .error
                            )
                        } else if step.status == .running {
                            Text("调用中…")
                                .font(.caption2)
                                .foregroundStyle(Theme.muted)
                        }
                    }
                    .padding(8)
                }
            }
            .background(Theme.paper)
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.line))
            .clipShape(RoundedRectangle(cornerRadius: 8))
        }
    }

    private var thinkingText: some View {
        Text(step.detail)
            .font(.caption2)
            .foregroundStyle(Theme.muted)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .textSelection(.enabled)
    }

    @ViewBuilder private func payloadBlock(
        title: String, text: String, isError: Bool
    ) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.caption2.weight(.semibold))
                .foregroundStyle(isError ? Color.red : Theme.muted)
            if text.count > 500 {
                ScrollView(.vertical) {
                    payloadText(text)
                }
                .frame(maxHeight: 160)
            } else {
                payloadText(text)
            }
        }
        .padding(6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.background)
        .clipShape(RoundedRectangle(cornerRadius: 6))
    }

    private func payloadText(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 10, design: .monospaced))
            .foregroundStyle(Theme.ink.opacity(0.85))
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private var statusIcon: some View {
        switch step.status {
        case .running:
            ProgressView().controlSize(.mini)
        case .done:
            Image(systemName: "checkmark")
                .font(.caption2)
                .foregroundStyle(Theme.accent)
        case .error:
            Image(systemName: "exclamationmark.circle")
                .font(.caption2)
                .foregroundStyle(.red)
        }
    }
}

private struct ExamCardView: View {
    let ui: UIComponent

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Image(systemName: "doc.text")
                    .foregroundStyle(Theme.accent)
                Text(ui.title ?? "试卷已生成")
                    .font(.subheadline.bold())
                Spacer()
                if let count = ui.aiGenerated, count > 0 {
                    Text("AI \(count) 题")
                        .font(.caption2)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Theme.accentSoft)
                        .clipShape(Capsule())
                }
            }
            Text(ui.subtitle ?? "去考试中心开始作答")
                .font(.caption)
                .foregroundStyle(Theme.muted)
            Text("打开「考试」标签即可开始；交卷后改卷老师会给出报告。")
                .font(.caption2)
                .foregroundStyle(Theme.muted)
        }
        .padding(12)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }
}

private struct SessionsSheet: View {
    @EnvironmentObject private var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var renamingSession: SessionSummary?
    @State private var renameTitle = ""

    private var activeSessions: [SessionSummary] {
        store.sessions.filter { !$0.archived }
    }

    private var archivedSessions: [SessionSummary] {
        store.sessions.filter { $0.archived }
    }

    var body: some View {
        NavigationStack {
            List {
                Button {
                    store.newChat()
                    dismiss()
                } label: {
                    Label("新对话", systemImage: "plus.circle.fill")
                }

                Section("最近对话") {
                    if activeSessions.isEmpty {
                        Text("没有进行中的对话")
                            .font(.caption)
                            .foregroundStyle(Theme.muted)
                    }
                    ForEach(activeSessions) { session in
                        sessionRow(session)
                    }
                }

                if !archivedSessions.isEmpty {
                    Section("已归档（\(archivedSessions.count)）") {
                        ForEach(archivedSessions) { session in
                            sessionRow(session)
                        }
                    }
                }
            }
            .listStyle(.insetGrouped)
            .themeScreenBackground()
            .navigationTitle("最近对话")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("关闭") { dismiss() }
                }
            }
            .alert(
                "重命名对话",
                isPresented: Binding(
                    get: { renamingSession != nil },
                    set: { if !$0 { renamingSession = nil } }
                )
            ) {
                TextField("对话标题", text: $renameTitle)
                Button("保存") {
                    guard let target = renamingSession else { return }
                    let next = renameTitle.trimmingCharacters(
                        in: .whitespacesAndNewlines
                    )
                    renamingSession = nil
                    if !next.isEmpty {
                        Task { await store.setSessionFlag(target, title: next) }
                    }
                }
                Button("取消", role: .cancel) { renamingSession = nil }
            }
        }
    }

    @ViewBuilder
    private func sessionRow(_ session: SessionSummary) -> some View {
        Button {
            Task {
                await store.open(session: session)
                dismiss()
            }
        } label: {
            HStack(spacing: 8) {
                Image(systemName: session.pinned ? "pin.fill" : "message")
                    .font(.caption)
                    .foregroundStyle(session.pinned ? Theme.accent : Theme.muted)
                VStack(alignment: .leading, spacing: 3) {
                    Text(session.title.isEmpty ? "新会话" : session.title)
                        .font(.subheadline)
                    Text(session.archived ? "已归档" : session.id)
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }
            }
        }
        .swipeActions(edge: .trailing, allowsFullSwipe: false) {
            if session.archived {
                Button {
                    Task { await store.setSessionFlag(session, archived: false) }
                } label: {
                    Label("取消归档", systemImage: "archivebox")
                }
                .tint(Theme.accent)
            } else {
                Button {
                    Task { await store.setSessionFlag(session, archived: true) }
                } label: {
                    Label("归档", systemImage: "archivebox")
                }
                .tint(.orange)
            }
        }
        .swipeActions(edge: .leading) {
            if !session.archived {
                Button {
                    Task {
                        await store.setSessionFlag(
                            session,
                            pinned: !session.pinned
                        )
                    }
                } label: {
                    Label(
                        session.pinned ? "取消置顶" : "置顶",
                        systemImage: session.pinned ? "pin.slash" : "pin"
                    )
                }
                .tint(Theme.accent)
            }
        }
        .contextMenu {
            Button {
                renameTitle = session.title.isEmpty ? "新会话" : session.title
                renamingSession = session
            } label: {
                Label("重命名", systemImage: "pencil")
            }
            if !session.archived {
                Button {
                    Task {
                        await store.setSessionFlag(
                            session,
                            pinned: !session.pinned
                        )
                    }
                } label: {
                    Label(
                        session.pinned ? "取消置顶" : "置顶",
                        systemImage: session.pinned ? "pin.slash" : "pin"
                    )
                }
            }
            Button {
                Task {
                    await store.setSessionFlag(
                        session,
                        archived: !session.archived
                    )
                }
            } label: {
                Label(
                    session.archived ? "取消归档" : "归档",
                    systemImage: "archivebox"
                )
            }
        }
    }
}

private struct MaterialMentionPicker: View {
    @Binding var query: String
    let onSelect: (MaterialItem) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var materials: [MaterialItem] = []
    @State private var loading = true
    @State private var error: String?

    private var filtered: [MaterialItem] {
        let key = query
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
            .replacingOccurrences(of: " ", with: "")
        guard !key.isEmpty else { return materials }
        return materials.filter {
            $0.title.lowercased().replacingOccurrences(of: " ", with: "").contains(key)
        }
    }

    var body: some View {
        NavigationStack {
            List {
                if loading {
                    HStack(spacing: 8) {
                        ProgressView()
                        Text("正在加载资料…")
                            .foregroundStyle(Theme.muted)
                    }
                } else if let error {
                    Text(error)
                        .foregroundStyle(.red)
                } else if filtered.isEmpty {
                    Text(materials.isEmpty ? "资料库还是空的" : "没有匹配的资料，换个关键词试试")
                        .foregroundStyle(Theme.muted)
                } else {
                    ForEach(filtered) { item in
                        Button {
                            onSelect(item)
                            dismiss()
                        } label: {
                            HStack(spacing: 8) {
                                Text(item.title)
                                    .lineLimit(1)
                                    .multilineTextAlignment(.leading)
                                Spacer()
                                Text(statusText(item.status))
                                    .font(.caption2)
                                    .foregroundStyle(Theme.muted)
                            }
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            .listStyle(.insetGrouped)
            .themeScreenBackground()
            .navigationTitle("引用资料")
            .navigationBarTitleDisplayMode(.inline)
            .searchable(
                text: $query,
                placement: .navigationBarDrawer(displayMode: .always),
                prompt: "搜索资料标题"
            )
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
            }
            .task {
                do {
                    materials = try await APIClient.shared.materials()
                } catch {
                    self.error = AppStore.friendlyError(error)
                }
                loading = false
            }
        }
        .presentationDetents([.medium, .large])
    }

    private func statusText(_ status: String) -> String {
        switch status {
        case "ready": return "已就绪"
        case "failed": return "失败"
        case "pending": return "等待中"
        case "processing": return "处理中"
        default: return status
        }
    }
}
