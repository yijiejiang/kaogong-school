"use client";

import { MathText } from "@/components/Markdown";
import { useState } from "react";

import { API_BASE } from "@/lib/api";
import type { QuestionContextFields } from "@/lib/types";

export function QuestionContext({ question }: { question: QuestionContextFields }) {
  const [open, setOpen] = useState(false);
  const pages = question.material_id ? (question.source_pages ?? []) : [];
  const [selected, setSelected] = useState<number>();
  const page = selected && pages.includes(selected) ? selected : pages[0];

  if (!question.context_text && !question.context_review && !pages.length) return null;

  return (
    <div className="space-y-2 text-sm">
      {question.context_text && (
        <div className="rounded-lg border border-line bg-paper p-3">
          <p className="text-xs font-semibold text-muted">作答材料</p>
          <MathText className="mt-1 whitespace-pre-wrap leading-6">{question.context_text}</MathText>
        </div>
      )}
      {question.context_review && <p className="text-xs text-amber-800">{question.context_review}</p>}
      {page && (
        <details onToggle={(event) => setOpen(event.currentTarget.open)}>
          <summary className="cursor-pointer text-xs font-medium text-muted">查看 PDF 原页</summary>
          {open && (
            <div className="mt-2 space-y-2">
              {pages.length > 1 && (
                <div className="flex flex-wrap gap-2">
                  {pages.map((number) => (
                    <button key={number} type="button" onClick={() => setSelected(number)}
                      aria-pressed={page === number} className="rounded-md border border-line bg-paper px-2 py-1 text-xs">
                      第 {number} 页
                    </button>
                  ))}
                </div>
              )}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img className="max-w-full rounded-lg border border-line" alt={`PDF 第 ${page} 页`}
                src={`${API_BASE}/api/materials/${encodeURIComponent(question.material_id ?? "")}/page-images/${page}`} />
            </div>
          )}
        </details>
      )}
    </div>
  );
}
