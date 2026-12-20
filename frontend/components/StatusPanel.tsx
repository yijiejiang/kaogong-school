"use client";

import {
  ArrowRight,
  Bookmark,
  CalendarDays,
  CheckCircle2,
  ChevronRight,
  Circle,
  Clock3,
  FileText,
  Loader2,
  PlayCircle,
  RefreshCw,
  Sparkles,
  Target,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  fetchAnalyticsOverview,
  fetchAttempts,
  fetchFavoriteKnowledge,
  fetchKnowledgeUnits,
  fetchNotifications,
  fetchPapers,
  fetchWeekPlan,
  togglePlanTask,
} from "@/lib/api";
import type {
  AnalyticsOverview,
  AttemptSummary,
  FavoriteKnowledge,
  PaperSummary,
  PlanTask,
  SettingsBundle,
  WeekPlan,
} from "@/lib/types";
import { cn, examCountdown } from "@/lib/utils";

type StatusPanelProps = {
  settings: SettingsBundle | null;
  userId: string;
  onPrompt: (text: string) => void;
};

const TASK_TYPE_LABELS: Record<string, string> = {
  review: "复习",
  practice: "练习",
  material: "阅读",
  exam: "小卷",
};

const PAPER_STATUS_LABELS: Record<string, string> = {
  draft: "未识别",
  processing: "识别中",
  needs_review: "待确认",
  committing: "入库中",
  failed: "识别失败",
};

function todayISO(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

type ContinueItem = {
  key: string;
  href: string;
  title: string;
  detail: string;
  badge: string;
  kind: "exam" | "paper";
};

export function StatusPanel({ settings, userId, onPrompt }: StatusPanelProps) {
  const profile = settings?.profile;
  const fallbackCountdown = examCountdown(profile?.exam_date);
  const [plan, setPlan] = useState<WeekPlan | null>(null);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [attempts, setAttempts] = useState<AttemptSummary[]>([]);
  const [papers, setPapers] = useState<PaperSummary[]>([]);
  const [favorites, setFavorites] = useState<FavoriteKnowledge[]>([]);
  const [draftUnits, setDraftUnits] = useState(0);
  const [unread, setUnread] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [togglingTaskId, setTogglingTaskId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setRefreshing(true);
    const results = await Promise.allSettled([
      fetchWeekPlan(userId),
      fetchAnalyticsOverview(userId),
      fetchAttempts(userId),
      fetchPapers(userId),
      fetchFavoriteKnowledge({ userId, limit: 300 }),
      fetchKnowledgeUnits({ status: "draft", limit: 200 }),
      fetchNotifications(userId),
    ]);
    const [planRes, overviewRes, attemptsRes, papersRes, favRes, unitRes, noticeRes] =
      results;
    if (planRes.status === "fulfilled") setPlan(planRes.value);
    if (overviewRes.status === "fulfilled") setOverview(overviewRes.value);
    if (attemptsRes.status === "fulfilled") setAttempts(attemptsRes.value);
    if (papersRes.status === "fulfilled") setPapers(papersRes.value);
    if (favRes.status === "fulfilled") setFavorites(favRes.value);
    if (unitRes.status === "fulfilled") setDraftUnits(unitRes.value.length);
    if (noticeRes.status === "fulfilled") setUnread(noticeRes.value.unread);
    setLoadError(
      results.every((item) => item.status === "rejected")
        ? "暂时无法同步学习数据，稍后会自动重试。"
        : null,
    );
    setLoaded(true);
    setRefreshing(false);
  }, [userId]);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, 60000);
    const onFocus = () => void load();
    window.addEventListener("focus", onFocus);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [load]);

  const today = useMemo(() => todayISO(), []);
  const todayTasks = useMemo(
    () => (plan?.tasks ?? []).filter((task) => task.date === today),
    [plan, today],
  );
  const todayDone = todayTasks.filter((task) => task.status === "done").length;
  const todayPercent = todayTasks.length
    ? Math.round((todayDone / todayTasks.length) * 100)
    : 0;
  const pendingPaperCount = useMemo(
    () =>
      papers.filter(
        (paper) =>
          paper.auto_retry ||
          ["draft", "processing", "committing", "needs_review", "failed"].includes(
            paper.status,
          ),
      ).length,
    [papers],
  );

  const continueItems = useMemo(() => {
    const items: ContinueItem[] = [];
    for (const attempt of attempts) {
      if (attempt.status === "in_progress") {
        items.push({
          key: `attempt-${attempt.id}`,
          href: `/exams/${encodeURIComponent(attempt.exam_id)}`,
          title: attempt.exam_title,
          detail: "未完成的试卷",
          badge: "继续作答",
          kind: "exam",
        });
      } else if (attempt.status === "grading") {
        items.push({
          key: `attempt-${attempt.id}`,
          href: `/exams/${encodeURIComponent(attempt.exam_id)}/report/${encodeURIComponent(attempt.id)}`,
          title: attempt.exam_title,
          detail: "批改中，点开查看进度",
          badge: "批改中",
          kind: "exam",
        });
      } else if (attempt.status === "grading_failed") {
        items.push({
          key: `attempt-${attempt.id}`,
          href: `/exams/${encodeURIComponent(attempt.exam_id)}/report/${encodeURIComponent(attempt.id)}`,
          title: attempt.exam_title,
          detail: "点开重试批改",
          badge: "批改失败",
          kind: "exam",
        });
      }
    }
    for (const paper of papers) {
      const pending =
        paper.auto_retry ||
        ["draft", "processing", "committing", "needs_review", "failed"].includes(
          paper.status,
        );
      if (!pending) continue;
      items.push({
        key: `paper-${paper.id}`,
        href: `/paper/${encodeURIComponent(paper.id)}`,
        title: paper.title,
        detail: `${paper.page_count} 页 · ${paper.question_count} 题`,
        badge: paper.auto_retry
          ? "自动修复中"
          : PAPER_STATUS_LABELS[paper.status] ?? "待处理",
        kind: "paper",
      });
    }
    return items.slice(0, 4);
  }, [attempts, papers]);

  const handleToggleTask = async (task: PlanTask) => {
    if (togglingTaskId) return;
    setTogglingTaskId(task.id);
    setActionError(null);
    try {
      const updated = await togglePlanTask(task.id, task.status !== "done", userId);
      setPlan((prev) => {
        if (!prev) return prev;
        const replace = (list: PlanTask[]) =>
          list.map((item) => (item.id === updated.id ? updated : item));
        const tasks = replace(prev.tasks);
        const done = tasks.filter((item) => item.status === "done").length;
        return {
          ...prev,
          tasks,
          days: prev.days.map((day) => ({
            ...day,
            tasks: replace(day.tasks),
          })),
          adherence: {
            done,
            total: tasks.length,
            percent: tasks.length
              ? Math.round((done / tasks.length) * 1000) / 10
              : 0,
          },
        };
      });
    } catch (caught) {
      setActionError(
        caught instanceof Error ? caught.message : "更新任务失败，请稍后重试。",
      );
    } finally {
      setTogglingTaskId(null);
    }
  };

  const stats = overview?.stats;
  const hasStudyData = Boolean(stats && stats.graded_attempts > 0);
  const weakPoints = overview?.weak_points?.slice(0, 3) ?? [];

  return (
    <aside className="hidden w-72 shrink-0 flex-col border-l border-line bg-[#faf7f1] xl:flex">
      <div className="border-b border-line px-5 py-4">
        <div className="flex items-start justify-between gap-2">
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-[#8a8475]">
              备考状态
            </div>
            <div className="mt-3 text-lg font-semibold text-ink">
              {profile?.name || "同学"}
            </div>
          </div>
          <button
            type="button"
            onClick={() => void load()}
            disabled={refreshing}
            title="刷新右侧数据"
            aria-label="刷新右侧数据"
            className="mt-0.5 flex h-7 w-7 items-center justify-center rounded-lg text-[#8a8475] transition hover:bg-[#e7e1d6] disabled:opacity-50"
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", refreshing && "animate-spin")}
            />
          </button>
        </div>
        <div className="mt-1 flex items-center gap-1.5 text-xs text-muted">
          <Target className="h-3.5 w-3.5" />
          {profile?.target_exam || "国考"}
          {(fallbackCountdown || overview?.exam_countdown_days != null) && (
            <>
              <span className="text-[#c9c0b2]">·</span>
              <span>
                {fallbackCountdown ??
                  (overview?.exam_countdown_days != null
                    ? overview.exam_countdown_days === 0
                      ? "今天考试"
                      : overview.exam_countdown_days > 0
                        ? `距考试 ${overview.exam_countdown_days} 天`
                        : `考试已过 ${Math.abs(overview.exam_countdown_days)} 天`
                    : "")}
              </span>
            </>
          )}
        </div>
        {profile?.exam_date && (
          <div className="mt-1 flex items-center gap-1.5 text-[10px] text-[#a59d90]">
            <CalendarDays className="h-3 w-3" />
            {profile.exam_date}
          </div>
        )}
        {settings?.server.mock_mode && (
          <span className="mt-3 inline-flex rounded-full bg-[#e1efe8] px-2 py-0.5 text-[10px] font-medium text-[#2f5d50]">
            本地演示模式
          </span>
        )}
      </div>

      <div className="scrollbar-thin flex-1 space-y-3 overflow-y-auto p-3">
        {!loaded && (
          <div className="flex items-center gap-2 rounded-xl border border-line bg-paper px-3 py-4 text-[11px] text-muted">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            正在同步今日学习数据…
          </div>
        )}
        {loadError && (
          <div className="rounded-xl border border-[#f0d9a8] bg-[#fffaf0] px-3 py-2 text-[10px] leading-4 text-[#8a6a24]">
            {loadError}
          </div>
        )}

        <section className="rounded-xl border border-line bg-paper p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-sm font-medium text-ink">
              <CheckCircle2 className="h-3.5 w-3.5 text-[#2f7a62]" />
              今日任务
            </div>
            <span className="text-[10px] text-muted">
              {todayTasks.length ? `${todayDone}/${todayTasks.length}` : "未安排"}
            </span>
          </div>
          {todayTasks.length > 0 ? (
            <>
              <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-[#eee8dd]">
                <div
                  className="h-full rounded-full bg-[#3f7a66] transition-all"
                  style={{ width: `${todayPercent}%` }}
                />
              </div>
              <div className="mt-2.5 space-y-1.5">
                {todayTasks.slice(0, 4).map((task) => {
                  const isDone = task.status === "done";
                  const isToggling = togglingTaskId === task.id;
                  return (
                    <div
                      key={task.id}
                      className="flex items-start gap-2 rounded-lg border border-line/70 bg-white px-2 py-1.5"
                    >
                      <button
                        type="button"
                        onClick={() => void handleToggleTask(task)}
                        disabled={isToggling}
                        aria-label={isDone ? "标记未完成" : "标记完成"}
                        className="mt-0.5 shrink-0 text-accent disabled:opacity-50"
                      >
                        {isToggling ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : isDone ? (
                          <CheckCircle2 className="h-3.5 w-3.5" />
                        ) : (
                          <Circle className="h-3.5 w-3.5" />
                        )}
                      </button>
                      <div className="min-w-0 flex-1">
                        <div
                          className={cn(
                            "truncate text-[11px] font-medium",
                            isDone ? "text-muted line-through" : "text-ink",
                          )}
                          title={task.title}
                        >
                          {task.title}
                        </div>
                        <div className="mt-0.5 truncate text-[9px] text-muted">
                          {TASK_TYPE_LABELS[task.task_type] ?? "任务"} ·{" "}
                          {task.minutes} 分钟
                          {task.knowledge_point_name
                            ? ` · ${task.knowledge_point_name}`
                            : ""}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
              {todayTasks.length > 4 && (
                <div className="mt-1.5 text-[9px] text-muted">
                  还有 {todayTasks.length - 4} 项今日任务
                </div>
              )}
              {(plan?.tasks.length ?? 0) > 0 && (
                <div className="mt-2 flex items-center justify-between text-[9px] text-muted">
                  <span>
                    本周 {plan?.adherence.done ?? 0}/{plan?.adherence.total ?? 0} 项
                  </span>
                  <Link
                    href="/dashboard"
                    className="inline-flex items-center gap-0.5 hover:text-ink"
                  >
                    看完整计划
                    <ChevronRight className="h-3 w-3" />
                  </Link>
                </div>
              )}
            </>
          ) : (
            <div className="mt-2">
              <p className="text-[11px] leading-5 text-muted">
                {plan?.tasks.length
                  ? "今天没有安排任务，可以到学情看板调整本周计划。"
                  : "还没有本周计划，可以让督导老师按薄弱点排一份。"}
              </p>
              {plan?.tasks.length ? (
                <Link
                  href="/dashboard"
                  className="mt-2 flex w-full items-center justify-between rounded-lg border border-line bg-white px-2.5 py-1.5 text-[10px] font-medium text-ink transition hover:border-[#cfc4b5]"
                >
                  查看学情与计划
                  <ArrowRight className="h-3 w-3" />
                </Link>
              ) : (
                <button
                  type="button"
                  onClick={() =>
                    onPrompt("根据我目前的情况，帮我安排本周的学习计划。")
                  }
                  className="mt-2 flex w-full items-center justify-between rounded-lg bg-ink px-2.5 py-1.5 text-[10px] font-medium text-white transition hover:opacity-90"
                >
                  让督导排计划
                  <ArrowRight className="h-3 w-3" />
                </button>
              )}
            </div>
          )}
          {actionError && (
            <p className="mt-1.5 text-[10px] text-[#a33a2a]">{actionError}</p>
          )}
        </section>

        <section className="rounded-xl border border-line bg-paper p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-sm font-medium text-ink">
              <PlayCircle className="h-3.5 w-3.5 text-[#b08244]" />
              继续学习
            </div>
            <span className="text-[10px] text-muted">
              {continueItems.length ? `${continueItems.length} 项` : ""}
            </span>
          </div>
          {continueItems.length === 0 ? (
            <div className="mt-2">
              <p className="text-[11px] leading-5 text-muted">
                暂时没有进行中的答卷或待确认纸卷。
              </p>
              <div className="mt-2 flex gap-2 text-[10px]">
                <Link
                  href="/exams"
                  className="flex flex-1 items-center justify-center gap-1 rounded-lg border border-line bg-white px-2 py-1.5 font-medium text-ink hover:border-[#cfc4b5]"
                >
                  <FileText className="h-3 w-3" />
                  去考试中心
                </Link>
                <Link
                  href="/paper"
                  className="flex flex-1 items-center justify-center gap-1 rounded-lg border border-line bg-white px-2 py-1.5 font-medium text-ink hover:border-[#cfc4b5]"
                >
                  <FileText className="h-3 w-3" />
                  纸质批改
                </Link>
              </div>
            </div>
          ) : (
            <div className="mt-2 space-y-1.5">
              {continueItems.map((item) => (
                <Link
                  key={item.key}
                  href={item.href}
                  className="flex items-start gap-2 rounded-lg border border-line/70 bg-white px-2.5 py-2 transition hover:border-[#cfc4b5]"
                >
                  {item.kind === "paper" ? (
                    <FileText className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#b08244]" />
                  ) : (
                    <PlayCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#3f5f7f]" />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="min-w-0 flex-1 truncate text-[11px] font-medium text-ink">
                        {item.title}
                      </span>
                      <span className="shrink-0 rounded-full bg-[#f1ece2] px-1.5 py-0.5 text-[9px] text-[#6b6459]">
                        {item.badge}
                      </span>
                    </div>
                    <div className="mt-0.5 truncate text-[9px] text-muted">
                      {item.detail}
                    </div>
                  </div>
                  <ChevronRight className="mt-0.5 h-3 w-3 shrink-0 text-[#a59d90]" />
                </Link>
              ))}
            </div>
          )}
        </section>

        <section className="rounded-xl border border-line bg-paper p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-sm font-medium text-ink">
              <Sparkles className="h-3.5 w-3.5 text-[#3f5f7a]" />
              学情摘要
            </div>
            <Link
              href="/dashboard"
              className="inline-flex items-center gap-0.5 text-[10px] text-muted hover:text-ink"
            >
              详情
              <ChevronRight className="h-3 w-3" />
            </Link>
          </div>
          {hasStudyData && stats ? (
            <>
              <div className="mt-2 grid grid-cols-2 gap-1.5">
                <div className="rounded-lg border border-line/70 bg-white px-2 py-1.5">
                  <div className="text-[9px] text-muted">累计得分率</div>
                  <div className="mt-0.5 text-sm font-semibold text-ink">
                    {stats.accuracy}%
                  </div>
                </div>
                <div className="rounded-lg border border-line/70 bg-white px-2 py-1.5">
                  <div className="text-[9px] text-muted">学习时长</div>
                  <div className="mt-0.5 text-sm font-semibold text-ink">
                    {stats.study_minutes} 分钟
                  </div>
                </div>
                <div className="rounded-lg border border-line/70 bg-white px-2 py-1.5">
                  <div className="text-[9px] text-muted">已练题目</div>
                  <div className="mt-0.5 text-sm font-semibold text-ink">
                    {stats.questions} 题
                  </div>
                </div>
                <div className="rounded-lg border border-line/70 bg-white px-2 py-1.5">
                  <div className="text-[9px] text-muted">知识点覆盖</div>
                  <div className="mt-0.5 text-sm font-semibold text-ink">
                    {stats.coverage}%
                  </div>
                </div>
              </div>
              {weakPoints.length > 0 && (
                <div className="mt-2.5">
                  <div className="text-[9px] font-medium text-[#8a8475]">
                    薄弱知识点
                  </div>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {weakPoints.map((item) => (
                      <span
                        key={item.knowledge_point_id}
                        className="rounded-full border border-[#f0d9a8] bg-[#fffaf0] px-1.5 py-0.5 text-[9px] text-[#8a6a24]"
                      >
                        {item.knowledge_point_name}
                        {typeof item.decayed_score === "number" ||
                        typeof item.score === "number"
                          ? ` · ${Math.round(item.decayed_score ?? item.score ?? 0)}`
                          : ""}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : (
            <div className="mt-2">
              <p className="text-[11px] leading-5 text-muted">
                还没有已批改的练习记录。先做一套诊断卷，这里会显示得分率、学习时长和薄弱点。
              </p>
              <Link
                href="/exams"
                className="mt-2 flex w-full items-center justify-between rounded-lg border border-line bg-white px-2.5 py-1.5 text-[10px] font-medium text-ink transition hover:border-[#cfc4b5]"
              >
                去考试中心
                <ArrowRight className="h-3 w-3" />
              </Link>
            </div>
          )}
        </section>

        <section className="rounded-xl border border-line bg-paper p-3.5">
          <div className="flex items-center gap-1.5 text-sm font-medium text-ink">
            <Clock3 className="h-3.5 w-3.5 text-[#8a6a24]" />
            待处理与收藏
          </div>
          <div className="mt-2 grid grid-cols-2 gap-1.5">
            <Link
              href="/paper"
              className="rounded-lg border border-line/70 bg-white px-2.5 py-2 transition hover:border-[#cfc4b5]"
            >
              <div className="text-[9px] text-muted">待处理纸卷</div>
              <div className="mt-0.5 text-base font-semibold text-ink">
                {pendingPaperCount}
              </div>
            </Link>
            <Link
              href="/knowledge"
              className="rounded-lg border border-line/70 bg-white px-2.5 py-2 transition hover:border-[#cfc4b5]"
            >
              <div className="text-[9px] text-muted">待审核知识</div>
              <div className="mt-0.5 text-base font-semibold text-ink">
                {draftUnits}
              </div>
            </Link>
            <Link
              href="/knowledge"
              className="rounded-lg border border-line/70 bg-white px-2.5 py-2 transition hover:border-[#cfc4b5]"
            >
              <div className="flex items-center gap-1 text-[9px] text-muted">
                <Bookmark className="h-2.5 w-2.5" />
                收藏知识
              </div>
              <div className="mt-0.5 text-base font-semibold text-ink">
                {favorites.length}
              </div>
            </Link>
            <Link
              href="/dashboard"
              className="rounded-lg border border-line/70 bg-white px-2.5 py-2 transition hover:border-[#cfc4b5]"
            >
              <div className="text-[9px] text-muted">未读通知</div>
              <div className="mt-0.5 text-base font-semibold text-ink">
                {unread}
              </div>
            </Link>
          </div>
          {favorites.length > 0 && (
            <Link
              href="/knowledge"
              className="mt-2 flex items-center gap-1.5 rounded-lg bg-[#faf7f1] px-2 py-1.5 text-[10px] text-[#6b6459] transition hover:text-ink"
            >
              <Bookmark className="h-3 w-3 shrink-0 text-[#b08244]" />
              <span className="min-w-0 flex-1 truncate">
                最近收藏：{favorites[0].title}
              </span>
              <ChevronRight className="h-3 w-3 shrink-0" />
            </Link>
          )}
        </section>
      </div>
    </aside>
  );
}
