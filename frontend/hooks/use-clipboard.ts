"use client";

import { useState } from "react";
import { toast } from "sonner";

import { copyText } from "@/lib/clipboard";

export function useClipboard() {
  const [copied, setCopied] = useState(false);

  async function copy(value: string, label = "Copied to clipboard") {
    try {
      await copyText(value);
      setCopied(true);
      toast.success(label);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error("Couldn't copy to clipboard");
    }
  }

  return { copy, copied };
}
