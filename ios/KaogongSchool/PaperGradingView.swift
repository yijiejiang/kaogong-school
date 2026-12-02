import PhotosUI
import SwiftUI
import UIKit

private enum PaperPhotoSource: String, Identifiable {
    case library
    case camera

    var id: String { rawValue }
}

private let paperModules = [
    "资料分析", "判断推理", "数量关系", "言语理解与表达",
    "常识判断", "科学推理", "申论", "其他",
]

private func paperStatusLabel(_ status: String) -> String {
    switch status {
    case "draft": return "草稿"
    case "processing": return "识别中"
    case "needs_review": return "待确认"
    case "committing": return "入库中"
    case "committed": return "已完成"
    case "failed": return "失败"
    default: return status
    }
}

struct PaperGradingView: View {
    @State private var papers: [PaperSummaryModel] = []
    @State private var loading = true
    @State private var error: String?
    @State private var showNew = false

    var body: some View {
        List {
            Section {
                Button {
                    showNew = true
                } label: {
                    Label("新建纸质批改", systemImage: "camera.viewfinder")
                        .font(.subheadline.bold())
                }
            }

            if let error {
                Section {
                    Text(error).font(.caption).foregroundStyle(.red)
                }
            }

            Section("我的纸卷") {
                if loading {
                    ProgressView("正在加载…")
                } else if papers.isEmpty {
                    Text("还没有纸卷。拍一张做完的试卷开始。")
                        .font(.caption)
                        .foregroundStyle(Theme.muted)
                } else {
                    ForEach(papers) { paper in
                        NavigationLink {
                            PaperDetailView(paperId: paper.id)
                        } label: {
                            paperRow(paper)
                        }
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .background(Theme.background.ignoresSafeArea())
        .navigationTitle("纸质批改")
        .navigationBarTitleDisplayMode(.inline)
        .sheet(isPresented: $showNew) {
            NewPaperSheet {
                await load()
            }
        }
        .task {
            await load()
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(3))
                await load()
            }
        }
        .refreshable { await load() }
    }

    private func paperRow(_ paper: PaperSummaryModel) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text(paper.title).font(.subheadline.bold())
                Text(paperStatusLabel(paper.status))
                    .font(.caption2)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Theme.accentSoft)
                    .foregroundStyle(Theme.accent)
                    .clipShape(Capsule())
            }
            Text("\(paper.subject)\(paper.module.isEmpty ? "" : " · \(paper.module)") · \(paper.pageCount) 页 · \(paper.questionCount) 题")
                .font(.caption2)
                .foregroundStyle(Theme.muted)
            ProgressView(value: min(max(paper.progress, 0), 1))
                .tint(Theme.accent)
            if !paper.message.isEmpty {
                Text(paper.message)
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
            }
        }
        .padding(.vertical, 2)
    }

    private func load() async {
        do {
            papers = try await APIClient.shared.papers()
            error = nil
        } catch {
            if papers.isEmpty { self.error = error.localizedDescription }
        }
        loading = false
    }
}

private struct NewPaperSheet: View {
    @Environment(\.dismiss) private var dismiss
    @State private var title = ""
    @State private var subject = "行测"
    @State private var module = "资料分析"
    @State private var duration = 30
    @State private var images: [UIImage] = []
    @State private var photoSource: PaperPhotoSource?
    @State private var cameraImage: UIImage?
    @State private var creating = false
    @State private var progress = ""
    @State private var error: String?
    let onCreated: () async -> Void

    var body: some View {
        NavigationStack {
            Form {
                Section("试卷信息") {
                    TextField("试卷名称", text: $title)
                    Picker("科目", selection: $subject) {
                        Text("行测").tag("行测")
                        Text("申论").tag("申论")
                        Text("其他").tag("其他")
                    }
                    Picker("模块", selection: $module) {
                        ForEach(paperModules, id: \.self) { Text($0).tag($0) }
                    }
                    Stepper("用时 \(duration) 分钟", value: $duration, in: 0...300, step: 5)
                }

                Section("试卷照片") {
                    HStack {
                        Button {
                            photoSource = .library
                        } label: {
                            Label("从相册选择", systemImage: "photo.on.rectangle")
                        }
                        Spacer()
                        Button {
                            if UIImagePickerController.isSourceTypeAvailable(.camera) {
                                photoSource = .camera
                            } else {
                                error = "当前设备没有可用相机，请从相册选择。"
                            }
                        } label: {
                            Label("拍照", systemImage: "camera")
                        }
                    }
                    if !images.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                ForEach(Array(images.enumerated()), id: \.offset) { index, image in
                                    ZStack(alignment: .topTrailing) {
                                        Image(uiImage: image)
                                            .resizable()
                                            .scaledToFill()
                                            .frame(width: 74, height: 96)
                                            .clipShape(RoundedRectangle(cornerRadius: 8))
                                        Button {
                                            images.remove(at: index)
                                        } label: {
                                            Image(systemName: "xmark.circle.fill")
                                                .foregroundStyle(.white, .black.opacity(0.5))
                                        }
                                        .padding(2)
                                    }
                                }
                            }
                        }
                    }
                    Text("按页顺序添加，最多 30 页，单张不超过 20MB。")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }

                if let error {
                    Section {
                        Text(error).font(.caption).foregroundStyle(.red)
                    }
                }

                Section {
                    Button {
                        Task { await submit() }
                    } label: {
                        HStack {
                            Spacer()
                            if creating {
                                ProgressView()
                            } else {
                                Text("开始识别")
                            }
                            Spacer()
                        }
                    }
                    .disabled(creating || images.isEmpty)
                }

                if creating {
                    Section {
                        Text(progress)
                            .font(.caption)
                            .foregroundStyle(Theme.muted)
                    }
                }
            }
            .navigationTitle("新建纸质批改")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("取消") { dismiss() }
                }
            }
            .onChange(of: cameraImage) { _, image in
                if let image { images.append(image) }
                cameraImage = nil
                photoSource = nil
            }
            .fullScreenCover(item: $photoSource) { source in
                switch source {
                case .library:
                    PhotoLibraryPicker { picked in
                        if picked.isEmpty {
                            error = "没有读取到照片，请重试；iCloud 照片请先下载到本机。"
                        } else {
                            images.append(contentsOf: picked)
                        }
                        photoSource = nil
                    }
                case .camera:
                    CameraPicker(image: $cameraImage)
                }
            }
        }
    }

    private func jpegData(_ image: UIImage) -> Data? {
        image.jpegData(compressionQuality: 0.85)
    }

    private func submit() async {
        creating = true
        error = nil
        defer { creating = false }
        do {
            let paper = try await APIClient.shared.createPaper(
                title: title.isEmpty ? "纸卷批改" : title,
                subject: subject,
                module: module,
                durationMinutes: duration
            )
            for (index, image) in images.enumerated() {
                guard let data = jpegData(image) else { continue }
                progress = "上传第 \(index + 1)/\(images.count) 页…"
                _ = try await APIClient.shared.uploadPaperPage(
                    paperId: paper.id,
                    data: data,
                    filename: "page-\(index + 1).jpg",
                    mimeType: "image/jpeg",
                    orderIndex: index + 1
                )
            }
            progress = "开始识别…"
            try await APIClient.shared.processPaper(id: paper.id)
            await onCreated()
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

struct PhotoLibraryPicker: UIViewControllerRepresentable {
    let onPicked: ([UIImage]) -> Void
    @Environment(\.dismiss) private var dismiss

    func makeUIViewController(context: Context) -> PHPickerViewController {
        var configuration = PHPickerConfiguration()
        configuration.filter = .images
        configuration.selectionLimit = 30
        configuration.preferredAssetRepresentationMode = .current
        let picker = PHPickerViewController(configuration: configuration)
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ controller: PHPickerViewController, context: Context) {}

    func makeCoordinator() -> Coordinator {
        Coordinator(self)
    }

    final class Coordinator: NSObject, PHPickerViewControllerDelegate {
        let parent: PhotoLibraryPicker

        init(_ parent: PhotoLibraryPicker) {
            self.parent = parent
        }

        func picker(
            _ picker: PHPickerViewController,
            didFinishPicking results: [PHPickerResult]
        ) {
            parent.dismiss()
            guard !results.isEmpty else { return }
            Task {
                var images: [UIImage] = []
                for result in results {
                    let image: UIImage? = await withCheckedContinuation { continuation in
                        result.itemProvider.loadObject(ofClass: UIImage.self) { object, _ in
                            continuation.resume(returning: object as? UIImage)
                        }
                    }
                    if let image {
                        images.append(image)
                    }
                }
                await MainActor.run {
                    self.parent.onPicked(images)
                }
            }
        }
    }
}

struct CameraPicker: UIViewControllerRepresentable {
    @Binding var image: UIImage?
    @Environment(\.dismiss) private var dismiss

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let picker = UIImagePickerController()
        picker.sourceType = .camera
        picker.modalPresentationStyle = .fullScreen
        picker.allowsEditing = false
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ controller: UIImagePickerController, context: Context) {}

    func makeCoordinator() -> Coordinator {
        Coordinator(self)
    }

    final class Coordinator: NSObject, UINavigationControllerDelegate, UIImagePickerControllerDelegate {
        let parent: CameraPicker

        init(_ parent: CameraPicker) {
            self.parent = parent
        }

        func imagePickerController(
            _ picker: UIImagePickerController,
            didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]
        ) {
            parent.image = info[.originalImage] as? UIImage
            parent.dismiss()
        }

        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) {
            parent.dismiss()
        }
    }
}

struct PaperQuestionDraft: Identifiable {
    let id: String
    let number: String
    var type: String
    var stem: String
    var options: [ExamOption]
    var studentValue: String
    var studentText: String
    var correctValue: String
    var correctReference: String
    var rubric: [RubricPoint]
    var score: Double
    var maxScore: Double
    var comment: String
    var module: String
    var tags: String
    var knowledgePointId: String
    var included: Bool
    let confidence: Double
    let warnings: [String]
    let hasFigure: Bool
    let cropURL: String
    let kpCandidates: [PaperKpCandidate]

    init(_ question: PaperQuestionModel) {
        id = question.id
        number = question.number
        type = question.type
        stem = question.stem
        options = question.options
        studentValue = question.studentAnswer.value ?? ""
        studentText = question.studentAnswer.text ?? ""
        correctValue = question.correctAnswer.value ?? ""
        correctReference = question.correctAnswer.reference
            ?? question.correctAnswer.text
            ?? question.correctAnswer.value
            ?? ""
        rubric = question.rubric
        score = question.score
        maxScore = question.maxScore
        comment = question.comment
        module = question.module
        tags = question.tags.joined(separator: "、")
        knowledgePointId = question.knowledgePointId
        included = question.included
        confidence = question.confidence
        warnings = question.warnings
        hasFigure = question.hasFigure
        cropURL = question.cropURL
        kpCandidates = question.kpCandidates
    }

    var payload: [String: Any] {
        [
            "stem": stem,
            "type": type,
            "options": options.map { ["key": $0.key, "text": $0.text] },
            "student_answer": ["value": studentValue, "text": studentText],
            "correct_answer": [
                "value": correctValue,
                "reference": correctReference,
            ],
            "rubric": rubric.map {
                [
                    "point": $0.point,
                    "keywords": $0.keywords ?? [],
                    "score": $0.score,
                ]
            },
            "score": score,
            "max_score": maxScore,
            "comment": comment,
            "module": module,
            "tags": tags
                .split(whereSeparator: { ",，、 ".contains($0) })
                .map(String.init),
            "knowledge_point_id": knowledgePointId,
            "included": included,
        ]
    }
}

struct PaperDetailView: View {
    let paperId: String
    @State private var paper: PaperDetailModel?
    @State private var drafts: [PaperQuestionDraft] = []
    @State private var nodes: [KnowledgeNode] = []
    @State private var loading = true
    @State private var working = false
    @State private var error: String?
    @State private var notice: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if loading {
                    ProgressView("正在加载纸卷…")
                } else if let paper {
                    header(paper)
                    if let error {
                        Text(error).font(.caption).foregroundStyle(.red)
                    }
                    if let notice {
                        Text(notice).font(.caption).foregroundStyle(Theme.accent)
                    }
                    pages(paper)
                    if paper.status == "needs_review" || paper.status == "failed" {
                        review(paper)
                    }
                    if paper.status == "committed" {
                        committed(paper, result: paper.result)
                    }
                } else {
                    Text(error ?? "纸卷不存在。")
                        .font(.caption)
                        .foregroundStyle(Theme.muted)
                }
            }
            .padding()
        }
        .background(Theme.background.ignoresSafeArea())
        .navigationTitle("纸卷批改")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            await load()
            await loadNodes()
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(2))
                if paper?.status == "processing" || paper?.status == "committing" {
                    await load()
                }
            }
        }
        .refreshable { await load() }
    }

    private func header(_ paper: PaperDetailModel) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(paper.title).font(.title3.bold())
                Text(paperStatusLabel(paper.status))
                    .font(.caption2)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(Theme.accentSoft)
                    .foregroundStyle(Theme.accent)
                    .clipShape(Capsule())
            }
            Text("\(paper.subject)\(paper.module.isEmpty ? "" : " · \(paper.module)") · \(paper.pageCount) 页 · \(paper.questionCount) 题")
                .font(.caption2)
                .foregroundStyle(Theme.muted)
            ProgressView(value: min(max(paper.progress, 0), 1))
                .tint(Theme.accent)
            Text(paper.message)
                .font(.caption2)
                .foregroundStyle(Theme.muted)
        }
    }

    private func pages(_ paper: PaperDetailModel) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(paper.pages) { page in
                    VStack(spacing: 4) {
                        if let url = APIClient.shared.frameURL(page.imageURL) {
                            AsyncImage(url: url) { image in
                                image.resizable().scaledToFill()
                            } placeholder: {
                                RoundedRectangle(cornerRadius: 8)
                                    .fill(Theme.line.opacity(0.3))
                            }
                            .frame(width: 84, height: 112)
                            .clipShape(RoundedRectangle(cornerRadius: 8))
                        }
                        Text("第 \(page.orderIndex) 页\(page.status == "failed" ? " · 失败" : "")")
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                    }
                }
            }
        }
    }

    private func review(_ paper: PaperDetailModel) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            let included = drafts.filter(\.included)
            let missing = included.filter { $0.knowledgePointId.isEmpty }.count
            HStack {
                Text("已选 \(included.count) 道题")
                    .font(.caption.bold())
                if missing > 0 {
                    Text("· \(missing) 道没选知识点")
                        .font(.caption)
                        .foregroundStyle(.red)
                }
                Spacer()
                Button {
                    Task { await commit() }
                } label: {
                    if working {
                        ProgressView()
                    } else {
                        Text(paper.status == "failed" ? "重新提交" : "确认入库")
                            .font(.subheadline.bold())
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(working || included.isEmpty || missing > 0)
            }

            ForEach($drafts) { $draft in
                PaperQuestionEditor(draft: $draft, nodes: nodes, editable: true)
            }
        }
    }

    private func committed(
        _ paper: PaperDetailModel,
        result: PaperResultModel
    ) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(
                "已入库 \(result.imported ?? 0) 道题",
                systemImage: "checkmark.circle.fill"
            )
            .font(.subheadline.bold())
            .foregroundStyle(Theme.accent)
            if let attemptId = result.attemptId {
                NavigationLink {
                    ReportView(attemptId: attemptId)
                } label: {
                    Label("查看批改报告", systemImage: "doc.text.magnifyingglass")
                        .font(.subheadline)
                }
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.accentSoft)
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private func load() async {
        do {
            let detail = try await APIClient.shared.paper(id: paperId)
            paper = detail
            let ids = Set(detail.questions.map(\.id))
            if Set(drafts.map(\.id)) != ids {
                drafts = detail.questions.map(PaperQuestionDraft.init)
            } else {
                drafts = drafts.map { draft in
                    guard let latest = detail.questions.first(where: { $0.id == draft.id }) else {
                        return draft
                    }
                    var copy = draft
                    if copy.included != latest.included {
                        copy.included = latest.included
                    }
                    return copy
                }
            }
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
    }

    private func loadNodes() async {
        do {
            nodes = try await APIClient.shared.knowledgeTree()
                .filter { $0.level >= 2 }
        } catch {
            // 没有知识点列表也能编辑其他字段
        }
    }

    private func commit() async {
        guard let paper else { return }
        working = true
        error = nil
        do {
            for draft in drafts where draft.included {
                _ = try await APIClient.shared.updatePaperQuestion(
                    paperId: paper.id,
                    questionId: draft.id,
                    payload: draft.payload
                )
            }
            try await APIClient.shared.commitPaper(id: paper.id)
            notice = "正在写入题库和学情…"
            await load()
        } catch {
            self.error = error.localizedDescription
        }
        working = false
    }
}

private struct PaperQuestionEditor: View {
    @Binding var draft: PaperQuestionDraft
    let nodes: [KnowledgeNode]
    let editable: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(draft.number.isEmpty ? "未编号" : "第 \(draft.number) 题")
                    .font(.caption.bold())
                Text(draft.type == "short" ? "主观" : "客观")
                    .font(.caption2)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Theme.line.opacity(0.4))
                    .clipShape(Capsule())
                Spacer()
                Toggle("入库", isOn: $draft.included)
                    .labelsHidden()
                    .disabled(!editable)
            }
            if !draft.cropURL.isEmpty,
               let url = APIClient.shared.frameURL(draft.cropURL) {
                AsyncImage(url: url) { image in
                    image.resizable().scaledToFit()
                } placeholder: {
                    RoundedRectangle(cornerRadius: 8)
                        .fill(Theme.line.opacity(0.3))
                        .frame(height: 120)
                }
                .frame(maxHeight: 220)
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }
            TextEditor(text: $draft.stem)
                .frame(minHeight: 60)
                .font(.caption)
                .overlay(
                    RoundedRectangle(cornerRadius: 6).stroke(Theme.line)
                )
            if draft.type != "short" {
                ForEach(draft.options) { option in
                    HStack {
                        Text(option.key).font(.caption.bold())
                        Text(option.text).font(.caption)
                    }
                }
            }
            HStack {
                TextField(
                    draft.type == "short" ? "学生作答（手写转写）" : "学生答案",
                    text: draft.type == "short"
                        ? $draft.studentText
                        : $draft.studentValue
                )
                .font(.caption)
                .textFieldStyle(.roundedBorder)
                TextField(
                    draft.type == "short" ? "参考答案" : "正确答案",
                    text: draft.type == "short"
                        ? $draft.correctReference
                        : $draft.correctValue
                )
                .font(.caption)
                .textFieldStyle(.roundedBorder)
            }
            HStack {
                Text("得分")
                    .font(.caption2)
                TextField("得分", value: $draft.score, format: .number)
                    .keyboardType(.decimalPad)
                    .textFieldStyle(.roundedBorder)
                Text("/")
                TextField("满分", value: $draft.maxScore, format: .number)
                    .keyboardType(.decimalPad)
                    .textFieldStyle(.roundedBorder)
            }
            TextField("评语/讲解", text: $draft.comment, axis: .vertical)
                .font(.caption)
                .textFieldStyle(.roundedBorder)
            TextField("标签（顿号分隔）", text: $draft.tags)
                .font(.caption)
                .textFieldStyle(.roundedBorder)
            Picker("知识点", selection: $draft.knowledgePointId) {
                Text("未选择").tag("")
                ForEach(nodes) { node in
                    Text("\(node.name)（\(node.module)）").tag(node.id)
                }
            }
            .font(.caption)
            if !draft.warnings.isEmpty {
                Text(draft.warnings.joined(separator: " · "))
                    .font(.caption2)
                    .foregroundStyle(.orange)
            }
        }
        .padding(10)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }
}
