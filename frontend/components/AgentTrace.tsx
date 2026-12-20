"use client";

import {
  AlertCircle,
  ArrowRight,
  Check,
  ChevronDown,
  Globe,
  Loader2,
  Sparkles,
  Wrench,
} from "lucide-react";
import { useEffect, useState } from "react";

import { agentMeta } from "@/lib/agents";
import type { TraceStep } from "@/lib/types";
import { cn } from "@/lib/utils";

const TOOL_LABELS: Record<string, string> = {
  web_search: "联网搜索",
  read_web_page: "读取网页",
  import_url: "导入网页",
  search_materials: "检索资料库",
  search_knowledge: "检索知识库",
  search_material_chunks: "检索资料内容",
  list_materials: "查看资料",
  reindex_material: "重新索引",
  generate_exam: "生成试卷",
  get_latest_attempt_report: "读取试卷报告",
  get_study_snapshot: "读取学情",
  generate_study_plan: "生成学习计划",
  get_student_context: "读取学生画像",
  list_skill_catalog: "查看技能目录",
  find_skills: "查找技能",
  get_skill_detail: "读取技能",
  load_module_skills: "读取模块技能",
  get_skill_overview: "查看技能掌握度",
  get_knowledge_card: "查看知识卡片",
  list_knowledge_tree: "查看知识树",
  save_knowledge: "保存知识",
  save_favorite_knowledge: "收藏知识",
  save_skill: "保存技能",
  get_material_overview: "查看资料状态",
  get_paper_set_detail: "查看套卷详情",
  read_material_pages: "读取题本页面",
  locate_answer_book_pages: "定位答案册页面",
  read_answer_book_pages: "读取答案册页面",
  read_answer_book_for_set: "读取套卷答案页",
  save_paper_set_answers: "保存套卷答案",
  list_review_questions: "查看待复核题",
  get_question_detail: "查看题目详情",
  lookup_question_answers: "查答案表",
  review_question: "复核题目",
  review_questions_batch: "批量复核题目",
  repair_question_context: "补读作答条件",
  save_question_context: "保存作答材料",
  recrop_question: "重裁题图",
  inspect_question_image: "检查题图",
  reverify_paper_set: "重新复核套卷",
};

const WEB_TOOLS = new Set(["web_search", "read_web_page", "import_url"]);

function agentName(key?: string): string {
  return key ? agentMeta(key).name : "系统";
}

function prettyPayload(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return "";
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (typeof parsed === "string") return parsed;
    return JSON.stringify(parsed, null, 2);
  } catch {
    return text;
  }
}

function Chevron({ open }: { open: boolean }) {
  return (
    <ChevronDown
      className={cn(
        "h-3 w-3 shrink-0 text-muted transition",
        open && "rotate-180",
      )}
    />
  );
}

function StatusIcon({ status }: { status: TraceStep["status"] }) {
  if (status === "running") {
    return <Loader2 className="h-3 w-3 shrink-0 animate-spin text-accent" />;
  }
  if (status === "error") {
    return <AlertCircle className="h-3 w-3 shrink-0 text-[#a33a2a]" />;
  }
  return <Check className="h-3 w-3 shrink-0 text-[#2f5d50]" />;
}

function ThinkingStep({
  step,
  label = "思考过程",
}: {
  step: TraceStep;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded-lg border border-dashed border-[#e1d6c5] bg-white/70">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left text-[10px] font-medium text-[#8a8475]"
      >
        <Sparkles className="h-3 w-3 shrink-0" />
        <span>{label}</span>
        <span className="ml-auto flex items-center gap-1.5">
          <Chevron open={open} />
        </span>
      </button>
      {open && (
        <div className="border-t border-[#f0ebe1] px-2.5 py-2 text-[11px] leading-5 text-[#6b6459]">
          <div className="max-h-64 overflow-y-auto whitespace-pre-wrap [overflow-wrap:anywhere]">
            {step.detail}
          </div>
        </div>
      )}
    </div>
  );
}

function ToolStep({ step }: { step: TraceStep }) {
  const [open, setOpen] = useState(false);
  const Icon = WEB_TOOLS.has(step.name ?? "") ? Globe : Wrench;
  const label = TOOL_LABELS[step.name ?? ""];
  const args = prettyPayload(step.detail ?? "");
  const result = prettyPayload(step.summary ?? "");
  return (
    <div className="rounded-lg border border-line bg-white/85">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        title={label ? `${step.name} · ${label}` : step.name}
        className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left"
      >
        <Icon className="h-3.5 w-3.5 shrink-0 text-[#8a8475]" />
        <span className="min-w-0 truncate font-mono text-[11px] font-medium text-ink">
          {step.name || "tool"}
        </span>
        {label && (
          <span className="hidden shrink-0 text-[10px] text-muted sm:inline">
            {label}
          </span>
        )}
        <span className="ml-auto flex shrink-0 items-center gap-1.5">
          <StatusIcon status={step.status} />
          <Chevron open={open} />
        </span>
      </button>
      {open && (
        <div>
          {args && (
            <div className="border-t border-[#f0ebe1] px-2.5 py-1.5">
              <div className="text-[10px] font-medium text-[#8a8475]">参数</div>
              <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-md bg-[#f7f4ee] px-2 py-1.5 font-mono text-[10px] leading-4 text-[#4b463d]">
                {args}
              </pre>
            </div>
          )}
          {result ? (
            <div className="border-t border-[#f0ebe1] px-2.5 py-1.5">
              <div
                className={cn(
                  "text-[10px] font-medium",
                  step.status === "error" ? "text-[#a33a2a]" : "text-[#8a8475]",
                )}
              >
                {step.status === "error" ? "错误" : "结果"}
              </div>
              <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-md bg-[#f7f4ee] px-2 py-1.5 font-mono text-[10px] leading-4 text-[#4b463d]">
                {result}
              </pre>
            </div>
          ) : step.status === "running" ? (
            <div className="border-t border-[#f0ebe1] px-2.5 py-1.5 text-[10px] text-muted">
              调用中…
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}

type DisplayStep = { step: TraceStep; label?: string };

function buildDisplaySteps(steps: TraceStep[]): DisplayStep[] {
  const thinking = steps.filter((step) => step.kind === "thinking");
  if (thinking.length <= 1) return steps.map((step) => ({ step }));
  const latest = thinking[thinking.length - 1];
  const older = thinking.slice(0, -1);
  const combined = older
    .map((step) => (step.detail ?? "").trim())
    .filter(Boolean)
    .join("\n\n————\n\n");
  const history: TraceStep = {
    id: "thinking-history",
    kind: "thinking",
    name: "thinking",
    detail: combined,
    status: "done",
  };
  const display: DisplayStep[] = [];
  let inserted = false;
  for (const step of steps) {
    if (step.kind === "thinking") {
      if (step.id === latest.id) {
        display.push({ step, label: "最新思考过程" });
      } else if (!inserted) {
        inserted = true;
        display.push({
          step: history,
          label: `历史思考过程 · ${older.length} 段`,
        });
      }
      continue;
    }
    display.push({ step });
  }
  return display;
}

function Step({ step, label }: { step: TraceStep; label?: string }) {
  if (step.kind === "thinking") {
    return <ThinkingStep step={step} label={label} />;
  }
  if (step.kind === "transfer") {
    return (
      <div className="flex items-center gap-1.5 text-[11px] text-muted">
        <ArrowRight className="h-3 w-3 shrink-0" />
        <span>{agentName(step.from)}</span>
        <span>→</span>
        <span className="font-medium text-ink">{agentName(step.to)}</span>
      </div>
    );
  }
  return <ToolStep step={step} />;
}

export function AgentTrace({
  steps,
  running,
}: {
  steps: TraceStep[];
  running: boolean;
}) {
  const [open, setOpen] = useState(running);

  useEffect(() => {
    setOpen(running);
  }, [running]);

  if (steps.length === 0) return null;
  const actionCount = steps.filter((step) => step.kind !== "thinking").length;
  const hasThinking = steps.some((step) => step.kind === "thinking");
  const hasAction = steps.some((step) => step.kind !== "thinking");
  const title = hasThinking && hasAction
    ? "思考与执行过程"
    : hasThinking ? "思考过程" : "执行过程";

  return (
    <div className="rounded-xl border border-line bg-[#faf7f1]">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        className="flex w-full items-center gap-1.5 px-3 py-2 text-left text-[11px]"
      >
        {running ? (
          <Loader2 className="h-3 w-3 animate-spin text-accent" />
        ) : (
          <Check className="h-3 w-3 text-[#2f5d50]" />
        )}
        <span className="font-medium text-ink">{title}</span>
        {actionCount > 0 && <span className="text-muted">{actionCount} 步</span>}
        <ChevronDown
          className={cn(
            "ml-auto h-3.5 w-3.5 text-muted transition",
            open && "rotate-180",
          )}
        />
      </button>
      {open && (
        <div className="space-y-1.5 border-t border-line px-3 py-2">
          {buildDisplaySteps(steps).map(({ step, label }) => (
            <Step key={step.id} step={step} label={label} />
          ))}
        </div>
      )}
    </div>
  );
}
