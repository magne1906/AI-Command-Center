---
name: "QA and regression checks"
description: "Expected behavior, edge cases, and a report: passed, failed, not checked. A bug is steps, expected, actual."
when-to-use: "Use when this fits: Expected behavior, edge cases, and a report: passed, failed, not checked. A bug is steps, expected, actual."
category: "Testing"
id: "skill-qa"
---

1. From the task, write the expected behavior and the nearby behavior that must not break.
2. Walk the main path, empty data, a network or file error, cancel, and repeating the same action.
3. On Windows, check paths, UTF-8, and that you are looking at a fresh process, not an old one.
4. Write a bug as: steps, expected, actual, environment. If the task is only a check, do not fix it in the same pass.
5. Close with a list: passed, failed, not checked, and why.
