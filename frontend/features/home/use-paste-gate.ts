"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { insertGates, nextGate } from "@/lib/paste-gate";

/**
 * Tracks whether a search field holds pasted (or dropped, or autofilled)
 * text. Attach `ref` to the input or textarea and call `track(next)` from its
 * change handler before storing the value. While `gated` is true the caller
 * must not send the value anywhere (no server search, no links built from it).
 */
export function usePasteGate(value: string) {
  const [gated, setGated] = useState(false);
  // Mirrors `gated` so track() can answer synchronously, inside the same event.
  const gatedNow = useRef(false);
  const previous = useRef(value);
  const cleanup = useRef<(() => void) | null>(null);

  const set = useCallback((next: boolean) => {
    gatedNow.current = next;
    setGated(next);
  }, []);

  // A callback ref, so the native listeners follow the element across
  // remounts. React's onBeforeInput is a polyfill without inputType; the
  // native event has it. paste/drop cover browsers that skip beforeinput.
  const ref = useCallback(
    (el: HTMLInputElement | HTMLTextAreaElement | null) => {
      cleanup.current?.();
      cleanup.current = null;
      if (!el) return;
      const onBeforeInput = (e: Event) => {
        const input = e as InputEvent;
        if (insertGates(input.inputType, input.data)) set(true);
      };
      const onPaste = () => set(true);
      el.addEventListener("beforeinput", onBeforeInput);
      el.addEventListener("paste", onPaste);
      el.addEventListener("drop", onPaste);
      cleanup.current = () => {
        el.removeEventListener("beforeinput", onBeforeInput);
        el.removeEventListener("paste", onPaste);
        el.removeEventListener("drop", onPaste);
      };
    },
    [set],
  );

  /**
   * Call with the new value on every change, before storing it; returns the
   * gate for that value. `pasted` marks a value known to come from a paste
   * elsewhere (a hand-off), which no change in length would reveal.
   */
  const track = useCallback(
    (next: string, pasted = false): boolean => {
      const result = nextGate(gatedNow.current, previous.current, next, pasted);
      previous.current = next;
      set(result);
      return result;
    },
    [set],
  );

  // A value cleared from outside (a Clear button, a reset) releases the gate.
  useEffect(() => {
    if (value === "") {
      previous.current = "";
      set(false);
    }
  }, [value, set]);

  return { gated, ref, track };
}
