import SwiftUI
import UIKit

struct QuestionBankView: View {
    private enum BankView: String, CaseIterable {
        case ready, review, original

        var title: String {
            switch self {
            case .ready: "可练"
            case .review: "待复核"
            case .original: "原卷"
            }
        }
    }

    @State private var questions: [BankQuestion] = []
    @State private var tags: QuestionTagSummary?
    @State private var loading = true
    @State private var error: String?
    @State private var query = ""
    @State private var activeTag = ""
    @State private var activeModule = ""
    @State private var selected: BankQuestion?
    @State private var materials: [MaterialItem] = []
    @State private var extracting = false
    @State private var extractMessage: String?
    @State private var bankView: BankView = .ready
    @State private var cropping: BankQuestion?
    @State private var offset = 0
    @State private var total = 0
    @State private var requestVersion = 0
    private let pageSize = 50

    private var modules: [QuestionTagSummary.ModuleCount] {
        tags?.modules ?? []
    }

    private var tagList: [QuestionTagSummary.TagCount] {
        Array((tags?.tags ?? []).prefix(30))
    }

    var body: some View {
        NavigationStack {
            Group {
                if loading {
                    ProgressView("正在加载题库…")
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if let error {
                    ContentUnavailableView(
                        "题库不可用",
                        systemImage: "doc.questionmark",
                        description: Text(error)
                    )
                } else {
                    List {
                        Section {
                            Picker("题库分类", selection: $bankView) {
                                ForEach(BankView.allCases, id: \.self) { view in
                                    Text(view.title).tag(view)
                                }
                            }
                            .pickerStyle(.segmented)
                            .onChange(of: bankView) {
                                let resetModule = !activeModule.isEmpty
                                activeModule = ""
                                activeTag = ""
                                offset = 0
                                if !resetModule { Task { await load() } }
                            }
                            HStack(spacing: 8) {
                                Image(systemName: "magnifyingglass")
                                    .foregroundStyle(Theme.muted)
                                TextField("搜索题干", text: $query)
                                    .textInputAutocapitalization(.never)
                                    .autocorrectionDisabled()
                                    .onSubmit { Task { await loadFirstPage() } }
                            }
                            Picker("模块", selection: $activeModule) {
                                Text("全部模块").tag("")
                                ForEach(modules) { item in
                                    Text("\(item.module)（\(item.count)）")
                                        .tag(item.module)
                                }
                            }
                            .pickerStyle(.menu)
                            .onChange(of: activeModule) {
                                Task { await loadFirstPage() }
                            }
                        }

                        if let extractMessage {
                            Section {
                                HStack(spacing: 8) {
                                    if extracting { ProgressView() }
                                    Text(extractMessage)
                                        .font(.caption)
                                        .foregroundStyle(Theme.muted)
                                }
                            }
                        }

                        if !tagList.isEmpty {
                            Section("按标签筛选") {
                                ScrollView(.horizontal, showsIndicators: false) {
                                    HStack(spacing: 6) {
                                        Button {
                                            activeTag = ""
                                            Task { await loadFirstPage() }
                                        } label: {
                                            Text("全部")
                                                .font(.caption2.weight(.medium))
                                                .padding(.horizontal, 10)
                                                .padding(.vertical, 5)
                                                .background(
                                                    activeTag.isEmpty
                                                        ? Theme.accent
                                                        : Theme.paper
                                                )
                                                .foregroundStyle(
                                                    activeTag.isEmpty
                                                        ? Theme.onAccent
                                                        : Theme.muted
                                                )
                                                .clipShape(Capsule())
                                        }
                                        .buttonStyle(.plain)
                                        ForEach(tagList) { item in
                                            Button {
                                                activeTag = activeTag == item.tag ? "" : item.tag
                                                Task { await loadFirstPage() }
                                            } label: {
                                                Text("\(item.tag) \(item.count)")
                                                    .font(.caption2.weight(.medium))
                                                    .padding(.horizontal, 10)
                                                    .padding(.vertical, 5)
                                                    .background(
                                                        activeTag == item.tag
                                                            ? Theme.accent
                                                            : Theme.paper
                                                    )
                                                    .foregroundStyle(
                                                        activeTag == item.tag
                                                            ? Theme.onAccent
                                                            : Theme.muted
                                                    )
                                                    .clipShape(Capsule())
                                            }
                                            .buttonStyle(.plain)
                                        }
                                    }
                                    .padding(.vertical, 2)
                                }
                                .listRowInsets(
                                    EdgeInsets(top: 6, leading: 12, bottom: 6, trailing: 12)
                                )
                            }
                        }

                        Section("题目（\(total)）") {
                            if questions.isEmpty {
                                Text("这里暂无题目。")
                                    .font(.caption)
                                    .foregroundStyle(Theme.muted)
                            } else {
                                ForEach(questions) { question in
                                    Button {
                                        selected = question
                                    } label: {
                                        questionRow(question)
                                    }
                                    .buttonStyle(.plain)
                                    .swipeActions(edge: .leading, allowsFullSwipe: false) {
                                        if question.qualityStatus != "source_only",
                                           !question.pageImageURL.isEmpty {
                                            Button {
                                                cropping = question
                                            } label: {
                                                Label("裁剪题图", systemImage: "crop")
                                            }
                                            .tint(Theme.accent)
                                        }
                                    }
                                    .swipeActions(edge: .trailing) {
                                        if question.qualityStatus != "source_only" {
                                            Button("移出", role: .destructive) {
                                                Task { await remove(question) }
                                            }
                                        }
                                    }
                                }
                            }
                            if total > pageSize {
                                HStack {
                                    Button("上一页") {
                                        offset -= pageSize
                                        Task { await load() }
                                    }
                                    .disabled(offset == 0)
                                    Spacer()
                                    Text("\(offset + 1)–\(min(offset + pageSize, total)) / \(total)")
                                        .font(.caption)
                                    Spacer()
                                    Button("下一页") {
                                        offset += pageSize
                                        Task { await load() }
                                    }
                                    .disabled(offset + pageSize >= total)
                                }
                                .buttonStyle(.borderless)
                            }
                        }
                    }
                    .listStyle(.insetGrouped)
                    .scrollContentBackground(.hidden)
                }
            }
            .background(Theme.background.ignoresSafeArea())
            .navigationTitle("题库")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Text("从资料重新识别")
                            .font(.caption2)
                        if materials.isEmpty {
                            Text("没有可识别的资料")
                        }
                        ForEach(materials) { material in
                            Button(material.title) {
                                Task { await extract(from: material) }
                            }
                        }
                    } label: {
                        Image(systemName: "arrow.triangle.2.circlepath")
                    }
                    .disabled(extracting)
                }
            }
            .task {
                await load()
                await loadMaterials()
            }
            .refreshable { await load() }
            .sheet(item: $selected) { question in
                if question.qualityStatus == "source_only" {
                    BankOriginalPreview(question: question)
                } else {
                    QuestionEditSheet(question: question) {
                        selected = nil
                        Task { await load() }
                    }
                }
            }
            .sheet(item: $cropping) { question in
                QuestionCropSheet(question: question) { _ in
                    cropping = nil
                    Task { await load() }
                }
            }
        }
    }

    private func questionRow(_ question: BankQuestion) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 6) {
                Text(question.module)
                    .font(.caption2)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Theme.accentSoft)
                    .foregroundStyle(Theme.accent)
                    .clipShape(Capsule())
                Text("难度 \(question.difficulty)")
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
                if !question.answer.isEmpty {
                    Text("答案 \(question.answer)")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }
                Spacer()
            }
            MathText(content: question.stem)
                .font(.caption)
                .foregroundStyle(Theme.ink)
                .lineLimit(3)
            if question.sourcePage > 0 {
                Text("原 PDF 第 \(question.sourcePage) 页")
                    .font(.caption2).foregroundStyle(Theme.muted)
            }
            if question.qualityStatus == "needs_review" {
                Text(question.reviewReason.isEmpty ? "待核对题目和答案" : question.reviewReason)
                    .font(.caption2).foregroundStyle(.orange)
            }
            if !question.tags.isEmpty {
                HStack(spacing: 4) {
                    ForEach(question.tags.prefix(4), id: \.self) { tag in
                        Text(tag)
                            .font(.caption2)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1)
                            .background(Theme.line.opacity(0.35))
                            .clipShape(Capsule())
                    }
                }
            }
        }
        .padding(.vertical, 2)
    }

    private func load() async {
        requestVersion += 1
        let version = requestVersion
        let view = bankView.rawValue
        do {
            async let listTask = APIClient.shared.questions(
                tag: activeTag,
                module: activeModule,
                search: query,
                view: view,
                offset: offset,
                limit: pageSize
            )
            async let tagTask = APIClient.shared.questionTags(view: view)
            let (page, summary) = try await (listTask, tagTask)
            guard version == requestVersion else { return }
            if offset > 0 && page.items.isEmpty {
                await loadFirstPage()
                return
            }
            questions = page.items
            total = page.total
            tags = summary
            error = nil
        } catch {
            guard version == requestVersion else { return }
            self.error = error.localizedDescription
        }
        loading = false
    }

    private func loadFirstPage() async {
        offset = 0
        await load()
    }

    private func loadMaterials() async {
        materials = (try? await APIClient.shared.materials()) ?? []
    }

    /// 从资料抽取题目。接口立即返回 job_id，再轮询进度。
    private func extract(from material: MaterialItem) async {
        extracting = true
        extractMessage = "正在识别题目…"
        defer { extracting = false }
        do {
            let accepted = try await APIClient.shared.extractQuestions(materialId: material.id)
            for _ in 0..<600 {
                let job = try await APIClient.shared.extractJob(id: accepted.job_id)
                if job.status == "done" {
                    if job.result?.skipped == "answer_key" {
                        extractMessage = job.result?.warning ?? "这份资料是解析篇，已跳过"
                    } else {
                        extractMessage = "识别完成，新增 \(job.result?.questions ?? 0) 道题"
                    }
                    await load()
                    return
                }
                if job.status == "failed" {
                    extractMessage = job.error.isEmpty ? "识别失败" : job.error
                    return
                }
                extractMessage = "\(job.message)（\(Int(job.progress * 100))%）"
                try? await Task.sleep(for: .seconds(2))
            }
            extractMessage = "识别超时，可稍后刷新查看"
        } catch {
            extractMessage = error.localizedDescription
        }
    }

    private func remove(_ question: BankQuestion) async {
        do {
            try await APIClient.shared.deleteQuestion(id: question.id)
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

private struct BankOriginalPreview: View {
    let question: BankQuestion
    @State private var paperSet: PaperSetModel?
    @State private var error: String?

    var body: some View {
        Group {
            if let paperSet {
                PaperSetSourcePreview(paperSet: paperSet, originalQuestionNo: question.questionNo)
            } else if let error {
                ContentUnavailableView("原卷不可用", systemImage: "doc", description: Text(error))
            } else {
                ProgressView("正在读取原卷…")
            }
        }
        .task {
            do {
                paperSet = try await APIClient.shared.paperSet(id: question.paperSetId)
            } catch {
                self.error = error.localizedDescription
            }
        }
    }
}

private struct QuestionEditSheet: View {
    let question: BankQuestion
    let onChanged: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var tags: String
    @State private var module: String
    @State private var answer: String
    @State private var difficulty: Int
    @State private var approve = false
    @State private var busy = false
    @State private var showCrop = false
    @State private var error: String?

    init(question: BankQuestion, onChanged: @escaping () -> Void) {
        self.question = question
        self.onChanged = onChanged
        _tags = State(initialValue: question.tags.joined(separator: "、"))
        _module = State(initialValue: question.module)
        _answer = State(initialValue: question.answer)
        _difficulty = State(initialValue: question.difficulty)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    QuestionContextPanel(
                        text: question.contextText,
                        warning: question.contextReview,
                        pages: question.sourcePages,
                        materialId: question.materialId
                    )
                    ForEach(question.materialImages ?? [], id: \.self) { path in
                        QuestionSourceImage(path: path)
                    }
                    MathText(content: question.stem)
                        .font(.subheadline)
                    if let path = question.imageURL { QuestionSourceImage(path: path) }
                    if question.sourcePages?.isEmpty != false,
                       let url = APIClient.shared.frameURL(question.pageImageURL), !question.pageImageURL.isEmpty {
                        Link("查看原 PDF 第 \(question.sourcePage) 页", destination: url)
                    }
                    ForEach(Array(question.options.enumerated()), id: \.offset) { _, option in
                        MathText(content: "\(option.key). \(option.text)").font(.subheadline)
                    }
                    if question.source == "material", question.sourcePage > 0,
                       question.contextReview == "缺少题干列出的作答条件" {
                        Button("从原页补读条件") { Task { await recheck() } }
                            .disabled(busy)
                    }
                    if question.qualityStatus != "source_only",
                       !question.pageImageURL.isEmpty {
                        Button {
                            showCrop = true
                        } label: {
                            Label("裁剪题图", systemImage: "crop")
                        }
                        .disabled(busy)
                    }
                }
                if !question.explanation.isEmpty {
                    Section("解析") {
                        MarkdownText(content: question.explanation)
                    }
                }
                Section("分类") {
                    TextField("模块", text: $module)
                    TextField("标签（用顿号分隔）", text: $tags)
                    TextField("答案", text: $answer)
                    Picker("难度", selection: $difficulty) {
                        ForEach(1...5, id: \.self) { value in
                            Text("\(value)").tag(value)
                        }
                    }
                    if question.qualityStatus == "needs_review" && question.paperSetId.isEmpty {
                        Toggle("核对无误，移入可练", isOn: $approve)
                    }
                }
                if let error {
                    Section {
                        Text(error).font(.caption).foregroundStyle(.red)
                    }
                }
            }
            .themeScreenBackground()
            .navigationTitle("编辑题目")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") { Task { await save() } }
                        .disabled(busy)
                }
            }
            .sheet(isPresented: $showCrop) {
                QuestionCropSheet(question: question) { _ in
                    showCrop = false
                    onChanged()
                    dismiss()
                }
            }
        }
    }

    private func save() async {
        busy = true
        defer { busy = false }
        do {
            _ = try await APIClient.shared.updateQuestion(
                id: question.id,
                tags: tags
                    .split(whereSeparator: { "、,，;； ".contains($0) })
                    .map(String.init)
                    .filter { !$0.isEmpty },
                module: module,
                answer: answer,
                difficulty: difficulty,
                reviewApproved: approve
            )
            onChanged()
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func recheck() async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            _ = try await APIClient.shared.recheckQuestionContext(id: question.id)
            onChanged()
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

private struct QuestionCropSheet: View {
    @Environment(\.dismiss) private var dismiss
    let question: BankQuestion
    let onSaved: (BankQuestion) -> Void

    @State private var image: UIImage?
    @State private var loading = true
    @State private var loadError: String?
    @State private var bbox: CGRect
    @State private var dragStart: CGPoint?
    @State private var saving = false
    @State private var error: String?

    init(question: BankQuestion, onSaved: @escaping (BankQuestion) -> Void) {
        self.question = question
        self.onSaved = onSaved
        _bbox = State(initialValue: Self.initialBox(question.cropBBox))
    }

    private static func initialBox(_ values: [Double]?) -> CGRect {
        guard let values, values.count == 4 else {
            return CGRect(x: 0.05, y: 0.05, width: 0.9, height: 0.9)
        }
        let x1 = min(values[0], values[2])
        let x2 = max(values[0], values[2])
        let y1 = min(values[1], values[3])
        let y2 = max(values[1], values[3])
        let width = max(0.02, x2 - x1)
        let height = max(0.02, y2 - y1)
        return CGRect(
            x: min(max(x1, 0), 1 - width),
            y: min(max(y1, 0), 1 - height),
            width: width,
            height: height
        )
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 12) {
                if let image {
                    GeometryReader { geometry in
                        let fitted = Self.fittedRect(imageSize: image.size, in: geometry.size)
                        ZStack(alignment: .topLeading) {
                            Color.clear
                                .frame(width: geometry.size.width, height: geometry.size.height)
                            Image(uiImage: image)
                                .resizable()
                                .scaledToFit()
                                .frame(width: geometry.size.width, height: geometry.size.height)
                            Rectangle()
                                .fill(Theme.accent.opacity(0.16))
                                .overlay(
                                    Rectangle().stroke(Theme.accent, lineWidth: 2)
                                )
                                .frame(
                                    width: bbox.width * fitted.width,
                                    height: bbox.height * fitted.height
                                )
                                .offset(
                                    x: fitted.minX + bbox.minX * fitted.width,
                                    y: fitted.minY + bbox.minY * fitted.height
                                )
                        }
                        .contentShape(Rectangle())
                        .gesture(
                            DragGesture(minimumDistance: 1, coordinateSpace: .local)
                                .onChanged { value in
                                    let start = dragStart ?? normalized(value.startLocation, in: fitted)
                                    if dragStart == nil { dragStart = start }
                                    let current = normalized(value.location, in: fitted)
                                    let rect = CGRect(
                                        x: min(start.x, current.x),
                                        y: min(start.y, current.y),
                                        width: abs(current.x - start.x),
                                        height: abs(current.y - start.y)
                                    )
                                    if rect.width >= 0.02, rect.height >= 0.02 {
                                        bbox = rect
                                    }
                                }
                                .onEnded { _ in dragStart = nil }
                        )
                    }
                    .background(Theme.paper)
                    .clipShape(RoundedRectangle(cornerRadius: 12))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12).stroke(Theme.line)
                    )
                    .padding(.horizontal, 16)

                    Text("在页面上拖动框选题目区域，松手后可再次拖动重画。保存后题目原图会更新。")
                        .font(.caption)
                        .foregroundStyle(Theme.muted)
                        .padding(.horizontal, 16)
                } else if let loadError {
                    ContentUnavailableView(
                        "原页加载失败",
                        systemImage: "photo",
                        description: Text(loadError)
                    )
                } else {
                    ProgressView("正在读取原页…")
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }

                if let error {
                    Text(error)
                        .font(.caption)
                        .foregroundStyle(.red)
                        .padding(.horizontal, 16)
                }
            }
            .padding(.vertical, 12)
            .background(Theme.background.ignoresSafeArea())
            .navigationTitle("裁剪题目图片")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button {
                        Task { await save() }
                    } label: {
                        if saving { ProgressView() } else { Text("保存裁剪") }
                    }
                    .disabled(saving || image == nil)
                }
            }
            .task { await loadImage() }
        }
    }

    private func loadImage() async {
        guard let url = APIClient.shared.frameURL(question.pageImageURL) else {
            loading = false
            loadError = "没有可裁剪的原页"
            return
        }
        loading = true
        let loaded = await RemoteImageLoader.shared.load(url)
        loading = false
        if let loaded {
            image = loaded
        } else {
            loadError = "图片加载失败"
        }
    }

    private func save() async {
        guard image != nil else { return }
        saving = true
        error = nil
        defer { saving = false }
        do {
            let values = [
                Double(bbox.minX), Double(bbox.minY),
                Double(bbox.maxX), Double(bbox.maxY),
            ]
            let updated = try await APIClient.shared.cropQuestion(
                id: question.id,
                bbox: values
            )
            onSaved(updated)
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private static func fittedRect(imageSize: CGSize, in container: CGSize) -> CGRect {
        guard imageSize.width > 0, imageSize.height > 0,
              container.width > 0, container.height > 0 else {
            return CGRect(origin: .zero, size: container)
        }
        let scale = min(container.width / imageSize.width, container.height / imageSize.height)
        let size = CGSize(width: imageSize.width * scale, height: imageSize.height * scale)
        return CGRect(
            x: (container.width - size.width) / 2,
            y: (container.height - size.height) / 2,
            width: size.width,
            height: size.height
        )
    }

    private func normalized(_ point: CGPoint, in fitted: CGRect) -> CGPoint {
        let x = (point.x - fitted.minX) / max(fitted.width, 1)
        let y = (point.y - fitted.minY) / max(fitted.height, 1)
        return CGPoint(
            x: min(max(x, 0), 1),
            y: min(max(y, 0), 1)
        )
    }
}
