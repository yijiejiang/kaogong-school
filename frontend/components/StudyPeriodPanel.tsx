"use client";

import { Markdown } from "@/components/Markdown";
import Link from "next/link";
import { useEffect, useState } from "react";
import {
  retryStudyReport, startStudyReport, studyPeriod, studyReports,
  type StudyPeriod, type StudyReport, type StudyTotals,
} from "@/lib/api";
import { useUserId } from "@/lib/user";

function Totals({ totals }: { totals: StudyTotals }) {
  const percent = (value: number | null) => value === null ? "—" : `${value}%`;
  return (
    <div className="text-sm">
      <div>{totals.start} 至 {totals.end}</div>
      <div>客观正确率 {percent(totals.objective_accuracy)}（{totals.objective_answered} 题） · 得分率 {percent(totals.score_rate)}</div>
      <div>{totals.attempts} 份答卷 · 已作答 {totals.answered} · 已评分 {totals.graded} · 空题 {totals.blank} · 无法评分 {totals.ungradable} · 用时 {Math.round(totals.active_seconds / 60)} 分钟</div>
    </div>
  );
}

export function StudyPeriodPanel() {
  const userId = useUserId();
  const [days, setDays] = useState("30");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [period, setPeriod] = useState<StudyPeriod>();
  const [reports, setReports] = useState<StudyReport[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const validRange = days !== "custom" || Boolean(start && end && start <= end);
  const query = new URLSearchParams({ user_id: userId });
  if (days === "custom") {
    query.set("start", start);
    query.set("end", end);
  } else {
    query.set("days", days);
  }
  const filter = query.toString();

  useEffect(() => {
    let active = true;
    setPeriod(undefined);
    setError("");
    if (validRange) {
      studyPeriod(new URLSearchParams(filter)).then((data) => {
        if (active) setPeriod(data);
      }).catch((caught: Error) => {
        if (active) setError(caught.message);
      });
    }
    return () => { active = false; };
  }, [filter, validRange]);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const data = await studyReports(new URLSearchParams({ user_id: userId }));
        if (active) setReports(data);
      } catch (caught) {
        if (active) setError((caught as Error).message);
      } finally {
        if (active) timer = setTimeout(refresh, 4000);
      }
    }
    setReports([]);
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [userId]);

  async function submit(report?: StudyReport) {
    if (!report && !period) return;
    setBusy(true);
    setError("");
    try {
      const range = period && new URLSearchParams({
        user_id: userId, start: period.current.start, end: period.current.end, timezone: period.timezone,
      });
      const data = report
        ? await retryStudyReport(report.id, query)
        : await startStudyReport(range ?? query);
      setReports((current) => [data, ...current.filter((item) => item.id !== data.id)]);
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="mb-5 space-y-3 rounded-2xl border border-line bg-paper p-4">
      <h2 className="font-semibold">阶段学情</h2>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <select aria-label="统计范围" className="rounded border border-line p-1" value={days} onChange={(event) => { setDays(event.target.value); setError(""); }}>
          <option value="30">近 30 天</option>
          <option value="7">近 7 天</option>
          <option value="custom">自定义</option>
        </select>
        {days === "custom" && <>
          <input aria-label="开始日期" type="date" value={start} onChange={(event) => setStart(event.target.value)} />
          <input aria-label="结束日期" type="date" value={end} onChange={(event) => setEnd(event.target.value)} />
        </>}
        <button className="rounded border border-line px-3 py-1 disabled:opacity-50" disabled={busy || !period} onClick={() => void submit()}>生成阶段报告</button>
      </div>
      {period && <div className="grid gap-3 sm:grid-cols-2">
        <div><h3 className="text-sm font-semibold">当前期间 · {period.timezone}</h3><Totals totals={period.current} /></div>
        <div><h3 className="text-sm font-semibold">上一等长期间</h3><Totals totals={period.previous} /></div>
      </div>}
      {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
      {reports.map((report) => (
        <details key={report.id} className="border-t border-line pt-2 text-sm">
          <summary className="cursor-pointer">
            阶段报告 {report.start} 至 {report.end} · {
              report.status === "completed" ? "已发布" : report.status === "failed" ? "待重试" :
                report.stage === "snapshot" ? "统计中" : report.stage === "interpretation" ? "生成解读中" : "发布中"
            }
          </summary>
          {report.snapshot && <div className="my-2 space-y-2">
            <Totals totals={report.snapshot.current} />
            <Totals totals={report.snapshot.previous} />
            {report.snapshot.current.attempt_evidence.map((item) => (
              <Link className="mr-3 underline" key={item.attempt_id} href={`/exams/${item.exam_id}/report/${item.attempt_id}`}>{item.title}</Link>
            ))}
            {report.snapshot.current.mistake_evidence.length > 0 && (
              <details>
                <summary>错题依据 · {report.snapshot.current.mistake_evidence.length} 条</summary>
                {report.snapshot.current.mistake_evidence.map((item, index) => (
                  <Link className="mr-3 underline" key={`${item.attempt_id}-${item.question_id}`}
                    href={`/exams/${item.exam_id}/report/${item.attempt_id}#question-${item.question_id}`}>
                    查看错题 {index + 1}
                  </Link>
                ))}
              </details>
            )}
          </div>}
          {report.interpretation && (
            report.interpretation.mode === "dsh" ? (
              <div className="mt-2">
                <p className="text-xs text-muted">由 DeepSeek Harness 解读</p>
                <Markdown>{report.interpretation.text}</Markdown>
              </div>
            ) : <p className="whitespace-pre-wrap">{report.interpretation.text}</p>
          )}
          {report.error && <p>{report.error}</p>}
          {(report.status === "failed" || report.interpretation?.mode === "statistics") &&
            <button className="mt-2 underline" disabled={busy} onClick={() => void submit(report)}>重试{report.snapshot ? "解读" : "报告"}</button>}
        </details>
      ))}
    </section>
  );
}
