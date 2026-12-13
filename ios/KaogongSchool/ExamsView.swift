import PDFKit
import SwiftUI

private enum ExamRoute: Hashable {
    case take(String)
    case report(String)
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
                            NavigationLink(
                                value: attempt.status == "in_progress"
                                    ? ExamRoute.take(attempt.examId)
                                    : ExamRoute.report(attempt.id)
                            ) {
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
                            NavigationLink(value: ExamRoute.take(exam.id)) {
                                examRow(exam)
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
            .background(Theme.background.ignoresSafeArea())
            .navigationTitle("考试中心")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showGenerate = true
                    } label: {
                        Image(systemName: "plus")
                    }
                }
            }
            .navigationDestination(for: ExamRoute.self) { route in
                switch route {
                case .take(let id):
                    ExamPlayerView(examId: id)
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
            .task { await load() }
            .refreshable { await load() }
        }
    }

    private func load() async {
        loading = true
        do {
            async let examTask = APIClient.shared.exams()
            async let attemptTask = APIClient.shared.attempts()
            exams = try await examTask.filter { $0.source != "paper" }
            attempts = try await attemptTask
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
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
    @State private var busy = false
    @State private var error: String?
    @State private var sets: [PaperSetModel] = []
    @State private var selectedSetId = ""
    @State private var sourcePreview: PaperSetModel?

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
                        }
                        Picker("模块", selection: $module) {
                            ForEach(modules[subject] ?? [], id: \.self) { item in
                                Text(item).tag(item)
                            }
                        }
                        Stepper("题量：\(count)", value: $count, in: 1...60)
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
                            Picker("选择套卷", selection: $selectedSetId) {
                                ForEach(sets) { item in
                                    Text(
                                        "\(item.materialTitle ?? "资料") · \(item.title)（\(item.questionCount)/\(item.expectedCount) 题）"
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
            .navigationTitle("生成试卷")
            .navigationBarTitleDisplayMode(.inline)
            .sheet(item: $sourcePreview) { set in
                PaperSetSourcePreview(paperSet: set)
            }
            .task { await loadSets() }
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
                            Text(mode == "set" ? "开始原卷作答" : "生成")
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
            if selectedSetId.isEmpty {
                selectedSetId = sets.first?.id ?? ""
            }
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func create() async {
        busy = true
        error = nil
        do {
            let exam = try await APIClient.shared.generateExam(
                subject: subject,
                module: module,
                count: count,
                minutes: minutes,
                difficulty: difficulty,
                aiCount: min(aiCount, count)
            )
            if exam.warning?.isEmpty == false {
                error = exam.warning
            } else {
                onCreate(exam)
            }
        } catch {
            self.error = error.localizedDescription
        }
        busy = false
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
    @Environment(\.dismiss) private var dismiss
    @State private var page: Int
    @State private var questionNo = 0
    @State private var reloadCount = 0

    init(paperSet: PaperSetModel, originalQuestionNo: Int? = nil) {
        self.paperSet = paperSet
        self.originalQuestionNo = originalQuestionNo
        let target = paperSet.reviewItems?.first { $0.questionNo == originalQuestionNo }
        _page = State(initialValue: target?.suggestedPage ?? paperSet.startPage)
        _questionNo = State(initialValue: target?.questionNo ?? 0)
    }

    private var items: [PaperSetReviewItem] { paperSet.reviewItems ?? [] }

    var body: some View {
        NavigationStack {
            VStack(spacing: 10) {
                Text(originalQuestionNo.map { "请核对原卷第 \($0) 题" } ?? "原页仅供对照，补看不计分。")
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
                if !items.isEmpty {
                    Picker("原题号", selection: $questionNo) {
                        Text("浏览整套 PDF").tag(0)
                        ForEach(items) { item in
                            Text("原题第 \(item.questionNo) 题").tag(item.questionNo)
                        }
                    }
                    .onChange(of: questionNo) { _, number in
                        page = items.first { $0.questionNo == number }?.suggestedPage
                            ?? paperSet.startPage
                    }
                }
                if let item = items.first(where: { $0.questionNo == questionNo }) {
                    Text(item.reason + "。" + (item.suggestedPage.map {
                        "候选位置为 PDF 第 \($0) 页，请对照印刷题号。"
                    } ?? "没有可靠页码，可以在套卷范围内翻页查找。"))
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
                }
                HStack {
                    Button("上一页") { page -= 1 }
                        .disabled(page <= paperSet.startPage)
                    Spacer()
                    Text("PDF 第 \(page) 页").font(.subheadline)
                    Spacer()
                    Button("下一页") { page += 1 }
                        .disabled(page >= paperSet.endPage)
                }
                .buttonStyle(.bordered)
                ScrollView {
                    if let url = APIClient.shared.frameURL(
                        "/api/materials/\(paperSet.materialId)/page-images/\(page)"
                    ) {
                        AsyncImage(url: url) { phase in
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
                        .id("\(page)-\(reloadCount)")
                        .frame(maxWidth: .infinity)
                    }
                }
                .id(page)
            }
            .padding()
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

    @State private var attempt: AttemptStart?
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
    @State private var pdfFocusRequested = false
    @State private var focusShowsScratch = true
    @State private var showFocusQuestions = false
    @State private var pdfJumpID: UUID?
    @State private var pdfQuestionPages: [Int: Int] = [:]
    @State private var indexingPdf = false
    @State private var pencilTargetsPdf = false

    /// 横屏时左右分屏，竖屏时上下分屏。
    /// iPad 竖屏的 sizeClass 同样是 regular，所以用实际宽高比判断。
    private var isLandscape: Bool {
        viewSize.width > viewSize.height
    }
    private var canFocusPdf: Bool {
        UIDevice.current.userInterfaceIdiom == .pad
            && isLandscape && !submitted && attempt?.exam.sourcePdf?.pdfURL != nil
    }

    private var isPdfFocused: Bool { canFocusPdf && pdfFocusRequested }

    private var scratchVisible: Binding<Bool> {
        isPdfFocused ? $focusShowsScratch : $showScratchPanel
    }

    private var visibleScratchWidth: Binding<CGFloat> {
        guard isPdfFocused else { return $scratchWidth }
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
            if let attempt {
                VStack(spacing: 0) {
                    if isPdfFocused {
                        pdfFocusBar(attempt)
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
                                acceptsPencilTap: !pencilTargetsPdf,
                                onUseScratch: { pencilTargetsPdf = false },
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
        .navigationTitle(attempt?.exam.title ?? "考试")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(isPdfFocused ? .hidden : .automatic, for: .navigationBar, .tabBar)
        .task { await start() }
        .task(id: attempt?.exam.sourcePdf?.pdfURL) {
            if let attempt, let path = attempt.exam.sourcePdf?.pdfURL {
                await loadExamPdf(path: path, questions: attempt.exam.questions)
            }
        }
        .onDisappear {
            ticker?.cancel()
            saveTask?.cancel()
        }
        .confirmationDialog(
            "确认交卷？",
            isPresented: $showSubmitConfirm,
            titleVisibility: .visible
        ) {
            Button("交卷并判分", role: .destructive) {
                Task { await submit() }
            }
            Button("继续作答", role: .cancel) {}
        } message: {
            Text("已作答 \(answeredCount) / \(attempt?.exam.questions.count ?? 0) 题")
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
            let (data, response) = try await URLSession.shared.data(from: url)
            guard !Task.isCancelled else { return }
            guard (response as? HTTPURLResponse)?.statusCode == 200,
                  let document = PDFDocument(data: data) else {
                pdfLoadFailed = true
                return
            }
            loadedPdfPath = path
            let numbers = Set(questions.compactMap(originalNumber))
            indexingPdf = !numbers.isEmpty
            pdfDocument = document
            guard !numbers.isEmpty else { return }
            let (updates, output) = AsyncStream.makeStream(of: [Int: Int].self)
            let indexTask = Task.detached(priority: .utility) {
                defer { output.finish() }
                ExamPdfQuestionIndex.build(data: data, questionNumbers: numbers) { pages in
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

    private func selectQuestion(_ index: Int) {
        guard let attempt, attempt.exam.questions.indices.contains(index) else { return }
        scratchIndex = index
        pdfJumpID = UUID()
    }

    private func pdfJump(_ attempt: AttemptStart, source: ExamSourcePdf) -> ExamPdfJump? {
        guard let pdfJumpID, attempt.exam.questions.indices.contains(scratchIndex) else { return nil }
        let question = attempt.exam.questions[scratchIndex]
        let detectedPage = question.questionNo.flatMap { pdfQuestionPages[$0] }.map { source.startPage + $0 }
        let suggestedPage = question.suggestedPdfPage.flatMap { page in
            !indexingPdf && page >= source.startPage && page <= source.endPage ? page : nil
        }
        return ExamPdfJump(
            id: pdfJumpID,
            number: originalNumber(question) ?? scratchIndex + 1,
            page: detectedPage ?? suggestedPage,
            isCandidate: detectedPage == nil && suggestedPage != nil
        )
    }

    private func questionPane(_ attempt: AttemptStart) -> some View {
        VStack(spacing: 0) {
            GeometryReader { available in
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        if !isPdfFocused {
                            if let report {
                                submittedCard(report)
                            }
                            if attempt.exam.sourcePdf?.pdfURL == nil,
                               attempt.exam.questions.indices.contains(scratchIndex) {
                                questionView(
                                    index: scratchIndex + 1,
                                    question: attempt.exam.questions[scratchIndex]
                                )
                                .disabled(submitted || busy)
                            }
                        }
                        if let source = attempt.exam.sourcePdf, source.pdfURL != nil {
                            ExamPdfReader(
                                source: source, document: pdfDocument,
                                failed: pdfLoadFailed, attemptId: attempt.attemptId,
                                jump: pdfJump(attempt, source: source), indexing: indexingPdf,
                                scratchOpen: scratchVisible.wrappedValue,
                                pencilTargetsPdf: $pencilTargetsPdf
                            )
                            .id(attempt.attemptId)
                            .frame(height: max(0, available.size.height - (isPdfFocused ? 0 : 32)))
                        }
                    }
                    .padding(isPdfFocused ? 0 : 16)
                }
                .scrollBounceBehavior(.basedOnSize)
                .id(attempt.exam.sourcePdf?.pdfURL == nil ? scratchIndex : 0)
            }

            if attempt.exam.sourcePdf?.pdfURL != nil, attempt.exam.questions.indices.contains(scratchIndex) {
                let question = attempt.exam.questions[scratchIndex]
                answerOptions(for: question, compact: true)
                    .disabled(submitted || busy)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 4)
                    .background(Theme.paper)
            }
            if !isPdfFocused {
                HStack {
                    Button("上一题") { selectQuestion(scratchIndex - 1) }
                        .disabled(scratchIndex == 0)
                    Spacer()
                    Button("下一题") { selectQuestion(scratchIndex + 1) }
                        .disabled(scratchIndex + 1 >= attempt.exam.questions.count)
                    if !submitted {
                        Button("交卷") { showSubmitConfirm = true }
                            .buttonStyle(.borderedProminent)
                        .disabled(busy || changingTimer)
                    }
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

    private func pdfFocusBar(_ attempt: AttemptStart) -> some View {
        HStack(spacing: 12) {
            Button {
                pdfFocusRequested = false
            } label: {
                Label("展开界面", systemImage: "arrow.down.right.and.arrow.up.left")
            }
            Spacer()
            Button {
                selectQuestion(scratchIndex - 1)
            } label: {
                Image(systemName: "chevron.left")
                    .frame(minWidth: 32, minHeight: 32)
            }
            .disabled(scratchIndex == 0)
            .accessibilityLabel("上一题")

            if attempt.exam.questions.indices.contains(scratchIndex) {
                let question = attempt.exam.questions[scratchIndex]
                Button {
                    showFocusQuestions.toggle()
                } label: {
                    Label("第 \(originalNumber(question) ?? scratchIndex + 1) 题", systemImage: "chevron.down")
                        .fontWeight(.semibold)
                        .monospacedDigit()
                }
                .accessibilityHint("显示题号列表")
                .popover(isPresented: $showFocusQuestions) {
                    focusQuestionGrid(attempt)
                        .presentationCompactAdaptation(.popover)
                }
            }
            Button {
                selectQuestion(scratchIndex + 1)
            } label: {
                Image(systemName: "chevron.right")
                    .frame(minWidth: 32, minHeight: 32)
            }
            .disabled(scratchIndex + 1 >= attempt.exam.questions.count)
            .accessibilityLabel("下一题")
            Spacer()
            Button {
                focusShowsScratch.toggle()
            } label: {
                Label(focusShowsScratch ? "收起草稿" : "打开草稿", systemImage: "square.and.pencil")
            }
            timerControl
            Button("交卷") { showSubmitConfirm = true }
                .disabled(busy || changingTimer)
        }
        .font(.subheadline)
        .padding(.horizontal)
        .padding(.vertical, 6)
        .background(Theme.paper)
    }

    private func header(_ attempt: AttemptStart) -> some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(attempt.exam.title)
                    .font(.subheadline.bold())
                    .lineLimit(1)
                Text("已答 \(answeredCount) / \(attempt.exam.questions.count) 题")
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
                if attempt.exam.source == "paper_set", let warning = attempt.exam.warning,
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
            if canFocusPdf {
                Button {
                    pdfFocusRequested = true
                } label: {
                    Label("专注答题", systemImage: "arrow.up.left.and.arrow.down.right")
                        .font(.subheadline)
                }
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
            timerControl
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(Theme.paper)
        .overlay(alignment: .bottom) {
            Rectangle().fill(Theme.line).frame(height: 1)
        }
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
                    if !submitted && (remaining > 0 || timerPaused) {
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
        do {
            let started = try await APIClient.shared.startAttempt(examId: examId)
            attempt = started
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

    private func questionView(index: Int, question: ExamQuestion) -> some View {
        let hasDraft = !(scratchStore.drafts[question.id]?.drawing.isEmpty ?? true)
        return VStack(alignment: .leading, spacing: 8) {
            HStack {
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
                Button {
                    selectQuestion(index - 1)
                    if !showScratchPanel {
                        withAnimation(.easeInOut(duration: 0.22)) {
                            showScratchPanel = true
                        }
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
                Text("\(Int(question.score)) 分")
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
            }
            QuestionContextPanel(
                text: question.contextText, warning: question.contextReview,
                pages: question.sourcePages, materialId: question.materialId
            )
            .id(question.id)
            MathText(content: question.stem)
                .font(.subheadline)
                .fixedSize(horizontal: false, vertical: true)
            if question.useOriginalPdf == true, let source = attempt?.exam.sourcePdf,
               source.pdfURL == nil {
                OriginalPdfQuestion(source: source, suggestedPage: question.suggestedPdfPage)
                    .id(pdfJumpID)
            } else {
                let materialPaths = (question.materialImages ?? []).filter { !$0.isEmpty }
                if !materialPaths.isEmpty {
                    sourceImages("查看共用材料", paths: materialPaths)
                }
                if let path = question.imageURL, !path.isEmpty {
                    sourceImages("查看原题图片", paths: [path])
                }
            }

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
            } else {
                answerOptions(for: question)
            }
        }
        .padding(12)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line).allowsHitTesting(false))
        .clipShape(RoundedRectangle(cornerRadius: 14))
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

    private func sourceImages(_ title: String, paths: [String]) -> some View {
        DisclosureGroup(title) {
            ForEach(Array(paths.enumerated()), id: \.offset) { _, path in
                if let url = APIClient.shared.frameURL(path) {
                    AsyncImage(url: url) { phase in
                        switch phase {
                        case .success(let image):
                            image.resizable().scaledToFit()
                        case .failure:
                            Text("图片加载失败").foregroundStyle(Theme.muted)
                        default:
                            ProgressView().frame(maxWidth: .infinity, minHeight: 72)
                        }
                    }
                }
            }
        }
        .font(.subheadline)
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
    let indexing: Bool
    let scratchOpen: Bool
    @Binding var pencilTargetsPdf: Bool

    @State private var writing = false
    @State private var erasing = false
    @State private var penColor: Color = Color(uiColor: .systemBlue)
    @State private var penWidth = 2.5
    @State private var showPenWidth = false

    var body: some View {
        Group {
            if let document {
                VStack(spacing: 0) {
                    if UIDevice.current.userInterfaceIdiom == .pad {
                        inkToolbar
                    }
                    jumpStatus
                    InlineExamPdf(
                        document: document, attemptId: attemptId, sourceStartPage: source.startPage,
                        jump: jump, writing: writing, erasing: erasing, color: UIColor(penColor),
                        width: penWidth, acceptsPencilTap: writing && (!scratchOpen || pencilTargetsPdf),
                        onPencilTap: handlePencilTap,
                        onBeginDrawing: { pencilTargetsPdf = true }
                    )
                }
            } else if failed {
                ScrollView {
                    Text("PDF 无法载入，可按页查看原图。")
                    jumpStatus
                    OriginalPdfQuestion(source: source, suggestedPage: jump?.page, jumpID: jump?.id)
                }
            } else {
                ProgressView("正在打开原 PDF…")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }

    @ViewBuilder
    private var jumpStatus: some View {
        if let jump {
            Group {
                if jump.page == nil {
                    Text(indexing ? "正在查找原题第 \(jump.number) 题…" : "未定位到原题第 \(jump.number) 题，可手动翻页。")
                } else if jump.isCandidate {
                    Text("已跳到第 \(jump.number) 题的候选页，请核对印刷题号。")
                }
            }
            .font(.caption)
            .foregroundStyle(Theme.muted)
            .padding(.vertical, 4)
        }
    }

    private var inkToolbar: some View {
        HStack(spacing: 10) {
            Button {
                writing.toggle()
                pencilTargetsPdf = writing
            } label: {
                Label(
                    writing ? "结束涂写" : "在 PDF 上写",
                    systemImage: writing ? "checkmark" : "pencil.tip"
                )
            }
            if writing {
                Button {
                    pencilTargetsPdf = true
                    erasing.toggle()
                } label: {
                    Label(
                        erasing ? "橡皮擦" : "笔尖",
                        systemImage: erasing ? "eraser" : "pencil.tip"
                    )
                }
                .accessibilityLabel(erasing ? "当前工具：橡皮擦" : "当前工具：笔尖")
                .accessibilityHint(erasing ? "切换为笔尖" : "切换为橡皮擦")
                ColorPicker("笔色", selection: $penColor, supportsOpacity: false)
                    .labelsHidden()
                    .onChange(of: penColor) { selectPen() }
                Button {
                    showPenWidth.toggle()
                } label: {
                    Image(systemName: "lineweight")
                }
                .accessibilityLabel("笔画粗细")
                .popover(isPresented: $showPenWidth) {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("笔画粗细 \(penWidth.formatted()) pt")
                            .font(.subheadline)
                        Slider(value: $penWidth, in: 1...10, step: 0.5)
                            .accessibilityLabel("笔画粗细")
                    }
                    .padding(16)
                    .frame(width: 220)
                    .presentationCompactAdaptation(.popover)
                }
                .onChange(of: penWidth) { selectPen() }
            }
            Spacer(minLength: 0)
        }
        .font(.subheadline)
        .buttonStyle(.bordered)
        .padding(.horizontal, 10)
        .padding(.vertical, 4)
        .background(Theme.paper)
    }

    private func selectPen() {
        pencilTargetsPdf = true
        erasing = false
    }

    private func handlePencilTap(_ action: UIPencilPreferredAction) {
        guard writing && (!scratchOpen || pencilTargetsPdf) else { return }
        switch action {
        case .switchEraser, .switchPrevious:
            erasing.toggle()
        default:
            break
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
            go(to: page)
        } else if let destination, let page = destination.page {
            go(to: PDFDestination(page: page, at: destination.point))
        }
    }
}

private struct OriginalPdfQuestion: View {
    let source: ExamSourcePdf
    let suggestedPage: Int?
    let jumpID: UUID?
    @State private var page: Int

    init(source: ExamSourcePdf, suggestedPage: Int?, jumpID: UUID? = nil) {
        self.source = source
        self.suggestedPage = suggestedPage
        self.jumpID = jumpID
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
                AsyncImage(url: url) { phase in
                    switch phase {
                    case .success(let image):
                        image.resizable().scaledToFit()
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
        .navigationTitle("错题集")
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
                ContentUnavailableView(
                    "报告不可用",
                    systemImage: "doc.text.magnifyingglass",
                    description: Text(error ?? "没有找到这份报告。")
                )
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
        let variants = review?.variants ?? feedback.variants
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
                        AsyncImage(url: url) { image in
                            image.resizable().scaledToFit()
                        } placeholder: {
                            RoundedRectangle(cornerRadius: 10)
                                .fill(Theme.line.opacity(0.3))
                                .frame(height: 160)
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
                AsyncImage(url: url) { image in
                    image.resizable().scaledToFit()
                } placeholder: {
                    RoundedRectangle(cornerRadius: 10)
                        .fill(Theme.line.opacity(0.3))
                        .frame(height: 160)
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
            if let skills = feedback.useOriginalPDF == true ? review?.skills : feedback.skills, !skills.isEmpty {
                VStack(alignment: .leading, spacing: 5) {
                    Text("这题对应的技能")
                        .font(.caption.bold())
                        .foregroundStyle(Theme.accent)
                    ForEach(skills.prefix(2)) { skill in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(skill.name).font(.caption.weight(.medium))
                            if let evidence = skill.evidence {
                                Text("本题依据：\(evidence)").font(.caption2).foregroundStyle(Theme.muted)
                            }
                            if let pattern = skill.examPatterns.first {
                                Text("怎么考：\(pattern)")
                                    .font(.caption2)
                                    .foregroundStyle(Theme.muted)
                            }
                            if !skill.signals.isEmpty {
                                Text("识别信号：\(skill.signals.prefix(3).joined(separator: "、"))")
                                    .font(.caption2)
                                    .foregroundStyle(Theme.muted)
                            }
                            if !skill.steps.isEmpty {
                                MathText(content: "步骤：\(skill.steps.prefix(2).joined(separator: " → "))")
                                    .font(.caption2)
                                    .foregroundStyle(Theme.muted)
                            }
                        }
                        .padding(8)
                        .background(Theme.accentSoft)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                    }
                }
            }
            if feedback.useOriginalPDF == true && (review?.skills?.isEmpty ?? true) {
                Text(review?.status == "ready" && review?.skills != nil
                    ? "技能地图中暂无能确认的对应技能。" : "本题技能待识别。")
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
            }
            if !variants.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text("举一反三")
                        .font(.caption.bold())
                        .foregroundStyle(Theme.accent)
                    ForEach(variants) { variant in
                        VStack(alignment: .leading, spacing: 2) {
                            MathText(content: variant.stem)
                                .font(.caption)
                            if let answer = variant.answer {
                                Text("答案：\(answer)")
                                    .font(.caption2)
                                    .foregroundStyle(Theme.muted)
                            }
                        }
                        .padding(7)
                        .background(Theme.accentSoft)
                        .clipShape(RoundedRectangle(cornerRadius: 7))
                    }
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
                    AsyncImage(url: url) { phase in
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
