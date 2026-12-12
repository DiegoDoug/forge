"use client";

import { useState } from "react";
import { FileUp } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { parseEnv } from "@/lib/detect/parsers";
import { EnvImportTable, type EnvRow } from "./env-import";

/**
 * Secrets' "Import .env" (M3): paste a `.env` file or choose one, then review
 * it in the import table. The text stays in this dialog until you import.
 */
export function EnvImportButton({ projectId }: { projectId?: string | null }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [rows, setRows] = useState<EnvRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Closing mid-import would clear the table while rows are still being written.
  const [running, setRunning] = useState(false);

  function reset() {
    setText("");
    setRows(null);
    setError(null);
  }

  function review(source: string) {
    const pairs = parseEnv(source);
    if (!pairs) {
      setError("No KEY=value lines found. Each line should look like DATABASE_URL=postgres://…");
      return;
    }
    setError(null);
    setRows(pairs.map(([key, value]) => ({ key, value })));
  }

  return (
    <>
      <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
        <FileUp className="h-4 w-4" />
        Import .env
      </Button>
      <Dialog
        open={open}
        onOpenChange={(next) => {
          if (!next && running) return;
          setOpen(next);
          if (!next) reset();
        }}
      >
        <DialogContent className="sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle>Import a .env file</DialogTitle>
            <DialogDescription>
              {rows
                ? "Review the names and choose what to do with ones that already exist."
                : "Paste the file's contents or choose the file. Nothing is saved until you import."}
            </DialogDescription>
          </DialogHeader>
          {rows ? (
            <EnvImportTable
              rows={rows}
              projectId={projectId}
              onRunningChange={setRunning}
              footerExtra={
                <Button
                  variant="ghost"
                  disabled={running}
                  onClick={() => {
                    setOpen(false);
                    reset();
                  }}
                >
                  Done
                </Button>
              }
            />
          ) : (
            <div className="flex flex-col gap-3">
              <Textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder={"DATABASE_URL=postgres://…\nSTRIPE_KEY=…"}
                aria-label=".env contents"
                className="min-h-40 font-mono text-xs"
                spellCheck={false}
              />
              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex h-8 cursor-pointer items-center rounded-md border border-input px-2.5 text-sm hover:bg-accent">
                  Choose file…
                  <input
                    type="file"
                    accept=".env,text/plain"
                    className="sr-only"
                    onChange={async (e) => {
                      const file = e.target.files?.[0];
                      if (!file) return;
                      const content = await file.text();
                      setText(content);
                      review(content);
                    }}
                  />
                </label>
                {error ? (
                  <p className="text-xs text-destructive" role="alert">
                    {error}
                  </p>
                ) : null}
                <Button className="ml-auto" onClick={() => review(text)} disabled={!text.trim()}>
                  Review
                </Button>
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
