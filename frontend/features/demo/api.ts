import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api-client";

export interface DemoCounts {
  secrets: number;
  notes: number;
  documents: number;
}

export interface DemoStatus {
  /** True while the vault and the Notes space are empty: "Load demo data" is offered. */
  can_load: boolean;
  /** Items tagged `demo` right now. */
  loaded: DemoCounts;
}

export const demoApi = {
  status: () => api.get<DemoStatus>("/api/demo"),
  load: () => api.post<DemoCounts>("/api/demo/load"),
  remove: () => api.delete<DemoCounts>("/api/demo"),
};

export function useDemoStatus() {
  return useQuery({ queryKey: ["demo"], queryFn: demoApi.status });
}

export function useDemoMutations() {
  const qc = useQueryClient();
  // Demo data touches secrets, notes, documents, tags and Home: refresh everything.
  const refresh = () => qc.invalidateQueries();
  return {
    load: useMutation({ mutationFn: demoApi.load, onSuccess: refresh }),
    remove: useMutation({ mutationFn: demoApi.remove, onSuccess: refresh }),
  };
}

export function describeCounts(counts: DemoCounts): string {
  const parts = [
    counts.secrets && `${counts.secrets} secret${counts.secrets === 1 ? "" : "s"}`,
    counts.notes && `${counts.notes} note${counts.notes === 1 ? "" : "s"}`,
    counts.documents && `${counts.documents} document${counts.documents === 1 ? "" : "s"}`,
  ].filter(Boolean);
  return parts.length ? parts.join(", ") : "nothing";
}
