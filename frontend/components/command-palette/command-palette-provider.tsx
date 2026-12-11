"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";
import { FileText, KeyRound, Lock, ScanSearch, SearchIcon, StickyNote } from "lucide-react";
import { toast } from "sonner";

import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
  CommandShortcut,
} from "@/components/ui/command";
import { NAV_ITEMS } from "@/lib/nav-registry";
import { authApi } from "@/features/auth/api";
import { searchApi } from "@/features/search/api";
import { usePasteGate } from "@/features/home/use-paste-gate";
import { iconFor } from "@/features/tools/tool-icons";
import { HOME_HANDOFF, setHandoff } from "@/lib/handoff";
import { onSessionEnded } from "@/lib/session-end";
import { TOOL_ENTRIES, toolHref } from "@/lib/tool-registry";

interface CommandPaletteContextValue {
  openPalette: () => void;
}

const CommandPaletteContext = createContext<CommandPaletteContextValue | null>(null);

export function useCommandPalette() {
  const ctx = useContext(CommandPaletteContext);
  if (!ctx) throw new Error("useCommandPalette must be used within CommandPaletteProvider");
  return ctx;
}

/**
 * On Home the inline box is the palette: focus and select it instead of
 * opening the overlay (the overlay's "Inspect on Home" could not reach a
 * Home that is already mounted). Elsewhere, open the overlay.
 */
function openOrFocusHome(pathname: string, open: () => void): void {
  const homeBox = pathname === "/" ? document.getElementById("home-box") : null;
  if (homeBox instanceof HTMLTextAreaElement) {
    homeBox.focus();
    homeBox.select();
  } else {
    open();
  }
}

export function CommandPaletteProvider({ children }: { children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const router = useRouter();
  const pathname = usePathname();
  const queryClient = useQueryClient();
  // Pasted text never leaves this tab as a search (M1 paste gate).
  const gate = usePasteGate(query);

  function changeQuery(next: string) {
    gate.track(next);
    setQuery(next);
  }

  // ⌘K/Ctrl+K toggles the palette from anywhere, unchanged. While the
  // palette is open, ⌘/Ctrl + one of the eight NAV_ITEMS[].shortcut letters
  // jumps straight to that destination — the palette already renders these
  // via <CommandShortcut> but nothing bound them pre-Phase-09 (00_AUDIT.md
  // §4.4). Gated on a modifier key so it never fights with typing an actual
  // search query into the focused input (e.g. "Documents" starts with "D").
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (!(e.metaKey || e.ctrlKey)) return;
      const key = e.key.toLowerCase();

      if (!open) {
        if (key === "k") {
          e.preventDefault();
          openOrFocusHome(pathname, () => setOpen(true));
        }
        return;
      }

      // While open, destination shortcuts are checked before the generic
      // close-toggle. Knowledge's own advertised shortcut is "K" - the same
      // key that opens the palette - so without this ordering, Ctrl/Cmd+K
      // while open would always just close the palette and Knowledge's
      // shortcut would be permanently unreachable (found during T28's
      // regression pass; not something a prior task had verified, since the
      // one collision that mattered is exactly the toggle key itself).
      const item = NAV_ITEMS.find((i) => i.shortcut?.toLowerCase() === key);
      if (item) {
        e.preventDefault();
        setOpen(false);
        setQuery("");
        router.push(item.href);
        return;
      }

      if (key === "k") {
        e.preventDefault();
        setOpen(false);
      }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, router, pathname]);

  const results = useQuery({
    queryKey: ["command-search", query],
    queryFn: () => searchApi.search(query),
    enabled: open && query.trim().length > 1 && !gate.gated,
  });
  const searching = query.trim().length > 1 && !gate.gated;

  function go(href: string) {
    setOpen(false);
    setQuery("");
    router.push(href);
  }

  async function lock() {
    setOpen(false);
    try {
      await authApi.lock();
    } catch {
      toast.error("Couldn't lock Forge. Check the connection and try again.");
      return;
    }
    router.replace("/unlock");
    onSessionEnded(queryClient);
  }

  function inspectOnHome() {
    // In memory only, like a tool hand-off; Home reads it once.
    setHandoff(HOME_HANDOFF, query);
    setOpen(false);
    setQuery("");
    router.push("/");
  }

  return (
    <CommandPaletteContext.Provider value={{ openPalette: () => openOrFocusHome(pathname, () => setOpen(true)) }}>
      {children}
      <CommandDialog open={open} onOpenChange={setOpen} title="Command palette" description="Search Forge">
        <CommandInput
          ref={gate.ref}
          placeholder="Search tools, secrets, notes, documents…"
          value={query}
          onValueChange={changeQuery}
        />
        {gate.gated ? (
          <p className="data-meta flex items-center gap-1 border-b border-border px-3 py-1.5">
            <Lock className="h-3 w-3" aria-hidden />
            Pasted input stays local · Clear to search
          </p>
        ) : null}
        <CommandList>
          <CommandEmpty>No results found.</CommandEmpty>

          {gate.gated ? (
            <CommandGroup forceMount heading="Pasted">
              <CommandItem forceMount value="inspect-on-home" onSelect={inspectOnHome}>
                <ScanSearch className="h-4 w-4" />
                <span>Inspect on Home</span>
              </CommandItem>
            </CommandGroup>
          ) : null}

          <CommandGroup heading="Navigate">
            {NAV_ITEMS.map((item) => (
              <CommandItem key={item.href} value={`${item.title} ${item.description}`} onSelect={() => go(item.href)}>
                <item.icon className="h-4 w-4" />
                <span>{item.title}</span>
                {item.shortcut ? <CommandShortcut>{item.shortcut}</CommandShortcut> : null}
              </CommandItem>
            ))}
          </CommandGroup>

          <CommandGroup heading="Tools">
            {TOOL_ENTRIES.map((tool) => {
              const Icon = iconFor(tool.id);
              return (
                <CommandItem
                  key={tool.id}
                  value={`tool-${tool.id} ${tool.title} ${tool.description} ${tool.keywords.join(" ")}`}
                  onSelect={() => go(toolHref(tool.id))}
                >
                  <Icon className="h-4 w-4" />
                  <span>{tool.title}</span>
                </CommandItem>
              );
            })}
          </CommandGroup>

          {searching ? (
            <>
              <CommandSeparator />
              <CommandGroup heading="Search">
                <CommandItem
                  value={`view-all-results ${query}`}
                  onSelect={() => go(`/search?q=${encodeURIComponent(query.trim())}`)}
                >
                  <SearchIcon className="h-4 w-4" />
                  <span>View all results for &ldquo;{query.trim()}&rdquo;</span>
                </CommandItem>
              </CommandGroup>
            </>
          ) : null}

          {searching &&
          results.data &&
          (results.data.secrets.length > 0 || results.data.notes.length > 0 || results.data.documents.length > 0) ? (
            <>
              <CommandSeparator />
              {results.data.secrets.length > 0 ? (
                <CommandGroup heading="Secrets">
                  {results.data.secrets.map((s) => (
                    // value must contain the searchable text (not just the id) —
                    // cmdk fuzzy-filters items against `value` against the typed
                    // query itself, so an id-only value silently hid every
                    // result regardless of what the backend returned. Found and
                    // fixed in Phase 09 T4 while verifying "View all results".
                    <CommandItem key={s.id} value={`secret-${s.id} ${s.name}`} onSelect={() => go(`/secrets?open=${s.id}`)}>
                      <KeyRound className="h-4 w-4" />
                      <span>{s.name}</span>
                    </CommandItem>
                  ))}
                </CommandGroup>
              ) : null}
              {results.data.notes.length > 0 ? (
                <CommandGroup heading="Notes">
                  {results.data.notes.map((n) => (
                    <CommandItem key={n.id} value={`note-${n.id} ${n.title}`} onSelect={() => go(`/notes?view=board&open=${n.id}`)}>
                      <StickyNote className="h-4 w-4" />
                      <span>{n.title}</span>
                    </CommandItem>
                  ))}
                </CommandGroup>
              ) : null}
              {results.data.documents.length > 0 ? (
                <CommandGroup heading="Documents">
                  {results.data.documents.map((d) => (
                    <CommandItem key={d.id} value={`document-${d.id} ${d.title}`} onSelect={() => go(`/notes?doc=${d.id}`)}>
                      <FileText className="h-4 w-4" />
                      <span>{d.title}</span>
                    </CommandItem>
                  ))}
                </CommandGroup>
              ) : null}
            </>
          ) : null}

          <CommandSeparator />
          <CommandGroup heading="Session">
            <CommandItem value="lock forge" onSelect={lock}>
              <Lock className="h-4 w-4" />
              <span>Lock Forge</span>
            </CommandItem>
          </CommandGroup>
        </CommandList>
      </CommandDialog>
    </CommandPaletteContext.Provider>
  );
}
