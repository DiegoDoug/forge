/**
 * The paste gate (docs/designs/forge-front-door.md, M1).
 *
 * A search field that received pasted, dropped or large inserted text stops
 * sending it anywhere: no /api/search call, no "View all results" link. The
 * gate is sticky until the field is emptied. Pasted text is far more likely
 * to be a token or a key than something typed.
 */

/** InputEvent.inputType values that mean "text arrived from elsewhere". */
export const GATING_INPUT_TYPES: ReadonlySet<string> = new Set([
  "insertFromPaste",
  "insertFromPasteAsQuotation",
  "insertFromDrop",
  "insertFromYank",
  "insertReplacementText",
]);

/** A single insert at least this long gates, whatever its inputType (autofill, IME, password managers). */
export const LARGE_INSERT_CHARS = 8;

/** True when one beforeinput event should gate the field. */
export function insertGates(inputType: string | undefined, data: string | null | undefined): boolean {
  if (inputType && GATING_INPUT_TYPES.has(inputType)) return true;
  return (data?.length ?? 0) >= LARGE_INSERT_CHARS;
}

/** True when a value change grew the field by a large single insert (the fallback when beforeinput isn't seen). */
export function changeGates(previous: string, next: string): boolean {
  return next.length - previous.length >= LARGE_INSERT_CHARS;
}

/** The next gate state: sticky once set, released only when the field is empty. */
export function nextGate(gated: boolean, previous: string, next: string, fromEvent = false): boolean {
  if (next === "") return false;
  return gated || fromEvent || changeGates(previous, next);
}
