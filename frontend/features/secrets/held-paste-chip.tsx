"use client";

import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Lock } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { secretTypeFor, type PastedSecret } from "@/lib/detect/paste-route";
import { secretsApi, useSecretsMutations, type SecretMatch } from "./api";
import { secretNameProblem } from "./names";

const CHIP_WIDTH = 320;

/**
 * The "Move to vault / Keep as text" chip (M3). The paste it stands for is
 * held here, not in the editor: nothing is inserted (so nothing is autosaved
 * or kept in history) until the user picks. Esc, a click or keystroke outside
 * the chip, or leaving the editor cancels, inserting nothing.
 *
 * A name that is already taken never creates a second secret: "Use existing"
 * (only when the stored value is the same) or "Rename".
 */
export function HeldPasteChip({
  secret,
  anchor,
  projectId,
  onKeep,
  onMoved,
  onCancel,
  onSaving,
}: {
  secret: PastedSecret;
  /** Where the paste would go, in viewport coordinates. */
  anchor: { left: number; top: number; bottom: number };
  projectId?: string | null;
  onKeep: () => void;
  /** The secret is in the vault under `name`. */
  onMoved: (name: string) => void;
  onCancel: () => void;
  /** A vault write is in flight: the editor must not take another paste. */
  onSaving?: (saving: boolean) => void;
}) {
  const [name, setName] = useState(secret.name);
  const [busy, setBusy] = useState(false);
  // Read by the document listeners: a save in flight finishes before anything else.
  const busyRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [duplicate, setDuplicate] = useState<SecretMatch | null>(null);
  const { createSecret } = useSecretsMutations();
  const ref = useRef<HTMLDivElement>(null);
  const nameRef = useRef<HTMLInputElement>(null);
  const [position, setPosition] = useState({ left: anchor.left, top: anchor.bottom + 6 });
  const titleId = useId();

  // Keep the chip on screen: below the caret, or above it near the bottom edge.
  useLayoutEffect(() => {
    const height = ref.current?.offsetHeight ?? 160;
    const left = Math.max(8, Math.min(anchor.left, window.innerWidth - CHIP_WIDTH - 8));
    const below = anchor.bottom + 6;
    const top = below + height > window.innerHeight - 8 ? Math.max(8, anchor.top - height - 6) : below;
    setPosition({ left, top });
  }, [anchor.left, anchor.top, anchor.bottom]);

  useEffect(() => {
    nameRef.current?.focus();
    nameRef.current?.select();
  }, []);

  // Esc, or a click or keystroke outside the chip, cancels the paste,
  // except while a save is in flight: it would land after the cancel.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (busyRef.current) {
        // Typing in the editor now would shift the text the paste goes into.
        if (!ref.current?.contains(event.target as Node)) {
          event.preventDefault();
          event.stopPropagation();
        }
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        onCancel();
      } else if (!ref.current?.contains(event.target as Node)) {
        onCancel();
      }
    }
    function onPointer(event: PointerEvent) {
      if (busyRef.current) return;
      if (!ref.current?.contains(event.target as Node)) onCancel();
    }
    document.addEventListener("keydown", onKey, true);
    document.addEventListener("pointerdown", onPointer, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      document.removeEventListener("pointerdown", onPointer, true);
    };
  }, [onCancel]);

  async function moveToVault() {
    const trimmed = name.trim();
    const problem = secretNameProblem(trimmed);
    if (problem) {
      setError(problem);
      return;
    }
    busyRef.current = true;
    onSaving?.(true);
    setBusy(true);
    setError(null);
    try {
      const [match] = await secretsApi.matchSecrets([{ name: trimmed, value: secret.value }]);
      if (match?.secret_id) {
        setDuplicate(match);
        return;
      }
      await createSecret.mutateAsync({
        name: trimmed,
        type: secretTypeFor(secret.label),
        value: secret.value,
        project_id: projectId ?? null,
      });
      onMoved(trimmed);
    } catch (err) {
      // The paste stays held; the user can retry or keep it as text.
      setError(err instanceof Error ? `Couldn't save to the vault: ${err.message}` : "Couldn't save to the vault.");
    } finally {
      busyRef.current = false;
      onSaving?.(false);
      setBusy(false);
    }
  }

  return createPortal(
    <div
      ref={ref}
      role="dialog"
      aria-labelledby={titleId}
      style={{ left: position.left, top: position.top, width: CHIP_WIDTH }}
      className="fixed z-50 flex flex-col gap-2.5 rounded-lg border border-border bg-popover p-3 text-sm text-popover-foreground shadow-[var(--elevation-2)]"
    >
      <p id={titleId} className="flex items-center gap-1.5 font-medium">
        <Lock className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
        Looks like a secret: {secret.label}
      </p>
      <label className="flex flex-col gap-1">
        <span className="label-structural">Name in the vault</span>
        <Input
          ref={nameRef}
          value={name}
          onChange={(e) => {
            setName(e.target.value);
            setDuplicate(null);
            setError(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              void moveToVault();
            }
          }}
          className="h-8 font-mono"
          spellCheck={false}
        />
      </label>

      {duplicate ? (
        <div className="flex flex-col gap-2 rounded-md border border-border bg-muted/40 p-2" role="status">
          <p className="text-xs">
            A secret named <span className="font-mono">{name.trim()}</span> already exists
            {duplicate.value_matches ? " with this value." : " with a different value."}
          </p>
          <div className="flex flex-wrap gap-2">
            {duplicate.value_matches ? (
              <Button size="sm" onClick={() => onMoved(name.trim())}>
                Use existing
              </Button>
            ) : null}
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setDuplicate(null);
                nameRef.current?.focus();
                nameRef.current?.select();
              }}
            >
              Rename
            </Button>
          </div>
        </div>
      ) : null}

      {error ? (
        <p className="text-xs text-destructive" role="alert">
          {error}
        </p>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={moveToVault} disabled={busy || !!duplicate}>
          {busy ? "Saving…" : "Move to vault"}
        </Button>
        <Button size="sm" variant="outline" onClick={onKeep} disabled={busy}>
          Keep as text
        </Button>
      </div>
      <p className="data-meta">Esc cancels the paste.</p>
    </div>,
    document.body,
  );
}
