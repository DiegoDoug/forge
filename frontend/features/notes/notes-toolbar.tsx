"use client";

import { LayoutGrid, List, Tag as TagIcon } from "lucide-react";

import { SearchField } from "@/components/search-field";
import { Toolbar } from "@/components/toolbar";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useKnowledgeTags } from "@/features/knowledge/api";
import { ProjectPicker } from "@/features/projects/project-picker";
import { cn } from "@/lib/utils";
import type { SpaceType, SpaceView } from "./space";

const TYPE_OPTIONS: { value: SpaceType; label: string }[] = [
  { value: "all", label: "All" },
  { value: "note", label: "Notes" },
  { value: "document", label: "Docs" },
];

const BOARD_ONLY_NOTES = "Board view shows notes only";

function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  isDisabled,
}: {
  label: string;
  options: { value: T; label: string; icon?: React.ComponentType<{ className?: string }> }[];
  value: T;
  onChange: (value: T) => void;
  isDisabled?: (value: T) => boolean;
}) {
  return (
    <div role="group" aria-label={label} className="flex h-8 items-center rounded-md border border-input p-0.5">
      {options.map((option) => {
        const checked = option.value === value;
        const disabled = isDisabled?.(option.value) ?? false;
        const Icon = option.icon;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={checked}
            // aria-disabled, not disabled: a disabled button shows no tooltip.
            aria-disabled={disabled || undefined}
            title={disabled ? BOARD_ONLY_NOTES : undefined}
            onClick={() => !disabled && onChange(option.value)}
            className={cn(
              "flex h-full items-center gap-1.5 rounded-[5px] px-2.5 text-sm transition-colors focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
              checked ? "bg-muted font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
              disabled && "cursor-not-allowed opacity-50 hover:text-muted-foreground",
            )}
          >
            {Icon ? <Icon className="h-3.5 w-3.5" /> : null}
            {option.label}
          </button>
        );
      })}
    </div>
  );
}

export function NotesToolbar({
  query,
  onQueryChange,
  type,
  onTypeChange,
  tagIds,
  onTagIdsChange,
  projectId,
  onProjectChange,
  view,
  onViewChange,
  filtered,
  onClearFilters,
}: {
  query: string;
  onQueryChange: (value: string, gated: boolean) => void;
  type: SpaceType;
  onTypeChange: (type: SpaceType) => void;
  tagIds: string[];
  onTagIdsChange: (tagIds: string[]) => void;
  projectId: string | null;
  onProjectChange: (projectId: string | null) => void;
  view: SpaceView;
  onViewChange: (view: SpaceView) => void;
  filtered: boolean;
  onClearFilters: () => void;
}) {
  const tagsQuery = useKnowledgeTags();
  const tags = tagsQuery.data ?? [];

  function toggleTag(tagId: string) {
    onTagIdsChange(tagIds.includes(tagId) ? tagIds.filter((id) => id !== tagId) : [...tagIds, tagId]);
  }

  return (
    <Toolbar>
      <SearchField
        gate
        value={query}
        onChange={onQueryChange}
        placeholder={view === "board" ? "Search notes…" : "Search notes and documents…"}
        className="w-full max-w-xs sm:flex-1"
      />

      <Segmented
        label="Show"
        options={TYPE_OPTIONS}
        value={type}
        onChange={onTypeChange}
        isDisabled={(value) => view === "board" && value !== "note"}
      />

      <Popover>
        <PopoverTrigger
          render={
            <button
              type="button"
              className="flex h-8 items-center gap-1.5 rounded-md border border-input bg-transparent px-2.5 text-sm hover:bg-accent"
              aria-label={`Filter by tag${tagIds.length ? `, ${tagIds.length} selected` : ""}`}
            />
          }
        >
          <TagIcon className="h-3.5 w-3.5 text-muted-foreground" />
          Tags
          {tagIds.length > 0 ? (
            <Badge variant="secondary" className="h-4 px-1.5">
              {tagIds.length}
            </Badge>
          ) : null}
        </PopoverTrigger>
        <PopoverContent className="w-56 p-2">
          {tags.length === 0 ? (
            <p className="px-1 py-2 text-xs text-muted-foreground">No tags yet. Add them from a document or note.</p>
          ) : (
            <ul className="flex flex-col gap-1">
              {tags.map((tag) => (
                <li key={tag.id}>
                  <label className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-sm hover:bg-accent">
                    <Checkbox
                      checked={tagIds.includes(tag.id)}
                      onCheckedChange={() => toggleTag(tag.id)}
                      aria-label={`Tag: ${tag.name}`}
                    />
                    <span className="flex-1 truncate">{tag.name}</span>
                    <span className="data-meta">{tag.count}</span>
                  </label>
                </li>
              ))}
            </ul>
          )}
        </PopoverContent>
      </Popover>

      <ProjectPicker value={projectId} onChange={onProjectChange} noneLabel="All projects" manageLink className="h-8 w-44" />

      {filtered ? (
        <button
          type="button"
          className="text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
          onClick={onClearFilters}
        >
          Clear filters
        </button>
      ) : null}

      <div className="ml-auto">
        <Segmented
          label="View"
          options={[
            { value: "list" as SpaceView, label: "List", icon: List },
            { value: "board" as SpaceView, label: "Board", icon: LayoutGrid },
          ]}
          value={view}
          onChange={onViewChange}
        />
      </div>
    </Toolbar>
  );
}
