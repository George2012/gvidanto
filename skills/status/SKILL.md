---
name: status
description: Show where the Gvidanto project of this repository stands. Read-only. Use when the user runs /gvidanto:status, or asks about the progress, the current phase, the open questions or the next step of the Gvidanto project.
allowed-tools:
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" status *)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" status *)
  - Bash(py -3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" status *)
---

# Gvidanto status

Report the state of the project. **Change nothing** and start nothing: no
agent, no next step, no answer on the user's behalf.

Run exactly this command. Start with `python3`; only if the shell answers that
the command does not exist, repeat it with `python`, then with `py -3`.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" status --repo "${CLAUDE_PROJECT_DIR}" --json
```

When the answer says that several service branches hold a run and asks for
`--target`, ask the user which one, then add `--target` with that name, taken
from the list in the message, to the same command.

Show the user the content of `text` in the language they write in (in
`state.language` when there is no message to go by). Keep identifiers, branch names, commit
hashes and the words `PASS`, `FAIL`, `NOT_RUN` as they are.

A time for the next check is shown only when the module gives one. When it
says that nothing runs in the background, say so and give the continuation
command it names.

If `ok` is `false`, show `error.message` and stop.
