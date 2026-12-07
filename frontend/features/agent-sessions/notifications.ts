/**
 * Browser notifications for approval requests (design review 7A).
 *
 * Never requested on page load: the user opts in from the prompt shown after
 * their first project-bound token, or from Settings. The choice is stored per
 * browser, because notification permission is per browser. Notifications need
 * a secure context (HTTPS or localhost): on a plain-HTTP LAN origin they don't
 * exist, and the UI says so instead of offering them.
 *
 * Only the live-events leader calls notifyNewRequests, and each notification
 * is tagged with the grant id, so a request shows once per browser. The text
 * is fixed; it never includes the agent's (untrusted) reason.
 */

import type { PendingGrant } from "@/features/agent-sessions/api";

const PREF_KEY = "forge-agent-notifications";
const PROMPT_SEEN_KEY = "forge-agent-notifications-prompted";

export type NotificationSupport = "unsupported-insecure" | "unsupported" | "denied" | "available";

export function notificationSupport(): NotificationSupport {
  if (typeof window === "undefined") return "unsupported";
  if (!window.isSecureContext) return "unsupported-insecure";
  if (!("Notification" in window)) return "unsupported";
  if (Notification.permission === "denied") return "denied";
  return "available";
}

export function notificationsEnabled(): boolean {
  if (notificationSupport() !== "available") return false;
  try {
    return window.localStorage.getItem(PREF_KEY) === "on" && Notification.permission === "granted";
  } catch {
    return false;
  }
}

export async function enableNotifications(): Promise<boolean> {
  if (notificationSupport() !== "available") return false;
  const permission = await Notification.requestPermission();
  const on = permission === "granted";
  try {
    window.localStorage.setItem(PREF_KEY, on ? "on" : "off");
    window.localStorage.setItem(PROMPT_SEEN_KEY, "1");
  } catch {
    // ignore
  }
  return on;
}

export function disableNotifications(): void {
  try {
    window.localStorage.setItem(PREF_KEY, "off");
  } catch {
    // ignore
  }
}

export function notificationPromptSeen(): boolean {
  try {
    return window.localStorage.getItem(PROMPT_SEEN_KEY) === "1";
  } catch {
    return true;
  }
}

export function markNotificationPromptSeen(): void {
  try {
    window.localStorage.setItem(PROMPT_SEEN_KEY, "1");
  } catch {
    // ignore
  }
}

/**
 * Who asks for what, from names the user chose: the token's name, never the
 * agent's self-reported client_name, which it can set to anything (another
 * agent's name included).
 */
export function approvalSummary(grant: PendingGrant): string {
  return `${grant.token_name ?? "An agent"} wants ${grant.secret_name ?? "a secret"} for ${grant.host}`;
}

export function notifyNewRequests(grants: PendingGrant[]): void {
  if (!notificationsEnabled() || document.visibilityState === "visible") return;
  for (const grant of grants) {
    const notification = new Notification("Approval needed", { body: approvalSummary(grant), tag: grant.id });
    notification.onclick = () => {
      window.focus();
      notification.close();
    };
  }
}
