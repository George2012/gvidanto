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

## Continuing in a new session

1. Read `CLAUDE.md`, then `docs/STATUS.md` on the default branch.
2. Read the progress notes on the branch `claude/gvidanto-state/build`; they
   record the phase, pull-request links, SHAs, review rounds and the next step.
3. Trust GitHub over any note: compare branches, open pull requests and the
   history of the default branch before acting.
4. Continue with the first phase that is not merged and verified.
