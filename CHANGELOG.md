# Changelog

This repo's internal tooling changes are logged here. Breaking changes to
harness CLIs, flags, or behavior get an entry going forward.

## 2026-12-10

### Removed

- **Harness provisioning.** agent-toolkit's installer now provisions every
  coding-agent harness, including composing the personal instructions overlay
  into each global instructions file, so dotfiles links no file agent-toolkit
  manages. `--harness` is gone (it now exits 2 as an unknown argument; plain
  `./install.sh` is an install run), as is the `harness` field in
  `links.toml`. Removed with it: `claude/` (the composed
  `global-instructions.md`, `gen_core_instructions.py`, and the PlainEngineer
  output style, which moved to agent-toolkit), `codex/` (Codex's
  `config.toml` and `rules/default.rules`, which Codex writes itself),
  `scripts/install-with-agent-toolkit.sh`, `scripts/watchcommit-pre-tick`,
  and the global git hooks-path step with its `githooks-global/` copy, which
  agent-toolkit owns. dotfiles' own pre-commit hook now sources
  agent-toolkit's no-commit-on-main lib and refuses the commit if it is
  missing.

### Changed

- **The personal overlay** moved from `claude/personal-overlay.md` to
  `agent/personal-instructions.md`, linked to
  `~/.agent-toolkit/personal-instructions.md` for agent-toolkit to compose. It
  is never linked under `--profile=work`.
- **`claude/scripts/`'s remaining tools** (`dotfiles_cli_common.py`,
  `watchcommit_activity.py` and their tests) moved to `scripts/`.
- **Once per machine, before pulling:** turn the Codex links into local
  files while their targets still exist, so Codex keeps its settings. For
  each of `~/.codex/config.toml` and `~/.codex/rules/default.rules`:
  `cp -L F F.local && mv F.local F`. After pulling, run dotfiles'
  `./install.sh` first (its orphan cleanup removes the harness links it made
  and forgets, without deleting, the two now-local Codex files), then
  agent-toolkit's installer, which composes the overlay dotfiles just linked
  and links the PlainEngineer style.

## 2026-12-09

### Removed

- **The installer's undo machinery.** `--rollback`, `--wipe`, `--uninstall`
  and `--yes` are gone (each now exits 2 as an unknown argument), along with
  `uninstall_state.py`, the append-only `history.jsonl` log and the uninstall
  baseline. The installer keeps its never-delete rule: a real file where a link
  belongs moves to `<name>.bak`, and if that `.bak` already exists the step is
  skipped instead of overwriting either file (`--reseed` follows the same
  rule). `~/.local/state/dotfiles/links.json` replaces the history for one job
  only, orphan cleanup: it records which links this installer made, so a run
  removes a link whose `links.toml` row was deleted. An unreadable record is
  reported and removes nothing. After pulling, delete the old state by hand:
  `history.jsonl`, `baseline.json`, `baseline-snapshot-*.blob` and
  `last-run.tsv` under `~/.local/state/dotfiles/`.
- **`dev_status_sync.py`** (cross-machine backlog sync, unused since
  2026-09-24) and its `~/.claude/scripts/` link.
- **Copies of agent-toolkit tooling:** `claude/scripts/gen_interfaces.py`,
  `INTERFACES.md`, `contract_fingerprints.json` and
  `settings_seed_drift_check.py`.

## 2026-11-17

### Changed

- **`--depart` renamed to `--uninstall` (`depart.py` → `uninstall_state.py`):**
  clean-break rename matching `agent-toolkit` `release-4`. `install.py` now
  exposes `--uninstall` with confirmation token `UNINSTALL` (`--depart` exits 2
  with no CLI alias), `scripts/install-with-agent-toolkit.sh` refuses
  `--uninstall` in `REFUSED_FLAGS`, and transient per-run state paths moved from
  `departure.jsonl` / `departure.lock` to `uninstall.jsonl` / `uninstall.lock`
  with no behavior change. Before running `--uninstall`, check
  `~/.local/state/dotfiles/` for any leftover `departure.jsonl` /
  `departure.lock`, verify no live process holds `departure.lock` and that the
  ledger is stale residue (not an in-flight `--depart` run to finish first), and
  delete after confirming.

## 2026-10-13

### Changed

- **`install-with-agent-toolkit.sh`** gives each installer only the flags it
  accepts. `--force-harness` now reaches agent-toolkit only and `--no-nvim-pin`
  reaches dotfiles only. Before, either flag made the other installer exit 2,
  and a dotfiles failure also skipped the global-instructions compose. The
  wrapper now refuses agent-toolkit's toolkit-home migration actions and their
  modifiers (`--migrate-toolkit-home`, `--move-layout-pointer`, `--json`,
  `--migration-id`, ...) up front with exit 2, the same as `--rollback`. Run
  those with `install.py` directly in agent-toolkit.

## 2026-09-29

### Removed

- **`opencode-skills-sync`** — the daemon, its systemd unit, the
  `opencode_skills_sync_activity.py` session-start reporter, the
  `oc-pause`/`oc-resume`/`oc-status` aliases, and the pre-commit skip for
  the `opencode-skills-live` branch. Every live opencode skill is a curated
  symlink into this repo, which the daemon skips by design, so it was
  backing up nothing. `MANAGED_SERVICES` is back to `watchcommit` only, so
  `--depart`/`--rollback --wipe` no longer disable this unit — disable it
  by hand on any machine that still runs it
  (`systemctl --user disable --now opencode-skills-sync`).

## 2026-09-10

### Added

- **`sync_from_agent_toolkit.py`** — pulls `claude/CORE_INSTRUCTIONS.md` from
  agent-toolkit@HEAD (the direction flipped: agent-toolkit now authors it
  directly, with zero dependency on this repo; this repo pulls from there
  instead of the other way around). Mirrors agent-toolkit's deleted
  `sync_from_dotfiles.py` in reverse — same TRANSFORM/report/`--apply` shape,
  plus a new `--check` drift-guard mode (exit 1 if the working tree doesn't
  match a fresh pull). No generator sweep on this side —
  `gen_core_instructions.py` already runs separately and unconditionally.

### Removed

- **`seed_hook_subset_guard.py` removed** — the 2026-09-09 entry below kept
  it around because this repo's `core.hooksPath` pointed at an absolute path
  in the main checkout, so every worktree's commit ran main's stale copy of
  `githooks/pre-commit`, which still invoked the guard against the already-
  deleted `claude/settings.json`/`claude/settings.work.json`. `core.hooksPath`
  is now a relative path (`githooks`), resolved per-worktree, so this branch's
  own `githooks/pre-commit` — with the guard invocation already dropped — is
  what runs. Also removed: `test/test_seed_hook_subset_guard.py`, its
  `_REPO_LOCAL_ONLY_SCRIPTS` exemption in `test/test_install.py`, and its
  no-`[[link]]`-row comment in `links.toml`.

- **`settings_seed_drift_check.py` stripped to VS-Code-only.** Its
  Claude Code/opencode drift-check/fix/sync surface (`fix` subcommand,
  `settings_drift`/`opencode_drift`, `resolve_profile`,
  `settings_seed_path`/`opencode_seed_path`, the permission-merge helpers,
  the active-Claude-Code-session guard) was already unreachable in
  production (this script is shadowed by agent-toolkit's own live copy) and
  actively broken since the 2026-09-09 entry above deleted the seed files
  it compared against. VS Code drift check/sync-to-seed/push-vscode are
  unaffected — dotfiles is still the seed of truth for VS Code settings.
  `test_settings_seed_drift_check.py` dropped the corresponding ~68 tests.

## 2026-09-09

### Removed

- **dotfiles no longer seeds Claude Code or opencode config; agent-toolkit
  is the sole source of truth.** Deleted `claude/settings.json`,
  `claude/settings.work.json`, and `opencode/opencode.jsonc` (all three had
  drifted stale against agent-toolkit's own copies, which is what actually
  gets seeded on this machine — dotfiles' `install.py` running second in
  `install-with-agent-toolkit.sh` was re-clobbering the correct seed with
  its own stale one). `install.py`'s `seed_claude_settings`/
  `seed_opencode_config` and their opencode-specific drift/adopt helpers
  are gone; a standalone `dotfiles/install.py --harness=claude` (or
  `opencode`) run no longer produces a configured Claude Code/opencode —
  that requires `install-with-agent-toolkit.sh`. `claude/scripts/test_hooks_config.py`
  (a guard against a now-nonexistent settings.json/settings.work.json) is
  removed with it. Pi and VS Code seeding are unaffected.

  `seed_hook_subset_guard.py` (a pre-commit guard hardcoded to protect the
  two deleted Claude seed files) is **kept for now, not yet dead** — this
  repo's `core.hooksPath` points at an absolute path in the main checkout
  shared across every worktree, so every commit here (including this one)
  is enforced by main's copy of `githooks/pre-commit`, which still invokes
  it. Removing it here would fail every commit on this branch until this
  change merges and main's own hook is updated to match — tracked as a
  follow-up (`meta-dotfiles-seed-guard-removal-followup`) rather than
  fixed in this commit.

## 2026-09-04

### Changed

- **agent-toolkit is the source of truth for swarm/herdr tooling.**
  Deleted `claude/commands/swarm.md` (the hand-authored original — the
  toolkit's copy is generated from `templates/swarm.md.tmpl` via
  `gen_skills.py`, and this repo no longer ships that generator at all),
  `claude/scripts/herdr_delegate.py` (byte-identical toolkit copy), and
  this repo's `test/test_herdr_delegate.py`, along with their `links.toml`
  entries. The harness-tree prune of the same day left these two paths
  half-owned; any dotfiles-side edit would have silently won on the next
  toolkit sync (plain copy) or been skipped as a generated artifact
  (swarm.md), so edits now go to agent-toolkit only. The live
  `~/.claude/commands/swarm.md` and `~/.claude/scripts/herdr_delegate.py`
  destinations are unaffected — the toolkit links both.

## 2026-09-03

### Fixed

- **Legible entitlement failure for copilot `--model` rejections
  (`claude/scripts/llm_backends.py`).** GitHub Copilot's `--model` flag
  requires a Pro or Enterprise plan; on a free tier EVERY id is rejected
  with vendor wording ("Model X from --model flag is not available") that
  describes an entitlement problem in the language of a bad-model-id
  problem — which cost two misdiagnoses in one day, both chasing
  "wrong" pool ids when no id can work. `run_copilot` now re-raises such
  failures as `BackendModelPolicyError` (a strict `BackendError` subclass,
  so generic handlers are unaffected) whose message states the real cause,
  quotes the vendor wording, and names `SECOND_OPINION_COPILOT_MODEL_POOL`
  as the variable to unset on a free-tier machine. Detection matches only
  the stable vendor fragment, so a reworded message degrades to a plain
  `BackendError`; there is deliberately **no** retry-without-model
  fallback, because keying behavior on vendor error text they can reword
  would turn a working backend into a silent regression. Model-selection
  behavior is otherwise unchanged: the pool stays the per-machine switch
  (set on Enterprise machines via `~/.secrets`, unset on free tiers).

## 2026-09-01

### Added

- **Cross-harness pre-tool worktree guard (`claude/scripts/guard_rails.py`).**
  One stdlib-only script, called by all five harnesses, that refuses a write
  into a repository's main checkout while a backlog item for that repository
  is in progress, and warns when a worktree's base is behind `origin/main`.
  Repository identity is matched on canonicalized `git rev-parse
  --git-common-dir`, which is equal across a repo and its linked worktrees;
  `--show-toplevel` is not, and using it would have made the rule silently
  never fire. Wired as `PreToolUse` in `claude/settings.json` and
  `claude/settings.work.json`, a `worktree-guard` set in `agy/hooks.json`,
  `copilot/hooks/pre-tool-use.json`, a new `opencode/plugin/guard-rails.ts`,
  and a write/edit branch in `pi/extensions/guard-rails.ts` (whose existing
  `rm -rf`, `sudo`, protected-path and `git commit` guards are untouched).
  Blocking was verified live in all five harnesses, not only unit-tested.
  Fails open on any error, timeout, or unrecognized payload. Disabled with
  `GUARD_RAILS_OFF=1`, which is deliberately reachable only from the
  environment the harness was launched in — hooks are spawned by the host
  process, so an agent's own `export` never reaches them.

  Two harness limitations found by probing and recorded in the parity docs:
  **Copilot honours the hook's exit code only** (a JSON `deny` verdict on
  exit 0 was ignored, and the write proceeded) and surfaces no reason to the
  model beyond `hook exited with code 2`; **opencode has no warn channel** at
  all, so the stale-base warning is not surfaced there.

  Blocking `git commit` on `main`/`master` is deliberately **not** part of
  this. Parsing the shell string was shown bypassable by `bash -c`, by a
  quoted heredoc fed to `sh`, and by a mid-word backslash (`g\it commit`) —
  each reproduced by execution — and the command-position anchoring needed to
  avoid flagging `echo "git commit"` is itself what opens the indirect-
  invocation hole. That rule is tracked separately.

- **Cross-platform agent toast notifications (`claude/scripts/notify.py`).**
  Dispatches native desktop notifications across Windows/WSL, macOS, and Linux
  when agents settle or prompt for interactive input. On WSL, registers
  per-harness `AppUserModelId` identities (`Agent.Claude`, `Agent.AGY`,
  `Agent.Pi`, `Agent.Copilot`, `Agent.OpenCode`) in `HKCU` and triggers native
  WinRT toast notifications via `powershell.exe` with circular branding icons
  (`appLogoOverride`) and the agent's real name in the header. Emits OSC 777
  and OSC 9 terminal sequences to controlling TTYs (with tmux passthrough).
- **Official branding icons (`claude/icons/`).** Sourced official high-res PNG
  logos for Pi (from `pi.dev/press-kit`), Claude Code (Anthropic spark), GitHub
  Copilot (robot mark), OpenCode (terminal mark), and AGY (Gemini sparkle).
  Symlinked via `links.toml` to `~/.claude/icons/`.
- **Harness hook and extension wiring:**
  - Claude Code: `Notification` and `Stop` hooks in `claude/settings.json` & `claude/settings.work.json`.
  - Pi: `pi/extensions/notify.ts` listening to `agent_settled` and `ui_prompt_start`.
  - OpenCode: `opencode/plugin/notify.ts` listening to `session.idle`.
  - GitHub Copilot CLI: `copilot/hooks/agent-stop.json` on `agentStop`.
  - AGY: `Stop` hook (`notify-on-stop`) in `agy/hooks.json`.

## 2026-08-31

### Added

- **`dev_status.py start` gains claim markers and a worktree guard.** A
  `claimed_by` field (harness, machine id, PID, `claimed_at`/`last_active`
  timestamps) is stamped on an item when it goes `in-progress`, and cleared
  when it leaves that status. `start` now refuses to hand out an already-
  actively-claimed item to a second live session (exit 1, unless `--force`/
  `-f`); a dead PID or a claim idle past `DEVSTATUS_CLAIM_TTL_SECONDS`
  (default 2h) is taken over automatically. `start` also refuses to run from
  a main/master checkout of a git repository — the worktree-first policy in
  `claude/global-instructions.md` was previously convention-only — unless
  `--allow-main`/`--no-worktree-check` is passed. New `--claimed-by` flag
  overrides harness auto-detection (`DEVSTATUS_HARNESS` env var, or
  per-harness env var sniffing: `CLAUDE_CODE`/`ANTHROPIC_CLI`, `PI_SESSION`/
  `PI_CODING_AGENT`, `AGY_SESSION`/`ANTIGRAVITY`, `OPENCODE`/
  `OPENCODE_GATEWAY`, `COPILOT`/`GITHUB_COPILOT`). The dashboard's IN
  PROGRESS section now shows the claiming harness in brackets next to each
  item. `INTERFACES.md` and `claude/global-instructions.md` updated to
  match; see `claude/scripts/test_dev_status.py` for the new coverage.
- **`--check-links` gains an `unmanaged` bucket**, catching files that exist
  only on the installed side of a link. A new `[[managed_dir]]` row declares a
  directory `links.toml` owns exclusively, and the audit reports anything
  there that no `[[link]]` row produces. Nothing else caught this class:
  `--rollback` only inspects what the history recorded, `--depart` compares
  against an install-time baseline, and the repo-to-`links.toml` parity tests
  check both directions of the mapping yet cannot see a file present only on
  disk. Shipped with `~/.claude/scripts` and `~/.pi/agent/extensions`
  declared; every other directory stays undeclared on purpose, because
  inferring exclusivity from each link's `dest.parent` surfaces 230 unmanaged
  entries to find 2 real ones, 68 of them in `$HOME` alone.

  Three deliberate non-findings. A `.bak` recorded in the history whose
  destination is still present is live `--rollback` payload — the user's
  pre-dotfiles original — and is skipped; only an *unrecorded* `.bak` is a
  stray. Dotfiles, editor swap files, and subdirectories are skipped.
  A declared directory inherits the harness, platform, WSL, and profile
  scoping of the `[[link]]` rows inside it, so `--harness=claude` does not
  audit a pi-only directory. A declared directory that cannot be read is
  reported rather than passed over, since a clean exit code asserts it really
  was verified.

  This changes what a clean run means, and both places that described it are
  updated: `do_check_links`'s docstring and `README.md` had justified the
  "widening `--harness` cannot produce false positives" invariant by claiming
  every bucket requires a destination already on disk, which stopped being
  true once a bucket began reading directory contents.

### Fixed

- **Reverted yesterday's opencode "correction", which was itself wrong.**
  The 2026-08-30 entry below claims opencode dropped its
  `~/.claude/CLAUDE.md` global fallback and was loading no instructions at
  all. It has not. That conclusion came from a fixture repo holding both
  filenames at a project root and a subdirectory — a valid test of
  **project-level** discovery, which is indeed `AGENTS.md`-only, but one
  that never touched the home directory the global fallback reads from.
  Bisected properly on 2026-08-31 from a cwd with no `AGENTS.md` up the
  tree: a shadow `HOME` without `.claude` lost the instructions, and
  symlinking `.claude` back in restored them. The live `opencode.jsonc` has
  no `instructions` key and `opencode debug config` reports
  `instructions: null`, ruling out config-driven injection.
  Both statements are true and neither implies the other: **project-level
  discovery targets `AGENTS.md` only; global instructions still come from
  `~/.claude/CLAUDE.md`.** The `~/.config/opencode/AGENTS.md` link added
  yesterday was redundant and is removed — opencode already had that content
  and was loading a second copy of it. `links.toml`,
  `opencode/CLAUDE_CODE_PARITY.md` §1 and the `README.md` harness table are
  corrected to match. The dated 2026-08-30 entry below is left as written.

- **Renamed `claude/CLAUDE.md` to `claude/global-instructions.md`.** Sitting
  at `claude/CLAUDE.md` made Claude Code's nested-memory attachment treat it
  as `claude/`'s own directory instruction file, on top of it already being
  loaded as the user's global instructions — confirmed live: touching any
  file under `claude/` loaded the same 27KB file twice in one context. The
  file's role (global, cross-harness instructions symlinked out by
  `links.toml`) never changed; only its repo-relative source path did. No
  harness destination path changed. `links.toml`, `test/test_agents_md_links.py`
  (the `GLOBAL_INSTRUCTIONS_FILE` exemption is no longer needed and was
  removed), `test/scenarios.sh`, `README.md`, `AGENTS.md`,
  `claude/scripts/AGENTS.md` (dropped the section documenting this as a
  known quirk), `claude/scripts/gen_interfaces.py`, `install.py`, and the
  four `CLAUDE_CODE_PARITY.md` docs are updated to match.

## 2026-08-30

### Added

- Pi (`@earendil-works/pi-coding-agent`) added as a 5th harness alongside
  Claude Code, Copilot, opencode, and agy — purely additive, nothing removed
  or restructured for the existing four. `claude/CLAUDE.md` is symlinked to
  `~/.pi/agent/AGENTS.md` (Pi has no fallback to `~/.claude/CLAUDE.md` like
  opencode does, so it needs a real link of its own, same as agy's
  `GEMINI.md`). `pi/prompts/*.md` (8 files, Pi's
  command layer) symlink into `~/.pi/agent/prompts/`; `pi/extensions/
  permission-gate.ts`, `pi/extensions/ruff-format-on-edit.ts`, and
  `pi/extensions/guard-rails.ts` (rm -rf/sudo confirmation gates, blocks
  `git commit` on `main`/`master`, protects `.env`/`.git`/`node_modules`
  from writes — all three live-tested against a real Pi session) symlink
  into `~/.pi/agent/extensions/`; `pi/settings.json` points Pi's `skills`
  setting straight at
  `agy/skills/` instead of duplicating a skills tree, and is copy-once-
  seeded to `~/.pi/agent/settings.json` the same drift-reporting way as
  Claude Code's `settings.json`. `install.py` gains `"pi"` in
  `VALID_HARNESSES` and a `seed_pi_settings()` function; `--harness=pi` is
  fully available on both `--profile=personal` and `--profile=work` — no
  work-profile exclusion, unlike opencode's. `gen_shell_completion.py`
  gains a `pi` entry (reusing the `commander` adapter, since Pi has no
  native completion subcommand). `llm_backends.py`'s `BACKEND_PRIORITY`
  gains `"pi"`, placed right after `"agy"`. New env vars
  `SECOND_OPINION_PI_MODEL`, `SECOND_OPINION_PI_MODEL_POOL`, and
  `SECOND_OPINION_PI_TIMEOUT_SECONDS` follow the same per-backend contract
  as the other three backends. See `pi/CLAUDE_CODE_PARITY.md` for the full
  verification notes.

### Fixed

- **opencode was loading no instructions at all.** `links.toml` and
  `opencode/CLAUDE_CODE_PARITY.md` §1 both stated that opencode reads
  `~/.claude/CLAUDE.md` as a legacy fallback when no `AGENTS.md` exists, and
  used that as the reason no instruction-file link was managed for it. That
  was compiled from opencode's docs on 2026-07-24 and does not hold against
  opencode 1.18.25: probed live, it loads `AGENTS.md` only — from the
  current directory up to the project root, plus one in its own config
  directory — and never `CLAUDE.md`. The binary's instruction loader
  confirms it, targeting `AGENTS.md` alone. Since nothing existed at
  `~/.config/opencode/AGENTS.md` and this repo's root instructions were
  named `CLAUDE.md`, opencode had neither global nor per-repo context.
  `links.toml` now links `claude/CLAUDE.md` to
  `~/.config/opencode/AGENTS.md` (gated `harness = "opencode"`; a work
  profile rejects that harness at argument-parsing time, so no
  `profile_exclude` is needed), and both prose claims are corrected. Takes
  effect on the next `install.sh --harness=opencode` run.

### Changed

- **Agent instruction files are now `AGENTS.md` with a `CLAUDE.md` symlink
  beside them.** No single filename reaches all five harnesses — Claude Code
  2.1.251 reads `CLAUDE.md` and ignores `AGENTS.md`; opencode 1.18.25 reads
  `AGENTS.md` and never `CLAUDE.md`; Pi 0.84.4 prefers `AGENTS.md` with a
  `CLAUDE.md` fallback; Copilot 1.0.80 reads either; agy 1.1.22 reads no
  project-level file at all. All five were probed live on 2026-08-30 with a
  fixture repo; the full table is in `README.md`. The repo-root `CLAUDE.md`
  is now `AGENTS.md` with `CLAUDE.md` symlinked to it, and `pi/`, `test/`
  and `claude/scripts/` each gained the same pair, carrying the local
  conventions an agent would otherwise get wrong. Only Claude Code attaches
  a nested file automatically, so the root file also carries a one-line
  index of each directory's main hazard.
  `test/test_agents_md_links.py` enforces the pairing — it discovers
  directories rather than listing them, and asserts each `CLAUDE.md` is
  committed as a symlink (mode `120000`) pointing at its own sibling.

## 2026-08-29

### Fixed

- `agy/hooks/agy-elapsed.js` (agy status line): the elapsed-time timer never
  reset after the first turn, every tool call inside a turn was
  misclassified as idle (producing a premature "done" line mid-turn), and
  all concurrent agy processes on a machine shared one state file. Now uses
  a deny-list of idle `agent_state` values, resets the timer only when a new
  turn starts after a genuine idle transition, scopes the state file per
  `session_id`, writes state atomically (temp file + rename), and adds a 6h
  staleness heartbeat to recover from a crashed/killed turn. Also fixed the
  non-Gemini quota label to read "3rd-party" instead of the current model's
  name, since the `3p-*` quota buckets are shared across all non-Gemini
  models. Covered by a new `agy/hooks/agy-elapsed.test.js` (Node's built-in
  test runner), wired into `uv run pytest` via `test/test_agy_elapsed.py`.

## 2026-08-27

### Fixed

- `llm_backends.py`'s `_run_command` (shared subprocess plumbing for
  agy/opencode/copilot, used by `second_opinion.py` and `dev_status.py`'s
  recap generation) now spawns every backend with `stdin=subprocess.DEVNULL`
  instead of inheriting this process's stdin. Root-caused against a
  currently-open upstream bug, `anomalyco/opencode#38723`: `opencode run`
  unconditionally reads stdin at startup and blocks forever if that
  descriptor never reaches EOF (e.g. an open pipe with no writer) — exactly
  what a long-lived parent process (this one) hands its children by default.
  This reproduced live in this environment and is the dominant cause behind
  `second_opinion.py`'s opencode backend "intermittently hangs" reports,
  distinct from the already-mitigated event-stream-stall issue the existing
  single retry targets.

## 2026-08-26

### Added

- `links.toml` gains a `dir = true` row type: `src` is globbed recursively
  instead of linked as one file, giving each file under it (skipping
  dotfiles and editor swap/backup junk) its own symlink under `dest`. Built
  for the Fidelity local-skill-fork mechanism (permanent, one-way,
  never-git-tracked skill additions under a gitignored `local/` directory)
  but usable by any future row needing the same shape. A `dir=true` row and
  another entry that expand to the same destination abort the run with a
  collision error instead of one silently winning.

### Changed (breaking)

- A plain `install.py` run (not just `--check-links`) now automatically
  removes any manifest-recorded symlink that no current `links.toml` entry
  produces — its manifest entry and now-possibly-empty parent directory too
  — and prints each removal. Previously an orphaned symlink was only ever
  reported via `--check-links`, never removed automatically. Scoped
  strictly to that case: a broken-source, wrong-target, or not-a-symlink
  destination is unaffected and stays human-reviewed via `--check-links`.

## 2026-08-22

### Added

- `scripts/opencode_skills_sync.py` — a standalone, commit-only daemon that
  mirrors `~/.config/opencode/skills` (which is not itself a git repo) into
  a second dotfiles worktree on its own branch (`opencode-skills-live`), so
  a skill authored directly there is captured automatically instead of
  being lost if it's deleted before ever being promoted into
  `dotfiles/opencode/skills`. Skips skills already curated via the existing
  symlink pattern. Never calls `git push`/`fetch`/`pull` — no code path in
  the module reaches a remote. Ships with
  `systemd/opencode-skills-sync.service` and `links.toml` wiring
  (`~/.local/bin/opencode-skills-sync`), Linux personal machines only.

## 2026-08-19

### Added

- `second_opinion.py` now supports model-pool rotation for **agy** via the
  new `SECOND_OPINION_AGY_MODEL_POOL` env var, matching the existing
  opencode/copilot pools. All three backends share one indexed-pool contract.
- `claude/scripts/gen_second_opinion.py` — the five hand-maintained
  `second-opinion` skill/command copies are now generated from one canonical
  body template (`templates/second_opinion.md.tmpl`) plus a per-harness
  parameter table, mirroring `gen_interfaces.py`'s generator/`--check`/
  `--stdout` shape. `--check` also runs a contract-shape check (every
  `review`/`detect` flag `INTERFACES.md` lists for `second_opinion.py` is
  named in the template) and a guard-phrase check (a hand-maintained list of
  exact substrings that must agree between `INTERFACES.md`'s help text and
  the template, for flags the template makes a specific behavioral claim
  about). Do not hand-edit the five copies — edit the template or the
  parameter table and regenerate.

### Changed (breaking)

- `second_opinion.py review --model-index N` is now a **hard error** when the
  selected backend has no configured pool (`SECOND_OPINION_<BACKEND>_MODEL_POOL`
  unset/empty) — previously it silently proceeded with the default model (a
  no-op for agy, a fallback for opencode/copilot). The error names the exact
  pool variable and the `--backend` recovery path.
- `--model-index N` is now **rejected** when `N` is outside the pool's range
  (`0..len(pool)-1`) instead of wrapping modulo pool length. Previously an
  out-of-range index silently selected the wrong model.
- An explicit `--model-index` now selects the pool entry **even when a
  single-model override** (`SECOND_OPINION_<BACKEND>_MODEL`) is set; without
  `--model-index` the single override (or backend default) still wins.
- Automatic backend selection now **stops on the first priority candidate
  that fails pool validation** (`[agy, opencode, copilot]` order) rather than
  silently falling through to a later backend — a configuration error is not
  a fallback trigger. Use `--backend <configured-backend>` to target a
  working one. Execution failures (a backend runs but errors) still fall
  through as before.
- Updated all six `second-opinion` guidance copies, `README.md`,
  `INTERFACES.md`, and this changelog; `agy` is no longer documented as
  non-pool-capable.

## 2026-08-14

### Changed

- `dev_status.py recap --force` renamed to `--refresh`
  ([`d35d82a`](https://github.com/theonepichael/dotfiles/commit/d35d82a6624328b7e63f3c768dc915260e007129)).
  `--force` previously bypassed the recap freshness cache with no destructive
  semantics; the new flag name matches that intent. `prune --force` is
  unchanged.
- `second_opinion.py`'s opencode backend now fails hard if the adversary
  agent emits a `tool_use` event, instead of silently returning whatever text
  also appeared; the `adversary` agent is now text-only by construction
  (`"permission": "deny"`). Closes the gap where a swapped-in model could
  take real shell/file actions rather than returning a stateless critique.
- `second_opinion.py` now also rejects critiques that are a denied tool call
  leaked through as prose: a tool-starved model can emit its attempted call
  as text (XML like `<tool_calls>`/`<invoke>`, or a JSON `tool_calls`/
  `tool_use` block) in a text event instead of a real `tool_use` event, which
  was previously returned verbatim. Both opencode `run_opencode` paths now
  raise when the returned text is dominated by one of those shapes — bounded
  to a scan window so it can't block on a large repetitive response, and
  requiring the matched markup to dominate the response (not merely appear
  in it) so a critique that quotes an example of this failure mode isn't
  itself rejected. The `adversary` agent gained an explicit text-only
  `prompt`, and the critique prompt now forbids tool-call markup. Note:
  gpt-5.6-luna specifically fails outright (not a text leak) under this
  agent's restricted permission, reproduced regardless of permission shape —
  pin a different model via `SECOND_OPINION_OPENCODE_MODEL` if you hit it.

## 2026-08-15

### Added

- `second_opinion.py review` gained per-machine model-pool rotation for the
  opencode and copilot backends: `SECOND_OPINION_OPENCODE_MODEL_POOL` /
  `SECOND_OPINION_COPILOT_MODEL_POOL` (comma-separated model IDs) plus a new
  `--model-index N` flag (0-based, non-negative) pick
  `pool[N % len(pool)]` for that call. The existing
  `SECOND_OPINION_OPENCODE_MODEL`/`_COPILOT_MODEL` single-model overrides
  still work and win outright over a configured pool. Both env vars are
  unset by default, so behavior is unchanged unless you opt in. `agy` is
  unaffected — no pool/rotation for it. The `/second-opinion` skill's
  iteration loop now passes `--model-index` on every round. grill-me's
  `--auto` mode has no rotation available through either of its documented
  paths: its Primary path is a native opencode Task-tool spawn (no
  per-spawn model override exists in opencode's Task tool), and its
  Alternative path is `agy`-only (no pool support) by design — see
  `opencode/skills/grill-me/SKILL.md` for the corrected explanation.

### Changed

- `dev_status.py render` now shows at most the five most recently completed
  backlog items in `DONE`, replacing the previous 48-hour recency window.
  Recap generation uses the same selected completions while retaining the
  broader 48-hour journal activity window.
- `second_opinion.py`'s default per-backend subprocess timeout dropped from
  300s to 120s, so a hung backend blocks a single review attempt for at
  most ~2 minutes before `cmd_review`'s existing cross-backend fallback
  moves on, instead of a full 5 minutes. Each backend also gained an
  optional override — `SECOND_OPINION_AGY_TIMEOUT_SECONDS`,
  `SECOND_OPINION_OPENCODE_TIMEOUT_SECONDS`,
  `SECOND_OPINION_COPILOT_TIMEOUT_SECONDS` — for a backend known to run
  slower or faster than the default. `SECOND_OPINION_TIMEOUT_SECONDS`
  (unset, blank, non-integer, zero, or negative all fall back to 120) is
  now hardened the same way it always should have been: previously a
  non-integer value crashed the module at import, and zero/negative values
  silently parsed and propagated as an unusable timeout. A hard ceiling of
  300s — the previous global default — now applies to every timeout,
  default or overridden, so a large per-backend override can no longer
  recreate the old unbounded-per-backend wait.

## 2026-08-18

### Added

- `install.py`/`install.sh --adopt` copies intentional drift from selected
  live copy-once seeds back into the repository for Claude, WSL VS Code, and
  opencode. Adoption requires tracked, clean repo seeds, creates no backup or
  history entry, normalizes CRLF to LF, and refuses empty, unreadable, dirty,
  untracked, malformed opencode, or live allowlist-bypass inputs.
