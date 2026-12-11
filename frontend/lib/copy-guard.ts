import type { AnswerField } from "./detect/detect.ts";

export type CopyDecision = { kind: "copy"; value: string } | { kind: "reveal"; label: string } | { kind: "none" };

/**
 * What a Copy action on Home does. A masked (sensitive) field is copied only
 * after Reveal (docs/designs/forge-front-door.md, DX6): the first press
 * reveals it, the next one copies. `__input` (the whole box, which the user
 * already sees) and `__keys` (field names only) are never masked.
 */
export function decideCopy(
  fields: readonly AnswerField[],
  field: string,
  input: string,
  revealed: readonly string[],
): CopyDecision {
  if (field === "__input") return { kind: "copy", value: input };
  if (field === "__keys") return { kind: "copy", value: fields.map((f) => f.label).join("\n") };
  const target = fields.find((f) => f.label === field);
  if (!target) return { kind: "none" };
  if (target.sensitive && !revealed.includes(target.label)) return { kind: "reveal", label: target.label };
  return { kind: "copy", value: target.value };
}
