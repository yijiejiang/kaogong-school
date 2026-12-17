"use client";

import { useChatRecord } from "@/components/ChatWorkspace";
import { MathText } from "@/components/Markdown";
import {
  AlertTriangle,
  ArrowLeft,
  AudioLines,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FileText,
  Globe2,
  Image as ImageIcon,
  Layers3,
  ListChecks,
  Loader2,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  Upload,
  Video,
  X,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  API_BASE,
  attachMaterialAnswers,
  fetchAnswerPdfInfo,
  extractQuestions,
  fetchExtractJob,
  fetchMaterialCoverage,
  type MaterialCoverage,
  type ReindexOptions,
  deleteMaterial,
  fetchKnowledgeTree,
  fetchMaterial,
  fetchMaterials,
  fetchPaperSets,
  importUrl,
  reindexMaterial,
  searchMaterials,
  seedSampleMaterial,
  updatePaperSetAnswers,
  uploadMaterial,
} from "@/lib/api";
import type {
  KnowledgeNode,
  Material,
  MaterialChunk,
  MaterialDetail,
  OcrEngine,
  PdfMode,
  PaperSet,
  SearchHit,
  SearchResponse,
} from "@/lib/types";
import { cn, formatRelative } from "@/lib/utils";

const STATUS_META: Record<
  string,
  { label: string; className: string; icon: LucideIcon }
> = {
  ready: {
    label: "已就绪",
    className: "bg-[#e1efe8] text-[#2f5d50]",
    icon: CheckCircle2,
  },
  processing: {
    label: "入库中",
    className: "bg-[#fff4dd] text-[#8a6a24]",
    icon: Loader2,
  },
  pending: {
    label: "等待中",
    className: "bg-[#ece8df] text-[#6b7280]",
    icon: Loader2,
  },
  failed: {
    label: "失败",
    className: "bg-[#fbe9e7] text-[#a33a2a]",
    icon: AlertTriangle,
  },
};

export default function LibraryPage() {
  const [materials, setMaterials] = useState<Material[]>([]);
  const [tree, setTree] = useState<KnowledgeNode[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  // 解析篇、纯讲义这类资料不需要抽题，避免污染题库
  const [uploadIntent, setUploadIntent] = useState<"library" | "questions" | "paper">("library");
  const [pdfMode, setPdfMode] = useState<PdfMode>("auto");
  const [ocrEngine, setOcrEngine] = useState<OcrEngine>("deepseek");
  const [uploads, setUploads] = useState<UploadItem[]>([]);
  const [url, setUrl] = useState("");
  const [notice, setNotice] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<MaterialDetail | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResult, setSearchResult] = useState<SearchResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [bookFile, setBookFile] = useState<File | null>(null);
  const [answerFile, setAnswerFile] = useState<File | null>(null);
  const [bookBusy, setBookBusy] = useState(false);
  const bookInputRef = useRef<HTMLInputElement | null>(null);
  const answerInputRef = useRef<HTMLInputElement | null>(null);
  useChatRecord("material", expandedId);

  const refresh = useCallback(async () => {
    try {
      const [materialList, knowledgeTree] = await Promise.all([
        fetchMaterials(),
        fetchKnowledgeTree(),
      ]);
      setMaterials(materialList);
      setTree(knowledgeTree);
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "加载资料库失败",
      });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const active = materials.some(
      (material) =>
        material.status === "pending" || material.status === "processing",
    );
    if (!active) return;
    const timer = setInterval(() => void refresh(), 2000);
    return () => clearInterval(timer);
  }, [materials, refresh]);

  const processUploads = async (items: UploadItem[]) => {
    setBusy(true);
    setNotice(null);
    for (const item of items) {
      const update = (status: UploadItem["status"], message: string) => {
        setUploads((current) => current.map((entry) =>
          entry.id === item.id ? { ...entry, status, message } : entry
        ));
      };
      update("waiting", "上传中");
      try {
        await uploadMaterial(item.file, item.options);
        update("done", "已上传，识别进度见资料列表");
      } catch (error) {
        update("failed", error instanceof Error ? error.message : "上传失败");
      }
    }
    await refresh();
    setBusy(false);
  };

  const handleFiles = (files: FileList | null) => {
    if (!files?.length) return;
    const items = Array.from(files, (file, index): UploadItem => ({
      id: `${Date.now()}-${index}`,
      file,
      options: { extractQuestions: uploadIntent === "questions", pdfMode, ocrEngine },
      status: "waiting",
      message: "等待上传",
    }));
    setUploads(items);
    void processUploads(items);
  };

  const handlePaperBook = async () => {
    if (!bookFile) {
      setNotice({ kind: "error", text: "请先选择题本 PDF。" });
      return;
    }
    setBookBusy(true);
    setNotice(null);
    try {
      const material = await uploadMaterial(bookFile, {
        extractQuestions: false,
        paperBook: true,
        answerFile,
      });
      setBookFile(null);
      setAnswerFile(null);
      if (bookInputRef.current) bookInputRef.current.value = "";
      if (answerInputRef.current) answerInputRef.current.value = "";
      setNotice({
        kind: "success",
        text: `已上传题本：${material.title}，正在自动识别套卷。`,
      });
      await refresh();
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "题本上传失败",
      });
    } finally {
      setBookBusy(false);
    }
  };

  const handleUrl = async () => {
    const target = url.trim();
    if (!target) return;
    setBusy(true);
    setNotice(null);
    try {
      const material = await importUrl(target, { extractQuestions: uploadIntent === "questions", pdfMode, ocrEngine });
      setUrl("");
      setNotice({
        kind: "success",
        text: `已提交网页入库：${material.title}`,
      });
      await refresh();
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "导入网页失败",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleSeed = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const material = await seedSampleMaterial();
      setNotice({
        kind: "success",
        text: `已导入示例资料：${material.title}`,
      });
      await refresh();
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "导入示例失败",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleReindex = async (material: Material) => {
    setBusy(true);
    setNotice(null);
    try {
      await reindexMaterial(material.id);
      setNotice({
        kind: "success",
        text:
          material.doc_kind === "paper_book"
            ? `已提交重新识别套卷：${material.title}`
            : `已提交重新索引：${material.title}`,
      });
      await refresh();
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "重新索引失败",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (material: Material) => {
    if (
      !window.confirm(
        `删除资料《${material.title}》？分块和索引会一起删除，且不可恢复。`,
      )
    ) {
      return;
    }
    setBusy(true);
    setNotice(null);
    try {
      await deleteMaterial(material.id);
      if (expandedId === material.id) {
        setExpandedId(null);
        setDetail(null);
      }
      setNotice({ kind: "success", text: `已删除：${material.title}` });
      await refresh();
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "删除失败",
      });
    } finally {
      setBusy(false);
    }
  };

  const toggleDetail = async (material: Material) => {
    if (expandedId === material.id) {
      setExpandedId(null);
      setDetail(null);
      return;
    }
    setExpandedId(material.id);
    setDetail(null);
    try {
      setDetail(await fetchMaterial(material.id));
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "加载分块失败",
      });
    }
  };

  const runSearch = async (query?: string) => {
    const target = (query ?? searchQuery).trim();
    if (!target) return;
    setSearching(true);
    setNotice(null);
    try {
      setSearchResult(await searchMaterials(target));
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "搜索失败",
      });
    } finally {
      setSearching(false);
    }
  };

  const readyCount = materials.filter(
    (material) => material.status === "ready",
  ).length;
  const activeCount = materials.filter(
    (material) =>
      material.status === "pending" || material.status === "processing",
  ).length;
  const totalChunks = materials.reduce(
    (sum, material) => sum + material.chunk_count,
    0,
  );

  const treeBySubject = useMemo(() => {
    const groups: Record<string, KnowledgeNode[]> = {};
    for (const node of tree) {
      if (node.level > 2 && node.chunk_count === 0) continue;
      const key = node.subject || "未分类";
      (groups[key] ??= []).push(node);
    }
    return groups;
  }, [tree]);

  return (
    <div className="min-h-dvh bg-[var(--background)] text-ink">
      <header className="sticky top-0 z-10 border-b border-line bg-[#f7f4ee]/90 backdrop-blur">
        <div className="mx-auto flex h-16 w-full max-w-6xl items-center justify-between px-4 sm:px-6">
          <Link
            href="/"
            className="flex items-center gap-2 text-sm font-medium text-ink"
          >
            <ArrowLeft className="h-4 w-4" />
            返回首页
          </Link>
          <div className="text-sm font-semibold">资料库</div>
          <div className="flex items-center gap-4 text-xs text-muted">
            <Link
              href="/questions?from=library"
              className="inline-flex items-center gap-1 font-medium text-ink"
            >
              <ListChecks className="h-3.5 w-3.5" />
              题库
            </Link>
            <Link
              href="/knowledge?from=library"
              className="inline-flex items-center gap-1 font-medium text-ink"
            >
              <Sparkles className="h-3.5 w-3.5" />
              知识挖掘
            </Link>
            <Link href="/settings">设置</Link>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-6xl px-4 py-7 sm:px-6">
        <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">资料库</h1>
            <p className="mt-1 text-sm text-muted">
              上传 PDF / Word / Markdown 或导入网页，系统会自动分块、打标签并建立检索索引。
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Stat label="资料" value={materials.length} />
            <Stat label="已就绪" value={readyCount} />
            <Stat label="分块" value={totalChunks} />
            {activeCount > 0 && (
              <Stat label="处理中" value={activeCount} accent />
            )}
          </div>
        </div>

        {notice && <Notice kind={notice.kind} text={notice.text} />}

        <div className="grid gap-5 lg:grid-cols-[1.1fr_0.9fr]">
          <div className="space-y-5">
            <section className="rounded-2xl border border-line bg-paper p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="text-base font-semibold">添加资料</h2>
                  <p className="mt-1 text-xs text-muted">
                    单个文件上限 500 MB（可在后端 .env 调整）；支持 PDF/Word/Markdown/图片，图片走 OCR。
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleSeed()}
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-white px-2.5 py-1.5 text-[11px] font-medium text-ink transition hover:border-[#cfc4b5] disabled:opacity-60"
                >
                  <Sparkles className="h-3.5 w-3.5 text-accent" />
                  导入示例资料
                </button>
              </div>

              <div className="mt-4 flex flex-wrap gap-2" aria-label="资料用途">
                {UPLOAD_INTENTS.map(({ value, label }) => (
                  <button
                    key={value}
                    type="button"
                    disabled={busy || bookBusy}
                    aria-pressed={uploadIntent === value}
                    onClick={() => setUploadIntent(value)}
                    className={cn(
                      "rounded-lg border px-3 py-2 text-xs font-medium",
                      uploadIntent === value ? "border-ink bg-ink text-white" : "border-line bg-white",
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {uploadIntent !== "paper" && <>
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={busy}
                className="mt-4 flex w-full flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-[#d8d0c4] bg-[#faf7f1] px-4 py-8 text-center transition hover:border-[#b5462f]/40 hover:bg-[#fbf4ef] disabled:opacity-60"
              >
                {busy ? (
                  <Loader2 className="h-5 w-5 animate-spin text-accent" />
                ) : (
                  <Upload className="h-5 w-5 text-accent" />
                )}
                <span className="text-sm font-medium">
                  点击上传 PDF / DOCX / TXT / Markdown / 图片
                </span>
                <span className="text-[11px] text-muted">
                  也可以一次选择多个文件
                </span>
              </button>
              <div className="mt-3">
                <PdfModeSelector {...{ pdfMode, ocrEngine, setPdfMode, setOcrEngine }} disabled={busy} />
              </div>
              {uploads.length > 0 && (
                <ul className="mt-3 space-y-2 text-xs" aria-live="polite">
                  {uploads.map((item) => (
                    <li key={item.id} className="flex flex-wrap items-center gap-2">
                      <span>{item.file.name}</span>
                      <span className={item.status === "failed" ? "text-red-700" : "text-muted"}>
                        {item.message}
                      </span>
                      {item.status === "failed" && (
                        <button type="button" disabled={busy} onClick={() => void processUploads([item])} className="underline">
                          重试
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              </>}
              {uploadIntent === "paper" && (
              <div className="mt-3 rounded-xl border border-[#cfe0d8] bg-[#eef5f2] p-3">
                <div className="flex items-center gap-1.5 text-xs font-medium text-[#2f5d50]">
                  <Layers3 className="h-4 w-4" />
                  题本套卷（自动识别）
                </div>
                <p className="mt-1 text-[10px] leading-4 text-[#4a6b60]">
                  上传题本 PDF 后自动识别套卷和原文中的答案。答案单独成册时，可同时上传或稍后补传。
                </p>
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  <button
                    type="button"
                    onClick={() => bookInputRef.current?.click()}
                    disabled={bookBusy}
                    className="flex min-w-0 items-center gap-2 rounded-lg border border-[#bfd8cc] bg-white px-3 py-2 text-left text-[11px] text-[#2f5d50] transition hover:border-[#9fc4b1] disabled:opacity-60"
                  >
                    <Upload className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">
                      {bookFile?.name ?? "选择题本 PDF"}
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={() => answerInputRef.current?.click()}
                    disabled={bookBusy}
                    className="flex min-w-0 items-center gap-2 rounded-lg border border-[#bfd8cc] bg-white px-3 py-2 text-left text-[11px] text-[#2f5d50] transition hover:border-[#9fc4b1] disabled:opacity-60"
                  >
                    <FileText className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">
                      {answerFile?.name ?? "选择答案 PDF（可选）"}
                    </span>
                  </button>
                </div>
                <input
                  ref={bookInputRef}
                  type="file"
                  accept=".pdf"
                  className="hidden"
                  onChange={(event) =>
                    setBookFile(event.target.files?.[0] ?? null)
                  }
                />
                <input
                  ref={answerInputRef}
                  type="file"
                  accept=".pdf"
                  className="hidden"
                  onChange={(event) =>
                    setAnswerFile(event.target.files?.[0] ?? null)
                  }
                />
                <button
                  type="button"
                  onClick={() => void handlePaperBook()}
                  disabled={bookBusy || !bookFile}
                  className="mt-2 inline-flex items-center gap-1.5 rounded-lg bg-[#2f5d50] px-3 py-2 text-[11px] font-medium text-white transition hover:opacity-90 disabled:opacity-50"
                >
                  {bookBusy ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Layers3 className="h-3.5 w-3.5" />
                  )}
                  {bookBusy ? "上传并识别中…" : "上传题本并自动识别套卷"}
                </button>
              </div>
              )}
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept=".pdf,.docx,.txt,.md,.markdown,.png,.jpg,.jpeg,.webp,.mp3,.m4a,.wav,.aac,.flac,.ogg,.webm,.mp4"
                className="hidden"
                onChange={(event) => {
                  void handleFiles(event.target.files);
                  event.target.value = "";
                }}
              />

              {uploadIntent !== "paper" && <div className="mt-3 flex flex-col gap-2 sm:flex-row">
                <div className="flex flex-1 items-center gap-2 rounded-xl border border-line bg-white px-3">
                  <Globe2 className="h-4 w-4 shrink-0 text-muted" />
                  <input
                    value={url}
                    onChange={(event) => setUrl(event.target.value)}
                    placeholder="导入网页 / B站 / YouTube 链接"
                    className="h-10 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-[#b3aa9c]"
                  />
                </div>
                <button
                  type="button"
                  onClick={() => void handleUrl()}
                  disabled={busy || !url.trim()}
                  className="rounded-xl bg-ink px-4 py-2.5 text-xs font-medium text-white transition hover:opacity-90 disabled:opacity-50"
                >
                  导入网页
                </button>
              </div>}
            </section>

            <section className="rounded-2xl border border-line bg-paper p-5">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-base font-semibold">资料列表</h2>
                <span className="text-[10px] text-muted">
                  {materials.length} 份
                </span>
              </div>
              {loading ? (
                <div className="flex items-center gap-2 rounded-xl border border-dashed border-line px-3 py-4 text-xs text-muted">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  正在加载资料…
                </div>
              ) : materials.length === 0 ? (
                <div className="rounded-xl border border-dashed border-line px-3 py-5 text-xs leading-5 text-muted">
                  还没有资料。上传一份文件，或点上面的“导入示例资料”先跑一遍。
                </div>
              ) : (
                <div className="space-y-2">
                  {materials.map((material) => (
                    <MaterialRow
                      key={material.id}
                      material={material}
                      busy={busy}
                      expanded={expandedId === material.id}
                      detail={expandedId === material.id ? detail : null}
                      onToggle={() => void toggleDetail(material)}
                      onReindex={() => void handleReindex(material)}
                      onChange={refresh}
                      onDelete={() => void handleDelete(material)}
                    />
                  ))}
                </div>
              )}
            </section>
          </div>

          <div className="space-y-5">
            <section className="rounded-2xl border border-line bg-paper p-5">
              <h2 className="text-base font-semibold">在资料库中搜索</h2>
              <p className="mt-1 text-xs text-muted">
                直接走 RAG 检索，结果带来源，可用于验证入库质量。
              </p>
              <div className="mt-3 flex gap-2">
                <input
                  value={searchQuery}
                  onChange={(event) => setSearchQuery(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") void runSearch();
                  }}
                  placeholder="例如：截位直除怎么用？"
                  className="h-10 min-w-0 flex-1 rounded-xl border border-line bg-white px-3 text-sm outline-none transition placeholder:text-[#b3aa9c] focus:border-[#cfc4b5]"
                />
                <button
                  type="button"
                  onClick={() => void runSearch()}
                  disabled={searching || !searchQuery.trim()}
                  className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent text-white transition hover:opacity-90 disabled:bg-[#d8d0c4]"
                  aria-label="搜索资料"
                >
                  {searching ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Search className="h-4 w-4" />
                  )}
                </button>
              </div>
              {searchResult && <SearchResults result={searchResult} />}
            </section>

            <section className="rounded-2xl border border-line bg-paper p-5">
              <h2 className="text-base font-semibold">知识树</h2>
              <p className="mt-1 text-xs text-muted">
                行测 / 申论的知识点骨架；分块数会随着资料入库增长。
              </p>
              <div className="mt-3 space-y-3">
                {Object.entries(treeBySubject).map(([subject, nodes]) => (
                  <div key={subject}>
                    <div className="text-xs font-semibold text-ink">
                      {subject || "未分类"}
                    </div>
                    <div className="mt-1 flex flex-wrap gap-1.5">
                      {nodes.map((node) => (
                        <button
                          key={node.id}
                          type="button"
                          onClick={() => {
                            setSearchQuery(node.name);
                            void runSearch(node.name);
                          }}
                          className={cn(
                            "rounded-full border border-line px-2 py-1 transition hover:border-[#cfc4b5]",
                            node.level >= 3
                              ? "bg-white text-[9px] text-muted"
                              : "bg-[#faf7f1] text-[10px] text-ink",
                          )}
                        >
                          {node.name} · {node.chunk_count}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </div>
        </div>
      </main>
    </div>
  );
}

function Stat({
  label,
  value,
  accent = false,
}: {
  label: string;
  value: number;
  accent?: boolean;
}) {
  return (
    <div
      className={cn(
        "rounded-xl border px-3 py-2",
        accent
          ? "border-[#f0d9a8] bg-[#fff4dd]"
          : "border-line bg-paper",
      )}
    >
      <div className="text-lg font-semibold leading-none text-ink">{value}</div>
      <div className="mt-1 text-[9px] uppercase tracking-[0.12em] text-muted">
        {label}
      </div>
    </div>
  );
}

function Notice({
  kind,
  text,
}: {
  kind: "success" | "error";
  text: string;
}) {
  return (
    <div
      className={cn(
        "mb-5 flex items-start gap-2 rounded-xl border px-4 py-3 text-sm",
        kind === "success"
          ? "border-emerald-200 bg-emerald-50 text-emerald-800"
          : "border-red-200 bg-red-50 text-red-800",
      )}
    >
      {kind === "success" ? (
        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
      ) : (
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
      )}
      <span>{text}</span>
    </div>
  );
}

function MaterialRow({
  material,
  busy,
  expanded,
  detail,
  onToggle,
  onReindex,
  onDelete,
  onChange,
}: {
  material: Material;
  busy: boolean;
  expanded: boolean;
  detail: MaterialDetail | null;
  onToggle: () => void;
  onReindex: () => void;
  onDelete: () => void;
  onChange: () => Promise<void>;
}) {
  const meta = STATUS_META[material.status] ?? STATUS_META.pending;
  const Icon = meta.icon;
  const spinning =
    material.status === "processing" || material.status === "pending";

  return (
    <div className="overflow-hidden rounded-xl border border-line bg-white">
      <div className="flex items-start gap-2 p-3">
        <button
          type="button"
          onClick={onToggle}
          className="flex min-w-0 flex-1 items-start gap-3 text-left"
        >
          <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#f2ead6] text-[#8a6a24]">
            {material.kind === "video" ? (
              <Video className="h-4 w-4" />
            ) : material.kind === "audio" ? (
              <AudioLines className="h-4 w-4" />
            ) : material.kind === "image" ? (
              <ImageIcon className="h-4 w-4" />
            ) : material.kind === "url" ? (
              <Globe2 className="h-4 w-4" />
            ) : (
              <FileText className="h-4 w-4" />
            )}
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="truncate text-sm font-medium text-ink">
                {material.title || "未命名资料"}
              </span>
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium ${meta.className}`}
              >
                <Icon
                  className={`h-3 w-3 ${spinning ? "animate-spin" : ""}`}
                />
                {meta.label}
              </span>
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] text-muted">
              <span>{kindLabel(material.kind)}</span>
              <span>·</span>
              <span>
                {material.doc_kind === "paper_book"
                  ? `题本 · 答案 ${material.answer_section_count ?? 0} 段`
                  : `${material.chunk_count} 个分块`}
              </span>
              {material.filename.toLowerCase().endsWith(".pdf") && material.pdf_index_status === "partial" && (
                <span className="text-amber-800">部分页面待识别</span>
              )}
              {material.subject && (
                <>
                  <span>·</span>
                  <span>{material.subject}</span>
                </>
              )}
              {material.module && (
                <>
                  <span>·</span>
                  <span>{material.module}</span>
                </>
              )}
              <span>·</span>
              <span>{formatRelative(material.created_at) || "刚刚"}</span>
              <span>·</span>
              <span>{formatSize(material.size_bytes)}</span>
            </div>
            {material.error && (
              <div className="mt-1 text-[11px] text-red-700">
                {material.error}
              </div>
            )}
          </div>
          {expanded ? (
            <ChevronDown className="mt-1 h-4 w-4 shrink-0 text-muted" />
          ) : (
            <ChevronRight className="mt-1 h-4 w-4 shrink-0 text-muted" />
          )}
        </button>
        <div className="flex shrink-0 gap-1">
          <button
            type="button"
            onClick={onReindex}
            disabled={busy || material.status === "processing"}
            title={
              material.doc_kind === "paper_book" ? "重新识别套卷" : "重新索引"
            }
            className="flex h-8 w-8 items-center justify-center rounded-lg text-[#8a8475] transition hover:bg-[#f3efe7] disabled:opacity-40"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={onDelete}
            disabled={busy}
            title="删除资料"
            className="flex h-8 w-8 items-center justify-center rounded-lg text-[#a33a2a] transition hover:bg-[#fbe9e7] disabled:opacity-40"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
      {expanded && <MaterialActions key={material.id} material={material} onChange={onChange} />}
      {expanded &&
        (material.doc_kind === "paper_book" ? (
          <PaperSetsPanel material={material} />
        ) : (
          <MaterialChunks detail={detail} />
        ))}
    </div>
  );
}


const UPLOAD_INTENTS = [
  { value: "library", label: "存资料供检索" },
  { value: "questions", label: "提取单题进题库" },
  { value: "paper", label: "导入原卷做套题" },
] as const;

type UploadItem = {
  id: string;
  file: File;
  options: NonNullable<Parameters<typeof uploadMaterial>[1]>;
  status: "waiting" | "done" | "failed";
  message: string;
};

function PdfModeSelector({
  pdfMode, ocrEngine, setPdfMode, setOcrEngine, disabled,
}: {
  pdfMode: PdfMode;
  ocrEngine: OcrEngine;
  setPdfMode: (mode: PdfMode) => void;
  setOcrEngine: (engine: OcrEngine) => void;
  disabled: boolean;
}) {
  const selectStyle = "rounded-lg border border-line bg-white px-2 py-2 text-ink";
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
      <label className="flex items-center gap-2">
        PDF 识别
        <select disabled={disabled} className={selectStyle} value={pdfMode} onChange={(event) => setPdfMode(event.target.value as PdfMode)}>
          <option value="auto">自动识别</option>
          <option value="ocr">全文 OCR</option>
          <option value="vision">指定多模态模型</option>
        </select>
      </label>
      {pdfMode === "ocr" && (
        <select aria-label="OCR 服务" disabled={disabled} className={selectStyle} value={ocrEngine} onChange={(event) => setOcrEngine(event.target.value as OcrEngine)}>
          <option value="deepseek">DeepSeek OCR</option>
          <option value="local">本机 OCR</option>
        </select>
      )}
      {pdfMode === "vision" && <span>使用设置中的多模态模型</span>}
    </div>
  );
}

function MaterialActions({ material, onChange }: { material: Material; onChange: () => Promise<void> }) {
  const [coverage, setCoverage] = useState<MaterialCoverage | null>(null);
  const [pdfMode, setPdfMode] = useState<PdfMode>(material.pdf_mode ?? "auto");
  const [ocrEngine, setOcrEngine] = useState<OcrEngine>(material.ocr_engine ?? "deepseek");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [questionJob, setQuestionJob] = useState("");
  const [targetPage, setTargetPage] = useState("");
  const active = material.status === "pending" || material.status === "processing";
  const paper = material.doc_kind === "paper_book";
  const pdf = material.filename.toLowerCase().endsWith(".pdf");

  useEffect(() => {
    let cancelled = false;
    const load = () => fetchMaterialCoverage(material.id)
      .then((result) => { if (!cancelled) setCoverage(result); })
      .catch((error) => { if (!cancelled) setMessage(error instanceof Error ? error.message : "读取进度失败"); });
    void load();
    const timer = active ? setInterval(() => void load(), 2000) : undefined;
    return () => { cancelled = true; clearInterval(timer); };
  }, [material.id, material.updated_at, active]);

  useEffect(() => {
    if (!questionJob) return;
    let cancelled = false;
    const timer = setInterval(() => {
      void fetchExtractJob(questionJob).then((result) => {
        if (cancelled) return;
        setMessage(result.error || result.message);
        if (result.status === "done" || result.status === "failed") setQuestionJob("");
      }).catch(() => {
        if (cancelled) return;
        setMessage("无法获取抽题进度");
        setQuestionJob("");
      });
    }, 2000);
    return () => { cancelled = true; clearInterval(timer); };
  }, [questionJob]);

  const submit = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setMessage("");
    try {
      await action();
      await onChange();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };
  const runIndex = (options: ReindexOptions = {}) => submit(() => reindexMaterial(material.id, {
    pdf_mode: pdfMode, ocr_engine: ocrEngine, index_paper: paper, ...options,
  }));
  const pages = coverage?.pages ?? [];
  const incomplete = pages.filter((page) => !["ready", "blank"].includes(page.status));
  const disabled = busy || active || Boolean(questionJob);
  const buttonStyle = "rounded-lg border border-line bg-white px-2.5 py-2 font-medium text-ink disabled:opacity-50";

  return (
    <div className="space-y-2 border-t border-line bg-[#faf7f1] px-4 py-3 text-xs text-muted">
      {coverage?.job && (
        <div aria-live="polite">
          <p>{coverage.job.error || coverage.job.message}</p>
          {active && <progress className="mt-1 w-full" aria-label="入库进度" value={coverage.job.progress} max={1} />}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {paper && (
          <label className={cn(buttonStyle, disabled ? "opacity-50" : "cursor-pointer")}>
            补传答案 PDF
            <input className="sr-only" type="file" accept=".pdf" disabled={disabled} onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) void submit(() => attachMaterialAnswers(material.id, file));
            }} />
          </label>
        )}
        {paper && material.answer_status === "parsed" && material.detection_status === "ready" && (
          <button className={buttonStyle} type="button" disabled={disabled} onClick={() => void submit(
            () => reindexMaterial(material.id, { rematch_answers: true })
          )}>
            重新匹配已识别答案
          </button>
        )}
        {paper && material.answer_filename && material.answer_status === "parsed" && (
          <button className={buttonStyle} type="button" disabled={disabled} onClick={() => void submit(
            () => reindexMaterial(material.id, { retry_answers: true })
          )}>
            重建答案册页码定位
          </button>
        )}
        {paper && material.answer_filename && material.answer_status === "failed" && (
          <button className={buttonStyle} type="button" disabled={disabled} onClick={() => void submit(
            () => reindexMaterial(material.id, { retry_answers: true })
          )}>
            重试已上传的答案 PDF
          </button>
        )}
        {pdf && !paper && (
          <button className={buttonStyle} type="button" disabled={disabled} onClick={() => void runIndex({ detect_paper: true })}>
            识别为套卷
          </button>
        )}
        {material.chunk_count > 0 && material.pdf_index_status !== "partial" && (
          <button className={buttonStyle} type="button" disabled={disabled} onClick={() => void submit(async () => {
            const result = await extractQuestions(material.id);
            setQuestionJob(result.job_id);
            setMessage(result.message);
          })}>
            提取到题库
          </button>
        )}
      </div>
      {pdf && (
        <>
          <p>
            {pages.length
              ? `最近识别 ${pages.length - incomplete.length}/${coverage?.total || "—"} 页（含空白页），${incomplete.length} 页待处理，当前索引覆盖 ${coverage?.indexed ?? 0} 个有内容的页`
              : "逐页覆盖尚未核验"}
            {material.pdf_index_status === "partial" && " · 当前索引包含部分页面"}
          </p>
          <PdfModeSelector {...{ pdfMode, ocrEngine, setPdfMode, setOcrEngine, disabled }} />
          <div className="flex flex-wrap gap-2">
            <button className={buttonStyle} type="button" disabled={disabled} onClick={() => void runIndex()}>
              {paper && !material.chunk_count ? "为题本建立检索索引" : "识别全文并重建索引"}
            </button>
            {incomplete.length > 0 && (
              <button className={buttonStyle} type="button" disabled={disabled} onClick={() => void runIndex({ retry_incomplete: true })}>
                重试待处理页
              </button>
            )}
          </div>
          {pages.length > 0 && (
            <form className="flex flex-wrap items-center gap-2" onSubmit={(event) => {
              event.preventDefault();
              void runIndex({ pages: [Number(targetPage)] });
            }}>
              <label className="flex items-center gap-2">
                指定页码
                <input type="number" min={1} max={coverage?.total} step={1} required disabled={disabled} value={targetPage}
                  onChange={(event) => setTargetPage(event.target.value)} className="w-20 rounded-lg border border-line bg-white px-2 py-2 text-ink" />
              </label>
              <button className={buttonStyle} type="submit" disabled={disabled || !targetPage}>复识此页</button>
            </form>
          )}
          {incomplete.length > 0 && (
            <ul className="max-h-56 space-y-2 overflow-auto">
              {incomplete.map((page) => (
                <li key={page.page} className="flex flex-wrap items-center gap-2">
                  <a className="underline" href={`${API_BASE}/api/materials/${material.id}/page-images/${page.page}`} target="_blank" rel="noreferrer">
                    PDF 第 {page.page} 页
                  </a>
                  <span>{page.warning || "识别不完整"}</span>
                  <button type="button" disabled={disabled} className="underline disabled:opacity-50" onClick={() => void runIndex({ pages: [page.page] })}>
                    重试此页
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      {message && <p aria-live="polite">{message}</p>}
    </div>
  );
}

const PAPER_SET_STATUS: Record<
  string,
  { label: string; className: string }
> = {
  detected: { label: "待解析", className: "bg-[#f0ebe1] text-[#6b6459]" },
  extracting: { label: "解析中", className: "bg-[#fff4dd] text-[#8a6a24]" },
  ready: { label: "已就绪", className: "bg-[#e1efe8] text-[#2f5d50]" },
  partial: { label: "部分完成", className: "bg-[#fff4dd] text-[#8a6a24]" },
  failed: { label: "失败", className: "bg-[#fbe9e7] text-[#a33a2a]" },
};

function PaperSetsPanel({ material }: { material: Material }) {
  const [sets, setSets] = useState<PaperSet[] | null>(null);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<PaperSet | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchPaperSets(material.id)
      .then((rows) => {
        if (!cancelled) setSets(rows);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载套卷失败");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [material.id, material.status, material.detection_status]);

  if (error) {
    return (
      <div className="border-t border-line bg-[#faf7f1] px-4 py-3 text-[11px] text-red-700">
        {error}
      </div>
    );
  }
  if (!sets) {
    return (
      <div className="flex items-center gap-2 border-t border-line bg-[#faf7f1] px-4 py-3 text-xs text-muted">
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        正在加载套卷…
      </div>
    );
  }
  return (
    <div className="border-t border-line bg-[#faf7f1] px-4 py-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[10px] text-muted">
        <span>检测到的套卷</span>
        <span>
          {material.answer_status === "parsed"
            ? `答案 ${material.answer_section_count ?? 0} 段`
            : `已识别 ${sets.reduce((sum, item) => sum + item.answer_count, 0)} 道答案`}
        </span>
      </div>
      {sets.length === 0 ? (
        <div className="rounded-lg border border-dashed border-[#d8d0c4] bg-white/60 px-3 py-4 text-center text-[11px] text-muted">
          {material.detection_status === "failed"
            ? material.error || "套卷识别失败。"
            : material.status === "processing"
              ? "正在自动识别套卷…"
              : "没有识别到套卷。"}
        </div>
      ) : (
        <div className="space-y-1.5">
          {sets.map((item) => {
            const status =
              PAPER_SET_STATUS[item.status] ?? PAPER_SET_STATUS.detected;
            return (
              <div
                key={item.id}
                className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-white px-3 py-2"
              >
                <span className="min-w-0 flex-1 truncate text-[11px] font-medium text-ink">
                  {item.title}
                </span>
                <span className="text-[10px] text-muted">
                  {item.question_count || item.expected_count || 0} 题
                </span>
                {Boolean(item.embedded_answer_count) && (
                  <span className="text-[10px] text-muted">原文答案 {item.embedded_answer_count} 道</span>
                )}
                {Boolean(item.answer_review_items?.length) && (
                  <span className="text-[10px] text-amber-800">待核对 {item.answer_review_items?.length} 道</span>
                )}
                <span
                  className={`rounded-full px-2 py-0.5 text-[9px] font-medium ${status.className}`}
                >
                  {status.label}
                </span>
                <Link
                  href={`/exams?set=${encodeURIComponent(item.id)}`}
                  className="text-[10px] font-medium text-[#8a6a24] underline-offset-2 hover:underline"
                >
                  去出卷
                </Link>
                <button
                  type="button"
                  onClick={() => setEditing(item)}
                  className="text-[10px] font-medium text-[#2f5d50] underline-offset-2 hover:underline"
                >
                  填写答案
                </button>
              </div>
            );
          })}
        </div>
      )}
      {editing && (
        <AnswerEditor
          paperSet={editing}
          hasAnswerPdf={Boolean(material.answer_filename)}
          pdfPageCount={material.pdf_page_count || editing.end_page}
          onClose={() => setEditing(null)}
          onSaved={(updated) => {
            setSets((rows) =>
              (rows ?? []).map((item) =>
                item.id === updated.id ? updated : item,
              ),
            );
            setEditing(null);
          }}
        />
      )}
    </div>
  );
}


function AnswerEditor({
  paperSet,
  pdfPageCount,
  hasAnswerPdf,
  onClose,
  onSaved,
}: {
  paperSet: PaperSet;
  pdfPageCount: number;
  hasAnswerPdf: boolean;
  onClose: () => void;
  onSaved: (updated: PaperSet) => void;
}) {
  const [values, setValues] = useState<Record<string, string>>({
    ...(paperSet.answers ?? {}),
  });
  const [showAnswerPdf, setShowAnswerPdf] = useState(hasAnswerPdf);
  const answerIssues = paperSet.answer_review_items ?? [];
  const firstIssue = answerIssues[0];
  const [answerQuestion, setAnswerQuestion] = useState(firstIssue?.question_no);
  const [questionPage, setQuestionPage] = useState(firstIssue?.suggested_page);
  const [lookupRevision, setLookupRevision] = useState(0);
  const [previewPage, setPreviewPage] = useState<number | null>(
    firstIssue ? (hasAnswerPdf ? 1 : firstIssue.suggested_page ?? null) : null,
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const issuesByNumber = new Map(answerIssues.map((item) => [item.question_no, item]));
  const total = Math.max(
    paperSet.question_count,
    paperSet.expected_count,
    ...issuesByNumber.keys(),
    ...Object.keys(values).map(Number).filter((value) => !Number.isNaN(value)),
  ) || 20;

  const openPreview = (
    targetPage = firstIssue?.suggested_page, questionNo = firstIssue?.question_no,
  ) => {
    setAnswerQuestion(questionNo);
    setQuestionPage(targetPage);
    setLookupRevision((revision) => revision + 1);
    setShowAnswerPdf(hasAnswerPdf);
    setPreviewPage(hasAnswerPdf ? 1 : targetPage ?? Math.max(1, paperSet.start_page));
  };

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const updated = await updatePaperSetAnswers(paperSet.id, values);
      onSaved(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存答案失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="answer-editor-title"
      className="fixed inset-0 z-[70] flex items-center justify-center bg-black/40 p-2 sm:p-4"
    >
      <div className={cn(
        "flex max-h-full w-full flex-col overflow-hidden rounded-2xl border border-line bg-paper shadow-xl",
        previewPage === null ? "max-w-lg" : "max-w-6xl",
      )}>
        <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-4 py-3">
          <div>
            <h2 id="answer-editor-title" className="text-sm font-semibold">手动填写答案</h2>
            <div className="mt-0.5 text-[10px] text-muted">
              {paperSet.title} · 填 A/B/C/D，多选可填多个字母
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {previewPage === null && (hasAnswerPdf || pdfPageCount > 0) && (
              <button
                type="button"
                className="min-h-9 rounded-lg border border-line bg-white px-2 text-xs"
                onClick={() => openPreview()}
              >
                {hasAnswerPdf ? "查看答案册" : "查看题本"}
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭"
              className="rounded-lg border border-line p-2 text-muted transition hover:bg-[#f3efe7]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
        <div className={cn(
          "grid min-h-0 flex-1",
          previewPage === null
            ? "max-h-[62dvh] grid-rows-[minmax(0,1fr)]"
            : "h-[72dvh] grid-rows-[minmax(0,1fr)_minmax(0,1.2fr)] lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] lg:grid-rows-[minmax(0,1fr)]",
        )}>
          <div className="min-h-0 overflow-y-auto">
            {answerIssues.length > 0 && (
              <ul className="max-h-32 space-y-1 overflow-auto border-b border-line px-4 py-3 text-xs text-amber-900">
                {answerIssues.map((item) => (
                  <li key={item.question_no}>
                    <button
                      type="button"
                      className="min-h-8 font-semibold text-red-800 underline"
                      aria-label={`定位第 ${item.question_no} 题的答案输入框`}
                      onClick={() => {
                        const input = document.getElementById(`paper-answer-${item.question_no}`);
                        input?.scrollIntoView({ block: "center" });
                        input?.focus({ preventScroll: true });
                      }}
                    >
                      第 {item.question_no} 题
                    </button>
                    <span id={`paper-answer-issue-${item.question_no}`}> · {item.reason}</span>
                    {(hasAnswerPdf || item.suggested_page) && (
                      <button
                        type="button"
                        className="ml-2 min-h-8 underline"
                        onClick={() => openPreview(item.suggested_page, item.question_no)}
                      >
                        {hasAnswerPdf ? "查看答案册" : `查看题本第 ${item.suggested_page} 页`}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
            <div className="px-4 py-3">
              {error && (
                <div className="mb-3 rounded-lg bg-red-50 px-3 py-2 text-[11px] text-red-700">
                  {error}
                </div>
              )}
              <div className="grid gap-2 sm:grid-cols-2">
                {Array.from({ length: total }, (_, index) => index + 1).map((number) => {
                  const needsReview = issuesByNumber.has(number);
                  return (
                    <label key={number} className="flex items-center gap-2">
                      <span className={cn(
                        "w-12 shrink-0 text-right text-[11px]",
                        needsReview ? "font-semibold text-red-800" : "text-muted",
                      )}>
                        第 {number} 题
                      </span>
                      <input
                        id={`paper-answer-${number}`}
                        aria-describedby={needsReview ? `paper-answer-issue-${number}` : undefined}
                        value={values[number] ?? ""}
                        onChange={(event) =>
                          setValues({
                            ...values,
                            [number]: event.target.value
                              .toUpperCase()
                              .replace(/[^A-D]/g, "")
                              .slice(0, 4),
                          })
                        }
                        placeholder="A"
                        className={cn(
                          "h-8 min-w-0 flex-1 rounded-lg border px-2 text-center text-xs uppercase outline-none",
                          needsReview
                            ? "border-red-400 bg-red-50 font-semibold text-red-900 focus:border-red-600 focus:ring-2 focus:ring-red-200"
                            : "border-line bg-white focus:border-[#cfc4b5]",
                        )}
                      />
                    </label>
                  );
                })}
              </div>
            </div>
          </div>
          {previewPage !== null && (
            <AnswerPdfPreview
              materialId={paperSet.material_id}
              page={previewPage}
              pageCount={pdfPageCount}
              showAnswerPdf={showAnswerPdf}
              setId={paperSet.id}
              questionNo={answerQuestion}
              lookupRevision={lookupRevision}
              onSwitchPdf={hasAnswerPdf ? () => {
                setShowAnswerPdf(!showAnswerPdf);
                setPreviewPage(showAnswerPdf ? questionPage ?? Math.max(1, paperSet.start_page) : 1);
              } : undefined}
              onPageChange={setPreviewPage}
              onClose={() => setPreviewPage(null)}
            />
          )}
        </div>
        <div className="flex shrink-0 justify-end gap-2 border-t border-line px-4 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-line bg-white px-3 py-2 text-[11px] text-ink"
          >
            取消
          </button>
          <button
            type="button"
            onClick={() => void save()}
            disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-lg bg-ink px-4 py-2 text-[11px] font-medium text-white disabled:opacity-60"
          >
            {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {saving ? "保存中" : "保存答案"}
          </button>
        </div>
      </div>
    </div>
  );
}

function AnswerPdfPreview({
  materialId,
  page,
  pageCount: questionPageCount,
  showAnswerPdf,
  setId,
  questionNo,
  lookupRevision,
  onSwitchPdf,
  onPageChange,
  onClose,
}: {
  materialId: string;
  page: number;
  pageCount: number;
  showAnswerPdf: boolean;
  setId: string;
  questionNo?: number;
  lookupRevision: number;
  onSwitchPdf?: () => void;
  onPageChange: (page: number) => void;
  onClose: () => void;
}) {
  const [answerPages, setAnswerPages] = useState(0);
  const [locationStatus, setLocationStatus] = useState<"searching" | "found" | "missing">("searching");
  const [loadError, setLoadError] = useState("");
  const manuallyNavigated = useRef(false);

  useEffect(() => {
    if (!showAnswerPdf) return;
    const controller = new AbortController();
    setAnswerPages(0);
    setLoadError("");
    void fetchAnswerPdfInfo(materialId, undefined, undefined, controller.signal).then((info) => {
      if (!controller.signal.aborted) setAnswerPages(info.page_count);
    }).catch((error) => {
      if (!controller.signal.aborted) {
        setLoadError(error instanceof Error ? error.message : "答案册加载失败");
      }
    });
    return () => controller.abort();
  }, [materialId, showAnswerPdf]);

  useEffect(() => {
    if (!showAnswerPdf) return;
    const controller = new AbortController();
    manuallyNavigated.current = false;
    setLocationStatus("searching");
    void fetchAnswerPdfInfo(materialId, setId, questionNo, controller.signal).then((info) => {
      if (controller.signal.aborted) return;
      setLocationStatus(info.suggested_page ? "found" : "missing");
      if (info.suggested_page && !manuallyNavigated.current) onPageChange(info.suggested_page);
    }).catch(() => {
      if (!controller.signal.aborted) setLocationStatus("missing");
    });
    return () => controller.abort();
  }, [materialId, showAnswerPdf, setId, questionNo, lookupRevision, onPageChange]);

  const navigate = (target: number) => {
    manuallyNavigated.current = true;
    onPageChange(target);
  };

  const pageCount = showAnswerPdf ? answerPages : questionPageCount;
  const pageButton = "min-h-10 rounded-lg border border-line bg-white px-2.5 text-xs disabled:opacity-40";
  return (
    <section
      aria-label="答案核对 PDF"
      className="flex min-h-0 min-w-0 flex-col border-t border-line bg-[#f3efe7] lg:border-l lg:border-t-0"
    >
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-line px-2 py-2 sm:px-3">
        <span className="text-xs font-semibold">{showAnswerPdf ? "答案册" : "题本"}</span>
        {onSwitchPdf && (
          <button type="button" className={pageButton} onClick={onSwitchPdf}>
            {showAnswerPdf ? "切换到题本" : "切换到答案册"}
          </button>
        )}
        <button type="button" className={pageButton} disabled={page <= 1} onClick={() => navigate(page - 1)}>
          上一页
        </button>
        <form
          key={page}
          className="flex items-center gap-1.5 text-xs text-muted"
          onSubmit={(event) => {
            event.preventDefault();
            const target = Number(new FormData(event.currentTarget).get("page"));
            if (Number.isInteger(target) && target >= 1 && target <= pageCount) navigate(target);
          }}
        >
          <input
            aria-label="PDF 页码"
            name="page"
            type="number"
            min={1}
            max={pageCount}
            step={1}
            required
            disabled={!pageCount}
            defaultValue={page}
            className="h-10 w-16 rounded-lg border border-line bg-white px-2 text-center text-ink"
          />
          <span aria-live="polite">/ {pageCount} 页</span>
          <button type="submit" className={pageButton} disabled={!pageCount}>跳转</button>
        </form>
        <button type="button" className={pageButton} disabled={page >= pageCount} onClick={() => navigate(page + 1)}>
          下一页
        </button>
        <button type="button" className={cn(pageButton, "ml-auto")} onClick={onClose}>
          收起预览
        </button>
      </div>
      {showAnswerPdf && pageCount > 0 && locationStatus === "missing" && (
        <p className="px-3 pt-2 text-xs text-muted">未找到候选页，可翻页查找或在资料详情重建答案册页码定位。</p>
      )}
      {showAnswerPdf && pageCount > 0 && locationStatus === "searching" && (
        <p role="status" className="px-3 pt-2 text-xs text-muted">正在定位候选页，可先翻阅答案册。</p>
      )}
      {loadError && showAnswerPdf ? (
        <p role="alert" className="p-3 text-sm text-red-800">{loadError}</p>
      ) : pageCount > 0 ? (
        <AnswerPdfPage key={`${showAnswerPdf}-${page}`} materialId={materialId} page={page} showAnswerPdf={showAnswerPdf} />
      ) : (
        <p role="status" className="p-3 text-sm text-muted">正在打开答案册…</p>
      )}
    </section>
  );
}

function AnswerPdfPage({ materialId, page, showAnswerPdf }: { materialId: string; page: number; showAnswerPdf: boolean }) {
  const pageRoute = showAnswerPdf ? "answer-page-images" : "page-images";
  const [status, setStatus] = useState<"loading" | "ready" | "failed">("loading");
  return (
    <div className="min-h-0 flex-1 overflow-auto p-2 sm:p-3">
      {status === "loading" && (
        <p role="status" className="pb-2 text-center text-xs text-muted">正在加载 PDF 第 {page} 页</p>
      )}
      {status === "failed" ? (
        <div className="rounded-lg bg-white px-3 py-4 text-center text-xs text-muted">
          PDF 第 {page} 页加载失败。
          <button type="button" className="ml-2 min-h-10 underline" onClick={() => setStatus("loading")}>
            重试
          </button>
        </div>
      ) : (
        <img
          src={`${API_BASE}/api/materials/${encodeURIComponent(materialId)}/${pageRoute}/${page}`}
          alt={`${showAnswerPdf ? "答案册" : "题本"}第 ${page} 页`}
          onLoad={() => setStatus("ready")}
          onError={() => setStatus("failed")}
          className="mx-auto block h-auto w-full rounded-md bg-white"
        />
      )}
    </div>
  );
}

function MaterialChunks({ detail }: { detail: MaterialDetail | null }) {
  const [showAll, setShowAll] = useState(false);
  const [selected, setSelected] = useState<MaterialChunk | null>(null);
  if (!detail) {
    return (
      <div className="flex items-center gap-2 border-t border-line bg-[#faf7f1] px-4 py-3 text-xs text-muted">
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        正在加载分块…
      </div>
    );
  }

  // 同一页的多个分块共用一个页图/题图，只在每页第一个分块上显示缩略图
  const firstOfPage = new Set<string>();
  let lastPage: number | null | undefined;
  for (const chunk of detail.chunks) {
    if (chunk.page !== lastPage) {
      firstOfPage.add(chunk.id);
      lastPage = chunk.page;
    }
  }

  return (
    <div className="border-t border-line bg-[#faf7f1] px-4 py-3">
      <div className="mb-2 flex items-center justify-between text-[10px] text-muted">
        <span>分块预览</span>
        <span>{detail.chunks.length} 个</span>
      </div>
      <div className="space-y-2">
        {(showAll ? detail.chunks : detail.chunks.slice(0, 6)).map((chunk) => (
          <button
            key={chunk.id}
            type="button"
            onClick={() => setSelected(chunk)}
            className="w-full rounded-lg border border-line bg-white p-3 text-left transition hover:border-[#cfc4b5] hover:shadow-sm"
          >
            <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-muted">
              <span>#{chunk.chunk_index + 1}</span>
              {chunk.page && (
                <span>
                  {detail.material.kind === "video"
                    ? `幻灯片 ${chunk.page}`
                    : `第 ${chunk.page} 页`}
                </span>
              )}
              {chunk.time_start != null && (
                <span className="rounded-full bg-[#eef5f2] px-1.5 py-0.5 text-[#2f5d50]">
                  {formatVideoTime(chunk.time_start)}
                  {chunk.time_end != null
                    ? `–${formatVideoTime(chunk.time_end)}`
                    : ""}
                </span>
              )}
              <span className="rounded-full bg-[#f1ece2] px-1.5 py-0.5">
                {chunkTypeLabel(chunk.chunk_type)}
              </span>
              {chunk.knowledge_point_name && (
                <span className="rounded-full bg-[#e6edf5] px-1.5 py-0.5 text-[#3f5f7f]">
                  {chunk.knowledge_point_name}
                </span>
              )}
              {chunk.tags.slice(0, 3).map((tag) => (
                <span
                  key={tag}
                  className="rounded-full bg-[#f1ece2] px-1.5 py-0.5"
                >
                  {tag}
                </span>
              ))}
              {chunk.labels.length > 1 && (
                <span className="text-[9px] text-[#a59d90]">
                  +{chunk.labels.length - 1} 个候选标签
                </span>
              )}
              {chunk.page_image_url && (
                <span className="rounded-full bg-[#eef5f2] px-1.5 py-0.5 text-[#2f5d50]">
                  含原页
                </span>
              )}
            </div>
            <div className="mt-1 flex gap-3">
              {chunk.frame_url && (
                <img
                  src={`${API_BASE}${chunk.frame_url}`}
                  alt="视频关键帧"
                  loading="lazy"
                  className="h-16 w-28 shrink-0 rounded-md border border-line object-cover"
                />
              )}
              {chunk.figure_urls.length > 0 && firstOfPage.has(chunk.id) && (
                <img
                  src={`${API_BASE}${chunk.figure_urls[0]}`}
                  alt="资料内图形"
                  loading="lazy"
                  className="h-16 w-20 shrink-0 rounded-md border border-line bg-white object-contain"
                />
              )}
              <div className="min-w-0 flex-1">
                {chunk.heading_path && (
                  <div className="text-[9px] text-[#a59d90]">
                    {chunk.heading_path}
                  </div>
                )}
                <div className="mt-1 line-clamp-3 text-[11px] leading-5 text-[#5f5a4d]">
                  <MathText>{chunk.content}</MathText>
                </div>
                <span className="mt-1 inline-block text-[9px] text-[#a59d90]">
                  点击查看全文
                </span>
              </div>
            </div>
          </button>
        ))}
      </div>
      {detail.chunks.length > 6 && (
        <button
          type="button"
          onClick={() => setShowAll((value) => !value)}
          className="mt-3 w-full rounded-lg border border-line bg-white px-3 py-2 text-[10px] font-medium text-[#6b6459] transition hover:border-[#cfc4b5]"
        >
          {showAll
            ? "收起分块"
            : `展开全部 ${detail.chunks.length} 个分块`}
        </button>
      )}
      {selected && (
        <ChunkDetailModal
          chunk={selected}
          material={detail.material}
          onClose={() => setSelected(null)}
        />
      )}
    </div>
  );
}

function ChunkDetailModal({
  chunk,
  material,
  onClose,
}: {
  chunk: MaterialChunk;
  material: Material;
  onClose: () => void;
}) {
  const isVideo = material.kind === "video";
  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/35 p-0 sm:items-center sm:p-6"
      role="dialog"
      aria-modal="true"
      aria-label="分块详情"
    >
      <button
        type="button"
        aria-label="关闭"
        onClick={onClose}
        className="absolute inset-0 cursor-default"
      />
      <div className="relative z-10 max-h-[88vh] w-full max-w-3xl overflow-y-auto rounded-t-2xl border border-line bg-[#fdfbf7] p-5 shadow-2xl sm:rounded-2xl">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-[10px] text-muted">
              <span>#{chunk.chunk_index + 1}</span>
              {chunk.page && (
                <span>{isVideo ? `幻灯片 ${chunk.page}` : `第 ${chunk.page} 页`}</span>
              )}
              {chunk.time_start != null && (
                <span className="rounded-full bg-[#eef5f2] px-2 py-0.5 text-[#2f5d50]">
                  {formatVideoTime(chunk.time_start)}
                  {chunk.time_end != null
                    ? `–${formatVideoTime(chunk.time_end)}`
                    : ""}
                </span>
              )}
              <span className="rounded-full bg-[#f1ece2] px-2 py-0.5">
                {chunkTypeLabel(chunk.chunk_type)}
              </span>
            </div>
            <h2 className="mt-2 truncate font-serif text-lg font-semibold">
              {chunk.heading || material.title}
            </h2>
            <div className="mt-1 truncate text-[11px] text-muted">
              {chunk.heading_path || material.title}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭分块详情"
            className="rounded-lg border border-line bg-white p-1.5 text-[#6b6459]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {chunk.page_image_url && (
          <div className="mt-4">
            <div className="flex items-center justify-between gap-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-[#8a8475]">
              <span>第 {chunk.page} 页原图</span>
              <a
                href={`${API_BASE}${chunk.page_image_url}`}
                target="_blank"
                rel="noreferrer"
                className="normal-case tracking-normal text-[#3f5f7f] underline"
              >
                打开大图
              </a>
            </div>
            <a
              href={`${API_BASE}${chunk.page_image_url}`}
              target="_blank"
              rel="noreferrer"
              className="mt-1.5 block"
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={`${API_BASE}${chunk.page_image_url}`}
                alt={`第 ${chunk.page} 页原图`}
                loading="lazy"
                className="max-h-[60vh] w-full rounded-xl border border-line bg-white object-contain"
              />
            </a>
          </div>
        )}

        {chunk.figure_urls.length > 0 && (
          <div className="mt-4">
            <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[#8a8475]">
              资料内图形（{chunk.figure_urls.length}）
            </div>
            <div className="mt-2 grid gap-3 sm:grid-cols-2">
              {chunk.figure_urls.map((url) => (
                <a
                  key={url}
                  href={`${API_BASE}${url}`}
                  target="_blank"
                  rel="noreferrer"
                  className="block"
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={`${API_BASE}${url}`}
                    alt="资料内图形"
                    loading="lazy"
                    className="w-full rounded-lg border border-line bg-white object-contain"
                  />
                </a>
              ))}
            </div>
          </div>
        )}

        <div className="mt-4 grid gap-4 sm:grid-cols-[minmax(0,1fr)_220px]">
          <div className="min-w-0">
            <div className="whitespace-pre-wrap rounded-xl border border-[#ece6da] bg-white px-4 py-3 text-sm leading-7 text-[#3f3a32]">
              <MathText>{chunk.content}</MathText>
            </div>

            {chunk.labels.length > 0 && (
              <div className="mt-4">
                <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[#8a8475]">
                  候选知识点
                </div>
                <div className="mt-2 space-y-2">
                  {chunk.labels.map((label) => (
                    <div
                      key={`${label.knowledge_point_id}-${label.score}`}
                      className="rounded-lg border border-[#ece6da] bg-white px-3 py-2"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-medium text-ink">
                          {label.knowledge_point_name || "未命名知识点"}
                        </span>
                        <span className="text-[10px] text-muted">
                          {label.subject}
                          {label.module ? ` · ${label.module}` : ""}
                        </span>
                        <span className="ml-auto rounded-full bg-[#e6edf5] px-2 py-0.5 text-[10px] text-[#3f5f7f]">
                          置信度 {Math.round(label.confidence * 100)}%
                        </span>
                      </div>
                      {label.tags.length > 0 && (
                        <div className="mt-1 flex flex-wrap gap-1.5">
                          {label.tags.map((tag) => (
                            <span
                              key={tag}
                              className="rounded-full bg-[#f1ece2] px-2 py-0.5 text-[9px] text-[#6b6459]"
                            >
                              {tag}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          <aside className="space-y-3">
            {chunk.frame_url && (
              <div>
                <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[#8a8475]">
                  关键帧
                </div>
                <img
                  src={`${API_BASE}${chunk.frame_url}`}
                  alt="视频关键帧"
                  className="mt-1.5 w-full rounded-lg border border-line object-cover"
                />
              </div>
            )}
            <div className="rounded-xl border border-[#ece6da] bg-white px-3 py-2.5 text-[11px] leading-6 text-[#5f5a4d]">
              <div className="flex justify-between gap-2">
                <span className="text-muted">资料</span>
                <span className="truncate text-right">{material.title}</span>
              </div>
              <div className="flex justify-between gap-2">
                <span className="text-muted">知识点</span>
                <span className="truncate text-right">
                  {chunk.knowledge_point_name || "未归类"}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span className="text-muted">类型</span>
                <span>{chunkTypeLabel(chunk.chunk_type)}</span>
              </div>
              {chunk.tags.length > 0 && (
                <div className="mt-1 border-t border-[#f0ebe1] pt-1">
                  <div className="text-muted">标签</div>
                  <div className="mt-1 flex flex-wrap gap-1.5">
                    {chunk.tags.map((tag) => (
                      <span
                        key={tag}
                        className="rounded-full bg-[#f1ece2] px-2 py-0.5 text-[9px]"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </aside>
        </div>
      </div>
    </div>
  );
}

function SearchResults({ result }: { result: SearchResponse }) {
  const [selected, setSelected] = useState<SearchHit | null>(null);
  return (
    <div className="mt-4 space-y-3">
      {result.cards.map((card) => (
        <div
          key={card.kp_id}
          className="rounded-xl border border-[#d9e4e0] bg-[#eef5f2] p-3"
        >
          <div className="flex items-center gap-2 text-xs font-medium text-[#2f5d50]">
            <Layers3 className="h-3.5 w-3.5" />
            {card.title}
          </div>
          <div className="mt-1 text-[11px] leading-5 text-[#3f5d54]">
            <MathText>{card.summary}</MathText>
          </div>
        </div>
      ))}

      {result.results.length === 0 ? (
        <div className="rounded-xl border border-dashed border-line px-3 py-4 text-xs text-muted">
          没有找到结果。先导入示例资料或上传一份资料。
        </div>
      ) : (
        result.results.map((hit) => (
          <div
            key={hit.chunk_id}
            className="rounded-xl border border-line bg-[#faf7f1] p-3 transition hover:border-[#d3c8b8]"
          >
            <button
              type="button"
              onClick={() => setSelected(hit)}
              aria-label={`查看搜索结果详情：${hit.heading || hit.material_title}`}
              className="block w-full text-left"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-muted">
                <span className="font-medium text-ink">
                  {hit.material_title}
                </span>
                <span>score {hit.score.toFixed(3)}</span>
              </div>
              <p className="mt-1 line-clamp-4 text-[11px] leading-5 text-[#5f5a4d]">
                {hit.content}
              </p>
            </button>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px] text-muted">
              {hit.page_url ? (
                <a href={`${API_BASE}${hit.page_url}`} target="_blank" rel="noreferrer" className="underline">
                  查看 PDF 原页 · 第 {hit.page} 页
                </a>
              ) : hit.page && <span>第 {hit.page} 页</span>}
              {hit.adjacent_pages?.map((adjacent) => (
                <a key={adjacent.page} href={`${API_BASE}${adjacent.page_url}`} target="_blank" rel="noreferrer" className="underline">
                  相邻页 {adjacent.page}
                </a>
              ))}
              {hit.time_start != null && (
                <span className="rounded-full bg-[#eef5f2] px-1.5 py-0.5 text-[#2f5d50]">
                  {formatVideoTime(hit.time_start)}
                  {hit.time_end != null
                    ? `–${formatVideoTime(hit.time_end)}`
                    : ""}
                </span>
              )}
              {hit.knowledge_point_name && (
                <span className="rounded-full bg-[#e6edf5] px-1.5 py-0.5 text-[#3f5f7f]">
                  {hit.knowledge_point_name}
                </span>
              )}
              <button
                type="button"
                onClick={() => setSelected(hit)}
                className="font-medium text-[#3f5f7f] underline"
              >
                查看详情
              </button>
            </div>
          </div>
        ))
      )}
      {selected && (
        <SearchHitDetailModal hit={selected} onClose={() => setSelected(null)} />
      )}
    </div>
  );
}

function SearchHitDetailModal({ hit, onClose }: { hit: SearchHit; onClose: () => void }) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const isVideo = hit.time_start != null || Boolean(hit.frame_url);
  const classification = [hit.subject, hit.module].filter(Boolean).join(" · ");

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/35 p-0 sm:items-center sm:p-6"
      role="dialog"
      aria-modal="true"
      aria-label="搜索结果详情"
    >
      <button
        type="button"
        aria-label="关闭"
        onClick={onClose}
        className="absolute inset-0 cursor-default"
      />
      <div className="relative z-10 max-h-[88vh] w-full max-w-3xl overflow-y-auto rounded-t-2xl border border-line bg-[#fdfbf7] p-5 shadow-2xl sm:rounded-2xl">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-[10px] text-muted">
              {hit.page != null && (
                <span>
                  {isVideo ? `幻灯片 ${hit.page}` : `第 ${hit.page} 页`}
                </span>
              )}
              {hit.time_start != null && (
                <span className="rounded-full bg-[#eef5f2] px-2 py-0.5 text-[#2f5d50]">
                  {formatVideoTime(hit.time_start)}
                  {hit.time_end != null
                    ? `–${formatVideoTime(hit.time_end)}`
                    : ""}
                </span>
              )}
              <span className="rounded-full bg-[#f1ece2] px-2 py-0.5">
                {chunkTypeLabel(hit.chunk_type)}
              </span>
              <span>相关度 {hit.score.toFixed(3)}</span>
            </div>
            <h2 className="mt-2 truncate font-serif text-lg font-semibold">
              {hit.heading || hit.material_title}
            </h2>
            <div className="mt-1 truncate text-[11px] text-muted">
              {hit.heading_path || hit.material_title}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭搜索结果详情"
            className="rounded-lg border border-line bg-white p-1.5 text-[#6b6459]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {hit.frame_url && (
          <div className="mt-4">
            <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[#8a8475]">
              关键帧
            </div>
            <img
              src={`${API_BASE}${hit.frame_url}`}
              alt="视频关键帧"
              className="mt-1.5 w-full rounded-xl border border-line object-cover"
            />
          </div>
        )}

        {hit.page_url && (
          <div className="mt-4">
            <div className="flex items-center justify-between gap-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-[#8a8475]">
              <span>第 {hit.page} 页原图</span>
              <a
                href={`${API_BASE}${hit.page_url}`}
                target="_blank"
                rel="noreferrer"
                className="normal-case tracking-normal text-[#3f5f7f] underline"
              >
                打开大图
              </a>
            </div>
            <a
              href={`${API_BASE}${hit.page_url}`}
              target="_blank"
              rel="noreferrer"
              className="mt-1.5 block"
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={`${API_BASE}${hit.page_url}`}
                alt={`第 ${hit.page} 页原图`}
                loading="lazy"
                className="max-h-[60vh] w-full rounded-xl border border-line bg-white object-contain"
              />
            </a>
          </div>
        )}

        <div className="mt-4 grid gap-4 sm:grid-cols-[minmax(0,1fr)_220px]">
          <div className="min-w-0">
            <div className="whitespace-pre-wrap rounded-xl border border-[#ece6da] bg-white px-4 py-3 text-sm leading-7 text-[#3f3a32]">
              <MathText>{hit.content}</MathText>
            </div>

            {hit.adjacent_pages?.length ? (
              <div className="mt-4">
                <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[#8a8475]">
                  相邻页
                </div>
                <div className="mt-2 space-y-2">
                  {hit.adjacent_pages.map((adjacent) => (
                    <div
                      key={adjacent.page}
                      className="rounded-lg border border-[#ece6da] bg-white px-3 py-2"
                    >
                      <div className="flex items-center justify-between gap-2 text-[10px] text-muted">
                        <span>第 {adjacent.page} 页</span>
                        <a
                          href={`${API_BASE}${adjacent.page_url}`}
                          target="_blank"
                          rel="noreferrer"
                          className="text-[#3f5f7f] underline"
                        >
                          查看原页
                        </a>
                      </div>
                      <p className="mt-1 whitespace-pre-wrap text-[11px] leading-5 text-[#5f5a4d]">
                        <MathText>{adjacent.content}</MathText>
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}

            {hit.labels.length > 0 && (
              <div className="mt-4">
                <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[#8a8475]">
                  候选知识点
                </div>
                <div className="mt-2 space-y-2">
                  {hit.labels.map((label) => (
                    <div
                      key={`${label.knowledge_point_id}-${label.score}`}
                      className="rounded-lg border border-[#ece6da] bg-white px-3 py-2"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-medium text-ink">
                          {label.knowledge_point_name || "未命名知识点"}
                        </span>
                        <span className="text-[10px] text-muted">
                          {label.subject}
                          {label.module ? ` · ${label.module}` : ""}
                        </span>
                        <span className="ml-auto rounded-full bg-[#e6edf5] px-2 py-0.5 text-[10px] text-[#3f5f7f]">
                          置信度 {Math.round(label.confidence * 100)}%
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          <aside className="space-y-3">
            <div className="rounded-xl border border-[#ece6da] bg-white px-3 py-2.5 text-[11px] leading-6 text-[#5f5a4d]">
              <div className="flex justify-between gap-2">
                <span className="text-muted">资料</span>
                <span className="truncate text-right">{hit.material_title}</span>
              </div>
              <div className="flex justify-between gap-2">
                <span className="text-muted">科目 / 模块</span>
                <span className="truncate text-right">{classification || "未分类"}</span>
              </div>
              <div className="flex justify-between gap-2">
                <span className="text-muted">知识点</span>
                <span className="truncate text-right">
                  {hit.knowledge_point_name || "未归类"}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span className="text-muted">类型</span>
                <span>{chunkTypeLabel(hit.chunk_type)}</span>
              </div>
              {hit.tags.length > 0 && (
                <div className="mt-1 border-t border-[#f0ebe1] pt-1">
                  <div className="text-muted">标签</div>
                  <div className="mt-1 flex flex-wrap gap-1.5">
                    {hit.tags.map((tag) => (
                      <span
                        key={tag}
                        className="rounded-full bg-[#f1ece2] px-2 py-0.5 text-[9px]"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </aside>
        </div>
      </div>
    </div>
  );
}

function formatVideoTime(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (value: number) => String(value).padStart(2, "0");
  return hours
    ? `${hours}:${pad(minutes)}:${pad(secs)}`
    : `${pad(minutes)}:${pad(secs)}`;
}

function chunkTypeLabel(type: string): string {
  const labels: Record<string, string> = {
    method: "方法",
    formula: "公式",
    definition: "定义",
    trap: "易错",
    example: "例题",
    question: "题目",
    summary: "概述",
  };
  return labels[type] ?? "概述";
}

function kindLabel(kind: string): string {
  if (kind === "url") return "网页";
  if (kind === "sample") return "示例";
  if (kind === "image") return "图片";
  if (kind === "video") return "视频";
  if (kind === "audio") return "音频";
  return "文件";
}

function formatSize(bytes: number): string {
  if (!bytes) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
