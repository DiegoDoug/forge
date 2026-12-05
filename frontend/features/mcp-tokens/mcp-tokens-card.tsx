"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { CopyButton } from "@/components/copy-button";
import { StatusBadge } from "@/components/status-badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { ToolCard } from "@/components/tool-card";
import { formatRelativeTime } from "@/lib/format";
import { MCP_SCOPES, PROJECT_ONLY_SCOPES, mcpTokensApi, type McpToken } from "@/features/mcp-tokens/api";
import { agentSessionsApi, mcpAddCommand } from "@/features/agent-sessions/api";
import { NotificationPrompt } from "@/features/agent-sessions/notification-settings";
import { ProjectPicker } from "@/features/projects/project-picker";
import { useProjects } from "@/features/projects/api";

export function McpTokensCard() {
  const queryClient = useQueryClient();
  const tokensQuery = useQuery({ queryKey: ["mcp-tokens"], queryFn: mcpTokensApi.list });
  const projectsQuery = useProjects();
  const projectNames = new Map((projectsQuery.data ?? []).map((p) => [p.id, p.name]));

  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>(["forge:read"]);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [createdToken, setCreatedToken] = useState<{ name: string; token: string; bound: boolean } | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<McpToken | null>(null);

  const createMutation = useMutation({
    mutationFn: () =>
      mcpTokensApi.create(
        name.trim(),
        projectId ? scopes : scopes.filter((s) => !PROJECT_ONLY_SCOPES.has(s)),
        projectId,
      ),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ["mcp-tokens"] });
      setCreatedToken({ name: result.name, token: result.token, bound: Boolean(result.project_id) });
      setName("");
      setScopes(["forge:read"]);
      setProjectId(null);
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Failed to create token"),
  });

  const revokeMutation = useMutation({
    mutationFn: (id: string) => mcpTokensApi.revoke(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["mcp-tokens"] });
      toast.success("Token revoked");
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Failed to revoke token"),
    onSettled: () => setRevokeTarget(null),
  });

  const resumeMutation = useMutation({
    mutationFn: (id: string) => agentSessionsApi.resume(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["mcp-tokens"] });
      queryClient.invalidateQueries({ queryKey: ["agent-sessions"] });
      toast.success("Agent resumed");
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Failed to resume the agent"),
  });

  function toggleScope(scope: string, checked: boolean) {
    setScopes((prev) => (checked ? [...prev, scope] : prev.filter((s) => s !== scope)));
  }

  const tokens = tokensQuery.data ?? [];
  const active = tokens.filter((t) => !t.revoked_at);
  const revoked = tokens.filter((t) => t.revoked_at);

  return (
    <ToolCard
      title="Claude / MCP access"
      description="Bearer tokens Claude uses to connect to Forge's MCP server — scoped and individually revocable, never the same credential as your browser session."
      className="md:col-span-2"
    >
      <div className="flex flex-col gap-4">
        {tokensQuery.isLoading ? (
          <p className="text-xs text-muted-foreground">Loading…</p>
        ) : active.length === 0 ? (
          <p className="text-xs text-muted-foreground">No active tokens yet.</p>
        ) : (
          <div className="flex flex-col gap-2">
            {active.map((token) => (
              <div
                key={token.id}
                className="flex items-center justify-between gap-3 rounded-lg border border-border px-3 py-2"
              >
                <div className="flex flex-col gap-1">
                  <span className="flex flex-wrap items-center gap-2 text-sm font-medium">
                    {token.name}
                    {token.paused_at ? <StatusBadge tone="warning">Paused</StatusBadge> : null}
                  </span>
                  {token.project_id ? (
                    <span className="text-xs text-muted-foreground">
                      Bound to {projectNames.get(token.project_id) ?? "a deleted project"}
                    </span>
                  ) : null}
                  <div className="flex flex-wrap items-center gap-1">
                    {token.scopes.length === 0 ? (
                      <span className="text-xs text-muted-foreground">no scopes</span>
                    ) : (
                      token.scopes.map((s) => (
                        <Badge key={s} variant="outline" className="text-[10px]">
                          {s}
                        </Badge>
                      ))
                    )}
                  </div>
                  <span className="text-xs text-muted-foreground">
                    Created {formatRelativeTime(token.created_at)}
                    {token.last_used_at ? ` · last used ${formatRelativeTime(token.last_used_at)}` : " · never used"}
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {token.paused_at ? (
                    <Button
                      size="sm"
                      disabled={resumeMutation.isPending}
                      onClick={() => resumeMutation.mutate(token.id)}
                    >
                      Resume agent
                    </Button>
                  ) : null}
                  <Button variant="outline" size="sm" onClick={() => setRevokeTarget(token)}>
                    Revoke
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}

        {revoked.length > 0 ? (
          <details className="text-xs text-muted-foreground">
            <summary className="cursor-pointer select-none">
              {revoked.length} revoked token{revoked.length === 1 ? "" : "s"}
            </summary>
            <div className="mt-2 flex flex-col gap-1">
              {revoked.map((token) => (
                <div key={token.id} className="flex items-center justify-between">
                  <span>{token.name}</span>
                  <span>revoked {token.revoked_at ? formatRelativeTime(token.revoked_at) : ""}</span>
                </div>
              ))}
            </div>
          </details>
        ) : null}

        <Separator />

        <div className="flex flex-col gap-2">
          <Label htmlFor="mcp-token-name" className="text-xs text-muted-foreground">
            New token name
          </Label>
          <Input
            id="mcp-token-name"
            placeholder="e.g. Claude Code — dev laptop"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <div className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">Project</span>
            <ProjectPicker value={projectId} onChange={setProjectId} className="w-full sm:w-72" />
            <span className="text-xs text-muted-foreground">
              {projectId
                ? "The agent works only in this project, and can ask for its keys if you allow Secrets."
                : "Bind to a project for agent keys and the Agent Sessions timeline."}
            </span>
          </div>
          <div className="flex flex-wrap gap-3">
            {MCP_SCOPES.map((scope) => {
              const needsProject = PROJECT_ONLY_SCOPES.has(scope.value) && !projectId;
              return (
                <label key={scope.value} className="flex items-center gap-1.5 text-xs">
                  <Checkbox
                    checked={scopes.includes(scope.value) && !needsProject}
                    disabled={scope.disabled || needsProject}
                    onCheckedChange={(checked) => toggleScope(scope.value, checked === true)}
                  />
                  {scope.label}
                  {needsProject ? <span className="text-muted-foreground">(project tokens only)</span> : null}
                </label>
              );
            })}
          </div>
          <Button
            size="sm"
            className="w-fit"
            onClick={() => createMutation.mutate()}
            disabled={!name.trim() || createMutation.isPending}
          >
            <Plus className="h-3.5 w-3.5" />
            Create token
          </Button>
        </div>
      </div>

      <Dialog open={!!createdToken} onOpenChange={(open) => !open && setCreatedToken(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Token created</DialogTitle>
            <DialogDescription>
              Copy this now — it&apos;s shown exactly once and can&apos;t be retrieved again.
            </DialogDescription>
          </DialogHeader>
          <div className="flex items-center gap-2 rounded-lg border border-border bg-muted/50 p-2">
            <code className="flex-1 overflow-x-auto font-mono text-xs">{createdToken?.token}</code>
            {createdToken ? <CopyButton value={createdToken.token} label="Token copied" /> : null}
          </div>
          <div className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">Add Forge to Claude Code with this token:</span>
            <div className="flex items-start gap-2 rounded-lg border border-border bg-muted/50 p-2">
              <code className="flex-1 font-mono text-xs break-all">
                {createdToken ? mcpAddCommand(createdToken.token) : null}
              </code>
              {createdToken ? <CopyButton value={mcpAddCommand(createdToken.token)} label="Command copied" /> : null}
            </div>
          </div>
          {createdToken?.bound ? <NotificationPrompt /> : null}
          <DialogFooter showCloseButton />
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={!!revokeTarget}
        onOpenChange={(open) => !open && setRevokeTarget(null)}
        title={`Revoke "${revokeTarget?.name}"?`}
        description="Claude will no longer be able to connect using this token. This cannot be undone — provision a new token if Claude needs access again."
        confirmLabel="Revoke"
        onConfirm={() => revokeTarget && revokeMutation.mutate(revokeTarget.id)}
      />
    </ToolCard>
  );
}
