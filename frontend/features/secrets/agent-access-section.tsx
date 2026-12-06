"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle } from "lucide-react";
import { toast } from "sonner";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { formatRelativeTime } from "@/lib/format";
import { secretsApi, type AgentAccess, type AgentAccessInput, type AgentAuthStyle } from "./api";

const AUTH_STYLE_LABELS: Record<AgentAuthStyle, string> = {
  bearer: "Authorization: Bearer <key>",
  header: "Custom header",
  basic: "HTTP Basic",
};

// Mirrors the server's rules for a quick inline answer; the server decides.
const hostSchema = z
  .string()
  .regex(/^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+(:\d{1,5})?$/, "Use a host name like api.github.com, without https:// or a path");
const headerSchema = z
  .string()
  .regex(/^[A-Za-z0-9!#$%&'*+.^_`|~-]+$/, "Use a valid HTTP header name, such as X-Api-Key");

function parseHosts(text: string): string[] {
  return text
    .split(/[\s,]+/)
    .map((h) => h.trim().toLowerCase())
    .filter(Boolean);
}

function toDraft(access: AgentAccess): AgentAccessInput & { hostsText: string } {
  return {
    enabled: access.enabled,
    allowed_hosts: access.allowed_hosts,
    hostsText: access.allowed_hosts.join("\n"),
    auth_style: access.auth_style ?? "bearer",
    auth_header: access.auth_header,
    basic_role: access.basic_role ?? "password",
    basic_username: access.basic_username,
  };
}

/**
 * "Agent access" in the secret detail sheet (design review 7C; D9, D21).
 * Off by default; only for a project's secrets of 16+ characters, and
 * disabled with the reason shown otherwise. Agents can then *ask* for the
 * key for the allowed hosts; every use still needs an approval.
 */
export function AgentAccessSection({ secretId }: { secretId: string }) {
  const query = useQuery({
    queryKey: ["secrets", "secret", secretId, "agent-access"],
    queryFn: () => secretsApi.getAgentAccess(secretId),
  });

  if (query.isLoading) return <p className="text-xs text-muted-foreground">Loading agent access…</p>;
  if (query.isError || !query.data) {
    return (
      <p className="flex items-center gap-2 text-xs">
        Couldn&apos;t load agent access.
        <Button variant="link" size="xs" className="h-auto p-0" onClick={() => void query.refetch()}>
          Retry
        </Button>
      </p>
    );
  }
  // Keyed so a saved or refetched server state resets the form.
  return <AgentAccessForm key={JSON.stringify(query.data)} secretId={secretId} access={query.data} />;
}

function AgentAccessForm({ secretId, access }: { secretId: string; access: AgentAccess }) {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState(() => toDraft(access));
  const [errors, setErrors] = useState<Record<string, string>>({});

  const save = useMutation({
    mutationFn: (input: AgentAccessInput) => secretsApi.setAgentAccess(secretId, input),
    onSuccess: (saved) => {
      queryClient.setQueryData(["secrets", "secret", secretId, "agent-access"], saved);
      toast.success(saved.enabled ? "Agent access saved" : "Agent access turned off");
    },
  });

  const unavailable = access.unavailable_reason;
  const hosts = parseHosts(draft.hostsText);

  function validate(): AgentAccessInput | null {
    const next: Record<string, string> = {};
    for (const host of hosts) {
      const result = hostSchema.safeParse(host);
      if (!result.success) {
        next.hosts = `${host}: ${result.error.issues[0].message}`;
        break;
      }
    }
    if (draft.enabled && hosts.length === 0) next.hosts = "Add at least one allowed host";
    if (draft.auth_style === "header") {
      const result = headerSchema.safeParse((draft.auth_header ?? "").trim());
      if (!result.success) next.header = result.error.issues[0].message;
    }
    setErrors(next);
    if (Object.keys(next).length) return null;
    return {
      enabled: draft.enabled,
      allowed_hosts: hosts,
      auth_style: draft.auth_style,
      auth_header: draft.auth_style === "header" ? (draft.auth_header ?? "").trim() : null,
      basic_role: draft.auth_style === "basic" ? draft.basic_role : null,
      basic_username:
        draft.auth_style === "basic" && draft.basic_role === "password" ? (draft.basic_username ?? "") : null,
    };
  }

  const switchId = `agent-access-${secretId}`;
  return (
    <section aria-labelledby={`${switchId}-title`} className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <span id={`${switchId}-title`} className="text-xs font-medium text-muted-foreground">
          Agent access
        </span>
        <div className="flex items-center gap-2">
          {/* The switch announces its own state; its name is the section's. */}
          <span className="text-xs" aria-hidden>
            {draft.enabled ? "On" : "Off"}
          </span>
          <Switch
            id={switchId}
            aria-labelledby={`${switchId}-title`}
            aria-describedby={unavailable && !access.enabled ? `${switchId}-unavailable` : undefined}
            checked={draft.enabled}
            disabled={Boolean(unavailable) && !draft.enabled}
            onCheckedChange={(checked) => setDraft((d) => ({ ...d, enabled: checked }))}
          />
        </div>
      </div>

      {unavailable && !access.enabled ? (
        <p id={`${switchId}-unavailable`} className="text-xs text-muted-foreground">
          {unavailable}.
        </p>
      ) : access.enabled ? (
        <p className="text-xs">
          Agents can request this key for <span className="font-mono">{access.allowed_hosts.join(", ")}</span>. Each
          use needs your approval.
        </p>
      ) : (
        <p className="text-xs text-muted-foreground">Agents can&apos;t use this key.</p>
      )}

      {draft.enabled ? (
        <>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${switchId}-hosts`} className="text-xs">
              Allowed hosts (one per line)
            </Label>
            <Textarea
              id={`${switchId}-hosts`}
              rows={2}
              className="font-mono text-xs"
              placeholder="api.github.com"
              value={draft.hostsText}
              aria-invalid={Boolean(errors.hosts)}
              aria-describedby={errors.hosts ? `${switchId}-hosts-error` : undefined}
              onChange={(e) => setDraft((d) => ({ ...d, hostsText: e.target.value }))}
            />
            {errors.hosts ? (
              <p id={`${switchId}-hosts-error`} className="text-xs text-destructive">
                {errors.hosts}
              </p>
            ) : null}
          </div>

          <div className="flex flex-col gap-1.5">
            <Label className="text-xs">How the key is sent</Label>
            <Select
              value={draft.auth_style ?? "bearer"}
              onValueChange={(v) => v && setDraft((d) => ({ ...d, auth_style: v as AgentAuthStyle }))}
            >
              <SelectTrigger className="w-full" aria-label="How the key is sent">
                <SelectValue>{AUTH_STYLE_LABELS[draft.auth_style ?? "bearer"]}</SelectValue>
              </SelectTrigger>
              <SelectContent>
                {(Object.keys(AUTH_STYLE_LABELS) as AgentAuthStyle[]).map((style) => (
                  <SelectItem key={style} value={style}>
                    {AUTH_STYLE_LABELS[style]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {draft.auth_style === "header" ? (
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${switchId}-header`} className="text-xs">
                Header name
              </Label>
              <Input
                id={`${switchId}-header`}
                className="font-mono text-xs"
                placeholder="X-Api-Key"
                value={draft.auth_header ?? ""}
                aria-invalid={Boolean(errors.header)}
                aria-describedby={errors.header ? `${switchId}-header-error` : undefined}
                onChange={(e) => setDraft((d) => ({ ...d, auth_header: e.target.value }))}
              />
              {errors.header ? (
                <p id={`${switchId}-header-error`} className="text-xs text-destructive">
                  {errors.header}
                </p>
              ) : null}
            </div>
          ) : null}

          {draft.auth_style === "basic" ? (
            <div className="flex flex-col gap-2">
              <fieldset className="flex gap-4 text-xs">
                <legend className="mb-1 text-xs">This secret is the</legend>
                {(["password", "username"] as const).map((role) => (
                  <label key={role} className="flex items-center gap-1.5">
                    <input
                      type="radio"
                      name={`${switchId}-basic-role`}
                      checked={draft.basic_role === role}
                      onChange={() => setDraft((d) => ({ ...d, basic_role: role }))}
                    />
                    {role}
                  </label>
                ))}
              </fieldset>
              {draft.basic_role === "password" ? (
                <Input
                  aria-label="Username"
                  className="font-mono text-xs"
                  placeholder="Username"
                  value={draft.basic_username ?? ""}
                  onChange={(e) => setDraft((d) => ({ ...d, basic_username: e.target.value }))}
                />
              ) : null}
            </div>
          ) : null}

          <p className="flex gap-2 rounded-lg border border-[var(--warning-border)] bg-[var(--warning-subtle)] px-3 py-2 text-xs">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
            <span>
              If this key can create other keys or tokens (an admin or account key), an agent you allow could mint
              new credentials that Forge never sees and can&apos;t revoke. Prefer a narrowly scoped key.
            </span>
          </p>
        </>
      ) : null}

      {save.isError ? (
        <p role="alert" className="text-xs text-destructive">
          {save.error instanceof Error ? save.error.message : "Couldn't save agent access"}
        </p>
      ) : null}

      {draft.enabled !== access.enabled || draft.enabled ? (
        <Button
          size="sm"
          className="w-fit"
          disabled={save.isPending}
          onClick={() => {
            const input = validate();
            if (input) save.mutate(input);
          }}
        >
          Save agent access
        </Button>
      ) : null}

      {access.recent_use.length > 0 ? (
        <div className="flex flex-col gap-1.5">
          <span className="text-xs font-medium text-muted-foreground">Recent agent use</span>
          <ul className="flex flex-col divide-y divide-border rounded-lg border border-border">
            {access.recent_use.map((use, i) => (
              <li key={`${use.session_id}-${i}`} className="flex flex-col gap-0.5 px-3 py-1.5 text-xs">
                <span className="font-mono break-all">
                  {use.method} {use.host}
                  {use.path} {use.status_code !== null ? `→ ${use.status_code}` : `→ ${use.outcome ?? "failed"}`}
                </span>
                <span className="text-muted-foreground">
                  {use.client_name ?? "Agent"} · {formatRelativeTime(use.created_at)}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
