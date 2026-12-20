---
name: doctor
description: Read-only diagnostics for Gvidanto. Use when the user runs /gvidanto:doctor, or asks whether Gvidanto can work in this environment or repository, or asks to "run the Gvidanto doctor". Reports capabilities, external dependencies and blocking limits. Changes nothing.
argument-hint: "[--target BRANCH] [--offline]"
allowed-tools:
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" doctor *)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" doctor *)
  - Bash(py -3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" doctor *)
---

# Gvidanto doctor

Report what this environment and this repository allow. **Change nothing**: no
file, branch, ref, pull request or comment may be created or edited, and
nothing is fetched or pulled. If something is wrong, report it; do not fix it.

User arguments: `$ARGUMENTS`

## 1. Run the control module

Run exactly one command. Do not probe for Python with a separate command:
start with `python3`, and only if the shell answers that the command does not
exist, repeat the same command with `python`, then with `py -3`.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" doctor --repo "${CLAUDE_PROJECT_DIR}" --json
```

Map the user arguments onto flags and ignore everything else, saying that you
ignored it:

- `--target BRANCH` checks that branch instead of the repository default.
- `--offline` skips every network request.
- `--allow-self` only when the user is developing Gvidanto itself.

If no launcher exists, or the module says that Python is older than 3.11,
report that as a blocking problem and stop. Do not install anything.

The module exits with `1` when it found a blocking problem. That is a result,
not an error: read the JSON and report it.

## 2. Add what only the session can see

The Python process cannot see the tools of this session. Add these lines to
the report yourself, from what you can observe **without launching anything**:

- whether the agent tool is available in this session;
- for each agent the module lists under `plugin.components`, whether it
  appears among the available agent types as `gvidanto:<name>` (when the
  module lists no agents, say so and report nothing as failed);
- whether another automation is attached to the open pull requests of this
  repository (for example an automatic fixer or a second manager session), if
  you can see that.

Mark each of them `PASS`, `FAIL`, `NOT_RUN` or `UNSUPPORTED`. Use `NOT_RUN`
when you cannot tell. Never guess a `PASS`.

## 3. Report in the user's language

- Start with blocking problems, if any.
- Then the capability table: identifier, status exactly as returned
  (`PASS`, `FAIL`, `NOT_RUN`, `UNSUPPORTED`), and the detail. Keep the mark
  "unverified" where the module set it: a right that was not exercised is not
  a proven right.
- Then the limits to agree on before the first phase, taken from `limits`.
- End by stating that nothing was changed.

Do not start a project, ask clarification questions about a task, or offer to
fix findings as part of this command.
