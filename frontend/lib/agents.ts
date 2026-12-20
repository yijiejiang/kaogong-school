export type AgentMeta = {
  name: string;
  short: string;
  description: string;
  avatarClass: string;
  dotClass: string;
  available: boolean;
};

export const AGENTS: Record<string, AgentMeta> = {
  deepseek_harness: {
    name: "DeepSeek Harness",
    short: "D",
    description: "按需协助处理复杂问题",
    avatarClass: "bg-[#e5e8f7] text-[#3f4c8a]",
    dotClass: "bg-[#5262a4]",
    available: true,
  },
  counselor: {
    name: "辅导员",
    short: "辅",
    description: "总入口 · 答疑与分诊",
    avatarClass: "bg-[#f4e3dc] text-[#9c3d2a]",
    dotClass: "bg-[#b5462f]",
    available: true,
  },
  supervisor: {
    name: "学习督导",
    short: "督",
    description: "学情 · 计划 · 进度",
    avatarClass: "bg-[#e1efe8] text-[#2f5d50]",
    dotClass: "bg-[#3f7a66]",
    available: true,
  },
  examiner: {
    name: "出卷老师",
    short: "卷",
    description: "组卷 · 命题 · 模拟考",
    avatarClass: "bg-[#e5e8f7] text-[#3f4c8a]",
    dotClass: "bg-[#5262a4]",
    available: true,
  },
  collector: {
    name: "资料搜集",
    short: "采",
    description: "搜资料 · 收视频 · 导入文件",
    avatarClass: "bg-[#f2ead6] text-[#8a6a24]",
    dotClass: "bg-[#b08a33]",
    available: true,
  },
  organizer: {
    name: "资料整理",
    short: "整",
    description: "清洗 · 分块 · 向量入库",
    avatarClass: "bg-[#e8e6df] text-[#5f5a4d]",
    dotClass: "bg-[#8a8475]",
    available: true,
  },
  // 合并前的历史消息作者，保留映射避免旧对话显示成辅导员
  knowledge: {
    name: "答疑老师",
    short: "答",
    description: "知识树 · 技能卡片",
    avatarClass: "bg-[#e6edf5] text-[#3f5f7f]",
    dotClass: "bg-[#5b7fa6]",
    available: false,
  },
  grader: {
    name: "改卷老师",
    short: "改",
    description: "成绩 · 错题分布 · 水平变化",
    avatarClass: "bg-[#f3e6e9] text-[#8a3f52]",
    dotClass: "bg-[#a95a6d]",
    available: true,
  },
  tutor: {
    name: "答疑老师",
    short: "答",
    description: "讲题 · 方法 · 技能地图",
    avatarClass: "bg-[#e3f0ea] text-[#256b52]",
    dotClass: "bg-[#3f8f6c]",
    available: true,
  },
  user: {
    name: "我",
    short: "我",
    description: "",
    avatarClass: "bg-[#1f2328] text-white",
    dotClass: "bg-[#1f2328]",
    available: true,
  },
  system: {
    name: "系统",
    short: "·",
    description: "",
    avatarClass: "bg-[#ece8df] text-[#6b7280]",
    dotClass: "bg-[#9ca3af]",
    available: true,
  },
};

export type RoleOption = {
  key: string;
  label: string;
  hint: string;
  group: "chat" | "exam" | "material";
  kind: "agent" | "feature";
};

export const ROLE_OPTIONS: RoleOption[] = [
  {
    key: "counselor",
    label: "辅导员",
    hint: "对话总入口 · 分诊",
    group: "chat",
    kind: "agent",
  },
  {
    key: "tutor",
    label: "答疑老师",
    hint: "讲题 · 技能 · 知识保存",
    group: "chat",
    kind: "agent",
  },
  {
    key: "supervisor",
    label: "学习督导",
    hint: "学情 · 计划 · 周报",
    group: "chat",
    kind: "agent",
  },
  {
    key: "examiner",
    label: "出卷老师",
    hint: "组卷 · 命题 · 模拟考",
    group: "exam",
    kind: "agent",
  },
  {
    key: "web_exam",
    label: "AI 网上选题",
    hint: "联网搜题 · 摘录成卷",
    group: "exam",
    kind: "feature",
  },
  {
    key: "grader",
    label: "改卷老师",
    hint: "判分 · 错题 · 掌握度",
    group: "exam",
    kind: "agent",
  },
  {
    key: "collector",
    label: "资料搜集",
    hint: "搜资料 · 导入网页/视频",
    group: "material",
    kind: "agent",
  },
  {
    key: "organizer",
    label: "资料整理",
    hint: "解析 · 分块 · 入库",
    group: "material",
    kind: "agent",
  },
  {
    key: "knowledge",
    label: "知识点整理",
    hint: "知识抽取 · 技能地图",
    group: "material",
    kind: "feature",
  },
  {
    key: "question",
    label: "题目抽取",
    hint: "PDF/网页 → 题库",
    group: "material",
    kind: "feature",
  },
  {
    key: "video",
    label: "视频笔记",
    hint: "视频逐页总结",
    group: "material",
    kind: "feature",
  },
  {
    key: "deck",
    label: "知识演示",
    hint: "知识点 → 富媒体演示",
    group: "material",
    kind: "feature",
  },
];

export const AGENT_ROLE_OPTIONS = ROLE_OPTIONS.filter(
  (role) => role.kind === "agent",
);

export function agentMeta(author: string): AgentMeta {
  return AGENTS[author] ?? AGENTS.counselor;
}

export function quoteAuthorName(author: string): string {
  if (!author) return "之前的回答";
  if (author === "user") return "我";
  return AGENTS[author]?.name ?? author;
}
