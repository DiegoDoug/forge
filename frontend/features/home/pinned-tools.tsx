"use client";

import Link from "next/link";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { GripVertical } from "lucide-react";
import { toast } from "sonner";

import { ErrorState } from "@/components/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { iconFor } from "@/features/tools/tool-icons";
import { workbenchApi, type useWorkbenchQuery, type WorkbenchOut } from "@/features/workbench/api";
import { PinPickerDialog } from "@/features/workbench/components/pin-picker-dialog";
import { ApiError } from "@/lib/api-client";
import { createSerialSave, type SerialSave } from "@/lib/serial-save";
import { entryHref, getEntry } from "@/lib/tool-registry";

const WORKBENCH_KEY = ["workbench"];

function saveErrorMessage(error: unknown): string {
  // A 422 means this tab's idea of the pin catalog is older than the server's.
  if (error instanceof ApiError && error.status === 422) return "Pins changed in this version; reload to continue.";
  return "Couldn't save the new order. It's back the way it was.";
}

/** Pinned tools as chips in one wrapping row, reorderable by drag or Alt+Up/Down on a pin's handle. */
export function PinnedTools({ query }: { query: ReturnType<typeof useWorkbenchQuery> }) {
  const qc = useQueryClient();
  const serverKeys = useMemo(
    () => (query.data?.layout.pinned_tools ?? []).map((p) => p.key).filter((k) => getEntry(k)),
    [query.data],
  );
  const [order, setOrder] = useState<string[]>(serverKeys);
  const [announcement, setAnnouncement] = useState("");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [dragging, setDragging] = useState<string | null>(null);
  const queue = useRef<SerialSave<string[]> | null>(null);
  const handles = useRef(new Map<string, HTMLButtonElement>());

  if (!queue.current) {
    queue.current = createSerialSave<string[]>({
      initial: serverKeys,
      save: async (keys) => {
        const panels = qc.getQueryData<WorkbenchOut>(WORKBENCH_KEY)?.layout.panels ?? [];
        // `panels` goes back exactly as the server sent it.
        const layout = await workbenchApi.updateLayout({ panels, pinned_tools: keys });
        qc.setQueryData<WorkbenchOut>(WORKBENCH_KEY, (prev) => (prev ? { ...prev, layout } : prev));
      },
      onShow: setOrder,
      onError: (error) => toast.error(saveErrorMessage(error)),
    });
  }

  // Fresh server data (the picker, another tab) wins unless a reorder is saving.
  useEffect(() => {
    if (queue.current && !queue.current.busy()) {
      queue.current.confirm(serverKeys);
      setOrder(serverKeys);
    }
  }, [serverKeys]);

  function move(key: string, to: number) {
    const from = order.indexOf(key);
    if (from < 0 || to < 0 || to >= order.length || from === to) return;
    const next = [...order];
    next.splice(from, 1);
    next.splice(to, 0, key);
    queue.current?.push(next);
    setAnnouncement(`Moved ${getEntry(key)?.title ?? key} to position ${to + 1}`);
    requestAnimationFrame(() => handles.current.get(key)?.focus());
  }

  return (
    <section aria-labelledby="home-pins" className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <h2 id="home-pins" className="label-structural">
          Pinned tools
        </h2>
        <button type="button" onClick={() => setPickerOpen(true)} className="text-xs text-muted-foreground hover:text-foreground min-h-11 min-w-11 md:min-h-0 md:min-w-0">
          Edit pins
        </button>
      </div>
      {query.isLoading ? (
        <div className="flex gap-2">
          {Array.from({ length: 5 }).map((_, i) => (
            <Skeleton key={i} className="h-8 w-24" />
          ))}
        </div>
      ) : query.isError ? (
        <ErrorState description="Couldn't load your pinned tools." onRetry={() => query.refetch()} />
      ) : order.length === 0 ? (
        <p className="data-meta">
          Pin tools you use.{" "}
          <button type="button" className="underline underline-offset-4 hover:text-foreground" onClick={() => setPickerOpen(true)}>
            Edit pins
          </button>
        </p>
      ) : (
        <ul className="flex flex-wrap gap-2" aria-label="Pinned tools">
          {order.map((key, index) => {
            const entry = getEntry(key);
            if (!entry) return null;
            const Icon = iconFor(key);
            return (
              <li
                key={key}
                draggable
                onDragStart={(e) => {
                  setDragging(key);
                  e.dataTransfer.effectAllowed = "move";
                }}
                onDragEnd={() => setDragging(null)}
                onDragOver={(e) => {
                  if (dragging && dragging !== key) e.preventDefault();
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  if (dragging) move(dragging, index);
                  setDragging(null);
                }}
                className="flex h-11 items-center rounded-md border border-border data-[dragging=true]:opacity-50 md:h-8"
                data-dragging={dragging === key}
              >
                <button
                  type="button"
                  ref={(el) => {
                    if (el) handles.current.set(key, el);
                    else handles.current.delete(key);
                  }}
                  aria-label={`Reorder ${entry.title}, position ${index + 1} of ${order.length}. Alt+Up or Alt+Down to move.`}
                  onKeyDown={(e) => {
                    if (!e.altKey) return;
                    if (e.key === "ArrowUp" || e.key === "ArrowLeft") {
                      e.preventDefault();
                      move(key, index - 1);
                    } else if (e.key === "ArrowDown" || e.key === "ArrowRight") {
                      e.preventDefault();
                      move(key, index + 1);
                    }
                  }}
                  className="flex h-full min-w-11 cursor-grab items-center justify-center rounded-l-md px-1 text-muted-foreground md:min-w-0 hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <GripVertical className="h-3.5 w-3.5" aria-hidden />
                </button>
                <Link
                  href={entryHref(entry)}
                  className="flex h-full items-center gap-1.5 rounded-r-md pr-2.5 pl-1 text-sm hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <Icon className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
                  {entry.title}
                </Link>
              </li>
            );
          })}
        </ul>
      )}
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
      <PinPickerDialog open={pickerOpen} onOpenChange={setPickerOpen} />
    </section>
  );
}
