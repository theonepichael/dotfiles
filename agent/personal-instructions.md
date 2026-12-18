## Personal Policy

<!-- This user's own configuration, layered on top of agent-toolkit's
     claude/CORE_INSTRUCTIONS.md. dotfiles links this file to
     ~/.agent-toolkit/personal-instructions.md; agent-toolkit's install.py
     composes it after the core into every harness's global instructions
     file. Never synced to agent-toolkit. -->

### MCP configuration note

Gmail/Calendar/Drive MCP servers are deliberately not configured under
Copilot CLI on this machine, per the `--work` profile's
no-personal-data-on-work-hardware rule — intentional, not a gap.

### Work machine: Copilot only

The work machine runs Copilot CLI as its only harness, for both sessions and
foreman workers. When advising for that machine, never propose another harness
(pi, opencode, agy, codex) or a non-Copilot model (DeepSeek, Hunyuan,
opencode-go models): plan within Copilot or say it can't be done there.

### Backlog: slug prefixes (naming habit only)

Slugs here start with a prefix naming the repo the work targets:

| prefix | repo |
|---|---|
| `iron-lb-` | iron-logbook |
| `ajhp-` | ai-job-hunter-pro |
| `atk-` | agent-toolkit |
| `mvc2-` | mvc2-cloud |
| `meta-` | dotfiles, and any item touching two repos at once |
| `work-` | day-job work |

The prefix decides nothing; the shared Backlog rules say what does. On this
setup dotfiles is listed in `worker_unsafe_repos`, so its items never reach a
worker. An item that must not go to one for another reason (a manual rollout
on another machine, say) needs `no_worker: true` with a reason.

`work-` is also what `/standup`'s `work_backlog_prefixes` config filters
on; keep the two in sync if that prefix ever changes.

### Installing agent-toolkit changes on this machine

Run agent-toolkit's own installer as its docs and skills say
(`python3 install.py --harness=all` from the agent-toolkit checkout). It
composes this overlay into every harness itself, so an edit to this file
also needs that install run to take effect. dotfiles' `./install.sh` touches
no harness file. On a new machine run it first, since agent-toolkit composes
the overlay only once dotfiles has linked it; after that, either order works.

### Handoffs for a fresh session

When I ask for a handoff so I can clear or resume in a new session, end it
with a **Resume prompt** I can paste directly into that session. In two to
four sentences, name the next action, the scope or constraint that makes it
difficult, the paths to the handoff and the current plan if one exists, and
where to stop. Make the next action clear before the agent opens either file.
Preserve the workflow's existing resume command when one is required.

### Git: personal-project bundling preference

For the user's own personal projects only (this dotfiles repo, personal
side projects under their own accounts — never a day-job/work repo, a
`work-`-prefixed backlog item, a work-profile machine, or anything
ambiguous): once a commit is in and the work is tested/verified, the
follow-on sequence — merge to main locally, push to the remote, clean up
(remove the worktree, delete the merged branch) — is what the user almost
always wants next, so offer it as one bundled question ("merge to main,
push, and clean up the worktree?") instead of asking separately at each
step. For anything work-related, or when it's unclear which category a
repo falls into, default to the safer path: keep merge and push as
separate, individually-confirmed asks — never bundle.

### Shell Command Safety: watchcommit auto-commit guard

On a machine running watchcommit (personal, non-work), wrap any command
you run yourself that deliberately leaves a watched repo (`~/dotfiles`)
in a broken or temporary state on purpose — a test/demo script proving a
staleness check works, a deliberate mid-refactor pause, anything the user
hasn't reviewed yet — in `wc-guard <command>` (`scripts/wc-guard`,
installed to `~/.local/bin/wc-guard`). Without it, watchcommit's 90s poll
can auto-commit and auto-push the broken state to `main` before anyone
reviews it, with an LLM-written commit message that makes the breakage
look intentional — this already happened once (commit `cd0bad8`, fixed
forward in `60401d2`). A plain edit you intend to keep doesn't need the
wrapper; this is specifically for state that is deliberately, temporarily
wrong.
