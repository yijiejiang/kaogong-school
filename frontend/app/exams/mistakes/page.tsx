"use client";

import { ClipboardList } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { PageHeading } from "@/components/PageHeading";
import { fetchExamMistakes } from "@/lib/api";
import type { ExamMistake } from "@/lib/types";

function answerText(answer: unknown): string {
  if (Array.isArray(answer)) return answer.join("、") || "未作答";
  return answer === null || answer === undefined || answer === "" ? "未作答" : String(answer);
}

export default function ExamMistakesPage() {
  const [mistakes, setMistakes] = useState<ExamMistake[]>();
  const [error, setError] = useState<string>();
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    fetchExamMistakes().then(
      (rows) => { if (active) setMistakes(rows); },
      (cause) => { if (active) setError(cause instanceof Error ? cause.message : "无法加载错题集。"); },
    );
    return () => { active = false; };
  }, [retry]);

  return (
    <main className="mx-auto min-h-screen max-w-3xl space-y-4 px-4 py-8 text-ink sm:px-6">
      <Link href="/exams" className="text-sm text-muted">返回考试中心</Link>
      <PageHeading
        icon={<ClipboardList className="h-5 w-5 text-[#3f5f7f]" />}
        title="错题集"
      />
      {error ? (
        <div role="alert" className="space-y-2 text-sm">
          <p>{error}</p>
          <button
            type="button"
            className="rounded-lg border border-line bg-paper px-3 py-1.5"
            onClick={() => { setError(undefined); setRetry((value) => value + 1); }}
          >
            重试
          </button>
        </div>
      ) : !mistakes ? (
        <p role="status" className="text-sm text-muted">正在读取错题…</p>
      ) : mistakes.length === 0 ? (
        <p className="text-sm text-muted">还没有错题。</p>
      ) : (
        <ul className="space-y-3">
          {mistakes.map((item) => (
            <li key={item.question_id}>
              <Link
                className="block space-y-1 rounded-xl border border-line bg-paper p-4"
                href={`/exams/${item.exam_id}/report/${item.attempt_id}#question-${item.question_id}`}
              >
                <p className="text-sm font-semibold text-ink">
                  {item.question_no ? `原题第 ${item.question_no} 题 · ${item.exam_title}` : item.stem}
                </p>
                <p className="text-xs text-muted">
                  你的答案 {answerText(item.user_answer)} · 正确答案 {answerText(item.correct_answer)}
                </p>
                <p className="text-xs text-muted">
                  错 {item.times_wrong} 次 · {item.review_status === "ready" ? "已有解析" : "查看作答"}
                </p>
                {Boolean(item.skill_names?.length) && (
                  <p className="text-xs text-muted">{item.skill_names?.join("、")}</p>
                )}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
