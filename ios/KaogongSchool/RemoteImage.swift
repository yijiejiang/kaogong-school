import CryptoKit
import SwiftUI
import UIKit

/// 题目和原页图片的内存 + 磁盘缓存，带去重与瞬时网络失败重试。
@MainActor
final class RemoteImageLoader {
    static let shared = RemoteImageLoader()

    private let memory = NSCache<NSString, UIImage>()
    private let session: URLSession
    private let diskDirectory: URL
    private var inflight: [URL: Task<UIImage?, Never>] = [:]
    private var prefetchTask: Task<Void, Never>?

    private init() {
        let caches = FileManager.default.urls(
            for: .cachesDirectory, in: .userDomainMask
        )[0]
        diskDirectory = caches.appendingPathComponent(
            "RemoteImageFiles", isDirectory: true
        )
        try? FileManager.default.createDirectory(
            at: diskDirectory, withIntermediateDirectories: true
        )
        let directory = caches.appendingPathComponent(
            "RemoteImageCache", isDirectory: true
        )
        let cache = URLCache(
            memoryCapacity: 32 * 1024 * 1024,
            diskCapacity: 256 * 1024 * 1024,
            directory: directory
        )
        let configuration = URLSessionConfiguration.default
        configuration.urlCache = cache
        configuration.requestCachePolicy = .returnCacheDataElseLoad
        configuration.timeoutIntervalForRequest = 20
        configuration.timeoutIntervalForResource = 45
        session = URLSession(configuration: configuration)
        memory.countLimit = 240
    }

    func cached(_ url: URL) -> UIImage? {
        let key = url.absoluteString as NSString
        if let image = memory.object(forKey: key) { return image }
        guard let data = try? Data(contentsOf: diskFile(url)),
              let image = UIImage(data: data) else { return nil }
        memory.setObject(image, forKey: key)
        return image
    }

    private func diskFile(_ url: URL) -> URL {
        let digest = SHA256.hash(data: Data(url.absoluteString.utf8))
        let name = digest.map { String(format: "%02x", $0) }.joined()
        return diskDirectory.appendingPathComponent(name)
    }

    func load(_ url: URL) async -> UIImage? {
        if let cached = cached(url) { return cached }
        if let existing = inflight[url] {
            return await existing.value
        }
        let session = self.session
        let file = diskFile(url)
        let task = Task<UIImage?, Never> {
            for attempt in 0..<3 {
                if Task.isCancelled { return nil }
                var request = URLRequest(url: url)
                request.timeoutInterval = 20
                request.cachePolicy = .returnCacheDataElseLoad
                do {
                    let (data, response) = try await session.data(for: request)
                    if let http = response as? HTTPURLResponse {
                        if (400..<500).contains(http.statusCode) { return nil }
                        if !(200..<300).contains(http.statusCode) {
                            throw URLError(.badServerResponse)
                        }
                    }
                    guard let image = UIImage(data: data) else {
                        throw URLError(.cannotDecodeContentData)
                    }
                    try? data.write(to: file, options: .atomic)
                    return image
                } catch is CancellationError {
                    return nil
                } catch let error as URLError where error.code == .cancelled {
                    return nil
                } catch {
                    if attempt == 2 { return nil }
                    try? await Task.sleep(for: .milliseconds(350 * (attempt + 1)))
                }
            }
            return nil
        }
        inflight[url] = task
        let image = await task.value
        inflight[url] = nil
        if let image {
            memory.setObject(image, forKey: url.absoluteString as NSString)
        }
        return image
    }

    /// 按传入顺序串行预取：先保证当前题/下一题，避免多张图片同时抢带宽。
    func prefetch(_ urls: [URL]) {
        var seen = Set<URL>()
        let ordered = urls.filter { seen.insert($0).inserted }
        prefetchTask?.cancel()
        prefetchTask = Task { [weak self] in
            for url in ordered {
                if Task.isCancelled { return }
                guard let self else { return }
                if self.cached(url) != nil { continue }
                _ = await self.load(url)
            }
        }
    }
}

/// 行为与 SwiftUI `AsyncImage` 一致的图片视图，但使用共享缓存并自动重试。
struct RemoteImage<Content: View>: View {
    private struct LoadKey: Hashable {
        let url: URL?
        let token: Int
    }

    let url: URL?
    let retryToken: Int
    @ViewBuilder let content: (AsyncImagePhase) -> Content
    @State private var loadedURL: URL?
    @State private var loadedPhase: AsyncImagePhase = .empty

    init(
        url: URL?,
        retryToken: Int = 0,
        @ViewBuilder content: @escaping (AsyncImagePhase) -> Content
    ) {
        self.url = url
        self.retryToken = retryToken
        self.content = content
    }

    var body: some View {
        Group {
            if let url {
                if let image = RemoteImageLoader.shared.cached(url) {
                    content(.success(Image(uiImage: image)))
                } else if loadedURL == url {
                    content(loadedPhase)
                } else {
                    content(.empty)
                }
            } else {
                content(.empty)
            }
        }
        .task(id: LoadKey(url: url, token: retryToken)) {
            guard let url else { return }
            if let image = RemoteImageLoader.shared.cached(url) {
                loadedURL = url
                loadedPhase = .success(Image(uiImage: image))
                return
            }
            loadedURL = url
            loadedPhase = .empty
            let image = await RemoteImageLoader.shared.load(url)
            guard !Task.isCancelled, self.url == url else { return }
            loadedURL = url
            loadedPhase = image.map { .success(Image(uiImage: $0)) }
                ?? .failure(URLError(.cannotDecodeContentData))
        }
    }
}
