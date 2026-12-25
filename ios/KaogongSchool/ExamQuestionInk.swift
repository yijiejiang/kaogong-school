import OSLog
import PencilKit
import SwiftUI

/// Keep annotation strokes separate from both answer data and blank scratch paper.
@MainActor
final class ExamQuestionInkStore: ObservableObject {
    private let folder = URL.applicationSupportDirectory
        .appending(path: "ExamQuestionInk", directoryHint: .isDirectory)
    private let log = Logger(subsystem: "KaogongSchool", category: "ExamQuestionInk")
    private var pending: [URL: PKDrawing] = [:]
    private var cache: [URL: PKDrawing] = [:]
    private var saveTask: Task<Void, Never>?

    func file(attemptId: String, questionId: String, block: String) -> URL {
        folder.appending(component: attemptId, directoryHint: .isDirectory)
            .appending(component: questionId, directoryHint: .isDirectory)
            .appending(component: "\(block).drawing")
    }

    func load(_ file: URL) -> PKDrawing {
        if let drawing = pending[file] { return drawing }
        if let drawing = cache[file] { return drawing }
        guard let data = try? Data(contentsOf: file),
              let drawing = try? PKDrawing(data: data) else { return PKDrawing() }
        cache[file] = drawing
        return drawing
    }

    func update(_ drawing: PKDrawing, at file: URL) {
        pending[file] = drawing
        cache[file] = drawing
        saveTask?.cancel()
        saveTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(350))
            guard !Task.isCancelled else { return }
            self?.flush()
        }
    }

    func flush() {
        saveTask?.cancel()
        saveTask = nil
        for (file, drawing) in pending {
            do {
                try FileManager.default.createDirectory(
                    at: file.deletingLastPathComponent(), withIntermediateDirectories: true
                )
                try drawing.dataRepresentation().write(to: file, options: .atomic)
                pending.removeValue(forKey: file)
            } catch {
                log.error("Failed to save question ink: \(error.localizedDescription, privacy: .private)")
            }
        }
    }
}

struct ExamImagePreviewRequest: Identifiable {
    let url: URL
    let questionId: String
    let block: String
    /// 图片在“整张题面”坐标里的显示区域（尚未应用外层缩放）。
    let imageRect: CGRect
    /// 整张题面画布里保存笔迹时使用的偏移。
    let drawingOrigin: CGPoint

    var id: String { "\(questionId)|\(block)|\(url.absoluteString)" }
}

private struct ExamImageFramesKey: EnvironmentKey {
    static let defaultValue: [URL: CGRect] = [:]
}

private struct ExamPaperDrawingOriginKey: EnvironmentKey {
    static let defaultValue: CGPoint = .zero
}

extension EnvironmentValues {
    var examImageFrames: [URL: CGRect] {
        get { self[ExamImageFramesKey.self] }
        set { self[ExamImageFramesKey.self] = newValue }
    }

    var examPaperDrawingOrigin: CGPoint {
        get { self[ExamPaperDrawingOriginKey.self] }
        set { self[ExamPaperDrawingOriginKey.self] = newValue }
    }
}

/// 题面里的图片按钮：在实际渲染位置读取题面坐标，再把图片位置一起交给放大涂写页。
struct ExamQuestionImageButton<Label: View>: View {
    let url: URL
    let questionId: String
    let block: String
    let onOpen: (ExamImagePreviewRequest) -> Void
    @ViewBuilder let label: () -> Label

    @Environment(\.examImageFrames) private var imageFrames
    @Environment(\.examPaperDrawingOrigin) private var drawingOrigin

    var body: some View {
        Button {
            onOpen(ExamImagePreviewRequest(
                url: url,
                questionId: questionId,
                block: block,
                imageRect: imageFrames[url] ?? .zero,
                drawingOrigin: drawingOrigin
            ))
        } label: {
            label()
        }
    }
}

/// Render paper and ink in the same coordinates even when the enclosing pane shrinks.
struct ExamQuestionPaper<Content: View>: View {
    let availableWidth: CGFloat
    let availableHeight: CGFloat
    let drawingOriginY: CGFloat
    let cardHeight: CGFloat
    let centerVertically: Bool
    let file: URL
    let store: ExamQuestionInkStore
    let writing: Bool
    let tool: PKTool
    let acceptsPencilTap: Bool
    let revision: Int
    let onPencilTap: (UIPencilPreferredAction) -> Void
    let onBeginDrawing: () -> Void
    let onOpenImage: (URL, CGRect, CGPoint) -> Void
    let onLayout: (([URL: CGRect], CGPoint) -> Void)?
    @ViewBuilder let content: () -> Content
    @State private var contentHeight: CGFloat?
    @State private var imageFrames: [URL: CGRect] = [:]

    private let contentWidth: CGFloat = 644

    var body: some View {
        let width = max(1, availableWidth)
        let scale = min(1, width / contentWidth)
        let paperWidth = width / scale
        let viewportHeight = max(0, availableHeight) / scale
        let outerHeight = max(viewportHeight, cardHeight)
        let cardOffset = centerVertically && cardHeight > 0
            ? max(0, (outerHeight - cardHeight) / 2)
            : 0
        let origin = CGPoint(
            x: (paperWidth - contentWidth) / 2,
            y: drawingOriginY + cardOffset
        )
        let drawing = store.load(file)
        content()
            .frame(width: contentWidth)
            .frame(width: paperWidth)
            .frame(
                minHeight: viewportHeight,
                alignment: centerVertically ? .center : .top
            )
            .coordinateSpace(name: "exam-question-paper")
            .environment(\.examImageFrames, imageFrames)
            .environment(\.examPaperDrawingOrigin, origin)
            .onPreferenceChange(ExamImageFrames.self) { frames in
                imageFrames = frames
                onLayout?(frames, origin)
            }
            .overlay {
                ScratchCanvas(
                    questionId: file.path, revision: revision, initialDrawing: drawing, tool: tool,
                    onChanged: { _, value in store.update(value, at: file) },
                    onPencilTap: onPencilTap, acceptsPencilTap: writing && acceptsPencilTap,
                    onBeginDrawing: onBeginDrawing, pencilOverlay: true,
                    drawingOrigin: origin,
                    onFingerTap: { point in
                        if let url = imageFrames.first(where: { $0.value.contains(point) })?.key,
                           let rect = imageFrames[url] {
                            onOpenImage(url, rect, origin)
                        }
                    }
                )
                .allowsHitTesting(writing)
                .accessibilityHidden(true)
            }
            .onGeometryChange(for: CGFloat.self, of: { $0.size.height }) { height in
                contentHeight = height
            }
            .scaleEffect(scale, anchor: .topLeading)
            .frame(width: width, height: contentHeight.map { $0 * scale }, alignment: .topLeading)
    }
}

struct ExamImageFrames: PreferenceKey {
    static let defaultValue: [URL: CGRect] = [:]

    static func reduce(value: inout [URL: CGRect], nextValue: () -> [URL: CGRect]) {
        value.merge(nextValue(), uniquingKeysWith: { _, latest in latest })
    }
}

/// Older versions saved separate drawings over each content block. Keep them visible in place.
struct LegacyExamInk<Content: View>: View {
    let file: URL
    let store: ExamQuestionInkStore
    @ViewBuilder let content: () -> Content

    @State private var drawing: PKDrawing?

    var body: some View {
        content()
            .overlay {
                if let drawing, !drawing.strokes.isEmpty {
                    ScratchCanvas(
                        questionId: file.path,
                        revision: 0,
                        initialDrawing: drawing,
                        tool: PKInkingTool(.pen),
                        onChanged: { _, _ in },
                        onPencilTap: { _ in },
                        acceptsPencilTap: false,
                        pencilOverlay: true
                    )
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
                }
            }
            .task(id: file) { drawing = store.load(file) }
    }
}

struct ExamImagePreview: View {
    let request: ExamImagePreviewRequest
    let inkFile: URL
    let store: ExamQuestionInkStore
    @Binding var toolState: ScratchToolState
    @Environment(\.dismiss) private var dismiss
    @State private var image: UIImage?
    @State private var failed = false
    @State private var drawing = PKDrawing()
    @State private var revision = 0
    @State private var hasInk = false
    @State private var prepared = false
    @State private var loadToken = 0

    private var canAnnotate: Bool {
        request.imageRect.width > 1 && request.imageRect.height > 1
    }

    /// 放大页留白处的笔迹单独保存，不回写到题面坐标。
    private var marginFile: URL {
        inkFile.deletingLastPathComponent()
            .appendingPathComponent("\(request.block)-zoom.drawing")
    }

    var body: some View {
        NavigationStack {
            Group {
                if let image {
                    if canAnnotate {
                        VStack(spacing: 0) {
                            ExamImageZoomCanvas(
                                image: image,
                                drawing: drawing,
                                revision: revision,
                                tool: toolState.tool,
                                acceptsPencilTap: true,
                                onChanged: handleDrawing,
                                onPencilTap: { action in toolState.doubleTap(action) }
                            )
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                            annotationBar
                        }
                    } else {
                        ZoomableExamImage(image: image)
                    }
                } else if failed {
                    VStack(spacing: 12) {
                        ContentUnavailableView("图片加载失败", systemImage: "photo")
                        Button("重试") { loadToken += 1 }
                            .buttonStyle(.bordered)
                    }
                } else {
                    ProgressView()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .navigationTitle(canAnnotate ? "题图 · 放大涂写" : "题图")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { dismiss() }
                }
            }
        }
        .task(id: "\(request.id)|\(loadToken)") {
            failed = false
            guard let loaded = await RemoteImageLoader.shared.load(request.url) else {
                if !Task.isCancelled { failed = true }
                return
            }
            guard !Task.isCancelled else { return }
            image = loaded
            failed = false
            prepareDrawing(for: loaded)
        }
        .onDisappear {
            store.flush()
        }
    }

    private var annotationBar: some View {
        VStack(spacing: 6) {
            Text("双指缩放、单指拖动，Apple Pencil 可在整块区域涂写；图片上的笔迹同步到题面，留白笔迹保存在本题图")
                .font(.caption2)
                .foregroundStyle(Theme.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
            ScratchToolbar(
                color: $toolState.color,
                width: $toolState.width,
                eraser: $toolState.eraser,
                onToolChange: { toolState.apply() },
                onClear: clearDrawing,
                canClear: hasInk
            )
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(Theme.paper)
        .overlay(alignment: .top) {
            Rectangle().fill(Theme.line).frame(height: 1)
        }
    }

    private func prepareDrawing(for image: UIImage) {
        guard canAnnotate, !prepared, image.size.width > 0, image.size.height > 0 else { return }
        prepared = true
        let paper = store.load(inkFile)
        let localized = ExamImageInkBridge.localizedDrawing(
            from: paper, imageRect: request.imageRect,
            drawingOrigin: request.drawingOrigin, imageSize: image.size
        )
        let margin = store.load(marginFile)
        let combined = PKDrawing(strokes: margin.strokes + localized.strokes)
        drawing = combined
        hasInk = !combined.strokes.isEmpty
        revision += 1
    }

    private func handleDrawing(_ value: PKDrawing) {
        guard canAnnotate, let image else { return }
        drawing = value
        hasInk = !value.strokes.isEmpty
        persist(value, imageSize: image.size)
    }

    private func persist(_ value: PKDrawing, imageSize: CGSize) {
        let split = ExamImageInkBridge.splitForZoom(value, imageSize: imageSize)
        let paper = store.load(inkFile)
        let merged = ExamImageInkBridge.mergedPaperDrawing(
            paper: paper, imageDrawing: split.image,
            imageRect: request.imageRect, drawingOrigin: request.drawingOrigin,
            imageSize: imageSize
        )
        store.update(merged, at: inkFile)
        store.update(split.margin, at: marginFile)
    }

    private func clearDrawing() {
        guard canAnnotate, let image else { return }
        drawing = PKDrawing()
        hasInk = false
        revision += 1
        persist(PKDrawing(), imageSize: image.size)
    }
}

/// 放大题图里写下的笔迹与整张题面的 `paper` 笔迹互相换算。
enum ExamImageInkBridge {
    /// 放大页中图片区域用图片坐标，周围留白也沿用同一坐标（可为负值），
    /// 这样缩放、平移或屏幕尺寸变化时留白笔迹始终跟着图片。
    static func splitForZoom(
        _ drawing: PKDrawing, imageSize: CGSize
    ) -> (image: PKDrawing, margin: PKDrawing) {
        guard imageSize.width > 0, imageSize.height > 0 else {
            return (PKDrawing(), drawing)
        }
        let rect = CGRect(origin: .zero, size: imageSize)
        var imageStrokes: [PKStroke] = []
        var marginStrokes: [PKStroke] = []
        for stroke in drawing.strokes {
            if touchesImage(stroke, imageRect: rect, drawingOrigin: .zero) {
                imageStrokes.append(stroke)
            } else {
                marginStrokes.append(stroke)
            }
        }
        return (PKDrawing(strokes: imageStrokes), PKDrawing(strokes: marginStrokes))
    }

    static func touchesImage(_ stroke: PKStroke, imageRect: CGRect, drawingOrigin: CGPoint) -> Bool {
        let displayBounds = stroke.renderBounds.offsetBy(
            dx: drawingOrigin.x, dy: drawingOrigin.y
        )
        return displayBounds.intersects(imageRect)
    }

    static func localizedDrawing(
        from paper: PKDrawing, imageRect: CGRect,
        drawingOrigin: CGPoint, imageSize: CGSize
    ) -> PKDrawing {
        guard imageRect.width > 0, imageRect.height > 0,
              imageSize.width > 0, imageSize.height > 0 else { return PKDrawing() }
        let strokes = paper.strokes.filter {
            touchesImage($0, imageRect: imageRect, drawingOrigin: drawingOrigin)
        }
        guard !strokes.isEmpty else { return PKDrawing() }
        let sx = imageSize.width / imageRect.width
        let sy = imageSize.height / imageRect.height
        let transform = CGAffineTransform(
            a: sx, b: 0, c: 0, d: sy,
            tx: (drawingOrigin.x - imageRect.minX) * sx,
            ty: (drawingOrigin.y - imageRect.minY) * sy
        )
        return PKDrawing(strokes: strokes).transformed(using: transform)
    }

    static func mergedPaperDrawing(
        paper: PKDrawing, imageDrawing: PKDrawing,
        imageRect: CGRect, drawingOrigin: CGPoint, imageSize: CGSize
    ) -> PKDrawing {
        guard imageRect.width > 0, imageRect.height > 0,
              imageSize.width > 0, imageSize.height > 0 else { return paper }
        let kept = paper.strokes.filter {
            !touchesImage($0, imageRect: imageRect, drawingOrigin: drawingOrigin)
        }
        let sx = imageRect.width / imageSize.width
        let sy = imageRect.height / imageSize.height
        let transform = CGAffineTransform(
            a: sx, b: 0, c: 0, d: sy,
            tx: imageRect.minX - drawingOrigin.x,
            ty: imageRect.minY - drawingOrigin.y
        )
        let converted = imageDrawing.transformed(using: transform).strokes
        return PKDrawing(strokes: kept + converted)
    }
}

private struct ExamImageZoomCanvas: UIViewRepresentable {
    let image: UIImage
    let drawing: PKDrawing
    let revision: Int
    let tool: PKTool
    let acceptsPencilTap: Bool
    let onChanged: (PKDrawing) -> Void
    let onPencilTap: (UIPencilPreferredAction) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> ExamImageInkView {
        let view = ExamImageInkView()
        view.onDrawingChanged = { [weak coordinator = context.coordinator] value in
            coordinator?.parent.onChanged(value)
        }
        view.onPencilTap = { [weak coordinator = context.coordinator] action in
            coordinator?.parent.onPencilTap(action)
        }
        view.apply(
            image: image, drawing: drawing, tool: tool,
            acceptsPencilTap: acceptsPencilTap
        )
        context.coordinator.lastRevision = revision
        context.coordinator.lastImage = ObjectIdentifier(image)
        return view
    }

    func updateUIView(_ view: ExamImageInkView, context: Context) {
        context.coordinator.parent = self
        view.setTool(tool)
        view.setPencilTapEnabled(acceptsPencilTap)
        let imageIdentity = ObjectIdentifier(image)
        let imageChanged = context.coordinator.lastImage != imageIdentity
        if imageChanged || context.coordinator.lastRevision != revision {
            context.coordinator.lastImage = imageIdentity
            context.coordinator.lastRevision = revision
            if imageChanged { view.setImage(image) }
            view.setDrawing(drawing)
        }
    }

    final class Coordinator {
        var parent: ExamImageZoomCanvas
        var lastRevision = -1
        var lastImage: ObjectIdentifier?

        init(_ parent: ExamImageZoomCanvas) {
            self.parent = parent
        }
    }
}

@MainActor
private final class ExamImageInkView: UIView, UIScrollViewDelegate,
    PKCanvasViewDelegate, UIPencilInteractionDelegate
{
    private let scrollView = UIScrollView()
    private let contentView = UIView()
    private let imageView = UIImageView()
    private let canvasView = PKCanvasView()
    private let pencilInteraction = UIPencilInteraction()
    private var imageSize = CGSize.zero
    private var imageOrigin = CGPoint.zero
    private var lastViewport = CGSize.zero
    private var fitted = false
    private var suppressChanges = false

    var onDrawingChanged: ((PKDrawing) -> Void)?
    var onPencilTap: ((UIPencilPreferredAction) -> Void)?

    override init(frame: CGRect) {
        super.init(frame: frame)
        configure()
    }

    required init?(coder: NSCoder) {
        super.init(coder: coder)
        configure()
    }

    private func configure() {
        backgroundColor = .systemBackground
        scrollView.delegate = self
        scrollView.backgroundColor = .systemBackground
        scrollView.contentInsetAdjustmentBehavior = .never
        scrollView.showsHorizontalScrollIndicator = false
        scrollView.showsVerticalScrollIndicator = false
        scrollView.bouncesZoom = true
        scrollView.delaysContentTouches = false
        scrollView.canCancelContentTouches = true
        scrollView.panGestureRecognizer.allowedTouchTypes = [
            NSNumber(value: UITouch.TouchType.direct.rawValue)
        ]
        scrollView.pinchGestureRecognizer?.allowedTouchTypes = [
            NSNumber(value: UITouch.TouchType.direct.rawValue)
        ]
        addSubview(scrollView)
        scrollView.addSubview(contentView)

        imageView.contentMode = .scaleAspectFit
        imageView.isUserInteractionEnabled = false
        contentView.addSubview(imageView)

        canvasView.drawingPolicy = .pencilOnly
        canvasView.isScrollEnabled = false
        canvasView.backgroundColor = .clear
        canvasView.isOpaque = false
        canvasView.delegate = self
        canvasView.isMultipleTouchEnabled = true
        canvasView.contentInsetAdjustmentBehavior = .never
        contentView.addSubview(canvasView)

        pencilInteraction.delegate = self
        pencilInteraction.isEnabled = true
        canvasView.addInteraction(pencilInteraction)

        let doubleTap = UITapGestureRecognizer(
            target: self, action: #selector(handleDoubleTap(_:))
        )
        doubleTap.numberOfTapsRequired = 2
        doubleTap.allowedTouchTypes = [
            NSNumber(value: UITouch.TouchType.direct.rawValue)
        ]
        scrollView.addGestureRecognizer(doubleTap)
    }

    func apply(
        image: UIImage, drawing: PKDrawing, tool: PKTool, acceptsPencilTap: Bool
    ) {
        setImage(image)
        setDrawing(drawing)
        setTool(tool)
        setPencilTapEnabled(acceptsPencilTap)
    }

    func setImage(_ image: UIImage) {
        imageView.image = image
        let size = image.size
        guard size.width > 0, size.height > 0 else { return }
        imageSize = size
        imageOrigin = .zero
        contentView.transform = .identity
        contentView.frame = CGRect(origin: .zero, size: size)
        imageView.frame = contentView.bounds
        canvasView.frame = contentView.bounds
        scrollView.contentSize = size
        scrollView.minimumZoomScale = 1
        scrollView.maximumZoomScale = 1
        scrollView.zoomScale = 1
        fitted = false
        lastViewport = .zero
        setNeedsLayout()
    }

    func setDrawing(_ drawing: PKDrawing) {
        suppressChanges = true
        canvasView.drawing = translated(drawing, by: imageOrigin)
        suppressChanges = false
    }

    private func translated(_ drawing: PKDrawing, by offset: CGPoint) -> PKDrawing {
        guard offset != .zero else { return drawing }
        return drawing.transformed(
            using: CGAffineTransform(translationX: offset.x, y: offset.y)
        )
    }

    func setTool(_ tool: PKTool) {
        canvasView.tool = tool
    }

    func setPencilTapEnabled(_ enabled: Bool) {
        pencilInteraction.isEnabled = enabled
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        scrollView.frame = bounds
        fitIfNeeded()
    }

    private func fitIfNeeded() {
        let viewport = bounds.size
        guard viewport.width > 1, viewport.height > 1,
              imageSize.width > 0, imageSize.height > 0 else { return }
        let fit = min(viewport.width / imageSize.width, viewport.height / imageSize.height)
        guard fit > 0 else { return }
        guard !fitted || lastViewport != viewport else { return }
        let relative = fitted && scrollView.minimumZoomScale > 0
            ? scrollView.zoomScale / scrollView.minimumZoomScale
            : 1
        lastViewport = viewport

        // 画布覆盖整个最小缩放可视区域，图片居中，周围留白也能落笔。
        let visible = CGSize(width: viewport.width / fit, height: viewport.height / fit)
        let content = CGSize(
            width: max(imageSize.width, visible.width),
            height: max(imageSize.height, visible.height)
        )
        let nextOrigin = CGPoint(
            x: (content.width - imageSize.width) / 2,
            y: (content.height - imageSize.height) / 2
        )
        // 笔迹保存在以图片左上角为原点的坐标里，视口变化时整体平移画布内容即可对齐。
        let originDelta = CGPoint(
            x: nextOrigin.x - imageOrigin.x,
            y: nextOrigin.y - imageOrigin.y
        )
        imageOrigin = nextOrigin
        scrollView.minimumZoomScale = 1
        scrollView.maximumZoomScale = 1
        scrollView.zoomScale = 1
        contentView.transform = .identity
        contentView.frame = CGRect(origin: .zero, size: content)
        imageView.frame = CGRect(origin: nextOrigin, size: imageSize)
        canvasView.frame = contentView.bounds
        scrollView.contentSize = content
        if originDelta != .zero {
            suppressChanges = true
            canvasView.drawing = translated(canvasView.drawing, by: originDelta)
            suppressChanges = false
        }
        scrollView.maximumZoomScale = max(fit * 5, 1)
        scrollView.minimumZoomScale = fit
        scrollView.zoomScale = min(max(fit * relative, fit), fit * 5)
        fitted = true
        centerContent()
    }

    private func centerContent() {
        let viewport = scrollView.bounds.size
        let content = scrollView.contentSize
        let horizontal = max(0, (viewport.width - content.width) / 2)
        let vertical = max(0, (viewport.height - content.height) / 2)
        scrollView.contentInset = UIEdgeInsets(
            top: vertical, left: horizontal, bottom: vertical, right: horizontal
        )
    }

    func viewForZooming(in scrollView: UIScrollView) -> UIView? {
        contentView
    }

    func scrollViewDidZoom(_ scrollView: UIScrollView) {
        centerContent()
    }

    func canvasViewDrawingDidChange(_ canvasView: PKCanvasView) {
        guard !suppressChanges else { return }
        onDrawingChanged?(
            translated(
                canvasView.drawing,
                by: CGPoint(x: -imageOrigin.x, y: -imageOrigin.y)
            )
        )
    }

    func pencilInteractionDidTap(_ interaction: UIPencilInteraction) {
        guard interaction.isEnabled else { return }
        onPencilTap?(UIPencilInteraction.preferredTapAction)
    }

    @available(iOS 17.5, *)
    func pencilInteraction(
        _ interaction: UIPencilInteraction, didReceiveTap tap: UIPencilInteraction.Tap
    ) {
        guard interaction.isEnabled else { return }
        onPencilTap?(UIPencilInteraction.preferredTapAction)
    }

    @objc private func handleDoubleTap(_ gesture: UITapGestureRecognizer) {
        let minScale = scrollView.minimumZoomScale
        guard minScale > 0 else { return }
        if scrollView.zoomScale > minScale + 0.01 {
            scrollView.setZoomScale(minScale, animated: true)
        } else {
            let target = min(minScale * 2.5, scrollView.maximumZoomScale)
            let point = gesture.location(in: contentView)
            let width = scrollView.bounds.width / target
            let height = scrollView.bounds.height / target
            scrollView.zoom(
                to: CGRect(
                    x: point.x - width / 2, y: point.y - height / 2,
                    width: width, height: height
                ),
                animated: true
            )
        }
    }
}

private struct ZoomableExamImage: UIViewRepresentable {
    let image: UIImage

    func makeUIView(context: Context) -> ExamImageScrollView {
        ExamImageScrollView(image: image)
    }

    func updateUIView(_ view: ExamImageScrollView, context: Context) {}
}

private final class ExamImageScrollView: UIScrollView, UIScrollViewDelegate {
    private let photo: UIImageView
    private var viewport = CGSize.zero

    init(image: UIImage) {
        photo = UIImageView(image: image)
        super.init(frame: .zero)
        delegate = self
        maximumZoomScale = 5
        contentInsetAdjustmentBehavior = .never
        photo.isAccessibilityElement = true
        photo.accessibilityLabel = "题图"
        photo.accessibilityTraits = .image
        addSubview(photo)
        let tap = UITapGestureRecognizer(target: self, action: #selector(toggleZoom(_:)))
        tap.numberOfTapsRequired = 2
        addGestureRecognizer(tap)
    }

    required init?(coder: NSCoder) { nil }

    override func layoutSubviews() {
        super.layoutSubviews()
        guard bounds.width > 0, bounds.height > 0 else { return }
        if viewport != bounds.size, let size = photo.image?.size, size.width > 0, size.height > 0 {
            viewport = bounds.size
            let fit = min(viewport.width / size.width, viewport.height / size.height)
            setZoomScale(minimumZoomScale, animated: false)
            photo.frame = CGRect(origin: .zero, size: CGSize(width: size.width * fit, height: size.height * fit))
            contentSize = photo.frame.size
        }
        centerPhoto()
    }

    func viewForZooming(in scrollView: UIScrollView) -> UIView? { photo }

    func scrollViewDidZoom(_ scrollView: UIScrollView) { centerPhoto() }

    private func centerPhoto() {
        let horizontal = max(0, (bounds.width - contentSize.width) / 2)
        let vertical = max(0, (bounds.height - contentSize.height) / 2)
        let inset = UIEdgeInsets(top: vertical, left: horizontal, bottom: vertical, right: horizontal)
        if contentInset != inset { contentInset = inset }
    }

    @objc private func toggleZoom(_ gesture: UITapGestureRecognizer) {
        if zoomScale > minimumZoomScale + 0.01 {
            setZoomScale(minimumZoomScale, animated: true)
        } else {
            let point = gesture.location(in: photo)
            let width = bounds.width / 2.5
            let height = bounds.height / 2.5
            zoom(to: CGRect(x: point.x - width / 2, y: point.y - height / 2,
                            width: width, height: height), animated: true)
        }
    }
}
