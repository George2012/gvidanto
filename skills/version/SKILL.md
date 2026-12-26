---
name: version
description: Say which version of the Gvidanto plugin this session runs. Read-only. Use when the user runs /gvidanto:version, or asks which version of Gvidanto is installed, loaded or running here.
allowed-tools:
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" version *)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" version *)
  - Bash(py -3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" version *)
---

# Gvidanto version

Say which version of the plugin this session runs. **Change nothing** and
start nothing. The command reads nothing of the project.

Run exactly this command. Start with `python3`; only if the shell answers that
the command does not exist, repeat it with `python`, then with `py -3`.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" version --json
```

Show the user the content of `text` in the language they write in. Keep the
version number and the number of the state schema as they are.

The module does not know whether a newer version exists. Do not say that this
version is the latest one, and do not compare it with a version you remember.
When the user asks how to update, point to the section "Updating" of the user
guide. The README that came with the plugin (`${CLAUDE_PLUGIN_ROOT}/README.md`)
links to the guide: take the address from there and do not make one up.

If the command fails, show what it printed and stop.
