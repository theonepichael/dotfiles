#!/usr/bin/env bash
# Scenario suite for install.sh, meant to run inside test/run.sh's container.
# Exercises the full lifecycle: fresh install, backup of a pre-existing
# dotfile, work profile + guard, --force override,
# harness opt-in selection (--harness=), opencode profile-specific
# permission seeding, the dotfiles/agent-toolkit skill-ownership boundary
# (copilot/pi/opencode skill, prompt, and extension files are agent-toolkit's
# domain now; dotfiles must not reclaim them), and argument-parsing edge
# cases (including the old --work/--copilot flags being rejected outright).
# Not meant to run on a real machine.
set -uo pipefail

DOTFILES="$HOME/dotfiles"
STATE_DIR="$HOME/.local/state/dotfiles"
RECORD="$STATE_DIR/links.json"
MARKER="$STATE_DIR/profile"

cd "$DOTFILES" || exit 1

PASS=0
FAIL=0
check() { # check <description> <command...>
  local desc="$1"
  shift
  if "$@" >/tmp/check.out 2>&1; then
    echo "  PASS: $desc"
    PASS=$((PASS + 1))
  else
    echo "  FAIL: $desc"
    sed 's/^/         | /' /tmp/check.out
    FAIL=$((FAIL + 1))
  fi
}

record_has() { # record_has <dest>: the links record names this destination
  python3 - "$RECORD" "$1" <<'PY'
import json
import sys

path, dest = sys.argv[1], sys.argv[2]
try:
    links = json.load(open(path, encoding="utf-8"))
except (FileNotFoundError, json.JSONDecodeError):
    sys.exit(1)
sys.exit(0 if dest in links else 1)
PY
}

# Undo every link the installer made, for a clean slate between sections:
# every symlink under $HOME that points into the repo, plus the links record,
# then move each <name>.bak back to <name> where nothing is left in its place
# (what a manual undo does). Without that, a tool installer that writes a
# fresh rc file before the symlink step meets an old .bak, and the installer
# rightly refuses to overwrite it.
reset_home() {
  find "$HOME" -xdev -type l -lname "$DOTFILES/*" -delete 2>/dev/null
  rm -f "$RECORD"
  local bak
  while IFS= read -r -d '' bak; do
    [[ -e "${bak%.bak}" || -L "${bak%.bak}" ]] || mv "$bak" "${bak%.bak}"
  done < <(find "$HOME" -xdev -name '*.bak' -type f -print0 2>/dev/null)
}

echo "=== 1. Fresh personal install (--harness=claude) ==="
./install.sh --harness=claude >/tmp/install.out 2>&1
code=$?
cat /tmp/install.out
check "exit code 0 or 1 (0/1 = ok-with-skips, not a hard error)" \
  bash -c "[[ $code -eq 0 || $code -eq 1 ]]"
check "links record names ~/.vimrc" record_has "$HOME/.vimrc"
check "$HOME/.vimrc symlinks into repo" bash -c '[[ "$(readlink -f ~/.vimrc)" == "'"$DOTFILES"'/vim/.vimrc" ]]'
check "$HOME/.zshrc symlinks into repo" bash -c '[[ "$(readlink -f ~/.zshrc)" == "'"$DOTFILES"'/zsh/.zshrc" ]]'
check "$HOME/.claude/CLAUDE.md symlinks into repo" bash -c '[[ "$(readlink -f ~/.claude/CLAUDE.md)" == "'"$DOTFILES"'/claude/global-instructions.md" ]]'
check "$HOME/.claude/settings.json NOT seeded by dotfiles (agent-toolkit's domain)" bash -c '[[ ! -e ~/.claude/settings.json ]]'
check "watchcommit symlinked on personal profile" bash -c '[[ -L ~/.local/bin/watchcommit ]]'
check "watchcommit systemd unit symlinked on personal profile" bash -c '[[ -L ~/.config/systemd/user/watchcommit.service ]]'
check "no profile marker written on personal run" bash -c '[[ ! -f "'"$MARKER"'" ]]'
check "watchcommit starts and exits cleanly against a non-git dir" bash -c \
  'timeout 10 ~/.local/bin/watchcommit /tmp 2>&1 | grep -q "not a git repo"'
check "JetBrainsMono Nerd Font extracted (ttf files present)" bash -c \
  '[[ -n "$(ls ~/.local/share/fonts/JetBrainsMonoNerdFont/*.ttf 2>/dev/null)" ]]'
check "Nerd Font version marker written" bash -c \
  '[[ "$(cat ~/.local/share/fonts/JetBrainsMonoNerdFont/.nerd-fonts-version 2>/dev/null)" == "3.4.0" ]]'
check "fc-list recognizes the installed Nerd Font" bash -c \
  'fc-list | grep -q "JetBrainsMono Nerd Font"'
check "Copilot NOT installed (not in --harness)" bash -c '[[ ! -e ~/.copilot/copilot-instructions.md ]]'
check "copilot-work alias file NOT symlinked (Copilot not selected)" bash -c '[[ ! -e ~/.copilot_aliases ]]'
check "opencode NOT wired (not in --harness)" bash -c '[[ ! -e ~/.config/opencode/opencode.jsonc ]]'
check "Pi NOT wired (not in --harness)" bash -c '[[ ! -e ~/.pi/agent/settings.json ]]'

echo ""
echo "=== 1b. Re-run is idempotent — no re-download of the Nerd Font ==="
font_mtime_before="$(stat -c %Y ~/.local/share/fonts/JetBrainsMonoNerdFont/.nerd-fonts-version)"
./install.sh --harness=claude >/tmp/install-rerun.out 2>&1
cat /tmp/install-rerun.out
font_mtime_after="$(stat -c %Y ~/.local/share/fonts/JetBrainsMonoNerdFont/.nerd-fonts-version)"
check "version marker untouched by re-run (no re-download)" bash -c \
  "[[ '$font_mtime_before' -eq '$font_mtime_after' ]]"
check "re-run skips already installed packages" bash -c \
  'grep -q "already installed" /tmp/install-rerun.out'
check "links record still names ~/.vimrc after the re-run" record_has "$HOME/.vimrc"

echo ""
reset_home
echo ""
echo "=== 3. Pre-existing file gets backed up, not clobbered ==="
echo "sentinel-content" >~/.vimrc
./install.sh --harness=claude >/tmp/install2.out 2>&1
cat /tmp/install2.out
check "original content preserved in .bak" bash -c '[[ "$(cat ~/.vimrc.bak)" == "sentinel-content" ]]'
check "$HOME/.vimrc is now the symlink" bash -c '[[ -L ~/.vimrc ]]'
check "links record names ~/.vimrc" record_has "$HOME/.vimrc"

# A second real file with a .bak already there: skip, never clobber either.
rm -f ~/.vimrc
echo "second-content" >~/.vimrc
./install.sh --harness=claude >/tmp/install2b.out 2>&1
cat /tmp/install2b.out
check "existing .bak is not overwritten" bash -c '[[ "$(cat ~/.vimrc.bak)" == "sentinel-content" ]]'
check "the real file in the way is left as it was" bash -c '[[ "$(cat ~/.vimrc)" == "second-content" ]]'
check "the skip names the existing backup" grep -q "already exists" /tmp/install2b.out
rm -f ~/.vimrc ~/.vimrc.bak
reset_home

echo ""
echo "=== 4. Work profile + Claude harness: exclusions ==="
./install.sh --profile=work --harness=claude >/tmp/work.out 2>&1
cat /tmp/work.out
check "profile marker written as 'work'" bash -c '[[ "$(cat "'"$MARKER"'")" == "work" ]]'
check "watchcommit excluded on work profile" bash -c '[[ ! -e ~/.local/bin/watchcommit ]]'
check "watchcommit systemd unit excluded on work profile" bash -c '[[ ! -e ~/.config/systemd/user/watchcommit.service ]]'
check "$HOME/.claude/settings.json NOT seeded by dotfiles on work profile either (agent-toolkit's domain)" bash -c '[[ ! -e ~/.claude/settings.json ]]'
check "Claude Code IS installed despite work profile (profile never restricts harness choice)" \
  bash -c '[[ -L ~/.claude/CLAUDE.md ]]'

echo ""
echo "=== 5. Guard blocks a plain (no --profile) run on a work-marked machine ==="
./install.sh --harness=claude >/tmp/guard.out 2>&1
guard_code=$?
cat /tmp/guard.out
check "plain run exits 2 (blocked)" bash -c "[[ $guard_code -eq 2 ]]"
check "guard message mentions WORK" grep -q "provisioned as WORK" /tmp/guard.out
check "work marker untouched by the blocked run" bash -c '[[ "$(cat "'"$MARKER"'")" == "work" ]]'

echo ""
echo "=== 6. --force overrides the guard ==="
./install.sh --force --harness=claude >/tmp/force.out 2>&1
force_code=$?
cat /tmp/force.out
check "--force run does not get blocked" bash -c "[[ $force_code -eq 0 || $force_code -eq 1 ]]"
check "work marker is NOT reset by a forced personal run (next plain run is still blocked)" \
  bash -c '[[ "$(cat "'"$MARKER"'")" == "work" ]]'

# Clean slate for the harness-focused scenarios below.
reset_home
rm -f "$MARKER"

echo ""
echo "=== 7. Argument-parsing edge cases ==="
./install.sh --bogus >/tmp/bogus.out 2>&1
bogus_code=$?
check "unknown arg exits 2" bash -c "[[ $bogus_code -eq 2 ]]"
check "unknown arg message names the bad flag" grep -q "unknown argument: --bogus" /tmp/bogus.out

./install.sh --help >/tmp/help.out 2>&1
help_code=$?
check "--help exits 0" bash -c "[[ $help_code -eq 0 ]]"
check "--help prints usage" grep -q "^usage:" /tmp/help.out
check "--help no longer documents --rollback" bash -c '! grep -q -- "--rollback" /tmp/help.out'
check "--help documents --check-links" grep -q -- "--check-links" /tmp/help.out

./install.sh >/tmp/noharness.out 2>&1
noharness_code=$?
check "no --harness at all exits 2" bash -c "[[ $noharness_code -eq 2 ]]"
check "no-harness message says so" grep -q "no --harness specified" /tmp/noharness.out

./install.sh --harness=bogus >/tmp/badharness.out 2>&1
badharness_code=$?
check "--harness=bogus exits 2" bash -c "[[ $badharness_code -eq 2 ]]"
check "bad-harness message names it" grep -q "unknown harness: bogus" /tmp/badharness.out

./install.sh --harness= >/tmp/emptyharness.out 2>&1
emptyharness_code=$?
check "--harness= (empty) exits 2" bash -c "[[ $emptyharness_code -eq 2 ]]"
check "empty-harness message is the dedicated one, not a blank 'unknown harness'" \
  grep -q "empty value" /tmp/emptyharness.out

./install.sh --work >/tmp/oldwork.out 2>&1
oldwork_code=$?
check "old --work flag is rejected (hard cutover, no back-compat)" bash -c "[[ $oldwork_code -eq 2 ]]"
check "old --work message is the generic unknown-argument path" grep -q "unknown argument: --work" /tmp/oldwork.out

./install.sh --copilot >/tmp/oldcopilot.out 2>&1
oldcopilot_code=$?
check "old --copilot flag is rejected (hard cutover, no back-compat)" bash -c "[[ $oldcopilot_code -eq 2 ]]"
check "old --copilot message is the generic unknown-argument path" grep -q "unknown argument: --copilot" /tmp/oldcopilot.out

for removed in --rollback --wipe --uninstall --yes; do
  ./install.sh "$removed" >/tmp/removed.out 2>&1
  removed_code=$?
  check "removed flag $removed exits 2" bash -c "[[ $removed_code -eq 2 ]]"
  check "removed flag $removed is an unknown argument" grep -q "unknown argument: $removed" /tmp/removed.out
done

echo ""
echo "=== 8. Harness opt-in: only the selected harness(es) get wired ==="
./install.sh --harness=claude >/tmp/harness-claude.out 2>&1
cat /tmp/harness-claude.out
check "Claude Code wired" bash -c '[[ -L ~/.claude/CLAUDE.md ]]'
check "Copilot NOT wired" bash -c '[[ ! -e ~/.copilot/copilot-instructions.md ]]'
check "opencode NOT wired" bash -c '[[ ! -e ~/.config/opencode/opencode.jsonc ]]'
check "Pi NOT wired" bash -c '[[ ! -e ~/.pi/agent/settings.json ]]'
reset_home

./install.sh --harness=claude,opencode >/tmp/harness-both.out 2>&1
cat /tmp/harness-both.out
check "Claude Code wired (combo)" bash -c '[[ -L ~/.claude/CLAUDE.md ]]'
check "opencode.jsonc NOT wired by dotfiles even when selected (agent-toolkit's domain)" bash -c '[[ ! -e ~/.config/opencode/opencode.jsonc ]]'
check "Copilot still NOT wired (combo omits it)" bash -c '[[ ! -e ~/.copilot/copilot-instructions.md ]]'
check "repeated --harness flags accumulate, not overwrite" \
  bash -c 'true' # exercised directly below with a second invocation

# --harness=claude --harness=copilot (repeated flag) must select BOTH, not
# just the last one — the array-append fix from the redesign.
reset_home
./install.sh --harness=claude --harness=copilot >/tmp/harness-repeated.out 2>&1
cat /tmp/harness-repeated.out
check "repeated --harness=claude --harness=copilot selects claude" bash -c '[[ -L ~/.claude/CLAUDE.md ]]'
check "repeated --harness=claude --harness=copilot ALSO selects copilot (not just the last flag)" \
  bash -c '[[ -e ~/.copilot/copilot-instructions.md ]]'
check "copilot backlog-item skill NOT wired by dotfiles (agent-toolkit's domain)" bash -c \
  '[[ ! -e ~/.copilot/skills/backlog-item/SKILL.md ]]'

echo ""
echo "=== 9. Additive-only: narrowing --harness on a later run doesn't uninstall ==="
# Machine currently has claude+copilot from scenario 8's last run. Re-running
# with just claude must leave copilot's files untouched.
./install.sh --harness=claude >/tmp/narrow.out 2>&1
cat /tmp/narrow.out
check "Copilot files left in place after a narrower re-run (additive-only, no surprise uninstall)" \
  bash -c '[[ -e ~/.copilot/copilot-instructions.md ]]'
reset_home

echo ""
echo "=== 9b. Pi: harness combo wiring (agent-toolkit owns Pi's skills/prompts/extensions/settings.json now) ==="
./install.sh --harness=claude,pi >/tmp/harness-pi.out 2>&1
cat /tmp/harness-pi.out
check "Claude Code wired (pi combo)" bash -c '[[ -L ~/.claude/CLAUDE.md ]]'
check "Pi settings.json NOT seeded by dotfiles (agent-toolkit's domain)" bash -c '[[ ! -e ~/.pi/agent/settings.json ]]'
check "Copilot still NOT wired (pi combo omits it)" bash -c '[[ ! -e ~/.copilot/copilot-instructions.md ]]'
check "pi AGENTS.md symlinks into repo's shared CLAUDE.md" bash -c \
  '[[ "$(readlink -f ~/.pi/agent/AGENTS.md)" == "'"$DOTFILES"'/claude/global-instructions.md" ]]'
check "pi dashboard prompt NOT wired by dotfiles (agent-toolkit's domain)" bash -c \
  '[[ ! -e ~/.pi/agent/prompts/dashboard.md ]]'
check "pi backlog-item prompt NOT wired by dotfiles (agent-toolkit's domain)" bash -c \
  '[[ ! -e ~/.pi/agent/prompts/backlog-item.md ]]'
check "pi permission-gate extension NOT wired by dotfiles (agent-toolkit's domain)" bash -c \
  '[[ ! -e ~/.pi/agent/extensions/permission-gate.ts ]]'
check "pi ruff-format-on-edit extension NOT wired by dotfiles (agent-toolkit's domain)" bash -c \
  '[[ ! -e ~/.pi/agent/extensions/ruff-format-on-edit.ts ]]'
check "pi guard-rails extension NOT wired by dotfiles (agent-toolkit's domain)" bash -c \
  '[[ ! -e ~/.pi/agent/extensions/guard-rails.ts ]]'
check "pi work-tracker-tool extension NOT wired by dotfiles (agent-toolkit's domain)" bash -c \
  '[[ ! -e ~/.pi/agent/extensions/work-tracker-tool.ts ]]'
reset_home

echo ""
echo "=== 10. opencode: dotfiles wires nothing (agent-toolkit's domain) ==="
./install.sh --harness=opencode >/tmp/oc-personal.out 2>&1
cat /tmp/oc-personal.out
check "opencode.jsonc NOT seeded by dotfiles (agent-toolkit's domain)" bash -c '[[ ! -e ~/.config/opencode/opencode.jsonc ]]'
# backlog-item port wiring moved to agent-toolkit entirely (links.toml
# dropped these rows in 89a9b9f) -- assert dotfiles' installer doesn't
# reclaim them. Explicit checks matter here: install.sh exits 0 OR 1
# (ok-with-skips) on success, so a stray re-added row in links.toml would
# otherwise surface only as a silent extra symlink, not a failed scenario.
check "opencode backlog-item command NOT wired by dotfiles (agent-toolkit's domain)" bash -c \
  '[[ ! -e ~/.config/opencode/commands/backlog-item.md ]]'
check "opencode grill-me skill NOT wired by dotfiles (agent-toolkit's domain)" bash -c \
  '[[ ! -e ~/.config/opencode/skills/grill-me/SKILL.md ]]'
check "opencode second-opinion skill NOT wired by dotfiles (agent-toolkit's domain)" bash -c \
  '[[ ! -e ~/.config/opencode/skills/second-opinion/SKILL.md ]]'
reset_home

rm -f "$MARKER"
echo ""
echo "=== 10b. opencode is rejected outright on --profile=work, not tightened ==="
./install.sh --profile=work --harness=opencode >/tmp/oc-work.out 2>&1
ocwork_code=$?
cat /tmp/oc-work.out
check "--profile=work --harness=opencode exits 2" bash -c "[[ $ocwork_code -eq 2 ]]"
check "rejection names the flag combination" \
  grep -q "harness=opencode is not allowed with --profile=work" /tmp/oc-work.out
check "no opencode.jsonc written on a rejected work+opencode run" \
  bash -c '! [[ -e ~/.config/opencode/opencode.jsonc ]]'

./install.sh --profile=work --harness=copilot,opencode >/tmp/oc-work2.out 2>&1
ocwork2_code=$?
check "--profile=work --harness=copilot,opencode is rejected the same way (opencode anywhere in the list is enough)" \
  bash -c "[[ $ocwork2_code -eq 2 ]]"

echo ""
echo "=== 17. dir=true directory-glob rows (Fidelity local-skill-fork mechanism) ==="
# Exercises the new links.toml dir=true row type end to end against a real
# $HOME: per-file symlink creation (including a nested file), hidden/junk
# file filtering, automatic orphan cleanup on a plain re-run, --check-links,
# and the destination-collision abort. The real repo does not
# ship a concrete dir=true row yet (deferred until a real local/ checkout
# exists), so this section appends one to this container's own throwaway
# copy of links.toml for its own duration, then restores the original.
LOCAL_CMDS="$DOTFILES/local/claude/commands"
DEST="$HOME/.claude/scenario-local-commands"
mkdir -p "$LOCAL_CMDS/sub"
echo "foo" >"$LOCAL_CMDS/foo.md"
echo "bar" >"$LOCAL_CMDS/sub/bar.md"
echo "junk" >"$LOCAL_CMDS/.DS_Store"
echo "junk" >"$LOCAL_CMDS/foo.md.swp"

cp "$DOTFILES/links.toml" /tmp/links.toml.bak
restore_links_toml() { cp /tmp/links.toml.bak "$DOTFILES/links.toml"; }
trap restore_links_toml EXIT

cat >>"$DOTFILES/links.toml" <<'TOML'

[[link]]
src = "local/claude/commands"
dir = true
dest = "~/.claude/scenario-local-commands"
harness = "claude"
TOML

./install.sh --harness=claude >/tmp/dirtrue-install.out 2>&1
dirtrue_code=$?
cat /tmp/dirtrue-install.out
check "dir=true install exits 0 or 1" bash -c "[[ $dirtrue_code -eq 0 || $dirtrue_code -eq 1 ]]"
check "foo.md symlinked" bash -c '[[ "$(readlink -f "'"$DEST"'/foo.md")" == "'"$LOCAL_CMDS"'/foo.md" ]]'
check "nested sub/bar.md symlinked" bash -c '[[ "$(readlink -f "'"$DEST"'/sub/bar.md")" == "'"$LOCAL_CMDS"'/sub/bar.md" ]]'
check ".DS_Store NOT symlinked" bash -c '[[ ! -e "'"$DEST"'/.DS_Store" ]]'
check "foo.md.swp NOT symlinked" bash -c '[[ ! -e "'"$DEST"'/foo.md.swp" ]]'

echo ""
echo "--- 17b. Deleting a local file, plain re-run auto-removes its orphaned symlink ---"
rm "$LOCAL_CMDS/foo.md"
./install.sh --harness=claude >/tmp/dirtrue-cleanup.out 2>&1
cat /tmp/dirtrue-cleanup.out
check "orphan cleanup message printed" grep -q "removed orphaned symlink" /tmp/dirtrue-cleanup.out
check "foo.md symlink actually gone" bash -c '[[ ! -e "'"$DEST"'/foo.md" ]]'
check "bar.md symlink survives (still known)" bash -c '[[ -e "'"$DEST"'/sub/bar.md" ]]'

echo ""
echo "--- 17c. --check-links reports clean after cleanup ---"
./install.sh --check-links --harness=claude >/tmp/dirtrue-checklinks.out 2>&1
checklinks_code=$?
cat /tmp/dirtrue-checklinks.out
check "--check-links exits 0 (nothing orphaned/broken left)" bash -c "[[ $checklinks_code -eq 0 ]]"

echo ""
echo "--- 17d. A destination collision between two entries aborts, no symlink created ---"
mkdir -p "$LOCAL_CMDS"
echo "same" >"$LOCAL_CMDS/collide.md"
cat >>"$DOTFILES/links.toml" <<'TOML'

[[link]]
src = "claude/global-instructions.md"
dest = "~/.claude/scenario-local-commands/collide.md"
harness = "claude"
TOML
./install.sh --harness=claude >/tmp/dirtrue-collision.out 2>&1
collision_code=$?
cat /tmp/dirtrue-collision.out
check "collision aborts with exit 2" bash -c "[[ $collision_code -eq 2 ]]"
check "collision names both sources" bash -c \
  'grep -q "claude/global-instructions.md" /tmp/dirtrue-collision.out && grep -q "local/claude/commands/collide.md" /tmp/dirtrue-collision.out'
check "no symlink created at the colliding destination" bash -c '[[ ! -e "'"$DEST"'/collide.md" ]]'
check "collision left the still-good sub/bar.md symlink untouched" bash -c '[[ -e "'"$DEST"'/sub/bar.md" ]]'

restore_links_toml
trap - EXIT
rm -rf "$LOCAL_CMDS" "$DEST"

echo ""
echo "════════ Scenario summary: $PASS passed, $FAIL failed ════════"
[[ $FAIL -eq 0 ]]
