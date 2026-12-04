# Tests for the gstack team-mode hooks in .claude/ (setup-only change).
#
# Value: protects=Skill gate deny path (exit 2 + deny JSON + install text);
#   fails_when=gate stops blocking with no gstack install, or exits/prints wrong shape;
#   why_new=no automated test touched .claude/ before; seam=none;
#   no_claim=Claude Code actually honouring exit 2 / permissionDecision.
# Value: protects=Skill gate allow paths (GSTACK_ROOT, ~/.claude, ~/.codex installs);
#   fails_when=gate false-blocks a valid non-default install (#2500 regression);
#   why_new=only checked by hand before; seam=none; no_claim=other host dirs beyond the 3 sampled.
# Value: protects=SessionStart bootstrap no-op / install / fail-open branches;
#   fails_when=bootstrap runs locally, reinstalls, drops setup flags, exits non-zero on failure,
#   or leaves a half install (clone with bin/; setup failed, timed out or was terminated)
#   that the gate accepts, or a stale partial dir that blocks every later clone;
#   why_new=only checked by hand before; seam=none (fake git/setup on PATH, HOME=tmp_path);
#   no_claim=the real gstack clone or setup succeeds over the network.
# Value: protects=settings.json hook registration (matcher, onFailure block, gate command, SessionStart path+timeout);
#   fails_when=registration is renamed/removed or the gate command no longer resolves the hook file;
#   why_new=no test before; seam=none; no_claim=Claude Code blocking when node itself is missing.
# Value: protects=.gitignore rules sharing settings.json + hooks/ but keeping settings.local.json local;
#   fails_when=.gitignore edit drops the shared hooks or starts tracking local settings;
#   why_new=no test before; seam=none; no_claim=files already force-added to the index.
import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GATE = REPO / ".claude" / "hooks" / "check-gstack.cjs"
BOOTSTRAP = REPO / ".claude" / "hooks" / "gstack-bootstrap.sh"
SETTINGS = REPO / ".claude" / "settings.json"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
# The bootstrap only runs in Linux cloud containers and uses util-linux flock
# and GNU timeout, which macOS and Windows dev machines lack.
needs_linux_tools = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("bash", "flock", "timeout")),
    reason="bootstrap needs bash, flock and timeout (Linux cloud sessions only)")


def _clean_env(home: Path, **extra) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("GSTACK_ROOT", "CLAUDE_CODE_REMOTE", "USERPROFILE", "CLAUDE_PROJECT_DIR")}
    env["HOME"] = str(home)
    env.update(extra)
    return env


def _run_gate(env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(GATE)], env=env, capture_output=True, text=True, timeout=30)


@needs_node
def test_gate_denies_when_gstack_missing(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    # A gstack dir without bin/ must not count as an install.
    (home / ".claude" / "skills" / "gstack").mkdir(parents=True)
    res = _run_gate(_clean_env(home))
    assert res.returncode == 2
    out = json.loads(res.stdout.strip())
    hso = out["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse"
    assert hso["permissionDecision"] == "deny"
    assert "BLOCKED: gstack is not installed" in res.stderr
    assert "git clone --depth 1 https://github.com/garrytan/gstack.git" in res.stderr


@needs_node
@pytest.mark.parametrize("where", ["GSTACK_ROOT", ".claude/skills/gstack", ".codex/skills/gstack"])
def test_gate_allows_when_gstack_installed(tmp_path, where):
    home = tmp_path / "home"
    home.mkdir()
    extra = {}
    if where == "GSTACK_ROOT":
        root = tmp_path / "custom-gstack"
        extra["GSTACK_ROOT"] = str(root)
    else:
        root = home / where
    (root / "bin").mkdir(parents=True)
    res = _run_gate(_clean_env(home, **extra))
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout.strip()) == {}
    assert res.stderr == ""


FAKE_GIT = """#!/usr/bin/env bash
echo "$@" >> "{log}"
[ "{mode}" = "clone_fail" ] && exit 128
dest="${{@: -1}}"
# Like real git, refuse to clone into a non-empty directory.
[ -n "$(ls -A "$dest" 2>/dev/null)" ] && exit 128
# Upstream gstack tracks bin/ in git, so a real clone creates it before setup runs.
mkdir -p "$dest/bin"
cat > "$dest/setup" <<'EOF'
#!/usr/bin/env bash
echo "$@" >> "{log}.setup"
[ "{mode}" = "setup_fail" ] && exit 1
[ "{mode}" = "killed" ] && sleep 30
[ "{mode}" = "slow" ] && sleep 1
touch .setup-ran
exit 0
EOF
chmod +x "$dest/setup"
"""


@needs_linux_tools
@pytest.mark.parametrize("case", ["local", "already_installed", "install", "clone_fail", "setup_fail",
                                  "stale_dir", "killed"])
def test_bootstrap_branches(tmp_path, case):
    home = tmp_path / "home"
    home.mkdir()
    stub_dir = tmp_path / "stubbin"
    stub_dir.mkdir()
    log = tmp_path / "git.log"
    git = stub_dir / "git"
    git.write_text(FAKE_GIT.format(log=log, mode=case))
    git.chmod(0o755)
    gstack = home / ".claude" / "skills" / "gstack"
    if case == "already_installed":
        (gstack / "bin").mkdir(parents=True)
    if case == "stale_dir":
        # A hook killed mid-clone leaves a directory with no bin/.
        (gstack / ".git").mkdir(parents=True)

    env = _clean_env(home, PATH=f"{stub_dir}{os.pathsep}{os.environ['PATH']}")
    if case != "local":
        env["CLAUDE_CODE_REMOTE"] = "true"
    if case == "killed":
        # Claude Code terminating the hook mid-setup: SIGTERM to its process group.
        proc = subprocess.Popen(["bash", str(BOOTSTRAP)], env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, start_new_session=True)
        deadline = time.monotonic() + 10
        while not (gstack / "setup").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.3)
        os.killpg(proc.pid, signal.SIGTERM)
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 0, err
        assert out == ""
        assert not gstack.exists(), "terminated hook must remove the partial clone"
        return
    res = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True, timeout=60)

    assert res.returncode == 0, res.stderr  # fail-open in every branch
    assert res.stdout == ""
    setup_log = Path(f"{log}.setup")
    if case in ("local", "already_installed"):
        assert not log.exists(), "bootstrap must not clone"
        assert res.stderr == ""
        return
    clone_args = log.read_text().split()
    assert clone_args[0] == "clone"
    assert "https://github.com/garrytan/gstack.git" in clone_args
    assert clone_args[-1] == str(gstack)
    if case == "clone_fail":
        assert "clone failed" in res.stderr
        assert not setup_log.exists()
        return
    assert setup_log.read_text().split() == ["--team", "--no-plan-tune-hooks", "--pack", "core,design,browser"]
    if case in ("install", "stale_dir"):
        assert (gstack / ".setup-ran").is_file()
        assert "failed" not in res.stderr
    else:
        assert "setup failed" in res.stderr
        # The partial clone is removed so the gate keeps denying and the next
        # session retries (a clone alone already contains bin/).
        assert not gstack.exists()
        if shutil.which("node"):
            gate = _run_gate(_clean_env(home))
            assert gate.returncode == 2


@needs_node
def test_settings_registers_gate_and_bootstrap(tmp_path):
    settings = json.loads(SETTINGS.read_text())
    pre = settings["hooks"]["PreToolUse"]
    gate_entries = [e for e in pre if e["matcher"] == "Skill|skill"]
    assert len(gate_entries) == 1
    (gate_hook,) = gate_entries[0]["hooks"]
    assert gate_hook["type"] == "command"
    assert gate_hook["onFailure"] == "block"
    assert "check-gstack.cjs" in gate_hook["command"]

    # The registered command must resolve the hook file from the repo root.
    home = tmp_path / "home"
    home.mkdir()
    fake = tmp_path / "gstack"
    (fake / "bin").mkdir(parents=True)
    env = _clean_env(home, GSTACK_ROOT=str(fake), CLAUDE_PROJECT_DIR=str(REPO))
    res = subprocess.run(gate_hook["command"], shell=True, cwd=REPO, env=env,
                         capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout.strip()) == {}

    (start_entry,) = settings["hooks"]["SessionStart"]
    (start_hook,) = start_entry["hooks"]
    assert start_hook["type"] == "command"
    assert start_hook["command"] == '"$CLAUDE_PROJECT_DIR"/.claude/hooks/gstack-bootstrap.sh'
    assert start_hook["timeout"] == 300
    assert os.access(BOOTSTRAP, os.X_OK)


def test_gitignore_shares_team_config_only():
    def ignored(rel):
        res = subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=REPO,
                             capture_output=True, text=True, timeout=30)
        assert res.returncode in (0, 1), res.stderr
        return res.returncode == 0

    assert not ignored(".claude/settings.json")
    assert not ignored(".claude/hooks/gstack-bootstrap.sh")
    assert not ignored(".claude/hooks/check-gstack.cjs")
    assert ignored(".claude/settings.local.json")
    assert ignored(".claude/foo")


@needs_linux_tools
def test_bootstrap_second_session_waits_for_running_install(tmp_path):
    # The clone creates bin/ before setup finishes; a second SessionStart in the
    # same container must wait for the first install, not trust the half-made clone.
    home = tmp_path / "home"
    home.mkdir()
    stub_dir = tmp_path / "stubbin"
    stub_dir.mkdir()
    log = tmp_path / "git.log"
    git = stub_dir / "git"
    git.write_text(FAKE_GIT.format(log=log, mode="slow"))
    git.chmod(0o755)
    gstack = home / ".claude" / "skills" / "gstack"
    env = _clean_env(home, PATH=f"{stub_dir}{os.pathsep}{os.environ['PATH']}", CLAUDE_CODE_REMOTE="true")

    first = subprocess.Popen(["bash", str(BOOTSTRAP)], env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 10
    while not (gstack / "bin").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (gstack / "bin").exists() and not (gstack / ".setup-ran").exists()
    second = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True, timeout=60)
    # Checked before reaping the first install: the second session must not have
    # returned while setup was still running.
    assert (gstack / ".setup-ran").is_file(), "second session returned before setup finished"
    first.communicate(timeout=60)

    assert second.returncode == 0 and first.returncode == 0
    assert log.read_text().count("clone") == 1
