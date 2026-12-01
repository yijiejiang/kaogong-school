"use client";

import {
  AlertCircle,
  ArrowRight,
  Check,
  ChevronDown,
  Globe,
  Loader2,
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
  save_skill: "保存技能",
};

const WEB_TOOLS = new Set(["web_search", "read_web_page", "import_url"]);

function agentName(key?: string): string {
  return key ? agentMeta(key).name : "系统";
}

function Step({ step }: { step: TraceStep }) {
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

  const Icon = WEB_TOOLS.has(step.name ?? "") ? Globe : Wrench;
  return (
    <div className="flex items-start gap-2 text-[11px]">
      <Icon className="mt-0.5 h-3 w-3 shrink-0 text-[#8a8475]" />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
          <span className="font-medium text-ink">
            {TOOL_LABELS[step.name ?? ""] ?? step.name}
          </span>
          {step.detail && (
            <span className="truncate text-muted">· {step.detail}</span>
          )}
        </div>
        {step.summary && (
          <div className="mt-0.5 text-[10px] leading-4 text-[#a59d90]">
            {step.summary}
          </div>
        )}
      </div>
      {step.status === "running" ? (
        <Loader2 className="mt-0.5 h-3 w-3 shrink-0 animate-spin text-accent" />
      ) : step.status === "error" ? (
        <AlertCircle className="mt-0.5 h-3 w-3 shrink-0 text-[#a33a2a]" />
      ) : (
        <Check className="mt-0.5 h-3 w-3 shrink-0 text-[#2f5d50]" />
      )}
    </div>
  );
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
        <span className="font-medium text-ink">执行过程</span>
        <span className="text-muted">{steps.length} 步</span>
        <ChevronDown
          className={cn(
            "ml-auto h-3.5 w-3.5 text-muted transition",
            open && "rotate-180",
          )}
        />
      </button>
      {open && (
        <div className="space-y-2 border-t border-line px-3 py-2">
          {steps.map((step) => (
            <Step key={step.id} step={step} />
          ))}
        </div>
      )}
    </div>
  );
}
