/**
 * Everything a browser session keeps outside the server, dropped when the
 * session ends: on lock, and when the auth gate finds the session gone.
 */

import type { QueryClient } from "@tanstack/react-query";

import { clearHandoff } from "./handoff.ts";
import { clearRecentTools } from "./recent-tools.ts";

export function onSessionEnded(queryClient?: QueryClient): void {
  clearHandoff();
  clearRecentTools();
  queryClient?.clear();
}
