"""Integration tests for githooks/pre-commit.

The hook finds agent-toolkit's no-commit-on-main lib through the global
core.hooksPath and must fail closed when it cannot: a fresh machine without
agent-toolkit must not commit to main silently. A stub lib stands in for
agent-toolkit's, so these tests need no agent-toolkit checkout; they cover the
hook's lookup and delegation, not the lib's branch logic.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
HOOK = REPO_ROOT / "githooks" / "pre-commit"

STUB_LIB = """\
refuse_if_protected_branch() {
    if [ "$(git symbolic-ref --short -q HEAD)" = main ]; then
        echo "stub: blocked on main" >&2
        return 1
    fi
    return 0
}
"""

# Real git repos under tmp_path and a real hook exec, with an isolated global
# config and HOME. Nothing outside tmp_path is touched.
pytestmark = pytest.mark.allow_real_subprocess


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir()
    return {
        **os.environ,
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def _git(
    env: dict[str, str], *args: str, cwd: Path | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True
    )


def _repo(tmp_path: Path, env: dict[str, str], branch: str) -> Path:
    repo = tmp_path / f"repo-{branch}"
    _git(env, "init", "-q", "-b", "main", str(repo))
    _git(env, "config", "user.email", "t@t", cwd=repo)
    _git(env, "config", "user.name", "t", cwd=repo)
    # The lib deliberately allows a repo's first commit, so seed one with no
    # hooks before installing the hook under test.
    (repo / "seed").write_text("seed\n")
    _git(env, "add", "seed", cwd=repo)
    _git(env, "-c", "core.hooksPath=/dev/null", "commit", "-qm", "seed", cwd=repo)
    if branch != "main":
        _git(env, "checkout", "-qb", branch, cwd=repo)
    hooks = repo / "githooks"
    hooks.mkdir()
    shutil.copy2(HOOK, hooks / "pre-commit")
    _git(env, "config", "core.hooksPath", "githooks", cwd=repo)
    (repo / "f").write_text("x\n")
    _git(env, "add", "f", cwd=repo)
    return repo


def _install_stub_lib(root: Path) -> None:
    lib = root / "lib"
    lib.mkdir(parents=True)
    (lib / "no-commit-on-main.sh").write_text(STUB_LIB)


def _commit(repo: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
    return _git(env, "commit", "-qm", "t", cwd=repo)


def test_refuses_when_global_hooks_path_is_unset(tmp_path, env):
    result = _commit(_repo(tmp_path, env, "feat"), env)
    assert result.returncode != 0
    assert "no-commit-on-main.sh not found" in result.stderr


def test_refuses_when_global_hooks_path_has_no_lib(tmp_path, env):
    (tmp_path / "elsewhere").mkdir()
    _git(env, "config", "--global", "core.hooksPath", str(tmp_path / "elsewhere"))
    result = _commit(_repo(tmp_path, env, "feat"), env)
    assert result.returncode != 0
    assert "no-commit-on-main.sh not found" in result.stderr


def test_delegates_to_the_lib_on_main_and_off_it(tmp_path, env):
    _install_stub_lib(tmp_path / "toolkit-hooks")
    _git(env, "config", "--global", "core.hooksPath", str(tmp_path / "toolkit-hooks"))

    on_main = _commit(_repo(tmp_path, env, "main"), env)
    assert on_main.returncode != 0
    assert "stub: blocked on main" in on_main.stderr

    assert _commit(_repo(tmp_path, env, "feat"), env).returncode == 0


def test_expands_a_tilde_in_the_global_hooks_path(tmp_path, env):
    _install_stub_lib(Path(env["HOME"]) / "toolkit-hooks")
    _git(env, "config", "--global", "core.hooksPath", "~/toolkit-hooks")
    assert _commit(_repo(tmp_path, env, "feat"), env).returncode == 0
