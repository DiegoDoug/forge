## Skill routing

When the user's request matches an available skill, invoke it via the Skill tool. Route only to skills in the session's available-skills list; answer directly for quick questions or small scoped edits.

Key routing rules:
- Product ideas/brainstorming → invoke /office-hours
- QA/testing site behavior → invoke /qa
- Code review/diff check → invoke /review
- Ship/deploy/PR → invoke /gstack-ship

Do not suggest or auto-invoke other gstack skills: they run when the user types them, or when a running skill hands off to them (`gstack-config set proactive all` routes every skill).

## gstack (REQUIRED — global install)

**Before doing ANY work, verify gstack is installed:**

```bash
_GS=""
for _D in "${GSTACK_ROOT:-}" "$HOME/.claude/skills/gstack" "$HOME/.codex/skills/gstack" "$HOME/.factory/skills/gstack" "$HOME/.kiro/skills/gstack" "$HOME/.config/opencode/skills/gstack" "$HOME/.slate/skills/gstack" "$HOME/.cursor/skills/gstack" "$HOME/.openclaw/skills/gstack" "$HOME/.hermes/skills/gstack" "$HOME/.gbrain/skills/gstack" "$HOME/.copilot/skills/gstack" "$HOME/.gemini/antigravity-cli/skills/gstack" "$HOME/.gemini/skills/gstack" "$HOME/.gstack/repos/gstack"; do
  [ -z "$_GS" ] && [ -n "$_D" ] && [ -d "$_D/bin" ] && _GS="$_D"
done
[ -n "$_GS" ] && echo "GSTACK_OK: $_GS" || echo "GSTACK_MISSING"
```

If GSTACK_MISSING: STOP. Do not proceed. Tell the user:

> gstack is required for all AI-assisted work in this repo.
> Install it:
> ```bash
> git clone --depth 1 https://github.com/garrytan/gstack.git ~/.claude/skills/gstack
> cd ~/.claude/skills/gstack && ./setup --team
> ```
> Then restart your AI coding tool.

Do not skip skills, ignore gstack errors, or work around missing gstack.

Using gstack skills: After install, skills like /office-hours, /qa, /review,
/gstack-ship and /browse are available (core, design and browser packs).
Use /browse from gstack for all web browsing. Never use mcp__claude-in-chrome__* tools.
Use the resolved install path above for gstack file paths
(default: ~/.claude/skills/gstack).

The Skill gate in .claude/settings.json runs .claude/hooks/check-gstack.cjs with
Node.js and blocks when it cannot run. If a skill is blocked with "node: not
found", tell the user to install Node.js (https://nodejs.org); if it is blocked
with "Cannot find module ... check-gstack.cjs", the hook file is missing from
this checkout. Do not work around either block.

## Revamp process (gstack leads)

For the Forge revamp, gstack's workflow is the process of record:
/office-hours → /autoplan (or the individual plan reviews) → build → /review → /qa → /gstack-ship.
The design docs and plans those skills produce are the spec for revamp work.
The phase-gated process in forge-docs/ (phases, FDK verification gates,
documentation-first updates) is frozen during the revamp: do not advance phases
or require forge-docs updates before code. forge-docs/ stays as reference for
how the current system works; read it for context, but it no longer gates changes.

## Design System
Read DESIGN.md before visual or UI work: it defines the fonts, colors, spacing, and
aesthetic direction. Ask the user before departing from it. When reviewing or QA-ing
UI, flag code that doesn't match DESIGN.md.

## Testing

Run every suite before shipping (each from the repo root):

- Backend: `cd backend && python -m pytest -q -p no:warnings` (tests in `backend/tests/`)
- Frontend unit: `cd frontend && npm test` (`node --test` over `features/**` and `lib/**` `*.test.mjs`)
- Frontend lint: `cd frontend && npm run lint`
- Browser E2E: `cd frontend && npm run build && e2e/run.sh` (serves the built `.next`, so build first; ~10 min)

When fixing a bug, write a regression test that fails before the fix.
