import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api-client";

export type SecretType =
  | "password"
  | "api_key"
  | "ssh_key"
  | "jwt_secret"
  | "oauth_secret"
  | "env_var"
  | "note"
  | "other";

export interface Tag {
  id: string;
  name: string;
  color: string;
}

export interface Folder {
  id: string;
  name: string;
  parent_id: string | null;
  created_at: string;
}

export interface SecretMetadata {
  username: string | null;
  url: string | null;
  notes: string | null;
}

export interface SecretSummary {
  id: string;
  name: string;
  type: SecretType;
  folder_id: string | null;
  project_id: string | null;
  tags: Tag[];
  favorite: boolean;
  /** Agents may ask for it (Agent Sessions). */
  agent_enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface SecretDetail extends SecretSummary {
  value: string | null;
  metadata: SecretMetadata;
}

export interface SecretMatch {
  name: string;
  secret_id: string | null;
  value_matches: boolean;
}

export interface SecretVersion {
  id: string;
  created_at: string;
}

export interface SecretCreateInput {
  name: string;
  type: SecretType;
  value: string;
  folder_id?: string | null;
  project_id?: string | null;
  tag_ids?: string[];
  metadata?: Partial<SecretMetadata>;
  favorite?: boolean;
}

export interface SecretUpdateInput {
  name?: string;
  type?: SecretType;
  value?: string;
  folder_id?: string | null;
  project_id?: string | null;
  tag_ids?: string[];
  metadata?: Partial<SecretMetadata>;
  favorite?: boolean;
}

export type AgentAuthStyle = "bearer" | "header" | "basic";

export interface AgentAccessInput {
  enabled: boolean;
  allowed_hosts: string[];
  auth_style: AgentAuthStyle | null;
  auth_header: string | null;
  basic_role: "username" | "password" | null;
  basic_username: string | null;
}

export interface AgentUse {
  session_id: string;
  client_name: string | null;
  method: string | null;
  host: string | null;
  path: string | null;
  status_code: number | null;
  outcome: string | null;
  created_at: string;
}

export interface AgentAccess extends AgentAccessInput {
  /** Why agent access can't be turned on (no project, value too short), or null. */
  unavailable_reason: string | null;
  recent_use: AgentUse[];
}

export const secretsApi = {
  listSecrets: (params?: { folder_id?: string; tag_id?: string; project_id?: string; q?: string }) => {
    const search = new URLSearchParams();
    if (params?.folder_id) search.set("folder_id", params.folder_id);
    if (params?.tag_id) search.set("tag_id", params.tag_id);
    if (params?.project_id) search.set("project_id", params.project_id);
    if (params?.q) search.set("q", params.q);
    const qs = search.toString();
    return api.get<SecretSummary[]>(`/api/secrets/secrets${qs ? `?${qs}` : ""}`);
  },
  getSecret: (id: string, reveal = false) =>
    api.get<SecretDetail>(`/api/secrets/secrets/${id}${reveal ? "?reveal=true" : ""}`),
  createSecret: (input: SecretCreateInput) => api.post<SecretDetail>("/api/secrets/secrets", input),
  /** Existing secrets by name, and whether each stored value equals the given one (compared on the server). */
  matchSecrets: (items: { name: string; value: string }[]) =>
    api.post<SecretMatch[]>("/api/secrets/secrets/match", { items }),
  updateSecret: (id: string, input: SecretUpdateInput) => api.patch<SecretDetail>(`/api/secrets/secrets/${id}`, input),
  deleteSecret: (id: string) => api.delete<void>(`/api/secrets/secrets/${id}`),
  listVersions: (id: string) => api.get<SecretVersion[]>(`/api/secrets/secrets/${id}/versions`),
  revealVersion: (id: string, versionId: string) =>
    api.get<{ id: string; value: string; created_at: string }>(`/api/secrets/secrets/${id}/versions/${versionId}`),

  getAgentAccess: (id: string) => api.get<AgentAccess>(`/api/secrets/secrets/${id}/agent-access`),
  setAgentAccess: (id: string, input: AgentAccessInput) =>
    api.put<AgentAccess>(`/api/secrets/secrets/${id}/agent-access`, input),

  listFolders: () => api.get<Folder[]>("/api/secrets/folders"),
  createFolder: (name: string, parentId?: string | null) =>
    api.post<Folder>("/api/secrets/folders", { name, parent_id: parentId ?? null }),
  deleteFolder: (id: string) => api.delete<void>(`/api/secrets/folders/${id}`),

  listTags: () => api.get<Tag[]>("/api/secrets/tags"),
  createTag: (name: string, color?: string) => api.post<Tag>("/api/secrets/tags", { name, color }),
  deleteTag: (id: string) => api.delete<void>(`/api/secrets/tags/${id}`),
};

export function useSecrets(params?: { folder_id?: string; tag_id?: string; project_id?: string; q?: string }) {
  return useQuery({ queryKey: ["secrets", "secrets", params], queryFn: () => secretsApi.listSecrets(params) });
}

export function useFolders() {
  return useQuery({ queryKey: ["secrets", "folders"], queryFn: secretsApi.listFolders });
}

export function useTags() {
  return useQuery({ queryKey: ["secrets", "tags"], queryFn: secretsApi.listTags });
}

export function useSecretsMutations() {
  const qc = useQueryClient();
  const invalidate = () => qc.invalidateQueries({ queryKey: ["secrets"] });

  return {
    createSecret: useMutation({ mutationFn: secretsApi.createSecret, onSuccess: invalidate }),
    updateSecret: useMutation({
      mutationFn: ({ id, input }: { id: string; input: SecretUpdateInput }) => secretsApi.updateSecret(id, input),
      onSuccess: invalidate,
    }),
    deleteSecret: useMutation({ mutationFn: secretsApi.deleteSecret, onSuccess: invalidate }),
    createFolder: useMutation({
      mutationFn: ({ name, parentId }: { name: string; parentId?: string | null }) =>
        secretsApi.createFolder(name, parentId),
      onSuccess: invalidate,
    }),
    deleteFolder: useMutation({ mutationFn: secretsApi.deleteFolder, onSuccess: invalidate }),
    createTag: useMutation({
      mutationFn: ({ name, color }: { name: string; color?: string }) => secretsApi.createTag(name, color),
      onSuccess: invalidate,
    }),
    deleteTag: useMutation({ mutationFn: secretsApi.deleteTag, onSuccess: invalidate }),
  };
}
