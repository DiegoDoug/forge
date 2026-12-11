"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTheme } from "next-themes";
import { useRef, useState } from "react";
import { Download, Moon, Sun, Upload } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/page-header";
import { Separator } from "@/components/ui/separator";
import { ToolCard } from "@/components/tool-card";
import { formatBytes } from "@/lib/format";
import { authApi } from "@/features/auth/api";
import { McpTokensCard } from "@/features/mcp-tokens/mcp-tokens-card";
import { NotificationSettingsCard } from "@/features/agent-sessions/notification-settings";
import { DemoDataCard } from "@/features/demo/demo-data";
import { settingsApi, themeKey, type BackupBundle } from "@/features/settings/api";
import { RetentionCard } from "@/features/settings/retention-card";
import { AiProvidersCard } from "@/features/settings/ai-providers-card";
import { useScrollToHash } from "@/features/settings/use-scroll-to-hash";

export default function SettingsPage() {
  const { theme, setTheme } = useTheme();
  const queryClient = useQueryClient();
  const aboutQuery = useQuery({ queryKey: ["settings", "about"], queryFn: settingsApi.about });
  const statusQuery = useQuery({
    queryKey: ["settings", "system-status"],
    queryFn: () => fetch("/system/status").then((r) => r.json()),
  });

  useScrollToHash();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [pendingImport, setPendingImport] = useState<BackupBundle | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const themeMutation = useMutation({
    mutationFn: settingsApi.updateTheme,
    onError: (err) => {
      toast.error(err instanceof Error ? `Couldn't save the theme: ${err.message}` : "Couldn't save the theme");
      // The server's copy wins (theme-sync.ts): refetch it, which puts the saved theme back.
      void queryClient.invalidateQueries({ queryKey: themeKey });
    },
  });
  const passwordMutation = useMutation({
    mutationFn: () => authApi.changePassword(currentPassword, newPassword),
    onSuccess: () => {
      toast.success("Master password updated");
      setCurrentPassword("");
      setNewPassword("");
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Failed to change password"),
  });

  const importMutation = useMutation({
    mutationFn: settingsApi.importBackup,
    onSuccess: (result) => {
      // A version 2 backup restores the settings too: refetching them applies
      // the restored theme (AuthGate's sync) and updates the retention card.
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
      toast.success(
        `Imported ${result.secrets} secrets, ${result.notes} notes${result.settings ? " and your settings" : ""}`,
      );
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Import failed"),
  });

  function setThemeAndSync(next: string) {
    setTheme(next);
    // Keep the cached server copy in step, so AuthGate's sync doesn't switch back.
    queryClient.setQueryData(themeKey, { theme: next });
    themeMutation.mutate(next);
  }

  async function handleExport() {
    const bundle = await settingsApi.exportBackup();
    const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `forge-backup-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
    for (const warning of bundle.warnings ?? []) toast.warning(warning);
  }

  function handleImportFile(file: File) {
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const bundle = JSON.parse(reader.result as string) as BackupBundle;
        setPendingImport(bundle);
      } catch {
        toast.error("Invalid backup file");
      }
    };
    reader.readAsText(file);
  }

  function confirmImport() {
    if (!pendingImport) return;
    importMutation.mutate(pendingImport);
    setPendingImport(null);
  }

  return (
    <div>
      <PageHeader title="Settings" description="Theme, master password, backups, AI providers, and system info" />

      <div className="flex flex-col gap-6 p-4 md:p-6">
        {/* Reference: informational, non-consequential. */}
        <div className="grid gap-4 md:grid-cols-2">
          <ToolCard id="appearance" title="Appearance" description="Dark mode by default">
            <div className="flex gap-2">
              <Button variant={theme === "dark" ? "default" : "outline"} size="sm" onClick={() => setThemeAndSync("dark")}>
                <Moon className="h-3.5 w-3.5" />
                Dark
              </Button>
              <Button variant={theme === "light" ? "default" : "outline"} size="sm" onClick={() => setThemeAndSync("light")}>
                <Sun className="h-3.5 w-3.5" />
                Light
              </Button>
              <Button variant={theme === "system" ? "default" : "outline"} size="sm" onClick={() => setThemeAndSync("system")}>
                System
              </Button>
            </div>
          </ToolCard>

          <ToolCard id="about" title="About" description="System information">
            <div className="flex flex-col gap-1 text-xs text-muted-foreground">
              <span>Forge v{aboutQuery.data?.version ?? "…"}</span>
              <span>Environment: {aboutQuery.data?.environment ?? "…"}</span>
              {statusQuery.data ? (
                <span>
                  Storage: {formatBytes(statusQuery.data.storage.database_bytes)} database ·{" "}
                  {formatBytes(statusQuery.data.storage.disk_free_bytes)} free
                </span>
              ) : null}
            </div>
          </ToolCard>
        </div>

        <Separator />

        {/* Consequential: changes auth or destroys existing data. */}
        <div className="grid gap-4 md:grid-cols-2">
          <ToolCard id="master-password" title="Master password" description="Changes take effect immediately for new sessions">
            <div className="flex flex-col gap-2">
              <div>
                <Label htmlFor="current-pw" className="text-xs text-muted-foreground">
                  Current password
                </Label>
                <Input id="current-pw" type="password" value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} />
              </div>
              <div>
                <Label htmlFor="new-pw" className="text-xs text-muted-foreground">
                  New password
                </Label>
                <Input id="new-pw" type="password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
              </div>
              <Button
                size="sm"
                className="w-fit"
                onClick={() => passwordMutation.mutate()}
                disabled={!currentPassword || newPassword.length < 8 || passwordMutation.isPending}
              >
                Update password
              </Button>
            </div>
          </ToolCard>

          <ToolCard id="backup" title="Backup" description="Secret values stay encrypted inside the export — it's only useful with your master key">
            <div className="flex flex-col gap-3">
              <Button variant="outline" size="sm" className="w-fit" onClick={handleExport}>
                <Download className="h-3.5 w-3.5" />
                Export backup
              </Button>
              <div className="flex flex-col gap-1.5">
                <Button
                  variant="outline"
                  size="sm"
                  className="w-fit"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={importMutation.isPending}
                >
                  <Upload className="h-3.5 w-3.5" />
                  Import backup
                </Button>
                <p className="text-xs text-destructive">
                  Importing replaces all current secrets, folders, tags, and notes, and restores the backup&apos;s theme and timeline retention.
                </p>
              </div>
              <input
                ref={fileInputRef}
                type="file"
                accept="application/json"
                className="hidden"
                onChange={(e) => e.target.files?.[0] && handleImportFile(e.target.files[0])}
              />
            </div>
          </ToolCard>
        </div>

        <Separator />

        {/* Credentials Forge uses on your behalf. */}
        <div className="grid gap-4 md:grid-cols-2">
          <AiProvidersCard />
          <ToolCard id="projects" title="Projects" description="Group secrets, notes and documents by workspace">
            <Link href="/projects" className="w-fit text-sm underline underline-offset-4">
              Manage projects
            </Link>
          </ToolCard>
          <DemoDataCard />
        </div>

        <Separator />

        {/* Claude / MCP: scoped, revocable credential management. */}
        <div className="grid gap-4 md:grid-cols-2">
          <McpTokensCard />
          <NotificationSettingsCard />
          <RetentionCard />
        </div>
      </div>

      <ConfirmDialog
        open={!!pendingImport}
        onOpenChange={(open) => !open && setPendingImport(null)}
        title="Replace all current data?"
        description="Importing this backup permanently replaces all current secrets, folders, tags, and notes, and restores its theme and timeline retention. This cannot be undone."
        confirmLabel="Import & replace"
        onConfirm={confirmImport}
      />
    </div>
  );
}
