"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Pin, PinOff, Tags, Trash2 } from "lucide-react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { ErrorState } from "@/components/error-state";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";
import { useDocument, useDocumentMutations } from "@/features/documents/api";
import { DownloadMenu } from "@/features/documents/download-menu";
import { RichTextEditor } from "@/features/documents/rich-text-editor";
import { useKnowledgeList } from "@/features/knowledge/api";
import { KnowledgeLinkPanel } from "@/features/knowledge/knowledge-link-panel";
import { KnowledgeTagPicker } from "@/features/knowledge/knowledge-tag-picker";
import { ProjectPicker } from "@/features/projects/project-picker";

const AUTOSAVE_MS = 600;

/**
 * One document, open for editing inside the Notes space (M2): title,
 * autosave, project, pin, tags and links, export and delete. The parent
 * keys it by document id, so switching documents starts a fresh pane.
 */
export function DocumentPane({ documentId, onClose }: { documentId: string; onClose: () => void }) {
  const documentQuery = useDocument(documentId);
  const { update, remove } = useDocumentMutations();
  // DocumentOut carries no tags; the open document's tags come from the
  // knowledge list (its 100 most recently updated documents).
  const knowledgeDocsQuery = useKnowledgeList({ type: "document" });

  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved">("idle");
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const savedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const doc = documentQuery.data;
  if (doc && !loaded) {
    setTitle(doc.title);
    setContent(doc.content);
    setLoaded(true);
  }

  // Edits not yet saved, merged: a title edit and a content edit inside one
  // autosave window both go out.
  const pending = useRef<{ title?: string; content?: string } | null>(null);

  function flush() {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = null;
    const patch = pending.current;
    pending.current = null;
    if (!patch) return;
    update.mutate(
      { id: documentId, input: patch },
      {
        onSuccess: () => {
          setSaveState("saved");
          savedTimer.current = setTimeout(() => setSaveState("idle"), 2000);
        },
      },
    );
  }
  const flushRef = useRef(flush);
  flushRef.current = flush;

  // Leaving the pane (Back to list, another document) saves what is pending
  // instead of dropping it.
  useEffect(
    () => () => {
      flushRef.current();
      if (savedTimer.current) clearTimeout(savedTimer.current);
    },
    [],
  );

  function scheduleSave(patch: { title?: string; content?: string }) {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    if (savedTimer.current) clearTimeout(savedTimer.current);
    pending.current = { ...pending.current, ...patch };
    setSaveState("saving");
    saveTimer.current = setTimeout(flush, AUTOSAVE_MS);
  }

  if (documentQuery.isError) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6">
        <ErrorState description="Couldn't load this document." onRetry={() => documentQuery.refetch()} />
        <Button variant="ghost" size="sm" onClick={onClose}>
          <ArrowLeft className="h-4 w-4" />
          Back to list
        </Button>
      </div>
    );
  }

  if (!doc) {
    return (
      <div className="flex flex-1 flex-col gap-3 p-6" aria-busy="true">
        <Skeleton className="h-8 w-1/2" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-2/3" />
      </div>
    );
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex items-center gap-2 border-b border-border px-4 py-3">
        <Button variant="ghost" size="icon-sm" title="Back to list" aria-label="Back to list" onClick={onClose}>
          <ArrowLeft className="h-4 w-4" />
        </Button>
        <Input
          value={title}
          onChange={(e) => {
            setTitle(e.target.value);
            scheduleSave({ title: e.target.value });
          }}
          placeholder="Untitled document"
          aria-label="Document title"
          className="h-8 flex-1 border-none bg-transparent px-1 text-base font-semibold shadow-none focus-visible:ring-0"
        />
        <span className="shrink-0 text-xs text-muted-foreground" aria-live="polite">
          {saveState === "saving" ? "Saving…" : saveState === "saved" ? "Saved" : ""}
        </span>
        <ProjectPicker
          value={doc.project_id}
          onChange={(pid) => update.mutate({ id: documentId, input: { project_id: pid } })}
          className="hidden h-8 w-40 shrink-0 sm:flex"
        />
        <Button
          variant="ghost"
          size="icon-sm"
          title={doc.pinned ? "Unpin" : "Pin"}
          aria-label={doc.pinned ? "Unpin" : "Pin"}
          onClick={() => update.mutate({ id: documentId, input: { pinned: !doc.pinned } })}
        >
          {doc.pinned ? <PinOff className="h-4 w-4" /> : <Pin className="h-4 w-4" />}
        </Button>
        <Popover>
          <PopoverTrigger render={<Button variant="ghost" size="icon-sm" title="Tags & linked items" aria-label="Tags & linked items" />}>
            <Tags className="h-4 w-4" />
          </PopoverTrigger>
          <PopoverContent className="w-64 space-y-3 p-3">
            <div>
              <p className="label-structural mb-1">Tags</p>
              <KnowledgeTagPicker
                itemType="document"
                itemId={documentId}
                tags={knowledgeDocsQuery.data?.items.find((i) => i.id === documentId)?.tags ?? []}
              />
            </div>
            <div>
              <p className="label-structural mb-1">Linked items</p>
              <KnowledgeLinkPanel itemType="document" itemId={documentId} />
            </div>
          </PopoverContent>
        </Popover>
        <DownloadMenu documentId={documentId} title={title} />
        <Separator orientation="vertical" className="h-5" />
        <Button
          variant="ghost"
          size="icon-sm"
          className="text-destructive"
          title="Delete"
          aria-label="Delete document"
          onClick={() => setConfirmingDelete(true)}
        >
          <Trash2 className="h-4 w-4" />
        </Button>
      </div>
      <div className="min-h-0 flex-1">
        <RichTextEditor
          documentId={documentId}
          html={content}
          title={title}
          projectId={doc.project_id}
          onChange={(html) => {
            setContent(html);
            scheduleSave({ content: html });
          }}
        />
      </div>

      <ConfirmDialog
        open={confirmingDelete}
        onOpenChange={setConfirmingDelete}
        title={`Delete "${title || "Untitled"}"?`}
        description="The document moves to the Trash, where you can restore it for 30 days."
        confirmLabel="Move to Trash"
        onConfirm={async () => {
          await remove.mutateAsync(documentId);
          setConfirmingDelete(false);
          onClose();
        }}
      />
    </div>
  );
}
