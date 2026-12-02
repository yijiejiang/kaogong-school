"use client";

import {
  ChevronLeft,
  ChevronRight,
  List,
  Presentation,
  X,
} from "lucide-react";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Markdown } from "@/components/Markdown";
import type {
  DeckBlock,
  DeckSlide,
  KnowledgePresentation,
  KnowledgeUnit,
} from "@/lib/types";
import { cn } from "@/lib/utils";

function fallbackSlides(unit: KnowledgeUnit): DeckSlide[] {
  const slides: DeckSlide[] = [
    {
      layout: "cover",
      eyebrow: unit.knowledge_point_name || "知识单元",
      title: unit.title,
      subtitle: unit.summary,
      blocks: [],
    },
  ];
  if (unit.definition.trim()) {
    slides.push({
      eyebrow: "定义",
      title: "它是什么",
      blocks: [{ type: "text", text: unit.definition }],
    });
  }
  const signals = Array.from(
    new Set(
      [...unit.signals, ...unit.conditions]
        .map((item) => item.trim())
        .filter(Boolean),
    ),
  );
  if (signals.length > 0) {
    slides.push({
      eyebrow: "识别信号",
      title: "什么时候想到它",
      blocks: [{ type: "bullets", items: signals }],
    });
  }
  if (unit.steps.length > 0) {
    slides.push({
      eyebrow: "解题步骤",
      title: "按这个顺序做",
      blocks: [{ type: "steps", items: unit.steps }],
    });
  }
  if (unit.pitfalls.length > 0) {
    slides.push({
      eyebrow: "常见陷阱",
      title: "最容易错在这里",
      blocks: [{ type: "bullets", items: unit.pitfalls }],
    });
  }
  if (unit.exam_pattern.trim() || unit.variants.length > 0) {
    slides.push({
      eyebrow: "考法与变式",
      title: "会怎么考、还能怎么变",
      blocks: [
        ...(unit.exam_pattern.trim()
          ? [{ type: "text" as const, text: unit.exam_pattern }]
          : []),
        ...(unit.variants.length
          ? [{ type: "bullets" as const, items: unit.variants }]
          : []),
      ],
    });
  }
  if (unit.examples.length > 0) {
    slides.push({
      eyebrow: "例子",
      title: "放到题里长这样",
      blocks: [{ type: "bullets", items: unit.examples }],
    });
  }
  if (unit.evidence.length > 0) {
    slides.push({
      eyebrow: "原文证据",
      title: "这句话来自资料",
      blocks: unit.evidence.slice(0, 6).flatMap((item) =>
        item.quote
          ? [
              {
                type: "quote" as const,
                text: item.quote,
                source: item.page ? `第 ${item.page} 页` : "",
              },
            ]
          : [],
      ),
    });
  }
  return slides;
}

export function KnowledgeDeck({
  unit,
  presentation,
  onClose,
}: {
  unit: KnowledgeUnit;
  presentation: KnowledgePresentation | null;
  onClose: () => void;
}) {
  const slides = useMemo(
    () =>
      presentation && presentation.slides.length > 0
        ? presentation.slides
        : fallbackSlides(unit),
    [presentation, unit],
  );
  const [index, setIndex] = useState(0);
  const [showToc, setShowToc] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const touchStartRef = useRef<number | null>(null);

  const next = useCallback(() => {
    setIndex((current) => Math.min(slides.length - 1, current + 1));
  }, [slides.length]);

  const prev = useCallback(() => {
    setIndex((current) => Math.max(0, current - 1));
  }, []);

  useEffect(() => {
    const element = containerRef.current;
    if (element?.requestFullscreen) {
      element.requestFullscreen().catch(() => {
        // 浏览器/内嵌 WebView 可能拒绝全屏，浮层仍然铺满视口
      });
    }
    return () => {
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
      }
    };
  }, []);

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (
        event.key === "ArrowRight" ||
        event.key === "ArrowDown" ||
        event.key === " " ||
        event.key === "PageDown"
      ) {
        event.preventDefault();
        next();
      } else if (
        event.key === "ArrowLeft" ||
        event.key === "ArrowUp" ||
        event.key === "PageUp"
      ) {
        event.preventDefault();
        prev();
      } else if (event.key === "Home") {
        event.preventDefault();
        setIndex(0);
      } else if (event.key === "End") {
        event.preventDefault();
        setIndex(slides.length - 1);
      } else if (event.key === "Escape") {
        if (showToc) {
          setShowToc(false);
        } else {
          onClose();
        }
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [next, onClose, prev, showToc, slides.length]);

  if (slides.length === 0) return null;
  const slide = slides[Math.min(index, slides.length - 1)];
  const progress = ((index + 1) / slides.length) * 100;

  return (
    <div
      ref={containerRef}
      role="dialog"
      aria-modal="true"
      aria-label="知识演示"
      className="fixed inset-0 z-[100] flex flex-col bg-[#f6f1e7] text-ink"
      onTouchStart={(event) => {
        touchStartRef.current = event.touches[0]?.clientX ?? null;
      }}
      onTouchEnd={(event) => {
        const start = touchStartRef.current;
        touchStartRef.current = null;
        if (start == null) return;
        const delta = (event.changedTouches[0]?.clientX ?? start) - start;
        if (Math.abs(delta) < 50) return;
        if (delta < 0) next();
        else prev();
      }}
    >
      <header className="flex shrink-0 items-center justify-between gap-3 px-5 py-4 sm:px-9">
        <div className="flex min-w-0 items-center gap-2 text-[11px] text-[#8a8475]">
          <Presentation className="h-4 w-4 shrink-0 text-[#b08244]" />
          <span className="font-medium text-ink">知识演示</span>
          <span className="truncate">· {unit.title}</span>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={() => setShowToc((value) => !value)}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[#d8d0c4] bg-white/70 px-3 text-[11px] font-medium text-[#5f5a4d] transition hover:border-[#b9ad9a]"
          >
            <List className="h-3.5 w-3.5" />
            目录
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="退出演示"
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-[#d8d0c4] bg-white/70 text-[#5f5a4d] transition hover:border-[#b9ad9a]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </header>

      <main className="relative min-h-0 flex-1 px-4 sm:px-9">
        <div className="mx-auto flex h-full max-w-5xl flex-col justify-center">
          <div
            key={index}
            className="deck-slide max-h-full overflow-y-auto py-4 pr-1 sm:py-8"
          >
            <SlideView slide={slide} />
          </div>
        </div>

        <button
          type="button"
          onClick={prev}
          disabled={index === 0}
          aria-label="上一页"
          className="absolute left-1 top-1/2 hidden h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full border border-[#d8d0c4] bg-white/80 text-[#6b6459] shadow-sm transition hover:bg-white disabled:opacity-30 sm:flex"
        >
          <ChevronLeft className="h-5 w-5" />
        </button>
        <button
          type="button"
          onClick={next}
          disabled={index === slides.length - 1}
          aria-label="下一页"
          className="absolute right-1 top-1/2 hidden h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full border border-[#d8d0c4] bg-white/80 text-[#6b6459] shadow-sm transition hover:bg-white disabled:opacity-30 sm:flex"
        >
          <ChevronRight className="h-5 w-5" />
        </button>
      </main>

      <footer className="shrink-0 px-5 pb-5 pt-2 sm:px-9">
        <div className="mx-auto max-w-5xl">
          <div className="h-1 overflow-hidden rounded-full bg-[#e2dacd]">
            <div
              className="h-full rounded-full bg-[#b08244] transition-all"
              style={{ width: `${progress}%` }}
            />
          </div>
          <div className="mt-3 flex items-center justify-between gap-3 text-[10px] text-[#8a8475]">
            <span className="truncate">{slide.title}</span>
            <div className="flex shrink-0 items-center gap-2">
              <button
                type="button"
                onClick={prev}
                disabled={index === 0}
                className="rounded-lg border border-[#d8d0c4] bg-white/70 px-2.5 py-1.5 text-[10px] disabled:opacity-30 sm:hidden"
              >
                上一页
              </button>
              <span className="tabular-nums">
                {index + 1} / {slides.length}
              </span>
              <button
                type="button"
                onClick={next}
                disabled={index === slides.length - 1}
                className="rounded-lg border border-[#d8d0c4] bg-white/70 px-2.5 py-1.5 text-[10px] disabled:opacity-30 sm:hidden"
              >
                下一页
              </button>
            </div>
          </div>
        </div>
      </footer>

      {showToc && (
        <div className="absolute inset-0 z-10 flex">
          <button
            type="button"
            aria-label="关闭目录"
            onClick={() => setShowToc(false)}
            className="absolute inset-0 cursor-default bg-black/25"
          />
          <aside className="relative z-10 flex h-full w-80 max-w-[85vw] flex-col border-r border-[#e2dacd] bg-[#fbf8f1] shadow-2xl">
            <div className="flex items-center justify-between border-b border-[#e2dacd] px-4 py-3">
              <span className="text-xs font-semibold">目录</span>
              <button
                type="button"
                onClick={() => setShowToc(false)}
                aria-label="关闭目录"
                className="text-[#8a8475]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="scrollbar-thin flex-1 overflow-y-auto px-2 py-2">
              {slides.map((item, position) => (
                <button
                  key={position}
                  type="button"
                  onClick={() => {
                    setIndex(position);
                    setShowToc(false);
                  }}
                  className={cn(
                    "block w-full rounded-lg px-3 py-2.5 text-left transition hover:bg-[#f1ece2]",
                    position === index && "bg-[#f1ece2]",
                  )}
                >
                  <div className="text-[10px] text-[#a59d90]">
                    {position + 1}. {item.eyebrow || "幻灯片"}
                  </div>
                  <div className="mt-0.5 line-clamp-2 text-xs font-medium text-ink">
                    {item.title || `第 ${position + 1} 页`}
                  </div>
                </button>
              ))}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}

function SlideView({ slide }: { slide: DeckSlide }) {
  const blocks = slide.blocks ?? [];
  if (slide.layout === "cover") {
    return (
      <div>
        <div className="text-[11px] font-medium uppercase tracking-[0.24em] text-[#b08244]">
          {slide.eyebrow || "知识单元"}
        </div>
        <h1 className="mt-4 font-serif text-4xl leading-tight text-ink sm:text-6xl">
          {slide.title}
        </h1>
        {slide.subtitle && (
          <p className="mt-6 max-w-3xl text-lg leading-9 text-[#5f5a4d] sm:mt-8 sm:text-2xl sm:leading-[1.65]">
            {slide.subtitle}
          </p>
        )}
        {blocks.length > 0 && (
          <div className="mt-8 space-y-4">
            {blocks.map((block, position) => (
              <BlockView key={position} block={block} />
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div>
      <div className="text-[11px] font-medium uppercase tracking-[0.24em] text-[#b08244]">
        {slide.eyebrow || "知识讲解"}
      </div>
      <h2 className="mt-3 font-serif text-3xl leading-tight text-ink sm:text-5xl">
        {slide.title}
      </h2>
      {slide.subtitle && (
        <p className="mt-4 max-w-3xl text-base leading-8 text-[#5f5a4d] sm:text-lg">
          {slide.subtitle}
        </p>
      )}
      {blocks.length > 0 && (
        <div className="mt-6 space-y-5 sm:mt-8 sm:space-y-6">
          {blocks.map((block, position) => (
            <BlockView key={position} block={block} />
          ))}
        </div>
      )}
    </div>
  );
}

function BlockView({ block }: { block: DeckBlock }) {
  switch (block.type) {
    case "text":
      return (
        <div className="text-base leading-8 text-[#4a463f] sm:text-xl sm:leading-9">
          <Markdown>{block.text}</Markdown>
        </div>
      );
    case "bullets":
      return <BulletsView items={block.items ?? []} />;
    case "steps":
      return <StepsView items={block.items ?? []} />;
    case "formula":
      return <FormulaView latex={block.latex} caption={block.caption} />;
    case "table":
      return (
        <TableView
          headers={block.headers ?? []}
          rows={block.rows ?? []}
          caption={block.caption}
        />
      );
    case "callout":
      return (
        <CalloutView
          tone={block.tone ?? "key"}
          title={block.title ?? ""}
          text={block.text}
        />
      );
    case "compare":
      return <CompareView left={block.left} right={block.right} />;
    case "example":
      return (
        <ExampleView question={block.question} solution={block.solution} />
      );
    case "flow":
      return (
        <FlowView
          nodes={block.nodes ?? []}
          direction={block.direction ?? "horizontal"}
          caption={block.caption}
        />
      );
    case "chart":
      return (
        <ChartView
          kind={block.kind ?? "bar"}
          labels={block.labels ?? []}
          series={block.series ?? []}
          caption={block.caption}
        />
      );
    case "svg":
      return <SvgView code={block.code} caption={block.caption} />;
    case "quote":
      return <QuoteView text={block.text} source={block.source} />;
    default:
      return null;
  }
}

function BulletsView({ items }: { items: string[] }) {
  if (items.length === 0) return null;
  return (
    <ul className="space-y-2.5 sm:space-y-3">
      {items.map((item, position) => (
        <li key={`${position}-${item}`} className="flex gap-3">
          <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[#b08244]" />
          <span className="text-base leading-7 text-[#3f3a32] sm:text-lg sm:leading-8">
            {item}
          </span>
        </li>
      ))}
    </ul>
  );
}

function StepsView({ items }: { items: string[] }) {
  if (items.length === 0) return null;
  return (
    <ol className="space-y-2.5 sm:space-y-3">
      {items.map((item, position) => (
        <li key={`${position}-${item}`} className="flex gap-3">
          <span className="mt-1 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[#efe4d3] text-[10px] font-semibold text-[#8a6a24] sm:mt-1.5 sm:h-7 sm:w-7 sm:text-xs">
            {position + 1}
          </span>
          <span className="text-base leading-7 text-[#3f3a32] sm:text-lg sm:leading-8">
            {item}
          </span>
        </li>
      ))}
    </ol>
  );
}

function FormulaView({ latex, caption }: { latex: string; caption?: string }) {
  return (
    <div className="rounded-2xl border border-[#e2dacd] bg-white/70 px-4 py-4 sm:px-6 sm:py-5">
      <div className="overflow-x-auto text-center text-lg sm:text-2xl">
        <Markdown>{`$$${latex}$$`}</Markdown>
      </div>
      {caption && (
        <div className="mt-2 text-center text-[11px] text-[#8a8475]">
          {caption}
        </div>
      )}
    </div>
  );
}

function TableView({
  headers,
  rows,
  caption,
}: {
  headers: string[];
  rows: string[][];
  caption?: string;
}) {
  if (headers.length === 0 || rows.length === 0) return null;
  return (
    <div>
      <div className="overflow-x-auto rounded-xl border border-[#e2dacd] bg-white/70">
        <table className="w-full border-collapse text-left text-xs sm:text-sm">
          <thead>
            <tr className="bg-[#f1ece2]">
              {headers.map((header, position) => (
                <th
                  key={`${position}-${header}`}
                  className="whitespace-nowrap border-b border-[#e2dacd] px-3 py-2 font-semibold text-[#5f5a4d] sm:px-4 sm:py-2.5"
                >
                  {header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, rowIndex) => (
              <tr
                key={rowIndex}
                className={rowIndex % 2 === 1 ? "bg-[#faf7f1]/60" : ""}
              >
                {row.map((cell, cellIndex) => (
                  <td
                    key={cellIndex}
                    className="border-t border-[#efe8dc] px-3 py-2 leading-6 text-[#3f3a32] sm:px-4 sm:py-2.5"
                  >
                    {cell}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {caption && (
        <div className="mt-1.5 text-[11px] text-[#8a8475]">{caption}</div>
      )}
    </div>
  );
}

const CALLOUT_TONES = {
  key: {
    box: "border-[#e6d3ae] bg-[#fdf6e5]",
    label: "text-[#8a6a24]",
  },
  tip: {
    box: "border-[#c8ded4] bg-[#eef7f2]",
    label: "text-[#2f5d50]",
  },
  warn: {
    box: "border-[#ecc9c2] bg-[#fbe9e7]",
    label: "text-[#a33a2a]",
  },
} as const;

function CalloutView({
  tone,
  title,
  text,
}: {
  tone: "key" | "tip" | "warn";
  title: string;
  text: string;
}) {
  const meta = CALLOUT_TONES[tone] ?? CALLOUT_TONES.key;
  return (
    <div className={cn("rounded-xl border px-4 py-3 sm:px-5 sm:py-4", meta.box)}>
      {title && (
        <div
          className={cn(
            "text-[11px] font-semibold uppercase tracking-[0.12em]",
            meta.label,
          )}
        >
          {title}
        </div>
      )}
      <div className="mt-1 text-sm leading-7 text-[#3f3a32] sm:text-base">
        <Markdown>{text}</Markdown>
      </div>
    </div>
  );
}

function CompareView({
  left,
  right,
}: {
  left: { title?: string; items: string[] };
  right: { title?: string; items: string[] };
}) {
  const sides = [
    { ...left, accent: "border-[#e6d3ae] bg-[#fdf6e5]", label: "text-[#8a6a24]" },
    { ...right, accent: "border-[#c9d9e8] bg-[#eef4fa]", label: "text-[#3f5f7a]" },
  ];
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {sides.map((side, position) => (
        <div
          key={position}
          className={cn("rounded-xl border px-4 py-3 sm:px-5 sm:py-4", side.accent)}
        >
          {side.title && (
            <div
              className={cn(
                "text-[11px] font-semibold uppercase tracking-[0.12em]",
                side.label,
              )}
            >
              {side.title}
            </div>
          )}
          <ul className="mt-2 space-y-1.5">
            {(side.items ?? []).map((item, itemIndex) => (
              <li
                key={`${itemIndex}-${item}`}
                className="flex gap-2 text-sm leading-6 text-[#3f3a32]"
              >
                <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-current opacity-50" />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

function ExampleView({
  question,
  solution,
}: {
  question: string;
  solution?: string;
}) {
  return (
    <div className="space-y-3">
      <div className="rounded-xl border border-[#e2dacd] bg-white/70 px-4 py-3 sm:px-5 sm:py-4">
        <div className="inline-flex rounded-md bg-[#f0ebe1] px-2 py-0.5 text-[10px] font-semibold text-[#6b6459]">
          题目
        </div>
        <div className="mt-2 text-sm leading-7 text-[#3f3a32] sm:text-base">
          <Markdown>{question}</Markdown>
        </div>
      </div>
      {solution && (
        <div className="rounded-xl border border-[#d6e4dc] bg-[#f2f8f4] px-4 py-3 sm:px-5 sm:py-4">
          <div className="inline-flex rounded-md bg-[#e1efe8] px-2 py-0.5 text-[10px] font-semibold text-[#2f5d50]">
            解析
          </div>
          <div className="mt-2 text-sm leading-7 text-[#3f3a32] sm:text-base">
            <Markdown>{solution}</Markdown>
          </div>
        </div>
      )}
    </div>
  );
}

function FlowView({
  nodes,
  direction,
  caption,
}: {
  nodes: string[];
  direction: "horizontal" | "vertical";
  caption?: string;
}) {
  if (nodes.length === 0) return null;
  const vertical = direction === "vertical";
  return (
    <div>
      <div
        className={cn(
          "flex gap-2",
          vertical
            ? "flex-col items-stretch"
            : "flex-row flex-wrap items-center",
        )}
      >
        {nodes.map((node, position) => (
          <Fragment key={`${position}-${node}`}>
            {position > 0 &&
              (vertical ? (
                <span className="flex justify-center text-[#b08244]">
                  ↓
                </span>
              ) : (
                <span className="text-[#b08244]">→</span>
              ))}
            <div
              className={cn(
                "rounded-xl border border-[#d8c39a] bg-white/80 px-3.5 py-2 text-center text-sm leading-6 text-[#3f3a32] sm:px-4 sm:py-2.5 sm:text-base",
                vertical ? "w-full" : "max-w-[220px]",
              )}
            >
              {node}
            </div>
          </Fragment>
        ))}
      </div>
      {caption && (
        <div className="mt-2 text-[11px] text-[#8a8475]">{caption}</div>
      )}
    </div>
  );
}

const CHART_COLORS = ["#b08244", "#2f5d50", "#3f5f7a"];

function ChartView({
  kind,
  labels,
  series,
  caption,
}: {
  kind: "bar" | "line";
  labels: string[];
  series: Array<{ name?: string; values: number[] }>;
  caption?: string;
}) {
  if (labels.length === 0 || series.length === 0) return null;
  const width = 640;
  const height = 320;
  const padLeft = 46;
  const padRight = 18;
  const padTop = 28;
  const padBottom = 52;
  const plotWidth = width - padLeft - padRight;
  const plotHeight = height - padTop - padBottom;
  const allValues = series.flatMap((item) =>
    item.values.map((value) => Number(value)).filter(Number.isFinite),
  );
  const maxValue = Math.max(1, ...allValues);
  const minValue = Math.min(0, ...allValues);
  const range = maxValue - minValue || 1;
  const stepX = plotWidth / Math.max(labels.length, 1);
  const yOf = (value: number) =>
    padTop + plotHeight - ((value - minValue) / range) * plotHeight;
  const gridLines = 4;

  return (
    <div>
      <div className="overflow-x-auto rounded-2xl border border-[#e2dacd] bg-white/70 p-3 sm:p-4">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="mx-auto h-auto max-h-[36vh] w-full min-w-[420px]"
          role="img"
          aria-label={caption || "数据图表"}
        >
          {Array.from({ length: gridLines + 1 }).map((_, position) => {
            const y = padTop + plotHeight - (position / gridLines) * plotHeight;
            const value = minValue + (range * position) / gridLines;
            return (
              <g key={position}>
                <line
                  x1={padLeft}
                  y1={y}
                  x2={width - padRight}
                  y2={y}
                  stroke="#e2dacd"
                  strokeWidth={1}
                  strokeDasharray={position === 0 ? undefined : "3 4"}
                />
                <text
                  x={padLeft - 8}
                  y={y + 4}
                  textAnchor="end"
                  fontSize={11}
                  fill="#8a8475"
                >
                  {Math.round(value)}
                </text>
              </g>
            );
          })}

          {kind === "bar"
            ? labels.map((label, labelIndex) => {
                const groupWidth = stepX * 0.62;
                const barWidth = groupWidth / series.length;
                return (
                  <g key={`${labelIndex}-${label}`}>
                    {series.map((item, seriesIndex) => {
                      const value = Number(item.values[labelIndex] ?? 0);
                      const x =
                        padLeft +
                        stepX * labelIndex +
                        stepX / 2 -
                        groupWidth / 2 +
                        seriesIndex * barWidth;
                      const y = yOf(value);
                      return (
                        <rect
                          key={seriesIndex}
                          x={x + 1}
                          y={y}
                          width={Math.max(2, barWidth - 3)}
                          height={Math.max(0, padTop + plotHeight - y)}
                          rx={3}
                          fill={CHART_COLORS[seriesIndex % CHART_COLORS.length]}
                          opacity={0.85}
                        />
                      );
                    })}
                  </g>
                );
              })
            : series.map((item, seriesIndex) => {
                const points = labels
                  .map((_, labelIndex) => {
                    const value = Number(item.values[labelIndex] ?? 0);
                    return `${padLeft + stepX * labelIndex + stepX / 2},${yOf(
                      value,
                    )}`;
                  })
                  .join(" ");
                return (
                  <g key={seriesIndex}>
                    <polyline
                      points={points}
                      fill="none"
                      stroke={CHART_COLORS[seriesIndex % CHART_COLORS.length]}
                      strokeWidth={2.5}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                    {labels.map((_, labelIndex) => {
                      const value = Number(item.values[labelIndex] ?? 0);
                      return (
                        <circle
                          key={labelIndex}
                          cx={padLeft + stepX * labelIndex + stepX / 2}
                          cy={yOf(value)}
                          r={3.5}
                          fill={CHART_COLORS[seriesIndex % CHART_COLORS.length]}
                        />
                      );
                    })}
                  </g>
                );
              })}

          {labels.map((label, labelIndex) => (
            <text
              key={`${labelIndex}-${label}`}
              x={padLeft + stepX * labelIndex + stepX / 2}
              y={height - padBottom + 20}
              textAnchor="middle"
              fontSize={11}
              fill="#6b6459"
            >
              {label.length > 6 ? `${label.slice(0, 6)}…` : label}
            </text>
          ))}

          {series.length > 1 &&
            series.map((item, seriesIndex) => (
              <g key={`legend-${seriesIndex}`}>
                <rect
                  x={padLeft + seriesIndex * 110}
                  y={8}
                  width={10}
                  height={10}
                  rx={2}
                  fill={CHART_COLORS[seriesIndex % CHART_COLORS.length]}
                />
                <text
                  x={padLeft + seriesIndex * 110 + 15}
                  y={17}
                  fontSize={11}
                  fill="#6b6459"
                >
                  {item.name || `系列 ${seriesIndex + 1}`}
                </text>
              </g>
            ))}
        </svg>
      </div>
      {caption && (
        <div className="mt-1.5 text-[11px] text-[#8a8475]">{caption}</div>
      )}
    </div>
  );
}

function SvgView({ code, caption }: { code: string; caption?: string }) {
  const svg = (code ?? "").trim();
  if (!/^<svg[\s>]/i.test(svg)) return null;
  const source = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  return (
    <div className="rounded-2xl border border-[#e2dacd] bg-white/70 p-3 sm:p-4">
      {/* SVG 走 img data URL，脚本和外部资源不会执行 */}
      <img
        src={source}
        alt={caption || "示意图"}
        className="mx-auto max-h-[50vh] w-auto max-w-full"
      />
      {caption && (
        <div className="mt-2 text-center text-[11px] text-[#8a8475]">
          {caption}
        </div>
      )}
    </div>
  );
}

function QuoteView({ text, source }: { text: string; source?: string }) {
  return (
    <blockquote className="rounded-xl border-l-4 border-[#b08244] bg-white/60 px-4 py-3">
      {source && (
        <div className="text-[10px] text-[#a59d90]">{source}</div>
      )}
      <p className="mt-1 font-serif text-sm leading-7 text-[#4a463f] sm:text-base">
        {text}
      </p>
    </blockquote>
  );
}
