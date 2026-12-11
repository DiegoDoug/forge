"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { ToolCard } from "@/components/tool-card";
import { settingsApi, type AgentEventRetention } from "@/features/settings/api";

const retentionKey = ["settings", "agent-event-retention"] as const;

function daysSchema(max: number) {
  return z
    .string()
    .trim()
    .regex(/^\d+$/, "Enter a whole number of days")
    .transform(Number)
    .pipe(z.number().max(max, `At most ${max.toLocaleString()} days`));
}

function describe(days: number) {
  if (days === 0) return "every event is kept";
  return `events older than ${days === 1 ? "1 day" : `${days.toLocaleString()} days`} are deleted`;
}

/**
 * Agent Sessions timeline retention. A value saved here overrides
 * FORGE_AGENT_EVENT_RETENTION_DAYS; "Use default" clears it. The hourly
 * prune reads it each run, so nothing is deleted at the moment of saving.
 */
export function RetentionCard() {
  const query = useQuery({ queryKey: retentionKey, queryFn: settingsApi.agentEventRetention });

  return (
    <ToolCard
      id="retention"
      title="Agent timeline retention"
      description="How long Agent Sessions keeps timeline events. Sessions and grants are always kept."
    >
      {query.isLoading ? (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-4 w-40" />
          <Skeleton className="h-11 w-full md:h-8" />
        </div>
      ) : query.isError || !query.data ? (
        // Inline, not ErrorState: that is a bordered panel, and this sits in a card.
        <div className="flex items-center gap-2">
          <p className="flex-1 text-xs text-destructive">Couldn&apos;t load the retention setting.</p>
          <Button variant="outline" className="h-11 md:h-8" onClick={() => void query.refetch()}>
            Retry
          </Button>
        </div>
      ) : (
        <RetentionForm retention={query.data} />
      )}
    </ToolCard>
  );
}

function RetentionForm({ retention }: { retention: AgentEventRetention }) {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState<string | undefined>();
  const value = draft ?? String(retention.days);

  const save = useMutation({
    mutationFn: settingsApi.setAgentEventRetention,
    onSuccess: (saved) => {
      queryClient.setQueryData(retentionKey, saved);
      // The session page shows the retention in its timeline footer.
      void queryClient.invalidateQueries({ queryKey: ["agent-sessions", "session"] });
      setDraft(null);
      setError(undefined);
      toast.success(saved.stored_days === null ? "Using the default retention" : "Retention saved");
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Failed to save the retention"),
  });

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const result = daysSchema(retention.max_days).safeParse(value);
    if (!result.success) {
      setError(result.error.issues[0].message);
      return;
    }
    setError(undefined);
    save.mutate(result.data);
  }

  const source =
    retention.stored_days === null
      ? `Default from FORGE_AGENT_EVENT_RETENTION_DAYS: ${describe(retention.days)}.`
      : `Saved here: ${describe(retention.days)}. The default is ${
          retention.default_days === 0 ? "to keep every event" : `${retention.default_days.toLocaleString()} days`
        }.`;
  const unchanged = draft === null || draft.trim() === String(retention.days);

  return (
    <form onSubmit={submit} className="flex flex-col gap-2" noValidate>
      {/* Label styled like the other Settings cards' fields (Field's label
          would outweigh the card title). */}
      <Label htmlFor="agent-event-retention" className="text-xs text-muted-foreground">
        Keep timeline events for (days)
      </Label>
      <div className="flex items-center gap-2">
        <Input
          id="agent-event-retention"
          aria-describedby="agent-event-retention-description"
          aria-invalid={Boolean(error)}
          inputMode="numeric"
          autoComplete="off"
          className="h-11 w-28 tabular-nums md:h-8"
          value={value}
          onChange={(e) => {
            setDraft(e.target.value);
            if (error) setError(undefined);
          }}
        />
        <Button type="submit" variant="outline" className="h-11 md:h-8" disabled={unchanged || save.isPending}>
          Save
        </Button>
        {retention.stored_days !== null ? (
          <Button type="button" variant="ghost" className="h-11 md:h-8" disabled={save.isPending} onClick={() => save.mutate(null)}>
            Use default
          </Button>
        ) : null}
      </div>
      <p
        id="agent-event-retention-description"
        className={error ? "text-xs text-destructive" : "text-xs text-muted-foreground"}
      >
        {error ?? "0 keeps every event. The hourly cleanup applies a change; nothing is deleted when you save."}
      </p>
      <p className="data-meta" aria-live="polite">
        {source}
      </p>
    </form>
  );
}
