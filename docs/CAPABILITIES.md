# Capabilities: Local and Cloud

What has actually been verified, per environment. Statuses mean:

- `PASS` — verified by a real run in that environment
- `PASS (offline simulation)` — the module really ran in that environment, but
  against a simulated GitHub, a local origin or scripted roles; it says
  nothing about the live service or about agents
- `FAIL` — verified negative
- `NOT_RUN` — not exercised in that environment; the note says what is known
- `UNSUPPORTED` — the environment does not offer it

A note in brackets after `PASS` narrows what the run covered, such as the
platform or the part that was exercised; the rest of the row is not verified.

A documented behaviour that was not exercised is `NOT_RUN`, not `PASS`. This
table grows with every phase; the date of the last update is at the bottom.

The same checks for your own machine and repository come from
`/gvidanto:doctor`. The checks of phase P4, split into live checks,
simulations and scenarios not run, are in the
[verification report](VERIFICATION.md).

## Environments used

| | Local | Cloud |
| --- | --- | --- |
| Where | A developer workstation, Windows 11 | Claude Code on the web |
| Tools | Python 3.12.10, 3.13.12, 3.14.3 and 3.15.0rc2, Git 2.39, GitHub CLI 2.95, Claude Code 2.1.351 | P5, 2026-12-24: one cloud session on Ubuntu 24.04.5 with Python 3.11.18, 3.12.3 and 3.13.18 and Git 2.43.0, used to run the suite, the demo and `doctor --offline` on a checkout of this repository; the plugin was not installed there. P7, 2026-12-25: cloud sessions of the owner's account (interactive and scheduled) on a private sandbox repository with the plugin installed through claude.ai: Python 3.13.18, Git 2.43.0, GitHub CLI 2.89.0, Claude Code 2.1.358 |

## Table

| Capability | Local | Cloud | Evidence or note |
| --- | --- | --- | --- |
| Python 3.11+ runs the module | PASS | PASS (Linux, P5) | Locally the full suite passes on 3.12, 3.13, 3.14 and 3.15rc2; in the cloud session on 3.11, 3.12 and 3.13 (P5, commit `b4f48c3`). |
| Python 3.11 itself | NOT_RUN | PASS (Linux, P5) | Not installed on the workstation, where tests parse every source with the 3.11 grammar and scan f-strings for syntax that needs 3.12. In the cloud session Python 3.11.18 ran the full suite: 1600 tests, 3 skipped (two Windows-only tests and the check of f-string syntax newer than 3.11). |
| Git is available | PASS | PASS (P7) | `git --version`; real repositories are created in the tests. P7 (`VERIFICATION.md`, section 6): Git 2.43.0 in a cloud session. |
| GitHub CLI is available | PASS | PASS (P7) | Documented as preinstalled in cloud sessions. P7 (`VERIFICATION.md`, section 6): GitHub CLI 2.89.0 in a cloud session. |
| REST reading through `gh api` | PASS | PASS except environments and deployments (P7) | A live `doctor` run read this repository: repository, branch, pull requests, protection, rulesets, check runs, commit statuses, workflows, deployments, environments and refs. Documented to work in the cloud for the attached repository. P7 (`VERIFICATION.md`, section 6): a live `doctor` in a cloud session read the repository, the branch, pull requests, check runs, commit statuses and workflows; the proxy refused the list of environments and GitHub refused the list of deployments to the session (HTTP 403), and a path ending in a slash got HTTP 400 (D-092). |
| Profile request (`GET /user`) | PASS | PASS (P7) | May be unavailable behind the cloud proxy; `doctor` then reports the account as unverified instead of failing. Covered by a test with a simulated 403. P7 (`VERIFICATION.md`, section 6): `github.auth` was `PASS` in a cloud session. |
| GraphQL, `gh pr`, `gh issue` | NOT_RUN | UNSUPPORTED | Not used by Gvidanto. The cloud GitHub proxy is documented to answer them with 403. |
| Git transport reads the remote | PASS | PASS (P7) | `git ls-remote` in the live `doctor` run. P7 (`VERIFICATION.md`, section 6): `git ls-remote` in a cloud session, also with `--symref` for the default branch. |
| `doctor` changes nothing | PASS | NOT_RUN | Tests compare every Git call with an explicit list of expected commands and assert that only `GET` requests are sent, in normal and degraded scenarios. The live run left the target clone unchanged. |
| Pull request and comment written through the REST implementation | PASS | PASS (pull request; private sandbox, P7) | The pull request of phase P2 of this repository was opened, and a comment posted on it, through `RestGitHub` (`POST .../pulls`, `POST .../issues/{n}/comments`); see "Live writes" below. A whole run against GitHub was exercised with the simulator behind the same interface, and live in a private sandbox repository in P6, where the module opened five pull requests (`VERIFICATION.md`, section 5); no comment was written there. P7 (`VERIFICATION.md`, section 7): a scheduled cloud session opened the pull request of a phase through the proxy; no comment was written there. |
| Push of a phase branch by the module to GitHub | PASS (private sandbox, P6) | PASS (private sandbox, P7) | P6: the installed plugin pushed the branches of five phases, in four runs, to a private sandbox repository, each push journalled once and never repeated (`VERIFICATION.md`, section 5). Tests push to a bare repository on this machine with the same command form (`tests/test_engine.py`, `RestPathTest`). P7 (`VERIFICATION.md`, section 7): a scheduled cloud session pushed the branch of a phase through the proxy, journalled once and never repeated. |
| Merge through the module | PASS (private sandbox, P6) | PASS (private sandbox, P7) | P6: the module merged two pull requests of a private sandbox repository through `PUT …/pulls/{n}/merge` with the reviewed `sha` as squashes, and the second phase started from the first merge (`VERIFICATION.md`, section 5). Implemented in P3 (D-056 to D-059). Also covered: the REST request `PUT …/pulls/{n}/merge` with `sha` and `merge_method` and its answers (success, 405, 409, a malformed answer) against recorded responses (`tests/test_ghrest.py` `MergeTest`); the whole cycle with the simulator, which merges, squashes or rebases for real into a local origin that the tests and the demo create (a run started with `--simulate` pushes nothing and stops at the merge gate) (`tests/test_sim.py` `MergeTest`, `tests/test_engine.py` `GateTest`, `MergeTest`, `AfterMergeTest`, `ExternalMergeTest`, `ForeignPullTest`, `PauseMergeTest`, `UnconfirmedMergeTest`, `UncheckedAfterMergeTest`, `python scripts/gvidanto.py demo`). Not covered live: merge queues, required linear history, signed merge commits, whether the merge settings are left out for a caller with write access only, and how long GitHub can take to fill in `merge_commit_sha` (the sandbox of P6, a private repository on the free plan, has no branch rules, and the caller was its administrator). The development pull requests of this repository are merged by a reviewed fast-forward push (D-019), which says nothing about the module. P7 (`VERIFICATION.md`, section 7): a scheduled cloud session merged the pull request of a phase as a squash with the reviewed `sha`, once. |
| Check after a merge on live facts | PASS (private sandbox, P6) | PASS (private sandbox, P7) | P6: after each of the two merges of the module, and after a merge the owner made on GitHub, the agreed checks ran on the target as GitHub had merged it (`VERIFICATION.md`, section 5). The tests run the fetch of the target and the agreed checks on it against local origins (`AfterMergeTest`). P7 (`VERIFICATION.md`, section 7): after its merge the scheduled cloud session ran the agreed check on the merge commit (Linux, Python 3.13). |
| Rules of a private repository on GitHub's free plan | PASS (`doctor`; gate, private sandbox, P6) | PASS (gate, private sandbox, P7) | P5: a live `doctor` on a private sandbox repository got HTTP 403 "Upgrade to GitHub Pro or make this repository public to enable this feature." for rulesets and for classic protection and showed the cause in the words of D-089, both items unverified (`VERIFICATION.md`, section 4). The gate's reading of that answer as "no such rules" (D-089) is covered by tests (`tests/test_ghrest.py` `PlanUnavailableTest`, `tests/test_gate.py`) and ran live in P6: the gate allowed two merges there (`VERIFICATION.md`, section 5). P7 (`VERIFICATION.md`, section 7): the same answer through the cloud proxy; the gate allowed the merge with the note of D-089. |
| Gate reads on live facts (`observe`) | PASS | NOT_RUN | `observe` read pull requests of this repository with the gate's own reads; see "Live reads" below. |
| Gate decision of a module run on live facts | PASS (private sandbox, P6) | PASS (private sandbox, P7) | P6: on a private repository on the free plan the gate allowed two merges with no remote CI and the agreed local checks, rulesets read as not offered (D-089), refused with `right_missing` when the owner had refused the right to merge, and with `head_moved` and `local_checks_stale` after a commit was pushed to a reviewed pull request by someone other than the run (`VERIFICATION.md`, section 5). The decision is also covered by tests with the simulator and recorded REST answers (`tests/test_gate.py`, `tests/test_engine.py` `GateTest`). P7 (`VERIFICATION.md`, section 7): in a scheduled cloud session the gate allowed a merge with no remote CI and the agreed local check, with the notes of D-089 and of D-092 (environments and deployments not readable, the right `deploy` granted). |
| Store on a service branch | NOT_RUN | PASS (private sandbox, P7) | P7 (`VERIFICATION.md`, section 7): a run started in a cloud session created `gvidanto/_state/main` in a private sandbox repository with a plain push, and a scheduled session in a fresh checkout read the run from it and finished it. Locally: bare repositories on this machine, with two checkouts writing at once (`tests/test_branchstore.py`); no run of a workstation session kept its state on a branch on GitHub. |
| Manifest validation | PASS | NOT_RUN | `claude plugin validate .` validates the manifest and the marketplace file and passes with one warning: the root `CLAUDE.md`, which is a development note. `--strict` therefore fails by design. The icon is `.claude-plugin/icon.png` (D-088). `claude plugin validate .claude-plugin/marketplace.json` passes without a warning. The licence is MIT (`LICENSE`, D-080). |
| Plugin loaded with `--plugin-dir`, `/gvidanto:doctor` executed | PASS | NOT_RUN | A separate headless Claude Code session loaded the plugin from a directory and ran the skill against a fresh clone: the skill resolved the module through `${CLAUDE_PLUGIN_ROOT}` and relayed 25 `PASS`, 3 `NOT_RUN`. In the cloud the documented route is the claude.ai plugin list, not this flag. |
| Plugin installed through claude.ai for cloud sessions | UNSUPPORTED | PASS (P7) | Not a local route. Documented: add the marketplace `George2012/gvidanto` at claude.ai/customize/plugins, install the plugin from that marketplace's list, then start a new session; a plugin with a top-level `bin/` is refused, so this package has none. Steps in `docs/GUIDE.md` ("Claude Code on the web") and `docs/VERIFICATION.md`. P7 (`VERIFICATION.md`, section 6): adding the marketplace alone installed nothing ("Unknown skill" in a cloud session); after the plugin was installed from the marketplace's list it loaded in an interactive and in a scheduled cloud session, with the seven skills and the four agents. |
| Environments and deployments of the repository are readable | PASS | UNSUPPORTED | Locally a live `doctor` read both. In a cloud session the proxy refuses the list of environments and GitHub refuses the list of deployments to the session (P7, `VERIFICATION.md`, section 6). The module then treats both as possibly present: `deploy` is asked for, and a service branch needs `--store-deploy-unknown` (D-092). The regressions are in `tests/test_ghrest.py`, `tests/test_gate.py` and `tests/test_engine.py`. P7 (`VERIFICATION.md`, section 7): a run with this behaviour was completed in cloud sessions: the right `deploy` was asked for at the start, and the service branch was accepted with `--store-deploy-unknown`. |
| Installation from a local marketplace (clone or unpacked package) | PASS | NOT_RUN | `claude plugin marketplace add`, `install`, `list`, `details`, `disable`, `uninstall` and `marketplace remove` with `CLAUDE_CONFIG_DIR` in a temporary folder with a space and a non-ASCII letter; the plugin showed six skills and four agents, and after the removal no plugin was installed, enabled or known as a marketplace. Claude Code keeps its cached copy marked as orphaned. The user's own configuration files were unchanged (`docs/VERIFICATION.md`). |
| Installation from the GitHub repository as a marketplace | PASS (Windows, P5) | NOT_RUN | 2026-12-24, Claude Code 2.1.351 with a fresh `CLAUDE_CONFIG_DIR`: `claude plugin marketplace add George2012/gvidanto` cloned the repository over HTTPS, `claude plugin install gvidanto@gvidanto` installed version 0.1.0 from commit `ae42d38` (the default branch), `details` listed six skills and four agents; a new session in a synthetic project ran `/gvidanto:doctor`; removal left no plugin and no marketplace of Gvidanto. `docs/VERIFICATION.md`, section 4. |
| Repository-level fallback (`.claude/skills`, `.claude/agents`) | PASS (installation, removal, launcher) | NOT_RUN | `install-fallback` and `uninstall-fallback` (D-083), `tests/test_fallback.py`. A live trial in a temporary project: its `.claude` passed `claude plugin validate`, and `doctor`, `status`, `start --simulate` and `continue` ran from the copy. A live local session loaded the copied skills and agents (P4); in P5, from PowerShell, live sessions ran `/gvidanto-status` and `/gvidanto-continue` from the copy, and the second refused as designed (`VERIFICATION.md`, section 4). From a Git checkout the fallback installs only the files of `HEAD` (D-083). In the cloud not run, where they are documented to load as part of the clone. |
| Manager launches the plugin's subagents | PASS | PASS (P7) | A headless Claude Code session on a small model, with the plugin loaded from a directory, ran `/gvidanto:start` with `--simulate` in a throw-away project and was continued twice with a user's answers. The Manager started `gvidanto:planner` three times, `gvidanto:implementer` twice and `gvidanto:reviewer` once, each as a new subagent that got only the issued prompt; it wrote every result to the file the module named, and the module accepted each one. No tool call was denied. The run went through the survey, the answers, a second round with one more question, the plan, the implementation in the phase work tree, passing checks on the commit, simulated pull request #1 and a review with one blocking finding; the Implementer disputed the finding and the run stopped for the owner. A second review round was not reached in that session; the offline demo covers it with scripted roles. P7 (`VERIFICATION.md`, section 7): in cloud sessions with the plugin installed through claude.ai the Manager launched the Planner (survey and plan) and the Implementer in an interactive session, and the Implementer and the Reviewer in a session the schedule started; the module accepted every result. |
| `${CLAUDE_SESSION_ID}` filled in for the skills' `--session` | PASS (fallback skill; plugin skills, P6) | PASS (P7) | P6: the installed plugin's skills passed each session's own identifier, and after a restart a new session's identifier took over the run's lease (`VERIFICATION.md`, section 5). P5: in a live session `/gvidanto-continue` of the fallback ran the launcher with `--session` set to the session's own identifier (a UUID), not the placeholder (`VERIFICATION.md`, section 4). An empty or unfilled value is refused (`tests/test_cli.py`), so sessions are never merged silently. P7 (`VERIFICATION.md`, section 7): the lease of the run named the identifier of the interactive cloud session first and, after the takeover, that of the scheduled session, as generation 2. |
| Per-role model and effort | NOT_RUN | NOT_RUN | No definition sets a model or an effort (D-030). In the live session every subagent ran on the model of the session. Setting them per role was not exercised. |
| Read-only tool lists of Planner, Reviewer and Expert | PASS | NOT_RUN | `tests/test_definitions.py` pins the tool lists: Read, Grep and Glob for all three, plus Edit and Write for the Implementer; no shell, no agent tool, no MCP tool. In the live session the Planner and the Reviewer used only Read, Grep and Glob, and the Implementer wrote only inside the phase work tree. An attempt to use a tool outside the list was not provoked. |
| Two phases offline with scripted roles (`gvidanto demo`) | PASS (offline simulation) | NOT_RUN | The real engine takes a fictional project through two phases. P1: a review finding, the fix with a regression test in the same simulated pull request, a second review run on the new commit, the merge gate, a squash merge into the simulated origin and the check after the merge on the target. P2 starts from the updated target, passes its first review and is merged the same way. Every action is printed, the module's own included, and the origin is reconciled with what the run recorded. The roles are scripted, so this row says nothing about agents. `tests/test_demo.py` reads the result from the Git history of the sandbox. |
| Claude usage limit reached in a live session | NOT_RUN | NOT_RUN | Simulated only. The module cannot see the limit: `gvidanto limit [--until TIME]` records it, and the tests drive a fake clock (`tests/test_engine.py`, `LimitTest`; `tests/test_cli.py`). No session of this development reached a real limit, and no skill runs `limit`. |
| A stopped run woken at a recorded time | UNSUPPORTED | NOT_RUN | Nothing in the module watches a run: a wait shows a time only when one was recorded, and says that `/gvidanto:resume` continues it (D-069, D-070). A scheduled task the owner creates can call `/gvidanto:continue` (D-077, row below). Covered by tests with a fake clock (`IdleTest`, `NoWakeUpTest`). P7 (`VERIFICATION.md`, section 7): a scheduled task of the owner woke a stopped run on the task's own hour mark, not at a time the module recorded. |
| The expert settles a dispute or analyses failures in a live session | NOT_RUN | NOT_RUN | `agents/expert.md` is pinned to Read, Grep and Glob by `tests/test_definitions.py`. The `DISPUTE` and `ANALYZE` actions run in the tests with scripted reports only (`DisputeTest`, `LoopProtectionTest`); no live subagent was launched for them. |
| Scheduled wake-up of a cloud session | UNSUPPORTED | PASS (hourly schedule, P7) | Documented: schedules not more often than hourly, pull-request events, no "CI finished" trigger. The template `templates/scheduled-task.md` and the continuation handler (`gvidanto continue`, skill `/gvidanto:continue`) exist; the handler's authority checks run in the tests (`ContinueTest`). A cloud wake-up starts in a fresh checkout and finds only a run kept on a service branch (`--store-branch`); a run in the local store is continued on its own machine (template, guide). P7 (`VERIFICATION.md`, section 7): an hourly task made from the template started sessions by itself; they refused with no run and while another session held the run, and one continued and finished the run after the lease had ended. Pull-request events as triggers were not tried. |
| Continuation handler refuses without authority | PASS (offline simulation) | NOT_RUN | `continue` changes nothing and says why for no run, an archived, paused or limited run, a run still in preparation, a run held by another session, a run of another repository and a plugin inside the project; an event text with instructions reaches nothing (`tests/test_engine.py` `ContinueTest`, `tests/test_cli.py`). Offline only. |
| Continuation in a fresh clone with a new session | PASS (offline simulation) | NOT_RUN | `python scripts/gvidanto.py demo --handover`: a run on a service branch of a local origin is finished by a second session in a fresh clone after the first checkout was deleted, with nothing repeated (`tests/test_handover.py`). The origin is a local bare repository and the pull requests are simulated; no clone of a GitHub repository was handed over. |
| The owner answers a stop (`answer`) | PASS (offline simulation) | NOT_RUN | `fix` and `stop-phase` on the stops `loop` and `dispute_unsettled`, refusals that change nothing (`tests/test_engine.py` `OwnerAnswerTest`, `tests/test_cli.py`). No live session has answered such a stop. |
| Run report (`/gvidanto:report`) on offline runs | PASS (offline simulation) | NOT_RUN | The report of the demo and of the handover scenario, from their stored records: two phases merged and checked, three review rounds, one fix round, one commit with passing checks where the review requested changes; after the handover one work tree restored and one action reissued under its identifier, each pull request merged once. No file of the run changed, no branch or tag moved (`tests/test_report.py`). |
| Run report on a live run | PASS (private sandbox, P6 and P7) | NOT_RUN | P6: the report of the two-phase pilot run matched GitHub (2 of 2 merged by the module and checked, 0 retries, 0 repeated merges) and left the store unchanged. P7 (`VERIFICATION.md`, section 7): run on the workstation in a fresh clone, the report of the run that cloud sessions made was read from the service branch and matched GitHub (1 of 1 merged by the module and checked, 1 action reissued, 1 work tree restored, 0 retries, 0 repeated merges); the clone was unchanged. |
| Background local session | NOT_RUN | UNSUPPORTED | A local feature; documented to survive sleep but not shutdown. |
| A file in the project named like a tool is not executed | PASS | NOT_RUN | Programs are looked up in absolute `PATH` entries only. A test puts `gh`, `git` and `claude` decoys into the current directory and runs `doctor` there. Checked on Windows; the POSIX branch of the same test has not been run. |
| Paths with spaces and non-ASCII characters | PASS | NOT_RUN | Tests run the launcher from an installed copy in such a path and against such a project, and run `--help` and the demo from the package unpacked into such a folder (`tests/test_packaging.py`). |
| Reproducible package (`package`) | PASS | NOT_RUN | Two builds of one commit give the same bytes and SHA-256 (`tests/test_packaging.py`, the `package` scenario of `acceptance`). Nothing is uploaded, tagged or released. |
| Offline acceptance suite (`acceptance`) | PASS | NOT_RUN | `python scripts/gvidanto.py acceptance` runs the suite, the demo, the handover and the package check with the network guard on; a recorded network attempt fails the run (`tests/test_acceptance.py`). |
| UTF-8 output under a legacy console encoding | PASS | NOT_RUN | A test forces an ASCII console encoding and reads UTF-8 output. |
| macOS and Linux | NOT_RUN | PASS (Linux, P5) | No macOS machine was available. Linux: the cloud session (Ubuntu 24.04.5) ran the full suite, the demo and `doctor --offline --allow-self` (13 PASS, 0 FAIL); the eight tests of symbolic links and linked work trees ran there and passed, none skipped. |

## Live reads of this repository

`python scripts/gvidanto.py observe --repo <clone> --pr <n>` reads, and
writes nothing:

| Pull request | What was read | Result |
| --- | --- | --- |
| #3 (phase P2, open) | the same reads | open; GitHub computed it as mergeable (`clean`); same rules and automation as for #2; no review on GitHub; remote results `no_ci` |
| #2 (phase P1, merged) | pull request, rules of `main`, automation, reviews, check runs and statuses of the head | closed and merged; no required check, no required approval, no unreadable or unknown rule; no workflow and no environment; no review on GitHub; remote results `no_ci`: the combined status that GitHub reports as `pending` with no status at all is read as "no CI", not as waiting |

## Live writes

Only the development pull requests of this repository are written to; no
test pull request was created here. The pilot of P6 wrote branches, pull
requests and merges in a private sandbox repository through the installed
plugin (`VERIFICATION.md`, section 5).

| Write | Through | Result |
| --- | --- | --- |
| Pull request #3 (phase P2) opened | `RestGitHub.find_pull`, then `RestGitHub.create_pull` (`POST /repos/{owner}/{repo}/pulls`) | created; the answer was read back as typed facts: head and base commit, state `open` |
| A comment on pull request #3 | `RestGitHub.create_comment` (`POST /repos/{owner}/{repo}/issues/3/comments`) | created; the answer named the comment and its author |

## How to check the cloud column yourself

1. Add the plugin to your Claude account (the route is in `docs/GUIDE.md`,
   "Claude Code on the web"), or commit the repository-level fallback.
2. Start a cloud session on a repository of yours.
3. Run `/gvidanto:doctor`.
4. Expected: session kind `cloud`; `env.graphql` is `UNSUPPORTED`;
   `github.auth` is `PASS` or `NOT_RUN` with "unverified"; `github.repo` and
   `github.target` are `PASS`; the summary ends with "Nothing was changed."

## How to check the Manager and the subagents yourself

The row "Manager launches the plugin's subagents" was run in a local session
only. The same steps check it in a cloud session, or with another model.

1. Make a Git repository to throw away, with one commit and a few files.
2. Start Claude Code in it with the plugin loaded, for example
   `claude --plugin-dir <path to a checkout of this repository>`.
3. Run `/gvidanto:start Add report export --simulate`, answer the questions
   it shows and allow the checks to run.
4. Expected: the session starts `gvidanto:planner`, shows its questions and
   waits. After the answers it shows a plan, then starts
   `gvidanto:implementer` and `gvidanto:reviewer`, and ends by putting one
   decision to you. The journal
   `.gvidanto/projects/<run>/events.jsonl` holds, in this order,
   `run_started`, `survey_recorded`, `answers_recorded`, `plan_recorded`,
   `plan_shown`, `phase_prepared`, `implemented`, `verified`, `pr_opened` and
   `review_recorded`; a second round of questions adds events between them.
5. Expected as well: your branch did not move, nothing was pushed, and the
   only pull request is an entry in `.gvidanto/sim/pulls.json`.

Last updated in phase P7.
