"use client";

import Link from "next/link";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Lock } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { ErrorState } from "@/components/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { agentKeys, agentSessionsApi, type AgentSession, type PendingGrant } from "@/features/agent-sessions/api";
import { SessionLiveness } from "@/features/agent-sessions/sessions-list";
import { SessionTimeline } from "@/features/agent-sessions/timeline";
import { formatCountdown, parseServerTime, useNow } from "@/features/agent-sessions/time";
import { mcpTokensApi } from "@/features/mcp-tokens/api";

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error ? err.message : fallback;
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/**
 * "<project> · N grantable secrets · N memories · N prompts" (design review
 * 4A): the counts forge_start_session gives the agent, each linking to that
 * list filtered to the project.
 */
function ProjectContextLine({ session }: { session: AgentSession }) {
  const context = useQuery({
    queryKey: agentKeys.context(session.id),
    queryFn: () => agentSessionsApi.context(session.id),
    enabled: Boolean(session.project_name),
  }).data;
  if (!session.project_name) return <p className="data-meta">The project was deleted; the history is kept.</p>;
  const project = encodeURIComponent(session.project_id);
  const link = "underline-offset-4 hover:text-foreground hover:underline";
  return (
    <p className="data-meta flex flex-wrap gap-x-1.5">
      <Link href={`/projects/${project}`} className={link}>
        {session.project_name}
      </Link>
      {context ? (
        <>
          <span aria-hidden>·</span>
          <Link href={`/secrets?project_id=${project}&agent=on`} className={link}>
            {plural(context.grantable_secrets, "grantable secret", "grantable secrets")}
          </Link>
          <span aria-hidden>·</span>
          <Link href={`/notes?project_id=${project}`} className={link}>
            {plural(context.memories, "memory", "memories")}
          </Link>
          <span aria-hidden>·</span>
          <Link href={`/prompt-studio?project_id=${project}`} className={link}>
            {plural(context.prompts, "prompt", "prompts")}
          </Link>
        </>
      ) : null}
    </p>
  );
}

function GrantRow({ grant, now }: { grant: PendingGrant; now: number }) {
  const queryClient = useQueryClient();
  const revoke = useMutation({
    mutationFn: () => agentSessionsApi.revoke(grant.id),
    onSuccess: () => {
      toast.success(`Revoked ${grant.secret_name ?? "the grant"} · ${grant.method}`);
      void queryClient.invalidateQueries({ queryKey: agentKeys.grants(grant.session_id) });
    },
  });
  const left = grant.expires_at ? parseServerTime(grant.expires_at) - now : 0;
  return (
    <li className="flex flex-col gap-1 px-3 py-2">
      <div className="flex items-center gap-2">
        <span className="inline-flex items-center gap-1 rounded bg-muted px-1.5 font-mono text-xs">
          <Lock className="h-3 w-3" aria-hidden />
          {grant.secret_name ?? "secret"}
        </span>
        <span className="data-meta ml-auto">{formatCountdown(left)}</span>
      </div>
      <span className="font-mono text-xs break-all">
        {grant.method} {grant.host}
      </span>
      <div className="flex items-center gap-2">
        <Button
          variant="outline"
          size="xs"
          className="w-fit"
          disabled={revoke.isPending}
          onClick={() => revoke.mutate()}
        >
          Revoke
        </Button>
        {revoke.isError ? (
          <span role="alert" className="text-xs text-destructive">
            {errorMessage(revoke.error, "Couldn't revoke")}
          </span>
        ) : null}
      </div>
    </li>
  );
}

/** Active grants with live countdowns (design review 2A). */
function GrantsRail({ sessionId }: { sessionId: string }) {
  const now = useNow(1000);
  const query = useQuery({ queryKey: agentKeys.grants(sessionId), queryFn: () => agentSessionsApi.grants(sessionId) });
  const active = (query.data ?? []).filter(
    (g) => g.status === "approved" && g.expires_at && parseServerTime(g.expires_at) > now,
  );
  return (
    <section aria-labelledby="active-grants" className="flex flex-col gap-2">
      <h2 id="active-grants" className="label-structural">
        Active grants
      </h2>
      {query.isLoading ? (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-12" />
          <Skeleton className="h-12" />
        </div>
      ) : query.isError ? (
        <p className="flex items-center gap-2 text-sm">
          Couldn&apos;t load grants.
          <Button variant="link" size="sm" className="h-auto p-0" onClick={() => void query.refetch()}>
            Retry
          </Button>
        </p>
      ) : active.length === 0 ? (
        <p className="text-sm text-muted-foreground">No active grants.</p>
      ) : (
        <ul className="divide-y divide-border rounded-xl border border-border">
          {active.map((grant) => (
            <GrantRow key={grant.id} grant={grant} now={now} />
          ))}
        </ul>
      )}
    </section>
  );
}

export function SessionDetail({ sessionId }: { sessionId: string }) {
  const queryClient = useQueryClient();
  const now = useNow(5000);
  const [confirm, setConfirm] = useState<"end" | "revoke" | null>(null);
  const query = useQuery({ queryKey: agentKeys.session(sessionId), queryFn: () => agentSessionsApi.get(sessionId) });

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: agentKeys.all });
    void queryClient.invalidateQueries({ queryKey: ["mcp-tokens"] });
  };
  const end = useMutation({
    mutationFn: () => agentSessionsApi.end(sessionId),
    onSuccess: () => {
      toast.success("Session ended");
      refresh();
    },
    onError: (err) => toast.error(errorMessage(err, "Couldn't end the session")),
  });
  const revokeToken = useMutation({
    mutationFn: (tokenId: string) => mcpTokensApi.revoke(tokenId),
    onSuccess: () => {
      toast.success("Token revoked");
      refresh();
    },
    onError: (err) => toast.error(errorMessage(err, "Couldn't revoke the token")),
  });
  const resume = useMutation({
    mutationFn: (tokenId: string) => agentSessionsApi.resume(tokenId),
    onSuccess: () => {
      toast.success("Agent resumed");
      refresh();
    },
    onError: (err) => toast.error(errorMessage(err, "Couldn't resume the agent")),
  });

  const back = (
    <Link
      href="/agent-sessions"
      className="mb-3 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground lg:hidden"
    >
      <ArrowLeft className="h-3.5 w-3.5" />
      Agent Sessions
    </Link>
  );

  if (query.isLoading) {
    return (
      <div className="flex flex-col gap-3 p-4 md:p-6">
        <Skeleton className="h-6 w-64" />
        <Skeleton className="h-4 w-48" />
      </div>
    );
  }
  if (query.isError || !query.data) {
    return (
      <div className="p-4 md:p-6">
        {back}
        <ErrorState title="Couldn't load this session" onRetry={() => void query.refetch()} />
      </div>
    );
  }

  const session = query.data;
  const paused = session.token_paused && !session.token_revoked;
  return (
    <div className="flex flex-col gap-5 p-4 md:p-6">
      <div>
        {back}
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="heading-page truncate">
              {session.client_name} · {session.project_name ?? "deleted project"}
            </h2>
            <SessionLiveness session={session} now={now} />
            <ProjectContextLine session={session} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {paused ? (
              <Button size="sm" disabled={resume.isPending} onClick={() => resume.mutate(session.token_id)}>
                Resume agent
              </Button>
            ) : null}
            <Button
              variant="outline"
              size="sm"
              disabled={!session.live || end.isPending}
              onClick={() => setConfirm("end")}
            >
              End session
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={session.token_revoked || revokeToken.isPending}
              onClick={() => setConfirm("revoke")}
            >
              Revoke token
            </Button>
          </div>
        </div>
        {paused ? (
          <p className="mt-2 text-sm text-muted-foreground">
            This agent is paused: its calls are refused until you resume it. Its token stays valid, so nothing needs
            reconfiguring.
          </p>
        ) : null}
      </div>

      <div className="flex flex-col gap-5 xl:flex-row-reverse xl:items-start">
        <div className="xl:w-72 xl:shrink-0">
          <GrantsRail sessionId={session.id} />
        </div>
        <div className="min-w-0 flex-1">
          <SessionTimeline
            sessionId={session.id}
            startedAt={session.started_at}
            retentionDays={session.event_retention_days ?? 0}
          />
        </div>
      </div>

      <ConfirmDialog
        open={confirm === "end"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title={`End this ${session.client_name} session?`}
        description="Its grants are revoked now. The agent can keep working: its next call starts a new session, and any key it needs must be approved again."
        confirmLabel="End session"
        onConfirm={() => end.mutate()}
      />
      <ConfirmDialog
        open={confirm === "revoke"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title={`Revoke the token "${session.token_name ?? "this token"}"?`}
        description="The agent is disconnected for good and every session on this token ends. To reconnect it, create a new token and reconfigure the agent."
        confirmLabel="Revoke token"
        onConfirm={() => revokeToken.mutate(session.token_id)}
      />
    </div>
  );
}
