"use client";

import {
  AlertTriangle,
  ArrowRight,
  Loader2,
  Menu,
  MessageCircle,
  Sparkles,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { createContext, Suspense, useCallback, useContext, useEffect, useRef, useState } from "react";

import { ChatHeader } from "@/components/ChatHeader";
import { Composer } from "@/components/Composer";
import { MessageBubble } from "@/components/MessageBubble";
import { Sidebar } from "@/components/Sidebar";
import { StatusPanel } from "@/components/StatusPanel";
import { agentMeta, AGENT_ROLE_OPTIONS } from "@/lib/agents";
import {
  createFavoriteKnowledge,
  fetchMessages,
  fetchSessions,
  fetchSettings,
  streamChat,
  updateSessionFlags,
  uploadMaterial,
  type StreamEvent,
} from "@/lib/api";
import type {
  ChatMessage,
  ChatQuote,
  SessionSummary,
  SettingsBundle,
  TraceStep,
} from "@/lib/types";
import { cn } from "@/lib/utils";
import { useUserId } from "@/lib/user";

const QUICK_PROMPTS = [
  {
    title: "看看我的学情",
    detail: "让督导老师根据当前记录给判断",
    prompt: "我最近学得怎么样？帮我看看学情。",
  },
  {
    title: "出一套小卷",
    detail: "30 题资料分析，35 分钟",
    prompt: "帮我出一套资料分析小卷。",
  },
  {
    title: "排本周计划",
    detail: "结合目标考试和每日时间",
    prompt: "根据我目前的情况，帮我安排本周的学习计划。",
  },
  {
    title: "问资料库",
    detail: "查资料分析速算技巧与来源",
    prompt: "资料分析速算技巧有哪些？",
  },
];

type ChatRecord = { kind: "material" | "attempt"; id: string };
type MentionMaterial = { id: string; title: string };
const EMPTY_MESSAGES: ChatMessage[] = [];
const ChatRecordContext = createContext<(record: ChatRecord | null) => void>(() => {});

export function useChatRecord(kind: ChatRecord["kind"], id: string | null) {
  const setRecord = useContext(ChatRecordContext);
  useEffect(() => {
    setRecord(id ? { kind, id } : null);
    return () => setRecord(null);
  }, [id, kind, setRecord]);
}

export default function ChatWorkspace({ children }: { children: React.ReactNode }) {
  const userId = useUserId();
  const pathname = usePathname();
  const [record, setRecord] = useState<ChatRecord | null>(null);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const isHome = pathname === "/";

  useEffect(() => {
    try {
      setSidebarCollapsed(
        window.localStorage.getItem("kaogong.sidebar.collapsed") === "1",
      );
    } catch {
      // Ignore storage failures; the sidebar stays expanded.
    }
  }, []);

  const toggleSidebarCollapsed = useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(
          "kaogong.sidebar.collapsed",
          next ? "1" : "0",
        );
      } catch {
        // Ignore storage failures; the toggle still works for this session.
      }
      return next;
    });
  }, []);

  return (
    <ChatRecordContext.Provider value={setRecord}>
      {isHome ? (
        children
      ) : (
        <div
          className={cn(
            "min-h-dvh transition-[padding] duration-200",
            sidebarCollapsed ? "lg:pl-16" : "lg:pl-72",
          )}
        >
          {children}
        </div>
      )}
      <Suspense fallback={null}>
        <Chat
          userId={userId}
          key={userId}
          record={record}
          collapsed={sidebarCollapsed}
          onToggleCollapsed={toggleSidebarCollapsed}
        />
      </Suspense>
    </ChatRecordContext.Provider>
  );
}

function Chat({
  userId,
  record,
  collapsed,
  onToggleCollapsed,
}: {
  userId: string;
  record: ChatRecord | null;
  collapsed: boolean;
  onToggleCollapsed: () => void;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const compact = pathname !== "/";
  const searchParams = useSearchParams();
  const attemptId = (!compact && searchParams.get("attempt")) || "";
  const examRoute = pathname.match(/^\/exams\/([\w-]+)(?:\/report\/([\w-]+))?$/);
  const examId = examRoute?.[1];
  const pageAttempt = examRoute?.[2] || (examId && record?.kind === "attempt" ? record.id : undefined);
  const section = pathname.split("/")[1];
  const page = section === "library" || section === "exams" ||
    section === "dashboard" || section === "settings" ? section : undefined;
  const materialId = page === "library" && record?.kind === "material" ? record.id : undefined;
  const [open, setOpen] = useState(false);
  const visible = !compact || open;
  const onSettingsPage = pathname === "/settings";
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [quote, setQuote] = useState<ChatQuote | null>(null);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [threads, setThreads] = useState<Record<string, ChatMessage[]>>({});
  const [busySessions, setBusySessions] = useState<Record<string, boolean>>({});
  const activeSessionIdRef = useRef<string | null>(null);
  const threadsRef = useRef<Record<string, ChatMessage[]>>({});
  const busyRef = useRef<Record<string, boolean>>({});
  const controllersRef = useRef<Map<string, AbortController>>(new Map());
  const messages = (activeSessionId && threads[activeSessionId]) || EMPTY_MESSAGES;
  const streaming = Boolean(activeSessionId && busySessions[activeSessionId]);
  const [input, setInput] = useState("");
  const [mentions, setMentions] = useState<MentionMaterial[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [settings, setSettings] = useState<SettingsBundle | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [navOpen, setNavOpen] = useState(false);
  const [headerAuthor, setHeaderAuthor] = useState("counselor");
  // 点了「继续问这位老师」但还没发出去时，记住下一条消息要绕过辅导员
  const [continueWith, setContinueWith] = useState<string | null>(null);

  const launcherRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const restoreFocusRef = useRef(false);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const setViewedSession = useCallback((id: string | null) => {
    activeSessionIdRef.current = id;
    setActiveSessionId(id);
  }, []);

  const setThread = useCallback(
    (key: string, updater: (prev: ChatMessage[]) => ChatMessage[]) => {
      const previous = threadsRef.current[key] ?? EMPTY_MESSAGES;
      const next = updater(previous);
      if (next === previous) return;
      threadsRef.current = { ...threadsRef.current, [key]: next };
      setThreads(threadsRef.current);
    },
    [],
  );

  const markBusy = useCallback((key: string, busy: boolean) => {
    const next = { ...busyRef.current };
    if (busy) next[key] = true;
    else delete next[key];
    busyRef.current = next;
    setBusySessions(next);
  }, []);

  const moveThread = useCallback((oldKey: string, newKey: string) => {
    if (oldKey === newKey) return;
    if (oldKey in threadsRef.current) {
      const nextThreads = { ...threadsRef.current };
      nextThreads[newKey] = nextThreads[oldKey];
      delete nextThreads[oldKey];
      threadsRef.current = nextThreads;
      setThreads(nextThreads);
    }
    if (oldKey in busyRef.current) {
      const nextBusy = { ...busyRef.current };
      nextBusy[newKey] = nextBusy[oldKey];
      delete nextBusy[oldKey];
      busyRef.current = nextBusy;
      setBusySessions(nextBusy);
    }
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      setSessions(await fetchSessions(userId));
    } catch {
      // The session list is useful but not required to keep chatting.
    }
  }, [userId]);

  const toggleSessionFlag = useCallback(
    async (
      id: string,
      flags: { pinned?: boolean; archived?: boolean; title?: string },
    ) => {
      try {
        await updateSessionFlags(id, flags, userId);
        await refreshSessions();
      } catch (caught) {
        setError(
          caught instanceof Error ? caught.message : "更新会话失败",
        );
      }
    },
    [refreshSessions, userId],
  );

  useEffect(() => {
    if (visible) void refreshSessions();
  }, [refreshSessions, visible]);

  useEffect(() => {
    if (!visible) return;
    let active = true;
    fetchSettings(userId)
      .then((next) => {
        if (active) setSettings(next);
      })
      .catch(() => {
        // The Settings page will surface the details.
      });
    return () => { active = false; };
  }, [userId, visible, onSettingsPage]);

  useEffect(
    () => () => {
      controllersRef.current.forEach((controller) => controller.abort());
      controllersRef.current.clear();
    },
    [],
  );

  useEffect(() => {
    setSidebarOpen(false);
    setNavOpen(false);
  }, [compact, pathname]);

  function minimize() {
    restoreFocusRef.current = true;
    setOpen(false);
    setSidebarOpen(false);
  }

  useEffect(() => {
    if (compact && open) panelRef.current?.focus();
    if (compact && !open && restoreFocusRef.current) {
      restoreFocusRef.current = false;
      launcherRef.current?.focus();
    }
  }, [compact, open]);

  // 流式回答时每来一段内容 messages 都会变，若无条件滚到底，
  // 用户往上翻历史会被一直拽回去，看不到上面的内容。
  // 只在用户本来就贴着底部时才自动跟随。
  const stickToBottomRef = useRef(true);

  useEffect(() => {
    const scroller = scrollRef.current;
    if (!visible || !scroller) return;
    if (messages.length === 0) {
      scroller.scrollTop = 0;
    } else if (stickToBottomRef.current) {
      scroller.scrollTop = scroller.scrollHeight;
    }
  }, [messages, streaming, visible, compact]);

  const send = useCallback(
    async (raw?: string, explicitTarget?: string, useHarness = false) => {
      const text = (raw ?? input).trim();
      const currentKey = activeSessionIdRef.current;
      if (!text || (currentKey ? busyRef.current[currentKey] : false)) return;
      const activeMentions = mentions.filter((item) =>
        text.includes(`@${item.title}`),
      );
      // 显式传入的优先；否则用「点了续问按钮」记下的意图
      const target = useHarness ? undefined : (explicitTarget ?? continueWith ?? undefined);
      const targetAttempt = (useHarness && pageAttempt) || attemptId;
      const requestId = Array.from(
        crypto.getRandomValues(new Uint8Array(16)),
        (byte) => byte.toString(16).padStart(2, "0"),
      ).join("");

      const existingSessionId = currentKey;
      let sessionKey = existingSessionId ?? `draft-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      if (!existingSessionId) setViewedSession(sessionKey);

      const update = (updater: (prev: ChatMessage[]) => ChatMessage[]) => {
        setThread(sessionKey, updater);
      };
      const viewing = () => activeSessionIdRef.current === sessionKey;
      const reportError = (message: string) => {
        if (viewing()) {
          setError(message);
        } else {
          update((prev) => [
            ...prev,
            {
              id: `err_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
              role: "system",
              author: "system",
              content: message,
            },
          ]);
        }
      };

      let assistantId: string | null = null;
      let assistantAuthor: string | null = null;
      let traceId: string | null = null;
      let pendingUi: Record<string, NonNullable<ChatMessage["ui"]>> = {};

      const ensureAssistant = (author: string) => {
        if (assistantId && assistantAuthor === author) return assistantId;
        const id = `a_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        assistantId = id;
        assistantAuthor = author;
        const ui = pendingUi[author] ?? null;
        if (ui) delete pendingUi[author];
        update((prev) => [
          ...prev,
          {
            id,
            role: "assistant",
            author,
            content: "",
            streaming: true,
            ui,
          },
        ]);
        return id;
      };

      const flushPendingUi = () => {
        const entries = Object.entries(pendingUi);
        pendingUi = {};
        if (entries.length === 0) return;
        update((prev) => [
          ...prev,
          ...entries.map(([author, ui]) => ({
            id: `ui_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
            role: "assistant" as const,
            author,
            content: "",
            ui,
          })),
        ]);
      };

      const resetActiveAssistant = () => {
        assistantId = null;
        assistantAuthor = null;
      };

      const ensureTrace = () => {
        if (traceId) return traceId;
        const id = `t_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        traceId = id;
        update((prev) => [
          ...prev,
          {
            id,
            role: "trace",
            author: "system",
            content: "",
            streaming: true,
            trace: [],
          },
        ]);
        return id;
      };

      const pushTrace = (step: TraceStep) => {
        const id = ensureTrace();
        update((prev) =>
          prev.map((message) =>
            message.id === id
              ? { ...message, trace: [...(message.trace ?? []), step] }
              : message,
          ),
        );
      };

      const finishTrace = (
        callId: string,
        name: string,
        status: "done" | "error",
        summary: string,
      ) => {
        const id = ensureTrace();
        update((prev) =>
          prev.map((message) => {
            if (message.id !== id) return message;
            const steps = message.trace ?? [];
            const index = steps.findIndex(
              (step) =>
                step.kind === "tool" &&
                step.status === "running" &&
                (callId ? step.id === callId : step.name === name),
            );
            if (index >= 0) {
              const next = [...steps];
              next[index] = { ...next[index], status, summary };
              return { ...message, trace: next };
            }
            return {
              ...message,
              trace: [
                ...steps,
                {
                  id:
                    callId ||
                    `tool_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
                  kind: "tool",
                  name,
                  status,
                  summary,
                },
              ],
            };
          }),
        );
      };

      const pushReasoning = (reasoningText: string) => {
        const content = reasoningText.trim();
        if (!content) return;
        const id = ensureTrace();
        update((prev) =>
          prev.map((message) => {
            if (message.id !== id) return message;
            const steps = message.trace ?? [];
            const last = steps[steps.length - 1];
            if (last && last.kind === "thinking") {
              const next = [...steps];
              next[next.length - 1] = {
                ...last,
                detail: last.detail ? `${last.detail}\n\n${content}` : content,
              };
              return { ...message, trace: next };
            }
            return {
              ...message,
              trace: [
                ...steps,
                {
                  id: `think_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
                  kind: "thinking",
                  name: "thinking",
                  detail: content,
                  status: "done",
                },
              ],
            };
          }),
        );
      };

      const finalizeMessages = () => {
        update((prev) =>
          prev.map((message) => {
            if (!message.streaming) return message;
            if (message.role === "trace") {
              return {
                ...message,
                streaming: false,
                trace: (message.trace ?? []).map((step) =>
                  step.status === "running"
                    ? { ...step, status: "done" as const }
                    : step,
                ),
              };
            }
            return { ...message, streaming: false };
          }),
        );
      };

      const activeQuote = quote;
      setInput("");
      setMentions([]);
      setQuote(null);
      setError(null);
      markBusy(sessionKey, true);
      setHeaderAuthor(useHarness ? "deepseek_harness" : (target ?? "counselor"));
      // 自己发消息时总要看得到，哪怕之前翻到了上面
      stickToBottomRef.current = true;
      update((prev) => [
        ...prev,
        {
          id: `u_${Date.now()}`,
          role: "user",
          author: "user",
          content: text,
          ...(activeQuote ? { quote: activeQuote } : {}),
        },
      ]);
      setContinueWith(null);

      const controller = new AbortController();
      controllersRef.current.set(sessionKey, controller);

      try {
        await streamChat(
          {
            message: text,
            request_id: requestId,
            session_id: existingSessionId,
            user_id: userId,
            ...(targetAttempt ? { attempt_id: targetAttempt } : {}),
            ...(target ? { continue_with: target } : {}),
            page: page ?? "",
            material_id: materialId ?? "",
            ...(activeMentions.length
              ? { material_ids: activeMentions.map((item) => item.id) }
              : {}),
            ...(activeQuote ? { quote: activeQuote } : {}),
            exam_id: examId ?? "",
            ...(useHarness ? { assistant_mode: "dsh" } : {}),
          },
          (event: StreamEvent) => {
            switch (event.type) {
              case "session": {
                if (typeof event.session_id === "string" && event.session_id !== sessionKey) {
                  const oldKey = sessionKey;
                  const nextKey = event.session_id;
                  sessionKey = nextKey;
                  moveThread(oldKey, nextKey);
                  controllersRef.current.delete(oldKey);
                  controllersRef.current.set(nextKey, controller);
                  if (activeSessionIdRef.current === oldKey) setViewedSession(nextKey);
                }
                break;
              }
              case "delta": {
                const author = String(event.author ?? "counselor");
                const chunk = String(event.text ?? "");
                if (!chunk) break;
                if (viewing()) setHeaderAuthor(author);
                const id = ensureAssistant(author);
                update((prev) =>
                  prev.map((message) =>
                    message.id === id
                      ? { ...message, content: message.content + chunk }
                      : message,
                  ),
                );
                break;
              }
              case "message": {
                const author = String(event.author ?? "counselor");
                const content = String(event.text ?? "");
                if (viewing()) setHeaderAuthor(author);
                const id = ensureAssistant(author);
                update((prev) =>
                  prev.map((message) =>
                    message.id === id
                      ? { ...message, content, streaming: false }
                      : message,
                  ),
                );
                resetActiveAssistant();
                break;
              }
              case "reasoning": {
                pushReasoning(String(event.text ?? ""));
                break;
              }
              case "transfer": {
                const to = String(event.to ?? "specialist");
                const from = String(event.from ?? "counselor");
                resetActiveAssistant();
                if (viewing()) setHeaderAuthor(to);
                pushTrace({
                  id: `transfer_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
                  kind: "transfer",
                  from,
                  to,
                  status: "done",
                });
                break;
              }
              case "tool_call": {
                const name = String(event.name ?? "");
                if (!name) break;
                const callId = String(event.call_id ?? "");
                pushTrace({
                  id:
                    callId ||
                    `tool_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
                  kind: "tool",
                  name,
                  detail: String(event.detail ?? ""),
                  status: "running",
                });
                break;
              }
              case "tool_result": {
                const name = String(event.name ?? "");
                if (!name) break;
                finishTrace(
                  String(event.call_id ?? ""),
                  name,
                  event.status === "error" ? "error" : "done",
                  String(event.summary ?? ""),
                );
                break;
              }
              case "ui": {
                const author = String(event.author ?? "counselor");
                const component = event.component as NonNullable<
                  ChatMessage["ui"]
                >;
                if (component) {
                  if (viewing()) setHeaderAuthor(author);
                  pendingUi[author] = component;
                }
                break;
              }
              case "error": {
                reportError(String(event.message ?? "对话失败，请稍后重试。"));
                resetActiveAssistant();
                break;
              }
              default:
                break;
            }
          },
          controller.signal,
        );
        finalizeMessages();
        flushPendingUi();
        await refreshSessions();
      } catch (caught) {
        if ((caught as Error).name !== "AbortError") {
          reportError(caught instanceof Error ? caught.message : "对话失败，请稍后重试。");
        }
        finalizeMessages();
      } finally {
        markBusy(sessionKey, false);
        resetActiveAssistant();
        controllersRef.current.delete(sessionKey);
      }
    },
    [
      attemptId,
      continueWith,
      examId,
      input,
      markBusy,
      materialId,
      mentions,
      moveThread,
      page,
      pageAttempt,
      quote,
      refreshSessions,
      setThread,
      setViewedSession,
      streaming,
      userId,
    ],
  );

  // 从报告页跳过来时带着问题，进来就直接问，不用学生再打一遍。
  const askedRef = useRef("");
  useEffect(() => {
    const ask = !compact && searchParams.get("ask");
    if (!ask) {
      askedRef.current = "";
      return;
    }
    const key = JSON.stringify([attemptId, ask]);
    if (streaming || askedRef.current === key) return;
    askedRef.current = key;
    void send(ask);
  }, [attemptId, compact, searchParams, send, streaming]);

  const stop = useCallback(() => {
    const key = activeSessionIdRef.current;
    if (!key) return;
    controllersRef.current.get(key)?.abort();
    markBusy(key, false);
    setThread(key, (prev) =>
      prev.map((message) => {
        if (!message.streaming) return message;
        if (message.role === "trace") {
          return {
            ...message,
            streaming: false,
            trace: (message.trace ?? []).map((step) =>
              step.status === "running"
                ? { ...step, status: "done" as const }
                : step,
            ),
          };
        }
        return { ...message, streaming: false };
      }),
    );
  }, [markBusy, setThread]);

  const handleFile = useCallback(
    async (file: File) => {
      setError(null);
      try {
        const material = await uploadMaterial(file);
        void send(
          `我上传了资料《${material.title}》，请资料搜集老师帮我确认入库结果。`,
        );
        const key = activeSessionIdRef.current;
        if (key) {
          setThread(key, (prev) => [
            ...prev,
            {
              id: `m_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
              role: "assistant",
              author: "collector",
              content: "",
              ui: { type: "material_card", ...material },
            },
          ]);
        }
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : "上传失败");
      }
    },
    [send, setThread],
  );

  const selectSession = useCallback(
    async (id: string) => {
      setSidebarOpen(false);
      setError(null);
      setQuote(null);
      setViewedSession(id);
      const cached = threadsRef.current[id] ?? EMPTY_MESSAGES;
      if (busyRef.current[id]) {
        const lastAssistant = [...cached]
          .reverse()
          .find((message) => message.role === "assistant");
        setHeaderAuthor(lastAssistant?.author ?? "counselor");
        return;
      }
      try {
        const history = await fetchMessages(id, userId);
        if (activeSessionIdRef.current !== id) return;
        setThread(id, () => history);
        const lastAssistant = [...history]
          .reverse()
          .find((message) => message.role === "assistant");
        setHeaderAuthor(lastAssistant?.author ?? "counselor");
      } catch (caught) {
        if (activeSessionIdRef.current === id) {
          setError(caught instanceof Error ? caught.message : "加载会话失败");
        }
      }
    },
    [setThread, setViewedSession, userId],
  );

  const newChat = useCallback(() => {
    setSidebarOpen(false);
    setViewedSession(null);
    setError(null);
    setInput("");
    setMentions([]);
    setQuote(null);
    setHeaderAuthor("counselor");
  }, [setViewedSession]);

  const handleQuote = useCallback((next: ChatQuote) => {
    setQuote(next);
  }, []);

  const handleJumpToQuote = useCallback((target: ChatQuote) => {
    const sessionId = activeSessionIdRef.current;
    const current =
      (sessionId ? threadsRef.current[sessionId] : undefined) ?? EMPTY_MESSAGES;
    const probe = target.excerpt.trim().slice(0, 120);
    const matched = target.message_id
      ? current.find((message) => message.id === target.message_id)
      : undefined;
    const fallback = [...current]
      .reverse()
      .find(
        (message) =>
          Boolean(message.content) &&
          Boolean(probe) &&
          (message.content.includes(probe) ||
            (message.content.length <= 120 &&
              target.excerpt.includes(message.content.trim()))),
      );
    const targetId = matched?.id ?? fallback?.id;
    if (!targetId) return;
    const el = document.getElementById(`chat-message-${targetId}`);
    if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    try {
      el.animate(
        [
          { outline: "2px solid rgba(176,130,68,0.8)", outlineOffset: "4px" },
          { outline: "2px solid rgba(176,130,68,0)", outlineOffset: "4px" },
        ],
        { duration: 1400 },
      );
    } catch {
      // Web Animations API 不可用时只滚动定位。
    }
  }, []);

  const handleFavorite = useCallback(
    async (message: ChatMessage) => {
      await createFavoriteKnowledge({
        title: "",
        content: message.content,
        source: "chat",
        author: message.author,
        session_id: activeSessionIdRef.current ?? "",
        message_id: message.id,
        user_id: userId,
      });
    },
    [userId],
  );

  const composerDisabled = settings ? !settings.server.llm_configured : false;

  const prompt = useCallback(
    (text: string) => {
      if (composerDisabled) {
        setError("请先在设置页配置 LLM 模型，再开始对话。");
        return;
      }
      void send(text);
    },
    [composerDisabled, send],
  );

  const hasStreamingMessage = messages.some((message) => message.streaming);

  // 只有专家回答才需要「继续问」：默认本来就回辅导员，给它的回答加按钮没意义
  const lastTeacher = (() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      const m = messages[i];
      if (m.role !== "assistant" || !m.content) continue;
      if (m.streaming) return null;
      if (m.author === "counselor" || m.author === "deepseek_harness" || !m.author) return null;
      return m.author;
    }
    return null;
  })();

  return (
    <>
      {compact && (
        <>
          <button
            type="button"
            onClick={() => setNavOpen(true)}
            aria-label="打开导航"
            aria-controls="persistent-sidebar"
            className="fixed bottom-[calc(max(1rem,env(safe-area-inset-bottom))+3.75rem)] right-[max(1rem,env(safe-area-inset-right))] z-40 flex h-12 w-12 items-center justify-center rounded-full border border-line bg-paper text-ink shadow-lg transition hover:border-[#cfc4b5] lg:hidden"
          >
            <Menu className="h-5 w-5" />
          </button>
          <div id="persistent-sidebar">
            <Sidebar
              sessions={sessions}
              activeSessionId={activeSessionId}
              onSelect={(id) => {
                setNavOpen(false);
                if (compact) router.push("/");
                void selectSession(id);
              }}
              onNew={() => {
                setNavOpen(false);
                newChat();
                if (compact) router.push("/");
              }}
              onTogglePin={(id, pinned) => void toggleSessionFlag(id, { pinned })}
              onToggleArchive={(id, archived) =>
                void toggleSessionFlag(id, { archived })
              }
              onRename={(id, title) => void toggleSessionFlag(id, { title })}
              settings={settings}
              open={navOpen}
              onClose={() => setNavOpen(false)}
              persistent
              collapsed={collapsed}
              onToggleCollapsed={onToggleCollapsed}
            />
          </div>
        </>
      )}
      {compact && !open && (
        <button
          ref={launcherRef}
          type="button"
          onClick={() => setOpen(true)}
          aria-label="打开聊天"
          aria-haspopup="dialog"
          aria-controls="chat-workspace"
          className="fixed bottom-[max(1rem,env(safe-area-inset-bottom))] right-[max(1rem,env(safe-area-inset-right))] z-40 flex min-h-12 items-center gap-2 rounded-full bg-accent px-4 text-sm font-medium text-white shadow-lg hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
          <MessageCircle className="h-5 w-5" />
          <span>聊天</span>
        </button>
      )}
      <div
        id="chat-workspace"
        ref={panelRef}
        role={compact ? "dialog" : undefined}
        aria-label={compact ? "聊天窗口" : undefined}
        tabIndex={compact ? -1 : undefined}
        onKeyDown={(event) => {
          if (!compact || event.key !== "Escape" || event.defaultPrevented) return;
          event.stopPropagation();
          if (sidebarOpen) setSidebarOpen(false);
          else minimize();
        }}
        className={cn(
          "overflow-hidden bg-[var(--background)] text-ink",
          visible ? "flex" : "hidden",
          compact
            ? "fixed bottom-[max(1rem,env(safe-area-inset-bottom))] right-[max(1rem,env(safe-area-inset-right))] z-40 h-[min(38rem,calc(100dvh-2rem))] w-[min(28rem,calc(100vw-2rem))] rounded-2xl border border-line shadow-xl outline-none"
            : "h-dvh",
        )}
      >
        <Sidebar
          sessions={sessions}
          activeSessionId={activeSessionId}
          onSelect={(id) => void selectSession(id)}
          onNew={newChat}
          onTogglePin={(id, pinned) => void toggleSessionFlag(id, { pinned })}
          onToggleArchive={(id, archived) =>
            void toggleSessionFlag(id, { archived })
          }
          onRename={(id, title) => void toggleSessionFlag(id, { title })}
          settings={settings}
          open={sidebarOpen}
          onClose={() => setSidebarOpen(false)}
          compact={compact}
          collapsed={compact ? false : collapsed}
          onToggleCollapsed={compact ? undefined : onToggleCollapsed}
        />

        <div className="flex min-w-0 flex-1 flex-col" role={compact ? undefined : "main"}>
          <ChatHeader
            author={headerAuthor}
            onMenu={() => setSidebarOpen(true)}
            onMinimize={compact ? minimize : undefined}
          />

          {settings && !settings.server.llm_configured && <SetupBanner />}
          {!compact && settings?.server.mock_mode && <MockBanner />}
          {error && (
            <ErrorBanner message={error} onDismiss={() => setError(null)} />
          )}

          <div
            ref={scrollRef}
            onScroll={(event) => {
              const el = event.currentTarget;
              if (el.clientHeight) {
                stickToBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
              }
            }}
            className={cn("scrollbar-thin min-h-0 flex-1 overflow-y-auto", compact && "overscroll-contain")}
          >
            <div className={cn(
              "mx-auto flex w-full max-w-3xl flex-col gap-5 px-4",
              compact ? "py-4" : "py-6 sm:px-6 sm:py-8",
            )}>
              {messages.length === 0 ? (
                <Welcome onPrompt={prompt} compact={compact} />
              ) : (
                messages.map((message) => (
                  <MessageBubble
                    key={message.id}
                    message={message}
                    onQuote={handleQuote}
                    onFavorite={handleFavorite}
                    onJumpToQuote={handleJumpToQuote}
                  />
                ))
              )}

              {streaming && !hasStreamingMessage && <Thinking author={headerAuthor} />}

              {lastTeacher && !streaming && (
                <div className="flex justify-center">
                  <button
                    type="button"
                    onClick={() => {
                      const text = input.trim();
                      if (text) {
                        setInput("");
                        setContinueWith(null);
                        void send(text, lastTeacher);
                        return;
                      }
                      // 输入框还空着，就记下续接意图，等学生打完这句话自动带上
                      setContinueWith(
                        continueWith === lastTeacher ? null : lastTeacher,
                      );
                    }}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[11px] transition",
                      continueWith === lastTeacher
                        ? "border-[#3f5f7f] bg-[#e6edf5] text-[#3f5f7f]"
                        : "border-line bg-paper text-muted hover:border-[#cfc4b5] hover:text-ink",
                    )}
                    title="跳过辅导员，直接由这位老师接着答"
                  >
                    {continueWith === lastTeacher ? "将直接问" : "继续问"}
                    {agentMeta(lastTeacher).name}
                  </button>
                </div>
              )}
            </div>
          </div>

          <Composer
            key={activeSessionId ?? "new"}
            value={input}
            onChange={setInput}
            onSend={(useHarness) => void send(undefined, undefined, useHarness)}
            onStop={stop}
            onFile={(file) => void handleFile(file)}
            streaming={streaming}
            disabled={composerDisabled}
            compact={compact}
            mentions={mentions}
            onMentionsChange={setMentions}
            quote={quote}
            onClearQuote={() => setQuote(null)}
          />
        </div>

        {!compact && (
          <StatusPanel settings={settings} userId={userId} onPrompt={prompt} />
        )}
      </div>
    </>
  );
}

function Welcome({ onPrompt, compact }: { onPrompt: (text: string) => void; compact: boolean }) {
  return (
    <div className={cn("flex flex-col", compact ? "gap-4" : "gap-7 py-4")}>
      <div className="flex flex-col gap-4">
        {!compact && <div className="inline-flex w-fit items-center gap-2 rounded-full border border-line bg-paper px-3 py-1 text-[11px] text-muted">
          <Sparkles className="h-3.5 w-3.5 text-accent" />
          你的个人考公私塾 · P0
        </div>}
        <div>
          {compact ? (
            <h2 className="text-base font-semibold text-ink">今天，想先解决什么？</h2>
          ) : <h1 className="text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
            今天，想先解决什么？
          </h1>}
          {!compact && <p className="mt-3 max-w-xl text-sm leading-6 text-muted">
            辅导员在这儿。可以直接问学习方法，也可以让它帮你看学情、排计划、
            出一套小卷，或者直接问资料库里的知识点。
          </p>}
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        {QUICK_PROMPTS.map((item) => (
          <button
            key={item.title}
            type="button"
            onClick={() => onPrompt(item.prompt)}
            className="group flex items-start justify-between gap-3 rounded-2xl border border-line bg-paper p-4 text-left transition hover:border-[#d3c8b8] hover:bg-white"
          >
            <span>
              <span className="block text-sm font-semibold text-ink">
                {item.title}
              </span>
              <span className="mt-1 block text-xs leading-5 text-muted">
                {item.detail}
              </span>
            </span>
            <ArrowRight className="mt-1 h-4 w-4 shrink-0 text-[#b3aa9c] transition group-hover:translate-x-0.5 group-hover:text-accent" />
          </button>
        ))}
      </div>

      {!compact && <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
        <span className="mr-1">当前可协作：</span>
        {AGENT_ROLE_OPTIONS.map((role) => {
          const meta = agentMeta(role.key);
          return (
            <span
              key={role.key}
              className="inline-flex items-center gap-1.5 rounded-full border border-line bg-paper px-2.5 py-1 text-ink"
            >
              <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
              {meta.name}
            </span>
          );
        })}
        <span className="text-[#a59d90]">全部角色已接入</span>
      </div>}
    </div>
  );
}

function Thinking({ author }: { author: string }) {
  return (
    <div className="flex items-center gap-2 text-xs text-muted">
      <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
      {agentMeta(author).name}正在思考…
    </div>
  );
}

function SetupBanner() {
  return (
    <div className="border-b border-amber-200 bg-amber-50 px-4 py-2.5 text-xs text-amber-900">
      <div className="mx-auto flex max-w-3xl items-center justify-between gap-3">
        <span>
          还没有配置 LLM。到设置页填入 Base URL、API Key 和模型后即可开始对话。
        </span>
        <Link
          href="/settings"
          className="shrink-0 rounded-lg border border-amber-300 bg-white px-2.5 py-1 font-medium text-amber-900"
        >
          去设置
        </Link>
      </div>
    </div>
  );
}

function MockBanner() {
  return (
    <div className="border-b border-[#d9e4e0] bg-[#eef5f2] px-4 py-2 text-[11px] text-[#2f5d50]">
      <div className="mx-auto flex max-w-3xl items-center justify-between gap-3">
        <span>
          本地演示模式：不会调用外部 LLM，用于验证转接和界面。配置真实模型后自动切换。
        </span>
        <Link
          href="/settings"
          className="shrink-0 font-medium underline underline-offset-2"
        >
          配置模型
        </Link>
      </div>
    </div>
  );
}

function ErrorBanner({
  message,
  onDismiss,
}: {
  message: string;
  onDismiss: () => void;
}) {
  return (
    <div className="border-b border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-800">
      <div className="mx-auto flex max-w-3xl items-start justify-between gap-3">
        <span className="flex items-start gap-2">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          {message}
        </span>
        <button
          type="button"
          onClick={onDismiss}
          className="shrink-0 rounded p-1 hover:bg-red-100"
          aria-label="关闭错误提示"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}
