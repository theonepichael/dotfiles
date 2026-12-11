"""Guards the dotfiles/agent-toolkit live-symlink ownership boundary.

agent-toolkit's installer provisions every agent harness; dotfiles links
none. The two installers must therefore never declare the same destination:
both run on the same machine, in either order, and whichever runs second
would silently re-point the link the other just made. That happened on
2026-09-07, when dotfiles still declared rows for three scripts it had handed
to agent-toolkit and reclaimed them on every install, undetected until a
manual --check-links audit.
"""

import sys
import tomllib
from pathlib import Path

import pytest

import conftest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import dotfiles_cli_common as cli_common  # noqa: E402 — must follow sys.path.insert above


def _agent_toolkit_links_toml() -> Path | None:
    try:
        checkout = cli_common.agent_toolkit_checkout(home=conftest._REAL_HOME)
    except cli_common.AgentToolkitNotFoundError:
        return None
    return checkout / "links.toml"


def _dest_set(links_toml: Path) -> set[str]:
    data = tomllib.loads(links_toml.read_text())
    return {row["dest"] for row in data.get("link", [])}


def test_no_overlap_between_dotfiles_and_agent_toolkit_links():
    agent_toolkit_links = _agent_toolkit_links_toml()
    if agent_toolkit_links is None:
        pytest.skip(
            "agent-toolkit checkout not found -- set AGENT_TOOLKIT_PATH to "
            "run this cross-repo check"
        )

    overlap = _dest_set(REPO_ROOT / "links.toml") & _dest_set(agent_toolkit_links)

    assert not overlap, (
        "dotfiles and agent-toolkit both declare a live symlink destination: "
        f"{sorted(overlap)}. Whichever installer runs second silently "
        "re-points it. Drop the [[link]] row from the repo that no longer "
        "owns that destination."
    )
