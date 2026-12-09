"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { SearchX } from "lucide-react";

import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/page-header";
import { SearchField } from "@/components/search-field";
import { iconFor } from "@/features/tools/tool-icons";
import { TOOL_CATEGORIES, TOOL_ENTRIES, searchRegistry, toolHref, type ToolCategory, type ToolEntry } from "@/lib/tool-registry";
import { cn } from "@/lib/utils";

const LEGACY_NOTICE_KEY = "forge.toolsMovedNotice";

function parseCategory(value: string | null): ToolCategory | "all" {
  return TOOL_CATEGORIES.some((c) => c.id === value) ? (value as ToolCategory) : "all";
}

function ToolsIndex() {
  const router = useRouter();
  const params = useSearchParams();
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<ToolCategory | "all">(() => parseCategory(params.get("category")));
  const [active, setActive] = useState(0);

  // Arrived from an old Converter / Developer Toolkit link: say once where things went.
  const from = params.get("from");
  useEffect(() => {
    if (!from) return;
    try {
      if (localStorage.getItem(LEGACY_NOTICE_KEY)) return;
      localStorage.setItem(LEGACY_NOTICE_KEY, "1");
    } catch {
      // storage unavailable: show it anyway
    }
    toast.info("Converter and Developer Toolkit are now one Tools page.");
  }, [from]);

  const tools = useMemo(() => {
    const inCategory = TOOL_ENTRIES.filter((t) => category === "all" || t.category === category);
    return query.trim() ? (searchRegistry(query, inCategory) as ToolEntry[]) : inCategory;
  }, [query, category]);

  // Keep the highlight on a row that exists.
  const highlighted = Math.min(active, Math.max(tools.length - 1, 0));

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive(Math.min(highlighted + 1, tools.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive(Math.max(highlighted - 1, 0));
    } else if (e.key === "Enter" && tools[highlighted]) {
      e.preventDefault();
      router.push(toolHref(tools[highlighted].id));
    }
  }

  return (
    <div>
      <PageHeader title="Tools" description="Format, encode, hash, generate, and convert. Everything runs here, on your server or in this tab." />
      <div className="mx-auto flex max-w-3xl flex-col gap-3 p-4 md:p-6">
        <div onKeyDown={onKeyDown}>
          <SearchField
            value={query}
            onChange={(value) => {
              setQuery(value);
              setActive(0);
            }}
            placeholder="Filter tools…"
            autoFocus
          />
        </div>
        <div role="group" aria-label="Category" className="-mx-1 flex gap-1.5 overflow-x-auto px-1 md:mx-0 md:flex-wrap md:overflow-visible md:px-0">
          {[{ id: "all" as const, label: "All" }, ...TOOL_CATEGORIES].map((c) => (
            <button
              key={c.id}
              type="button"
              aria-pressed={category === c.id}
              onClick={() => {
                setCategory(c.id);
                setActive(0);
              }}
              className={cn(
                "min-h-11 shrink-0 rounded-md border px-2.5 text-xs font-medium transition-colors md:h-7 md:min-h-0 outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                category === c.id
                  ? "border-foreground/20 bg-secondary text-foreground"
                  : "border-border text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
            >
              {c.label}
            </button>
          ))}
        </div>

        {tools.length === 0 ? (
          <EmptyState
            icon={SearchX}
            title="No tool matches"
            description={
              query.trim()
                ? `Nothing for “${query.trim()}”${category === "all" ? "" : " in this category"}. Try a shorter word${category === "all" ? "" : ", or All"}.`
                : "This category has no tools yet."
            }
            action={
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setQuery("");
                  setCategory("all");
                  setActive(0);
                }}
              >
                Clear filters
              </Button>
            }
          />
        ) : (
          <ul aria-label="Tools" className="divide-y divide-border rounded-lg border border-border">
            {tools.map((tool, index) => {
              const Icon = iconFor(tool.id);
              return (
                <li key={tool.id}>
                  <Link
                    href={toolHref(tool.id)}
                    onMouseEnter={() => setActive(index)}
                    aria-current={index === highlighted ? "true" : undefined}
                    className={cn(
                      "flex min-h-10 items-center gap-3 px-3 py-2 outline-none focus-visible:bg-muted",
                      index === highlighted && "bg-muted",
                    )}
                  >
                    <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
                    <span className="data-primary shrink-0">{tool.title}</span>
                    <span className="data-meta truncate">{tool.description}</span>
                    <span className="ml-auto hidden shrink-0 text-xs text-muted-foreground sm:inline">
                      {TOOL_CATEGORIES.find((c) => c.id === tool.category)?.label}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </div>
  );
}

export default function ToolsPage() {
  return (
    <Suspense>
      <ToolsIndex />
    </Suspense>
  );
}
