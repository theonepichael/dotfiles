# AGENTS.md — scripts

<!-- Paired with CLAUDE.md symlink in the same directory -->

## Responsibilities & Boundary

The watchcommit daemon and its helpers (`watchcommit.py`, `wc-guard`,
`watchcommit_activity.py`), repo-maintenance entrypoints, and
`dotfiles_cli_common.py`, which `install.py` imports from this directory.
The daemon pieces are linked out by `links.toml`; the rest run in place.

## Hazards & Signposts

- `dotfiles_cli_common.py` is imported by `install.py` and by
  `test/test_link_ownership_boundary.py` through a `sys.path` insert of this
  directory. Moving it breaks both.
- The `test_*.py` files here are colocated standard-library `unittest`
  tests; see `test/AGENTS.md`'s "Two tiers" section.

## Local Conventions

Shell scripts must be POSIX-compliant (`#!/usr/bin/env sh`) or explicitly bash if
required. Python scripts must use the standard library only and conform to `STYLE.md`.
