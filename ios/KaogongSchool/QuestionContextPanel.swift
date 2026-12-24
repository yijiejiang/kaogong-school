import SwiftUI

struct QuestionContextPanel: View {
    let text: String?
    let warning: String?
    let pages: [Int]?
    let materialId: String?

    @State private var showPages = false
    @State private var selected: Int?

    var body: some View {
        if let text, !text.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Text("作答材料").font(.caption.bold())
                MathText(content: text).font(.subheadline)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(10)
            .background(Theme.accentSoft, in: RoundedRectangle(cornerRadius: 8))
        }
        if let warning, !warning.isEmpty {
            Text(warning).font(.caption).foregroundStyle(.orange)
        }
        if let materialId, !materialId.isEmpty, let pages, let first = pages.first {
            DisclosureGroup("查看 PDF 原页", isExpanded: $showPages) {
                if showPages {
                    let page = selected.flatMap { pages.contains($0) ? $0 : nil } ?? first
                    if pages.count > 1 {
                        Picker("PDF 页码", selection: Binding(
                            get: { page }, set: { selected = $0 }
                        )) {
                            ForEach(pages, id: \.self) { number in
                                Text("第 \(number) 页").tag(number)
                            }
                        }
                    }
                    QuestionSourceImage(path: "/api/materials/\(materialId)/page-images/\(page)")
                        .id(page)
                }
            }
        }
    }
}

struct QuestionSourceImage: View {
    let path: String

    var body: some View {
        if !path.isEmpty, let url = APIClient.shared.frameURL(path) {
            RemoteImage(url: url) { phase in
                if let image = phase.image {
                    image.resizable().scaledToFit()
                } else if phase.error != nil {
                    Text("图片加载失败").font(.caption).foregroundStyle(Theme.muted)
                } else {
                    ProgressView()
                }
            }
        }
    }
}
