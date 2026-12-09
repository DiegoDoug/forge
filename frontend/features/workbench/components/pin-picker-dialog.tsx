"use client";

import { toast } from "sonner";

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { iconFor } from "@/features/tools/tool-icons";
import { ApiError } from "@/lib/api-client";
import { getEntry } from "@/lib/tool-registry";
import { useUpdateLayoutMutation, useWorkbenchQuery } from "../api";

export function PinPickerDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { data, isLoading } = useWorkbenchQuery();
  const updateLayout = useUpdateLayoutMutation();

  const pinnedKeys = new Set((data?.layout.pinned_tools ?? []).map((t) => t.key));

  function togglePin(key: string) {
    if (!data) return;
    const nextKeys = pinnedKeys.has(key)
      ? data.layout.pinned_tools.filter((t) => t.key !== key).map((t) => t.key)
      : [...data.layout.pinned_tools.map((t) => t.key), key];
    updateLayout.mutate(
      { panels: data.layout.panels, pinned_tools: nextKeys },
      {
        onError: (error) =>
          toast.error(
            error instanceof ApiError && error.status === 422
              ? "Pins changed in this version; reload to continue."
              : "Couldn't update pinned tools. Try again.",
          ),
      },
    );
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Edit pins</DialogTitle>
          <DialogDescription>Choose what Home shows under Pinned tools. Reorder on Home by dragging.</DialogDescription>
        </DialogHeader>
        <div className="flex max-h-96 flex-col gap-1 overflow-y-auto">
          {isLoading || !data
            ? Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-10 w-full" />)
            : data.layout.tool_catalog.map((catalogEntry) => {
                // A key this frontend doesn't know (a newer server) is skipped, not shown blank.
                const entry = getEntry(catalogEntry.key);
                if (!entry) return null;
                const Icon = iconFor(entry.id);
                const pinned = pinnedKeys.has(entry.id);
                return (
                  <div key={entry.id} className="flex min-h-10 items-center gap-3 rounded-lg px-2 py-1.5 hover:bg-muted">
                    <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
                    <div className="min-w-0 flex-1">
                      <p className="data-primary truncate">{entry.title}</p>
                      <p className="data-meta truncate">{entry.description}</p>
                    </div>
                    <Switch
                      checked={pinned}
                      onCheckedChange={() => togglePin(entry.id)}
                      aria-label={`${pinned ? "Unpin" : "Pin"} ${entry.title}`}
                    />
                  </div>
                );
              })}
        </div>
      </DialogContent>
    </Dialog>
  );
}
