"use client";

import { Eye, Loader2 } from "lucide-react";

import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { AnswerField, Candidate } from "@/lib/detect/detect";
import { KIND_ACTIONS, type DetectAction } from "@/lib/tool-registry";
import { cn } from "@/lib/utils";

/**
 * One answer field. A sensitive value is not in the DOM until Reveal: a
 * placeholder renders instead (not CSS-hidden text), so DOM snapshots and
 * accessibility trees never hold it.
 */
function FieldRow({ field, revealed, onToggleReveal }: { field: AnswerField; revealed: boolean; onToggleReveal: () => void }) {
  const hidden = field.sensitive && !revealed;
  return (
    <div className={cn("grid gap-x-3 gap-y-1", field.block ? "grid-cols-1" : "grid-cols-[8rem_1fr] items-start")}>
      <span className="data-meta pt-px">{field.label}</span>
      <div className="flex min-w-0 items-start gap-2">
        {hidden ? (
          <span className="font-mono text-xs text-muted-foreground" aria-label={`${field.label} hidden`}>
            ••••••••
          </span>
        ) : (
          <span
            data-copy-source={field.label}
            className={cn("min-w-0 font-mono text-xs [font-variant-ligatures:none]", field.block ? "whitespace-pre-wrap break-all" : "break-all")}
          >
            {field.value}
          </span>
        )}
        {field.sensitive ? (
          <button
            type="button"
            onClick={onToggleReveal}
            className="inline-flex shrink-0 items-center gap-1 text-xs text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
          >
            <Eye className="h-3 w-3" aria-hidden />
            {revealed ? "Hide" : "Reveal"}
          </button>
        ) : null}
      </div>
    </div>
  );
}

export interface SaveSecretState {
  open: boolean;
  name: string;
  error: string | null;
  pending: boolean;
}

export function DetectedPanel({
  candidate,
  revealed,
  onToggleReveal,
  truncated,
  busy,
  onAction,
  saveSecret,
  onSaveSecretName,
  onSaveSecretSubmit,
  onSaveSecretCancel,
}: {
  candidate: Candidate;
  /** Labels of the masked fields the user revealed (owned by Home, so Copy can check it). */
  revealed: readonly string[];
  onToggleReveal: (label: string) => void;
  truncated: boolean;
  /** An action is running (a save): buttons are disabled. */
  busy: boolean;
  onAction: (action: DetectAction) => void;
  saveSecret: SaveSecretState;
  onSaveSecretName: (name: string) => void;
  onSaveSecretSubmit: () => void;
  onSaveSecretCancel: () => void;
}) {
  const actions = KIND_ACTIONS[candidate.kind];
  const error = candidate.error;

  return (
    <section
      role="region"
      aria-label={`Detected: ${candidate.label}`}
      className="flex flex-col gap-3 rounded-lg border border-border bg-card p-3 motion-safe:animate-in motion-safe:fade-in-0 motion-safe:duration-120"
    >
      <header className="flex flex-wrap items-center gap-2">
        <span className="heading-section">{candidate.label}</span>
        {candidate.fact ? <StatusBadge tone="info" icon={null}>{candidate.fact}</StatusBadge> : null}
      </header>

      {error ? (
        <p className="text-sm text-destructive">{error.message}</p>
      ) : (
        <div className="flex max-h-80 flex-col gap-2 overflow-auto rounded-md bg-muted/40 p-3">
          {candidate.fields.map((field) => (
            <FieldRow
              key={field.label}
              field={field}
              revealed={revealed.includes(field.label)}
              onToggleReveal={() => onToggleReveal(field.label)}
            />
          ))}
          {truncated ? <p className="data-meta">Input is over 200 KB; open in a tool to see everything.</p> : null}
        </div>
      )}

      {!error ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={() => onAction(actions.primary)} disabled={busy}>
            {actions.primary.label}
          </Button>
          {actions.secondary.map((action) => (
            <Button key={action.label} size="sm" variant="outline" onClick={() => onAction(action)} disabled={busy}>
              {action.label}
            </Button>
          ))}
          {actions.storage.map((action) => (
            <Button key={action.label} size="sm" variant="outline" onClick={() => onAction(action)} disabled={busy}>
              {action.label}
            </Button>
          ))}
        </div>
      ) : null}

      {saveSecret.open ? (
        <form
          className="flex flex-col gap-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            onSaveSecretSubmit();
          }}
        >
          <div className="flex items-center gap-2">
            <Input
              autoFocus
              value={saveSecret.name}
              onChange={(e) => onSaveSecretName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  e.stopPropagation();
                  onSaveSecretCancel();
                }
              }}
              aria-label="Secret name"
              aria-invalid={saveSecret.error ? true : undefined}
              className="max-w-xs"
              disabled={saveSecret.pending}
            />
            <Button type="submit" size="sm" variant="outline" disabled={saveSecret.pending || !saveSecret.name.trim()}>
              {saveSecret.pending ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : null}
              Save
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={onSaveSecretCancel} disabled={saveSecret.pending}>
              Cancel
            </Button>
          </div>
          {saveSecret.error ? <p className="text-xs text-destructive">{saveSecret.error}</p> : null}
        </form>
      ) : null}
    </section>
  );
}
