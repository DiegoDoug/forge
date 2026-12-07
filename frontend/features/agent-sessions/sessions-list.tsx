"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { CopyButton } from "@/components/copy-button";
import { DataList, DataListRow, DataListSkeleton } from "@/components/data-list";
import { ErrorState } from "@/components/error-state";
import { StatusBadge } from "@/components/status-badge";
import {
  agentKeys,
  agentSessionsApi,
  groupSessions,
  mcpAddCommand,
  type AgentSession,
} from "@/features/agent-sessions/api";
import { formatAgo, parseServerTime, useNow } from "@/features/agent-sessions/time";

export function useAgentSessions() {
  return useQuery({ queryKey: agentKeys.sessions, queryFn: agentSessionsApi.list });
}

/** Static dot plus text, no pulsing (design review 4B). */
export function SessionLiveness({ session, now }: { session: AgentSession; now: number }) {
  if (session.token_paused && !session.token_revoked) {
    return <StatusBadge tone="warning">Paused</StatusBadge>;
  }
  if (session.live) {
    return (
      <span className="data-meta inline-flex items-center gap-1.5">
        <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-[var(--success)]" />
        Live · last activity {formatAgo(now - parseServerTime(session.last_seen_at))}
      </span>
    );
  }
  return (
    <span className="data-meta">
      Ended {session.ended_at ? formatAgo(now - parseServerTime(session.ended_at)) : ""}
      {session.token_revoked ? " · token revoked" : ""}
    </span>
  );
}

function Group({
  label,
  sessions,
  selectedId,
  now,
}: {
  label: string;
  sessions: AgentSession[];
  selectedId: string | null;
  now: number;
}) {
  if (sessions.length === 0) return null;
  return (
    <section aria-label={label} className="flex flex-col gap-1.5">
      <h2 className="label-structural px-1">{label}</h2>
      <DataList>
        {sessions.map((session) => (
          <DataListRow key={session.id} href={`/agent-sessions/${session.id}`} selected={session.id === selectedId}>
            <div className="flex min-w-0 flex-1 flex-col py-1.5">
              <span className="data-primary truncate">
                {session.client_name} · {session.project_name ?? "deleted project"}
              </span>
              <SessionLiveness session={session} now={now} />
            </div>
          </DataListRow>
        ))}
      </DataList>
    </section>
  );
}

/** Live sessions pinned on top, then paused agents, then recent (1C, D33). */
export function SessionsList({ selectedId }: { selectedId: string | null }) {
  const query = useAgentSessions();
  const now = useNow(5000);

  if (query.isLoading) return <DataListSkeleton rows={3} />;
  if (query.isError) {
    return <ErrorState title="Couldn't load sessions" onRetry={() => void query.refetch()} />;
  }
  const sessions = query.data ?? [];
  if (sessions.length === 0) return <SetupGuide />;

  const { live, paused, recent } = groupSessions(sessions);
  return (
    <div className="flex flex-col gap-4">
      <Group label="Live" sessions={live} selectedId={selectedId} now={now} />
      <Group label="Paused" sessions={paused} selectedId={selectedId} now={now} />
      <Group label="Recent" sessions={recent} selectedId={selectedId} now={now} />
    </div>
  );
}

/** Empty state: the three setup steps (design review 2A). */
export function SetupGuide() {
  const command = mcpAddCommand();
  return (
    <div className="flex flex-col gap-4 rounded-xl border border-border p-5">
      <div>
        <p className="text-sm font-medium">No agents connected yet.</p>
        <p className="mt-1 text-sm text-muted-foreground">Three steps to let an agent work in a project:</p>
      </div>
      <ol className="flex list-decimal flex-col gap-3 pl-5 text-sm">
        <li>
          <Link href="/settings" className="text-primary underline-offset-4 hover:underline">
            Create a project-bound MCP token
          </Link>{" "}
          in Settings.
        </li>
        <li>
          <span>Add Forge to your agent:</span>
          <div className="mt-1.5 flex items-start gap-1 rounded-lg border border-border bg-muted/40 px-2 py-1.5">
            <code className="flex-1 font-mono text-xs break-all">{command}</code>
            <CopyButton value={command} label="Command copied" />
          </div>
        </li>
        <li>
          <Link href="/secrets" className="text-primary underline-offset-4 hover:underline">
            Turn on agent access
          </Link>{" "}
          for a secret in that project.
        </li>
      </ol>
    </div>
  );
}
