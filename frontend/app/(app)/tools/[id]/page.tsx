"use client";

import Link from "next/link";
import { notFound, useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { TOOL_COMPONENTS } from "@/features/tools/tool-components";
import { ToolPageProvider } from "@/features/tools/tool-input";
import { clearHandoff, peekHandoff, pendingHandoffTool } from "@/lib/handoff";
import { recordRecentTool } from "@/lib/recent-tools";
import { TOOL_CATEGORIES, toolFromSlug, type FocusTarget, type ToolEntry } from "@/lib/tool-registry";

const FOCUS_SELECTORS: Record<FocusTarget, string> = {
  text: "textarea, input:not([type=hidden]):not([type=file]):not([type=checkbox])",
  file: "[role=button][tabindex], button",
  options: "button, input:not([type=hidden]), [role=combobox], select",
};

/** Focuses the tool's first matching control once its lazy component has rendered. */
function useFocusTarget(container: React.RefObject<HTMLDivElement | null>, target: FocusTarget, key: number) {
  useEffect(() => {
    let frame = 0;
    let tries = 0;
    const attempt = () => {
      const el = container.current?.querySelector<HTMLElement>(FOCUS_SELECTORS[target]);
      if (el) {
        el.focus({ preventScroll: true });
        return;
      }
      if (++tries < 120) frame = requestAnimationFrame(attempt);
    };
    attempt();
    return () => cancelAnimationFrame(frame);
  }, [container, target, key]);
}

function ToolView({ tool }: { tool: ToolEntry }) {
  // A Home hand-off, if one is waiting for this tool. Peeked at render (React
  // may run this twice), cleared once mounted.
  const [handoff] = useState(() => peekHandoff(tool.id));
  const [initial, setInitial] = useState<string | undefined>(handoff.status === "ok" ? handoff.value : undefined);
  const [mountKey, setMountKey] = useState(0);
  const container = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (pendingHandoffTool() === tool.id) clearHandoff();
    recordRecentTool(tool.id);
  }, [tool.id]);

  useFocusTarget(container, tool.focusTarget, mountKey);

  const Component = TOOL_COMPONENTS[tool.id];
  const category = TOOL_CATEGORIES.find((c) => c.id === tool.category);

  function tryExample() {
    setInitial(tool.example);
    setMountKey((k) => k + 1);
  }

  return (
    <div>
      <PageHeader
        title={tool.title}
        description={tool.description}
        breadcrumb={
          <>
            <Link href="/tools" className="hover:text-foreground">
              Tools
            </Link>
            <span aria-hidden>/</span>
            <Link href={`/tools?category=${tool.category}`} className="hover:text-foreground">
              {category?.label}
            </Link>
          </>
        }
        actions={
          tool.example ? (
            <Button variant="outline" size="sm" onClick={tryExample}>
              Try an example
            </Button>
          ) : null
        }
      />
      <div ref={container} className="mx-auto flex max-w-3xl flex-col gap-3 p-4 md:p-6">
        {handoff.status === "expired" && mountKey === 0 ? (
          <p role="status" className="text-sm text-muted-foreground">
            Pasted input expired; paste again.
          </p>
        ) : null}
        <ToolPageProvider key={mountKey} initial={initial}>
          <Component />
        </ToolPageProvider>
      </div>
    </div>
  );
}

export default function ToolPage() {
  const { id } = useParams<{ id: string }>();
  const tool = toolFromSlug(id);
  if (!tool) notFound();
  // key: moving between tools (palette, recents) starts each one fresh.
  return <ToolView key={tool.id} tool={tool} />;
}
