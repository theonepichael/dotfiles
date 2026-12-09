#!/usr/bin/env python3
"""install.py — dotfiles + AI-harness provisioner for macOS and Linux/WSL.

Ported from the zsh ``install.sh`` this repo used through mid-2026; the
shell script is now a thin bootstrap that locates a Python 3.12+ and execs
this file.

Two properties from the shell version are load-bearing and preserved here:

* **Nothing aborts the run.** There is no ``set -e`` equivalent and no
  bare ``raise`` in the install path — a blocked installer or an offline
  package mirror must not stop the steps after it. Every failure is
  collected by :class:`Reporter` and printed loudly in the end-of-run
  summary; the exit code is 1 if anything was skipped, 0 otherwise.
* **It never deletes your files.** A real file where a link belongs is
  moved aside to ``<name>.bak`` (and the run skips, rather than overwrite,
  if that ``.bak`` already exists). There is no undo: a link is undone by
  deleting it, and ``links.json`` in the state directory only remembers
  which links this installer made, so orphan cleanup can find them.

The dotfile symlink table itself lives in ``links.toml`` next to this file,
not in code — see that file's header for the per-entry schema.

Flags
  --quiet, -q    suppress non-essential output
  --verbose, -v  emit extra diagnostic messages to stderr

Requires Python 3.12+.
"""

import argparse
import contextlib
import fnmatch
import json
import os
import platform
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NoReturn

sys.path.insert(0, str(Path(__file__).resolve().parent / "claude" / "scripts"))

import dotfiles_cli_common as cli_common  # noqa: E402 — sibling dir inserted above

VALID_HARNESSES = ("claude", "copilot", "opencode", "agy", "pi", "codex")
VALID_PROFILES = ("personal", "work")

# Pinned rather than "latest" so every machine ends up with byte-identical
# fonts; bump manually to upgrade. A version-marker file next to the fonts
# keeps re-runs from re-downloading and re-extracting 90+ files every time.
NERD_FONT_VERSION = "3.4.0"
NERD_FONT_URL = (
    "https://github.com/ryanoasis/nerd-fonts/releases/download/"
    f"v{NERD_FONT_VERSION}/JetBrainsMono.zip"
)

# Pinned for the same reason as NERD_FONT_VERSION above, and matched to the
# release already verified working (hash-identical) on the machine this
# fallback path was first built for. Bump manually to upgrade. Only used on
# Linux — apt/dnf's neovim is frequently years behind upstream, with no
# in-repo mechanism to track a moving "latest".
NEOVIM_FALLBACK_VERSION = "0.12.5"
NEOVIM_FALLBACK_ASSETS = {
    "x86_64": "nvim-linux-x86_64.tar.gz",
    "aarch64": "nvim-linux-arm64.tar.gz",
}
INSTALLER_MANAGED_SHIMS: tuple[str, ...] = ("nvim", "bat", "fd")

BREW_FORMULAE = (
    "python@3.14",
    "uv",
    "ruff",
    "tmux",
    "zoxide",
    "eza",
    "bat",
    "ripgrep",
    "lsd",
    "ncdu",
    "tldr",
    "oh-my-posh",
    "neovim",
    "fd",
)
BREW_CASKS = (
    "karabiner-elements",
    "rectangle",
    "ghostty",
    "visual-studio-code",
    "alt-tab",
    "font-jetbrains-mono-nerd-font",
)
LINUX_PACKAGES = (
    "tmux",
    "zoxide",
    "eza",
    "bat",
    "lsd",
    "ncdu",
    "tldr",
    "ripgrep",
    "unzip",
    "lsof",
    "xclip",
    "fontconfig",
    "neovim",
    "fd-find",
)

# Caps Lock → Escape, in the numeric form macOS stores keyboard modifier
# remaps in (HID usage page << 32 | usage).
CAPS_LOCK_TO_ESCAPE = [
    {
        "HIDKeyboardModifierMappingSrc": 30064771129,  # Caps Lock
        "HIDKeyboardModifierMappingDst": 30064771113,  # Escape
    }
]

USAGE = """\
usage: ./install.sh --harness=<claude,copilot,opencode,agy,pi,codex>[,...]|all [--profile=personal|work] [--force] [--dry-run] [--no-nvim-pin] [--reseed | --adopt] [--quiet | --verbose]
       ./install.sh --check-links [--harness=...] [--profile=personal|work] [--quiet | --verbose]

  --quiet, -q   suppress non-essential output
  --verbose, -v emit extra diagnostic messages to stderr
  --harness   required for an install run; --check-links accepts it to
              scope which entries apply.
              Comma-separated, at least one of:
              claude, copilot, opencode, agy, pi, codex. Or all, alone: every
              harness (--profile=work leaves out opencode). No default — every
              run must state its intent explicitly. Purely additive: omitting a harness
              you previously selected does NOT uninstall or clean it up,
              it just skips re-provisioning it this run. Removal is manual
              cleanup.
  --profile   personal (default) or work. Controls machine-level concerns:
              excludes every personal-only managed service (watchcommit),
              excludes personal API-key setup, seeds
              tightened settings where a profile-specific variant exists
              (settings.work.json), and excludes opencode entirely — it is
              never installed on a work machine, regardless of --harness.
              Otherwise never restricts which harness(es) you can choose —
              --profile=work --harness=claude is honored as stated.
  --force     override the work-profile guard on a machine previously
              provisioned with --profile=work
  --dry-run   print what every step would do without doing it: no packages
              installed, no files written/symlinked/removed. Detection (what's already installed, which
              profile/harness branches apply) still runs for real, so the
              preview reflects actual machine state.
  --no-nvim-pin  Linux only. By default, _install_neovim_fallback always
              ends up with ~/.local/bin/nvim pinned to
              NEOVIM_FALLBACK_VERSION, even when the distro's own neovim
              package already clears the 0.11 floor — reproducible across
              machines regardless of what apt/dnf happens to ship. This
              flag restores the old rescue-only behavior: the fallback is
              only installed when the neovim on PATH is missing, too old,
              or has a broken runtime; a distro package that's merely
              "good enough" is left alone rather than overridden.
  --reseed    force an overwrite of drifted copy-once seeds (VS Code
              settings.json/keybindings.json, Claude Code settings.json,
              opencode.jsonc, Pi settings.json) with the repo's current
              version, instead of only reporting drift. The pre-existing
              file is moved to <name>.bak first; if a <name>.bak already
              exists the reseed is skipped until you remove or rename it.
  --adopt     copy every drifted live copy-once seed back into the repository
              (the reverse of --reseed), scoped to the selected harnesses and
              WSL VS Code files. The repo seed must be tracked and clean;
              adoption creates no backup and leaves the seed
              dirty by design, so commit it before adopting another edit.
              Missing live files are left missing. Empty, unreadable, dirty,
              untracked, or unparseable opencode.jsonc files are skipped;
              live opencode allowlist bypasses are refused. Cannot be combined
              with --reseed or --check-links.
  --check-links
              audit the live symlinks against links.toml and exit. Strictly
              read-only: nothing is created, removed, or repointed, so this
              is safe to run at any time. Reports several buckets —
              broken-source (the link is correct but its repo file is
              gone), wrong-target (the link points somewhere other than
              links.toml says), not-a-symlink (a real file sits where a
              link belongs), orphaned (a symlink an earlier run recorded
              in links.json that no links.toml entry produces anymore,
              e.g. the entry was deleted or its dest renamed), and
              unmanaged (a file sitting in a directory links.toml declares
              exclusive via a [[managed_dir]] row, that no [[link]] row
              produces) — none of which a plain re-run surfaces, since
              symlink() happily creates a dangling link and never revisits
              a dest that links.toml stopped mentioning. --harness and
              --profile scope which entries are considered; with no
              --harness, every harness's entries are checked, which cannot
              produce false positives because every bucket requires the
              destination to already exist on disk. Links pointing at the
              same file in a different checkout of this repo — the normal
              state of affairs when auditing from a worktree — are
              collapsed into a single informational note instead of one
              finding each, and do not affect the exit code. --report-
              uninstalled additionally reports never-installed: an
              applicable row whose repo source exists but whose
              destination was never linked here at all, as opposed to one
              that was linked once and later removed, which stays silent
              either way; off by default, since a machine that simply
              hasn't run install.sh yet for some entries is not a defect.
              No other flag may be combined with --check-links.
              Exits 0 when nothing is wrong, 1 when any bucket is
              non-empty, 2 if links.toml itself cannot be read.

Examples:
  ./install.sh --harness=claude
  ./install.sh --profile=work --harness=copilot
  ./install.sh --harness=claude,opencode
  ./install.sh --harness=claude,agy
  ./install.sh --harness=all            # every harness
  ./install.sh --dry-run --harness=claude
  ./install.sh --check-links            # read-only symlink audit
  ./install.sh --check-links --report-uninstalled  # also flag never-installed links

Exits 0 if every step ran, 1 if any step was skipped (see summary)."""


# ── terminal colors ───────────────────────────────────────────────────────────


class Palette:
    """ANSI colorizer that no-ops when color isn't appropriate.

    Raw escape codes rather than a third-party library: this script runs on
    a machine that by definition hasn't been provisioned yet, so it can only
    depend on the standard library.
    """

    RESET = "\x1b[0m"

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, text: str, code: str) -> str:
        return f"{code}{text}{self.RESET}" if self.enabled else text

    def header(self, text: str) -> str:
        """Section header (``==>`` lines) and the summary banner."""
        return self._wrap(text, "\x1b[1;36m")

    def ok(self, text: str) -> str:
        """A mutation that succeeded."""
        return self._wrap(text, "\x1b[32m")

    def warn(self, text: str) -> str:
        """A skipped step or a drift report — not fatal, but read it."""
        return self._wrap(text, "\x1b[33m")

    def error(self, text: str) -> str:
        """A hard error (argument errors, blocked run)."""
        return self._wrap(text, "\x1b[31m")

    def dim(self, text: str) -> str:
        """Dry-run previews and other informational asides."""
        return self._wrap(text, "\x1b[2m")


def color_enabled(stream: object) -> bool:
    """Return whether ANSI codes should be emitted to ``stream``.

    Honors the ``NO_COLOR`` convention (any non-empty value disables color)
    and ``TERM=dumb``, and otherwise only colorizes an interactive terminal
    so piped/redirected output stays clean for grep.
    """
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())


# Rebound in main() once the output stream is known. Default-off so any
# import-time or test-time use is plain text.
PALETTE = Palette(False)


# ── skip-and-report plumbing ──────────────────────────────────────────────────


@dataclass
class Reporter:
    """Collects every step that didn't run, for the end-of-run summary.

    Every skipped step is listed in the end-of-run summary and makes the
    exit code 1.
    """

    skipped: list[str] = field(default_factory=list)

    def skip(self, step: str, reason: str) -> None:
        """Record and print a skipped install step.

        Args:
            step: What was being attempted, e.g. ``"apt package: eza"``.
            reason: Why it didn't happen, in user-facing prose.
        """
        self.note(f"{step} — {reason}")

    def note(self, message: str) -> None:
        """Record and print an already-formatted skip message."""
        self.skipped.append(message)
        print(PALETTE.warn(f"  !! SKIPPED: {message}"))

    def __len__(self) -> int:
        return len(self.skipped)


# ── links record ──────────────────────────────────────────────────────────────


@dataclass
class LinksRecord:
    """The symlink destinations this installer manages, for orphan cleanup.

    A small JSON object (``{dest: src}``) rewritten at the end of every real
    run. It holds no history and supports no undo: its only job is to let the
    next run recognise a link it created whose ``links.toml`` row has since
    been deleted. An unreadable record is reported and treated as empty, so
    orphan cleanup then removes nothing rather than guessing.
    """

    def __init__(self, path: Path, *, dry_run: bool = False) -> None:
        self.path = path
        self.dry_run = dry_run
        self.error: str | None = None
        self.links: dict[str, str] = {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            self.error = f"could not read {path}: {exc}"
            return
        if not isinstance(raw, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in raw.items()
        ):
            self.error = f"{path} is not a {{dest: src}} object"
            return
        self.links = raw

    def record_symlink(self, dest: Path, src: Path) -> None:
        """Note that this run manages ``dest`` as a link to ``src``."""
        self.links[str(dest)] = str(src)

    def forget(self, dests: set[Path]) -> None:
        """Drop destinations that were removed as orphans."""
        for dest in dests:
            self.links.pop(str(dest), None)

    def save(self) -> None:
        """Atomically rewrite the record (no-op under ``--dry-run``)."""
        if self.dry_run:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.links, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, self.path)


# ── options and run context ───────────────────────────────────────────────────


@dataclass(frozen=True)
class Options:
    """Validated command-line options for one invocation."""

    harnesses: tuple[str, ...] = ()
    profile: str = "personal"
    force: bool = False
    dry_run: bool = False
    no_nvim_pin: bool = False
    reseed: bool = False
    adopt: bool = False
    check_links: bool = False
    report_uninstalled: bool = False
    quiet: bool = False
    verbose: bool = False


@dataclass
class Context:
    """Everything a step needs: paths, options, the links record, and the skip tally."""

    dotfiles: Path
    home: Path
    opts: Options
    links_record: LinksRecord
    reporter: Reporter
    system: str
    is_wsl: bool
    neovim_fallback_failure: str | None = None

    @property
    def state_dir(self) -> Path:
        """Where the links record and profile marker live."""
        return self.home / ".local" / "state" / "dotfiles"

    @property
    def profile_marker(self) -> Path:
        """Marker file recording that this machine was provisioned as work."""
        return self.state_dir / "profile"

    @property
    def is_mac(self) -> bool:
        return self.system == "Darwin"

    @property
    def is_linux(self) -> bool:
        return self.system == "Linux"

    def has_harness(self, name: str) -> bool:
        """Return whether ``name`` was named in ``--harness`` this run."""
        return name in self.opts.harnesses

    def display(self, path: Path) -> str:
        """Render ``path`` with the home directory shortened back to ``~``."""
        try:
            return f"~/{path.relative_to(self.home)}"
        except ValueError:
            return str(path)


def detect_wsl(system: str) -> bool:
    """Return whether this is a WSL kernel (as opposed to native Linux)."""
    if system != "Linux":
        return False
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def build_context(opts: Options, dotfiles: Path | None = None) -> Context:
    """Assemble a :class:`Context` for a real run on this machine."""
    root = dotfiles or Path(__file__).resolve().parent
    home = Path.home()
    system = platform.system()
    state_dir = home / ".local" / "state" / "dotfiles"
    return Context(
        dotfiles=root,
        home=home,
        opts=opts,
        links_record=LinksRecord(state_dir / "links.json", dry_run=opts.dry_run),
        reporter=Reporter(),
        system=system,
        is_wsl=detect_wsl(system),
    )


# ── argument parsing ──────────────────────────────────────────────────────────


class _Parser(argparse.ArgumentParser):
    """ArgumentParser whose own errors exit 2 with the usage text, like the
    hand-rolled shell parser this replaces."""

    def error(self, message: str) -> NoReturn:
        """Route argparse's own parse failures through the shared exit path."""
        _fail(message, show_usage=True)


def _fail(message: str, *, show_usage: bool = False) -> NoReturn:
    """Print an argument error and exit 2, matching the shell version."""
    print(PALETTE.error(message), file=sys.stderr)
    if show_usage:
        print(USAGE, file=sys.stderr)
    raise SystemExit(2)


def parse_args(argv: Sequence[str]) -> Options:
    """Parse and validate the command line.

    argparse handles the raw flag shapes; every semantic rule below is
    checked explicitly, in the same order and with the same messages the
    shell version used, because those messages are the documented contract
    (``test/scenarios.sh`` greps for them).

    Args:
        argv: Arguments without the program name.

    Returns:
        The validated options.

    Raises:
        SystemExit: 0 for ``--help``, 2 for any argument error.
    """
    parser = _Parser(add_help=False, allow_abbrev=False)
    cli_common.add_verbosity_args(parser)
    parser.add_argument("--profile", default="personal")
    # append, not store: --harness=claude --harness=copilot must accumulate
    # both, not silently drop the first on the second flag.
    parser.add_argument(
        "--harness",
        action="append",
        default=[],
        help=(
            "comma-separated harnesses to provision (claude, copilot, opencode, "
            "agy, pi, codex), or all: every harness, minus opencode under "
            "--profile=work"
        ),
    )
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", dest="dry_run", action="store_true")
    parser.add_argument("--no-nvim-pin", dest="no_nvim_pin", action="store_true")
    parser.add_argument("--reseed", action="store_true")
    parser.add_argument("--adopt", action="store_true")
    parser.add_argument("--check-links", dest="check_links", action="store_true")
    parser.add_argument(
        "--report-uninstalled", dest="report_uninstalled", action="store_true"
    )
    parser.add_argument("-h", "--help", dest="help", action="store_true")

    args, extras = parser.parse_known_args(list(argv))

    if args.help:
        print(USAGE)
        raise SystemExit(0)

    # Unknown flags are reported before anything else, so an invocation with
    # both a typo'd flag and a bad value names the typo first — the same
    # order the shell version's parse loop produced.
    if extras:
        _fail(f"unknown argument: {extras[0]}", show_usage=True)

    if args.profile not in VALID_PROFILES:
        _fail(f"invalid --profile: {args.profile} (must be personal or work)")

    harness_set = bool(args.harness)
    harnesses: list[str] = []
    for flag_value in args.harness:
        harnesses.extend(flag_value.split(","))

    # An empty --harness= (stray trailing comma, or a copy-paste mistake)
    # gets its own message, checked ahead of the unknown-harness loop below —
    # otherwise it would be reported as an "unknown harness" with a blank name.
    for harness in harnesses:
        if not harness:
            _fail("--harness has an empty value — check for a stray comma")

    # `all` stands alone: checked before the unknown-name loop so all,bogus
    # names the mix, while all,all is still just all. Unlike agent-toolkit's
    # installer, this one has no CLI check, so `all` is every harness.
    harness_all = "all" in harnesses
    if harness_all and any(harness != "all" for harness in harnesses):
        _fail("--harness=all cannot be combined with other harness names")

    for harness in harnesses:
        if harness != "all" and harness not in VALID_HARNESSES:
            _fail(
                f"unknown harness: {harness} "
                "(must be claude, copilot, opencode, agy, pi, and/or codex, or all)"
            )

    # opencode never belongs on a work machine, full stop — not "tightened
    # settings," excluded entirely, the same way watchcommit is. Naming it is
    # refused; `all` just leaves it out.
    if args.profile == "work" and "opencode" in harnesses:
        _fail("--harness=opencode is not allowed with --profile=work")
    if harness_all:
        harnesses = [
            harness
            for harness in VALID_HARNESSES
            if not (args.profile == "work" and harness == "opencode")
        ]

    if args.adopt and args.reseed:
        _fail("--adopt and --reseed cannot be used together")

    # --check-links is a read-only audit, so it tolerates the two flags that
    # scope *which* links.toml entries it considers (--harness, --profile).
    # Everything else either mutates the machine or previews a mutation, and
    # would be silently ignored here.
    if args.check_links and (
        args.force or args.reseed or args.adopt or args.no_nvim_pin or args.dry_run
    ):
        _fail("--check-links must be used alone, apart from --harness and --profile")

    if args.report_uninstalled and not args.check_links:
        _fail("--report-uninstalled can only be used with --check-links")

    if not args.check_links and not harness_set:
        _fail(
            "no --harness specified — pass at least one of: "
            "claude, copilot, opencode, agy, pi, codex, or all",
            show_usage=True,
        )

    # Deduplicate while preserving first-seen order: --harness=claude,claude
    # is a typo, not a request to wire claude twice.
    seen: list[str] = []
    for harness in harnesses:
        if harness not in seen:
            seen.append(harness)

    return Options(
        harnesses=tuple(seen),
        profile=args.profile,
        force=args.force,
        dry_run=args.dry_run,
        no_nvim_pin=args.no_nvim_pin,
        reseed=args.reseed,
        adopt=args.adopt,
        check_links=args.check_links,
        report_uninstalled=args.report_uninstalled,
        quiet=args.quiet,
        verbose=args.verbose,
    )


# ── subprocess plumbing ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class CommandResult:
    """Outcome of one external command: whether it succeeded, and its stdout."""

    ok: bool
    stdout: str = ""


def run_command(
    cmd: Sequence[str] | str, *, shell: bool = False, capture: bool = False
) -> CommandResult:
    """Run an external command, returning success rather than raising.

    Every package manager, installer, and service call in this file goes
    through this one wrapper — both so a missing binary degrades to a skip
    instead of a traceback, and so tests can stub the whole external world
    with a single monkeypatch.

    Args:
        cmd: Argument list, or a shell command string when ``shell`` is set.
        shell: Run through ``/bin/sh`` (needed for the ``curl … | sh``
            installers upstream projects publish).
        capture: Capture stdout instead of letting it stream to the terminal,
            and discard stderr. Every capture=True call site here is a
            detection probe (``brew shellenv``, ``systemctl --user
            show-environment``, ``nvim --version``), where a diagnostic on
            stderr is noise the caller already turns into a clean skip
            message — the same reason the shell version redirected these
            with ``&>/dev/null``.

    Returns:
        A :class:`CommandResult`; ``ok`` is False for a non-zero exit, a
        missing executable, or a permission error.
    """
    try:
        proc = subprocess.run(
            cmd,
            shell=shell,
            check=False,
            text=True,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.DEVNULL if capture else None,
        )
    except OSError:
        return CommandResult(False)
    return CommandResult(proc.returncode == 0, proc.stdout or "")


def have(executable: str) -> bool:
    """Return whether ``executable`` is on PATH."""
    return shutil.which(executable) is not None


def _preview(message: str, *, quiet: bool = False) -> None:
    """Print a dry-run preview line."""
    cli_common.qprint(PALETTE.dim(f"  [dry-run] {message}"), quiet=quiet)


def _header(message: str, *, quiet: bool = False) -> None:
    """Print a section header line."""
    cli_common.qprint(PALETTE.header(message), quiet=quiet)


# ── packages: macOS ───────────────────────────────────────────────────────────


def _apply_brew_shellenv(brew: Path) -> None:
    """Put Homebrew on PATH for the rest of this process.

    The shell version could ``eval "$(brew shellenv)"``; a Python process
    can't source shell output, so the ``export KEY="value"`` lines are
    parsed back into ``os.environ`` instead.
    """
    result = run_command([str(brew), "shellenv"], capture=True)
    if not result.ok:
        return
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line.startswith("export "):
            continue
        assignment = line[len("export ") :].rstrip(";")
        key, _, value = assignment.partition("=")
        if key:
            os.environ[key] = value.strip().strip('"')


def install_mac_packages(ctx: Context) -> None:
    """Bootstrap Homebrew if needed, then install the formulae and casks."""
    if not have("brew"):
        if ctx.opts.dry_run:
            # Homebrew itself is a real mutation, so it's previewed rather
            # than installed — which means the "brew unavailable" branch
            # below fires in dry-run on a brew-less machine just like it
            # would for real. A preview can only see one install-time
            # dependency deep.
            _preview(
                "would install Homebrew "
                "(curl raw.githubusercontent.com/Homebrew/install | bash)",
                quiet=ctx.opts.quiet,
            )
        else:
            _header("==> Installing Homebrew...", quiet=ctx.opts.quiet)
            installed = run_command(
                '/bin/bash -c "$(curl -fsSL '
                'https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"',
                shell=True,
            )
            if not installed.ok:
                ctx.reporter.skip("Homebrew", "installer failed (network blocked?)")

    for candidate in (Path("/opt/homebrew/bin/brew"), Path("/usr/local/bin/brew")):
        if os.access(candidate, os.X_OK):
            _apply_brew_shellenv(candidate)
            break

    if not have("brew"):
        ctx.reporter.skip("brew formulae + casks", "brew unavailable")
        return

    if ctx.opts.dry_run:
        _preview(
            f"would install formulae: {' '.join(BREW_FORMULAE)}", quiet=ctx.opts.quiet
        )
        _preview(f"would install casks: {' '.join(BREW_CASKS)}", quiet=ctx.opts.quiet)
        return

    formula_probe = run_command(["brew", "list", "--formula"], capture=True)
    installed_formulae = set(formula_probe.stdout.split()) if formula_probe.ok else None
    needed_formulae = (
        [f for f in BREW_FORMULAE if f not in installed_formulae]
        if installed_formulae is not None
        else list(BREW_FORMULAE)
    )

    if not needed_formulae:
        cli_common.qprint(
            PALETTE.dim("  brew formulae: all already installed"),
            quiet=ctx.opts.quiet,
        )
    else:
        _header("==> Installing formulae...", quiet=ctx.opts.quiet)
        if not run_command(["brew", "install", *needed_formulae]).ok:
            ctx.reporter.skip("brew formulae", "brew install failed")

    cask_probe = run_command(["brew", "list", "--cask"], capture=True)
    installed_casks = set(cask_probe.stdout.split()) if cask_probe.ok else None
    needed_casks = (
        [c for c in BREW_CASKS if c not in installed_casks]
        if installed_casks is not None
        else list(BREW_CASKS)
    )

    if not needed_casks:
        cli_common.qprint(
            PALETTE.dim("  brew casks: all already installed"), quiet=ctx.opts.quiet
        )
    else:
        _header("==> Installing casks...", quiet=ctx.opts.quiet)
        if not run_command(["brew", "install", "--cask", *needed_casks]).ok:
            ctx.reporter.skip("brew casks", "brew install --cask failed")


# ── packages: Linux ───────────────────────────────────────────────────────────


def dpkg_query_command() -> list[str]:
    """List every installed apt package and its version, tab-separated."""
    return ["dpkg-query", "-W", "-f=${Package}\t${Version}\n"]


def parse_dpkg_query(output: str) -> dict[str, str]:
    """Parse :func:`dpkg_query_command` output into ``{name: version}``."""
    versions: dict[str, str] = {}
    for line in output.splitlines():
        name, sep, version = line.partition("\t")
        if sep and name:
            versions[name] = version.strip()
    return versions


def rpm_qa_command() -> list[str]:
    """List every installed dnf/rpm package and its version, tab-separated."""
    return ["rpm", "-qa", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\n"]


def parse_rpm_qa(output: str) -> dict[str, str]:
    """Parse :func:`rpm_qa_command` output into ``{name: version}``."""
    return parse_dpkg_query(output)


def npm_ls_global_command() -> list[str]:
    """List globally installed npm packages as JSON."""
    return ["npm", "ls", "-g", "--depth=0", "--json"]


def parse_npm_ls_global(output: str) -> dict[str, str]:
    """Parse :func:`npm_ls_global_command` JSON output into ``{name: version}``.

    Unparseable or unexpectedly-shaped output yields ``{}`` rather than
    raising — a probe failure is signaled by the caller checking the
    command's own exit status, not by this parser guessing.
    """
    try:
        data = json.loads(output)
    except json.JSONDecodeError:
        return {}
    deps = data.get("dependencies") if isinstance(data, dict) else None
    if not isinstance(deps, dict):
        return {}
    versions: dict[str, str] = {}
    for name, info in deps.items():
        if isinstance(info, dict) and isinstance(info.get("version"), str):
            versions[name] = info["version"]
    return versions


def uv_tool_list_command() -> list[str]:
    """List installed ``uv tool`` packages and their versions."""
    return ["uv", "tool", "list"]


def parse_uv_tool_list(output: str) -> dict[str, str]:
    """Parse :func:`uv_tool_list_command` output into ``{name: version}``.

    Each installed tool is a non-indented ``<name> v<version>`` line,
    followed by indented lines naming the executables it provides — those
    are skipped by only matching lines with no leading whitespace.
    """
    versions: dict[str, str] = {}
    for line in output.splitlines():
        if not line or line[0].isspace():
            continue
        name, sep, version = line.strip().partition(" ")
        if sep and version.startswith("v"):
            versions[name] = version[1:]
    return versions


def _capture_package_snapshot(manager: str) -> dict[str, str] | None:
    """Probe the live package/tool inventory for one manager.

    Returns None on a failed/unavailable probe — callers must skip
    recording that transaction entirely rather than record a misleading
    empty snapshot; callers only use it to skip already-installed packages.
    """
    probes: dict[str, tuple[list[str], Callable[[str], dict[str, str]]]] = {
        "apt": (dpkg_query_command(), parse_dpkg_query),
        "dnf": (rpm_qa_command(), parse_rpm_qa),
        "npm": (
            npm_ls_global_command(),
            parse_npm_ls_global,
        ),
        "uv-tool": (
            uv_tool_list_command(),
            parse_uv_tool_list,
        ),
    }
    command, parse = probes[manager]
    result = run_command(command, capture=True)
    return parse(result.stdout) if result.ok else None


def _install_linux_packages_one_by_one(
    ctx: Context,
    manager: str,
    *,
    installed: dict[str, str] | None = None,
) -> None:
    """Install each package with its own package-manager invocation.

    Deliberately not one batched install command: ``apt-get install`` fails
    atomically on the first unresolvable name, which would block every
    package after it — e.g. eza/lsd don't exist before Ubuntu 24.04, which
    used to silently take tmux/bat/ncdu/tldr/ripgrep/unzip down with them on
    22.04 machines. Same reasoning applies to dnf.
    """
    base = (
        ["sudo", "dnf", "install", "-y"]
        if manager == "dnf"
        else ["sudo", "apt-get", "install", "-y"]
    )
    _header(f"==> Installing packages ({manager})...", quiet=ctx.opts.quiet)
    if installed is None and not ctx.opts.dry_run:
        installed = _capture_package_snapshot(manager)
    for pkg in LINUX_PACKAGES:
        if ctx.opts.dry_run:
            _preview(f"would run: {' '.join(base)} {pkg}", quiet=ctx.opts.quiet)
            continue
        if installed is not None and pkg in installed:
            cli_common.qprint(
                PALETTE.dim(f"  {manager} package {pkg}: already installed"),
                quiet=ctx.opts.quiet,
            )
            continue
        outcome = run_command([*base, pkg])
        if not outcome.ok:
            ctx.reporter.skip(
                f"{manager} package: {pkg}",
                "not available in this release's repos, or install failed",
            )


def _shim(ctx: Context, shim_name: str, real_name: str) -> None:
    """Point ``~/.local/bin/<shim_name>`` at a differently-named binary.

    Debian/Ubuntu rename two of these packages' binaries to avoid conflicts
    (bat → batcat, fd → fdfind); Fedora installs them under their real
    names, so this is a no-op there.
    """
    if not have(real_name) or have(shim_name):
        return
    target = ctx.home / ".local" / "bin" / shim_name
    if ctx.opts.dry_run:
        _preview(
            f"would shim {shim_name} → {real_name} ({ctx.display(target)})",
            quiet=ctx.opts.quiet,
        )
        return
    real_path = Path(shutil.which(real_name) or real_name)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or target.exists():
        target.unlink()
    target.symlink_to(real_path)
    ctx.links_record.record_symlink(target, real_path)
    cli_common.qprint(
        PALETTE.ok(f"  shimmed {shim_name} → {real_name}"), quiet=ctx.opts.quiet
    )


def _install_uv(ctx: Context) -> None:
    """Install uv (not packaged in apt/dnf) via the official installer."""
    if have("uv"):
        return
    if ctx.opts.dry_run:
        _preview(
            "would install uv (curl astral.sh/uv/install.sh | sh)", quiet=ctx.opts.quiet
        )
        return
    _header("==> Installing uv...", quiet=ctx.opts.quiet)
    if run_command("curl -LsSf https://astral.sh/uv/install.sh | sh", shell=True).ok:
        # The installer writes ~/.local/bin/env for shells to source; this
        # process can't source it, so put the same directory on PATH
        # directly, otherwise the `uv tool install ruff` step below can't
        # see the uv that was just installed.
        _prepend_path(ctx.home / ".local" / "bin")
    else:
        ctx.reporter.skip("uv", "installer failed (network blocked?)")


def _prepend_path(directory: Path) -> None:
    """Put ``directory`` at the front of this process's PATH."""
    os.environ["PATH"] = f"{directory}{os.pathsep}{os.environ.get('PATH', '')}"


def _install_nerd_font(ctx: Context) -> None:
    """Install the pinned JetBrainsMono Nerd Font, unless already at version.

    The patched (icon-glyph) variant isn't in apt/dnf at all, so the release
    zip is pulled directly.
    """
    font_dir = ctx.home / ".local" / "share" / "fonts" / "JetBrainsMonoNerdFont"
    marker = font_dir / ".nerd-fonts-version"
    try:
        current = marker.read_text().strip()
    except OSError:
        current = ""
    if current == NERD_FONT_VERSION:
        return

    if not ctx.opts.dry_run and have("fc-list"):
        result = run_command(["fc-list", ":", "family"], capture=True)
        if result.ok and "JetBrainsMono Nerd Font" in result.stdout:
            cli_common.qprint(
                PALETTE.dim("  JetBrainsMono Nerd Font: already installed"),
                quiet=ctx.opts.quiet,
            )
            return

    if ctx.opts.dry_run:
        _preview(
            f"would install JetBrainsMono Nerd Font v{NERD_FONT_VERSION} to {font_dir}",
            quiet=ctx.opts.quiet,
        )
        return

    _header(
        f"==> Installing JetBrainsMono Nerd Font v{NERD_FONT_VERSION}...",
        quiet=ctx.opts.quiet,
    )
    tmp_dir = Path(tempfile.mkdtemp())
    try:
        archive = tmp_dir / "JetBrainsMono.zip"
        downloaded = run_command(["curl", "-fLo", str(archive), NERD_FONT_URL]).ok
        extracted = False
        if downloaded:
            font_dir.mkdir(parents=True, exist_ok=True)
            extracted = run_command(
                ["unzip", "-oq", str(archive), "-d", str(font_dir)]
            ).ok
        if downloaded and extracted:
            marker.write_text(f"{NERD_FONT_VERSION}\n")
            run_command(["fc-cache", "-f", str(font_dir)], capture=True)
            cli_common.qprint(
                PALETTE.ok(f"  installed to {font_dir}"), quiet=ctx.opts.quiet
            )
        else:
            ctx.reporter.skip(
                "JetBrainsMono Nerd Font",
                "download/extract failed (network blocked, or unzip missing?)",
            )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _fallback_already_pinned(ctx: Context) -> bool:
    """Whether ~/.local/bin/nvim already resolves to our own pinned install.

    Checked by identity (the shim must actually be our symlink into
    ~/.local/opt/neovim), not just by version number — a same-numbered
    binary from some other source shouldn't count, since only our symlink
    is guaranteed to keep pointing at NEOVIM_FALLBACK_VERSION as that
    constant changes. Compares the full ``NVIM vX.Y.Z`` line, not just
    (major, minor) like :func:`parse_neovim_version` — a patch-only pin
    bump must still be detected as "not yet pinned".
    """
    prefix = ctx.home / ".local" / "opt" / "neovim"
    shim = ctx.home / ".local" / "bin" / "nvim"
    nvim_bin = prefix / "bin" / "nvim"
    if not shim.is_symlink():
        return False
    try:
        if shim.resolve() != nvim_bin.resolve():
            return False
    except OSError:
        return False
    result = run_command([str(shim), "--version"], capture=True)
    if not result.ok:
        return False
    first_line = result.stdout.splitlines()[0] if result.stdout.strip() else ""
    return first_line == f"NVIM v{NEOVIM_FALLBACK_VERSION}"


def _install_neovim_fallback(ctx: Context) -> None:
    """Fetch a modern, pinned Neovim onto Linux.

    apt/dnf's neovim (LINUX_PACKAGES) is frequently below the 0.11 floor
    this repo's vendored config needs, and has no upstream mechanism to fix
    that short of a PPA. By default this always ends up with
    ~/.local/bin/nvim pinned to NEOVIM_FALLBACK_VERSION, even when the
    distro package already clears the floor — reproducible across machines
    regardless of what apt/dnf happens to ship. ``--no-nvim-pin`` restores
    the old rescue-only behavior: only install when the Neovim currently on
    PATH is missing, too old, or has a broken runtime. Either way, installs
    land in ~/.local/opt/neovim (never ~/.local/share/nvim, which holds
    Neovim's own state)
    with ~/.local/bin/nvim symlinked at it.
    """
    if _fallback_already_pinned(ctx):
        return

    version, runtime_ok = _neovim_status()
    already_good = (
        version is not None and (version[0], version[1]) >= (0, 11) and runtime_ok
    )
    if ctx.opts.no_nvim_pin and already_good:
        return

    machine = platform.machine()
    asset = NEOVIM_FALLBACK_ASSETS.get(machine)
    if asset is None:
        ctx.neovim_fallback_failure = f"unsupported architecture {machine!r}"
        ctx.reporter.skip(
            "Neovim fallback install",
            f"unsupported architecture {machine!r} — apt's Neovim "
            "(if usable) is what you get",
        )
        return

    prefix = ctx.home / ".local" / "opt" / "neovim"
    url = (
        "https://github.com/neovim/neovim/releases/download/"
        f"v{NEOVIM_FALLBACK_VERSION}/{asset}"
    )

    if ctx.opts.dry_run:
        _preview(
            f"would install Neovim v{NEOVIM_FALLBACK_VERSION} to {ctx.display(prefix)}",
            quiet=ctx.opts.quiet,
        )
        return

    _header(
        f"==> Installing Neovim v{NEOVIM_FALLBACK_VERSION} (apt's Neovim is too old or broken)...",
        quiet=ctx.opts.quiet,
    )
    tmp_dir = Path(tempfile.mkdtemp())
    try:
        archive = tmp_dir / asset
        downloaded = run_command(["curl", "-fLo", str(archive), url]).ok
        extracted = (
            downloaded
            and run_command(["tar", "xzf", str(archive), "-C", str(tmp_dir)]).ok
        )
        extracted_dir = tmp_dir / asset.removesuffix(".tar.gz")
        if extracted and not extracted_dir.is_dir():
            # Upstream's tarball top-level directory name is assumed to
            # match the asset name minus its extension; fall back to
            # "whatever single directory the archive actually produced" so
            # a naming-convention change degrades to a skip instead of a
            # wrong-but-silent path.
            candidates = [p for p in tmp_dir.iterdir() if p.is_dir()]
            extracted_dir = candidates[0] if len(candidates) == 1 else None
        if extracted and extracted_dir and extracted_dir.is_dir():
            if prefix.exists() or prefix.is_symlink():
                # The prefix is this installer's own vendor directory. Replace
                # it only when it still looks like a Neovim install, so an
                # unexpected directory at this path is never deleted.
                if not (prefix / "bin" / "nvim").exists():
                    ctx.neovim_fallback_failure = (
                        "the existing directory does not look like a Neovim install"
                    )
                    ctx.reporter.skip(
                        "Neovim fallback install",
                        f"{ctx.neovim_fallback_failure} — remove "
                        f"{ctx.display(prefix)} by hand, then re-run to reinstall",
                    )
                    return
                if prefix.is_symlink() or prefix.is_file():
                    prefix.unlink()
                elif prefix.is_dir():
                    shutil.rmtree(prefix)
            prefix.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(extracted_dir), str(prefix))

            nvim_bin = prefix / "bin" / "nvim"
            shim = ctx.home / ".local" / "bin" / "nvim"
            shim.parent.mkdir(parents=True, exist_ok=True)
            if shim.is_symlink() or shim.exists():
                shim.unlink()
            shim.symlink_to(nvim_bin)
            ctx.links_record.record_symlink(shim, nvim_bin)
            cli_common.qprint(
                PALETTE.ok(
                    f"  installed to {ctx.display(prefix)}, linked from {ctx.display(shim)}"
                ),
                quiet=ctx.opts.quiet,
            )
        else:
            ctx.neovim_fallback_failure = (
                "download/extract failed, or archive layout unexpected"
            )
            ctx.reporter.skip(
                "Neovim fallback install",
                "download/extract failed, or archive layout unexpected "
                "(network blocked, tar missing, or upstream changed the tarball layout?)",
            )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _install_ruff_uv_tool(ctx: Context) -> None:
    """Install ruff via ``uv tool install``."""
    if not have("uv"):
        ctx.reporter.skip("ruff", "uv unavailable")
        return
    if ctx.opts.dry_run:
        _preview("would run: uv tool install ruff", quiet=ctx.opts.quiet)
        return
    current = _capture_package_snapshot("uv-tool")
    if current is not None and "ruff" in current:
        cli_common.qprint(
            PALETTE.dim(f"  ruff: already installed via uv tool (v{current['ruff']})"),
            quiet=ctx.opts.quiet,
        )
        return

    outcome = run_command(["uv", "tool", "install", "ruff"])
    if not outcome.ok:
        ctx.reporter.skip("ruff", "uv tool install failed")


def install_linux_packages(ctx: Context) -> None:
    """Install everything the Linux/WSL branch owns: distro packages and extras."""
    manager = "dnf" if have("dnf") else "apt"
    # Captured once, before any package-manager mutation this run makes, to
    # skip already-installed packages.
    installed = _capture_package_snapshot(manager) if not ctx.opts.dry_run else None

    if manager == "dnf":
        if ctx.opts.dry_run:
            _preview("would run: sudo dnf makecache", quiet=ctx.opts.quiet)
        else:
            _header("==> Refreshing dnf package metadata...", quiet=ctx.opts.quiet)
            if not run_command(["sudo", "dnf", "makecache"]).ok:
                ctx.reporter.skip(
                    "dnf makecache", "dnf makecache failed (offline or blocked?)"
                )
        _install_linux_packages_one_by_one(ctx, "dnf", installed=installed)
    else:
        if ctx.opts.dry_run:
            _preview("would run: sudo apt-get update", quiet=ctx.opts.quiet)
        else:
            _header("==> Updating apt package lists...", quiet=ctx.opts.quiet)
            if not run_command(["sudo", "apt-get", "update"]).ok:
                ctx.reporter.skip(
                    "apt update", "apt-get update failed (offline or blocked?)"
                )
        _install_linux_packages_one_by_one(ctx, "apt", installed=installed)

    _install_neovim_fallback(ctx)

    _shim(ctx, "bat", "batcat")
    _shim(ctx, "fd", "fdfind")
    _install_uv(ctx)
    _install_ruff_uv_tool(ctx)

    if not have("oh-my-posh"):
        if ctx.opts.dry_run:
            _preview(
                "would install oh-my-posh "
                "(curl ohmyposh.dev/install.sh | bash -s -- -d ~/.local/bin)",
                quiet=ctx.opts.quiet,
            )
        else:
            _header("==> Installing oh-my-posh...", quiet=ctx.opts.quiet)
            bin_dir = ctx.home / ".local" / "bin"
            if not run_command(
                f"curl -s https://ohmyposh.dev/install.sh | bash -s -- -d {bin_dir}",
                shell=True,
            ).ok:
                ctx.reporter.skip(
                    "oh-my-posh",
                    "installer failed (network blocked, or unzip missing?)",
                )

    _install_nerd_font(ctx)


# ── symlink engine ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LinkSpec:
    """One row of ``links.toml``: a repo file and where it gets linked."""

    src: str
    dest: str
    harness: str | None = None
    platform: str | None = None
    wsl: str | None = None
    profile_exclude: tuple[str, ...] = ()
    dir: bool = False


_LINK_FIELDS = {"src", "dest", "harness", "platform", "wsl", "profile_exclude", "dir"}


@dataclass(frozen=True)
class ManagedDirSpec:
    """One row of ``links.toml``: a directory dotfiles owns exclusively.

    Exclusivity is opt-in rather than inferred. Inferring it from every link's
    ``dest.parent`` surfaces 230 unmanaged entries to find 2 real ones, 68 of
    them in ``$HOME`` alone, because seven separate rows happen to land there.
    """

    dest: str
    ignore: tuple[str, ...] = ()


_MANAGED_DIR_FIELDS = {"dest", "ignore"}


def load_links(path: Path) -> list[LinkSpec]:
    """Parse ``links.toml`` into an ordered list of link specs.

    Unknown keys and bad values are rejected loudly rather than ignored — a
    typo'd gate (``harnes = "claude"``) would otherwise silently widen a
    link to every run.

    Args:
        path: Path to the TOML table.

    Returns:
        The specs, in file order.

    Raises:
        ValueError: If the file is malformed or an entry is invalid.
    """
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc

    rows = data.get("link", [])
    if not isinstance(rows, list):
        raise TypeError(f"{path}: expected a [[link]] array")

    specs: list[LinkSpec] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise TypeError(f"{path}: entry {index} is not a table")
        unknown = sorted(set(row) - _LINK_FIELDS)
        if unknown:
            raise ValueError(f"{path}: entry {index} has unknown key(s): {unknown}")
        for required in ("src", "dest"):
            if not isinstance(row.get(required), str) or not row[required]:
                raise ValueError(f"{path}: entry {index} is missing '{required}'")
        harness = row.get("harness")
        if harness is not None and harness not in VALID_HARNESSES:
            raise ValueError(f"{path}: entry {index} has unknown harness {harness!r}")
        os_gate = row.get("platform")
        if os_gate is not None and os_gate not in ("mac", "linux"):
            raise ValueError(f"{path}: entry {index} has unknown platform {os_gate!r}")
        wsl = row.get("wsl")
        if wsl is not None and wsl not in ("only", "exclude"):
            raise ValueError(f"{path}: entry {index} has unknown wsl value {wsl!r}")
        excluded = row.get("profile_exclude", [])
        if not isinstance(excluded, list) or any(
            profile not in VALID_PROFILES for profile in excluded
        ):
            raise ValueError(f"{path}: entry {index} has invalid profile_exclude")
        dir_flag = row.get("dir", False)
        if not isinstance(dir_flag, bool):
            raise TypeError(f"{path}: entry {index} has non-bool 'dir'")
        specs.append(
            LinkSpec(
                src=row["src"],
                dest=row["dest"],
                harness=harness,
                platform=os_gate,
                wsl=wsl,
                profile_exclude=tuple(excluded),
                dir=dir_flag,
            )
        )
    return specs


def load_managed_dirs(path: Path) -> list[ManagedDirSpec]:
    """Parse the ``[[managed_dir]]`` rows declaring directories we own exclusively.

    Mirrors :func:`load_links` in refusing to guess — unknown keys and bad
    values are rejected loudly, because a typo'd row would otherwise silently
    widen or narrow the audit. An absent table is not an error: every
    ``links.toml`` predating this mechanism has none, and the audit then finds
    nothing declared.

    Args:
        path: Path to the TOML table.

    Returns:
        The specs, in file order.

    Raises:
        ValueError: If the file is malformed or an entry is invalid.
    """
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc

    rows = data.get("managed_dir", [])
    if not isinstance(rows, list):
        raise TypeError(f"{path}: expected a [[managed_dir]] array")

    specs: list[ManagedDirSpec] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise TypeError(f"{path}: managed_dir entry {index} is not a table")
        unknown = sorted(set(row) - _MANAGED_DIR_FIELDS)
        if unknown:
            raise ValueError(
                f"{path}: managed_dir entry {index} has unknown key(s): {unknown}"
            )
        dest = row.get("dest")
        if not isinstance(dest, str) or not dest:
            raise ValueError(f"{path}: managed_dir entry {index} is missing 'dest'")
        raw_ignore = row.get("ignore", [])
        if not isinstance(raw_ignore, list) or any(
            not isinstance(item, str) or not item for item in raw_ignore
        ):
            raise ValueError(f"{path}: managed_dir entry {index} has invalid 'ignore'")
        specs.append(ManagedDirSpec(dest=dest, ignore=tuple(raw_ignore)))
    return specs


def link_applies(spec: LinkSpec, ctx: Context) -> bool:
    """Return whether ``spec`` should be linked for this run's machine/options."""
    if spec.harness is not None and not ctx.has_harness(spec.harness):
        return False
    if spec.platform == "mac" and not ctx.is_mac:
        return False
    if spec.platform == "linux" and not ctx.is_linux:
        return False
    if spec.wsl == "exclude" and ctx.is_wsl:
        return False
    if spec.wsl == "only" and not ctx.is_wsl:
        return False
    return ctx.opts.profile not in spec.profile_exclude


def expand_dest(dest: str, home: Path) -> Path:
    """Expand a ``links.toml`` destination against ``home``.

    Explicit rather than :func:`os.path.expanduser` so the destination
    tracks the context's home directory (which tests point at a temporary
    one) instead of the process environment.
    """
    if dest == "~":
        return home
    if dest.startswith("~/"):
        return home / dest[2:]
    return Path(dest)


_JUNK_SUFFIXES = ("~", ".swp", ".swo", ".tmp")


def iter_concrete_links(
    spec: LinkSpec, ctx: Context
) -> Iterator[tuple[Path, Path, str]]:
    """Expand one ``links.toml`` row into concrete ``(src, dest, relative_src)`` triples.

    A normal row (``dir`` unset) yields exactly one triple, unchanged from
    today. A ``dir=true`` row recursively globs its source directory,
    skipping plain subdirectory entries (walked into, never linked
    themselves) and junk — dotfiles and editor swap/backup files — so
    those never get symlinked in. A missing, empty, or unreadable source
    directory yields nothing, with no error and no special-casing: see the
    plan's cleanup design for why "can't confirm" and "confirmed empty"
    are deliberately not distinguished.
    """
    src_root = ctx.dotfiles / spec.src
    dest_root = expand_dest(spec.dest, ctx.home)
    if not spec.dir:
        yield src_root, dest_root, spec.src
        return
    try:
        candidates = sorted(src_root.rglob("*"))
    except OSError:
        return
    for path in candidates:
        if not (path.is_file() or path.is_symlink()):
            continue
        if path.name.startswith(".") or path.name.endswith(_JUNK_SUFFIXES):
            continue
        relative = path.relative_to(src_root)
        yield path, dest_root / relative, f"{spec.src}/{relative}"


def gather_links(
    ctx: Context, specs: Sequence[LinkSpec]
) -> list[tuple[Path, Path, str, bool]]:
    """Expand every ``links.toml`` row into concrete triples, once per run.

    Computed for every spec regardless of whether it applies to this run's
    machine/harness selection — the fourth element flags that separately.
    Creation and collision-detection only look at the applicable triples;
    orphan-detection's "still expected" set spans every triple regardless,
    so a harness/platform-gated row is never misreported as removed. This
    single pass feeds all three, rather than each recomputing its own
    expansion independently.
    """
    result: list[tuple[Path, Path, str, bool]] = []
    for spec in specs:
        applicable = link_applies(spec, ctx)
        for src, dest, rel in iter_concrete_links(spec, ctx):
            result.append((src, dest, rel, applicable))
    return result


def _find_link_collision(
    links: Sequence[tuple[Path, Path, str, bool]],
) -> tuple[Path, str, str] | None:
    """Return ``(dest, first_src, second_src)`` for the first destination two
    distinct applicable sources claim, or None.

    Only applicable (this-run) triples are considered — a row merely gated
    off on this machine has nothing written this run, so it cannot collide
    with anything.
    """
    claimed: dict[Path, str] = {}
    for _src, dest, rel, applicable in links:
        if not applicable:
            continue
        seen = claimed.get(dest)
        if seen is not None and seen != rel:
            return dest, seen, rel
        claimed.setdefault(dest, rel)
    return None


def symlink(ctx: Context, src: Path, dest: Path) -> bool:
    """Link ``dest`` → ``src``, backing up whatever non-symlink is in the way.

    Every link this returns True for is noted in the links record, which is
    what lets a later run recognise it as an orphan once its row is gone.

    Args:
        ctx: The run context.
        src: Absolute path inside the repo.
        dest: Absolute destination path.

    Returns:
        True if the link is in place (or would be, in dry-run), False if the
        step was skipped.
    """
    if ctx.opts.dry_run:
        if dest.is_symlink():
            current = os.readlink(dest)
            if current == str(src):
                _preview(
                    f"{dest} already correctly linked → {src}, no-op",
                    quiet=ctx.opts.quiet,
                )
            else:
                _preview(
                    f"would relink {dest} → {src} (currently → {current})",
                    quiet=ctx.opts.quiet,
                )
        elif dest.exists():
            _preview(
                f"would back up {dest} → {dest}.bak, then link {dest} → {src}",
                quiet=ctx.opts.quiet,
            )
        else:
            _preview(f"would link {dest} → {src}", quiet=ctx.opts.quiet)
        return True

    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        ctx.reporter.skip(f"symlink {dest}", "could not create parent directory")
        return False

    was_link = dest.is_symlink()
    if dest.exists() and not was_link:
        backup = dest.with_name(dest.name + ".bak")
        if backup.exists() or backup.is_symlink():
            ctx.reporter.skip(
                f"symlink {dest}",
                f"{dest} is a real file and {backup.name} already exists — "
                "resolve manually, then re-run",
            )
            return False
        try:
            shutil.move(str(dest), str(backup))
        except (OSError, shutil.Error):
            ctx.reporter.skip(f"symlink {dest}", "could not back up existing file")
            return False
        print(f"  Backing up {dest} → {backup}")

    try:
        # Unlink first rather than relying on an atomic replace: `ln -sf`
        # onto an existing symlink-to-a-directory would create the new link
        # *inside* that directory instead of replacing it.
        if dest.is_symlink() or dest.exists():
            dest.unlink()
        dest.symlink_to(src)
    except OSError:
        ctx.reporter.skip(f"symlink {dest}", "ln failed")
        return False

    ctx.links_record.record_symlink(dest, src)
    cli_common.qprint(PALETTE.ok(f"  linked {dest}"), quiet=ctx.opts.quiet)
    return True


def _vscode_wsl_user_dir() -> Path | None:
    """Locate the Windows-side VS Code user directory from WSL.

    Under WSL, VS Code is normally driven from the Windows GUI via the
    Remote-WSL extension, so the real user settings.json lives in the
    Windows user profile, not the WSL filesystem. The profile directory is
    derived from the Windows-side ``code`` shim's own path (inherited onto
    PATH via WSL interop) rather than hardcoding a username.

    Returns:
        The ``.../AppData/Roaming/Code/User`` directory, or None if no
        Windows-side ``code`` CLI is on PATH.
    """
    code_bin = shutil.which("code")
    if not code_bin:
        return None
    parts = Path(code_bin).parts
    if "AppData" not in parts or not code_bin.startswith("/mnt/"):
        return None
    win_user_dir = Path(*parts[: parts.index("AppData")])
    if "Users" not in parts:
        return None
    return win_user_dir / "AppData" / "Roaming" / "Code" / "User"


def install_symlinks(
    ctx: Context, links: Sequence[tuple[Path, Path, str, bool]]
) -> None:
    """Link every applicable expanded ``links.toml`` entry.

    ``links`` is a pre-gathered expansion (see :func:`gather_links`) rather
    than the raw specs, so a ``dir=true`` row's files are already individual
    triples by the time this runs. The WSL VS Code case isn't handled here
    even though it's a symlink candidate everywhere else: see
    ``seed_vscode_settings``.
    """
    _header("==> Symlinking dotfiles...", quiet=ctx.opts.quiet)

    if ctx.opts.profile == "work":
        cli_common.qprint(
            "  watchcommit: excluded (work profile)", quiet=ctx.opts.quiet
        )

    for src, dest, _rel, applicable in links:
        if not applicable:
            continue
        symlink(ctx, src, dest)


# ── copy-once seeds and drift detection ───────────────────────────────────────


def json_key_drift(seed: dict[str, object], live: dict[str, object]) -> list[str]:
    """Return the top-level keys whose values differ between seed and live."""
    return sorted(k for k in set(seed) | set(live) if seed.get(k) != live.get(k))


def _load_json_pair_text(
    seed_text: str, live_text: str
) -> tuple[dict[str, object], dict[str, object]] | None:
    """Load a JSON object pair from already-read text."""
    try:
        seed_data = json.loads(seed_text)
        live_data = json.loads(live_text)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(seed_data, dict) or not isinstance(live_data, dict):
        return None
    return seed_data, live_data


def _describe_settings_text(seed_text: str, live_text: str) -> str:
    """Describe settings drift without rereading either side."""
    if seed_text == live_text:
        return ""
    pair = _load_json_pair_text(seed_text, live_text)
    if pair is None:
        return "content differs from the repo copy (unreadable or invalid JSON)"
    return ", ".join(json_key_drift(*pair))


def _describe_vscode_text(seed_text: str, live_text: str) -> str:
    """Describe VS Code JSON/JSONC drift without rereading either side."""
    if seed_text == live_text:
        return ""
    try:
        seed_data: object = json.loads(seed_text)
    except json.JSONDecodeError:
        seed_data = None
    try:
        live_data: object = json.loads(live_text)
    except json.JSONDecodeError:
        live_data = None
    if isinstance(seed_data, dict) and isinstance(live_data, dict):
        return ", ".join(json_key_drift(seed_data, live_data))
    if isinstance(seed_data, list) and isinstance(live_data, list):
        if len(seed_data) != len(live_data):
            return f"{len(live_data)} bindings live vs {len(seed_data)} in seed"
        return f"binding definitions differ ({len(live_data)} bindings)"
    return "content differs from the repo copy"


def describe_settings_drift(seed: Path, live: Path) -> str:
    """Describe how a live settings.json diverged from its seed.

    Text equality is checked first, before any JSON parsing is attempted —
    see ``describe_vscode_drift``'s docstring for why (this mirrors its
    exact shape). Only once text has already proven to differ does an
    unparseable live file get its own non-empty fallback, so a corrupted
    live settings.json is no longer invisible to drift reporting.
    """
    if not seed.is_file() or not live.is_file():
        return ""
    return _describe_settings_text(
        seed.read_text(encoding="utf-8"), live.read_text(encoding="utf-8")
    )


def describe_vscode_drift(seed: Path, live: Path) -> str:
    """Describe how a live VS Code settings/keybindings file diverged from its seed.

    Text equality is the definitive drift signal, not JSON equality: VS
    Code's live files are legal JSONC (``//`` comments, trailing commas),
    which ``json.loads`` can't parse, so a JSON-first check would miss real
    drift whenever the live file merely contains a comment. JSON parsing
    below only runs after text drift is already confirmed, purely to
    enrich the message. A missing seed or live file means there's nothing
    to compare — not a difference to report.
    """
    if not seed.is_file() or not live.is_file():
        return ""
    seed_text = seed.read_text(encoding="utf-8")
    live_text = live.read_text(encoding="utf-8")
    if seed_text == live_text:
        return ""

    return _describe_vscode_text(seed_text, live_text)


def _replace_stale_vscode_symlink(ctx: Context, dest: Path) -> None:
    """Remove a stale WSL-only VS Code symlink so ``seed_file`` copies for real.

    A symlink WSL creates on a DrvFs path uses a private WSL-only reparse
    tag that native Windows processes — including VS Code itself — can't
    resolve. ``dest.is_file()`` still reports True for the dead link (it
    resolves fine from WSL), so without this, ``seed_file``'s "already
    seeded" check would treat a machine stuck in the broken symlink state
    as done and never migrate it to a real copy.
    """
    if not dest.is_symlink():
        return
    if ctx.opts.dry_run:
        _preview(
            f"would remove stale WSL symlink at {ctx.display(dest)} and copy instead",
            quiet=ctx.opts.quiet,
        )
        return
    dest.unlink()


def seed_vscode_settings(ctx: Context) -> list[tuple[str, tuple[str, str]]]:
    """Seed the Windows-side VS Code settings.json and keybindings.json under WSL.

    These can't be symlinked (see ``install_symlinks``'s docstring): a
    WSL-side symlink onto a DrvFs path is unreadable by native Windows
    processes, so they're copy-once seeds like Claude Code's settings.json
    and opencode's opencode.jsonc, just forced by an OS limitation instead
    of a live-rewrite one.

    Returns:
        ``[(display path, (seed filename, drift description)), ...]``, one
        entry per file, or ``[]`` when not applicable (not WSL, or WSL
        without a Windows-side ``code`` CLI on PATH).
    """
    if not ctx.is_wsl:
        return []
    user_dir = _vscode_wsl_user_dir()
    if user_dir is None:
        ctx.reporter.skip(
            "VS Code settings",
            "WSL detected but no Windows-side 'code' CLI found on PATH",
        )
        return []
    results: list[tuple[str, tuple[str, str]]] = []
    for name in ("settings.json", "keybindings.json"):
        seed = ctx.dotfiles / "vscode" / name
        dest = user_dir / name
        if not ctx.opts.adopt:
            _replace_stale_vscode_symlink(ctx, dest)
        drift = seed_file(
            ctx,
            seed,
            dest,
            skip_label=f"{name} seed",
            drift=describe_vscode_drift,
            adopt_drift=_describe_vscode_text,
        )
        results.append((ctx.display(dest), (name, drift)))
    return results


def _load_json_pair(
    seed: Path, live: Path
) -> tuple[dict[str, object], dict[str, object]] | None:
    """Load a (seed, live) JSON pair, or None if either can't be read."""
    try:
        seed_text = seed.read_text(encoding="utf-8")
        live_text = live.read_text(encoding="utf-8")
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return _load_json_pair_text(seed_text, live_text)


def seed_file(
    ctx: Context,
    seed: Path,
    dest: Path,
    *,
    skip_label: str,
    drift: Callable[[Path, Path], str],
    adopt_drift: Callable[[str, str], str] | None = None,
    adopt_blocker: Callable[[Context, Path, Path, str, str], str | None] | None = None,
) -> str:
    """Copy ``seed`` to ``dest`` once, or report drift if it's already there.

    These files (Claude Code's settings.json, opencode's opencode.jsonc,
    Pi's settings.json) are copied rather than symlinked because each tool
    rewrites its own copy in place live (permissions approved, settings
    edited, etc.), which would replace a symlink with a plain file and
    silently detach it from the repo. So the repo copy is a *seed*: written
    once, never overwritten, with divergence reported instead.

    Args:
        ctx: The run context.
        seed: Repo-side seed file (already profile-resolved by the caller).
        dest: Live destination path.
        skip_label: Step name used if the copy fails.
        drift: Callback describing divergence when ``dest`` already exists.

    Returns:
        A drift description for the end-of-run summary, or ``""``.
    """
    if ctx.opts.adopt:
        return _adopt_seed(
            ctx,
            seed,
            dest,
            skip_label=skip_label,
            drift=adopt_drift,
            blocker=adopt_blocker,
        )

    if not dest.is_file():
        if ctx.opts.dry_run:
            _preview(
                f"would copy {ctx.display(dest)} (from {seed.name})",
                quiet=ctx.opts.quiet,
            )
            return ""
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(seed, dest)
        except OSError:
            ctx.reporter.skip(skip_label, "copy failed")
            return ""
        cli_common.qprint(
            PALETTE.ok(f"  copied {ctx.display(dest)} (from {seed.name})"),
            quiet=ctx.opts.quiet,
        )
        return ""

    drift_desc = drift(seed, dest)
    if not drift_desc or not ctx.opts.reseed:
        return drift_desc
    return _reseed_file(ctx, seed, dest, skip_label=skip_label, drift_desc=drift_desc)


def _adopt_seed(
    ctx: Context,
    seed: Path,
    dest: Path,
    *,
    skip_label: str,
    drift: Callable[[str, str], str] | None,
    blocker: Callable[[Context, Path, Path, str, str], str | None] | None,
) -> str:
    """Validate one live snapshot, then adopt it into a clean repo seed."""
    if not dest.exists() and not dest.is_symlink():
        return ""
    if seed.is_symlink():
        ctx.reporter.skip(
            skip_label,
            f"repo seed {ctx.display(seed)} is a symlink — resolve manually",
        )
        return "content differs from the repo copy"

    try:
        live_text = dest.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError):
        ctx.reporter.skip(
            skip_label,
            f"could not read live file {ctx.display(dest)} — repair it before rerunning",
        )
        return "content differs from the repo copy"
    if not live_text:
        ctx.reporter.skip(
            skip_label,
            f"live file {ctx.display(dest)} is empty — repair it before rerunning",
        )
        return "content differs from the repo copy"

    try:
        seed_text = seed.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        ctx.reporter.skip(
            skip_label,
            f"could not read repo seed {ctx.display(seed)} — repair it before rerunning",
        )
        return "content differs from the repo copy"

    normalized_seed = _normalize_seed_text(seed_text)
    normalized_live = _normalize_seed_text(live_text)
    if normalized_seed == normalized_live:
        return ""

    drift_desc = (
        drift(normalized_seed, normalized_live)
        if drift is not None
        else "content differs from the repo copy"
    )
    reasons: list[str] = []
    if blocker is not None:
        reason = blocker(ctx, seed, dest, normalized_seed, normalized_live)
        if reason:
            reasons.append(reason)
    home_path_reason = _adopt_home_path_reason(ctx, normalized_live)
    if home_path_reason:
        reasons.append(home_path_reason)
    git_reason = _adopt_git_reason(ctx, seed)
    if git_reason:
        reasons.append(git_reason)
    if reasons:
        ctx.reporter.skip(skip_label, "; ".join(reasons))
        return drift_desc or "content differs from the repo copy"

    if ctx.opts.dry_run:
        _preview(
            f"would adopt {ctx.display(dest)} → {ctx.display(seed)} "
            "(repo seed will become dirty)",
            quiet=ctx.opts.quiet,
        )
        return ""

    if not _adopt_file(ctx, seed, normalized_live, skip_label=skip_label):
        return drift_desc or "content differs from the repo copy"
    cli_common.qprint(
        PALETTE.ok(
            f"  adopted {ctx.display(dest)} → {ctx.display(seed)} "
            "(commit the repo seed before adopting another edit)"
        ),
        quiet=ctx.opts.quiet,
    )
    return ""


def _normalize_seed_text(text: str) -> str:
    """Normalize Windows CRLF text without changing other content."""
    return text.replace("\r\n", "\n")


def _adopt_home_path_reason(ctx: Context, live_text: str) -> str | None:
    """Return a refusal reason if text embeds an absolute path below HOME."""
    home = str(ctx.home)
    if not home.startswith("/"):
        return None
    pattern = re.compile(rf"(?<![A-Za-z0-9_./~-]){re.escape(home)}(?:/|$)")
    if pattern.search(live_text):
        return (
            "live file contains an absolute path under the current home — "
            "replace it with ~ before adopting"
        )
    return None


def _adopt_git_reason(ctx: Context, seed: Path) -> str:
    """Return a refusal reason unless Git proves the seed is tracked and clean."""
    try:
        relative = seed.relative_to(ctx.dotfiles).as_posix()
    except ValueError:
        return "repo seed is outside the Git checkout — repair the path manually"
    prefix = ["git", "-C", str(ctx.dotfiles)]
    tracked = run_command(
        [*prefix, "ls-files", "--error-unmatch", "--", relative], capture=True
    )
    if not tracked.ok or not tracked.stdout.strip():
        return (
            f"repo seed {ctx.display(seed)} is untracked or Git is unavailable "
            "— track it and repair Git access before rerunning"
        )
    status = run_command(
        [*prefix, "status", "--porcelain", "--", relative], capture=True
    )
    if not status.ok:
        return (
            f"Git could not inspect {ctx.display(seed)} — repair Git access "
            "before rerunning"
        )
    if status.stdout:
        return (
            f"repo seed {ctx.display(seed)} is dirty — commit or stash it "
            "before rerunning"
        )
    return ""


def _adopt_file(ctx: Context, seed: Path, live_text: str, *, skip_label: str) -> bool:
    """Atomically write normalized live text while preserving the seed mode."""
    if seed.is_symlink():
        ctx.reporter.skip(
            skip_label,
            f"repo seed {ctx.display(seed)} is a symlink — resolve manually",
        )
        return False
    temp_path: Path | None = None
    try:
        mode = stat.S_IMODE(seed.stat().st_mode)
        fd, temp_name = tempfile.mkstemp(prefix=f".{seed.name}.adopt-", dir=seed.parent)
        temp_path = Path(temp_name)
        os.close(fd)
        temp_path.write_text(
            _normalize_seed_text(live_text), encoding="utf-8", newline=""
        )
        os.chmod(temp_path, mode)
        os.replace(temp_path, seed)
    except OSError:
        ctx.reporter.skip(
            skip_label,
            f"could not atomically write {ctx.display(seed)} — "
            "repair the writable directory or disk before rerunning",
        )
        return False
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass
    return True


def _reseed_file(
    ctx: Context, seed: Path, dest: Path, *, skip_label: str, drift_desc: str
) -> str:
    """Back up and overwrite a drifted copy-once seed with the repo's version.

    Only called once ``seed_file`` has already confirmed real drift and
    ``--reseed`` is set. The live file is moved to ``<name>.bak`` first. If a
    ``.bak`` already exists the reseed is skipped: the installer keeps no
    history, so it cannot tell an earlier backup of its own from anything
    else, and never overwrites either file to find out.
    """
    backup = dest.with_name(dest.name + ".bak")
    if backup.exists() or backup.is_symlink():
        if ctx.opts.dry_run:
            _preview(
                f"would skip reseeding {ctx.display(dest)} — {backup.name} exists, "
                "remove or rename it first",
                quiet=ctx.opts.quiet,
            )
            return drift_desc
        ctx.reporter.skip(
            skip_label,
            f"{backup} already exists — remove or rename it, then re-run --reseed",
        )
        return drift_desc

    if ctx.opts.dry_run:
        _preview(
            f"would back up {ctx.display(dest)} → {dest.name}.bak, "
            f"then reseed from {seed.name}",
            quiet=ctx.opts.quiet,
        )
        return ""

    try:
        shutil.move(str(dest), str(backup))
    except (OSError, shutil.Error):
        ctx.reporter.skip(skip_label, "reseed backup failed")
        return ""
    cli_common.qprint(f"  Backing up {dest} → {backup}", quiet=ctx.opts.quiet)

    try:
        shutil.copy(seed, dest)
    except OSError:
        ctx.reporter.skip(skip_label, "copy failed")
        try:
            shutil.move(str(backup), str(dest))
        except (OSError, shutil.Error):
            ctx.reporter.skip(
                skip_label,
                f"could not restore {dest} from {backup} after failed "
                f"reseed — {dest.name} is missing; restore manually",
            )
        return ""

    cli_common.qprint(
        PALETTE.ok(f"  reseeded {ctx.display(dest)} (from {seed.name})"),
        quiet=ctx.opts.quiet,
    )
    return ""


# ── services ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ManagedService:
    """One systemd --user service this installer enables/disables/tracks.

    ``name`` labels the service in output; ``unit`` is the literal systemctl
    unit name used in every systemctl-facing command.
    """

    name: str
    unit: str


MANAGED_SERVICES = [
    ManagedService(name="watchcommit", unit="watchcommit.service"),
]


def _enable_service(ctx: Context, service: ManagedService) -> None:
    """Enable and start one managed systemd --user unit (Linux, non-work)."""
    if (
        not have("systemctl")
        or not run_command(["systemctl", "--user", "show-environment"], capture=True).ok
    ):
        ctx.reporter.skip(
            f"{service.name} service",
            "systemd --user unavailable (enable systemd in /etc/wsl.conf?)",
        )
        return
    if ctx.opts.dry_run:
        _preview(
            f"would enable+start {service.name} systemd user service, "
            f"enable-linger for {_current_user()}",
            quiet=ctx.opts.quiet,
        )
        return
    _header(
        f"==> Enabling {service.name} systemd user service...", quiet=ctx.opts.quiet
    )
    run_command(["systemctl", "--user", "daemon-reload"])
    if run_command(["systemctl", "--user", "enable", "--now", service.unit]).ok:
        # Without lingering, the service dies when the last WSL/SSH session
        # closes — enable-linger keeps the user manager (and this unit) up.
        if not run_command(
            ["loginctl", "enable-linger", _current_user()], capture=True
        ).ok:
            cli_common.qprint(
                "  note: loginctl enable-linger failed — "
                "service won't survive full logout",
                quiet=ctx.opts.quiet,
            )
    else:
        ctx.reporter.skip(
            f"{service.name} service", "systemctl --user enable --now failed"
        )


def enable_managed_services(ctx: Context) -> None:
    """Enable and start every managed systemd --user unit (Linux, non-work)."""
    if not ctx.is_linux or ctx.opts.profile == "work":
        return
    for service in MANAGED_SERVICES:
        _enable_service(ctx, service)


GLOBAL_GIT_HOOKS_PATH_KEY = "core.hooksPath"


def _global_git_hooks_path() -> str | None:
    """Read the current global ``core.hooksPath``, or None if unset."""
    result = run_command(
        ["git", "config", "--global", "--get", GLOBAL_GIT_HOOKS_PATH_KEY], capture=True
    )
    value = result.stdout.strip() if result.ok else ""
    return value or None


def _managed_git_hooks_path(ctx: Context) -> str:
    """The value :func:`install_global_git_hooks_path` sets/expects."""
    return str(ctx.dotfiles / "githooks-global")


def install_global_git_hooks_path(ctx: Context) -> None:
    """Point global ``core.hooksPath`` at ``githooks-global/``, so every repo
    without its own local override picks up the no-commit-on-main hook.

    Skipped entirely on a work-profile machine (spec constraint: this must
    not apply to every repo on a work machine). This dotfiles checkout's own
    local ``githooks/pre-commit`` hook is unaffected either way -- git's
    config precedence lets a repo-local ``core.hooksPath`` override the
    global value, so the local hook (which gets the same branch check added
    directly) keeps running regardless of whether this global install ran.
    """
    if ctx.opts.profile == "work":
        return
    target = _managed_git_hooks_path(ctx)
    if ctx.opts.dry_run:
        _preview(
            f"would set global git core.hooksPath to {target}", quiet=ctx.opts.quiet
        )
        return
    if _global_git_hooks_path() == target:
        return  # already set -- idempotent
    _header("==> Setting global git core.hooksPath...", quiet=ctx.opts.quiet)
    if not run_command(
        ["git", "config", "--global", GLOBAL_GIT_HOOKS_PATH_KEY, target]
    ).ok:
        ctx.reporter.skip("global git core.hooksPath", "git config --global failed")


def _current_user() -> str:
    """Return the invoking user's name, for loginctl."""
    return os.environ.get("USER") or os.environ.get("LOGNAME") or ""


def load_watchcommit_agent(ctx: Context) -> None:
    """(Re)load watchcommit's launchd agent (macOS, non-work)."""
    if ctx.opts.profile == "work":
        return
    plist = ctx.home / "Library" / "LaunchAgents" / "com.user.watchcommit.plist"
    if ctx.opts.dry_run:
        _preview("would (re)load watchcommit launchd agent", quiet=ctx.opts.quiet)
        return
    _header("==> Loading watchcommit launchd agent...", quiet=ctx.opts.quiet)
    run_command(["launchctl", "unload", str(plist)], capture=True)
    if not run_command(["launchctl", "load", str(plist)]).ok:
        ctx.reporter.skip("watchcommit agent", "launchctl load failed")


# ── macOS extras ──────────────────────────────────────────────────────────────


def import_rectangle_prefs(ctx: Context) -> None:
    """Import the repo's Rectangle window-manager preferences."""
    plist = ctx.dotfiles / "rectangle" / "com.knollsoft.Rectangle.plist"
    if ctx.opts.dry_run:
        _preview(
            f"would import Rectangle preferences from {plist}", quiet=ctx.opts.quiet
        )
        return
    _header("==> Importing Rectangle preferences...", quiet=ctx.opts.quiet)
    if not run_command(
        ["defaults", "import", "com.knollsoft.Rectangle", str(plist)]
    ).ok:
        ctx.reporter.skip("Rectangle preferences", "defaults import failed")


def set_caps_lock_to_escape(ctx: Context) -> None:
    """Remap Caps Lock to Escape by rewriting the ByHost GlobalPreferences plist.

    macOS stores the keyboard modifier mapping under a per-host preferences
    domain, keyed by a name that varies by OS version — hence the substring
    match on ``modifiermapping`` rather than a fixed key.
    """
    if ctx.opts.dry_run:
        _preview(
            "would set Caps Lock → Escape "
            "(rewrite ~/Library/Preferences/ByHost/.GlobalPreferences.*.plist)",
            quiet=ctx.opts.quiet,
        )
        return

    _header("==> Setting Caps Lock → Escape...", quiet=ctx.opts.quiet)
    byhost = ctx.home / "Library" / "Preferences" / "ByHost"
    plists = sorted(byhost.glob(".GlobalPreferences.*.plist"))
    if not plists:
        cli_common.qprint(
            "  No ByHost GlobalPreferences plist found — skipping", quiet=ctx.opts.quiet
        )
        return

    for path in plists:
        try:
            with open(path, "rb") as handle:
                prefs = plistlib.load(handle)
            for key in list(prefs):
                if "modifiermapping" in key:
                    prefs[key] = CAPS_LOCK_TO_ESCAPE
            with open(path, "wb") as handle:
                plistlib.dump(prefs, handle)
        except (OSError, ValueError, plistlib.InvalidFileException):
            ctx.reporter.skip("Caps Lock → Escape", "plist rewrite failed")
            return
        cli_common.qprint(f"  Updated {path.name}", quiet=ctx.opts.quiet)


# ── editors ───────────────────────────────────────────────────────────────────


def install_vim_plug(ctx: Context) -> None:
    """Download vim-plug into ~/.vim/autoload, if it isn't there already."""
    target = ctx.home / ".vim" / "autoload" / "plug.vim"
    if target.is_file():
        return
    if ctx.opts.dry_run:
        _preview(
            f"would install vim-plug to {ctx.display(target)}", quiet=ctx.opts.quiet
        )
        return
    _header("==> Installing vim-plug...", quiet=ctx.opts.quiet)
    target.parent.mkdir(parents=True, exist_ok=True)
    url = "https://raw.githubusercontent.com/junegunn/vim-plug/master/plug.vim"
    if run_command(["curl", "-fLo", str(target), "--create-dirs", url]).ok:
        cli_common.qprint(
            "  Run :PlugInstall inside vim to install plugins", quiet=ctx.opts.quiet
        )
    else:
        ctx.reporter.skip("vim-plug", "download failed (network blocked?)")


def parse_neovim_version(output: str) -> tuple[int, int] | None:
    """Extract ``(major, minor)`` from ``nvim --version`` output.

    Returns:
        The parsed version, or None if the first line isn't recognizable.
    """
    first = output.splitlines()[0] if output.strip() else ""
    if not first.startswith("NVIM v"):
        return None
    parts = first[len("NVIM v") :].split(".")
    try:
        return int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        return None


def neovim_runtime_ok() -> bool:
    """Whether the Neovim binary on PATH can actually resolve its Lua runtime.

    A binary installed without its accompanying share/nvim/runtime tree
    (this repo's own incident: the tree was nested inside
    ``~/.local/share/nvim`` and got swept along with Neovim's state) starts but can't require ``vim.uri``. This is
    the cheapest way to catch that before ``Lazy! sync`` dumps a confusing
    Lua traceback.

    ``--clean`` is load-bearing, not cosmetic: without it this loads the
    vendored config's own init.lua and tries to bootstrap lazy.nvim, which
    can itself error loudly on a broken/old binary (a real smoke-test
    finding — an unclean probe reproduced this repo's original incident's
    own scary traceback instead of a clean pass/fail). ``vim.uri`` is a
    core Lua module bundled in the runtime itself, not a user plugin, so
    ``--clean`` doesn't affect what's actually being tested here.
    """
    return run_command(
        [
            "nvim",
            "--headless",
            "--clean",
            "-c",
            "lua os.exit(pcall(require, 'vim.uri') and 0 or 1)",
        ]
    ).ok


def _neovim_status() -> tuple[tuple[int, int] | None, bool]:
    """The Neovim binary on PATH's parsed ``(major, minor)`` and runtime health.

    ``(None, False)`` when Neovim is missing or its version output doesn't
    parse — there's nothing meaningful to runtime-probe in that case.
    Callers re-run this fresh rather than caching it, since install steps
    in between (a fallback Neovim install) can change what's on PATH.
    """
    if not have("nvim"):
        return None, False
    result = run_command(["nvim", "--version"], capture=True)
    version = parse_neovim_version(result.stdout) if result.ok else None
    if version is None:
        return None, False
    return version, neovim_runtime_ok()


def bootstrap_neovim(ctx: Context) -> None:
    """Sync the vendored Neovim config's plugins with lazy.nvim.

    The vendored config targets Neovim 0.11+; older distro repos still ship
    older builds (same class of version gap as eza/lsd on Ubuntu 22.04), so
    this degrades to a skip rather than the upstream config's own hard
    ``exit 1`` — consistent with this script never aborting a run.
    """
    if not have("nvim"):
        ctx.reporter.skip("Neovim plugin bootstrap", "Neovim not installed")
        return

    version, runtime_ok = _neovim_status()
    if version is None:
        ctx.reporter.skip(
            "Neovim plugin bootstrap", "could not determine Neovim version"
        )
        return

    major, minor = version
    pretty = f"{major}.{minor}"
    if major == 0 and minor < 11:
        reason = f"Neovim {pretty} found, config needs >=0.11"
        if ctx.neovim_fallback_failure:
            reason += f" (fallback install also failed: {ctx.neovim_fallback_failure})"
        ctx.reporter.skip("Neovim plugin bootstrap", reason)
        return
    if not runtime_ok:
        ctx.reporter.skip(
            "Neovim plugin bootstrap",
            f"Neovim {pretty} found but its runtime doesn't resolve "
            "(vim.uri unavailable) — broken or incomplete install",
        )
        return
    if ctx.opts.dry_run:
        _preview(
            f'would run: nvim --headless "+Lazy! sync" +qa (Neovim {pretty})',
            quiet=ctx.opts.quiet,
        )
        return

    _header(
        f"==> Bootstrapping Neovim plugins (lazy.nvim sync, Neovim {pretty})...",
        quiet=ctx.opts.quiet,
    )
    if run_command(["nvim", "--headless", "+Lazy! sync", "+qa"]).ok:
        cli_common.qprint(PALETTE.ok("  plugins synced"), quiet=ctx.opts.quiet)
    else:
        ctx.reporter.skip(
            "Neovim plugin sync",
            "'Lazy! sync' reported errors — run :Lazy sync manually inside nvim",
        )


# ── profile marker ────────────────────────────────────────────────────────────


def write_profile_marker(ctx: Context) -> None:
    """Mark this machine as work-provisioned, so later plain runs are guarded.

    Delete the marker by hand to reprovision the machine as personal.
    """
    if ctx.opts.profile != "work" or ctx.profile_marker.is_file():
        return
    if ctx.opts.dry_run:
        _preview(
            f"would write profile marker: {ctx.profile_marker}", quiet=ctx.opts.quiet
        )
        return
    ctx.profile_marker.parent.mkdir(parents=True, exist_ok=True)
    ctx.profile_marker.write_text("work\n")


def work_guard_blocks(ctx: Context) -> bool:
    """Return whether a plain personal run must be refused on this machine."""
    if ctx.opts.profile != "personal" or ctx.opts.force:
        return False
    try:
        return ctx.profile_marker.read_text().strip() == "work"
    except OSError:
        return False


# ── summary ───────────────────────────────────────────────────────────────────


def print_summary(
    ctx: Context,
    vscode: Sequence[tuple[str, tuple[str, str]]] = (),
) -> None:
    """Print the loud end-of-run summary: skips, drift, and next steps."""
    dry = ctx.opts.dry_run
    print()
    label = "Dry run summary" if dry else "Install summary"
    print(PALETTE.header(f"════════ {label} — profile: {ctx.opts.profile} ════════"))

    if ctx.reporter.skipped:
        print(PALETTE.warn(f"⚠ {len(ctx.reporter.skipped)} step(s) DID NOT run:"))
        for item in ctx.reporter.skipped:
            print(PALETTE.error(f"  ✗ {item}"))
    elif dry:
        print(PALETTE.ok("✓ all steps previewed cleanly (no real detection failures)"))
    else:
        print(PALETTE.ok("✓ all steps completed"))

    for path, (seed_name, drift) in vscode:
        if drift:
            print(PALETTE.warn(f"⚠ {path} drifted from {seed_name}: {drift}"))
            if ctx.opts.adopt:
                print(
                    "  (adoption was not completed — resolve the reported block, "
                    "then rerun --adopt)"
                )
            else:
                print(
                    "  (copy-once by design — re-run with --reseed to overwrite, "
                    "or port changes manually)"
                )

    if dry:
        print("  dry run — nothing was changed; re-run without --dry-run to apply")
    else:
        if ctx.opts.adopt:
            print(
                "  adopted repo seeds are unstaged changes — commit them before rerunning"
            )

    if dry:
        return

    print()
    print("Manual steps:")
    if ctx.is_mac:
        print("  - Log out and back in for Caps Lock → Escape to take effect")
        print("  - Open Karabiner-Elements → grant Input Monitoring + Accessibility")
        print("  - Open Rectangle → grant Accessibility permission")
    if ctx.opts.profile == "work":
        print("  - ~/.secrets is sourced if present — for work-issued tokens only;")
        print("    do NOT put a personal ANTHROPIC_API_KEY on this machine")
    elif ctx.has_harness("claude"):
        print(
            "  - Run 'claude login' if you haven't, so watchcommit can "
            "generate commit messages"
        )
    if ctx.is_linux:
        print("  - Restart your shell to pick up the new config")


# ── links.toml audit ──────────────────────────────────────────────────────────

CHECK_BUCKET_BROKEN_SOURCE = "broken-source"
CHECK_BUCKET_WRONG_TARGET = "wrong-target"
CHECK_BUCKET_NOT_A_SYMLINK = "not-a-symlink"
CHECK_BUCKET_ORPHANED = "orphaned"
CHECK_BUCKET_UNMANAGED = "unmanaged"
CHECK_BUCKET_NEVER_INSTALLED = "never-installed"

CHECK_BUCKETS = (
    CHECK_BUCKET_BROKEN_SOURCE,
    CHECK_BUCKET_WRONG_TARGET,
    CHECK_BUCKET_NOT_A_SYMLINK,
    CHECK_BUCKET_ORPHANED,
    CHECK_BUCKET_UNMANAGED,
    CHECK_BUCKET_NEVER_INSTALLED,
)


def _is_symlink(path: Path) -> bool:
    """Return whether ``path`` is a symlink, catching OSError when unreadable."""
    try:
        return path.is_symlink()
    except OSError:
        return False


def _path_exists(path: Path) -> bool:
    """Return whether ``path`` exists, catching OSError when unreadable."""
    try:
        return path.exists()
    except OSError:
        return False


def _link_target(dest: Path) -> Path:
    """Return what ``dest`` points at, as an absolute path.

    ``symlink`` only ever writes absolute targets, but a link placed there
    by hand may be relative — resolve those against the link's own
    directory the way the kernel does, rather than against the cwd.
    """
    target = Path(os.readlink(dest))
    return target if target.is_absolute() else dest.parent / target


def _same_path(left: Path, right: Path) -> bool:
    """Compare two paths that may or may not exist, ignoring symlinked parents.

    A plain string comparison is the common case; the ``resolve`` fallback
    catches an installer run whose repo path reached the link through a
    symlink (a symlinked home, ``/tmp`` → ``/private/tmp`` on macOS), which
    would otherwise read as a wrong target.
    """
    if left == right:
        return True
    try:
        return left.resolve() == right.resolve()
    except OSError:
        return False


def _implied_repo_root(target: Path, relative_src: str) -> Path | None:
    """Return the repo root ``target`` implies, if it ends with ``relative_src``.

    ``/home/u/dotfiles-wt/claude/global-instructions.md`` with a
    ``claude/global-instructions.md`` entry implies ``/home/u/dotfiles-wt``.
    None if the tail doesn't match, which means the link points at
    something unrelated rather than at the same file in a different
    checkout.
    """
    tail = Path(relative_src).parts
    parts = target.parts
    if len(parts) <= len(tail) or parts[-len(tail) :] != tail:
        return None
    return Path(*parts[: -len(tail)])


def _is_dotfiles_checkout(root: Path) -> bool:
    """Return whether ``root`` looks like another checkout of this repo."""
    return (root / "links.toml").is_file() and (root / "install.py").is_file()


def _is_main_checkout(root: Path) -> bool:
    """Return whether ``root`` is the repo's primary checkout, not a worktree.

    `git worktree add` gives a worktree a `.git` *file* holding a `gitdir:`
    pointer, while the primary checkout keeps `.git` as a directory. That
    difference is the whole test, and reading it costs one stat -- no git
    subprocess, which keeps this usable from the audit and from a test suite
    that blocks real subprocess calls.
    """
    try:
        return (root / ".git").is_dir()
    except OSError:
        return False


def _check_applicable_links(
    ctx: Context,
    links: Sequence[tuple[Path, Path, str, bool]],
    *,
    report_uninstalled: bool = False,
) -> tuple[dict[str, list[str]], dict[Path, int]]:
    """Report inconsistencies on destinations in scope for this machine.

    Entries whose destination does not exist at all are silently fine by
    default: that is simply a link this machine has not installed (yet), not
    a defect. That is also what makes the widened-harness default safe — an
    entry for a harness that was never provisioned has no destination to
    report on. Passing ``report_uninstalled`` additionally flags a missing
    destination whose source exists but that the links record has never
    recorded — genuinely never installed, as distinct from a link
    that was installed and later removed by hand, which
    the record still explains and which stays silent either way.

    Returns:
        The findings by bucket, and a count per *other* checkout the live
        links point into. The second value is not a finding: this repo
        mandates worktree-first development, so running the audit from a
        worktree while the machine's links point at the main checkout is
        the normal case, not a defect (see :func:`do_check_links`).
    """
    findings: dict[str, list[str]] = {bucket: [] for bucket in CHECK_BUCKETS}
    foreign: dict[Path, int] = {}
    installed_dests: set[Path] = set()
    if report_uninstalled:
        installed_dests = {Path(dest) for dest in ctx.links_record.links}
    for src, dest, rel, applicable in links:
        if not applicable:
            continue
        if not _is_symlink(dest) and not _path_exists(dest):
            if report_uninstalled and _path_exists(src) and dest not in installed_dests:
                findings[CHECK_BUCKET_NEVER_INSTALLED].append(
                    f"{ctx.display(dest)} — {src} exists in the repo but was "
                    "never linked here; run install.sh to link it"
                )
            continue

        if not _is_symlink(dest):
            # Reached through a symlinked *parent* (a directory-level entry
            # linking the ancestor) the file is still correctly wired, even
            # though this path is not itself a link.
            if not _same_path(dest, src):
                findings[CHECK_BUCKET_NOT_A_SYMLINK].append(
                    f"{ctx.display(dest)} — a real "
                    f"{'directory' if dest.is_dir() else 'file'} sits where a "
                    f"symlink to {src} belongs; the next install run would "
                    "back it up and replace it"
                )
            continue

        target = _link_target(dest)
        if not _same_path(target, src):
            other_root = _implied_repo_root(target, rel)
            # Only a link into the PRIMARY checkout is excusable. The
            # direction matters and used to be ignored: auditing from a
            # worktree while the machine points at main is the normal state
            # under worktree-first development, but a link pointing INTO a
            # worktree is drift -- someone hand-pointed it for a live test and
            # left it there, and it dangles the moment that worktree is
            # removed, silently unloading whatever it provided. Both cases
            # answered "a different checkout?" the same way, so the second was
            # filed as a benign note and dropped from the audited count. It
            # has bitten three times: custom-footer.ts, then permission-gate.ts
            # and swarm-tool.ts on 2026-09-02.
            same_file_other_checkout = (
                other_root is not None
                and not _same_path(other_root, ctx.dotfiles)
                and _is_dotfiles_checkout(other_root)
                and _is_main_checkout(other_root)
            )
            if same_file_other_checkout:
                # A dangling link is a real machine problem regardless of
                # which checkout it points into, so that still gets reported.
                if not _path_exists(target):
                    findings[CHECK_BUCKET_BROKEN_SOURCE].append(
                        f"{ctx.display(dest)} — links to {target}, which no "
                        "longer exists (dangling symlink)"
                    )
                else:
                    assert other_root is not None  # narrowed by the guard above
                    foreign[other_root] = foreign.get(other_root, 0) + 1
                continue
            findings[CHECK_BUCKET_WRONG_TARGET].append(
                f"{ctx.display(dest)} — points at {target}, but links.toml says {src}"
            )
            continue

        if not _path_exists(src):
            findings[CHECK_BUCKET_BROKEN_SOURCE].append(
                f"{ctx.display(dest)} — links to {src}, which no longer "
                "exists in the repo (dangling symlink)"
            )
    return findings, foreign


def _find_orphaned_links(
    ctx: Context, links: Sequence[tuple[Path, Path, str, bool]]
) -> list[Path]:
    """Return recorded symlink destinations no current entry produces.

    Compared against *every* triple's destination rather than only the
    applicable ones: a triple that is merely gated off on this machine (a
    mac-only link seen from Linux, a harness not selected this run) has not
    been removed from links.toml, so its recorded destination is not an
    orphan — reporting it as one would be a false positive on every
    cross-platform machine, or on a run scoped to a different harness.

    A destination whose *live* target no longer matches what this repo's
    record says this installer created is not orphaned — it's claimed. Some other
    tool (most commonly another repo's own installer, sharing this same
    destination) has already repointed it, and unlinking it here would
    delete that tool's live symlink, not ours. 2026-09-07: dotfiles'
    orphan-cleanup deleted three ~/.claude/scripts/*.py symlinks
    agent-toolkit's installer had just created moments earlier in the same
    install-with-agent-toolkit.sh run, because this check didn't exist.
    """
    known = {dest for _src, dest, _rel, _applicable in links}
    known.update(ctx.home / ".local" / "bin" / name for name in INSTALLER_MANAGED_SHIMS)
    orphans: list[Path] = []
    seen: set[Path] = set()
    for dest_text, recorded_src in ctx.links_record.links.items():
        dest = Path(dest_text)
        if dest in known or dest in seen:
            continue
        seen.add(dest)
        # A dest that no longer exists needs no report: it was already
        # cleaned up.
        if not _is_symlink(dest) and not _path_exists(dest):
            continue
        if _is_symlink(dest) and recorded_src and os.readlink(dest) != recorded_src:
            continue
        orphans.append(dest)
    return orphans


def _check_orphaned_links(
    ctx: Context,
    links: Sequence[tuple[Path, Path, str, bool]],
    findings: dict[str, list[str]],
) -> None:
    """Add recorded symlinks that links.toml no longer produces."""
    for dest in _find_orphaned_links(ctx, links):
        if _is_symlink(dest):
            detail = f"still symlinked → {_link_target(dest)}"
        else:
            detail = "still present as a real file"
        findings[CHECK_BUCKET_ORPHANED].append(
            f"{ctx.display(dest)} — recorded by a past install run, but no "
            f"links.toml entry produces it anymore; {detail}"
        )


def _dir_applies(
    dir_spec: ManagedDirSpec, specs: Sequence[LinkSpec], ctx: Context
) -> bool:
    """Return whether a declared directory is in scope for this run.

    A declared directory inherits its harness, platform, WSL, and profile
    scoping from the ``[[link]]`` rows whose destinations fall inside it,
    rather than carrying gating fields of its own. Reusing
    :func:`link_applies` picks up all four for free. A directory no row targets
    is audited unconditionally, since there is no evidence to gate on.
    """
    directory = expand_dest(dir_spec.dest, ctx.home)
    related = [
        spec
        for spec in specs
        if expand_dest(spec.dest, ctx.home).is_relative_to(directory)
    ]
    if not related:
        return True
    return any(link_applies(spec, ctx) for spec in related)


def _check_unmanaged_files(
    ctx: Context,
    specs: Sequence[LinkSpec],
    links: Sequence[tuple[Path, Path, str, bool]],
    managed_dirs: Sequence[ManagedDirSpec],
    findings: dict[str, list[str]],
) -> int:
    """Report foreign entries in directories ``links.toml`` owns exclusively.

    Nothing else catches these: the repo-to-links.toml parity tests check both
    directions of the mapping yet cannot see a file that exists only on the
    installed side. A ``<name>.bak`` beside a managed destination is the
    original the installer moved aside, so it is expected, not foreign.

    Args:
        specs: Parsed ``[[link]]`` rows, for :func:`_dir_applies`.
        links: Every gathered triple, applicable or not — a gated row's
            destination is still ours, so it must never read as foreign.
        managed_dirs: Parsed ``[[managed_dir]]`` rows.
        findings: Bucket map to append into.

    Returns:
        How many declared directories were actually audited.
    """
    audited = 0
    for dir_spec in managed_dirs:
        directory = expand_dest(dir_spec.dest, ctx.home)
        if not directory.is_dir():
            continue
        if not _dir_applies(dir_spec, specs, ctx):
            continue
        audited += 1
        managed = {
            dest
            for _src, dest, _rel, _applicable in links
            if dest.is_relative_to(directory)
        }
        try:
            entries = sorted(os.listdir(directory))
        except OSError as exc:
            findings[CHECK_BUCKET_UNMANAGED].append(
                f"{ctx.display(directory)} — declared exclusive, but unreadable "
                f"({exc.strerror or exc}), so it could not be audited"
            )
            continue
        for name in entries:
            path = directory / name
            if path in managed:
                continue
            if (
                name.endswith(".bak")
                and directory / name.removesuffix(".bak") in managed
            ):
                continue
            if any(fnmatch.fnmatch(name, pat) for pat in dir_spec.ignore):
                continue
            # Hidden files are skipped: macOS drops .DS_Store into any directory
            # the user merely opens in Finder.
            if name.startswith(".") or name.endswith(_JUNK_SUFFIXES):
                continue
            if path.is_dir() and not _is_symlink(path):
                continue
            findings[CHECK_BUCKET_UNMANAGED].append(
                f"{ctx.display(path)} — {dir_spec.dest} is declared exclusive "
                "to dotfiles, but no links.toml entry produces it"
            )
    return audited


def _cleanup_orphaned_links(
    ctx: Context, links: Sequence[tuple[Path, Path, str, bool]]
) -> None:
    """Remove every orphaned symlink this run finds, and forget it in the record.

    Runs on every plain install, not just ``--check-links``. Scoped
    strictly to the ORPHANED bucket — a broken-source, wrong-target, or
    not-a-symlink destination indicates something actually inconsistent,
    not "nothing wants this anymore," and stays human-reviewed via
    ``--check-links``. Removing an orphaned symlink only deletes the
    pointer, never real content, so this is safe to do without asking.
    """
    orphans = _find_orphaned_links(ctx, links)
    if not orphans:
        return

    if ctx.opts.dry_run:
        for dest in orphans:
            _preview(
                f"would remove orphaned symlink: {ctx.display(dest)}",
                quiet=ctx.opts.quiet,
            )
        return

    removed: list[Path] = []
    for dest in orphans:
        try:
            dest.unlink()
        except OSError:
            continue
        removed.append(dest)
        cli_common.qprint(
            PALETTE.ok(f"  removed orphaned symlink: {ctx.display(dest)}"),
            quiet=ctx.opts.quiet,
        )
        with contextlib.suppress(OSError):
            dest.parent.rmdir()

    ctx.links_record.forget(set(removed))


def do_check_links(ctx: Context) -> int:
    """Audit the live symlinks against ``links.toml`` and report, changing nothing.

    Notices what a plain re-run does not: a link whose repo-side source was
    deleted or renamed — ``symlink`` never checks
    ``src.exists()`` before creating the link, and stops visiting a
    destination the moment its links.toml entry goes away.

    Links pointing at the same file in a *different* checkout of this repo
    are reported as an informational note rather than as findings, and do
    not affect the exit code: this repo mandates worktree-first
    development, so auditing from a worktree while the machine is wired to
    the main checkout is routine, and burying the real findings under one
    line per entry would make the tool useless exactly when it is most
    likely to be reached for.

    ``unmanaged`` additionally audits every directory ``links.toml`` declares
    exclusive through a ``[[managed_dir]]`` row, reporting any file there that
    no link produces. Those rows carry no gating fields of their own: each
    directory inherits its scope from the ``[[link]]`` rows inside it, so
    widening ``--harness`` only ever brings more directories into scope and
    never reclassifies a file within one. The older justification for that not
    producing false positives — that every bucket requires a destination
    already on disk — stopped being true when this bucket arrived, since it
    reads directory contents instead.

    Returns:
        Exit status — 0 if every bucket is empty, 1 if anything was found.
    """
    # With no --harness, audit every harness's entries. Widening cannot
    # invent findings: each bucket below requires a destination that already
    # exists on disk, which an unprovisioned harness's entry never has.
    if not ctx.opts.harnesses:
        ctx = replace(ctx, opts=replace(ctx.opts, harnesses=VALID_HARNESSES))

    specs = load_links(ctx.dotfiles / "links.toml")
    managed_dirs = load_managed_dirs(ctx.dotfiles / "links.toml")
    links = gather_links(ctx, specs)
    findings, foreign = _check_applicable_links(
        ctx, links, report_uninstalled=ctx.opts.report_uninstalled
    )
    _check_orphaned_links(ctx, links, findings)
    dirs_audited = _check_unmanaged_files(ctx, specs, links, managed_dirs, findings)

    _header("==> links.toml audit (read-only)", quiet=ctx.opts.quiet)
    for root, count in sorted(foreign.items()):
        print(
            PALETTE.dim(
                f"  note: {count} link(s) point into {root} rather than this "
                f"checkout ({ctx.dotfiles}) — you are running from a worktree, "
                "so those entries were not audited. Re-run --check-links from "
                "that checkout to include them."
            )
        )

    total = sum(len(lines) for lines in findings.values())
    if not total:
        audited = len(specs) - sum(foreign.values())
        print(
            PALETTE.ok(
                f"  {audited} of {len(specs)} entries checked — every applicable "
                "link is present, correct, and backed by a file that exists."
            )
        )
        if dirs_audited:
            noun = "directory" if dirs_audited == 1 else "directories"
            print(
                PALETTE.ok(
                    f"  {dirs_audited} declared exclusive {noun} checked — "
                    "nothing foreign in any of them."
                )
            )
        return 0

    for bucket in CHECK_BUCKETS:
        lines = findings[bucket]
        if not lines:
            continue
        print(PALETTE.header(f"  {bucket} ({len(lines)}):"))
        for line in sorted(lines):
            print(PALETTE.warn(f"    {line}"))

    print(PALETTE.warn(f"⚠ {total} link problem(s) found — nothing was changed."))
    return 1


# ── entry point ───────────────────────────────────────────────────────────────


def run_install(ctx: Context, specs: Sequence[LinkSpec]) -> int:
    """Run every install step in order and return the process exit status.

    Refuses to start — before anything is mutated — if two distinct
    sources would claim the same destination (design point 3 of the
    Fidelity local-skill-fork plan): a structural inconsistency in
    links.toml itself, not a step that failed at runtime, so this is the
    one place install.py's "nothing aborts the run" rule doesn't apply —
    it never entered the run to begin with, same as a malformed
    links.toml already refuses in ``main`` before reaching here.
    """
    links = gather_links(ctx, specs)
    collision = _find_link_collision(links)
    if collision is not None:
        dest, first, second = collision
        print(
            PALETTE.error(
                f"{ctx.display(dest)} would be linked by both {first!r} and "
                f"{second!r} — rename one of them and re-run"
            ),
            file=sys.stderr,
        )
        return 2

    if ctx.links_record.error:
        ctx.reporter.skip("orphan cleanup", ctx.links_record.error)
    if ctx.opts.dry_run:
        _header(
            f"==> DRY RUN — no changes will be made. Profile: {ctx.opts.profile}",
            quiet=ctx.opts.quiet,
        )
    else:
        _header(
            f"==> Installing with profile: {ctx.opts.profile}", quiet=ctx.opts.quiet
        )

    if ctx.is_mac:
        install_mac_packages(ctx)
    elif ctx.is_linux:
        install_linux_packages(ctx)

    install_symlinks(ctx, links)
    _cleanup_orphaned_links(ctx, links)
    vscode_drift = seed_vscode_settings(ctx)

    if ctx.is_mac:
        import_rectangle_prefs(ctx)
        set_caps_lock_to_escape(ctx)
        load_watchcommit_agent(ctx)
    enable_managed_services(ctx)
    install_global_git_hooks_path(ctx)

    install_vim_plug(ctx)
    bootstrap_neovim(ctx)
    write_profile_marker(ctx)

    try:
        ctx.links_record.save()
    except OSError as exc:
        ctx.reporter.skip(
            "links record", f"could not write {ctx.links_record.path}: {exc}"
        )

    print_summary(ctx, vscode_drift)
    return 1 if ctx.reporter.skipped else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, then audit links or install.

    Returns:
        Process exit status: 0 clean, 1 something was skipped (or, under
        ``--check-links``, something was found), 2 refused (bad arguments,
        an unreadable links.toml, or the work-profile guard).
    """
    global PALETTE
    PALETTE = Palette(color_enabled(sys.stdout))

    opts = parse_args(sys.argv[1:] if argv is None else argv)
    ctx = build_context(opts)

    if opts.check_links:
        try:
            return do_check_links(ctx)
        except (ValueError, TypeError) as exc:
            print(
                PALETTE.error(f"could not read the symlink table: {exc}"),
                file=sys.stderr,
            )
            return 2

    if work_guard_blocks(ctx):
        print(
            PALETTE.error(
                f"This machine is provisioned as WORK (marker: {ctx.profile_marker})."
            ),
            file=sys.stderr,
        )
        print(
            PALETTE.error(
                "Pass --profile=work, or --force to provision as personal anyway."
            ),
            file=sys.stderr,
        )
        return 2

    try:
        specs = load_links(ctx.dotfiles / "links.toml")
    except (ValueError, TypeError) as exc:
        print(
            PALETTE.error(f"could not read the symlink table: {exc}"), file=sys.stderr
        )
        return 2

    return run_install(ctx, specs)


if __name__ == "__main__":
    raise SystemExit(main())
