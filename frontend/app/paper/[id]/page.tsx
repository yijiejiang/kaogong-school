"use client";

import {
  ArrowLeft,
  CheckCircle2,
  ChevronDown,
  ImageIcon,
  Loader2,
  RotateCcw,
  Save,
  ScanLine,
  Sparkles,
  Trash2,
  TriangleAlert,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { PageHeading } from "@/components/PageHeading";
import {
  API_BASE,
  commitPaper,
  deletePaper,
  fetchKnowledgeTree,
  fetchPaper,
  processPaper,
  retryPaperPage,
  updatePaperQuestion,
} from "@/lib/api";
import type {
  KnowledgeNode,
  PaperAnswer,
  PaperDetail,
  PaperQuestion,
  PaperStatus,
} from "@/lib/types";
import { cn, formatRelative } from "@/lib/utils";
import { useUserId } from "@/lib/user";

const STATUS_LABEL: Record<PaperStatus, string> = {
  draft: "草稿",
  processing: "识别中",
  needs_review: "待确认",
  committing: "入库中",
  committed: "已完成",
  failed: "失败",
};

const STATUS_STYLE: Record<PaperStatus, string> = {
  draft: "bg-[#f1ece2] text-[#6b6459]",
  processing: "bg-[#e6edf5] text-[#3f5f7f]",
  needs_review: "bg-[#fff4dd] text-[#8a6a24]",
  committing: "bg-[#e6edf5] text-[#3f5f7f]",
  committed: "bg-[#e1efe8] text-[#2f5d50]",
  failed: "bg-[#fbe9e7] text-[#a33a2a]",
};

const fieldClass =
  "w-full rounded-lg border border-line bg-white px-2.5 py-2 text-xs text-ink outline-none transition placeholder:text-[#b3aa9c] focus:border-[#cfc4b5]";

const TYPE_LABEL: Record<string, string> = {
  single: "单选",
  multiple: "多选",
  short: "主观",
};

function answerValue(answer: PaperAnswer): string {
  return answer.value ?? "";
}

function answerText(answer: PaperAnswer): string {
  return answer.text ?? "";
}

function answerReference(answer: PaperAnswer): string {
  return answer.reference ?? "";
}

function tagsText(tags: string[]): string {
  return tags.join("、");
}

function parseTags(text: string): string[] {
  return text
    .split(/[,，、\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
    .slice(0, 10);
}

export default function PaperDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const paperId = String(params.id);
  const userId = useUserId();
  const [paper, setPaper] = useState<PaperDetail | null>(null);
  const [nodes, setNodes] = useState<KnowledgeNode[]>([]);
  const [loading, setLoading] = useState(true);
  const [committing, setCommitting] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    try {
      setPaper(await fetchPaper(paperId, userId));
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载纸卷失败");
    } finally {
      setLoading(false);
    }
  }, [paperId, userId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    fetchKnowledgeTree()
      .then((tree) => setNodes(tree.filter((node) => node.level >= 2)))
      .catch(() => {
        // 知识点列表拿不到时仍然可以编辑其他字段
      });
  }, []);

  const paperStatus = paper?.status;
  const autoRetrying =
    paper?.pages.some(
      (page) => page.status === "failed" && page.error_kind === "transient",
    ) ?? false;
  useEffect(() => {
    if (
      paperStatus !== "processing" &&
      paperStatus !== "committing" &&
      !autoRetrying
    ) {
      return;
    }
    const timer = setInterval(() => void load(), 2000);
    return () => clearInterval(timer);
  }, [load, paperStatus, autoRetrying]);

  const kpName = useCallback(
    (id: string) => nodes.find((node) => node.id === id)?.name ?? "",
    [nodes],
  );

  const included = paper?.questions.filter((item) => item.included) ?? [];
  const missingKp = included.filter(
    (item) => !item.knowledge_point_id,
  ).length;
  const warnings =
    paper?.questions.reduce(
      (total, item) => total + item.warnings.length,
      0,
    ) ?? 0;

  const handleSaved = (updated: PaperQuestion) => {
    setError("");
    setPaper((prev) =>
      prev
        ? {
            ...prev,
            questions: prev.questions.map((item) =>
              item.id === updated.id ? updated : item,
            ),
          }
        : prev,
    );
    setNotice("已保存");
  };

  const handleCommit = async () => {
    if (!paper) return;
    setCommitting(true);
    setError("");
    setNotice("");
    try {
      await commitPaper(paper.id, userId);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交失败");
      setCommitting(false);
    }
  };

  const handleProcess = async () => {
    if (!paper) return;
    setProcessing(true);
    setError("");
    try {
      await processPaper(paper.id, userId);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "启动识别失败");
      setProcessing(false);
    }
  };

  const handleDelete = async () => {
    if (!paper) return;
    const keepNote = paper.result?.exam_id
      ? "已入库的题库题目和考试报告会保留，"
      : "";
    if (
      !window.confirm(
        `删除纸卷《${paper.title}》？纸卷照片和识别结果会一起删除，${keepNote}且不可恢复。`,
      )
    ) {
      return;
    }
    setDeleting(true);
    setError("");
    try {
      await deletePaper(paper.id, userId);
      router.push("/paper");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除纸卷失败");
      setDeleting(false);
    }
  };

  if (loading) {
    return (
      <main className="flex min-h-dvh items-center justify-center bg-[#f7f4ee] text-sm text-muted">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        正在加载纸卷…
      </main>
    );
  }

  if (!paper) {
    return (
      <main className="flex min-h-dvh flex-col items-center justify-center gap-3 bg-[#f7f4ee] text-sm text-muted">
        <XCircle className="h-6 w-6 text-[#a33a2a]" />
        {error || "纸卷不存在。"}
        <Link href="/paper" className="text-xs underline">
          返回纸卷列表
        </Link>
      </main>
    );
  }

  const result = paper.result;
  const canCommit =
    paper.status === "needs_review" || paper.status === "failed";

  return (
    <main className="min-h-screen bg-[#f7f4ee] text-ink">
      <div className="mx-auto max-w-5xl px-4 py-8 sm:px-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <Link
              href="/paper"
              className="inline-flex items-center gap-1.5 text-xs font-medium text-[#8a8475] hover:text-ink"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              返回纸卷列表
            </Link>
            <PageHeading
              className="mt-3"
              icon={<ScanLine className="h-5 w-5 text-[#b08244]" />}
              title={
                <>
                  {paper.title}
                  <span
                    className={cn(
                      "rounded-full px-2 py-0.5 font-sans text-[9px] font-medium",
                      STATUS_STYLE[paper.status],
                    )}
                  >
                    {STATUS_LABEL[paper.status]}
                  </span>
                </>
              }
              description={
                <>
                  {paper.subject}
                  {paper.module ? ` · ${paper.module}` : ""} · {paper.page_count} 页
                  · {paper.question_count} 题
                  {paper.model ? ` · 识别模型 ${paper.model}` : ""}
                </>
              }
            />
          </div>
          <div className="flex items-center gap-2">
            {paper.status === "committed" && result?.attempt_id && (
              <Link
                href={`/exams/${result.exam_id}/report/${result.attempt_id}`}
                className="rounded-lg bg-ink px-3 py-2 text-xs font-medium text-white"
              >
                查看批改报告
              </Link>
            )}
            <button
              type="button"
              onClick={() => void handleDelete()}
              disabled={
                deleting ||
                paper.status === "processing" ||
                paper.status === "committing"
              }
              title={
                paper.status === "processing" ||
                paper.status === "committing"
                  ? "纸卷正在识别或入库中，暂时不能删除"
                  : "删除纸卷"
              }
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#ecc9c2] bg-white px-3 py-2 text-xs font-medium text-[#a33a2a] transition hover:bg-[#fbe9e7] disabled:cursor-not-allowed disabled:opacity-40"
            >
              {deleting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Trash2 className="h-3.5 w-3.5" />
              )}
              删除
            </button>
          </div>
        </div>

        {(error || paper.error) && (
          <div className="mt-4 flex items-start gap-2 rounded-xl border border-[#ecc9c2] bg-[#fbe9e7] px-4 py-3 text-xs text-[#a33a2a]">
            <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            {error || paper.error}
          </div>
        )}
        {notice && (
          <div className="mt-4 rounded-xl border border-[#d9e4e0] bg-[#eef5f2] px-4 py-2.5 text-xs text-[#2f5d50]">
            {notice}
          </div>
        )}

        <section className="mt-5 rounded-2xl border border-[#e5ded1] bg-white/70 p-4">
          <div className="flex items-center justify-between gap-3">
            <div className="text-xs font-medium">
              {paper.message || STATUS_LABEL[paper.status]}
            </div>
            <span className="text-[10px] text-muted">
              {formatRelative(paper.created_at)}
            </span>
          </div>
          <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-[#e7e1d6]">
            <div
              className={cn(
                "h-full rounded-full transition-all",
                paper.status === "failed" ? "bg-[#a33a2a]" : "bg-[#b08244]",
              )}
              style={{ width: `${Math.max(2, paper.progress * 100)}%` }}
            />
          </div>

          <div className="mt-4 flex flex-wrap gap-2">
            {paper.pages.map((page) => (
              <a
                key={page.id}
                href={`${API_BASE}${page.image_url}`}
                target="_blank"
                rel="noreferrer"
                title={page.error || undefined}
                className="group relative block overflow-hidden rounded-lg border border-line bg-white"
              >
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={`${API_BASE}${page.image_url}`}
                  alt={`第 ${page.order_index} 页`}
                  loading="lazy"
                  className="h-28 w-24 object-cover"
                />
                <span className="absolute bottom-0 left-0 right-0 bg-black/45 px-1 py-0.5 text-[9px] text-white">
                  第 {page.order_index} 页
                  {page.status === "failed"
                    ? page.error_kind === "transient"
                      ? " · 自动重试中"
                      : " · 失败"
                    : ""}
                </span>
              </a>
            ))}
          </div>

          {paper.pages.some((page) => page.status === "failed") && (
            <div className="mt-3 flex flex-wrap gap-2">
              {paper.pages
                .filter((page) => page.status === "failed")
                .map((page) => (
                  <button
                    key={page.id}
                    type="button"
                    onClick={async () => {
                      await retryPaperPage(paper.id, page.id, userId);
                      await load();
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border border-line bg-white px-2.5 py-1.5 text-[10px]"
                  >
                    <RotateCcw className="h-3 w-3" />
                    {page.error_kind === "transient"
                      ? `立即重试第 ${page.order_index} 页`
                      : `重试第 ${page.order_index} 页`}
                  </button>
                ))}
            </div>
          )}

          {paper.status === "draft" && paper.pages.length > 0 && (
            <button
              type="button"
              onClick={() => void handleProcess()}
              disabled={processing}
              className="mt-4 inline-flex items-center gap-2 rounded-xl bg-ink px-4 py-2 text-xs font-medium text-white disabled:opacity-50"
            >
              {processing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <ImageIcon className="h-3.5 w-3.5" />
              )}
              开始识别
            </button>
          )}

          {paper.status === "failed" && paper.pages.length > 0 && (
            <button
              type="button"
              onClick={() => void handleProcess()}
              className="mt-4 inline-flex items-center gap-2 rounded-xl border border-line bg-white px-4 py-2 text-xs font-medium"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              重新识别全部
            </button>
          )}
        </section>

        {paper.status === "committed" && result && (
          <section className="mt-4 rounded-2xl border border-[#bfd8cc] bg-[#eef5f2] p-4 text-xs text-[#2f5d50]">
            <div className="flex items-center gap-2 font-medium">
              <CheckCircle2 className="h-4 w-4" />
              已入库 {result.imported ?? 0} 道题
              {result.duplicates ? `，${result.duplicates} 道与题库重复已关联` : ""}
              {result.skipped ? `，${result.skipped} 道未通过校验已跳过` : ""}
            </div>
            <div className="mt-2 flex flex-wrap gap-3">
              {result.attempt_id && (
                <Link
                  href={`/exams/${result.exam_id}/report/${result.attempt_id}`}
                  className="underline"
                >
                  查看批改报告
                </Link>
              )}
              <Link href="/questions" className="underline">
                去题库查看
              </Link>
            </div>
          </section>
        )}

        {canCommit && (
          <section className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#e5ded1] bg-white/70 px-4 py-3">
            <div className="text-xs text-[#6b6459]">
              已选 {included.length} 道题
              {missingKp > 0 && (
                <span className="ml-2 text-[#a33a2a]">
                  {missingKp} 道还没选知识点
                </span>
              )}
              {warnings > 0 && (
                <span className="ml-2 text-[#8a6a24]">
                  {warnings} 条识别警告
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={() => void handleCommit()}
              disabled={committing || included.length === 0 || missingKp > 0}
              className="inline-flex items-center gap-2 rounded-xl bg-ink px-4 py-2.5 text-xs font-medium text-white disabled:opacity-50"
            >
              {committing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5" />
              )}
              {paper.status === "failed" ? "重新提交" : "确认入库并同步学情"}
            </button>
          </section>
        )}

        {paper.status === "needs_review" && paper.questions.length === 0 && (
          <p className="mt-4 rounded-xl border border-dashed border-[#d8d0c4] bg-white/50 px-4 py-6 text-xs text-[#8a8475]">
            没有识别到题目，检查照片后重试。
          </p>
        )}

        <div className="mt-4 space-y-4">
          {paper.questions.map((question) => (
            <QuestionCard
              key={question.id}
              paperId={paper.id}
              userId={userId}
              question={question}
              nodes={nodes}
              kpName={kpName(question.knowledge_point_id)}
              editable={paper.status === "needs_review" || paper.status === "failed"}
              onSaved={handleSaved}
              onError={setError}
            />
          ))}
        </div>
      </div>
    </main>
  );
}

function QuestionCard({
  paperId,
  userId,
  question,
  nodes,
  kpName,
  editable,
  onSaved,
  onError,
}: {
  paperId: string;
  userId: string;
  question: PaperQuestion;
  nodes: KnowledgeNode[];
  kpName: string;
  editable: boolean;
  onSaved: (question: PaperQuestion) => void;
  onError: (message: string) => void;
}) {
  const [open, setOpen] = useState(true);
  const [saving, setSaving] = useState(false);
  const [included, setIncluded] = useState(question.included);
  const [type, setType] = useState(question.type);
  const [stem, setStem] = useState(question.stem);
  const [options, setOptions] = useState(question.options);
  const [studentValue, setStudentValue] = useState(
    answerValue(question.student_answer),
  );
  const [studentText, setStudentText] = useState(
    answerText(question.student_answer),
  );
  const [correctValue, setCorrectValue] = useState(
    answerValue(question.correct_answer),
  );
  const [correctReference, setCorrectReference] = useState(
    answerReference(question.correct_answer) ||
      answerText(question.correct_answer) ||
      answerValue(question.correct_answer),
  );
  const [rubric, setRubric] = useState(question.rubric);
  const [score, setScore] = useState(String(question.score));
  const [maxScore, setMaxScore] = useState(String(question.max_score));
  const [comment, setComment] = useState(question.comment);
  const [module, setModule] = useState(question.module);
  const [tags, setTags] = useState(tagsText(question.tags));
  const [kpId, setKpId] = useState(question.knowledge_point_id);

  useEffect(() => {
    setIncluded(question.included);
    setType(question.type);
    setStem(question.stem);
    setOptions(question.options);
    setStudentValue(answerValue(question.student_answer));
    setStudentText(answerText(question.student_answer));
    setCorrectValue(answerValue(question.correct_answer));
    setCorrectReference(
      answerReference(question.correct_answer) ||
        answerText(question.correct_answer) ||
        answerValue(question.correct_answer),
    );
    setRubric(question.rubric);
    setScore(String(question.score));
    setMaxScore(String(question.max_score));
    setComment(question.comment);
    setModule(question.module);
    setTags(tagsText(question.tags));
    setKpId(question.knowledge_point_id);
  }, [question]);

  const save = async (overrides: Record<string, unknown> = {}) => {
    if (!editable) return;
    setSaving(true);
    try {
      const updated = await updatePaperQuestion(
        paperId,
        question.id,
        {
          stem,
          type,
          options,
          student_answer: { value: studentValue, text: studentText },
          correct_answer: {
            value: correctValue,
            reference: correctReference,
          },
          rubric,
          score: Number(score) || 0,
          max_score: Number(maxScore) || 0,
          comment,
          module,
          tags: parseTags(tags),
          knowledge_point_id: kpId,
          included,
          ...overrides,
        },
        userId,
      );
      onSaved(updated);
    } catch (err) {
      onError(err instanceof Error ? err.message : "保存这道题失败");
    } finally {
      setSaving(false);
    }
  };

  const objective = type !== "short";
  const kpCandidates = question.kp_candidates ?? [];

  return (
    <section className="overflow-hidden rounded-2xl border border-[#e5ded1] bg-white/75">
      <div className="flex flex-wrap items-center gap-2 border-b border-[#ece6da] px-4 py-2.5">
        <button
          type="button"
          onClick={() => setOpen((prev) => !prev)}
          className="flex items-center gap-1.5 text-xs font-medium"
        >
          <ChevronDown
            className={cn("h-3.5 w-3.5 transition", open && "rotate-180")}
          />
          {question.number ? `第 ${question.number} 题` : `第 ${question.order_index + 1} 题`}
        </button>
        <span className="rounded-full bg-[#f1ece2] px-2 py-0.5 text-[9px]">
          {TYPE_LABEL[type] ?? type}
        </span>
        <span className="text-[9px] text-muted">
          第 {question.page_order} 页 · 置信度{" "}
          {Math.round(question.confidence * 100)}%
        </span>
        {question.has_figure && (
          <span className="rounded-full bg-[#e6edf5] px-2 py-0.5 text-[9px] text-[#3f5f7f]">
            含图形
          </span>
        )}
        {question.warnings.length > 0 && (
          <span className="inline-flex items-center gap-1 rounded-full bg-[#fff4dd] px-2 py-0.5 text-[9px] text-[#8a6a24]">
            <TriangleAlert className="h-2.5 w-2.5" />
            {question.warnings.length} 条提示
          </span>
        )}
        <label className="ml-auto inline-flex items-center gap-1.5 text-[10px]">
          <input
            type="checkbox"
            checked={included}
            disabled={!editable}
            onChange={(event) => {
              const checked = event.target.checked;
              setIncluded(checked);
              void save({ included: checked });
            }}
          />
          入库
        </label>
        {saving && <Loader2 className="h-3 w-3 animate-spin text-muted" />}
      </div>

      {open && (
        <div className="grid gap-4 p-4 md:grid-cols-[220px_minmax(0,1fr)]">
          <div className="space-y-2">
            {question.crop_url ? (
              <a
                href={`${API_BASE}${question.crop_url}`}
                target="_blank"
                rel="noreferrer"
                className="block overflow-hidden rounded-lg border border-line bg-white"
              >
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={`${API_BASE}${question.crop_url}`}
                  alt="题目原图"
                  loading="lazy"
                  className="w-full object-contain"
                />
              </a>
            ) : (
              <div className="rounded-lg border border-dashed border-line px-3 py-6 text-center text-[10px] text-muted">
                没有裁剪图
              </div>
            )}
            {question.warnings.length > 0 && (
              <div className="rounded-lg bg-[#fffaf0] px-2.5 py-2 text-[10px] leading-4 text-[#8a6a24]">
                {question.warnings.map((item, index) => (
                  <div key={`${item}-${index}`}>· {item}</div>
                ))}
              </div>
            )}
            <div className="rounded-lg bg-[#faf7f1] px-2.5 py-2 text-[10px] leading-4 text-[#6b6459]">
              知识点：{kpName || question.knowledge_point_name || "未选择"}
            </div>
          </div>

          <div className="space-y-3">
            <label className="block">
              <span className="mb-1 block text-[10px] font-medium text-muted">
                题干
              </span>
              <textarea
                className={cn(fieldClass, "min-h-[70px]")}
                value={stem}
                disabled={!editable}
                onChange={(event) => setStem(event.target.value)}
                onBlur={() => void save()}
              />
            </label>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1 block text-[10px] font-medium text-muted">
                  题型
                </span>
                <select
                  className={fieldClass}
                  value={type}
                  disabled={!editable}
                  onChange={(event) => {
                    const value = event.target.value as PaperQuestion["type"];
                    setType(value);
                    void save({ type: value });
                  }}
                >
                  <option value="single">单选</option>
                  <option value="multiple">多选</option>
                  <option value="short">主观</option>
                </select>
              </label>
              <label className="block">
                <span className="mb-1 block text-[10px] font-medium text-muted">
                  模块
                </span>
                <input
                  className={fieldClass}
                  value={module}
                  disabled={!editable}
                  onChange={(event) => setModule(event.target.value)}
                  onBlur={() => void save()}
                />
              </label>
            </div>

            {objective && (
              <div className="space-y-2">
                <div className="text-[10px] font-medium text-muted">
                  选项
                </div>
                {options.map((option, index) => (
                  <div key={`${option.key}-${index}`} className="flex gap-2">
                    <input
                      className={cn(fieldClass, "w-12 text-center")}
                      value={option.key}
                      disabled={!editable}
                      onChange={(event) =>
                        setOptions((prev) =>
                          prev.map((item, position) =>
                            position === index
                              ? {
                                  ...item,
                                  key: event.target.value.toUpperCase(),
                                }
                              : item,
                          ),
                        )
                      }
                      onBlur={() => void save()}
                    />
                    <input
                      className={fieldClass}
                      value={option.text}
                      disabled={!editable}
                      onChange={(event) =>
                        setOptions((prev) =>
                          prev.map((item, position) =>
                            position === index
                              ? { ...item, text: event.target.value }
                              : item,
                          ),
                        )
                      }
                      onBlur={() => void save()}
                    />
                    {editable && (
                      <button
                        type="button"
                        onClick={() => {
                          const next = options.filter(
                            (_, position) => position !== index,
                          );
                          setOptions(next);
                          void save({ options: next });
                        }}
                        className="text-[#a33a2a]"
                        aria-label="删除选项"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                ))}
                {editable && (
                  <button
                    type="button"
                    onClick={() =>
                      setOptions((prev) => [
                        ...prev,
                        {
                          key: String.fromCharCode(65 + prev.length),
                          text: "",
                        },
                      ])
                    }
                    className="text-[10px] text-[#3f5f7f] underline"
                  >
                    添加选项
                  </button>
                )}
              </div>
            )}

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1 block text-[10px] font-medium text-muted">
                  学生作答
                </span>
                {objective ? (
                  <input
                    className={fieldClass}
                    value={studentValue}
                    disabled={!editable}
                    placeholder="B"
                    onChange={(event) => setStudentValue(event.target.value)}
                    onBlur={() => void save()}
                  />
                ) : (
                  <textarea
                    className={cn(fieldClass, "min-h-[70px]")}
                    value={studentText}
                    disabled={!editable}
                    onChange={(event) => setStudentText(event.target.value)}
                    onBlur={() => void save()}
                  />
                )}
              </label>
              <label className="block">
                <span className="mb-1 block text-[10px] font-medium text-muted">
                  正确答案
                </span>
                {objective ? (
                  <input
                    className={fieldClass}
                    value={correctValue}
                    disabled={!editable}
                    placeholder="C"
                    onChange={(event) => setCorrectValue(event.target.value)}
                    onBlur={() => void save()}
                  />
                ) : (
                  <textarea
                    className={cn(fieldClass, "min-h-[70px]")}
                    value={correctReference}
                    disabled={!editable}
                    onChange={(event) =>
                      setCorrectReference(event.target.value)
                    }
                    onBlur={() => void save()}
                  />
                )}
              </label>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <label className="block">
                <span className="mb-1 block text-[10px] font-medium text-muted">
                  得分
                </span>
                <input
                  type="number"
                  step="0.5"
                  className={fieldClass}
                  value={score}
                  disabled={!editable}
                  onChange={(event) => setScore(event.target.value)}
                  onBlur={() => void save()}
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-[10px] font-medium text-muted">
                  满分
                </span>
                <input
                  type="number"
                  step="0.5"
                  className={fieldClass}
                  value={maxScore}
                  disabled={!editable}
                  onChange={(event) => setMaxScore(event.target.value)}
                  onBlur={() => void save()}
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-[10px] font-medium text-muted">
                  标签
                </span>
                <input
                  className={fieldClass}
                  value={tags}
                  disabled={!editable}
                  placeholder="牛吃草、工程问题"
                  onChange={(event) => setTags(event.target.value)}
                  onBlur={() => void save()}
                />
              </label>
            </div>

            <label className="block">
              <span className="mb-1 block text-[10px] font-medium text-muted">
                评语 / 讲解
              </span>
              <textarea
                className={cn(fieldClass, "min-h-[60px]")}
                value={comment}
                disabled={!editable}
                onChange={(event) => setComment(event.target.value)}
                onBlur={() => void save()}
              />
            </label>

            {!objective && rubric.length > 0 && (
              <div className="space-y-2">
                <div className="text-[10px] font-medium text-muted">
                  评分点
                </div>
                {rubric.map((point, index) => (
                  <div key={`${point.point}-${index}`} className="flex gap-2">
                    <input
                      className={fieldClass}
                      value={point.point}
                      disabled={!editable}
                      onChange={(event) =>
                        setRubric((prev) =>
                          prev.map((item, position) =>
                            position === index
                              ? { ...item, point: event.target.value }
                              : item,
                          ),
                        )
                      }
                      onBlur={() => void save()}
                    />
                    <input
                      type="number"
                      step="0.5"
                      className={cn(fieldClass, "w-20")}
                      value={point.score}
                      disabled={!editable}
                      onChange={(event) =>
                        setRubric((prev) =>
                          prev.map((item, position) =>
                            position === index
                              ? {
                                  ...item,
                                  score: Number(event.target.value) || 0,
                                }
                              : item,
                          ),
                        )
                      }
                      onBlur={() => void save()}
                    />
                  </div>
                ))}
              </div>
            )}

            <div className="space-y-2">
              <div className="text-[10px] font-medium text-muted">
                知识点
              </div>
              {kpCandidates.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {kpCandidates.map((candidate) => (
                    <button
                      key={candidate.id}
                      type="button"
                      disabled={!editable}
                      onClick={() => {
                        setKpId(candidate.id);
                        void save({ knowledge_point_id: candidate.id });
                      }}
                      className={cn(
                        "rounded-full border px-2 py-0.5 text-[9px]",
                        kpId === candidate.id
                          ? "border-[#9fc4b1] bg-[#eef5f2] text-[#2f5d50]"
                          : "border-line bg-white text-[#6b6459]",
                      )}
                    >
                      {candidate.name} {Math.round(candidate.score * 100)}%
                    </button>
                  ))}
                </div>
              )}
              <select
                className={fieldClass}
                value={kpId}
                disabled={!editable}
                onChange={(event) => {
                  const value = event.target.value;
                  setKpId(value);
                  void save({ knowledge_point_id: value });
                }}
              >
                <option value="">未选择知识点</option>
                {nodes.map((node) => (
                  <option key={node.id} value={node.id}>
                    {node.name}（{node.module}）
                  </option>
                ))}
              </select>
            </div>

            {editable && (
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={() => void save()}
                  disabled={saving}
                  className="inline-flex items-center gap-1 rounded-lg border border-line bg-white px-2.5 py-1.5 text-[10px]"
                >
                  {saving ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Save className="h-3 w-3" />
                  )}
                  保存这道题
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
