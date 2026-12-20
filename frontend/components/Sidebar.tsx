"use client";

import {
  Archive,
  ArchiveRestore,
  BarChart3,
  Check,
  ChevronDown,
  FileText,
  Library,
  Map as MapIcon,
  MessageSquare,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Pin,
  PinOff,
  Plus,
  ScanLine,
  Settings,
  ListChecks,
  Sparkles,
  Wallet,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import type { SessionSummary, SettingsBundle } from "@/lib/types";
import { cn, formatRelative } from "@/lib/utils";

type SidebarProps = {
  sessions: SessionSummary[];
  activeSessionId: string | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onTogglePin: (id: string, pinned: boolean) => void;
  onToggleArchive: (id: string, archived: boolean) => void;
  onRename: (id: string, title: string) => void;
  settings: SettingsBundle | null;
  open: boolean;
  onClose: () => void;
  compact?: boolean;
  persistent?: boolean;
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
};

export function Sidebar({
  sessions,
  activeSessionId,
  onSelect,
  onNew,
  onTogglePin,
  onToggleArchive,
  onRename,
  settings,
  open,
  onClose,
  compact = false,
  persistent = false,
  collapsed = false,
  onToggleCollapsed,
}: SidebarProps) {
  const profile = settings?.profile;
  const pathname = usePathname();
  const [menuId, setMenuId] = useState<string | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const archivedRef = useRef<HTMLDivElement | null>(null);

  const navItems = [
    { href: "/", label: "对话", icon: <MessageSquare className="h-4 w-4" /> },
    { href: "/exams", label: "考试中心", icon: <FileText className="h-4 w-4" /> },
    { href: "/paper", label: "纸质批改", icon: <ScanLine className="h-4 w-4" /> },
    { href: "/library", label: "资料库", icon: <Library className="h-4 w-4" /> },
    { href: "/questions", label: "题库", icon: <ListChecks className="h-4 w-4" /> },
    { href: "/knowledge", label: "知识挖掘", icon: <Sparkles className="h-4 w-4" /> },
    { href: "/skills", label: "技能地图", icon: <MapIcon className="h-4 w-4" /> },
    { href: "/dashboard", label: "学情看板", icon: <BarChart3 className="h-4 w-4" /> },
    { href: "/cost", label: "费用", icon: <Wallet className="h-4 w-4" /> },
    { href: "/settings", label: "设置", icon: <Settings className="h-4 w-4" /> },
  ];
  const isNavActive = (href: string) =>
    href === "/"
      ? pathname === "/"
      : pathname === href || pathname.startsWith(`${href}/`);

  useEffect(() => {
    if (showArchived) {
      archivedRef.current?.scrollIntoView({
        block: "nearest",
        behavior: "smooth",
      });
    }
  }, [showArchived]);

  const activeSessions = sessions.filter((session) => !session.archived);
  const archivedSessions = sessions.filter((session) => session.archived);

  const rowProps = {
    activeSessionId,
    menuId,
    onMenu: setMenuId,
    onSelect: (id: string) => {
      setMenuId(null);
      onSelect(id);
    },
    onTogglePin,
    onToggleArchive,
    onRename,
  };

  return (
    <>
      {open && (
        <div
          className={cn(
            "inset-0 z-30 bg-black/25 backdrop-blur-[1px]",
            compact ? "absolute" : "fixed lg:hidden",
          )}
          onClick={onClose}
        />
      )}

      <aside
        className={cn(
          "inset-y-0 left-0 z-40 flex w-72 shrink-0 flex-col border-r border-line bg-[var(--sidebar)] transition-[width,transform] duration-200",
          collapsed && "lg:w-16",
          persistent
            ? "fixed lg:visible lg:translate-x-0"
            : compact
              ? "absolute max-w-[88%]"
              : "fixed lg:visible lg:static lg:z-auto lg:translate-x-0",
          open ? "translate-x-0" : "invisible -translate-x-full",
        )}
      >
        <div
          className={cn(
            "flex items-start justify-between px-4 pb-3 pt-5",
            collapsed && "lg:flex-col lg:items-center lg:gap-2 lg:px-2",
          )}
        >
          <div
            className={cn(
              "flex items-center gap-3",
              collapsed && "lg:justify-center",
            )}
          >
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-accent text-lg font-semibold text-white shadow-sm">
              公
            </div>
            <div className={cn(collapsed && "lg:hidden")}>
              <div className="text-sm font-semibold tracking-wide text-ink">
                考公私塾
              </div>
              <div className="text-[9px] uppercase tracking-[0.2em] text-muted">
                Personal Academy
              </div>
            </div>
          </div>
          <div className="flex items-center gap-1">
            {onToggleCollapsed && !compact && (
              <button
                type="button"
                onClick={onToggleCollapsed}
                title={collapsed ? "展开侧边栏" : "折叠侧边栏"}
                aria-label={collapsed ? "展开侧边栏" : "折叠侧边栏"}
                aria-expanded={!collapsed}
                className="hidden h-8 w-8 items-center justify-center rounded-lg text-[#8a8475] transition hover:bg-[#e7e1d6] lg:flex"
              >
                {collapsed ? (
                  <PanelLeftOpen className="h-4 w-4" />
                ) : (
                  <PanelLeftClose className="h-4 w-4" />
                )}
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className={cn(
                "flex h-8 w-8 items-center justify-center rounded-lg text-[#8a8475] hover:bg-[#e7e1d6]",
                !compact && "lg:hidden",
              )}
              aria-label="关闭会话列表"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className={cn("px-3", collapsed && "lg:px-2")}>
          <button
            type="button"
            onClick={onNew}
            title="新对话"
            aria-label="新对话"
            className={cn(
              "flex w-full items-center justify-center gap-2 rounded-xl bg-ink px-3 py-2.5 text-xs font-medium text-white transition hover:opacity-90",
              collapsed && "lg:px-0",
            )}
          >
            <Plus className="h-3.5 w-3.5" />
            <span className={cn(collapsed && "lg:hidden")}>新对话</span>
          </button>
        </div>

        <nav
          className={cn(
            "mt-5 space-y-1 px-3",
            compact && "hidden",
            collapsed && "lg:px-2",
          )}
        >
          {navItems.map((item) => {
            const active = isNavActive(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-label={item.label}
                title={collapsed ? item.label : undefined}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium transition",
                  collapsed && "lg:justify-center lg:px-0",
                  active
                    ? "bg-paper text-ink shadow-sm"
                    : "text-[#5f5a4d] hover:bg-[#e7e1d6]",
                )}
              >
                {item.icon}
                <span className={cn(collapsed && "lg:hidden")}>
                  {item.label}
                </span>
              </Link>
            );
          })}
        </nav>

        <div
          className={cn(
            "mt-6 flex items-center justify-between px-4",
            collapsed && "lg:hidden",
          )}
        >
          <span className="text-[10px] font-semibold uppercase tracking-[0.16em] text-[#8a8475]">
            最近对话
          </span>
          <span className="text-[10px] text-[#a59d90]">
            {activeSessions.length}
          </span>
        </div>

        <div
          className={cn(
            "scrollbar-thin mt-2 flex-1 overflow-y-auto px-3 pb-3",
            collapsed && "lg:hidden",
          )}
        >
          {activeSessions.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[#d8d0c4] px-3 py-4 text-xs leading-5 text-[#8a8475]">
              {sessions.length === 0
                ? "还没有对话。问辅导员一个问题，从这里开始。"
                : "没有进行中的对话，归档的在下面。"}
            </div>
          ) : (
            activeSessions.map((session) => (
              <SessionRow key={session.id} session={session} {...rowProps} />
            ))
          )}

          {archivedSessions.length > 0 && (
            <div
              ref={archivedRef}
              className="mt-2 border-t border-[#e2dbcf] pt-2"
            >
              <button
                type="button"
                onClick={() => setShowArchived((prev) => !prev)}
                className="flex w-full items-center gap-1.5 rounded-lg px-3 py-2 text-[10px] text-[#8a8475] transition hover:bg-[#e7e1d6]"
              >
                <Archive className="h-3 w-3" />
                已归档 {archivedSessions.length}
                <ChevronDown
                  className={cn(
                    "ml-auto h-3 w-3 transition",
                    showArchived && "rotate-180",
                  )}
                />
              </button>
              {showArchived &&
                archivedSessions.map((session) => (
                  <SessionRow
                    key={session.id}
                    session={session}
                    {...rowProps}
                  />
                ))}
            </div>
          )}
        </div>

        <div
          className={cn(
            "border-t border-[#ddd6c8] p-3",
            compact && "hidden",
            collapsed && "lg:hidden",
          )}
        >
          <Link
            href="/settings"
            className="flex items-center gap-3 rounded-xl px-2 py-2 transition hover:bg-[#e7e1d6]"
          >
            <div className="flex h-8 w-8 items-center justify-center rounded-full bg-[#e1d9ca] text-xs font-semibold text-[#5f5a4d]">
              {profile?.name?.slice(0, 1) || "同"}
            </div>
            <div className="min-w-0 flex-1">
              <div className="truncate text-xs font-medium text-ink">
                {profile?.name || "同学"}
              </div>
              <div className="truncate text-[10px] text-muted">
                {profile?.target_exam || "国考"} · {profile?.daily_minutes || 120}{" "}
                分钟/天
              </div>
            </div>
            <Settings className="h-3.5 w-3.5 text-[#a59d90]" />
          </Link>
        </div>
      </aside>
    </>
  );
}

function SessionRow({
  session,
  activeSessionId,
  menuId,
  onMenu,
  onSelect,
  onTogglePin,
  onToggleArchive,
  onRename,
}: {
  session: SessionSummary;
  activeSessionId: string | null;
  menuId: string | null;
  onMenu: (id: string | null) => void;
  onSelect: (id: string) => void;
  onTogglePin: (id: string, pinned: boolean) => void;
  onToggleArchive: (id: string, archived: boolean) => void;
  onRename: (id: string, title: string) => void;
}) {
  const active = session.id === activeSessionId;
  const open = menuId === session.id;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(session.title || "");

  const startRename = () => {
    setDraft(session.title || "");
    setEditing(true);
    onMenu(null);
  };

  const commitRename = () => {
    const next = draft.trim().slice(0, 255);
    if (next && next !== (session.title || "")) {
      onRename(session.id, next);
    }
    setEditing(false);
  };

  if (editing) {
    return (
      <div className="group relative mb-1">
        <div className="flex items-center gap-1 rounded-lg bg-paper px-2 py-1.5 shadow-sm">
          <input
            autoFocus
            value={draft}
            maxLength={255}
            aria-label="会话标题"
            placeholder="会话标题"
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                commitRename();
              } else if (event.key === "Escape") {
                setEditing(false);
                setDraft(session.title || "");
              }
            }}
            className="h-7 min-w-0 flex-1 rounded border border-line bg-white px-2 text-xs outline-none focus:border-ink"
          />
          <button
            type="button"
            onClick={commitRename}
            aria-label="保存标题"
            title="保存标题"
            className="rounded p-1 text-[#2f5d50] hover:bg-[#eef7f2]"
          >
            <Check className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => {
              setEditing(false);
              setDraft(session.title || "");
            }}
            aria-label="取消重命名"
            title="取消"
            className="rounded p-1 text-[#8a8475] hover:bg-[#e7e1d6]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="group relative mb-1">
      <button
        type="button"
        onClick={() => onSelect(session.id)}
        className={cn(
          "flex w-full items-start gap-2 rounded-lg px-3 py-2 pr-8 text-left transition",
          active ? "bg-paper shadow-sm" : "hover:bg-[#e7e1d6]",
        )}
      >
        {session.pinned ? (
          <Pin
            className={cn(
              "mt-0.5 h-3.5 w-3.5 shrink-0",
              active ? "text-accent" : "text-[#b08244]",
            )}
          />
        ) : (
          <MessageSquare
            className={cn(
              "mt-0.5 h-3.5 w-3.5 shrink-0",
              active ? "text-accent" : "text-[#a59d90]",
            )}
          />
        )}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-xs font-medium text-ink">
            {session.title || "新会话"}
          </span>
          <span className="mt-0.5 block text-[10px] text-[#8a8475]">
            {formatRelative(session.updated_at) || "刚刚"}
          </span>
        </span>
      </button>

      <button
        type="button"
        aria-label="会话操作"
        onClick={(event) => {
          event.stopPropagation();
          onMenu(open ? null : session.id);
        }}
        className="absolute right-1 top-1.5 flex h-6 w-6 items-center justify-center rounded-md text-[#a59d90] transition hover:bg-[#e7e1d6] hover:text-ink lg:opacity-0 lg:group-hover:opacity-100"
      >
        <MoreHorizontal className="h-3.5 w-3.5" />
      </button>

      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => onMenu(null)} />
          <div className="absolute right-1 top-8 z-20 w-28 overflow-hidden rounded-lg border border-line bg-paper py-1 shadow-xl">
            <button
              type="button"
              onClick={startRename}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[11px] text-[#5f5a4d] transition hover:bg-[#f3eee4]"
            >
              <Pencil className="h-3 w-3" />
              重命名
            </button>
            {!session.archived && (
              <button
                type="button"
                onClick={() => {
                  onTogglePin(session.id, !session.pinned);
                  onMenu(null);
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[11px] text-[#5f5a4d] transition hover:bg-[#f3eee4]"
              >
                {session.pinned ? (
                  <PinOff className="h-3 w-3" />
                ) : (
                  <Pin className="h-3 w-3" />
                )}
                {session.pinned ? "取消置顶" : "置顶"}
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                onToggleArchive(session.id, !session.archived);
                onMenu(null);
              }}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[11px] text-[#5f5a4d] transition hover:bg-[#f3eee4]"
            >
              {session.archived ? (
                <ArchiveRestore className="h-3 w-3" />
              ) : (
                <Archive className="h-3 w-3" />
              )}
              {session.archived ? "取消归档" : "归档"}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
