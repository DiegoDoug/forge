#!/usr/bin/env bash
# SessionStart hook: install gstack globally in Claude Code cloud sessions.
#
# Cloud containers start from a fresh home directory, so the global gstack
# install that team mode expects (~/.claude/skills/gstack) is missing there.
# This hook installs it (core, design and browser packs) once per container. Local machines are left alone:
# developers install gstack themselves (see the gstack section in CLAUDE.md),
# and team mode's own SessionStart hook keeps that install up to date.
#
# Fail-open: a failed install never blocks the session. The Skill gate in
# .claude/settings.json then reports gstack as missing, and the next session
# retries.
set -uo pipefail

[ "${CLAUDE_CODE_REMOTE:-}" = "true" ] || exit 0

SKILLS_DIR="$HOME/.claude/skills"
GSTACK_DIR="$SKILLS_DIR/gstack"
# Finish (or give up) before the 300s timeout in .claude/settings.json kills
# the hook: a killed hook cannot clean up after itself.
DEADLINE=280

mkdir -p "$SKILLS_DIR"
# One install per container at a time: a second session waits here for the
# first, then sees its result below instead of trusting a half-made clone.
# The check runs only under the lock, since the clone creates bin/ before setup.
exec 9>"$SKILLS_DIR/.gstack-bootstrap.lock"
if ! flock -w "$DEADLINE" 9; then
  echo "gstack-bootstrap: another session's install is still running" >&2
  exit 0
fi
[ -d "$GSTACK_DIR/bin" ] && exit 0

# The clone already contains bin/, which the check above and the Skill gate
# both read as "installed". Until setup succeeds, any exit (failure, timeout,
# or the hook being terminated) removes the clone so the gate keeps blocking
# and the next session retries.
installing=0
child=""
cleanup() { [ "$installing" = 1 ] && rm -rf "$GSTACK_DIR"; }
# timeout(1) runs in its own process group, so a signal to this hook's group
# never reaches it. Bounded commands run in the background and the trap stops
# them itself: bash runs a trap during `wait`, not during a foreground command.
# Children never get the lock fd (9>&-): a descendant that outlived the hook
# would otherwise hold the lock and stall every later session.
bounded() {
  local secs=$1 rc; shift
  timeout -k 5 "$secs" "$@" </dev/null 9>&- & child=$!
  wait "$child"; rc=$?
  child=""
  return "$rc"
}
on_term() {
  trap '' TERM INT HUP
  [ -n "$child" ] && kill -TERM "$child" 2>/dev/null && wait "$child" 2>/dev/null
  cleanup
  exit 0
}
trap on_term TERM INT HUP

# timeout 0 would mean "no limit", so never start with too little time left
# (a session can spend most of the deadline waiting for the lock).
if [ $((DEADLINE - SECONDS)) -lt 60 ]; then
  echo "gstack-bootstrap: not enough time left to install; the next session retries" >&2
  exit 0
fi

{
  echo "gstack-bootstrap: installing gstack into $GSTACK_DIR"
  # A hook killed mid-clone can leave a directory without bin/; git refuses
  # to clone into it, so clear it first.
  [ -e "$GSTACK_DIR" ] && rm -rf "$GSTACK_DIR"
  installing=1
  if ! bounded $((DEADLINE - SECONDS)) \
      git clone --single-branch --depth 1 https://github.com/garrytan/gstack.git "$GSTACK_DIR"; then
    cleanup
    echo "gstack-bootstrap: clone failed; gstack skills unavailable this session"
  elif left=$((DEADLINE - SECONDS)); [ "$left" -lt 30 ]; then
    cleanup
    echo "gstack-bootstrap: no time left for setup after the clone; the next session retries"
  elif ! bounded "$left" bash -c 'cd "$1" && exec ./setup --team --no-plan-tune-hooks --pack core,design,browser' _ "$GSTACK_DIR"; then
    cleanup
    echo "gstack-bootstrap: setup failed; removed the partial install, the next session retries"
  else
    installing=0
  fi
} >&2

exit 0
