import SwiftUI
import UniformTypeIdentifiers

struct LibraryView: View {
    @State private var materials: [MaterialItem] = []
    @State private var tree: [KnowledgeNode] = []
    @State private var loading = true
    @State private var error: String?
    @State private var showUploadSheet = false
    @State private var showPaperBookUpload = false
    @State private var showURLSheet = false
    @State private var busy = false
    @State private var query = ""
    @State private var searching = false
    @State private var searchResult: SearchResponse?

    var body: some View {
        List {
            Section("在资料库中搜索") {
                HStack(spacing: 8) {
                    TextField("搜索知识点、原文或题型", text: $query)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .onSubmit { Task { await search() } }
                    Button {
                        Task { await search() }
                    } label: {
                        if searching {
                            ProgressView()
                        } else {
                            Image(systemName: "magnifyingglass")
                        }
                    }
                    .disabled(searching || query.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                if let searchResult {
                    searchResults(searchResult)
                }
            }
    
            Section("知识树") {
                NavigationLink {
                    KnowledgeTreeView()
                } label: {
                    HStack {
                        Label("浏览知识树", systemImage: "tree")
                        Spacer()
                        Text("\(tree.count) 个节点")
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                    }
                }
            }
    
            Section("资料列表") {
                if loading {
                    ProgressView("正在加载资料…")
                } else if materials.isEmpty {
                    Text("资料库还是空的。点右上角上传文件、导入网页或添加示例资料。")
                        .font(.caption)
                        .foregroundStyle(Theme.muted)
                } else {
                    ForEach(materials) { material in
                        NavigationLink {
                            MaterialDetailView(materialId: material.id)
                        } label: {
                            materialRow(material)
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
        .listStyle(.insetGrouped)
        .themeScreenBackground()
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Button {
                        showUploadSheet = true
                    } label: {
                        Label("上传资料", systemImage: "square.and.arrow.up")
                    }
                    Button {
                        showPaperBookUpload = true
                    } label: {
                        Label("上传题本套卷", systemImage: "books.vertical")
                    }
                    Button {
                        showURLSheet = true
                    } label: {
                        Label("导入网页", systemImage: "link")
                    }
                    Button {
                        Task { await importSample() }
                    } label: {
                        Label("添加示例资料", systemImage: "sparkles")
                    }
                } label: {
                    Image(systemName: "plus")
                }
            }
        }
        .overlay {
            if busy {
                ProgressView("正在处理…")
                    .padding()
                    .background(.regularMaterial)
                    .clipShape(RoundedRectangle(cornerRadius: 12))
            }
        }
        .sheet(isPresented: $showUploadSheet) {
            MaterialUploadSheet {
                Task { await load() }
            }
        }
        .sheet(isPresented: $showURLSheet) {
            ImportURLSheet {
                Task { await load() }
            }
        }
        .sheet(isPresented: $showPaperBookUpload) {
            PaperBookUploadView { material in
                materials.insert(material, at: 0)
                showPaperBookUpload = false
                Task { await waitForReady(material.id) }
            }
        }
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        do {
            async let materialTask = APIClient.shared.materials()
            async let treeTask = APIClient.shared.knowledgeTree()
            materials = try await materialTask
            tree = try await treeTask
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
    }

    private func search() async {
        let target = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !target.isEmpty else { return }
        searching = true
        defer { searching = false }
        do {
            searchResult = try await APIClient.shared.searchMaterials(
                query: target,
                topK: 6
            )
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func importSample() async {
        busy = true
        defer { busy = false }
        do {
            let material = try await APIClient.shared.seedSample()
            materials.insert(material, at: 0)
            await waitForReady(material.id)
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func waitForReady(_ id: String) async {
        for _ in 0..<30 {
            try? await Task.sleep(for: .seconds(2))
            await load()
            if let item = materials.first(where: { $0.id == id }),
               item.status == "ready" || item.status == "failed" {
                return
            }
        }
    }

    private func materialRow(_ material: MaterialItem) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(material.title)
                    .font(.subheadline.bold())
                    .lineLimit(1)
                Spacer()
                statusBadge(material.status)
            }
            HStack(spacing: 6) {
                Text(kindLabel(material.kind))
                Text("·")
                if material.docKind == "paper_book" {
                    Text("题本 · 答案 \(material.answerSectionCount ?? 0) 段")
                } else {
                    Text("\(material.chunkCount) 个分块")
                }
                if !material.subject.isEmpty || !material.module.isEmpty {
                    Text("·")
                    Text([material.subject, material.module]
                        .filter { !$0.isEmpty }
                        .joined(separator: " / "))
                }
            }
            .font(.caption2)
            .foregroundStyle(Theme.muted)
            if !material.error.isEmpty {
                Text(material.error)
                    .font(.caption2)
                    .foregroundStyle(.red)
                    .lineLimit(2)
            }
        }
        .padding(.vertical, 2)
    }

    @ViewBuilder
    private func searchResults(_ result: SearchResponse) -> some View {
        if !result.cards.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Text("知识卡片")
                    .font(.caption.bold())
                    .foregroundStyle(Theme.muted)
                ForEach(result.cards) { card in
                    VStack(alignment: .leading, spacing: 3) {
                        Text(card.title)
                            .font(.subheadline.bold())
                        if !card.summary.isEmpty {
                            Text(card.summary)
                                .font(.caption)
                                .foregroundStyle(Theme.muted)
                                .lineLimit(3)
                        }
                    }
                    .padding(9)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Theme.accentSoft)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                }
            }
        }
        ForEach(result.results) { hit in
            NavigationLink {
                MaterialDetailView(materialId: hit.materialId)
            } label: {
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text(hit.materialTitle)
                            .font(.caption.bold())
                        if let page = hit.page {
                            Text("第 \(page) 页")
                                .font(.caption2)
                                .foregroundStyle(Theme.muted)
                        }
                        if let start = hit.timeStart {
                            Text(chunkTimeLabel(start, hit.timeEnd))
                                .font(.caption2)
                                .foregroundStyle(Theme.accent)
                        }
                        Spacer()
                        Text(String(format: "%.2f", hit.score))
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                    }
                    Text(hit.content)
                        .font(.caption)
                        .lineLimit(4)
                    if !hit.knowledgePointName.isEmpty {
                        Text(hit.knowledgePointName)
                            .font(.caption2)
                            .foregroundStyle(Theme.accent)
                    }
                }
                .padding(.vertical, 2)
            }
        }
        if result.cards.isEmpty && result.results.isEmpty {
            Text("没有找到相关内容。")
                .font(.caption)
                .foregroundStyle(Theme.muted)
        }
    }

    private func statusBadge(_ status: String) -> some View {
        let label: String
        let color: Color
        switch status {
        case "ready":
            label = "已就绪"
            color = Theme.accent
        case "failed":
            label = "失败"
            color = .red
        default:
            label = "入库中"
            color = .orange
        }
        return Text(label)
            .font(.caption2.bold())
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(color.opacity(0.12))
            .foregroundStyle(color)
            .clipShape(Capsule())
    }

    private func kindLabel(_ kind: String) -> String {
        switch kind {
        case "url": return "网页"
        case "image": return "图片"
        case "video": return "视频"
        case "audio": return "音频"
        case "sample": return "示例"
        default: return "文件"
        }
    }
}

private struct PaperBookUploadView: View {
    @Environment(\.dismiss) private var dismiss
    let onUploaded: (MaterialItem) -> Void

    @State private var bookURL: URL?
    @State private var answerURL: URL?
    @State private var showBookPicker = false
    @State private var showAnswerPicker = false
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section("题本 PDF") {
                    Button {
                        showBookPicker = true
                    } label: {
                        Label(
                            bookURL?.lastPathComponent ?? "选择题本 PDF",
                            systemImage: "doc.text"
                        )
                        .lineLimit(1)
                    }
                }
                Section("答案 PDF（可选，可稍后补传）") {
                    Button {
                        showAnswerPicker = true
                    } label: {
                        Label(
                            answerURL?.lastPathComponent ?? "选择答案 PDF",
                            systemImage: "checklist"
                        )
                        .lineLimit(1)
                    }
                    if answerURL != nil {
                        Button("移除已选答案 PDF", role: .destructive) {
                            answerURL = nil
                        }
                    }
                }
                Section {
                    Text("上传后会自动识别套卷；答案 PDF 可同时上传，也可稍后在资料详情补传。出题时可直接选某一套。")
                        .font(.caption)
                        .foregroundStyle(Theme.muted)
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
            .navigationTitle("上传题本套卷")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button {
                        Task { await upload() }
                    } label: {
                        if busy { ProgressView() } else { Text("上传") }
                    }
                    .disabled(busy || bookURL == nil)
                }
            }
            .fileImporter(
                isPresented: $showBookPicker,
                allowedContentTypes: [.pdf],
                allowsMultipleSelection: false
            ) { result in
                if case .success(let urls) = result { bookURL = urls.first }
            }
            .fileImporter(
                isPresented: $showAnswerPicker,
                allowedContentTypes: [.pdf],
                allowsMultipleSelection: false
            ) { result in
                if case .success(let urls) = result { answerURL = urls.first }
            }
        }
    }

    private func upload() async {
        guard let bookURL else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            let book = try read(bookURL)
            let answer = try answerURL.map(read)
            let material = try await APIClient.shared.uploadMaterial(
                data: book.data,
                filename: book.name,
                mimeType: book.mime,
                answerData: answer?.data,
                answerFilename: answer?.name,
                answerMimeType: answer?.mime,
                extractQuestions: false,
                paperBook: true
            )
            onUploaded(material)
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func read(_ url: URL) throws -> (data: Data, name: String, mime: String) {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let data = try Data(contentsOf: url)
        let name = url.lastPathComponent
        let mime = UTType(filenameExtension: url.pathExtension)?.preferredMIMEType
            ?? "application/pdf"
        return (data, name, mime)
    }
}

private struct MaterialDetailView: View {
    let materialId: String

    @Environment(\.dismiss) private var dismiss
    @State private var detail: MaterialDetail?
    @State private var loading = true
    @State private var error: String?
    @State private var busy = false
    @State private var showDelete = false
    @State private var selectedChunk: MaterialChunk?
    @State private var sets: [PaperSetModel] = []
    @State private var editingSet: PaperSetModel?
    @State private var coverage: MaterialCoverage?
    @State private var pdfMode = "auto"
    @State private var ocrEngine = "deepseek"
    @State private var targetPage = ""
    @State private var actionMessage: String?
    @State private var showAnswerPicker = false
    @State private var initializedOptions = false

    private var isPdf: Bool {
        (detail?.material.filename ?? "").lowercased().hasSuffix(".pdf")
    }

    private var isPaperBook: Bool {
        detail?.material.docKind == "paper_book"
    }

    private var incompletePages: [MaterialPdfPageModel] {
        (coverage?.pages ?? []).filter { !["ready", "blank"].contains($0.status) }
    }

    private var isActive: Bool {
        guard let material = detail?.material else { return false }
        if material.status == "pending" || material.status == "processing" { return true }
        if material.answerStatus == "pending" { return true }
        let detection = material.detectionStatus ?? ""
        if detection == "pending" || detection == "processing" { return true }
        guard let job = coverage?.job else { return false }
        return job.status == "pending" || job.status == "processing"
    }

    var body: some View {
        Group {
            if loading {
                ProgressView("正在读取资料…")
            } else if let detail {
                List {
                    Section("资料信息") {
                        LabeledContent("标题", value: detail.material.title)
                        LabeledContent("类型", value: kindLabel(detail.material.kind))
                        LabeledContent("状态", value: statusLabel(detail.material.status))
                        if !detail.material.subject.isEmpty {
                            LabeledContent("科目", value: detail.material.subject)
                        }
                        if !detail.material.module.isEmpty {
                            LabeledContent("模块", value: detail.material.module)
                        }
                        LabeledContent("分块", value: "\(detail.material.chunkCount)")
                        if detail.material.docKind == "paper_book" {
                            LabeledContent(
                                "答案",
                                value: paperAnswerLabel(detail.material)
                            )
                            LabeledContent(
                                "PDF 页数",
                                value: "\(detail.material.pdfPageCount ?? 0)"
                            )
                        }
                        if let model = detail.material.embeddingModel, !model.isEmpty {
                            LabeledContent("向量模型", value: model)
                        }
                        if let size = detail.material.sizeBytes, size > 0 {
                            LabeledContent("大小", value: formatSize(size))
                        }
                        if !detail.material.error.isEmpty {
                            Text(detail.material.error)
                                .font(.caption)
                                .foregroundStyle(.red)
                        }
                    }

                    Section("操作") {
                        if !isPdf {
                            Button {
                                Task { await runReindex() }
                            } label: {
                                Label("重新索引", systemImage: "arrow.clockwise")
                            }
                            .disabled(busy)
                        }
                        if let actionMessage, !actionMessage.isEmpty {
                            Text(actionMessage)
                                .font(.caption)
                                .foregroundStyle(Theme.accent)
                        }
                        Button(role: .destructive) {
                            showDelete = true
                        } label: {
                            Label("删除资料", systemImage: "trash")
                        }
                        .disabled(busy)
                    }

                    if isPdf {
                        Section("识别与逐页覆盖") {
                            coverageRows
                        }
                    }

                    if detail.material.docKind == "paper_book" {
                        Section("套卷") {
                            if sets.isEmpty {
                                Text("正在识别套卷，或没有识别到套卷。")
                                    .font(.caption)
                                    .foregroundStyle(Theme.muted)
                            } else {
                                ForEach(sets) { item in
                                    VStack(alignment: .leading, spacing: 4) {
                                        HStack {
                                            Text(item.title)
                                                .font(.subheadline.bold())
                                            Spacer()
                                            Text(paperSetStatusLabel(item.status))
                                                .font(.caption2.bold())
                                                .foregroundStyle(
                                                    item.status == "ready"
                                                        ? Theme.accent
                                                        : Theme.muted
                                                )
                                        }
                                        Text(
                                            "第 \(item.startPage)–\(item.endPage) 页 · \(item.questionCount)/\(item.expectedCount) 题 · 答案 \(item.answerCount)"
                                        )
                                        .font(.caption2)
                                        .foregroundStyle(Theme.muted)
                                        Button("填写答案") {
                                            editingSet = item
                                        }
                                        .font(.caption)
                                    }
                                    .padding(.vertical, 2)
                                }
                            }
                        }
                    }

                    Section("分块内容") {
                        if detail.chunks.isEmpty {
                            Text("还没有分块。")
                                .font(.caption)
                                .foregroundStyle(Theme.muted)
                        } else {
                            ForEach(detail.chunks) { chunk in
                                Button {
                                    selectedChunk = chunk
                                } label: {
                                    MaterialChunkCard(chunk: chunk)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }
                .listStyle(.insetGrouped)
                .scrollContentBackground(.hidden)
            } else {
                ContentUnavailableView(
                    "资料不可用",
                    systemImage: "doc.questionmark",
                    description: Text(error ?? "没有找到这份资料。")
                )
            }
        }
        .background(Theme.background.ignoresSafeArea())
        .navigationTitle(detail?.material.title ?? "资料详情")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            await load()
            await loadSets()
        }
        .task {
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(2))
                guard isPdf, isActive else { continue }
                await loadCoverage()
                let next = try? await APIClient.shared.materialDetail(id: materialId)
                if let next {
                    detail = next
                }
                if isPaperBook { await loadSets() }
            }
        }
        .refreshable {
            await load()
            await loadSets()
        }
        .fileImporter(
            isPresented: $showAnswerPicker,
            allowedContentTypes: [.pdf],
            allowsMultipleSelection: false
        ) { result in
            if case .success(let urls) = result, let url = urls.first {
                Task { await attachAnswer(url) }
            }
        }
        .confirmationDialog(
            "删除这份资料？",
            isPresented: $showDelete,
            titleVisibility: .visible
        ) {
            Button("删除", role: .destructive) {
                Task { await delete() }
            }
            Button("取消", role: .cancel) {}
        } message: {
            Text("会同时删除分块与索引，无法恢复。")
        }
        .sheet(item: $selectedChunk) { chunk in
            ChunkDetailSheet(
                chunk: chunk,
                material: detail?.material
            )
        }
        .sheet(item: $editingSet) { item in
            PaperSetAnswersSheet(
                paperSet: item,
                pdfPageCount: max(detail?.material.pdfPageCount ?? 0, item.endPage),
                hasAnswerPdf: !(detail?.material.answerFilename ?? "").isEmpty
            ) { updated in
                if let index = sets.firstIndex(where: { $0.id == updated.id }) {
                    sets[index] = updated
                }
                editingSet = nil
            }
        }
    }

    @ViewBuilder
    private var coverageRows: some View {
        if let material = detail?.material {
            if let job = coverage?.job,
               !job.error.isEmpty || !job.message.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text(job.error.isEmpty ? job.message : job.error)
                        .font(.caption)
                        .foregroundStyle(job.error.isEmpty ? Theme.muted : Color.red)
                    if job.status == "pending" || job.status == "processing" {
                        ProgressView(value: min(max(job.progress, 0), 1))
                            .tint(Theme.accent)
                    }
                }
            }
            Text(coverageSummary(material))
                .font(.caption)
                .foregroundStyle(Theme.muted)
            if material.pdfIndexStatus == "partial" {
                Text("当前索引包含部分页面")
                    .font(.caption2)
                    .foregroundStyle(.orange)
            }

            if isPaperBook {
                Button("补传答案 PDF") { showAnswerPicker = true }
                    .disabled(busy)
                if material.answerStatus == "parsed" && material.detectionStatus == "ready" {
                    Button("重新匹配已识别答案") {
                        Task { await runReindex(rematchAnswers: true) }
                    }
                    .disabled(busy)
                }
                if !(material.answerFilename ?? "").isEmpty && material.answerStatus == "parsed" {
                    Button("重建答案册页码定位") {
                        Task { await runReindex(retryAnswers: true) }
                    }
                    .disabled(busy)
                }
                if !(material.answerFilename ?? "").isEmpty && material.answerStatus == "failed" {
                    Button("重试已上传的答案 PDF") {
                        Task { await runReindex(retryAnswers: true) }
                    }
                    .disabled(busy)
                }
            } else {
                Button("识别为套卷") {
                    Task { await runReindex(detectPaper: true) }
                }
                .disabled(busy)
            }

            PdfOptionsPicker(pdfMode: $pdfMode, ocrEngine: $ocrEngine)
                .disabled(busy)

            Button(isPaperBook && material.chunkCount == 0 ? "为题本建立检索索引" : "识别全文并重建索引") {
                Task { await runReindex(indexPaper: isPaperBook) }
            }
            .disabled(busy)

            if !incompletePages.isEmpty {
                Button("重试待处理页") {
                    Task { await runReindex(retryIncomplete: true, indexPaper: isPaperBook) }
                }
                .disabled(busy)
            }

            if material.chunkCount > 0 && material.pdfIndexStatus != "partial" {
                Button("提取到题库") {
                    Task { await extractQuestions() }
                }
                .disabled(busy)
            }

            if let total = coverage?.total, total > 0 {
                HStack(spacing: 8) {
                    Text("指定页码")
                        .font(.caption)
                        .foregroundStyle(Theme.muted)
                    TextField("1", text: $targetPage)
                        .keyboardType(.numberPad)
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 64)
                    Button("复识此页") {
                        guard let page = Int(targetPage.trimmingCharacters(in: .whitespaces)),
                              page >= 1, page <= total else { return }
                        Task { await runReindex(pages: [page], indexPaper: isPaperBook) }
                    }
                    .disabled(busy || Int(targetPage) == nil)
                }
            }

            ForEach(incompletePages) { page in
                HStack(alignment: .top, spacing: 8) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("PDF 第 \(page.page) 页")
                            .font(.caption)
                        Text(page.warning.isEmpty ? "识别不完整" : page.warning)
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                            .lineLimit(2)
                    }
                    Spacer()
                    Button("重试此页") {
                        Task { await runReindex(pages: [page.page], indexPaper: isPaperBook) }
                    }
                    .font(.caption)
                    .disabled(busy)
                }
            }
        }
    }

    private func coverageSummary(_ material: MaterialItem) -> String {
        let pages = coverage?.pages ?? []
        guard !pages.isEmpty else { return "逐页覆盖尚未核验" }
        let incomplete = incompletePages.count
        return "最近识别 \(pages.count - incomplete)/\(coverage?.total ?? 0) 页（含空白页），\(incomplete) 页待处理，当前索引覆盖 \(coverage?.indexed ?? 0) 个有内容的页"
    }

    private func loadSets() async {
        guard detail?.material.docKind == "paper_book" else { return }
        do {
            sets = try await APIClient.shared.paperSets(materialId: materialId)
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func paperAnswerLabel(_ material: MaterialItem) -> String {
        switch material.answerStatus {
        case "parsed":
            return "已解析 \(material.answerSectionCount ?? 0) 段"
        case "pending":
            return "解析中"
        case "failed":
            return "解析失败，可手动填写"
        default:
            return "未上传"
        }
    }

    private func paperSetStatusLabel(_ status: String) -> String {
        switch status {
        case "ready": return "已就绪"
        case "partial": return "部分完成"
        case "extracting": return "解析中"
        case "failed": return "失败"
        default: return "待解析"
        }
    }

    private func load() async {
        do {
            let next = try await APIClient.shared.materialDetail(id: materialId)
            detail = next
            if !initializedOptions {
                pdfMode = next.material.pdfMode ?? "auto"
                ocrEngine = next.material.ocrEngine ?? "deepseek"
                initializedOptions = true
            }
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
        await loadCoverage()
    }

    private func loadCoverage() async {
        guard isPdf else {
            coverage = nil
            return
        }
        coverage = try? await APIClient.shared.materialCoverage(id: materialId)
    }

    private func runReindex(
        pages: [Int]? = nil,
        retryIncomplete: Bool = false,
        indexPaper: Bool = false,
        detectPaper: Bool = false,
        retryAnswers: Bool = false,
        rematchAnswers: Bool = false
    ) async {
        busy = true
        error = nil
        actionMessage = "已提交，正在处理…"
        defer { busy = false }
        do {
            _ = try await APIClient.shared.reindexMaterial(
                id: materialId,
                pdfMode: pdfMode,
                ocrEngine: ocrEngine,
                pages: pages,
                retryIncomplete: retryIncomplete,
                indexPaper: indexPaper,
                detectPaper: detectPaper,
                retryAnswers: retryAnswers,
                rematchAnswers: rematchAnswers
            )
            actionMessage = "已提交；处理进度会显示在上方。"
            await load()
        } catch {
            actionMessage = nil
            self.error = error.localizedDescription
        }
    }

    private func extractQuestions() async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            let accepted = try await APIClient.shared.extractQuestions(materialId: materialId)
            actionMessage = accepted.message
            while !Task.isCancelled {
                let job = try await APIClient.shared.extractJob(id: accepted.job_id)
                if job.status == "done" {
                    let warning = job.result?.warning ?? ""
                    actionMessage = warning.isEmpty
                        ? "已提取 \(job.result?.questions ?? 0) 道题"
                        : warning
                    await load()
                    return
                }
                if job.status == "failed" {
                    self.error = job.error.isEmpty ? "提取失败" : job.error
                    actionMessage = nil
                    return
                }
                actionMessage = job.message.isEmpty ? "正在提取题目…" : job.message
                try? await Task.sleep(for: .seconds(2))
            }
        } catch {
            actionMessage = nil
            self.error = error.localizedDescription
        }
    }

    private func attachAnswer(_ url: URL) async {
        busy = true
        error = nil
        actionMessage = "正在上传答案 PDF…"
        defer { busy = false }
        let scoped = url.startAccessingSecurityScopedResource()
        do {
            let data = try Data(contentsOf: url)
            if scoped { url.stopAccessingSecurityScopedResource() }
            let mime = UTType(filenameExtension: url.pathExtension)?.preferredMIMEType
                ?? "application/pdf"
            _ = try await APIClient.shared.attachMaterialAnswers(
                materialId: materialId,
                data: data,
                filename: url.lastPathComponent,
                mimeType: mime
            )
            if scoped { url.stopAccessingSecurityScopedResource() }
            actionMessage = "答案 PDF 已上传，正在解析答案与套卷。"
            await load()
        } catch {
            if scoped { url.stopAccessingSecurityScopedResource() }
            actionMessage = nil
            self.error = error.localizedDescription
        }
    }

    private func delete() async {
        busy = true
        defer { busy = false }
        do {
            try await APIClient.shared.deleteMaterial(id: materialId)
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func statusLabel(_ status: String) -> String {
        switch status {
        case "ready": return "已就绪"
        case "failed": return "失败"
        case "processing": return "入库中"
        default: return "等待中"
        }
    }

    private func kindLabel(_ kind: String) -> String {
        switch kind {
        case "url": return "网页"
        case "image": return "图片"
        case "video": return "视频"
        case "audio": return "音频"
        case "sample": return "示例"
        default: return "文件"
        }
    }

    private func formatSize(_ bytes: Int) -> String {
        if bytes >= 1_048_576 {
            return String(format: "%.1f MB", Double(bytes) / 1_048_576)
        }
        if bytes >= 1024 {
            return String(format: "%.1f KB", Double(bytes) / 1024)
        }
        return "\(bytes) B"
    }
}

private struct MaterialChunkCard: View {
    let chunk: MaterialChunk

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text("#\(chunk.chunkIndex + 1)")
                    .font(.caption2.bold())
                    .foregroundStyle(Theme.muted)
                if let page = chunk.page {
                    Text(chunk.timeStart == nil ? "第 \(page) 页" : "幻灯片 \(page)")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }
                if let start = chunk.timeStart {
                    Text(chunkTimeLabel(start, chunk.timeEnd))
                        .font(.caption2)
                        .foregroundStyle(Theme.accent)
                }
                if !chunk.heading.isEmpty {
                    Text(chunk.heading)
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                        .lineLimit(1)
                }
                Text(chunkTypeLabel(chunk.chunkType))
                    .font(.caption2)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(Theme.line.opacity(0.4))
                    .clipShape(Capsule())
                Spacer()
                if !chunk.knowledgePointName.isEmpty {
                    Text(chunk.knowledgePointName)
                        .font(.caption2)
                        .foregroundStyle(Theme.accent)
                }
            }
            if !chunk.headingPath.isEmpty {
                Text(chunk.headingPath)
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
                    .lineLimit(1)
            }
            HStack(alignment: .top, spacing: 8) {
                if let url = APIClient.shared.frameURL(chunk.frameURL) {
                    AsyncImage(url: url) { image in
                        image
                            .resizable()
                            .scaledToFill()
                    } placeholder: {
                        RoundedRectangle(cornerRadius: 6)
                            .fill(Theme.line.opacity(0.35))
                    }
                    .frame(width: 104, height: 62)
                    .clipShape(RoundedRectangle(cornerRadius: 6))
                }
                MarkdownText(content: chunk.content)
                    .font(.caption)
            }
            if chunk.labels.count > 1 {
                Text(
                    "候选：" + chunk.labels.prefix(3).map {
                        "\($0.knowledgePointName) \(Int($0.confidence * 100))%"
                    }.joined(separator: " · ")
                )
                .font(.caption2)
                .foregroundStyle(Theme.muted)
                .lineLimit(2)
            }
            if !chunk.tags.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 5) {
                        ForEach(chunk.tags, id: \.self) { tag in
                            Text(tag)
                                .font(.caption2)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(Theme.line.opacity(0.35))
                                .clipShape(Capsule())
                        }
                    }
                }
            }
        }
        .padding(.vertical, 5)
    }

    private func chunkTypeLabel(_ type: String) -> String {
        switch type {
        case "method": return "方法"
        case "formula": return "公式"
        case "definition": return "定义"
        case "trap": return "易错"
        case "example": return "例题"
        case "question": return "题目"
        default: return "概述"
        }
    }
}

private struct KnowledgeTreeView: View {
    @State private var tree: [KnowledgeNode] = []
    @State private var loading = true
    @State private var error: String?

    private var subjects: [String] {
        Array(Set(tree.map(\.subject))).sorted()
    }

    var body: some View {
        Group {
            if loading {
                ProgressView("正在加载知识树…")
            } else if tree.isEmpty {
                ContentUnavailableView(
                    "知识树为空",
                    systemImage: "tree",
                    description: Text(error ?? "后端还没有初始化知识树。")
                )
            } else {
                List {
                    ForEach(subjects, id: \.self) { subject in
                        Section(subject) {
                            ForEach(
                                tree.filter { $0.subject == subject }
                                    .sorted {
                                        if $0.level == $1.level {
                                            return $0.name < $1.name
                                        }
                                        return $0.level < $1.level
                                    }
                            ) { node in
                                NavigationLink {
                                    KnowledgeCardView(kpId: node.id)
                                } label: {
                                    HStack(spacing: 6) {
                                        Text(node.name)
                                            .font(node.level <= 2 ? .subheadline.bold() : .subheadline)
                                            .padding(.leading, CGFloat(max(0, node.level - 1)) * 12)
                                        Spacer()
                                        if node.chunkCount > 0 {
                                            Text("\(node.chunkCount) 块")
                                                .font(.caption2)
                                                .foregroundStyle(Theme.muted)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                .listStyle(.insetGrouped)
                .scrollContentBackground(.hidden)
            }
        }
        .background(Theme.background.ignoresSafeArea())
        .navigationTitle("知识树")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
    }

    private func load() async {
        do {
            tree = try await APIClient.shared.knowledgeTree()
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
    }
}

private struct KnowledgeCardView: View {
    let kpId: String
    @State private var card: KnowledgeCardDetail?
    @State private var loading = true
    @State private var error: String?

    var body: some View {
        Group {
            if loading {
                ProgressView("正在读取知识卡片…")
            } else if let card {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        Text(card.title)
                            .font(.title3.bold())
                        if !card.summary.isEmpty {
                            MarkdownText(content: card.summary)
                        }
                        if !card.methods.isEmpty {
                            cardSection("方法", card.methods)
                        }
                        if !card.traps.isEmpty {
                            cardSection("易错点", card.traps)
                        }
                        if !card.sourceChunks.isEmpty {
                            VStack(alignment: .leading, spacing: 6) {
                                Text("资料来源")
                                    .font(.headline)
                                ForEach(card.sourceChunks) { hit in
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text("《\(hit.materialTitle)》"
                                            + (hit.page.map { "第 \($0) 页" } ?? ""))
                                            .font(.caption.bold())
                                        Text(hit.content)
                                            .font(.caption)
                                            .lineLimit(4)
                                    }
                                    .padding(9)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(Theme.paper)
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 9)
                                            .stroke(Theme.line)
                                    )
                                    .clipShape(RoundedRectangle(cornerRadius: 9))
                                }
                            }
                        }
                    }
                    .padding()
                }
            } else {
                ContentUnavailableView(
                    "知识点不可用",
                    systemImage: "book.closed",
                    description: Text(error ?? "没有找到这个知识点。")
                )
            }
        }
        .background(Theme.background.ignoresSafeArea())
        .navigationTitle("知识卡片")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
    }

    private func load() async {
        do {
            card = try await APIClient.shared.knowledgeCard(kpId: kpId)
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
    }

    private func cardSection(_ title: String, _ content: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.headline)
            MarkdownText(content: content)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }
}

private func chunkTimeLabel(_ start: Double, _ end: Double?) -> String {
    func format(_ value: Double) -> String {
        let total = max(0, Int(value))
        return String(format: "%02d:%02d", total / 60, total % 60)
    }
    if let end {
        return "\(format(start))–\(format(end))"
    }
    return format(start)
}

private struct PaperSetAnswersSheet: View {
    @Environment(\.dismiss) private var dismiss
    let paperSet: PaperSetModel
    let pdfPageCount: Int
    let hasAnswerPdf: Bool
    let onSaved: (PaperSetModel) -> Void

    private struct PDFPreviewTarget: Identifiable {
        let questionNo: Int?
        var id: Int { questionNo ?? 0 }
    }

    @State private var pdfPreview: PDFPreviewTarget?
    @State private var values: [String: String]
    @State private var busy = false
    @State private var error: String?

    init(
        paperSet: PaperSetModel,
        pdfPageCount: Int,
        hasAnswerPdf: Bool,
        onSaved: @escaping (PaperSetModel) -> Void
    ) {
        self.paperSet = paperSet
        self.pdfPageCount = pdfPageCount
        self.hasAnswerPdf = hasAnswerPdf
        self.onSaved = onSaved
        _values = State(initialValue: paperSet.answers ?? [:])
    }

    private var issuesByNumber: [Int: PaperSetReviewItem] {
        Dictionary((paperSet.answerReviewItems ?? []).map { ($0.questionNo, $0) },
                   uniquingKeysWith: { first, _ in first })
    }

    private var total: Int {
        let knownTotal = max(
            paperSet.questionCount,
            paperSet.expectedCount,
            issuesByNumber.keys.max() ?? 0,
            values.keys.compactMap(Int.init).max() ?? 0
        )
        return knownTotal > 0 ? knownTotal : 20
    }

    var body: some View {
        let issues = issuesByNumber
        return NavigationStack {
            Form {
                Section {
                    Text("填 A/B/C/D，多选可填多个字母。保存后更新这套卷和已有题目。")
                        .font(.caption)
                        .foregroundStyle(Theme.muted)
                }
                if pdfPageCount > 0 || hasAnswerPdf {
                    Section("核对答案") {
                        Button(hasAnswerPdf ? "查看答案册" : "查看题本") {
                            pdfPreview = PDFPreviewTarget(questionNo: paperSet.answerReviewItems?.first?.questionNo)
                        }
                        ForEach(paperSet.answerReviewItems ?? []) { item in
                            Button {
                                pdfPreview = PDFPreviewTarget(questionNo: item.questionNo)
                            } label: {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text((hasAnswerPdf ? nil : item.suggestedPage).map { "第 \(item.questionNo) 题 · 题本第 \($0) 页" }
                                         ?? "核对第 \(item.questionNo) 题")
                                    Text(item.reason)
                                        .font(.caption)
                                        .foregroundStyle(Theme.muted)
                                }
                            }
                        }
                    }
                }
                Section(paperSet.title) {
                    ForEach(1...total, id: \.self) { number in
                        let issue = issues[number]
                        HStack {
                            Text("第 \(number) 题")
                                .font(.caption.weight(issue == nil ? .regular : .semibold))
                                .foregroundStyle(issue == nil ? Theme.muted : Color.red)
                                .frame(width: 64, alignment: .trailing)
                            TextField(
                                "A",
                                text: binding(number)
                            )
                            .multilineTextAlignment(.center)
                            .textInputAutocapitalization(.characters)
                            .autocorrectionDisabled()
                            .frame(minHeight: 36)
                            .background(
                                issue == nil ? Color.clear : Color.red.opacity(0.10),
                                in: RoundedRectangle(cornerRadius: 8)
                            )
                            .overlay {
                                if issue != nil {
                                    RoundedRectangle(cornerRadius: 8)
                                        .strokeBorder(Color.red.opacity(0.55))
                                        .allowsHitTesting(false)
                                }
                            }
                            .accessibilityLabel("第 \(number) 题答案")
                            .accessibilityHint(issue.map { "待核对。\($0.reason)" } ?? "")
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
            .sheet(item: $pdfPreview) { target in
                PaperSetSourcePreview(
                    paperSet: paperSet,
                    originalQuestionNo: target.questionNo,
                    answerPDFPageCount: pdfPageCount,
                    hasAnswerPdf: hasAnswerPdf
                )
            }
            .navigationTitle("填写答案")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button {
                        Task { await save() }
                    } label: {
                        if busy { ProgressView() } else { Text("保存") }
                    }
                    .disabled(busy)
                }
            }
        }
    }

    private func binding(_ number: Int) -> Binding<String> {
        Binding(
            get: { values[String(number)] ?? "" },
            set: { newValue in
                let cleaned = String(
                    newValue.uppercased().filter { "ABCD".contains($0) }.prefix(4)
                )
                values[String(number)] = cleaned
            }
        )
    }

    private func save() async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            let updated = try await APIClient.shared.updatePaperSetAnswers(
                id: paperSet.id,
                answers: values.filter { !$0.value.isEmpty }
            )
            onSaved(updated)
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

private struct ChunkDetailSheet: View {
    let chunk: MaterialChunk
    let material: MaterialItem?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    HStack(spacing: 8) {
                        Text("#\(chunk.chunkIndex + 1)")
                            .font(.caption.bold())
                            .foregroundStyle(Theme.muted)
                        if let page = chunk.page {
                            Text(material?.kind == "video" ? "幻灯片 \(page)" : "第 \(page) 页")
                                .font(.caption)
                                .foregroundStyle(Theme.muted)
                        }
                        if let start = chunk.timeStart {
                            Text(chunkTimeLabel(start, chunk.timeEnd))
                                .font(.caption)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2)
                                .background(Theme.accentSoft)
                                .foregroundStyle(Theme.accent)
                                .clipShape(Capsule())
                        }
                        Spacer()
                    }
                    Text(chunk.heading.isEmpty ? (material?.title ?? "分块详情") : chunk.heading)
                        .font(.title3.bold())
                    if !chunk.headingPath.isEmpty {
                        Text(chunk.headingPath)
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                    }
                    if let url = APIClient.shared.frameURL(chunk.frameURL) {
                        AsyncImage(url: url) { image in
                            image.resizable().scaledToFit()
                        } placeholder: {
                            RoundedRectangle(cornerRadius: 10)
                                .fill(Theme.line.opacity(0.3))
                                .frame(height: 160)
                        }
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                    }
                    if let path = chunk.pageImageURL,
                       let url = APIClient.shared.frameURL(path) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("第 \(chunk.page ?? 0) 页原图")
                                .font(.caption.bold())
                            AsyncImage(url: url) { image in
                                image.resizable().scaledToFit()
                            } placeholder: {
                                RoundedRectangle(cornerRadius: 10)
                                    .fill(Theme.line.opacity(0.3))
                                    .frame(height: 220)
                            }
                            .clipShape(RoundedRectangle(cornerRadius: 10))
                        }
                    }
                    if let figures = chunk.figureURLs, !figures.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("资料内图形（\(figures.count)）")
                                .font(.caption.bold())
                            ForEach(figures, id: \.self) { path in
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
                    }
                    MarkdownText(content: chunk.content)
                        .font(.subheadline)
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Theme.paper)
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                    if !chunk.labels.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("候选知识点").font(.caption.bold())
                            ForEach(chunk.labels) { label in
                                VStack(alignment: .leading, spacing: 3) {
                                    HStack {
                                        Text(label.knowledgePointName)
                                            .font(.caption.weight(.medium))
                                        Spacer()
                                        Text("\(Int(label.confidence * 100))%")
                                            .font(.caption2)
                                            .foregroundStyle(Theme.muted)
                                    }
                                    Text("\(label.subject)\(label.module.isEmpty ? "" : " · \(label.module)")")
                                        .font(.caption2)
                                        .foregroundStyle(Theme.muted)
                                    if !label.tags.isEmpty {
                                        Text(label.tags.joined(separator: " · "))
                                            .font(.caption2)
                                            .foregroundStyle(Theme.accent)
                                    }
                                }
                                .padding(9)
                                .background(Theme.paper)
                                .clipShape(RoundedRectangle(cornerRadius: 8))
                            }
                        }
                    }
                    VStack(alignment: .leading, spacing: 3) {
                        LabeledContent("资料", value: material?.title ?? "—")
                        LabeledContent("知识点", value: chunk.knowledgePointName.isEmpty ? "未归类" : chunk.knowledgePointName)
                        if !chunk.tags.isEmpty {
                            LabeledContent("标签", value: chunk.tags.joined(separator: "、"))
                        }
                    }
                    .font(.caption)
                }
                .padding()
            }
            .background(Theme.background.ignoresSafeArea())
            .navigationTitle("分块详情")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("关闭") { dismiss() }
                }
            }
        }
    }
}

private enum MaterialPurpose: String, CaseIterable, Identifiable {
    case library = "存资料供检索"
    case questions = "抽题目"

    var id: String { rawValue }
    var extractQuestions: Bool { self == .questions }
    var hint: String {
        switch self {
        case .library: return "只分块、建索引并打标签，不写入题库。"
        case .questions: return "入库后自动识别题目并写入题库。"
        }
    }
}

private struct PdfOptionsPicker: View {
    @Binding var pdfMode: String
    @Binding var ocrEngine: String

    var body: some View {
        Picker("PDF 识别", selection: $pdfMode) {
            Text("自动识别").tag("auto")
            Text("全文 OCR").tag("ocr")
            Text("指定多模态模型").tag("vision")
        }
        if pdfMode == "ocr" {
            Picker("OCR 服务", selection: $ocrEngine) {
                Text("DeepSeek OCR").tag("deepseek")
                Text("本机 OCR").tag("local")
            }
        }
    }
}

private struct MaterialUploadSheet: View {
    private enum UploadState {
        case waiting, uploading, done, failed
    }

    private struct UploadItem: Identifiable {
        let id = UUID()
        let url: URL
        var state: UploadState = .waiting
        var error = ""
    }

    @Environment(\.dismiss) private var dismiss
    let onUploaded: () -> Void

    @State private var purpose: MaterialPurpose = .library
    @State private var pdfMode = "auto"
    @State private var ocrEngine = "deepseek"
    @State private var queue: [UploadItem] = []
    @State private var uploading = false
    @State private var showPicker = false
    @State private var errorMessage: String?

    var body: some View {
        NavigationStack {
            Form {
                Section("资料用途") {
                    Picker("用途", selection: $purpose) {
                        ForEach(MaterialPurpose.allCases) { item in
                            Text(item.rawValue).tag(item)
                        }
                    }
                    .pickerStyle(.segmented)
                    Text(purpose.hint)
                        .font(.caption)
                        .foregroundStyle(Theme.muted)
                }

                Section("PDF 识别") {
                    PdfOptionsPicker(pdfMode: $pdfMode, ocrEngine: $ocrEngine)
                    Text("仅对 PDF 生效；“指定多模态模型”使用设置中的多模态模型。")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }

                Section("文件（可多选）") {
                    Button {
                        showPicker = true
                    } label: {
                        Label("选择文件", systemImage: "doc.badge.plus")
                    }
                    .disabled(uploading)
                    if queue.isEmpty {
                        Text("支持 PDF / Word / Markdown / 图片 / 音频，最多可一次选择多个文件排队上传。")
                            .font(.caption)
                            .foregroundStyle(Theme.muted)
                    } else {
                        ForEach(queue) { item in
                            HStack(alignment: .top, spacing: 8) {
                                stateIcon(item.state)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(item.url.lastPathComponent)
                                        .font(.caption)
                                        .lineLimit(2)
                                    if item.state == .failed, !item.error.isEmpty {
                                        Text(item.error)
                                            .font(.caption2)
                                            .foregroundStyle(.red)
                                    }
                                }
                                Spacer()
                                if item.state == .failed {
                                    Button("重试") {
                                        retry(item.id)
                                    }
                                    .font(.caption)
                                    .disabled(uploading)
                                } else if item.state == .waiting {
                                    Button("移除", role: .destructive) {
                                        queue.removeAll { $0.id == item.id }
                                    }
                                    .font(.caption)
                                    .disabled(uploading)
                                }
                            }
                        }
                    }
                }

                if let errorMessage {
                    Section {
                        Text(errorMessage)
                            .font(.caption)
                            .foregroundStyle(.red)
                    }
                }
            }
            .themeScreenBackground()
            .navigationTitle("上传资料")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("完成") { dismiss() }
                }
            }
            .fileImporter(
                isPresented: $showPicker,
                allowedContentTypes: [.pdf, .plainText, .image, .audio, .movie, .data],
                allowsMultipleSelection: true
            ) { result in
                switch result {
                case .success(let urls):
                    queue.append(contentsOf: urls.map { UploadItem(url: $0) })
                    Task { await processQueue() }
                case .failure(let failure):
                    errorMessage = failure.localizedDescription
                }
            }
        }
    }

    @ViewBuilder
    private func stateIcon(_ state: UploadState) -> some View {
        switch state {
        case .waiting:
            Image(systemName: "clock").font(.caption).foregroundStyle(Theme.muted)
        case .uploading:
            ProgressView().controlSize(.small)
        case .done:
            Image(systemName: "checkmark.circle.fill").font(.caption).foregroundStyle(Theme.accent)
        case .failed:
            Image(systemName: "exclamationmark.circle.fill").font(.caption).foregroundStyle(.red)
        }
    }

    private func retry(_ id: UUID) {
        guard let index = queue.firstIndex(where: { $0.id == id }) else { return }
        queue[index].state = .waiting
        queue[index].error = ""
        Task { await processQueue() }
    }

    private func processQueue() async {
        guard !uploading else { return }
        uploading = true
        errorMessage = nil
        defer { uploading = false }
        let pending = queue.filter { $0.state == .waiting }.map(\.id)
        for id in pending {
            guard let index = queue.firstIndex(where: { $0.id == id }) else { continue }
            queue[index].state = .uploading
            let url = queue[index].url
            let scoped = url.startAccessingSecurityScopedResource()
            defer {
                if scoped { url.stopAccessingSecurityScopedResource() }
            }
            do {
                let data = try Data(contentsOf: url)
                let mime = UTType(filenameExtension: url.pathExtension)?.preferredMIMEType
                    ?? "application/octet-stream"
                _ = try await APIClient.shared.uploadMaterial(
                    data: data,
                    filename: url.lastPathComponent,
                    mimeType: mime,
                    extractQuestions: purpose.extractQuestions,
                    pdfMode: pdfMode,
                    ocrEngine: ocrEngine
                )
                if let updated = queue.firstIndex(where: { $0.id == id }) {
                    queue[updated].state = .done
                }
                onUploaded()
            } catch {
                if let updated = queue.firstIndex(where: { $0.id == id }) {
                    queue[updated].state = .failed
                    queue[updated].error = error.localizedDescription
                }
            }
        }
    }
}

private struct ImportURLSheet: View {
    @Environment(\.dismiss) private var dismiss
    let onImported: () -> Void

    @State private var url = ""
    @State private var purpose: MaterialPurpose = .library
    @State private var pdfMode = "auto"
    @State private var ocrEngine = "deepseek"
    @State private var busy = false
    @State private var errorMessage: String?

    var body: some View {
        NavigationStack {
            Form {
                Section("网页链接") {
                    TextField("https://…", text: $url)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    Text("只支持公网 http/https 地址。")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }
                Section("资料用途") {
                    Picker("用途", selection: $purpose) {
                        ForEach(MaterialPurpose.allCases) { item in
                            Text(item.rawValue).tag(item)
                        }
                    }
                }
                Section("PDF 识别") {
                    PdfOptionsPicker(pdfMode: $pdfMode, ocrEngine: $ocrEngine)
                }
                if let errorMessage {
                    Section {
                        Text(errorMessage)
                            .font(.caption)
                            .foregroundStyle(.red)
                    }
                }
            }
            .themeScreenBackground()
            .navigationTitle("导入网页")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button {
                        Task { await submit() }
                    } label: {
                        if busy { ProgressView() } else { Text("导入") }
                    }
                    .disabled(busy || url.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
    }

    private func submit() async {
        let target = url.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !target.isEmpty else { return }
        busy = true
        errorMessage = nil
        defer { busy = false }
        do {
            _ = try await APIClient.shared.importURL(
                target,
                extractQuestions: purpose.extractQuestions,
                pdfMode: pdfMode,
                ocrEngine: ocrEngine
            )
            onImported()
            dismiss()
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}
