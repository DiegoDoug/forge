"use client";

import { FileText, SearchX, StickyNote } from "lucide-react";

import { DataList, DataListRow, DataListSkeleton } from "@/components/data-list";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { Button } from "@/components/ui/button";
import type { KnowledgeItem, KnowledgeList } from "@/features/knowledge/api";
import { useProjects } from "@/features/projects/api";
import { formatRelativeTime } from "@/lib/format";

/** The unified list of notes and documents (M2). */
/** A row identity unique across notes and documents (their ids come from separate tables). */
function rowIdentity(item: { type: string; id: string }): string {
  return item.type + "-" + item.id;
}

export function NotesList({
  data,
  isLoading,
  isError,
  onRetry,
  filtered,
  onClearFilters,
  onNewNote,
  onNewDocument,
  hrefFor,
  selectedDocId,
}: {
  data: KnowledgeList | undefined;
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
  filtered: boolean;
  onClearFilters: () => void;
  onNewNote: () => void;
  onNewDocument: () => void;
  hrefFor: (item: KnowledgeItem) => string;
  selectedDocId: string | null;
}) {
  const { data: projects } = useProjects(false);
  const projectNames = new Map((projects ?? []).map((p) => [p.id, p.name]));

  if (isLoading) {
    return (
      <div className="p-3" aria-busy="true">
        <DataListSkeleton rows={8} />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="p-3">
        <ErrorState description="Couldn't load your notes and documents." onRetry={onRetry} />
      </div>
    );
  }

  const items = data?.items ?? [];

  if (items.length === 0 && !filtered) {
    return (
      <EmptyState
        icon={StickyNote}
        title="No notes yet"
        description="Jot a quick note, or start a longer document. Both live here, with tags and links."
        action={
          <div className="flex gap-2">
            <Button size="sm" onClick={onNewNote}>
              New note
            </Button>
            <Button size="sm" variant="outline" onClick={onNewDocument}>
              New document
            </Button>
          </div>
        }
      />
    );
  }

  if (items.length === 0) {
    return (
      <EmptyState
        icon={SearchX}
        title="Nothing matches these filters"
        description="Try another search, or clear the filters to see everything."
        action={
          <Button size="sm" variant="outline" onClick={onClearFilters}>
            Clear filters
          </Button>
        }
      />
    );
  }

  return (
    <div className="p-3">
      <div aria-live="polite" className="sr-only">
        {data?.truncated
          ? `Showing the ${items.length} most recent of ${data.total}`
          : `${items.length} item${items.length === 1 ? "" : "s"}`}
      </div>
      <DataList>
        {items.map((item) => {
          const Icon = item.type === "document" ? FileText : StickyNote;
          const uid = rowIdentity(item);
          const project = item.project_id ? projectNames.get(item.project_id) : undefined;
          const meta = [...item.tags.map((tag) => `#${tag.name}`), ...(project ? [project] : [])].join(" · ");
          return (
            <DataListRow
              key={uid}
              href={hrefFor(item)}
              selected={item.type === "document" && item.id === selectedDocId}
            >
              <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-label={item.type === "document" ? "Document" : "Note"} />
              <span className="data-primary min-w-0 truncate">{item.title}</span>
              {meta ? <span className="data-meta hidden min-w-0 truncate md:inline">{meta}</span> : null}
              <span className="data-meta ml-auto shrink-0">{formatRelativeTime(item.updated_at)}</span>
            </DataListRow>
          );
        })}
      </DataList>
      {data?.truncated ? (
        <p className="data-meta mt-3 text-center">
          Showing the {items.length} most recent of {data.total}. Narrow the filters to see older items.
        </p>
      ) : null}
    </div>
  );
}
