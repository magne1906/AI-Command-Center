"""Each CLI builder must keep value-taking flags attached to their values."""

from __future__ import annotations

import unittest

from app.runners.cli_runners import (
    build_agy_command,
    build_claude_command,
    build_codex_command,
    build_cursor_command,
)

PROMPT = "First line of the task\nSecond line with \"quotes\" & a pipe | and <angles>"


def _value_follows(argv: list[str], flag: str, value: str) -> None:
    index = argv.index(flag)
    assert argv[index + 1] == value, argv
    assert not str(argv[index + 1]).startswith("-"), argv


class CliArgvOrderTests(unittest.TestCase):
    def test_agy_prompt_is_the_value_of_p(self) -> None:
        argv = build_agy_command(
            "agy.exe",
            PROMPT,
            "read_only",
            model="flash",
            session_id="conv-1",
            add_dirs=["D:/Herd/copyfind.net/app"],
        )
        self.assertEqual(argv[-2:], ["-p", PROMPT])
        _value_follows(argv, "--output-format", "text")
        _value_follows(argv, "--model", "flash")
        _value_follows(argv, "--conversation", "conv-1")
        _value_follows(argv, "--add-dir", "D:/Herd/copyfind.net/app")
        self.assertLess(argv.index("--output-format"), argv.index("-p"))
        self.assertLess(argv.index("--sandbox"), argv.index("-p"))
        self.assertNotEqual(argv[argv.index("-p") + 1], "--output-format")

    def test_claude_print_flag_is_boolean_and_prompt_is_last(self) -> None:
        argv = build_claude_command("claude.exe", PROMPT, "read_only", model="sonnet", session_id="ses-1")
        self.assertEqual(argv[-1], PROMPT)
        self.assertEqual(argv[1], "-p")
        self.assertTrue(argv[2].startswith("--"))
        _value_follows(argv, "--output-format", "text")
        _value_follows(argv, "--model", "sonnet")
        _value_follows(argv, "--resume", "ses-1")
        _value_follows(argv, "--permission-mode", "plan")
        _value_follows(argv, "--allowedTools", "Read,Grep,Glob")

    def test_cursor_print_flag_is_boolean_and_trust_precedes_the_prompt(self) -> None:
        argv = build_cursor_command("cursor-agent.exe", PROMPT, "read_only", model="composer")
        self.assertEqual(argv[-1], PROMPT)
        self.assertEqual(argv[1], "-p")
        self.assertEqual(argv[2], "--output-format")
        _value_follows(argv, "--output-format", "text")
        _value_follows(argv, "--model", "composer")
        _value_follows(argv, "--mode", "plan")
        self.assertLess(argv.index("--trust"), argv.index(PROMPT))

    def test_codex_sandbox_value_stays_attached(self) -> None:
        argv = build_codex_command("codex.exe", PROMPT, "read_only", model="gpt", add_dirs=["src"])
        self.assertEqual(argv[-1], PROMPT)
        _value_follows(argv, "--model", "gpt")
        _value_follows(argv, "--sandbox", "read-only")
        _value_follows(argv, "--add-dir", "src")
