"use client";

import Link from "next/link";
import { useSyncExternalStore } from "react";

import { iconFor } from "@/features/tools/tool-icons";
import { clearRecentTools, readRecentTools, subscribeRecentTools } from "@/lib/recent-tools";
import { entryHref, getEntry } from "@/lib/tool-registry";

const SHOWN = 5;
const EMPTY: string[] = [];

// useSyncExternalStore needs a stable snapshot: cache by the raw stored string.
let cacheKey: string | null = null;
let cacheValue: string[] = EMPTY;
function snapshot(): string[] {
  let raw: string | null = null;
  try {
    raw = localStorage.getItem("forge.recentTools");
  } catch {
    return EMPTY;
  }
  if (raw !== cacheKey) {
    cacheKey = raw;
    cacheValue = readRecentTools();
  }
  return cacheValue;
}

/** Recently opened tools (this browser only). Hidden when empty or when storage is unavailable. */
export function RecentTools() {
  const recent = useSyncExternalStore(subscribeRecentTools, snapshot, () => EMPTY);
  if (recent.length === 0) return null;
  return (
    <section aria-labelledby="home-recent-tools" className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <h2 id="home-recent-tools" className="label-structural">
          Recent tools
        </h2>
        <button type="button" onClick={() => clearRecentTools()} className="text-xs text-muted-foreground hover:text-foreground min-h-11 min-w-11 md:min-h-0 md:min-w-0">
          Clear
        </button>
      </div>
      <ul className="flex flex-wrap gap-x-4 gap-y-1">
        {recent.slice(0, SHOWN).map((id) => {
          const entry = getEntry(id);
          if (!entry) return null;
          const Icon = iconFor(id);
          return (
            <li key={id}>
              <Link href={entryHref(entry)} className="inline-flex min-h-8 items-center gap-1.5 text-sm hover:underline underline-offset-4">
                <Icon className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
                {entry.title}
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
