"use client";

import { Lock, Search, X } from "lucide-react";

import { Input } from "@/components/ui/input";
import { usePasteGate } from "@/features/home/use-paste-gate";
import { cn } from "@/lib/utils";

// Consolidates the 6 hand-rolled copies of "absolutely-positioned search
// icon + Input" the Phase 09 audit found (Secrets, Notes, Search, Documents
// rail, Prompt Studio rail, Knowledge filter bar) — see 00_AUDIT.md §6.1.
// Adds a clear affordance none of the 6 originals had; every other prop
// mirrors the plain <Input> each site already used, so this is a drop-in
// replacement, not a behavior change.
export function SearchField({
  value,
  onChange,
  placeholder = "Search…",
  autoFocus,
  className,
  gate = false,
}: {
  value: string;
  /** `gated` is true while the field holds pasted text (only with `gate`): don't send the value anywhere. */
  onChange: (value: string, gated: boolean) => void;
  /** Opt in to the paste gate (docs/designs/forge-front-door.md, M1) for fields that search on the server. */
  gate?: boolean;
  placeholder?: string;
  autoFocus?: boolean;
  className?: string;
}) {
  const pasteGate = usePasteGate(value);
  const gated = gate && pasteGate.gated;

  return (
    <div className={className}>
      <div className="relative">
        <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          type="search"
          role="searchbox"
          value={value}
          ref={gate ? pasteGate.ref : undefined}
          onChange={(e) => onChange(e.target.value, gate ? pasteGate.track(e.target.value) : false)}
          placeholder={placeholder}
          autoFocus={autoFocus}
          className={cn("pl-8", value ? "pr-8" : undefined)}
        />
        {value ? (
          <button
            type="button"
            aria-label="Clear search"
            onClick={() => onChange("", false)}
            className="absolute top-1/2 right-2 -translate-y-1/2 text-muted-foreground transition-colors hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        ) : null}
      </div>
      {gated ? (
        <p className="data-meta mt-1 flex items-start gap-1">
          <Lock className="mt-0.5 h-3 w-3 shrink-0" aria-hidden />
          Pasted input stays local · Clear to search
        </p>
      ) : null}
    </div>
  );
}
