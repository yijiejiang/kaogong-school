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
import { useState } from "react";

import { agentMeta } from "@/lib/agents";
import type { ChatMessage } from "@/lib/types";

import { ExamCard } from "./ExamCard";
import { AgentTrace } from "./AgentTrace";
import { Markdown } from "./Markdown";
import { MaterialCard } from "./MaterialCard";

export function MessageBubble({
  message,
  onQuote,
  onFavorite,
}: {
  message: ChatMessage;
  onQuote?: (text: string) => void;
  onFavorite?: (message: ChatMessage) => Promise<void>;
}) {
  const [speaking, setSpeaking] = useState(false);
  const [copied, setCopied] = useState(false);
  const [favoriteState, setFavoriteState] = useState<
    "idle" | "saving" | "done" | "error"
  >("idle");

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
      <div className="pl-11">
        <AgentTrace
          steps={message.trace ?? []}
          running={Boolean(message.streaming)}
        />
      </div>
    );
  }

  if (message.role === "system") {
    return (
      <div className="flex justify-center">
        <span className="rounded-full border border-line bg-[#f1ece2] px-3 py-1 text-[11px] text-muted">
          {message.content}
        </span>
      </div>
    );
  }

  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[88%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-ink px-4 py-3 text-sm leading-6 text-white shadow-[0_1px_0_rgba(31,35,40,0.04)] [overflow-wrap:anywhere]">
          {message.content}
        </div>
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
    <div className="flex gap-3">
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
              {onQuote && (
                <button
                  type="button"
                  onClick={() => onQuote(message.content)}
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
            <div className="rounded-2xl rounded-tl-md border border-line bg-paper px-4 py-3 shadow-[0_1px_0_rgba(31,35,40,0.03)]">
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
