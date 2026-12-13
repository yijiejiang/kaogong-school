import SwiftUI
import WebKit

struct MathText: View {
    let content: String
    var markdown = false
    @ScaledMetric(relativeTo: .subheadline) private var fontSize = 15.0
    @State private var measuredHeight: CGFloat = 0
    @Environment(\.colorScheme) private var colorScheme

    private static let delimiters = try! NSRegularExpression(
        pattern: #"(?<!\\)(?:\$\$[\s\S]+?\$\$|\$[^$\n]+?\$|\\\([^\n]+?\\\)|\\\[[\s\S]+?\\\])"#
    )

    fileprivate static func formulas(in text: String) -> [NSTextCheckingResult] {
        delimiters.matches(in: text, range: NSRange(text.startIndex..., in: text))
    }

    var body: some View {
        let plain = markdown ? Text(MarkdownBlock.inline(content)) : Text(content)
        if !Self.formulas(in: content).isEmpty, let template = Bundle.main.url(forResource: "MathContent", withExtension: "html") {
            MathWebView(
                content: content, markdown: markdown, template: template, fontSize: fontSize,
                color: colorScheme == .dark ? "#f5f1e8" : "#1f2328", height: $measuredHeight
            )
            .frame(height: measuredHeight > 0 ? measuredHeight : fontSize * 1.45)
            .overlay(alignment: .leading) {
                if measuredHeight == 0 { plain.lineLimit(1).allowsHitTesting(false) }
            }
            .accessibilityLabel(Text(content))
        } else {
            plain.fixedSize(horizontal: false, vertical: true)
        }
    }
}

private struct MathWebView: UIViewRepresentable {
    let content: String
    let markdown: Bool
    let template: URL
    let fontSize: Double
    let color: String
    @Binding var height: CGFloat

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.userContentController.add(context.coordinator, name: "mathHeight")
        let webView = WKWebView(frame: .zero, configuration: configuration)
        webView.isOpaque = false
        webView.backgroundColor = .clear
        webView.scrollView.backgroundColor = .clear
        webView.scrollView.isScrollEnabled = false
        webView.navigationDelegate = context.coordinator
        webView.loadFileURL(template, allowingReadAccessTo: template.deletingLastPathComponent())
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        let coordinator = context.coordinator
        coordinator.height = $height
        let key = "\(fontSize)|\(color)|\(markdown)|\(content)"
        guard coordinator.key != key else { return }
        coordinator.key = key
        coordinator.arguments = ["runs": styledRuns(), "size": fontSize, "color": color]
        coordinator.render(webView)
    }

    static func dismantleUIView(_ webView: WKWebView, coordinator: Coordinator) {
        webView.configuration.userContentController.removeScriptMessageHandler(forName: "mathHeight")
        webView.navigationDelegate = nil
    }

    private func styledRuns() -> [[String: Any]] {
        guard markdown else { return [["text": content]] }
        var protected = content
        let matches = MathText.formulas(in: content)
        let formulas = matches.map { (content as NSString).substring(with: $0.range) }
        let prefix = UUID().uuidString.replacingOccurrences(of: "-", with: "")
        let markers = formulas.indices.map { "MATH\(prefix)\($0)TOKEN" }
        for (match, marker) in zip(matches, markers).reversed() {
            protected = (protected as NSString).replacingCharacters(in: match.range, with: marker)
        }
        let parsed = MarkdownBlock.inline(protected)
        return parsed.runs.map { run in
            var text = String(parsed[run.range].characters)
            for (marker, formula) in zip(markers, formulas) {
                text = text.replacingOccurrences(of: marker, with: formula)
            }
            let style = run.inlinePresentationIntent ?? []
            return [
                "text": text,
                "bold": style.contains(.stronglyEmphasized),
                "italic": style.contains(.emphasized),
                "code": style.contains(.code),
            ]
        }
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
        var height: Binding<CGFloat>?
        var key: String?
        var arguments: [String: Any] = [:]
        private var loaded = false

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            loaded = true
            render(webView)
        }

        func render(_ webView: WKWebView) {
            guard loaded, !arguments.isEmpty else { return }
            webView.callAsyncJavaScript(
                "window.showMath(runs, size, color)", arguments: arguments, in: nil, in: .page,
                completionHandler: nil
            )
        }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.frameInfo.isMainFrame, let value = message.body as? Double, value.isFinite, value > 0 else { return }
            let next = CGFloat(ceil(value))
            if height?.wrappedValue != next { height?.wrappedValue = next }
        }
    }
}
