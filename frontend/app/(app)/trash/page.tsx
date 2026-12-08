"use client";

import { FileText, RotateCcw, StickyNote, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { DataList, DataListRow, DataListSkeleton } from "@/components/data-list";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatRelativeTime } from "@/lib/format";
import { itemHref, type TrashItem, useTrash, useTrashMutations } from "@/features/trash/api";

function stripHtml(html: string): string {
  return html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
}

function purgeLabel(purgeAt: string): string {
  const days = Math.ceil((new Date(purgeAt).getTime() - Date.now()) / 86_400_000);
  if (days <= 0) return "deleted for good within the hour";
  return `deleted for good in ${days} day${days === 1 ? "" : "s"}`;
}

function TrashRow({
  item,
  selected,
  onDelete,
}: {
  item: TrashItem;
  selected: boolean;
  onDelete: (item: TrashItem) => void;
}) {
  const { restore } = useTrashMutations();
  const router = useRouter();
  const rowRef = useRef<HTMLDivElement>(null);
  const Icon = item.type === "note" ? StickyNote : FileText;
  const excerpt = item.type === "document" ? stripHtml(item.excerpt) : item.excerpt;
  // No token: deleted here in Forge (the browser). A token that has since
  // been deleted has no name left.
  const by = item.deleted_by_token_id
    ? `Deleted by ${item.deleted_by_token_name ?? "a deleted token"}`
    : "Deleted in Forge";

  useEffect(() => {
    if (selected) rowRef.current?.scrollIntoView({ block: "center" });
  }, [selected]);

  async function onRestore() {
    try {
      await restore.mutateAsync({ type: item.type, id: item.id });
      toast.success(`Restored "${item.title}"`, {
        action: { label: "Open", onClick: () => router.push(itemHref(item.type, item.id)) },
      });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Couldn't restore this item");
    }
  }

  return (
    <div ref={rowRef} id={`trash-${item.type}-${item.id}`}>
      <DataListRow selected={selected} className="items-start gap-3 py-2.5">
        <Icon className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline" className="h-4.5 px-1.5 text-[10px] uppercase">
              {item.type}
            </Badge>
            <span className="data-primary truncate">{item.title}</span>
          </div>
          {excerpt ? <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{excerpt}</p> : null}
          <p className="data-meta mt-1 text-muted-foreground">
            {by} {formatRelativeTime(item.deleted_at)} · {purgeLabel(item.purge_at)}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={onRestore}
            disabled={restore.isPending}
            aria-label={`Restore "${item.title}"`}
          >
            <RotateCcw />
            <span className="hidden sm:inline">Restore</span>
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="text-destructive hover:text-destructive"
            onClick={() => onDelete(item)}
            aria-label={`Delete "${item.title}" forever`}
          >
            <Trash2 />
            <span className="hidden sm:inline">Delete forever</span>
          </Button>
        </div>
      </DataListRow>
    </div>
  );
}

export default function TrashPage() {
  const searchParams = useSearchParams();
  // ?item=<type>:<id>, from an Agent Sessions timeline row (TODOS "Timeline
  // rows link to the item they mention").
  const highlighted = searchParams.get("item");
  const query = useTrash();
  const { deleteForever } = useTrashMutations();
  const [confirming, setConfirming] = useState<TrashItem | null>(null);

  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  const total = query.data?.pages.at(-1)?.total ?? items.length;
  const days = query.data?.pages[0]?.retention_days ?? 30;
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = query;
  const highlightedLoaded = items.some((item) => `${item.type}:${item.id}` === highlighted);

  // A timeline link can point past the first page: load pages until the
  // item shows up or the trash ends (then it was restored or purged).
  useEffect(() => {
    if (highlighted && !highlightedLoaded && hasNextPage && !isFetchingNextPage) void fetchNextPage();
  }, [highlighted, highlightedLoaded, hasNextPage, isFetchingNextPage, fetchNextPage]);

  async function onConfirmDelete() {
    const item = confirming;
    setConfirming(null);
    if (!item) return;
    try {
      await deleteForever.mutateAsync({ type: item.type, id: item.id });
      toast.success(`Deleted "${item.title}" for good`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Couldn't delete this item");
    }
  }

  return (
    <div className="flex flex-col">
      <PageHeader
        title="Trash"
        description={`Deleted notes and documents. Restore them within ${days} days; after that they're deleted for good.`}
      />
      <div className="px-4 py-4 md:px-6">
        {query.isLoading ? (
          <DataListSkeleton />
        ) : query.isError ? (
          <ErrorState title="Couldn't load the trash" onRetry={() => query.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState
            icon={Trash2}
            title="Trash is empty"
            description={`When you or an agent deletes a note or document, it waits here for ${days} days so you can restore it.`}
            action={
              <Button size="sm" variant="outline" nativeButton={false} render={<Link href="/knowledge" />}>
                Open Knowledge Hub
              </Button>
            }
          />
        ) : (
          <DataList>
            {items.map((item) => (
              <TrashRow
                key={`${item.type}:${item.id}`}
                item={item}
                selected={highlighted === `${item.type}:${item.id}`}
                onDelete={setConfirming}
              />
            ))}
          </DataList>
        )}
        {items.length > 0 && hasNextPage ? (
          <div className="mt-3 flex items-center justify-between gap-3">
            <p className="data-meta text-muted-foreground">
              Showing {items.length} of {total}
            </p>
            <Button size="sm" variant="outline" onClick={() => fetchNextPage()} disabled={isFetchingNextPage}>
              {isFetchingNextPage ? "Loading…" : "Load more"}
            </Button>
          </div>
        ) : null}
      </div>
      <ConfirmDialog
        open={confirming !== null}
        onOpenChange={(open) => !open && setConfirming(null)}
        title={`Delete "${confirming?.title ?? ""}" forever?`}
        description={`The ${confirming?.type ?? "item"}, its tags and its links are deleted now and can't be restored.`}
        confirmLabel="Delete forever"
        onConfirm={onConfirmDelete}
      />
    </div>
  );
}
