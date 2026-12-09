import {
  Bot,
  FileText,
  FolderKanban,
  Home,
  KeyRound,
  Library,
  Settings,
  Sparkles,
  StickyNote,
  Trash2,
  Wrench,
  type LucideIcon,
} from "lucide-react";

/**
 * Navigation (docs/designs/forge-front-door.md, M1): five entries by intent,
 * not by storage, plus a utility corner.
 *
 * - primary: the sidebar's five entries.
 * - sub: shown indented and muted under the primary entry before it
 *   (Documents and Knowledge under Notes, until M2 folds them in).
 * - utility: pinned to the bottom of the sidebar (Trash, Settings).
 * - palette: reachable from Ctrl+K but not in the sidebar (Projects and
 *   Project Init, which the Agents page header also links to).
 *
 * The sidebar, the mobile drawer and the command palette all render from
 * this one list.
 */
export type NavPlacement = "primary" | "sub" | "utility" | "palette";

export interface NavItem {
  title: string;
  href: string;
  icon: LucideIcon;
  description: string;
  /** Ctrl/Cmd + this key jumps here while the palette is open. */
  shortcut?: string;
  placement: NavPlacement;
  /** Other routes that light this entry up as current. */
  alsoActive?: string[];
}

export const NAV_ITEMS: NavItem[] = [
  { title: "Home", href: "/", icon: Home, description: "Paste anything; pinned and recent tools", shortcut: "H", placement: "primary" },
  { title: "Secrets", href: "/secrets", icon: KeyRound, description: "Encrypted secrets", shortcut: "V", placement: "primary" },
  { title: "Notes", href: "/notes", icon: StickyNote, description: "Sticky note board", shortcut: "N", placement: "primary" },
  { title: "Documents", href: "/documents", icon: FileText, description: "Rich text editor, history & export", placement: "sub" },
  { title: "Knowledge", href: "/knowledge", icon: Library, description: "Search, tag & link notes and documents", shortcut: "K", placement: "sub" },
  { title: "Tools", href: "/tools", icon: Wrench, description: "Format, encode, hash, generate & convert", shortcut: "T", placement: "primary" },
  {
    title: "Agents",
    href: "/agent-sessions",
    icon: Bot,
    description: "Agent sessions, approvals, MCP tokens & project scaffolds",
    shortcut: "A",
    placement: "primary",
    alsoActive: ["/project-init", "/projects"],
  },
  { title: "Projects", href: "/projects", icon: FolderKanban, description: "Group secrets, notes & documents by workspace", shortcut: "P", placement: "palette" },
  { title: "Project Init", href: "/project-init", icon: Sparkles, description: "Generate FDK scaffolds & AI instructions", placement: "palette" },
  { title: "Trash", href: "/trash", icon: Trash2, description: "Restore deleted notes & documents", placement: "utility" },
  { title: "Settings", href: "/settings", icon: Settings, description: "Theme, backup, AI providers, about", shortcut: ",", placement: "utility" },
];

/** The sidebar's main list, in order: primary entries with their sub-entries after them. */
export function getSidebarItems(): NavItem[] {
  return NAV_ITEMS.filter((item) => item.placement === "primary" || item.placement === "sub");
}

export function getUtilityNavItems(): NavItem[] {
  return NAV_ITEMS.filter((item) => item.placement === "utility");
}

/** True when `pathname` is this entry's page (or one it covers). */
export function isNavActive(item: NavItem, pathname: string): boolean {
  const matches = (href: string) => (href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`));
  return matches(item.href) || (item.alsoActive ?? []).some(matches);
}
