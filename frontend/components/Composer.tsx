"use client";

import { ArrowUp, Loader2, Mic, Paperclip, Quote, Square, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { quoteAuthorName } from "@/lib/agents";
import { fetchMaterials, transcribeAudio } from "@/lib/api";
import type { ChatQuote, Material } from "@/lib/types";

type MentionMaterial = { id: string; title: string };

type ComposerProps = {
  value: string;
  onChange: (value: string) => void;
  onSend: (useHarness: boolean) => void;
  onStop: () => void;
  onFile: (file: File) => void;
  streaming: boolean;
  disabled?: boolean;
  compact?: boolean;
  mentions?: MentionMaterial[];
  onMentionsChange?: (next: MentionMaterial[]) => void;
  quote?: ChatQuote | null;
  onClearQuote?: () => void;
};

function statusText(status: string): string {
  if (status === "ready") return "已就绪";
  if (status === "failed") return "失败";
  if (status === "pending") return "等待中";
  if (status === "processing") return "处理中";
  return status;
}

export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  onFile,
  streaming,
  disabled = false,
  compact = false,
  mentions = [],
  onMentionsChange = () => {},
  quote = null,
  onClearQuote = () => {},
}: ComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const pickerRef = useRef<HTMLDivElement | null>(null);
  const mentionButtonRef = useRef<HTMLButtonElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const streamRef = useRef<MediaStream | null>(null);
  const valueRef = useRef(value);
  const triggerRef = useRef<{ start: number; end: number } | null>(null);
  const caretRef = useRef(0);
  const pendingCaretRef = useRef<number | null>(null);
  const dismissedAtRef = useRef<number | null>(null);
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const [useHarness, setUseHarness] = useState(false);
  const [materials, setMaterials] = useState<Material[]>([]);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerQuery, setPickerQuery] = useState("");
  const [pickerIndex, setPickerIndex] = useState(0);
  const [pickerLoading, setPickerLoading] = useState(false);
  const [pickerError, setPickerError] = useState<string | null>(null);
  const modelUnavailable = disabled && !useHarness;

  function sendDraft() {
    if (modelUnavailable || !value.trim() || streaming) return;
    onSend(useHarness);
    setUseHarness(false);
  }

  valueRef.current = value;

  useEffect(() => {
    const node = textareaRef.current;
    if (!node) return;
    node.style.height = "0px";
    node.style.height = `${Math.min(node.scrollHeight, 168)}px`;
  }, [value]);

  useEffect(() => {
    if (pendingCaretRef.current === null) return;
    const node = textareaRef.current;
    const pos = pendingCaretRef.current;
    pendingCaretRef.current = null;
    if (!node) return;
    node.focus();
    node.setSelectionRange(pos, pos);
    caretRef.current = pos;
  }, [value]);

  useEffect(() => {
    if (mentions.length === 0) return;
    const kept = mentions.filter((item) => value.includes(`@${item.title}`));
    if (kept.length !== mentions.length) onMentionsChange(kept);
  }, [mentions, onMentionsChange, value]);

  useEffect(() => {
    if (!pickerOpen) return;
    let active = true;
    setPickerLoading(true);
    setPickerError(null);
    fetchMaterials()
      .then((list) => {
        if (!active) return;
        setMaterials(list);
      })
      .catch((caught) => {
        if (!active) return;
        setPickerError(
          caught instanceof Error ? caught.message : "加载资料失败",
        );
      })
      .finally(() => {
        if (active) setPickerLoading(false);
      });
    return () => {
      active = false;
    };
  }, [pickerOpen]);

  useEffect(() => {
    if (!pickerOpen) return;
    const handlePointer = (event: MouseEvent) => {
      const target = event.target as Node;
      if (pickerRef.current?.contains(target)) return;
      if (textareaRef.current?.contains(target)) return;
      if (mentionButtonRef.current?.contains(target)) return;
      dismissedAtRef.current = triggerRef.current?.start ?? null;
      setPickerOpen(false);
      triggerRef.current = null;
      setPickerQuery("");
    };
    document.addEventListener("mousedown", handlePointer);
    return () => document.removeEventListener("mousedown", handlePointer);
  }, [pickerOpen]);

  useEffect(() => {
    return () => {
      recorderRef.current?.stop();
      streamRef.current?.getTracks().forEach((track) => track.stop());
    };
  }, []);

  const stopRecording = () => {
    recorderRef.current?.stop();
    setRecording(false);
  };

  const startRecording = async () => {
    setMicError(null);
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      setMicError("当前浏览器不支持录音，请用 Chrome / Safari 最新版。");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      const mimeType = MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : MediaRecorder.isTypeSupported("audio/mp4")
          ? "audio/mp4"
          : "";
      const recorder = new MediaRecorder(
        stream,
        mimeType ? { mimeType } : undefined,
      );
      chunksRef.current = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
        const blob = new Blob(chunksRef.current, {
          type: recorder.mimeType || "audio/webm",
        });
        chunksRef.current = [];
        if (blob.size === 0) return;
        const extension = (recorder.mimeType || "").includes("mp4")
          ? "m4a"
          : "webm";
        const file = new File([blob], `voice-${Date.now()}.${extension}`, {
          type: recorder.mimeType || "audio/webm",
        });
        setTranscribing(true);
        transcribeAudio(file)
          .then((result) => {
            const text = result.text.trim();
            if (!text) {
              setMicError("没有识别到语音内容，请再试一次。");
              return;
            }
            const current = valueRef.current;
            onChange(current ? `${current}${current.endsWith(" ") ? "" : " "}${text}` : text);
          })
          .catch((error) =>
            setMicError(
              error instanceof Error ? error.message : "语音转写失败",
            ),
          )
          .finally(() => setTranscribing(false));
      };
      recorder.start();
      recorderRef.current = recorder;
      setRecording(true);
    } catch (error) {
      setMicError(
        error instanceof Error
          ? `无法使用麦克风：${error.message}`
          : "无法使用麦克风",
      );
    }
  };

  const normalizedQuery = pickerQuery.trim().toLowerCase().replace(/\s+/g, "");
  const filteredMaterials = materials
    .filter(
      (item) =>
        !normalizedQuery ||
        item.title.toLowerCase().replace(/\s+/g, "").includes(normalizedQuery),
    )
    .slice(0, 30);

  function closePicker(dismissAt: number | null = null) {
    dismissedAtRef.current = dismissAt;
    setPickerOpen(false);
    triggerRef.current = null;
    setPickerQuery("");
  }

  function handleTextChange(nextValue: string, caret: number | null) {
    onChange(nextValue);
    const pos = caret ?? nextValue.length;
    caretRef.current = pos;
    const before = nextValue.slice(0, pos);
    const at = before.lastIndexOf("@");
    if (at >= 0 && !/\s/.test(before.slice(at + 1))) {
      if (dismissedAtRef.current === at) {
        triggerRef.current = { start: at, end: pos };
        if (pickerOpen) closePicker(at);
        return;
      }
      dismissedAtRef.current = null;
      triggerRef.current = { start: at, end: pos };
      setPickerQuery(before.slice(at + 1));
      setPickerOpen(true);
      setPickerIndex(0);
      return;
    }
    dismissedAtRef.current = null;
    if (pickerOpen) closePicker();
    else triggerRef.current = null;
  }

  function pickMaterial(material: { id: string; title: string }) {
    const token = `@${material.title} `;
    const trigger = triggerRef.current;
    let nextValue: string;
    let nextCaret: number;
    if (trigger) {
      const before = value.slice(0, trigger.start);
      const after = value.slice(trigger.end);
      const prefix = before && !/\s$/.test(before) ? " " : "";
      nextValue = `${before}${prefix}${token}${after}`;
      nextCaret = before.length + prefix.length + token.length;
    } else {
      const pos = Math.min(caretRef.current || value.length, value.length);
      const before = value.slice(0, pos);
      const after = value.slice(pos);
      const prefix = before && !/\s$/.test(before) ? " " : "";
      nextValue = `${before}${prefix}${token}${after}`;
      nextCaret = before.length + prefix.length + token.length;
    }
    onChange(nextValue);
    pendingCaretRef.current = nextCaret;
    if (!mentions.some((item) => item.id === material.id)) {
      onMentionsChange([...mentions, { id: material.id, title: material.title }]);
    }
    closePicker();
  }

  function removeMention(material: { id: string; title: string }) {
    onMentionsChange(mentions.filter((item) => item.id !== material.id));
    const token = `@${material.title}`;
    if (value.includes(token)) {
      onChange(
        value
          .replace(`${token} `, "")
          .replace(token, "")
          .replace(/[ \t]+\n/g, "\n"),
      );
    }
  }

  function openPickerFromButton() {
    if (pickerOpen) {
      closePicker(triggerRef.current?.start ?? null);
      return;
    }
    const pos = Math.min(
      caretRef.current || textareaRef.current?.selectionStart || value.length,
      value.length,
    );
    const before = value.slice(0, pos);
    const after = value.slice(pos);
    const prefix = before && !/\s$/.test(before) ? " " : "";
    onChange(`${before}${prefix}@${after}`);
    const start = before.length + prefix.length;
    triggerRef.current = { start, end: start + 1 };
    pendingCaretRef.current = start + 1;
    dismissedAtRef.current = null;
    setPickerQuery("");
    setPickerIndex(0);
    setPickerOpen(true);
    textareaRef.current?.focus();
  }

  return (
    <div className={`shrink-0 border-t border-line bg-[#f7f4ee]/90 px-3 pb-3 pt-3 backdrop-blur ${
      compact ? "" : "sm:px-6 sm:pb-5"
    }`}>
      <div className="relative mx-auto w-full max-w-3xl">
        {pickerOpen && (
          <div
            ref={pickerRef}
            role="listbox"
            aria-label="选择要引用的资料"
            className="absolute bottom-full left-0 right-0 z-30 mb-2 overflow-hidden rounded-2xl border border-line bg-paper shadow-xl"
          >
            <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2 text-[11px] text-muted">
              <span>选择资料，提问时按需检索相关内容</span>
              <span className="hidden shrink-0 sm:inline">↑↓ 选择 · Enter 确认 · Esc 关闭</span>
            </div>
            <div className="max-h-64 overflow-y-auto p-1.5">
              {pickerLoading && (
                <div className="flex items-center gap-2 px-2.5 py-3 text-xs text-muted">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  正在加载资料…
                </div>
              )}
              {!pickerLoading && pickerError && (
                <div className="px-2.5 py-3 text-xs text-red-700">{pickerError}</div>
              )}
              {!pickerLoading && !pickerError && filteredMaterials.length === 0 && (
                <div className="px-2.5 py-3 text-xs text-muted">
                  {materials.length ? "没有匹配的资料，换个关键词试试" : "资料库还是空的"}
                </div>
              )}
              {filteredMaterials.map((item, index) => (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={index === pickerIndex}
                  onMouseDown={(event) => event.preventDefault()}
                  onMouseEnter={() => setPickerIndex(index)}
                  onClick={() => pickMaterial(item)}
                  className={`flex w-full items-center gap-2 rounded-xl px-2.5 py-2 text-left text-sm transition ${
                    index === pickerIndex
                      ? "bg-[#f3efe7] text-ink"
                      : "text-ink hover:bg-[#f7f4ee]"
                  }`}
                >
                  <span className="min-w-0 flex-1 truncate">{item.title}</span>
                  <span className="shrink-0 text-[10px] text-muted">
                    {statusText(item.status)}
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}

        {quote && (
          <div className="mb-2 flex items-start gap-2 rounded-xl border border-[#e3d6c2] bg-[#fffaf0] px-3 py-2 text-[11px]">
            <Quote className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#b08244]" />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5 font-medium text-[#8a6a24]">
                引用 {quoteAuthorName(quote.author)}
                <span className="text-[10px] font-normal text-[#a59d90]">
                  · 针对这条内容追问
                </span>
              </div>
              <div className="mt-0.5 line-clamp-2 whitespace-pre-wrap text-[#6b6459]">
                {quote.excerpt}
              </div>
            </div>
            <button
              type="button"
              onClick={onClearQuote}
              aria-label="取消引用"
              title="取消引用"
              className="rounded-full p-0.5 text-muted transition hover:bg-[#f3efe7] hover:text-ink"
            >
              <X className="h-3 w-3" />
            </button>
          </div>
        )}

        {mentions.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-1.5 px-1">
            {mentions.map((item) => (
              <span
                key={item.id}
                className="inline-flex max-w-full items-center gap-1 rounded-full border border-[#d9cfbf] bg-white px-2.5 py-1 text-[11px] text-ink"
              >
                <span className="max-w-[16rem] truncate">@{item.title}</span>
                <button
                  type="button"
                  onClick={() => removeMention(item)}
                  aria-label={`移除 @${item.title}`}
                  className="rounded-full p-0.5 text-muted transition hover:bg-[#f3efe7] hover:text-ink"
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
        )}

        <div className="flex items-end gap-2 rounded-2xl border border-line bg-paper p-2 shadow-[0_2px_12px_rgba(31,35,40,0.04)] focus-within:border-[#cfc4b5]">
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            title="上传资料"
            className="mb-1 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-[#8a8475] transition hover:bg-[#f3efe7]"
          >
            <Paperclip className="h-4 w-4" />
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.docx,.txt,.md,.markdown,.png,.jpg,.jpeg,.webp,.mp3,.m4a,.wav,.aac,.flac,.ogg,.webm,.mp4"
            className="hidden"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) onFile(file);
              event.target.value = "";
            }}
          />

          <button
            type="button"
            onClick={() => {
              if (recording) stopRecording();
              else void startRecording();
            }}
            disabled={transcribing || disabled || streaming}
            title={recording ? "停止录音并转写" : "语音输入"}
            className={`mb-1 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl transition disabled:opacity-50 ${
              recording
                ? "bg-red-500 text-white"
                : "text-[#8a8475] hover:bg-[#f3efe7]"
            }`}
          >
            {transcribing ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Mic className="h-4 w-4" />
            )}
          </button>

          <textarea
            ref={textareaRef}
            rows={1}
            value={value}
            onChange={(event) =>
              handleTextChange(event.target.value, event.target.selectionStart)
            }
            onSelect={(event) => {
              caretRef.current = event.currentTarget.selectionStart;
            }}
            onKeyDown={(event) => {
              if (pickerOpen) {
                if (event.key === "ArrowDown") {
                  event.preventDefault();
                  setPickerIndex((index) =>
                    filteredMaterials.length
                      ? Math.min(index + 1, filteredMaterials.length - 1)
                      : 0,
                  );
                  return;
                }
                if (event.key === "ArrowUp") {
                  event.preventDefault();
                  setPickerIndex((index) => Math.max(index - 1, 0));
                  return;
                }
                if (event.key === "Escape") {
                  event.preventDefault();
                  event.stopPropagation();
                  closePicker(triggerRef.current?.start ?? null);
                  return;
                }
                if (
                  (event.key === "Enter" || event.key === "Tab") &&
                  !event.nativeEvent.isComposing
                ) {
                  event.preventDefault();
                  const item = filteredMaterials[pickerIndex];
                  if (item) pickMaterial(item);
                  else closePicker(triggerRef.current?.start ?? null);
                  return;
                }
              }
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                sendDraft();
              }
            }}
            placeholder={
              useHarness
                ? "交给 DeepSeek Harness 的问题…"
                : disabled
                  ? "请先在设置中配置 LLM 模型…"
                  : "问辅导员，或者说出你想做的事…（输入 @ 引用资料）"
            }
            className="max-h-[168px] min-h-[40px] min-w-0 flex-1 resize-none bg-transparent px-1 py-2 text-sm leading-6 text-ink outline-none placeholder:text-[#a59d90]"
          />

          {streaming ? (
            <button
              type="button"
              onClick={onStop}
              title="停止生成"
              className="mb-1 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-ink text-white transition hover:opacity-90"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
            </button>
          ) : (
            <button
              type="button"
              onClick={sendDraft}
              disabled={modelUnavailable || !value.trim()}
              title="发送"
              className="mb-1 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-accent text-white transition enabled:hover:opacity-90 disabled:cursor-not-allowed disabled:bg-[#d8d0c4] disabled:text-[#9f9688]"
            >
              <ArrowUp className="h-4 w-4" />
            </button>
          )}
        </div>

        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 px-1 text-[10px] text-muted">
          <span>
            {micError
              ? micError
              : transcribing
                ? "正在把语音转成文字…"
                : recording
                  ? "正在录音，再点一次麦克风结束"
                  : compact ? "Enter 发送 · 输入 @ 引用资料" : "上传 PDF / Word / Markdown / 图片 / 音频 · 输入 @ 引用资料 · Enter 发送"}
          </span>
          <div className="flex items-center gap-1.5">
            <button
              ref={mentionButtonRef}
              type="button"
              aria-pressed={pickerOpen}
              onClick={openPickerFromButton}
              title="引用资料作为上下文：选择后可在提问时按需检索资料内容"
              className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                pickerOpen || mentions.length > 0
                  ? "border-accent bg-[#f7efe6] text-accent"
                  : "border-line text-muted hover:text-ink"
              }`}
            >
              @资料
            </button>
            <button
              type="button"
              aria-pressed={useHarness}
              disabled={streaming}
              onClick={() => {
                setUseHarness(!useHarness);
                textareaRef.current?.focus();
              }}
              title="将下一条消息和相关业务数据交给 DeepSeek Harness"
              className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition disabled:opacity-50 ${
                useHarness
                  ? "border-accent bg-accent text-white"
                  : "border-line text-muted hover:text-ink"
              }`}
            >
              {useHarness ? "已选 @DeepSeek Harness" : "@DeepSeek Harness"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
