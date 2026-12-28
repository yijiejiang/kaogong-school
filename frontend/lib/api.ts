import { getUserId } from "./user";
import type {
  AnalyticsOverview,
  AnswerItem,
  AttemptReport,
  AttemptStart,
  AttemptState,
  AttemptSummary,
  AttemptTimer,
  BankQuestion,
  BankQuestionPage,
  BankTagsResponse,
  ExtractJob,
  BillingOverview,
  ChatMessage,
  ChatQuote,
  ConnectInfo,
  ExamConfig,
  ExamMistake,
  ExamSummary,
  ExamTake,
  ExtractionResult,
  FavoriteKnowledge,
  KnowledgeNode,
  KnowledgePresentation,
  KnowledgeUnit,
  Material,
  OcrEngine,
  PdfMode,
  MaterialDetail,
  ModelListResult,
  MistakeReview,
  NotificationItem,
  NotificationList,
  PaperDetail,
  PaperQuestion,
  PaperSet,
  PaperSummary,
  QuestionBankView,
  PlanTask,
  SearchResponse,
  SessionSummary,
  SettingsBundle,
  SettingsPayload,
  Skill,
  SkillDetail,
  SkillMap,
  SkillSourcesResponse,
  UsageSummary,
  WeekPlan,
  WeeklyReport,
} from "./types";

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export { API_BASE };

async function withNetworkRetry<T>(
  operation: () => Promise<T>,
  attempts = 3,
  message = "无法连接后端服务，请检查网络后重试。",
): Promise<T> {
  let lastError: unknown;
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    try {
      return await operation();
    } catch (error) {
      lastError = error;
      if (!(error instanceof TypeError) || attempt === attempts - 1) break;
      await new Promise((resolve) => setTimeout(resolve, 300 * 2 ** attempt));
    }
  }
  if (lastError instanceof TypeError) {
    throw new Error(message);
  }
  throw lastError;
}

async function requestOnce<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    let detail = "";
    try {
      const data = await response.json();
      detail = data.detail ?? JSON.stringify(data);
    } catch {
      detail = await response.text();
    }
    throw new Error(detail || `请求失败（${response.status}）`);
  }

  return (await response.json()) as T;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  // 查询、覆盖式写入和删除都是幂等的，瞬时断网时自动重试。
  if (method === "GET" || method === "PUT" || method === "DELETE") {
    return withNetworkRetry(() => requestOnce<T>(path, init));
  }
  return requestOnce<T>(path, init);
}

export async function fetchSessions(
  userId = getUserId(),
): Promise<SessionSummary[]> {
  return request(
    `/api/chat/sessions?user_id=${encodeURIComponent(userId)}&include_archived=true`,
  );
}

export async function updateSessionFlags(
  sessionId: string,
  flags: { pinned?: boolean; archived?: boolean; title?: string },
  userId = getUserId(),
): Promise<{
  session_id: string;
  title: string;
  pinned: boolean;
  archived: boolean;
}> {
  return request(
    `/api/chat/sessions/${encodeURIComponent(sessionId)}?user_id=${encodeURIComponent(userId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(flags),
    },
  );
}

export async function fetchMessages(
  sessionId: string,
  userId = getUserId(),
): Promise<ChatMessage[]> {
  const data = await request<{ messages: ChatMessage[] }>(
    `/api/chat/sessions/${encodeURIComponent(sessionId)}/messages?user_id=${encodeURIComponent(userId)}`,
  );
  return data.messages;
}

export async function fetchSettings(
  userId = getUserId(),
): Promise<SettingsBundle> {
  return request(`/api/settings?user_id=${encodeURIComponent(userId)}`);
}

export async function saveSettings(
  payload: SettingsPayload,
  userId = getUserId(),
): Promise<SettingsBundle> {
  return request(`/api/settings?user_id=${encodeURIComponent(userId)}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function saveChatSettings(
  chat: SettingsBundle["chat"],
  userId = getUserId(),
): Promise<SettingsBundle["chat"]> {
  return request(`/api/settings/chat?user_id=${encodeURIComponent(userId)}`, {
    method: "PATCH",
    body: JSON.stringify(chat),
  });
}

export type TestResult = {
  ok: boolean;
  model?: string;
  latency_ms?: number;
  sample?: string;
  error?: string;
};

export async function testLlm(
  llm: SettingsPayload["llm"],
  role?: string,
  kind?: string,
): Promise<TestResult> {
  return request("/api/settings/test", {
    method: "POST",
    body: JSON.stringify({
      llm,
      role: role ?? null,
      kind: kind ?? null,
    }),
  });
}

export async function fetchModels(payload: {
  api_base?: string;
  api_key?: string;
  role?: string;
  kind?: string;
}): Promise<ModelListResult> {
  return request("/api/settings/models", {
    method: "POST",
    body: JSON.stringify({
      api_base: payload.api_base ?? "",
      api_key: payload.api_key ?? "",
      role: payload.role ?? null,
      kind: payload.kind ?? null,
    }),
  });
}

export async function fetchConnectInfo(): Promise<ConnectInfo> {
  return request("/api/connect/info");
}

export function connectQrUrl(base?: string): string {
  const query = base ? `?base=${encodeURIComponent(base)}` : "";
  return `${API_BASE}/api/connect/qr.png${query}`;
}

export async function fetchMaterials(): Promise<Material[]> {
  return request("/api/materials");
}

export async function fetchMaterial(id: string): Promise<MaterialDetail> {
  return request(`/api/materials/${encodeURIComponent(id)}`);
}

export async function uploadMaterial(
  file: File,
  options?: {
    extractQuestions?: boolean;
    answerFile?: File | null;
    paperBook?: boolean;
    pdfMode?: PdfMode;
    ocrEngine?: OcrEngine;
  },
): Promise<Material> {
  const form = new FormData();
  form.append("file", file);
  form.append(
    "extract_questions",
    options?.extractQuestions === false ? "false" : "true",
  );
  if (options?.answerFile) {
    form.append("answer_file", options.answerFile);
  }
  if (options?.paperBook) form.append("paper_book", "true");
  if (options?.pdfMode) form.append("pdf_mode", options.pdfMode);
  if (options?.ocrEngine) form.append("ocr_engine", options.ocrEngine);
  return uploadMaterialForm("/api/materials/upload", form);
}

async function uploadMaterialForm(path: string, form: FormData): Promise<Material> {
  const response = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    body: form,
  });
  if (!response.ok) {
    let detail = "";
    try {
      const data = await response.json();
      detail = data.detail ?? JSON.stringify(data);
    } catch {
      detail = await response.text();
    }
    throw new Error(detail || `上传失败（${response.status}）`);
  }
  return (await response.json()) as Material;
}

export async function importUrl(
  url: string,
  options?: { extractQuestions?: boolean; pdfMode?: PdfMode; ocrEngine?: OcrEngine },
): Promise<Material> {
  return request("/api/materials/import-url", {
    method: "POST",
    body: JSON.stringify({
      url,
      extract_questions: options?.extractQuestions !== false,
      pdf_mode: options?.pdfMode,
      ocr_engine: options?.ocrEngine,
    }),
  });
}

export async function seedSampleMaterial(): Promise<Material> {
  return request("/api/materials/seed-sample", { method: "POST" });
}

export type ReindexOptions = {
  pdf_mode?: PdfMode;
  ocr_engine?: OcrEngine;
  pages?: number[];
  retry_incomplete?: boolean;
  index_paper?: boolean;
  detect_paper?: boolean;
  retry_answers?: boolean;
  rematch_answers?: boolean;
};

export type MaterialCoverage = {
  total: number;
  indexed: number;
  pages: { page: number; status: string; method: string; warning: string }[];
  job: { status: string; progress: number; message: string; error: string } | null;
};

export async function fetchMaterialCoverage(id: string): Promise<MaterialCoverage> {
  return request(`/api/materials/${encodeURIComponent(id)}/coverage`, { cache: "no-store" });
}

export async function fetchAnswerPdfInfo(
  id: string, setId?: string, questionNo?: number, signal?: AbortSignal,
): Promise<{ page_count: number; suggested_page?: number | null }> {
  const params = new URLSearchParams();
  if (setId) params.set("set_id", setId);
  if (questionNo) params.set("question_no", String(questionNo));
  return request(`/api/materials/${encodeURIComponent(id)}/answer-pdf?${params}`, { cache: "no-store", signal });
}

export async function attachMaterialAnswers(id: string, file: File): Promise<Material> {
  const form = new FormData();
  form.append("file", file);
  return uploadMaterialForm(`/api/materials/${encodeURIComponent(id)}/answers`, form);
}

export async function reindexMaterial(id: string, options?: ReindexOptions): Promise<Material> {
  return request(`/api/materials/${encodeURIComponent(id)}/reindex`, {
    method: "POST",
    body: options ? JSON.stringify(options) : undefined,
  });
}

export async function deleteMaterial(id: string): Promise<{ ok: boolean }> {
  return request(`/api/materials/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function searchMaterials(
  query: string,
  options?: { subject?: string; module?: string; topK?: number },
): Promise<SearchResponse> {
  return request("/api/search", {
    method: "POST",
    body: JSON.stringify({
      query,
      subject: options?.subject ?? "",
      module: options?.module ?? "",
      top_k: options?.topK ?? 8,
    }),
  });
}

export async function fetchKnowledgeTree(): Promise<KnowledgeNode[]> {
  return request("/api/knowledge/tree");
}

export async function fetchFavoriteKnowledge(options?: {
  query?: string;
  limit?: number;
  userId?: string;
}): Promise<FavoriteKnowledge[]> {
  const params = new URLSearchParams();
  params.set("user_id", options?.userId ?? getUserId());
  if (options?.query?.trim()) params.set("query", options.query.trim());
  params.set("limit", String(options?.limit ?? 200));
  return request(`/api/knowledge/favorites?${params.toString()}`);
}

export async function createFavoriteKnowledge(payload: {
  title?: string;
  content: string;
  source?: string;
  author?: string;
  session_id?: string;
  message_id?: string;
  user_id?: string;
}): Promise<FavoriteKnowledge> {
  return withNetworkRetry(() =>
    requestOnce("/api/knowledge/favorites", {
      method: "POST",
      body: JSON.stringify({
        ...payload,
        user_id: payload.user_id ?? getUserId(),
      }),
    }),
  );
}

export async function fetchFavoriteKnowledgeDetail(
  id: string,
  userId = getUserId(),
): Promise<FavoriteKnowledge> {
  return request(
    `/api/knowledge/favorites/${encodeURIComponent(id)}?user_id=${encodeURIComponent(userId)}`,
  );
}

export async function deleteFavoriteKnowledge(
  id: string,
  userId = getUserId(),
): Promise<{ ok: boolean }> {
  return request(
    `/api/knowledge/favorites/${encodeURIComponent(id)}?user_id=${encodeURIComponent(userId)}`,
    { method: "DELETE" },
  );
}

export async function fetchKnowledgeUnits(options?: {
  status?: string;
  materialId?: string;
  knowledgePointId?: string;
  hasProposal?: boolean;
  limit?: number;
}): Promise<KnowledgeUnit[]> {
  const params = new URLSearchParams();
  if (options?.status) params.set("status", options.status);
  if (options?.materialId) params.set("material_id", options.materialId);
  if (options?.knowledgePointId) {
    params.set("knowledge_point_id", options.knowledgePointId);
  }
  if (options?.hasProposal) params.set("has_proposal", "true");
  params.set("limit", String(options?.limit ?? 100));
  return request(`/api/knowledge/units?${params.toString()}`);
}

export async function createKnowledgeUnit(payload: {
  title: string;
  summary?: string;
  definition?: string;
  conditions?: string[];
  steps?: string[];
  pitfalls?: string[];
  examples?: string[];
  exam_pattern?: string;
  signals?: string[];
  variants?: string[];
  knowledge_point_id?: string;
  knowledge_point_name?: string;
}): Promise<KnowledgeUnit> {
  return request("/api/knowledge/units", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateKnowledgeUnit(
  id: string,
  payload: Partial<
    Pick<
      KnowledgeUnit,
      | "title"
      | "summary"
      | "definition"
      | "conditions"
      | "steps"
      | "pitfalls"
      | "examples"
      | "knowledge_point_id"
      | "knowledge_point_name"
      | "status"
    >
  >,
): Promise<KnowledgeUnit> {
  return request(`/api/knowledge/units/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function fetchKnowledgePresentation(
  unitId: string,
): Promise<KnowledgePresentation | null> {
  const data = await request<{
    unit_id: string;
    presentation: KnowledgePresentation | null;
    model: string;
  }>(`/api/knowledge/units/${encodeURIComponent(unitId)}/presentation`);
  return data.presentation;
}

export async function generateKnowledgePresentation(
  unitId: string,
): Promise<KnowledgePresentation | null> {
  const data = await request<{
    unit_id: string;
    presentation: KnowledgePresentation | null;
    model: string;
  }>(`/api/knowledge/units/${encodeURIComponent(unitId)}/presentation`, {
    method: "POST",
  });
  return data.presentation;
}

export async function fetchSkills(options?: {
  status?: string;
  knowledgePointId?: string;
  limit?: number;
}): Promise<Skill[]> {
  const params = new URLSearchParams();
  if (options?.status) params.set("status", options.status);
  if (options?.knowledgePointId) {
    params.set("knowledge_point_id", options.knowledgePointId);
  }
  params.set("limit", String(options?.limit ?? 100));
  return request(`/api/knowledge/skills?${params.toString()}`);
}

export async function updateSkill(
  id: string,
  payload: Partial<
    Pick<
      Skill,
      | "name"
      | "summary"
      | "status"
      | "subject"
      | "module"
      | "knowledge_point_id"
      | "difficulty"
    >
  >,
): Promise<Skill> {
  return request(`/api/knowledge/skills/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteSkill(
  id: string,
): Promise<{ status: string; id: string }> {
  return request(`/api/knowledge/skills/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function fetchSkillSources(): Promise<SkillSourcesResponse> {
  return request("/api/knowledge/skill-sources");
}

export async function importSkillPack(payload: {
  repo?: string;
  path?: string;
  module?: string;
  exclude?: string;
  useBuiltin?: boolean;
  sourceKey?: string;
}): Promise<{
  status: string;
  source: string;
  created: number;
  total: number;
  excluded?: number;
  excluded_skills?: string[];
}> {
  return request("/api/knowledge/skill-sources/import", {
    method: "POST",
    body: JSON.stringify({
      repo: payload.repo ?? "",
      path: payload.path ?? "",
      module: payload.module ?? "",
      exclude: payload.exclude ?? "",
      use_builtin: payload.useBuiltin ?? false,
      source_key: payload.sourceKey ?? "",
    }),
  });
}

export async function fetchSkillMap(
  userId = getUserId(),
  origin = "",
): Promise<SkillMap> {
  const params = new URLSearchParams({ user_id: userId });
  if (origin === "manual" || origin === "imported" || origin === "extracted") {
    params.set("origin", origin);
  }
  return request(`/api/knowledge/skill-map?${params.toString()}`);
}

export async function fetchSkillDetail(id: string): Promise<SkillDetail> {
  return request(`/api/knowledge/skills/${encodeURIComponent(id)}`);
}

export async function createPointFromUnit(unitId: string): Promise<{
  status: string;
  knowledge_point: {
    id: string;
    name: string;
    parent_id: string;
    subject: string;
    module: string;
  };
  unit: KnowledgeUnit;
}> {
  return request(
    `/api/knowledge/units/${encodeURIComponent(unitId)}/create-point`,
    { method: "POST" },
  );
}

export async function extractMaterialUnits(
  materialId: string,
): Promise<{ status: string; job_id: string; message: string }> {
  return request(`/api/knowledge/extract/${encodeURIComponent(materialId)}`, {
    method: "POST",
  });
}

export async function fetchKnowledgeExtractJob(jobId: string): Promise<{
  id: string;
  status: string;
  progress: number;
  message: string;
  error: string;
  result: ExtractionResult;
}> {
  return request(
    `/api/knowledge/extract/jobs/${encodeURIComponent(jobId)}`,
  );
}

export async function generateExam(config: ExamConfig): Promise<ExamSummary> {
  return request("/api/exams/generate", {
    method: "POST",
    body: JSON.stringify({
      ...config,
      user_id: config.user_id ?? getUserId(),
    }),
  });
}

export async function fetchExams(): Promise<ExamSummary[]> {
  return request("/api/exams");
}

export async function fetchQuestions(options?: {
  tag?: string;
  module?: string;
  subject?: string;
  materialId?: string;
  search?: string;
  limit?: number;
  offset?: number;
  view?: QuestionBankView;
}): Promise<BankQuestionPage> {
  const params = new URLSearchParams();
  if (options?.tag) params.set("tag", options.tag);
  if (options?.module) params.set("module", options.module);
  if (options?.subject) params.set("subject", options.subject);
  if (options?.materialId) params.set("material_id", options.materialId);
  if (options?.search) params.set("search", options.search);
  params.set("limit", String(options?.limit ?? 50));
  params.set("offset", String(options?.offset ?? 0));
  params.set("view", options?.view ?? "ready");
  return request(`/api/questions/page?${params.toString()}`);
}

export async function fetchQuestionTags(view: QuestionBankView): Promise<BankTagsResponse> {
  return request(`/api/questions/tags?view=${view}`);
}

export async function cropQuestion(
  id: string,
  bbox: number[],
): Promise<BankQuestion> {
  return request(`/api/questions/${encodeURIComponent(id)}/crop`, {
    method: "POST",
    body: JSON.stringify({ bbox }),
  });
}

export function recheckQuestionContext(id: string): Promise<BankQuestion> {
  return request(`/api/questions/${encodeURIComponent(id)}/context/recheck`, { method: "POST" });
}

export async function updateQuestion(
  id: string,
  payload: Partial<
    Pick<
      BankQuestion,
      | "type"
      | "subject"
      | "module"
      | "stem"
      | "options"
      | "answer"
      | "explanation"
      | "difficulty"
      | "tags"
    >
  > & { review_approved?: boolean },
): Promise<BankQuestion> {
  return request(`/api/questions/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteQuestion(id: string): Promise<{ ok: boolean }> {
  return request(`/api/questions/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function extractQuestions(
  materialId: string,
  force = false,
): Promise<{ status: string; job_id: string; message: string }> {
  const query = force ? "?force=true" : "";
  return request(
    `/api/questions/extract/${encodeURIComponent(materialId)}${query}`,
    { method: "POST" },
  );
}

export async function fetchExtractJob(jobId: string): Promise<ExtractJob> {
  return request(`/api/questions/extract/jobs/${encodeURIComponent(jobId)}`);
}

export async function fetchExam(id: string): Promise<ExamTake> {
  return request(`/api/exams/${encodeURIComponent(id)}`);
}

export type PaperSetJob = {
  id: string;
  type: string;
  status: string;
  progress: number;
  message: string;
  error: string;
};

export async function fetchPaperSets(materialId?: string): Promise<PaperSet[]> {
  const params = new URLSearchParams();
  if (materialId) params.set("material_id", materialId);
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return request(`/api/paper-sets${suffix}`);
}

export async function fetchPaperSet(id: string): Promise<PaperSet> {
  return request(`/api/paper-sets/${encodeURIComponent(id)}`);
}

export async function extractPaperSet(id: string): Promise<PaperSetJob> {
  return request(`/api/paper-sets/${encodeURIComponent(id)}/extract`, {
    method: "POST",
  });
}

export async function updatePaperSetAnswers(
  id: string,
  answers: Record<string, string>,
): Promise<PaperSet> {
  return request(`/api/paper-sets/${encodeURIComponent(id)}/answers`, {
    method: "PUT",
    body: JSON.stringify({ answers }),
  });
}

export async function fetchJob(id: string): Promise<PaperSetJob> {
  return request(`/api/jobs/${encodeURIComponent(id)}`);
}

export async function generateExamFromSet(
  setId: string,
  durationMinutes?: number,
): Promise<ExamSummary> {
  return request("/api/exams/from-set", {
    method: "POST",
    body: JSON.stringify({
      set_id: setId,
      duration_minutes: durationMinutes,
    }),
  });
}

export async function deleteExam(id: string): Promise<{ ok: boolean }> {
  return request(`/api/exams/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function startAttempt(
  examId: string,
  userId = getUserId(),
): Promise<AttemptStart> {
  const path = `/api/exams/${encodeURIComponent(examId)}/start?user_id=${encodeURIComponent(userId)}`;
  // 开始考试是幂等的（已有进行中的作答会直接复用），自动重试瞬时断网。
  return withNetworkRetry(
    () => requestOnce<AttemptStart>(path, { method: "POST" }),
    3,
    "无法连接后端服务，请确认后端已启动后重试。",
  );
}

export function setAttemptTimer(attemptId: string, paused: boolean): Promise<AttemptTimer> {
  return request(
    `/api/attempts/${encodeURIComponent(attemptId)}/timer?user_id=${encodeURIComponent(getUserId())}`,
    { method: "PUT", body: JSON.stringify({ paused }) },
  );
}

export async function saveAttemptAnswers(
  attemptId: string,
  answers: AnswerItem[],
): Promise<{ ok: boolean; saved: number }> {
  return withNetworkRetry(() =>
    requestOnce(`/api/attempts/${encodeURIComponent(attemptId)}/answers`, {
      method: "POST",
      body: JSON.stringify({ answers }),
    }),
  );
}

export async function submitAttempt(
  attemptId: string,
  answers: AnswerItem[],
): Promise<{ status: string; attempt_id: string }> {
  return withNetworkRetry(() =>
    requestOnce(`/api/attempts/${encodeURIComponent(attemptId)}/submit`, {
      method: "POST",
      body: JSON.stringify({ answers }),
    }),
  );
}

export async function retryAttemptGrading(
  attemptId: string,
): Promise<{ status: string; attempt_id: string }> {
  return withNetworkRetry(() =>
    requestOnce(`/api/attempts/${encodeURIComponent(attemptId)}/grade`, {
      method: "POST",
    }),
  );
}

export async function fetchAttemptStatus(
  attemptId: string,
): Promise<{ attempt_id: string; status: string; report: AttemptReport | null }> {
  return request(`/api/attempts/${encodeURIComponent(attemptId)}`);
}

export async function fetchAttemptReport(
  attemptId: string,
): Promise<AttemptReport> {
  return request(`/api/attempts/${encodeURIComponent(attemptId)}/report`);
}

export function fetchExamMistakes(): Promise<ExamMistake[]> {
  return request(`/api/exam-mistakes?user_id=${encodeURIComponent(getUserId())}`);
}

export function fetchQuestionReview(
  attemptId: string, questionId: string, start: boolean, reread = false,
): Promise<MistakeReview> {
  return request(
    `/api/attempts/${encodeURIComponent(attemptId)}/questions/${encodeURIComponent(questionId)}/review?user_id=${encodeURIComponent(getUserId())}&reread=${reread}`,
    { method: start ? "POST" : "GET" },
  );
}

export async function fetchAttemptState(
  attemptId: string,
): Promise<AttemptState> {
  return request(`/api/attempts/${encodeURIComponent(attemptId)}`);
}

export async function fetchAttempts(
  userId = getUserId(),
): Promise<AttemptSummary[]> {
  return request(`/api/attempts?user_id=${encodeURIComponent(userId)}`);
}

export async function fetchAnalyticsOverview(
  userId = getUserId(),
): Promise<AnalyticsOverview> {
  return request(
    `/api/analytics/overview?user_id=${encodeURIComponent(userId)}`,
  );
}

export async function fetchWeeklyReport(
  userId = getUserId(),
): Promise<WeeklyReport> {
  return request(
    `/api/analytics/weekly-report?user_id=${encodeURIComponent(userId)}`,
  );
}

export async function fetchUsage(
  userId = getUserId(),
  days = 14,
): Promise<UsageSummary> {
  return request(
    `/api/analytics/usage?user_id=${encodeURIComponent(userId)}&days=${days}`,
  );
}

export async function fetchBilling(
  userId = getUserId(),
): Promise<BillingOverview> {
  return request(
    `/api/analytics/billing?user_id=${encodeURIComponent(userId)}`,
  );
}

export type AsrStatus = {
  ready: boolean;
  api_configured: boolean;
  local_available: boolean;
  model: string;
};

export async function fetchAsrStatus(): Promise<AsrStatus> {
  return request("/api/asr/status");
}

export async function transcribeAudio(
  file: File,
): Promise<{ text: string; provider: string; model: string; chars: number }> {
  const form = new FormData();
  form.append("file", file);
  const response = await fetch(
    `${API_BASE}/api/asr/transcribe?user_id=${encodeURIComponent(getUserId())}`,
    {
      method: "POST",
      body: form,
    },
  );
  if (!response.ok) {
    let detail = "";
    try {
      const data = await response.json();
      detail = data.detail ?? JSON.stringify(data);
    } catch {
      detail = await response.text();
    }
    throw new Error(detail || `语音转写失败（${response.status}）`);
  }
  return (await response.json()) as {
    text: string;
    provider: string;
    model: string;
    chars: number;
  };
}

export async function fetchWeekPlan(
  userId = getUserId(),
): Promise<WeekPlan> {
  return request(`/api/plan/week?user_id=${encodeURIComponent(userId)}`);
}

export async function generateWeekPlan(
  userId = getUserId(),
): Promise<WeekPlan> {
  return request(`/api/plan/generate?user_id=${encodeURIComponent(userId)}`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function togglePlanTask(
  taskId: string,
  done: boolean,
  userId = getUserId(),
): Promise<PlanTask> {
  return request(
    `/api/plan/tasks/${encodeURIComponent(taskId)}?user_id=${encodeURIComponent(userId)}`,
    {
      method: "PATCH",
      body: JSON.stringify({ done }),
    },
  );
}

export async function fetchNotifications(
  userId = getUserId(),
): Promise<NotificationList> {
  return request(
    `/api/notifications?user_id=${encodeURIComponent(userId)}`,
  );
}

export async function markNotificationRead(
  notificationId: string,
  userId = getUserId(),
): Promise<NotificationItem> {
  return request(
    `/api/notifications/${encodeURIComponent(notificationId)}/read?user_id=${encodeURIComponent(userId)}`,
    { method: "PATCH" },
  );
}

export async function markAllNotificationsRead(
  userId = getUserId(),
): Promise<{ ok: boolean; updated: number }> {
  return request(
    `/api/notifications/read-all?user_id=${encodeURIComponent(userId)}`,
    { method: "POST" },
  );
}

export type StreamEvent = {
  type: string;
  [key: string]: unknown;
};

export async function streamChat(
  payload: {
    message: string;
    request_id?: string;
    session_id?: string | null;
    user_id?: string;
    attempt_id?: string | null;
    continue_with?: string | null;
    assistant_mode?: "legacy" | "default" | "dsh";
    page?: "library" | "exams" | "dashboard" | "settings" | "";
    material_id?: string;
    material_ids?: string[];
    exam_id?: string;
    quote?: ChatQuote;
  },
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(`${API_BASE}/api/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(payload),
    signal,
  });

  if (!response.ok) {
    let detail = "";
    try {
      const data = await response.json();
      detail = data.detail ?? "";
    } catch {
      detail = await response.text();
    }
    throw new Error(detail || `对话请求失败（${response.status}）`);
  }

  if (!response.body) {
    throw new Error("服务端没有返回流式响应");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? "";

      for (const frame of frames) {
        const dataLines = frame
          .split("\n")
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trim());
        if (dataLines.length === 0) continue;

        const raw = dataLines.join("\n");
        if (!raw || raw === "[DONE]") continue;

        try {
          onEvent(JSON.parse(raw) as StreamEvent);
        } catch {
          // Ignore malformed frames; the stream should stay usable.
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}


export async function fetchPapers(
  userId = getUserId(),
): Promise<PaperSummary[]> {
  return request(
    `/api/paper-gradings?user_id=${encodeURIComponent(userId)}`,
  );
}

export async function createPaper(
  payload: {
    title: string;
    subject: string;
    module: string;
    duration_minutes: number;
    client_token?: string;
  },
  userId = getUserId(),
): Promise<PaperDetail> {
  return withNetworkRetry(() =>
    request("/api/paper-gradings", {
      method: "POST",
      body: JSON.stringify({ ...payload, user_id: userId }),
    }),
  );
}

export async function deletePaper(
  paperId: string,
  userId = getUserId(),
): Promise<void> {
  await request(
    `/api/paper-gradings/${encodeURIComponent(paperId)}?user_id=${encodeURIComponent(userId)}`,
    { method: "DELETE" },
  );
}

export async function fetchPaper(
  paperId: string,
  userId = getUserId(),
): Promise<PaperDetail> {
  return request(
    `/api/paper-gradings/${encodeURIComponent(paperId)}?user_id=${encodeURIComponent(userId)}`,
  );
}

export async function updatePaper(
  paperId: string,
  payload: {
    title?: string;
    subject?: string;
    module?: string;
    duration_minutes?: number;
  },
  userId = getUserId(),
): Promise<PaperDetail> {
  return request(
    `/api/paper-gradings/${encodeURIComponent(paperId)}?user_id=${encodeURIComponent(userId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export async function uploadPaperPage(
  paperId: string,
  file: File,
  orderIndex: number,
  userId = getUserId(),
): Promise<{ id: string; order_index: number; image_url: string }> {
  return withNetworkRetry(
    async () => {
      const form = new FormData();
      form.append("file", file);
      form.append("order_index", String(orderIndex));
      const response = await fetch(
        `${API_BASE}/api/paper-gradings/${encodeURIComponent(paperId)}/pages?user_id=${encodeURIComponent(userId)}`,
        { method: "POST", body: form },
      );
      if (!response.ok) {
        let detail = "";
        try {
          const data = await response.json();
          detail = data.detail ?? JSON.stringify(data);
        } catch {
          detail = await response.text();
        }
        throw new Error(detail || `上传失败（${response.status}）`);
      }
      return response.json();
    },
    3,
    "无法连接后端服务，请检查网络后重试，已上传的内容会保留。",
  );
}

export async function deletePaperPage(
  paperId: string,
  pageId: string,
  userId = getUserId(),
): Promise<void> {
  await request(
    `/api/paper-gradings/${encodeURIComponent(paperId)}/pages/${encodeURIComponent(pageId)}?user_id=${encodeURIComponent(userId)}`,
    { method: "DELETE" },
  );
}

export async function processPaper(
  paperId: string,
  userId = getUserId(),
): Promise<void> {
  await withNetworkRetry(() =>
    request(
      `/api/paper-gradings/${encodeURIComponent(paperId)}/process?user_id=${encodeURIComponent(userId)}`,
      { method: "POST" },
    ),
  );
}

export async function retryPaperPage(
  paperId: string,
  pageId: string,
  userId = getUserId(),
): Promise<void> {
  await request(
    `/api/paper-gradings/${encodeURIComponent(paperId)}/pages/${encodeURIComponent(pageId)}/retry?user_id=${encodeURIComponent(userId)}`,
    { method: "POST" },
  );
}

export async function updatePaperQuestion(
  paperId: string,
  questionId: string,
  payload: Record<string, unknown>,
  userId = getUserId(),
): Promise<PaperQuestion> {
  return request(
    `/api/paper-gradings/${encodeURIComponent(paperId)}/questions/${encodeURIComponent(questionId)}?user_id=${encodeURIComponent(userId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export async function commitPaper(
  paperId: string,
  userId = getUserId(),
): Promise<void> {
  await request(
    `/api/paper-gradings/${encodeURIComponent(paperId)}/commit?user_id=${encodeURIComponent(userId)}`,
    { method: "POST" },
  );
}

export interface StudyTotals {
  start: string;
  end: string;
  attempts: number;
  questions: number;
  answered: number;
  graded: number;
  blank: number;
  ungradable: number;
  objective_answered: number;
  objective_accuracy: number | null;
  score_rate: number | null;
  active_seconds: number;
  attempt_evidence: { exam_id: string; attempt_id: string; title: string }[];
  mistake_evidence: { exam_id: string; attempt_id: string; question_id: string }[];
}

export interface StudyPeriod {
  timezone: string;
  current: StudyTotals;
  previous: StudyTotals;
}

export interface StudyReport {
  id: string;
  status: string;
  stage: string;
  start: string;
  end: string;
  snapshot: StudyPeriod | null;
  interpretation: { mode: string; text: string } | null;
  error: string;
}

export function studyPeriod(query: URLSearchParams) {
  return request<StudyPeriod>(`/api/analytics/study-period?${query}`);
}

export function studyReports(query: URLSearchParams) {
  return request<StudyReport[]>(`/api/analytics/study-reports?${query}`);
}

export function startStudyReport(query: URLSearchParams) {
  return request<StudyReport>(`/api/analytics/study-reports?${query}`, { method: "POST" });
}

export function retryStudyReport(id: string, query: URLSearchParams) {
  return request<StudyReport>(`/api/analytics/study-reports/${id}/retry?${query}`, { method: "POST" });
}
