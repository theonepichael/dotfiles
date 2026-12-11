# dotfiles

Personal cross-platform system configuration for macOS and Linux/WSL. Manages shell environment (`zsh`), editor (`nvim`, `vim`), terminal (`alacritty`), window management (`tmux`, `karabiner`, `rectangle`, `vscode`), background daemon (`watchcommit`), and personal coding-agent instruction overlays.

## Shared coding-agent toolkit vs. personal dotfiles

- **Shared agent toolkit (`agent-toolkit`)**: The repository at `~/Workspace/agent-toolkit` (or your clone location) provisions every coding-agent harness: global instructions, slash commands, skills, hooks, settings seeds, output styles and MCP configurations for Claude Code, GitHub Copilot, opencode, Google Antigravity, Pi, and Codex CLI. It also owns the global git hooks path and its no-commit-on-main hook. See `agent-toolkit/README.md`.
- **Personal dotfiles (`dotfiles`)**: This repository owns your personal operating system configuration, plus one agent file:
  - `agent/personal-instructions.md`: Personal workflow rules, linked to `~/.agent-toolkit/personal-instructions.md`. agent-toolkit's installer composes it after its core instructions into every harness's global instructions file. It is never linked under `--profile=work`.
  - Personal daemon: `watchcommit` (automatic commit and push).

dotfiles links no file agent-toolkit manages (its one link under a harness directory, `~/.claude/scripts/watchcommit_activity.py`, is a watchcommit helper agent-toolkit leaves alone), so the two installers never touch the same file. On a new machine, run dotfiles' installer first, then agent-toolkit's (which takes `--harness`; see its README): agent-toolkit composes the overlay only if the link already exists. After that, either order works. For a zip-only work machine, see [`docs/work-machine-cutover.md`](docs/work-machine-cutover.md). An edit to `agent/personal-instructions.md` (or to agent-toolkit's core) reaches the harnesses at agent-toolkit's next install; its session-start link check says when the composed copy is out of date.

---

## Quick start

```sh
git clone <repo-url> ~/dotfiles
cd ~/dotfiles
chmod +x install.sh
./install.sh                     # personal machine
./install.sh --profile=work      # work machine
./install.sh --dry-run           # preview only, nothing written
```

`./install.sh` is a ~20-line POSIX bootstrap: it finds Python 3.12+ on PATH (preferring `python3.14`, then `python3`) and hands off to **`install.py`**, which is the actual installer. You can also run `python3 install.py` directly; flags and behavior are identical, except that `./install.sh` prefers `python3.14` when present while `python3 install.py` uses whatever `python3` resolves to. Python 3.14 is the default runtime; 3.12 stays a supported, CI-tested floor until the work machine's Python is confirmed.

The symlink table lives in **`links.toml`** at the repo root. Each entry can be gated on `platform`, `wsl`, and `profile_exclude`. Copy-once seed files (WSL VS Code settings) are handled directly by `install.py`.

`--profile` controls machine-level concerns (`personal` by default). `--profile=work` excludes `watchcommit` and the personal instructions overlay. See [Work profile](#work-profile) below.

Add `--dry-run` to preview any run without writing or removing anything.

## What's included

| Source | Destination | Notes |
|---|---|---|
| `vim/.vimrc` | `~/.vimrc` | All platforms |
| `nvim/` | `~/.config/nvim` | Neovim 0.11+ configuration |
| `zsh/.zshrc` | `~/.zshrc` | Core shell configuration |
| `zsh/.zprofile` | `~/.zprofile` | macOS only (Homebrew shellenv) |
| `zsh/.common_shell_aliases` | `~/.common_shell_aliases` | Cross-platform shell aliases |
| `shell/.poshtheme.omp.json` | `~/.poshtheme.omp.json` | oh-my-posh prompt theme |
| `tmux/.tmux.conf` | `~/.tmux.conf` | Terminal multiplexer config |
| `alacritty/alacritty.toml` | `~/.config/alacritty/alacritty.toml` | Terminal emulator config |
| `herdr/config.toml` | `~/.config/herdr/config.toml` | Herdr agent supervisor config |
| `karabiner/karabiner.json` | `~/.config/karabiner/karabiner.json` | macOS keyboard modifications |
| `vscode/settings.json` | VS Code user settings | Per-OS path (macOS, Linux, WSL) |
| `vscode/keybindings.json` | VS Code keybindings | Per-OS path (macOS, Linux, WSL) |
| `agent/personal-instructions.md` | `~/.agent-toolkit/personal-instructions.md` | Personal agent instructions overlay, composed in by agent-toolkit (`--profile=personal`) |
| `scripts/watchcommit.py` | `~/.local/bin/watchcommit` | Background auto-commit daemon (`--profile=personal`) |
| `scripts/wc-guard` | `~/.local/bin/wc-guard` | Watchcommit pause/resume wrapper |
| `systemd/watchcommit.service` | `~/.config/systemd/user/watchcommit.service` | Linux systemd user service |
| `launchd/com.user.watchcommit.plist` | `~/Library/LaunchAgents/com.user.watchcommit.plist` | macOS launchd agent |

### Copy-once seeds

- VS Code `settings.json` and `keybindings.json`: Under WSL, copied to the Windows-side AppData roaming directory via the `code` CLI on PATH.

Use `--adopt` to pull drifted copy-once settings back into the repository.

## The installer does

### Both platforms
1. Installs CLI packages: `tmux`, `zoxide`, `eza`, `bat`, `ripgrep`, `lsd`, `ncdu`, `tldr`, `oh-my-posh`, `neovim`, `fd`, `uv`, `ruff`.
2. Symlinks every applicable entry in `links.toml` (existing non-symlinks are backed up to `*.bak`).
3. Seeds copy-once configuration files (WSL VS Code).
4. Bootstraps Neovim plugins (`lazy.nvim` sync) if `nvim` is >=0.11.

### macOS only
- Installs Homebrew (Apple Silicon and Intel).
- Installs casks: Karabiner-Elements, Rectangle, Ghostty, VS Code, AltTab, JetBrainsMono Nerd Font.
- Symlinks macOS configs (`.zprofile`, Karabiner, launchd plist).
- Imports Rectangle window management shortcuts.
- Maps Caps Lock → Escape via macOS modifier keys.
- Loads the `watchcommit` launchd agent (personal profile).

### Linux/WSL only
- Installs distro packages via `apt` (Ubuntu/Debian) or `dnf` (Fedora).
- Creates `~/.local/bin/bat` shim where packaged as `batcat`.
- Installs JetBrainsMono Nerd Font (pinned version) to `~/.local/share/fonts/JetBrainsMonoNerdFont`.
- Enables and starts `watchcommit.service` under systemd `--user`, enabling user lingering via `loginctl`.

## Work profile

`--profile=work` controls machine-level concerns:

- **watchcommit is excluded entirely**: No binary, no service. Watchcommit auto-pushes to personal remotes and has no place on work hardware.
- **The personal instructions overlay is excluded**: agent-toolkit then links its bare core instructions, so no personal policy reaches work hardware. A machine switched from the personal profile keeps an existing `~/.agent-toolkit/personal-instructions.md` link: delete it by hand, then re-run agent-toolkit's installer.
- **Profile marker**: Written to `~/.local/state/dotfiles/profile`. Subsequent runs with `--profile=personal` will refuse unless `--force` is provided.

## Failures, skips, and undo

The installer never aborts on a recoverable failure. Unmet dependencies or skipped steps are highlighted in yellow in the summary; exit code is 1 if anything was skipped.

There is no undo command. The installer never deletes your files: a real file where a link belongs is moved aside to `<name>.bak`, and if that `.bak` already exists the step is skipped rather than overwriting either file. To undo a link, delete it (and restore the `.bak` by hand if there was one). `~/.local/state/dotfiles/links.json` records which links the installer made, so a later run removes a link whose `links.toml` row you deleted.

## Auditing the symlinks (`--check-links`)

`--check-links` compares live filesystem symlinks against `links.toml`. It is read-only and safe to run at any time:

```sh
./install.sh --check-links
./install.sh --check-links --profile=work
```

Reported categories:
- **broken-source**: Symlink exists but repo source was removed (dangling).
- **wrong-target**: Symlink points to something other than `links.toml` source.
- **not-a-symlink**: Real file or directory sits where a symlink belongs.
- **orphaned**: Live symlink recorded by a previous install that is no longer in `links.toml`. (Normal install runs remove orphans automatically; `--check-links` only reports them).
- **unmanaged**: Files in directories marked exclusive via `[[managed_dir]]` not produced by any link.

## Nuclear reset (WSL)

To completely and irreversibly wipe a WSL distribution and start from a stock image:

```powershell
# From Windows PowerShell:
wsl --list --verbose
wsl --unregister <DistroName>     # irreversibly deletes distro filesystem
wsl --install -d <DistroName>     # recreate from stock image
```

## Keyboard and window management

- **Karabiner-Elements (macOS)**: Configuration in `karabiner/karabiner.json`. Maps Caps Lock to Control when held, Escape when tapped.
- **AltTab (macOS)**: Windows-style Alt+Tab application switching.
- **Rectangle (macOS)**: Window snapping shortcuts:
  - `Ctrl+Option+Enter`: Maximize
  - `Ctrl+Option+Left/Right`: Left/Right half
  - `Ctrl+Option+C`: Center

## Personal daemons

### watchcommit

Background daemon that automatically commits and pushes dotfiles changes within ~90 seconds:
- Managed on Linux via `systemd --user` (`watchcommit.service`) and macOS via launchd (`com.user.watchcommit.plist`).
- Automatically detects active coding agents and pauses itself to avoid racing session edits.
- Use `wc-guard <command>` or `wc-pause` / `wc-resume` to manually pause synchronization during git history edits or testing.

## Notes & testing

- **intel Mac**: `install.py` and `.zprofile` detect `/usr/local/bin/brew` automatically.
- **Secrets**: `~/.secrets` is gitignored — created manually per machine for environment tokens.
- **Testing**:
  - Fast tests: `uv run pytest test/ scripts/` (includes `conftest.py` sandboxing to prevent real filesystem/subprocess mutations).
  - Linting: `uv run ruff check .` and `uv run ruff format --check .`.
  - Lifecycle tests: `test/run.sh` drives containerized install scenarios against Ubuntu and Fedora Docker images.
