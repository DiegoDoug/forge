"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Clock,
  FileText,
  FolderPen,
  Globe,
  Link2,
  Link2Off,
  KeyRound,
  Lock,
  MessageSquareText,
  PauseCircle,
  Plug,
  Power,
  Search,
  ShieldCheck,
  ShieldOff,
  ShieldX,
  StickyNote,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusBadge, type StatusTone } from "@/components/status-badge";
import {
  agentSessionsApi,
  EVENTS_PAGE,
  type AgentEvent,
  type EventRefItem,
  type RefState,
} from "@/features/agent-sessions/api";
import { useAgentLive } from "@/features/agent-sessions/live-provider";
import { formatClock, parseServerTime } from "@/features/agent-sessions/time";
import { itemHref } from "@/features/trash/api";

const ANNOUNCE_EVERY_MS = 5000;
// Live rows kept while a busy agent adds to the top; older ones drop off and
// come back with "Load older". Rows the user paged back to are kept.
const LIVE_ROWS_KEPT = 500;

interface RowStyle {
  label: string;
  icon: LucideIcon;
  tone: StatusTone;
}

const ROW_STYLE: Record<string, RowStyle> = {
  session_bound: { label: "Connected", icon: Plug, tone: "info" },
  session_ended: { label: "Ended", icon: Power, tone: "neutral" },
  token_paused: { label: "Paused", icon: PauseCircle, tone: "warning" },
  grant_requested: { label: "Asked for key", icon: KeyRound, tone: "info" },
  grant_approved: { label: "Allowed", icon: ShieldCheck, tone: "success" },
  grant_denied: { label: "Denied", icon: ShieldX, tone: "danger" },
  grant_expired: { label: "Expired", icon: Clock, tone: "neutral" },
  grant_revoked: { label: "Revoked", icon: ShieldOff, tone: "warning" },
  http_call: { label: "HTTP call", icon: Globe, tone: "neutral" },
  memory_written: { label: "Memory", icon: StickyNote, tone: "neutral" },
  prompt_fetched: { label: "Prompt", icon: MessageSquareText, tone: "neutral" },
  search: { label: "Search", icon: Search, tone: "neutral" },
  note_created: { label: "Note added", icon: StickyNote, tone: "neutral" },
  note_updated: { label: "Note edited", icon: StickyNote, tone: "neutral" },
  note_deleted: { label: "Note deleted", icon: StickyNote, tone: "warning" },
  document_created: { label: "Doc added", icon: FileText, tone: "neutral" },
  document_updated: { label: "Doc edited", icon: FileText, tone: "neutral" },
  document_deleted: { label: "Doc deleted", icon: FileText, tone: "warning" },
  delete_refused: { label: "Delete refused", icon: ShieldX, tone: "danger" },
  items_linked: { label: "Linked", icon: Link2, tone: "neutral" },
  items_unlinked: { label: "Unlinked", icon: Link2Off, tone: "neutral" },
  project_updated: { label: "Project edited", icon: FolderPen, tone: "neutral" },
};

// Each type has a fixed one-line summary; note/document rows add the title
// recorded with the event, and the row links to the item while it exists
// (ref_state from the events API: live, in the Trash, or deleted).
const FIXED_SUMMARY: Record<string, string> = {
  memory_written: "Wrote a memory note",
  prompt_fetched: "Fetched a prompt",
  search: "Searched the project",
  note_created: "Created a note",
  note_updated: "Updated a note",
  note_deleted: "Deleted a note",
  document_created: "Created a document",
  document_updated: "Updated a document",
  document_deleted: "Deleted a document",
  delete_refused: "Too many deletes in a minute; Forge refused one",
  items_linked: "Linked two items",
  items_unlinked: "Removed a link between two items",
  project_updated: "Updated the project's details",
};

// Note/document events name the item by its title at the time (recorded
// since migration 0014); older events fall back to FIXED_SUMMARY.
const TITLED_SUMMARY: Record<string, string> = {
  note_created: "Created note",
  note_updated: "Updated note",
  note_deleted: "Deleted note",
  document_created: "Created document",
  document_updated: "Updated document",
  document_deleted: "Deleted document",
  delete_refused: "Too many deletes in a minute; Forge refused deleting",
};

function summary(event: AgentEvent): string {
  const target = [event.method, event.host].filter(Boolean).join(" ");
  switch (event.type) {
    case "session_bound":
      return "The agent connected and this session started";
    case "session_ended":
      return "The session ended";
    case "token_paused":
      return "The agent was paused; its calls are refused until you resume it";
    case "http_call": {
      const result = event.status_code !== null ? `→ ${event.status_code}` : `→ ${event.outcome ?? "failed"}`;
      const took = event.duration_ms !== null ? ` · ${event.duration_ms} ms` : "";
      return `${event.method ?? ""} ${event.host ?? ""}${event.path ?? ""} ${result}${took}`;
    }
    default:
      if (event.ref_title && TITLED_SUMMARY[event.type]) {
        return `${TITLED_SUMMARY[event.type]} \u201c${event.ref_title}\u201d`;
      }
      return FIXED_SUMMARY[event.type] ?? target;
  }
}

function merge(current: AgentEvent[], incoming: AgentEvent[]): AgentEvent[] {
  const byId = new Map(current.map((e) => [e.id, e]));
  for (const e of incoming) byId.set(e.id, e);
  return Array.from(byId.values()).sort((a, b) => b.seq - a.seq);
}

const ITEM_TYPES = new Set(["note", "document"]);
const LINK_CLASS = "underline decoration-border underline-offset-2 hover:decoration-foreground";

/** Where a row's item opens: the item itself, or its Trash entry. */
function refHref(type: string, id: string, state: RefState): string | null {
  if (!ITEM_TYPES.has(type)) return null;
  if (state === "live") return itemHref(type as "note" | "document", id);
  if (state === "trashed") return `/trash?item=${type}:${id}`;
  return null;
}

/** The state shown after a row whose item is no longer live. */
function RefStateTag({ state, href }: { state: RefState | null | undefined; href?: string | null }) {
  if (state === "trashed") {
    const badge = (
      <StatusBadge tone="warning" icon={Trash2}>
        In trash
      </StatusBadge>
    );
    return href ? (
      <Link href={href} aria-label="In trash: open it in the Trash to restore it" className="inline-flex">
        {badge}
      </Link>
    ) : (
      badge
    );
  }
  if (state === "deleted") return <span className="data-meta">deleted</span>;
  return null;
}

function LinkedItem({ item }: { item: EventRefItem }) {
  const name = item.title ? `\u201c${item.title}\u201d` : `a ${item.type}`;
  const href = refHref(item.type, item.id, item.state);
  return (
    <span className="inline-flex items-baseline gap-1">
      {href ? (
        <Link href={href} className={LINK_CLASS}>
          {name}
        </Link>
      ) : (
        name
      )}
      {item.state !== "live" ? <RefStateTag state={item.state} /> : null}
    </span>
  );
}

/** The row's text; a note/document row opens its item (or Trash entry). */
function RowSummary({ event }: { event: AgentEvent }) {
  const text = summary(event);
  if (event.type === "items_linked" && event.link_items?.length === 2) {
    const [a, b] = event.link_items;
    return (
      <span className="data-primary min-w-0 flex-1 font-normal break-words">
        Linked <LinkedItem item={a} /> and <LinkedItem item={b} />
      </span>
    );
  }
  const state = event.ref_state;
  const href = event.ref_type && event.ref_id && state ? refHref(event.ref_type, event.ref_id, state) : null;
  return (
    <span className="data-primary inline-flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 font-normal break-words">
      {href && state === "live" ? (
        <Link href={href} className={LINK_CLASS}>
          {text}
        </Link>
      ) : (
        <span>{text}</span>
      )}
      {ITEM_TYPES.has(event.ref_type ?? "") ? <RefStateTag state={state} href={href} /> : null}
    </span>
  );
}

function TimelineRow({ event, fresh }: { event: AgentEvent; fresh: boolean }) {
  const style = ROW_STYLE[event.type] ?? { label: event.type, icon: Globe, tone: "neutral" as const };
  const failed = event.type === "http_call" && event.outcome && event.outcome !== "ok";
  return (
    <li
      className={
        fresh
          ? "flex flex-wrap items-baseline gap-x-3 gap-y-1 px-3 py-2 animate-in fade-in-0 duration-150 ease-out motion-reduce:animate-none"
          : "flex flex-wrap items-baseline gap-x-3 gap-y-1 px-3 py-2"
      }
    >
      <time dateTime={new Date(parseServerTime(event.created_at)).toISOString()} className="data-meta font-mono">
        {formatClock(event.created_at)}
      </time>
      <StatusBadge tone={failed ? "danger" : style.tone} icon={style.icon}>
        {style.label}
      </StatusBadge>
      <RowSummary event={event} />
      {event.secret_name ? (
        <span className="inline-flex items-center gap-1 rounded bg-muted px-1.5 font-mono text-xs">
          <Lock className="h-3 w-3" aria-hidden />
          {event.secret_name}
        </span>
      ) : null}
      {failed ? <span className="data-meta font-mono">{event.outcome}</span> : null}
    </li>
  );
}

/**
 * The session's live timeline, newest first (design review 4B, 7B).
 *
 * The newest 50 load first; "Load 50 older" pages back by `seq`. A live
 * event for this session, and every resync after a (re)connect or leader
 * hand-off, fetches what is newer than the newest row shown and merges by
 * id, so there are no gaps (D29, D34). New rows are announced politely, at
 * most once every 5 seconds (6B).
 *
 * Events older than the retention (Settings, else FORGE_AGENT_EVENT_RETENTION_DAYS) are pruned, so a long
 * session's timeline can start after its first action: once the oldest page
 * is shown and it doesn't begin at "Connected", one line says so.
 */
export function SessionTimeline({
  sessionId,
  startedAt,
  retentionDays = 0,
}: {
  sessionId: string;
  startedAt?: string;
  retentionDays?: number;
}) {
  const live = useAgentLive();
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const [hasOlder, setHasOlder] = useState(false);
  const [olderState, setOlderState] = useState<"idle" | "loading" | "error">("idle");
  const [freshIds, setFreshIds] = useState<Set<string>>(() => new Set());
  // A new id re-mounts the text, so a repeated message is announced again.
  const [announcement, setAnnouncement] = useState({ text: "", id: 0 });

  const eventsRef = useRef<AgentEvent[]>([]);
  const catchingUp = useRef<Promise<void> | null>(null);
  const catchUpAgain = useRef(false);
  const unannounced = useRef(0);
  const lastAnnounced = useRef(0);
  const announceTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const rowsKept = useRef(LIVE_ROWS_KEPT);

  const apply = useCallback((next: AgentEvent[]) => {
    eventsRef.current = next;
    setEvents(next);
  }, []);

  const announce = useCallback((count: number) => {
    unannounced.current += count;
    if (announceTimer.current) return;
    const wait = Math.max(0, lastAnnounced.current + ANNOUNCE_EVERY_MS - Date.now());
    announceTimer.current = setTimeout(() => {
      announceTimer.current = null;
      lastAnnounced.current = Date.now();
      const n = unannounced.current;
      unannounced.current = 0;
      setAnnouncement((prev) => ({ text: `${n} new event${n === 1 ? "" : "s"} in the timeline`, id: prev.id + 1 }));
    }, wait);
  }, []);

  const loadFirstPage = useCallback(async () => {
    setState("loading");
    rowsKept.current = LIVE_ROWS_KEPT;
    try {
      const page = await agentSessionsApi.events(sessionId);
      apply(page);
      setHasOlder(page.length === EVENTS_PAGE);
      setState("ready");
    } catch {
      setState("error");
    }
  }, [apply, sessionId]);

  const catchUp = useCallback(async () => {
    if (catchingUp.current) {
      catchUpAgain.current = true;
      return catchingUp.current;
    }
    const run = (async () => {
      do {
        catchUpAgain.current = false;
        let page: AgentEvent[];
        do {
          const newest = eventsRef.current[0]?.seq;
          page = await agentSessionsApi.events(sessionId, newest === undefined ? undefined : { after: newest });
          const known = new Set(eventsRef.current.map((e) => e.id));
          const added = page.filter((e) => !known.has(e.id));
          if (added.length) {
            const merged = merge(eventsRef.current, page);
            if (merged.length > rowsKept.current) {
              apply(merged.slice(0, rowsKept.current));
              setHasOlder(true);
            } else {
              apply(merged);
            }
            setFreshIds(new Set(added.map((e) => e.id)));
            announce(added.length);
          }
        } while (page.length === EVENTS_PAGE);
      } while (catchUpAgain.current);
    })()
      .catch(() => {
        // The next live event or resync tries again.
      })
      .finally(() => {
        catchingUp.current = null;
      });
    catchingUp.current = run;
    return run;
  }, [announce, apply, sessionId]);

  useEffect(() => {
    eventsRef.current = [];
    void loadFirstPage();
  }, [loadFirstPage]);

  useEffect(
    () =>
      live.subscribe((message) => {
        if (message.type === "resync" || (message.type === "event" && message.session_id === sessionId)) {
          void catchUp();
        }
      }),
    [catchUp, live, sessionId],
  );

  useEffect(
    () => () => {
      if (announceTimer.current) clearTimeout(announceTimer.current);
    },
    [],
  );

  async function loadOlder() {
    const oldest = eventsRef.current[eventsRef.current.length - 1]?.seq;
    if (oldest === undefined) return;
    setOlderState("loading");
    try {
      const page = await agentSessionsApi.events(sessionId, { before: oldest });
      const merged = merge(eventsRef.current, page);
      rowsKept.current = Math.max(LIVE_ROWS_KEPT, merged.length);
      apply(merged);
      setHasOlder(page.length === EVENTS_PAGE);
      setOlderState("idle");
    } catch {
      setOlderState("error");
    }
  }

  const liveRegion = (
    <div aria-live="polite" aria-atomic="true" className="sr-only">
      <span key={announcement.id}>{announcement.text}</span>
    </div>
  );

  if (state === "loading") {
    return (
      <div className="flex flex-col divide-y divide-border rounded-xl border border-border" aria-busy="true">
        {Array.from({ length: 6 }).map((_, i) => (
          <div key={i} className="flex items-center gap-3 px-3 py-2.5">
            <Skeleton className="h-3.5 w-16" />
            <Skeleton className="h-4 w-20 rounded-full" />
            <Skeleton className="h-3.5 flex-1" />
          </div>
        ))}
      </div>
    );
  }

  if (state === "error") {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-border px-3 py-3 text-sm">
        Couldn&apos;t load the timeline.
        <Button variant="link" size="sm" className="h-auto p-0" onClick={() => void loadFirstPage()}>
          Retry
        </Button>
      </div>
    );
  }

  // Retention removed events from this session if it started before the
  // cutoff; with every event gone it is not "waiting", it was pruned.
  const startedBeforeCutoff =
    retentionDays > 0 &&
    startedAt !== undefined &&
    parseServerTime(startedAt) < Date.now() - retentionDays * 86_400_000;
  const prunedNote = (
    <p className="data-meta self-center">
      Older events were removed after {retentionDays} {retentionDays === 1 ? "day" : "days"}.
    </p>
  );

  if (events.length === 0) {
    return (
      <>
        {liveRegion}
        <p className="rounded-xl border border-border px-3 py-6 text-center text-sm text-muted-foreground">
          {startedBeforeCutoff
            ? `Older events were removed after ${retentionDays} ${retentionDays === 1 ? "day" : "days"}.`
            : "Waiting for the agent\u2019s first action."}
        </p>
      </>
    );
  }

  const oldest = events[events.length - 1];
  const pruned = startedBeforeCutoff && !hasOlder && oldest.type !== "session_bound";

  return (
    <div className="flex flex-col gap-2">
      {liveRegion}
      <ol aria-label="Session timeline, newest first" className="divide-y divide-border rounded-xl border border-border">
        {events.map((event) => (
          <TimelineRow key={event.id} event={event} fresh={freshIds.has(event.id)} />
        ))}
      </ol>
      {olderState === "error" ? (
        <p className="flex items-center gap-2 text-sm">
          Couldn&apos;t load older events ·
          <Button variant="link" size="sm" className="h-auto p-0" onClick={() => void loadOlder()}>
            Retry
          </Button>
        </p>
      ) : hasOlder ? (
        <Button
          variant="outline"
          size="sm"
          className="w-fit self-center"
          disabled={olderState === "loading"}
          onClick={() => void loadOlder()}
        >
          Load {EVENTS_PAGE} older
        </Button>
      ) : null}
      {pruned ? prunedNote : null}
    </div>
  );
}
