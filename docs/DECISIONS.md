# Decisions

Technical decisions of the Gvidanto project, with reason and scope. A decision
stays in force until an entry below replaces it.

| ID | Decision | Reason | Scope |
| --- | --- | --- | --- |
| D-001 | The control module is Python 3.11+ with the standard library only. Tests use `unittest`. | The plugin must run wherever Claude Code runs, including a cloud session, without an install step. | Whole project |
| D-002 | The repository root is the plugin root. The module lives in `gvidanto/`, the launcher in `scripts/`. | `claude plugin validate .` and `claude --plugin-dir .` work on a plain clone. | Whole project |
| D-003 | There is no top-level `bin/` directory. | claude.ai does not install a plugin that has one, and that is how a plugin reaches a cloud session. | Whole project |
| D-004 | Skills start the module as `python "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py"` and pass the project as `--repo "${CLAUDE_PROJECT_DIR}"`. | Both variables are substituted in skill text. The plugin path changes on every update, so it is never stored. The project is never derived from the plugin location. | Skills |
| D-005 | GitHub is reached only through REST with `gh api`. | GraphQL, `gh pr` and `gh issue` are rejected by the cloud GitHub proxy; one adapter must serve both environments. | Whole project |
| D-006 | Diagnostics use a reader that refuses every method except `GET`, and a Git wrapper with a fixed list of read-only commands. Git runs with optional locks disabled. | "Diagnostics change nothing" is then true by construction, not by convention. | `doctor` |
| D-007 | A right that was not exercised is reported as `NOT_RUN` and unverified, even when the API reports it. | A reported permission is not proof that a write will succeed. | `doctor` |
| D-008 | External programs are started only through `gvidanto/proc.py`, with an argument vector and no shell. Request bodies go to standard input as JSON. | No user or repository value can be interpreted as code or as a flag. | Whole project |
| D-009 | No hosted CI is configured for this repository. The mandatory checks of a development pull request are the local ones listed in `CLAUDE.md`. | The project must not depend on, or spend, build minutes. | Development of Gvidanto |
| D-010 | Every development pull request is reviewed by an independent reviewer in a new context for each round. Development merges are decided outside the plugin's own merge module. | A version under development must not approve its own merge. | Development of Gvidanto |
| D-011 | Progress notes of the development are kept on the branch `claude/gvidanto-state/build`, apart from the reviewed pull requests. | Recording a result must not change the commit that was reviewed. | Development of Gvidanto |
| D-012 | Commits use a GitHub noreply author identity. The first commit was pushed from a local clone instead of being generated on the server. | Public history must not carry a personal address. | Development of Gvidanto |
| D-013 | No license file, tag, release or catalogue submission is added. | These are the owner's choices and have not been made. | First version |
| D-014 | The suite is run on the installed interpreters from 3.11 up. Where 3.11 itself is not installed, a test parses every source with the 3.11 grammar, and the gap is reported as `NOT_RUN`. | An untested interpreter must not be reported as tested. | Development of Gvidanto |
| D-015 | The service branch for project memory is written through the Git transport (one commit per change set, fast-forward only). | The cloud GitHub proxy does not restrict which branch a push updates, so one mechanism serves both environments and can be tested against a temporary local remote. | Planned for P2 |
| D-016 | The default Implementer has no shell tool. Checks are run by the verification module and their results are fed back. | A prohibition in a prompt is not a control when an unrestricted shell is available. | Planned for P1 |

## Open questions

| ID | Question | Needed before |
| --- | --- | --- |
| Q-001 | How development pull requests are merged, so that commits created on the server do not expose a personal address. | The first merge |
