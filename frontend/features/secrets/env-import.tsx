"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Eye, EyeOff } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { secretsApi, useSecretsMutations, type SecretMatch } from "./api";
import { secretNameProblem } from "./names";

export interface EnvRow {
  key: string;
  value: string;
}

type Outcome =
  | { status: "created" | "overwritten" }
  | { status: "unchanged"; reason: string }
  | { status: "skipped"; reason: string }
  | { status: "failed"; reason: string };

interface RowState extends EnvRow {
  id: number;
  include: boolean;
  revealed: boolean;
  /** What to do when a secret with this name exists (and holds another value). */
  onExisting: "skip" | "overwrite";
  match: SecretMatch | null;
  outcome: Outcome | null;
}

/** Rows that are in the vault once the import ran (created, overwritten or already there). */
export interface ImportedRow {
  /** The row's index in the rows the table was given. */
  row: number;
  name: string;
}

const DONE = new Set(["created", "overwritten", "unchanged", "skipped"]);
const MATCH_DEBOUNCE_MS = 300;

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Unknown error";
}

/**
 * The `.env` review table (M3): pick rows, edit names, see which already
 * exist (Overwrite or Skip), then "Import N secrets". Import runs row by row
 * and is idempotent: failed rows stay for a retry, which skips the rows
 * already imported.
 */
export function EnvImportTable({
  rows: initialRows,
  projectId,
  onFinished,
  onRunningChange,
  footerExtra,
}: {
  rows: EnvRow[];
  projectId?: string | null;
  /** Called after an import run with every row now in the vault. */
  onFinished?: (imported: ImportedRow[], failed: number) => void;
  /** The surrounding dialog stays open while an import runs. */
  onRunningChange?: (running: boolean) => void;
  footerExtra?: React.ReactNode;
}) {
  // An empty value (API_KEY=) starts unchecked: importing it would store, or overwrite with, nothing.
  const [rows, setRows] = useState<RowState[]>(() =>
    initialRows.map((row, id) => ({ ...row, id, include: row.value !== "", revealed: false, onExisting: "skip", match: null, outcome: null })),
  );
  const [running, setRunning] = useState(false);
  const { createSecret, updateSecret } = useSecretsMutations();

  // Which names already exist. Values are compared on the server.
  const namesKey = rows.map((r) => r.key.trim()).join("\n");
  const latestRows = useRef(rows);
  latestRows.current = rows;
  useEffect(() => {
    const timer = setTimeout(async () => {
      // A name the server would refuse fails the whole batch: check the rest.
      const current = latestRows.current.filter((r) => r.key.trim() && !secretNameProblem(r.key));
      if (!current.length) return;
      try {
        const matches = await secretsApi.matchSecrets(current.map((r) => ({ name: r.key.trim(), value: r.value })));
        setRows((prev) =>
          prev.map((row) => {
            const i = current.findIndex((c) => c.id === row.id);
            return i < 0 ? { ...row, match: null } : { ...row, match: matches[i] ?? null };
          }),
        );
      } catch {
        // Statuses stay unknown; the import checks again row by row.
      }
    }, MATCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [namesKey]);

  const pending = rows.filter((r) => r.include && !(r.outcome && DONE.has(r.outcome.status)));
  const toImport = pending.filter((r) => !(r.match?.secret_id && (r.match.value_matches || r.onExisting === "skip")));

  function patchRow(id: number, patch: Partial<RowState>) {
    setRows((prev) => prev.map((r) => (r.id === id ? { ...r, ...patch } : r)));
  }

  async function importRow(row: RowState): Promise<Outcome> {
    const name = row.key.trim();
    const problem = secretNameProblem(name);
    if (problem) return { status: "failed", reason: problem };
    // Check again right before writing: a retry must not create a second copy.
    const [match] = await secretsApi.matchSecrets([{ name, value: row.value }]);
    if (match?.secret_id) {
      if (match.value_matches) return { status: "unchanged", reason: "Already in the vault with this value" };
      if (row.onExisting === "skip") return { status: "skipped", reason: "A secret with this name exists" };
      await updateSecret.mutateAsync({ id: match.secret_id, input: { value: row.value } });
      return { status: "overwritten" };
    }
    await createSecret.mutateAsync({ name, type: "env_var", value: row.value, project_id: projectId ?? null });
    return { status: "created" };
  }

  async function runImport() {
    setRunning(true);
    onRunningChange?.(true);
    const outcomes = new Map<number, Outcome>();
    for (const row of pending) {
      let outcome: Outcome;
      try {
        outcome = await importRow(row);
      } catch (err) {
        outcome = { status: "failed", reason: errorText(err) };
      }
      outcomes.set(row.id, outcome);
      patchRow(row.id, { outcome });
    }
    setRunning(false);
    onRunningChange?.(false);
    const all = latestRows.current.map((r) => ({ ...r, outcome: outcomes.get(r.id) ?? r.outcome }));
    const imported = all
      .filter((r) => r.outcome && ["created", "overwritten", "unchanged"].includes(r.outcome.status))
      .map((r) => ({ row: r.id, name: r.key.trim() }));
    onFinished?.(imported, all.filter((r) => r.outcome?.status === "failed").length);
  }

  const summary = useMemo(() => {
    const counts = { created: 0, overwritten: 0, unchanged: 0, skipped: 0, failed: 0 };
    for (const r of rows) if (r.outcome) counts[r.outcome.status] += 1;
    return counts;
  }, [rows]);
  const ran = rows.some((r) => r.outcome);

  return (
    <div className="flex min-h-0 flex-col gap-3">
      <div className="max-h-[50vh] overflow-auto rounded-lg border border-border">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-background">
            <tr className="border-b border-border text-left">
              <th className="w-8 px-2 py-2">
                <span className="sr-only">Import</span>
              </th>
              <th className="label-structural px-2 py-2">Name</th>
              <th className="label-structural px-2 py-2">Value</th>
              <th className="label-structural px-2 py-2">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((row) => {
              const done = row.outcome && DONE.has(row.outcome.status);
              const exists = !!row.match?.secret_id;
              return (
                <tr key={row.id} className={cn(done && "opacity-60")} data-row-key={row.key}>
                  <td className="px-2 py-1.5">
                    <Checkbox
                      checked={row.include}
                      disabled={!!done || running}
                      onCheckedChange={(checked) => patchRow(row.id, { include: checked === true })}
                      aria-label={`Import ${row.key || "row"}`}
                    />
                  </td>
                  <td className="px-2 py-1.5">
                    <Input
                      value={row.key}
                      disabled={!!done || running}
                      onChange={(e) => patchRow(row.id, { key: e.target.value, outcome: null })}
                      aria-label="Secret name"
                      className="h-8 min-w-40 font-mono"
                      spellCheck={false}
                    />
                  </td>
                  <td className="px-2 py-1.5">
                    <div className="flex items-center gap-1">
                      <span className="max-w-56 truncate font-mono text-xs">
                        {row.value === "" ? <span className="text-muted-foreground">(empty)</span> : row.revealed ? row.value : "••••••••"}
                      </span>
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        hidden={row.value === ""}
                        onClick={() => patchRow(row.id, { revealed: !row.revealed })}
                        aria-label={row.revealed ? `Hide ${row.key}` : `Reveal ${row.key}`}
                        title={row.revealed ? "Hide" : "Reveal"}
                      >
                        {row.revealed ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                      </Button>
                    </div>
                  </td>
                  <td className="px-2 py-1.5">
                    {row.outcome ? (
                      <OutcomeLabel outcome={row.outcome} />
                    ) : exists && row.match?.value_matches ? (
                      <span className="data-meta">Exists, same value</span>
                    ) : exists ? (
                      <div className="flex items-center gap-1.5">
                        <span className="data-meta">Exists</span>
                        <select
                          value={row.onExisting}
                          disabled={running}
                          onChange={(e) => patchRow(row.id, { onExisting: e.target.value as RowState["onExisting"] })}
                          className="h-7 rounded-md border border-input bg-transparent px-1.5 text-xs"
                          aria-label={`When ${row.key} exists`}
                        >
                          <option value="skip">Skip</option>
                          <option value="overwrite">Overwrite</option>
                        </select>
                      </div>
                    ) : (
                      <span className="data-meta">New</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {ran ? (
        <p className="text-sm" role="status">
          {[
            summary.created && `${summary.created} created`,
            summary.overwritten && `${summary.overwritten} overwritten`,
            summary.unchanged && `${summary.unchanged} already there`,
            summary.skipped && `${summary.skipped} skipped`,
            summary.failed && `${summary.failed} failed`,
          ]
            .filter(Boolean)
            .join(" · ")}
          {summary.failed ? ". Failed rows stay checked; import again to retry them." : ""}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center justify-end gap-2">
        {footerExtra}
        <Button onClick={runImport} disabled={running || toImport.length === 0}>
          {running ? "Importing…" : `Import ${toImport.length} secret${toImport.length === 1 ? "" : "s"}`}
        </Button>
      </div>
    </div>
  );
}

function OutcomeLabel({ outcome }: { outcome: Outcome }) {
  switch (outcome.status) {
    case "created":
      return <span className="data-meta">Created</span>;
    case "overwritten":
      return <span className="data-meta">Overwritten</span>;
    case "unchanged":
    case "skipped":
      return <span className="data-meta">{outcome.status === "skipped" ? "Skipped" : "Already there"}: {outcome.reason}</span>;
    case "failed":
      return <span className="text-xs text-destructive">Failed: {outcome.reason}</span>;
  }
}

/** The review table in a dialog: from an editor paste, or Secrets' "Import .env". */
export function EnvImportDialog({
  open,
  rows,
  projectId,
  onClose,
  onImported,
  onKeepAsText,
}: {
  open: boolean;
  rows: EnvRow[];
  projectId?: string | null;
  /** Closed without importing (Esc, Cancel, or Done after nothing was imported). */
  onClose: () => void;
  /** Done after an import: the rows now in the vault. */
  onImported?: (imported: ImportedRow[]) => void;
  /** Offered when the rows came from a paste: insert the pasted text as is. */
  onKeepAsText?: () => void;
}) {
  const [imported, setImported] = useState<ImportedRow[] | null>(null);
  // Closing mid-import would drop the paste while rows are still being written.
  const [running, setRunning] = useState(false);
  const nothingImported = !imported?.length;

  function finish() {
    if (running) return;
    if (imported && imported.length && onImported) onImported(imported);
    else onClose();
  }

  return (
    <Dialog open={open} onOpenChange={(next) => !next && finish()}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Import secrets</DialogTitle>
          <DialogDescription>
            Review the names and choose what to do with ones that already exist. Values stay hidden until you reveal them.
          </DialogDescription>
        </DialogHeader>
        <EnvImportTable
          rows={rows}
          projectId={projectId}
          onFinished={(rowsInVault) => setImported(rowsInVault)}
          onRunningChange={setRunning}
          footerExtra={
            <>
              {onKeepAsText && nothingImported ? (
                <Button variant="outline" onClick={onKeepAsText} disabled={running}>
                  Keep as text
                </Button>
              ) : null}
              <Button variant="ghost" onClick={finish} disabled={running}>
                {imported ? "Done" : "Cancel"}
              </Button>
            </>
          }
        />
      </DialogContent>
    </Dialog>
  );
}
