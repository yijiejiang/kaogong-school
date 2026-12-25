import Foundation

enum APIError: LocalizedError {
    case message(String)

    var errorDescription: String? {
        switch self {
        case .message(let text): return text
        }
    }
}

actor APIClient {
    static let shared = APIClient()

    nonisolated var baseURLString: String {
        UserDefaults.standard.string(forKey: "apiBaseURL") ?? "http://127.0.0.1:8000"
    }

    nonisolated var userId: String {
        UserDefaults.standard.string(forKey: "userId") ?? "local-user"
    }

    private var decoder: JSONDecoder {
        JSONDecoder()
    }

    private func url(_ path: String, query: [String: String] = [:]) throws -> URL {
        guard var components = URLComponents(string: baseURLString + path) else {
            throw APIError.message("Base URL 格式不正确")
        }
        if !query.isEmpty {
            components.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) }
        }
        guard let url = components.url else {
            throw APIError.message("请求地址不正确")
        }
        return url
    }

    private func withNetworkRetry<T>(
        _ operation: () async throws -> T
    ) async throws -> T {
        var lastError: URLError?
        for attempt in 0..<3 {
            do {
                return try await operation()
            } catch let error as URLError {
                if error.code == .cancelled { throw error }
                lastError = error
                if attempt == 2 { break }
                try? await Task.sleep(for: .milliseconds(300 * (attempt + 1)))
            } catch {
                throw error
            }
        }
        throw APIError.message(
            "无法连接后端服务，请检查网络后重试：\(lastError?.localizedDescription ?? "网络异常")"
        )
    }

    private func sendRetry<T: Decodable>(
        _ path: String,
        method: String,
        query: [String: String] = [:],
        json: [String: Any]
    ) async throws -> T {
        try await withNetworkRetry {
            try await send(path, method: method, query: query, json: json)
        }
    }

    private func check(_ response: URLResponse, data: Data) throws {
        guard let http = response as? HTTPURLResponse else { return }
        guard (200..<300).contains(http.statusCode) else {
            if let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let detail = object["detail"] as? String {
                throw APIError.message(detail)
            }
            let text = String(data: data, encoding: .utf8) ?? ""
            throw APIError.message("请求失败（\(http.statusCode)）\(text.prefix(200))")
        }
    }

    private func perform<T: Decodable>(
        _ path: String,
        method: String = "GET",
        query: [String: String] = [:],
        body: Data? = nil,
        timeout: TimeInterval = 120,
        retryNetwork: Bool = false
    ) async throws -> T {
        var request = URLRequest(url: try url(path, query: query))
        request.httpMethod = method
        request.timeoutInterval = timeout
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let operation: () async throws -> T = {
            let (data, response) = try await URLSession.shared.data(for: request)
            try self.check(response, data: data)
            do {
                return try self.decoder.decode(T.self, from: data)
            } catch {
                throw APIError.message("返回数据无法解析：\(error.localizedDescription)")
            }
        }
        if retryNetwork {
            return try await withNetworkRetry(operation)
        }
        return try await operation()
    }

    func get<T: Decodable>(_ path: String, query: [String: String] = [:]) async throws -> T {
        try await perform(path, query: query, retryNetwork: true)
    }

    func send<T: Decodable>(
        _ path: String,
        method: String,
        query: [String: String] = [:],
        json: [String: Any]
    ) async throws -> T {
        let data = try JSONSerialization.data(withJSONObject: json)
        return try await perform(path, method: method, query: query, body: data)
    }

    func send<T: Decodable, B: Encodable>(
        _ path: String,
        method: String,
        query: [String: String] = [:],
        body: B
    ) async throws -> T {
        let data = try JSONEncoder().encode(body)
        return try await perform(path, method: method, query: query, body: data)
    }

    func settings() async throws -> SettingsBundle {
        try await get("/api/settings", query: ["user_id": userId])
    }

    func availableModels(
        apiBase: String,
        apiKey: String,
        role: String?,
        kind: String? = nil
    ) async throws -> [String] {
        struct ModelItem: Decodable { let id: String }
        struct Response: Decodable {
            let models: [ModelItem]
            let count: Int
        }
        var payload: [String: Any] = [
            "api_base": apiBase,
            "api_key": apiKey,
            "role": role ?? NSNull(),
        ]
        if let kind { payload["kind"] = kind }
        let response: Response = try await send(
            "/api/settings/models",
            method: "POST",
            json: payload
        )
        return response.models.map(\.id)
    }

    func saveSettings(_ payload: SettingsPayload) async throws -> SettingsBundle {
        try await send(
            "/api/settings",
            method: "PUT",
            query: ["user_id": userId],
            body: payload
        )
    }

    func saveChatSettings(singleAssistant: Bool) async throws -> SettingsBundle.Chat {
        try await send(
            "/api/settings/chat",
            method: "PATCH",
            query: ["user_id": userId],
            json: ["single_assistant": singleAssistant]
        )
    }

    func testLlm(
        llm: SettingsPayload.LLMPayload,
        role: String? = nil,
        kind: String? = nil
    ) async throws -> SettingsTestResult {
        struct TestRequest: Encodable {
            let llm: SettingsPayload.LLMPayload
            let role: String?
            let kind: String?
        }
        return try await send(
            "/api/settings/test",
            method: "POST",
            body: TestRequest(llm: llm, role: role, kind: kind)
        )
    }

    func transcribeAudio(
        data: Data,
        filename: String,
        mimeType: String
    ) async throws -> String {
        struct Response: Decodable {
            let text: String
        }
        let boundary = "Boundary-\(UUID().uuidString)"
        var body = Data()
        func append(_ text: String) {
            body.append(Data(text.utf8))
        }
        append("--\(boundary)\r\n")
        append(
            "Content-Disposition: form-data; name=\"file\"; "
                + "filename=\"\(filename)\"\r\n"
        )
        append("Content-Type: \(mimeType)\r\n\r\n")
        body.append(data)
        append("\r\n--\(boundary)--\r\n")

        var request = URLRequest(
            url: try url("/api/asr/transcribe", query: ["user_id": userId])
        )
        request.httpMethod = "POST"
        request.timeoutInterval = 180
        request.setValue(
            "multipart/form-data; boundary=\(boundary)",
            forHTTPHeaderField: "Content-Type"
        )
        request.httpBody = body
        let (responseData, response) = try await URLSession.shared.data(for: request)
        try check(response, data: responseData)
        do {
            let decoded = try decoder.decode(Response.self, from: responseData)
            return decoded.text.trimmingCharacters(in: .whitespacesAndNewlines)
        } catch {
            throw APIError.message("语音转写返回无法解析：\(error.localizedDescription)")
        }
    }

    func sessions() async throws -> [SessionSummary] {
        try await get(
            "/api/chat/sessions",
            query: ["user_id": userId, "include_archived": "true"]
        )
    }

    func updateSessionFlags(
        sessionId: String,
        pinned: Bool? = nil,
        archived: Bool? = nil,
        title: String? = nil
    ) async throws {
        struct Response: Decodable {
            let session_id: String
            let pinned: Bool
            let archived: Bool
        }
        var payload: [String: Any] = [:]
        if let pinned { payload["pinned"] = pinned }
        if let archived { payload["archived"] = archived }
        if let title { payload["title"] = title }
        let _: Response = try await send(
            "/api/chat/sessions/\(sessionId)",
            method: "PATCH",
            query: ["user_id": userId],
            json: payload
        )
    }

    func messages(sessionId: String) async throws -> [ChatMessage] {
        struct Response: Decodable {
            struct Item: Decodable {
                let id: String
                let role: String
                let author: String
                let content: String
                let ui: UIComponent?
                let quote: ChatQuote?
            }
            let messages: [Item]
        }

        let response: Response = try await get(
            "/api/chat/sessions/\(sessionId)/messages",
            query: ["user_id": userId]
        )
        return response.messages.map {
            ChatMessage(
                id: $0.id,
                role: ChatMessage.Role(rawValue: $0.role) ?? .assistant,
                author: $0.author,
                content: $0.content,
                ui: $0.ui,
                quote: $0.quote
            )
        }
    }

    func streamChat(
        message: String,
        sessionId: String?,
        attemptId: String? = nil,
        continueWith: String? = nil,
        useHarness: Bool = false,
        page: String? = nil,
        materialId: String? = nil,
        materialIds: [String] = [],
        examId: String? = nil,
        quote: ChatQuote? = nil,
        requestId: String = UUID().uuidString
    ) -> AsyncThrowingStream<ChatEvent, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    var request = URLRequest(url: try self.url("/api/chat/stream"))
                    request.httpMethod = "POST"
                    request.timeoutInterval = 600
                    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
                    request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
                    var payload: [String: Any] = [
                        "message": message,
                        "request_id": requestId,
                        "user_id": self.userId,
                    ]
                    if let sessionId { payload["session_id"] = sessionId }
                    if let attemptId, !attemptId.isEmpty { payload["attempt_id"] = attemptId }
                    if let continueWith, !continueWith.isEmpty {
                        payload["continue_with"] = continueWith
                    }
                    if let page { payload["page"] = page }
                    if let materialId { payload["material_id"] = materialId }
                    if !materialIds.isEmpty { payload["material_ids"] = materialIds }
                    if let examId { payload["exam_id"] = examId }
                    if let quote,
                       !quote.excerpt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        payload["quote"] = [
                            "message_id": quote.messageId,
                            "author": quote.author,
                            "excerpt": quote.excerpt,
                        ]
                    }
                    if useHarness { payload["assistant_mode"] = "dsh" }
                    request.httpBody = try JSONSerialization.data(withJSONObject: payload)

                    let (bytes, response) = try await URLSession.shared.bytes(for: request)
                    if let http = response as? HTTPURLResponse,
                       !(200..<300).contains(http.statusCode) {
                        throw APIError.message("对话请求失败（\(http.statusCode)）")
                    }
                    for try await line in bytes.lines {
                        guard line.hasPrefix("data:") else { continue }
                        let raw = line.dropFirst(5).trimmingCharacters(in: .whitespaces)
                        guard !raw.isEmpty, raw != "[DONE]" else { continue }
                        guard let data = raw.data(using: .utf8) else { continue }
                        if let event = try? self.decoder.decode(ChatEvent.self, from: data) {
                            continuation.yield(event)
                        }
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    func exams() async throws -> [ExamSummary] {
        try await get("/api/exams")
    }

    func generateExam(
        subject: String,
        module: String,
        count: Int,
        minutes: Int,
        difficulty: String,
        aiCount: Int,
        tags: [String] = []
    ) async throws -> ExamSummary {
        try await send(
            "/api/exams/generate",
            method: "POST",
            json: [
                "subject": subject,
                "module": module,
                "question_count": count,
                "duration_minutes": minutes,
                "difficulty": difficulty,
                "ai_count": aiCount,
                "tags": tags,
                "user_id": userId,
            ]
        )
    }

    func paperSets(materialId: String? = nil) async throws -> [PaperSetModel] {
        var query: [String: String] = [:]
        if let materialId, !materialId.isEmpty {
            query["material_id"] = materialId
        }
        return try await get("/api/paper-sets", query: query)
    }

    func paperSet(id: String) async throws -> PaperSetModel {
        try await get("/api/paper-sets/\(id)")
    }

    func extractPaperSet(id: String) async throws -> JobModel {
        try await send(
            "/api/paper-sets/\(id)/extract",
            method: "POST",
            json: [:]
        )
    }

    func job(id: String) async throws -> JobModel {
        try await get("/api/jobs/\(id)")
    }

    func examFromSet(
        setId: String,
        minutes: Int? = nil
    ) async throws -> ExamSummary {
        var payload: [String: Any] = ["set_id": setId]
        if let minutes { payload["duration_minutes"] = minutes }
        return try await send(
            "/api/exams/from-set",
            method: "POST",
            json: payload
        )
    }

    func updatePaperSetAnswers(
        id: String,
        answers: [String: String]
    ) async throws -> PaperSetModel {
        try await send(
            "/api/paper-sets/\(id)/answers",
            method: "PUT",
            json: ["answers": answers]
        )
    }

    func deleteExam(id: String) async throws {
        struct Response: Decodable { let ok: Bool }
        let _: Response = try await perform(
            "/api/exams/\(id)",
            method: "DELETE",
            retryNetwork: true
        )
    }

    func startAttempt(examId: String) async throws -> AttemptStart {
        try await sendRetry(
            "/api/exams/\(examId)/start",
            method: "POST",
            query: ["user_id": userId],
            json: [:]
        )
    }

    func setAttemptTimer(attemptId: String, paused: Bool) async throws -> AttemptTimer {
        try await sendRetry(
            "/api/attempts/\(attemptId)/timer",
            method: "PUT",
            query: ["user_id": userId],
            json: ["paused": paused]
        )
    }

    func attempts(examId: String? = nil) async throws -> [AttemptSummary] {
        var query = ["user_id": userId]
        query["exam_id"] = examId
        return try await get("/api/attempts", query: query)
    }

    func examAttemptState(attemptId: String) async throws -> ExamAttemptState {
        try await get("/api/attempts/\(attemptId)", query: ["user_id": userId])
    }

    func attemptReport(attemptId: String) async throws -> AttemptReport {
        try await get("/api/attempts/\(attemptId)/report")
    }

    func saveAnswers(
        attemptId: String,
        answers: [[String: Any]]
    ) async throws {
        struct Response: Decodable {
            let ok: Bool
            let saved: Int
        }
        let _: Response = try await sendRetry(
            "/api/attempts/\(attemptId)/answers",
            method: "POST",
            json: ["answers": answers]
        )
    }

    func submitAttempt(attemptId: String, answers: [[String: Any]]) async throws {
        struct Receipt: Decodable {
            let status: String
        }
        let _: Receipt = try await sendRetry(
            "/api/attempts/\(attemptId)/submit",
            method: "POST",
            json: ["answers": answers]
        )
    }

    func retryAttemptGrading(attemptId: String) async throws {
        struct Response: Decodable { let status: String }
        let _: Response = try await sendRetry(
            "/api/attempts/\(attemptId)/grade",
            method: "POST",
            json: [:]
        )
    }

    func examMistakes() async throws -> [ExamMistake] {
        try await get("/api/exam-mistakes", query: ["user_id": userId])
    }

    func questionReview(attemptId: String, questionId: String, start: Bool, reread: Bool = false) async throws -> MistakeReview {
        try await perform(
            "/api/attempts/\(attemptId)/questions/\(questionId)/review",
            method: start ? "POST" : "GET",
            query: ["user_id": userId, "reread": String(reread)]
        )
    }

    func waitForAttemptReport(attemptId: String) async throws -> AttemptReport {
        struct Result: Decodable {
            let status: String
            let message: String?
            let report: AttemptReport?

            init(from decoder: Decoder) throws {
                let container = try decoder.container(keyedBy: CodingKeys.self)
                status = try container.decodeIfPresent(String.self, forKey: .status) ?? "graded"
                message = try container.decodeIfPresent(String.self, forKey: .message)
                report = status == "graded" ? try AttemptReport(from: decoder) : nil
            }

            enum CodingKeys: String, CodingKey { case status, message }
        }

        for _ in 0..<60 {
            do {
                let result: Result = try await get("/api/attempts/\(attemptId)/report")
                if let report = result.report { return report }
                guard result.status == "grading" else {
                    throw APIError.message(result.message ?? "暂时无法生成批改报告。")
                }
            } catch let error as APIError {
                if case .message(let text) = error,
                   text.contains("无法连接后端服务") {
                    try? await Task.sleep(for: .seconds(2))
                    continue
                }
                throw error
            }
            try await Task.sleep(for: .seconds(2))
        }
        throw APIError.message("仍在批改，可稍后从考试记录查看报告。")
    }

    func analytics() async throws -> AnalyticsOverview {
        try await get("/api/analytics/overview", query: ["user_id": userId])
    }

    func weekPlan() async throws -> WeekPlan {
        try await get("/api/plan/week", query: ["user_id": userId])
    }

    func generateWeekPlan() async throws -> WeekPlan {
        try await send(
            "/api/plan/generate",
            method: "POST",
            query: ["user_id": userId],
            json: [:]
        )
    }

    func toggleTask(id: String, done: Bool) async throws {
        struct Response: Decodable { let id: String }
        let _: Response = try await send(
            "/api/plan/tasks/\(id)",
            method: "PATCH",
            query: ["user_id": userId],
            json: ["done": done]
        )
    }

    func usage(days: Int = 14) async throws -> UsageSummary {
        try await get(
            "/api/analytics/usage",
            query: ["user_id": userId, "days": String(days)]
        )
    }

    func billing() async throws -> BillingOverview {
        try await get("/api/analytics/billing", query: ["user_id": userId])
    }

    func materials() async throws -> [MaterialItem] {
        try await get("/api/materials")
    }

    func questions(
        tag: String = "",
        module: String = "",
        materialId: String = "",
        search: String = "",
        view: String,
        offset: Int,
        limit: Int
    ) async throws -> BankQuestionPage {
        var query = ["view": view, "offset": String(offset), "limit": String(limit)]
        if !tag.isEmpty { query["tag"] = tag }
        if !module.isEmpty { query["module"] = module }
        if !materialId.isEmpty { query["material_id"] = materialId }
        if !search.isEmpty { query["search"] = search }
        return try await get("/api/questions/page", query: query)
    }

    func questionTags(view: String = "all") async throws -> QuestionTagSummary {
        try await get("/api/questions/tags", query: ["view": view])
    }

    func updateQuestion(
        id: String,
        tags: [String]?,
        module: String?,
        answer: String?,
        difficulty: Int?,
        reviewApproved: Bool = false
    ) async throws -> BankQuestion {
        var payload: [String: Any] = [:]
        if let tags { payload["tags"] = tags }
        if let module { payload["module"] = module }
        if let answer { payload["answer"] = answer }
        if let difficulty { payload["difficulty"] = difficulty }
        if reviewApproved { payload["review_approved"] = true }
        return try await send(
            "/api/questions/\(id)",
            method: "PATCH",
            json: payload
        )
    }

    func deleteQuestion(id: String) async throws {
        let _: [String: Bool] = try await sendRetry(
            "/api/questions/\(id)",
            method: "DELETE",
            json: [:]
        )
    }

    func recheckQuestionContext(id: String) async throws -> BankQuestion {
        try await send("/api/questions/\(id)/context/recheck", method: "POST", json: [:])
    }

    func cropQuestion(id: String, bbox: [Double]) async throws -> BankQuestion {
        try await send(
            "/api/questions/\(id)/crop",
            method: "POST",
            json: ["bbox": bbox]
        )
    }

    func materialDetail(id: String) async throws -> MaterialDetail {
        try await get("/api/materials/\(id)")
    }

    func materialCoverage(id: String) async throws -> MaterialCoverage {
        try await get("/api/materials/\(id)/coverage")
    }

    func reindexMaterial(
        id: String,
        pdfMode: String? = nil,
        ocrEngine: String? = nil,
        pages: [Int]? = nil,
        retryIncomplete: Bool = false,
        indexPaper: Bool = false,
        detectPaper: Bool = false,
        retryAnswers: Bool = false,
        rematchAnswers: Bool = false
    ) async throws -> MaterialItem {
        var payload: [String: Any] = [:]
        if let pdfMode, !pdfMode.isEmpty { payload["pdf_mode"] = pdfMode }
        if let ocrEngine, !ocrEngine.isEmpty { payload["ocr_engine"] = ocrEngine }
        if let pages, !pages.isEmpty { payload["pages"] = pages }
        if retryIncomplete { payload["retry_incomplete"] = true }
        if indexPaper { payload["index_paper"] = true }
        if detectPaper { payload["detect_paper"] = true }
        if retryAnswers { payload["retry_answers"] = true }
        if rematchAnswers { payload["rematch_answers"] = true }
        return try await send(
            "/api/materials/\(id)/reindex",
            method: "POST",
            json: payload
        )
    }

    func attachMaterialAnswers(
        materialId: String,
        data: Data,
        filename: String,
        mimeType: String = "application/pdf"
    ) async throws -> MaterialItem {
        let boundary = "Boundary-\(UUID().uuidString)"
        var body = Data()
        func append(_ text: String) { body.append(Data(text.utf8)) }
        append("--\(boundary)\r\n")
        append(
            "Content-Disposition: form-data; name=\"file\"; filename=\"\(filename)\"\r\n"
        )
        append("Content-Type: \(mimeType)\r\n\r\n")
        body.append(data)
        append("\r\n--\(boundary)--\r\n")
        var request = URLRequest(url: try url("/api/materials/\(materialId)/answers"))
        request.httpMethod = "POST"
        request.timeoutInterval = 300
        request.setValue(
            "multipart/form-data; boundary=\(boundary)",
            forHTTPHeaderField: "Content-Type"
        )
        request.httpBody = body
        let (responseData, response) = try await URLSession.shared.data(for: request)
        try check(response, data: responseData)
        return try decoder.decode(MaterialItem.self, from: responseData)
    }

    func deleteMaterial(id: String) async throws {
        struct Response: Decodable { let ok: Bool }
        let _: Response = try await perform(
            "/api/materials/\(id)",
            method: "DELETE",
            retryNetwork: true
        )
    }

    func seedSample() async throws -> MaterialItem {
        try await send(
            "/api/materials/seed-sample",
            method: "POST",
            json: [:]
        )
    }

    func searchMaterials(
        query: String,
        topK: Int = 8
    ) async throws -> SearchResponse {
        try await send(
            "/api/search",
            method: "POST",
            json: [
                "query": query,
                "subject": "",
                "module": "",
                "top_k": topK,
            ]
        )
    }

    func knowledgeTree() async throws -> [KnowledgeNode] {
        try await get("/api/knowledge/tree")
    }

    func knowledgeCard(kpId: String) async throws -> KnowledgeCardDetail {
        try await get("/api/knowledge/cards/\(kpId)")
    }

    func knowledgeUnits(
        status: String? = nil,
        materialId: String? = nil,
        hasProposal: Bool = false
    ) async throws -> [KnowledgeUnitItem] {
        var query = ["limit": "300"]
        if let status, !status.isEmpty { query["status"] = status }
        if let materialId, !materialId.isEmpty { query["material_id"] = materialId }
        if hasProposal { query["has_proposal"] = "true" }
        return try await get("/api/knowledge/units", query: query)
    }

    func favoriteKnowledge(
        query keyword: String = "",
        limit: Int = 300
    ) async throws -> [FavoriteKnowledgeItem] {
        var query = ["user_id": userId, "limit": String(limit)]
        if !keyword.isEmpty { query["query"] = keyword }
        return try await get("/api/knowledge/favorites", query: query)
    }

    func createFavoriteKnowledge(
        content: String,
        title: String = "",
        source: String = "chat",
        author: String = "",
        sessionId: String = "",
        messageId: String = ""
    ) async throws -> FavoriteKnowledgeItem {
        try await sendRetry(
            "/api/knowledge/favorites",
            method: "POST",
            json: [
                "user_id": userId,
                "title": title,
                "content": content,
                "source": source,
                "author": author,
                "session_id": sessionId,
                "message_id": messageId,
            ]
        )
    }

    func deleteFavoriteKnowledge(id: String) async throws {
        struct Response: Decodable { let ok: Bool }
        let _: Response = try await perform(
            "/api/knowledge/favorites/\(id)",
            method: "DELETE",
            query: ["user_id": userId],
            retryNetwork: true
        )
    }

    func createKnowledgeUnit(
        title: String,
        summary: String,
        definition: String = "",
        steps: [String],
        pitfalls: [String],
        variants: [String],
        knowledgePointName: String
    ) async throws -> KnowledgeUnitItem {
        try await send(
            "/api/knowledge/units",
            method: "POST",
            json: [
                "title": title,
                "summary": summary,
                "definition": definition,
                "steps": steps,
                "pitfalls": pitfalls,
                "variants": variants,
                "knowledge_point_name": knowledgePointName,
            ]
        )
    }

    func updateKnowledgeUnitStatus(id: String, status: String) async throws -> KnowledgeUnitItem {
        try await send(
            "/api/knowledge/units/\(id)",
            method: "PATCH",
            json: ["status": status]
        )
    }

    func updateKnowledgeUnit(
        id: String,
        title: String?,
        summary: String?
    ) async throws -> KnowledgeUnitItem {
        var payload: [String: Any] = [:]
        if let title { payload["title"] = title }
        if let summary { payload["summary"] = summary }
        return try await send(
            "/api/knowledge/units/\(id)",
            method: "PATCH",
            json: payload
        )
    }

    func generateKnowledgePresentation(
        id: String
    ) async throws -> KnowledgePresentationResponse {
        let body = try JSONSerialization.data(withJSONObject: [:])
        return try await perform(
            "/api/knowledge/units/\(id)/presentation",
            method: "POST",
            body: body,
            timeout: 300
        )
    }

    nonisolated func knowledgePresentationURL(id: String) -> URL? {
        URL(string: baseURLString + "/api/knowledge/units/\(id)/presentation.html")
    }

    func createPointFromUnit(id: String) async throws -> CreatePointResponse {
        try await send(
            "/api/knowledge/units/\(id)/create-point",
            method: "POST",
            json: [:]
        )
    }

    func skills(status: String? = nil) async throws -> [SkillItem] {
        var query = ["limit": "300"]
        if let status, !status.isEmpty { query["status"] = status }
        return try await get("/api/knowledge/skills", query: query)
    }

    func updateSkillStatus(id: String, status: String) async throws -> SkillItem {
        try await send(
            "/api/knowledge/skills/\(id)",
            method: "PATCH",
            json: ["status": status]
        )
    }

    func updateSkill(
        id: String,
        name: String? = nil,
        summary: String? = nil,
        subject: String? = nil,
        module: String? = nil
    ) async throws -> SkillItem {
        var payload: [String: Any] = [:]
        if let name { payload["name"] = name }
        if let summary { payload["summary"] = summary }
        if let subject { payload["subject"] = subject }
        if let module { payload["module"] = module }
        return try await send(
            "/api/knowledge/skills/\(id)",
            method: "PATCH",
            json: payload
        )
    }

    func deleteSkill(id: String) async throws {
        struct Response: Decodable { let status: String }
        let _: Response = try await perform(
            "/api/knowledge/skills/\(id)",
            method: "DELETE",
            retryNetwork: true
        )
    }

    func extractMaterialUnits(materialId: String) async throws -> ExtractJobAccepted {
        try await send(
            "/api/knowledge/extract/\(materialId)",
            method: "POST",
            json: [:]
        )
    }

    func knowledgeExtractJob(id: String) async throws -> KnowledgeExtractJobState {
        try await get("/api/knowledge/extract/jobs/\(id)")
    }

    func skillMap(origin: String? = nil) async throws -> SkillMapResponse {
        var query = ["user_id": userId]
        if let origin, !origin.isEmpty {
            query["origin"] = origin
        }
        return try await get("/api/knowledge/skill-map", query: query)
    }

    func skillDetail(id: String) async throws -> SkillDetailResponse {
        try await get("/api/knowledge/skills/\(id)")
    }

    nonisolated func frameURL(_ path: String) -> URL? {
        guard !path.isEmpty else { return nil }
        return URL(string: baseURLString + path)
    }

    func uploadMaterial(
        data: Data,
        filename: String,
        mimeType: String,
        answerData: Data? = nil,
        answerFilename: String? = nil,
        answerMimeType: String? = nil,
        extractQuestions: Bool = true,
        pdfMode: String = "auto",
        ocrEngine: String = "deepseek",
        paperBook: Bool = false
    ) async throws -> MaterialItem {
        let boundary = "Boundary-\(UUID().uuidString)"
        var request = URLRequest(url: try url("/api/materials/upload"))
        request.httpMethod = "POST"
        request.timeoutInterval = 300
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")

        var body = Data()
        body.append("--\(boundary)\r\n".data(using: .utf8)!)
        body.append(
            "Content-Disposition: form-data; name=\"file\"; filename=\"\(filename)\"\r\n"
                .data(using: .utf8)!
        )
        body.append("Content-Type: \(mimeType)\r\n\r\n".data(using: .utf8)!)
        body.append(data)
        body.append("\r\n".data(using: .utf8)!)

        body.append("--\(boundary)\r\n".data(using: .utf8)!)
        body.append(
            "Content-Disposition: form-data; name=\"extract_questions\"\r\n\r\n"
                .data(using: .utf8)!
        )
        body.append((answerData == nil && extractQuestions ? "true" : "false").data(using: .utf8)!)
        body.append("\r\n--\(boundary)\r\n".data(using: .utf8)!)
        body.append(
            "Content-Disposition: form-data; name=\"pdf_mode\"\r\n\r\n"
                .data(using: .utf8)!
        )
        body.append(pdfMode.data(using: .utf8)!)
        body.append("\r\n--\(boundary)\r\n".data(using: .utf8)!)
        body.append(
            "Content-Disposition: form-data; name=\"ocr_engine\"\r\n\r\n"
                .data(using: .utf8)!
        )
        body.append(ocrEngine.data(using: .utf8)!)
        body.append("\r\n--\(boundary)\r\n".data(using: .utf8)!)
        body.append(
            "Content-Disposition: form-data; name=\"paper_book\"\r\n\r\n"
                .data(using: .utf8)!
        )
        body.append((paperBook ? "true" : "false").data(using: .utf8)!)
        body.append("\r\n".data(using: .utf8)!)

        if let answerData, let answerFilename {
            let mime = answerMimeType ?? "application/pdf"
            body.append("--\(boundary)\r\n".data(using: .utf8)!)
            body.append(
                "Content-Disposition: form-data; name=\"answer_file\"; filename=\"\(answerFilename)\"\r\n"
                    .data(using: .utf8)!
            )
            body.append("Content-Type: \(mime)\r\n\r\n".data(using: .utf8)!)
            body.append(answerData)
            body.append("\r\n".data(using: .utf8)!)
        }

        body.append("--\(boundary)--\r\n".data(using: .utf8)!)
        request.httpBody = body

        let (responseData, response) = try await URLSession.shared.data(for: request)
        try check(response, data: responseData)
        return try decoder.decode(MaterialItem.self, from: responseData)
    }

    func importURL(
        _ value: String,
        extractQuestions: Bool = true,
        pdfMode: String = "auto",
        ocrEngine: String = "deepseek"
    ) async throws -> MaterialItem {
        try await send(
            "/api/materials/import-url",
            method: "POST",
            json: [
                "url": value,
                "extract_questions": extractQuestions,
                "pdf_mode": pdfMode,
                "ocr_engine": ocrEngine,
            ]
        )
    }

    // MARK: - 技能来源

    func skillSources() async throws -> SkillSourceList {
        try await get("/api/knowledge/skill-sources")
    }

    func importSkillPack(
        repo: String,
        useBuiltin: Bool,
        sourceKey: String? = nil
    ) async throws -> SkillSourceImport {
        var payload: [String: Any] = [:]
        if useBuiltin {
            payload["use_builtin"] = true
            payload["source_key"] = "huasheng13"
        } else {
            payload["repo"] = repo
            if let sourceKey, !sourceKey.isEmpty {
                payload["source_key"] = sourceKey
            }
        }
        return try await send(
            "/api/knowledge/skill-sources/import",
            method: "POST",
            json: payload
        )
    }

    // MARK: - 周报与通知

    func weeklyReport() async throws -> WeeklyReport {
        try await get("/api/analytics/weekly-report", query: ["user_id": userId])
    }

    func notifications(limit: Int = 20) async throws -> NotificationList {
        try await get(
            "/api/notifications",
            query: ["user_id": userId, "limit": String(limit)]
        )
    }

    func markAllNotificationsRead() async throws {
        struct Response: Decodable { let ok: Bool }
        let _: Response = try await send(
            "/api/notifications/read-all",
            method: "POST",
            query: ["user_id": userId],
            json: [:]
        )
    }

    func markNotificationRead(id: String) async throws {
        struct Response: Decodable { let id: String }
        let _: Response = try await send(
            "/api/notifications/\(id)/read",
            method: "PATCH",
            query: ["user_id": userId],
            json: [:]
        )
    }

    // MARK: - 题目抽取任务

    func extractQuestions(materialId: String, force: Bool = false) async throws -> ExtractJobAccepted {
        try await send(
            "/api/questions/extract/\(materialId)",
            method: "POST",
            query: force ? ["force": "true"] : [:],
            json: [:]
        )
    }

    func extractJob(id: String) async throws -> ExtractJobState {
        try await get("/api/questions/extract/jobs/\(id)")
    }

    // MARK: - 继续作答

    func attemptState(attemptId: String) async throws -> AttemptStart {
        try await get("/api/attempts/\(attemptId)")
    }

    // MARK: - 纸质试卷批改

    func papers() async throws -> [PaperSummaryModel] {
        try await get(
            "/api/paper-gradings",
            query: ["user_id": userId]
        )
    }

    func deletePaper(id: String) async throws {
        struct Response: Decodable { let ok: Bool }
        let _: Response = try await perform(
            "/api/paper-gradings/\(id)",
            method: "DELETE",
            query: ["user_id": userId],
            retryNetwork: true
        )
    }

    func paper(id: String) async throws -> PaperDetailModel {
        try await get(
            "/api/paper-gradings/\(id)",
            query: ["user_id": userId]
        )
    }

    func createPaper(
        title: String,
        subject: String,
        module: String,
        durationMinutes: Int,
        clientToken: String = ""
    ) async throws -> PaperDetailModel {
        try await withNetworkRetry {
            try await send(
                "/api/paper-gradings",
                method: "POST",
                json: [
                    "user_id": userId,
                    "client_token": clientToken,
                    "title": title,
                    "subject": subject,
                    "module": module,
                    "duration_minutes": durationMinutes,
                ]
            )
        }
    }

    func uploadPaperPage(
        paperId: String,
        data: Data,
        filename: String,
        mimeType: String,
        orderIndex: Int
    ) async throws -> PaperPageModel {
        let boundary = "Boundary-\(UUID().uuidString)"
        var body = Data()
        func append(_ text: String) {
            body.append(Data(text.utf8))
        }
        append("--\(boundary)\r\n")
        append("Content-Disposition: form-data; name=\"order_index\"\r\n\r\n")
        append("\(orderIndex)\r\n")
        append("--\(boundary)\r\n")
        append(
            "Content-Disposition: form-data; name=\"file\"; "
                + "filename=\"\(filename)\"\r\n"
        )
        append("Content-Type: \(mimeType)\r\n\r\n")
        body.append(data)
        append("\r\n--\(boundary)--\r\n")

        var request = URLRequest(
            url: try url(
                "/api/paper-gradings/\(paperId)/pages",
                query: ["user_id": userId]
            )
        )
        request.httpMethod = "POST"
        request.timeoutInterval = 300
        request.setValue(
            "multipart/form-data; boundary=\(boundary)",
            forHTTPHeaderField: "Content-Type"
        )
        request.httpBody = body
        return try await withNetworkRetry {
            let (responseData, response) = try await URLSession.shared.data(for: request)
            try check(response, data: responseData)
            do {
                return try decoder.decode(PaperPageModel.self, from: responseData)
            } catch {
                throw APIError.message("返回数据无法解析：\(error.localizedDescription)")
            }
        }
    }

    func processPaper(id: String) async throws {
        struct Response: Decodable { let ok: Bool? }
        try await withNetworkRetry {
            let _: Response = try await send(
                "/api/paper-gradings/\(id)/process",
                method: "POST",
                query: ["user_id": userId],
                json: [:]
            )
        }
    }

    func retryPaperPage(paperId: String, pageId: String) async throws {
        struct Response: Decodable { let ok: Bool? }
        let _: Response = try await sendRetry(
            "/api/paper-gradings/\(paperId)/pages/\(pageId)/retry",
            method: "POST",
            query: ["user_id": userId],
            json: [:]
        )
    }

    func updatePaperQuestion(
        paperId: String,
        questionId: String,
        payload: [String: Any]
    ) async throws -> PaperQuestionModel {
        try await sendRetry(
            "/api/paper-gradings/\(paperId)/questions/\(questionId)",
            method: "PATCH",
            query: ["user_id": userId],
            json: payload
        )
    }

    func commitPaper(id: String) async throws {
        struct Response: Decodable { let ok: Bool? }
        let _: Response = try await sendRetry(
            "/api/paper-gradings/\(id)/commit",
            method: "POST",
            query: ["user_id": userId],
            json: [:]
        )
    }
}
