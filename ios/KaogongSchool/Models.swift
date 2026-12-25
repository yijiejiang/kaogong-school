import Foundation

struct SettingsBundle: Decodable {
    struct RoleConfig: Decodable {
        var model: String
        var temperature: Double
        var maxTokens: Int
        var topP: Double
        var apiBase: String
        var apiKey: String
        var apiKeySet: Bool

        enum CodingKeys: String, CodingKey {
            case model
            case temperature
            case maxTokens = "max_tokens"
            case topP = "top_p"
            case apiBase = "api_base"
            case apiKey = "api_key"
            case apiKeySet = "api_key_set"
        }
    }

    struct LLM: Decodable {
        let apiBase: String
        let apiKey: String
        let apiKeySet: Bool
        let defaultModel: String
        let embeddingModel: String
        let embeddingApiBase: String
        let embeddingApiKey: String
        let embeddingApiKeySet: Bool
        let asrModel: String
        let asrApiBase: String
        let asrApiKey: String
        let asrApiKeySet: Bool
        let visionModel: String
        let visionApiBase: String
        let visionApiKey: String
        let visionApiKeySet: Bool
        let deepseekApiBase: String
        let deepseekApiKey: String
        let deepseekApiKeySet: Bool
        let dshApiBase: String
        let dshApiKey: String
        let dshApiKeySet: Bool
        let dshModel: String
        let inputPricePerM: Double
        let outputPricePerM: Double
        let roles: [String: RoleConfig]

        enum CodingKeys: String, CodingKey {
            case apiBase = "api_base"
            case apiKey = "api_key"
            case apiKeySet = "api_key_set"
            case defaultModel = "default_model"
            case embeddingModel = "embedding_model"
            case embeddingApiBase = "embedding_api_base"
            case embeddingApiKey = "embedding_api_key"
            case embeddingApiKeySet = "embedding_api_key_set"
            case asrModel = "asr_model"
            case asrApiBase = "asr_api_base"
            case asrApiKey = "asr_api_key"
            case asrApiKeySet = "asr_api_key_set"
            case visionModel = "vision_model"
            case visionApiBase = "vision_api_base"
            case visionApiKey = "vision_api_key"
            case visionApiKeySet = "vision_api_key_set"
            case deepseekApiBase = "deepseek_api_base"
            case deepseekApiKey = "deepseek_api_key"
            case deepseekApiKeySet = "deepseek_api_key_set"
            case dshApiBase = "dsh_api_base"
            case dshApiKey = "dsh_api_key"
            case dshApiKeySet = "dsh_api_key_set"
            case dshModel = "dsh_model"
            case inputPricePerM = "input_price_per_m"
            case outputPricePerM = "output_price_per_m"
            case roles
        }
    }

    struct Profile: Codable {
        var name: String
        var targetExam: String
        var examDate: String
        var dailyMinutes: Int

        enum CodingKeys: String, CodingKey {
            case name
            case targetExam = "target_exam"
            case examDate = "exam_date"
            case dailyMinutes = "daily_minutes"
        }
    }

    struct Server: Decodable {
        let llmConfigured: Bool
        let database: String
        let appVersion: String
        let mockMode: Bool

        enum CodingKeys: String, CodingKey {
            case llmConfigured = "llm_configured"
            case database
            case appVersion = "app_version"
            case mockMode = "mock_mode"
        }
    }

    struct Chat: Decodable {
        let singleAssistant: Bool

        enum CodingKeys: String, CodingKey {
            case singleAssistant = "single_assistant"
        }
    }

    let llm: LLM
    let profile: Profile
    let server: Server
    let chat: Chat?
}

struct SettingsPayload: Encodable {
    struct LLMPayload: Encodable {
        let apiBase: String
        let apiKey: String
        let defaultModel: String
        let embeddingModel: String
        let embeddingApiBase: String
        let embeddingApiKey: String
        let asrModel: String
        let asrApiBase: String
        let asrApiKey: String
        let visionModel: String
        let visionApiBase: String
        let visionApiKey: String
        let deepseekApiBase: String
        let deepseekApiKey: String
        let dshApiBase: String
        let dshApiKey: String
        let dshModel: String
        let inputPricePerM: Double
        let outputPricePerM: Double
        let roles: [String: RolePayload]

        enum CodingKeys: String, CodingKey {
            case apiBase = "api_base"
            case apiKey = "api_key"
            case defaultModel = "default_model"
            case embeddingModel = "embedding_model"
            case embeddingApiBase = "embedding_api_base"
            case embeddingApiKey = "embedding_api_key"
            case asrModel = "asr_model"
            case asrApiBase = "asr_api_base"
            case asrApiKey = "asr_api_key"
            case visionModel = "vision_model"
            case visionApiBase = "vision_api_base"
            case visionApiKey = "vision_api_key"
            case deepseekApiBase = "deepseek_api_base"
            case deepseekApiKey = "deepseek_api_key"
            case dshApiBase = "dsh_api_base"
            case dshApiKey = "dsh_api_key"
            case dshModel = "dsh_model"
            case inputPricePerM = "input_price_per_m"
            case outputPricePerM = "output_price_per_m"
            case roles
        }
    }

    struct RolePayload: Encodable {
        let model: String
        let temperature: Double
        let maxTokens: Int
        let topP: Double
        let apiBase: String
        let apiKey: String
        let clearApiKey: Bool

        enum CodingKeys: String, CodingKey {
            case model
            case temperature
            case maxTokens = "max_tokens"
            case topP = "top_p"
            case apiBase = "api_base"
            case apiKey = "api_key"
            case clearApiKey = "clear_api_key"
        }
    }

    let llm: LLMPayload
    let profile: SettingsBundle.Profile
}

struct SessionSummary: Decodable, Identifiable {
    let id: String
    let title: String
    let pinned: Bool
    let archived: Bool

    enum CodingKeys: String, CodingKey {
        case id
        case title
        case pinned
        case archived
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(String.self, forKey: .id)
        title = (try? container.decode(String.self, forKey: .title)) ?? "新会话"
        pinned = (try? container.decode(Bool.self, forKey: .pinned)) ?? false
        archived = (try? container.decode(Bool.self, forKey: .archived)) ?? false
    }
}

struct TraceStep: Identifiable, Equatable {
    enum Kind: String {
        case transfer
        case tool
        case thinking
    }

    enum Status: String {
        case running
        case done
        case error
    }

    let id: String
    let kind: Kind
    var name: String = ""
    var detail: String = ""
    var summary: String = ""
    var status: Status = .running
    var from: String = ""
    var to: String = ""
}

struct ChatQuote: Codable, Equatable {
    var messageId: String = ""
    var author: String = ""
    var excerpt: String = ""

    enum CodingKeys: String, CodingKey {
        case messageId = "message_id"
        case author
        case excerpt
    }
}

struct ChatMessage: Identifiable, Equatable {
    enum Role: String {
        case user
        case assistant
        case system
        case trace
    }

    var id = UUID().uuidString
    var role: Role
    var author: String
    var content: String
    var streaming = false
    var ui: UIComponent?
    var quote: ChatQuote?
    var trace: [TraceStep] = []
}

struct ChatEvent: Decodable {
    let type: String
    let text: String?
    let author: String?
    let sessionId: String?
    let from: String?
    let to: String?
    let name: String?
    let detail: String?
    let callId: String?
    let status: String?
    let summary: String?
    let message: String?
    let component: UIComponent?

    enum CodingKeys: String, CodingKey {
        case type
        case text
        case author
        case sessionId = "session_id"
        case from
        case to
        case name
        case detail
        case callId = "call_id"
        case status
        case summary
        case message
        case component
    }
}

struct UIComponent: Decodable, Equatable {
    let type: String
    let title: String?
    let subtitle: String?
    let examId: String?
    let questions: Int?
    let durationMinutes: Int?
    let aiGenerated: Int?
    let warning: String?

    enum CodingKeys: String, CodingKey {
        case type
        case title
        case subtitle
        case examId = "exam_id"
        case questions
        case durationMinutes = "duration_minutes"
        case aiGenerated = "ai_generated"
        case warning
    }
}

struct ExamSummary: Decodable, Identifiable, Hashable {
    let id: String
    let title: String
    let subject: String
    let module: String
    let questionCount: Int
    let durationMinutes: Int
    let difficulty: String
    let aiGenerated: Int?
    let warning: String?
    let source: String?
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case id
        case title
        case subject
        case module
        case questionCount = "question_count"
        case durationMinutes = "duration_minutes"
        case difficulty
        case aiGenerated = "ai_generated"
        case warning
        case source
        case createdAt = "created_at"
    }
}

struct ExamOption: Decodable, Identifiable, Equatable {
    let key: String
    let text: String

    var id: String { key }
}

struct ExamQuestion: Decodable, Identifiable {
    let id: String
    let orderIndex: Int
    let type: String
    let stem: String
    let options: [ExamOption]
    let score: Double
    let knowledgePointName: String
    let imageURL: String?
    let materialImages: [String]?
    let contextText: String?
    let contextReview: String?
    let sourcePages: [Int]?
    let materialId: String?
    let questionNo: Int?
    let useOriginalPdf: Bool?
    let suggestedPdfPage: Int?

    enum CodingKeys: String, CodingKey {
        case id
        case orderIndex = "order_index"
        case type
        case stem
        case options
        case score
        case knowledgePointName = "knowledge_point_name"
        case imageURL = "image_url"
        case materialImages = "material_images"
        case contextText = "context_text"
        case contextReview = "context_review"
        case sourcePages = "source_pages"
        case materialId = "material_id"
        case questionNo = "question_no"
        case useOriginalPdf = "use_original_pdf"
        case suggestedPdfPage = "suggested_pdf_page"
    }
}

struct ExamSourcePdf: Decodable {
    let materialId: String
    let startPage: Int
    let endPage: Int
    let pdfURL: String?

    enum CodingKeys: String, CodingKey {
        case materialId = "material_id"
        case startPage = "start_page"
        case endPage = "end_page"
        case pdfURL = "pdf_url"
    }
}

struct ExamTake: Decodable {
    let id: String
    let title: String
    let durationMinutes: Int
    let source: String?
    let warning: String?
    let questions: [ExamQuestion]
    let sourcePdf: ExamSourcePdf?

    enum CodingKeys: String, CodingKey {
        case id
        case title
        case durationMinutes = "duration_minutes"
        case source
        case warning
        case questions
        case sourcePdf = "source_pdf"
    }
}

struct AttemptStart: Decodable {
    let attemptId: String
    let remainingSeconds: Int
    let remainingMilliseconds: Int?
    let timerPaused: Bool?
    let exam: ExamTake
    let answers: [String: JSONValue]

    enum CodingKeys: String, CodingKey {
        case attemptId = "attempt_id"
        case remainingSeconds = "remaining_seconds"
        case remainingMilliseconds = "remaining_milliseconds"
        case timerPaused = "timer_paused"
        case exam
        case answers
    }
}

enum ExamAttemptState: Decodable {
    case inProgress(AttemptStart)
    case submitted(String)

    private enum CodingKeys: String, CodingKey {
        case status
        case attemptId = "attempt_id"
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        if try container.decode(String.self, forKey: .status) == "in_progress" {
            self = .inProgress(try AttemptStart(from: decoder))
        } else {
            self = .submitted(try container.decode(String.self, forKey: .attemptId))
        }
    }
}

struct AttemptTimer: Decodable {
    let paused: Bool
    let remainingMilliseconds: Int

    enum CodingKeys: String, CodingKey {
        case paused = "timer_paused"
        case remainingMilliseconds = "remaining_milliseconds"
    }
}

enum JSONValue: Decodable {
    case string(String)
    case number(Double)
    case bool(Bool)
    case array([JSONValue])
    case object([String: JSONValue])
    case null

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let value = try? container.decode(String.self) {
            self = .string(value)
        } else if let value = try? container.decode(Double.self) {
            self = .number(value)
        } else if let value = try? container.decode(Bool.self) {
            self = .bool(value)
        } else if let value = try? container.decode([JSONValue].self) {
            self = .array(value)
        } else if let value = try? container.decode([String: JSONValue].self) {
            self = .object(value)
        } else {
            self = .null
        }
    }

    var display: String {
        switch self {
        case .string(let value):
            return value.isEmpty ? "未作答" : value
        case .number(let value):
            return value.rounded() == value
                ? String(Int(value)) : String(value)
        case .bool(let value):
            return value ? "是" : "否"
        case .array(let values):
            let text = values.map(\.display).joined(separator: "、")
            return text.isEmpty ? "未作答" : text
        case .object:
            return "已作答"
        case .null:
            return "未作答"
        }
    }

    var keys: [String] {
        switch self {
        case .string(let value):
            return value.isEmpty ? [] : [value]
        case .array(let values):
            return values.flatMap(\.keys)
        default:
            return []
        }
    }
}

struct RubricPoint: Decodable, Identifiable {
    var point: String
    var keywords: [String]?
    var score: Double

    var id: String { point }

    init(point: String, keywords: [String]? = nil, score: Double) {
        self.point = point
        self.keywords = keywords
        self.score = score
    }
}

struct RubricHit: Decodable, Identifiable {
    let point: String
    let evidence: String?

    var id: String { point }
}

struct FeedbackVariant: Decodable, Identifiable {
    let stem: String
    let answer: String?
    let explanation: String?

    var id: String { stem + (answer ?? "") }
}

struct FeedbackSkill: Decodable, Identifiable {
    let id: String
    let name: String
    let summary: String
    let examPatterns: [String]
    let signals: [String]
    let steps: [String]
    let pitfalls: [String]
    let variants: [String]
    let evidence: String?

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case summary
        case examPatterns = "exam_patterns"
        case signals
        case steps
        case pitfalls
        case variants
        case evidence
    }
}

struct OriginalAnswerSource: Decodable {
    let page: Int
    let url: String
    let hasExplanation: Bool

    enum CodingKeys: String, CodingKey {
        case page, url
        case hasExplanation = "has_explanation"
    }
}

struct QuestionFeedback: Decodable, Identifiable {
    let questionId: String
    let orderIndex: Int
    let type: String
    let stem: String
    let options: [ExamOption]
    let userAnswer: JSONValue?
    let correctAnswer: JSONValue?
    let isCorrect: Bool?
    let score: Double
    let maxScore: Double
    let originalAnswerSource: OriginalAnswerSource?
    let explanation: String
    let imageURL: String?
    let materialImages: [String]?
    let contextText: String?
    let contextReview: String?
    let sourcePages: [Int]?
    let materialId: String?
    let questionNo: Int?
    let knowledgePointId: String
    let knowledgePointName: String
    let rubric: [RubricPoint]
    let hitPoints: [RubricHit]
    let missedPoints: [String]
    let comment: String
    let variants: [FeedbackVariant]
    let skills: [FeedbackSkill]?
    let review: MistakeReview?
    let useOriginalPDF: Bool?

    var id: String { questionId }

    enum CodingKeys: String, CodingKey {
        case questionId = "question_id"
        case orderIndex = "order_index"
        case type
        case stem
        case options
        case userAnswer = "user_answer"
        case correctAnswer = "correct_answer"
        case isCorrect = "is_correct"
        case score
        case maxScore = "max_score"
        case originalAnswerSource = "original_answer_source"
        case explanation
        case imageURL = "image_url"
        case materialImages = "material_images"
        case contextText = "context_text"
        case contextReview = "context_review"
        case sourcePages = "source_pages"
        case materialId = "material_id"
        case questionNo = "question_no"
        case knowledgePointId = "knowledge_point_id"
        case knowledgePointName = "knowledge_point_name"
        case rubric
        case hitPoints = "hit_points"
        case missedPoints = "missed_points"
        case comment
        case variants
        case skills
        case review
        case useOriginalPDF = "use_original_pdf"
    }
}

struct MistakeReview: Decodable {
    struct MaterialPage: Decodable, Identifiable {
        let page: Int
        let url: String
        var id: Int { page }
    }

    let status: String
    let explanation: String?
    let choiceNote: String?
    let message: String?
    let sourcePage: Int?
    let sourceURL: String?
    let sourcePdfURL: String?
    let sourcePageVerified: Bool?
    let materialPages: [MaterialPage]?
    let variants: [FeedbackVariant]?
    let skills: [FeedbackSkill]?
    let skillMessage: String?
    let sourceEvidence: [String]?
    let sourceStem: String?
    let sourceOptions: [ExamOption]?
    let draftExplanation: String?
    let transcriptVerified: Bool?

    enum CodingKeys: String, CodingKey {
        case status, explanation, message, variants, skills
        case skillMessage = "skill_message"
        case sourceEvidence = "source_evidence"
        case sourceStem = "source_stem"
        case sourceOptions = "source_options"
        case draftExplanation = "draft_explanation"
        case transcriptVerified = "transcript_verified"
        case choiceNote = "choice_note"
        case sourcePage = "source_page"
        case sourceURL = "source_url"
        case sourcePdfURL = "source_pdf_url"
        case sourcePageVerified = "source_page_verified"
        case materialPages = "material_pages"
    }
}

struct ExamMistake: Decodable, Identifiable {
    let questionId: String
    let attemptId: String
    let examTitle: String
    let questionNo: Int?
    let stem: String
    let userAnswer: JSONValue?
    let correctAnswer: JSONValue?
    let timesWrong: Int
    let reviewStatus: String
    let skillNames: [String]?

    var id: String { questionId }

    enum CodingKeys: String, CodingKey {
        case stem
        case questionId = "question_id"
        case attemptId = "attempt_id"
        case examTitle = "exam_title"
        case questionNo = "question_no"
        case userAnswer = "user_answer"
        case correctAnswer = "correct_answer"
        case timesWrong = "times_wrong"
        case reviewStatus = "review_status"
        case skillNames = "skill_names"
    }
}

struct MasteryChange: Decodable, Identifiable {
    let knowledgePointId: String
    let knowledgePointName: String
    let before: Double
    let after: Double
    let attempts: Int

    var id: String { knowledgePointId }

    enum CodingKeys: String, CodingKey {
        case knowledgePointId = "knowledge_point_id"
        case knowledgePointName = "knowledge_point_name"
        case before
        case after
        case attempts
    }
}

struct SkillChange: Decodable, Identifiable {
    let skillId: String
    let skillName: String
    let before: Double
    let after: Double
    let attempts: Int

    var id: String { skillId }

    enum CodingKeys: String, CodingKey {
        case skillId = "skill_id"
        case skillName = "skill_name"
        case before
        case after
        case attempts
    }
}

struct AttemptReport: Decodable {
    let attemptId: String
    let examId: String
    let examTitle: String
    let score: Double
    let totalScore: Double
    let percentage: Double
    let submittedAt: String?
    let questions: [QuestionFeedback]
    let masteryChanges: [MasteryChange]
    let skillChanges: [SkillChange]?
    let errorBookAdded: Int
    let summary: String

    enum CodingKeys: String, CodingKey {
        case attemptId = "attempt_id"
        case examId = "exam_id"
        case examTitle = "exam_title"
        case score
        case totalScore = "total_score"
        case percentage
        case submittedAt = "submitted_at"
        case questions
        case masteryChanges = "mastery_changes"
        case skillChanges = "skill_changes"
        case errorBookAdded = "error_book_added"
        case summary
    }
}

struct AttemptSummary: Decodable, Identifiable {
    let id: String
    let examId: String
    let examTitle: String
    let status: String
    let score: Double
    let totalScore: Double
    let startedAt: String
    let submittedAt: String?

    enum CodingKeys: String, CodingKey {
        case id
        case examId = "exam_id"
        case examTitle = "exam_title"
        case status
        case score
        case totalScore = "total_score"
        case startedAt = "started_at"
        case submittedAt = "submitted_at"
    }
}

struct AnalyticsOverview: Decodable {
    struct Profile: Decodable {
        let name: String
        let targetExam: String
        let examDate: String
        let dailyMinutes: Int

        enum CodingKeys: String, CodingKey {
            case name
            case targetExam = "target_exam"
            case examDate = "exam_date"
            case dailyMinutes = "daily_minutes"
        }
    }

    struct Alert: Decodable, Identifiable {
        let level: String
        let text: String
        var id: String { "\(level)|\(text)" }
    }

    struct Stats: Decodable {
        let gradedAttempts: Int
        let questions: Int
        let accuracy: Double
        let studyMinutes: Int
        let coverage: Double
        let practicedKps: Int
        let totalKps: Int

        enum CodingKeys: String, CodingKey {
            case gradedAttempts = "graded_attempts"
            case questions
            case accuracy
            case studyMinutes = "study_minutes"
            case coverage
            case practicedKps = "practiced_kps"
            case totalKps = "total_kps"
        }
    }

    struct MasteryItem: Decodable, Identifiable {
        let knowledgePointId: String
        let knowledgePointName: String
        let subject: String?
        let module: String
        let level: Int?
        let score: Double?
        let decayedScore: Double?
        let confidence: Double?
        let attempts: Int?
        let correct: Int?
        let dueAt: String?
        let status: String

        var id: String { knowledgePointId }

        enum CodingKeys: String, CodingKey {
            case knowledgePointId = "knowledge_point_id"
            case knowledgePointName = "knowledge_point_name"
            case subject
            case module
            case level
            case score
            case decayedScore = "decayed_score"
            case confidence
            case attempts
            case correct
            case dueAt = "due_at"
            case status
        }
    }

    typealias WeakPoint = MasteryItem

    struct TrendPoint: Decodable, Identifiable {
        let date: String
        let label: String
        let attempts: Int
        let score: Double
        let totalScore: Double
        let accuracy: Double

        var id: String { date }

        enum CodingKeys: String, CodingKey {
            case date
            case label
            case attempts
            case score
            case totalScore = "total_score"
            case accuracy
        }
    }

    struct Module: Decodable, Identifiable {
        let subject: String
        let module: String
        let score: Double?
        let attempts: Int?
        let kpCount: Int?
        let practiced: Int?

        var id: String { subject + module }

        enum CodingKeys: String, CodingKey {
            case subject
            case module
            case score
            case attempts
            case kpCount = "kp_count"
            case practiced
        }
    }

    let profile: Profile?
    let examCountdownDays: Int?
    let stats: Stats
    let alerts: [Alert]?
    let weakPoints: [MasteryItem]
    let modules: [Module]
    let mastery: [MasteryItem]?
    let trend: [TrendPoint]?

    enum CodingKeys: String, CodingKey {
        case profile
        case examCountdownDays = "exam_countdown_days"
        case stats
        case alerts
        case weakPoints = "weak_points"
        case modules
        case mastery
        case trend
    }
}

struct WeekPlan: Decodable {
    struct Task: Decodable, Identifiable {
        let id: String
        let date: String
        let title: String
        let minutes: Int
        let status: String
    }

    let goal: String
    let tasks: [Task]
    let adherence: Adherence

    struct Adherence: Decodable {
        let done: Int
        let total: Int
        let percent: Double
    }
}

struct UsageSummary: Decodable {
    struct Totals: Decodable {
        let requests: Int
        let totalTokens: Int
        let cost: Double
        let monthlyServices: Int

        enum CodingKeys: String, CodingKey {
            case requests
            case totalTokens = "total_tokens"
            case cost
            case monthlyServices = "monthly_services"
        }
    }

    struct Role: Decodable, Identifiable {
        let role: String
        let roleLabel: String
        let totalTokens: Int
        let cost: Double

        var id: String { role }

        enum CodingKeys: String, CodingKey {
            case role
            case roleLabel = "role_label"
            case totalTokens = "total_tokens"
            case cost
        }
    }

    struct Provider: Decodable, Identifiable {
        let provider: String
        let providerLabel: String
        let requests: Int
        let totalTokens: Int
        let cost: Double
        let billingMode: String
        let billingLabel: String

        var id: String { provider }

        enum CodingKeys: String, CodingKey {
            case provider
            case providerLabel = "provider_label"
            case requests
            case totalTokens = "total_tokens"
            case cost
            case billingMode = "billing_mode"
            case billingLabel = "billing_label"
        }
    }

    struct Service: Decodable, Identifiable {
        let service: String
        let label: String
        let units: Double
        let requests: Int
        let cost: Double

        var id: String { service }
    }

    struct Day: Decodable, Identifiable {
        let date: String
        let totalTokens: Int
        let cost: Double

        var id: String { date }

        enum CodingKeys: String, CodingKey {
            case date
            case totalTokens = "total_tokens"
            case cost
        }
    }

    struct Recent: Decodable, Identifiable {
        let id: String
        let roleLabel: String
        let model: String
        let providerLabel: String
        let totalTokens: Int
        let cost: Double
        let billingMode: String
        let createdAt: String

        enum CodingKeys: String, CodingKey {
            case id
            case roleLabel = "role_label"
            case model
            case providerLabel = "provider_label"
            case totalTokens = "total_tokens"
            case cost
            case billingMode = "billing_mode"
            case createdAt = "created_at"
        }
    }

    let totals: Totals
    let byRole: [Role]
    let byProvider: [Provider]?
    let byService: [Service]?
    let daily: [Day]?
    let recent: [Recent]?

    enum CodingKeys: String, CodingKey {
        case totals
        case byRole = "by_role"
        case byProvider = "by_provider"
        case byService = "by_service"
        case daily
        case recent
    }
}

struct MaterialPdfPageModel: Decodable, Identifiable {
    let page: Int
    let status: String
    let method: String
    let warning: String

    var id: Int { page }
}

struct MaterialCoverage: Decodable {
    let total: Int
    let pages: [MaterialPdfPageModel]
    let indexed: Int
    let job: JobModel?
}

struct MaterialItem: Decodable, Identifiable {
    let id: String
    let title: String
    let kind: String
    let status: String
    let subject: String
    let module: String
    let chunkCount: Int
    let error: String
    let filename: String?
    let sourceUrl: String?
    let sizeBytes: Int?
    let embeddingModel: String?
    let docKind: String?
    let answerFilename: String?
    let answerStatus: String?
    let answerSectionCount: Int?
    let detectionStatus: String?
    let pdfPageCount: Int?
    let pdfMode: String?
    let ocrEngine: String?
    let pdfIndexStatus: String?
    let createdAt: String?
    let updatedAt: String?

    enum CodingKeys: String, CodingKey {
        case id
        case title
        case kind
        case status
        case subject
        case module
        case chunkCount = "chunk_count"
        case error
        case filename
        case sourceUrl = "source_url"
        case sizeBytes = "size_bytes"
        case embeddingModel = "embedding_model"
        case docKind = "doc_kind"
        case answerFilename = "answer_filename"
        case answerStatus = "answer_status"
        case answerSectionCount = "answer_section_count"
        case detectionStatus = "detection_status"
        case pdfPageCount = "pdf_page_count"
        case pdfMode = "pdf_mode"
        case ocrEngine = "ocr_engine"
        case pdfIndexStatus = "pdf_index_status"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
    }
}

struct PaperSetReviewItem: Decodable, Identifiable, Hashable {
    let questionNo: Int
    let reason: String
    let suggestedPage: Int?
    var id: Int { questionNo }

    enum CodingKeys: String, CodingKey {
        case questionNo = "question_no"
        case reason
        case suggestedPage = "suggested_page"
    }
}

struct PaperSetModel: Decodable, Identifiable, Hashable {
    let id: String
    let materialId: String
    let materialTitle: String?
    let title: String
    let orderIndex: Int
    let printedStartPage: Int
    let startPage: Int
    let endPage: Int
    let expectedCount: Int
    let questionCount: Int
    let answerCount: Int
    let needsRevalidation: Bool?
    let reviewItems: [PaperSetReviewItem]?
    let answerReviewItems: [PaperSetReviewItem]?
    let status: String
    let examId: String
    let durationMinutes: Int
    let error: String
    let answers: [String: String]?

    enum CodingKeys: String, CodingKey {
        case id
        case materialId = "material_id"
        case materialTitle = "material_title"
        case title
        case orderIndex = "order_index"
        case printedStartPage = "printed_start_page"
        case startPage = "start_page"
        case endPage = "end_page"
        case expectedCount = "expected_count"
        case questionCount = "question_count"
        case answerCount = "answer_count"
        case needsRevalidation = "needs_revalidation"
        case reviewItems = "review_items"
        case answerReviewItems = "answer_review_items"
        case status
        case examId = "exam_id"
        case durationMinutes = "duration_minutes"
        case error
        case answers
    }
}

struct JobModel: Decodable {
    let id: String
    let status: String
    let progress: Double
    let message: String
    let error: String
}

struct ChunkLabel: Decodable, Identifiable {
    let knowledgePointId: String
    let knowledgePointName: String
    let subject: String
    let module: String
    let score: Double
    let confidence: Double
    let tags: [String]

    var id: String { knowledgePointId }

    enum CodingKeys: String, CodingKey {
        case knowledgePointId = "knowledge_point_id"
        case knowledgePointName = "knowledge_point_name"
        case subject
        case module
        case score
        case confidence
        case tags
    }
}

struct MaterialChunk: Decodable, Identifiable {
    let id: String
    let chunkIndex: Int
    let content: String
    let page: Int?
    let timeStart: Double?
    let timeEnd: Double?
    let frameURL: String
    let pageImageURL: String?
    let figureURLs: [String]?
    let heading: String
    let headingPath: String
    let chunkType: String
    let subject: String
    let module: String
    let knowledgePointId: String
    let knowledgePointName: String
    let tags: [String]
    let labels: [ChunkLabel]

    enum CodingKeys: String, CodingKey {
        case id
        case chunkIndex = "chunk_index"
        case content
        case page
        case timeStart = "time_start"
        case timeEnd = "time_end"
        case frameURL = "frame_url"
        case pageImageURL = "page_image_url"
        case figureURLs = "figure_urls"
        case heading
        case headingPath = "heading_path"
        case chunkType = "chunk_type"
        case subject
        case module
        case knowledgePointId = "knowledge_point_id"
        case knowledgePointName = "knowledge_point_name"
        case tags
        case labels
    }
}

struct MaterialDetail: Decodable {
    let material: MaterialItem
    let chunks: [MaterialChunk]
}

struct SearchHit: Decodable, Identifiable {
    let chunkId: String
    let materialId: String
    let materialTitle: String
    let page: Int?
    let timeStart: Double?
    let timeEnd: Double?
    let frameURL: String
    let heading: String
    let content: String
    let score: Double
    let subject: String
    let module: String
    let knowledgePointId: String
    let knowledgePointName: String
    let tags: [String]

    var id: String { chunkId }

    enum CodingKeys: String, CodingKey {
        case chunkId = "chunk_id"
        case materialId = "material_id"
        case materialTitle = "material_title"
        case page
        case timeStart = "time_start"
        case timeEnd = "time_end"
        case frameURL = "frame_url"
        case heading
        case content
        case score
        case subject
        case module
        case knowledgePointId = "knowledge_point_id"
        case knowledgePointName = "knowledge_point_name"
        case tags
    }
}

struct KnowledgeCardHit: Decodable, Identifiable {
    let kpId: String
    let title: String
    let summary: String
    let methods: String
    let traps: String

    var id: String { kpId }

    enum CodingKeys: String, CodingKey {
        case kpId = "kp_id"
        case title
        case summary
        case methods
        case traps
    }
}

struct SearchResponse: Decodable {
    let query: String
    let results: [SearchHit]
    let cards: [KnowledgeCardHit]
}

struct KnowledgeNode: Decodable, Identifiable {
    let id: String
    let parentId: String?
    let name: String
    let subject: String
    let module: String
    let level: Int
    let description: String
    let keywords: [String]
    let chunkCount: Int

    enum CodingKeys: String, CodingKey {
        case id
        case parentId = "parent_id"
        case name
        case subject
        case module
        case level
        case description
        case keywords
        case chunkCount = "chunk_count"
    }
}

struct KnowledgeCardDetail: Decodable {
    let kpId: String
    let title: String
    let summary: String
    let methods: String
    let traps: String
    let sourceChunks: [SearchHit]

    enum CodingKeys: String, CodingKey {
        case kpId = "kp_id"
        case title
        case summary
        case methods
        case traps
        case sourceChunks = "source_chunks"
    }
}

struct SkillConnection: Decodable, Identifiable {
    let name: String
    let relation: String
    let knowledgePointId: String

    var id: String { "\(relation)-\(name)" }

    enum CodingKeys: String, CodingKey {
        case name
        case relation
        case knowledgePointId = "knowledge_point_id"
    }
}

struct FavoriteKnowledgeItem: Decodable, Identifiable {
    let id: String
    let title: String
    let content: String
    let source: String
    let author: String
    let sessionId: String
    let messageId: String
    let createdAt: String
    let updatedAt: String
    let duplicate: Bool?

    enum CodingKeys: String, CodingKey {
        case id, title, content, source, author, duplicate
        case sessionId = "session_id"
        case messageId = "message_id"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
    }
}

struct KnowledgeUnitItem: Decodable, Identifiable {
    struct Evidence: Decodable {
        let page: Int?
        let quote: String
    }

    let id: String
    let materialId: String?
    let chunkType: String
    let title: String
    let summary: String
    let definition: String
    let conditions: [String]
    let steps: [String]
    let pitfalls: [String]
    let examples: [String]
    let examPattern: String
    let signals: [String]
    let variants: [String]
    let connections: [SkillConnection]
    let questionDesign: [String]
    let knowledgePointId: String
    let knowledgePointName: String
    let skillName: String
    let skillId: String
    let proposedKnowledgePoint: String
    let proposedParentId: String
    let proposedReason: String
    let confidence: Double
    let status: String
    let evidence: [Evidence]?
    let hasPresentation: Bool?
    let extractionModel: String

    var presentationReady: Bool { hasPresentation == true }

    enum CodingKeys: String, CodingKey {
        case id
        case materialId = "material_id"
        case chunkType = "chunk_type"
        case title
        case summary
        case definition
        case conditions
        case steps
        case pitfalls
        case examples
        case examPattern = "exam_pattern"
        case signals
        case variants
        case connections
        case questionDesign = "question_design"
        case knowledgePointId = "knowledge_point_id"
        case knowledgePointName = "knowledge_point_name"
        case skillName = "skill_name"
        case skillId = "skill_id"
        case proposedKnowledgePoint = "proposed_knowledge_point"
        case proposedParentId = "proposed_parent_id"
        case proposedReason = "proposed_reason"
        case confidence
        case status
        case evidence
        case hasPresentation = "has_presentation"
        case extractionModel = "extraction_model"
    }
}

struct KnowledgePresentationResponse: Decodable {
    let unitId: String
    let model: String

    enum CodingKeys: String, CodingKey {
        case unitId = "unit_id"
        case model
    }
}

struct SkillItem: Decodable, Identifiable {
    let id: String
    let name: String
    let normalizedName: String
    let subject: String
    let module: String
    let knowledgePointId: String
    let knowledgePointName: String
    let summary: String
    let conditions: [String]
    let steps: [String]
    let pitfalls: [String]
    let examples: [String]
    let examPatterns: [String]
    let signals: [String]
    let variants: [String]
    let connections: [SkillConnection]
    let questionDesign: [String]
    let difficulty: Int
    let sourceUnitIds: [String]
    let source: String?
    let sourceRef: String?
    let origin: String?
    let sourceLabel: String?
    let confidence: Double
    let status: String

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case normalizedName = "normalized_name"
        case subject
        case module
        case knowledgePointId = "knowledge_point_id"
        case knowledgePointName = "knowledge_point_name"
        case summary
        case conditions
        case steps
        case pitfalls
        case examples
        case examPatterns = "exam_patterns"
        case signals
        case variants
        case connections
        case questionDesign = "question_design"
        case difficulty
        case sourceUnitIds = "source_unit_ids"
        case source
        case sourceRef = "source_ref"
        case origin
        case sourceLabel = "source_label"
        case confidence
        case status
    }
}

struct SkillMapSkill: Decodable, Identifiable {
    let id: String
    let name: String
    let subject: String
    let module: String
    let knowledgePointId: String
    let knowledgePointName: String
    let summary: String
    let confidence: Double
    let difficulty: Int
    let status: String
    let masteryStatus: String
    let masteryLabel: String
    let masterySource: String
    let score: Double?
    let attempts: Int
    let correct: Int
    let dueAt: String?
    let sourceUnitCount: Int
    let sourceMaterialCount: Int
    let origin: String?
    let sourceLabel: String?
    let examPatterns: [String]
    let signals: [String]
    let variants: [String]
    let questionDesign: [String]
    let connections: [SkillConnection]
    let steps: [String]
    let pitfalls: [String]

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case subject
        case module
        case knowledgePointId = "knowledge_point_id"
        case knowledgePointName = "knowledge_point_name"
        case summary
        case confidence
        case difficulty
        case status
        case masteryStatus = "mastery_status"
        case masteryLabel = "mastery_label"
        case masterySource = "mastery_source"
        case score
        case attempts
        case correct
        case dueAt = "due_at"
        case sourceUnitCount = "source_unit_count"
        case sourceMaterialCount = "source_material_count"
        case origin
        case sourceLabel = "source_label"
        case examPatterns = "exam_patterns"
        case signals
        case variants
        case questionDesign = "question_design"
        case connections
        case steps
        case pitfalls
    }
}

struct SkillMapModule: Decodable, Identifiable {
    let subject: String
    let module: String
    let counts: [String: Int]
    let health: Double?
    let total: Int?
    let needsWork: Int?
    let weakRatio: Double?
    let averageScore: Double?
    let skills: [SkillMapSkill]

    var id: String { "\(subject)-\(module)" }

    enum CodingKeys: String, CodingKey {
        case subject
        case module
        case counts
        case health
        case total
        case needsWork = "needs_work"
        case weakRatio = "weak_ratio"
        case averageScore = "average_score"
        case skills
    }
}

struct SkillMapModuleOption: Decodable, Identifiable, Hashable {
    let subject: String
    let module: String

    var id: String { "\(subject) · \(module)" }
    var label: String { "\(subject) · \(module)" }
}

struct SkillMapResponse: Decodable {
    let userId: String
    let summary: [String: Int]
    let subjects: [SkillMapModule]
    let modules: [SkillMapModuleOption]?
    let headline: String?

    enum CodingKeys: String, CodingKey {
        case userId = "user_id"
        case summary
        case subjects
        case modules
        case headline
    }
}

struct SkillDetailResponse: Decodable {
    struct SourceUnit: Decodable, Identifiable {
        let id: String
        let title: String
        let summary: String
        let materialId: String
        let materialTitle: String
        let status: String

        enum CodingKeys: String, CodingKey {
            case id
            case title
            case summary
            case materialId = "material_id"
            case materialTitle = "material_title"
            case status
        }
    }

    let skill: SkillItem
    let units: [SourceUnit]
}

struct ExtractionResult: Decodable {
    let units: Int?
    let skills: Int?
    let newSkills: Int?
    let presentations: Int?
    let proposals: Int?
    let model: String?
    let warning: String?

    enum CodingKeys: String, CodingKey {
        case units
        case skills
        case newSkills = "new_skills"
        case presentations
        case proposals
        case model
        case warning
    }
}

struct KnowledgeExtractJobState: Decodable {
    let id: String
    let status: String
    let progress: Double
    let message: String
    let error: String
    let result: ExtractionResult?
}

struct CreatePointResponse: Decodable {
    struct Point: Decodable {
        let id: String
        let name: String
        let parentId: String
        let subject: String
        let module: String

        enum CodingKeys: String, CodingKey {
            case id
            case name
            case parentId = "parent_id"
            case subject
            case module
        }
    }

    let status: String
    let knowledgePoint: Point

    enum CodingKeys: String, CodingKey {
        case status
        case knowledgePoint = "knowledge_point"
    }
}

struct BillingOverview: Decodable {
    struct Source: Decodable, Identifiable {
        let provider: String
        let label: String
        let base: String
        let service: String
        let model: String
        let billingMode: String
        let billingLabel: String

        var id: String { "\(provider)-\(service)" }

        enum CodingKeys: String, CodingKey {
            case provider
            case label
            case base
            case service
            case model
            case billingMode = "billing_mode"
            case billingLabel = "billing_label"
        }
    }

    struct Mode: Decodable, Identifiable {
        let value: String
        let label: String

        var id: String { value }
    }

    struct PriceCatalog: Decodable {
        struct OpenCodeGo: Decodable {
            let currency: String?
            let plans: [String: String]?
            let note: String?
            let models: String?
            let source: String?
        }

        let opencodeGo: OpenCodeGo?

        enum CodingKeys: String, CodingKey {
            case opencodeGo = "opencode_go"
        }
    }

    let userId: String
    let defaultBilling: String
    let modes: [Mode]
    let sources: [Source]
    let priceCatalog: PriceCatalog?

    enum CodingKeys: String, CodingKey {
        case userId = "user_id"
        case defaultBilling = "default_billing"
        case modes
        case sources
        case priceCatalog = "price_catalog"
    }
}

struct SettingsTestResult: Decodable {
    let ok: Bool
    let model: String?
    let latency_ms: Int?
    let sample: String?
    let error: String?
}

struct BankQuestion: Decodable, Identifiable {
    let id: String
    let type: String
    let subject: String
    let module: String
    let knowledgePointName: String
    let stem: String
    let options: [ExamOption]
    let answer: String
    let explanation: String
    let difficulty: Int
    let source: String
    let qualityStatus: String
    let paperSetId: String
    let reviewReason: String
    let sourcePage: Int
    let questionNo: Int
    let pageImageURL: String
    let imageURL: String?
    let materialImages: [String]?
    let contextText: String?
    let contextReview: String?
    let sourcePages: [Int]?
    let materialId: String
    let tags: [String]
    let cropBBox: [Double]?

    enum CodingKeys: String, CodingKey {
        case id
        case type
        case subject
        case module
        case knowledgePointName = "knowledge_point_name"
        case stem
        case options
        case answer
        case explanation
        case difficulty
        case source
        case qualityStatus = "quality_status"
        case paperSetId = "paper_set_id"
        case reviewReason = "review_reason"
        case sourcePage = "source_page"
        case questionNo = "question_no"
        case pageImageURL = "page_image_url"
        case imageURL = "image_url"
        case materialImages = "material_images"
        case contextText = "context_text"
        case contextReview = "context_review"
        case sourcePages = "source_pages"
        case materialId = "material_id"
        case tags
        case cropBBox = "crop_bbox"
    }
}

struct BankQuestionPage: Decodable {
    let items: [BankQuestion]
    let total: Int
}

struct QuestionTagSummary: Decodable {
    struct TagCount: Decodable, Identifiable {
        let tag: String
        let count: Int
        var id: String { tag }
    }

    struct ModuleCount: Decodable, Identifiable {
        let module: String
        let count: Int
        var id: String { module }
    }

    let total: Int
    let tags: [TagCount]
    let modules: [ModuleCount]
}

// MARK: - 技能来源

struct SkillSourceList: Decodable {
    struct Source: Decodable, Identifiable {
        let source: String
        let label: String
        let count: Int
        let modules: [String]
        let file_count: Int
        let last_updated: String

        var id: String { source }
    }

    struct Pack: Decodable, Identifiable {
        let key: String
        let label: String
        let repo: String
        let description: String
        let builtin: Bool
        let installed: Bool

        var id: String { key }
    }

    let sources: [Source]
    let packs: [Pack]
}

struct SkillSourceImport: Decodable {
    let status: String
}

// MARK: - 周报

struct WeeklyReport: Decodable {
    struct WeakPoint: Decodable, Identifiable {
        let knowledgePointId: String
        let knowledgePointName: String
        let module: String?
        let score: Double?

        var id: String { knowledgePointId }

        enum CodingKeys: String, CodingKey {
            case knowledgePointId = "knowledge_point_id"
            case knowledgePointName = "knowledge_point_name"
            case module
            case score
        }
    }

    let period_start: String
    let period_end: String
    let attempts: Int
    let questions: Int
    let accuracy: Double
    let objective_accuracy: Double?
    let score_rate: Double?
    let study_minutes: Int
    let wrong_count: Int
    let plan_done: Int
    let plan_total: Int
    let weak_points: [WeakPoint]
    let summary: String
}

// MARK: - 通知

struct NotificationItem: Decodable, Identifiable {
    let id: String
    let type: String
    let title: String
    let body: String
    let link: String?
    let read: Bool
    let created_at: String
}

struct NotificationList: Decodable {
    let items: [NotificationItem]
    let unread: Int
}

// MARK: - 题目抽取任务

struct ExtractJobAccepted: Decodable {
    let status: String
    let job_id: String
    let message: String
}

struct ExtractJobState: Decodable {
    struct Result: Decodable {
        let questions: Int?
        let model: String?
        let warning: String?
        let skipped: String?
    }

    let id: String
    let status: String
    let progress: Double
    let message: String
    let error: String
    let result: Result?
}


struct PaperAnswer: Decodable {
    let value: String?
    let text: String?
    let reference: String?
    let confidence: Double?
}

struct PaperKpCandidate: Decodable, Identifiable {
    let id: String
    let name: String
    let score: Double
}

struct PaperSummaryModel: Decodable, Identifiable {
    let id: String
    let title: String
    let subject: String
    let module: String
    let status: String
    let progress: Double
    let message: String
    let pageCount: Int
    let questionCount: Int
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case id, title, subject, module, status, progress, message
        case pageCount = "page_count"
        case questionCount = "question_count"
        case createdAt = "created_at"
    }
}

struct PaperPageModel: Decodable, Identifiable {
    let id: String
    let orderIndex: Int
    let width: Int
    let height: Int
    let status: String
    let error: String?
    let attempts: Int?
    let errorKind: String?
    let imageURL: String

    enum CodingKeys: String, CodingKey {
        case id, width, height, status, error
        case orderIndex = "order_index"
        case attempts
        case errorKind = "error_kind"
        case imageURL = "image_url"
    }
}

struct PaperQuestionModel: Decodable, Identifiable {
    let id: String
    let pageId: String
    let pageOrder: Int
    let orderIndex: Int
    let number: String
    let type: String
    let stem: String
    let options: [ExamOption]
    let studentAnswer: PaperAnswer
    let correctAnswer: PaperAnswer
    let rubric: [RubricPoint]
    let score: Double
    let maxScore: Double
    let comment: String
    let confidence: Double
    let warnings: [String]
    let hasFigure: Bool
    let cropURL: String
    let knowledgePointId: String
    let knowledgePointName: String
    let kpCandidates: [PaperKpCandidate]
    let module: String
    let tags: [String]
    let included: Bool
    let status: String
    let questionId: String?

    enum CodingKeys: String, CodingKey {
        case id, number, type, stem, options, rubric, score, comment
        case confidence, warnings, module, tags, included, status
        case pageId = "page_id"
        case pageOrder = "page_order"
        case orderIndex = "order_index"
        case studentAnswer = "student_answer"
        case correctAnswer = "correct_answer"
        case maxScore = "max_score"
        case hasFigure = "has_figure"
        case cropURL = "crop_url"
        case knowledgePointId = "knowledge_point_id"
        case knowledgePointName = "knowledge_point_name"
        case kpCandidates = "kp_candidates"
        case questionId = "question_id"
    }
}

struct PaperResultModel: Decodable {
    let examId: String?
    let attemptId: String?
    let imported: Int?
    let duplicates: Int?
    let skipped: Int?

    enum CodingKeys: String, CodingKey {
        case examId = "exam_id"
        case attemptId = "attempt_id"
        case imported, duplicates, skipped
    }
}

struct PaperDetailModel: Decodable, Identifiable {
    let id: String
    let title: String
    let subject: String
    let module: String
    let status: String
    let progress: Double
    let message: String
    let model: String
    let error: String
    let pageCount: Int
    let questionCount: Int
    let pages: [PaperPageModel]
    let questions: [PaperQuestionModel]
    let result: PaperResultModel
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case id, title, subject, module, status, progress, message, model, error
        case pages, questions, result
        case pageCount = "page_count"
        case questionCount = "question_count"
        case createdAt = "created_at"
    }
}
