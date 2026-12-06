"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, ChevronUp, KeyRound, Lock } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { StatusBadge } from "@/components/status-badge";
import { ApiError } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import {
  agentKeys,
  agentSessionsApi,
  GRANT_DURATIONS,
  type GrantStatus,
  type PendingGrant,
} from "@/features/agent-sessions/api";
import { useAgentLive, usePendingGrants } from "@/features/agent-sessions/live-provider";
import { approvalSummary } from "@/features/agent-sessions/notifications";
import { formatCountdown, parseServerTime, useNow } from "@/features/agent-sessions/time";

type Action = "allow" | "deny" | "deny-and-end";

interface Draft {
  methods: string[];
  duration: number;
}

const SETTLED_LABEL: Record<Exclude<GrantStatus, "pending">, string> = {
  approved: "Already allowed",
  denied: "Already denied",
  expired: "Expired",
  revoked: "Revoked",
};

function durationLabel(minutes: number): string {
  return minutes === 60 ? "1 hour" : `${minutes} min`;
}

function isShortcut(e: KeyboardEvent): boolean {
  return (e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "a";
}

/**
 * The approval request (design review 1A, 1B, 3A, 6A, 6B).
 *
 * Docked bottom-right on every page, a bottom panel on phones. It never takes
 * focus when a request arrives; Ctrl/⌘+Shift+A moves focus into it, Esc
 * collapses it (and never decides). No button is a default and there is no
 * form, so Enter does nothing until a button is focused. One request at a
 * time, oldest first; deciding one reveals the next. A request decided
 * elsewhere (another tab, the expiry sweeper) while it is shown stays on
 * screen with its real state until dismissed.
 */
export function ApprovalRequestCard() {
  const queryClient = useQueryClient();
  const live = useAgentLive();
  const pendingQuery = usePendingGrants();
  const pending = useMemo(() => pendingQuery.data ?? [], [pendingQuery.data]);
  const now = useNow(1000);

  const [currentId, setCurrentId] = useState<string | null>(null);
  const [dismissed, setDismissed] = useState<Set<string>>(() => new Set());
  // Requests that left the queue while shown: the snapshot and its real state.
  const [settled, setSettled] = useState<Record<string, { grant: PendingGrant; status: string }>>({});
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [errors, setErrors] = useState<Record<string, { action: Action; message: string }>>({});
  const [busy, setBusy] = useState<Action | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  // A new id re-mounts the text, so a repeated message is announced again.
  const [announcement, setAnnouncement] = useState({ text: "", id: 0 });
  const announceText = (text: string) => setAnnouncement((prev) => ({ text, id: prev.id + 1 }));

  const regionRef = useRef<HTMLDivElement>(null);
  const dockRef = useRef<HTMLDivElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  // The control that collapsed or expanded the card disappears with it:
  // where focus goes next, so it doesn't fall back to the page body.
  const focusAfterToggle = useRef<"toggle" | "region" | null>(null);
  const shownIdRef = useRef<string | null>(null);
  const announcedRef = useRef<Set<string>>(new Set());
  const minuteWarnedRef = useRef<Set<string>>(new Set());

  const visible = pending.filter((g) => !dismissed.has(g.id));
  const settledEntry = currentId && !dismissed.has(currentId) ? settled[currentId] : undefined;
  const current: PendingGrant | null =
    (currentId ? visible.find((g) => g.id === currentId) : undefined) ?? settledEntry?.grant ?? visible[0] ?? null;
  const position = current ? visible.findIndex((g) => g.id === current.id) : -1;
  const pendingExpiry = current?.pending_expires_at ? parseServerTime(current.pending_expires_at) : null;
  const locallyExpired = pendingExpiry !== null && pendingExpiry <= now;
  const settledStatus = settledEntry?.status ?? (position === -1 && current ? "decided" : locallyExpired ? "expired" : null);

  useEffect(() => {
    shownIdRef.current = current?.id ?? null;
  }, [current?.id]);

  // The request on screen can leave the queue without a grant message (a
  // resync while the stream was down): keep it on screen as decided
  // elsewhere rather than putting the next request under the user's cursor.
  // A layout effect, so the other request is never painted in its place.
  const shownGrantRef = useRef<PendingGrant | null>(null);
  // Requests this card removed itself (decided or found settled here); a ref
  // because the query cache can re-render before the matching state lands.
  const closedHereRef = useRef<Set<string>>(new Set());
  useLayoutEffect(() => {
    const shownBefore = shownGrantRef.current;
    if (
      shownBefore &&
      shownBefore.id !== current?.id &&
      !pending.some((g) => g.id === shownBefore.id) &&
      !settled[shownBefore.id] &&
      !dismissed.has(shownBefore.id) &&
      !closedHereRef.current.has(shownBefore.id)
    ) {
      setSettled((prev) => ({ ...prev, [shownBefore.id]: { grant: shownBefore, status: "decided" } }));
      setCurrentId(shownBefore.id);
      return;
    }
    shownGrantRef.current = current;
  }, [current, pending, settled, dismissed]);

  // A request decided elsewhere while shown keeps its card, with its state.
  useEffect(
    () =>
      live.subscribe((message) => {
        if (message.type !== "grant" || message.status === "pending") return;
        if (message.grant_id !== shownIdRef.current) return;
        const snapshot = queryClient
          .getQueryData<PendingGrant[]>(agentKeys.pending)
          ?.find((g) => g.id === message.grant_id);
        if (!snapshot) return;
        setSettled((prev) => ({ ...prev, [snapshot.id]: { grant: snapshot, status: message.status } }));
        setCurrentId(snapshot.id);
      }),
    [live, queryClient],
  );

  // One polite announcement per new request (6B), never the agent's reason.
  useEffect(() => {
    const fresh = pending.filter((g) => !announcedRef.current.has(g.id));
    for (const g of pending) announcedRef.current.add(g.id);
    if (fresh.length) announceText(`Approval needed: ${approvalSummary(fresh[0])}`);
  }, [pending]);

  // The countdown is announced once, at one minute left (6B).
  useEffect(() => {
    if (!current || settledStatus || pendingExpiry === null) return;
    const left = pendingExpiry - now;
    if (left <= 60_000 && left > 0 && !minuteWarnedRef.current.has(current.id)) {
      minuteWarnedRef.current.add(current.id);
      announceText("The approval request expires in 1 minute");
    }
  }, [current, settledStatus, pendingExpiry, now]);

  // Ctrl/⌘+Shift+A focuses the card from anywhere.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (!isShortcut(e) || !regionRef.current) return;
      e.preventDefault();
      setCollapsed(false);
      requestAnimationFrame(() => regionRef.current?.focus());
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    const target = focusAfterToggle.current;
    focusAfterToggle.current = null;
    if (target === "toggle") toggleRef.current?.focus();
    else if (target === "region") regionRef.current?.focus();
  }, [collapsed]);

  function collapse() {
    if (regionRef.current?.contains(document.activeElement)) focusAfterToggle.current = "toggle";
    setCollapsed(true);
  }

  function expand() {
    focusAfterToggle.current = "region";
    setCollapsed(false);
  }

  const shown = Boolean(current);
  // Toasts sit bottom-right too: lift them above the card while it shows,
  // or they cover its buttons (globals.css reads --approval-card-height).
  useEffect(() => {
    const dock = dockRef.current;
    const root = document.documentElement;
    if (!shown || !dock) {
      root.style.removeProperty("--approval-card-height");
      return;
    }
    const observer = new ResizeObserver(() => {
      root.style.setProperty("--approval-card-height", `${Math.ceil(dock.getBoundingClientRect().height)}px`);
    });
    observer.observe(dock);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--approval-card-height");
    };
  }, [shown, collapsed]);

  const draft: Draft | null = current
    ? (drafts[current.id] ?? { methods: [current.method], duration: 15 })
    : null;

  function updateDraft(patch: Partial<Draft>) {
    if (!current || !draft) return;
    setDrafts((prev) => ({ ...prev, [current.id]: { ...draft, ...patch } }));
  }

  function dismiss(id: string) {
    setDismissed((prev) => new Set(prev).add(id));
    setCurrentId(null);
  }

  function removeFromQueue(id: string) {
    closedHereRef.current.add(id);
    queryClient.setQueryData<PendingGrant[]>(agentKeys.pending, (prev) => prev?.filter((g) => g.id !== id));
  }

  async function decide(action: Action) {
    if (!current || !draft || busy) return;
    const grant = current;
    setBusy(action);
    setErrors((prev) => {
      const next = { ...prev };
      delete next[grant.id];
      return next;
    });
    try {
      if (action === "allow") {
        await agentSessionsApi.approve(grant.id, draft.methods, draft.duration);
        toast.success(
          `Granted ${grant.secret_name ?? "secret"} · ${draft.methods.join(", ")} · ${durationLabel(draft.duration)}`,
        );
      } else if (action === "deny") {
        await agentSessionsApi.deny(grant.id);
        toast.success(`Denied ${grant.secret_name ?? "the request"}`);
      } else {
        await agentSessionsApi.denyAndEnd(grant.id);
        toast.success("Denied, ended the session and paused the agent", {
          description: "Resume it from Agent Sessions or Settings when you're ready.",
        });
        void queryClient.invalidateQueries({ queryKey: agentKeys.sessions });
      }
      removeFromQueue(grant.id);
      dismiss(grant.id);
    } catch (err) {
      if (err instanceof ApiError && err.code === "already_decided") {
        const status = (err.details as { current_status?: string } | undefined)?.current_status ?? "decided";
        setSettled((prev) => ({ ...prev, [grant.id]: { grant, status } }));
        setCurrentId(grant.id);
        removeFromQueue(grant.id);
      } else {
        setErrors((prev) => ({
          ...prev,
          [grant.id]: { action, message: err instanceof Error ? err.message : "Couldn't save" },
        }));
      }
    } finally {
      setBusy(null);
    }
  }

  const liveRegion = (
    <div aria-live="polite" aria-atomic="true" className="sr-only">
      <span key={announcement.id}>{announcement.text}</span>
    </div>
  );

  if (!current || !draft) return liveRegion;

  const waiting = visible.length;
  const error = errors[current.id];
  const methods = Array.from(new Set([current.method, ...current.requested_methods]));
  const settledLabel = settledStatus
    ? (SETTLED_LABEL[settledStatus as keyof typeof SETTLED_LABEL] ?? "No longer waiting")
    : null;

  if (collapsed) {
    return (
      <>
        {liveRegion}
        <div ref={dockRef} className="fixed inset-x-0 bottom-0 z-50 md:inset-x-auto md:right-4 md:bottom-4">
          <div
            ref={regionRef}
            role="region"
            aria-label="Agent approval request"
            tabIndex={-1}
            className="outline-none"
          >
            <button
              ref={toggleRef}
              type="button"
              onClick={expand}
              className="flex h-12 w-full items-center gap-2 border-t border-border bg-popover px-4 text-sm font-medium shadow-[var(--elevation-3)] md:h-10 md:rounded-[var(--radius-lg)] md:border"
            >
              <KeyRound className="h-4 w-4 text-primary" />
              {waiting > 0 ? `${waiting} approval${waiting === 1 ? "" : "s"} waiting` : "Approval request"}
              <ChevronUp className="ml-auto h-4 w-4 text-muted-foreground" />
            </button>
          </div>
        </div>
      </>
    );
  }

  return (
    <>
      {liveRegion}
      <div ref={dockRef} className="fixed inset-x-0 bottom-0 z-50 md:inset-x-auto md:right-4 md:bottom-4 md:w-[380px]">
        <div
          ref={regionRef}
          role="region"
          aria-label="Agent approval request"
          tabIndex={-1}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.stopPropagation();
              collapse();
            }
          }}
          className="grid max-h-[85dvh] grid-cols-[1fr_auto] gap-x-2 gap-y-3 overflow-y-auto border-t border-border bg-popover p-4 text-popover-foreground shadow-[var(--elevation-3)] outline-none focus-visible:ring-3 focus-visible:ring-ring/50 md:rounded-[var(--radius-lg)] md:border"
        >
          {/* Header label sits in row 1; its controls come last in the DOM (below) so that
              Tab reaches the decision first: methods → duration → Deny only → Deny & end → Allow. */}
          <div className="col-start-1 row-start-1 flex min-h-7 items-center gap-2">
            <span className="label-structural">Approval request</span>
            {settledLabel ? (
              <StatusBadge tone={settledStatus === "approved" ? "success" : "neutral"}>{settledLabel}</StatusBadge>
            ) : null}
          </div>

          {/* (1) who and what */}
          <div className="col-span-2">
            <p className="data-primary">
              {current.token_name ?? "An agent"} wants{" "}
              <span className="inline-flex items-center gap-1 rounded bg-muted px-1.5 font-mono text-[0.9em]">
                <Lock className="h-3 w-3" aria-hidden />
                {current.secret_name ?? "a secret"}
              </span>
            </p>
            <p className="data-meta">
              Project {current.project_name ?? "(deleted)"}
              {current.client_name && current.client_name !== current.token_name ? (
                <> · calls itself &ldquo;{current.client_name}&rdquo; (unverified)</>
              ) : null}
            </p>
          </div>

          {/* (2) the scope being granted */}
          <fieldset className="col-span-2 flex flex-col gap-1.5" disabled={Boolean(settledLabel)}>
            <legend className="mb-1 text-xs font-medium text-muted-foreground">Allow these methods</legend>
            <div className="flex flex-wrap gap-x-4 gap-y-2">
              {methods.map((method) => {
                const id = `approval-${current.id}-${method}`;
                return (
                  <label key={method} htmlFor={id} className="flex min-h-6 items-center gap-1.5 font-mono text-xs">
                    <Checkbox
                      id={id}
                      checked={draft.methods.includes(method)}
                      disabled={Boolean(settledLabel)}
                      onCheckedChange={(checked) =>
                        updateDraft({
                          methods: checked
                            ? [...draft.methods, method]
                            : draft.methods.filter((m) => m !== method),
                        })
                      }
                    />
                    {method}
                  </label>
                );
              })}
            </div>
            <p className="font-mono text-xs break-all">
              https://{current.host}/ <span className="font-sans text-muted-foreground">· any path</span>
            </p>
          </fieldset>

          {/* (3) the agent's reason, marked as agent-supplied */}
          {current.reason ? (
            <div className="col-span-2 rounded-md border border-dashed border-border px-3 py-2">
              <p className="text-[11px] font-medium text-muted-foreground">Agent&apos;s reason (written by the agent, unverified)</p>
              <p className="mt-0.5 max-h-24 overflow-y-auto text-sm break-words whitespace-pre-wrap">{current.reason}</p>
            </div>
          ) : null}

          {/* (4) past use */}
          <p className="col-span-2 data-meta">
            {current.past_sessions_using_secret > 0
              ? `Used in ${current.past_sessions_using_secret} earlier session${current.past_sessions_using_secret === 1 ? "" : "s"}`
              : "First time an agent has asked for this secret"}
            {pendingExpiry !== null && !settledLabel ? ` · request ${formatCountdown(pendingExpiry - now)}` : null}
          </p>

          {/* (5) duration */}
          <fieldset className="col-span-2" disabled={Boolean(settledLabel)}>
            <legend className="mb-1 text-xs font-medium text-muted-foreground">For</legend>
            <div className="inline-flex rounded-lg border border-border p-0.5">
              {GRANT_DURATIONS.map((minutes) => (
                <label
                  key={minutes}
                  className={cn(
                    "cursor-pointer rounded-md px-3 py-1 text-xs has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50",
                    draft.duration === minutes ? "bg-accent font-medium text-accent-foreground" : "text-muted-foreground",
                  )}
                >
                  <input
                    type="radio"
                    name={`approval-duration-${current.id}`}
                    value={minutes}
                    checked={draft.duration === minutes}
                    onChange={() => updateDraft({ duration: minutes })}
                    className="sr-only"
                  />
                  {durationLabel(minutes)}
                </label>
              ))}
            </div>
          </fieldset>

          {error ? (
            <p role="alert" className="col-span-2 flex items-center gap-2 text-xs text-destructive">
              Couldn&apos;t save: {error.message}
              <Button variant="link" size="xs" className="h-auto p-0" onClick={() => decide(error.action)}>
                Retry
              </Button>
            </p>
          ) : null}

          {/* (6) actions: tab order Deny only → Deny & end session → Allow */}
          <div className="col-span-2 flex flex-col gap-2 md:flex-row md:items-center">
            {settledLabel ? (
              <Button variant="outline" className="h-12 md:h-8" onClick={() => dismiss(current.id)}>
                Dismiss
              </Button>
            ) : (
              <Button
                variant="ghost"
                className="h-12 md:h-8"
                disabled={busy !== null}
                onClick={() => decide("deny")}
              >
                Deny only
              </Button>
            )}
            <Button
              variant="destructive"
              className="h-12 md:h-8"
              disabled={busy !== null}
              onClick={() => decide("deny-and-end")}
            >
              Deny &amp; end session
            </Button>
            {settledLabel ? null : (
              <Button
                className="mt-2 h-12 md:mt-0 md:ml-auto md:h-8"
                disabled={busy !== null || draft.methods.length === 0}
                onClick={() => decide("allow")}
              >
                Allow
              </Button>
            )}
          </div>

          {/* header controls: visually top-right, last in tab order */}
          <div className="col-start-2 row-start-1 flex items-center gap-1 self-center">
            {waiting > 1 && position !== -1 ? (
              <>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Previous request"
                  disabled={position <= 0}
                  onClick={() => setCurrentId(visible[position - 1].id)}
                >
                  <ChevronLeft className="h-4 w-4" />
                </Button>
                <span className="data-meta" aria-live="off">
                  {position + 1} of {waiting}
                </span>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Next request"
                  disabled={position >= waiting - 1}
                  onClick={() => setCurrentId(visible[position + 1].id)}
                >
                  <ChevronRight className="h-4 w-4" />
                </Button>
              </>
            ) : null}
            <Button variant="ghost" size="xs" onClick={collapse}>
              Hide
            </Button>
          </div>
        </div>
      </div>
    </>
  );
}
