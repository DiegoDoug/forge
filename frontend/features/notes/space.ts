// The Notes space's URL contract (M2). Pure, so node --test covers it.
//
// Carried in the URL: view, type, tag_id (repeatable), project_id, open (a
// note to highlight on the board) and doc (a document open in the editor
// pane). The search text is deliberately NOT here: it stays in component
// state so a pasted or typed query never lands in a URL, history or a log
// (learning palette-query-in-url).

export type SpaceType = "all" | "note" | "document";
export type SpaceView = "list" | "board";

export interface SpaceState {
  view: SpaceView;
  type: SpaceType;
  tagIds: string[];
  projectId: string | null;
  open: string | null;
  doc: string | null;
}

const TYPES: SpaceType[] = ["all", "note", "document"];

export function readSpaceParams(params: URLSearchParams): SpaceState {
  const view: SpaceView = params.get("view") === "board" ? "board" : "list";
  const rawType = params.get("type") as SpaceType | null;
  const type: SpaceType = rawType && TYPES.includes(rawType) ? rawType : "all";
  return {
    view,
    // Board view shows notes only: documents have no position or colour.
    type: view === "board" ? "note" : type,
    tagIds: params.getAll("tag_id").filter(Boolean),
    projectId: params.get("project_id") || null,
    open: params.get("open") || null,
    doc: view === "board" ? null : params.get("doc") || null,
  };
}

export function spaceHref(state: SpaceState): string {
  const search = new URLSearchParams();
  if (state.view === "board") search.set("view", "board");
  // In Board view the type is implied (notes), so it is not written.
  else if (state.type !== "all") search.set("type", state.type);
  for (const tagId of state.tagIds) search.append("tag_id", tagId);
  if (state.projectId) search.set("project_id", state.projectId);
  if (state.view === "board" && state.open) search.set("open", state.open);
  if (state.view === "list" && state.doc) search.set("doc", state.doc);
  const qs = search.toString();
  return qs ? `/notes?${qs}` : "/notes";
}

/** Switching views: Board forces Notes; leaving it restores the type held before. */
export function switchView(state: SpaceState, view: SpaceView, typeBeforeBoard: SpaceType): SpaceState {
  if (view === state.view) return state;
  if (view === "board") return { ...state, view, type: "note", doc: null };
  return { ...state, view, type: typeBeforeBoard, open: null };
}

/** Where a list row opens: a note on the board, a document in the editor pane. */
export function itemState(state: SpaceState, item: { type: "note" | "document"; id: string }): SpaceState {
  return item.type === "note"
    ? { ...state, view: "board", type: "note", open: item.id, doc: null }
    : { ...state, view: "list", doc: item.id, open: null };
}

export function hasActiveFilters(state: SpaceState, query: string): boolean {
  return Boolean(query.trim() || (state.view === "list" && state.type !== "all") || state.tagIds.length || state.projectId);
}

export function clearFilters(state: SpaceState): SpaceState {
  return { ...state, type: state.view === "board" ? "note" : "all", tagIds: [], projectId: null };
}

/**
 * Old Documents and Knowledge URLs, mapped into the Notes space. The search
 * text (`q`) is dropped on purpose: a query in an old link must not be
 * carried into a new URL.
 */
export function legacyRedirect(from: "documents" | "knowledge", params: URLSearchParams): string {
  const state: SpaceState = {
    view: "list",
    type: "all",
    tagIds: [],
    projectId: params.get("project_id") || null,
    open: null,
    doc: null,
  };
  if (from === "documents") {
    state.type = "document";
    state.doc = params.get("open") || null;
  } else {
    const rawType = params.get("type") as SpaceType | null;
    state.type = rawType && TYPES.includes(rawType) ? rawType : "all";
    state.tagIds = params.getAll("tag_id").filter(Boolean);
  }
  return spaceHref(state);
}
