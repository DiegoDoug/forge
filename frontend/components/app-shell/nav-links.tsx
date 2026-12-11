"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { cn } from "@/lib/utils";
import { getSidebarItems, getUtilityNavItems, isNavActive, type NavItem } from "@/lib/nav-registry";
import { usePendingGrants } from "@/features/agent-sessions/live-provider";

// Shared between Sidebar (desktop rail) and MobileNav (drawer) so both
// render from one grouped structure and one active-state rule, not two
// independently-maintained loops — the audit's §6.4 finding (pre-Phase-09,
// the two diverged in their active-state classes). `variant` only changes
// which colour-token family is used: "rail" sits on the --sidebar-* surface,
// "drawer" sits on the regular --background inside a Sheet.
export function NavLinks({
  variant,
  onNavigate,
}: {
  variant: "rail" | "drawer";
  onNavigate?: () => void;
}) {
  const pathname = usePathname();
  const items = getSidebarItems();
  const utilityItems = getUtilityNavItems();

  function linkClass(active: boolean) {
    if (variant === "rail") {
      return cn(
        "group flex items-center gap-2.5 rounded-lg border-l-2 border-transparent px-2.5 py-1.5 text-sm transition-colors",
        active
          ? "border-sidebar-primary bg-sidebar-accent font-medium text-sidebar-accent-foreground"
          : "text-sidebar-foreground/70 hover:bg-sidebar-accent/60 hover:text-sidebar-foreground",
      );
    }
    return cn(
      "group flex items-center gap-2.5 rounded-lg border-l-2 border-transparent px-2.5 py-2 text-sm transition-colors",
      active
        ? "border-primary bg-accent font-medium text-accent-foreground"
        : "text-foreground/70 hover:bg-accent/60 hover:text-foreground",
    );
  }

  function iconClass(active: boolean) {
    if (variant === "rail") {
      return cn("h-4 w-4 shrink-0", active ? "text-sidebar-primary" : "text-sidebar-foreground/50");
    }
    return cn("h-4 w-4 shrink-0", active ? "text-primary" : "text-foreground/50");
  }

  function renderItem(item: NavItem) {
    const active = isNavActive(item, pathname);
    const Icon = item.icon;
    // Sub-entries (Documents, Knowledge) sit indented and muted under Notes.
    const sub = item.placement === "sub";
    return (
      <Link
        key={item.href}
        href={item.href}
        onClick={onNavigate}
        aria-current={active ? "page" : undefined}
        className={cn(linkClass(active), sub && "ml-4 py-1 text-xs", sub && !active && "opacity-80")}
      >
        <Icon className={cn(iconClass(active), sub && "h-3.5 w-3.5")} />
        <span className="truncate">{item.title}</span>
        {item.href === "/agent-sessions" ? <PendingApprovalsBadge /> : null}
      </Link>
    );
  }

  return (
    <>
      <nav aria-label="Primary" className="flex flex-1 flex-col gap-4 overflow-y-auto px-3 py-2">
        <div className="flex flex-col gap-0.5">{items.map(renderItem)}</div>
      </nav>

      <nav
        aria-label="Utility"
        className={cn(
          "border-t px-3 py-2",
          variant === "rail" ? "border-sidebar-border" : "border-border",
        )}
      >
        {utilityItems.map(renderItem)}
      </nav>
    </>
  );
}

// The approval queue's size on the Agent Sessions item (design review 1B).
// Text, not just a dot, so it isn't shown by colour alone.
function PendingApprovalsBadge() {
  const count = usePendingGrants().data?.length ?? 0;
  if (count === 0) return null;
  return (
    <span className="ml-auto rounded-full bg-primary px-1.5 text-[10px] leading-4 font-semibold text-primary-foreground tabular-nums">
      {count}
      <span className="sr-only"> pending approval{count === 1 ? "" : "s"}</span>
    </span>
  );
}
