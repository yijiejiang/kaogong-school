"use client";

import { useState } from "react";
import { API_BASE } from "@/lib/api";

export function ExamQuestionImages({
  materials,
  original,
}: {
  materials?: string[];
  original?: string;
}) {
  const [showOriginal, setShowOriginal] = useState(false);
  const materialImages = [...new Set(materials?.filter(Boolean))];
  const hasMaterials = materialImages.length > 0;
  const canSwitch = Boolean(original && hasMaterials && !materialImages.includes(original));
  const showingOriginal = Boolean(original && (!hasMaterials || (canSwitch && showOriginal)));
  const images = showingOriginal && original ? [original] : materialImages;

  if (!images.length) return null;

  return (
    <div className="mt-3 space-y-2">
      {canSwitch && (
        <button
          type="button"
          onClick={() => setShowOriginal(!showOriginal)}
          className="min-h-11 rounded-lg border border-line px-3 text-xs font-medium text-ink hover:bg-white"
        >
          {showingOriginal ? "切回题目材料" : "切换到原题图"}
        </button>
      )}
      {images.map((url) => (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          key={url}
          src={`${API_BASE}${url}`}
          alt={showingOriginal ? "题目原图" : "题目材料"}
          loading="lazy"
          className="max-h-[70vh] w-full rounded-xl border border-line bg-white object-contain"
        />
      ))}
    </div>
  );
}
