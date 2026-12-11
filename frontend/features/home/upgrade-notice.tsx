"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { X } from "lucide-react";

const KEY = "forge.m1Notice";
const CHANGELOG_URL = "https://github.com/DiegoDoug/forge/blob/master/CHANGELOG.md#m1-front-door";

/** One-time, dismissible: where Converter and Developer Toolkit went. */
export function UpgradeNotice() {
  const [show, setShow] = useState(false);
  useEffect(() => {
    try {
      setShow(!localStorage.getItem(KEY));
    } catch {
      setShow(false);
    }
  }, []);
  if (!show) return null;

  function dismiss() {
    try {
      localStorage.setItem(KEY, "1");
    } catch {
      // nothing to remember it with; hide for this visit
    }
    setShow(false);
  }

  return (
    <div role="status" className="flex items-start gap-3 rounded-lg border border-border px-3 py-2 text-sm">
      <p className="flex-1">
        Converter and Developer Toolkit are now Tools.{" "}
        <Link href="/tools" className="underline underline-offset-4">
          Open Tools
        </Link>
        {" · "}
        <a href={CHANGELOG_URL} target="_blank" rel="noreferrer" className="underline underline-offset-4">
          What changed
        </a>
      </p>
      <button type="button" aria-label="Dismiss" onClick={dismiss} className="-my-2 -mr-2 inline-flex shrink-0 items-center justify-center text-muted-foreground hover:text-foreground min-h-11 min-w-11 md:min-h-0 md:min-w-0">
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}
