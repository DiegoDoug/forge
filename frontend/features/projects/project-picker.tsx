"use client";

import { FolderKanban, Settings2 } from "lucide-react";
import { useRouter } from "next/navigation";

import { Select, SelectContent, SelectItem, SelectSeparator, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useProjects } from "./api";

const NONE_VALUE = "__none__";
const MANAGE_VALUE = "__manage__";

export function ProjectPicker({
  value,
  onChange,
  className,
  noneLabel = "No project",
  manageLink = false,
}: {
  value: string | null;
  onChange: (projectId: string | null) => void;
  className?: string;
  /** What the empty value reads as: "No project", or "All projects" when the picker filters a list. */
  noneLabel?: string;
  /** End the menu with a "Manage projects" entry that opens /projects. */
  manageLink?: boolean;
}) {
  const router = useRouter();
  const { data: projects } = useProjects(false);
  const labelsById = new Map((projects ?? []).map((p) => [p.id, p.name]));

  return (
    <Select
      value={value ?? NONE_VALUE}
      onValueChange={(v) => {
        if (v === MANAGE_VALUE) {
          router.push("/projects");
          return;
        }
        onChange(v && v !== NONE_VALUE ? String(v) : null);
      }}
    >
      <SelectTrigger className={className}>
        <FolderKanban className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        {/* Select.Value renders the raw item `value`, not its label, unless
            given a render function - see Base UI SelectValueProps.children. */}
        <SelectValue placeholder={noneLabel}>
          {(v: string) => (v && v !== NONE_VALUE ? (labelsById.get(v) ?? noneLabel) : noneLabel)}
        </SelectValue>
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={NONE_VALUE}>{noneLabel}</SelectItem>
        {(projects ?? []).map((project) => (
          <SelectItem key={project.id} value={project.id}>
            {project.name}
          </SelectItem>
        ))}
        {manageLink ? (
          <>
            <SelectSeparator />
            <SelectItem value={MANAGE_VALUE}>
              <Settings2 className="h-3.5 w-3.5 text-muted-foreground" />
              Manage projects
            </SelectItem>
          </>
        ) : null}
      </SelectContent>
    </Select>
  );
}
