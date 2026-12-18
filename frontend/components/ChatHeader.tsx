import { Menu, Minus } from "lucide-react";

import { agentMeta } from "@/lib/agents";
import { cn } from "@/lib/utils";

import { NotificationBell } from "./NotificationBell";

type ChatHeaderProps = {
  author: string;
  onMenu: () => void;
  onMinimize?: () => void;
};

export function ChatHeader({ author, onMenu, onMinimize }: ChatHeaderProps) {
  const meta = agentMeta(author);
  const isCounselor = author === "counselor";

  return (
    <header className={cn(
      "flex shrink-0 items-center justify-between gap-2 border-b border-line bg-[#f7f4ee]/85 px-3 backdrop-blur",
      onMinimize ? "h-14" : "h-16 sm:px-6",
    )}>
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={onMenu}
          className={cn(
            "flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-line bg-paper text-ink",
            !onMinimize && "lg:hidden",
          )}
          aria-label="打开会话列表"
        >
          <Menu className="h-4 w-4" />
        </button>

        <div
          className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold ${meta.avatarClass}`}
        >
          {meta.short}
        </div>

        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="truncate text-sm font-semibold text-ink">
              {meta.name}
            </span>
            {!onMinimize && <span className="shrink-0 rounded-full bg-accent-soft px-2 py-0.5 text-[10px] font-medium text-accent">
              {isCounselor ? "主对话" : "专业协作"}
            </span>}
          </div>
          <div className="truncate text-[11px] text-muted">{meta.description}</div>
        </div>
      </div>

      {onMinimize ? (
        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={onMinimize}
            aria-label="收起聊天"
            title="收起聊天"
            className="grid h-9 w-9 place-items-center rounded-lg text-muted hover:bg-accent-soft hover:text-ink"
          >
            <Minus className="h-5 w-5" />
          </button>
        </div>
      ) : <div className="flex items-center gap-2">
        <NotificationBell />
      </div>}
    </header>
  );
}
