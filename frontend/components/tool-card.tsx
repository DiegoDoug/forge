"use client";

import { useStandaloneTool } from "@/features/tools/tool-input";
import { cn } from "@/lib/utils";

export function ToolCard({
  title,
  description,
  children,
  className,
  id,
}: {
  /** A stable anchor (Settings links to its cards by hash). */
  id?: string;
  title: string;
  description?: string;
  children: React.ReactNode;
  className?: string;
}) {
  // On its own /tools/<id> page the page header already names the tool, so
  // the card drops its title and border and is just the tool's body.
  if (useStandaloneTool()) return <div className="flex flex-col gap-3">{children}</div>;
  return (
    <div id={id} className={cn("flex scroll-mt-20 flex-col gap-3 rounded-xl border border-border p-4", className)}>
      <div>
        <h3 className="text-sm font-medium">{title}</h3>
        {description ? <p className="text-xs text-muted-foreground">{description}</p> : null}
      </div>
      {children}
    </div>
  );
}
