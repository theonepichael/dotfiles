#!/usr/bin/env python3
"""Tests for ../../scripts/watchcommit.py. Run with: python3 test_watchcommit.py

Uses real temporary git repos rather than mocking subprocess — watchcommit's
whole job is orchestrating git, so a scenario test against real repos catches
what a mocked unit test would miss (e.g. actual rebase/conflict behavior).
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import watchcommit  # noqa: E402

pytestmark = pytest.mark.allow_real_subprocess


def sh(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True)


def init_repo(path: Path) -> None:
    path.mkdir(parents=True)
    sh(path, "git", "init", "-q", "-b", "main")
    sh(path, "git", "config", "user.email", "test@test.com")
    sh(path, "git", "config", "user.name", "test")


class WatchcommitRebaseTestCase(unittest.TestCase):
    """Simulates two machines running watchcommit against the same remote —
    the race that used to leave a commit silently stuck forever."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="wc-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

        # push()/commit_and_push() write activity state — keep it inside the
        # temp dir so tests never touch the real machine's
        # ~/.local/state/watchcommit/last-activity.json.
        state_dir = self.tmp / "state"
        self.enterContext(patch.object(watchcommit, "STATE_DIR", state_dir))
        self.enterContext(
            patch.object(
                watchcommit, "ACTIVITY_STATE_FILE", state_dir / "last-activity.json"
            )
        )

        remote = self.tmp / "remote.git"
        remote.mkdir()
        sh(remote, "git", "init", "-q", "--bare", "-b", "main")

        seed = self.tmp / "seed"
        init_repo(seed)
        (seed / "shared.txt").write_text("line1\n")
        (seed / "a-only.txt").write_text("a\n")
        (seed / "b-only.txt").write_text("b\n")
        sh(seed, "git", "add", "-A")
        sh(seed, "git", "commit", "-q", "-m", "seed")
        sh(seed, "git", "remote", "add", "origin", str(remote))
        sh(seed, "git", "push", "-q", "-u", "origin", "main")

        self.repo_a = self.tmp / "machine-a"
        self.repo_b = self.tmp / "machine-b"
        sh(self.tmp, "git", "clone", "-q", str(remote), str(self.repo_a))
        sh(self.tmp, "git", "clone", "-q", str(remote), str(self.repo_b))
        for r in (self.repo_a, self.repo_b):
            sh(r, "git", "config", "user.email", "test@test.com")
            sh(r, "git", "config", "user.name", "test")

    def ahead_behind(self, repo: Path) -> str:
        return sh(
            repo, "git", "rev-list", "--left-right", "--count", "origin/main...HEAD"
        ).stdout.strip()

    def test_nonconflicting_divergence_resolves(self) -> None:
        (self.repo_a / "a-only.txt").write_text("a-changed\n")
        watchcommit.commit_and_push(self.repo_a, "chore: a-only edit")

        (self.repo_b / "b-only.txt").write_text("b-changed\n")
        watchcommit.commit_and_push(self.repo_b, "chore: b-only edit")

        self.assertEqual(self.ahead_behind(self.repo_b), "0\t0")
        remote_log = sh(self.repo_b, "git", "log", "origin/main", "--oneline").stdout
        self.assertIn("a-only edit", remote_log)
        self.assertIn("b-only edit", remote_log)

    def test_stuck_unpushed_commit_gets_retried(self) -> None:
        # Reproduces the exact bug: B has a local commit + clean working
        # tree (has_changes() False), so the old loop would never look at
        # it again. has_unpushed_commits() exists precisely for this state.
        (self.repo_a / "a-only.txt").write_text("a-changed\n")
        watchcommit.commit_and_push(self.repo_a, "chore: a-only edit")

        (self.repo_b / "b-only.txt").write_text("b-changed\n")
        sh(self.repo_b, "git", "add", "-A")
        sh(self.repo_b, "git", "commit", "-q", "-m", "chore: b-only edit")

        self.assertTrue(watchcommit.has_unpushed_commits(self.repo_b))
        self.assertFalse(watchcommit.has_changes(self.repo_b))

        watchcommit.push(self.repo_b, "retried stuck commit", trigger="retry")
        self.assertEqual(self.ahead_behind(self.repo_b), "0\t0")

    def test_real_conflict_aborts_without_data_loss(self) -> None:
        (self.repo_a / "shared.txt").write_text("line1\nA's version\n")
        watchcommit.commit_and_push(self.repo_a, "chore: shared edit from A")

        (self.repo_b / "shared.txt").write_text("line1\nB's CONFLICTING version\n")
        watchcommit.commit_and_push(self.repo_b, "chore: shared edit from B")

        rebase_in_progress = (self.repo_b / ".git" / "rebase-merge").exists() or (
            self.repo_b / ".git" / "rebase-apply"
        ).exists()
        self.assertFalse(
            rebase_in_progress, "rebase --abort should leave no rebase state behind"
        )

        local_log = sh(self.repo_b, "git", "log", "--oneline", "-1").stdout
        self.assertIn(
            "shared edit from B",
            local_log,
            "B's commit must survive locally, not be lost",
        )

        remote_log = sh(
            self.repo_b, "git", "log", "origin/main", "--oneline", "-1"
        ).stdout
        self.assertNotIn(
            "shared edit from B",
            remote_log,
            "B's conflicting commit must not force-land on remote",
        )
        self.assertIn("shared edit from A", remote_log)


class WatchcommitActivityStateTestCase(unittest.TestCase):
    """Covers the last-activity.json bookkeeping added so a session (or
    wc-status) can tell daemon-driven git state changes from manual ones."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="wc-activity-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

        state_dir = self.tmp / "state"
        self.activity_file = state_dir / "last-activity.json"
        self.enterContext(patch.object(watchcommit, "STATE_DIR", state_dir))
        self.enterContext(
            patch.object(watchcommit, "ACTIVITY_STATE_FILE", self.activity_file)
        )

        remote = self.tmp / "remote.git"
        remote.mkdir()
        sh(remote, "git", "init", "-q", "--bare", "-b", "main")

        seed = self.tmp / "seed"
        init_repo(seed)
        (seed / "seed.txt").write_text("seed\n")
        sh(seed, "git", "add", "-A")
        sh(seed, "git", "commit", "-q", "-m", "seed")
        sh(seed, "git", "remote", "add", "origin", str(remote))
        sh(seed, "git", "push", "-q", "-u", "origin", "main")

        self.repo = self.tmp / "local"
        sh(self.tmp, "git", "clone", "-q", str(remote), str(self.repo))
        sh(self.repo, "git", "config", "user.email", "test@test.com")
        sh(self.repo, "git", "config", "user.name", "test")

        self.other = self.tmp / "other"
        sh(self.tmp, "git", "clone", "-q", str(remote), str(self.other))
        sh(self.other, "git", "config", "user.email", "other@test.com")
        sh(self.other, "git", "config", "user.name", "other")

    def _activity(self) -> dict:
        return json.loads(self.activity_file.read_text())

    def test_commit_and_push_records_commit_and_push(self) -> None:
        (self.repo / "new.txt").write_text("hi\n")
        watchcommit.commit_and_push(self.repo, "chore: add new.txt")

        head_sha = sh(self.repo, "git", "rev-parse", "HEAD").stdout.strip()
        data = self._activity()
        self.assertEqual(data["last_commit"]["sha"], head_sha)
        self.assertEqual(data["last_commit"]["message"], "chore: add new.txt")
        self.assertEqual(data["last_push"]["sha"], head_sha)
        self.assertEqual(data["last_push"]["trigger"], "commit")

    def test_retried_push_records_retry_trigger(self) -> None:
        (self.repo / "new.txt").write_text("hi\n")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "chore: add new.txt")
        # simulate a prior tick that committed but failed to push: no
        # activity state should exist yet, since we bypassed push() above.
        self.assertFalse(self.activity_file.exists())

        watchcommit.push(
            self.repo, "pushed previously-stuck commit(s)", trigger="retry"
        )

        head_sha = sh(self.repo, "git", "rev-parse", "HEAD").stdout.strip()
        data = self._activity()
        self.assertEqual(data["last_push"]["sha"], head_sha)
        self.assertEqual(data["last_push"]["trigger"], "retry")

    def test_pull_ff_only_records_when_head_moves(self) -> None:
        (self.other / "from-other.txt").write_text("hi\n")
        sh(self.other, "git", "add", "-A")
        sh(self.other, "git", "commit", "-q", "-m", "commit from another machine")
        sh(self.other, "git", "push", "-q")

        before_sha = sh(self.repo, "git", "rev-parse", "HEAD").stdout.strip()
        self.assertTrue(watchcommit.pull_ff_only(self.repo))
        after_sha = sh(self.repo, "git", "rev-parse", "HEAD").stdout.strip()

        self.assertNotEqual(before_sha, after_sha)
        data = self._activity()
        self.assertEqual(data["last_pull"]["from_sha"], before_sha)
        self.assertEqual(data["last_pull"]["to_sha"], after_sha)

    def test_pull_ff_only_reports_a_failed_pull(self) -> None:
        sh(self.repo, "git", "remote", "set-url", "origin", str(self.tmp / "gone"))
        self.assertFalse(watchcommit.pull_ff_only(self.repo))

    def test_pull_ff_only_noop_does_not_record(self) -> None:
        self.assertTrue(watchcommit.pull_ff_only(self.repo))
        self.assertFalse(
            self.activity_file.exists(),
            "a no-op pull (nothing new on remote) must not write activity state",
        )


class AgentDetectionTestCase(unittest.TestCase):
    """Unit tests for agent_active() against a fake /proc layout in tmpdir.
    Redirects watchcommit.PROC_DIR and os.getpid via patch."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="wc-proc-"))
        self.fake_proc = self.tmp / "proc"
        self.fake_proc.mkdir()
        self.repo = self.tmp / "repo"
        init_repo(self.repo)
        (self.repo / "seed.txt").write_text("seed\n")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "seed")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _fake_pid(
        self, pid: int, *, cwd: Path, comm: str, environ: bytes = b""
    ) -> None:
        d = self.fake_proc / str(pid)
        d.mkdir()
        # /proc/[pid]/cwd is a symlink — emulate so .resolve() works
        (d / "cwd").symlink_to(cwd)
        (d / "comm").write_text(comm)
        (d / "environ").write_bytes(environ)

    def test_cwd_inside_repo_name_match_detected(self) -> None:
        self._fake_pid(1234, cwd=self.repo, comm="claude")
        with (
            patch.object(watchcommit, "PROC_DIR", self.fake_proc),
            patch("os.getpid", return_value=1),
        ):
            agents = watchcommit.agent_active(self.repo)
        self.assertEqual([a.pid for a in agents], [1234])
        self.assertEqual(agents[0].name, "claude")
        self.assertEqual(agents[0].via, "name")

    def test_cwd_outside_repo_not_detected(self) -> None:
        self._fake_pid(1234, cwd=Path("/tmp"), comm="claude")
        with (
            patch.object(watchcommit, "PROC_DIR", self.fake_proc),
            patch("os.getpid", return_value=1),
        ):
            self.assertEqual(watchcommit.agent_active(self.repo), [])

    def test_env_marker_detected_when_name_not_in_list(self) -> None:
        env = b"WATCHCOMMIT_AGENT=1\x00HOME=/tmp\x00"
        # comm is not in default list
        self._fake_pid(5678, cwd=self.repo, comm="non-agent-name", environ=env)
        with (
            patch.object(watchcommit, "PROC_DIR", self.fake_proc),
            patch("os.getpid", return_value=1),
        ):
            agents = watchcommit.agent_active(self.repo)
        self.assertEqual([a.pid for a in agents], [5678])
        self.assertEqual(agents[0].via, "marker")

    def test_env_marker_exact_match_no_substring_false_positive(self) -> None:
        # WATCHCOMMIT_AGENT=0 must NOT match — exact val comparison
        env = b"WATCHCOMMIT_AGENT=0\x00"
        self._fake_pid(5678, cwd=self.repo, comm="non-agent-name", environ=env)
        with (
            patch.object(watchcommit, "PROC_DIR", self.fake_proc),
            patch("os.getpid", return_value=1),
        ):
            self.assertEqual(watchcommit.agent_active(self.repo), [])

    def test_own_pid_excluded(self) -> None:
        self._fake_pid(9999, cwd=self.repo, comm="claude")
        with (
            patch.object(watchcommit, "PROC_DIR", self.fake_proc),
            patch("os.getpid", return_value=9999),
        ):
            self.assertEqual(watchcommit.agent_active(self.repo), [])

    def test_watchcommit_ignore_agents_env_suppresses(self) -> None:
        self._fake_pid(1234, cwd=self.repo, comm="claude")
        with (
            patch.object(watchcommit, "PROC_DIR", self.fake_proc),
            patch("os.getpid", return_value=1),
            patch.dict(os.environ, {"WATCHCOMMIT_IGNORE_AGENTS": "1"}, clear=False),
        ):
            self.assertEqual(watchcommit.agent_active(self.repo), [])

    def test_agent_names_env_extends_default_list(self) -> None:
        # 'foo' is not in the default list
        self._fake_pid(1234, cwd=self.repo, comm="foo")
        with (
            patch.object(watchcommit, "PROC_DIR", self.fake_proc),
            patch("os.getpid", return_value=1),
            patch.dict(os.environ, {"WATCHCOMMIT_AGENT_NAMES": "foo,bar"}, clear=False),
        ):
            agents = watchcommit.agent_active(self.repo)
        self.assertEqual([a.pid for a in agents], [1234])

    def test_comm_truncation_15_chars(self) -> None:
        # Linux /proc/[pid]/comm stores at most COMM_MAX=15 chars. A
        # registered agent name of length 20 should match by prefix.
        long_name = "supercalafragilistic"
        self._fake_pid(1234, cwd=self.repo, comm=long_name[:15])
        with (
            patch.object(watchcommit, "PROC_DIR", self.fake_proc),
            patch("os.getpid", return_value=1),
            patch.dict(os.environ, {"WATCHCOMMIT_AGENT_NAMES": long_name}, clear=False),
        ):
            agents = watchcommit.agent_active(self.repo)
        self.assertEqual([a.pid for a in agents], [1234])
        self.assertEqual(agents[0].name, long_name)

    def test_proc_read_permission_error_fail_safe(self) -> None:
        # broken cwd symlink — .resolve() raises (or returns the literal),
        # walker should skip not crash
        d = self.fake_proc / "7777"
        d.mkdir()
        (d / "cwd").symlink_to("/nonexistent-target-forbidden")
        (d / "comm").write_text("claude")
        # also add a well-formed agent proc to confirm walker continued past
        self._fake_pid(1234, cwd=self.repo, comm="claude")
        with (
            patch.object(watchcommit, "PROC_DIR", self.fake_proc),
            patch("os.getpid", return_value=1),
        ):
            agents = watchcommit.agent_active(self.repo)
        pids = {a.pid for a in agents}
        self.assertIn(1234, pids)
        self.assertNotIn(7777, pids)

    def test_non_linux_no_proc_returns_empty(self) -> None:
        # point PROC_DIR at a path that doesn't exist
        with patch.object(watchcommit, "PROC_DIR", Path("/no/such/proc")):
            self.assertEqual(watchcommit.agent_active(self.repo), [])


class AgentDetectionIntegrationTestCase(unittest.TestCase):
    """Spawns a real subprocess with the WATCHCOMMIT_AGENT=1 env marker so
    agent_active() sees it via the live /proc. Real claude/opencode sessions
    on the host would also legitimately be detected — that's correct behavior,
    so each test filters the returned list down to its own spawned pid."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="wc-int-"))
        self.repo = self.tmp / "repo"
        init_repo(self.repo)
        (self.repo / "seed.txt").write_text("seed\n")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "seed")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.children: list[subprocess.Popen] = []

    def tearDown(self) -> None:
        for p in self.children:
            p.terminate()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()

    def test_real_subprocess_env_marker_detected(self) -> None:
        env = {**os.environ, "WATCHCOMMIT_AGENT": "1"}
        proc = subprocess.Popen(
            ["python3", "-c", "import time; time.sleep(30)"],
            cwd=str(self.repo),
            env=env,
        )
        self.children.append(proc)
        agents = watchcommit.agent_active(self.repo)
        ours = [a for a in agents if a.pid == proc.pid]
        self.assertTrue(ours, f"spawned proc {proc.pid} not detected: {agents}")
        self.assertEqual(ours[0].via, "marker")

    def test_real_subprocess_without_marker_not_detected(self) -> None:
        # plain python3 in repo, no marker, name not in list → not detected
        env = {k: v for k, v in os.environ.items() if k != "WATCHCOMMIT_AGENT"}
        proc = subprocess.Popen(
            ["python3", "-c", "import time; time.sleep(30)"],
            cwd=str(self.repo),
            env=env,
        )
        self.children.append(proc)
        agents = watchcommit.agent_active(self.repo)
        ours = [a for a in agents if a.pid == proc.pid]
        self.assertEqual(
            ours, [], "non-agent python3 subprocess must not trigger detection"
        )


class MessageGenerationTestCase(unittest.TestCase):
    """generate_message's diagnostics and message_for_diff's fallback path:
    a claude CLI failure (quota exhausted, outage, timeout) must be visible
    in the log with its actual reason, and must degrade to a clearly-marked
    checkpoint message rather than stalling the loss-protection pipeline."""

    def test_error_includes_stdout_detail(self) -> None:
        # The claude CLI prints some failures (rate-limit notices) to stdout
        # and exits 1 — reporting stderr alone logged an empty
        # "claude CLI failed:" with no clue why.
        fake = subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout="You've hit your weekly limit · resets 2am",
            stderr="",
        )
        with (
            patch.object(watchcommit.subprocess, "run", return_value=fake),
            self.assertRaises(RuntimeError) as ctx,
        ):
            watchcommit.generate_message("diff")
        self.assertIn("weekly limit", str(ctx.exception))

    def test_message_for_diff_passes_claude_message_through(self) -> None:
        with patch.object(watchcommit, "generate_message", return_value="feat: x"):
            self.assertEqual(watchcommit.message_for_diff("diff"), "feat: x")

    def test_message_for_diff_falls_back_when_claude_fails(self) -> None:
        with patch.object(
            watchcommit, "generate_message", side_effect=RuntimeError("quota")
        ):
            self.assertEqual(
                watchcommit.message_for_diff("diff"), watchcommit.FALLBACK_MESSAGE
            )


class BackoffDelayTestCase(unittest.TestCase):
    """backoff_delay() doubles per consecutive failure and caps, so a
    persistently-refused cycle costs one attempt per cap-interval instead of
    full subprocess churn every tick."""

    def test_doubles_then_caps(self) -> None:
        self.assertEqual(watchcommit.backoff_delay(1), watchcommit.POLL_INTERVAL)
        self.assertEqual(watchcommit.backoff_delay(2), watchcommit.POLL_INTERVAL * 2)
        self.assertEqual(watchcommit.backoff_delay(4), watchcommit.POLL_INTERVAL * 8)
        self.assertEqual(watchcommit.backoff_delay(5), watchcommit.MAX_BACKOFF_SECONDS)
        self.assertEqual(watchcommit.backoff_delay(50), watchcommit.MAX_BACKOFF_SECONDS)


class CommitFailureSignalTestCase(unittest.TestCase):
    """commit_and_push()/push() report success to the caller, so main()'s
    backoff can see a commit that a pre-commit hook will keep refusing
    forever — the state the no-commit-on-main guard puts a pre-exemption
    daemon in on every single tick."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="wc-commitsig-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        state_dir = self.tmp / "state"
        self.enterContext(patch.object(watchcommit, "STATE_DIR", state_dir))
        self.enterContext(
            patch.object(
                watchcommit, "ACTIVITY_STATE_FILE", state_dir / "last-activity.json"
            )
        )

    def _repo(self, hook_script: str | None) -> Path:
        repo = self.tmp / f"repo-{abs(hash(hook_script)) % 10000}"
        init_repo(repo)
        (repo / "seed.txt").write_text("seed\n")
        sh(repo, "git", "add", "-A")
        sh(repo, "git", "commit", "-q", "-m", "seed")
        if hook_script is not None:
            hooks = self.tmp / f"hooks-{abs(hash(hook_script)) % 10000}"
            hooks.mkdir()
            (hooks / "pre-commit").write_text(hook_script)
            (hooks / "pre-commit").chmod(0o755)
            sh(repo, "git", "config", "core.hooksPath", str(hooks))
        return repo

    def test_hook_blocked_commit_reports_failure(self) -> None:
        # Stand-in for any refusing pre-commit hook — the no-commit-on-main
        # guard is the real-world instance.
        repo = self._repo("#!/bin/sh\necho 'blocked' >&2\nexit 1\n")
        (repo / "change.txt").write_text("change\n")
        self.assertFalse(watchcommit.commit_and_push(repo, "chore: change"))
        # The staged change is still there for a future attempt — not lost.
        self.assertTrue(sh(repo, "git", "diff", "--cached", "--quiet").returncode != 0)

    def test_successful_commit_reports_success(self) -> None:
        remote = self.tmp / "remote.git"
        remote.mkdir()
        sh(remote, "git", "init", "-q", "--bare", "-b", "main")
        repo = self._repo(None)
        sh(repo, "git", "remote", "add", "origin", str(remote))
        sh(repo, "git", "push", "-q", "-u", "origin", "main")

        (repo / "new.txt").write_text("hi\n")
        self.assertTrue(watchcommit.commit_and_push(repo, "chore: add new.txt"))

    def test_nothing_staged_is_success_not_failure(self) -> None:
        # Only a gitignored file changed: add -A stages nothing. That's a
        # no-op, not a failure — it must not trip the backoff.
        repo = self._repo(None)
        (repo / ".gitignore").write_text("ignored.txt\n")
        sh(repo, "git", "add", "-A")
        sh(repo, "git", "commit", "-q", "-m", "gitignore")
        (repo / "ignored.txt").write_text("not staged\n")
        self.assertTrue(watchcommit.commit_and_push(repo, "chore: noop"))


class GuardActiveTestCase(unittest.TestCase):
    """Unit tests for guard_active()/is_paused() — the wc-guard side of the
    watchcommit-can-auto-commit-mid-edit fix. wc-guard itself never touches
    PAUSE_FILE; watchcommit is the one that ORs the two signals together."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="wc-guard-active-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # matches wc-guard's own resolution rule ($XDG_STATE_HOME/watchcommit)
        # so the real-subprocess test below and Python-side patches agree.
        self.xdg_state_home = self.tmp
        state_dir = self.tmp / "watchcommit"
        self.pause_file = state_dir / "paused"
        self.guard_pid_dir = state_dir / "guard-pids"
        self.enterContext(patch.object(watchcommit, "STATE_DIR", state_dir))
        self.enterContext(patch.object(watchcommit, "PAUSE_FILE", self.pause_file))
        self.enterContext(
            patch.object(watchcommit, "GUARD_PID_DIR", self.guard_pid_dir)
        )

    def _own_start_time(self) -> str:
        return Path(f"/proc/{os.getpid()}/stat").read_text().split()[21]

    def test_no_state_not_paused(self) -> None:
        self.assertFalse(watchcommit.guard_active())
        self.assertFalse(watchcommit.is_paused())

    def test_live_process_with_matching_start_time_is_active(self) -> None:
        self.guard_pid_dir.mkdir(parents=True)
        (self.guard_pid_dir / str(os.getpid())).write_text(self._own_start_time())
        self.assertTrue(watchcommit.guard_active())
        self.assertTrue(watchcommit.is_paused())

    def test_mismatched_start_time_not_active(self) -> None:
        # simulates PID reuse: this PID is alive, but the recorded
        # start-time doesn't match — must not be treated as our guard.
        self.guard_pid_dir.mkdir(parents=True)
        (self.guard_pid_dir / str(os.getpid())).write_text("999999999")
        self.assertFalse(watchcommit.guard_active())

    def test_dead_pid_not_active(self) -> None:
        # a PID that certainly doesn't exist right now.
        self.guard_pid_dir.mkdir(parents=True)
        (self.guard_pid_dir / "999999").write_text("123")
        self.assertFalse(watchcommit.guard_active())

    def test_pause_file_alone_is_paused(self) -> None:
        self.pause_file.parent.mkdir(parents=True, exist_ok=True)
        self.pause_file.touch()
        self.assertFalse(watchcommit.guard_active())
        self.assertTrue(watchcommit.is_paused())

    def test_real_wc_guard_subprocess_marks_active(self) -> None:
        wc_guard = Path(__file__).parent / "wc-guard"
        env = {**os.environ, "XDG_STATE_HOME": str(self.xdg_state_home)}
        proc = subprocess.Popen([str(wc_guard), "sleep", "5"], env=env)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        try:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not watchcommit.guard_active():
                time.sleep(0.05)
            self.assertTrue(watchcommit.guard_active(), "guard never registered")
        finally:
            proc.kill()
            proc.wait(timeout=2)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and watchcommit.guard_active():
            time.sleep(0.05)
        self.assertFalse(
            watchcommit.guard_active(), "guard_active stayed True after kill"
        )


HOOK = "scripts/watchcommit-pre-tick"


class PreTickHookTestCase(unittest.TestCase):
    """run_pre_tick_hook(): optional, repo-provided, never fails a cycle."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="wc-hook-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        (self.repo / "scripts").mkdir(parents=True)

    def _hook(self, body: str, *, executable: bool = True) -> None:
        hook = self.repo / HOOK
        hook.write_text(f"#!/bin/sh\n{body}\n")
        if executable:
            hook.chmod(0o755)

    def _run(self) -> str:
        err = io.StringIO()
        with patch("sys.stderr", err):
            watchcommit.run_pre_tick_hook(self.repo)
        return err.getvalue()

    def test_absent_hook_is_a_silent_no_op(self) -> None:
        self.assertEqual(self._run(), "")

    def test_non_executable_hook_is_skipped(self) -> None:
        self._hook("touch ran", executable=False)
        self._run()
        self.assertFalse((self.repo / "ran").exists())

    def test_hook_runs_in_the_repo(self) -> None:
        self._hook("touch ran")
        self._run()
        self.assertTrue((self.repo / "ran").exists())

    def test_hook_output_is_echoed_with_a_prefix(self) -> None:
        self._hook("echo composed")
        self.assertIn("[watchcommit] pre-tick: composed", self._run())

    def test_failing_hook_is_logged_and_swallowed(self) -> None:
        self._hook("echo boom >&2; exit 7")
        out = self._run()
        self.assertIn("boom", out)
        self.assertIn("exited 7", out)

    def test_timed_out_hook_and_its_children_are_killed(self) -> None:
        # A grandchild that would write after the timeout must die with the
        # hook, or it could keep writing after watchcommit moved on.
        self._hook("(sleep 1; touch late) & sleep 30")
        with patch.object(watchcommit, "PRE_TICK_TIMEOUT", 0.3):
            out = self._run()
        self.assertIn("timed out", out)
        time.sleep(1.5)
        self.assertFalse((self.repo / "late").exists())


class TickTestCase(unittest.TestCase):
    """Which branch of a tick runs the pre-tick hook."""

    def setUp(self) -> None:
        self.repo = Path("/nonexistent-repo")
        self.calls: list[str] = []
        self.state = {
            "paused": False,
            "agents": [],
            "changes": False,
            "unpushed": False,
            "pull_ok": True,
        }
        for name, fn in (
            ("is_paused", lambda: self.state["paused"]),
            ("agent_active", lambda repo: self.state["agents"]),
            ("has_changes", lambda repo: self.state["changes"]),
            ("has_unpushed_commits", lambda repo: self.state["unpushed"]),
            ("pull_ff_only", self._pull),
            ("run_pre_tick_hook", lambda repo: self.calls.append("hook")),
            ("build_diff", lambda repo: "diff"),
            ("message_for_diff", lambda diff: "msg"),
            ("commit_and_push", lambda repo, msg: self.calls.append("commit") or True),
            ("push", lambda *a, **k: self.calls.append("push") or True),
            ("_write_agent_state", lambda agents: None),
            ("_clear_agent_state", lambda: None),
        ):
            self.enterContext(patch.object(watchcommit, name, fn))

    def _pull(self, repo: Path) -> bool:
        self.calls.append("pull")
        return bool(self.state["pull_ok"])

    def _tick(self) -> bool:
        with patch("sys.stderr", io.StringIO()):
            return watchcommit.tick(self.repo)

    def test_clean_in_sync_tick_pulls_then_runs_the_hook(self) -> None:
        self.assertTrue(self._tick())
        self.assertEqual(self.calls, ["pull", "hook"])

    def test_failed_pull_skips_the_hook_without_failing_the_tick(self) -> None:
        self.state["pull_ok"] = False
        self.assertTrue(self._tick())
        self.assertEqual(self.calls, ["pull"])

    def test_no_hook_when_paused_agent_active_dirty_or_unpushed(self) -> None:
        for key, value in (
            ("paused", True),
            ("agents", [watchcommit.AgentProc(1, "claude", "name")]),
            ("changes", True),
            ("unpushed", True),
        ):
            with self.subTest(key=key):
                self.calls.clear()
                saved = self.state[key]
                self.state[key] = value
                self._tick()
                self.state[key] = saved
                self.assertNotIn("hook", self.calls)


class _StopLoop(Exception):
    """Raised from a patched sleep/execv to end main()'s infinite loop."""


class SelfUpdateTestCase(unittest.TestCase):
    """main() re-executes itself once its own script changes on disk, so a
    pull that updates watchcommit takes effect without a manual restart. A
    long-running daemon used to keep its startup code for months — on one
    machine it kept a commit-blocking bug fixed upstream, never committed,
    and so never reached the pull that would have delivered the fix."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="wc-self-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.script = self.tmp / "watchcommit.py"
        self.script.write_text("VERSION = 1\n")
        self.repo = self.tmp / "repo"
        (self.repo / ".git").mkdir(parents=True)
        self.execv_calls: list[tuple[str, list[str]]] = []

        self.enterContext(patch.object(watchcommit, "SCRIPT_PATH", self.script))
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.object(sys, "argv", ["watchcommit", str(self.repo)]))
        self.enterContext(patch("sys.stdout", io.StringIO()))
        self.stderr = self.enterContext(patch("sys.stderr", io.StringIO()))
        self.enterContext(patch.object(watchcommit.os, "execv", self._execv))
        self.enterContext(
            patch.object(watchcommit.time, "sleep", side_effect=_StopLoop)
        )

    def _execv(self, path: str, argv: list[str]) -> None:
        self.execv_calls.append((path, argv))
        raise _StopLoop

    def _run_main_with_tick(self, new_source: str | None) -> None:
        def tick(repo: Path) -> bool:
            if new_source is not None:
                self.script.write_text(new_source)
            return True

        with patch.object(watchcommit, "tick", tick), self.assertRaises(_StopLoop):
            watchcommit.main()

    def test_changed_script_reexecs_with_same_argv(self) -> None:
        self._run_main_with_tick("VERSION = 2\n")
        self.assertEqual(
            self.execv_calls,
            [(sys.executable, [sys.executable, str(self.script), str(self.repo)])],
        )

    def test_unchanged_script_keeps_running(self) -> None:
        self._run_main_with_tick(None)
        self.assertEqual(self.execv_calls, [])

    def test_uncompilable_update_is_refused_and_logged(self) -> None:
        self._run_main_with_tick("def broken(:\n")
        self.assertEqual(self.execv_calls, [])
        self.assertIn("does not compile", self.stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
