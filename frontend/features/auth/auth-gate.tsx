"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useTheme } from "next-themes";
import { useEffect, useRef, useState } from "react";

import { settingsApi, themeKey } from "@/features/settings/api";
import { themeToApply } from "@/features/settings/theme-sync";

import { ApiError } from "@/lib/api-client";
import { onSessionEnded } from "@/lib/session-end";
import { authApi } from "./api";

export function AuthGate({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const queryClient = useQueryClient();

  const setupQuery = useQuery({
    queryKey: ["setup-status"],
    queryFn: authApi.setupStatus,
  });

  const sessionQuery = useQuery({
    queryKey: ["session"],
    queryFn: authApi.session,
    enabled: setupQuery.data?.setup_completed === true,
    retry: false,
  });

  // The saved theme, applied while the loading screen is still up so the
  // app doesn't paint in the browser's older copy first. A failed read keeps
  // the browser's copy and doesn't hold the app back.
  const { theme, setTheme } = useTheme();
  const themeQuery = useQuery({
    queryKey: themeKey,
    queryFn: settingsApi.theme,
    enabled: sessionQuery.data?.authenticated === true,
    retry: false,
  });
  const pendingTheme = themeToApply(themeQuery.data?.theme, theme);
  // Applied when the server's copy arrives or changes, not when the local
  // copy does: next-themes syncs localStorage across tabs, and reacting to
  // that could bounce two tabs with different cached copies back and forth.
  const serverTheme = themeQuery.data?.theme;
  const serverUpdatedAt = themeQuery.dataUpdatedAt;
  useEffect(() => {
    const next = themeToApply(serverTheme, undefined);
    if (next) setTheme(next);
  }, [serverTheme, serverUpdatedAt, setTheme]);
  // Holds only the first load: a later refetch (after a backup import, say)
  // switches the theme in place instead of unmounting the app.
  const [themeSettled, setThemeSettled] = useState(false);
  const themeReady = themeQuery.isError || (themeQuery.isSuccess && pendingTheme === null);
  useEffect(() => {
    if (themeReady) setThemeSettled(true);
  }, [themeReady]);

  useEffect(() => {
    if (setupQuery.isSuccess && !setupQuery.data.setup_completed) {
      router.replace("/setup");
    }
  }, [setupQuery.isSuccess, setupQuery.data, router]);

  // Once per session loss: clearing the cache refetches the session, and a
  // second 401 must not clear (and refetch) again while /unlock loads.
  const sessionEnded = useRef(false);
  const authenticated = sessionQuery.data?.authenticated === true;
  useEffect(() => {
    if (authenticated) sessionEnded.current = false;
  }, [authenticated]);

  useEffect(() => {
    if (sessionQuery.isError) {
      const err = sessionQuery.error;
      if (err instanceof ApiError && (err.status === 401 || err.code === "setup_required")) {
        router.replace("/unlock");
        if (sessionEnded.current) return;
        sessionEnded.current = true;
        // The session is gone: drop what this tab kept for it (hand-off,
        // recent tools, cached data).
        onSessionEnded(queryClient);
      }
    }
  }, [sessionQuery.isError, sessionQuery.error, router, queryClient]);

  const ready =
    setupQuery.data?.setup_completed === true &&
    sessionQuery.data?.authenticated === true &&
    (themeSettled || themeReady);

  if (!ready) {
    return (
      <div className="flex h-dvh items-center justify-center bg-background">
        <div className="flex flex-col items-center gap-3 text-muted-foreground">
          <div className="h-8 w-8 animate-spin rounded-full border-2 border-primary border-t-transparent" />
          <p className="text-sm">Loading Forge…</p>
        </div>
      </div>
    );
  }

  return <>{children}</>;
}
