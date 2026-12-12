"use client";

import { useDraggable } from "@dnd-kit/core";
import { CSS } from "@dnd-kit/utilities";
import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Archive, ArchiveRestore, FolderKanban, Pin, PinOff, Tags, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useKnowledgeList } from "@/features/knowledge/api";
import { KnowledgeLinkPanel } from "@/features/knowledge/knowledge-link-panel";
import { KnowledgeTagPicker } from "@/features/knowledge/knowledge-tag-picker";
import { ProjectPicker } from "@/features/projects/project-picker";
import { useHeldPaste } from "@/components/held-paste/use-held-paste";
import { cn } from "@/lib/utils";
import type { Note } from "./api";
import { useNoteMutations } from "./api";
import { NOTE_COLORS } from "./note-colors";

const MIN_WIDTH = 200;
const MIN_HEIGHT = 160;

export function NoteCard({ note, highlighted, dimmed }: { note: Note; highlighted?: boolean; dimmed?: boolean }) {
  const { attributes, listeners, setNodeRef, isDragging, transform } = useDraggable({ id: note.id });
  const { update, remove } = useNoteMutations();
  const [deleteOpen, setDeleteOpen] = useState(false);
  // Note/NoteOut carries no `tags` field - the Hub's own list is the
  // source for this note's current tags (see documents/page.tsx's
  // identical pattern and comment).
  const hubNotesQuery = useKnowledgeList({ type: "note" });
  const noteTags = hubNotesQuery.data?.items.find((i) => i.id === note.id)?.tags ?? [];

  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(note.title);
  const [content, setContent] = useState(note.content);
  const [size, setSize] = useState({ width: note.width, height: note.height });
  const resizing = useRef(false);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  // Where a held paste goes once the user chooses (M3 storage routing).
  const pasteAt = useRef({ start: 0, end: 0 });
  const contentRef = useRef(content);
  contentRef.current = content;
  const heldPaste = useHeldPaste({
    projectId: note.project_id,
    insert: (text) => {
      const { start, end } = pasteAt.current;
      const current = contentRef.current;
      const next = current.slice(0, start) + text + current.slice(end);
      setContent(next);
      scheduleSave({ content: next });
      setEditing(true);
      requestAnimationFrame(() => {
        const ta = textareaRef.current;
        if (!ta) return;
        ta.focus();
        ta.selectionStart = ta.selectionEnd = start + text.length;
      });
    },
  });

  useEffect(() => {
    if (!editing) {
      setTitle(note.title);
      setContent(note.content);
    }
  }, [note.title, note.content, editing]);

  useEffect(() => {
    setSize({ width: note.width, height: note.height });
  }, [note.width, note.height]);

  function scheduleSave(patch: Partial<Note>) {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      update.mutate({ id: note.id, input: patch });
    }, 500);
  }

  function handleResizeStart(e: React.PointerEvent) {
    e.stopPropagation();
    resizing.current = true;
    const startX = e.clientX;
    const startY = e.clientY;
    const startWidth = size.width;
    const startHeight = size.height;

    function onMove(ev: PointerEvent) {
      const width = Math.max(MIN_WIDTH, startWidth + (ev.clientX - startX));
      const height = Math.max(MIN_HEIGHT, startHeight + (ev.clientY - startY));
      setSize({ width, height });
    }
    function onUp() {
      resizing.current = false;
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      setSize((current) => {
        update.mutate({ id: note.id, input: { width: current.width, height: current.height } });
        return current;
      });
    }
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  }

  return (
    <div
      ref={setNodeRef}
      style={{
        left: note.pos_x,
        top: note.pos_y,
        width: size.width,
        height: size.height,
        backgroundColor: note.color,
        zIndex: isDragging ? 50 : note.z_index,
        transform: CSS.Translate.toString(transform),
      }}
      className={cn(
        "absolute flex flex-col overflow-hidden rounded-lg text-neutral-900 shadow-md ring-1 ring-black/5",
        isDragging ? "shadow-xl" : "transition duration-150 ease-out",
        highlighted && "ring-2 ring-primary",
        // Filtering dims non-matching notes in place rather than removing
        // them, so the board's spatial layout — where the user chose to put
        // each note — stays intact while searching (Phase 10 UX elevation).
        dimmed && "opacity-30 saturate-50 hover:opacity-70",
      )}
    >
      <div
        {...listeners}
        {...attributes}
        className="flex cursor-grab items-center justify-between gap-1 px-2.5 py-1.5 active:cursor-grabbing"
      >
        <input
          value={title}
          onChange={(e) => {
            setTitle(e.target.value);
            scheduleSave({ title: e.target.value });
          }}
          placeholder="Untitled"
          className="min-w-0 flex-1 truncate bg-transparent text-sm font-medium outline-none placeholder:text-neutral-900/40"
        />
        <div
          onPointerDown={(e) => e.stopPropagation()}
          className="flex shrink-0 items-center gap-0.5"
        >
          <IconAction
            label={note.pinned ? "Unpin" : "Pin"}
            onClick={() => update.mutate({ id: note.id, input: { pinned: !note.pinned } })}
          >
            {note.pinned ? <PinOff className="h-3 w-3" /> : <Pin className="h-3 w-3" />}
          </IconAction>
          <IconAction
            label={note.archived ? "Restore" : "Archive"}
            onClick={() => update.mutate({ id: note.id, input: { archived: !note.archived } })}
          >
            {note.archived ? <ArchiveRestore className="h-3 w-3" /> : <Archive className="h-3 w-3" />}
          </IconAction>
          <Popover>
            <PopoverTrigger
              render={
                <Button
                  variant="ghost"
                  size="icon-xs"
                  title="Assign to project"
                  className={cn(
                    "text-neutral-900/60 hover:bg-black/10 hover:text-neutral-900",
                    note.project_id && "text-neutral-900",
                  )}
                />
              }
            >
              <FolderKanban className="h-3 w-3" />
            </PopoverTrigger>
            <PopoverContent className="w-48 p-2" onPointerDown={(e) => e.stopPropagation()}>
              <ProjectPicker
                value={note.project_id}
                onChange={(projectId) => update.mutate({ id: note.id, input: { project_id: projectId } })}
                className="w-full"
              />
            </PopoverContent>
          </Popover>
          <Popover>
            <PopoverTrigger
              render={
                <Button
                  variant="ghost"
                  size="icon-xs"
                  title="Tags & linked items"
                  className={cn(
                    "text-neutral-900/60 hover:bg-black/10 hover:text-neutral-900",
                    noteTags.length > 0 && "text-neutral-900",
                  )}
                />
              }
            >
              <Tags className="h-3 w-3" />
            </PopoverTrigger>
            <PopoverContent
              className="w-64 space-y-3 p-3"
              onPointerDown={(e) => e.stopPropagation()}
            >
              <div>
                <p className="mb-1 text-[11px] font-medium tracking-wide text-muted-foreground uppercase">Tags</p>
                <KnowledgeTagPicker itemType="note" itemId={note.id} tags={noteTags} />
              </div>
              <div>
                <p className="mb-1 text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
                  Linked items
                </p>
                <KnowledgeLinkPanel itemType="note" itemId={note.id} />
              </div>
            </PopoverContent>
          </Popover>
          <IconAction label="Delete" onClick={() => setDeleteOpen(true)}>
            <Trash2 className="h-3 w-3" />
          </IconAction>
        </div>
      </div>

      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        title={`Delete "${note.title || "Untitled"}"?`}
        description="The note moves to the Trash, where you can restore it for 30 days."
        confirmLabel="Move to Trash"
        onConfirm={() => {
          remove.mutate(note.id);
          setDeleteOpen(false);
        }}
      />

      {heldPaste.element}
      <div className="min-h-0 flex-1 overflow-auto px-2.5 pb-1.5">
        {editing ? (
          <textarea
            ref={textareaRef}
            autoFocus
            value={content}
            onChange={(e) => {
              setContent(e.target.value);
              scheduleSave({ content: e.target.value });
            }}
            onPaste={(e) => {
              const ta = e.currentTarget;
              const rect = ta.getBoundingClientRect();
              pasteAt.current = { start: ta.selectionStart, end: ta.selectionEnd };
              if (heldPaste.onPaste(e.clipboardData.getData("text/plain"), { left: rect.left, top: rect.top, bottom: rect.bottom })) {
                e.preventDefault();
              }
            }}
            // The held-paste chip takes focus; the note stays in edit mode.
            onBlur={() => !heldPaste.pending && setEditing(false)}
            className="h-full w-full resize-none bg-transparent text-sm outline-none"
            placeholder="Write in markdown…"
          />
        ) : (
          <div onClick={() => setEditing(true)} className="prose prose-sm h-full max-w-none cursor-text text-sm">
            {content ? (
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown>
            ) : (
              <span className="text-neutral-900/40">Click to write…</span>
            )}
          </div>
        )}
      </div>

      <div className="flex items-center justify-between px-2.5 pb-1.5">
        <div className="flex gap-1">
          {NOTE_COLORS.map(({ hex, name }) => (
            <button
              key={hex}
              type="button"
              onClick={() => update.mutate({ id: note.id, input: { color: hex } })}
              aria-label={`Set note color to ${name}`}
              aria-pressed={note.color === hex}
              className={cn(
                "h-3 w-3 rounded-full ring-1 ring-black/10",
                note.color === hex && "ring-2 ring-black/40",
              )}
              style={{ backgroundColor: hex }}
            />
          ))}
        </div>
        <div
          onPointerDown={handleResizeStart}
          className="h-3 w-3 cursor-nwse-resize rounded-tl border-t border-l border-neutral-900/20"
        />
      </div>
    </div>
  );
}

function IconAction({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return (
    <Button
      variant="ghost"
      size="icon-xs"
      title={label}
      onClick={onClick}
      className="text-neutral-900/60 hover:bg-black/10 hover:text-neutral-900"
    >
      {children}
    </Button>
  );
}
