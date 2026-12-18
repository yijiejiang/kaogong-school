import type { ReactNode } from "react";

export function PageHeading({
  icon,
  title,
  description,
  className,
}: {
  icon: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  className?: string;
}) {
  return (
    <div className={className}>
      <h1 className="flex flex-wrap items-center gap-2 font-serif text-2xl font-semibold text-ink">
        {icon}
        {title}
      </h1>
      {description && (
        <p className="mt-1.5 max-w-2xl text-xs leading-5 text-[#6b6459]">
          {description}
        </p>
      )}
    </div>
  );
}
