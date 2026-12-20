"use client";

import {
  Bookmark,
  Check,
  Copy,
  Loader2,
  Quote,
  Volume2,
  VolumeX,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { agentMeta, quoteAuthorName } from "@/lib/agents";
import type { ChatMessage, ChatQuote } from "@/lib/types";

import { ExamCard } from "./ExamCard";
import { AgentTrace } from "./AgentTrace";
import { Markdown } from "./Markdown";
import { MaterialCard } from "./MaterialCard";

const WHOLE_QUOTE_LIMIT = 1000;
const SELECTED_QUOTE_LIMIT = 1200;

function excerptOf(text: string, limit: number): string {
  const trimmed = text.trim();
  if (trimmed.length <= limit) return trimmed;
  return `${trimmed.slice(0, limit).trimEnd()}…`;
}

function QuoteCard({
  quote,
  onJump,
}: {
  quote: ChatQuote;
  onJump?: (quote: ChatQuote) => void;
}) {
  return (
    <button
      type="button"
      onClick={() => onJump?.(quote)}
      title="点击定位到原消息"
      className="mb-1.5 flex w-full max-w-full items-start gap-1.5 rounded-xl border border-[#e3d6c2] bg-[#fffaf0] px-2.5 py-1.5 text-left text-[11px] transition hover:border-[#d3bea0] hover:bg-[#fff6e4]"
    >
      <Quote className="mt-0.5 h-3 w-3 shrink-0 text-[#b08244]" />
      <span className="min-w-0 flex-1">
        <span className="block font-medium text-[#8a6a24]">
          引用 {quoteAuthorName(quote.author)}
        </span>
        <span className="mt-0.5 line-clamp-2 whitespace-pre-wrap text-[#6b6459]">
          {quote.excerpt}
        </span>
      </span>
    </button>
  );
}

export function MessageBubble({
  message,
  onQuote,
  onJumpToQuote,
  onFavorite,
}: {
  message: ChatMessage;
  onQuote?: (quote: ChatQuote) => void;
  onJumpToQuote?: (quote: ChatQuote) => void;
  onFavorite?: (message: ChatMessage) => Promise<void>;
}) {
  const [speaking, setSpeaking] = useState(false);
  const [copied, setCopied] = useState(false);
  const [selectedText, setSelectedText] = useState("");
  const [favoriteState, setFavoriteState] = useState<
    "idle" | "saving" | "done" | "error"
  >("idle");
  const contentRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const handleSelectionChange = () => {
      const selection = window.getSelection();
      const node = contentRef.current;
      if (
        !selection ||
        selection.isCollapsed ||
        selection.rangeCount === 0 ||
        !node
      ) {
        setSelectedText((prev) => (prev ? "" : prev));
        return;
      }
      const range = selection.getRangeAt(0);
      if (!node.contains(range.commonAncestorContainer)) {
        setSelectedText((prev) => (prev ? "" : prev));
        return;
      }
      const text = selection.toString().trim();
      setSelectedText(text ? text.slice(0, SELECTED_QUOTE_LIMIT) : "");
    };
    document.addEventListener("selectionchange", handleSelectionChange);
    return () =>
      document.removeEventListener("selectionchange", handleSelectionChange);
  }, []);

  const clearSelection = () => {
    window.getSelection()?.removeAllRanges();
    setSelectedText("");
  };

  const buildQuote = (text: string, limit: number): ChatQuote => ({
    message_id: message.id,
    author: message.author,
    excerpt: excerptOf(text, limit),
  });

  const quoteWhole = () => {
    if (!onQuote || !message.content.trim()) return;
    onQuote(buildQuote(message.content, WHOLE_QUOTE_LIMIT));
    clearSelection();
  };

  const quoteSelection = () => {
    if (!onQuote || !selectedText) return;
    onQuote(buildQuote(selectedText, SELECTED_QUOTE_LIMIT));
    clearSelection();
  };

  const copyText = async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // 非安全上下文（http）下 clipboard 不可用，退回到选中复制
      setCopied(false);
    }
  };

  if (message.role === "trace") {
    return (
      <div id={`chat-message-${message.id}`} className="pl-11">
        <AgentTrace
          steps={message.trace ?? []}
          running={Boolean(message.streaming)}
        />
      </div>
    );
  }

  if (message.role === "system") {
    return (
      <div id={`chat-message-${message.id}`} className="flex justify-center">
        <span className="rounded-full border border-line bg-[#f1ece2] px-3 py-1 text-[11px] text-muted">
          {message.content}
        </span>
      </div>
    );
  }

  if (message.role === "user") {
    return (
      <div
        id={`chat-message-${message.id}`}
        className="flex flex-col items-end"
      >
        {message.quote && (
          <div className="max-w-[88%]">
            <QuoteCard quote={message.quote} onJump={onJumpToQuote} />
          </div>
        )}
        <div
          ref={contentRef}
          className="max-w-[88%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-ink px-4 py-3 text-sm leading-6 text-white shadow-[0_1px_0_rgba(31,35,40,0.04)] [overflow-wrap:anywhere]"
        >
          {message.content}
        </div>
        {(onQuote || selectedText) && (
          <div className="mt-1 flex flex-wrap items-center justify-end gap-1 text-[10px] text-muted">
            {onQuote && selectedText && (
              <button
                type="button"
                onMouseDown={(event) => event.preventDefault()}
                onClick={quoteSelection}
                title="引用刚才选中的内容"
                className="inline-flex items-center gap-1 rounded-full border border-[#e3d6c2] bg-[#fffaf0] px-1.5 py-0.5 text-[10px] text-[#8a6a24] transition hover:bg-[#fff3de]"
              >
                <Quote className="h-3 w-3" />
                引用选中
              </button>
            )}
            {onQuote && !message.streaming && message.content && (
              <button
                type="button"
                onClick={quoteWhole}
                title="引用这条消息，在后面接着问"
                className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] text-muted transition hover:bg-[#f1ece2] hover:text-ink"
              >
                <Quote className="h-3 w-3" />
                引用
              </button>
            )}
          </div>
        )}
      </div>
    );
  }

  const meta = agentMeta(message.author);
  const showTyping = message.streaming && !message.content;

  const toggleSpeak = () => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      return;
    }
    if (speaking) {
      window.speechSynthesis.cancel();
      setSpeaking(false);
      return;
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(message.content);
    utterance.lang = "zh-CN";
    utterance.rate = 1.02;
    utterance.onend = () => setSpeaking(false);
    utterance.onerror = () => setSpeaking(false);
    setSpeaking(true);
    window.speechSynthesis.speak(utterance);
  };

  return (
    <div id={`chat-message-${message.id}`} className="flex gap-3">
      <div
        className={`mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${meta.avatarClass}`}
      >
        {meta.short}
      </div>
      <div className="min-w-0 flex-1">
        <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted">
          <span className="font-medium text-ink">{meta.name}</span>
          {message.streaming && (
            <span className="text-accent">正在输入…</span>
          )}
          {!message.streaming && message.content && (
            <>
              <button
                type="button"
                onClick={toggleSpeak}
                title={speaking ? "停止朗读" : "朗读这条回答"}
                className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] text-muted transition hover:bg-[#f1ece2] hover:text-ink"
              >
                {speaking ? (
                  <VolumeX className="h-3 w-3" />
                ) : (
                  <Volume2 className="h-3 w-3" />
                )}
                朗读
              </button>
              <button
                type="button"
                onClick={() => void copyText()}
                title="复制整条回答"
                className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] text-muted transition hover:bg-[#f1ece2] hover:text-ink"
              >
                {copied ? (
                  <Check className="h-3 w-3 text-[#2f5d50]" />
                ) : (
                  <Copy className="h-3 w-3" />
                )}
                {copied ? "已复制" : "复制"}
              </button>
              {onQuote && selectedText && (
                <button
                  type="button"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={quoteSelection}
                  title="引用刚才选中的内容"
                  className="inline-flex items-center gap-1 rounded-full border border-[#e3d6c2] bg-[#fffaf0] px-1.5 py-0.5 text-[10px] text-[#8a6a24] transition hover:bg-[#fff3de]"
                >
                  <Quote className="h-3 w-3" />
                  引用选中
                </button>
              )}
              {onQuote && (
                <button
                  type="button"
                  onClick={quoteWhole}
                  title="引用这条回答，在后面接着问"
                  className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] text-muted transition hover:bg-[#f1ece2] hover:text-ink"
                >
                  <Quote className="h-3 w-3" />
                  引用
                </button>
              )}
              {onFavorite && favoriteState !== "error" && (
                <button
                  type="button"
                  disabled={favoriteState === "saving" || favoriteState === "done"}
                  onClick={async () => {
                    setFavoriteState("saving");
                    try {
                      await onFavorite(message);
                      setFavoriteState("done");
                    } catch {
                      setFavoriteState("error");
                    }
                  }}
                  title="把这条知识结果收藏到「知识挖掘 → 收藏知识」"
                  className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] text-muted transition hover:bg-[#f1ece2] hover:text-ink disabled:cursor-default"
                >
                  {favoriteState === "saving" ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : favoriteState === "done" ? (
                    <Check className="h-3 w-3 text-[#2f5d50]" />
                  ) : (
                    <Bookmark className="h-3 w-3" />
                  )}
                  {favoriteState === "saving"
                    ? "收藏中"
                    : favoriteState === "done"
                      ? "已收藏"
                      : "收藏知识"}
                </button>
              )}
              {onFavorite && favoriteState === "error" && (
                <button
                  type="button"
                  onClick={() => setFavoriteState("idle")}
                  title="点击重新收藏"
                  className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] text-[#a33a2a] transition hover:bg-[#fbe9e7]"
                >
                  <Bookmark className="h-3 w-3" />
                  收藏失败，重试
                </button>
              )}
            </>
          )}
        </div>

        {showTyping ? (
          <div className="flex items-center gap-1 rounded-2xl rounded-tl-md border border-line bg-paper px-4 py-3">
            <span className="h-1.5 w-1.5 rounded-full bg-accent typing-dot" />
            <span
              className="h-1.5 w-1.5 rounded-full bg-accent typing-dot"
              style={{ animationDelay: "0.15s" }}
            />
            <span
              className="h-1.5 w-1.5 rounded-full bg-accent typing-dot"
              style={{ animationDelay: "0.3s" }}
            />
          </div>
        ) : (
          message.content && (
            <div
              ref={contentRef}
              className="rounded-2xl rounded-tl-md border border-line bg-paper px-4 py-3 shadow-[0_1px_0_rgba(31,35,40,0.03)]"
            >
              <Markdown>{message.content}</Markdown>
            </div>
          )
        )}

        {message.ui?.type === "exam_card" ? (
          <ExamCard payload={message.ui} />
        ) : message.ui?.type === "material_card" ? (
          <MaterialCard payload={message.ui} />
        ) : null}
      </div>
    </div>
  );
}
