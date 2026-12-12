"use client";

import { useMutation } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { Lock, X } from "lucide-react";
import { toast } from "sonner";

import { PageHeader } from "@/components/page-header";
import { LoadDemoDataButton } from "@/features/demo/demo-data";
import { DetectedPanel, type SaveSecretState } from "@/features/home/detected-panel";
import { decideCopy } from "@/lib/copy-guard";
import { PinnedTools } from "@/features/home/pinned-tools";
import { RecentNotes } from "@/features/home/recent-notes";
import { RecentTools } from "@/features/home/recent-tools";
import { UpgradeNotice } from "@/features/home/upgrade-notice";
import { usePasteGate } from "@/features/home/use-paste-gate";
import { notesApi } from "@/features/notes/api";
import { secretsApi, type SecretType } from "@/features/secrets/api";
import { iconFor } from "@/features/tools/tool-icons";
import { useWorkbenchQuery } from "@/features/workbench/api";
import { copyText } from "@/lib/clipboard";
import { detect, type Candidate, type DetectKind, type DetectResult } from "@/lib/detect/detect";
import { HOME_HANDOFF, peekHandoff, clearHandoff, setHandoff } from "@/lib/handoff";
import { KIND_ACTIONS, getTool, searchRegistry, toolHref, entryHref, type DetectAction, type RegistryEntry } from "@/lib/tool-registry";
import { cn } from "@/lib/utils";

const DETECT_DEBOUNCE_MS = 150;
const MAX_ALTERNATES = 2;
const MAX_TOOL_MATCHES = 6;
const EXAMPLE_CHIPS = [
  { id: "jwt", label: "JWT" },
  { id: "cron", label: "cron" },
  { id: "json", label: "JSON" },
  { id: "base64", label: "base64" },
];

/** What a saved secret is called and typed as, by detected kind. */
const SECRET_DEFAULTS: Partial<Record<DetectKind, { name: string; type: SecretType }>> = {
  jwt: { name: "jwt-token", type: "other" },
  pem: { name: "pem-key", type: "ssh_key" },
  connection: { name: "connection-string", type: "password" },
  env: { name: "env-file", type: "env_var" },
};

function safeDetect(input: string): DetectResult {
  try {
    return detect(input, new Date());
  } catch (error) {
    // Never log the input itself.
    console.error("detect() failed", error instanceof Error ? error.name : "unknown");
    return { candidates: [], truncated: false };
  }
}

const CLOSED_SAVE: SaveSecretState = { open: false, name: "", error: null, pending: false };

export default function HomePage() {
  const router = useRouter();
  const workbench = useWorkbenchQuery();
  const box = useRef<HTMLTextAreaElement | null>(null);

  // Input the palette overlay handed over (pasted there, inspected here).
  const [input, setInput] = useState(() => {
    const handed = peekHandoff(HOME_HANDOFF);
    return handed.status === "ok" ? handed.value : "";
  });
  const [detectInput, setDetectInput] = useState(input);
  const gate = usePasteGate(input);
  const [chosen, setChosen] = useState(0);
  const [activeRow, setActiveRow] = useState(0);
  const [saveSecret, setSaveSecret] = useState<SaveSecretState>(CLOSED_SAVE);
  const [announce, setAnnounce] = useState("");
  const debounce = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    clearHandoff();
    // A handed-over value was pasted elsewhere: it stays gated here too.
    if (input) gate.track(input, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on mount
  }, []);
  useEffect(() => () => {
    if (debounce.current) clearTimeout(debounce.current);
  }, []);

  const result = useMemo(() => (detectInput.trim() ? safeDetect(detectInput) : null), [detectInput]);
  const candidates = result?.candidates ?? [];
  // The recognised kinds; "text" is the fallback, shown only when nothing else matched.
  const recognised = candidates.filter((c) => c.kind !== "text");
  const shown: Candidate | undefined = recognised[chosen] ?? recognised[0] ?? candidates.find((c) => c.kind === "text");
  const alternates = recognised.filter((c) => c !== shown).slice(0, MAX_ALTERNATES);
  // Which masked fields the user revealed, for the answer now shown; a new
  // input or another candidate starts masked again.
  const revealKey = shown ? `${shown.kind}\u0000${shown.label}\u0000${detectInput}` : "";
  const [revealState, setRevealState] = useState<{ key: string; labels: string[] }>({ key: "", labels: [] });
  const revealed = revealState.key === revealKey ? revealState.labels : [];
  function toggleReveal(label: string, show?: boolean) {
    setRevealState((state) => {
      const current = state.key === revealKey ? state.labels : [];
      const isShown = current.includes(label);
      const next = show ?? !isShown;
      if (next === isShown) return { key: revealKey, labels: current };
      return { key: revealKey, labels: next ? [...current, label] : current.filter((l) => l !== label) };
    });
  }
  const toolMatches: RegistryEntry[] =
    input.trim() && !gate.gated ? searchRegistry(input.trim()).slice(0, MAX_TOOL_MATCHES) : [];
  const active = input.trim().length > 0;
  const rowCount = (shown ? 1 : 0) + alternates.length + toolMatches.length;

  useEffect(() => {
    if (shown) setAnnounce(`Detected: ${shown.label}`);
  }, [shown?.kind, shown?.label]); // eslint-disable-line react-hooks/exhaustive-deps

  function setValue(next: string, immediate: boolean) {
    setInput(next);
    setChosen(0);
    setActiveRow(0);
    setSaveSecret(CLOSED_SAVE);
    if (debounce.current) clearTimeout(debounce.current);
    if (immediate || !next.trim()) setDetectInput(next);
    else debounce.current = setTimeout(() => setDetectInput(next), DETECT_DEBOUNCE_MS);
  }

  function onChange(next: string) {
    const wasGated = gate.gated;
    const gated = gate.track(next);
    // Detection is immediate on paste, debounced while typing.
    setValue(next, gated && !wasGated);
  }

  function clear() {
    setValue("", true);
    box.current?.focus();
  }

  function loadExample(toolId: string) {
    const example = getTool(toolId)?.example ?? "";
    setValue(example, true);
    box.current?.focus();
  }

  async function copy(field: string) {
    if (!shown) return;
    const decision = decideCopy(shown.fields, field, input, revealed);
    if (decision.kind === "none") return;
    if (decision.kind === "reveal") {
      // A masked field is copied only after Reveal: show it, then copy on the next press.
      toggleReveal(decision.label, true);
      toast.info(`Revealed ${decision.label}: press Copy again to copy it.`);
      return;
    }
    const value = decision.value;
    try {
      await copyText(value);
      toast.success("Copied");
    } catch {
      // Select what we can so Ctrl+C works by hand.
      const source = field === "__input" ? null : document.querySelector(`[data-copy-source="${CSS.escape(field)}"]`);
      if (source) {
        const range = document.createRange();
        range.selectNodeContents(source);
        const selection = getSelection();
        selection?.removeAllRanges();
        selection?.addRange(range);
      } else {
        box.current?.select();
      }
      toast.error("Couldn't copy: this browser blocks clipboard access on plain HTTP. The text is selected; press Ctrl+C.");
    }
  }

  const saveNote = useMutation({
    mutationFn: () => {
      const firstLine = input.trim().split("\n")[0].slice(0, 80);
      return notesApi.create({ title: shown?.kind === "text" ? firstLine : `${shown?.label ?? "Note"}`, content: input });
    },
    onSuccess: (note) => {
      toast.success("Saved to Notes", { action: { label: "View", onClick: () => router.push(`/notes?view=board&open=${note.id}`) } });
      setValue("", true);
    },
    onError: (error) => toast.error(error instanceof Error ? error.message : "Couldn't save the note."),
  });

  const createSecret = useMutation({
    mutationFn: (name: string) =>
      secretsApi.createSecret({ name, type: (shown && SECRET_DEFAULTS[shown.kind]?.type) ?? "other", value: input.trim() }),
    onMutate: () => setSaveSecret((s) => ({ ...s, pending: true, error: null })),
    onSuccess: (secret) => {
      toast.success("Saved to Secrets", { action: { label: "View", onClick: () => router.push(`/secrets?open=${secret.id}`) } });
      setValue("", true);
    },
    onError: (error) => {
      // Secret names aren't unique, so the server's own message covers what can fail here.
      const message = error instanceof Error ? error.message : "Couldn't save the secret.";
      setSaveSecret((s) => ({ ...s, pending: false, error: message }));
    },
  });

  function run(action: DetectAction) {
    switch (action.type) {
      case "open": {
        const tool = getTool(action.toolId);
        if (!tool) return;
        // Only text tools take input; the rest just open.
        if (tool.focusTarget === "text") setHandoff(tool.id, input);
        router.push(toolHref(tool.id));
        return;
      }
      case "copy":
        void copy(action.field);
        return;
      case "save-note":
        saveNote.mutate();
        return;
      case "save-secret":
        setSaveSecret({ open: true, name: (shown && SECRET_DEFAULTS[shown.kind]?.name) ?? "secret", error: null, pending: false });
        return;
    }
  }

  /** Enter on a row: the detected panel's primary action, an alternate's Show, a tool's Open. */
  function runRow(index: number) {
    if (index === 0 && shown) {
      if (!shown.error) run(KIND_ACTIONS[shown.kind].primary);
      return;
    }
    const altIndex = index - (shown ? 1 : 0);
    if (altIndex < alternates.length) {
      setChosen(recognised.indexOf(alternates[altIndex]));
      setActiveRow(0);
      return;
    }
    const tool = toolMatches[altIndex - alternates.length];
    if (tool) router.push(entryHref(tool));
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Escape") {
      e.preventDefault();
      clear();
    } else if (e.key === "ArrowDown" && active && rowCount > 0) {
      const el = e.currentTarget;
      // Only once the caret is on the last line, so multi-line input stays editable.
      if (!el.value.slice(el.selectionEnd).includes("\n")) {
        e.preventDefault();
        setActiveRow((r) => Math.min(r + 1, rowCount - 1));
      }
    } else if (e.key === "ArrowUp" && active && activeRow > 0) {
      const el = e.currentTarget;
      if (!el.value.slice(0, el.selectionStart).includes("\n")) {
        e.preventDefault();
        setActiveRow((r) => Math.max(r - 1, 0));
      }
    } else if (e.key === "Enter" && !e.shiftKey && active && rowCount > 0) {
      // Shift+Enter is a newline. A bare Enter never runs a storage action:
      // row 0's primary action is never one (lib/tool-registry.test.mjs).
      e.preventDefault();
      runRow(activeRow);
    }
  }

  return (
    <div>
      <PageHeader title="Home" />
      <div className="flex max-w-[45rem] flex-col gap-6 p-4 md:p-6">
        <UpgradeNotice />

        <div className="flex flex-col gap-2">
          <div className="relative">
            <textarea
              id="home-box"
              ref={(el) => {
                box.current = el;
                gate.ref(el);
              }}
              value={input}
              onChange={(e) => onChange(e.target.value)}
              onKeyDown={onKeyDown}
              rows={5}
              autoFocus
              spellCheck={false}
              autoComplete="off"
              aria-label="Paste or type"
              aria-describedby={gate.gated ? "home-gate" : undefined}
              placeholder="Paste a token, JSON, cron, connection string…"
              className="block min-h-[7.5rem] w-full resize-y rounded-lg border border-input bg-transparent px-3 py-2 pr-12 md:pr-9 font-mono text-[length:var(--font-size-md)] outline-none placeholder:font-sans placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 md:text-sm dark:bg-input/30"
            />
            {input ? (
              <button
                type="button"
                aria-label="Clear"
                onClick={clear}
                className="absolute top-1 right-1 inline-flex min-h-11 min-w-11 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground md:top-2 md:right-2 md:min-h-0 md:min-w-0 md:p-1"
              >
                <X className="h-4 w-4" />
              </button>
            ) : null}
          </div>
          {gate.gated ? (
            <p id="home-gate" className="data-meta flex items-center gap-1">
              <Lock className="h-3 w-3" aria-hidden />
              Pasted input stays local · Clear to search
            </p>
          ) : null}
          {!active ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="data-meta">Try:</span>
              {EXAMPLE_CHIPS.map((chip) => (
                <button
                  key={chip.id}
                  type="button"
                  onClick={() => loadExample(chip.id)}
                  className="min-h-11 rounded-md border border-border px-2.5 text-xs font-medium text-muted-foreground hover:bg-muted hover:text-foreground md:h-7 md:min-h-0"
                >
                  {chip.label}
                </button>
              ))}
              <LoadDemoDataButton />
            </div>
          ) : null}
        </div>

        <p aria-live="polite" className="sr-only">
          {announce}
        </p>

        {active ? (
          <div className="flex flex-col gap-3">
            {shown?.kind === "text" ? <p className="data-meta">No format recognised.</p> : null}
            {shown ? (
              <div className={cn("rounded-lg", activeRow === 0 && "ring-2 ring-ring/40")}>
                <DetectedPanel
                  candidate={shown}
                  revealed={revealed}
                  onToggleReveal={(label) => toggleReveal(label)}
                  truncated={result?.truncated ?? false}
                  busy={saveNote.isPending || createSecret.isPending}
                  onAction={run}
                  saveSecret={saveSecret}
                  onSaveSecretName={(name) => setSaveSecret((s) => ({ ...s, name, error: null }))}
                  onSaveSecretSubmit={() => createSecret.mutate(saveSecret.name.trim())}
                  onSaveSecretCancel={() => setSaveSecret(CLOSED_SAVE)}
                />
              </div>
            ) : null}

            {alternates.length > 0 ? (
              <ul aria-label="Other readings" className="divide-y divide-border rounded-lg border border-border">
                {alternates.map((alt, i) => {
                  const row = 1 + i;
                  return (
                    <li
                      key={alt.kind}
                      className={cn("flex min-h-10 items-center gap-3 px-3 py-2", activeRow === row && "bg-muted")}
                    >
                      <span className="data-primary shrink-0">{alt.label}</span>
                      <span className="data-meta truncate">{alt.sensitive ? "" : alt.preview}</span>
                      <button
                        type="button"
                        onClick={() => {
                          setChosen(recognised.indexOf(alt));
                          setActiveRow(0);
                        }}
                        className="ml-auto shrink-0 text-xs text-muted-foreground hover:text-foreground min-h-11 min-w-11 md:min-h-0 md:min-w-0"
                      >
                        Show
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : null}

            {toolMatches.length > 0 ? (
              <section aria-labelledby="home-tool-matches" className="flex flex-col gap-2">
                <h2 id="home-tool-matches" className="label-structural">
                  Matching tools
                </h2>
                <ul className="divide-y divide-border rounded-lg border border-border">
                  {toolMatches.map((entry, i) => {
                    const row = (shown ? 1 : 0) + alternates.length + i;
                    const Icon = iconFor(entry.id);
                    return (
                      <li key={entry.id}>
                        <button
                          type="button"
                          onClick={() => router.push(entryHref(entry))}
                          className={cn(
                            "flex min-h-10 w-full items-center gap-3 px-3 py-2 text-left hover:bg-muted",
                            activeRow === row && "bg-muted",
                          )}
                        >
                          <Icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
                          <span className="data-primary shrink-0">{entry.title}</span>
                          <span className="data-meta truncate">{entry.description}</span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </section>
            ) : null}
          </div>
        ) : (
          <>
            <PinnedTools query={workbench} />
            <RecentTools />
            <RecentNotes query={workbench} />
          </>
        )}
      </div>
    </div>
  );
}
