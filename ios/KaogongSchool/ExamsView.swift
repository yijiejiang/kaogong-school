import PDFKit
import PencilKit
import SwiftUI

private enum ExamRoute: Hashable {
    case take(String, attemptId: String? = nil)
    case report(String)

    init(attempt: AttemptSummary) {
        self = attempt.status == "in_progress"
            ? .take(attempt.examId, attemptId: attempt.id)
            : .report(attempt.id)
    }
}

struct ExamsView: View {
    @State private var exams: [ExamSummary] = []
    @State private var attempts: [AttemptSummary] = []
    @State private var loading = true
    @State private var error: String?
    @State private var showGenerate = false
    @State private var path: [ExamRoute] = []
    @State private var examFilter = "all"
    @State private var pendingDeleteExam: ExamSummary?
    @State private var openingExamId: String?

    private var visibleExams: [ExamSummary] {
        switch examFilter {
        case "set":
            return exams.filter { $0.source == "paper_set" }
        case "normal":
            return exams.filter { $0.source != "paper_set" }
        default:
            return exams
        }
    }

    private var graded: [AttemptSummary] {
        attempts.filter { $0.status == "graded" }
    }

    private var inProgress: [AttemptSummary] {
        attempts.filter { $0.status == "in_progress" }
    }

    var body: some View {
        NavigationStack(path: $path) {
            List {
                Section {
                    NavigationLink {
                        ExamMistakesView()
                    } label: {
                        Label("错题集", systemImage: "bookmark")
                            .font(.subheadline.bold())
                    }
                    NavigationLink {
                        PaperGradingView()
                    } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "doc.viewfinder")
                                .font(.title2)
                                .foregroundStyle(Theme.accent)
                            VStack(alignment: .leading, spacing: 3) {
                                Text("纸质试卷批改")
                                    .font(.subheadline.bold())
                                Text("拍做完的纸卷，识别题目、批改并同步学情")
                                    .font(.caption2)
                                    .foregroundStyle(Theme.muted)
                            }
                            Spacer()
                        }
                        .padding(.vertical, 4)
                    }
                }

                Section {
                    HStack(spacing: 10) {
                        examStat("试卷", "\(exams.count)")
                        examStat("已批改", "\(graded.count)")
                        examStat(
                            "进行中",
                            "\(inProgress.count)",
                            accent: inProgress.count > 0
                        )
                    }
                    .listRowInsets(
                        EdgeInsets(top: 6, leading: 12, bottom: 6, trailing: 12)
                    )
                }

                if let error {
                    Section {
                        Text(error)
                            .font(.caption)
                            .foregroundStyle(.red)
                    }
                }

                if !attempts.isEmpty {
                    Section("继续考试与报告") {
                        ForEach(attempts.prefix(10)) { attempt in
                            NavigationLink(value: ExamRoute(attempt: attempt)) {
                                attemptRow(attempt)
                            }
                        }
                    }
                }

                Section("最近试卷") {
                    Picker("筛选", selection: $examFilter) {
                        Text("全部").tag("all")
                        Text("套卷").tag("set")
                        Text("普通").tag("normal")
                    }
                    .pickerStyle(.segmented)
                    if loading {
                        ProgressView("正在加载试卷…")
                    } else if visibleExams.isEmpty {
                        Text("还没有试卷。点右上角生成一套，或在对话里让出卷老师出卷。")
                            .font(.caption)
                            .foregroundStyle(Theme.muted)
                    } else {
                        ForEach(visibleExams) { exam in
                            Button {
                                Task { await openExam(exam) }
                            } label: {
                                examRow(exam)
                            }
                            .foregroundStyle(Theme.ink)
                            .disabled(openingExamId != nil)
                            .swipeActions(edge: .leading, allowsFullSwipe: false) {
                                Button {
                                    path.append(.take(exam.id))
                                } label: {
                                    Label("重新作答", systemImage: "arrow.counterclockwise")
                                }
                                .tint(Theme.accent)
                                .disabled(openingExamId != nil)
                            }
                            .swipeActions {
                                Button(role: .destructive) {
                                    pendingDeleteExam = exam
                                } label: {
                                    Label("删除", systemImage: "trash")
                                }
                            }
                        }
                    }
                }
            }
            .listStyle(.insetGrouped)
            .themeScreenBackground()
            .navigationTitle("考试中心")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showGenerate = true
                    } label: {
                        Label("生成试卷", systemImage: "plus")
                    }
                }
            }
            .navigationDestination(for: ExamRoute.self) { route in
                switch route {
                case let .take(id, attemptId):
                    ExamPlayerView(examId: id, existingAttemptId: attemptId)
                case .report(let id):
                    ReportView(attemptId: id)
                }
            }
            .sheet(isPresented: $showGenerate) {
                GenerateExamSheet { exam in
                    exams.insert(exam, at: 0)
                    showGenerate = false
                    path.append(.take(exam.id))
                }
            }
            .confirmationDialog(
                "删除这份试卷？",
                isPresented: Binding(
                    get: { pendingDeleteExam != nil },
                    set: { if !$0 { pendingDeleteExam = nil } }
                ),
                titleVisibility: .visible,
                presenting: pendingDeleteExam
            ) { exam in
                Button("删除", role: .destructive) {
                    Task { await deleteExam(exam) }
                }
                Button("取消", role: .cancel) { pendingDeleteExam = nil }
            } message: { _ in
                Text("相关作答记录会一起删除，无法恢复。")
            }
            .task(id: path.isEmpty) {
                if path.isEmpty { await load() }
            }
            .refreshable { await load() }
        }
    }

    private func openExam(_ exam: ExamSummary) async {
        guard openingExamId == nil else { return }
        openingExamId = exam.id
        defer { openingExamId = nil }
        do {
            let records = try await APIClient.shared.attempts(examId: exam.id)
                .filter { $0.examId == exam.id }
            if let record = records.first(where: { $0.status == "in_progress" }) ?? records.first {
                path.append(ExamRoute(attempt: record))
            } else {
                path.append(.take(exam.id))
            }
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func load() async {
        loading = true
        defer { if !Task.isCancelled { loading = false } }
        do {
            async let examTask = APIClient.shared.exams()
            async let attemptTask = APIClient.shared.attempts()
            let (loadedExams, loadedAttempts) = try await (examTask, attemptTask)
            guard !Task.isCancelled else { return }
            exams = loadedExams.filter { $0.source != "paper" }
            attempts = loadedAttempts
            error = nil
        } catch {
            if !Task.isCancelled { self.error = error.localizedDescription }
        }
    }

    private func examStat(
        _ title: String,
        _ value: String,
        accent: Bool = false
    ) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(value)
                .font(.title3.bold())
                .foregroundStyle(accent ? Theme.accent : Theme.ink)
            Text(title)
                .font(.caption2)
                .foregroundStyle(Theme.muted)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(10)
        .background(accent ? Theme.accentSoft : Theme.paper)
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }

    private func examRow(_ exam: ExamSummary) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(exam.title)
                .font(.subheadline.bold())
            HStack(spacing: 6) {
                if exam.source == "paper_set" {
                    Text("套卷")
                        .font(.caption2.bold())
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1)
                        .background(Theme.accentSoft)
                        .foregroundStyle(Theme.accent)
                        .clipShape(Capsule())
                }
                Text("\(exam.questionCount) 题")
                Text("·")
                Text("\(exam.durationMinutes) 分钟")
                if let ai = exam.aiGenerated, ai > 0 {
                    Text("· AI \(ai) 题")
                        .foregroundStyle(Theme.accent)
                }
            }
            .font(.caption2)
            .foregroundStyle(Theme.muted)
        }
        .padding(.vertical, 2)
    }

    private func deleteExam(_ exam: ExamSummary) async {
        do {
            try await APIClient.shared.deleteExam(id: exam.id)
            exams.removeAll { $0.id == exam.id }
            attempts.removeAll { $0.examId == exam.id }
            pendingDeleteExam = nil
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func attemptRow(_ attempt: AttemptSummary) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(attempt.examTitle)
                    .font(.subheadline.bold())
                    .lineLimit(1)
                Spacer()
                Text(attempt.status == "grading" ? "批改中" : attempt.status == "graded" ? "已批改" : attempt.status == "grading_failed" ? "批改失败" : "进行中")
                    .font(.caption2.bold())
                    .foregroundStyle(
                        attempt.status == "graded" ? Theme.accent : .orange
                    )
            }
            HStack(spacing: 6) {
                if attempt.status == "graded" {
                    Text("\(Int(attempt.score)) / \(Int(attempt.totalScore)) 分")
                } else if attempt.status == "in_progress" {
                    Text("继续作答")
                } else {
                    Text("查看报告")
                }
                Text("·")
                Text(
                    Self.shortDate(
                        attempt.submittedAt ?? attempt.startedAt
                    )
                )
            }
            .font(.caption2)
            .foregroundStyle(Theme.muted)
        }
        .padding(.vertical, 2)
    }

    static func shortDate(_ value: String?) -> String {
        guard let value, !value.isEmpty else { return "刚刚" }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [
            .withInternetDateTime,
            .withFractionalSeconds,
        ]
        let date = formatter.date(from: value)
            ?? ISO8601DateFormatter().date(from: value)
        guard let date else { return value }
        let output = DateFormatter()
        output.locale = Locale(identifier: "zh_CN")
        output.dateFormat = "M月d日 HH:mm"
        return output.string(from: date)
    }
}

private struct GenerateExamSheet: View {
    @Environment(\.dismiss) private var dismiss
    let onCreate: (ExamSummary) -> Void

    @State private var mode = "custom"
    @State private var subject = "行测"
    @State private var module = "资料分析"
    @State private var count = 10
    @State private var minutes = 15
    @State private var difficulty = "medium"
    @State private var aiCount = 0
    @State private var topic = ""
    @State private var busy = false
    @State private var error: String?
    @State private var sets: [PaperSetModel] = []
    @State private var selectedMaterialId = ""
    @State private var selectedSetId = ""
    @State private var sourcePreview: PaperSetModel?

    private struct MaterialGroup: Identifiable {
        let id: String
        let title: String
        let sets: [PaperSetModel]
    }

    private var materialGroups: [MaterialGroup] {
        var order: [String] = []
        var buckets: [String: [PaperSetModel]] = [:]
        for item in sets {
            if buckets[item.materialId] == nil {
                order.append(item.materialId)
                buckets[item.materialId] = []
            }
            buckets[item.materialId]?.append(item)
        }
        return order.map { id in
            let items = buckets[id] ?? []
            return MaterialGroup(
                id: id,
                title: items.first?.materialTitle ?? "未命名资料",
                sets: items
            )
        }
    }

    private var selectedMaterialSets: [PaperSetModel] {
        materialGroups.first { $0.id == selectedMaterialId }?.sets ?? []
    }

    private let modules: [String: [String]] = [
        "行测": ["资料分析", "言语理解与表达", "数量关系", "判断推理", "常识判断"],
        "申论": ["归纳概括", "综合分析", "提出对策", "贯彻执行", "文章写作"],
    ]

    private var selectedSet: PaperSetModel? {
        sets.first { $0.id == selectedSetId }
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("方式", selection: $mode) {
                        Text("按条件").tag("custom")
                        Text("按套卷").tag("set")
                    }
                    .pickerStyle(.segmented)
                }

                if mode == "custom" {
                    Section {
                        Picker("科目", selection: $subject) {
                            Text("行测").tag("行测")
                            Text("申论").tag("申论")
                        }
                        .onChange(of: subject) {
                            module = modules[subject]?.first ?? "资料分析"
                            topic = ""
                        }
                        Picker("模块", selection: $module) {
                            ForEach(modules[subject] ?? [], id: \.self) { item in
                                Text(item).tag(item)
                            }
                        }
                        .onChange(of: module) { topic = "" }
                        TextField("题型（可选，例如图形推理）", text: $topic)
                        Stepper("题量：\(count)", value: $count, in: 1...60)
                            .onChange(of: count) { aiCount = min(aiCount, count) }
                        Stepper("限时：\(minutes) 分钟", value: $minutes, in: 5...180, step: 5)
                        Picker("难度", selection: $difficulty) {
                            Text("简单").tag("easy")
                            Text("中等").tag("medium")
                            Text("困难").tag("hard")
                            Text("混合").tag("mixed")
                        }
                        Stepper(
                            "AI 网上选题：\(aiCount)",
                            value: $aiCount,
                            in: 0...min(10, count)
                        )
                    }
                } else {
                    Section("套卷") {
                        if sets.isEmpty {
                            Text("还没有识别到套卷。先在资料库上传题本 + 答案 PDF。")
                                .font(.caption)
                                .foregroundStyle(Theme.muted)
                        } else {
                            Picker("选择资料", selection: $selectedMaterialId) {
                                ForEach(materialGroups) { group in
                                    Text("\(group.title)（\(group.sets.count) 套）")
                                        .tag(group.id)
                                }
                            }
                            .onChange(of: selectedMaterialId) { _, newValue in
                                let items = materialGroups.first { $0.id == newValue }?.sets ?? []
                                if !items.contains(where: { $0.id == selectedSetId }) {
                                    selectedSetId = items.first?.id ?? ""
                                }
                            }
                            Picker("选择套卷", selection: $selectedSetId) {
                                ForEach(selectedMaterialSets) { item in
                                    Text(
                                        "\(item.title)（\(item.questionCount > 0 ? item.questionCount : item.expectedCount) 题）"
                                    )
                                    .tag(item.id)
                                }
                            }
                            if let set = selectedSet {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(
                                        "第 \(set.startPage)–\(set.endPage) 页 · 答案 \(set.answerCount) 个"
                                    )
                                    .font(.caption2)
                                    .foregroundStyle(Theme.muted)
                                    Text(set.answerCount > 0
                                         ? "读原 PDF，在电子答题卡选择答案。"
                                         : "请先在资料库匹配或录入答案。")
                                        .font(.caption2)
                                        .foregroundStyle(Theme.muted)
                                }
                                if set.startPage > 0, set.endPage >= set.startPage {
                                    let pending = set.reviewItems?.count ?? 0
                                    Button(pending > 0 ? "补看待复核题（\(pending) 道）" : "查看 PDF 原页") {
                                        sourcePreview = set
                                    }
                                }
                            }
                        }
                    }
                }

                if let error {
                    Section {
                        Text(error)
                            .font(.caption)
                            .foregroundStyle(.red)
                    }
                }
            }
            .themeScreenBackground()
            .navigationTitle("生成试卷")
            .navigationBarTitleDisplayMode(.inline)
            .sheet(item: $sourcePreview) { set in
                PaperSetSourcePreview(paperSet: set)
            }
            .task(id: mode) {
                if mode == "set" { await loadSets() }
            }
            .onChange(of: mode) { error = nil }
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button {
                        if mode == "custom" {
                            Task { await create() }
                        } else {
                            Task { await createSet() }
                        }
                    } label: {
                        if busy {
                            ProgressView()
                        } else {
                            Text(mode == "set" ? "开始原卷作答" : "生成并作答")
                        }
                    }
                    .disabled(
                        busy ||
                            (mode == "set" && (selectedSet?.answerCount ?? 0) == 0)
                    )
                }
            }
        }
    }

    private func loadSets() async {
        guard sets.isEmpty else { return }
        do {
            sets = try await APIClient.shared.paperSets()
            let materialId = selectedMaterialId.isEmpty
                ? (sets.first?.materialId ?? "")
                : selectedMaterialId
            selectedMaterialId = materialId
            let items = sets.filter { $0.materialId == materialId }
            if !items.contains(where: { $0.id == selectedSetId }) {
                selectedSetId = items.first?.id ?? sets.first?.id ?? ""
            }
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func create() async {
        guard !busy else { return }
        busy = true
        error = nil
        defer { busy = false }
        let tag = topic.trimmingCharacters(in: .whitespacesAndNewlines)
        do {
            let exam = try await APIClient.shared.generateExam(
                subject: subject,
                module: module,
                count: count,
                minutes: minutes,
                difficulty: difficulty,
                aiCount: min(aiCount, count),
                tags: tag.isEmpty ? [] : [tag]
            )
            onCreate(exam)
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func createSet() async {
        guard let initial = selectedSet else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            let exam = try await APIClient.shared.examFromSet(setId: initial.id)
            onCreate(exam)
        } catch {
            self.error = error.localizedDescription
        }
    }
}

struct PaperSetSourcePreview: View {
    let paperSet: PaperSetModel
    let originalQuestionNo: Int?
    let answerPDFPageCount: Int?
    let hasAnswerPdf: Bool
    @State private var viewingAnswers: Bool
    @State private var answerPages = 0
    @State private var manuallyNavigated = false
    @State private var answerLoadError: String?

    private struct AnswerPdfInfo: Decodable {
        let page_count: Int
        let suggested_page: Int?
    }
    @Environment(\.dismiss) private var dismiss
    @State private var page: Int
    @State private var questionNo = 0
    @State private var reloadCount = 0

    init(
        paperSet: PaperSetModel,
        originalQuestionNo: Int? = nil,
        answerPDFPageCount: Int? = nil,
        hasAnswerPdf: Bool = false
    ) {
        self.paperSet = paperSet
        self.originalQuestionNo = originalQuestionNo
        self.answerPDFPageCount = answerPDFPageCount
        self.hasAnswerPdf = hasAnswerPdf
        _viewingAnswers = State(initialValue: hasAnswerPdf)
        let reviewItems = answerPDFPageCount == nil ? paperSet.reviewItems : paperSet.answerReviewItems
        let target = reviewItems?.first { $0.questionNo == originalQuestionNo }
        _page = State(initialValue: hasAnswerPdf ? 1 : target?.suggestedPage ?? paperSet.startPage)
        _questionNo = State(initialValue: target?.questionNo ?? 0)
    }

    private var items: [PaperSetReviewItem] {
        (answerPDFPageCount == nil ? paperSet.reviewItems : paperSet.answerReviewItems) ?? []
    }
    private var firstPage: Int { answerPDFPageCount == nil ? paperSet.startPage : 1 }
    private var lastPage: Int { viewingAnswers ? answerPages : (answerPDFPageCount ?? paperSet.endPage) }
    private var pageRoute: String { viewingAnswers ? "answer-page-images" : "page-images" }

    var body: some View {
        NavigationStack {
            VStack(spacing: 10) {
                Text(originalQuestionNo.map { "请核对原卷第 \($0) 题" }
                     ?? (answerPDFPageCount == nil ? "原页仅供对照，补看不计分。" : "答案核对"))
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
                if hasAnswerPdf {
                    Button(viewingAnswers ? "切换到题本" : "切换到答案册") {
                        viewingAnswers.toggle()
                        page = viewingAnswers ? 1 : (items.first { $0.questionNo == questionNo }?.suggestedPage ?? paperSet.startPage)
                    }
                    .buttonStyle(.bordered)
                }
                if !viewingAnswers && !items.isEmpty {
                    Picker("原题号", selection: $questionNo) {
                        Text(answerPDFPageCount == nil ? "浏览整套 PDF" : "浏览原 PDF").tag(0)
                        ForEach(items) { item in
                            Text("原题第 \(item.questionNo) 题").tag(item.questionNo)
                        }
                    }
                    .onChange(of: questionNo) { _, number in
                        page = items.first { $0.questionNo == number }?.suggestedPage
                            ?? paperSet.startPage
                    }
                }
                if !viewingAnswers, let item = items.first(where: { $0.questionNo == questionNo }) {
                    Text(item.reason + "。" + (item.suggestedPage.map {
                        "候选位置为 PDF 第 \($0) 页，请对照印刷题号。"
                    } ?? "没有可靠页码，可以翻页查找。"))
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
                }
                HStack {
                    Button("上一页") {
                        manuallyNavigated = true
                        page -= 1
                    }
                        .disabled(page <= firstPage)
                    Spacer()
                    Text("\(viewingAnswers ? "答案册" : "题本")第 \(page) 页").font(.subheadline)
                    Spacer()
                    Button("下一页") {
                        manuallyNavigated = true
                        page += 1
                    }
                        .disabled(page >= lastPage)
                }
                .buttonStyle(.bordered)
                ScrollView {
                    if viewingAnswers, let answerLoadError {
                        Text(answerLoadError).foregroundStyle(Theme.muted)
                    } else if viewingAnswers && answerPages == 0 {
                        ProgressView("正在读取答案册").padding()
                    } else if let url = APIClient.shared.frameURL(
                        "/api/materials/\(paperSet.materialId)/\(pageRoute)/\(page)"
                    ) {
                        RemoteImage(url: url) { phase in
                            switch phase {
                            case .success(let image):
                                image.resizable().scaledToFit()
                                    .accessibilityLabel("PDF 第 \(page) 页")
                            case .failure:
                                Button("原页加载失败，重试") { reloadCount += 1 }
                                    .padding()
                            default:
                                ProgressView().padding()
                            }
                        }
                        .id("\(pageRoute)-\(page)-\(reloadCount)")
                        .frame(maxWidth: .infinity)
                    }
                }
                .id(page)
            }
            .padding()
            .task(id: viewingAnswers) {
                guard viewingAnswers else { return }
                answerPages = 0
                answerLoadError = nil
                manuallyNavigated = false
                let path = "/api/materials/\(paperSet.materialId)/answer-pdf"
                do {
                    let info: AnswerPdfInfo = try await APIClient.shared.get(path)
                    guard !Task.isCancelled else { return }
                    answerPages = info.page_count
                } catch {
                    if !Task.isCancelled { answerLoadError = error.localizedDescription }
                    return
                }

                var query = ["set_id": paperSet.id]
                if let originalQuestionNo { query["question_no"] = String(originalQuestionNo) }
                let location: AnswerPdfInfo? = try? await APIClient.shared.get(path, query: query)
                if !Task.isCancelled, !manuallyNavigated, let suggestedPage = location?.suggested_page {
                    page = suggestedPage
                }
            }
            .navigationTitle(paperSet.title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { dismiss() }
                }
            }
        }
    }
}

private struct ExamPlayerView: View {
    let examId: String
    let existingAttemptId: String?

    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var attempt: AttemptStart?
    @State private var reportAttemptId: String?
    @State private var opening = false
    @State private var answers: [String: String] = [:]
    @State private var multipleAnswers: [String: Set<String>] = [:]
    @State private var remaining = 0
    @State private var timerPaused = false
    @State private var changingTimer = false
    @State private var report: AttemptReport?
    @State private var busy = false
    @State private var submitted = false
    @State private var error: String?
    @State private var ticker: Task<Void, Never>?
    @State private var saveTask: Task<Void, Never>?
    @State private var showSubmitConfirm = false
    @State private var showScratchPanel = false
    @State private var scratchIndex = 0
    @State private var scratchHeight: CGFloat = 360
    @State private var scratchWidth: CGFloat = 380
    @State private var viewSize: CGSize = .zero
    @State private var pdfDocument: PDFDocument?
    @State private var loadedPdfPath: String?
    @State private var pdfLoadFailed = false
    @State private var focusRequested = false
    @State private var focusShowsScratch = false
    @State private var showFocusQuestions = false
    @State private var pdfJumpID: UUID?
    @State private var pdfQuestionPages: [Int: Int] = [:]
    @State private var indexingPdf = false
    @State private var pencilTargetsQuestion = false
    @State private var questionWriting = false
    @State private var questionTool = ScratchToolState()
    @State private var showAnswerTools = false
    @State private var previousQuestionHeaderHeight: CGFloat = 0
    @State private var imagePreview: ExamImagePreviewRequest?
    @State private var imageReloadToken = 0
    @State private var inkRevision = 0
    @State private var paperImageFrames: [URL: CGRect] = [:]
    @State private var paperDrawingOrigin: CGPoint = .zero
    @State private var questionCardHeight: CGFloat = 0
    @StateObject private var questionInk = ExamQuestionInkStore()

    /// 横屏时左右分屏，竖屏时上下分屏。
    /// iPad 竖屏的 sizeClass 同样是 regular，所以用实际宽高比判断。
    private var isLandscape: Bool {
        viewSize.width > viewSize.height
    }
    private var usesCompactAnswerBar: Bool { UIDevice.current.userInterfaceIdiom == .pad && attempt != nil }

    private var hasExamPdf: Bool { attempt?.exam.sourcePdf?.pdfURL != nil }

    private var canFocus: Bool {
        UIDevice.current.userInterfaceIdiom == .pad && !submitted
            && (!hasExamPdf || isLandscape)
    }

    private var isFocused: Bool { canFocus && focusRequested }

    private var supportsQuestionInk: Bool {
        UIDevice.current.userInterfaceIdiom == .pad && !hasExamPdf
    }

    private var scratchVisible: Binding<Bool> {
        isFocused ? $focusShowsScratch : $showScratchPanel
    }

    private var visibleScratchWidth: Binding<CGFloat> {
        guard isFocused else { return $scratchWidth }
        let maximum = max(260, viewSize.width * 0.48)
        return Binding(
            get: { min(scratchWidth, maximum) },
            set: { scratchWidth = min($0, maximum) }
        )
    }

    @StateObject private var scratchStore = ScratchStore.shared

    private var answeredCount: Int {
        answers.values.filter { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }.count
            + multipleAnswers.values.filter { !$0.isEmpty }.count
    }

    var body: some View {
        Group {
            if let reportAttemptId {
                ReportView(attemptId: reportAttemptId)
            } else if let attempt {
                VStack(spacing: 0) {
                    if usesCompactAnswerBar {
                        compactAnswerBar(attempt)
                    } else {
                        header(attempt)
                        palette(attempt)
                    }
                    // 仅替换布局，保持答题栏和 PDFView 的视图身份。
                    let showDraft = scratchVisible.wrappedValue
                    let layout = isLandscape && showDraft
                        ? AnyLayout(HStackLayout(spacing: 0))
                        : AnyLayout(VStackLayout(spacing: 0))
                    layout {
                        questionPane(attempt)
                        if showDraft {
                            ScratchSplitPanel(
                                examId: examId,
                                questions: scratchQuestions(attempt),
                                currentIndex: scratchIndex,
                                height: $scratchHeight,
                                panelWidth: visibleScratchWidth,
                                axis: isLandscape ? .horizontal : .vertical,
                                onSelectQuestion: selectQuestion,
                                acceptsPencilTap: !pencilTargetsQuestion,
                                onUseScratch: { pencilTargetsQuestion = false },
                                onClose: { scratchVisible.wrappedValue = false }
                            )
                            .transition(.move(edge: isLandscape ? .trailing : .bottom))
                        }
                    }
                }
            } else if let error {
                ContentUnavailableView(
                    "无法开始考试",
                    systemImage: "exclamationmark.triangle",
                    description: Text(error)
                )
            } else {
                ProgressView("正在开始考试…")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .background(Theme.background.ignoresSafeArea())
        .background(
            GeometryReader { geometry in
                Color.clear
                    .onAppear { viewSize = geometry.size }
                    .onChange(of: geometry.size) { viewSize = geometry.size }
            }
        )
        .navigationTitle(reportAttemptId == nil ? (attempt?.exam.title ?? "考试") : "考试报告")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(usesCompactAnswerBar && !submitted ? .hidden : .automatic, for: .navigationBar, .tabBar)
        .task { await start() }
        .task(id: attempt?.exam.sourcePdf?.pdfURL) {
            if let attempt, let path = attempt.exam.sourcePdf?.pdfURL {
                await loadExamPdf(path: path, questions: attempt.exam.questions)
            }
        }
        .onDisappear {
            ticker?.cancel()
            saveTask?.cancel()
            questionInk.flush()
        }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active { questionInk.flush() }
        }
        .fullScreenCover(item: $imagePreview, onDismiss: {
            questionInk.flush()
            inkRevision += 1
        }) { request in
            ExamImagePreview(
                request: request,
                inkFile: questionInk.file(
                    attemptId: attempt?.attemptId ?? "",
                    questionId: request.questionId,
                    block: "paper"
                ),
                store: questionInk,
                toolState: $questionTool
            )
        }
    }

    private func loadExamPdf(path: String, questions: [ExamQuestion]) async {
        guard loadedPdfPath != path || pdfDocument == nil else { return }
        pdfLoadFailed = false
        pdfQuestionPages = [:]
        indexingPdf = false
        guard let url = APIClient.shared.frameURL(path) else {
            pdfLoadFailed = true
            return
        }
        do {
            let data = try await examPdfData(url: url, path: path)
            guard !Task.isCancelled else { return }
            guard let document = PDFDocument(data: data) else {
                pdfLoadFailed = true
                return
            }
            loadedPdfPath = path
            pdfDocument = document
            let numbers = Set(questions.compactMap(originalNumber))
            guard !numbers.isEmpty else { return }
            // 套卷已经带有逐题页码时直接使用，不再为定位题号做整卷 OCR。
            let source = attempt?.exam.sourcePdf
            let missing = questions.compactMap { question -> Int? in
                guard let number = originalNumber(question) else { return nil }
                if let page = question.suggestedPdfPage,
                   let source,
                   page >= source.startPage, page <= source.endPage {
                    return nil
                }
                return number
            }
            let missingNumbers = Set(missing)
            indexingPdf = !missingNumbers.isEmpty
            guard !missingNumbers.isEmpty else { return }
            let (updates, output) = AsyncStream.makeStream(of: [Int: Int].self)
            let indexTask = Task.detached(priority: .utility) {
                defer { output.finish() }
                ExamPdfQuestionIndex.build(data: data, questionNumbers: missingNumbers) { pages in
                    output.yield(pages)
                }
            }
            await withTaskCancellationHandler {
                for await pages in updates {
                    pdfQuestionPages = pages
                }
            } onCancel: {
                indexTask.cancel()
            }
            guard !Task.isCancelled else { return }
            indexingPdf = false
        } catch {
            if !Task.isCancelled { pdfLoadFailed = true }
        }
    }

    private func examPdfData(url: URL, path: String) async throws -> Data {
        let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        let directory = caches.appendingPathComponent("ExamPdfCache", isDirectory: true)
        let name = path.replacingOccurrences(
            of: "[^A-Za-z0-9]+", with: "_", options: .regularExpression
        )
        let file = directory.appendingPathComponent("\(name).pdf")
        if let cached = try? Data(contentsOf: file), !cached.isEmpty {
            return cached
        }
        var lastError: Error?
        for attempt in 0..<3 {
            do {
                let (data, response) = try await URLSession.shared.data(from: url)
                guard (response as? HTTPURLResponse)?.statusCode == 200,
                      !data.isEmpty else {
                    throw URLError(.badServerResponse)
                }
                try? FileManager.default.createDirectory(
                    at: directory, withIntermediateDirectories: true
                )
                try? data.write(to: file, options: .atomic)
                return data
            } catch {
                lastError = error
                if attempt < 2 {
                    try? await Task.sleep(for: .milliseconds(400 * (attempt + 1)))
                }
            }
        }
        throw lastError ?? URLError(.unknown)
    }

    private func scratchQuestions(_ attempt: AttemptStart) -> [(id: String, index: Int)] {
        attempt.exam.questions.enumerated().map {
            (id: $0.element.id, index: originalNumber($0.element) ?? $0.offset + 1)
        }
    }

    private func originalNumber(_ question: ExamQuestion) -> Int? {
        guard attempt?.exam.source == "paper_set", let number = question.questionNo,
              number > 0 else { return nil }
        return number
    }

    private var currentQuestion: ExamQuestion? {
        guard let attempt, attempt.exam.questions.indices.contains(scratchIndex) else {
            return nil
        }
        return attempt.exam.questions[scratchIndex]
    }

    private func currentQuestionImageURL() -> URL? {
        guard let question = currentQuestion else { return nil }
        let paths = ([question.imageURL] + (question.materialImages ?? []))
            .compactMap { $0 }
            .filter { !$0.isEmpty }
        for path in paths {
            if APIClient.shared.frameURL(path) != nil { return APIClient.shared.frameURL(path) }
        }
        return nil
    }

    private func imageBlock(for url: URL, question: ExamQuestion) -> String {
        if let path = question.imageURL, APIClient.shared.frameURL(path) == url {
            return "original"
        }
        if let index = (question.materialImages ?? []).firstIndex(where: {
            APIClient.shared.frameURL($0) == url
        }) {
            return "material-image-\(index)"
        }
        return "original"
    }

    private func previewRequest(
        url: URL, rect: CGRect, origin: CGPoint, question: ExamQuestion
    ) -> ExamImagePreviewRequest {
        ExamImagePreviewRequest(
            url: url,
            questionId: question.id,
            block: imageBlock(for: url, question: question),
            imageRect: rect,
            drawingOrigin: origin
        )
    }

    private func openCurrentQuestionImage() {
        guard let question = currentQuestion, let url = currentQuestionImageURL() else {
            return
        }
        imagePreview = previewRequest(
            url: url,
            rect: paperImageFrames[url] ?? .zero,
            origin: paperDrawingOrigin,
            question: question
        )
    }

    private func selectQuestion(_ index: Int) {
        guard let attempt, attempt.exam.questions.indices.contains(index) else { return }
        questionInk.flush()
        scratchIndex = index
        questionCardHeight = 0
        pdfJumpID = UUID()
        prefetchQuestionImages(attempt.exam, from: index)
    }

    private func pdfJump(_ attempt: AttemptStart, source: ExamSourcePdf) -> ExamPdfJump? {
        guard let pdfJumpID, attempt.exam.questions.indices.contains(scratchIndex) else { return nil }
        let question = attempt.exam.questions[scratchIndex]
        let detectedPage = question.questionNo.flatMap { pdfQuestionPages[$0] }.map { source.startPage + $0 }
        let suggestedPage = question.suggestedPdfPage.flatMap { page in
            page >= source.startPage && page <= source.endPage ? page : nil
        }
        return ExamPdfJump(
            id: pdfJumpID,
            number: originalNumber(question) ?? scratchIndex + 1,
            page: detectedPage ?? suggestedPage,
            isCandidate: detectedPage == nil && suggestedPage != nil
        )
    }

    private func questionPane(_ attempt: AttemptStart) -> some View {
        let panePadding: CGFloat = usesCompactAnswerBar ? 0 : 16
        return VStack(spacing: 0) {
            GeometryReader { available in
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        if let report {
                            submittedCard(report)
                        }
                        if !hasExamPdf, attempt.exam.questions.indices.contains(scratchIndex) {
                            let question = attempt.exam.questions[scratchIndex]
                            questionSurface(question, attempt: attempt, size: available.size)
                            .disabled(submitted || busy)
                        }
                        if let source = attempt.exam.sourcePdf, source.pdfURL != nil {
                            ExamPdfReader(
                                source: source, document: pdfDocument,
                                failed: pdfLoadFailed, attemptId: attempt.attemptId,
                                jump: pdfJump(attempt, source: source),
                                writing: questionWriting && !submitted && !busy,
                                tool: questionTool,
                                acceptsPencilTap: !scratchVisible.wrappedValue || pencilTargetsQuestion,
                                onPencilTap: { questionTool.doubleTap($0) },
                                onBeginDrawing: { pencilTargetsQuestion = true }
                            )
                            .id(attempt.attemptId)
                            .frame(height: max(0, available.size.height - panePadding * 2))
                        }
                    }
                    .padding(panePadding)
                }
                .scrollBounceBehavior(.basedOnSize)
                .id(hasExamPdf ? 0 : scratchIndex)
            }

            if attempt.exam.questions.indices.contains(scratchIndex),
               hasExamPdf || isFocused || (supportsQuestionInk && questionWriting && !submitted) {
                let question = attempt.exam.questions[scratchIndex]
                if hasExamPdf || (question.type != "short" && !question.options.isEmpty) {
                    answerOptions(for: question, compact: true)
                        .disabled(submitted || busy)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 4)
                        .background(Theme.paper)
                }
            }
            if isFocused {
                if attempt.exam.questions.count > 1 {
                    focusNavigation(attempt)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                        .background(Theme.paper)
                }
            } else if attempt.exam.questions.count > 1 {
                HStack {
                    Button("上一题") { selectQuestion(scratchIndex - 1) }
                        .disabled(scratchIndex == 0)
                    Spacer()
                    Button("下一题") { selectQuestion(scratchIndex + 1) }
                        .disabled(scratchIndex + 1 >= attempt.exam.questions.count)
                }
                .buttonStyle(.bordered)
                .padding(.horizontal)
                .padding(.vertical, 8)
                .background(Theme.paper)
            }
            if submitted && busy {
                ProgressView("已交卷，正在批改…")
                    .padding(8)
            }
            if let error {
                Text(error)
                    .font(.footnote)
                    .foregroundStyle(.red)
                    .padding(8)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func compactAnswerBar(_ attempt: AttemptStart) -> some View {
        HStack(spacing: 8) {
            Button { dismiss() } label: {
                Image(systemName: "chevron.left")
                    .frame(width: 40, height: 44)
                    .contentShape(Rectangle())
            }
            .accessibilityLabel("返回考试中心")

            questionPicker(attempt)

            if viewSize.width >= 650 && !isFocused {
                Text(attempt.exam.title)
                    .font(.subheadline)
                    .lineLimit(1)
                    .foregroundStyle(Theme.muted)
            }

            Spacer(minLength: 0)

            if !submitted, currentQuestionImageURL() != nil {
                Button {
                    showAnswerTools = false
                    openCurrentQuestionImage()
                } label: {
                    Image(systemName: "arrow.up.left.and.arrow.down.right")
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .accessibilityLabel("放大题图并涂写")
            }

            Button {
                showAnswerTools.toggle()
            } label: {
                Image(systemName: questionWriting ? (questionTool.eraser ? "eraser" : "pencil.tip") : "ellipsis.circle")
                    .frame(width: 44, height: 44)
                    .contentShape(Rectangle())
            }
            .accessibilityLabel("答题工具")
            .popover(isPresented: $showAnswerTools) {
                answerTools
                    .presentationCompactAdaptation(.popover)
            }
            countdownAndSubmit
        }
        .font(.subheadline)
        .padding(.horizontal, 8)
        .background(Theme.paper)
        .overlay(alignment: .bottom) {
            Rectangle().fill(Theme.line).frame(height: 1)
        }
    }

    private var answerTools: some View {
        VStack(alignment: .leading, spacing: 12) {
            if canFocus {
                Button {
                    showAnswerTools = false
                    focusRequested.toggle()
                } label: {
                    Label(isFocused ? "退出专注答题" : "专注答题", systemImage: "arrow.up.left.and.arrow.down.right")
                }
            }
            Button {
                scratchVisible.wrappedValue.toggle()
                showAnswerTools = false
            } label: {
                Label(scratchVisible.wrappedValue ? "收起草稿" : "打开草稿", systemImage: "square.and.pencil")
            }
            if !submitted {
                questionWritingButton(compact: false)
                if questionWriting {
                    questionInkToolbar
                }
            }
        }
        .buttonStyle(.bordered)
        .padding(16)
        .frame(width: 260)
    }

    @ViewBuilder
    private func questionPicker(_ attempt: AttemptStart) -> some View {
        if attempt.exam.questions.indices.contains(scratchIndex) {
            let question = attempt.exam.questions[scratchIndex]
            let number = originalNumber(question) ?? scratchIndex + 1
            Button {
                showFocusQuestions.toggle()
            } label: {
                Label("第 \(number) 题", systemImage: attempt.exam.warning?.isEmpty == false
                      ? "exclamationmark.circle" : "chevron.down")
                    .fontWeight(.semibold)
                    .monospacedDigit()
                    .lineLimit(1)
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
            }
            .accessibilityHint("显示题号列表")
            .popover(isPresented: $showFocusQuestions) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("已答 \(answeredCount) / \(attempt.exam.questions.count) 题 · 本题 \(Int(question.score)) 分")
                        .font(.caption.bold())
                    if let warning = attempt.exam.warning, !warning.isEmpty {
                        Text(warning).font(.caption).foregroundStyle(Theme.muted)
                    }
                    if let source = attempt.exam.sourcePdf,
                       let jump = pdfJump(attempt, source: source) {
                        if jump.page == nil {
                            Text(indexingPdf ? "正在查找原题页…" : "未定位到原题，可手动翻页。")
                                .font(.caption).foregroundStyle(Theme.muted)
                        } else if jump.isCandidate {
                            Text("已跳到候选页，请核对印刷题号。")
                                .font(.caption).foregroundStyle(Theme.muted)
                        }
                    }
                    focusQuestionGrid(attempt)
                }
                .frame(width: 268)
                .padding(10)
                .presentationCompactAdaptation(.popover)
            }
        }
    }

    private func focusNavigation(_ attempt: AttemptStart) -> some View {
        HStack(spacing: 10) {
            Button {
                selectQuestion(scratchIndex - 1)
            } label: {
                Label("上一题", systemImage: "chevron.left")
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.bordered)
            .disabled(scratchIndex == 0)
            .accessibilityLabel("上一题")

            Button {
                selectQuestion(scratchIndex + 1)
            } label: {
                HStack(spacing: 6) {
                    Text("下一题")
                    Image(systemName: "chevron.right")
                }
                .frame(maxWidth: .infinity, minHeight: 44)
                .contentShape(Rectangle())
            }
            .buttonStyle(.borderedProminent)
            .tint(Theme.accent)
            .disabled(scratchIndex + 1 >= attempt.exam.questions.count)
            .accessibilityLabel("下一题")
        }
    }

    private func header(_ attempt: AttemptStart) -> some View {
        VStack(spacing: 6) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(attempt.exam.title)
                        .font(.subheadline.bold())
                        .lineLimit(1)
                    Text("已答 \(answeredCount) / \(attempt.exam.questions.count) 题")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                    if let warning = attempt.exam.warning,
                       !warning.isEmpty {
                        Text(warning)
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                    }
                    if remaining == 0 {
                        Text("时间到，请手动交卷")
                            .font(.caption2.bold())
                            .foregroundStyle(.red)
                    }
                }
                Spacer()
                if supportsQuestionInk && !submitted {
                    questionWritingButton(compact: viewSize.width < 560)
                }
                if canFocus {
                    Button {
                        showSubmitConfirm = false
                        focusRequested = true
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "arrow.up.left.and.arrow.down.right")
                            if viewSize.width >= 480 { Text("专注答题") }
                        }
                        .font(.subheadline)
                    }
                    .accessibilityLabel("专注答题")
                }
                Button {
                    withAnimation(.easeInOut(duration: 0.22)) {
                        showScratchPanel.toggle()
                    }
                } label: {
                    Image(
                        systemName: showScratchPanel
                            ? "scribble.variable"
                            : "square.and.pencil"
                    )
                    .font(.subheadline)
                    .foregroundStyle(showScratchPanel ? Theme.accent : Theme.ink)
                }
                .accessibilityLabel(showScratchPanel ? "收起草稿" : "打开草稿")
                countdownAndSubmit
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(Theme.paper)
        .overlay(alignment: .bottom) {
            Rectangle().fill(Theme.line).frame(height: 1)
        }
    }

    private func questionWritingButton(compact: Bool) -> some View {
        let title = questionWriting ? "结束涂写" : "题上涂写"
        return Button {
            questionWriting.toggle()
            pencilTargetsQuestion = questionWriting
            if !questionWriting { questionInk.flush() }
        } label: {
            HStack(spacing: 4) {
                Image(systemName: questionWriting ? "checkmark" : "pencil.tip")
                if !compact { Text(title) }
            }
        }
        .accessibilityLabel(title)
        .font(.subheadline)
        .buttonStyle(.bordered)
        .tint(questionWriting ? Theme.accent : Theme.ink)
    }

    private var countdownAndSubmit: some View {
        HStack(spacing: 16) {
            timerControl
            if !submitted {
                Button("交卷", role: .destructive) { showSubmitConfirm = true }
                    .buttonStyle(.borderedProminent)
                    .tint(.red)
                    .disabled(busy || changingTimer)
                    .confirmationDialog(
                        "确认交卷？", isPresented: $showSubmitConfirm, titleVisibility: .visible
                    ) {
                        Button("交卷并判分", role: .destructive) {
                            Task { await submit() }
                        }
                        Button("继续作答", role: .cancel) {}
                    } message: {
                        Text("已作答 \(answeredCount) / \(attempt?.exam.questions.count ?? 0) 题")
                    }
            }
        }
        .fixedSize(horizontal: true, vertical: false)
    }

    private var questionInkToolbar: some View {
        HStack(spacing: 12) {
            Button {
                pencilTargetsQuestion = true
                questionTool.eraser.toggle()
                questionTool.apply()
            } label: {
                Label(questionTool.eraser ? "橡皮擦" : "笔尖",
                      systemImage: questionTool.eraser ? "eraser" : "pencil.tip")
            }
            .accessibilityLabel(questionTool.eraser ? "当前工具：橡皮擦" : "当前工具：笔尖")
            ColorPicker("笔色", selection: Binding(
                get: { Color(uiColor: questionTool.color) },
                set: { questionTool.color = UIColor($0); selectQuestionPen() }
            ), supportsOpacity: false)
            .labelsHidden()
            Slider(value: $questionTool.width, in: 1...10, step: 0.5)
                .accessibilityLabel("笔画粗细")
                .onChange(of: questionTool.width) { selectQuestionPen() }
            Spacer(minLength: 0)
        }
        .font(.subheadline)
        .buttonStyle(.bordered)
    }

    private func selectQuestionPen() {
        pencilTargetsQuestion = true
        questionTool.eraser = false
        questionTool.apply()
    }

    private func palette(_ attempt: AttemptStart) -> some View {
        ScrollViewReader { proxy in
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 4) {
                    ForEach(Array(attempt.exam.questions.enumerated()), id: \.offset) { index, question in
                        questionNumberButton(index, question: question) { selectQuestion(index) }
                            .id(index)
                    }
                }
                .padding(.horizontal)
            }
            .onChange(of: scratchIndex) { _, index in
                withAnimation { proxy.scrollTo(index, anchor: .center) }
            }
        }
        .background(Theme.background)
    }

    private func focusQuestionGrid(_ attempt: AttemptStart) -> some View {
        ScrollView {
            LazyVGrid(columns: Array(repeating: GridItem(.fixed(44), spacing: 4), count: 5)) {
                ForEach(Array(attempt.exam.questions.enumerated()), id: \.offset) { index, question in
                    questionNumberButton(index, question: question) {
                        showFocusQuestions = false
                        selectQuestion(index)
                    }
                }
            }
            .padding(12)
        }
        .frame(width: 268, height: min(380, CGFloat((attempt.exam.questions.count + 4) / 5) * 48 + 24))
        .accessibilityLabel("答题卡")
    }

    private func questionNumberButton(
        _ index: Int, question: ExamQuestion, action: @escaping () -> Void
    ) -> some View {
        let number = originalNumber(question) ?? index + 1
        let answered = !(answers[question.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !(multipleAnswers[question.id] ?? []).isEmpty
        let selected = scratchIndex == index
        return Button(action: action) {
            Text("\(number)")
                .font(.caption.bold())
                .frame(width: 32, height: 32)
                .foregroundStyle(answered ? Theme.onAccent : Theme.ink)
                .background(answered ? Theme.accent : Theme.paper, in: Circle())
                .overlay {
                    Circle().strokeBorder(selected ? Theme.accent : Theme.line, lineWidth: selected ? 2 : 1)
                }
                .frame(minWidth: 44, minHeight: 44)
                .background(selected ? Theme.accentSoft : Color.clear, in: RoundedRectangle(cornerRadius: 8))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("第 \(number) 题，\(answered ? "已答" : "未答")")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private var timeText: String {
        String(format: "%02d:%02d", max(remaining, 0) / 60, max(remaining, 0) % 60)
    }

    private var timerControl: some View {
        Button {
            Task { await toggleTimer() }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: submitted || remaining == 0 ? "clock" : timerPaused ? "play.fill" : "pause.fill")
                VStack(alignment: .leading, spacing: 1) {
                    Text(timeText)
                        .font(.subheadline.bold().monospacedDigit())
                    if !usesCompactAnswerBar && !submitted && (remaining > 0 || timerPaused) {
                        Text(timerPaused ? "已暂停 · 继续" : "暂停")
                            .font(.caption2)
                    }
                }
            }
            .foregroundStyle(timerPaused ? Theme.accent : remaining < 60 ? .red : Theme.ink)
            .padding(.horizontal, 8)
            .frame(minHeight: 44)
            .fixedSize(horizontal: true, vertical: false)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(submitted || busy || changingTimer || (remaining == 0 && !timerPaused))
        .accessibilityLabel(
            timerPaused ? "继续计时，已暂停 \(timeText)"
                : remaining == 0 ? "计时结束" : "暂停计时，剩余 \(timeText)"
        )
    }

    private func applyTimer(paused: Bool, milliseconds: Int) {
        ticker?.cancel()
        timerPaused = paused
        remaining = Int(ceil(Double(milliseconds) / 1000))
        guard !paused && remaining > 0 else { return }
        let clock = ContinuousClock()
        let deadline = clock.now.advanced(by: .milliseconds(milliseconds))
        ticker = Task {
            while !Task.isCancelled && remaining > 0 {
                try? await Task.sleep(for: .milliseconds(250))
                guard !Task.isCancelled else { break }
                let elapsed = clock.now.duration(to: deadline).components
                remaining = max(0, Int(elapsed.seconds) + (elapsed.attoseconds > 0 ? 1 : 0))
            }
        }
    }

    private func toggleTimer() async {
        guard let attempt, !submitted, !busy, !changingTimer else { return }
        changingTimer = true
        error = nil
        defer { changingTimer = false }
        do {
            let state = try await APIClient.shared.setAttemptTimer(
                attemptId: attempt.attemptId, paused: !timerPaused
            )
            applyTimer(paused: state.paused, milliseconds: state.remainingMilliseconds)
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func start() async {
        guard attempt == nil, reportAttemptId == nil, !opening else { return }
        opening = true
        defer { opening = false }
        do {
            let started: AttemptStart
            if let existingAttemptId {
                switch try await APIClient.shared.examAttemptState(attemptId: existingAttemptId) {
                case .inProgress(let active):
                    started = active
                case .submitted(let id):
                    reportAttemptId = id
                    return
                }
            } else {
                started = try await APIClient.shared.startAttempt(examId: examId)
            }
            error = nil
            focusShowsScratch = started.exam.sourcePdf?.pdfURL != nil
            attempt = started
            prefetchQuestionImages(started.exam, from: scratchIndex)
            scratchStore.load(examId: examId)
            for question in started.exam.questions {
                guard let value = started.answers[question.id] else { continue }
                if question.type == "multiple" {
                    multipleAnswers[question.id] = Set(value.keys)
                } else if case let .string(text) = value {
                    answers[question.id] = text
                }
            }
            applyTimer(
                paused: started.timerPaused ?? false,
                milliseconds: started.remainingMilliseconds ?? started.remainingSeconds * 1000
            )
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func prefetchQuestionImages(_ exam: ExamTake, from index: Int = 0) {
        guard !exam.questions.isEmpty else { return }
        let start = min(max(index, 0), exam.questions.count - 1)
        let ordered = Array(exam.questions[start...]) + Array(exam.questions[..<start])
        var urls: [URL] = []
        let source = exam.sourcePdf
        for question in ordered {
            if let path = question.imageURL, let url = APIClient.shared.frameURL(path) {
                urls.append(url)
            }
            for path in question.materialImages ?? [] {
                if let url = APIClient.shared.frameURL(path) { urls.append(url) }
            }
            if let source, source.pdfURL == nil, question.useOriginalPdf == true {
                let page = question.suggestedPdfPage ?? source.startPage
                if let url = APIClient.shared.frameURL(
                    "/api/materials/\(source.materialId)/page-images/\(page)"
                ) {
                    urls.append(url)
                }
            }
        }
        RemoteImageLoader.shared.prefetch(urls)
    }

    @ViewBuilder
    private func questionSurface(_ question: ExamQuestion, attempt: AttemptStart, size: CGSize) -> some View {
        if supportsQuestionInk {
            ExamQuestionPaper(
                availableWidth: size.width, availableHeight: size.height,
                drawingOriginY: -(previousQuestionHeaderHeight + 8),
                cardHeight: questionCardHeight,
                centerVertically: usesCompactAnswerBar,
                file: questionInk.file(attemptId: attempt.attemptId, questionId: question.id, block: "paper"),
                store: questionInk, writing: questionWriting && !submitted && !busy,
                tool: questionTool.tool,
                acceptsPencilTap: !scratchVisible.wrappedValue || pencilTargetsQuestion,
                revision: inkRevision,
                onPencilTap: { questionTool.doubleTap($0) },
                onBeginDrawing: { pencilTargetsQuestion = true },
                onOpenImage: { url, rect, origin in
                    imagePreview = previewRequest(
                        url: url, rect: rect, origin: origin, question: question
                    )
                },
                onLayout: { frames, origin in
                    paperImageFrames = frames
                    paperDrawingOrigin = origin
                }
            ) {
                questionView(index: scratchIndex + 1, question: question)
            }
        } else {
            questionView(index: scratchIndex + 1, question: question)
        }
    }

    private func questionView(index: Int, question: ExamQuestion) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if !usesCompactAnswerBar {
                questionHeading(index: index, question: question)
            }
            questionContents(question)

            if question.type == "short" {
                TextEditor(text: binding(for: question.id))
                    .frame(minHeight: 100)
                    .padding(6)
                    .scrollContentBackground(.hidden)
                    .foregroundStyle(Theme.ink)
                    .background(Theme.paper)
                    .overlay(
                        RoundedRectangle(cornerRadius: 10).stroke(Theme.line)
                    )
                    .clipShape(RoundedRectangle(cornerRadius: 10))
            }
        }
        .background(alignment: .top) {
            if usesCompactAnswerBar {
                // Measure the retired heading so existing whole-page ink follows the content.
                questionHeading(index: index, question: question)
                    .hidden()
                    .onGeometryChange(for: CGFloat.self, of: { $0.size.height }) {
                        previousQuestionHeaderHeight = $0
                    }
            }
        }
        .padding(12)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line).allowsHitTesting(false))
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .shadow(
            color: .black.opacity(usesCompactAnswerBar ? 0.07 : 0),
            radius: usesCompactAnswerBar ? 16 : 0,
            y: usesCompactAnswerBar ? 5 : 0
        )
        .onGeometryChange(for: CGFloat.self, of: { $0.size.height }) { height in
            if abs(questionCardHeight - height) > 0.5 {
                questionCardHeight = height
            }
        }
    }

    private func questionHeading(index: Int, question: ExamQuestion) -> some View {
        let hasDraft = !(scratchStore.drafts[question.id]?.drawing.isEmpty ?? true)
        return HStack {
            Text(originalNumber(question).map { "原题第 \($0) 题" } ?? "第 \(index) 题")
                .font(.caption.bold())
                .foregroundStyle(Theme.accent)
            Text(question.knowledgePointName)
                .font(.caption2)
                .foregroundStyle(Theme.muted)
            if originalNumber(question) != nil, let count = attempt?.exam.questions.count {
                Text("练习进度 \(index)/\(count)")
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
            }
            Spacer()
            if !isFocused {
                Button {
                    withAnimation(.easeInOut(duration: 0.22)) {
                        showScratchPanel = true
                    }
                } label: {
                    Label(
                        hasDraft ? "草稿已写" : "草稿",
                        systemImage: hasDraft
                            ? "scribble.variable"
                            : "square.and.pencil"
                    )
                    .font(.caption2)
                    .foregroundStyle(hasDraft ? Theme.accent : Theme.muted)
                }
                .buttonStyle(.plain)
            }
            Text("\(Int(question.score)) 分")
                .font(.caption2)
                .foregroundStyle(Theme.muted)
        }
    }

    private func questionContents(_ question: ExamQuestion) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if let text = question.contextText, !text.isEmpty {
                questionInkBlock("material", question: question) {
                    QuestionContextPanel(text: text, warning: nil, pages: nil, materialId: nil)
                }
            }
            QuestionContextPanel(
                text: nil, warning: question.contextReview,
                pages: question.sourcePages, materialId: question.materialId
            )
            questionInkBlock("stem", question: question) {
                MathText(content: question.stem)
                    .font(.subheadline)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, supportsQuestionInk ? 8 : 0)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            if question.useOriginalPdf == true, let source = attempt?.exam.sourcePdf,
               source.pdfURL == nil {
                OriginalPdfQuestion(source: source, suggestedPage: question.suggestedPdfPage) { page, image in
                    AnyView(questionInkBlock("page-\(page)", question: question) {
                        image.resizable().scaledToFit()
                    })
                }
                .id(pdfJumpID)
            } else {
                let materialPaths = (question.materialImages ?? []).filter { !$0.isEmpty }
                if !materialPaths.isEmpty {
                    sourceImages("查看共用材料", paths: materialPaths, block: "material-image", question: question)
                }
                if let path = question.imageURL, !path.isEmpty {
                    if supportsQuestionInk {
                        questionImage(path, block: "original", question: question)
                    } else {
                        sourceImages("查看原题图片", paths: [path], block: "original", question: question)
                    }
                }
            }
            if question.type != "short" {
                questionInkBlock("options", question: question) {
                    answerOptions(for: question)
                }
            }
        }
    }

    @ViewBuilder
    private func questionInkBlock<Content: View>(
        _ block: String, question: ExamQuestion,
        @ViewBuilder content: @escaping () -> Content
    ) -> some View {
        if supportsQuestionInk, let attempt {
            LegacyExamInk(
                file: questionInk.file(attemptId: attempt.attemptId, questionId: question.id, block: block),
                store: questionInk, content: content
            )
        } else {
            content()
        }
    }

    @ViewBuilder
    private func answerOptions(for question: ExamQuestion, compact: Bool = false) -> some View {
        if question.options.isEmpty {
            Text("这道题缺少可选项，请查看原题或重新解析套题。")
                .font(.footnote)
                .foregroundStyle(Theme.muted)
        }
        let layout = !compact && attempt?.exam.sourcePdf?.pdfURL == nil
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
            : AnyLayout(HStackLayout(spacing: 6))
        layout {
            ForEach(Array(question.options.enumerated()), id: \.offset) { _, option in
                let multiple = question.type == "multiple"
                let selected = multiple
                    ? (multipleAnswers[question.id] ?? []).contains(option.key)
                    : answers[question.id] == option.key
                Button {
                    if multiple {
                        var selection = multipleAnswers[question.id] ?? []
                        if !selection.insert(option.key).inserted {
                            selection.remove(option.key)
                        }
                        multipleAnswers[question.id] = selection
                    } else {
                        answers[question.id] = option.key
                    }
                    scheduleAutosave()
                } label: {
                    HStack(alignment: .top, spacing: 8) {
                        Text(option.key)
                            .font(.caption.bold())
                            .frame(width: 24, height: 24)
                            .foregroundStyle(selected ? Theme.onAccent : Theme.ink)
                            .background(selected ? Theme.accent : Theme.line.opacity(0.5), in: Circle())
                        if !compact {
                            MathText(content: option.text).allowsHitTesting(false)
                                .font(.subheadline)
                                .multilineTextAlignment(.leading)
                        }
                    }
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: compact ? .center : .leading)
                    .padding(.horizontal, 8)
                    .background(selected ? Theme.accentSoft : Theme.paper, in: RoundedRectangle(cornerRadius: 8))
                    .overlay {
                        if compact {
                            RoundedRectangle(cornerRadius: 8)
                                .strokeBorder(selected ? Theme.accent : Theme.line)
                                .allowsHitTesting(false)
                        }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
    }

    private func sourceImages(_ title: String, paths: [String], block: String, question: ExamQuestion) -> some View {
        DisclosureGroup(title) {
            ForEach(Array(paths.enumerated()), id: \.offset) { index, path in
                questionImage(path, block: "\(block)-\(index)", question: question)
            }
        }
        .font(.subheadline)
    }

    @ViewBuilder
    private func questionImage(_ path: String, block: String, question: ExamQuestion) -> some View {
        if let url = APIClient.shared.frameURL(path) {
            RemoteImage(url: url, retryToken: imageReloadToken) { phase in
                switch phase {
                case .success(let image):
                    questionInkBlock(block, question: question) {
                        ExamQuestionImageButton(
                            url: url,
                            questionId: question.id,
                            block: block,
                            onOpen: { imagePreview = $0 }
                        ) {
                            image.resizable().scaledToFit()
                                .overlay(alignment: .bottomTrailing) {
                                    Image(systemName: "arrow.up.left.and.arrow.down.right")
                                        .frame(width: 44, height: 44)
                                        .background(.regularMaterial, in: Circle())
                                        .padding(8)
                                }
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("放大题图")
                        .background {
                            GeometryReader { geometry in
                                Color.clear.preference(key: ExamImageFrames.self, value: [
                                    url: geometry.frame(in: .named("exam-question-paper"))
                                ])
                            }
                        }
                    }
                case .failure:
                    Button("图片加载失败，点按重试") {
                        imageReloadToken += 1
                    }
                    .font(.footnote)
                    .foregroundStyle(Theme.muted)
                    .padding(.vertical, 8)
                default:
                    ProgressView().frame(maxWidth: .infinity, minHeight: 72)
                }
            }
        }
    }

    private func binding(for id: String) -> Binding<String> {
        Binding(
            get: { answers[id] ?? "" },
            set: {
                answers[id] = $0
                scheduleAutosave()
            }
        )
    }

    private func scheduleAutosave() {
        saveTask?.cancel()
        saveTask = Task {
            try? await Task.sleep(for: .seconds(1))
            guard !Task.isCancelled, let attempt else { return }
            try? await APIClient.shared.saveAnswers(
                attemptId: attempt.attemptId,
                answers: payload(attempt)
            )
        }
    }

    private func payload(_ attempt: AttemptStart) -> [[String: Any]] {
        attempt.exam.questions.map { question in
            let response: Any
            if question.type == "multiple" {
                response = (multipleAnswers[question.id] ?? []).sorted()
            } else {
                response = answers[question.id] ?? ""
            }
            return ["question_id": question.id, "response": response]
        }
    }

    private func submit() async {
        guard let attempt, !busy, !changingTimer else { return }
        guard !submitted else { return }
        questionInk.flush()
        busy = true
        error = nil
        saveTask?.cancel()
        defer { busy = false }
        do {
            try await APIClient.shared.submitAttempt(
                attemptId: attempt.attemptId,
                answers: payload(attempt)
            )
            ticker?.cancel()
            submitted = true
            report = try await APIClient.shared.waitForAttemptReport(attemptId: attempt.attemptId)
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func submittedCard(_ report: AttemptReport) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("已交卷")
                    .font(.headline)
                Spacer()
                Text("\(Int(report.score)) / \(Int(report.totalScore)) 分")
                    .font(.headline)
                    .foregroundStyle(Theme.accent)
            }
            Text(report.summary)
                .font(.caption)
                .foregroundStyle(Theme.muted)
            NavigationLink {
                ReportView(attemptId: report.attemptId)
            } label: {
                HStack {
                    Text("查看完整报告")
                        .font(.subheadline.bold())
                    Spacer()
                    Image(systemName: "arrow.right")
                }
                .padding(10)
                .background(Theme.accentSoft)
                .clipShape(RoundedRectangle(cornerRadius: 10))
            }
        }
        .padding(12)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }
}

private struct ExamPdfJump {
    let id: UUID
    let number: Int
    let page: Int?
    let isCandidate: Bool
}

private struct ExamPdfReader: View {
    let source: ExamSourcePdf
    let document: PDFDocument?
    let failed: Bool
    let attemptId: String
    let jump: ExamPdfJump?
    let writing: Bool
    let tool: ScratchToolState
    let acceptsPencilTap: Bool
    let onPencilTap: (UIPencilPreferredAction) -> Void
    let onBeginDrawing: () -> Void

    var body: some View {
        if let document {
            InlineExamPdf(
                document: document, attemptId: attemptId, sourceStartPage: source.startPage,
                jump: jump, writing: writing, erasing: tool.eraser, color: tool.color,
                width: tool.width, acceptsPencilTap: writing && acceptsPencilTap,
                onPencilTap: onPencilTap, onBeginDrawing: onBeginDrawing
            )
        } else if failed {
            ScrollView {
                Text("PDF 无法载入，可按页查看原图。")
                OriginalPdfQuestion(source: source, suggestedPage: jump?.page, jumpID: jump?.id)
            }
        } else {
            ProgressView("正在打开原 PDF…")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

private struct InlineExamPdf: UIViewRepresentable {
    let document: PDFDocument
    let attemptId: String
    let sourceStartPage: Int
    let jump: ExamPdfJump?
    let writing: Bool
    let erasing: Bool
    let color: UIColor
    let width: CGFloat
    let acceptsPencilTap: Bool
    var onPencilTap: (UIPencilPreferredAction) -> Void
    var onBeginDrawing: () -> Void
    @Environment(\.scenePhase) private var scenePhase

    func makeCoordinator() -> ExamPdfInk {
        ExamPdfInk(attemptId: attemptId)
    }

    func makeUIView(context: Context) -> PositionPreservingPDFView {
        let view = PositionPreservingPDFView()
        view.displayMode = .singlePageContinuous
        view.autoScales = true
        if UIDevice.current.userInterfaceIdiom == .pad {
            view.pageOverlayViewProvider = context.coordinator
            view.addInteraction(context.coordinator.pencilInteraction)
            context.coordinator.observeZoom(of: view)
        }
        view.document = document
        return view
    }

    func updateUIView(_ view: PositionPreservingPDFView, context: Context) {
        let ink = context.coordinator
        ink.onPencilTap = onPencilTap
        ink.onBeginDrawing = onBeginDrawing
        ink.pencilInteraction.isEnabled = acceptsPencilTap
        ink.setTool(writing: writing, erasing: erasing, color: color, width: width)
        if view.isInMarkupMode != writing { view.isInMarkupMode = writing }
        if view.document !== document { view.document = document }
        view.requestJump(jump, sourceStartPage: sourceStartPage)
        if scenePhase != .active { ink.flush() }
    }

    static func dismantleUIView(_ view: PositionPreservingPDFView, coordinator: ExamPdfInk) {
        coordinator.stopObservingZoom(of: view)
        view.pageOverlayViewProvider = nil
        coordinator.flush()
    }
}

/// PDFKit 条件变化时重新适配宽度，同时保留当前页内的位置。
private final class PositionPreservingPDFView: PDFView {
    private var lastLayoutSize = CGSize.zero
    private var appliedJump: UUID?
    private var pendingJump: (id: UUID, index: Int)?

    func requestJump(_ jump: ExamPdfJump?, sourceStartPage: Int) {
        guard let jump, jump.id != appliedJump, let page = jump.page else {
            pendingJump = nil
            return
        }
        pendingJump = (jump.id, page - sourceStartPage)
        setNeedsLayout()
    }

    override func layoutSubviews() {
        let size = bounds.size
        let resized = size.width > 0 && size.height > 0
            && lastLayoutSize != .zero && size != lastLayoutSize
        let destination = resized ? currentDestination : nil
        if size.width > 0 && size.height > 0 { lastLayoutSize = size }

        super.layoutSubviews()

        if let jump = pendingJump, size.width > 0, size.height > 0,
           let document, (0..<document.pageCount).contains(jump.index),
           let page = document.page(at: jump.index) {
            pendingJump = nil
            appliedJump = jump.id
            // The reader may have been scrolled manually since the last question.
            if currentPage.map({ document.index(for: $0) }) != jump.index {
                go(to: page)
                return
            }
        }

        if let destination, let page = destination.page {
            go(to: PDFDestination(page: page, at: destination.point))
        }
    }
}

private struct OriginalPdfQuestion: View {
    let source: ExamSourcePdf
    let suggestedPage: Int?
    let jumpID: UUID?
    let annotateImage: ((Int, Image) -> AnyView)?
    @State private var page: Int

    init(
        source: ExamSourcePdf, suggestedPage: Int?, jumpID: UUID? = nil,
        annotateImage: ((Int, Image) -> AnyView)? = nil
    ) {
        self.source = source
        self.suggestedPage = suggestedPage
        self.jumpID = jumpID
        self.annotateImage = annotateImage
        _page = State(initialValue: suggestedPage ?? source.startPage)
    }

    var body: some View {
        VStack(spacing: 8) {
            HStack {
                Button("上一页") { page -= 1 }
                    .disabled(page <= source.startPage)
                Spacer()
                Picker("PDF 页码", selection: $page) {
                    ForEach(source.startPage...source.endPage, id: \.self) { number in
                        Text("PDF 第 \(number) 页").tag(number)
                    }
                }
                Spacer()
                Button("下一页") { page += 1 }
                    .disabled(page >= source.endPage)
            }
            .buttonStyle(.bordered)
            if let url = APIClient.shared.frameURL(
                "/api/materials/\(source.materialId)/page-images/\(page)"
            ) {
                RemoteImage(url: url) { phase in
                    switch phase {
                    case .success(let image):
                        if let annotateImage {
                            annotateImage(page, image)
                        } else {
                            image.resizable().scaledToFit()
                        }
                    case .failure:
                        Text("PDF 原页加载失败。").foregroundStyle(Theme.muted)
                    default:
                        ProgressView().frame(maxWidth: .infinity, minHeight: 72)
                    }
                }
                .id(page)
            }
        }
        .onChange(of: jumpID) {
            if let suggestedPage { page = suggestedPage }
        }
    }
}

private struct ExamMistakesView: View {
    @State private var mistakes: [ExamMistake] = []
    @State private var loading = true
    @State private var error: String?

    var body: some View {
        List {
            if loading {
                ProgressView("正在读取错题…")
            } else if let error {
                Text(error).foregroundStyle(.red)
                Button("重试") { Task { await load() } }
            } else if mistakes.isEmpty {
                ContentUnavailableView("还没有错题", systemImage: "bookmark")
            }
            ForEach(mistakes) { item in
                NavigationLink {
                    ReportView(attemptId: item.attemptId, focusedQuestionId: item.questionId)
                } label: {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(item.questionNo.map { "原题第 \($0) 题 · \(item.examTitle)" } ?? item.stem)
                            .font(.subheadline.bold())
                            .lineLimit(2)
                        Text("你的答案 \(item.userAnswer?.display ?? "未作答") · 正确答案 \(item.correctAnswer?.display ?? "—")")
                            .font(.caption)
                            .foregroundStyle(Theme.muted)
                        Text("错 \(item.timesWrong) 次 · \(item.reviewStatus == "ready" ? "已有解析" : "查看作答")")
                            .font(.caption2)
                            .foregroundStyle(Theme.accent)
                        if let skillNames = item.skillNames, !skillNames.isEmpty {
                            Text(skillNames.joined(separator: "、"))
                                .font(.caption2)
                                .foregroundStyle(Theme.muted)
                        }
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .themeScreenBackground()
        .navigationTitle("错题集")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        defer { loading = false }
        do {
            mistakes = try await APIClient.shared.examMistakes()
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }
}

struct ReportView: View {
    let attemptId: String
    var focusedQuestionId: String? = nil

    @EnvironmentObject private var store: AppStore
    @State private var report: AttemptReport?
    @State private var loading = true
    @State private var error: String?
    @State private var canRetryGrade = false
    @State private var retryingGrade = false
    @State private var reviews: [String: MistakeReview] = [:]
    @State private var reviewing: Set<String> = []
    @State private var reviewErrors: [String: String] = [:]

    var body: some View {
        Group {
            if loading {
                ProgressView("正在读取批改报告…")
            } else if let report {
                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 14) {
                            summaryCard(report)
                            if !report.masteryChanges.isEmpty {
                                masteryCard(report.masteryChanges)
                            }
                            if let changes = report.skillChanges, !changes.isEmpty {
                                skillChangeCard(changes)
                            }
                            ForEach(Array(report.questions.enumerated()), id: \.element.id) {
                                index, feedback in
                                feedbackCard(feedback, index: index).id(feedback.id)
                            }
                            askGraderCard(report)
                        }
                        .padding()
                    }
                    .onAppear {
                        if let focusedQuestionId { proxy.scrollTo(focusedQuestionId, anchor: .top) }
                    }
                }
            } else {
                VStack(spacing: 12) {
                    ContentUnavailableView(
                        "报告不可用",
                        systemImage: "doc.text.magnifyingglass",
                        description: Text(error ?? "没有找到这份报告。")
                    )
                    if canRetryGrade {
                        Button {
                            Task { await retryGrade() }
                        } label: {
                            if retryingGrade {
                                ProgressView()
                            } else {
                                Text("重试批改")
                                    .font(.subheadline.bold())
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(retryingGrade)
                    }
                }
            }
        }
        .background(Theme.background.ignoresSafeArea())
        .navigationTitle("批改报告")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        loading = true
        defer { loading = false }
        do {
            report = try await APIClient.shared.waitForAttemptReport(attemptId: attemptId)
            error = nil
            canRetryGrade = false
        } catch {
            let message = error.localizedDescription
            self.error = message
            canRetryGrade = message.contains("批改失败")
        }
    }

    private func retryGrade() async {
        retryingGrade = true
        defer { retryingGrade = false }
        do {
            try await APIClient.shared.retryAttemptGrading(attemptId: attemptId)
            error = nil
            canRetryGrade = false
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func askGraderCard(_ report: AttemptReport) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("想问改卷老师？")
                .font(.subheadline.bold())
            Text("跳到对话追问这套卷子，它会带着这次的成绩和错题一起看。")
                .font(.caption)
                .foregroundStyle(Theme.muted)
            Button {
                store.askAboutAttempt(
                    "这套卷子我哪块最薄弱？",
                    attemptId: report.attemptId
                )
            } label: {
                HStack {
                    Text("去对话问改卷老师")
                        .font(.subheadline.bold())
                    Spacer()
                    Image(systemName: "arrow.right")
                }
                .padding(10)
                .background(Theme.accentSoft)
                .clipShape(RoundedRectangle(cornerRadius: 10))
            }
            .buttonStyle(.plain)
        }
        .padding(12)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func summaryCard(_ report: AttemptReport) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                Text("\(Int(report.score))")
                    .font(.system(size: 40, weight: .bold))
                    .foregroundStyle(Theme.ink)
                Text("/ \(Int(report.totalScore)) 分")
                    .font(.subheadline)
                    .foregroundStyle(Theme.muted)
                Spacer()
                Text("\(Int(report.percentage))%")
                    .font(.title3.bold())
                    .foregroundStyle(Theme.accent)
            }
            Text(report.examTitle)
                .font(.subheadline)
                .foregroundStyle(Theme.muted)
            Text(report.summary)
                .font(.subheadline)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 12) {
                Text("错题集 \(report.errorBookAdded)")
                Text("掌握度变化 \(report.masteryChanges.count) 个")
            }
            .font(.caption2)
            .foregroundStyle(Theme.muted)
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func masteryCard(_ changes: [MasteryChange]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("掌握度变化")
                .font(.headline)
            ForEach(changes) { change in
                HStack {
                    Text(change.knowledgePointName)
                        .font(.subheadline)
                    Spacer()
                    Text("\(Int(change.before)) → \(Int(change.after))")
                        .font(.caption)
                        .foregroundStyle(
                            change.after >= change.before ? Theme.accent : .red
                        )
                }
            }
        }
        .padding(14)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func skillChangeCard(_ changes: [SkillChange]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("技能掌握度")
                .font(.headline)
            ForEach(changes) { change in
                HStack {
                    Text(change.skillName).font(.subheadline)
                    Spacer()
                    Text("\(Int(change.before)) → \(Int(change.after))")
                        .font(.caption)
                        .foregroundStyle(
                            change.after >= change.before ? Theme.accent : .red
                        )
                }
            }
            Text("可到「知识 → 技能地图」查看完整状态")
                .font(.caption2)
                .foregroundStyle(Theme.muted)
        }
        .padding(14)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func feedbackCard(_ feedback: QuestionFeedback, index: Int) -> some View {
        let correct = feedback.isCorrect == true
        let correctKeys = feedback.correctAnswer?.keys ?? []
        let userKeys = feedback.userAnswer?.keys ?? []
        let review = reviews[feedback.id] ?? feedback.review
        return VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 8) {
                Text("第 \(index + 1) 题")
                    .font(.caption.bold())
                    .foregroundStyle(Theme.ink)
                Text(typeLabel(feedback.type))
                    .font(.caption2)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Theme.line.opacity(0.4))
                    .clipShape(Capsule())
                if !feedback.knowledgePointName.isEmpty {
                    Text(feedback.knowledgePointName)
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }
                if let number = feedback.questionNo {
                    Text("原题 \(number)")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }
                Spacer()
                Text(correct ? "正确" : "错误")
                    .font(.caption2.bold())
                    .foregroundStyle(correct ? Theme.accent : .red)
                Text("\(feedback.score)/\(feedback.maxScore)")
                    .font(.caption.bold())
            }
            if let paths = feedback.materialImages, !paths.isEmpty {
                ForEach(paths, id: \.self) { path in
                    if let url = APIClient.shared.frameURL(path) {
                        RemoteImage(url: url) { phase in
                            if let image = phase.image {
                                image.resizable().scaledToFit()
                            } else if phase.error != nil {
                                Text("图片加载失败").font(.caption).foregroundStyle(Theme.muted)
                            } else {
                                RoundedRectangle(cornerRadius: 10)
                                    .fill(Theme.line.opacity(0.3))
                                    .frame(height: 160)
                            }
                        }
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                    }
                }
            }
            QuestionContextPanel(
                text: feedback.contextText, warning: feedback.contextReview,
                pages: feedback.sourcePages, materialId: feedback.materialId
            )
            MathText(content: review?.sourceStem ?? feedback.stem)
                .font(.subheadline)
                .fixedSize(horizontal: false, vertical: true)
            if let path = feedback.imageURL,
               let url = APIClient.shared.frameURL(path) {
                RemoteImage(url: url) { phase in
                    if let image = phase.image {
                        image.resizable().scaledToFit()
                    } else if phase.error != nil {
                        Text("图片加载失败").font(.caption).foregroundStyle(Theme.muted)
                    } else {
                        RoundedRectangle(cornerRadius: 10)
                            .fill(Theme.line.opacity(0.3))
                            .frame(height: 160)
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 10))
            }

            if feedback.type == "short" {
                answerBlock("你的答案", feedback.userAnswer?.display ?? "未作答", correct)
                answerBlock(
                    "参考答案",
                    feedback.correctAnswer?.display ?? "未提供",
                    true,
                    neutral: true
                )
                if !feedback.rubric.isEmpty {
                    VStack(alignment: .leading, spacing: 3) {
                        ForEach(feedback.rubric) { point in
                            let hit = feedback.hitPoints.contains {
                                $0.point == point.point
                            }
                            HStack(alignment: .top, spacing: 5) {
                                Image(
                                    systemName: hit
                                        ? "checkmark.circle.fill"
                                        : "circle"
                                )
                                .foregroundStyle(hit ? Theme.accent : Theme.muted)
                                Text("\(point.point)（\(Int(point.score)) 分）")
                                    .font(.caption2)
                                    .foregroundStyle(hit ? Theme.ink : Theme.muted)
                            }
                        }
                        if !feedback.missedPoints.isEmpty {
                            Text("未覆盖：\(feedback.missedPoints.joined(separator: "、"))")
                                .font(.caption2)
                                .foregroundStyle(.red)
                        }
                    }
                    .padding(8)
                    .background(Theme.paper)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                }
            } else {
                ForEach(review?.sourceOptions ?? feedback.options) { option in
                    let isCorrectOption = correctKeys.contains(option.key)
                    let isUserOption = userKeys.contains(option.key)
                    HStack(alignment: .top, spacing: 8) {
                        Text(option.key)
                            .font(.caption.bold())
                            .frame(width: 20, height: 20)
                            .background(
                                isCorrectOption
                                    ? Theme.accent
                                    : isUserOption ? Color.red.opacity(0.7)
                                    : Theme.line.opacity(0.5)
                            )
                            .foregroundStyle(
                                isCorrectOption
                                    ? Theme.onAccent
                                    : isUserOption ? .white : Theme.ink
                            )
                            .clipShape(Circle())
                        MathText(content: option.text).allowsHitTesting(false)
                            .font(.subheadline)
                        Spacer()
                    }
                    .padding(8)
                    .background(
                        isCorrectOption
                            ? Theme.accentSoft
                            : isUserOption ? Color.red.opacity(0.08)
                            : Theme.paper
                    )
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                }
                Text(
                    "你的答案：\(feedback.userAnswer?.display ?? "未作答") · 正确答案：\(feedback.correctAnswer?.display ?? "—")"
                )
                .font(.caption2)
                .foregroundStyle(Theme.muted)
            }

            if !feedback.comment.isEmpty {
                MarkdownText(content: feedback.comment)
                    .font(.caption)
            }
            if let source = feedback.originalAnswerSource,
               let url = APIClient.shared.frameURL(source.url) {
                let label = source.hasExplanation ? "查看资料自带解析" : "核对资料原文答案"
                Link("\(label) · PDF 第 \(source.page) 页", destination: url)
                    .font(.caption)
            }
            if !feedback.explanation.isEmpty && review?.status != "ready" {
                VStack(alignment: .leading, spacing: 3) {
                    Text("解析")
                        .font(.caption.bold())
                        .foregroundStyle(Theme.muted)
                    MarkdownText(content: feedback.explanation)
                        .font(.caption)
                }
            }
            if let review {
                mistakeReview(feedback.id, review: review, original: feedback.useOriginalPDF == true)
                    .task {
                        if review.status == "running" { await loadReview(feedback.id, start: false) }
                    }
            }
        }
        .padding(14)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func mistakeReview(_ questionId: String, review: MistakeReview, original: Bool) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if reviewing.contains(questionId) {
                ProgressView("正在生成解析…")
            } else if review.status == "ready", let explanation = review.explanation {
                Text("错题解析").font(.caption.bold())
                MarkdownText(content: explanation)
                if let note = review.choiceNote, !note.isEmpty {
                    MarkdownText(content: note)
                }
                if original {
                    if let message = reviewErrors[questionId] ?? review.skillMessage {
                        Text(message).foregroundStyle(Theme.muted)
                    }
                    Button("重新读取原题") { Task { await loadReview(questionId, start: true, reread: true) } }
                        .buttonStyle(.bordered)
                }
            } else {
                if let message = reviewErrors[questionId] ?? review.message {
                    Text(message).foregroundStyle(Theme.muted)
                }
                Button(review.status == "idle" && reviewErrors[questionId] == nil ? "生成错题解析" : "重试解析") {
                    Task { await loadReview(questionId, start: true) }
                }
                .buttonStyle(.bordered)
                if original && review.status != "idle" {
                    Button("重新读取原题") { Task { await loadReview(questionId, start: true, reread: true) } }
                        .buttonStyle(.bordered)
                }
            }
            if let evidence = review.sourceEvidence, !evidence.isEmpty {
                DisclosureGroup("原题取数与材料") {
                    ForEach(evidence, id: \.self) { item in
                        MathText(content: item).frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
            if let draft = review.draftExplanation {
                Text("待核对的推导").font(.caption.bold())
                MarkdownText(content: draft)
            }
            if let path = review.sourceURL, let url = APIClient.shared.frameURL(path) {
                let label = review.sourcePageVerified == true || review.status == "ready" ? "查看原题" : "查看候选页"
                DisclosureGroup("\(label) · PDF 第 \(review.sourcePage ?? 0) 页") {
                    RemoteImage(url: url) { phase in
                        if let image = phase.image {
                            image.resizable().scaledToFit()
                        } else if phase.error != nil {
                            Text("原页加载失败")
                        } else {
                            ProgressView()
                        }
                    }
                }
            }
            ForEach(review.materialPages ?? []) { material in
                if let url = APIClient.shared.frameURL(material.url) {
                    Link("查看作答材料 · PDF 第 \(material.page) 页", destination: url)
                }
            }
            if let path = review.sourcePdfURL, let url = APIClient.shared.frameURL(path) {
                Link("打开原卷 PDF", destination: url)
            }
        }
        .font(.caption)
    }

    private func loadReview(_ questionId: String, start: Bool, reread: Bool = false) async {
        guard reviewing.insert(questionId).inserted else { return }
        defer { reviewing.remove(questionId) }
        reviewErrors[questionId] = nil
        do {
            var review = try await APIClient.shared.questionReview(
                attemptId: attemptId, questionId: questionId, start: start, reread: reread
            )
            for _ in 0..<120 {
                reviews[questionId] = review
                if review.status != "running" { return }
                try await Task.sleep(for: .seconds(2))
                review = try await APIClient.shared.questionReview(
                    attemptId: attemptId, questionId: questionId, start: false
                )
            }
            reviews[questionId] = review
            if review.status == "running" {
                reviewErrors[questionId] = "解析仍在后台运行，可稍后回来查看。"
            }
        } catch is CancellationError {
            return
        } catch {
            reviewErrors[questionId] = error.localizedDescription
        }
    }

    private func answerBlock(
        _ title: String,
        _ text: String,
        _ correct: Bool,
        neutral: Bool = false
    ) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title)
                .font(.caption2.bold())
                .foregroundStyle(Theme.muted)
            Text(text)
                .font(.caption)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            neutral
                ? Theme.paper
                : correct ? Theme.accentSoft : Color.red.opacity(0.08)
        )
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }

    private func typeLabel(_ type: String) -> String {
        switch type {
        case "multiple": return "多选"
        case "short": return "简答"
        default: return "单选"
        }
    }
}
