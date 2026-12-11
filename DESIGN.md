---
# gstack: design-md-format=spec
name: Forge
description: A calm, precise, dense workspace you'd trust with your secrets; quiet shell, ruled data surfaces, one accent.
colors:
  # OKLCH is the canonical color space (frontend/app/globals.css). Light theme.
  background: "oklch(1 0 0)"
  surface: "oklch(0.99 0 0)"
  surface-muted: "oklch(0.96 0.003 285)"
  text: "oklch(0.16 0.01 285)"
  text-muted: "oklch(0.52 0.01 285)"
  border: "oklch(0.91 0.005 285)"
  border-subtle: "oklch(0.96 0.003 285)"
  border-strong: "oklch(0.87 0.006 285)"
  primary: "oklch(0.54 0.20 275)"
  on-primary: "oklch(0.98 0 0)"
  accent: "oklch(0.95 0.03 275)"
  on-accent: "oklch(0.30 0.10 275)"
  ring: "oklch(0.54 0.20 275 / 50%)"
  success: "oklch(0.52 0.13 150)"
  warning: "oklch(0.52 0.12 80)"
  error: "oklch(0.55 0.22 27)"
  info: "oklch(0.52 0.12 235)"
  # Dark theme (class .dark): not an inversion.
  dark-background: "oklch(0.14 0.006 285)"
  dark-surface: "oklch(0.18 0.008 285)"
  dark-surface-muted: "oklch(0.24 0.008 285)"
  dark-text: "oklch(0.96 0.003 285)"
  dark-text-muted: "oklch(0.65 0.01 285)"
  dark-border: "oklch(1 0 0 / 8%)"
  dark-primary: "oklch(0.71 0.16 275)"
  dark-on-primary: "oklch(0.14 0.02 275)"
  dark-success: "oklch(0.78 0.15 150)"
  dark-warning: "oklch(0.82 0.15 80)"
  dark-error: "oklch(0.72 0.19 27)"
  dark-info: "oklch(0.78 0.13 235)"
typography:
  heading-page:
    fontFamily: Geist
    fontWeight: 600
    fontSize: 1.125rem
    lineHeight: 1.2
    letterSpacing: -0.015em
  heading-section:
    fontFamily: Geist
    fontWeight: 500
    fontSize: 0.875rem
    lineHeight: 1.2
    letterSpacing: -0.015em
  body:
    fontFamily: Geist
    fontWeight: 400
    fontSize: 0.875rem
    lineHeight: 1.5
  prose:
    fontFamily: Geist
    fontSize: 0.875rem
    lineHeight: 1.7
  data-primary:
    fontFamily: Geist
    fontWeight: 500
    fontSize: 0.875rem
    lineHeight: 1.35
    letterSpacing: -0.015em
  data-meta:
    fontFamily: Geist
    fontWeight: 400
    fontSize: 0.75rem
    lineHeight: 1.35
    fontFeature: tnum
  label:
    fontFamily: Geist
    fontWeight: 500
    fontSize: 0.6875rem
    lineHeight: 1.2
    letterSpacing: 0.06em
  mono:
    fontFamily: Geist Mono
    fontFeature: liga 0
rounded:
  sm: 0.3rem
  md: 0.4rem
  lg: 0.5rem
  xl: 0.7rem
  full: 9999px
spacing:
  "1": 4px
  "2": 8px
  "3": 12px
  "4": 16px
  "5": 24px
  "6": 32px
  "7": 48px
  "8": 64px
  "9": 96px
  "10": 128px
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.lg}"
    height: 2rem
  input:
    borderColor: "{colors.border}"
    rounded: "{rounded.lg}"
    height: 2rem
  data-row:
    height: 2.5rem
    paddingX: "{spacing.3}"
  dialog:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.xl}"
---

# Forge

## Overview

**Creative North Star:** Rams governs the shell, Swiss governs the data. A quiet,
bordered workspace where hierarchy comes from type scale and rule weight, so a
self-hosted vault and toolbox reads as calm, precise and trustworthy.

**Product context:** Forge is a self-hosted developer toolbox for one technical
owner on their own hardware: secrets vault, notes board, documents, converters,
crypto and generator tools (one Tools page), Agent Sessions, and a paste-first Home. A web app
(Next.js, shadcn/ui on Base UI, Tailwind v4, lucide icons).

**Mode per surface:**
- Operate: everything in the app shell (Home, Secrets, Notes, Tools, Agent Sessions, Settings).
- Read: the Documents editor and Knowledge excerpts (68ch measure, relaxed leading).
- Persuade / Experience: none. Forge has no marketing surface.

**Key characteristics:**
- One accent color, used for action and focus only; status colors only where state is shown.
- Borders and hairlines instead of shadows; nothing floats unless it is an overlay.
- Dense rows (40px) with strong type contrast between the primary field and its metadata.
- Light and dark at full parity; dark is a cool near-black, not an inversion.

The source of truth for values is `frontend/app/globals.css` (three token layers,
ADR-0017). This file describes them and the rules for using them; if the two
disagree, the CSS wins and this file is out of date.

## Colors

**Strategy:** Restrained. One functional accent (OKLCH hue 275) over cool
neutrals (hue 285), plus four status hues: success 150, warning 80, danger 27,
info 235. Color is rare, so when it appears it means something: an action, focus,
or a state.

**Light or dark:** follows the user's setting (`next-themes`). The choice is saved on the server and wins over the browser's own copy, which only paints the page until the server answers (applied behind the loading screen, so the app doesn't flash the old theme). Forge runs at a
desk, in whatever light the owner works in, so neither theme is primary and every
surface must work in both.

**Token layers.** Components reference only Layer 2 semantic tokens (`--primary`,
`--muted-foreground`, `--success`, `--border-strong`...), never the Layer 1 ramps
(`--forge-neutral-*`, `--forge-accent-*`). Layer 3 holds structural constants.

**Emphasis and interaction.** `--primary` fills the one primary button per view
and marks the active nav item; `--ring` draws focus. `--accent` (a pale tint of
the same hue) marks hover and selection. Each status role comes as a trio:
foreground (`--success`), subtle fill (`--success-subtle`) and border
(`--success-border`), used together by `StatusBadge`. Destructive actions use
`--destructive`.

**Dark theme.** Surfaces step up in lightness for depth (background 0.14, card and
popover 0.18, muted 0.24) instead of using shadows. Text is off-white (0.96), not
#fff. The accent lifts to L 0.71 and status colors into the 0.72-0.82 band for AA
on near-black; their subtle fills become 12% tints and borders 30% tints. Borders
are white at 5/8/16% alpha.

**Contrast:** WCAG 2.1 AA in both themes (4.5:1 text, 3:1 large text and UI
boundaries), measured in Phase 09 T27. The pairs to re-measure are listed at the
bottom of `globals.css`. If light `--muted-foreground` ever fails, it moves to
neutral-600; no consumer gets a special case.

## Typography

**Faces:** Geist Sans for all UI, headings and body; Geist Mono for code, keys,
hashes, ids and timestamps that must align. Both load through `next/font/google`
in `frontend/app/layout.tsx` and bind at `:root` (`--font-sans`, `--font-mono`)
with real fallback stacks. Mono turns ligatures off so `=>` and `!=` in code and
hashes show as typed.

Geist is a common choice and would be a weak display voice. Forge has no display
voice: it is an operate surface, and Geist is a clear, compact UI face for it.

**Scale:** nine steps, and no size outside them:
11px (uppercase labels only), 12 (metadata, timestamps, badges), 13 (dense list
rows), **14 (default UI body)**, 16 (emphasis; mobile input floor), 18 (page
title), 22 (section display), 28, 36 (auth screens only). Tailwind's `text-*`
utilities are wired to this ramp, so `text-sm` is 13px and `text-base` is 14px.

**Registers** (the whole seam between the shell and the data surfaces):
- `.heading-page`: 18px semibold, tight tracking. One per page.
- `.heading-section`: 14px medium, tight tracking.
- `.data-primary`: the row's main field, 14px medium.
- `.data-meta`: 12px muted with tabular numbers, so times and counts align.
- `.label-structural`: 11px uppercase, 0.06em tracking, muted. Column heads and
  group labels on data surfaces only; the only place wide tracking is allowed.

Anything without one of these classes is plain Rams body text. Long-form prose
(Documents) uses line-height 1.7 at a 68ch measure.

Below 768px, inputs, selects and textareas render at 16px so iOS doesn't zoom;
the rest of the UI stays at 14px.

## Layout

The Phase 09 layout invariants (I1-I12, `forge-docs/implementation/Phase-09-Frontend-Reimagine/02_UI.md`),
all expressed as Layer 3 tokens:

| Invariant | Value |
|---|---|
| Spacing (I1) | 4px base; fixed steps 4, 8, 12, 16, 24, 32, 48, 64, 96, 128 |
| Breakpoints (I2) | `md` 768, `lg` 1024, `xl` 1280, `2xl` 1536; mobile-first; validated at 375/768/1024/1440 |
| Sidebar (I3) | 240px; a drawer below `md`, never a narrow rail |
| Filter rail / detail rail (I4) | 224px / 320px; drawers below `lg` |
| Topbar (I5) | 56px, owned by `AppShell` (`--shell-topbar-h`); no page recomputes shell geometry |
| Data row (I6) | 40px desktop, 48px at touch widths |
| Touch target (I7) | at least 44 × 44px below `md` |
| Prose measure (I8) | 68ch |
| Form width (I9) | 32rem single column |
| Dialog tiers (I10) | 24rem confirm, 32rem form, 42rem multi-section, 56rem content; full-width sheet below `md` |
| Control heights (I11) | 28 / 32 / 36px; controls on one line share a height |
| Elevation (I12) | shadows on true overlays only |

Page padding is 16px, 24px from `md`. The minimum supported width is 375px, and
data-dense views get their own mobile layout instead of a squeezed table.

## Elevation & Depth

Depth comes from surface lightness and borders. Shadows (`--elevation-1..3`,
offset and soft blur, darker in dark mode) belong only to dialogs, popovers,
drawers and toasts. Cards, panels, list rows and tool containers carry a border
(`--border`, or `--border-strong` for structural rules), never a shadow. Overlays
sit on `--overlay-scrim`. No glows.

## Shapes

`--radius` is 0.5rem; the scale derives from it (sm 0.3rem, md 0.4rem, lg 0.5rem,
xl 0.7rem). Buttons, inputs and badges use `lg` or smaller; dialogs and sheets use
`xl`. Rounded corners are used sparingly and consistently: no pill buttons, and a
nested element's radius is the outer radius minus the gap between them.

## Components

Primitives live in `frontend/components/ui/` (shadcn `base-nova` on Base UI) and
are styled only through tokens. App-level shared components sit beside them:
`DataList`/`DataListRow`, `FilterRail`, `ConfirmDialog`, `ErrorState`,
`SearchField`, `StatusBadge`, `SectionHeading`, `Toolbar`, `Field`, `KeyValueRow`.
Reuse these before building a new one.

- **Buttons:** one primary (`--primary`) per view; the rest are outline, secondary
  or ghost. Focus-visible shows a 2px `--ring` outline offset 2px. Pressed buttons
  move down 1px. Disabled is 50% opacity and not clickable.
- **Status:** `StatusBadge` pairs a tone with an icon and a text label; color is
  never the only signal.
- **Icons:** lucide. 16px in buttons and controls (the button default), 14px
  inline in dense rows and badges, 12px in extra-small controls. Icon-only
  controls always have an accessible name.
- **Lists:** every list defines its empty state (with a first action), loading
  skeleton (rows in the real geometry) and error state (retry inline).
- **Destructive actions:** a confirmation step (`ConfirmDialog`, 24rem tier);
  nothing is deleted silently.
- **Copy to clipboard:** explicit visual confirmation, with a fallback that works
  on plain-HTTP LAN deployments (`frontend/lib/clipboard.ts`).
- **Forms:** `react-hook-form` + `zod`, inline errors, 32rem column.
- **Navigation:** the sidebar holds the five primary entries (Home, Secrets,
  Notes, Tools, Agents), Documents and Knowledge as sub-entries, and Trash and
  Settings as utilities (`frontend/lib/nav-registry.ts`). Every feature,
  including the palette-only Projects and Project Init, is reachable from the
  command palette (Ctrl/⌘K).

## Do's and Don'ts

- Do reference Layer 2 semantic tokens in components; never a Layer 1 ramp or a raw color.
- Do pick every size from the nine-step ramp and every gap from the spacing steps.
- Do show state with a tint, icon and label (`StatusBadge`), in both themes.
- Do keep rows at 40px and get density from type contrast (`data-primary` over `data-meta`).
- Do check new color pairs against AA in light and dark before shipping.
- Don't put a shadow on a card, panel or row, or a glow on anything.
- Don't nest a card inside a card, or give a card a colored left edge.
- Don't add a second accent hue or a gradient, including on buttons.
- Don't use uppercase tracked labels outside data surfaces, or invent a bespoke dialog width.
- Don't recompute shell geometry in a page (`calc(100dvh - ...)`); `AppShell` owns it.

## Motion

- **Approach:** minimal-functional. Motion explains a change (an overlay opening,
  a row arriving); it never decorates. No bounce or overshoot.
- **Durations:** 50ms instant, 120ms fast (hover, press), 180ms normal (controls,
  popovers), 280ms slow (dialogs, sheets).
- **Easing:** `--easing-out` `cubic-bezier(0, 0, 0.2, 1)` to enter,
  `--easing-default` `cubic-bezier(0.4, 0, 0.2, 1)` to move. Avoid ease-in on UI.
- **Implementation:** Base UI `data-open`/`data-closed` attributes with
  `tw-animate-css` and Tailwind transitions; no animation library.
- **Reduced motion:** `prefers-reduced-motion` sets every duration to 0.
- **The one authored moment:** a new Agent Sessions timeline row fades in over
  150ms ease-out.

## Decisions Log

| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-08-06 | Three-layer token architecture, Geist binding fix, layout invariants I1-I12 | Phase 09 Frontend Reimagine (ADR-0017) |
| 2026-12-07 | DESIGN.md written from the existing system | Created by /design-consultation to document the shipped tokens and Phase 09 invariants in one file (TODOS.md Design item); no visual changes |
