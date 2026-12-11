"use client";

import { useEffect } from "react";

/**
 * Scrolls to `location.hash` once its element exists. The page renders after
 * the auth gate, so the browser's own jump on load finds nothing; this covers
 * links like /settings#ai-providers (the /model-playground redirect).
 */
export function useScrollToHash() {
  useEffect(() => {
    let id: string;
    try {
      id = decodeURIComponent(window.location.hash.slice(1));
    } catch {
      return; // a malformed escape like #%E0 names no element
    }
    if (!id) return;
    let frame = 0;
    let tries = 0;
    const attempt = () => {
      const el = document.getElementById(id);
      if (el) {
        el.scrollIntoView({ block: "start" });
        el.querySelector<HTMLElement>("button, a, input")?.focus({ preventScroll: true });
        return;
      }
      if (++tries < 120) frame = requestAnimationFrame(attempt);
    };
    attempt();
    return () => cancelAnimationFrame(frame);
  }, []);
}
