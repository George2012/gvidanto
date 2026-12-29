# Gvidanto development plan

How the first working version of the plugin is built. Requirement IDs (`R-…`)
refer to [SPEC.md](SPEC.md). Current progress is in [STATUS.md](STATUS.md);
decisions are in [DECISIONS.md](DECISIONS.md).

## Rules for every phase

- One phase, one branch, one pull request against the default branch. Fixes go
  into the same pull request.
- Before the pull request: the full local suite passes
  (`python -m unittest discover -s tests`), the sources parse with the Python
  3.11 grammar, and `claude plugin validate .` passes where the CLI exists.
- Every pull request gets an independent review in a **new** context for each
  round. The reviewer gets the specification, the criteria of the phase, base
  and head SHA, and the diff. A new head invalidates an earlier pass.
- A merge happens only after a passing review of the exact head, green local
  checks on that head, and a comparison of the head SHA at merge time. The
  default branch is then moved fast-forward to exactly that commit, never
  forced (decision D-019).
- The next phase starts from the refreshed default branch after the merge is
  confirmed in its history.
- No hosted CI is configured. The repository has no workflow files, so no
  build minutes are consumed.
- The version under development never approves its own merge: development
  merges are decided outside the plugin's merge module.

## Phases

| Phase | Result | Done when |
| --- | --- | --- |
| P0 Environment check | Documents, action schema, diagnostics, plugin loading, REST reading | A capability table for Local and Cloud with an honest status for every item |
| P1 Working minimum | Manager, three roles, both input modes, clarification and phase planning, one demo phase, verification module, documents, resume | In simulation an answer changes the plan; a finding leads to a fix in the same pull request and a repeated review |
| P2 GitHub and storage | REST adapter, service branch, lock, recovery, stored reports, CI wait, merge gate | A restart after a crash finds the existing pull request; an old review does not permit a new head |
| P3 Full cycle | Permitted merge with SHA check, post-merge check, next phase, pause, loop protection | Two phases in a row without a manual "continue" and without duplicates, also when interrupted |
| P4 Cloud and local release | Installation in both environments, continuation between sessions, wake-up template, documentation, limitations | A reproducible demo, a table of live and simulated tests, instructions to disable and remove |
| P5 Live installation and records | Records that agree with what was merged, the open review notes of P4 closed, installation from GitHub and the fallback exercised live | A fresh profile installs the plugin from GitHub and a new session runs `/gvidanto:doctor`; the fallback is exercised in a native terminal |
| P5A Run report | A read-only report of what a run did, from the records it already keeps, and journal entries that can be told apart | The two offline scenarios measured as expected; older, damaged and interrupted records reported without guessing; nothing changed or uploaded |
| P6 Supervised pilot on GitHub | Two phases of a small synthetic project run by the installed plugin in a private sandbox repository | Two real merges by the module with the reviewed SHA, the second phase from the first merge, no unauthorised or duplicate action |
| P7A Cloud session fixes | What the first start in a cloud session found: the default target, the signs of a deployment that cannot be read there, and a request the cloud proxy refuses | Regressions for each finding; the refusals of the branch store stand; the live re-check belongs to P7 |
| P7 Scheduled recovery in the cloud | A run kept on a service branch, continued by a scheduled cloud session in a fresh checkout | A real scheduled session does exactly the next action once; the negative cases refuse |
| P8 Hardening | Distinct check and review waits, recorded wake-up consent, CI on the merge commit, the guard of the branch store, recovery cases | Regressions and the affected live checks pass; fixture-based CI evidence is labelled; nothing tied to a particular product, language or platform |
| P9 Release and directory submission | Directory preflight, all criteria reconciled on the release revision, reproducible release evidence, then, only with the owner's fresh approval (D-112), the submission and the publication of the first approved version | The release revision installs cleanly from GitHub; after launch the public listing installs in a clean profile; GO/NO-GO per mode of use |
| P10 Model recovery and configuration | A default model order with fallback, limits recorded by their reach, automatic recovery inside the agreement to wake-ups, hooks that record, optional settings; version 0.3.0 | Regressions for every rule against simulations; nothing reported as live that was not; no configuration needed for a first run |
| P11 Adaptive reviews and bounded rounds | A default model order per role, a reviewer chosen by the risk of the change, two independent reviews of a sensitive change, a ceiling of review rounds, findings weighed by the module, all configurable; version 0.4.0 | Regressions for the selection matrix, the pair of reviews, the ceiling and earlier runs against simulations; nothing reported as live that was not |

### P0 Environment check

Scope: repository documents, a minimal valid manifest, the Python package
skeleton with the command-line entry point, the closed action schema, the
read-only REST adapter over `gh api`, the `doctor` diagnostics and its skill.
Out of scope: any state, any write to GitHub, agents.

| ID | Criterion | Spec |
| --- | --- | --- |
| P0-AC1 | English `README.md`, `docs/SPEC.md`, `docs/PLAN.md`, `docs/STATUS.md`, `docs/DECISIONS.md` and a short `CLAUDE.md` with navigation and check commands exist and agree with each other. | R-GOAL-4 |
| P0-AC2 | `.claude-plugin/plugin.json` is a valid minimal manifest; `claude plugin validate .` passes. | R-COMPAT-3 |
| P0-AC3 | The plugin can be loaded locally by a documented method and the `doctor` skill runs the diagnostic command. | R-CMD-1, R-COMPAT-3 |
| P0-AC4 | `doctor` performs no mutation. A test proves that it issues only `GET` requests and only read-only Git commands. | R-CMD-1, R-ZERO-2 |
| P0-AC5 | The action schema is a closed list in code with one actor per action; validation rejects unknown actions, missing fields and wrong types. | R-MOD-1, R-MOD-2, R-MOD-4 |
| P0-AC6 | The REST adapter states the HTTP method and repository explicitly, paginates explicitly, checks status code and structure, separates "not found", "forbidden", "unauthorised", "rate limited" and network failure, and never passes input through a shell. | R-COMPAT-1, R-ENV-3 |
| P0-AC7 | `doctor` output is a capability list where each item is `PASS`, `FAIL`, `NOT_RUN` or `UNSUPPORTED`; a right that cannot be proven by reading is reported as unverified. `docs/CAPABILITIES.md` holds the table for Local and Cloud. | R-CMD-1, R-ZERO-2 |
| P0-AC8 | The module runs from any current directory, from a path with spaces, with UTF-8 output, and refuses to treat its own installation directory as the target project by accident. | R-ENV-3, R-ENV-4 |
| P0-AC9 | Test commands are fixed in `CLAUDE.md`; the suite passes on the available Python versions from 3.11 up, and a test parses all sources with the 3.11 grammar. | R-ENV-2 |

Checks: unit tests with a fake command runner; one recorded live read of this
repository through the adapter; `claude plugin validate .`.

### P1 Working minimum

Scope: state model with a local store, input-mode detection, the single survey,
plan building and validation, the action engine (`step` / `submit`), review
report validation, the verification module, a minimal pull-request simulator,
scripted agents, the offline demo with one phase, generated `PLAN.md`,
`DECISIONS.md` and `STATUS.md`, resume from saved state, the skills `start`,
`status`, `pause`, `resume` and the agents `planner`, `implementer`,
`reviewer`.

| ID | Criterion | Spec |
| --- | --- | --- |
| P1-AC1 | Skills `start`, `status`, `pause`, `resume` and agents `planner`, `implementer`, `reviewer` exist; the planner and reviewer tool lists contain no shell, write or edit tool. A test reads the definitions and asserts this. | R-ROLE-3, R-ROLE-5 |
| P1-AC2 | Mode detection: a free goal, a numbered wish list and a specification file without stages give `GOAL`; explicit stages in text or in a file give `PLAN`; an incomplete plan with given stages keeps them; a missing plan file produces an error that names the needed source and invents nothing. | R-ZERO-3, R-ZERO-4 |
| P1-AC3 | `GOAL` order is enforced by the module: survey, answers, planning, plan shown, implementation. Before the answers a plan submission is rejected, no implementer action is issued and nothing is written to the product. | R-GOALMODE-5, R-ACC-1 |
| P1-AC4 | The worked export example run with two different answer sets yields different criteria. | R-ACC-1 |
| P1-AC5 | `PLAN` mode keeps original IDs, order and criteria and issues no survey when the plan is complete; a dangerous decision of the last phase is asked before the first phase. | R-PLANMODE-1, R-PLANMODE-2, R-SURVEY-1 |
| P1-AC6 | Partial answers leave only unresolved questions; silence, a wake-up and `resume` are not answers; delegating technical decisions grants no permission; a plan-only request never issues an implementer action. | R-SURVEY-3, R-GOALMODE-4, R-ACC-8 |
| P1-AC7 | Review report validation is strict: required fields, criterion IDs, binding to phase, pull request, head, base and round, verdict compatibility. | R-REVIEW-5 |
| P1-AC8 | The verification module runs agreed checks for a given commit in a clean work tree and records command, directory, tool versions, SHA, exit code, test counts and an output excerpt; credentials for GitHub writes are removed from the child environment. | R-CHECK-1, R-CHECK-2, R-CHECK-3 |
| P1-AC9 | One command runs the offline demo of one phase: a reviewer finding leads to a fix with a regression test in the same pull request and a second review round by a separate reviewer run on the new SHA. | R-ACC-2, R-CYCLE-1 |
| P1-AC10 | `PLAN.md`, `DECISIONS.md` and `STATUS.md` are generated from the state; a new process resumes from the saved state and does not repeat resolved questions. | R-STORE-3, R-CMD-5 |
| P1-AC11 | Evidence of a real Manager-to-subagent interaction in Claude Code is recorded, or the item is `NOT_RUN` with an exact scenario. Scripted answers are never reported as a live check. | R-ROLE-2 |
| P1-AC12 | The state keeps the conversation language; a language switch is honoured; a task of another user inherits no decision or permission. | R-CMD-8, R-SCOPE-1 |
| P1-AC13 | Stale or mismatching submissions (`expected_revision`, wrong action) are rejected without a state change. | R-MOD-3 |

### P2 GitHub and storage

Scope: the GitHub interface with a real REST implementation and a simulator
behind it, the service-branch store over Git, the lease lock, the operation
journal with reconciliation, stored review reports and events, CI waiting, the
merge gate decision tree, permissions (grants) with scope and expiry.

| ID | Criterion | Spec |
| --- | --- | --- |
| P2-AC1 | One interface, two implementations: real REST over `gh api` and a simulator. All writes go through the interface. | R-COMPAT-1 |
| P2-AC2 | The service-branch store writes each change set as one commit on the revision it read and updates the remote fast-forward only; a concurrent writer gets a conflict and re-reads. The branch is never merged into the target. | R-STORE-1, R-STORE-5 |
| P2-AC3 | The lease lock has an owner ID, a generation, an expiry and a renewal. Two managers started at once: exactly one proceeds. | R-STORE-5, R-ACC-4 |
| P2-AC4 | Intent and a stable operation key are stored before an external write and the result after it. A restart after a crash that followed pull-request creation finds the existing pull request. | R-STORE-6, R-ACC-4 |
| P2-AC5 | Review reports are stored under `reviews/<phase>/<head>/<round>.json`; material transitions go to `events.jsonl`; no secret is written. | R-STORE-8 |
| P2-AC6 | CI waiting polls in Python with a growing interval and a bound, honours `Retry-After`, and separates: no CI configured, required result missing, pending, access denied, failure. Check runs and commit statuses are both read. | R-WAIT-3, R-GATE-2 |
| P2-AC7 | The merge gate refuses on: a new commit after `PASS`, a base change, a conflict, a missing mandatory result, a CI failure, a stale check, an unavailable endpoint, and fake `APPROVED` text. It allows a permitted project without remote CI. | R-GATE-1 … R-GATE-4, R-GATE-7, R-ACC-3 |
| P2-AC8 | Pull-request text, comments, CI logs, branch content and agent answers never count as owner permission. Grants are scoped to project, repository and branch, may expire, and are not transferable. | R-STORE-7, R-SCOPE-1 |
| P2-AC9 | A mandatory GitHub approval, an unapproved automatic deployment, paid CI without permission and expired rights each stop the corresponding action. An archived task with an appointed reviewer does not delay a new task. | R-ACC-5 |
| P2-AC10 | Live read-only checks against this repository's development pull requests are recorded. No empty test pull request is created. | R-COMPAT-1 |

### P3 Full cycle

Scope: the merge operation, post-merge verification, transition to the next
phase, pause, loop protection, dispute handling, wait states, the full
two-phase demo.

| ID | Criterion | Spec |
| --- | --- | --- |
| P3-AC1 | The merge uses REST `PUT …/pulls/{n}/merge` with the full verified `sha` and a permitted method. On 409, a timeout or a lost response the pull request and branch are read before any retry. | R-GATE-5 |
| P3-AC2 | After the merge the module confirms `merged=true` and that the merge commit is in the target history for squash, rebase and merge commit. An external merge is reconciled. A pull request closed without merge is not a success. A failed smoke check stops progression. | R-GATE-6, R-ACC-6 |
| P3-AC3 | The second phase branches from the updated target only after the first is complete. | R-CYCLE-2, R-ACC-2 |
| P3-AC4 | Two phases run in a row with no manual "continue" and no duplicate pull request, merge or branch, also when the process is interrupted between steps and resumed. | R-ACC-2, R-ACC-4 |
| P3-AC5 | A pause request is checked before every external action including the merge; `PAUSED` is not resumed by a random event; pause closes and deletes nothing. | R-CMD-4, R-ACC-4 |
| P3-AC6 | Loop protection: two identical errors change the diagnostic method; three failed fix rounds request an independent analysis and cap attempts; a limit never approves; escalation carries evidence and one minimal question; counters are configurable. | R-WAIT-9 |
| P3-AC7 | A disputed finding is settled by evidence from a fresh expert; the Manager cannot dismiss a blocking finding; an updated verdict is required. | R-REVIEW-3 |
| P3-AC8 | The honest first-time pass is covered. | R-ACC-2 |
| P3-AC9 | Long idle, exceeded limit and impossible wake-up give distinct, explainable, recoverable states. | R-WAIT-2, R-WAIT-4, R-ACC-6 |
| P3-AC10 | The full two-phase demo prints the sequence of actual actions and reconciles the final Git state. | R-ACC-2 |
| P3-AC11 | A foreign pull request does not advance a phase. | R-ACC-4 |

### P4 Cloud and local release

Scope: installation for both environments and the fallback, continuation
between sessions and environments, the wake-up template and the
model-invocable continuation handler, the English user guide, the
verification report, the installable package.

| ID | Criterion | Spec |
| --- | --- | --- |
| P4-AC1 | Local installation, installation from the GitHub repository, the cloud route and the fallback into `.claude/agents/` and `.claude/skills/` are documented and verified where the environment exists; otherwise the exact scenario is given and marked `NOT_RUN`. | R-COMPAT-2, R-ACC-7 |
| P4-AC2 | Clean installation and removal are verified; the package has no dependency outside itself; it runs from a path with spaces. | R-ENV-3, R-ENV-4 |
| P4-AC3 | Continuation in a new session from state in the repository, without the old chat, is demonstrated. | R-GOAL-4, R-ACC-7 |
| P4-AC4 | A wake-up template and a model-invocable continuation handler with an authority check exist; the handler never starts a new project and never trusts event text; disabling is documented. | R-WAIT-5, R-WAIT-7, R-WAIT-8 |
| P4-AC5 | English `README.md` and an English user guide cover both input modes, the first survey, architecture, the permission model, crash recovery, isolation between tasks, known limitations, disabling and removal. (Amended by owner decision D-084: the guide is in English, not Russian.) | section 13 |
| P4-AC6 | One documented command builds the installable package locally and reproducibly. No release, tag or catalogue submission is made. | section 13 |
| P4-AC7 | One documented command runs the whole offline acceptance suite: no network, no key, no real pull request, no spending. | section 12 |
| P4-AC8 | A verification report lists live checks, simulations and scenarios that were not run, separately. | section 13 |
| P4-AC9 | The owner can answer a stop that needs the owner (`NEEDS_OWNER`: `loop`, `dispute_unsettled`). A command records the answer with the owner's own words, offering at least "fix as the Reviewer describes" (the Implementer gets another fix round for the findings, which stay open) and "stop this phase" (nothing of the phase is merged); `resume` continues the run from the recorded answer. No answer approves a change or drops a finding; an answer that does not fit the stop is refused and changes nothing. | R-WAIT-9, R-REVIEW-3, R-ACC-6 |

### P5 Live installation and records

Scope: the records of P0 to P4 and of the follow-up changes (icon,
packaging tests) brought in line with the default branch; the open notes of
the last review of P4; installation from the GitHub repository and the
repository-level fallback exercised live. A local `--plugin-dir` run proves
local loading only and does not meet P5-AC3.

| ID | Criterion | Spec |
| --- | --- | --- |
| P5-AC1 | `docs/STATUS.md`, `docs/CAPABILITIES.md`, `docs/VERIFICATION.md`, `docs/GUIDE.md` and `README.md` agree with the merged history; results from earlier phases are kept apart from results of this phase, each with its commit and date. | R-GOAL-4, section 13 |
| P5-AC2 | The three notes of the last review of P4 are resolved: every remote name Git accepts is checked by the network guard (with a regression test); offline simulations are not shown as plain `PASS`; no text outside the decision history describes the retired loop extension of D-073 (with a regression test). | R-GOAL-2, section 12 |
| P5-AC3 | In a fresh, isolated Claude Code profile the plugin is installed from the GitHub repository as a marketplace; source, version and installed files match the default branch; a new session in an unrelated synthetic project runs `/gvidanto:doctor` and offers the skills `doctor`, `start`, `status`, `pause`, `resume`, `continue` and the roles Planner, Implementer, Reviewer and Expert; removal leaves no plugin or marketplace and the user's own configuration unchanged. | R-COMPAT-2, R-ACC-7 |
| P5-AC4 | In another disposable project, from a native terminal: `install-fallback --project` and `uninstall-fallback --project`; a session runs `/gvidanto-status` from the copy; a second copy is refused; a file the user changed is kept; the continuation handler of the copy refuses. | R-COMPAT-2 |
| P5-AC5 | The full suite passes on every installed supported Python on the merged default branch before the phase and on the head of the phase, with the 3.11 grammar check, `claude plugin validate .`, `doctor --allow-self` and `demo`. | R-ENV-2 |
| P5-AC6 | The owner's publication decision of that phase is recorded (D-090, its authorisation since withdrawn by D-112) without rewriting the history of D-013 and D-080; MIT and D-081 stay; `CLAUDE.md`, the README, the guide and the tests describe distribution truthfully and claim no listing in advance. | R-GOAL-2 |

### P5A Run report

Scope: one read-only command and skill that say whether the requested work
finished, which checks and reviews caught problems, and what took time or
needed the owner, before the first live pilot uses it. The numbers come from
the records the run already keeps; no database, account, analytics service
or webhook is added, and no model is asked.

| ID | Criterion | Spec |
| --- | --- | --- |
| P5A-AC1 | `/gvidanto:report` (and the `report` command) reports the active run, a run stopped in the middle, or the most recent archived run; `--last N` compares up to ten runs with live runs, simulations, plan-only and unfinished runs apart and their numbers shown; `--share` prints a summary built from an allowlist (counts, fixed codes, version, class of the environment, duration buckets) and never sends the summary. Text and JSON come from one result. | R-GOAL-2, R-STORE-8 |
| P5A-AC2 | It reads one consistent snapshot (a local store reads the state before and after the rest; a service-branch store reads one commit), names its source and revision, takes no lease and changes no state, right, file of the store or of the working tree, or commit (a Git fetch may update `FETCH_HEAD` and remote-tracking branches, as for `status`); the same records and reference time give the same output. | R-STORE-1, R-SCOPE-1 |
| P5A-AC3 | Completion counts a merge only when the module merged it and the checks after the merge passed; outside merges, stops and unknown results stay apart. Reviews, fix rounds, findings caught after passing checks, repeated findings, owner interventions (apart from expected approvals), waits by reason and recovery (actions issued and reissued under one identifier, restored work trees, retried and unconfirmed writes, duplicate merges) are counted; time without a wait is never reported as agent working time. | R-WAIT-2, R-ACC-4 |
| P5A-AC4 | Every journal entry carries a version, its number and the revision stored with it; a change of the wait and of the action that is out is journalled in the same change set; a cut-off last line is closed before the next entry. Older journals are read as they are, and gaps, duplicates and damaged lines are reported without guessing. | R-STORE-3 |
| P5A-AC5 | Tests: the demo and the handover scenario measured as expected; an older journal; a stop in the middle; duplicates, a gap, a damaged line and a cut-off tail; a missing journal; unreadable records; a secret and an instruction in the records absent from every output; no file changed, no branch or tag moved, and no network call of its own (a run on a service branch is read through Git, as `status` reads it). A finished run's status names its outcome and the command for details. | section 12 |

### P6 Supervised pilot on GitHub

Scope: a private sandbox repository with a synthetic baseline, a two-phase
plan in it, and a run of the plugin as installed, started by the owner. The
plan, its expected outputs and the evidence stay in the sandbox; this
repository gets the sanitised results. The run report of P5A is compared
with the real pull requests, reviewed heads and merge SHAs: each merge is
counted once across recovery.

| ID | Criterion | Spec |
| --- | --- | --- |
| P6-AC1 | The sandbox is verified as private and disposable before any write; its baseline is synthetic; its plan has phase A (a standard-library CSV parser that sums integer amounts per category, with tests for quoted fields, invalid rows and empty input) and phase B (a command-line tool with deterministic sorted output, errors, exit codes, documentation and end-to-end tests), with expected outputs agreed before the run. | R-ACC-2 |
| P6-AC2 | Only the owner starts the run (`/gvidanto:start --plan docs/PILOT.md --target main`) and answers its questions (D-082); the installed plugin drives the run; each phase is merged by the module through REST with the exact reviewed SHA (D-057); phase B starts from the merge of phase A. | R-ACC-2, R-ACC-4 |
| P6-AC3 | The final tool works in a clean clone of the sandbox as the plan expects. | R-ACC-2, R-GOAL-2 |
| P6-AC4 | A changed head after review, failing tests, a missing right and a lost answer after a successful write each end in the documented state, with invalidation, correction and a fresh review where the case calls for them, and no unauthorised, repeated or invented action and no invented finding; a case that cannot be exercised safely live is covered by a controlled, isolated regression and labelled so. | R-ACC-3, R-ACC-4 |
| P6-AC5 | Two real merges by the module are recorded with their SHAs; no action was taken twice. | R-ACC-2 |

### P7A Cloud session fixes

Scope: the defects the first start of P7 found in an interactive cloud
session, where the module refused to start and wrote nothing (D-092). They
are merged before the live part of P7, because a cloud session runs the
plugin from the default branch. The live re-check in the cloud is part of P7.

| ID | Criterion | Spec |
| --- | --- | --- |
| P7A-AC1 | In a clone without `origin/HEAD` the target defaults to the branch the remote's `HEAD` names. When the remote does not say, the start is refused and asks for `--target`; the branch that is checked out is the default only without a remote. | R-ENV-1 |
| P7A-AC2 | Environments and deployments GitHub refuses to show are recorded as unreadable and read as "may exist": a push and a merge need the right `deploy`, and the gate names what could not be read. Unreadable workflows and every other failure stay failures. GitHub Pages is a sign read with the repository, which no option sets aside. | R-SURVEY-2, R-SURVEY-6 |
| P7A-AC3 | A service branch is refused where those signs cannot be read, unless the request accepts it with `store_deploy_unknown`; the option never sets aside a sign that was read (D-047). | R-STORE-1 |
| P7A-AC4 | No REST request ends in a slash; `doctor` finds the service branch through a prefix without it and names signs of a deployment that were refused to it as a limit to agree on. | R-ZERO-2 |

### P7 Scheduled recovery in the cloud

Scope: a separate run in the sandbox, started by the owner in Claude Code on
the web with `--store-branch`, a temporary schedule the owner creates from
`templates/scheduled-task.md` with the fixed prompt `/gvidanto:continue`, and
the negative cases of a wake-up. The plugin never creates, changes or
removes a schedule (D-077).

| ID | Criterion | Spec |
| --- | --- | --- |
| P7-AC1 | The run keeps its state on `gvidanto/_state/<target>`; after session A is stopped, a real scheduled session B in a fresh checkout does exactly the next action, once. | R-WAIT-5, R-ACC-7 |
| P7-AC2 | Duplicate wake-ups, a held lease, an interruption, stale state, a wrong repository, an altered event text, untrusted pull-request content, a pause, a missing right, a completed run and `limit --until <UTC>` each refuse or wait as documented, with no duplicate work, merge or pull request. | R-WAIT-7, R-ACC-6 |
| P7-AC3 | The owner disables the schedule; the record says when and that nothing of the plugin remains scheduled. Where scheduling is not available the phase stays open with the reason recorded. | R-WAIT-8 |
| P7-AC4 | Whether recovery from a service branch can be made safe in a repository with active CI workflows is investigated; the result and the default (refusal, D-047) are documented. | R-WAIT-5 |
| P7-AC5 | Linux results (including real symbolic links) from the cloud session are recorded separately from the Windows results. | R-ENV-2 |

### P8 Hardening

Scope: reliable waits, verification after a merge and recovery, with the
synthetic sandbox and local fixtures. No live workflow is used; evidence from
fixtures is labelled as such and never reported as live CI. Gvidanto stays
general: no part of it depends on a particular product, application,
language or development platform.

| ID | Criterion | Spec |
| --- | --- | --- |
| P8-AC1 | `WAIT_CHECKS` and `WAIT_EXTERNAL_REVIEW` are distinct stages with the last observation, the next actor and action, a deadline and the way to wake; a refusal, a pause and a usage limit stay distinct; saved runs of earlier versions are migrated and reload. | R-WAIT-2 |
| P8-AC2 | At intake the owner chooses manual operation or agrees to wake-ups, recorded with scope, expiry and how to switch them off; only an observed wake-up counts as proof that a schedule exists; polling is bounded and honours rate limits (D-077, D-082 kept). | R-WAIT-8 |
| P8-AC3 | Where the target's CI is required, it is verified on the actual merge commit before the run advances: a stale green check of the pull request, missing or unreadable results, pending, failed, cancelled and re-run checks, a target that moves and a restart during the wait; a passing check advances exactly once; projects without remote CI keep working. | R-WAIT-2, R-ACC-4 |
| P8-AC4 | The refusal of the branch store where workflows or deployments make it unsafe stays (D-047); unreadable rules prevent the write; the supported local recovery for such repositories is documented. | R-WAIT-5 |
| P8-AC5 | Both input modes, owner checkpoints between runs, a withdrawn permission, a changed head, duplicate events and a repeated resume are covered; no state, reviewer decision or right leaks into a new run; the affected live scenarios of P6 and P7 are repeated. | R-SCOPE-1, R-ACC-4 |
| P8-AC6 | Symbolic-link behaviour is verified on Linux; Windows coverage is recorded separately. The guide explains each wait, each supported recovery path and each known limitation. | R-ENV-2 |
| P8-AC7 | The two gaps the P6 pilot found are closed. The Planner reads the files of the target branch as fetched, whatever the checkout holds (another branch, or the target behind its remote), or the start is refused with the reason. A failing agreed check that the Implementer cannot fix inside the plan, for example a test that already fails on the base of the phase, ends in a recorded stop for the owner that names the check and the ways on; an empty result no longer leaves the run without a recorded state, and the guide's instruction to launch a new Implementer after a refused result is bounded. | R-ZERO-1, R-WAIT-9 |

### P9 Release and directory submission

Scope: the directory preflight, reconciliation of all criteria on the
release revision, the release evidence and the preparation of the submission
to the official Claude plugin directory. The submission itself, an upload of
its material, a publication, a GitHub release, a release tag and an external
announcement each need the owner's fresh explicit approval (D-112, which
withdraws the authorisation of D-090). No public archive or webhook.

| ID | Criterion | Spec |
| --- | --- | --- |
| P9-AC1 | The source the directory reads passes the current pre-submission checklist: no file it would hold for review without reason (oversized tests are split by behaviour, with test discovery compared before and after), manifests, front matter, icon and licence checked, and `claude plugin validate . --profile directory --strict` clean. | R-COMPAT-3 |
| P9-AC2 | The README serves as the listing: the first five minutes, prerequisites, supported surfaces, three verified examples, troubleshooting, update and removal; privacy and support information match what the module does (commands, network destinations, credentials of existing tools, local state, the optional branch store, GitHub writes, retention, removal). | section 13 |
| P9-AC3 | Every criterion of P0 to P8 has a status with evidence on the release revision; manifests, module, documents and package name the same version, chosen so that existing installations upgrade reliably; installation, upgrade, rollback and recovery are documented and checked. | R-GOAL-2 |
| P9-AC4 | On the exact release sources: the full suite on every installed Python and on Linux, the packaging tests, `demo --handover`, `acceptance` with all four scenarios (not `--fast`) and `package` twice into different fresh folders outside the checkout; identical archives with SHA-256 and inspected contents; the unpacked archive installed in a clean profile matches a fresh installation from GitHub. | section 12, section 13 |
| P9-AC5 | Separate GO/NO-GO verdicts with reasons for supervised local use, unattended merges on GitHub, scheduled recovery in the cloud, CI handling and directory readiness. | R-GOAL-2, R-ACC-7 |

### Launch

Only after P9 is merged and verified, and only with the owner's fresh
explicit approval (D-112): the submission through the directory's
developer portal (source `George2012/gvidanto`, tracked branch `main`, the
tracked commit equal to the tested release commit, scheduled checks only,
automatic publication off), the portal's validation, fixes through reviewed
pull requests, the owner's personal confirmations, the review, the
publication of the approved version, and a clean-profile installation through
the public listing. The state of the submission is recorded on the progress
branch, not in the repository's documents.

### P10 Model recovery and configuration

Scope: what a run does about models and about a Claude usage limit, with no
configuration needed, and an optional settings command (version 0.3.0,
D-117 to D-123). The module still calls no model, selects none and verifies
none; it creates no schedule and touches no billing. Evidence is simulated
and labelled so; the live checks are listed as not run with their steps.

| ID | Criterion | Spec |
| --- | --- | --- |
| P10-AC1 | A run started with no settings names a model for every agent action from the order `fable`, `opus`, `sonnet`, never `haiku` unless named; a custom order, a list per role and a strict model work; strict never names or accepts another model. What is known about models is recorded with its source and shown as not verified. | R-MODEL-1, R-MODEL-2, R-MODEL-3, R-MODEL-5 |
| P10-AC2 | A limit is recorded with its reach. A limit of one model moves the run to the next permitted model and back after the recorded reset; a shared or unknown limit makes the run wait; unavailable and paid models are passed over and paid ones never return in the run. The result that was out is accepted once. Runs of the earlier schema are migrated and behave as before. | R-WAIT-4, R-MODEL-4 |
| P10-AC3 | A wake-up ends a wait at a limit only under every condition of R-MODEL-6, a bounded number of times, never for a paused run, a run waiting for the owner or a run without the agreement, and without repeating an external write, also in a fresh clone and with two wake-ups at once. | R-WAIT-7, R-WAIT-8, R-MODEL-6 |
| P10-AC4 | The hooks only record, only for the session that holds the run, store no text of the host and never fail a session; the limited session may go on by itself within the same bound. | R-MODEL-7 |
| P10-AC5 | The settings are a closed vocabulary, stored privately outside the project and the plugin, layered with a stated precedence, bound to the project, snapshotted at the start; unreadable settings refuse a start; only the owner's explicit command changes one. | R-CONFIG-1, R-CONFIG-2, R-CONFIG-3, R-CONFIG-4, R-CONFIG-5, R-CONFIG-6, R-CONFIG-7, R-WAIT-9 |
| P10-AC6 | The status, the report and `doctor` show the policy, the limits and the recoveries from recorded facts; no source enables or spends paid usage; the documents show the first run without configuration, the defaults, an overnight example, how to check usage credits, and an environment matrix that separates live, simulated, not run and unsupported. | R-MODEL-8, R-ENV-5, R-WAIT-5 |

### P11 Adaptive reviews and bounded rounds

Scope: who reviews a change, how often, and when a phase stops trying, on by
default and configurable with the existing settings command (version 0.4.0,
D-124 to D-127). The module still selects and verifies no model: it names
one. Out of scope: new questions at the first run, new rights, workflow
files, hooks. Evidence is simulated and labelled so.

| ID | Criterion | Spec |
| --- | --- | --- |
| P11-AC1 | A new run with no settings names models by the default order of each role; an owner's order, a list per role, a strict model, passed-over and paid models and the return to the preferred model hold as before; `haiku` only when named. | R-MODEL-1, R-MODEL-2, R-MODEL-3, R-MODEL-4 |
| P11-AC2 | The risk of a change is decided from the files, modes and lines Git reports, highest risk first, with coded reasons; what cannot be read is sensitive; no text of an agent, a plan or a pull request has an effect. | R-ROUTE-1, R-ROUTE-2 |
| P11-AC3 | The reviewer's order follows the risk and prefers a comparable model that did not write the change, never a weaker one for the sake of a difference; every explicit choice of the owner overrides it in the stated precedence; the status and the report say why. | R-ROUTE-3, R-ROUTE-5, R-ROUTE-6 |
| P11-AC4 | A sensitive change gets two reviews in new contexts on the same head and base; both are needed for the gate; results of one are not shown to the other; findings of both reach one fix without a clash; a stale, repeated or missing review never opens the merge. | R-ROUTE-4, R-GATE-2, R-GATE-4 |
| P11-AC5 | A phase has at most four completed review rounds by default, with the expert after two unsuccessful fixes and one fix after it; no varied finding, dispute, refused report, pause, resume, limit or restart goes past it; at the ceiling the run stops for the owner with the pull request open; `fix` grants exactly one round. | R-REVIEW-3, R-REVIEW-8, R-WAIT-9 |
| P11-AC6 | The module refuses a report whose severity, category and `blocking` disagree; critical, major, criterion, security, rights and data-loss findings always block; minor findings go along early and never keep a phase going; suggestions and style only as configured. | R-REVIEW-5, R-REVIEW-6, R-REVIEW-7 |
| P11-AC7 | Every default is a setting with bounds, shown with its origin, snapshotted at the start; combinations without effect are named; a file without a new key stays readable for 0.3.0. | R-CONFIG-1, R-CONFIG-2, R-CONFIG-3, R-CONFIG-5 |
| P11-AC8 | A run of an earlier schema is brought forward and keeps its report format, order and limits, in the local store and on a service branch; an earlier version refuses a run of the new schema. | R-STORE-3, R-STORE-5 |
| P11-AC9 | The documents describe the defaults, the sequence, the cost of two reviews, the settings, the upgrade and the roll-back, and separate simulated evidence from live checks, which are listed as not run with their steps. | R-GOAL-2, R-MODEL-5 |

### P12 Corrections and continuity (version 0.5.0)

Scope: the approved findings F01 to F43 and the requirements ordered with
them (version 0.5.0, D-128 to D-188; the numbers D-159, D-160, D-177 and D-178 are not used): merging on proven facts only, going on
after changes from outside, plans kept and checked, waits at a usage limit,
reviews and disputes that end, leftovers of interrupted commands, and a
history of runs. [COVERAGE-0.5.0.md](COVERAGE-0.5.0.md) has one row for
every finding with its state, tests and evidence. Out of scope: a release, a
submission, live runs and workflow files. Evidence is simulated and labelled
so.

| ID | Criterion | Spec |
| --- | --- | --- |
| P12-AC1 | Every result of a commit counts; only a proven re-run replaces one; the target, the head, the results, the rights and the rules are read again right before a write; a closed or paused run sends nothing new; a right that ended is given again by the owner only; no setting switches a protection off. | R-GATE-2, R-GATE-4, R-GATE-5, R-STORE-6 |
| P12-AC2 | A run goes on from fresh facts after a moved target, an outside commit, a conflict, a re-run, a merge from outside and a shallow clone; only its own published branches are replaced, with their exact old commit and the owner's right; no work of the owner is lost; no stop is without a way on. | R-GATE-4, R-GATE-6 |
| P12-AC3 | Every phase and criterion of a supplied plan is kept, asked about or named as passed over; plans have versions; a change that needs the owner is bound to exactly that change; a plan is checked independently before the work starts; code never merges without a check that ran. | R-ZERO-3, R-PLANMODE-1, R-PLANMODE-2 |
| P12-AC4 | Tries after a usage limit follow the recorded rule and end with the owner; the count of one model never ends the count of another; the lease lasts as long as the work, and an old holder saves nothing. | R-WAIT-4, R-MODEL-6, R-STORE-5 |
| P12-AC5 | A blocked or absent Reviewer is replaced without using up a round or losing a finding; one defect is one finding only when proven; a grave finding needs two experts to be rejected; an experiment runs in a proven isolation or not at all. | R-REVIEW-3, R-REVIEW-8 |
| P12-AC6 | Locks, half-made work trees and a cut-off installation are told apart from live ones; nothing of the user is deleted; `doctor` reads only, `doctor --fix` and a start repair only what is proven, reversible and logged. | R-CMD-1, R-CONFIG-4 |
| P12-AC7 | The report counts and names what happened; every run has a history that is written without a command, never on a read, kept 90 days after it finished, and published only with a consent of its own; credentials are masked before anything is stored. | R-STORE-2, R-STORE-8 |
| P12-AC8 | The suite, the demo, the handover, the acceptance, the validation and two identical packages on the final commit; independent reviews of every part and of the whole; the documents say what was simulated and what was not run, with the steps for Windows. | R-GOAL-2 |

## Continuing in a new session

1. Read `.claude/CLAUDE.md`, then `docs/STATUS.md` on the default branch.
2. Read the progress notes on the branch `claude/gvidanto-state/build`; they
   record the phase, pull-request links, SHAs, review rounds and the next step.
3. Trust GitHub over any note: compare branches, open pull requests and the
   history of the default branch before acting.
4. Continue with the first phase that is not merged and verified.

No note on that branch, and no earlier decision, authorises a submission, a
publication, a release, a tag or an announcement: D-112 prevails over them.
