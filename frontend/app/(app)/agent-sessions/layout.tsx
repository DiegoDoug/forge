"use client";

import Link from "next/link";
import { useParams } from "next/navigation";

import { PageHeader } from "@/components/page-header";
import { cn } from "@/lib/utils";
import { useAgentLive } from "@/features/agent-sessions/live-provider";
import { SessionsList } from "@/features/agent-sessions/sessions-list";

/**
 * Agent Sessions (design review 1C): from 1024px, the list on the left and
 * the selected session on the right; below that, the list page pushes to a
 * full-width session page at /agent-sessions/[id].
 */
export default function AgentSessionsLayout({ children }: { children: React.ReactNode }) {
  const params = useParams<{ id?: string }>();
  const selectedId = params.id ?? null;
  const { status } = useAgentLive();

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Agent Sessions"
        description="What connected agents are doing, and the keys they've been allowed to use."
        size="compact"
        actions={
          // Agents is one nav entry; its other pages hang off this header.
          <nav aria-label="Agents" className="flex items-center gap-3 text-sm">
            <Link href="/projects" className="text-muted-foreground hover:text-foreground">
              Projects
            </Link>
            <Link href="/project-init" className="text-muted-foreground hover:text-foreground">
              Project Init
            </Link>
          </nav>
        }
      />
      {status === "reconnecting" ? (
        <p role="status" className="border-b border-border bg-muted/40 px-4 py-1.5 text-xs text-muted-foreground md:px-6">
          Reconnecting… updates every 5s
        </p>
      ) : null}
      <div className="flex min-h-0 flex-1">
        <aside
          aria-label="Sessions"
          className={cn(
            "min-h-0 w-full overflow-y-auto p-4 md:p-6 lg:w-80 lg:shrink-0 lg:border-r lg:border-border lg:p-4",
            selectedId ? "hidden lg:block" : "block",
          )}
        >
          <SessionsList selectedId={selectedId} />
        </aside>
        <div className={cn("min-h-0 min-w-0 flex-1 overflow-y-auto", selectedId ? "block" : "hidden lg:block")}>
          {children}
        </div>
      </div>
    </div>
  );
}
