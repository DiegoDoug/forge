/**
 * One live connection to Forge per browser, shared by every tab (T12).
 *
 * The approval card and the nav badge are on every page, and Forge is served
 * over HTTP/1.1, where a browser allows about 6 connections per host: one
 * EventSource per tab would freeze Forge once ~6 tabs are open (eng review
 * D28). So one tab, the leader, holds the stream and relays what it hears to
 * the others over BroadcastChannel.
 *
 * - Leader election: Web Locks where available. Web Locks exists only on
 *   HTTPS or localhost; on a plain-HTTP LAN origin the leader holds a
 *   localStorage lease instead (D30). The leader renews it every 2s and on
 *   everything the stream delivers (a ping comes at least every 10s), so a
 *   hidden leader whose timers the browser throttles to once a minute keeps
 *   it. Another tab takes over 25s after the renewals stop, or at once when
 *   the leader's page goes away.
 * - On every (re)connect, and when a tab takes over as leader, consumers get a
 *   `resync` signal and the leader fetches the pending queue and relays it, so
 *   nothing sent during a drop is missed (D29, D32).
 * - While the stream is down only the leader polls, every 5s (D35).
 * - The leader reopens the stream itself, with backoff, when it closes for
 *   good (an HTTP error such as nginx's 502 while the backend restarts ends
 *   an EventSource without retrying) or goes silent past STALE_MS.
 * - Only the leader raises browser notifications, tagged by grant id (7A).
 *
 * This file is the only place in the frontend that opens an EventSource.
 */

import { agentSessionsApi, type PendingGrant } from "@/features/agent-sessions/api";
import { notifyNewRequests } from "@/features/agent-sessions/notifications";

const CHANNEL = "forge-agent-live";
const LOCK = "forge-agent-live-leader";
const LEASE_KEY = "forge-agent-live-lease";
const LEASE_RENEW_MS = 2000;
// Past two missed server pings (10s each): the stream alone keeps the lease.
const LEASE_TTL_MS = 25000;
const POLL_MS = 5000;
// The server sends a `ping` after 10s of silence (PING_SECONDS in
// backend/app/api/routes/agent_sessions.py). A stream silent for longer than
// this is treated as dead and reopened: a proxy can keep the browser's side
// open after the backend has gone (found by the browser E2E).
const STALE_MS = 25000;
const WATCHDOG_MS = 5000;
const REOPEN_MIN_MS = 1000;
const REOPEN_MAX_MS = 30000;
const STREAM_URL = "/api/agent-sessions/stream";

export type LiveStatus = "connecting" | "live" | "reconnecting";

export type LiveMessage =
  | { type: "status"; status: LiveStatus }
  | { type: "hello" }
  | { type: "resync" }
  | { type: "pending"; grants: PendingGrant[] }
  | { type: "grant"; grant_id: string; session_id: string; status: string }
  | { type: "event"; session_id: string; seq: number; event_type: string }
  | { type: "session"; session_id: string; state: string }
  | { type: "token"; token_id: string; state: string };

type Listener = (message: LiveMessage) => void;

function randomId(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export class LiveEvents {
  readonly id = randomId();
  private listeners = new Set<Listener>();
  private channel: BroadcastChannel | null = null;
  private source: EventSource | null = null;
  private pollTimer: ReturnType<typeof setInterval> | null = null;
  private watchdogTimer: ReturnType<typeof setInterval> | null = null;
  private reopenTimer: ReturnType<typeof setTimeout> | null = null;
  private reopenDelay = REOPEN_MIN_MS;
  private lastHeard = 0;
  private leaseTimer: ReturnType<typeof setInterval> | null = null;
  private releaseLock: (() => void) | null = null;
  private leader = false;
  private stopped = false;
  private listening = false;
  private knownPending = new Set<string>();
  status: LiveStatus = "connecting";

  start(): void {
    if (typeof window === "undefined") return;
    this.stopped = false;
    this.channel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel(CHANNEL) : null;
    this.channel?.addEventListener("message", (e: MessageEvent<LiveMessage>) => this.deliver(e.data));

    if (!this.channel) {
      // No way to share: this tab is on its own (very old browser).
      this.becomeLeader();
    } else if (typeof navigator !== "undefined" && navigator.locks?.request) {
      void navigator.locks.request(LOCK, () => {
        if (this.stopped) return undefined;
        this.becomeLeader();
        // Hold the lock until this tab closes or stop() runs.
        return new Promise<void>((resolve) => {
          this.releaseLock = resolve;
        });
      });
    } else {
      this.leaseTimer = setInterval(() => this.checkLease(), LEASE_RENEW_MS);
      this.checkLease();
    }
    if (!this.listening) {
      this.listening = true;
      window.addEventListener("pagehide", () => this.stop());
      // A page restored from the back/forward cache comes back stopped.
      window.addEventListener("pageshow", (e) => {
        if (e.persisted && this.stopped) this.start();
      });
    }
    // A tab that opens after the leader is live asks for the current status.
    this.channel?.postMessage({ type: "hello" } satisfies LiveMessage);
  }

  stop(): void {
    this.stopped = true;
    this.resign();
    if (this.leaseTimer) clearInterval(this.leaseTimer);
    this.leaseTimer = null;
    this.channel?.close();
    this.channel = null;
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  // ------------------------------------------------------------ lease (D30)

  private readLease(): { id: string; until: number } | null {
    try {
      const raw = window.localStorage.getItem(LEASE_KEY);
      return raw ? (JSON.parse(raw) as { id: string; until: number }) : null;
    } catch {
      return null;
    }
  }

  private writeLease(): void {
    try {
      window.localStorage.setItem(LEASE_KEY, JSON.stringify({ id: this.id, until: Date.now() + LEASE_TTL_MS }));
    } catch {
      // Storage unavailable: behave as the only tab.
    }
  }

  /** Renews the lease from stream activity; timers alone can be throttled. */
  private renewLease(): void {
    if (!this.leaseTimer || !this.leader || this.stopped) return;
    const lease = this.readLease();
    // Another tab's live lease means it took over: checkLease steps down.
    if (lease && lease.id !== this.id && lease.until > Date.now()) return;
    this.writeLease();
  }

  private checkLease(): void {
    if (this.stopped) return;
    const lease = this.readLease();
    if (this.leader) {
      if (lease && lease.id !== this.id && lease.until > Date.now()) {
        this.resign(); // another tab won a race; step down
        return;
      }
      this.writeLease();
      return;
    }
    if (!lease || lease.until <= Date.now()) {
      this.writeLease();
      // Confirm on the next tick: if two tabs wrote at once, the later write wins.
      setTimeout(() => {
        if (!this.stopped && this.readLease()?.id === this.id) this.becomeLeader();
      }, 50);
    }
  }

  // --------------------------------------------------------------- leader

  private becomeLeader(): void {
    if (this.leader || this.stopped) return;
    this.leader = true;
    this.openStream();
    this.watchdogTimer = setInterval(() => {
      if (this.source && Date.now() - this.lastHeard > STALE_MS) this.streamLost();
    }, WATCHDOG_MS);
  }

  private resign(): void {
    if (!this.leader) return;
    this.leader = false;
    this.source?.close();
    this.source = null;
    this.stopPolling();
    if (this.watchdogTimer) clearInterval(this.watchdogTimer);
    this.watchdogTimer = null;
    if (this.reopenTimer) clearTimeout(this.reopenTimer);
    this.reopenTimer = null;
    this.releaseLock?.();
    this.releaseLock = null;
    try {
      if (this.readLease()?.id === this.id) window.localStorage.removeItem(LEASE_KEY);
    } catch {
      // ignore
    }
  }

  private openStream(): void {
    if (this.status !== "reconnecting") this.setStatus("connecting");
    this.source?.close();
    const source = new EventSource(STREAM_URL, { withCredentials: true });
    this.source = source;
    this.lastHeard = Date.now();
    const heard = () => {
      if (this.source !== source) return;
      this.lastHeard = Date.now();
      this.renewLease();
    };
    source.addEventListener("ready", () => {
      heard();
      this.reopenDelay = REOPEN_MIN_MS;
      this.stopPolling();
      this.setStatus("live");
      this.resync();
    });
    source.addEventListener("ping", heard);
    for (const kind of ["grant", "event", "session", "token"] as const) {
      source.addEventListener(kind, (e) => {
        heard();
        this.onServerMessage(kind, (e as MessageEvent<string>).data);
      });
    }
    source.addEventListener("error", () => {
      if (this.source !== source) return;
      // A network drop retries by itself; an HTTP error closes the stream
      // for good, so the leader reopens it. Until then, only it polls.
      if (source.readyState === EventSource.CLOSED) this.streamLost();
      else {
        this.setStatus("reconnecting");
        this.startPolling();
      }
    });
  }

  /** Closes a dead or silent stream and reopens it after a backoff. */
  private streamLost(): void {
    this.source?.close();
    this.source = null;
    this.setStatus("reconnecting");
    this.startPolling();
    if (this.reopenTimer || !this.leader || this.stopped) return;
    const delay = this.reopenDelay;
    this.reopenDelay = Math.min(delay * 2, REOPEN_MAX_MS);
    this.reopenTimer = setTimeout(() => {
      this.reopenTimer = null;
      if (this.leader && !this.stopped) this.openStream();
    }, delay);
  }

  private onServerMessage(kind: "grant" | "event" | "session" | "token", raw: string): void {
    let data: Record<string, unknown>;
    try {
      data = JSON.parse(raw) as Record<string, unknown>;
    } catch {
      return;
    }
    if (kind === "grant") {
      this.broadcast({
        type: "grant",
        grant_id: String(data.grant_id),
        session_id: String(data.session_id),
        status: String(data.status),
      });
      void this.relayPending();
    } else if (kind === "event") {
      this.broadcast({
        type: "event",
        session_id: String(data.session_id),
        seq: Number(data.seq),
        event_type: String(data.type),
      });
    } else if (kind === "session") {
      this.broadcast({ type: "session", session_id: String(data.session_id), state: String(data.state) });
    } else {
      this.broadcast({ type: "token", token_id: String(data.token_id), state: String(data.state) });
    }
  }

  private resync(): void {
    this.broadcast({ type: "resync" });
    void this.relayPending();
  }

  /** The leader fetches the pending queue once and relays it (D32, D35). */
  private async relayPending(): Promise<void> {
    if (!this.leader) return;
    try {
      const grants = await agentSessionsApi.pendingGrants();
      // Before broadcasting: delivering the queue to this tab marks every
      // grant as known, which left nothing to notify about (found by the
      // browser E2E).
      const fresh = grants.filter((g) => !this.knownPending.has(g.id));
      this.broadcast({ type: "pending", grants });
      if (fresh.length) notifyNewRequests(fresh);
    } catch {
      // Next resync or poll tries again.
    }
  }

  private startPolling(): void {
    if (this.pollTimer || !this.leader) return;
    this.pollTimer = setInterval(() => this.resync(), POLL_MS);
  }

  private stopPolling(): void {
    if (this.pollTimer) clearInterval(this.pollTimer);
    this.pollTimer = null;
  }

  private setStatus(status: LiveStatus): void {
    this.broadcast({ type: "status", status });
  }

  // ------------------------------------------------------------ delivery

  /** To every tab: the others over the channel, this one directly. */
  private broadcast(message: LiveMessage): void {
    this.channel?.postMessage(message);
    this.deliver(message);
  }

  private deliver(message: LiveMessage): void {
    if (message.type === "hello") {
      if (this.leader) {
        this.channel?.postMessage({ type: "status", status: this.status } satisfies LiveMessage);
        void this.relayPending();
      }
      return;
    }
    if (message.type === "status") this.status = message.status;
    if (message.type === "pending") this.knownPending = new Set(message.grants.map((g) => g.id));
    for (const listener of this.listeners) listener(message);
  }
}

let shared: LiveEvents | null = null;

/** The tab's one LiveEvents instance, started on first use. */
export function getLiveEvents(): LiveEvents {
  if (!shared) {
    shared = new LiveEvents();
    shared.start();
  }
  return shared;
}
