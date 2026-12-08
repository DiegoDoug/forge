/**
 * Recently opened tools, newest first: localStorage `forge.recentTools`.
 * Registry IDs only (never input), at most 8, cleared on lock.
 */

import { getEntry } from "./tool-registry.ts";

export const RECENT_TOOLS_KEY = "forge.recentTools";
export const RECENT_TOOLS_MAX = 8;
const CHANGE_EVENT = "forge:recent-tools";

function storage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}

export function readRecentTools(store: Storage | null = storage()): string[] {
  if (!store) return [];
  try {
    const value = JSON.parse(store.getItem(RECENT_TOOLS_KEY) ?? "[]");
    if (!Array.isArray(value)) return [];
    // Unknown IDs (a tool removed in a later version, or a hand-edited value) are dropped.
    return value.filter((id): id is string => typeof id === "string" && Boolean(getEntry(id))).slice(0, RECENT_TOOLS_MAX);
  } catch {
    return [];
  }
}

export function recordRecentTool(id: string, store: Storage | null = storage()): void {
  if (!store || !getEntry(id)) return;
  const next = [id, ...readRecentTools(store).filter((x) => x !== id)].slice(0, RECENT_TOOLS_MAX);
  try {
    store.setItem(RECENT_TOOLS_KEY, JSON.stringify(next));
  } catch {
    return;
  }
  notify();
}

export function clearRecentTools(store: Storage | null = storage()): void {
  try {
    store?.removeItem(RECENT_TOOLS_KEY);
  } catch {
    return;
  }
  notify();
}

function notify() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(CHANGE_EVENT));
}

/** For useSyncExternalStore: fires on this tab's changes and other tabs' storage events. */
export function subscribeRecentTools(callback: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  const onStorage = (e: StorageEvent) => {
    if (e.key === null || e.key === RECENT_TOOLS_KEY) callback();
  };
  window.addEventListener(CHANGE_EVENT, callback);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener(CHANGE_EVENT, callback);
    window.removeEventListener("storage", onStorage);
  };
}
