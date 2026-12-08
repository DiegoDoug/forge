import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api-client";

export type TrashItemType = "note" | "document";

/** A deleted note or document, from the browser or an MCP token (GET /api/trash). */
export interface TrashItem {
  type: TrashItemType;
  id: string;
  title: string;
  excerpt: string;
  project_id: string | null;
  deleted_at: string;
  /** When the hourly purge deletes it for good. */
  purge_at: string;
  deleted_by_token_id: string | null;
  /** The MCP token's name; null for a browser delete or once the token is deleted. */
  deleted_by_token_name: string | null;
}

export interface TrashList {
  items: TrashItem[];
  retention_days: number;
}

export const trashKeys = {
  all: ["trash"] as const,
};

export const trashApi = {
  list: () => api.get<TrashList>("/api/trash"),
  restore: (type: TrashItemType, id: string) =>
    api.post<{ type: TrashItemType; id: string; title: string }>(`/api/trash/${type}/${id}/restore`),
  deleteForever: (type: TrashItemType, id: string) => api.delete<void>(`/api/trash/${type}/${id}`),
};

/** Where a live note or document opens (same deep links as the Knowledge Hub). */
export function itemHref(type: TrashItemType, id: string): string {
  return type === "document" ? `/documents?open=${id}` : `/notes?open=${id}`;
}

export function useTrash() {
  return useQuery({ queryKey: trashKeys.all, queryFn: () => trashApi.list() });
}

export function useTrashMutations() {
  const qc = useQueryClient();
  // A restore or purge changes every list that shows notes/documents. (An
  // open Agent Sessions timeline keeps its rows' "In trash" state until it
  // reloads: it holds its events itself, outside the query cache.)
  const invalidate = () => {
    for (const key of [trashKeys.all, ["notes"], ["documents"], ["knowledge"], ["projects"]]) {
      qc.invalidateQueries({ queryKey: key });
    }
  };
  return {
    restore: useMutation({
      mutationFn: ({ type, id }: { type: TrashItemType; id: string }) => trashApi.restore(type, id),
      onSuccess: invalidate,
    }),
    deleteForever: useMutation({
      mutationFn: ({ type, id }: { type: TrashItemType; id: string }) => trashApi.deleteForever(type, id),
      onSuccess: invalidate,
    }),
  };
}
