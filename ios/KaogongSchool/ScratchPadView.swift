import PencilKit
import SwiftUI

/// 一张草稿：题目 id + 画布。
struct ScratchDraft: Codable, Identifiable, Equatable {
    var id: String
    var examId: String
    var questionId: String
    var questionIndex: Int
    var drawing: Data
    var updatedAt: Date

    var isEmpty: Bool { drawing.isEmpty }
}

/// 草稿按题目存在本地，交卷后仍可查看。
@MainActor
final class ScratchStore: ObservableObject {
    static let shared = ScratchStore()

    @Published private(set) var drafts: [String: ScratchDraft] = [:]
    private var loadedExamIds: Set<String> = []

    private init() {}

    private func fileURL(examId: String) -> URL {
        let base = FileManager.default.urls(
            for: .applicationSupportDirectory,
            in: .userDomainMask
        )[0]
        let folder = base.appendingPathComponent("Scratch", isDirectory: true)
        try? FileManager.default.createDirectory(
            at: folder,
            withIntermediateDirectories: true
        )
        return folder.appendingPathComponent("\(examId).json")
    }

    func load(examId: String) {
        guard !loadedExamIds.contains(examId) else { return }
        loadedExamIds.insert(examId)
        guard let data = try? Data(contentsOf: fileURL(examId: examId)) else {
            return
        }
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        guard let rows = try? decoder.decode([ScratchDraft].self, from: data) else {
            return
        }
        for row in rows {
            drafts[row.questionId] = row
        }
    }

    func hasContent(questionId: String) -> Bool {
        !(drafts[questionId]?.drawing.isEmpty ?? true)
    }

    func drawing(examId: String, questionId: String) -> PKDrawing {
        guard let row = drafts[questionId] else { return PKDrawing() }
        return (try? PKDrawing(data: row.drawing)) ?? PKDrawing()
    }

    func update(
        examId: String,
        questionId: String,
        index: Int,
        drawing: PKDrawing
    ) {
        var draft = drafts[questionId] ?? ScratchDraft(
            id: questionId,
            examId: examId,
            questionId: questionId,
            questionIndex: index,
            drawing: Data(),
            updatedAt: Date()
        )
        draft.drawing = drawing.dataRepresentation()
        draft.updatedAt = Date()
        drafts[questionId] = draft
        save(examId: examId)
    }

    func clear(examId: String, questionId: String, index: Int) {
        update(
            examId: examId,
            questionId: questionId,
            index: index,
            drawing: PKDrawing()
        )
    }

    private func save(examId: String) {
        let rows = drafts.values
            .filter { $0.examId == examId }
            .sorted { $0.questionIndex < $1.questionIndex }
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        guard let data = try? encoder.encode(rows) else { return }
        try? data.write(to: fileURL(examId: examId), options: .atomic)
    }
}

struct ScratchToolState {
    private struct Selection: Equatable {
        var color: UIColor = .label
        var width: Double = 2.5
        var eraser = false
    }

    var color: UIColor = .label
    var width: Double = 2.5
    var eraser = false
    private var current = Selection()
    private var previous = Selection(eraser: true)

    var tool: PKTool {
        eraser ? PKEraserTool(.vector) : PKInkingTool(.pen, color: color, width: CGFloat(width))
    }

    mutating func apply() {
        let next = Selection(color: color, width: width, eraser: eraser)
        guard next != current else { return }
        previous = current
        current = next
    }

    mutating func doubleTap(_ action: UIPencilPreferredAction) {
        switch action {
        case .switchPrevious:
            color = previous.color
            width = previous.width
            eraser = previous.eraser
        case .switchEraser:
            eraser.toggle()
        default:
            return
        }
        apply()
    }
}

/// 备忘录风格的手写画布。
///
/// 只在题目切换或显式清空时重设画布；绘制过程中不因父视图重排而重置，
/// 避免拖动分屏时画面闪烁。
struct ScratchCanvas: UIViewRepresentable {
    let questionId: String
    let revision: Int
    let initialDrawing: PKDrawing
    var tool: PKTool
    var onChanged: (String, PKDrawing) -> Void
    var onPencilTap: (UIPencilPreferredAction) -> Void
    var acceptsPencilTap = true
    var onBeginDrawing: () -> Void = {}
    var pencilOverlay = false
    var drawingOrigin: CGPoint = .zero
    var onFingerTap: ((CGPoint) -> Void)?

    func makeUIView(context: Context) -> PKCanvasView {
        let view = PKCanvasView()
        view.drawingPolicy = pencilOverlay ? .pencilOnly : .anyInput
        view.backgroundColor = .clear
        view.isOpaque = false
        if pencilOverlay {
            view.isScrollEnabled = false
            view.contentInsetAdjustmentBehavior = .never
            let tap = UITapGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.fingerTapped(_:)))
            tap.allowedTouchTypes = [NSNumber(value: UITouch.TouchType.direct.rawValue)]
            tap.cancelsTouchesInView = false
            view.addGestureRecognizer(tap)
        } else {
            view.alwaysBounceVertical = true
            view.alwaysBounceHorizontal = true
            view.contentSize = CGSize(width: 4000, height: 4000)
        }
        view.tool = tool
        view.delegate = context.coordinator
        let pencilInteraction = context.coordinator.pencilInteraction
        pencilInteraction.delegate = context.coordinator
        pencilInteraction.isEnabled = acceptsPencilTap
        view.addInteraction(pencilInteraction)

        context.coordinator.onBeginDrawing = onBeginDrawing
        context.coordinator.onFingerTap = onFingerTap
        context.coordinator.origin = drawingOrigin
        context.coordinator.questionId = questionId
        context.coordinator.revision = revision
        context.coordinator.suppress = true
        view.drawing = initialDrawing.transformed(using: CGAffineTransform(translationX: drawingOrigin.x, y: drawingOrigin.y))
        context.coordinator.suppress = false
        return view
    }

    func updateUIView(_ view: PKCanvasView, context: Context) {
        view.tool = tool

        let coordinator = context.coordinator
        coordinator.onPencilTap = onPencilTap
        coordinator.onBeginDrawing = onBeginDrawing
        coordinator.onFingerTap = onFingerTap
        coordinator.pencilInteraction.isEnabled = acceptsPencilTap
        guard coordinator.questionId != questionId
            || coordinator.revision != revision || coordinator.origin != drawingOrigin
        else { return }

        let reset = coordinator.questionId != questionId || coordinator.revision != revision
        let previousOrigin = reset ? CGPoint.zero : coordinator.origin
        let drawing = reset ? initialDrawing : view.drawing
        coordinator.origin = drawingOrigin
        coordinator.questionId = questionId
        coordinator.revision = revision
        coordinator.suppress = true
        view.drawing = drawing.transformed(using: CGAffineTransform(
            translationX: drawingOrigin.x - previousOrigin.x, y: drawingOrigin.y - previousOrigin.y
        ))
        coordinator.suppress = false
    }

    func makeCoordinator() -> Coordinator {
        Coordinator(onChanged: onChanged, onPencilTap: onPencilTap)
    }

    final class Coordinator: NSObject, PKCanvasViewDelegate, UIPencilInteractionDelegate {
        var questionId = ""
        var revision = 0
        var suppress = false
        var origin: CGPoint = .zero
        var onFingerTap: ((CGPoint) -> Void)?
        private let onChanged: (String, PKDrawing) -> Void

        var onPencilTap: (UIPencilPreferredAction) -> Void
        var onBeginDrawing: () -> Void = {}
        let pencilInteraction = UIPencilInteraction()

        init(
            onChanged: @escaping (String, PKDrawing) -> Void,
            onPencilTap: @escaping (UIPencilPreferredAction) -> Void
        ) {
            self.onChanged = onChanged
            self.onPencilTap = onPencilTap
        }

        func pencilInteractionDidTap(_ interaction: UIPencilInteraction) {
            guard interaction.isEnabled else { return }
            onPencilTap(UIPencilInteraction.preferredTapAction)
        }

        @available(iOS 17.5, *)
        func pencilInteraction(_ interaction: UIPencilInteraction, didReceiveTap tap: UIPencilInteraction.Tap) {
            guard interaction.isEnabled else { return }
            onPencilTap(UIPencilInteraction.preferredTapAction)
        }

        func canvasViewDrawingDidChange(_ canvasView: PKCanvasView) {
            guard !suppress else { return }
            // 用画布自己记录的题号，避免切换瞬间把上一题的内容写进新题
            onChanged(questionId, canvasView.drawing.transformed(using: CGAffineTransform(translationX: -origin.x, y: -origin.y)))
        }

        @objc func fingerTapped(_ gesture: UITapGestureRecognizer) {
            onFingerTap?(gesture.location(in: gesture.view))
        }

        func canvasViewDidBeginUsingTool(_ canvasView: PKCanvasView) {
            onBeginDrawing()
        }
    }
}

/// 共享的笔色/粗细面板。
struct ScratchToolbar: View {
    @Binding var color: UIColor
    @Binding var width: Double
    @Binding var eraser: Bool
    var onToolChange: () -> Void
    var onClear: () -> Void
    var canClear: Bool

    var body: some View {
        HStack(spacing: 8) {
            ForEach(
                [
                    (UIColor.label, "黑"),
                    (UIColor.systemRed, "红"),
                    (UIColor.systemBlue, "蓝"),
                    (UIColor.systemGreen, "绿"),
                ],
                id: \.1
            ) { value, label in
                Button {
                    color = value
                    eraser = false
                    onToolChange()
                } label: {
                    Circle()
                        .fill(Color(uiColor: value))
                        .frame(width: 22, height: 22)
                        .overlay(
                            Circle().stroke(
                                color == value && !eraser
                                    ? Theme.accent
                                    : Color.clear,
                                lineWidth: 2
                            )
                        )
                        .accessibilityLabel(label)
                }
                .buttonStyle(.plain)
            }

            Divider().frame(height: 20)

            Button {
                eraser.toggle()
                onToolChange()
            } label: {
                VStack(spacing: 2) {
                    Image(systemName: eraser ? "eraser" : "pencil.tip")
                        .font(.system(size: 14, weight: .semibold))
                    Text(eraser ? "橡皮擦" : "笔尖")
                        .font(.system(size: 10, weight: .medium))
                        .fixedSize()
                }
                .foregroundStyle(Theme.accent)
                .frame(minWidth: 44, minHeight: 36)
                .background(Theme.accentSoft, in: RoundedRectangle(cornerRadius: 8))
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel(eraser ? "当前工具：橡皮擦" : "当前工具：笔尖")
            .accessibilityHint(eraser ? "切换到笔尖" : "切换到橡皮擦")

            Slider(value: $width, in: 1...10, step: 0.5) { _ in
                eraser = false
                onToolChange()
            }
            .frame(maxWidth: 120)

            Spacer(minLength: 0)

            Button {
                onClear()
            } label: {
                Image(systemName: "trash")
                    .foregroundStyle(canClear ? Theme.ink : Theme.muted)
            }
            .disabled(!canClear)
            .accessibilityLabel("清空草稿")
        }
    }
}

/// 草稿分屏的排布方向。
enum ScratchAxis {
    case vertical    // 竖屏：上下分，拖动上边缘调高度
    case horizontal  // 横屏：左右分，拖动左边缘调宽度
}

/// 做题页里的草稿分屏。
struct ScratchSplitPanel: View {
    let examId: String
    let questions: [(id: String, index: Int)]
    let currentIndex: Int
    @Binding var height: CGFloat
    @Binding var panelWidth: CGFloat
    var axis: ScratchAxis
    var onSelectQuestion: (Int) -> Void
    var acceptsPencilTap: Bool
    var onUseScratch: () -> Void
    var onClose: () -> Void

    @StateObject private var store = ScratchStore.shared
    @State private var drawing = PKDrawing()
    @State private var revision = 0
    @State private var displayedQuestionId = ""
    @State private var toolState = ScratchToolState()
    @State private var saveTask: Task<Void, Never>?
    @State private var dragStartSize: CGFloat = 0

    private var current: (id: String, index: Int)? {
        guard questions.indices.contains(currentIndex) else { return nil }
        return questions[currentIndex]
    }

    private var indexForDisplayed: Int {
        questions.first(where: { $0.id == displayedQuestionId })?.index
            ?? current?.index
            ?? 0
    }

    var body: some View {
        Group {
            switch axis {
            case .vertical:
                VStack(spacing: 0) {
                    horizontalGrabber
                    header
                    content
                }
                .frame(height: height)
                .overlay(alignment: .top) {
                    Rectangle().fill(Theme.line).frame(height: 1)
                }
            case .horizontal:
                HStack(spacing: 0) {
                    verticalGrabber
                    VStack(spacing: 0) {
                        header
                        content
                    }
                }
                .frame(width: panelWidth)
                .overlay(alignment: .leading) {
                    Rectangle().fill(Theme.line).frame(width: 1)
                }
            }
        }
        .background(Theme.background)
        .onAppear { loadCurrent() }
        .onChange(of: currentIndex) { loadCurrent() }
        .onDisappear { flush() }
    }

    private var content: some View {
        VStack(spacing: 0) {
            picker
            Divider()
            ZStack {
                Color(uiColor: .secondarySystemBackground)
                ScratchCanvas(
                    questionId: displayedQuestionId,
                    revision: revision,
                    initialDrawing: drawing,
                    tool: toolState.tool,
                    onChanged: handleDrawing,
                    onPencilTap: { toolState.doubleTap($0) },
                    acceptsPencilTap: acceptsPencilTap,
                    onBeginDrawing: onUseScratch
                )
                .clipShape(RoundedRectangle(cornerRadius: 10))
                .padding(6)
            }
            Divider()
            ScratchToolbar(
                color: $toolState.color,
                width: $toolState.width,
                eraser: $toolState.eraser,
                onToolChange: {
                    onUseScratch()
                    toolState.apply()
                },
                onClear: clear,
                canClear: !drawing.strokes.isEmpty
            )
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(Theme.paper)
        }
    }

    private var header: some View {
        HStack(spacing: 6) {
            Text("草稿")
                .font(.caption.bold())
                .foregroundStyle(Theme.ink)
            Text("第 \(indexForDisplayed) 题")
                .font(.caption2)
                .padding(.horizontal, 6)
                .padding(.vertical, 2)
                .background(Theme.accentSoft)
                .foregroundStyle(Theme.accent)
                .clipShape(Capsule())
            if !drawing.strokes.isEmpty {
                Image(systemName: "pencil.tip")
                    .font(.system(size: 9))
                    .foregroundStyle(Theme.accent)
            }
            Spacer()
            Button(action: onClose) {
                Image(systemName: "xmark.circle.fill")
                    .foregroundStyle(Theme.muted)
            }
            .accessibilityLabel("收起草稿")
        }
        .padding(.horizontal, 14)
        .padding(.top, 2)
        .padding(.bottom, 2)
    }

    /// 竖屏时在顶部的横向拖动手柄。
    private var horizontalGrabber: some View {
        VStack(spacing: 0) {
            Capsule()
                .fill(Theme.line)
                .frame(width: 40, height: 5)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 6)
        .padding(.bottom, 4)
        .contentShape(Rectangle())
        .gesture(
            DragGesture(minimumDistance: 1)
                .onChanged { value in
                    if dragStartSize == 0 { dragStartSize = height }
                    let next = dragStartSize - value.translation.height
                    height = min(max(next, 200), 760)
                }
                .onEnded { _ in dragStartSize = 0 }
        )
        .accessibilityLabel("拖动调整草稿高度")
    }

    /// 横屏时在左侧的纵向拖动手柄。
    private var verticalGrabber: some View {
        VStack(spacing: 0) {
            Capsule()
                .fill(Theme.line)
                .frame(width: 5, height: 44)
                .padding(.top, 14)
            Spacer(minLength: 0)
        }
        .frame(width: 24)
        .frame(maxHeight: .infinity)
        .background(Theme.paper)
        .contentShape(Rectangle())
        .gesture(
            DragGesture(minimumDistance: 1)
                .onChanged { value in
                    if dragStartSize == 0 { dragStartSize = panelWidth }
                    let next = dragStartSize - value.translation.width
                    panelWidth = min(max(next, 260), 760)
                }
                .onEnded { _ in dragStartSize = 0 }
        )
        .accessibilityLabel("拖动调整草稿宽度")
    }

    private var picker: some View {
        ScrollViewReader { proxy in
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 2) {
                    ForEach(Array(questions.enumerated()), id: \.element.id) { position, item in
                        let selected = position == currentIndex
                        let filled = store.hasContent(questionId: item.id)
                        Button {
                            onSelectQuestion(position)
                        } label: {
                            Text("\(item.index)")
                                .font(.caption2.bold())
                                .frame(width: 28, height: 28)
                                .background(selected ? Theme.accent : Theme.paper, in: Circle())
                                .foregroundStyle(selected ? Theme.onAccent : Theme.muted)
                                .overlay {
                                    Circle().stroke(filled && !selected ? Theme.accent.opacity(0.6) : Theme.line)
                                }
                                .frame(width: 44, height: 44)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("草稿第 \(item.index) 题")
                        .accessibilityAddTraits(selected ? .isSelected : [])
                        .id(position)
                    }
                }
                .padding(.horizontal, 10)
            }
            .onChange(of: currentIndex, initial: true) { _, position in
                proxy.scrollTo(position, anchor: .center)
            }
        }
    }

    private func handleDrawing(questionId: String, value: PKDrawing) {
        // 画布回调带的题号必须和当前显示一致才接受
        guard questionId == displayedQuestionId else { return }
        drawing = value
        let index = questions.first(where: { $0.id == questionId })?.index ?? 0
        saveTask?.cancel()
        saveTask = Task {
            try? await Task.sleep(for: .milliseconds(300))
            guard !Task.isCancelled else { return }
            store.update(
                examId: examId,
                questionId: questionId,
                index: index,
                drawing: value
            )
        }
    }

    private func flush() {
        saveTask?.cancel()
        let questionId = displayedQuestionId
        guard !questionId.isEmpty,
              let index = questions.first(where: { $0.id == questionId })?.index
        else { return }
        store.update(
            examId: examId,
            questionId: questionId,
            index: index,
            drawing: drawing
        )
    }

    private func loadCurrent() {
        guard let item = current else { return }
        if !displayedQuestionId.isEmpty, displayedQuestionId != item.id {
            flush()
        }
        displayedQuestionId = item.id
        drawing = store.drawing(examId: examId, questionId: item.id)
        revision += 1
    }

    private func clear() {
        drawing = PKDrawing()
        revision += 1
        guard let item = current else { return }
        store.clear(examId: examId, questionId: item.id, index: item.index)
    }
}

/// 全屏草稿，交卷后查看用。
struct ScratchPadView: View {
    let examId: String
    let questions: [(id: String, index: Int, title: String)]
    @Binding var currentIndex: Int

    @Environment(\.dismiss) private var dismiss
    @StateObject private var store = ScratchStore.shared
    @State private var drawing = PKDrawing()
    @State private var revision = 0
    @State private var displayedQuestionId = ""
    @State private var toolState = ScratchToolState()
    @State private var saveTask: Task<Void, Never>?

    private var current: (id: String, index: Int, title: String)? {
        guard questions.indices.contains(currentIndex) else { return nil }
        return questions[currentIndex]
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                picker
                Divider()
                ZStack {
                    Color(uiColor: .secondarySystemBackground)
                    ScratchCanvas(
                        questionId: displayedQuestionId,
                        revision: revision,
                        initialDrawing: drawing,
                        tool: toolState.tool,
                        onChanged: handleDrawing,
                        onPencilTap: { toolState.doubleTap($0) }
                    )
                    .clipShape(RoundedRectangle(cornerRadius: 12))
                    .padding(10)
                }
                Divider()
                ScratchToolbar(
                    color: $toolState.color,
                    width: $toolState.width,
                    eraser: $toolState.eraser,
                    onToolChange: { toolState.apply() },
                    onClear: clear,
                    canClear: !drawing.strokes.isEmpty
                )
                .padding(.horizontal)
                .padding(.vertical, 10)
                .background(Theme.paper)
            }
            .navigationTitle("草稿纸")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") {
                        flush()
                        dismiss()
                    }
                }
            }
            .onAppear { loadCurrent() }
            .onChange(of: currentIndex) { loadCurrent() }
            .onDisappear { flush() }
        }
    }

    private var picker: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 7) {
                ForEach(Array(questions.enumerated()), id: \.element.id) { position, item in
                    let filled = store.hasContent(questionId: item.id)
                    Button {
                        currentIndex = position
                    } label: {
                        Text("\(item.index)")
                            .font(.caption2.bold())
                            .frame(width: 30, height: 30)
                            .background(position == currentIndex ? Theme.accent : Theme.paper)
                            .foregroundStyle(
                                position == currentIndex ? Theme.onAccent : Theme.muted
                            )
                            .overlay(
                                Circle().stroke(
                                    filled && position != currentIndex
                                        ? Theme.accent.opacity(0.6)
                                        : Theme.line
                                )
                            )
                            .clipShape(Circle())
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 8)
        }
        .background(Theme.background)
    }

    private func handleDrawing(questionId: String, value: PKDrawing) {
        guard questionId == displayedQuestionId else { return }
        drawing = value
        let index = questions.first(where: { $0.id == questionId })?.index ?? 0
        saveTask?.cancel()
        saveTask = Task {
            try? await Task.sleep(for: .milliseconds(300))
            guard !Task.isCancelled else { return }
            store.update(
                examId: examId,
                questionId: questionId,
                index: index,
                drawing: value
            )
        }
    }

    private func flush() {
        saveTask?.cancel()
        let questionId = displayedQuestionId
        guard !questionId.isEmpty,
              let index = questions.first(where: { $0.id == questionId })?.index
        else { return }
        store.update(
            examId: examId,
            questionId: questionId,
            index: index,
            drawing: drawing
        )
    }

    private func loadCurrent() {
        guard let item = current else { return }
        if !displayedQuestionId.isEmpty, displayedQuestionId != item.id {
            flush()
        }
        displayedQuestionId = item.id
        drawing = store.drawing(examId: examId, questionId: item.id)
        revision += 1
    }

    private func clear() {
        drawing = PKDrawing()
        revision += 1
        guard let item = current else { return }
        store.clear(examId: examId, questionId: item.id, index: item.index)
    }
}
