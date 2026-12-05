import { api } from "@/lib/api-client";

export interface McpToken {
  id: string;
  name: string;
  scopes: string[];
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  /** Agent Sessions v1: the project this token is bound to, if any. */
  project_id: string | null;
  /** Set by "Deny & end session" until "Resume agent" (D27). */
  paused_at: string | null;
}

export interface McpTokenCreated extends McpToken {
  token: string;
}

export const MCP_SCOPES: { value: string; label: string; disabled?: boolean }[] = [
  { value: "forge:read", label: "Read" },
  { value: "forge:write", label: "Write" },
  { value: "forge:delete", label: "Delete" },
  // Only for a project-bound token: lets the agent ask for that project's keys.
  { value: "forge:secrets", label: "Secrets (ask for keys)" },
];

export const PROJECT_ONLY_SCOPES = new Set(["forge:secrets"]);

export const mcpTokensApi = {
  list: () => api.get<McpToken[]>("/api/mcp/tokens"),
  create: (name: string, scopes: string[], projectId: string | null = null) =>
    api.post<McpTokenCreated>("/api/mcp/tokens", { name, scopes, project_id: projectId }),
  revoke: (id: string) => api.delete<void>(`/api/mcp/tokens/${id}`),
};
