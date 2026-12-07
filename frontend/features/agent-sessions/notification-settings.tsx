"use client";

import { useState } from "react";
import { Bell } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { ToolCard } from "@/components/tool-card";
import {
  disableNotifications,
  enableNotifications,
  markNotificationPromptSeen,
  notificationPromptSeen,
  notificationsEnabled,
  notificationSupport,
} from "@/features/agent-sessions/notifications";

/**
 * Shown once, after the first project-bound token is created (design review
 * 7A). Never on page load, and hidden where notifications can't work (plain
 * HTTP, unsupported or blocked).
 */
export function NotificationPrompt() {
  const [visible, setVisible] = useState(
    () => notificationSupport() === "available" && !notificationPromptSeen() && !notificationsEnabled(),
  );
  if (!visible) return null;

  function close() {
    markNotificationPromptSeen();
    setVisible(false);
  }

  return (
    <div className="flex flex-col gap-2 rounded-lg border border-border p-3 sm:flex-row sm:items-center">
      <Bell className="hidden h-4 w-4 shrink-0 text-muted-foreground sm:block" aria-hidden />
      <p className="flex-1 text-sm">Get a browser notification when an agent asks for a key?</p>
      <div className="flex gap-2">
        <Button size="sm" variant="ghost" onClick={close}>
          Not now
        </Button>
        <Button
          size="sm"
          onClick={async () => {
            await enableNotifications();
            close();
          }}
        >
          Enable
        </Button>
      </div>
    </div>
  );
}

/** The matching toggle in Settings, stored per browser (7A). */
export function NotificationSettingsCard() {
  const [support] = useState(notificationSupport);
  const [enabled, setEnabled] = useState(notificationsEnabled);

  let note: string;
  if (support === "unsupported-insecure") note = "Browser notifications need HTTPS or localhost.";
  else if (support === "unsupported") note = "This browser doesn't support notifications.";
  else if (support === "denied") note = "Notifications are blocked for this site in your browser settings.";
  else note = "Only while a Forge tab is open. Notifications never include the agent's own words.";

  return (
    <ToolCard
      title="Approval notifications"
      description="A browser notification when an agent asks for a key and Forge isn't the tab you're looking at."
    >
      <div className="flex items-center justify-between gap-3">
        <Label htmlFor="agent-notifications" className="text-sm">
          Notify me about approval requests
        </Label>
        <Switch
          id="agent-notifications"
          checked={enabled}
          disabled={support !== "available"}
          onCheckedChange={async (checked) => {
            if (checked) {
              setEnabled(await enableNotifications());
            } else {
              disableNotifications();
              setEnabled(false);
            }
          }}
        />
      </div>
      <p className="mt-2 text-xs text-muted-foreground">{note}</p>
    </ToolCard>
  );
}
