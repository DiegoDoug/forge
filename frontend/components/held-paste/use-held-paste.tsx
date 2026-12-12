"use client";

import { useCallback, useRef, useState } from "react";

import { replaceImported, routePaste, vaultMarker, type PastedRow, type PastedSecret } from "@/lib/detect/paste-route";
import { EnvImportDialog } from "@/features/secrets/env-import";
import { HeldPasteChip } from "@/features/secrets/held-paste-chip";

type Held =
  | { kind: "secret"; text: string; before: string; after: string; secret: PastedSecret; anchor: { left: number; top: number; bottom: number } }
  | { kind: "env"; text: string; rows: PastedRow[] };

/**
 * Storage routing for an editor (M3). Call `onPaste` from the editor's paste
 * handler: it returns true when it took the paste (the caller then prevents
 * the default insert). The paste is held in this hook's state, never in the
 * editor, until the user chooses; `insert` receives the text to put in.
 * `pending` is true while a paste is held: the editor pauses autosave.
 */
export function useHeldPaste({
  insert,
  projectId,
}: {
  insert: (text: string) => void;
  projectId?: string | null;
}) {
  const [held, setHeld] = useState<Held | null>(null);
  // While the chip saves, a new paste would replace the held one and get the
  // old secret's marker: swallow it (it is still on the clipboard).
  const saving = useRef(false);

  const onPaste = useCallback((text: string, anchor: { left: number; top: number; bottom: number }): boolean => {
    if (saving.current) return true;
    const route = routePaste(text);
    if (route.kind === "text") return false;
    if (route.kind === "secret") setHeld({ kind: "secret", text, before: route.before, after: route.after, secret: route.secret, anchor });
    else setHeld({ kind: "env", text, rows: route.rows });
    return true;
  }, []);

  const cancel = useCallback(() => setHeld(null), []);
  const onSaving = useCallback((value: boolean) => {
    saving.current = value;
  }, []);

  function done(text: string) {
    saving.current = false;
    setHeld(null);
    insert(text);
  }

  const element =
    held?.kind === "secret" ? (
      <HeldPasteChip
        secret={held.secret}
        anchor={held.anchor}
        projectId={projectId}
        onKeep={() => done(held.text)}
        onMoved={(name) => done(held.before + vaultMarker(name) + held.after)}
        onCancel={cancel}
        onSaving={onSaving}
      />
    ) : held?.kind === "env" ? (
      <EnvImportDialog
        open
        rows={held.rows}
        projectId={projectId}
        onClose={cancel}
        onKeepAsText={() => done(held.text)}
        onImported={(imported) => done(replaceImported(held.text, held.rows, imported))}
      />
    ) : null;

  return { onPaste, pending: held !== null, cancel, element };
}
