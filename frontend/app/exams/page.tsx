"use client";

import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  ClipboardList,
  Clock3,
  FileText,
  Loader2,
  Play,
  Sparkles,
  Target,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { API_BASE, fetchAttempts, deleteExam, fetchExams, fetchPaperSets, generateExam, generateExamFromSet } from "@/lib/api";
import type { AttemptSummary, ExamSummary, PaperSet } from "@/lib/types";
import { cn, formatRelative } from "@/lib/utils";
import { useUserId } from "@/lib/user";

const DIFFICULTY_LABELS: Record<string, string> = {
  easy: "简单",
  medium: "中等",
  hard: "困难",
  mixed: "混合",
};

const SET_STATUS_LABELS: Record<string, string> = {
  detected: "待解析",
  extracting: "解析中",
  ready: "已就绪",
  partial: "部分完成",
  failed: "失败",
};

const SET_STATUS_CLASS: Record<string, string> = {
  detected: "bg-[#f0ebe1] text-[#6b6459]",
  extracting: "bg-[#fff4dd] text-[#8a6a24]",
  ready: "bg-[#e1efe8] text-[#2f5d50]",
  partial: "bg-[#fff4dd] text-[#8a6a24]",
  failed: "bg-[#fbe9e7] text-[#a33a2a]",
};

const MODULE_OPTIONS: Record<string, string[]> = {
  行测: [
    "资料分析",
    "言语理解与表达",
    "数量关系",
    "判断推理",
    "常识判断",
  ],
  申论: ["归纳概括", "综合分析", "提出对策", "贯彻执行", "文章写作"],
};

const fieldClass =
  "w-full rounded-xl border border-line bg-white px-3 py-2.5 text-sm text-ink outline-none transition focus:border-[#cfc4b5] focus:ring-2 focus:ring-[#efe7da]";

export default function ExamsPage() {
  const router = useRouter();
  const userId = useUserId();
  const [exams, setExams] = useState<ExamSummary[]>([]);
  const [attempts, setAttempts] = useState<AttemptSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{
    kind: "success" | "error" | "info";
    text: string;
  } | null>(null);
  const [mode, setMode] = useState<"custom" | "set">("custom");
  const [paperSets, setPaperSets] = useState<PaperSet[]>([]);
  const [setsLoading, setSetsLoading] = useState(true);
  const [selectedSetId, setSelectedSetId] = useState("");
  const [setModeBusy, setSetModeBusy] = useState(false);
  const [examFilter, setExamFilter] = useState<"all" | "set" | "generated">(
    "all",
  );

  const [subject, setSubject] = useState("行测");
  const [module, setModule] = useState("资料分析");
  const [questionCount, setQuestionCount] = useState(30);
  const [minutes, setMinutes] = useState(35);
  const [difficulty, setDifficulty] = useState<
    "easy" | "medium" | "hard" | "mixed"
  >("medium");
  const [aiCount, setAiCount] = useState(0);

  const refresh = useCallback(async () => {
    try {
      const [examList, attemptList] = await Promise.all([
        fetchExams(),
        fetchAttempts(userId),
      ]);
      setExams(examList.filter((exam) => exam.source !== "paper"));
      setAttempts(attemptList);
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "加载考试中心失败",
      });
    } finally {
      setLoading(false);
    }
  }, [userId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    fetchPaperSets()
      .then((rows) => {
        setPaperSets(rows);
        const target = new URLSearchParams(window.location.search).get("set");
        if (target) {
          setMode("set");
          setSelectedSetId(target);
        } else if (rows.length) {
          setSelectedSetId(rows[0].id);
        }
      })
      .catch((error) => {
        setNotice({
          kind: "error",
          text: error instanceof Error ? error.message : "加载套卷失败",
        });
      })
      .finally(() => setSetsLoading(false));
  }, []);

  const selectedSet = paperSets.find((item) => item.id === selectedSetId);

  const handleSetExam = async () => {
    if (!selectedSet) return;
    setSetModeBusy(true);
    setNotice(null);
    try {
      const exam = await generateExamFromSet(selectedSet.id);
      router.push(`/exams/${encodeURIComponent(exam.id)}`);
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "生成套卷失败",
      });
    } finally {
      setSetModeBusy(false);
    }
  };

  const handleGenerate = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const exam = await generateExam({
        subject,
        module,
        question_count: questionCount,
        duration_minutes: minutes,
        difficulty,
        ai_count: Math.min(aiCount, questionCount, 10),
        user_id: userId,
      });
      if (exam.warning) {
        setNotice({ kind: "error", text: exam.warning });
        await refresh();
        setBusy(false);
        return;
      }
      router.push(`/exams/${encodeURIComponent(exam.id)}`);
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "生成试卷失败",
      });
      setBusy(false);
    }
  };

  const gradedAttempts = attempts.filter((item) => item.status === "graded");
  const inProgress = attempts.filter((item) => item.status === "in_progress");
  const visibleExams = exams.filter((exam) =>
    examFilter === "all"
      ? true
      : examFilter === "set"
        ? exam.source === "paper_set"
        : exam.source !== "paper_set",
  );

  const handleDeleteExam = async (exam: ExamSummary) => {
    if (
      !window.confirm(
        `删除试卷《${exam.title}》？相关作答记录会一起删除，且不可恢复。`,
      )
    ) {
      return;
    }
    setBusy(true);
    setNotice(null);
    try {
      await deleteExam(exam.id);
      setNotice({ kind: "success", text: `已删除试卷：${exam.title}` });
      await refresh();
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "删除试卷失败",
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-dvh bg-[var(--background)] text-ink">
      <header className="sticky top-0 z-10 border-b border-line bg-[#f7f4ee]/90 backdrop-blur">
        <div className="mx-auto flex h-16 w-full max-w-6xl items-center justify-between px-4 sm:px-6">
          <Link
            href="/"
            className="flex items-center gap-2 text-sm font-medium text-ink"
          >
            <ArrowLeft className="h-4 w-4" />
            返回对话
          </Link>
          <div className="text-sm font-semibold">考试中心</div>
          <Link href="/settings" className="text-xs text-muted">
            设置
          </Link>
        </div>
      </header>

      <main className="mx-auto w-full max-w-6xl px-4 py-7 sm:px-6">
        <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">考试中心</h1>
            <p className="mt-1 text-sm text-muted">
              按条件或按套卷组卷、限时作答、交卷后自动判分。覆盖行测五模块与申论主观题，
              可按需从网上搜集真实题目。
            </p>
          </div>
          <div className="flex flex-wrap gap-2 text-xs">
            <Link href="/exams/mistakes" className="rounded-xl border border-line bg-paper px-3 py-2 text-sm font-medium">
              错题集
            </Link>
            <Stat icon={FileText} label="试卷" value={exams.length} />
            <Stat icon={ClipboardList} label="已批改" value={gradedAttempts.length} />
            {inProgress.length > 0 && (
              <Stat
                icon={Clock3}
                label="进行中"
                value={inProgress.length}
                accent
              />
            )}
          </div>
        </div>

        {notice && (
          <div
            className={cn(
              "mb-5 flex items-start gap-2 rounded-xl border px-4 py-3 text-sm",
              notice.kind === "success"
                ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                : notice.kind === "info"
                  ? "border-[#f0d9a8] bg-[#fffaf0] text-[#8a6a24]"
                  : "border-red-200 bg-red-50 text-red-800",
            )}
          >
            {notice.kind === "success" ? (
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
            ) : notice.kind === "info" ? (
              <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin" />
            ) : (
              <Target className="mt-0.5 h-4 w-4 shrink-0" />
            )}
            <span>{notice.text}</span>
          </div>
        )}

        <div className="grid gap-5 lg:grid-cols-[0.9fr_1.1fr]">
          <section className="rounded-2xl border border-line bg-paper p-5">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold">生成一套卷</h2>
                <p className="mt-1 text-xs text-muted">
                  默认按“资料分析、30 题、35 分钟、中等”生成。
                </p>
              </div>
              <Sparkles className="h-5 w-5 text-accent" />
            </div>

            <div className="mt-3 inline-flex rounded-lg bg-[#ece7dc] p-1 text-[11px]">
              {(["custom", "set"] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => setMode(value)}
                  className={cn(
                    "rounded-md px-3 py-1.5 font-medium transition",
                    mode === value
                      ? "bg-white text-ink shadow-sm"
                      : "text-muted hover:text-ink",
                  )}
                >
                  {value === "custom" ? "按条件" : "按套卷"}
                </button>
              ))}
            </div>

            {mode === "custom" && (
              <>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  科目
                </span>
                <select
                  className={fieldClass}
                  value={subject}
                  onChange={(event) => {
                    const next = event.target.value;
                    setSubject(next);
                    setModule(MODULE_OPTIONS[next][0]);
                  }}
                >
                  <option value="行测">行测</option>
                  <option value="申论">申论</option>
                </select>
              </label>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  模块
                </span>
                <select
                  className={fieldClass}
                  value={module}
                  onChange={(event) => setModule(event.target.value)}
                >
                  {(MODULE_OPTIONS[subject] ?? []).map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  题量
                </span>
                <input
                  type="number"
                  min={1}
                  max={60}
                  className={fieldClass}
                  value={questionCount}
                  onChange={(event) =>
                    setQuestionCount(Number(event.target.value) || 1)
                  }
                />
              </label>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  限时（分钟）
                </span>
                <input
                  type="number"
                  min={5}
                  max={180}
                  className={fieldClass}
                  value={minutes}
                  onChange={(event) =>
                    setMinutes(Number(event.target.value) || 5)
                  }
                />
              </label>
              <label className="block sm:col-span-2">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  难度
                </span>
                <select
                  className={fieldClass}
                  value={difficulty}
                  onChange={(event) =>
                    setDifficulty(
                      event.target.value as
                        | "easy"
                        | "medium"
                        | "hard"
                        | "mixed",
                    )
                  }
                >
                  <option value="easy">简单</option>
                  <option value="medium">中等</option>
                  <option value="hard">困难</option>
                  <option value="mixed">混合</option>
                </select>
              </label>
              <label className="block sm:col-span-2">
                <span className="mb-1.5 flex items-center justify-between text-xs font-medium text-ink">
                  <span>AI 网上选题数量</span>
                  <span className="text-[10px] font-normal text-muted">
                    0 = 只用题库
                  </span>
                </span>
                <input
                  type="number"
                  min={0}
                  max={10}
                  className={fieldClass}
                  value={aiCount}
                  onChange={(event) =>
                    setAiCount(
                      Math.max(0, Math.min(10, Number(event.target.value) || 0)),
                    )
                  }
                />
                <span className="mt-1 block text-[10px] leading-4 text-muted">
                  需要配置真实 LLM；演示模式或调用失败会自动回退题库并提示。
                </span>
              </label>
            </div>

            <button
              type="button"
              onClick={() => void handleGenerate()}
              disabled={busy}
              className="mt-4 flex w-full items-center justify-center gap-2 rounded-xl bg-ink px-4 py-2.5 text-sm font-medium text-white transition hover:opacity-90 disabled:opacity-60"
            >
              {busy ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Play className="h-4 w-4" />
              )}
              生成并开始考试
            </button>
            <p className="mt-2 text-center text-[10px] text-muted">
              题量 30 时会包含 2 道主观题，总分 100。
            </p>
              </>
            )}

            {mode === "set" && (
              <div className="mt-4 space-y-3">
                {setsLoading ? (
                  <div className="flex items-center gap-2 rounded-xl border border-dashed border-line px-3 py-4 text-xs text-muted">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    正在加载套卷…
                  </div>
                ) : paperSets.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-line px-3 py-5 text-xs leading-5 text-muted">
                    还没有检测到套卷。先在资料库上传「题本 PDF + 答案 PDF」，系统会自动识别。
                  </div>
                ) : (
                  <>
                    <label className="block">
                      <span className="mb-1.5 block text-xs font-medium text-ink">
                        选择套卷
                      </span>
                      <select
                        className={fieldClass}
                        value={selectedSetId}
                        onChange={(event) =>
                          setSelectedSetId(event.target.value)
                        }
                      >
                        <option value="">请选择一套</option>
                        {Array.from(
                          new Set(
                            paperSets.map(
                              (item) => item.material_title || "未命名资料",
                            ),
                          ),
                        ).map((title) => (
                          <optgroup key={title} label={title}>
                            {paperSets
                              .filter(
                                (item) =>
                                  (item.material_title || "未命名资料") === title,
                              )
                              .map((item) => (
                                <option key={item.id} value={item.id}>
                                  {item.title}（
                                  {item.question_count ||
                                    item.expected_count ||
                                    0}{" "}
                                  题 ·{" "}
                                  {SET_STATUS_LABELS[item.status] ??
                                    item.status}
                                  ）
                                </option>
                              ))}
                          </optgroup>
                        ))}
                      </select>
                    </label>

                    {selectedSet && (
                      <div className="rounded-xl border border-line bg-[#faf7f1] px-3 py-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink">
                            {selectedSet.title}
                          </span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[9px] font-medium ${
                              SET_STATUS_CLASS[selectedSet.status] ??
                              SET_STATUS_CLASS.detected
                            }`}
                          >
                            {SET_STATUS_LABELS[selectedSet.status] ??
                              selectedSet.status}
                          </span>
                        </div>
                        <div className="mt-1 text-[10px] leading-4 text-muted">
                          PDF 第 {selectedSet.start_page}–{selectedSet.end_page}{" "}
                          页 · 已解析 {selectedSet.question_count}/
                          {selectedSet.expected_count || "?"} 题 · 答案{" "}
                          {selectedSet.answer_count} 个
                        </div>
                        {selectedSet.answer_count === 0 && (
                          <p className="mt-1 text-xs text-muted">请先在资料库为这套卷匹配或录入答案。</p>
                        )}
                      </div>
                    )}

                    {selectedSet && selectedSet.start_page > 0 && selectedSet.end_page >= selectedSet.start_page && (
                      <PaperSetSourcePreview key={selectedSet.id} paperSet={selectedSet} />
                    )}
                    <button
                      type="button"
                      onClick={() => void handleSetExam()}
                      disabled={setModeBusy || !selectedSet || selectedSet.answer_count === 0}
                      className="flex w-full items-center justify-center gap-2 rounded-xl bg-ink px-4 py-2.5 text-sm font-medium text-white transition hover:opacity-90 disabled:opacity-60"
                    >
                      {setModeBusy ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Play className="h-4 w-4" />
                      )}
                      {setModeBusy ? "正在准备套卷…" : "开始原卷作答"}
                    </button>
                    <p className="text-center text-[10px] leading-4 text-muted">
                      阅读 PDF 原卷，在电子答题卡选择答案，交卷后按答案册批改。
                    </p>
                  </>
                )}
              </div>
            )}
          </section>

          <section className="rounded-2xl border border-line bg-paper p-5">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold">最近试卷</h2>
              <div className="flex flex-wrap items-center gap-2">
                <div className="inline-flex rounded-lg bg-[#ece7dc] p-1 text-[10px]">
                  {(
                    [
                      ["all", "全部"],
                      ["set", "套卷"],
                      ["generated", "普通"],
                    ] as const
                  ).map(([value, label]) => (
                    <button
                      key={value}
                      type="button"
                      onClick={() => setExamFilter(value)}
                      className={cn(
                        "rounded-md px-2 py-1 font-medium transition",
                        examFilter === value
                          ? "bg-white text-ink shadow-sm"
                          : "text-muted hover:text-ink",
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <span className="text-[10px] text-muted">
                  {visibleExams.length} 份
                </span>
              </div>
            </div>
            {loading ? (
              <div className="flex items-center gap-2 rounded-xl border border-dashed border-line px-3 py-4 text-xs text-muted">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                正在加载试卷…
              </div>
            ) : visibleExams.length === 0 ? (
              <div className="rounded-xl border border-dashed border-line px-3 py-5 text-xs leading-5 text-muted">
                {exams.length === 0
                  ? "还没有试卷。左侧生成一套，或在对话里让出卷老师出卷。"
                  : "当前筛选下没有试卷。"}
              </div>
            ) : (
              <div className="space-y-2">
                {visibleExams.map((exam) => (
                  <div
                    key={exam.id}
                    className="flex items-center justify-between gap-3 rounded-xl border border-line bg-white px-3 py-3"
                  >
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium text-ink">
                        {exam.title}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] text-muted">
                        {exam.source === "paper_set" && (
                          <>
                            <span className="rounded-full bg-[#e1efe8] px-1.5 py-0.5 text-[#2f5d50]">
                              套卷
                            </span>
                            <span>·</span>
                          </>
                        )}
                        <span>{exam.question_count} 题</span>
                        <span>·</span>
                        <span>{exam.duration_minutes} 分钟</span>
                        <span>·</span>
                        <span>
                          {DIFFICULTY_LABELS[exam.difficulty] ?? exam.difficulty}
                        </span>
                        {(exam.ai_generated ?? 0) > 0 && (
                          <>
                            <span>·</span>
                            <span className="text-accent">
                              网上选题 {exam.ai_generated} 题
                            </span>
                          </>
                        )}
                        <span>·</span>
                        <span>{formatRelative(exam.created_at) || "刚刚"}</span>
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() => void handleDeleteExam(exam)}
                        disabled={busy}
                        title="删除试卷"
                        className="rounded-lg p-1.5 text-[#a33a2a] transition hover:bg-[#fbe9e7] disabled:opacity-40"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                      <Link
                        href={`/exams/${encodeURIComponent(exam.id)}`}
                        className="rounded-lg bg-accent px-3 py-1.5 text-[11px] font-medium text-white transition hover:opacity-90"
                      >
                        开始
                      </Link>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>

        <section className="mt-5 rounded-2xl border border-line bg-paper p-5">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-base font-semibold">最近作答</h2>
            <span className="text-[10px] text-muted">{attempts.length} 次</span>
          </div>
          {attempts.length === 0 ? (
            <div className="rounded-xl border border-dashed border-line px-3 py-5 text-xs text-muted">
              还没有作答记录。选一套卷开始，交卷后这里会显示成绩和报告。
            </div>
          ) : (
            <div className="space-y-2">
              {attempts.slice(0, 8).map((attempt) => (
                <div
                  key={attempt.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-white px-3 py-3"
                >
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium text-ink">
                      {attempt.exam_title}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] text-muted">
                      <span>
                        {attempt.status === "graded" ? "已批改" : "进行中"}
                      </span>
                      {attempt.status === "graded" && (
                        <>
                          <span>·</span>
                          <span>
                            {attempt.score}/{attempt.total_score} 分
                          </span>
                        </>
                      )}
                      <span>·</span>
                      <span>
                        {formatRelative(
                          attempt.submitted_at ?? attempt.started_at,
                        ) || "刚刚"}
                      </span>
                    </div>
                  </div>
                  {attempt.status === "graded" ? (
                    <Link
                      href={`/exams/${encodeURIComponent(attempt.exam_id)}/report/${encodeURIComponent(attempt.id)}`}
                      className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-line bg-white px-3 py-1.5 text-[11px] font-medium text-ink hover:border-[#cfc4b5]"
                    >
                      看报告
                      <ArrowRight className="h-3 w-3" />
                    </Link>
                  ) : (
                    <Link
                      href={`/exams/${encodeURIComponent(attempt.exam_id)}`}
                      className="shrink-0 rounded-lg bg-ink px-3 py-1.5 text-[11px] font-medium text-white"
                    >
                      继续考试
                    </Link>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}

function Stat({
  icon: Icon,
  label,
  value,
  accent = false,
}: {
  icon: typeof FileText;
  label: string;
  value: number;
  accent?: boolean;
}) {
  return (
    <div
      className={cn(
        "rounded-xl border px-3 py-2",
        accent ? "border-[#f0d9a8] bg-[#fff4dd]" : "border-line bg-paper",
      )}
    >
      <div className="flex items-center gap-1.5 text-lg font-semibold leading-none text-ink">
        <Icon className="h-4 w-4 text-muted" />
        {value}
      </div>
      <div className="mt-1 text-[9px] uppercase tracking-[0.12em] text-muted">
        {label}
      </div>
    </div>
  );
}

function PaperSetSourcePreview({ paperSet }: { paperSet: PaperSet }) {
  const [open, setOpen] = useState(false);
  const [page, setPage] = useState(paperSet.start_page);
  const [questionNo, setQuestionNo] = useState("");
  const [failedUrl, setFailedUrl] = useState("");
  const items = paperSet.review_items ?? [];
  const selected = items.find((item) => String(item.question_no) === questionNo);
  const current = Math.max(paperSet.start_page, Math.min(page, paperSet.end_page));
  const url = `${API_BASE}/api/materials/${encodeURIComponent(paperSet.material_id)}/page-images/${current}`;

  return (
    <details
      className="rounded-xl border border-line px-3 py-2.5"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="cursor-pointer text-sm font-medium text-ink">
        {items.length ? `补看待复核题（${items.length} 道）` : "查看 PDF 原页"}
      </summary>
      {open && (
        <div className="mt-3 space-y-3">
          <p className="text-xs text-muted">原页仅供对照，补看不计分。</p>
          {items.length > 0 && (
            <label className="block text-xs text-muted">
              原题号
              <select
                className={cn(fieldClass, "mt-1")}
                value={questionNo}
                onChange={(event) => {
                  const value = event.target.value;
                  const item = items.find((entry) => String(entry.question_no) === value);
                  setQuestionNo(value);
                  setPage(item?.suggested_page ?? paperSet.start_page);
                }}
              >
                <option value="">浏览整套 PDF</option>
                {items.map((item) => (
                  <option key={item.question_no} value={item.question_no}>
                    原题第 {item.question_no} 题
                  </option>
                ))}
              </select>
            </label>
          )}
          {selected && (
            <p className="text-xs leading-5 text-muted">
              {selected.reason}。{selected.suggested_page
                ? `候选位置为 PDF 第 ${selected.suggested_page} 页，请对照印刷题号。`
                : "没有可靠页码，可以在套卷范围内翻页查找。"}
            </p>
          )}
          <div className="flex items-center justify-between gap-2 text-xs">
            <button type="button" disabled={current <= paperSet.start_page} onClick={() => setPage(current - 1)}
              className="rounded-lg border border-line px-2 py-2 disabled:opacity-40">上一页</button>
            <span aria-live="polite">PDF 第 {current} 页</span>
            <button type="button" disabled={current >= paperSet.end_page} onClick={() => setPage(current + 1)}
              className="rounded-lg border border-line px-2 py-2 disabled:opacity-40">下一页</button>
          </div>
          {failedUrl === url ? (
            <button type="button" onClick={() => setFailedUrl("")} className="text-sm text-accent underline">
              原页加载失败，重试
            </button>
          ) : (
            <a href={url} target="_blank" rel="noreferrer" aria-label={`在新标签页查看 PDF 第 ${current} 页大图`}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img key={url} src={url} alt={`PDF 第 ${current} 页`} onError={() => setFailedUrl(url)}
                className="w-full rounded-lg border border-line bg-white" />
            </a>
          )}
        </div>
      )}
    </details>
  );
}
