---
name: "Clean code and regression safety"
description: "Small, safe edits with types, edge cases, and backward compatibility checked."
when-to-use: "Use when this fits: Small, safe edits with types, edge cases, and backward compatibility checked."
category: "Development"
id: "skill-clean-code"
---

1. Before editing, read the target file and the modules it depends on, and follow the project's style.
2. Make the smallest change that solves the task. Do not break existing APIs or user data.
3. Handle edge cases: empty lists, network or filesystem errors, and UTF-8 paths on Windows.
4. After the edit, check syntax, types, or the project's tests.
