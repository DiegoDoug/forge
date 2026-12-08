import { api } from "@/lib/api-client";

export interface AgentSession {
  id: string;
  project_id: string;
  project_name: string | null;
  token_id: string;
  token_name: string | null;
  token_paused: boolean;
  token_revoked: boolean;
  client_name: string;
  started_at: string;
  last_seen_at: string;
  ended_at: string | null;
  live: boolean;
  /** Session detail only: how long timeline events are kept (0 = forever). */
  event_retention_days?: number | null;
}

export type GrantStatus = "pending" | "approved" | "denied" | "expired" | "revoked";

export interface PendingGrant {
  id: string;
  session_id: string;
  secret_id: string;
  secret_name: string | null;
  client_name: string | null;
  /** The name the user gave the MCP token. client_name is the agent's own, unverified. */
  token_name: string | null;
  project_id: string | null;
  project_name: string | null;
  status: GrantStatus;
  method: string;
  host: string;
  /** Agent-supplied and untrusted: always shown marked as such. */
  reason: string;
  requested_methods: string[];
  requested_at: string;
  decided_at: string | null;
  expires_at: string | null;
  pending_expires_at: string | null;
  past_sessions_using_secret: number;
}

export interface AgentEvent {
  id: string;
  session_id: string;
  seq: number;
  type: string;
  created_at: string;
  method: string | null;
  host: string | null;
  path: string | null;
  status_code: number | null;
  duration_ms: number | null;
  outcome: string | null;
  grant_id: string | null;
  secret_id: string | null;
  secret_name: string | null;
  ref_type: string | null;
  ref_id: string | null;
  /** Note/document title when the event was written; agent-written text. */
  ref_title?: string | null;
  /** For note/document/link rows: whether the item still exists. */
  ref_state?: RefState | null;
  /** Link rows, while the link exists: its two items. */
  link_items?: EventRefItem[] | null;
}

export type RefState = "live" | "trashed" | "deleted";

export interface EventRefItem {
  type: string;
  id: string;
  /** Current title; null once the item is deleted. */
  title: string | null;
  state: RefState;
}

export const GRANT_DURATIONS = [5, 15, 60] as const;
export const EVENTS_PAGE = 50;

const base = "/api/agent-sessions";

/** What the session's project offers its agent (design review 4A). */
export interface SessionContext {
  grantable_secrets: number;
  memories: number;
  prompts: number;
}

export const agentSessionsApi = {
  context: (id: string) => api.get<SessionContext>(`${base}/${id}/context`),
  list: () => api.get<AgentSession[]>(base),
  get: (id: string) => api.get<AgentSession>(`${base}/${id}`),
  end: (id: string) => api.post<AgentSession>(`${base}/${id}/end`),
  events: (id: string, cursor?: { before?: number; after?: number }) => {
    const params = new URLSearchParams();
    if (cursor?.before !== undefined) params.set("before", String(cursor.before));
    if (cursor?.after !== undefined) params.set("after", String(cursor.after));
    const query = params.toString();
    return api.get<AgentEvent[]>(`${base}/${id}/events${query ? `?${query}` : ""}`);
  },
  grants: (id: string) => api.get<PendingGrant[]>(`${base}/${id}/grants`),
  pendingGrants: () => api.get<PendingGrant[]>(`${base}/pending-grants`),
  approve: (grantId: string, methods: string[], durationMinutes: number) =>
    api.post<PendingGrant[]>(`${base}/grants/${grantId}/approve`, { methods, duration_minutes: durationMinutes }),
  deny: (grantId: string) => api.post<PendingGrant>(`${base}/grants/${grantId}/deny`),
  denyAndEnd: (grantId: string) => api.post<AgentSession>(`${base}/grants/${grantId}/deny-and-end`),
  revoke: (grantId: string) => api.post<PendingGrant>(`${base}/grants/${grantId}/revoke`),
  resume: (tokenId: string) => api.post<void>(`${base}/tokens/${tokenId}/resume`),
};

export const agentKeys = {
  all: ["agent-sessions"] as const,
  sessions: ["agent-sessions", "list"] as const,
  session: (id: string) => ["agent-sessions", "session", id] as const,
  events: (id: string) => ["agent-sessions", "events", id] as const,
  context: (id: string) => ["agent-sessions", "session", id, "context"] as const,
  grants: (id: string) => ["agent-sessions", "grants", id] as const,
  pending: ["agent-sessions", "pending"] as const,
};

/** The `claude mcp add` command for this Forge (design review 2A). */
export function mcpAddCommand(token = "<token>"): string {
  const origin = typeof window === "undefined" ? "<your-forge-url>" : window.location.origin;
  return `claude mcp add --transport http forge ${origin}/mcp --header "Authorization: Bearer ${token}"`;
}

/** Live first, then paused agents (D33), then recent. */
export function groupSessions(sessions: AgentSession[]) {
  const paused = sessions.filter((s) => s.token_paused && !s.token_revoked);
  const live = sessions.filter((s) => s.live && !paused.includes(s));
  const recent = sessions.filter((s) => !live.includes(s) && !paused.includes(s));
  return { live, paused, recent };
}
