import PDFKit
import Vision

/// 使用 PDF 页内印刷题号建立索引，结果为套卷 PDF 的零基页码。
enum ExamPdfQuestionIndex {
    static func build(
        data: Data, questionNumbers: Set<Int>, publish: ([Int: Int]) -> Void
    ) {
        guard !questionNumbers.isEmpty, let document = PDFDocument(data: data) else { return }
        let marker = /^\s*([0-9]{1,3})\s*[.．、](?![0-9])/
        var candidates: [Int: Set<Int>] = [:]

        func record(_ lines: [String], pageIndex: Int, matching numbers: Set<Int>) {
            for line in lines {
                guard let match = line.prefixMatch(of: marker),
                      let number = Int(match.1), numbers.contains(number) else { continue }
                candidates[number, default: []].insert(pageIndex)
            }
        }

        func unambiguousPages() -> [Int: Int] {
            candidates.compactMapValues { pages in
                pages.count == 1 ? pages.first : nil
            }
        }

        for index in 0..<document.pageCount {
            guard !Task.isCancelled else { return }
            let text = document.page(at: index)?.string ?? ""
            record(text.components(separatedBy: .newlines), pageIndex: index, matching: questionNumbers)
        }
        publish(unambiguousPages())

        let missingNumbers = questionNumbers.subtracting(candidates.keys)
        guard !missingNumbers.isEmpty else { return }
        for index in 0..<document.pageCount {
            guard !Task.isCancelled else { return }
            guard let page = document.page(at: index) else { continue }
            autoreleasepool {
                let image = page.thumbnail(of: CGSize(width: 1500, height: 1900), for: .cropBox)
                guard let image = image.cgImage else { return }
                let request = VNRecognizeTextRequest()
                request.recognitionLanguages = ["zh-Hans", "en-US"]
                request.usesLanguageCorrection = false
                let handler = VNImageRequestHandler(cgImage: image)
                guard (try? handler.perform([request])) != nil else { return }
                let lines = request.results?.compactMap { $0.topCandidates(1).first?.string } ?? []
                record(lines, pageIndex: index, matching: missingNumbers)
            }
        }
        publish(unambiguousPages())
    }
}
