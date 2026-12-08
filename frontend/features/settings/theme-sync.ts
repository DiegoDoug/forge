/**
 * Theme precedence (TODOS "Theme from the server"): every choice in
 * Settings is saved on the server, so the server's copy is the user's last
 * choice from any browser and wins. The browser's own copy (next-themes,
 * localStorage) only paints the page before the server answers, which is
 * what keeps the first frames from flashing. Kept free of runtime imports
 * so `npm test` can load it directly.
 */
export const THEMES = ["dark", "light", "system"] as const;
export type Theme = (typeof THEMES)[number];

/** The theme to switch to, or null to keep the browser's. */
export function themeToApply(server: string | null | undefined, local: string | undefined): Theme | null {
  if (!server || !(THEMES as readonly string[]).includes(server)) return null;
  return server === local ? null : (server as Theme);
}
