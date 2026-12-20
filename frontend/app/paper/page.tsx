"use client";

import {
  Camera,
  CheckCircle2,
  ChevronRight,
  FileScan,
  Loader2,
  Plus,
  ScanLine,
  Trash2,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { PageHeading } from "@/components/PageHeading";
import {
  createPaper,
  deletePaper,
  fetchPapers,
  processPaper,
  uploadPaperPage,
} from "@/lib/api";
import type { PaperStatus, PaperSummary } from "@/lib/types";
import { cn, formatRelative } from "@/lib/utils";
import { useUserId } from "@/lib/user";

const MODULES = [
  "资料分析",
  "判断推理",
  "数量关系",
  "言语理解与表达",
  "常识判断",
  "科学推理",
  "申论",
  "其他",
];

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
  "w-full rounded-xl border border-line bg-white px-3 py-2.5 text-sm text-ink outline-none transition placeholder:text-[#b3aa9c] focus:border-[#cfc4b5] focus:ring-2 focus:ring-[#efe7da]";

function newClientToken(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export default function PaperPage() {
  const router = useRouter();
  const userId = useUserId();
  const [papers, setPapers] = useState<PaperSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [title, setTitle] = useState("");
  const [subject, setSubject] = useState("行测");
  const [module, setModule] = useState("资料分析");
  const [duration, setDuration] = useState(30);
  const [files, setFiles] = useState<File[]>([]);
  const [creating, setCreating] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [draftPaperId, setDraftPaperId] = useState<string | null>(null);
  const [clientToken, setClientToken] = useState(newClientToken);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const effectiveTitle =
    title.trim() || `纸卷批改 ${new Date().toLocaleDateString("zh-CN")}`;
  const duplicateTitle = useMemo(
    () =>
      papers.some(
        (item) =>
          item.id !== draftPaperId &&
          item.title.trim().toLowerCase() === effectiveTitle.toLowerCase(),
      ),
    [papers, effectiveTitle, draftPaperId],
  );

  const load = useCallback(async () => {
    try {
      setPapers(await fetchPapers(userId));
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载纸卷列表失败");
    } finally {
      setLoading(false);
    }
  }, [userId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (
      !papers.some(
        (item) =>
          item.status === "processing" ||
          item.status === "committing" ||
          item.auto_retry,
      )
    ) {
      return;
    }
    const timer = setInterval(() => void load(), 2000);
    return () => clearInterval(timer);
  }, [load, papers]);

  const previews = useMemo(
    () => files.map((file) => URL.createObjectURL(file)),
    [files],
  );
  useEffect(() => {
    return () => {
      previews.forEach((url) => URL.revokeObjectURL(url));
    };
  }, [previews]);

  const addFiles = (selected: FileList | null) => {
    if (!selected) return;
    setFiles((prev) => [...prev, ...Array.from(selected)].slice(0, 30));
  };

  const start = async () => {
    if (files.length === 0) {
      setError("先添加至少一张试卷照片。");
      return;
    }
    if (duplicateTitle) {
      setError(`已有同名试卷《${effectiveTitle}》，请更换名称。`);
      return;
    }
    setCreating(true);
    setError("");
    try {
      let paperId = draftPaperId;
      if (!paperId) {
        const paper = await createPaper(
          {
            title: effectiveTitle,
            subject,
            module,
            duration_minutes: duration,
            client_token: clientToken,
          },
          userId,
        );
        paperId = paper.id;
        setDraftPaperId(paperId);
      }
      // 同一页码重复上传会由后端覆盖，断网后重试可以安全地从头续传。
      for (let index = 0; index < files.length; index += 1) {
        await uploadPaperPage(paperId, files[index], index + 1, userId);
      }
      await processPaper(paperId, userId);
      setDraftPaperId(null);
      setClientToken(newClientToken());
      setFiles([]);
      router.push(`/paper/${paperId}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建纸卷失败");
      setCreating(false);
    }
  };

  const handleDeletePaper = async (paper: PaperSummary) => {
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
    setDeletingId(paper.id);
    setError("");
    try {
      await deletePaper(paper.id, userId);
      setPapers((prev) => prev.filter((item) => item.id !== paper.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除纸卷失败");
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <main className="min-h-screen bg-[#f7f4ee] text-ink">
      <div className="mx-auto max-w-5xl px-4 py-8 sm:px-6">
        <PageHeading
          icon={<ScanLine className="h-5 w-5 text-[#b08244]" />}
          title="纸质试卷批改"
          description="拍下做完的纸质卷，多模态模型识别题目和你的作答。确认之后才写入题库、生成考试报告并更新学情。"
        />

        {error && (
          <div className="mt-4 flex items-start gap-2 rounded-xl border border-[#ecc9c2] bg-[#fbe9e7] px-4 py-3 text-xs text-[#a33a2a]">
            <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            {error}
          </div>
        )}

        <section className="mt-6 rounded-2xl border border-[#e5ded1] bg-white/70 p-5">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <Camera className="h-4 w-4 text-[#b08244]" />
            新建批改
          </div>
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <label className="block sm:col-span-2">
              <span className="mb-1.5 block text-xs font-medium">
                试卷名称
              </span>
              <input
                className={fieldClass}
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="例如：粉笔模考第 3 季"
              />
              {duplicateTitle && (
                <span className="mt-1 block text-[10px] text-[#a33a2a]">
                  已有同名试卷《{effectiveTitle}》，请更换名称。
                </span>
              )}
            </label>
            <label className="block">
              <span className="mb-1.5 block text-xs font-medium">科目</span>
              <select
                className={fieldClass}
                value={subject}
                onChange={(event) => setSubject(event.target.value)}
              >
                <option value="行测">行测</option>
                <option value="申论">申论</option>
                <option value="其他">其他</option>
              </select>
            </label>
            <label className="block">
              <span className="mb-1.5 block text-xs font-medium">模块</span>
              <select
                className={fieldClass}
                value={module}
                onChange={(event) => setModule(event.target.value)}
              >
                {MODULES.map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="mb-1.5 block text-xs font-medium">
                用时（分钟，可选）
              </span>
              <input
                type="number"
                min={0}
                max={300}
                className={fieldClass}
                value={duration}
                onChange={(event) =>
                  setDuration(Number(event.target.value) || 0)
                }
              />
            </label>
          </div>

          <div className="mt-4">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-xl border border-line bg-white px-3 py-2 text-xs font-medium transition hover:border-[#cfc4b5]"
              >
                <Plus className="h-3.5 w-3.5" />
                添加照片
              </button>
              <span className="text-[10px] text-muted">
                最多 30 页，单张不超过 20MB；按页顺序添加
              </span>
              <input
                ref={fileInputRef}
                type="file"
                accept="image/*"
                multiple
                capture="environment"
                className="hidden"
                onChange={(event) => addFiles(event.target.files)}
              />
            </div>
            {files.length > 0 && (
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                {files.map((file, index) => (
                  <div
                    key={`${file.name}-${index}`}
                    className="relative overflow-hidden rounded-lg border border-line bg-white"
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      src={previews[index]}
                      alt={file.name}
                      className="h-28 w-full object-cover"
                    />
                    <div className="flex items-center justify-between px-2 py-1 text-[9px] text-muted">
                      <span>第 {index + 1} 页</span>
                      <button
                        type="button"
                        onClick={() =>
                          setFiles((prev) =>
                            prev.filter((_, position) => position !== index),
                          )
                        }
                        className="text-[#a33a2a]"
                        aria-label="移除这一页"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-end gap-3">
            {draftPaperId && (
              <span className="text-[10px] text-[#8a6a24]">
                纸卷已创建；如果上传或识别中断，点击「继续识别」会从当前纸卷接着完成，不会重复创建。
              </span>
            )}
            <button
              type="button"
              onClick={() => void start()}
              disabled={creating || files.length === 0 || duplicateTitle}
              className="inline-flex items-center gap-2 rounded-xl bg-ink px-4 py-2.5 text-xs font-medium text-white transition hover:opacity-90 disabled:opacity-50"
            >
              {creating ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FileScan className="h-3.5 w-3.5" />
              )}
              {creating
                ? "正在上传并识别…"
                : draftPaperId
                  ? "继续识别"
                  : "开始识别"}
            </button>
          </div>
        </section>

        <section className="mt-6">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold">我的纸卷</h2>
            <button
              type="button"
              onClick={() => void load()}
              className="text-[10px] text-muted underline"
            >
              刷新
            </button>
          </div>
          {loading ? (
            <div className="mt-3 flex items-center gap-2 text-xs text-muted">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              正在加载…
            </div>
          ) : papers.length === 0 ? (
            <p className="mt-3 rounded-xl border border-dashed border-[#d8d0c4] bg-white/50 px-4 py-6 text-xs text-[#8a8475]">
              还没有批改记录。拍一张做完的试卷，从上面开始。
            </p>
          ) : (
            <div className="mt-3 space-y-2">
              {papers.map((paper) => {
                const active =
                  paper.status === "processing" ||
                  paper.status === "committing";
                return (
                  <div
                    key={paper.id}
                    className="flex items-stretch gap-2"
                  >
                    <Link
                      href={`/paper/${paper.id}`}
                      className="block min-w-0 flex-1 rounded-xl border border-[#e5ded1] bg-white/80 px-4 py-3 transition hover:border-[#cfc4b5] hover:shadow-sm"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-medium">
                          {paper.title}
                        </span>
                        <span
                          className={cn(
                            "rounded-full px-2 py-0.5 text-[9px]",
                            STATUS_STYLE[paper.status],
                          )}
                        >
                          {STATUS_LABEL[paper.status]}
                        </span>
                        <span className="text-[10px] text-muted">
                          {paper.subject}
                          {paper.module ? ` · ${paper.module}` : ""} ·{" "}
                          {paper.page_count} 页 · {paper.question_count} 题
                        </span>
                        <span className="ml-auto flex items-center gap-1 text-[10px] text-muted">
                          {formatRelative(paper.created_at)}
                          <ChevronRight className="h-3 w-3" />
                        </span>
                      </div>
                      <div className="mt-1.5 flex items-center gap-2">
                        <div className="h-1 flex-1 overflow-hidden rounded-full bg-[#e7e1d6]">
                          <div
                            className="h-full rounded-full bg-[#b08244] transition-all"
                            style={{ width: `${paper.progress * 100}%` }}
                          />
                        </div>
                        <span className="text-[10px] text-muted">
                          {paper.message || STATUS_LABEL[paper.status]}
                          {paper.auto_retry ? " · 自动修复中" : ""}
                        </span>
                      </div>
                      {paper.status === "committed" &&
                        paper.result?.attempt_id && (
                          <div className="mt-1.5 flex items-center gap-1 text-[10px] text-[#2f5d50]">
                            <CheckCircle2 className="h-3 w-3" />
                            已入库 {paper.result.imported ?? 0} 题，点开看报告
                          </div>
                        )}
                    </Link>
                    <button
                      type="button"
                      onClick={() => void handleDeletePaper(paper)}
                      disabled={active || deletingId === paper.id}
                      title={
                        active
                          ? "纸卷正在识别或入库中，暂时不能删除"
                          : "删除纸卷"
                      }
                      aria-label={`删除纸卷 ${paper.title}`}
                      className="inline-flex w-10 shrink-0 items-center justify-center rounded-xl border border-[#e5ded1] bg-white/70 text-[#a33a2a] transition hover:border-[#ecc9c2] hover:bg-[#fbe9e7] disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      {deletingId === paper.id ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Trash2 className="h-4 w-4" />
                      )}
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
