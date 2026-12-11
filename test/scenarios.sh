#!/usr/bin/env bash
# Scenario suite for install.sh, meant to run inside test/run.sh's container.
# Exercises the full lifecycle: fresh install, backup of a pre-existing
# dotfile, work profile + guard, --force override, the dotfiles/agent-toolkit
# ownership boundary (agent-toolkit provisions every agent harness; dotfiles
# links only the personal instructions overlay into agent-toolkit's home),
# and argument-parsing edge cases (including the old --work/--copilot/--harness
# flags being rejected outright).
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

echo "=== 1. Fresh personal install ==="
./install.sh >/tmp/install.out 2>&1
code=$?
cat /tmp/install.out
check "exit code 0 or 1 (0/1 = ok-with-skips, not a hard error)" \
  bash -c "[[ $code -eq 0 || $code -eq 1 ]]"
check "links record names ~/.vimrc" record_has "$HOME/.vimrc"
check "$HOME/.vimrc symlinks into repo" bash -c '[[ "$(readlink -f ~/.vimrc)" == "'"$DOTFILES"'/vim/.vimrc" ]]'
check "$HOME/.zshrc symlinks into repo" bash -c '[[ "$(readlink -f ~/.zshrc)" == "'"$DOTFILES"'/zsh/.zshrc" ]]'
check "personal instructions overlay symlinks into repo" bash -c '[[ "$(readlink -f ~/.agent-toolkit/personal-instructions.md)" == "'"$DOTFILES"'/agent/personal-instructions.md" ]]'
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
# agent-toolkit provisions every harness; dotfiles must link none of them.
for harness_file in \
  ~/.claude/CLAUDE.md ~/.claude/output-styles ~/.copilot ~/.copilot_aliases \
  ~/.gemini ~/.pi ~/.codex ~/.config/opencode; do
  check "$harness_file NOT created by dotfiles (agent-toolkit's domain)" \
    bash -c "[[ ! -e '$harness_file' ]]"
done

echo ""
echo "=== 1b. Re-run is idempotent — no re-download of the Nerd Font ==="
font_mtime_before="$(stat -c %Y ~/.local/share/fonts/JetBrainsMonoNerdFont/.nerd-fonts-version)"
./install.sh >/tmp/install-rerun.out 2>&1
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
./install.sh >/tmp/install2.out 2>&1
cat /tmp/install2.out
check "original content preserved in .bak" bash -c '[[ "$(cat ~/.vimrc.bak)" == "sentinel-content" ]]'
check "$HOME/.vimrc is now the symlink" bash -c '[[ -L ~/.vimrc ]]'
check "links record names ~/.vimrc" record_has "$HOME/.vimrc"

# A second real file with a .bak already there: skip, never clobber either.
rm -f ~/.vimrc
echo "second-content" >~/.vimrc
./install.sh >/tmp/install2b.out 2>&1
cat /tmp/install2b.out
check "existing .bak is not overwritten" bash -c '[[ "$(cat ~/.vimrc.bak)" == "sentinel-content" ]]'
check "the real file in the way is left as it was" bash -c '[[ "$(cat ~/.vimrc)" == "second-content" ]]'
check "the skip names the existing backup" grep -q "already exists" /tmp/install2b.out
rm -f ~/.vimrc ~/.vimrc.bak
reset_home

echo ""
echo "=== 4. Work profile: exclusions ==="
./install.sh --profile=work >/tmp/work.out 2>&1
cat /tmp/work.out
check "profile marker written as 'work'" bash -c '[[ "$(cat "'"$MARKER"'")" == "work" ]]'
check "watchcommit excluded on work profile" bash -c '[[ ! -e ~/.local/bin/watchcommit ]]'
check "watchcommit systemd unit excluded on work profile" bash -c '[[ ! -e ~/.config/systemd/user/watchcommit.service ]]'
check "$HOME/.claude/settings.json NOT seeded by dotfiles on work profile either (agent-toolkit's domain)" bash -c '[[ ! -e ~/.claude/settings.json ]]'
check "personal instructions overlay NOT linked on work profile" \
  bash -c '[[ ! -e ~/.agent-toolkit/personal-instructions.md ]]'

echo ""
echo "=== 5. Guard blocks a plain (no --profile) run on a work-marked machine ==="
./install.sh >/tmp/guard.out 2>&1
guard_code=$?
cat /tmp/guard.out
check "plain run exits 2 (blocked)" bash -c "[[ $guard_code -eq 2 ]]"
check "guard message mentions WORK" grep -q "provisioned as WORK" /tmp/guard.out
check "work marker untouched by the blocked run" bash -c '[[ "$(cat "'"$MARKER"'")" == "work" ]]'

echo ""
echo "=== 6. --force overrides the guard ==="
./install.sh --force >/tmp/force.out 2>&1
force_code=$?
cat /tmp/force.out
check "--force run does not get blocked" bash -c "[[ $force_code -eq 0 || $force_code -eq 1 ]]"
check "work marker is NOT reset by a forced personal run (next plain run is still blocked)" \
  bash -c '[[ "$(cat "'"$MARKER"'")" == "work" ]]'

# Clean slate for the scenarios below.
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

./install.sh --work >/tmp/oldwork.out 2>&1
oldwork_code=$?
check "old --work flag is rejected (hard cutover, no back-compat)" bash -c "[[ $oldwork_code -eq 2 ]]"
check "old --work message is the generic unknown-argument path" grep -q "unknown argument: --work" /tmp/oldwork.out

./install.sh --copilot >/tmp/oldcopilot.out 2>&1
oldcopilot_code=$?
check "old --copilot flag is rejected (hard cutover, no back-compat)" bash -c "[[ $oldcopilot_code -eq 2 ]]"
check "old --copilot message is the generic unknown-argument path" grep -q "unknown argument: --copilot" /tmp/oldcopilot.out

# --harness=claude: agent-toolkit provisions harnesses now.
for removed in --rollback --wipe --uninstall --yes --harness=claude; do
  ./install.sh "$removed" >/tmp/removed.out 2>&1
  removed_code=$?
  check "removed flag $removed exits 2" bash -c "[[ $removed_code -eq 2 ]]"
  check "removed flag $removed is an unknown argument" grep -q "unknown argument: $removed" /tmp/removed.out
done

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
TOML

./install.sh >/tmp/dirtrue-install.out 2>&1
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
./install.sh >/tmp/dirtrue-cleanup.out 2>&1
cat /tmp/dirtrue-cleanup.out
check "orphan cleanup message printed" grep -q "removed orphaned symlink" /tmp/dirtrue-cleanup.out
check "foo.md symlink actually gone" bash -c '[[ ! -e "'"$DEST"'/foo.md" ]]'
check "bar.md symlink survives (still known)" bash -c '[[ -e "'"$DEST"'/sub/bar.md" ]]'

echo ""
echo "--- 17c. --check-links reports clean after cleanup ---"
./install.sh --check-links >/tmp/dirtrue-checklinks.out 2>&1
checklinks_code=$?
cat /tmp/dirtrue-checklinks.out
check "--check-links exits 0 (nothing orphaned/broken left)" bash -c "[[ $checklinks_code -eq 0 ]]"

echo ""
echo "--- 17d. A destination collision between two entries aborts, no symlink created ---"
mkdir -p "$LOCAL_CMDS"
echo "same" >"$LOCAL_CMDS/collide.md"
cat >>"$DOTFILES/links.toml" <<'TOML'

[[link]]
src = "zsh/.zshrc"
dest = "~/.claude/scenario-local-commands/collide.md"
TOML
./install.sh >/tmp/dirtrue-collision.out 2>&1
collision_code=$?
cat /tmp/dirtrue-collision.out
check "collision aborts with exit 2" bash -c "[[ $collision_code -eq 2 ]]"
check "collision names both sources" bash -c \
  'grep -q "zsh/.zshrc" /tmp/dirtrue-collision.out && grep -q "local/claude/commands/collide.md" /tmp/dirtrue-collision.out'
check "no symlink created at the colliding destination" bash -c '[[ ! -e "'"$DEST"'/collide.md" ]]'
check "collision left the still-good sub/bar.md symlink untouched" bash -c '[[ -e "'"$DEST"'/sub/bar.md" ]]'

restore_links_toml
trap - EXIT
rm -rf "$LOCAL_CMDS" "$DEST"

echo ""
echo "════════ Scenario summary: $PASS passed, $FAIL failed ════════"
[[ $FAIL -eq 0 ]]
