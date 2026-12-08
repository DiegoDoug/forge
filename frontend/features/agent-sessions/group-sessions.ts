import type { AgentSession } from "./api";

/**
 * Live first, then paused agents (D33), then recent.
 *
 * Paused holds one entry per paused token: its latest session by
 * `started_at`, the same session the list API adds for every paused token
 * (`list_paused_sessions`). A paused token's older sessions go under Recent.
 * Kept free of runtime imports so `npm test` can load it directly.
 */
export function groupSessions(sessions: AgentSession[]) {
  const latestPaused = new Map<string, AgentSession>();
  for (const s of sessions) {
    if (!s.token_paused || s.token_revoked) continue;
    const current = latestPaused.get(s.token_id);
    if (!current || Date.parse(s.started_at) > Date.parse(current.started_at)) latestPaused.set(s.token_id, s);
  }
  const pausedSet = new Set(latestPaused.values());
  const paused = sessions.filter((s) => pausedSet.has(s));
  // A paused token can't run, so none of its sessions belongs under Live.
  const live = sessions.filter((s) => s.live && !(s.token_paused && !s.token_revoked));
  const liveSet = new Set(live);
  const recent = sessions.filter((s) => !pausedSet.has(s) && !liveSet.has(s));
  return { live, paused, recent };
}
