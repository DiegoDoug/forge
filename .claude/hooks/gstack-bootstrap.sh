#!/usr/bin/env bash
# SessionStart hook: install gstack globally in Claude Code cloud sessions.
#
# Cloud containers start from a fresh home directory, so the global gstack
# install that team mode expects (~/.claude/skills/gstack) is missing there.
# This hook installs it (core + design packs) once per container. Local machines are left alone:
# developers install gstack themselves (see the gstack section in CLAUDE.md),
# and team mode's own SessionStart hook keeps that install up to date.
#
# Fail-open: a failed install never blocks the session. The Skill gate in
# .claude/settings.json then reports gstack as missing.
set -uo pipefail

[ "${CLAUDE_CODE_REMOTE:-}" = "true" ] || exit 0

GSTACK_DIR="$HOME/.claude/skills/gstack"
[ -d "$GSTACK_DIR/bin" ] && exit 0

{
  echo "gstack-bootstrap: installing gstack into $GSTACK_DIR"
  mkdir -p "$HOME/.claude/skills"
  if git clone --single-branch --depth 1 https://github.com/garrytan/gstack.git "$GSTACK_DIR"; then
    # The clone already contains bin/, which the skip check above and the Skill
    # gate both read as "installed". If setup fails, or would outlive the hook's
    # 300s limit, remove the clone so the gate keeps blocking and the next
    # session retries instead of running with no skills registered.
    if ! (cd "$GSTACK_DIR" && timeout 270 ./setup --team --no-plan-tune-hooks --pack core,design </dev/null); then
      rm -rf "$GSTACK_DIR"
      echo "gstack-bootstrap: setup failed; removed the partial install, the next session retries"
    fi
  else
    echo "gstack-bootstrap: clone failed; gstack skills unavailable this session"
  fi
} >&2

exit 0
