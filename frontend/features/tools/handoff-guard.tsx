"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";

import { HOME_HANDOFF, clearHandoff, pendingHandoffTool } from "@/lib/handoff";
import { toolHref } from "@/lib/tool-registry";

/** Drops a pending Home hand-off as soon as navigation lands anywhere but its tool. */
export function HandoffGuard() {
  const pathname = usePathname();
  useEffect(() => {
    const pending = pendingHandoffTool();
    if (pending && pathname !== (pending === HOME_HANDOFF ? "/" : toolHref(pending))) clearHandoff();
  }, [pathname]);
  return null;
}
