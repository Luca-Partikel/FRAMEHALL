"""Tests for tools/attribution_check.py and the git hooks that call it.

Run with: python3 -m unittest discover -s tools/tests -v
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS_DIR.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(TOOLS_DIR))

import attribution_check as ac  # noqa: E402


def _fixture_lines(name: str) -> list[str]:
    lines = FIXTURES.joinpath(name).read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line and not line.startswith("#")]


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test Developer",
        "GIT_AUTHOR_EMAIL": "dev@example.com",
        "GIT_COMMITTER_NAME": "Test Developer",
        "GIT_COMMITTER_EMAIL": "dev@example.com",
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=check
    )


class RuleTests(unittest.TestCase):
    def test_known_attribution_forms_are_rejected(self) -> None:
        for line in _fixture_lines("violations.txt"):
            rule_id, text = line.split("\t", 1)
            with self.subTest(text=text):
                found = {v.rule.rule_id for v in ac.scan_text(text, "fixture", "message")}
                self.assertIn(rule_id, found, f"expected {rule_id} for {text!r}, got {found}")
                found_file = {v.rule.rule_id for v in ac.scan_text(text, "fixture", "file")}
                self.assertIn(rule_id, found_file)

    def test_legitimate_text_is_not_rejected(self) -> None:
        for text in _fixture_lines("clean.txt"):
            with self.subTest(text=text):
                self.assertEqual(ac.scan_text(text, "fixture", "message"), [])
                self.assertEqual(ac.scan_text(text, "fixture", "file"), [])

    def test_violation_reports_line_number(self) -> None:
        text = "first line\nsecond line\n" + "Co-Authored-By: Claude <noreply@anthropic.com>\n"
        (violation,) = ac.scan_text(text, "notes.md", "file")
        self.assertEqual(violation.line, 3)
        self.assertTrue(violation.format().startswith("notes.md:3: [ai-co-author]"))


class MessageCleanupTests(unittest.TestCase):
    def test_comment_lines_are_ignored_like_git_does(self) -> None:
        raw = "feat: x\n\n# Co-Authored-By: Claude <noreply@anthropic.com>\n"
        self.assertEqual(ac.scan_text(ac.clean_commit_message(raw), "m", "message"), [])

    def test_scissors_cut_off_the_diff(self) -> None:
        raw = (
            "feat: x\n# ------------------------ >8 ------------------------\n"
            "+Generated with Claude Code\n"
        )
        self.assertEqual(ac.clean_commit_message(raw), "feat: x")

    def test_custom_comment_char(self) -> None:
        raw = "feat: x\n; Generated with Claude Code\n"
        self.assertEqual(ac.clean_commit_message(raw, ";"), "feat: x")


class AllowlistTests(unittest.TestCase):
    def test_patterns(self) -> None:
        patterns = ["LICENSE", "docs/development/CLEAN_DEVELOPMENT_POLICY.md", "tools/tests/fixtures/**", "*.lock"]
        self.assertTrue(ac.is_allowlisted("LICENSE", patterns))
        self.assertTrue(ac.is_allowlisted("vendor/x/LICENSE", patterns))
        self.assertTrue(ac.is_allowlisted("tools/tests/fixtures/violations.txt", patterns))
        self.assertTrue(ac.is_allowlisted("./tools/tests/fixtures/a/b.txt", patterns))
        self.assertTrue(ac.is_allowlisted("core/uv.lock", patterns))
        self.assertFalse(ac.is_allowlisted("README.md", patterns))
        self.assertFalse(ac.is_allowlisted("tools/tests/test_x.py", patterns))
        self.assertFalse(ac.is_allowlisted("docs/development/OTHER.md", patterns))


class IdentityTests(unittest.TestCase):
    def test_ai_identities(self) -> None:
        self.assertTrue(ac.is_ai_identity("Claude <noreply@anthropic.com>"))
        self.assertTrue(ac.is_ai_identity("Some Name <noreply@anthropic.com>"))
        self.assertTrue(ac.is_ai_identity("Claude Code <dev@example.com>"))
        self.assertTrue(ac.is_ai_identity("Copilot <x@example.com>"))

    def test_human_identities(self) -> None:
        self.assertFalse(ac.is_ai_identity("Luca-Partikel <dev@example.com>"))
        self.assertFalse(ac.is_ai_identity("Claude Dupont <claude.dupont@example.org>"))
        self.assertFalse(ac.is_ai_identity("Jane <jane@anthropic-fans.example>"))


class AssistantConfigTests(unittest.TestCase):
    def test_assistant_config_paths(self) -> None:
        for path in (
            "CLAUDE.md",
            "claude.md",
            "core/CLAUDE.local.md",
            ".claude/settings.json",
            "studio/.claude/agents/frontend.md",
            "AGENTS.md",
            "GEMINI.md",
            ".gemini/settings.json",
            ".cursor/rules/core.mdc",
            ".cursorrules",
            ".windsurfrules",
            ".aider.conf.yml",
            ".github/copilot-instructions.md",
        ):
            self.assertTrue(ac.is_assistant_config(path), path)

    def test_project_paths_are_not_assistant_config(self) -> None:
        for path in (
            "README.md",
            "docs/development/ENGINEERING_RULES.md",
            "core/src/framehall/agents.py",
            "docs/claude-monet-retrospective.md",
            ".github/workflows/ci-core.yml",
            ".claude",
        ):
            self.assertFalse(ac.is_assistant_config(path), path)

    def test_check_files_reports_present_files_only(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="framehall-assistant-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "CLAUDE.md").write_text("# Local notes\n", encoding="utf-8")
        # .claude/settings.json does not exist: a deleted path is not a finding.
        violations = ac.check_files(["CLAUDE.md", ".claude/settings.json"], root)
        self.assertEqual([v.format() for v in violations],
                         ["CLAUDE.md: [assistant-config-file] AI assistant configuration file; "
                          "keep it in the local clone only (.gitignore): CLAUDE.md"])


class HookIntegrationTests(unittest.TestCase):
    """Run the real .githooks scripts in a scratch repository."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="framehall-hooks-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        _git(self.tmp, "init", "-q", "-b", "main")
        shutil.copytree(REPO_ROOT / ".githooks", self.tmp / ".githooks")
        (self.tmp / "tools").mkdir()
        for name in ("attribution_check.py", "secret_check.py"):
            shutil.copy2(TOOLS_DIR / name, self.tmp / "tools" / name)
        (self.tmp / ".attribution-allowlist").write_text(
            "POLICY.md\nfixtures/**\ntools/attribution_check.py\n", encoding="utf-8"
        )
        _git(self.tmp, "config", "core.hooksPath", ".githooks")
        _git(self.tmp, "config", "commit.gpgsign", "false")
        _git(self.tmp, "add", ".")
        _git(self.tmp, "commit", "-q", "-m", "chore: initial commit")

    def _commit(self, message: str) -> subprocess.CompletedProcess[str]:
        return _git(self.tmp, "commit", "-q", "--allow-empty", "-m", message, check=False)

    def test_commit_msg_hook_rejects_ai_co_author(self) -> None:
        result = self._commit("feat: add x\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("[ai-co-author]", result.stderr)

    def test_commit_msg_hook_rejects_session_link(self) -> None:
        result = self._commit("fix: y\n\nClaude-Session: https://claude.ai/code/session_123")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("[ai-trailer]", result.stderr)
        self.assertIn("[claude-session-link]", result.stderr)

    def test_commit_msg_hook_accepts_clean_message(self) -> None:
        result = self._commit("feat(core): add media library\n\nCo-Authored-By: Jane <jane@example.com>")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_pre_commit_hook_reports_file_and_line(self) -> None:
        (self.tmp / "README.md").write_text("# Title\n\nGenerated with Claude Code\n", encoding="utf-8")
        _git(self.tmp, "add", "README.md")
        result = self._commit("docs: add readme")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("README.md:3: [ai-tool-footer]", result.stderr)

    def test_pre_commit_hook_checks_staged_content_not_worktree(self) -> None:
        path = self.tmp / "notes.md"
        path.write_text("AI-generated notes\n", encoding="utf-8")
        _git(self.tmp, "add", "notes.md")
        path.write_text("clean notes\n", encoding="utf-8")  # worktree clean, index dirty
        result = self._commit("docs: notes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("notes.md:1: [ai-generated-label]", result.stderr)

    def test_pre_commit_hook_respects_allowlist(self) -> None:
        (self.tmp / "POLICY.md").write_text("Forbidden: Generated with Claude Code\n", encoding="utf-8")
        (self.tmp / "fixtures").mkdir()
        (self.tmp / "fixtures" / "bad.txt").write_text("Co-Authored-By: Claude <x@y>\n", encoding="utf-8")
        _git(self.tmp, "add", ".")
        result = self._commit("docs: policy")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_pre_commit_hook_ignores_binary_files(self) -> None:
        (self.tmp / "poster.bin").write_bytes(b"\x00\x01Generated with Claude Code\x00")
        _git(self.tmp, "add", "poster.bin")
        result = self._commit("feat: add binary asset")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_pre_commit_hook_blocks_private_key(self) -> None:
        key = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nabc\n-----END OPENSSH " + "PRIVATE KEY-----\n"
        (self.tmp / "id_test").write_text(key, encoding="utf-8")
        _git(self.tmp, "add", "id_test")
        result = self._commit("chore: add key")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("id_test:1: [private-key]", result.stderr)

    def test_pre_commit_hook_rejects_assistant_config(self) -> None:
        (self.tmp / ".claude").mkdir()
        (self.tmp / ".claude" / "settings.json").write_text("{}\n", encoding="utf-8")
        (self.tmp / "CLAUDE.md").write_text("# Local notes\n", encoding="utf-8")
        _git(self.tmp, "add", "CLAUDE.md", ".claude/settings.json")
        result = self._commit("chore: add notes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CLAUDE.md: [assistant-config-file]", result.stderr)
        self.assertIn(".claude/settings.json: [assistant-config-file]", result.stderr)

    def test_pre_commit_hook_allows_removing_assistant_config(self) -> None:
        (self.tmp / "AGENTS.md").write_text("# Local notes\n", encoding="utf-8")
        _git(self.tmp, "add", "AGENTS.md")
        _git(self.tmp, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: add notes")
        _git(self.tmp, "rm", "-q", "AGENTS.md")
        result = self._commit("chore: remove notes")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_commits_mode_checks_messages_and_identity(self) -> None:
        env_extra = ["-c", "user.name=Claude", "-c", "user.email=noreply@anthropic.com"]
        _git(self.tmp, "-c", "core.hooksPath=/dev/null", *env_extra, "commit", "-q", "--allow-empty",
             "--author", "Claude <noreply@anthropic.com>", "-m", "feat: z")
        tool = str(self.tmp / "tools" / "attribution_check.py")
        result = subprocess.run([sys.executable, tool, "commits", "HEAD~1..HEAD"], cwd=self.tmp,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("[ai-identity]", result.stderr)
        result = subprocess.run([sys.executable, tool, "commits", "--no-identity", "HEAD~1..HEAD"],
                                cwd=self.tmp, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)


class RepositorySelfCheck(unittest.TestCase):
    def test_tracked_and_new_files_are_clean(self) -> None:
        if not (REPO_ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        out = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=REPO_ROOT, capture_output=True, check=True,
        ).stdout
        paths = [p.decode() for p in out.split(b"\0") if p]
        violations = ac.check_files(paths, REPO_ROOT)
        self.assertEqual([v.format() for v in violations], [])


if __name__ == "__main__":
    unittest.main()
