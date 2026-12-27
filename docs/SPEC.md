# Gvidanto specification

Specification for the 0.1 release line. The words MUST, MUST NOT, SHOULD and MAY
are used in their usual normative sense. Requirement IDs (`R-…`) are stable and
are referenced from [PLAN.md](PLAN.md) and from tests.

This document describes target behaviour. What is already implemented is
tracked in [STATUS.md](STATUS.md).

## 1. Purpose

Gvidanto is a Claude Code plugin. The user gives one task to one **Manager**
session. The Manager clarifies the requirements, organises the work into
phases, and takes every phase through implementation, verification, a pull
request, an independent review, fixes in the same pull request, a fresh
re-review, a guarded merge and a post-merge check. The user does not relay
messages between agents and does not send pull requests to another service for
review.

### 1.1 Design goals

| ID | Goal |
| --- | --- |
| R-GOAL-1 | One conversation partner: the Manager. Every working state has a next actor and a concrete next action. |
| R-GOAL-2 | Evidence over narrative. A statement such as "tests passed", "review passed" or "merged" is a recorded fact bound to a commit SHA, never a retelling. |
| R-GOAL-3 | One guarded path to merge, implemented in testable code. Counters, allowed transitions, permission checks, SHA comparison, locking and GitHub calls live in the Python module, not in prompts. |
| R-GOAL-4 | Resumable. A new session, or another environment, continues from stored state plus fresh GitHub facts. The old chat is not needed. |
| R-GOAL-5 | Subscription only. Every role is run by Claude Code itself. No Anthropic API key, third-party AI service, VPS, external database or CI-based orchestrator is required. |
| R-GOAL-6 | Neutral. Nothing is tied to a particular owner, language, time zone, plan, repository, target-branch name, model or publication right. |

### 1.2 Out of scope for 0.1

A web dashboard; an orchestrator running in GitHub Actions; a hosted service or
separate billing; experimental Agent Teams as a requirement; launching a nested
`claude` CLI from a cloud session; more than one active run per target branch
of a repository; automatic writes to branches Gvidanto did not create; running
code from foreign pull requests in an environment that holds secrets or merge
rights.

## 2. Environments and constraints

| ID | Requirement |
| --- | --- |
| R-ENV-1 | Two modes are supported: local Claude Code on Windows and macOS (Linux works the same way), and Claude Code on the web, where the user selects a GitHub repository. An active cloud session works independently of the user's computer. |
| R-ENV-2 | The control module is Python 3.11+, standard library only, plus `git` and `gh api`. A dependency is allowed only with a written justification in [DECISIONS.md](DECISIONS.md). |
| R-ENV-3 | Paths with spaces, UTF-8 text and Windows path rules MUST work. No command is built by string concatenation and passed to a shell; external programs are started with argument vectors. |
| R-ENV-4 | The plugin MUST run from any current directory. Its own files are resolved relative to the plugin installation directory; the user's project path is passed separately and validated. The plugin MUST NOT confuse its own repository with the target project. |
| R-ENV-5 | Gvidanto MUST NOT enable paid overage, a paid service or a new paid CI run without a matching permission, and MUST NOT switch the user's model or billing mode. |
| R-ENV-6 | Session length and quota are finite. Whenever a new launch is needed to continue, Gvidanto says so and gives the exact command. |
| R-ENV-7 | No global setting is changed. Permission prompts are never disabled globally. Local hooks, permission settings or a `permissionMode` in a plugin agent definition are not relied on as a universal safeguard. |

## 3. User interface

The plugin is named `gvidanto`; the product name in text is Gvidanto. The
commands are implemented as skills. When a client does not show plugin
commands, the same intent expressed in natural language ("run the Gvidanto
doctor", "continue the Gvidanto project") MUST work through a short
instruction.

```text
/gvidanto:doctor
/gvidanto:start Add CSV export of the report, with tests and documentation
/gvidanto:start --plan docs/EXPORT_PLAN.md
/gvidanto:status
/gvidanto:pause
/gvidanto:resume
```

| ID | Command | Behaviour |
| --- | --- | --- |
| R-CMD-1 | `doctor` | Diagnostics with **no mutations**: no file, ref, branch, pull request or comment is created or changed. Reports environment differences, available capabilities, external dependencies and blocking limits. Each item has a status of `PASS`, `FAIL`, `NOT_RUN` or `UNSUPPORTED`. A right that cannot be proven by reading is reported as unverified. |
| R-CMD-2 | `start` | Accepts a free description, or a plan given as text or as a file. Chooses the input mode from the content (section 6). MAY take a project identifier and scope parameters. A repeated `start` detects the active run, including an unfinished clarification round, and shows it instead of creating a second run; it never continues it, and refuses a request for another execution mode (D-113). One active run per target branch. |
| R-CMD-3 | `status` | Read-only. Shows progress, current phase, pull request, short SHA, review verdict and round, checks, blocking reason, next action, who acts next, and the confirmed time of the next check. Before implementation starts it shows the input mode, preparation stage, open questions and next step; phase number and pull request may be absent. |
| R-CMD-4 | `pause` | Stores a pause request. The Manager checks it before **every** new external action, in particular before a merge. An operation that was already sent may complete; its result is established first. `pause` never closes or deletes a pull request. |
| R-CMD-5 | `resume` | Restores work for the project by reconciling stored state with GitHub. May run in a new session or another environment. If the run is waiting for answers, it returns to the open questions only. |
| R-CMD-6 | simulation | A simulation mode performs no remote writes. The demo mode contacts no real service and runs no command of a user project. |
| R-CMD-7 | safety | An external command with side effects is never started automatically from arbitrary text of a pull request, a file or a branch name. |
| R-CMD-8 | language and time | The Manager answers in the language of the request unless the user chose another. Times use the configured time zone, or UTC when unknown. A time is shown only when a process is really running or a wake-up is really configured; otherwise Gvidanto says so and gives the exact continuation command. When a wait crosses midnight, the date and time zone are shown. |

Example progress message (illustrative values):

```text
Phase 2 of 5 · PR #12 · 7bd982a · review 2
Fixed the lost first CSV line. Review passed, 18 local tests passed.
Waiting for the Windows check. The manager will look at GitHub at 12:20 UTC.
After a successful check: merge and verification of the main branch. Nothing is needed from you.
```

## 4. Roles and trust boundaries

| Role | What it does | Output |
| --- | --- | --- |
| Manager | The main Claude Code session. Determines the kind of task, asks the user, records decisions, assigns roles and drives GitHub **through the module**. | The next permitted action and its reason. |
| Planner | Reads the task and the code first and lists unknowns and risks. After clarification it builds the phases, or validates a ready plan. | Questions with options, then a plan with criteria and dependencies. |
| Implementer | Changes code and tests for the current phase only; fixes findings in the same branch. | Changes, their mapping to criteria, and a list of proposed checks. |
| Reviewer | A new context for every round. Studies the original requirement, the whole diff and the touched code; checks tests and regressions. | A structured report with evidence. |
| Verifier | The verification module runs the agreed checks and collects facts. For disputed or critical cases the Manager additionally calls a fresh expert. | Check results bound to a commit, or a reasoned analysis of a dispute. |

| ID | Requirement |
| --- | --- |
| R-ROLE-1 | The Manager runs at the top level of the session. No subagent is required to start other agents. |
| R-ROLE-2 | The Python process never pretends to call the built-in agent tool. It returns the next action; the Manager launches the subagent, hands the result back to the module for validation, and immediately asks for the next step. |
| R-ROLE-3 | Planner and Reviewer are read-only: their tool lists contain no shell, no write or edit tool and no MCP tool with write access. |
| R-ROLE-4 | The Reviewer receives a prepared, verified snapshot of the diff and of the files at the reviewed commit, so that it needs no shell. It does **not** receive the Implementer's conversation or an expected verdict. |
| R-ROLE-5 | The Implementer may read and edit files in the phase work tree. Checks, push, pull-request creation and merge are performed by the Manager through controlled module operations. |
| R-ROLE-6 | A prohibition written in a prompt is not treated as a control when an unrestricted shell is available. Roles in one session do not create separate GitHub accounts or a physical security boundary; the remaining limits are documented and the tool lists are verified in practice. |
| R-ROLE-7 | By default every role uses the model available in the current session. Model and effort MAY be configured per role, with a compatibility check. No role requires a particular model or a paid API. When a per-role effort is not supported by the client, the supported setting is inherited and `doctor` reports the limit. |

Recommended profile for ordinary development (a recommendation, not a requirement):

| Role | Default model | Recommended effort |
| --- | --- | --- |
| Manager | The current Claude Code session | Keep the user's level; `medium` is enough for ordinary coordination |
| Planner | Inherits the Manager's model | `high` when designing, `medium` when checking ready phases |
| Implementer | Inherits the Manager's model | `medium` for a typical task, `high` for complex logic and regression fixes |
| Reviewer | The same available model, in a new context | `high` for every round |
| Verifier | Python, Git and test commands | No model call; a fresh expert at `high` for a hard dispute |

## 5. Control module contract

The module is a small Python package with a command-line interface. It owns the
state, the allowed transitions and every GitHub call.

| ID | Requirement |
| --- | --- |
| R-MOD-1 | The module computes the next action from verified state and fresh observations. An action is a JSON object with the fields `action`, `reason`, `phase_id`, `expected_revision` and `inputs`. `phase_id` is `null` before a phase exists. |
| R-MOD-2 | Every action has exactly one **actor**: `module` (the module performs it itself), `agent` (the Manager launches the named role and submits its result), `owner` (the user must answer or act) or `manager` (the Manager shows something to the user and continues). |
| R-MOD-3 | A result submitted for an action is accepted only when it names the action it answers and the state revision it was computed for (`expected_revision`). A stale or mismatching submission is rejected and changes nothing. |
| R-MOD-4 | Unknown actions, unknown fields with control meaning, and malformed JSON are rejected. A forbidden or unknown mandatory condition cannot be overridden by a flag or by model text. |
| R-MOD-5 | The module can advance through its own actions without a model call (a `step` loop) until an action for an agent, the owner or the Manager is reached. |

Actions (the list is closed; adding one is a specification change):

| Action | Actor | Meaning |
| --- | --- | --- |
| `SURVEY` | agent: planner | Read the task and the repository; return known facts, options, risks and clarification questions. No plan yet. |
| `ASK_OWNER` | owner | Show all open questions in one message and wait. |
| `PLAN` | agent: planner | Build phases from the answers, or validate and complete a supplied plan. |
| `SHOW_PLAN` | manager | Show the compact plan and assumptions to the user. |
| `PREPARE_PHASE` | module | Check approvals and dependencies, refresh the target branch, create or find the work tree and the single phase branch. |
| `IMPLEMENT` | agent: implementer | Implement the phase, or fix validated findings, inside the phase work tree. |
| `VERIFY` | module | Check the final commit in a clean work tree and run the agreed local checks. |
| `OPEN_PR` | module | Push the phase branch and open or update the single ready pull request. |
| `REVIEW` | agent: reviewer | Review the prepared snapshot for the current head and base. |
| `DISPUTE` | agent: expert | Check a disputed finding with a minimal reproduction; return evidence. |
| `ANALYZE` | agent: expert | Analyse a phase that kept failing: a root-cause hypothesis, its evidence and a recommendation. |
| `MERGE_CHECK` | module | Evaluate the merge gate on fresh GitHub data. |
| `WAIT` | module | Bounded polling, or a saved continuation point for a long wait. |
| `MERGE` | module | Record the intent, call the permitted merge method, reconcile the result. |
| `POST_MERGE` | module | Verify the target branch, the permitted deployment and the agreed smoke checks. |
| `ESCALATE` | owner | A remaining blocker with evidence, a recommendation and one minimal question. |
| `REPORT` | manager | Final table of phases, pull requests, SHAs, checks, open limits and documents. |
| `NONE` | - | Nothing to do: the run is `DONE`, `PAUSED`, or another manager holds the lock. |

## 6. Phase zero of every project

### 6.1 Facts first

| ID | Requirement |
| --- | --- |
| R-ZERO-1 | Determine the repository, the target branch and its fresh SHA, the work tree, open pull requests and phases started earlier. Read the trusted instructions of the **base** branch: relevant `CLAUDE.md`, `AGENTS.md`, plans, statuses, and rules for review, tests, CI and publication. Detect other active mechanisms that could edit or merge the same pull request at the same time. |
| R-ZERO-2 | Check real capabilities: subagents, Python, Git, `gh api`; rights to read, to work with branches and pull requests; available merge methods; visibility of required checks; branch protection; external-approval requirements; automatic deployment. Diagnostics publish nothing. Rights that cannot be checked by reading are marked unverified. Check separately whether service commits would start paid builds or a deployment. |
| R-ZERO-3 | Decide whether the user supplied a sequence of stages. For an active run, restore its mode and the answers already recorded. For a new task choose one of two modes. |

| Input | Mode | What happens |
| --- | --- | --- |
| A goal, a feature list, a defect description, or a specification without stages | `GOAL` | Clarify with the user, receive answers, and build the phases. |
| A ready breakdown with explicit stages, in the message or in a document | `PLAN` | Validate the plan, clarify only material gaps, keep the given structure. |

| ID | Requirement |
| --- | --- |
| R-ZERO-4 | A numbered list of wishes does not by itself define an implementation order. If the user gave two phases and left details open, both phases are kept and detailed inside. If the file given with `--plan` is unavailable, Gvidanto says which source is needed and never invents its content. When it is unclear whether the given order is mandatory, that is asked in the single survey. |

### 6.2 `GOAL`: a goal without a breakdown

| ID | Requirement |
| --- | --- |
| R-GOALMODE-1 | The Planner studies the request and the repository read-only: known facts, possible implementations, dependencies, risks, and the decisions that may be needed up to release. No final plan and no implementation at this step. |
| R-GOALMODE-2 | **Before the split into phases** the Manager asks the clarification questions in **one** message and waits. It states briefly how it understood the goal and fits the questions to the task: who needs which scenario, what is mandatory, what to exclude, which result matters first, how success is checked, which constraints are material. Detailed requirements get one concrete question about priority or the boundary of the first result; when even that is given, the Manager proposes a concrete acceptance scenario to confirm. The user is never asked to invent the phases. |
| R-GOALMODE-3 | Only after the answers (and the decisions the user explicitly delegated) does the Planner split the work into the **minimum** number of phases with separately verifiable results. Priorities and dependencies define the order. One phase is fine for a small indivisible task. No fixed scheme or number of pull requests is imposed. |
| R-GOALMODE-4 | Every mandatory result maps to a phase and to an acceptance criterion. Excluded work does not enter the plan. If the user asked for a plan only, Gvidanto stops after preparing the plan and waits for an order to execute. |
| R-GOALMODE-5 | The module enforces the order: survey, answers, planning, plan shown, implementation. Before the answers there is no final plan, no Implementer assignment and no write to the product. Planning starts only after answers or an explicit delegation made inside the survey; a wake-up or `resume` is not an answer. |

### 6.3 `PLAN`: a ready breakdown

| ID | Requirement |
| --- | --- |
| R-PLANMODE-1 | Keep the original text, or a link with a version, and the order, numbers, dependencies, constraints and criteria. Fill in missing technical checks. Confirm with facts the stages that are already done. Validate the whole plan including the last phase. |
| R-PLANMODE-2 | With no material gap and with the work permitted, store the validated plan and start execution without an introductory survey. On a dependency conflict, incomplete requirements or a missing permission, ask only the related questions. Reordering, changing boundaries, merging or splitting the user's phases is agreed first. |

### 6.4 The single survey and the start

| ID | Requirement |
| --- | --- |
| R-SURVEY-1 | All questions that can be seen in advance, including late-phase risks, are collected into one round before the first phase: clear wording, options with brief consequences, a recommendation, and room for a free answer. An unknown product gets an open question. Known facts, and decisions that follow from the code and the project rules, are not asked. |
| R-SURVEY-2 | Product decisions are separated from **permissions**. The same message asks for the rights the task needs: writing state, push, pull requests, merge, automatic deployment, paid resources, background runs. Repository, branch and consequence are named for each. A planning-only request does not ask for execution rights. Consent is never extended to another project. A future confirmation that needs an artefact which does not exist yet is marked in the plan. |
| R-SURVEY-3 | The user may pick options, answer in their own words, or delegate technical decisions to the Manager. **Delegation grants no additional right. Silence confirms nothing.** After a partial answer only the remaining material questions are asked. A new round needs a real gap, contradiction or new risk. |
| R-SURVEY-4 | While a mandatory answer is pending, the state is `NEEDS_OWNER` or `WAIT_PERMISSION`, saved in storage that is already permitted. No service branch is created just for the survey when remote writes are not yet permitted. Gvidanto explains whether the dialogue can move to another environment. Until clarification ends there is no Implementer, no product edit, no working branch and no pull request. |
| R-SURVEY-5 | After clarification, answers and their reasons are recorded in `DECISIONS.md`, and `PLAN.md` is written or completed. For each phase: result, boundaries, dependencies, verifiable criteria with IDs, tests, merge conditions and post-merge checks. The current stage is stored in `STATUS.md` and `state.json`. The user sees a compact plan with assumptions. If the user ordered implementation and the start conditions hold, work starts at once; a separate plan approval is needed only on request or by project rules. |
| R-SURVEY-6 | If merging deploys a site automatically, the exact repository, branch, environment, kind of publication and phase coverage are agreed **once, before the first phase, for this project**. The answer holds until the agreed work ends or it is revoked. On refusal Gvidanto continues the permitted pull-request preparation and stops before a real publication. Side effects of creating branches, pull requests and comments are considered too. |
| R-SURVEY-7 | Consent to an ordinary merge does not cover new spending, a separate release run, publication to an external service, destructive operations, changing branch protection or widening access. Existing mandatory approvals stay in force. |

Worked example (fictional project). The user writes "Add report export". The
screen with filters already exists; working branches, pull requests and an
ordinary merge are agreed; there is no automatic deployment. The Manager checks
the access rules and asks everything together:

> I suggest adding the export on the report screen and keeping the current access rules.
>
> 1. Who needs the export? I suggest everyone who can already view the report. It could be limited to administrators.
> 2. Which rows? I suggest all rows matching the current filters, including other pages. The alternative is only the open page.
> 3. CSV, XLSX or both? CSV is simpler for integrations. XLSX keeps formatting.
> 4. What if there is no data? I suggest a file with headers. The alternative is a message and no file.

The user answers: "Everyone with access to the report. All pages by filter.
CSV only. Keep the headers when the result is empty." Only then does the
Planner build the plan:

| Phase | Result | How to check |
| --- | --- | --- |
| P1 | CSV generation honouring current rights and filters | Tests exclude foreign rows, cover several pages and the header of an empty file |
| P2 | Download from the report screen | An end-to-end test compares the downloaded CSV with the expected filtered data and checks refusal without access |

Had the user chosen the current page only, the criteria of both phases would
change. Had the user sent these phases with criteria and rights straight away,
the questions would not be repeated.

### 6.5 Scope of rules

| ID | Requirement |
| --- | --- |
| R-SCOPE-1 | Each task follows the current repository rules and the owner's decisions **for this task**. Finished tasks and journals of past phases are history: appointed reviewers, restrictions of individual performers and permissions are not carried into a new task. |
| R-SCOPE-2 | By default the review is done by the Reviewer inside Claude Code and the merge decision is made by the Manager within the agreed authority. GitHub's own approval and check requirements are obeyed; if they prevent the plan, this is reported before the first phase. |
| R-SCOPE-3 | No repository name and no owner data are built into the plugin code. Verification uses fictional projects with different rules. |

## 7. The cycle of one phase

| Stage | What the Manager does | Next |
| --- | --- | --- |
| `READY` | Checks approvals and dependencies, refreshes the target branch, creates the work tree and one phase branch, or finds existing ones. | `IMPLEMENT` |
| `IMPLEMENT` | Gives the Implementer the criteria, boundaries, code facts and findings. Compares the result with the task scope. | `VERIFY` |
| `VERIFY` | Checks the final commit in a clean work tree and runs the agreed local checks. | `FIX` on a defect, `PR` on success |
| `PR` | Publishes the changes and opens or updates one ready pull request with criteria and evidence. | `REVIEW` as soon as the pull request is ready |
| `REVIEW` | Assigns a fresh Reviewer; waiting for CI may run at the same time. Compares the output with the criteria. | `FIX`, a dispute check, or `MERGE_CHECK` |
| `FIX` | Gives the Implementer the validated findings. Keeps the pull-request number and the branch; updates tests. | `VERIFY`, then a new `REVIEW` round |
| `MERGE_CHECK` | Checks fresh GitHub data, review results, tests and owner decisions. | `MERGING`, a wait state, or `FIX` |
| `MERGING` | Records the intent, calls the permitted merge method and reconciles the result with GitHub. | `POST_MERGE` only when confirmed |
| `POST_MERGE` | Verifies the target branch, the permitted deployment and the agreed smoke checks. Updates the state. | The next `READY`, or `DONE` |

| ID | Requirement |
| --- | --- |
| R-CYCLE-1 | Default rule: one phase with changes, one branch, one pull request. Fixes go into the same pull request. A research phase without changes, or a result that is already achieved, may finish with verifiable evidence and no empty pull request. |
| R-CYCLE-2 | The next phase starts from the fresh target branch only after the previous one is complete, including its mandatory post-merge check. |

### 7.1 Checks

| ID | Requirement |
| --- | --- |
| R-CHECK-1 | For every check the following is available for audit: command, directory, environment and tool versions, SHA, exit code, numbers of passed, skipped and failed tests, the relevant fragments of output, and the reason when a check is absent. |
| R-CHECK-2 | The Implementer's retelling is never recorded as a test run. Checks are not weakened to get a green result. `NOT_REQUIRED` is used only according to a documented project policy. |
| R-CHECK-3 | Project tests are run without the Manager's GitHub write authority, as far as the environment allows. |

### 7.2 Review

| ID | Requirement |
| --- | --- |
| R-REVIEW-1 | The Reviewer receives the original requirements, the exact criteria, base and head SHA, the diff, related code and independent check results. A repeated review separately checks the previous findings **and** the whole final change. A diff that is too large is reviewed in parts with recorded coverage; an incomplete review never yields `PASS`. |
| R-REVIEW-2 | The review looks for behaviour errors, negative scenarios, missed requirements, weak tests, regressions, changes of rights or rules, data loss, and unmet release requirements. Every finding has a verifiable impact and a way to reproduce it. Style preferences alone do not block a merge. |
| R-REVIEW-3 | A justified finding gets a regression check where applicable, and a fix. A dispute is settled with evidence: a minimal example, or a check by another fresh agent. The Manager cannot simply cancel a blocking finding; after a justified rejection an updated verdict is required. The owner is not asked to settle an ordinary difference of opinion. |
| R-REVIEW-4 | The report returns to the Manager, and the module validates its schema and its binding to the revision. With comments permitted, the Manager updates a summary in the pull request in the name of Gvidanto with honest Claude Code attribution. A formal GitHub `APPROVE` from the pull-request author is never published. An ordinary comment is never a ground for merging. |
| R-REVIEW-5 | Report validation is strict: required fields, criterion IDs and compatible values. Allowed verdicts are `PASS`, `CHANGES_REQUESTED` and `BLOCKED`. Empty output, an unknown value, a report for another pull request, an unverified mandatory criterion, or `PASS` with blocking findings does not open the merge. The code verdict and the readiness of external checks are kept separate. |

Report format (fictional identifiers):

```json
{
  "phase_id": "P2",
  "pr": 12,
  "base_sha": "1111111111111111111111111111111111111111",
  "head_sha": "2222222222222222222222222222222222222222",
  "round": 1,
  "verdict": "CHANGES_REQUESTED",
  "criteria": [
    {"id": "P2-AC1", "result": "FAIL", "evidence": "An empty CSV produces no header."}
  ],
  "findings": [
    {
      "id": "R1",
      "severity": "major",
      "blocking": true,
      "path": "export.py",
      "line": 42,
      "impact": "Consumers cannot determine the columns.",
      "reproduce": "Export an empty list and inspect the first line.",
      "expected": "The first line contains the required header."
    }
  ],
  "unverified": []
}
```

## 8. The only path to merge

The Manager decides whether a phase is ready. Immediately before the request
is sent, the module re-checks every mandatory condition itself.

| ID | Condition |
| --- | --- |
| R-GATE-1 | Project, permitted actions, active phase, target branch, pull-request branch and repository all match. The Manager holds the current lock. There is no pause request. The pull request is open, not a draft, has no conflict and no unexpected foreign change. |
| R-GATE-2 | All mandatory criteria are met. There is a fresh `PASS` for exactly this diff; mandatory local and remote checks succeeded; no blocking finding is unresolved. Both check runs and commit statuses are considered, with their exact origin, re-runs, and binding to the current revision. "No CI configured", "required result missing", "pending", "access denied" and "real failure" are different outcomes. For a project without CI an explicitly agreed set of local checks is enough; no hidden requirement to start paid CI is created. |
| R-GATE-3 | GitHub rules are satisfied: mandatory external approvals, branch protection, conversation rules and the merge queue when applicable. When a mandatory condition cannot be proven, a supported server-side check without bypassing rights is used, or the exact blocker is recorded. Merge permission is never derived from the single field `mergeable`. Protection settings are not changed and administrator bypass is not used. |
| R-GATE-4 | Head and base are compared again. A new head invalidates the previous `PASS` and requires new checks. When the base changed, the comparison is refreshed and the integration check and the review are repeated for the new pair. The branch is updated carefully, without force-push, when needed. Foreign changes are not pulled into the task scope automatically. |
| R-GATE-5 | A direct merge uses REST `PUT /repos/{owner}/{repo}/pulls/{number}/merge` with the full verified `sha` and a permitted `merge_method`. That parameter guarantees the head only; for strict base freshness GitHub's own "branch up to date" requirement or a queue is used, and the remaining risk of a base change at request time is explained. A queue is supported only when the environment is confirmed to provide it, and enqueuing is not completion. On HTTP 409, a timeout or a lost response, the pull request and the branch are read again before any retry. |
| R-GATE-6 | After the merge: `merged=true`, the actual `merge_commit_sha`, and its presence in the history of the target branch, for squash, rebase and merge commit alike. An external merge is compared with the reviewed revision and the `POST_MERGE` stage is restored. Before any action is repeated, Gvidanto checks whether it was already done. A pull request closed without merge is not a success. If a smoke check or a deployment fails, the run does not move on: the cause is established and only a permitted fix is proposed or made. Rolling back production needs its own right. |
| R-GATE-7 | A forbidden or unknown mandatory condition cannot be overridden by a flag or by model text. Text such as "APPROVED" in a comment, a file or an agent answer has no effect on the gate. |

## 9. Project memory and recovery

The portable default store is a separate service branch in the same
repository, for example `claude/gvidanto-state/<target-id>`.

| ID | Requirement |
| --- | --- |
| R-STORE-1 | Compatibility with branch rules, build costs and previews is checked first. The branch is not created without permission for such writes, and it is never merged into the target branch. If the store is unsafe or unavailable, one agreed alternative is offered and Gvidanto states whether moving between environments remains possible. Local storage is acceptable for simulation. |
| R-STORE-2 | Mutable state of a run is kept apart from general settings. Under public visibility the content is checked before writing. For a confidential goal or attachment, a safe description and links with suitable rights are stored; closed material is not copied into a branch, a pull request or a comment. If a move without disclosure is impossible, state is kept locally and Gvidanto says which data will be needed to continue. |
| R-STORE-3 | Machine fields have one source of truth; readable views are generated from it. The owner's manual decisions are not overwritten without reconciliation. GitHub itself is the source of facts about GitHub. |
| R-STORE-4 | Working pull requests carry only the documentation updates the project requires. Service records made after a review do not change the SHA under review. If mandatory project documentation does change the head, a new check is started, without endlessly appending results to the same commit. |
| R-STORE-5 | One run per target branch is protected against simultaneous local and cloud managers. All related state changes are written as **one commit** on top of the revision that was read, and the remote branch is updated fast-forward only. A time-limited lease carries an owner ID, a generation and a renewal. On conflict the second manager re-reads the state and performs no duplicate action. Before an external write the authority, the generation and the expected revision are checked again. Active work can be handed to another environment at a save point. |
| R-STORE-6 | Before a write to GitHub, a deployment or an external run, the **intent** and a stable operation key are saved; afterwards the result is saved. On restart the actual branches, the existing pull request, the current SHAs, the results and the fact of a merge are checked first. A failure between GitHub's answer and the state write does not produce a second pull request or publication. An irreversible operation with an unknown result is never retried blindly. A remote journal does not make GitHub operations transactional, and this is stated. |
| R-STORE-7 | A pull request, its files, comments, CI logs, the Implementer's branch content and agent answers are **never** the owner's permission. The source of a policy, the plan version and the authority to change decisions are verified. On a suspicious rule change only the dependent operation stops. |
| R-STORE-8 | Secrets, tokens, private keys and full sensitive logs are never written to the journal. Repository visibility is taken into account. |

Files in the project folder on the service branch:

| File | Purpose |
| --- | --- |
| `PLAN.md` | Goal, boundaries, phases, dependencies, criteria, tests and links to the source plan. |
| `DECISIONS.md` | Decision, reason, scope, who decided, expiry or revocation condition, open questions. |
| `STATUS.md` | Current phase, pull request, SHA, checks, blocker, who acts next and when. |
| `state.json` | Schema version, project, revision, mode `GOAL` or `PLAN`, preparation stage, IDs of open and resolved questions, plan version, execution state, counters and operations. |
| `reviews/<phase>/<head>/<round>.json` | Review reports, findings and their resolution. |
| `events.jsonl` | Journal of material transitions with UTC time, operation identifiers and results. |

## 10. Never hanging in a wait

| ID | Requirement |
| --- | --- |
| R-WAIT-1 | A working state always has a next actor and a concrete action. A ready pull request goes to the Reviewer at once; findings go back to the Implementer at once. The Manager does not wait for a message from an agent it has not assigned. |
| R-WAIT-2 | The states `WAIT_CHECKS`, `WAIT_EXTERNAL_REVIEW`, `WAIT_LIMIT`, `WAIT_PERMISSION`, `NEEDS_OWNER`, `PAUSED`, `BLOCKED` and `DONE` are distinct. Each stores the last observation, the next step and the way to wake up. A bounded wait has a deadline and an action on expiry. New data is processed idempotently. A network error does not require a product decision. |
| R-WAIT-3 | A short wait for CI uses bounded polling in Python with a growing interval and no model call per poll, respecting GitHub rate limits and `Retry-After`. A long wait saves a continuation point. |
| R-WAIT-4 | When the Claude limit is exhausted, Gvidanto does not switch to a paid API and does not count on one last model call. A sudden stop is recoverable from the last saved point without a final message. The documentation explains how to check that paid usage credits are off; the plugin cannot guarantee billing settings it cannot see. |
| R-WAIT-5 | Locally, an active session is supported and a background Claude Code session is documented where the feature exists; sleep and shutdown of the machine are taken into account. In the cloud, an ordinary session with GitHub connected is used. For long pauses a ready instruction or template for a standard Claude Code scheduled task is provided: start on supported pull-request events plus a fallback check, for example hourly, while the project is active. Feature availability and plan limits are stated. Completion of CI is not assumed to be an available trigger. |
| R-WAIT-6 | One pull request has exactly one performer. Simultaneous fixes through an automatic fixer and competing Manager launches are excluded. |
| R-WAIT-7 | A scheduled wake-up reconciles with fresh GitHub data and continues **only an already permitted** project. It never starts a new project, never changes permissions and never trusts the text of the event. It does not rely on the automatic start of a skill that is declared for explicit user invocation only: a model-invocable continuation handler with an authority check is provided. Policy and control code are loaded from the trusted installation, because a pull-request event may open a cloud session on the head of that pull request. |
| R-WAIT-8 | Wake-ups are agreed at the very start. At completion Gvidanto disables the wake-ups it created, within its rights, or reports exactly what remains enabled. Without a real wake-up mechanism it keeps `resume` and an honest status and never simulates monitoring after the session ended. |
| R-WAIT-9 | Defaults, all configurable: after two repetitions of the same error without progress the diagnostic method changes; after three unsuccessful fix rounds an independent analysis is requested and further attempts are capped. A limit never becomes automatic approval. The remaining blocker is escalated with evidence, a recommendation and a minimal question. |
| R-WAIT-10 | After phase zero the owner is interrupted only for an unforeseen material decision, a missing right or access, a mandatory personal check, a new risk, or exhaustion of reasonable recovery. Otherwise there are brief messages about a finished phase, a significant wait or the end of the project. The final message contains a table of phases, pull-request links, confirmed SHAs, checks, open limits and document links. |

Example text for a cloud wake-up (repository, branch, identifier and the path
to the trusted instruction are substituted at set-up time):

```text
Continue only the active project with the agreed identifier. Reconcile the
lock, the pause flag and the latest GitHub changes. If another manager is
working, the project is finished, or there are no new facts, end this check
without any write. Otherwise perform the next permitted step and continue until
completion or a real wait.
```

## 11. Compatibility and installation

| ID | Requirement |
| --- | --- |
| R-COMPAT-1 | Both environments use one GitHub REST adapter over `gh api`, with an explicit HTTP method, repository and pagination. GraphQL, `gh pr` and `gh issue` are not relied on in a cloud session. Status code and data structure are checked. When REST does not reveal a mandatory condition, no result is invented. Unverified input is never passed to a command line as code. |
| R-COMPAT-2 | A locally installed copy does not appear in a cloud session by itself. Separate instructions cover local installation and adding the plugin for a new cloud session; loading of agents and skills is verified. A reproducible fallback installs the same sources into `.claude/agents/` and `.claude/skills/` with an explicit module location and matching command names. Installation directly from the repository works without publication in a catalogue. Two copies are never enabled at once. |
| R-COMPAT-3 | Version and real capabilities are checked at start. `claude plugin validate` and `--plugin-dir` are used where a local CLI exists. |
| R-COMPAT-4 | In 0.1 automatic writes are limited to Gvidanto's own trusted branches of the agreed repository. Code from foreign pull requests is not executed in an environment with secrets or merge rights. |

## 12. Acceptance scenarios

A fully local run MUST exist that needs no network, no key, no real pull
request and no spending: a temporary Git remote, scripted model answers and a
REST simulator. Calls and side effects are asserted, **including their
absence**. A stub answer is never reported as a live-agent check.

| ID | Scenario |
| --- | --- |
| R-ACC-1 | Free goal: reading and a single survey, then the answer, then the split and the plan, then implementation. Before the answer there is no final plan, no Implementer work and no product write. The worked example of section 6.4 with different answers yields different criteria. A re-run with a ready plan keeps the original IDs, order and criteria with no duplicate survey. A dangerous decision of the last phase is asked before the first. |
| R-ACC-2 | Two-phase example: CSV export, then a launch command. On the first pass the test data imitates a missing header line for an empty set. The Reviewer finds the defect; the Implementer adds a regression test and the fix to the same pull request; another Reviewer run checks the new SHA. After the merge the second pull request branches from the updated base. An honest first-time pass without findings is covered too. |
| R-ACC-3 | A new commit after `PASS`, a base change, a conflict, a missing mandatory result, a CI failure, a stale check, an unavailable endpoint and fake `APPROVED` text do not allow a premature merge. A separate positive test covers a permitted project without remote CI. |
| R-ACC-4 | Two managers start at once. A repeated event, a crash after pull-request creation, a lost merge response and a new cloud session create no duplicates. `PAUSED` is not resumed by a random event. A foreign pull request, or one closed without merge, does not advance the phase. |
| R-ACC-5 | The repository contains an archive of a finished task with an appointed reviewer. A new task reaches the internal review and the Manager's decision without waiting for that reviewer. Separately: a mandatory GitHub approval, an unapproved automatic deployment, paid CI without permission and expired rights each stop the corresponding action. Permissions of one project are not carried to another. |
| R-ACC-6 | An error after a merge stops the start of the next phase. A long idle time, an exceeded limit, a disputed finding, a repeating error and an impossible wake-up each give an explainable, recoverable state. |
| R-ACC-7 | Local and cloud instructions are verified separately. A move between environments by state in GitHub, without the old chat, is demonstrated. For an unavailable environment the exact verification scenario is given with the mark `NOT_RUN`. |
| R-ACC-8 | In the middle of the survey the user answers partially and changes the session, with saving permitted. After recovery only the unresolved questions are visible. Silence, a wake-up and "decide the technical details yourself" give no permission to publish. With "only make a plan" implementation does not start. Also covered: a language switch, a specification without phases in a file, a numbered feature list, an incomplete plan with given stages, and a new task of another user without inherited decisions. |

## 13. Deliverables of the first release

Plugin sources, tests and a demo; a ready-to-install package; an English
`README.md` and an English user guide with examples of both input modes and
of the first survey (owner decision D-084: all public documentation is in
English); a short architecture description; the permission model; crash
recovery; the rules of isolation between tasks; a verification report that
separates live checks, simulations and scenarios that were not run; and the
known limitations.
