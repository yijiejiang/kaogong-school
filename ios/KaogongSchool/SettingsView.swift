import Foundation
import SwiftUI

struct SettingsView: View {
    @EnvironmentObject private var store: AppStore
    @AppStorage("apiBaseURL") private var apiBaseURL = "http://127.0.0.1:8000"
    @AppStorage("userId") private var userId = "local-user"

    @State private var profile = SettingsBundle.Profile(
        name: "同学",
        targetExam: "国考",
        examDate: "",
        dailyMinutes: 120
    )
    @State private var llmApiBase = ""
    @State private var defaultModel = ""
    @State private var embeddingModel = ""
    @State private var embeddingApiBase = ""
    @State private var embeddingApiKey = ""
    @State private var embeddingKeySet = false
    @State private var asrModel = ""
    @State private var asrApiBase = ""
    @State private var asrApiKey = ""
    @State private var asrKeySet = false
    @State private var visionModel = ""
    @State private var visionApiBase = ""
    @State private var visionApiKey = ""
    @State private var visionKeySet = false
    @State private var deepseekApiBase = ""
    @State private var deepseekApiKey = ""
    @State private var deepseekKeySet = false
    @State private var dshApiBase = ""
    @State private var dshApiKey = ""
    @State private var dshKeySet = false
    @State private var dshModel = ""
    @State private var dshModelOptions: [String] = []
    @State private var dshModelLoading = false
    @State private var inputPrice = 0.0
    @State private var outputPrice = 0.0
    @State private var apiKey = ""
    @State private var apiKeySet = false
    @State private var roles: [String: SettingsBundle.RoleConfig] = [:]
    @State private var clearedRoles: Set<String> = []
    @State private var modelOptions: [String] = []
    @State private var modelLoading = false
    @State private var showScanner = false
    @State private var showLLMAdvanced = false
    @State private var loaded = false
    @State private var connectionState: ConnectionState = .checking
    @State private var history: [ConnectionRecord] = []
    @State private var server: SettingsBundle.Server?
    @State private var loading = true
    @State private var saving = false
    @State private var notice: String?
    @State private var noticeIsError = false
    @State private var singleAssistant = true
    @State private var savingChatMode = false
    @State private var testingKey: String?
    @State private var testScope = ""
    @State private var testMessage = ""
    @State private var testOK = true

    private let targets = ["国考", "省考", "事业单位", "选调生", "其他"]
    private let llmPresets: [(label: String, base: String)] = [
        ("OpenDesign / AMR", "https://amr-link.open-design.ai/v1"),
        ("OpenAI", "https://api.openai.com/v1"),
        ("DeepSeek", "https://api.deepseek.com/v1"),
        ("OpenCode Go（订阅制）", "https://opencode.ai/inference/go/openai/v1"),
        ("硅基流动 SiliconFlow", "https://api.siliconflow.cn/v1"),
        ("Moonshot Kimi", "https://api.moonshot.cn/v1"),
        ("智谱 GLM", "https://open.bigmodel.cn/api/paas/v4"),
        ("通义千问 DashScope", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        ("OpenRouter", "https://openrouter.ai/api/v1"),
        ("Ollama 本地", "http://localhost:11434/v1"),
        ("LM Studio 本地", "http://localhost:1234/v1"),
    ]
    private let dshPresets: [(label: String, base: String)] = [
        ("自定义 / 留空沿用 DeepSeek 官方", ""),
        ("DeepSeek 官方", "https://api.deepseek.com"),
        ("OpenCode Go（订阅制）", "https://opencode.ai/inference/go/openai/v1"),
    ]
    private let roleKeys = [
        "counselor",
        "supervisor",
        "examiner",
        "collector",
        "organizer",
        "knowledge",
        "grader",
        "tutor",
        "web_exam",
        "question",
        "video",
        "deck",
    ]

    private var emptyRole: SettingsBundle.RoleConfig {
        SettingsBundle.RoleConfig(
            model: "",
            temperature: 0.3,
            maxTokens: 0,
            topP: 0,
            apiBase: "",
            apiKey: "",
            apiKeySet: false
        )
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("连接") {
                    TextField("后端 Base URL", text: $apiBaseURL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    TextField("学习者 ID", text: $userId)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .onSubmit {
                            Task { await load() }
                        }
                    HStack(spacing: 8) {
                        Circle()
                            .fill(connectionState.color)
                            .frame(width: 8, height: 8)
                        Text(connectionState.title)
                            .font(.subheadline)
                        Spacer()
                        if case .connected(let latency) = connectionState {
                            Text("\(latency) ms")
                                .font(.caption)
                                .foregroundStyle(Theme.muted)
                        }
                    }
                    if case .failed(let message) = connectionState {
                        Text(message)
                            .font(.caption2)
                            .foregroundStyle(.red)
                            .lineLimit(2)
                    }
                    Button {
                        Task { await load() }
                    } label: {
                        Label("重新检测连接", systemImage: "waveform.path.ecg")
                    }
                    .disabled(loading)
                    Button {
                        showScanner = true
                    } label: {
                        Label("扫码连接后端", systemImage: "qrcode.viewfinder")
                    }
                    LabeledContent("当前后端", value: apiBaseURL)
                    if let server {
                        LabeledContent("后端状态", value: server.mockMode ? "本地演示模式" : "真实模型")
                        LabeledContent("数据库", value: server.database)
                    }
                }

                if !history.isEmpty {
                    Section("连接历史") {
                        ForEach(history) { record in
                            Button {
                                use(record)
                            } label: {
                                HStack(spacing: 10) {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(record.displayName)
                                            .font(.subheadline)
                                            .foregroundStyle(Theme.ink)
                                        Text(record.detail)
                                            .font(.caption2)
                                            .foregroundStyle(Theme.muted)
                                            .lineLimit(1)
                                    }
                                    Spacer()
                                    if record.url == apiBaseURL
                                        && record.userId == userId {
                                        Image(systemName: "checkmark.circle.fill")
                                            .foregroundStyle(Theme.accent)
                                    }
                                }
                            }
                            .swipeActions {
                                Button("删除", role: .destructive) {
                                    history = ConnectionHistory.remove(
                                        id: record.id
                                    )
                                }
                            }
                        }
                    }
                }

                Section("对话模式") {
                    Toggle(
                        "单助手试点",
                        isOn: Binding(
                            get: { singleAssistant },
                            set: { next in
                                singleAssistant = next
                                Task { await saveChatMode(next) }
                            }
                        )
                    )
                    .disabled(savingChatMode || !loaded)
                    Text("开启后主助手直接处理学情、答卷和技能问题；关闭后恢复辅导员分派。切换会自动保存，下一条消息生效。")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }

                Section("学习档案") {
                    TextField("称呼", text: $profile.name)
                    Picker("目标考试", selection: $profile.targetExam) {
                        ForEach(targets, id: \.self) { item in
                            Text(item).tag(item)
                        }
                    }
                    TextField("考试日期（YYYY-MM-DD）", text: $profile.examDate)
                        .keyboardType(.numbersAndPunctuation)
                    Stepper(
                        "每天 \(profile.dailyMinutes) 分钟",
                        value: $profile.dailyMinutes,
                        in: 15...720,
                        step: 15
                    )
                }

                Section("模型") {
                    LabeledContent(
                        "配置状态",
                        value: server?.llmConfigured == true
                            ? "已由服务端配置" : "未配置"
                    )
                    if !defaultModel.isEmpty {
                        LabeledContent("默认模型", value: defaultModel)
                    }
                    Text("模型由后端统一配置，网页端修改后所有客户端自动生效。")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                    Button(
                        showLLMAdvanced
                            ? "收起高级模型配置"
                            : "高级：修改服务端模型配置"
                    ) {
                        withAnimation { showLLMAdvanced.toggle() }
                    }
                    HStack {
                        Button {
                            Task { await runTest(key: "global", role: nil, kind: nil, label: "全局默认") }
                        } label: {
                            Label(
                                testingKey == "global" ? "测试中…" : "测试连接",
                                systemImage: "bolt"
                            )
                        }
                        .disabled(testingKey != nil)
                    }
                    if !testMessage.isEmpty, testScope == "global" {
                        Text(testMessage)
                            .font(.caption)
                            .foregroundStyle(testOK ? Theme.accent : .red)
                    }

                    if showLLMAdvanced {
                    Menu("填充供应商预设") {
                        ForEach(llmPresets, id: \.label) { preset in
                            Button(preset.label) {
                                llmApiBase = preset.base
                            }
                        }
                    }
                    TextField("LLM Base URL（供应商）", text: $llmApiBase)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    TextField("默认模型", text: $defaultModel)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    HStack {
                        Button {
                            Task { await fetchModels() }
                        } label: {
                            Label(
                                modelLoading ? "获取中…" : "获取模型",
                                systemImage: "arrow.clockwise"
                            )
                        }
                        .disabled(modelLoading)
                        if !modelOptions.isEmpty {
                            Menu("从列表选择") {
                                ForEach(modelOptions, id: \.self) { model in
                                    Button(model) { defaultModel = model }
                                }
                            }
                        }
                    }
                    SecureField(
                        apiKeySet ? "已配置，留空保持不变" : "API Key",
                        text: $apiKey
                    )
                    TextField("Embedding 模型（可选）", text: $embeddingModel)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    TextField("Embedding Base URL（可选）", text: $embeddingApiBase)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    SecureField(
                        embeddingKeySet ? "Embedding Key 已配置" : "Embedding API Key（可选）",
                        text: $embeddingApiKey
                    )
                    TextField("语音转写模型（可选）", text: $asrModel)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    TextField("语音转写 Base URL（可选）", text: $asrApiBase)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    SecureField(
                        asrKeySet ? "语音 Key 已配置" : "语音转写 API Key（可选）",
                        text: $asrApiKey
                    )
                    TextField("多模态模型（纸卷批改，可选）", text: $visionModel)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    TextField("多模态 Base URL（可选）", text: $visionApiBase)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    SecureField(
                        visionKeySet ? "多模态 Key 已配置" : "多模态 API Key（可选）",
                        text: $visionApiKey
                    )
                    Text("纸卷批改需要一个支持图片输入的模型，例如 deepseek-flash 或 gpt-4o。")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                    Button {
                        Task { await runTest(key: "vision", role: nil, kind: "vision", label: "多模态模型") }
                    } label: {
                        Label(
                            testingKey == "vision" ? "测试中…" : "测试识图",
                            systemImage: "eye"
                        )
                    }
                    .disabled(testingKey != nil)
                    if !testMessage.isEmpty, testScope == "vision" {
                        Text(testMessage)
                            .font(.caption)
                            .foregroundStyle(testOK ? Theme.accent : .red)
                    }
                    TextField("DeepSeek 官方 Base URL（可选）", text: $deepseekApiBase)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    SecureField(
                        deepseekKeySet ? "DeepSeek Key 已配置" : "DeepSeek 官方 API Key（可选）",
                        text: $deepseekApiKey
                    )
                    Text("DeepSeek 官方 Key 只用于联网搜索、扫描 PDF OCR 和短音频转写，不影响聊天模型。")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                    HStack {
                        Text("输入价 / 百万 token")
                        Spacer()
                        TextField("0", value: $inputPrice, format: .number)
                            .keyboardType(.decimalPad)
                            .multilineTextAlignment(.trailing)
                            .frame(width: 80)
                    }
                    HStack {
                        Text("输出价 / 百万 token")
                        Spacer()
                        TextField("0", value: $outputPrice, format: .number)
                            .keyboardType(.decimalPad)
                            .multilineTextAlignment(.trailing)
                            .frame(width: 80)
                    }
                    }
                }

                if showLLMAdvanced {
                    Section("DeepSeek Harness（DSH）") {
                        Menu("DSH 平台预设") {
                            ForEach(dshPresets, id: \.label) { preset in
                                Button(preset.label) {
                                    dshApiBase = preset.base
                                    dshModelOptions = []
                                }
                            }
                        }
                        TextField("DSH Base URL（留空沿用 DeepSeek 官方）", text: $dshApiBase)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .keyboardType(.URL)
                        SecureField(
                            dshKeySet ? "DSH Key 已配置（切换平台请重新填写）" : "DSH API Key（OpenCode Go 填 oc_sk_...）",
                            text: $dshApiKey
                        )
                        TextField("DSH 模型（如 deepseek-v4.1-flash）", text: $dshModel)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        HStack {
                            Button {
                                Task { await fetchDshModels() }
                            } label: {
                                Label(
                                    dshModelLoading ? "获取中…" : "获取 DSH 模型",
                                    systemImage: "arrow.clockwise"
                                )
                            }
                            .disabled(dshModelLoading)
                            Button {
                                Task { await runTest(key: "dsh", role: nil, kind: "dsh", label: "DeepSeek Harness") }
                            } label: {
                                Label(
                                    testingKey == "dsh" ? "测试中…" : "测试 DSH",
                                    systemImage: "bolt"
                                )
                            }
                            .disabled(testingKey != nil)
                            if !dshModelOptions.isEmpty {
                                Menu("从列表选择") {
                                    ForEach(dshModelOptions, id: \.self) { model in
                                        Button(model) { dshModel = model }
                                    }
                                }
                            }
                        }
                        if !testMessage.isEmpty, testScope == "dsh" {
                            Text(testMessage)
                                .font(.caption)
                                .foregroundStyle(testOK ? Theme.accent : .red)
                        }
                        Text("DSH 单独使用这里的 Base URL / Key / 模型；留空 Base URL 时沿用 DeepSeek 官方能力；Key 留空时 DeepSeek 地址沿用官方 Key，OpenCode Go 地址沿用全局默认模型的 OpenCode Go Key。OpenCode Go 填 https://opencode.ai/inference/go/openai/v1，会自动附带 x-opencode-session 请求头。")
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                    }

                    Section("角色模型") {
                        ForEach(roleKeys, id: \.self) { key in
                            NavigationLink {
                                RoleEditorView(
                                    title: roleName(key),
                                    roleKey: key,
                                    role: Binding(
                                        get: { roles[key] ?? emptyRole },
                                        set: { roles[key] = $0 }
                                    ),
                                    onClearKey: { clearedRoles.insert(key) },
                                    onTest: {
                                        await testLLM(
                                            role: key,
                                            kind: nil,
                                            label: roleName(key)
                                        )
                                    }
                                )
                            } label: {
                                HStack {
                                    Text(roleName(key))
                                    Spacer()
                                    Text(roleSummary(key))
                                        .font(.caption)
                                        .foregroundStyle(Theme.muted)
                                }
                            }
                        }
                    }
                }

                Section("功能模型一览") {
                    overviewRow(
                        "全局默认",
                        value: defaultModel.isEmpty
                            ? (server?.llmConfigured == true ? "服务端默认模型" : "未配置")
                            : defaultModel,
                        detail: llmApiBase.isEmpty ? "使用服务端 Base URL" : llmApiBase
                    )
                    overviewRow(
                        "资料检索（Embedding）",
                        value: embeddingModel.isEmpty ? "本地哈希向量" : embeddingModel,
                        detail: embeddingModel.isEmpty
                            ? "本地计算，无需 Key"
                            : (embeddingApiBase.isEmpty ? "全局端点" : embeddingApiBase)
                    )
                    overviewRow(
                        "语音转写（ASR）",
                        value: deepseekReady
                            ? "DeepSeek 官方 ASR（优先）"
                            : (asrModel.isEmpty ? "本地 faster-whisper" : asrModel),
                        detail: deepseekReady
                            ? "DeepSeek 官方"
                            : (asrModel.isEmpty ? "本地转写" : (asrApiBase.isEmpty ? "全局端点" : asrApiBase))
                    )
                    overviewRow(
                        "纸卷批改 / 图片题识别",
                        value: visionModel.isEmpty
                            ? (deepseekReady ? "deepseek-flash（自动）" : "未配置")
                            : visionModel,
                        detail: visionModel.isEmpty
                            ? (deepseekReady ? "DeepSeek 官方" : "请配置视觉模型或 DeepSeek Key")
                            : (visionApiBase.isEmpty ? "全局端点" : visionApiBase)
                    )
                    overviewRow(
                        "DeepSeek 官方能力",
                        value: deepseekReady ? "已配置" : "未配置",
                        detail: "联网搜索 / 网页抓取 / 扫描 OCR"
                    )
                    overviewRow(
                        "DeepSeek Harness（DSH）",
                        value: dshModel.isEmpty ? "deepseek-flash" : dshModel,
                        detail: dshApiBase.isEmpty ? "沿用 DeepSeek 官方" : dshApiBase
                    )
                }

                if let notice {
                    Section {
                        Text(notice)
                            .font(.caption)
                            .foregroundStyle(noticeIsError ? .red : Theme.accent)
                    }
                }

                Section {
                    Text("iOS 客户端复用与网页相同的 REST + SSE 接口。本地多用户没有登录鉴权，仅适合个人使用。")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }
            }
            .themeScreenBackground()
            .navigationTitle("设置")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        Task { await save() }
                    } label: {
                        if saving { ProgressView() } else { Text("保存") }
                    }
                    .disabled(saving || !loaded)
                }
            }
            .task { await load() }
            .refreshable { await load() }
            .sheet(isPresented: $showScanner) {
                QRConnectView { base in
                    apiBaseURL = base
                    notice = "已连接到 \(base)"
                    noticeIsError = false
                    Task { await load() }
                }
            }
        }
    }

    private func load() async {
        loading = true
        loaded = false
        connectionState = .checking
        history = ConnectionHistory.load()
        let started = Date()
        defer { loading = false }
        do {
            let bundle = try await APIClient.shared.settings()
            profile = bundle.profile
            llmApiBase = bundle.llm.apiBase
            defaultModel = bundle.llm.defaultModel
            embeddingModel = bundle.llm.embeddingModel
            embeddingApiBase = bundle.llm.embeddingApiBase
            embeddingApiKey = ""
            embeddingKeySet = bundle.llm.embeddingApiKeySet
            asrModel = bundle.llm.asrModel
            asrApiBase = bundle.llm.asrApiBase
            asrApiKey = ""
            asrKeySet = bundle.llm.asrApiKeySet
            visionModel = bundle.llm.visionModel
            visionApiBase = bundle.llm.visionApiBase
            visionApiKey = ""
            visionKeySet = bundle.llm.visionApiKeySet
            deepseekApiBase = bundle.llm.deepseekApiBase
            deepseekApiKey = ""
            deepseekKeySet = bundle.llm.deepseekApiKeySet
            dshApiBase = bundle.llm.dshApiBase
            dshApiKey = ""
            dshKeySet = bundle.llm.dshApiKeySet
            dshModel = bundle.llm.dshModel
            inputPrice = bundle.llm.inputPricePerM
            outputPrice = bundle.llm.outputPricePerM
            apiKeySet = bundle.llm.apiKeySet
            apiKey = ""
            roles = bundle.llm.roles
            server = bundle.server
            singleAssistant = bundle.chat?.singleAssistant ?? true
            store.settings = bundle
            loaded = true
            connectionState = .connected(
                latency: max(
                    1,
                    Int(Date().timeIntervalSince(started) * 1000)
                )
            )
            history = ConnectionHistory.record(
                url: apiBaseURL,
                userId: userId
            )
        } catch {
            let message = AppStore.friendlyError(error)
            connectionState = .failed(message)
            notice = message
            noticeIsError = true
        }
    }

    private func use(_ record: ConnectionRecord) {
        apiBaseURL = record.url
        userId = record.userId
        notice = "已切换到 \(record.displayName)"
        noticeIsError = false
        Task { await load() }
    }

    private func fetchModels() async {
        modelLoading = true
        defer { modelLoading = false }
        do {
            modelOptions = try await APIClient.shared.availableModels(
                apiBase: llmApiBase,
                apiKey: apiKey,
                role: nil
            )
            notice = "已获取 \(modelOptions.count) 个模型。"
            noticeIsError = false
        } catch {
            notice = error.localizedDescription
            noticeIsError = true
        }
    }

    private func fetchDshModels() async {
        dshModelLoading = true
        defer { dshModelLoading = false }
        do {
            dshModelOptions = try await APIClient.shared.availableModels(
                apiBase: dshApiBase,
                apiKey: dshApiKey,
                role: nil,
                kind: "dsh"
            )
            notice = "已获取 \(dshModelOptions.count) 个 DSH 模型。"
            noticeIsError = false
        } catch {
            notice = error.localizedDescription
            noticeIsError = true
        }
    }

    private var deepseekReady: Bool {
        deepseekKeySet
            || !deepseekApiKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func currentLlmPayload() -> SettingsPayload.LLMPayload {
        SettingsPayload.LLMPayload(
            apiBase: llmApiBase,
            apiKey: apiKey,
            defaultModel: defaultModel,
            embeddingModel: embeddingModel,
            embeddingApiBase: embeddingApiBase,
            embeddingApiKey: embeddingApiKey,
            asrModel: asrModel,
            asrApiBase: asrApiBase,
            asrApiKey: asrApiKey,
            visionModel: visionModel,
            visionApiBase: visionApiBase,
            visionApiKey: visionApiKey,
            deepseekApiBase: deepseekApiBase,
            deepseekApiKey: deepseekApiKey,
            dshApiBase: dshApiBase,
            dshApiKey: dshApiKey,
            dshModel: dshModel,
            inputPricePerM: inputPrice,
            outputPricePerM: outputPrice,
            roles: Dictionary(
                uniqueKeysWithValues: roles.map { key, role in
                    (
                        key,
                        SettingsPayload.RolePayload(
                            model: role.model,
                            temperature: role.temperature,
                            maxTokens: role.maxTokens,
                            topP: role.topP,
                            apiBase: role.apiBase,
                            apiKey: role.apiKey,
                            clearApiKey: clearedRoles.contains(key)
                        )
                    )
                }
            )
        )
    }

    private func saveChatMode(_ enabled: Bool) async {
        guard loaded else {
            singleAssistant = !enabled
            return
        }
        savingChatMode = true
        defer { savingChatMode = false }
        do {
            let chat = try await APIClient.shared.saveChatSettings(
                singleAssistant: enabled
            )
            singleAssistant = chat.singleAssistant
            notice = "对话模式已保存，下一条消息生效。"
            noticeIsError = false
        } catch {
            singleAssistant = !enabled
            notice = error.localizedDescription
            noticeIsError = true
        }
    }

    private func runTest(
        key: String,
        role: String?,
        kind: String?,
        label: String
    ) async {
        guard testingKey == nil else { return }
        testingKey = key
        testScope = key
        testMessage = "正在测试\(label)…"
        testOK = true
        defer { testingKey = nil }
        let result = await testLLM(role: role, kind: kind, label: label)
        testMessage = result.1
        testOK = result.0
        notice = result.1
        noticeIsError = !result.0
    }

    private func testLLM(
        role: String?,
        kind: String?,
        label: String
    ) async -> (Bool, String) {
        do {
            let result = try await APIClient.shared.testLlm(
                llm: currentLlmPayload(),
                role: role,
                kind: kind
            )
            if result.ok {
                return (
                    true,
                    "\(label)连接成功 · \(result.model ?? "模型") · \(result.latency_ms ?? 0) ms"
                )
            }
            return (false, "\(label)：\(result.error ?? "连接失败")")
        } catch {
            return (false, "\(label)：\(error.localizedDescription)")
        }
    }

    private func overviewRow(
        _ label: String,
        value: String,
        detail: String
    ) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.caption2)
                .foregroundStyle(Theme.muted)
            Text(value)
                .font(.subheadline.weight(.medium))
                .foregroundStyle(Theme.ink)
                .lineLimit(1)
            Text(detail)
                .font(.caption2)
                .foregroundStyle(Theme.muted)
                .lineLimit(1)
        }
        .padding(.vertical, 2)
    }

    private func save() async {
        guard loaded else {
            notice = "设置尚未从服务端加载完成，请稍后再保存。"
            noticeIsError = true
            return
        }
        saving = true
        defer { saving = false }
        let started = Date()
        do {
            let payload = SettingsPayload(
                llm: currentLlmPayload(),
                profile: profile
            )
            let bundle = try await APIClient.shared.saveSettings(payload)
            apiKey = ""
            embeddingApiKey = ""
            asrApiKey = ""
            deepseekApiKey = ""
            dshApiKey = ""
            apiKeySet = bundle.llm.apiKeySet
            embeddingKeySet = bundle.llm.embeddingApiKeySet
            asrKeySet = bundle.llm.asrApiKeySet
            deepseekKeySet = bundle.llm.deepseekApiKeySet
            dshKeySet = bundle.llm.dshApiKeySet
            roles = bundle.llm.roles
            clearedRoles.removeAll()
            server = bundle.server
            singleAssistant = bundle.chat?.singleAssistant ?? singleAssistant
            store.settings = bundle
            connectionState = .connected(
                latency: max(
                    1,
                    Int(Date().timeIntervalSince(started) * 1000)
                )
            )
            history = ConnectionHistory.record(
                url: apiBaseURL,
                userId: userId
            )
            notice = "已保存。"
            noticeIsError = false
        } catch {
            let message = AppStore.friendlyError(error)
            connectionState = .failed(message)
            notice = message
            noticeIsError = true
        }
    }

    private func roleName(_ key: String) -> String {
        switch key {
        case "counselor": return "辅导员"
        case "supervisor": return "学习督导"
        case "examiner": return "出卷老师"
        case "collector": return "资料搜集"
        case "organizer": return "资料整理"
        case "knowledge": return "知识点整理"
        case "grader": return "改卷老师"
        case "tutor": return "答疑老师"
        case "web_exam": return "AI 网上选题"
        case "question": return "题目抽取"
        case "video": return "视频笔记"
        case "deck": return "知识演示"
        default: return key
        }
    }

    private func roleSummary(_ key: String) -> String {
        guard let role = roles[key] else { return "沿用默认" }
        if role.apiBase.isEmpty == false
            || role.apiKeySet
            || role.maxTokens > 0
            || role.topP > 0
            || role.temperature != 0.3 {
            return "已独立配置"
        }
        return role.model.isEmpty ? "沿用默认" : role.model
    }
}

private struct RoleEditorView: View {
    let title: String
    let roleKey: String
    @Binding var role: SettingsBundle.RoleConfig
    let onClearKey: () -> Void
    let onTest: () async -> (Bool, String)

    @State private var modelOptions: [String] = []
    @State private var modelLoading = false
    @State private var modelError: String?
    @State private var testing = false
    @State private var testMessage = ""
    @State private var testOK = true

    var body: some View {
        Form {
            Section("模型") {
                TextField("留空使用默认模型", text: $role.model)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                HStack {
                    Button {
                        Task { await fetchModels() }
                    } label: {
                        Label(
                            modelLoading ? "获取中…" : "获取模型",
                            systemImage: "arrow.clockwise"
                        )
                    }
                    .disabled(modelLoading)
                    if !modelOptions.isEmpty {
                        Menu("从列表选择") {
                            ForEach(modelOptions, id: \.self) { model in
                                Button(model) { role.model = model }
                            }
                        }
                    }
                }
                if let modelError {
                    Text(modelError)
                        .font(.caption)
                        .foregroundStyle(.red)
                }
                Button {
                    Task {
                        testing = true
                        testMessage = "正在测试 \(title)…"
                        testOK = true
                        let result = await onTest()
                        testMessage = result.1
                        testOK = result.0
                        testing = false
                    }
                } label: {
                    Label(
                        testing ? "测试中…" : "测试连通性",
                        systemImage: "bolt"
                    )
                }
                .disabled(testing)
                if !testMessage.isEmpty {
                    Text(testMessage)
                        .font(.caption)
                        .foregroundStyle(testOK ? Theme.accent : .red)
                }
            }
            Section("采样参数") {
                HStack {
                    Text("temperature")
                    Spacer()
                    TextField("0.3", value: $role.temperature, format: .number)
                        .keyboardType(.decimalPad)
                        .multilineTextAlignment(.trailing)
                        .frame(width: 80)
                }
                HStack {
                    Text("max_tokens")
                    Spacer()
                    TextField("0", value: $role.maxTokens, format: .number)
                        .keyboardType(.numberPad)
                        .multilineTextAlignment(.trailing)
                        .frame(width: 80)
                }
                HStack {
                    Text("top_p")
                    Spacer()
                    TextField("0", value: $role.topP, format: .number)
                        .keyboardType(.decimalPad)
                        .multilineTextAlignment(.trailing)
                        .frame(width: 80)
                }
            }
            Section("独立端点") {
                TextField("Base URL（留空沿用全局）", text: $role.apiBase)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.URL)
                SecureField(
                    role.apiKeySet ? "已配置，留空保持不变" : "API Key（留空沿用全局）",
                    text: $role.apiKey
                )
                if role.apiKeySet {
                    Button("清除独立 Key", role: .destructive) {
                        role.apiKey = ""
                        role.apiKeySet = false
                        onClearKey()
                    }
                }
            }
        }
        .themeScreenBackground()
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
    }

    private func fetchModels() async {
        modelLoading = true
        modelError = nil
        defer { modelLoading = false }
        do {
            modelOptions = try await APIClient.shared.availableModels(
                apiBase: role.apiBase,
                apiKey: role.apiKey,
                role: roleKey
            )
        } catch {
            modelError = error.localizedDescription
        }
    }
}

private enum ConnectionState: Equatable {
    case checking
    case connected(latency: Int)
    case failed(String)

    var title: String {
        switch self {
        case .checking:
            return "检测中…"
        case .connected:
            return "已连接"
        case .failed:
            return "连接失败"
        }
    }

    var color: Color {
        switch self {
        case .checking:
            return .orange
        case .connected:
            return Theme.accent
        case .failed:
            return .red
        }
    }
}
