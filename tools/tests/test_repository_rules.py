"""Repository-wide rules: written engineering rules exist and point to the
clean repository policy, and no AI assistant configuration is tracked.

Run with: python3 -m unittest discover -s tools/tests -v
"""

from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS_DIR.parent
sys.path.insert(0, str(TOOLS_DIR))

import attribution_check as ac  # noqa: E402

RULES_PATH = REPO_ROOT / "docs" / "development" / "ENGINEERING_RULES.md"
POLICY_NAME = "CLEAN_DEVELOPMENT_POLICY.md"
POLICY_HEADING = re.compile(r"^#+\s+Clean repository policy", re.IGNORECASE | re.MULTILINE)
LOCAL_ONLY_SAMPLES = (
    "CLAUDE.md",
    "CLAUDE.local.md",
    ".claude/settings.json",
    "AGENTS.md",
    "GEMINI.md",
    ".gemini/settings.json",
    ".cursor/rules/core.mdc",
    ".cursorrules",
    ".windsurfrules",
    ".aider.conf.yml",
    ".github/copilot-instructions.md",
)


def _in_git_checkout() -> bool:
    return (REPO_ROOT / ".git").exists()


class EngineeringRulesTests(unittest.TestCase):
    def test_rules_carry_the_clean_repository_policy(self) -> None:
        text = RULES_PATH.read_text(encoding="utf-8")
        self.assertRegex(text, POLICY_HEADING)
        self.assertIn(POLICY_NAME, text)

    def test_task_briefs_point_to_the_rules(self) -> None:
        text = (REPO_ROOT / "docs" / "TASKS.md").read_text(encoding="utf-8")
        self.assertIn("docs/development/ENGINEERING_RULES.md", text)


class AssistantConfigTests(unittest.TestCase):
    def test_no_assistant_configuration_is_tracked(self) -> None:
        if not _in_git_checkout():
            self.skipTest("not a git checkout")
        out = subprocess.run(
            ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True
        ).stdout
        tracked = [p.decode() for p in out.split(b"\0") if p]
        self.assertEqual([p for p in tracked if ac.is_assistant_config(p)], [])

    def test_gitignore_keeps_assistant_configuration_local(self) -> None:
        if not _in_git_checkout():
            self.skipTest("not a git checkout")
        for path in LOCAL_ONLY_SAMPLES:
            self.assertTrue(ac.is_assistant_config(path), path)
            result = subprocess.run(
                ["git", "check-ignore", "-q", "--no-index", path],
                cwd=REPO_ROOT,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, f"{path} is not ignored by .gitignore")


if __name__ == "__main__":
    unittest.main()
