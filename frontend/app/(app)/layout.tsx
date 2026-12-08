import { AuthGate } from "@/features/auth/auth-gate";
import { CommandPaletteProvider } from "@/components/command-palette/command-palette-provider";
import { AppShell } from "@/components/app-shell/app-shell";
import { AgentLiveProvider } from "@/features/agent-sessions/live-provider";
import { ApprovalRequestCard } from "@/features/agent-sessions/approval-request-card";
import { HandoffGuard } from "@/features/tools/handoff-guard";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <AuthGate>
      {/* Inside AuthGate: the live stream and the approval queue need the
          browser session, and are opened once per browser (T12). */}
      <AgentLiveProvider>
        <CommandPaletteProvider>
          <AppShell>{children}</AppShell>
          <ApprovalRequestCard />
          <HandoffGuard />
        </CommandPaletteProvider>
      </AgentLiveProvider>
    </AuthGate>
  );
}
