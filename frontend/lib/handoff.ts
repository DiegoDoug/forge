/**
 * Home → tool hand-off (docs/designs/forge-front-door.md, M1).
 *
 * When Home opens a tool for pasted input, the input travels here, in memory
 * only: never the URL, never storage. One slot, 60 s life, checked on read.
 * Cleared on lock (onSessionEnded), on expiry, and on any navigation that does
 * not land on the target tool (HandoffGuard in the app layout).
 */

export const HANDOFF_TTL_MS = 60_000;

/** The palette overlay hands pasted input to Home under this ID. */
export const HOME_HANDOFF = "home";

interface Handoff {
  toolId: string;
  value: string;
  expiresAt: number;
}

let slot: Handoff | null = null;

export function setHandoff(toolId: string, value: string, now: number = Date.now()): void {
  slot = { toolId, value, expiresAt: now + HANDOFF_TTL_MS };
}

export type TakeResult = { status: "none" } | { status: "expired" } | { status: "ok"; value: string };

/** Reads and clears the hand-off for this tool. Another tool's hand-off is left alone. */
export function takeHandoff(toolId: string, now: number = Date.now()): TakeResult {
  if (!slot || slot.toolId !== toolId) return { status: "none" };
  const { value, expiresAt } = slot;
  slot = null;
  return now > expiresAt ? { status: "expired" } : { status: "ok", value };
}

/**
 * Reads the hand-off for this tool without clearing it, for render-time
 * initial state (React may run an initializer twice); the page clears it in
 * an effect once mounted.
 */
export function peekHandoff(toolId: string, now: number = Date.now()): TakeResult {
  if (!slot || slot.toolId !== toolId) return { status: "none" };
  return now > slot.expiresAt ? { status: "expired" } : { status: "ok", value: slot.value };
}

/** The tool a pending hand-off is waiting for, if any. */
export function pendingHandoffTool(): string | null {
  return slot?.toolId ?? null;
}

export function clearHandoff(): void {
  slot = null;
}
