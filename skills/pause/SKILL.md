---
name: pause
description: Pause the Gvidanto project of this repository before its next external action. Use when the user runs /gvidanto:pause, or asks to pause, hold or stop the Gvidanto project.
disable-model-invocation: true
argument-hint: "[--store-public]"
allowed-tools:
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" pause *)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" pause *)
  - Bash(py -3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" pause *)
---

# Gvidanto pause

Store a pause request. The module checks it before every new external action.
A pause closes nothing and deletes nothing: branches, work trees and pull
requests stay as they are.

Run exactly this command. Start with `python3`; only if the shell answers that
the command does not exist, repeat it with `python`, then with `py -3`.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" pause --repo "${CLAUDE_PROJECT_DIR}" --session "${CLAUDE_SESSION_ID}" --json
```

When the answer says that several service branches hold a run and asks for
`--target`, ask the user which one, then add `--target` with that name, taken
from the list in the message, to the same command.

When the module refuses because the repository is public now, show the
message and stop. Add `--store-public` before `--json` only when the user gave
that option, with this command (what they typed after it: `$ARGUMENTS`) or in
a later real message: it accepts that the records of this run are public, and
the run is then paused. Never add it yourself, and put nothing else they typed
into the command.

Show the user the content of `text` in the language they write in (in
`state.language` when there is no message to go by), and
tell them that `/gvidanto:resume` continues the project. Do not launch an
agent and do not run another step after this command.

If an agent of this project is still working in this session, let it finish
and submit its result as usual: the module records the result of an action
that was already issued and then issues nothing new until the project is
resumed.

If `ok` is `false`, show `error.message` and stop.
