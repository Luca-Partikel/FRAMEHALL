"""Tests for tools/ci_changes.py, the change detection of the CI workflows.

The script runs exactly as the workflows run it: as a program, in a scratch
git repository, with a GitHub event payload in a file.

Run with: python3 -m unittest discover -s tools/tests -v
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, ClassVar

TOOLS_DIR = Path(__file__).resolve().parents[1]
SCRIPT = TOOLS_DIR / "ci_changes.py"
REPO_ROOT = TOOLS_DIR.parent
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
sys.path.insert(0, str(TOOLS_DIR))

import ci_changes  # noqa: E402

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}
NULL_SHA = "0" * 40


class PatternTests(unittest.TestCase):
    def test_directory_pattern_matches_everything_below_it(self) -> None:
        self.assertTrue(ci_changes.matches("core/src/framehall/app.py", "core/**"))
        self.assertTrue(ci_changes.matches("core/uv.lock", "core/**"))

    def test_directory_pattern_does_not_match_a_sibling_with_the_same_prefix(self) -> None:
        self.assertFalse(ci_changes.matches("core2/file", "core/**"))
        self.assertFalse(ci_changes.matches("core", "core/**"))

    def test_exact_path(self) -> None:
        self.assertTrue(ci_changes.matches("deploy/compose.dev.yaml", "deploy/compose.dev.yaml"))
        self.assertFalse(ci_changes.matches("deploy/compose.yaml", "deploy/compose.dev.yaml"))

    def test_other_globs_are_rejected(self) -> None:
        for pattern in ("core/*.py", "docs/**/*.md", "file?.txt"):
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                ci_changes.matches("x", pattern)


class ResultTests(unittest.TestCase):
    def run_results(
        self, needs: dict[str, dict[str, str]] | None
    ) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k != "NEEDS_JSON"}
        if needs is not None:
            env["NEEDS_JSON"] = json.dumps(needs)
        return subprocess.run(
            [sys.executable, str(SCRIPT), "results"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_success_and_skipped_pass(self) -> None:
        result = self.run_results(
            {"changes": {"result": "success"}, "checks": {"result": "skipped"}}
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_failed_or_cancelled_jobs_fail(self) -> None:
        for outcome in ("failure", "cancelled"):
            with self.subTest(outcome=outcome):
                result = self.run_results(
                    {"changes": {"result": "success"}, "checks": {"result": outcome}}
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"checks={outcome}", result.stderr)

    def test_failed_detection_fails_even_when_the_jobs_passed(self) -> None:
        result = self.run_results(
            {"changes": {"result": "failure"}, "checks": {"result": "success"}}
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("changes=failure", result.stderr)

    def test_missing_needs_is_a_usage_error(self) -> None:
        self.assertEqual(self.run_results(None).returncode, 2)


class DetectTests(unittest.TestCase):
    """``detect`` in a scratch repository whose ``origin/main`` is the base commit."""

    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp(prefix="framehall-ci-changes-"))
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.git("init", "-q", "-b", "main")
        self.write("core/app.py", "print('a')\n")
        self.write("docs/readme.md", "docs\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "base")
        self.base = self.rev("HEAD")
        # What actions/checkout with fetch-depth 0 provides.
        self.git("update-ref", "refs/remotes/origin/main", self.base)

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=self.repo,
            env={**os.environ, **GIT_ENV},
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def rev(self, ref: str) -> str:
        return self.git("rev-parse", ref).strip()

    def write(self, name: str, content: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def commit_change(self, name: str) -> str:
        self.write(name, f"changed {self.rev('HEAD')}\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", f"change {name}")
        return self.rev("HEAD")

    @staticmethod
    def push(ref: str, before: str) -> dict[str, Any]:
        return {"ref": ref, "before": before, "repository": {"default_branch": "main"}}

    @staticmethod
    def pull_request(base: str) -> dict[str, Any]:
        return {"pull_request": {"base": {"sha": base}}}

    def detect(
        self, event: str, payload: dict[str, Any] | None, *patterns: str
    ) -> tuple[int, str, str]:
        output = self.repo.parent / f"{self.repo.name}-output"
        output.unlink(missing_ok=True)
        self.addCleanup(output.unlink, missing_ok=True)
        event_file = self.repo.parent / f"{self.repo.name}-event.json"
        self.addCleanup(event_file.unlink, missing_ok=True)
        if payload is None:
            event_file.unlink(missing_ok=True)
        else:
            event_file.write_text(json.dumps(payload), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "GIT_DIR"))}
        env.update(GITHUB_EVENT_NAME=event, GITHUB_EVENT_PATH=str(event_file))
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "detect", "--output", str(output), *patterns],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        written = output.read_text(encoding="utf-8") if output.exists() else ""
        return result.returncode, result.stdout + result.stderr, written

    def assert_decision(
        self, expected: bool, event: str, payload: dict[str, Any] | None, *patterns: str
    ) -> str:
        code, log, written = self.detect(event, payload, *patterns)
        self.assertEqual(code, 0, log)
        self.assertEqual(written, f"run={'true' if expected else 'false'}\n", log)
        return log

    # Pull requests compare with their base commit.

    def test_pull_request_in_scope_runs(self) -> None:
        self.commit_change("core/app.py")
        log = self.assert_decision(True, "pull_request", self.pull_request(self.base), "core/**")
        self.assertIn("core/app.py", log)

    def test_pull_request_out_of_scope_skips(self) -> None:
        self.commit_change("docs/readme.md")
        self.assert_decision(False, "pull_request", self.pull_request(self.base), "core/**")

    def test_exact_file_in_scope_runs(self) -> None:
        self.commit_change("deploy/compose.dev.yaml")
        self.assert_decision(
            True,
            "pull_request",
            self.pull_request(self.base),
            "core/**",
            "deploy/compose.dev.yaml",
        )

    # Pushes to the default branch compare with the previous tip.

    def test_push_to_main_compares_with_the_previous_tip(self) -> None:
        core = self.commit_change("core/app.py")
        self.assert_decision(True, "push", self.push("refs/heads/main", self.base), "core/**")
        self.commit_change("docs/readme.md")
        # The core change was already checked when it was pushed.
        self.assert_decision(False, "push", self.push("refs/heads/main", core), "core/**")

    # Pushes to other branches compare with the commit where they left main,
    # so a branch push sees the same changes as the branch's pull request.

    def test_branch_push_sees_earlier_commits_of_the_branch(self) -> None:
        self.git("checkout", "-q", "-b", "feature")
        self.commit_change("core/app.py")
        before = self.rev("HEAD")
        self.commit_change("docs/readme.md")
        # Only docs changed since `before`, but the branch changes core/.
        self.assert_decision(True, "push", self.push("refs/heads/feature", before), "core/**")

    def test_branch_push_out_of_scope_skips(self) -> None:
        self.git("checkout", "-q", "-b", "feature")
        self.commit_change("docs/readme.md")
        self.assert_decision(False, "push", self.push("refs/heads/feature", NULL_SHA), "core/**")

    def test_new_branch_uses_the_fork_point_even_after_main_moved(self) -> None:
        self.git("checkout", "-q", "-b", "feature")
        self.commit_change("docs/readme.md")
        self.git("checkout", "-q", "main")
        self.git("update-ref", "refs/remotes/origin/main", self.commit_change("core/app.py"))
        self.git("checkout", "-q", "feature")
        # main's own core change is not part of the branch.
        self.assert_decision(False, "push", self.push("refs/heads/feature", NULL_SHA), "core/**")

    # Whenever the change set is uncertain, the checks run.

    def test_uncertain_cases_run(self) -> None:
        self.git("checkout", "-q", "-b", "feature")
        self.commit_change("docs/readme.md")
        cases: dict[str, tuple[str, dict[str, Any] | None]] = {
            "manual run": ("workflow_dispatch", {}),
            "scheduled run": ("schedule", {}),
            "unreadable event": ("pull_request", None),
            "pull request without base": ("pull_request", {"pull_request": {}}),
            "unknown base commit": ("pull_request", self.pull_request("1" * 40)),
            "first push to main": ("push", self.push("refs/heads/main", NULL_SHA)),
            "push without default branch": ("push", {"ref": "refs/heads/feature"}),
        }
        for label, (event, payload) in cases.items():
            with self.subTest(label):
                self.assert_decision(True, event, payload, "core/**")

    def test_base_values_that_are_not_full_commit_ids_never_reach_git(self) -> None:
        self.git("checkout", "-q", "-b", "feature")
        self.commit_change("docs/readme.md")
        written_by_git = self.repo.parent / f"{self.repo.name}-injected"
        self.addCleanup(written_by_git.unlink, missing_ok=True)
        option = f"--output={written_by_git}"
        short = self.base[:12]  # a real commit, but abbreviated
        cases: dict[str, tuple[str, dict[str, Any]]] = {
            "option as pull request base": ("pull_request", self.pull_request(option)),
            "option as previous tip of main": ("push", self.push("refs/heads/main", option)),
            "abbreviated pull request base": ("pull_request", self.pull_request(short)),
            "upper-case pull request base": ("pull_request", self.pull_request(self.base.upper())),
            "multi-line pull request base": (
                "pull_request",
                self.pull_request(f"{self.base}\n::error::injected"),
            ),
        }
        for label, (event, payload) in cases.items():
            with self.subTest(label):
                log = self.assert_decision(True, event, payload, "core/**")
                self.assertFalse(written_by_git.exists())
                self.assertNotIn("--output", log)
                self.assertNotIn("::error::", log)

    def test_branch_push_without_main_in_the_checkout_runs(self) -> None:
        self.git("checkout", "-q", "-b", "feature")
        self.commit_change("docs/readme.md")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        log = self.assert_decision(
            True, "push", self.push("refs/heads/feature", self.base), "core/**"
        )
        self.assertIn("origin/main is not available", log)

    def test_unsupported_pattern_is_a_usage_error(self) -> None:
        for payload in (self.pull_request(self.base), None):
            with self.subTest(event_readable=payload is not None):
                code, log, written = self.detect("pull_request", payload, "core/*.py")
                self.assertEqual(code, 2)
                self.assertIn("unsupported pattern", log)
                self.assertEqual(written, "")


def _jobs(text: str) -> dict[str, str]:
    """Split a workflow into its jobs (id -> text) without a YAML parser."""
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([A-Za-z0-9_-]+):\n", body, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


class WorkflowTests(unittest.TestCase):
    """The workflows use the script instead of ``paths`` filters, and each module
    workflow ends in one result job that branch protection can require."""

    MODULES: ClassVar[dict[str, str]] = {
        "ci-core": "Core result",
        "ci-studio": "Studio result",
        "ci-installer": "Installer result",
        "ci-deploy": "Deploy result",
        "ci-apple": "Apple result",
        "ci-website": "Website result",
    }

    def read(self, name: str) -> str:
        return (WORKFLOWS_DIR / f"{name}.yml").read_text("utf-8")

    def test_no_paths_filters_and_the_script_decides(self) -> None:
        for name in (*self.MODULES, "e2e"):
            with self.subTest(workflow=name):
                text = self.read(name)
                triggers = text.split("\njobs:", 1)[0]
                self.assertNotRegex(triggers, r"(?m)^\s+(paths|paths-ignore|branches-ignore):")
                self.assertIn("tools/ci_changes.py detect", text)
                self.assertIn("'tools/ci_changes.py'", text)
                self.assertIn(f"'.github/workflows/{name}.yml'", text)
                # The comparison with the fork point needs the whole history.
                self.assertIn("fetch-depth: 0", text)

    def test_every_module_workflow_has_a_result_job_over_all_jobs(self) -> None:
        for name, check in self.MODULES.items():
            with self.subTest(workflow=name):
                jobs = _jobs(self.read(name))
                self.assertIn("changes", jobs)
                self.assertIn("result", jobs)
                result = jobs["result"]
                self.assertIn(f"name: {check}\n", result)
                self.assertIn("if: always()", result)
                self.assertIn("NEEDS_JSON: ${{ toJSON(needs) }}", result)
                self.assertIn("tools/ci_changes.py results", result)
                needs = re.search(r"^    needs: \[(.*)\]$", result, flags=re.MULTILINE)
                if needs is None:
                    self.fail("the result job has no `needs: [...]` list")
                listed = {job.strip() for job in needs.group(1).split(",")}
                self.assertEqual(listed, set(jobs) - {"result"})

    def test_module_jobs_skip_only_on_a_clear_no(self) -> None:
        gate = "!cancelled() && needs.changes.outputs.run != 'false'"
        for name in self.MODULES:
            for job, text in _jobs(self.read(name)).items():
                if job in ("changes", "result"):
                    continue
                with self.subTest(workflow=name, job=job):
                    self.assertRegex(text, r"(?m)^    needs: (changes|\[changes, .*\])$")
                    self.assertIn(gate, text)

    def test_check_names_are_unique(self) -> None:
        names = list(self.MODULES.values())
        self.assertEqual(len(names), len(set(names)))
        for workflow in WORKFLOWS_DIR.glob("*.yml"):
            text = workflow.read_text("utf-8")
            for check in names:
                if workflow.stem != next(k for k, v in self.MODULES.items() if v == check):
                    self.assertNotIn(f"name: {check}\n", text, workflow.name)


if __name__ == "__main__":
    unittest.main()
