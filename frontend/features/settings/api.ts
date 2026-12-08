import { api } from "@/lib/api-client";

export interface AboutInfo {
  name: string;
  version: string;
  environment: string;
}

export interface BackupBundle {
  /** 2 adds `settings`; a version 1 file still imports and leaves the settings alone. */
  version: number;
  exported_at: string;
  /** What the export had to leave out (e.g. an overlong saved theme); ignored on import. */
  warnings?: string[];
  settings?: { theme?: string; agent_event_retention_days?: number | null };
  folders: unknown[];
  tags: unknown[];
  secrets: unknown[];
  notes: unknown[];
}

/** How long Agent Sessions timeline events are kept (GET/PUT /api/settings/agent-event-retention). */
export interface AgentEventRetention {
  /** In effect: stored_days, else default_days. 0 keeps every event. */
  days: number;
  /** Saved in Settings; null means the FORGE_AGENT_EVENT_RETENTION_DAYS default applies. */
  stored_days: number | null;
  default_days: number;
  max_days: number;
}

/** The theme saved on the server; it wins over the browser's copy (features/settings/theme-sync.ts). */
export const themeKey = ["settings", "theme"] as const;

export const settingsApi = {
  theme: () => api.get<{ theme: string }>("/api/settings/theme"),
  about: () => api.get<AboutInfo>("/api/settings/about"),
  updateTheme: (theme: string) => api.put<{ theme: string }>("/api/settings/theme", { theme }),
  exportBackup: () => api.get<BackupBundle>("/api/settings/backup"),
  agentEventRetention: () => api.get<AgentEventRetention>("/api/settings/agent-event-retention"),
  /** null goes back to the env default. */
  setAgentEventRetention: (days: number | null) =>
    api.put<AgentEventRetention>("/api/settings/agent-event-retention", { days }),
  importBackup: (bundle: BackupBundle) => api.post<Record<string, number>>("/api/settings/backup/import", bundle),
};
