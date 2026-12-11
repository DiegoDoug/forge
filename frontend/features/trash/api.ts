import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";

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

/** One page of the trash, newest deletion first. */
export interface TrashList {
  items: TrashItem[];
  /** Every trashed item, across all pages. */
  total: number;
  /** Offset of the next page; null on the last one. */
  next_offset: number | null;
  retention_days: number;
}

export const TRASH_PAGE_SIZE = 50;

export const trashKeys = {
  all: ["trash"] as const,
};

export const trashApi = {
  list: (offset = 0, limit = TRASH_PAGE_SIZE) =>
    api.get<TrashList>(`/api/trash?offset=${offset}&limit=${limit}`),
  restore: (type: TrashItemType, id: string) =>
    api.post<{ type: TrashItemType; id: string; title: string }>(`/api/trash/${type}/${id}/restore`),
  deleteForever: (type: TrashItemType, id: string) => api.delete<void>(`/api/trash/${type}/${id}`),
};

/** Where a live note or document opens (same deep links as the Knowledge Hub). */
export function itemHref(type: TrashItemType, id: string): string {
  return type === "document" ? `/notes?doc=${id}` : `/notes?view=board&open=${id}`;
}

/** The trash a page at a time: fetchNextPage loads the next 50. */
export function useTrash() {
  return useInfiniteQuery({
    queryKey: trashKeys.all,
    queryFn: ({ pageParam }) => trashApi.list(pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => last.next_offset ?? undefined,
  });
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
