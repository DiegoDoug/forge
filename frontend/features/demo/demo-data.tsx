"use client";

import { useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { ToolCard } from "@/components/tool-card";
import { Button } from "@/components/ui/button";
import { describeCounts, useDemoMutations, useDemoStatus } from "./api";

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Unknown error";
}

/** First run (M3): offered beside Home's example chips only while Forge is empty. */
export function LoadDemoDataButton() {
  const status = useDemoStatus();
  const { load } = useDemoMutations();
  if (!status.data?.can_load) return null;
  return (
    <Button
      variant="outline"
      size="sm"
      className="min-h-11 md:min-h-0"
      disabled={load.isPending}
      onClick={() =>
        load.mutate(undefined, {
          onSuccess: (counts) => toast.success(`Loaded demo data: ${describeCounts(counts)}. Remove it from Settings.`),
          onError: (err) => toast.error(`Couldn't load demo data: ${errorText(err)}`),
        })
      }
    >
      {load.isPending ? "Loading…" : "Load demo data"}
    </Button>
  );
}

/** Settings → Demo data: remove every item tagged `demo`. */
export function DemoDataCard() {
  const status = useDemoStatus();
  const { remove } = useDemoMutations();
  const [confirming, setConfirming] = useState(false);
  const loaded = status.data?.loaded;
  const total = loaded ? loaded.secrets + loaded.notes + loaded.documents : 0;

  return (
    <ToolCard id="demo-data" title="Demo data" description="Sample secrets, notes and a document, tagged demo">
      {total > 0 && loaded ? (
        <>
          <p className="text-sm text-muted-foreground">Loaded: {describeCounts(loaded)}.</p>
          <Button variant="outline" size="sm" className="w-fit" onClick={() => setConfirming(true)}>
            Remove demo data
          </Button>
          <ConfirmDialog
            open={confirming}
            onOpenChange={setConfirming}
            title="Remove demo data?"
            description={`This permanently deletes ${describeCounts(loaded)} tagged demo. Items you tagged demo yourself go too. They don't go to the Trash.`}
            confirmLabel="Remove demo data"
            onConfirm={() => {
              setConfirming(false);
              remove.mutate(undefined, {
                onSuccess: (counts) => toast.success(`Removed demo data: ${describeCounts(counts)}`),
                onError: (err) => toast.error(`Couldn't remove demo data: ${errorText(err)}`),
              });
            }}
          />
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          {status.data?.can_load
            ? "Forge is empty. Load demo data from Home to try it out."
            : "No demo data loaded. It can be loaded only while Forge has no secrets, notes or documents."}
        </p>
      )}
    </ToolCard>
  );
}
