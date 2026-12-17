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
    private var saveTask: Task<Void, Never>?

    func file(attemptId: String, questionId: String, block: String) -> URL {
        folder.appending(component: attemptId, directoryHint: .isDirectory)
            .appending(component: questionId, directoryHint: .isDirectory)
            .appending(component: "\(block).drawing")
    }

    func load(_ file: URL) -> PKDrawing {
        if let drawing = pending[file] { return drawing }
        guard let data = try? Data(contentsOf: file),
              let drawing = try? PKDrawing(data: data) else { return PKDrawing() }
        return drawing
    }

    func update(_ drawing: PKDrawing, at file: URL) {
        pending[file] = drawing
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

/// Render paper and ink in the same coordinates even when the enclosing pane shrinks.
struct ExamQuestionPaper<Content: View>: View {
    let availableWidth: CGFloat
    let availableHeight: CGFloat
    let drawingOriginY: CGFloat
    let file: URL
    let store: ExamQuestionInkStore
    let writing: Bool
    let tool: PKTool
    let acceptsPencilTap: Bool
    let onPencilTap: (UIPencilPreferredAction) -> Void
    let onBeginDrawing: () -> Void
    let onOpenImage: (URL) -> Void
    @ViewBuilder let content: () -> Content
    @State private var contentHeight: CGFloat?
    @State private var drawing: PKDrawing?
    @State private var imageFrames: [URL: CGRect] = [:]

    private let contentWidth: CGFloat = 644

    var body: some View {
        let width = max(1, availableWidth)
        let scale = min(1, width / contentWidth)
        let paperWidth = width / scale
        content()
            .frame(width: contentWidth)
            .frame(width: paperWidth)
            .frame(minHeight: max(0, availableHeight) / scale, alignment: .top)
            .coordinateSpace(name: "exam-question-paper")
            .onPreferenceChange(ExamImageFrames.self) { imageFrames = $0 }
            .overlay {
                if let drawing {
                    ScratchCanvas(
                        questionId: file.path, revision: 0, initialDrawing: drawing, tool: tool,
                        onChanged: { _, value in store.update(value, at: file) },
                        onPencilTap: onPencilTap, acceptsPencilTap: writing && acceptsPencilTap,
                        onBeginDrawing: onBeginDrawing, pencilOverlay: true,
                        drawingOrigin: CGPoint(x: (paperWidth - contentWidth) / 2, y: drawingOriginY),
                        onFingerTap: { point in
                            if let url = imageFrames.first(where: { $0.value.contains(point) })?.key {
                                onOpenImage(url)
                            }
                        }
                    )
                    .allowsHitTesting(writing)
                    .accessibilityHidden(true)
                }
            }
            .onGeometryChange(for: CGFloat.self, of: { $0.size.height }) { height in
                contentHeight = height
            }
            .scaleEffect(scale, anchor: .topLeading)
            .frame(width: width, height: contentHeight.map { $0 * scale }, alignment: .topLeading)
            .task(id: file) { drawing = store.load(file) }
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
    let url: URL
    @Environment(\.dismiss) private var dismiss
    @State private var image: UIImage?
    @State private var failed = false

    var body: some View {
        NavigationStack {
            Group {
                if let image {
                    ZoomableExamImage(image: image)
                } else if failed {
                    ContentUnavailableView("图片加载失败", systemImage: "photo")
                } else {
                    ProgressView()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .navigationTitle("题图")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { dismiss() }
                }
            }
        }
        .task(id: url) {
            do {
                let (data, _) = try await URLSession.shared.data(from: url)
                guard !Task.isCancelled else { return }
                image = UIImage(data: data)
                failed = image == nil
            } catch {
                if !Task.isCancelled { failed = true }
            }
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
