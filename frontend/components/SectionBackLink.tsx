"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

const origins = {
  library: { href: "/library", label: "返回资料库" },
  dashboard: { href: "/dashboard", label: "返回学情看板" },
} as const;

const home = { href: "/", label: "返回首页" };

function BackLink({ href, label }: { href: string; label: string }) {
  return (
    <Link
      href={href}
      className="inline-flex items-center gap-1.5 text-xs font-medium text-[#8a8475] hover:text-ink"
    >
      <ArrowLeft className="h-3.5 w-3.5" />
      {label}
    </Link>
  );
}

function BackLinkWithOrigin({ origin }: { origin: keyof typeof origins }) {
  const params = useSearchParams();
  const destination = params.get("from") === origin ? origins[origin] : home;
  return <BackLink {...destination} />;
}

export function SectionBackLink({ origin }: { origin: keyof typeof origins }) {
  return (
    <Suspense fallback={<BackLink {...home} />}>
      <BackLinkWithOrigin origin={origin} />
    </Suspense>
  );
}
