"use client";

import {
  ArrowLeft,
  Bookmark,
  Loader2,
  Trash2,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { Markdown } from "@/components/Markdown";
import { PageHeading } from "@/components/PageHeading";
import {
  deleteFavoriteKnowledge,
  fetchFavoriteKnowledgeDetail,
} from "@/lib/api";
import { agentMeta } from "@/lib/agents";
import type { FavoriteKnowledge } from "@/lib/types";
import { formatRelative } from "@/lib/utils";
import { useUserId } from "@/lib/user";

function sourceLabel(source: string): string {
  if (source === "agent") return "Agent 收藏";
  if (source === "chat") return "对话收藏";
  return "手动收藏";
}

export default function FavoriteKnowledgeDetailPage() {
  const params = useParams<{ id: string }>();
  const favoriteId = String(params.id);
  const router = useRouter();
  const userId = useUserId();
  const [item, setItem] = useState<FavoriteKnowledge | null>(null);
  const [loading, setLoading] = useState(true);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setItem(await fetchFavoriteKnowledgeDetail(favoriteId, userId));
      setError("");
    } catch (caught) {
      setError(
        caught instanceof Error ? caught.message : "加载收藏知识失败",
      );
    } finally {
      setLoading(false);
    }
  }, [favoriteId, userId]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleDelete = async () => {
    if (!item) return;
    if (!window.confirm(`删除收藏知识《${item.title}》？删除后不可恢复。`)) {
      return;
    }
    setDeleting(true);
    setError("");
    try {
      await deleteFavoriteKnowledge(item.id, userId);
      router.push("/knowledge?tab=favorites");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "删除失败");
      setDeleting(false);
    }
  };

  if (loading) {
    return (
      <main className="flex min-h-dvh items-center justify-center bg-[#f7f4ee] text-sm text-muted">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        正在加载收藏知识…
      </main>
    );
  }

  if (!item) {
    return (
      <main className="flex min-h-dvh flex-col items-center justify-center gap-3 bg-[#f7f4ee] text-sm text-muted">
        <XCircle className="h-6 w-6 text-[#a33a2a]" />
        {error || "收藏知识不存在。"}
        <Link href="/knowledge?tab=favorites" className="text-xs underline">
          返回知识挖掘
        </Link>
      </main>
    );
  }

  const authorName = item.author ? agentMeta(item.author).name : "";

  return (
    <main className="min-h-screen bg-[#f7f4ee] text-ink">
      <div className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <Link
              href="/knowledge?tab=favorites"
              className="inline-flex items-center gap-1.5 text-xs font-medium text-[#8a8475] hover:text-ink"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              返回知识挖掘
            </Link>
            <PageHeading
              className="mt-3"
              icon={<Bookmark className="h-5 w-5 text-[#b08244]" />}
              title={item.title}
              description={
                <>
                  {sourceLabel(item.source)}
                  {authorName ? ` · ${authorName}` : ""} ·{" "}
                  {formatRelative(item.created_at)}
                </>
              }
            />
          </div>
          <button
            type="button"
            onClick={() => void handleDelete()}
            disabled={deleting}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#ecc9c2] bg-white px-3 py-2 text-xs font-medium text-[#a33a2a] transition hover:bg-[#fbe9e7] disabled:opacity-40"
          >
            {deleting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Trash2 className="h-3.5 w-3.5" />
            )}
            删除
          </button>
        </div>

        {error && (
          <div className="mt-4 flex items-start gap-2 rounded-xl border border-[#ecc9c2] bg-[#fbe9e7] px-4 py-3 text-xs text-[#a33a2a]">
            <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            {error}
          </div>
        )}

        <article className="mt-5 rounded-2xl border border-[#e5ded1] bg-white/85 p-5 shadow-[0_1px_0_rgba(31,35,40,0.03)]">
          <Markdown>{item.content}</Markdown>
        </article>
      </div>
    </main>
  );
}
