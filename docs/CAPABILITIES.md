# Capabilities: Local and Cloud

What has actually been verified, per environment. Statuses mean:

- `PASS` — verified by a real run in that environment
- `FAIL` — verified negative
- `NOT_RUN` — not exercised in that environment; the note says what is known
- `UNSUPPORTED` — the environment does not offer it

A documented behaviour that was not exercised is `NOT_RUN`, not `PASS`. This
table grows with every phase; the date of the last update is at the bottom.

The same checks for your own machine and repository come from
`/gvidanto:doctor`.

## Environments used

| | Local | Cloud |
| --- | --- | --- |
| Where | A developer workstation, Windows 11 | Claude Code on the web |
| Tools | Python 3.12, 3.13, 3.14 and 3.15 (release candidate), Git 2.39, GitHub CLI 2.95, Claude Code 2.1.351 | Not available to this development so far |

## Table

| Capability | Local | Cloud | Evidence or note |
| --- | --- | --- | --- |
| Python 3.11+ runs the module | PASS | NOT_RUN | The full suite passes on 3.12, 3.13, 3.14 and 3.15rc2. |
| Python 3.11 itself | NOT_RUN | NOT_RUN | Not installed here. Tests parse every source with the 3.11 grammar and scan f-strings for syntax that needs 3.12. That is a best-effort check, not a run. |
| Git is available | PASS | NOT_RUN | `git --version`; real repositories are created in the tests. |
| GitHub CLI is available | PASS | NOT_RUN | Documented as preinstalled in cloud sessions. |
| REST reading through `gh api` | PASS | NOT_RUN | A live `doctor` run read this repository: repository, branch, pull requests, protection, rulesets, check runs, commit statuses, workflows, deployments, environments and refs. Documented to work in the cloud for the attached repository. |
| Profile request (`GET /user`) | PASS | NOT_RUN | May be unavailable behind the cloud proxy; `doctor` then reports the account as unverified instead of failing. Covered by a test with a simulated 403. |
| GraphQL, `gh pr`, `gh issue` | NOT_RUN | UNSUPPORTED | Not used by Gvidanto. The cloud GitHub proxy is documented to answer them with 403. |
| Git transport reads the remote | PASS | NOT_RUN | `git ls-remote` in the live `doctor` run. |
| `doctor` changes nothing | PASS | NOT_RUN | Tests compare every Git call with an explicit list of expected commands and assert that only `GET` requests are sent, in normal and degraded scenarios. The live run left the target clone unchanged. |
| Writes through the module (push, pull request, merge) | NOT_RUN | NOT_RUN | The module has no write path yet (planned for P2 and P3). `doctor` reports write rights as unverified by design. |
| Manifest validation | PASS | NOT_RUN | `claude plugin validate .` passes with one expected warning about the root `CLAUDE.md`, which is a development note. `--strict` therefore fails by design. |
| Plugin loaded with `--plugin-dir`, `/gvidanto:doctor` executed | PASS | NOT_RUN | A separate headless Claude Code session loaded the plugin from a directory and ran the skill against a fresh clone: the skill resolved the module through `${CLAUDE_PLUGIN_ROOT}` and relayed 25 `PASS`, 3 `NOT_RUN`. In the cloud the documented route is the claude.ai plugin list, not this flag. |
| Plugin installed through claude.ai for cloud sessions | UNSUPPORTED | NOT_RUN | Not a local route. Documented: add the plugin at claude.ai, then start a new session; a plugin with a top-level `bin/` is refused, so this package has none. |
| Installation from the repository as a marketplace | NOT_RUN | NOT_RUN | Planned for P4. |
| Repository-level fallback (`.claude/skills`, `.claude/agents`) | NOT_RUN | NOT_RUN | Planned for P4. Documented to load in cloud sessions as part of the clone. |
| Manager launches the plugin's subagents | NOT_RUN | NOT_RUN | No agent is shipped yet (planned for P1). |
| Per-role model and effort | NOT_RUN | NOT_RUN | Documented: an agent definition may set `model` and `effort`. Not exercised yet. |
| Read-only tool lists of Planner and Reviewer | NOT_RUN | NOT_RUN | Planned for P1, including a practical check of the available tools. |
| Scheduled wake-up of a cloud session | UNSUPPORTED | NOT_RUN | Documented: schedules not more often than hourly, pull-request events, no "CI finished" trigger. Planned for P4. |
| Background local session | NOT_RUN | UNSUPPORTED | A local feature; documented to survive sleep but not shutdown. |
| A file in the project named like a tool is not executed | PASS | NOT_RUN | Programs are looked up in absolute `PATH` entries only. A test puts `gh`, `git` and `claude` decoys into the current directory and runs `doctor` there. Checked on Windows; the POSIX branch of the same test has not been run. |
| Paths with spaces and non-ASCII characters | PASS | NOT_RUN | Tests run the launcher from an installed copy in such a path and against such a project. |
| UTF-8 output under a legacy console encoding | PASS | NOT_RUN | A test forces an ASCII console encoding and reads UTF-8 output. |
| macOS and Linux | NOT_RUN | NOT_RUN | No such machine was available to this development. Nothing in the module is specific to Windows; the cloud session is Linux. |

## How to check the cloud column yourself

1. Add the plugin to your Claude account (the route is described in the
   installation instructions that arrive with P4), or use the repository-level
   fallback.
2. Start a cloud session on a repository of yours.
3. Run `/gvidanto:doctor`.
4. Expected: session kind `cloud`; `env.graphql` is `UNSUPPORTED`;
   `github.auth` is `PASS` or `NOT_RUN` with "unverified"; `github.repo` and
   `github.target` are `PASS`; the summary ends with "Nothing was changed."

Last updated in phase P0.
