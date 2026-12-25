import AVFoundation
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
    @State private var pendingDeletePaper: PaperSummaryModel?
    @State private var deletingPaperId: String?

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
                        .swipeActions(edge: .trailing, allowsFullSwipe: false) {
                            Button(role: .destructive) {
                                pendingDeletePaper = paper
                            } label: {
                                Label("删除", systemImage: "trash")
                            }
                            .disabled(
                                deletingPaperId != nil
                                    || paper.status == "processing"
                                    || paper.status == "committing"
                            )
                        }
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .themeScreenBackground()
        .navigationTitle("纸质批改")
        .navigationBarTitleDisplayMode(.inline)
        .sheet(isPresented: $showNew) {
            NewPaperSheet(existingTitles: papers.map(\.title)) {
                await load()
            }
        }
        .confirmationDialog(
            "删除这份纸卷？",
            isPresented: Binding(
                get: { pendingDeletePaper != nil },
                set: { if !$0 { pendingDeletePaper = nil } }
            ),
            titleVisibility: .visible,
            presenting: pendingDeletePaper
        ) { paper in
            Button("删除", role: .destructive) {
                Task { await deletePaper(paper) }
            }
            Button("取消", role: .cancel) { pendingDeletePaper = nil }
        } message: { paper in
            Text("《\(paper.title)》的照片和识别结果会一起删除，已入库的题库题目和考试报告会保留，无法恢复。")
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

    private func deletePaper(_ paper: PaperSummaryModel) async {
        deletingPaperId = paper.id
        defer { deletingPaperId = nil }
        do {
            try await APIClient.shared.deletePaper(id: paper.id)
            papers.removeAll { $0.id == paper.id }
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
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
    @State private var creating = false
    @State private var progress = ""
    @State private var error: String?
    @State private var draftPaperId: String?
    @State private var clientToken = UUID().uuidString
    let existingTitles: [String]
    let onCreated: () async -> Void

    private var effectiveTitle: String {
        let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "纸卷批改" : trimmed
    }

    private var duplicateTitle: Bool {
        let name = effectiveTitle.lowercased()
        return existingTitles.contains {
            $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == name
        }
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("试卷信息") {
                    TextField("试卷名称", text: $title)
                    if duplicateTitle {
                        Text("已有同名试卷《\(effectiveTitle)》，请更换名称。")
                            .font(.caption)
                            .foregroundStyle(.red)
                    }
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
                    Button {
                        photoSource = .library
                    } label: {
                        Label("从相册选择", systemImage: "photo.on.rectangle")
                    }
                    Button {
                        if UIImagePickerController.isSourceTypeAvailable(.camera) {
                            photoSource = .camera
                        } else {
                            error = "当前设备没有可用相机，请从相册选择。"
                        }
                    } label: {
                        Label("拍照", systemImage: "camera")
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
                                Text(draftPaperId == nil ? "开始识别" : "继续识别")
                            }
                            Spacer()
                        }
                    }
                    .disabled(creating || images.isEmpty || duplicateTitle)
                }

                if draftPaperId != nil {
                    Section {
                        Text("纸卷已经创建；如果上传或识别中断，点击「继续识别」会接着完成，不会重复创建。")
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                    }
                }

                if creating {
                    Section {
                        Text(progress)
                            .font(.caption)
                            .foregroundStyle(Theme.muted)
                    }
                }
            }
            .themeScreenBackground()
            .navigationTitle("新建纸质批改")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("取消") { dismiss() }
                }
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
                    FullScreenCameraView { image in
                        images.append(image)
                        photoSource = nil
                    }
                }
            }
        }
    }

    private func jpegData(_ image: UIImage) -> Data? {
        image.jpegData(compressionQuality: 0.85)
    }

    private func submit() async {
        if duplicateTitle {
            error = "已有同名试卷《\(effectiveTitle)》，请更换名称。"
            return
        }
        creating = true
        error = nil
        defer { creating = false }
        do {
            let paperId: String
            if let draftPaperId {
                paperId = draftPaperId
            } else {
                let paper = try await APIClient.shared.createPaper(
                    title: effectiveTitle,
                    subject: subject,
                    module: module,
                    durationMinutes: duration,
                    clientToken: clientToken
                )
                draftPaperId = paper.id
                paperId = paper.id
            }
            for (index, image) in images.enumerated() {
                guard let data = jpegData(image) else { continue }
                progress = "上传第 \(index + 1)/\(images.count) 页…"
                _ = try await APIClient.shared.uploadPaperPage(
                    paperId: paperId,
                    data: data,
                    filename: "page-\(index + 1).jpg",
                    mimeType: "image/jpeg",
                    orderIndex: index + 1
                )
            }
            progress = "开始识别…"
            try await APIClient.shared.processPaper(id: paperId)
            draftPaperId = nil
            clientToken = UUID().uuidString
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

final class CameraModel: NSObject, ObservableObject, AVCapturePhotoCaptureDelegate {
    @Published var error: String?
    let session = AVCaptureSession()
    private let output = AVCapturePhotoOutput()
    private var completion: ((UIImage?) -> Void)?
    private var configured = false

    func start() async {
        let granted = await AVCaptureDevice.requestAccess(for: .video)
        guard granted else {
            await MainActor.run {
                self.error = "没有相机权限，请到系统设置里允许考公私塾使用相机。"
            }
            return
        }
        guard let device = AVCaptureDevice.default(
            .builtInWideAngleCamera,
            for: .video,
            position: .back
        ) else {
            await MainActor.run { self.error = "当前设备没有可用相机。" }
            return
        }
        if !configured {
            do {
                let input = try AVCaptureDeviceInput(device: device)
                session.beginConfiguration()
                session.sessionPreset = .photo
                if session.canAddInput(input) {
                    session.addInput(input)
                }
                if session.canAddOutput(output) {
                    session.addOutput(output)
                }
                session.commitConfiguration()
                configured = true
            } catch {
                await MainActor.run {
                    self.error = "相机启动失败：\(error.localizedDescription)"
                }
                return
            }
        }
        if let connection = output.connection(with: .video),
           connection.isVideoRotationAngleSupported(90) {
            connection.videoRotationAngle = 90
        }
        Task.detached(priority: .userInitiated) { [session] in
            if !session.isRunning {
                session.startRunning()
            }
        }
    }

    func stop() {
        Task.detached(priority: .background) { [session] in
            if session.isRunning {
                session.stopRunning()
            }
        }
    }

    func capture(completion: @escaping (UIImage?) -> Void) {
        self.completion = completion
        output.capturePhoto(with: AVCapturePhotoSettings(), delegate: self)
    }

    func photoOutput(
        _ output: AVCapturePhotoOutput,
        didFinishProcessingPhoto photo: AVCapturePhoto,
        error: Error?
    ) {
        let image = photo.fileDataRepresentation().flatMap { UIImage(data: $0) }
        let callback = completion
        completion = nil
        Task { @MainActor in
            callback?(image)
        }
    }
}

final class PaperCameraPreviewView: UIView {
    override class var layerClass: AnyClass {
        AVCaptureVideoPreviewLayer.self
    }

    var previewLayer: AVCaptureVideoPreviewLayer {
        layer as! AVCaptureVideoPreviewLayer
    }
}

struct PaperCameraPreview: UIViewRepresentable {
    let session: AVCaptureSession

    func makeUIView(context: Context) -> PaperCameraPreviewView {
        let view = PaperCameraPreviewView()
        view.backgroundColor = .black
        view.previewLayer.session = session
        view.previewLayer.videoGravity = .resizeAspectFill
        return view
    }

    func updateUIView(_ view: PaperCameraPreviewView, context: Context) {}
}

struct FullScreenCameraView: View {
    @Environment(\.dismiss) private var dismiss
    @StateObject private var camera = CameraModel()
    let onCapture: (UIImage) -> Void

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            PaperCameraPreview(session: camera.session)
                .ignoresSafeArea()
            VStack {
                HStack {
                    Button {
                        dismiss()
                    } label: {
                        Image(systemName: "xmark")
                            .font(.title3.bold())
                            .foregroundStyle(.white)
                            .frame(width: 44, height: 44)
                            .background(.black.opacity(0.35))
                            .clipShape(Circle())
                    }
                    Spacer()
                }
                .padding(.horizontal, 18)
                .padding(.top, 8)
                Spacer()
                Button {
                    camera.capture { image in
                        if let image {
                            onCapture(image)
                            dismiss()
                        } else {
                            camera.error = "拍照失败，请重试。"
                        }
                    }
                } label: {
                    ZStack {
                        Circle()
                            .stroke(.white.opacity(0.85), lineWidth: 5)
                            .frame(width: 78, height: 78)
                        Circle()
                            .fill(.white)
                            .frame(width: 62, height: 62)
                    }
                }
                .padding(.bottom, 28)
            }
            if let error = camera.error {
                Text(error)
                    .font(.caption)
                    .foregroundStyle(.white)
                    .padding(12)
                    .background(.black.opacity(0.65))
                    .clipShape(RoundedRectangle(cornerRadius: 10))
                    .padding(.horizontal, 24)
            }
        }
        .statusBarHidden(true)
        .task { await camera.start() }
        .onDisappear { camera.stop() }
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
    @Environment(\.dismiss) private var dismiss
    let paperId: String
    @State private var paper: PaperDetailModel?
    @State private var drafts: [PaperQuestionDraft] = []
    @State private var nodes: [KnowledgeNode] = []
    @State private var loading = true
    @State private var working = false
    @State private var deleting = false
    @State private var retrying = false
    @State private var confirmingDelete = false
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
                    if !paper.error.isEmpty {
                        Text(paper.error).font(.caption).foregroundStyle(.red)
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
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button(role: .destructive) {
                    confirmingDelete = true
                } label: {
                    if deleting {
                        ProgressView()
                    } else {
                        Image(systemName: "trash")
                    }
                }
                .disabled(
                    deleting
                        || paper?.status == "processing"
                        || paper?.status == "committing"
                )
            }
        }
        .confirmationDialog(
            "删除这份纸卷？",
            isPresented: $confirmingDelete,
            titleVisibility: .visible
        ) {
            Button("删除", role: .destructive) {
                Task { await deletePaper() }
            }
            Button("取消", role: .cancel) {}
        } message: {
            Text("纸卷照片和识别结果会一起删除，已入库的题库题目和考试报告会保留，无法恢复。")
        }
        .task {
            await load()
            await loadNodes()
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(2))
                if shouldPoll(paper) {
                    await load()
                }
            }
        }
        .refreshable { await load() }
    }

    private func shouldPoll(_ paper: PaperDetailModel?) -> Bool {
        guard let paper else { return false }
        if paper.status == "processing" || paper.status == "committing" {
            return true
        }
        return paper.pages.contains {
            $0.status == "failed" && $0.errorKind == "transient"
        }
    }

    private func pageStateLabel(_ page: PaperPageModel) -> String {
        guard page.status == "failed" else { return "" }
        return page.errorKind == "transient" ? " · 自动重试中" : " · 失败"
    }

    private func retryPage(_ page: PaperPageModel) async {
        retrying = true
        defer { retrying = false }
        do {
            try await APIClient.shared.retryPaperPage(
                paperId: paperId,
                pageId: page.id
            )
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func reprocess() async {
        retrying = true
        defer { retrying = false }
        do {
            try await APIClient.shared.processPaper(id: paperId)
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func deletePaper() async {
        deleting = true
        defer { deleting = false }
        do {
            try await APIClient.shared.deletePaper(id: paperId)
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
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
        VStack(alignment: .leading, spacing: 8) {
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
                            Text("第 \(page.orderIndex) 页\(pageStateLabel(page))")
                                .font(.caption2)
                                .foregroundStyle(Theme.muted)
                        }
                    }
                }
            }
            let failedPages = paper.pages.filter { $0.status == "failed" }
            if !failedPages.isEmpty {
                HStack(spacing: 8) {
                    ForEach(failedPages) { page in
                        Button {
                            Task { await retryPage(page) }
                        } label: {
                            Label(
                                page.errorKind == "transient"
                                    ? "立即重试第 \(page.orderIndex) 页"
                                    : "重试第 \(page.orderIndex) 页",
                                systemImage: "arrow.clockwise"
                            )
                            .font(.caption2)
                        }
                        .buttonStyle(.bordered)
                        .disabled(retrying)
                    }
                }
            }
            if paper.status == "failed" && !paper.pages.isEmpty {
                Button {
                    Task { await reprocess() }
                } label: {
                    Label("重新识别全部", systemImage: "arrow.clockwise")
                        .font(.caption)
                }
                .buttonStyle(.bordered)
                .disabled(retrying)
            }
            if paper.status == "draft" && !paper.pages.isEmpty {
                Button {
                    Task { await reprocess() }
                } label: {
                    Label("开始识别", systemImage: "sparkles")
                        .font(.caption)
                }
                .buttonStyle(.borderedProminent)
                .disabled(retrying)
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
                Picker("题型", selection: $draft.type) {
                    Text("单选").tag("single")
                    Text("多选").tag("multiple")
                    Text("主观").tag("short")
                }
                .pickerStyle(.menu)
                .font(.caption2)
                .disabled(!editable)
                Spacer()
                Toggle("入库", isOn: $draft.included)
                    .labelsHidden()
                    .disabled(!editable)
            }
            TextField("模块", text: $draft.module)
                .font(.caption)
                .textFieldStyle(.roundedBorder)
            if !draft.cropURL.isEmpty,
               let url = APIClient.shared.frameURL(draft.cropURL) {
                RemoteImage(url: url) { phase in
                    if let image = phase.image {
                        image.resizable().scaledToFit()
                    } else {
                        RoundedRectangle(cornerRadius: 8)
                            .fill(Theme.line.opacity(0.3))
                            .frame(height: 120)
                    }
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
                ForEach(draft.options.indices, id: \.self) { index in
                    HStack(spacing: 6) {
                        TextField(
                            "A",
                            text: Binding(
                                get: { draft.options[index].key },
                                set: { key in
                                    draft.options[index] = ExamOption(
                                        key: key,
                                        text: draft.options[index].text
                                    )
                                }
                            )
                        )
                        .frame(width: 38)
                        .textFieldStyle(.roundedBorder)
                        .font(.caption)
                        TextField(
                            "选项内容",
                            text: Binding(
                                get: { draft.options[index].text },
                                set: { text in
                                    draft.options[index] = ExamOption(
                                        key: draft.options[index].key,
                                        text: text
                                    )
                                }
                            )
                        )
                        .textFieldStyle(.roundedBorder)
                        .font(.caption)
                        if editable {
                            Button(role: .destructive) {
                                draft.options.remove(at: index)
                            } label: {
                                Image(systemName: "trash")
                                    .font(.caption)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                if editable {
                    Button {
                        let next = String(
                            UnicodeScalar(65 + min(draft.options.count, 25))!
                        )
                        draft.options.append(ExamOption(key: next, text: ""))
                    } label: {
                        Label("添加选项", systemImage: "plus")
                            .font(.caption)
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
            if draft.type == "short" {
                VStack(alignment: .leading, spacing: 4) {
                    Text("评分点").font(.caption2.bold())
                    ForEach(draft.rubric.indices, id: \.self) { index in
                        HStack(spacing: 6) {
                            TextField(
                                "评分点",
                                text: Binding(
                                    get: { draft.rubric[index].point },
                                    set: { draft.rubric[index].point = $0 }
                                )
                            )
                            .textFieldStyle(.roundedBorder)
                            .font(.caption)
                            TextField(
                                "分值",
                                value: Binding(
                                    get: { draft.rubric[index].score },
                                    set: { draft.rubric[index].score = $0 }
                                ),
                                format: .number
                            )
                            .keyboardType(.decimalPad)
                            .textFieldStyle(.roundedBorder)
                            .frame(width: 54)
                            .font(.caption)
                            if editable {
                                Button(role: .destructive) {
                                    draft.rubric.remove(at: index)
                                } label: {
                                    Image(systemName: "trash")
                                        .font(.caption)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                    if editable {
                        Button {
                            draft.rubric.append(
                                RubricPoint(point: "", score: 1)
                            )
                        } label: {
                            Label("添加评分点", systemImage: "plus")
                                .font(.caption)
                        }
                    }
                }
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
