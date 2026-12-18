"use client";

import {
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  Copy,
  Cpu,
  Info,
  Layers,
  Loader2,
  QrCode,
  RefreshCw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  UserRound,
  Wifi,
  X,
  XCircle,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ROLE_OPTIONS } from "@/lib/agents";
import {
  connectQrUrl,
  fetchConnectInfo,
  fetchModels,
  fetchSettings,
  saveChatSettings,
  saveSettings,
  testLlm,
} from "@/lib/api";
import type {
  ConnectInfo,
  RoleModelConfig,
  SettingsBundle,
  SettingsPayload,
} from "@/lib/types";
import { normalizeUserId, setUserId, useUserId } from "@/lib/user";
import { cn } from "@/lib/utils";

const emptyRole: RoleModelConfig = {
  model: "",
  temperature: 0.3,
  max_tokens: 0,
  top_p: 0,
  api_base: "",
  api_key: "",
};

const emptyRoles = Object.fromEntries(
  ROLE_OPTIONS.map((role) => [role.key, { ...emptyRole }]),
) as SettingsPayload["llm"]["roles"];

const PROVIDER_PRESETS = [
  {
    label: "OpenDesign / AMR",
    base: "https://amr-link.open-design.ai/v1",
  },
  { label: "OpenAI", base: "https://api.openai.com/v1" },
  { label: "DeepSeek", base: "https://api.deepseek.com/v1" },
  {
    label: "OpenCode Go（订阅制）",
    base: "https://opencode.ai/inference/go/openai/v1",
  },
  {
    label: "硅基流动 SiliconFlow",
    base: "https://api.siliconflow.cn/v1",
  },
  { label: "Moonshot Kimi", base: "https://api.moonshot.cn/v1" },
  {
    label: "智谱 GLM",
    base: "https://open.bigmodel.cn/api/paas/v4",
  },
  {
    label: "通义千问 DashScope",
    base: "https://dashscope.aliyuncs.com/compatible-mode/v1",
  },
  { label: "OpenRouter", base: "https://openrouter.ai/api/v1" },
  { label: "Ollama 本地", base: "http://localhost:11434/v1" },
  { label: "LM Studio 本地", base: "http://localhost:1234/v1" },
];

const DSH_PRESETS = [
  { label: "自定义 / 留空沿用 DeepSeek 官方", base: "" },
  { label: "DeepSeek 官方", base: "https://api.deepseek.com" },
  {
    label: "OpenCode Go（订阅制）",
    base: "https://opencode.ai/inference/go/openai/v1",
  },
];

const fieldClass =
  "w-full rounded-xl border border-line bg-white px-3 py-2.5 text-sm text-ink outline-none transition placeholder:text-[#b3aa9c] focus:border-[#cfc4b5] focus:ring-2 focus:ring-[#efe7da]";

function ModelPicker({
  value,
  placeholder,
  options,
  loading,
  onChange,
  onFetch,
  fetchTitle,
}: {
  value: string;
  placeholder?: string;
  options: string[];
  loading: boolean;
  onChange: (value: string) => void;
  onFetch: () => void;
  fetchTitle?: string;
}) {
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState("");
  const [focusFilter, setFocusFilter] = useState(false);
  const wrapperRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (
        wrapperRef.current &&
        !wrapperRef.current.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const keyword = filter.trim().toLowerCase();
  const filtered = keyword
    ? options.filter((item) => item.toLowerCase().includes(keyword))
    : options;

  return (
    <div className="flex gap-2">
      <div className="relative min-w-0 flex-1" ref={wrapperRef}>
        <input
          className={`${fieldClass} pr-9`}
          value={value}
          placeholder={placeholder}
          onChange={(event) => onChange(event.target.value)}
          onClick={() => {
            if (options.length > 0) {
              setFilter("");
              setFocusFilter(false);
              setOpen(true);
            }
          }}
          onKeyDown={(event) => {
            if (event.key === "ArrowDown" && options.length > 0) {
              event.preventDefault();
              setFilter("");
              setFocusFilter(true);
              setOpen(true);
            }
          }}
        />
        {options.length > 0 && (
          <button
            type="button"
            onClick={() => {
              setFilter("");
              setFocusFilter(true);
              setOpen((prev) => !prev);
            }}
            aria-label="展开模型列表"
            title={`展开全部 ${options.length} 个模型`}
            className="absolute right-2 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-md text-muted transition hover:bg-[#f3eee4] hover:text-ink"
          >
            <ChevronDown
              className={cn("h-4 w-4 transition", open && "rotate-180")}
            />
          </button>
        )}
        {open && (
          <div className="absolute left-0 right-0 top-full z-30 mt-1 overflow-hidden rounded-xl border border-line bg-white shadow-xl">
            <div className="border-b border-line bg-[#faf7f1] px-2 py-2">
              <input
                autoFocus={focusFilter}
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
                placeholder={`筛选 ${options.length} 个模型`}
                className="w-full rounded-lg border border-line bg-white px-2.5 py-1.5 text-xs outline-none focus:border-[#cfc4b5]"
              />
            </div>
            <div className="scrollbar-thin max-h-64 overflow-y-auto">
              {filtered.length === 0 ? (
                <div className="px-3 py-4 text-center text-[11px] text-muted">
                  没有匹配的模型
                </div>
              ) : (
                filtered.map((model) => (
                  <button
                    key={model}
                    type="button"
                    onClick={() => {
                      onChange(model);
                      setOpen(false);
                    }}
                    className={cn(
                      "block w-full truncate px-3 py-2 text-left text-xs transition hover:bg-[#faf7f1]",
                      model === value
                        ? "bg-[#fbf4ef] font-medium text-ink"
                        : "text-[#4a4640]",
                    )}
                  >
                    {model}
                  </button>
                ))
              )}
            </div>
          </div>
        )}
      </div>
      <button
        type="button"
        onClick={onFetch}
        disabled={loading}
        title={fetchTitle ?? "从当前 Base URL 获取模型列表"}
        className="inline-flex h-[42px] shrink-0 items-center gap-1 self-end rounded-xl border border-line bg-white px-3 text-[11px] font-medium text-ink transition hover:border-[#cfc4b5] disabled:opacity-60"
      >
        {loading ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <RefreshCw className="h-3.5 w-3.5" />
        )}
        获取
      </button>
    </div>
  );
}


const ROLE_GROUPS: Array<{ title: string; keys: string[] }> = [
  {
    title: "对话老师",
    keys: ROLE_OPTIONS.filter((role) => role.group === "chat").map(
      (role) => role.key,
    ),
  },
  {
    title: "出题与批改",
    keys: ROLE_OPTIONS.filter((role) => role.group === "exam").map(
      (role) => role.key,
    ),
  },
  {
    title: "资料与知识",
    keys: ROLE_OPTIONS.filter((role) => role.group === "material").map(
      (role) => role.key,
    ),
  },
];

type SettingsSection = "learner" | "profile" | "model" | "features" | "connect";

const SETTINGS_SECTIONS: Array<{
  key: SettingsSection;
  label: string;
  hint: string;
  icon: LucideIcon;
}> = [
  { key: "learner", label: "学习者", hint: "切换本地账号", icon: UserRound },
  { key: "profile", label: "学习档案", hint: "目标与每日时间", icon: BookOpen },
  { key: "model", label: "模型接入", hint: "全局与专用能力", icon: Cpu },
  { key: "features", label: "功能模型", hint: "每个功能的 API", icon: Layers },
  { key: "connect", label: "连接与服务", hint: "扫码与运行状态", icon: QrCode },
];

const USAGE_TONE: Record<string, string> = {
  config: "bg-[#fff4dd] text-[#8a6a24]",
  inherit: "bg-[#f0ebe1] text-[#6b6459]",
  missing: "bg-[#fbe9e7] text-[#a33a2a]",
  local: "bg-[#e6edf5] text-[#3f5f7f]",
  deepseek: "bg-[#e1efe8] text-[#2f5d50]",
};

function ModelUsageOverview({
  llm,
  bundle,
  onNavigate,
}: {
  llm: SettingsPayload["llm"];
  bundle: SettingsBundle | null;
  onNavigate: (anchor: string) => void;
}) {
  const roleByKey = useMemo(
    () => Object.fromEntries(ROLE_OPTIONS.map((role) => [role.key, role])),
    [],
  );
  const deepseekReady =
    Boolean(bundle?.llm.deepseek_api_key_set) ||
    Boolean(llm.deepseek_api_key.trim());
  const globalModel = llm.default_model.trim() || "未配置";
  const globalKey = bundle?.llm.api_key_set || llm.api_key ? "Key 已配置" : "Key 未配置";
  const dshBase = llm.dsh_api_base.trim();
  const dshOpenCode = dshBase.includes("opencode.ai");
  const dshKeySet = Boolean(bundle?.llm.dsh_api_key_set || llm.dsh_api_key.trim());
  const sharedOpenCodeKey = Boolean(
    llm.api_base.includes("opencode.ai") &&
      (bundle?.llm.api_key_set || llm.api_key.trim()),
  );
  const dshKeyLabel = dshKeySet
    ? "独立 Key"
    : dshOpenCode
      ? sharedOpenCodeKey
        ? "全局 OpenCode Key"
        : "Key 未配置"
      : deepseekReady
        ? "DeepSeek 官方 Key"
        : "Key 未配置";
  const dshSource = dshBase
    ? `${dshOpenCode ? "OpenCode Go" : "独立端点"} · ${dshKeyLabel}`
    : `沿用 DeepSeek 官方 · ${dshKeyLabel}`;
  const dshBadge = dshOpenCode
    ? "OpenCode Go"
    : dshBase || dshKeySet
      ? "独立配置"
      : deepseekReady
        ? "DeepSeek"
        : "未配置";
  const dshTone = dshOpenCode || dshBase || dshKeySet
    ? "config"
    : deepseekReady
      ? "deepseek"
      : "missing";

  const roleRow = (roleKey: string) => {
    const role = roleByKey[roleKey];
    if (!role) return null;
    const config = llm.roles[roleKey] ?? emptyRole;
    const hasOwnModel = Boolean(config.model.trim());
    const sameAsGlobal =
      hasOwnModel && config.model.trim() === llm.default_model.trim();
    const model = config.model.trim() || globalModel;
    const endpoint = config.api_base.trim() ? "独立端点" : "全局端点";
    const key =
      config.api_key_set || config.api_key ? "独立 Key" : "全局 Key";
    const badge =
      model === "未配置"
        ? "未配置"
        : hasOwnModel
          ? sameAsGlobal
            ? "指定·同默认"
            : "角色独立"
          : "继承全局";
    const tone =
      model === "未配置"
        ? "missing"
        : hasOwnModel && !sameAsGlobal
          ? "config"
          : "inherit";
    return (
      <div
        key={roleKey}
        className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-[#f0ebe1] px-3 py-2"
      >
        <div className="min-w-0 flex-1">
          <div className="text-[11px] font-medium text-ink">{role.label}</div>
          <div className="text-[10px] text-muted">{role.hint}</div>
        </div>
        <div className="min-w-0 text-right">
          <div className="truncate text-[11px] font-medium text-ink">{model}</div>
          <div className="text-[10px] text-muted">
            {endpoint} · {key}
          </div>
        </div>
        <span
          className={cn(
            "shrink-0 rounded-full px-2 py-0.5 text-[9px] font-medium",
            USAGE_TONE[tone],
          )}
        >
          {badge}
        </span>
        <button
          type="button"
          onClick={() => onNavigate(roleKey)}
          className="shrink-0 text-[10px] font-medium text-[#8a6a24] underline-offset-2 hover:underline"
        >
          配置
        </button>
      </div>
    );
  };

  const featureRow = (
    label: string,
    desc: string,
    model: string,
    source: string,
    badge: string,
    tone: string,
    anchor?: string,
  ) => (
    <div
      key={label}
      className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-[#f0ebe1] px-3 py-2"
    >
      <div className="min-w-0 flex-1">
        <div className="text-[11px] font-medium text-ink">{label}</div>
        <div className="text-[10px] text-muted">{desc}</div>
      </div>
      <div className="min-w-0 text-right">
        <div className="truncate text-[11px] font-medium text-ink">{model}</div>
        <div className="text-[10px] text-muted">{source}</div>
      </div>
      <span
        className={cn(
          "shrink-0 rounded-full px-2 py-0.5 text-[9px] font-medium",
          USAGE_TONE[tone],
        )}
      >
        {badge}
      </span>
      {anchor && (
        <button
          type="button"
          onClick={() => onNavigate(anchor)}
          className="shrink-0 text-[10px] font-medium text-[#8a6a24] underline-offset-2 hover:underline"
        >
          配置
        </button>
      )}
    </div>
  );

  return (
    <div className="mb-4 rounded-xl border border-[#d8c39a] bg-[#fffaf0] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-semibold text-ink">功能模型一览</span>
        <span className="text-[10px] text-[#8a6a24]">
          下面是编辑中的配置，保存后生效
        </span>
      </div>
      <p className="mt-1 text-[10px] leading-4 text-[#6b6459]">
        每个老师 / 功能实际会调用哪个模型和 API。功能留空 = 继承全局默认；点「配置」直接跳到对应的模型设置。
      </p>

      <div className="mt-3 overflow-hidden rounded-lg border border-[#e5ded1] bg-white">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 bg-[#faf7f1] px-3 py-2">
          <div className="min-w-0 flex-1">
            <div className="text-[11px] font-semibold text-ink">
              全局默认（所有留空的老师和功能）
            </div>
            <div className="text-[10px] text-muted">
              Base URL：{llm.api_base.trim() || "未配置"}
            </div>
          </div>
          <div className="text-right">
            <div className="text-[11px] font-medium text-ink">{globalModel}</div>
            <div className="text-[10px] text-muted">{globalKey}</div>
          </div>
          <span className="rounded-full bg-[#fff4dd] px-2 py-0.5 text-[9px] font-medium text-[#8a6a24]">
            全局
          </span>
        </div>

        {ROLE_GROUPS.map((group) => (
          <div key={group.title}>
            <div className="border-t border-[#e5ded1] bg-[#f6f1e7] px-3 py-1.5 text-[10px] font-semibold text-[#6b6459]">
              {group.title}
            </div>
            {group.keys.map(roleRow)}
          </div>
        ))}

        <div className="border-t border-[#e5ded1] bg-[#f6f1e7] px-3 py-1.5 text-[10px] font-semibold text-[#6b6459]">
          功能专用
        </div>
        <div className="bg-white">
          {featureRow(
            "资料检索（Embedding）",
            "资料库分块向量、语义检索",
            llm.embedding_model.trim() || "本地哈希向量",
            llm.embedding_model.trim()
              ? `${llm.embedding_api_base.trim() ? "独立端点" : "全局端点"} · ${
                  bundle?.llm.embedding_api_key_set || llm.embedding_api_key
                    ? "独立 Key"
                    : "全局 Key"
                }`
              : "本地计算，无需 Key",
            llm.embedding_model.trim() ? "功能专用" : "本地",
            llm.embedding_model.trim() ? "config" : "local",
            "embedding",
          )}
          {featureRow(
            "语音转写（ASR）",
            "对话语音输入、视频笔记",
            deepseekReady
              ? "DeepSeek 官方 ASR（优先）"
              : llm.asr_model.trim() || "本地 faster-whisper",
            deepseekReady
              ? "DeepSeek 官方"
              : llm.asr_model.trim()
                ? `${llm.asr_api_base.trim() ? "独立端点" : "全局端点"} · ${
                    bundle?.llm.asr_api_key_set || llm.asr_api_key
                      ? "独立 Key"
                      : "全局 Key"
                  }`
                : "本地转写，无需 Key",
            deepseekReady ? "DeepSeek" : llm.asr_model.trim() ? "功能专用" : "本地",
            deepseekReady ? "deepseek" : llm.asr_model.trim() ? "config" : "local",
            "asr",
          )}
          {featureRow(
            "纸卷批改 / 图片题识别",
            "纸质试卷、图片型 PDF 识题",
            llm.vision_model.trim() ||
              (deepseekReady ? "deepseek-flash（自动）" : "未配置"),
            llm.vision_model.trim()
              ? `${llm.vision_api_base.trim() ? "独立端点" : "全局端点"} · ${
                  bundle?.llm.vision_api_key_set || llm.vision_api_key
                    ? "独立 Key"
                    : "全局 Key"
                }`
              : deepseekReady
                ? "DeepSeek 官方"
                : "请配置视觉模型或 DeepSeek Key",
            llm.vision_model.trim()
              ? "功能专用"
              : deepseekReady
                ? "DeepSeek 自动"
                : "未配置",
            llm.vision_model.trim() || deepseekReady
              ? llm.vision_model.trim()
                ? "config"
                : "deepseek"
              : "missing",
            "vision",
          )}
          {featureRow(
            "联网搜索 / 网页抓取 / 扫描 OCR",
            "DeepSeek 官方能力，也用于 ASR 和视觉兜底",
            deepseekReady ? "DeepSeek 官方能力" : "未配置",
            deepseekReady ? "DeepSeek 官方" : "请填写 DeepSeek API Key",
            deepseekReady ? "已启用" : "未配置",
            deepseekReady ? "deepseek" : "missing",
            "deepseek",
          )}
          {featureRow(
            "DeepSeek Harness（DSH）",
            "手动 @ 的兜底 Agent · 阶段报告解读",
            llm.dsh_model.trim() || "deepseek-flash",
            dshSource,
            dshBadge,
            dshTone,
            "dsh",
          )}
        </div>
      </div>

      <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[9px] text-[#8a6b3f]">
        <span>功能独立：单独填了模型</span>
        <span>继承全局：沿用上面的默认模型</span>
        <span>功能专用：Embedding / ASR / 视觉各自配置</span>
        <span>点「配置」：跳到该功能的模型设置</span>
      </div>
    </div>
  );
}

export default function SettingsPage() {
  const userId = useUserId();
  const [bundle, setBundle] = useState<SettingsBundle | null>(null);
  const [assistantPreference, setAssistantPreference] = useState<{
    userId: string;
    enabled: boolean;
  } | null>(null);
  const [savingAssistant, setSavingAssistant] = useState(false);
  const assistantEnabled = assistantPreference?.userId === userId
    ? assistantPreference.enabled
    : undefined;
  const [llm, setLlm] = useState<SettingsPayload["llm"]>({
    api_base: "",
    api_key: "",
    default_model: "",
    embedding_model: "",
    embedding_api_base: "",
    embedding_api_key: "",
    asr_model: "",
    asr_api_base: "",
    asr_api_key: "",
    vision_model: "",
    vision_api_base: "",
    vision_api_key: "",
    deepseek_api_base: "",
    deepseek_api_key: "",
    dsh_api_base: "",
    dsh_api_key: "",
    dsh_model: "",
    input_price_per_m: 0,
    output_price_per_m: 0,
    roles: emptyRoles,
  });
  const [profile, setProfile] = useState<SettingsPayload["profile"]>({
    name: "同学",
    target_exam: "国考",
    exam_date: "",
    daily_minutes: 120,
  });
  const [userIdDraft, setUserIdDraft] = useState(userId);
  const [expandedRoles, setExpandedRoles] = useState<Record<string, boolean>>(
    {},
  );
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testingRole, setTestingRole] = useState<string | null>(null);
  const [modelOptions, setModelOptions] = useState<Record<string, string[]>>(
    {},
  );
  const [modelLoading, setModelLoading] = useState<string | null>(null);
  const [connectInfo, setConnectInfo] = useState<ConnectInfo | null>(null);
  const [copied, setCopied] = useState(false);
  const [notice, setNotice] = useState<{
    kind: "success" | "error" | "info";
    text: string;
  } | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [activeSection, setActiveSection] =
    useState<SettingsSection>("model");
  const [pendingAnchor, setPendingAnchor] = useState<string | null>(null);

  useEffect(() => {
    if (!pendingAnchor) return;
    const target = document.getElementById(pendingAnchor);
    if (target) {
      target.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    setPendingAnchor(null);
  }, [activeSection, pendingAnchor]);

  const selectSection = (key: SettingsSection) => {
    setActiveSection(key);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const navigateToFeature = (anchor: string) => {
    const inModelTab = ["embedding", "asr", "vision", "deepseek", "dsh"].includes(
      anchor,
    );
    setActiveSection(inModelTab ? "model" : "features");
    setPendingAnchor(`feature-${anchor}`);
  };

  // 错误留着让用户看清；成功和信息类提示自动消失
  useEffect(() => {
    if (!notice || notice.kind === "error") return;
    const timer = setTimeout(() => setNotice(null), 4500);
    return () => clearTimeout(timer);
  }, [notice]);

  const applyBundle = useCallback((data: SettingsBundle) => {
    setBundle(data);
    setLlm({
      api_base: data.llm.api_base,
      api_key: "",
      default_model: data.llm.default_model,
      embedding_model: data.llm.embedding_model,
      embedding_api_base: data.llm.embedding_api_base ?? "",
      embedding_api_key: "",
      asr_model: data.llm.asr_model ?? "",
      asr_api_base: data.llm.asr_api_base ?? "",
      asr_api_key: "",
      vision_model: data.llm.vision_model ?? "",
      vision_api_base: data.llm.vision_api_base ?? "",
      vision_api_key: "",
      deepseek_api_base: data.llm.deepseek_api_base ?? "",
      deepseek_api_key: "",
      dsh_api_base: data.llm.dsh_api_base ?? "",
      dsh_api_key: "",
      dsh_model: data.llm.dsh_model ?? "",
      input_price_per_m: data.llm.input_price_per_m ?? 0,
      output_price_per_m: data.llm.output_price_per_m ?? 0,
      roles: Object.fromEntries(
        ROLE_OPTIONS.map((role) => [
          role.key,
          {
            ...emptyRole,
            ...(data.llm.roles[role.key] ?? {}),
            api_key: "",
            clear_api_key: false,
          },
        ]),
      ),
    });
    setProfile(data.profile);
  }, []);

  useEffect(() => {
    let active = true;
    fetchSettings(userId)
      .then((data) => {
        if (!active) return;
        applyBundle(data);
        setAssistantPreference(data.chat
          ? { userId, enabled: data.chat.single_assistant }
          : null);
      })
      .catch((error) => {
        if (active) setLoadError(error instanceof Error ? error.message : "加载设置失败");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [applyBundle, userId]);

  useEffect(() => {
    setUserIdDraft(userId);
  }, [userId]);

  useEffect(() => {
    fetchConnectInfo()
      .then(setConnectInfo)
      .catch(() => {
        // The QR card falls back to the current API base.
      });
  }, []);

  const copyConnectUrl = async () => {
    if (!connectInfo) return;
    try {
      await navigator.clipboard.writeText(connectInfo.api_base);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };

  const handleSwitchUser = async () => {
    const nextId = normalizeUserId(userIdDraft);
    setNotice(null);
    try {
      setUserId(nextId);
      const data = await fetchSettings(nextId);
      applyBundle(data);
      setNotice({
        kind: "success",
        text:
          nextId === "local-user"
            ? "已切换到默认学习者。"
            : `已切换到学习者 ${nextId}，资料库共享，学情和计划独立。`,
      });
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "切换学习者失败",
      });
    }
  };

  const updateRole = (key: string, patch: Partial<RoleModelConfig>) => {
    setLlm((prev) => ({
      ...prev,
      roles: {
        ...prev.roles,
        [key]: {
          ...(prev.roles[key] ?? emptyRole),
          ...patch,
        },
      },
    }));
  };

  const handleSave = async () => {
    setSaving(true);
    setNotice(null);
    try {
      const result = await saveSettings({ llm, profile }, userId);
      applyBundle(result);
      setNotice({ kind: "success", text: "已保存。回到对话页即可使用。" });
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "保存失败",
      });
    } finally {
      setSaving(false);
    }
  };

  const handleAssistantToggle = async () => {
    if (assistantEnabled === undefined || savingAssistant) return;
    setSavingAssistant(true);
    setNotice(null);
    try {
      const chat = await saveChatSettings({ single_assistant: !assistantEnabled }, userId);
      setAssistantPreference((current) => current?.userId === userId
        ? { userId, enabled: chat.single_assistant }
        : current);
      setNotice({ kind: "success", text: "对话模式已保存，下一条消息生效。" });
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "保存对话模式失败",
      });
    } finally {
      setSavingAssistant(false);
    }
  };

  const handleTest = async (role?: string, kind?: string) => {
    setTesting(true);
    if (role) setTestingRole(role);
    setNotice(null);
    const who =
      kind === "vision"
        ? "多模态模型"
        : kind === "dsh"
          ? "DeepSeek Harness"
          : role
            ? ROLE_OPTIONS.find((item) => item.key === role)?.label ?? role
            : "全局默认";
    try {
      const result = await testLlm(llm, role, kind);
      if (result.ok) {
        setNotice({
          kind: "success",
          text: `${who}连接成功 · ${result.model ?? "模型"} · ${result.latency_ms ?? 0} ms`,
        });
      } else {
        setNotice({ kind: "error", text: `${who}：${result.error ?? "连接失败"}` });
      }
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "测试失败",
      });
    } finally {
      setTesting(false);
      setTestingRole(null);
    }
  };

  const handleFetchModels = async (
    scope: string,
    payload: {
      api_base?: string;
      api_key?: string;
      role?: string;
      kind?: string;
    },
  ) => {
    setModelLoading(scope);
    setNotice(null);
    try {
      const result = await fetchModels(payload);
      setModelOptions((prev) => ({
        ...prev,
        [scope]: result.models.map((item) => item.id),
      }));
      setNotice({
        kind: "info",
        text: `已从 ${result.base_url} 获取 ${result.count} 个模型，点模型输入框右侧的箭头可展开全部。`,
      });
    } catch (error) {
      setNotice({
        kind: "error",
        text: error instanceof Error ? error.message : "获取模型列表失败",
      });
    } finally {
      setModelLoading(null);
    }
  };

  const dshBase = llm.dsh_api_base.trim();
  const dshOpenCode = dshBase.includes("opencode.ai");
  const dshKeySet = Boolean(bundle?.llm.dsh_api_key_set || llm.dsh_api_key.trim());
  const sharedOpenCodeKey = Boolean(
    llm.api_base.includes("opencode.ai") &&
      (bundle?.llm.api_key_set || llm.api_key.trim()),
  );
  const deepseekReady = Boolean(
    bundle?.llm.deepseek_api_key_set || llm.deepseek_api_key.trim(),
  );

  if (loading) {
    return (
      <div className="flex h-dvh items-center justify-center bg-[var(--background)] text-sm text-muted">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        正在读取设置…
      </div>
    );
  }

  return (
    <div className="min-h-dvh bg-[var(--background)] text-ink">
      <header className="sticky top-0 z-10 border-b border-line bg-[#f7f4ee]/90 backdrop-blur">
        <div className="mx-auto flex h-16 w-full max-w-4xl items-center justify-between px-4 sm:px-6">
          <Link
            href="/"
            className="flex items-center gap-2 text-sm font-medium text-ink"
          >
            <ArrowLeft className="h-4 w-4" />
            返回首页
          </Link>
          <div className="text-sm font-semibold">设置</div>
          <div className="w-20" />
        </div>
      </header>

      <main className="mx-auto w-full max-w-5xl px-4 py-8 sm:px-6">
        <div className="mb-7">
          <h1 className="text-2xl font-semibold tracking-tight">
            把私塾配成你的样子
          </h1>
          <p className="mt-2 text-sm leading-6 text-muted">
            学习档案会影响督导老师的判断；LLM 配置决定每位老师用哪个模型、连哪个
            API。
          </p>
        </div>

        {loadError && (
          <div className="mb-5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
            {loadError}
          </div>
        )}

        <div className="grid gap-5 lg:grid-cols-[190px_minmax(0,1fr)] lg:items-start">
          <nav className="lg:sticky lg:top-20">
            <div className="flex gap-1.5 overflow-x-auto rounded-2xl border border-line bg-paper p-1.5 lg:flex-col lg:overflow-visible">
              {SETTINGS_SECTIONS.map((item) => {
                const Icon = item.icon;
                const active = activeSection === item.key;
                return (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => selectSection(item.key)}
                    className={cn(
                      "flex shrink-0 items-center gap-2 rounded-xl px-3 py-2.5 text-left text-xs transition lg:w-full",
                      active
                        ? "bg-white text-ink shadow-sm"
                        : "text-muted hover:bg-white/70 hover:text-ink",
                    )}
                  >
                    <Icon
                      className={cn(
                        "h-4 w-4 shrink-0",
                        active ? "text-accent" : "text-[#9a9286]",
                      )}
                    />
                    <span className="min-w-0">
                      <span className="block whitespace-nowrap font-medium">
                        {item.label}
                      </span>
                      <span className="hidden text-[10px] font-normal text-muted lg:block">
                        {item.hint}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          </nav>

          <div className="min-w-0 space-y-5">
          {activeSection === "model" && (
            <section className="flex items-center justify-between gap-4 rounded-2xl border border-line bg-paper p-5 sm:p-6">
              <div>
                <h2 id="assistant-mode-label" className="text-base font-semibold">单助手试点</h2>
                <p id="assistant-mode-description" className="mt-1 text-xs text-muted">
                  开启后，主助手直接处理学情、答卷和技能问题。关闭后，恢复由辅导员分派。切换会自动保存。
                </p>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={assistantEnabled === true}
                aria-labelledby="assistant-mode-label"
                aria-describedby="assistant-mode-description"
                disabled={assistantEnabled === undefined || savingAssistant}
                onClick={() => void handleAssistantToggle()}
                className={cn(
                  "inline-flex shrink-0 items-center gap-2 rounded-full border border-line px-3 py-2 text-xs font-medium transition disabled:opacity-50",
                  assistantEnabled ? "bg-accent-soft text-accent" : "bg-white text-muted",
                )}
              >
                <span className={cn("h-2 w-2 rounded-full", assistantEnabled ? "bg-accent" : "bg-line")} />
                {savingAssistant ? "保存中" : assistantEnabled === undefined ? "不可用" : assistantEnabled ? "已开启" : "已关闭"}
              </button>
            </section>
          )}
          <section
            className={cn(
              "rounded-2xl border border-line bg-paper p-5 sm:p-6",
              activeSection !== "learner" && "hidden",
            )}
          >
            <div className="mb-4 flex items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold">当前学习者</h2>
                <p className="mt-1 text-xs text-muted">
                  本地多用户：资料库共享，做题记录、掌握度和计划按学习者隔离。
                </p>
              </div>
              <span className="rounded-full bg-[#f1ece2] px-2.5 py-1 text-[10px] text-muted">
                {userId}
              </span>
            </div>
            <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
              <label className="block flex-1">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  学习者 ID
                </span>
                <input
                  className={fieldClass}
                  value={userIdDraft}
                  onChange={(event) => setUserIdDraft(event.target.value)}
                  placeholder="local-user 或 alice"
                />
                <span className="mt-1 block text-[10px] text-muted">
                  只能使用小写字母、数字、短横线；输入新 ID 即创建新学习者。
                </span>
              </label>
              <button
                type="button"
                onClick={() => void handleSwitchUser()}
                disabled={normalizeUserId(userIdDraft) === userId}
                className="inline-flex items-center justify-center gap-2 rounded-xl border border-line bg-white px-4 py-2.5 text-xs font-medium text-ink transition hover:border-[#cfc4b5] disabled:opacity-50"
              >
                <UserRound className="h-3.5 w-3.5" />
                切换学习者
              </button>
            </div>
          </section>

          <section
            className={cn(
              "rounded-2xl border border-line bg-paper p-5 sm:p-6",
              activeSection !== "connect" && "hidden",
            )}
          >
            <div className="mb-5 flex items-start justify-between gap-3">
              <div>
                <h2 className="flex items-center gap-2 text-base font-semibold">
                  <QrCode className="h-4 w-4 text-accent" />
                  用 iPad / iPhone 扫码连接
                </h2>
                <p className="mt-1 text-xs text-muted">
                  不用在平板上手输 IP。扫码后会打开 App 并自动填好后端地址。
                </p>
              </div>
            </div>

            <div className="grid gap-5 sm:grid-cols-[200px_1fr] sm:items-start">
              <div className="w-fit rounded-2xl border border-line bg-white p-3">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={connectQrUrl(connectInfo?.api_base)}
                  alt="扫码连接考公私塾后端"
                  className="h-44 w-44"
                />
              </div>

              <div className="min-w-0 text-xs leading-5 text-muted">
                <div className="text-[10px] font-medium uppercase tracking-[0.12em] text-[#8a8475]">
                  当前连接地址
                  {connectInfo?.source === "public" && (
                    <span className="ml-2 rounded-full bg-[#e1efe8] px-1.5 py-0.5 text-[9px] normal-case tracking-normal text-[#2f5d50]">
                      PUBLIC_BASE_URL
                    </span>
                  )}
                </div>
                <div className="mt-1 flex items-center gap-2">
                  <code className="min-w-0 flex-1 truncate rounded-lg border border-line bg-[#faf7f1] px-3 py-2 text-[11px] text-ink">
                    {connectInfo?.api_base ?? "正在获取 Mac 的局域网地址…"}
                  </code>
                  <button
                    type="button"
                    onClick={() => void copyConnectUrl()}
                    disabled={!connectInfo}
                    className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-line bg-white px-2.5 py-2 text-[10px] font-medium text-ink transition hover:border-[#cfc4b5] disabled:opacity-50"
                  >
                    <Copy className="h-3 w-3" />
                    {copied ? "已复制" : "复制"}
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      void fetchConnectInfo().then(setConnectInfo)
                    }
                    title="刷新局域网地址"
                    className="inline-flex shrink-0 items-center justify-center rounded-lg border border-line bg-white p-2 text-ink transition hover:border-[#cfc4b5]"
                  >
                    <RefreshCw className="h-3 w-3" />
                  </button>
                </div>

                <ol className="mt-3 list-decimal space-y-1 pl-4">
                  <li>
                    {connectInfo?.source === "public"
                      ? "当前二维码使用 PUBLIC_BASE_URL；iPad 需要能访问这个地址，例如已登录同一个 Tailscale，或通过 Cloudflare Access。"
                      : "Mac 与 iPad 连接同一个 Wi-Fi，不要用访客网络。"}
                  </li>
                  <li>
                    {connectInfo?.source === "public"
                      ? "Tailscale / 反向代理需先把该域名转发到本机 8000 端口。"
                      : "后端用 make backend-lan 启动（监听 0.0.0.0），否则平板无法访问。"}
                  </li>
                  <li>
                    iPad 打开 App → 设置 → 扫码连接；也可以直接用系统相机扫码。
                  </li>
                  <li>
                    仍连不上时，检查 macOS 防火墙是否允许 Python/uvicorn
                    接受传入连接。
                  </li>
                </ol>

                {connectInfo && connectInfo.ips.length > 1 && (
                  <div className="mt-2 text-[10px] text-[#a59d90]">
                    检测到的地址：{connectInfo.ips.join(" · ")}
                  </div>
                )}
              </div>
            </div>
          </section>

          <section
            className={cn(
              "rounded-2xl border border-line bg-paper p-5 sm:p-6",
              activeSection !== "profile" && "hidden",
            )}
          >
            <div className="mb-5 flex items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold">学习档案</h2>
                <p className="mt-1 text-xs text-muted">
                  让辅导员和督导老师知道你的目标与时间。
                </p>
              </div>
              <span className="rounded-full bg-[#f1ece2] px-2.5 py-1 text-[10px] text-muted">
                P0
              </span>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  怎么称呼你
                </span>
                <input
                  className={fieldClass}
                  value={profile.name}
                  onChange={(event) =>
                    setProfile({ ...profile, name: event.target.value })
                  }
                  placeholder="同学"
                />
              </label>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  目标考试
                </span>
                <select
                  className={fieldClass}
                  value={profile.target_exam}
                  onChange={(event) =>
                    setProfile({ ...profile, target_exam: event.target.value })
                  }
                >
                  <option value="国考">国考</option>
                  <option value="省考">省考</option>
                  <option value="事业单位">事业单位</option>
                  <option value="选调生">选调生</option>
                  <option value="其他">其他</option>
                </select>
              </label>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  考试日期
                </span>
                <input
                  type="date"
                  className={fieldClass}
                  value={profile.exam_date}
                  onChange={(event) =>
                    setProfile({ ...profile, exam_date: event.target.value })
                  }
                />
              </label>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  每天可用时间（分钟）
                </span>
                <input
                  type="number"
                  min={15}
                  max={720}
                  step={15}
                  className={fieldClass}
                  value={profile.daily_minutes}
                  onChange={(event) =>
                    setProfile({
                      ...profile,
                      daily_minutes: Number(event.target.value) || 0,
                    })
                  }
                />
              </label>
            </div>
          </section>

          <section
            className={cn(
              "rounded-2xl border border-line bg-paper p-5 sm:p-6",
              !["model", "features"].includes(activeSection) && "hidden",
            )}
          >
            <div className="mb-5 flex items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold">
                  {activeSection === "features" ? "功能模型" : "模型接入"}
                </h2>
                <p className="mt-1 text-xs text-muted">
                  {activeSection === "features"
                    ? "每个老师 / 功能可以单独指定模型、Base URL、Key 和采样参数；留空继承全局默认。"
                    : "全局默认 + 每个功能独立配置。支持任意 OpenAI 兼容 API；这里配置默认端点、专用能力与计费。"}
                </p>
              </div>
              <span className="shrink-0 whitespace-nowrap rounded-full bg-accent-soft px-2.5 py-1 text-[10px] font-medium text-accent">
                {activeSection === "features" ? "按功能分配" : "接入配置"}
              </span>
            </div>

            {bundle?.server.mock_mode && (
              <div className="mb-4 rounded-xl border border-[#d9e4e0] bg-[#eef5f2] px-3 py-2.5 text-[11px] leading-5 text-[#2f5d50]">
                当前后端以 MOCK_LLM=1 启动，对话使用本地演示模型。这里保存的模型配置会在关闭演示模式后生效。
              </div>
            )}

            {activeSection === "model" && (
              <>
            <label className="mb-4 block">
              <span className="mb-1.5 block text-xs font-medium text-ink">
                平台预设
              </span>
              <select
                className={fieldClass}
                value={
                  PROVIDER_PRESETS.find(
                    (item) => item.base === llm.api_base,
                  )?.base ?? ""
                }
                onChange={(event) => {
                  if (event.target.value) {
                    setLlm({ ...llm, api_base: event.target.value });
                  }
                }}
              >
                <option value="">自定义 / 已填写</option>
                {PROVIDER_PRESETS.map((item) => (
                  <option key={item.label} value={item.base}>
                    {item.label}
                  </option>
                ))}
              </select>
              <span className="mt-1 block text-[10px] leading-4 text-muted">
                选择后会填入默认 Base URL；也可以用下面的输入框填写任意
                OpenAI 兼容端点。
              </span>
            </label>

            {llm.api_base.includes("opencode.ai") && (
              <div className="mb-4 rounded-xl border border-[#d9e4e0] bg-[#eef5f2] px-3 py-2.5 text-[11px] leading-5 text-[#2f5d50]">
                OpenCode Go：Key 以 <code>oc_sk_</code> 开头，在{" "}
                <a
                  href="https://opencode.ai/console"
                  target="_blank"
                  rel="noreferrer"
                  className="underline"
                >
                  opencode.ai/console
                </a>{" "}
                订阅后创建。本应用会自动附带网关要求的{" "}
                <code>x-opencode-session</code> 请求头；点「默认模型」右侧的
                「获取」按钮可直接拉取 Go 模型目录。
              </div>
            )}

            <div className="grid gap-4 sm:grid-cols-2">
              <label className="block sm:col-span-2">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  默认 Base URL
                </span>
                <input
                  className={fieldClass}
                  value={llm.api_base}
                  onChange={(event) =>
                    setLlm({ ...llm, api_base: event.target.value })
                  }
                  placeholder="https://api.openai.com/v1 或你的兼容端点"
                />
              </label>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  默认 API Key
                </span>
                <input
                  type="password"
                  className={fieldClass}
                  value={llm.api_key}
                  onChange={(event) =>
                    setLlm({ ...llm, api_key: event.target.value })
                  }
                  placeholder={
                    bundle?.llm.api_key_set
                      ? "已配置，留空保持不变"
                      : "sk-..."
                  }
                  autoComplete="off"
                />
              </label>
              <div className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  默认模型
                </span>
                <ModelPicker
                  value={llm.default_model}
                  placeholder="gpt-4o-mini / deepseek-chat"
                  options={modelOptions.global ?? []}
                  loading={modelLoading === "global"}
                  onChange={(value) =>
                    setLlm({ ...llm, default_model: value })
                  }
                  onFetch={() =>
                    void handleFetchModels("global", {
                      api_base: llm.api_base,
                      api_key: llm.api_key,
                    })
                  }
                />
              </div>
            </div>

            <div
              id="feature-embedding"
              className="mt-4 grid scroll-mt-24 gap-4 sm:grid-cols-2"
            >
              <div className="block sm:col-span-2">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  Embedding 模型（资料库检索）
                </span>
                <ModelPicker
                  value={llm.embedding_model}
                  placeholder="留空使用本地哈希向量；可填 text-embedding-3-small / bge-m3"
                  options={modelOptions.embedding ?? []}
                  loading={modelLoading === "embedding"}
                  onChange={(value) =>
                    setLlm({ ...llm, embedding_model: value })
                  }
                  onFetch={() =>
                    void handleFetchModels("embedding", {
                      api_base: llm.embedding_api_base || llm.api_base,
                      api_key: llm.embedding_api_key,
                    })
                  }
                  fetchTitle="获取模型列表"
                />
              </div>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  Embedding Base URL（可选）
                </span>
                <input
                  className={fieldClass}
                  value={llm.embedding_api_base}
                  onChange={(event) =>
                    setLlm({ ...llm, embedding_api_base: event.target.value })
                  }
                  placeholder="留空沿用默认 Base URL"
                />
              </label>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  Embedding API Key（可选）
                </span>
                <input
                  type="password"
                  className={fieldClass}
                  value={llm.embedding_api_key}
                  onChange={(event) =>
                    setLlm({ ...llm, embedding_api_key: event.target.value })
                  }
                  placeholder={
                    bundle?.llm.embedding_api_key_set
                      ? "已配置，留空保持不变"
                      : "留空沿用默认 API Key"
                  }
                  autoComplete="off"
                />
              </label>
              <span className="text-[10px] leading-4 text-muted sm:col-span-2">
                留空 = 本地哈希向量（演示，无需 Key）；填写模型后可用独立端点与 Key
                调用 Embedding API。更换模型后请到资料库重新索引。
              </span>
            </div>

            <div
              id="feature-asr"
              className="mt-4 grid scroll-mt-24 gap-4 sm:grid-cols-2"
            >
              <div className="block sm:col-span-2">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  语音转写模型（语音输入 / 视频笔记）
                </span>
                <ModelPicker
                  value={llm.asr_model}
                  placeholder="whisper-1 / FunAudioLLM/SenseVoiceSmall"
                  options={modelOptions.asr ?? []}
                  loading={modelLoading === "asr"}
                  onChange={(value) => setLlm({ ...llm, asr_model: value })}
                  onFetch={() =>
                    void handleFetchModels("asr", {
                      api_base: llm.asr_api_base || llm.api_base,
                      api_key: llm.asr_api_key,
                    })
                  }
                  fetchTitle="获取模型列表"
                />
              </div>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  语音转写 Base URL（可选）
                </span>
                <input
                  className={fieldClass}
                  value={llm.asr_api_base}
                  onChange={(event) =>
                    setLlm({ ...llm, asr_api_base: event.target.value })
                  }
                  placeholder="留空沿用默认 Base URL"
                />
              </label>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  语音转写 API Key（可选）
                </span>
                <input
                  type="password"
                  className={fieldClass}
                  value={llm.asr_api_key}
                  onChange={(event) =>
                    setLlm({ ...llm, asr_api_key: event.target.value })
                  }
                  placeholder={
                    bundle?.llm.asr_api_key_set
                      ? "已配置，留空保持不变"
                      : "留空沿用默认 API Key"
                  }
                  autoComplete="off"
                />
              </label>
              <span className="text-[10px] leading-4 text-muted sm:col-span-2">
                配了 DeepSeek 官方 Key 时优先用官方 ASR；否则走这里的 OpenAI
                兼容端点（/audio/transcriptions）；都没有再退回 faster-whisper
                本地转写。
              </span>
            </div>

            <div
              id="feature-vision"
              className="mt-4 scroll-mt-24 rounded-xl border border-[#d9e4e0] bg-[#eef5f2] p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-ink">
                  多模态模型（纸卷批改 / 图片题识别）
                </span>
                <span className="rounded-full bg-white/70 px-2 py-0.5 text-[9px] text-[#2f5d50]">
                  需支持图片输入
                </span>
              </div>
              <p className="mt-1 text-[10px] leading-4 text-[#4a6b60]">
                用于纸质试卷批改和图片型 PDF 识题。DeepSeek 填 deepseek-flash 时，Base URL 和 Key 留空会自动复用 DeepSeek 官方配置；没单独填写时，有 DeepSeek 官方 Key 会自动使用 deepseek-flash。其它模型请填支持图片输入的端点。
              </p>
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                <div className="sm:col-span-2">
                  <span className="mb-1.5 block text-xs font-medium text-ink">
                    多模态模型
                  </span>
                  <ModelPicker
                    value={llm.vision_model}
                    placeholder="deepseek-flash / gpt-4o"
                    options={modelOptions.vision ?? []}
                    loading={modelLoading === "vision"}
                    onChange={(value) =>
                      setLlm({ ...llm, vision_model: value })
                    }
                    onFetch={() =>
                      void handleFetchModels("vision", {
                        api_base: llm.vision_api_base,
                        api_key: llm.vision_api_key,
                        kind: "vision",
                      })
                    }
                    fetchTitle="从多模态模型端点获取模型列表"
                  />
                </div>
                <label className="block">
                  <span className="mb-1.5 block text-xs font-medium text-ink">
                    多模态 Base URL（可选）
                  </span>
                  <input
                    className={fieldClass}
                    value={llm.vision_api_base}
                    onChange={(event) =>
                      setLlm({
                        ...llm,
                        vision_api_base: event.target.value,
                      })
                    }
                    placeholder="留空沿用默认 Base URL"
                  />
                </label>
                <label className="block">
                  <span className="mb-1.5 block text-xs font-medium text-ink">
                    多模态 API Key（可选）
                  </span>
                  <input
                    type="password"
                    className={fieldClass}
                    value={llm.vision_api_key}
                    onChange={(event) =>
                      setLlm({
                        ...llm,
                        vision_api_key: event.target.value,
                      })
                    }
                    placeholder={
                      bundle?.llm.vision_api_key_set
                        ? "已配置，留空保持不变"
                        : "留空沿用默认 API Key"
                    }
                    autoComplete="off"
                  />
                </label>
                <div className="flex justify-end sm:col-span-2">
                  <button
                    type="button"
                    onClick={() => void handleTest(undefined, "vision")}
                    disabled={testing || saving}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#bfd8cc] bg-white px-3 py-2 text-[11px] font-medium text-[#2f5d50] transition hover:border-[#9fc4b1] disabled:opacity-60"
                  >
                    {testing ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Wifi className="h-3.5 w-3.5" />
                    )}
                    测试识图
                  </button>
                </div>
              </div>
            </div>

            <div
              id="feature-deepseek"
              className="mt-4 scroll-mt-24 rounded-xl border border-line bg-[#faf7f1] p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-ink">
                  DeepSeek 官方能力（可选）
                </span>
                {bundle?.llm.deepseek_api_key_set && (
                  <span className="rounded-full bg-[#e1efe8] px-2 py-0.5 text-[10px] font-medium text-[#2f5d50]">
                    已启用
                  </span>
                )}
              </div>
              <p className="mt-1 text-[10px] leading-4 text-muted">
                用于联网搜索、网页抓取、扫描 PDF OCR、官方 ASR，以及图片识别的视觉兜底；不影响上面的聊天模型。
                官方地址是 https://api.deepseek.com，接口为 /v1/tools/*。
              </p>
              <div className="mt-3 grid gap-4 sm:grid-cols-2">
                <label className="block">
                  <span className="mb-1.5 block text-xs font-medium text-ink">
                    DeepSeek Base URL
                  </span>
                  <input
                    className={fieldClass}
                    value={llm.deepseek_api_base}
                    onChange={(event) =>
                      setLlm({
                        ...llm,
                        deepseek_api_base: event.target.value,
                      })
                    }
                    placeholder="https://api.deepseek.com"
                  />
                </label>
                <label className="block">
                  <span className="mb-1.5 block text-xs font-medium text-ink">
                    DeepSeek API Key
                  </span>
                  <input
                    type="password"
                    className={fieldClass}
                    value={llm.deepseek_api_key}
                    onChange={(event) =>
                      setLlm({ ...llm, deepseek_api_key: event.target.value })
                    }
                    placeholder={
                      bundle?.llm.deepseek_api_key_set
                        ? "已配置，留空保持不变"
                        : "sk-..."
                    }
                    autoComplete="off"
                  />
                </label>
              </div>
            </div>

            <div
              id="feature-dsh"
              className="mt-4 scroll-mt-24 rounded-xl border border-[#d8c39a] bg-[#fffaf0] p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-ink">
                  DeepSeek Harness（DSH）模型接入
                </span>
                <span
                  className={cn(
                    "rounded-full px-2 py-0.5 text-[9px] font-medium",
                    dshOpenCode
                      ? "bg-[#e1efe8] text-[#2f5d50]"
                      : dshBase || dshKeySet
                        ? "bg-[#fff4dd] text-[#8a6a24]"
                        : "bg-[#f0ebe1] text-[#6b6459]",
                  )}
                >
                  {dshOpenCode
                    ? "OpenCode Go"
                    : dshBase || dshKeySet
                      ? "独立配置"
                      : "沿用 DeepSeek 官方"}
                </span>
              </div>
              <p className="mt-1 text-[10px] leading-4 text-[#6b6459]">
                手动 @ 的兜底 Agent 和阶段报告解读单独使用的 LLM API。Base URL
                留空时沿用 DeepSeek 官方能力；选择 OpenCode Go 预设并填写{" "}
                <code>oc_sk_</code> Key 后，DSH 会通过 OpenCode Go 的 OpenAI
                兼容网关调用模型，并自动附带 <code>x-opencode-session</code>{" "}
                请求头。其它自定义地址按 Anthropic Messages 兼容端点处理。
              </p>
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                <label className="block sm:col-span-2">
                  <span className="mb-1.5 block text-xs font-medium text-ink">
                    DSH 平台预设
                  </span>
                  <select
                    className={fieldClass}
                    value={
                      DSH_PRESETS.find(
                        (item) => item.base === llm.dsh_api_base,
                      )?.base ?? ""
                    }
                    onChange={(event) =>
                      setLlm({ ...llm, dsh_api_base: event.target.value })
                    }
                  >
                    {DSH_PRESETS.map((item) => (
                      <option key={item.label} value={item.base}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1.5 block text-xs font-medium text-ink">
                    DSH Base URL
                  </span>
                  <input
                    className={fieldClass}
                    value={llm.dsh_api_base}
                    onChange={(event) =>
                      setLlm({ ...llm, dsh_api_base: event.target.value })
                    }
                    placeholder="留空沿用 DeepSeek 官方；OpenCode Go 填 https://opencode.ai/inference/go/openai/v1"
                  />
                </label>
                <label className="block">
                  <span className="mb-1.5 block text-xs font-medium text-ink">
                    DSH API Key
                  </span>
                  <input
                    type="password"
                    className={fieldClass}
                    value={llm.dsh_api_key}
                    onChange={(event) =>
                      setLlm({ ...llm, dsh_api_key: event.target.value })
                    }
                    placeholder={
                      bundle?.llm.dsh_api_key_set
                        ? "已配置，留空保持不变；切换平台请重新填写"
                        : dshOpenCode
                          ? sharedOpenCodeKey
                            ? "留空沿用全局 OpenCode Go Key"
                            : "填写 OpenCode Go API Key（oc_sk_...）"
                          : "DeepSeek 官方 sk-... / OpenCode Go oc_sk_..."
                    }
                    autoComplete="off"
                  />
                </label>
                <div className="block sm:col-span-2">
                  <span className="mb-1.5 block text-xs font-medium text-ink">
                    DSH 模型
                  </span>
                  <ModelPicker
                    value={llm.dsh_model}
                    placeholder="deepseek-flash / deepseek-v4.1-flash"
                    options={modelOptions.dsh ?? []}
                    loading={modelLoading === "dsh"}
                    onChange={(value) => setLlm({ ...llm, dsh_model: value })}
                    onFetch={() =>
                      void handleFetchModels("dsh", {
                        api_base: llm.dsh_api_base,
                        api_key: llm.dsh_api_key,
                        kind: "dsh",
                      })
                    }
                    fetchTitle="获取 DSH 模型列表（OpenCode Go 会读取 Go 模型目录）"
                  />
                </div>
              </div>
              {dshOpenCode && (
                <div className="mt-3 rounded-xl border border-[#d9e4e0] bg-[#eef5f2] px-3 py-2.5 text-[11px] leading-5 text-[#2f5d50]">
                  OpenCode Go：Key 以 <code>oc_sk_</code> 开头，在{" "}
                  <a
                    href="https://opencode.ai/console"
                    target="_blank"
                    rel="noreferrer"
                    className="underline"
                  >
                    opencode.ai/console
                  </a>{" "}
                  订阅后创建。点 DSH 模型右侧的「获取」可直接拉取 Go
                  模型目录（如 deepseek-v4.1-flash）。
                </div>
              )}
              <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                <span className="text-[10px] text-muted">
                  当前生效：{llm.dsh_model.trim() || "deepseek-flash"}
                  {" · "}
                  {dshBase
                    ? dshOpenCode
                      ? "OpenCode Go"
                      : "独立端点"
                    : "沿用 DeepSeek 官方"}
                  {" · "}
                  {dshKeySet
                    ? "DSH 独立 Key"
                    : dshOpenCode && sharedOpenCodeKey
                      ? "沿用全局 OpenCode Key"
                      : dshOpenCode
                        ? "需填写 DSH Key"
                        : deepseekReady
                          ? "沿用 DeepSeek 官方 Key"
                          : "需填写 Key"}
                </span>
                <button
                  type="button"
                  onClick={() => void handleTest(undefined, "dsh")}
                  disabled={testing || saving}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#d8c39a] bg-white px-3 py-2 text-[11px] font-medium text-[#8a6a24] transition hover:border-[#bfa77a] disabled:opacity-60"
                >
                  {testing ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Wifi className="h-3.5 w-3.5" />
                  )}
                  测试 DSH
                </button>
              </div>
            </div>

            <div className="mt-4 grid gap-3 rounded-xl border border-line bg-[#faf7f1] p-4 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  输入价 / 百万 token
                </span>
                <input
                  type="number"
                  min={0}
                  step={0.01}
                  className={fieldClass}
                  value={llm.input_price_per_m}
                  onChange={(event) =>
                    setLlm({
                      ...llm,
                      input_price_per_m: Number(event.target.value) || 0,
                    })
                  }
                />
              </label>
              <label className="block">
                <span className="mb-1.5 block text-xs font-medium text-ink">
                  输出价 / 百万 token
                </span>
                <input
                  type="number"
                  min={0}
                  step={0.01}
                  className={fieldClass}
                  value={llm.output_price_per_m}
                  onChange={(event) =>
                    setLlm({
                      ...llm,
                      output_price_per_m: Number(event.target.value) || 0,
                    })
                  }
                />
              </label>
              <span className="text-[10px] leading-4 text-muted sm:col-span-2">
                用于看板的成本估算；填 0 时只统计 token，不计算金额。
              </span>
            </div>
              </>
            )}

            {activeSection === "features" && (
              <>
                <ModelUsageOverview
                  llm={llm}
                  bundle={bundle}
                  onNavigate={navigateToFeature}
                />
                <div className="rounded-xl border border-line bg-[#faf7f1] p-4">
                  <div className="space-y-3">
                {ROLE_OPTIONS.map((role, index) => {
                  const config = llm.roles[role.key] ?? emptyRole;
                  const expanded = Boolean(expandedRoles[role.key]);
                  const overridden = Boolean(
                    config.api_base ||
                      config.api_key ||
                      config.api_key_set ||
                      config.max_tokens ||
                      config.top_p ||
                      config.temperature !== 0.3,
                  );
                  // 角色没单独配端点时，直接复用全局拉到的模型列表，
                  // 不必每个角色再点一次「获取」
                  const roleOptions =
                    modelOptions[role.key] ??
                    (config.api_base.trim()
                      ? []
                      : (modelOptions.global ?? []));
                  const groupTitle =
                    ROLE_GROUPS.find((group) =>
                      group.keys.includes(role.key),
                    )?.title ?? "";
                  const firstOfGroup =
                    index === 0 ||
                    ROLE_OPTIONS[index - 1].group !== role.group;
                  return (
                    <div key={role.key} className="space-y-1.5">
                      {firstOfGroup && (
                        <div className="pt-1 text-[10px] font-semibold text-[#8a6a24]">
                          {groupTitle}
                        </div>
                      )}
                      <div
                        id={`feature-${role.key}`}
                        className="scroll-mt-24 rounded-xl border border-line bg-white p-3"
                      >
                      <div className="flex flex-wrap items-end gap-2">
                        <div className="min-w-0 flex-1">
                          <div className="mb-1 flex items-center justify-between gap-2 text-[11px] text-muted">
                            <span className="flex items-center gap-1.5 font-medium text-ink">
                              {role.label}
                              <span
                                className={cn(
                                  "rounded-full px-1.5 py-0.5 text-[9px] font-medium",
                                  config.model.trim()
                                    ? "bg-[#fff4dd] text-[#8a6a24]"
                                    : "bg-[#f0ebe1] text-[#6b6459]",
                                )}
                              >
                                {config.model.trim()
                                  ? config.model.trim() ===
                                    llm.default_model.trim()
                                    ? "指定"
                                    : "独立"
                                  : "继承"}
                              </span>
                            </span>
                            <span className="text-right">{role.hint}</span>
                          </div>
                          <ModelPicker
                            value={config.model}
                            placeholder="留空则使用默认模型"
                            options={roleOptions}
                            loading={modelLoading === role.key}
                            onChange={(value) =>
                              updateRole(role.key, { model: value })
                            }
                            onFetch={() =>
                              void handleFetchModels(role.key, {
                                api_base: config.api_base,
                                api_key: config.api_key,
                                role: role.key,
                              })
                            }
                            fetchTitle={`获取 ${role.label} 的模型列表`}
                          />
                          <div className="mt-1 flex flex-wrap gap-x-2 text-[10px] text-muted">
                            <span>
                              当前生效：
                              {config.model.trim() ||
                                llm.default_model.trim() ||
                                "未配置"}
                            </span>
                            <span>
                              · {config.api_base.trim() ? "独立端点" : "全局端点"}
                            </span>
                            <span>
                              ·{" "}
                              {config.api_key_set || config.api_key
                                ? "独立 Key"
                                : "全局 Key"}
                            </span>
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedRoles((prev) => ({
                              ...prev,
                              [role.key]: !prev[role.key],
                            }))
                          }
                          className="inline-flex h-[42px] items-center gap-1 rounded-xl border border-line bg-white px-3 text-[11px] font-medium text-ink transition hover:border-[#cfc4b5]"
                        >
                          <SlidersHorizontal className="h-3.5 w-3.5" />
                          {expanded ? "收起" : "高级"}
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleTest(role.key)}
                          disabled={testing || saving}
                          title={`测试 ${role.label}`}
                          className="inline-flex h-[42px] items-center gap-1 rounded-xl border border-line bg-white px-3 text-[11px] font-medium text-ink transition hover:border-[#cfc4b5] disabled:opacity-60"
                        >
                          {testingRole === role.key ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Wifi className="h-3.5 w-3.5" />
                          )}
                          测试
                        </button>
                      </div>

                      {overridden && !expanded && (
                        <div className="mt-2 text-[10px] text-[#8a6a24]">
                          已单独配置
                          {config.api_base ? " · 独立端点" : ""}
                          {config.api_key_set || config.api_key
                            ? " · 独立 Key"
                            : ""}
                          {config.max_tokens
                            ? ` · max_tokens ${config.max_tokens}`
                            : ""}
                          {config.top_p
                            ? ` · top_p ${config.top_p}`
                            : ""}
                        </div>
                      )}

                      {expanded && (
                        <div className="mt-3 grid gap-3 border-t border-line pt-3 sm:grid-cols-2">
                          <label className="block">
                            <span className="mb-1 block text-[10px] text-muted">
                              temperature
                            </span>
                            <input
                              type="number"
                              min={0}
                              max={2}
                              step={0.1}
                              className={fieldClass}
                              value={config.temperature}
                              onChange={(event) =>
                                updateRole(role.key, {
                                  temperature: Number(event.target.value) || 0,
                                })
                              }
                            />
                          </label>
                          <label className="block">
                            <span className="mb-1 block text-[10px] text-muted">
                              max_tokens（0 = 不限制）
                            </span>
                            <input
                              type="number"
                              min={0}
                              step={64}
                              className={fieldClass}
                              value={config.max_tokens}
                              onChange={(event) =>
                                updateRole(role.key, {
                                  max_tokens: Number(event.target.value) || 0,
                                })
                              }
                            />
                          </label>
                          <label className="block">
                            <span className="mb-1 block text-[10px] text-muted">
                              top_p（0 = 使用供应商默认）
                            </span>
                            <input
                              type="number"
                              min={0}
                              max={1}
                              step={0.05}
                              className={fieldClass}
                              value={config.top_p}
                              onChange={(event) =>
                                updateRole(role.key, {
                                  top_p: Number(event.target.value) || 0,
                                })
                              }
                            />
                          </label>
                          <label className="block">
                            <span className="mb-1 block text-[10px] text-muted">
                              Base URL
                            </span>
                            <input
                              className={fieldClass}
                              value={config.api_base}
                              onChange={(event) =>
                                updateRole(role.key, {
                                  api_base: event.target.value,
                                })
                              }
                              placeholder="留空沿用全局 Base URL"
                            />
                          </label>
                          <label className="block sm:col-span-2">
                            <span className="mb-1 flex items-center justify-between gap-2 text-[10px] text-muted">
                              <span>API Key</span>
                              {config.api_key_set && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    updateRole(role.key, {
                                      api_key: "",
                                      clear_api_key: true,
                                    })
                                  }
                                  className="text-[10px] font-medium text-[#a33a2a] hover:underline"
                                >
                                  清除独立 Key
                                </button>
                              )}
                            </span>
                            <input
                              type="password"
                              className={fieldClass}
                              value={config.api_key}
                              onChange={(event) =>
                                updateRole(role.key, {
                                  api_key: event.target.value,
                                  clear_api_key: false,
                                })
                              }
                              placeholder={
                                config.api_key_set
                                  ? "已配置，留空保持不变"
                                  : "留空沿用全局 API Key"
                              }
                              autoComplete="off"
                            />
                          </label>
                        </div>
                      )}
                      </div>
                    </div>
                  );
                })}
                  </div>
                </div>
              </>
            )}

            <div className="mt-4 flex items-start gap-2 rounded-xl bg-[#f1ece2] px-3 py-2.5 text-[11px] leading-5 text-[#6f685b]">
              <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              API Key 会加密存储在本地数据库；接口只返回脱敏值。留空表示不修改已有
              Key。
            </div>
          </section>

          <section
            className={cn(
              "rounded-2xl border border-line bg-paper p-5 text-xs text-muted sm:p-6",
              activeSection !== "connect" && "hidden",
            )}
          >
            <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
              <span>数据库：{bundle?.server.database ?? "unknown"}</span>
              <span>版本：{bundle?.server.app_version ?? "0.1.0"}</span>
              <span>
                LLM：{bundle?.server.llm_configured ? "已配置" : "未配置"}
              </span>
            </div>
          </section>

          {(activeSection === "profile" ||
            activeSection === "model" ||
            activeSection === "features") && (
            <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-line bg-paper px-4 py-3">
              {activeSection === "model" && (
                <button
                  type="button"
                  onClick={() => void handleTest()}
                  disabled={testing || saving}
                  className="inline-flex items-center gap-2 rounded-xl border border-line bg-white px-4 py-2.5 text-xs font-medium text-ink transition hover:border-[#cfc4b5] disabled:opacity-60"
                >
                  {testing ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Wifi className="h-3.5 w-3.5" />
                  )}
                  测试连接
                </button>
              )}
              <button
                type="button"
                onClick={() => void handleSave()}
                disabled={saving || testing}
                className="inline-flex items-center gap-2 rounded-xl bg-ink px-4 py-2.5 text-xs font-medium text-white transition hover:opacity-90 disabled:opacity-60"
              >
                {saving ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Save className="h-3.5 w-3.5" />
                )}
                保存设置
              </button>
              {bundle?.server.mock_mode && (
                <span className="rounded-full bg-[#e1efe8] px-2.5 py-1 text-[10px] font-medium text-[#2f5d50]">
                  当前：本地演示模式
                </span>
              )}
              <span className="text-[10px] text-muted">
                学习档案与模型配置会一起保存。
              </span>
            </div>
          )}
          </div>
        </div>
      </main>

      {notice && (
        <div
          role="status"
          className={cn(
            "fixed inset-x-4 bottom-5 z-[60] mx-auto flex max-w-md items-start gap-2.5 rounded-2xl border px-4 py-3 text-sm shadow-xl backdrop-blur md:left-auto md:right-6 md:mx-0",
            notice.kind === "success" &&
              "border-emerald-200 bg-emerald-50/95 text-emerald-800",
            notice.kind === "error" &&
              "border-red-200 bg-red-50/95 text-red-800",
            notice.kind === "info" &&
              "border-[#f0d9a8] bg-[#fffaf0]/95 text-[#8a6a24]",
          )}
        >
          {notice.kind === "success" ? (
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
          ) : notice.kind === "error" ? (
            <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
          ) : (
            <Info className="mt-0.5 h-4 w-4 shrink-0" />
          )}
          <span className="flex-1 leading-6">{notice.text}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            aria-label="关闭提示"
            className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md opacity-60 transition hover:bg-black/5 hover:opacity-100"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
    </div>
  );
}
