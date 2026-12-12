"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Archive, FilePlus, Plus } from "lucide-react";

import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { useDocumentMutations } from "@/features/documents/api";
import { DocumentPane } from "@/features/documents/document-pane";
import { useKnowledgeList, type KnowledgeItem } from "@/features/knowledge/api";
import { useNoteMutations, useNotes, useNoteSearch } from "@/features/notes/api";
import { NOTE_COLORS } from "@/features/notes/note-colors";
import { NotesBoard } from "@/features/notes/notes-board";
import { NotesList } from "@/features/notes/notes-list";
import { NotesToolbar } from "@/features/notes/notes-toolbar";
import {
  clearFilters,
  hasActiveFilters,
  itemState,
  readSpaceParams,
  spaceHref,
  switchView,
  type SpaceState,
  type SpaceType,
} from "@/features/notes/space";
import { cn } from "@/lib/utils";

export default function NotesPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const state = useMemo(() => readSpaceParams(new URLSearchParams(searchParams.toString())), [searchParams]);

  // The search text lives here, never in the URL (see features/notes/space.ts).
  const [query, setQuery] = useState("");
  // Pasted text never leaves the page as a search (M1 paste gate).
  const [queryGated, setQueryGated] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  // The type to restore when leaving Board view.
  const [typeBeforeBoard, setTypeBeforeBoard] = useState<SpaceType>(state.view === "list" ? state.type : "all");

  const { create: createNote } = useNoteMutations();
  const { create: createDocument } = useDocumentMutations();

  const searching = query.trim().length > 0 && !queryGated;
  const filtered = hasActiveFilters(state, searching ? query : "");

  function go(next: SpaceState, mode: "push" | "replace" = "replace") {
    if (next.view === "list") setTypeBeforeBoard(next.type);
    router[mode](spaceHref(next));
  }

  // --- List view: one query for notes and documents -------------------------
  const listQuery = useKnowledgeList(
    {
      q: searching ? query : undefined,
      type: state.type,
      tagIds: state.tagIds.length ? state.tagIds : undefined,
      projectId: state.projectId,
    },
    state.view === "list",
  );

  // --- Board view: notes keep their canvas; filters dim, never remove ------
  const notesQuery = useNotes(showArchived, state.projectId ?? undefined);
  const noteSearch = useNoteSearch(state.view === "board" && searching ? query : "");
  const boardTagQuery = useKnowledgeList(
    { type: "note", tagIds: state.tagIds, projectId: state.projectId },
    state.view === "board" && state.tagIds.length > 0,
  );
  const matchIds = useMemo(() => {
    let ids: Set<string> | null = null;
    if (searching && noteSearch.data) ids = new Set(noteSearch.data.map((n) => n.id));
    // A capped tag result would dim notes that do match, so it only dims when complete.
    if (state.tagIds.length && boardTagQuery.data && !boardTagQuery.data.truncated) {
      const tagged = new Set(boardTagQuery.data.items.map((i) => i.id));
      ids = ids ? new Set([...ids].filter((id) => tagged.has(id))) : tagged;
    }
    return ids;
  }, [searching, noteSearch.data, state.tagIds.length, boardTagQuery.data]);

  async function handleNewNote() {
    const color = NOTE_COLORS[Math.floor(Math.random() * NOTE_COLORS.length)].hex;
    const note = await createNote.mutateAsync({
      pos_x: 40 + Math.random() * 200,
      pos_y: 40 + Math.random() * 120,
      color,
      project_id: state.projectId ?? undefined,
    });
    router.push(spaceHref({ ...switchView(state, "board", state.type), open: note.id }));
  }

  async function handleNewDocument() {
    const doc = await createDocument.mutateAsync({ title: "", content: "", project_id: state.projectId ?? undefined });
    const listState = state.view === "board" ? switchView(state, "list", typeBeforeBoard) : state;
    router.push(spaceHref({ ...listState, doc: doc.id }));
  }

  // Deep link from Home's quick actions (?new=1): start a note once, then
  // drop the param so a refresh or Back does not create another.
  const consumedNewParam = useRef(false);
  useEffect(() => {
    if (searchParams.get("new") && !consumedNewParam.current) {
      consumedNewParam.current = true;
      void handleNewNote();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const hrefFor = (item: KnowledgeItem) => spaceHref(itemState(state, item));

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Notes"
        description="Notes and documents in one place: search, tag, link, or lay notes out on a board"
        actions={
          <>
            {state.view === "board" ? (
              <Button
                variant={showArchived ? "secondary" : "outline"}
                size="sm"
                aria-pressed={showArchived}
                onClick={() => setShowArchived((s) => !s)}
              >
                <Archive className="h-4 w-4" />
                {showArchived ? "Viewing archived" : "Archived"}
              </Button>
            ) : null}
            <Button variant="outline" size="sm" onClick={handleNewDocument}>
              <FilePlus className="h-4 w-4" />
              New document
            </Button>
            <Button size="sm" onClick={handleNewNote}>
              <Plus className="h-4 w-4" />
              New note
            </Button>
          </>
        }
      />

      <NotesToolbar
        query={query}
        onQueryChange={(value, gated) => {
          setQuery(value);
          setQueryGated(gated);
        }}
        type={state.type}
        onTypeChange={(type) => go({ ...state, type })}
        tagIds={state.tagIds}
        onTagIdsChange={(tagIds) => go({ ...state, tagIds })}
        projectId={state.projectId}
        onProjectChange={(projectId) => go({ ...state, projectId })}
        view={state.view}
        onViewChange={(view) => go(switchView(state, view, typeBeforeBoard), "push")}
        filtered={filtered}
        onClearFilters={() => {
          setQuery("");
          setQueryGated(false);
          go(clearFilters(state));
        }}
      />

      {state.view === "board" ? (
        <>
          <p className="data-meta border-b border-border px-3 py-1.5">Docs are hidden in Board view.</p>
          <NotesBoard
            notes={notesQuery.data ?? []}
            highlightId={state.open}
            isLoading={notesQuery.isLoading || (searching && noteSearch.isLoading)}
            isError={notesQuery.isError}
            onRetry={() => notesQuery.refetch()}
            matchIds={matchIds}
          />
        </>
      ) : (
        <div className="flex min-h-0 flex-1">
          <div
            className={cn(
              "min-h-0 overflow-y-auto",
              state.doc ? "hidden w-96 shrink-0 border-r border-border lg:block" : "flex-1",
            )}
          >
            <NotesList
              data={listQuery.data}
              isLoading={listQuery.isLoading}
              isError={listQuery.isError}
              onRetry={() => listQuery.refetch()}
              filtered={filtered}
              onClearFilters={() => {
                setQuery("");
                setQueryGated(false);
                go(clearFilters(state));
              }}
              onNewNote={handleNewNote}
              onNewDocument={handleNewDocument}
              hrefFor={hrefFor}
              selectedDocId={state.doc}
            />
          </div>
          {state.doc ? (
            <DocumentPane key={state.doc} documentId={state.doc} onClose={() => go({ ...state, doc: null }, "push")} />
          ) : null}
        </div>
      )}
    </div>
  );
}
