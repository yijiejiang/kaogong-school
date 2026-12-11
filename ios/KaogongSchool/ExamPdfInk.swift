import OSLog
import PDFKit
import PencilKit

/// PDFKit 定位和缩放每页画布。笔迹按答题记录和页码独立保存。
@MainActor
final class ExamPdfInk: NSObject, @preconcurrency PDFPageOverlayViewProvider,
    PKCanvasViewDelegate, UIPencilInteractionDelegate {
    private final class PageCanvas: PKCanvasView {
        var pageIndex = 0
    }

    private final class PageOverlay: UIView {
        let canvas = PageCanvas(frame: .zero)
        private var pageSize = CGSize.zero
        private var renderScale: CGFloat = 1

        init(index: Int) {
            super.init(frame: .zero)
            canvas.pageIndex = index
            addSubview(canvas)
            clipsToBounds = true
        }

        required init?(coder: NSCoder) { nil }

        override func didMoveToWindow() {
            super.didMoveToWindow()
            setNeedsLayout()
        }

        override func layoutSubviews() {
            super.layoutSubviews()
            guard let window, bounds.width > 0, bounds.height > 0 else { return }
            let gesture = canvas.drawingGestureRecognizer.state
            guard gesture != .began && gesture != .changed else { return }
            let start = convert(CGPoint.zero, to: window)
            let end = convert(CGPoint(x: 1, y: 0), to: window)
            let scale = max(1, hypot(end.x - start.x, end.y - start.y))
            guard scale.isFinite, pageSize != bounds.size || abs(renderScale - scale) >= 0.01 else { return }
            // 保持笔迹使用原页坐标，让 PencilKit 自己按 PDF 的显示倍率渲染。
            let previousZoom = canvas.zoomScale
            canvas.bounds.size = CGSize(width: bounds.width * scale, height: bounds.height * scale)
            canvas.center = CGPoint(x: bounds.midX, y: bounds.midY)
            canvas.transform = CGAffineTransform(scaleX: 1 / scale, y: 1 / scale)
            if pageSize != bounds.size {
                canvas.contentSize = CGSize(
                    width: bounds.width * previousZoom, height: bounds.height * previousZoom
                )
            }
            canvas.minimumZoomScale = min(previousZoom, scale)
            canvas.maximumZoomScale = max(previousZoom, scale)
            canvas.setZoomScale(scale, animated: false)
            canvas.minimumZoomScale = scale
            canvas.maximumZoomScale = scale
            canvas.contentOffset = .zero
            pageSize = bounds.size
            renderScale = scale
        }
    }

    private let folder: URL
    private let log = Logger(subsystem: "KaogongSchool", category: "ExamPdfInk")
    private var overlays: [Int: PageOverlay] = [:]
    private var unsavedDrawings: [Int: PKDrawing] = [:]
    private var saveTask: Task<Void, Never>?
    private var zoomTask: Task<Void, Never>?
    private var writing = false
    private var erasing = false
    private var color: UIColor = .systemBlue
    private var width: CGFloat = 2.5
    let pencilInteraction = UIPencilInteraction()
    var onPencilTap: (UIPencilPreferredAction) -> Void = { _ in }
    var onBeginDrawing: () -> Void = {}

    init(attemptId: String) {
        folder = URL.applicationSupportDirectory
            .appending(path: "ExamPdfInk", directoryHint: .isDirectory)
            .appending(component: attemptId, directoryHint: .isDirectory)
        super.init()
        pencilInteraction.isEnabled = false
        pencilInteraction.delegate = self
    }

    func setTool(writing: Bool, erasing: Bool, color: UIColor, width: CGFloat) {
        guard self.writing != writing || self.erasing != erasing
            || self.color != color || self.width != width else { return }
        self.writing = writing
        self.erasing = erasing
        self.color = color
        self.width = width
        for overlay in overlays.values {
            configure(overlay.canvas)
        }
        if !writing { flush() }
    }

    func observeZoom(of view: PDFView) {
        NotificationCenter.default.addObserver(
            self, selector: #selector(pdfScaleDidChange),
            name: .PDFViewScaleChanged, object: view
        )
    }

    func stopObservingZoom(of view: PDFView) {
        NotificationCenter.default.removeObserver(self, name: .PDFViewScaleChanged, object: view)
        zoomTask?.cancel()
    }

    @objc private func pdfScaleDidChange() {
        zoomTask?.cancel()
        // 双指缩放过程中沿用现有内容，手势稳定后再更新画布的渲染倍率。
        zoomTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(80))
            guard !Task.isCancelled, let self else { return }
            for overlay in overlays.values {
                overlay.setNeedsLayout()
            }
        }
    }

    func pencilInteractionDidTap(_ interaction: UIPencilInteraction) {
        onPencilTap(UIPencilInteraction.preferredTapAction)
    }

    @available(iOS 17.5, *)
    func pencilInteraction(_ interaction: UIPencilInteraction, didReceiveTap tap: UIPencilInteraction.Tap) {
        onPencilTap(UIPencilInteraction.preferredTapAction)
    }

    func canvasViewDidBeginUsingTool(_ canvasView: PKCanvasView) {
        onBeginDrawing()
    }

    func canvasViewDidEndUsingTool(_ canvasView: PKCanvasView) {
        canvasView.superview?.setNeedsLayout()
    }

    func pdfView(_ view: PDFView, overlayViewFor page: PDFPage) -> UIView? {
        guard let document = view.document else { return nil }
        let index = document.index(for: page)
        guard index != NSNotFound else { return nil }
        if let overlay = overlays[index] { return overlay }

        let overlay = PageOverlay(index: index)
        let canvas = overlay.canvas
        canvas.backgroundColor = .clear
        canvas.isOpaque = false
        canvas.drawingPolicy = .pencilOnly
        canvas.isScrollEnabled = false
        canvas.contentInsetAdjustmentBehavior = .never
        if let drawing = unsavedDrawings[index] {
            canvas.drawing = drawing
        } else if let data = try? Data(contentsOf: file(for: index)),
                  let drawing = try? PKDrawing(data: data) {
            canvas.drawing = drawing
        }
        configure(canvas)
        canvas.delegate = self
        overlays[index] = overlay
        return overlay
    }

    func pdfView(_ pdfView: PDFView, willEndDisplayingOverlayView overlayView: UIView, for page: PDFPage) {
        guard let overlay = overlayView as? PageOverlay,
              overlays[overlay.canvas.pageIndex] === overlay else { return }
        overlays.removeValue(forKey: overlay.canvas.pageIndex)
        overlay.canvas.delegate = nil
    }

    func canvasViewDrawingDidChange(_ canvasView: PKCanvasView) {
        guard let canvas = canvasView as? PageCanvas,
              overlays[canvas.pageIndex]?.canvas === canvas else { return }
        unsavedDrawings[canvas.pageIndex] = canvas.drawing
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
        guard !unsavedDrawings.isEmpty else { return }
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            for (index, drawing) in unsavedDrawings {
                try drawing.dataRepresentation().write(to: file(for: index), options: .atomic)
                unsavedDrawings.removeValue(forKey: index)
            }
        } catch {
            log.error("Failed to save PDF ink: \(error.localizedDescription, privacy: .private)")
        }
    }

    private func configure(_ canvas: PageCanvas) {
        canvas.isUserInteractionEnabled = writing
        canvas.drawingGestureRecognizer.isEnabled = writing
        canvas.tool = erasing
            ? PKEraserTool(.vector)
            : PKInkingTool(.pen, color: color, width: width)
    }

    private func file(for index: Int) -> URL {
        folder.appending(path: "\(index).drawing")
    }
}
