"use client";

import { createContext, useContext, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { agentKeys, agentSessionsApi, type PendingGrant } from "@/features/agent-sessions/api";
import { getLiveEvents, type LiveMessage, type LiveStatus } from "@/features/agent-sessions/live-events";

interface LiveContext {
  status: LiveStatus;
  subscribe: (listener: (message: LiveMessage) => void) => () => void;
}

const Context = createContext<LiveContext | null>(null);

/**
 * Wires the tab's shared live connection (T12) into react-query: the relayed
 * pending queue becomes query data (no fetch per tab, D35), and session,
 * grant and token messages invalidate what they change. Mounted once, inside
 * the authenticated app shell.
 */
export function AgentLiveProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<LiveStatus>("connecting");
  const [live] = useState(() => (typeof window === "undefined" ? null : getLiveEvents()));

  useEffect(() => {
    if (!live) return;
    setStatus(live.status);
    return live.subscribe((message) => {
      switch (message.type) {
        case "status":
          setStatus(message.status);
          break;
        case "pending":
          queryClient.setQueryData<PendingGrant[]>(agentKeys.pending, message.grants);
          break;
        case "resync":
          void queryClient.invalidateQueries({ queryKey: agentKeys.sessions });
          void queryClient.invalidateQueries({ queryKey: ["agent-sessions", "session"] });
          void queryClient.invalidateQueries({ queryKey: ["agent-sessions", "grants"] });
          break;
        case "grant":
          void queryClient.invalidateQueries({ queryKey: agentKeys.grants(message.session_id) });
          break;
        case "session":
        case "token":
          void queryClient.invalidateQueries({ queryKey: agentKeys.sessions });
          void queryClient.invalidateQueries({ queryKey: ["agent-sessions", "session"] });
          void queryClient.invalidateQueries({ queryKey: ["mcp-tokens"] });
          break;
        case "event":
          // New sessions and "last activity" times arrive as timeline
          // events; the open timeline fetches after its newest seq itself.
          void queryClient.invalidateQueries({ queryKey: agentKeys.sessions });
          break;
      }
    });
  }, [live, queryClient]);

  const value: LiveContext = {
    status,
    subscribe: (listener) => (live ? live.subscribe(listener) : () => {}),
  };
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useAgentLive(): LiveContext {
  const value = useContext(Context);
  if (!value) throw new Error("useAgentLive must be used inside AgentLiveProvider");
  return value;
}

/** The approval queue, oldest first. Fetched once per tab, then kept current
 * by the leader's relay. */
export function usePendingGrants() {
  return useQuery({
    queryKey: agentKeys.pending,
    queryFn: agentSessionsApi.pendingGrants,
    staleTime: Infinity,
  });
}
