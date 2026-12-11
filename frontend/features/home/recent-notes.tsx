"use client";

import { FileText, StickyNote } from "lucide-react";
import Link from "next/link";

import { ErrorState } from "@/components/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import type { DashboardNote, useWorkbenchQuery } from "@/features/workbench/api";

const SHOWN = 5;

function ago(iso: string): string {
  const seconds = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  if (Math.abs(seconds) < 60) return rtf.format(-seconds, "second");
  if (Math.abs(seconds) < 3600) return rtf.format(-Math.round(seconds / 60), "minute");
  if (Math.abs(seconds) < 86400) return rtf.format(-Math.round(seconds / 3600), "hour");
  return rtf.format(-Math.round(seconds / 86400), "day");
}

/** Where a recent item opens: notes on the board, documents in the editor pane. */
export function recentItemHref(item: Pick<DashboardNote, "type" | "id">): string {
  return item.type === "document" ? `/notes?doc=${item.id}` : `/notes?view=board&open=${item.id}`;
}

export function RecentNotes({ query }: { query: ReturnType<typeof useWorkbenchQuery> }) {
  const notes = query.data?.data.recent_notes ?? [];
  if (!query.isLoading && !query.isError && notes.length === 0) return null;
  return (
    <section aria-labelledby="home-recent-notes" className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <h2 id="home-recent-notes" className="label-structural">
          Recent notes
        </h2>
        <Link href="/notes" className="text-xs text-muted-foreground hover:text-foreground">
          All notes →
        </Link>
      </div>
      {query.isLoading ? (
        <div className="flex flex-col gap-1">
          {Array.from({ length: SHOWN }).map((_, i) => (
            <Skeleton key={i} className="h-10 w-full" />
          ))}
        </div>
      ) : query.isError ? (
        <ErrorState description="Couldn't load recent notes." onRetry={() => query.refetch()} />
      ) : (
        <ul className="divide-y divide-border rounded-lg border border-border">
          {notes.slice(0, SHOWN).map((note) => {
            const Icon = note.type === "document" ? FileText : StickyNote;
            return (
            <li key={`${note.type}-${note.id}`}>
              <Link href={recentItemHref(note)} className="flex min-h-10 items-center gap-3 px-3 py-2 hover:bg-muted">
                <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-label={note.type === "document" ? "Document" : "Note"} />
                <span className="data-primary truncate">{note.title}</span>
                <span className="data-meta ml-auto shrink-0">{ago(note.updated_at)}</span>
              </Link>
            </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
