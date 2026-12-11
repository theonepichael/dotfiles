# Work machine setup: zip-only, `--profile=work`

A runbook for provisioning a work machine where dotfiles and agent-toolkit
are both installed from downloaded ZIPs: no git checkout, no `git pull`, no
SSH key or PAT.

## The situation

agent-toolkit provisions every coding-agent harness, including each one's
global instructions file:

| Harness | Destination |
| --- | --- |
| Claude Code | `~/.claude/CLAUDE.md` |
| Copilot | `~/.copilot/copilot-instructions.md` |
| agy | `~/.gemini/GEMINI.md` |
| Pi | `~/.pi/agent/AGENTS.md` |
| Codex | `~/.codex/AGENTS.md` |

On a personal machine those carry agent-toolkit's core plus the personal
overlay that dotfiles links to `~/.agent-toolkit/personal-instructions.md`.
On a work machine they must carry the bare core: no repo-prefix table, no
cross-machine sync, no personal-account content on work hardware. dotfiles'
`--profile=work` never links the overlay, so with no overlay present,
agent-toolkit links its bare `CORE_INSTRUCTIONS.md`. The two installers
touch disjoint files, so their order does not matter.

## Before you start

- **Decide the harness list for this machine** (agent-toolkit's
  `--harness`). Any of `claude, copilot, agy, pi, codex`. `opencode` is
  refused outright under `--profile=work`.
- **Check `~/dotfiles` for anything that isn't part of the repo.** A fresh
  ZIP only adds or overwrites the files it contains; it won't touch anything
  dropped in there by hand. You're about to replace the directory wholesale
  (see step 1), so pull out anything local-only first.
- **Confirm browser access to both GitHub repos.** A ZIP download is
  authenticated by your logged-in browser session, not an SSH key or PAT.

## The procedure

### 1. Replace `~/dotfiles` wholesale

Download the current dotfiles ZIP, remove the old directory entirely, and
extract fresh under the same path. A ZIP overlay would not delete trees that
were dropped upstream (`claude/`, `codex/`, `githooks-global/`); a clean
re-extract does.

### 2. Download and extract agent-toolkit

From `github.com/theonepichael/agent-toolkit` → Code → Download ZIP.
Extract wherever you'd like it to live, e.g. `~/Workspace/agent-toolkit`.

### 3. Make sure no overlay file is present

```sh
ls -l ~/.agent-toolkit/personal-instructions.md   # should not exist
```

If it exists (left by an earlier personal-profile run), delete it. Its
presence is what makes agent-toolkit compose the personal overlay.

### 4. Run both installers, with `--profile=work`

```sh
cd ~/dotfiles && python3 install.py --profile=work
cd ~/Workspace/agent-toolkit && python3 install.py --profile=work --harness=claude,copilot,pi,codex
```

Swap in your actual harness list. `watchcommit` and the overlay are excluded
automatically under `--profile=work` (`profile_exclude = ["work"]` in
dotfiles' `links.toml`).

### 5. Wire the shell integration

Add to `~/.zshrc` (or `~/.bashrc`) if it isn't already there from a
previous provisioning pass:

```sh
[[ -f "$HOME/.agent-tools.zsh" ]] && source "$HOME/.agent-tools.zsh"
```

### 6. Audit both link tables

Read-only, mutates nothing:

```sh
python3 install.py --check-links --harness=claude,copilot,pi,codex --profile=work   # in agent-toolkit
python3 install.py --check-links --profile=work                                      # in ~/dotfiles
```

Both should report zero broken-source, wrong-target, or orphaned entries.

### 7. Spot-check the instruction destinations

```sh
readlink ~/.claude/CLAUDE.md   # should end in agent-toolkit/claude/CORE_INSTRUCTIONS.md
readlink ~/.codex/AGENTS.md
```

If either ends in `generated/CORE_INSTRUCTIONS.md`, an overlay file is still
present: repeat step 3, then re-run agent-toolkit's installer.

## Worth knowing going in

- Only Claude Code has an actual tightened `settings.work.json` today — the
  other harnesses just get their normal seed under `--profile=work`.
- `/adversarial-review`'s non-Claude model keys come from your own
  `~/.secrets` (`ADVERSARIAL_REVIEW_*`) — nothing here creates that file.
  Skip it, or supply work-appropriate keys, before relying on that skill.
- Neither checkout is a git repo on this machine, so there's no
  `/backlog-item` worktree workflow for contributing fixes back to either
  repo from here — fine if you're only using the tools, not developing
  them, on this machine.

## If something's wrong

agent-toolkit's installer supports `--rollback` and `--uninstall`; run them
directly in agent-toolkit. dotfiles' installer has no undo: delete a link by
hand, and restore any `<name>.bak` it moved aside.
