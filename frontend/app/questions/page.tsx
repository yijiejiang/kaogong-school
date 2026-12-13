"use client";

import { Markdown, MathText } from "@/components/Markdown";
import {
  ArrowLeft,
  ChevronDown,
  Crop,
  Crosshair,
  FileQuestion,
  Loader2,
  Maximize2,
  Minus,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Tag,
  Trash2,
  X,
} from "lucide-react";
import Link from "next/link";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";

import {
  API_BASE,
  cropQuestion,
  deleteQuestion,
  extractQuestions,
  fetchExtractJob,
  fetchMaterials,
  fetchQuestions,
  fetchQuestionTags,
  recheckQuestionContext,
  updateQuestion,
} from "@/lib/api";
import { QuestionContext } from "@/components/QuestionContext";
import type {
  BankQuestion,
  BankTagsResponse,
  ExtractJob,
  Material,
  QuestionBankView,
} from "@/lib/types";
import { cn } from "@/lib/utils";

const DIFFICULTY_LABEL: Record<number, string> = {
  1: "很易",
  2: "较易",
  3: "中等",
  4: "较难",
  5: "很难",
};

const POLL_INTERVAL_MS = 1500;
const PAGE_SIZE = 50;
const BANK_VIEWS = { ready: "可练", review: "待复核", original: "原卷", } as const;

async function pollExtractJob(
  jobId: string,
  onUpdate: (job: ExtractJob) => void,
): Promise<ExtractJob> {
  for (;;) {
    const job = await fetchExtractJob(jobId);
    onUpdate(job);
    if (job.status === "done" || job.status === "failed") {
      return job;
    }
    await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
  }
}

export default function QuestionBankPage() {
  const [questions, setQuestions] = useState<BankQuestion[]>([]);
  const [tagData, setTagData] = useState<BankTagsResponse | null>(null);
  const [materials, setMaterials] = useState<Material[]>([]);
  const [loading, setLoading] = useState(true);
  const [tag, setTag] = useState("");
  const [module, setModule] = useState("");
  const [search, setSearch] = useState("");
  const [view, setView] = useState<QuestionBankView>("ready");
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const requestVersion = useRef(0);
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState<{
    kind: "success" | "error" | "busy";
    text: string;
    retry?: () => void;
  } | null>(null);
  const [editing, setEditing] = useState<BankQuestion | null>(null);
  const [cropping, setCropping] = useState<BankQuestion | null>(null);

  const load = useCallback(async () => {
    const version = ++requestVersion.current;
    setLoading(true);
    try {
      const [page, tags] = await Promise.all([
        fetchQuestions({ tag, module, search, view, offset, limit: PAGE_SIZE }),
        fetchQuestionTags(view),
      ]);
      if (version !== requestVersion.current) return;
      setQuestions(page.items);
      setTotal(page.total);
      setTagData(tags);
      if (offset && page.items.length === 0) setOffset(Math.max(0, offset - PAGE_SIZE));
    } catch (error) {
      if (version !== requestVersion.current) return;
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "加载题库失败",
      });
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  }, [module, search, tag, view, offset]);

  useEffect(() => {
    void load();
    return () => { requestVersion.current += 1; };
  }, [load, refresh]);

  useEffect(() => {
    fetchMaterials().then(setMaterials).catch(() => setMaterials([]));
  }, []);

  const visibleTags = useMemo(
    () => (tagData?.tags ?? []).slice(0, 40),
    [tagData],
  );

  const runExtract = async (materialId: string, force = false) => {
    setBusy(materialId);
    setNotice({
      kind: "busy",
      text: "正在识别题目…",
    });
    try {
      const started = await extractQuestions(materialId, force);
      const finished = await pollExtractJob(started.job_id, (job) => {
        setNotice({
          kind: "busy",
          text: `${job.message}${job.progress > 0 ? `（${Math.round(job.progress * 100)}%）` : ""}`,
        });
      });

      if (finished.status === "failed") {
        setNotice({
          kind: "error",
          text: finished.error || "识别失败",
        });
      } else if (finished.result?.skipped === "answer_key") {
        setNotice({
          kind: "error",
          text: finished.result.warning || "这份资料是解析篇",
          retry: () => void runExtract(materialId, true),
        });
      } else {
        const count = finished.result?.questions ?? 0;
        const warning = finished.result?.warning;
        setNotice({
          kind: "success",
          text: `识别完成：新增 ${count} 道题（${finished.result?.model || "规则"}）${
            warning ? `。${warning}` : ""
          }`,
        });
      }
      setRefresh((value) => value + 1);
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "识别失败",
      });
    } finally {
      setBusy("");
    }
  };

  const remove = async (id: string) => {
    setBusy(id);
    try {
      await deleteQuestion(id);
      setRefresh((value) => value + 1);
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "删除失败",
      });
    } finally {
      setBusy("");
    }
  };

  const recheck = async (question: BankQuestion) => {
    setBusy(question.id);
    setNotice({ kind: "busy", text: "正在核对 PDF 原页…" });
    try {
      const updated = await recheckQuestionContext(question.id);
      setNotice({ kind: "success", text: updated.quality_status === "approved" ? "已补齐作答条件，题目已移入可练。" : "已补齐作答条件，答案仍待复核。" });
      setRefresh((value) => value + 1);
    } catch (error) {
      setNotice({ kind: "error", text: error instanceof Error ? error.message : "暂时无法补读原页。" });
    } finally {
      setBusy("");
    }
  };

  const save = async (
    question: BankQuestion,
    payload: Parameters<typeof updateQuestion>[1],
  ) => {
    setBusy(question.id);
    try {
      const updated = await updateQuestion(question.id, payload);
      setQuestions((current) =>
        current.map((item) => (item.id === updated.id ? updated : item)),
      );
      setEditing(null);
      setRefresh((value) => value + 1);
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "保存失败",
      });
    } finally {
      setBusy("");
    }
  };

  return (
    <main className="min-h-screen bg-[#f7f4ee] text-ink">
      <div className="mx-auto max-w-5xl px-4 py-8 sm:px-6">
        <Link
          href="/library"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[#8a8475] hover:text-ink"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          返回资料库
        </Link>
        <div className="mt-3 flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 font-serif text-2xl font-semibold">
              <FileQuestion className="h-5 w-5 text-[#3f5f7f]" />
              题库
            </h1>
            <p className="mt-1.5 max-w-2xl text-xs leading-5 text-[#6b6459]">
              上传的题目会自动识别并打标签。出卷时可以直接按标签选题，比如「牛吃草」「概率问题」。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={module}
              onChange={(event) => { setModule(event.target.value); setOffset(0); }}
              className="h-9 rounded-lg border border-[#d8d0c4] bg-white px-2.5 text-xs outline-none focus:border-ink"
            >
              <option value="">全部模块</option>
              {(tagData?.modules ?? []).map((item) => (
                <option key={item.module} value={item.module}>
                  {item.module}（{item.count}）
                </option>
              ))}
            </select>
            <select
              value=""
              onChange={(event) => {
                if (event.target.value) void runExtract(event.target.value);
              }}
              disabled={Boolean(busy)}
              className="h-9 max-w-[220px] rounded-lg border border-[#d8d0c4] bg-white px-2.5 text-xs outline-none focus:border-ink"
            >
              <option value="">从资料重新识别</option>
              {materials.map((material) => (
                <option key={material.id} value={material.id}>
                  {material.title}
                </option>
              ))}
            </select>
          </div>
        </div>

        {notice && (
          <div
            className={cn(
              "mt-4 flex items-start justify-between gap-3 rounded-xl border px-4 py-3 text-xs leading-5",
              notice.kind === "success" &&
                "border-[#c8ded4] bg-[#eef7f2] text-[#2f5d50]",
              notice.kind === "error" &&
                "border-[#ecc9c2] bg-[#fbe9e7] text-[#a33a2a]",
              notice.kind === "busy" &&
                "border-[#d8d0c4] bg-[#faf7f1] text-[#6b6459]",
            )}
          >
            <span>{notice.text}</span>
            <div className="flex shrink-0 items-center gap-2">
              {notice.kind === "busy" && (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              )}
              {notice.retry && (
                <button
                  type="button"
                  onClick={() => {
                    const retry = notice.retry;
                    setNotice(null);
                    retry?.();
                  }}
                  className="whitespace-nowrap rounded-md border border-[#a33a2a] px-2 py-1 text-[10px] font-medium"
                >
                  仍要识别
                </button>
              )}
              {notice.kind !== "busy" && (
                <button
                  type="button"
                  onClick={() => setNotice(null)}
                  aria-label="关闭"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>
        )}

        <div aria-label="题库分类" className="mt-5 flex gap-2">
          {(Object.keys(BANK_VIEWS) as QuestionBankView[]).map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={view === key}
              className={cn("rounded-lg border px-3 py-2 text-xs", view === key ? "border-ink bg-ink text-white" : "border-line bg-white")}
              onClick={() => { setView(key); setModule(""); setTag(""); setOffset(0); }}
            >
              {BANK_VIEWS[key]}
            </button>
          ))}
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2 rounded-lg border border-[#d8d0c4] bg-white px-2.5">
            <Search className="h-3.5 w-3.5 text-[#a59d90]" />
            <input
              value={search}
              onChange={(event) => { setSearch(event.target.value); setOffset(0); }}
              placeholder="搜索题干"
              className="h-9 w-48 bg-transparent text-xs outline-none"
            />
          </div>
          <span className="text-[11px] text-[#8a8475]">
            共 <strong className="text-ink">{total}</strong> 道题
          </span>
          {(tag || module || search) && (
            <button
              type="button"
              onClick={() => {
                setTag("");
                setModule("");
                setSearch("");
                setOffset(0);
              }}
              className="rounded-md border border-[#d8d0c4] bg-white px-2 py-1 text-[10px] text-[#6b6459] hover:border-ink hover:text-ink"
            >
              清除筛选
            </button>
          )}
        </div>

        {visibleTags.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() => { setTag(""); setOffset(0); }}
              className={cn(
                "rounded-full border px-2.5 py-1 text-[10px] font-medium",
                tag === ""
                  ? "border-ink bg-ink text-white"
                  : "border-[#d8d0c4] bg-white text-[#6b6459]",
              )}
            >
              全部标签
            </button>
            {visibleTags.map((item) => (
              <button
                key={item.tag}
                type="button"
                onClick={() => { setTag(tag === item.tag ? "" : item.tag); setOffset(0); }}
                className={cn(
                  "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[10px] font-medium",
                  tag === item.tag
                    ? "border-[#3f5f7f] bg-[#e6edf5] text-[#3f5f7f]"
                    : "border-[#d8d0c4] bg-white text-[#6b6459]",
                )}
              >
                <Tag className="h-2.5 w-2.5" />
                {item.tag}
                <span className="text-[9px] text-[#a59d90]">{item.count}</span>
              </button>
            ))}
          </div>
        )}

        {loading ? (
          <div className="mt-10 flex items-center justify-center gap-2 text-xs text-[#8a8475]">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在加载题库
          </div>
        ) : (
          <div className="mt-5 space-y-2">
            {questions.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[#d8d0c4] bg-white/50 px-6 py-12 text-center text-xs leading-6 text-[#8a8475]">
                这里暂无题目。
              </div>
            ) : (
              questions.map((question) => (
                <QuestionCard
                  key={question.id}
                  question={question}
                  busy={busy === question.id}
                  onEdit={() => setEditing(question)}
                  onCrop={() => setCropping(question)}
                  onDelete={() => void remove(question.id)}
                  onRecheck={() => void recheck(question)}
                />
              ))
            )}
          </div>
        )}
        {!loading && total > PAGE_SIZE && (
          <nav aria-label="题库分页" className="mt-4 flex items-center justify-between text-sm">
            <button type="button" className="disabled:opacity-40" disabled={offset === 0} onClick={() => setOffset(offset - PAGE_SIZE)}>上一页</button>
            <span>{offset + 1}–{Math.min(offset + PAGE_SIZE, total)} / {total}</span>
            <button type="button" className="disabled:opacity-40" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)}>下一页</button>
          </nav>
        )}
      </div>

      {editing && (
        <EditDrawer
          question={editing}
          busy={busy === editing.id}
          onClose={() => setEditing(null)}
          onSave={(payload) => void save(editing, payload)}
        />
      )}

      {cropping && (
        <CropDialog
          question={cropping}
          onClose={() => setCropping(null)}
          onSaved={(updated) => {
            setCropping(null);
            setQuestions((current) =>
              current.map((item) =>
                item.id === updated.id
                  ? {
                      ...updated,
                      image_url: updated.image_url
                        ? `${updated.image_url}?v=${Date.now()}`
                        : updated.image_url,
                    }
                  : item,
              ),
            );
            setNotice({ kind: "success", text: "题图已更新" });
          }}
        />
      )}
    </main>
  );
}

function QuestionCard({
  question,
  busy,
  onEdit,
  onCrop,
  onDelete,
  onRecheck,
}: {
  question: BankQuestion;
  busy: boolean;
  onEdit: () => void;
  onCrop: () => void;
  onDelete: () => void;
  onRecheck: () => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <article className="rounded-xl border border-[#e5ded1] bg-white/85 px-4 py-3">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 shrink-0 rounded-md bg-[#f0ebe1] px-2 py-0.5 text-[10px] text-[#6b6459]">
          {question.module || "未分类"}
        </span>
        <div className="min-w-0 flex-1">
          <MathText className="line-clamp-2 text-xs leading-5 text-[#3f3a32]">{question.stem}</MathText>
          {question.image_url && (
            /* eslint-disable-next-line @next/next/no-img-element */
            <img
              src={`${API_BASE}${question.image_url}`}
              alt="题目原图"
              loading="lazy"
              className="mt-2 max-h-40 rounded-lg border border-line bg-white object-contain"
            />
          )}
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            {question.question_no ? (
              <span className="rounded-full bg-[#f1ece2] px-2 py-0.5 text-[10px]">
                原题 {question.question_no}
              </span>
            ) : null}
            {question.tags.map((item) => (
              <span
                key={item}
                className="rounded-full bg-[#e6edf5] px-2 py-0.5 text-[10px] text-[#3f5f7f]"
              >
                {item}
              </span>
            ))}
            <span className="text-[10px] text-[#a59d90]">
              {DIFFICULTY_LABEL[question.difficulty] ?? question.difficulty}
              {question.answer ? ` · 答案 ${question.answer}` : ""}
            </span>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {busy && <Loader2 className="h-3.5 w-3.5 animate-spin text-[#8a8475]" />}
          {question.page_image_url && question.quality_status !== "source_only" && (
            <button
              type="button"
              onClick={onCrop}
              disabled={busy}
              className="rounded-md border border-[#d8c39a] bg-[#fffaf0] p-1.5 text-[#8a6a24] disabled:opacity-40"
              aria-label="裁剪题目图片"
              title="裁剪题目图片"
            >
              <Crop className="h-3 w-3" />
            </button>
          )}
          {question.quality_status === "source_only" ? (
            <Link href={`/exams?set=${encodeURIComponent(question.paper_set_id)}`} className="rounded-md border px-2 py-1 text-xs">
              打开套卷
            </Link>
          ) : <>
          <button
            type="button"
            onClick={onEdit}
            disabled={busy}
            className="rounded-md border border-[#d8d0c4] p-1.5 text-[#6b6459] disabled:opacity-40"
            aria-label="编辑题目"
          >
            <Pencil className="h-3 w-3" />
          </button>
          <button
            type="button"
            onClick={onDelete}
            disabled={busy}
            className="rounded-md border border-[#ecc9c2] p-1.5 text-[#a33a2a] disabled:opacity-40"
            aria-label="从题库移出"
          >
            <Trash2 className="h-3 w-3" />
          </button>
          </>}
        </div>
      </div>

      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="mt-2 inline-flex items-center gap-1 text-[10px] text-[#8a8475]"
      >
        <ChevronDown
          className={cn("h-3 w-3 transition", open && "rotate-180")}
        />
        {open ? "收起" : "展开选项与解析"}
      </button>

      {open && (
        <div className="mt-2 space-y-2 rounded-lg bg-[#faf7f1] px-3 py-2 text-[11px] leading-5 text-[#5f5a4d]">
          <QuestionContext question={question} />
          {question.material_images?.map((url, index) => (
            /* eslint-disable-next-line @next/next/no-img-element */
            <img key={url} src={`${API_BASE}${url}`} alt={`题目材料 ${index + 1}`} loading="lazy"
              className="max-w-full rounded-lg border border-line bg-white" />
          ))}
          <MathText className="whitespace-pre-wrap text-sm leading-6">{question.stem}</MathText>
          {question.source === "material" && question.context_review === "缺少题干列出的作答条件" && question.source_page ? (
            <button type="button" disabled={busy} onClick={onRecheck}
              className="rounded-md border border-line bg-white px-2 py-1 text-xs">
              从原页补读条件
            </button>
          ) : null}
          {question.options.length > 0 && (
            <div className="space-y-1">
              {question.options.map((option) => (
                <div key={option.key} className="flex gap-2">
                  <span
                    className={cn(
                      "shrink-0 font-medium",
                      question.answer.split("、").includes(option.key)
                        ? "text-[#2f5d50]"
                        : "text-[#8a8475]",
                    )}
                  >
                    {option.key}.
                  </span>
                  <MathText>{option.text}</MathText>
                </div>
              ))}
            </div>
          )}
          {question.explanation && (
            <div>
              <span className="text-[#8a8475]">解析：</span>
              <Markdown className="math-content">{question.explanation}</Markdown>
            </div>
          )}
          {question.source && (
            <p className="text-[9px] text-[#a59d90]">
              来源：{question.source}
              {question.material_id ? ` · ${question.material_id.slice(0, 8)}` : ""}
              {question.source_page ? ` · 原 PDF 第 ${question.source_page} 页` : ""}
            </p>
          )}
          {question.quality_status === "needs_review" && (
            <p>{question.review_reason || "请核对原题内容、材料和答案。"}</p>
          )}
        </div>
      )}
    </article>
  );
}


type CropBox = { x: number; y: number; w: number; h: number };
type CropMode = "move" | "nw" | "ne" | "sw" | "se";
const MIN_CROP = 0.03;

function clampCrop(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

function CropDialog({
  question,
  onClose,
  onSaved,
}: {
  question: BankQuestion;
  onClose: () => void;
  onSaved: (question: BankQuestion) => void;
}) {
  const initial = useMemo<CropBox>(() => {
    const bbox = question.crop_bbox;
    if (Array.isArray(bbox) && bbox.length === 4) {
      const values = bbox.map(Number);
      const x1 = clampCrop(Math.min(values[0], values[2]), 0, 0.97);
      const y1 = clampCrop(Math.min(values[1], values[3]), 0, 0.97);
      return {
        x: x1,
        y: y1,
        w: clampCrop(Math.abs(values[2] - values[0]), MIN_CROP, 1 - x1),
        h: clampCrop(Math.abs(values[3] - values[1]), MIN_CROP, 1 - y1),
      };
    }
    return { x: 0, y: 0, w: 1, h: 1 };
  }, [question]);
  const [crop, setCrop] = useState<CropBox>(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);
  const [baseSize, setBaseSize] = useState<{ w: number; h: number } | null>(
    null,
  );
  const [zoom, setZoom] = useState(1);
  const centeredRef = useRef(false);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<{
    mode: CropMode;
    startX: number;
    startY: number;
    rect: DOMRect;
    crop: CropBox;
  } | null>(null);

  const computeBase = useCallback(() => {
    const scroller = scrollRef.current;
    if (!scroller || !natural) return;
    const maxW = Math.max(240, scroller.clientWidth - 16);
    const maxH = Math.max(
      240,
      Math.min(window.innerHeight * 0.72, scroller.clientHeight - 12),
    );
    const scale = Math.min(maxW / natural.w, maxH / natural.h);
    setBaseSize({ w: natural.w * scale, h: natural.h * scale });
  }, [natural]);

  useEffect(() => {
    computeBase();
  }, [computeBase]);

  useEffect(() => {
    if (!natural) return;
    const onResize = () => computeBase();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [natural, computeBase]);

  useEffect(() => {
    const scroller = scrollRef.current;
    if (!scroller || !natural) return;
    const observer = new ResizeObserver(() => computeBase());
    observer.observe(scroller);
    return () => observer.disconnect();
  }, [natural, computeBase]);

  const centerOnCrop = useCallback(
    (nextZoom: number) => {
      const scroller = scrollRef.current;
      if (!scroller || !baseSize) return;
      const width = baseSize.w * nextZoom;
      const height = baseSize.h * nextZoom;
      const centerX = (crop.x + crop.w / 2) * width;
      const centerY = (crop.y + crop.h / 2) * height;
      scroller.scrollLeft = Math.max(0, centerX - scroller.clientWidth / 2);
      scroller.scrollTop = Math.max(0, centerY - scroller.clientHeight / 2);
    },
    [baseSize, crop],
  );

  const scheduleCenter = useCallback(
    (nextZoom: number) => {
      requestAnimationFrame(() =>
        requestAnimationFrame(() => centerOnCrop(nextZoom)),
      );
    },
    [centerOnCrop],
  );

  useEffect(() => {
    if (!baseSize || centeredRef.current) return;
    const scroller = scrollRef.current;
    if (!scroller) return;
    const partial = crop.w < 0.95 || crop.h < 0.95;
    const cropW = Math.max(1, crop.w * baseSize.w);
    const cropH = Math.max(1, crop.h * baseSize.h);
    const nextZoom = partial
      ? Math.min(
          6,
          Math.max(
            1,
            Math.min(
              (scroller.clientWidth * 0.8) / cropW,
              (scroller.clientHeight * 0.8) / cropH,
            ),
          ),
        )
      : 1;
    setZoom(nextZoom);
    centeredRef.current = true;
    scheduleCenter(nextZoom);
  }, [baseSize, crop, scheduleCenter]);

  const applyZoom = (value: number) => {
    const next = Math.min(6, Math.max(1, Math.round(value * 10) / 10));
    setZoom(next);
    scheduleCenter(next);
  };

  const fitPage = () => {
    setZoom(1);
    const scroller = scrollRef.current;
    if (scroller) {
      scroller.scrollLeft = 0;
      scroller.scrollTop = 0;
    }
  };

  const beginDrag = (
    event: ReactPointerEvent<HTMLElement>,
    mode: CropMode,
  ) => {
    event.preventDefault();
    event.stopPropagation();
    const rect = wrapperRef.current?.getBoundingClientRect();
    if (!rect) return;
    dragRef.current = {
      mode,
      startX: event.clientX,
      startY: event.clientY,
      rect,
      crop,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const moveDrag = (event: ReactPointerEvent<HTMLElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    const dx = (event.clientX - drag.startX) / drag.rect.width;
    const dy = (event.clientY - drag.startY) / drag.rect.height;
    const start = drag.crop;
    let { x, y, w, h } = start;
    if (drag.mode === "move") {
      x = clampCrop(start.x + dx, 0, 1 - start.w);
      y = clampCrop(start.y + dy, 0, 1 - start.h);
    } else {
      if (drag.mode.includes("w")) {
        const nextX = clampCrop(
          start.x + dx,
          0,
          start.x + start.w - MIN_CROP,
        );
        w = start.x + start.w - nextX;
        x = nextX;
      }
      if (drag.mode.includes("e")) {
        w = clampCrop(start.w + dx, MIN_CROP, 1 - start.x);
      }
      if (drag.mode.includes("n")) {
        const nextY = clampCrop(
          start.y + dy,
          0,
          start.y + start.h - MIN_CROP,
        );
        h = start.y + start.h - nextY;
        y = nextY;
      }
      if (drag.mode.includes("s")) {
        h = clampCrop(start.h + dy, MIN_CROP, 1 - start.y);
      }
    }
    setCrop({ x, y, w, h });
  };

  const endDrag = () => {
    dragRef.current = null;
  };

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const updated = await cropQuestion(question.id, [
        crop.x,
        crop.y,
        crop.x + crop.w,
        crop.y + crop.h,
      ]);
      onSaved(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存裁剪失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[60] flex flex-col bg-black/85 p-4 text-white">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-sm font-semibold">裁剪题目图片</div>
          <div className="mt-0.5 truncate text-[11px] text-white/60">
            {question.stem}
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="关闭裁剪"
          className="rounded-lg border border-white/20 p-1.5 text-white/80"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div
        ref={scrollRef}
        className="min-h-0 flex-1 overflow-auto overscroll-contain py-3"
      >
        <div
          ref={wrapperRef}
          className="relative mx-auto block w-fit overflow-hidden rounded-lg bg-white"
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={`${API_BASE}${question.page_image_url ?? ""}`}
            alt="题目原页"
            draggable={false}
            className={cn(
              "block select-none",
              baseSize
                ? "max-h-none max-w-none"
                : "max-h-[72vh] w-auto max-w-full",
            )}
            style={
              baseSize
                ? {
                    width: `${baseSize.w * zoom}px`,
                    height: `${baseSize.h * zoom}px`,
                  }
                : undefined
            }
            onLoad={(event) =>
              setNatural({
                w: event.currentTarget.naturalWidth,
                h: event.currentTarget.naturalHeight,
              })
            }
          />
          <div
            className="absolute cursor-move touch-none border-2 border-white"
            style={{
              left: `${crop.x * 100}%`,
              top: `${crop.y * 100}%`,
              width: `${crop.w * 100}%`,
              height: `${crop.h * 100}%`,
              boxShadow: "0 0 0 9999px rgba(0,0,0,.45)",
            }}
            onPointerDown={(event) => beginDrag(event, "move")}
            onPointerMove={moveDrag}
            onPointerUp={endDrag}
          >
            {(
              [
                ["nw", "left-0 top-0 cursor-nwse-resize"],
                ["ne", "right-0 top-0 cursor-nesw-resize"],
                ["sw", "left-0 bottom-0 cursor-nesw-resize"],
                ["se", "right-0 bottom-0 cursor-nwse-resize"],
              ] as const
            ).map(([mode, position]) => (
              <span
                key={mode}
                onPointerDown={(event) => beginDrag(event, mode)}
                onPointerMove={moveDrag}
                onPointerUp={endDrag}
                className={cn(
                  "absolute h-3.5 w-3.5 touch-none rounded-sm border border-[#b08244] bg-white",
                  position,
                )}
              />
            ))}
          </div>
        </div>
      </div>

      <div className="shrink-0 space-y-2">
        <p className="text-[11px] leading-5 text-white/60">
          打开时会定位到当前选框；拖动框内移动，拖四角缩放。框外区域会被裁掉，保存后题库和考试里的题图会立即更新。
        </p>
        {error && <p className="text-[11px] text-[#f0a99a]">{error}</p>}
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => applyZoom(zoom - 0.5)}
              disabled={zoom <= 1}
              aria-label="缩小"
              className="inline-flex items-center justify-center rounded-lg border border-white/20 p-1.5 text-white/80 transition hover:bg-white/10 disabled:opacity-40"
            >
              <Minus className="h-3.5 w-3.5" />
            </button>
            <span className="w-11 text-center text-[11px] tabular-nums text-white/70">
              {Math.round(zoom * 100)}%
            </span>
            <button
              type="button"
              onClick={() => applyZoom(zoom + 0.5)}
              disabled={zoom >= 6}
              aria-label="放大"
              className="inline-flex items-center justify-center rounded-lg border border-white/20 p-1.5 text-white/80 transition hover:bg-white/10 disabled:opacity-40"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={fitPage}
              className="ml-1 inline-flex items-center gap-1 rounded-lg border border-white/20 px-2.5 py-1.5 text-[11px] text-white/80 transition hover:bg-white/10"
            >
              <Maximize2 className="h-3.5 w-3.5" />
              看整页
            </button>
            <button
              type="button"
              onClick={() => scheduleCenter(zoom)}
              className="inline-flex items-center gap-1 rounded-lg border border-white/20 px-2.5 py-1.5 text-[11px] text-white/80 transition hover:bg-white/10"
            >
              <Crosshair className="h-3.5 w-3.5" />
              定位选框
            </button>
          </div>
          <div className="flex flex-wrap justify-end gap-2">
            <button
              type="button"
              onClick={() => {
                setCrop({ x: 0, y: 0, w: 1, h: 1 });
                fitPage();
              }}
              className="rounded-lg border border-white/20 px-3 py-2 text-[11px] text-white/80"
            >
              重置选框
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-white/20 px-3 py-2 text-[11px] text-white/80"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() => void save()}
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-lg bg-white px-4 py-2 text-[11px] font-medium text-[#1f2328] disabled:opacity-50"
            >
              {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {saving ? "保存中" : "保存裁剪"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function EditDrawer({
  question,
  busy,
  onClose,
  onSave,
}: {
  question: BankQuestion;
  busy: boolean;
  onClose: () => void;
  onSave: (payload: Parameters<typeof updateQuestion>[1]) => void;
}) {
  const [tagText, setTagText] = useState(question.tags.join("、"));
  const [module, setModule] = useState(question.module);
  const [answer, setAnswer] = useState(question.answer);
  const [difficulty, setDifficulty] = useState(question.difficulty);
  const [approve, setApprove] = useState(false);

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/30 p-0 sm:p-4">
      <button
        type="button"
        aria-label="关闭"
        onClick={onClose}
        className="absolute inset-0 cursor-default"
      />
      <aside className="relative z-10 h-full w-full max-w-md overflow-y-auto rounded-none border-l border-line bg-[#fdfbf7] p-5 shadow-2xl sm:rounded-2xl sm:border">
        <div className="flex items-start justify-between gap-3">
          <h2 className="font-serif text-lg font-semibold">编辑题目</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="rounded-lg border border-line bg-white p-1.5 text-[#6b6459]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <p className="mt-2 line-clamp-3 text-[11px] leading-5 text-[#6b6459]">
          {question.stem}
        </p>
        {question.image_url && (
          /* eslint-disable-next-line @next/next/no-img-element */
          <img
            src={`${API_BASE}${question.image_url}`}
            alt="题目原图"
            loading="lazy"
            className="mt-2 max-h-64 w-full rounded-lg border border-line bg-white object-contain"
          />
        )}

        <label className="mt-4 block">
          <span className="mb-1 block text-xs font-medium">模块</span>
          <input
            value={module}
            onChange={(event) => setModule(event.target.value)}
            className="w-full rounded-lg border border-[#d8d0c4] bg-white px-3 py-2 text-xs outline-none focus:border-ink"
          />
        </label>

        <label className="mt-3 block">
          <span className="mb-1 block text-xs font-medium">
            标签（用顿号或逗号分隔）
          </span>
          <input
            value={tagText}
            onChange={(event) => setTagText(event.target.value)}
            placeholder="牛吃草、工程问题"
            className="w-full rounded-lg border border-[#d8d0c4] bg-white px-3 py-2 text-xs outline-none focus:border-ink"
          />
        </label>

        <div className="mt-3 grid grid-cols-2 gap-3">
          <label className="block">
            <span className="mb-1 block text-xs font-medium">答案</span>
            <input
              value={answer}
              onChange={(event) => setAnswer(event.target.value)}
              placeholder="B"
              className="w-full rounded-lg border border-[#d8d0c4] bg-white px-3 py-2 text-xs outline-none focus:border-ink"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-xs font-medium">难度</span>
            <select
              value={difficulty}
              onChange={(event) => setDifficulty(Number(event.target.value))}
              className="w-full rounded-lg border border-[#d8d0c4] bg-white px-3 py-2 text-xs outline-none focus:border-ink"
            >
              {[1, 2, 3, 4, 5].map((value) => (
                <option key={value} value={value}>
                  {DIFFICULTY_LABEL[value]}
                </option>
              ))}
            </select>
          </label>
        </div>

        {question.quality_status === "needs_review" && !question.paper_set_id && (
          <label className="mt-4 flex items-center gap-2 text-xs">
            <input type="checkbox" checked={approve} onChange={(event) => setApprove(event.target.checked)} />
            题干、选项和答案已核对，移入可练
          </label>
        )}
        <button
          type="button"
          disabled={busy}
          onClick={() =>
            onSave({
              module,
              answer,
              review_approved: approve,
              difficulty,
              tags: tagText
                .split(/[、,，;；\s]+/)
                .map((item) => item.trim())
                .filter(Boolean),
            })
          }
          className="mt-5 inline-flex items-center gap-1.5 rounded-lg bg-ink px-3 py-2 text-xs font-medium text-white disabled:opacity-40"
        >
          {busy ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <RefreshCw className="h-3.5 w-3.5" />
          )}
          保存
        </button>
      </aside>
    </div>
  );
}
