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
| R-GOAL-6 | Neutral. Nothing is tied to a particular owner, language, time zone, plan, repository, target-branch name, model or publication right. The built-in model order (R-MODEL-1) is a default the owner can replace; no part of Gvidanto requires a particular model. |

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
| R-ENV-5 | Gvidanto MUST NOT enable paid overage, a paid service or a new paid CI run without a matching permission, and MUST NOT switch the user's model or billing mode. Naming a model alias for a subagent from the policy of the run (section 10.1) is not a switch of the user's model: the session's own model is never changed by Gvidanto, and paid usage credits are never enabled, accepted or spent, with or without a permission. |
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
/gvidanto:config
/gvidanto:history
```

| ID | Command | Behaviour |
| --- | --- | --- |
| R-CMD-1 | `doctor` | Diagnostics with **no mutations**: no file, ref, branch, pull request or comment is created or changed. The one form that writes, `doctor --fix`, is typed by the owner, is never pre-approved by a skill and makes only the repairs of R-STORE-9 and R-STORE-11. Reports environment differences, available capabilities, external dependencies and blocking limits. Each item has a status of `PASS`, `FAIL`, `NOT_RUN` or `UNSUPPORTED`. A right that cannot be proven by reading is reported as unverified. |
| R-CMD-2 | `start` | Accepts a free description, or a plan given as text or as a file. Chooses the input mode from the content (section 6). MAY take a project identifier and scope parameters. A repeated `start` detects the active run, including an unfinished clarification round, and shows it instead of creating a second run; it never continues it, and refuses a request for another execution mode (D-113). One active run per target branch. |
| R-CMD-3 | `status` | Read-only. Shows progress, current phase, pull request, short SHA, review verdict and round, checks, blocking reason, next action, who acts next, and the confirmed time of the next check. Before implementation starts it shows the input mode, preparation stage, open questions and next step; phase number and pull request may be absent. |
| R-CMD-4 | `pause` | Stores a pause request. The Manager checks it before **every** new external action, in particular before a merge. An operation that was already sent may complete; its result is established first. `pause` never closes or deletes a pull request. |
| R-CMD-5 | `resume` | Restores work for the project by reconciling stored state with GitHub. May run in a new session or another environment. If the run is waiting for answers, it returns to the open questions only. |
| R-CMD-6 | simulation | A simulation mode performs no remote writes. The demo mode contacts no real service and runs no command of a user project. |
| R-CMD-7 | safety | An external command with side effects is never started automatically from arbitrary text of a pull request, a file or a branch name. |
| R-CMD-8 | language and time | The Manager answers in the language of the request unless the user chose another. Times use the time zone given for the run, else the one of the settings, else that of the computer, else UTC, and are always shown with their date and offset; stored times and files are UTC. A time is shown only when a process is really running or a wake-up is really configured; otherwise Gvidanto says so and gives the exact continuation command. When a wait crosses midnight, the date and time zone are shown. A time somebody types is read with its time zone, with or without leading zeros, and stored as UTC; a time that names no moment (no zone, an hour a clock change skips or repeats) is refused. |
| R-CMD-10 | `history` | Read-only. Lists the newest runs of the project with their outcome (10 by default, `--last N`), or shows one in full (`--run ID`), from the records of the runs. Creates, changes and removes nothing (section 9.1). |
| R-CMD-9 | `config` | Optional. Shows what the next run of the project would use and where each value comes from, or changes one setting (section 3.1). The read-only forms create no file and no directory. It never starts, pauses or resumes a run, grants no right and changes no run under way. It runs only on the owner's explicit invocation. |

Example progress message (illustrative values):

```text
Phase 2 of 5 · PR #12 · 7bd982a · review 2
Fixed the lost first CSV line. Review passed, 18 local tests passed.
Waiting for the Windows check. The manager will look at GitHub at 12:20 UTC.
After a successful check: merge and verification of the main branch. Nothing is needed from you.
```

### 3.1 Settings

Gvidanto MUST work with no settings at all. Settings are preferences of the
owner for the next run.

| ID | Requirement |
| --- | --- |
| R-CONFIG-1 | No configuration is needed and none is created by a start: with no settings file a run uses the built-in defaults. No setup step, wizard or model question precedes the first run; the survey of section 6 is unchanged. |
| R-CONFIG-2 | A setting is one key of a closed list with a value of a closed vocabulary: model aliases, `on` or `off`, a word of a short list, or a whole number inside fixed bounds. No setting holds a command, a path, an address, a credential or free text. An unknown key, an unknown value or a value outside its bounds is refused, and nothing is written. The keys cover the model order, a strict model, the return to the preferred model, a list per role, automatic recovery with its attempts and cooldown, how a supplied plan is read and whether a plan is checked, the merge method, the checks of the target, the update of a phase branch and the attempts after a technical fault (section 8.1), the loop counters of R-WAIT-9, how changes are reviewed (section 7.3), how experts are asked (section 7.4) and the detail of reports. A combination in which one setting leaves another without effect is valid and is named to the owner. There is no setting for a schedule. |
| R-CONFIG-3 | Precedence, from the lowest to the highest: built-in defaults, the owner's preferences for every project, the owner's override for one project, the explicit options of one run. Policies of the host, the account and the organisation always apply. The model choice (mode with its order or its strict model) is decided as one unit by the highest layer that makes it. The display names the origin of every value. |
| R-CONFIG-4 | Settings are stored in a private directory of the user, outside every project and outside the plugin directory, with access for that user only where the system supports it; a location inside the project or the plugin is refused. They are never committed, packaged or sent anywhere. A project override is bound to the identity of its project (the GitHub repository of `origin` as Git reports it locally, else the real path of the Git top level) and is not applied to another one. Reading never creates a file or a directory; a write validates first, is atomic, and two writers cannot interleave. |
| R-CONFIG-5 | A run takes a snapshot of the resolved settings at its start and keeps it: a later change takes effect for the next run only. The snapshot holds the modes and values, never a path of the settings. A run started in an environment without the owner's settings uses the defaults and the options given with the start. |
| R-CONFIG-6 | A settings file that cannot be read, is damaged, holds an unknown key or value, was written by a later schema, names another project, or is an override saved from this checkout under an identity the project no longer has (its origin was added or changed) is not replaced by the defaults: a start is refused before anything is written, with a remedy that works for that case, because defaults could widen a strict or a manual policy without the owner knowing. Display commands show the problem instead of failing. |
| R-CONFIG-7 | Only the owner changes a setting: through the explicitly invoked command or by running the launcher. No action of a run, no agent result, no content of a pull request or of a project file, no scheduled prompt and no wake-up changes one; the skill puts only words of the closed forms on a command line, and it is the only skill that pre-approves the `config` command: the skills that drive a run pre-approve a fixed list of the launcher's commands (`start` and `resume`: `start`, `step`, `submit`, `resume`, `answer`, `order`, `replan`, `archive`, `model-report`, `status`, and `resume` alone also `renew`; `continue`: `continue`, `submit`, `step`, `model-report`), never `config`, `limit`, `hook`, `pause`, the fallback or the package commands. Removing a whole layer needs a preview and a confirmation bound to that preview. A setting never grants a right and never weakens a rule of the repository or of the host. The documentation states the limit: a session the owner allowed to run arbitrary shell commands, or any process under the owner's account, can edit the files. |
| R-CONFIG-8 | The owner's preferences can be read and changed from any directory; only the project layer needs a repository. The reset of an override that belongs to a repository this checkout no longer names ends the reference of this checkout and keeps the file for the other clones. The offline demo, the handover and the acceptance scenarios neither read nor write the settings of the owner. |

## 4. Roles and trust boundaries

| Role | What it does | Output |
| --- | --- | --- |
| Manager | The main Claude Code session. Determines the kind of task, asks the user, records decisions, assigns roles and drives GitHub **through the module**. | The next permitted action and its reason. |
| Planner | Reads the task and the code first and lists unknowns and risks. After clarification it builds the phases, or validates a ready plan. | Questions with options, then a plan with criteria and dependencies. |
| Implementer | Changes code and tests for the current phase only; fixes findings in the same branch. | Changes, their mapping to criteria, and a list of proposed checks. |
| Reviewer | A new context for every review. Studies the original requirement, the whole diff and the touched code; checks tests and regressions. | A structured report with evidence. |
| Verifier | The verification module runs the agreed checks and collects facts. For disputed or critical cases the Manager additionally calls a fresh expert. | Check results bound to a commit, or a reasoned analysis of a dispute. |

| ID | Requirement |
| --- | --- |
| R-ROLE-1 | The Manager runs at the top level of the session. No subagent is required to start other agents. |
| R-ROLE-2 | The Python process never pretends to call the built-in agent tool. It returns the next action; the Manager launches the subagent, hands the result back to the module for validation, and immediately asks for the next step. |
| R-ROLE-3 | Planner and Reviewer are read-only: their tool lists contain no shell, no write or edit tool and no MCP tool with write access. |
| R-ROLE-4 | The Reviewer receives a prepared, verified snapshot of the diff and of the files at the reviewed commit, so that it needs no shell. It does **not** receive the Implementer's conversation or an expected verdict. |
| R-ROLE-5 | The Implementer may read and edit files in the phase work tree. Checks, push, pull-request creation and merge are performed by the Manager through controlled module operations. |
| R-ROLE-6 | A prohibition written in a prompt is not treated as a control when an unrestricted shell is available. Roles in one session do not create separate GitHub accounts or a physical security boundary; the remaining limits are documented and the tool lists are verified in practice. |
| R-ROLE-7 | The Manager uses the model of the current session. For every other role a run names a model alias from its policy (section 10.1; by default the order of its role in R-MODEL-1, and for a review the order of R-ROUTE-3), which the Manager passes to the agent tool; a run started before model policies existed names none, and every role then inherits the session's model. No agent definition names a model. Models MAY be configured per role (section 3.1); effort MAY be configured per role, with a compatibility check; in this version it can be named for the Expert only (R-DISPUTE-4). No role requires a particular model or a paid API. When a per-role effort is not supported by the client, the supported setting is inherited and `doctor` reports the limit. |

Recommended profile for ordinary development (a recommendation, not a requirement):

| Role | Default model | Recommended effort |
| --- | --- | --- |
| Manager | The current Claude Code session | Keep the user's level; `medium` is enough for ordinary coordination |
| Planner | The first usable model of the role's order (R-MODEL-1) | `high` when designing, `medium` when checking ready phases |
| Implementer | The first usable model of the role's order (R-MODEL-1) | `medium` for a typical task, `high` for complex logic and regression fixes |
| Reviewer | The first usable model of the order for the risk of the change (R-ROUTE-3), in a new context | `high` for every round |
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
| `PLAN_REVIEW` | agent: reviewer | Check in a new context that the plan covers every requirement; return the map and the gaps. |
| `PLAN_DISPUTE` | agent: expert | Settle the gaps of a plan that two corrections did not close; return evidence. |
| `SHOW_PLAN` | manager | Show the compact plan and assumptions to the user. |
| `PREPARE_PHASE` | module | Check approvals and dependencies, refresh the target branch, create or find the work tree and the single phase branch. |
| `IMPLEMENT` | agent: implementer | Implement the phase, or fix validated findings, inside the phase work tree. |
| `VERIFY` | module | Check the final commit in a clean work tree and run the agreed local checks. |
| `OPEN_PR` | module | Push the phase branch and open or update the single ready pull request. |
| `REVIEW` | agent: reviewer | Review the prepared snapshot for the current head and base. |
| `DISPUTE` | agent: expert | Check a disputed finding with a minimal reproduction; return evidence. |
| `EXPERIMENT` | module | Run an agreed check with the test an expert proposed, in a proven isolated copy; hand the result back. |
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
| R-ZERO-4 | A numbered list of wishes does not by itself define an implementation order, and the steps that reproduce a defect are no stages. Every stage a supplied plan marks is kept: one that only has a name in a table of stages, one an ordinal word marks ("Final phase: Launch"), and one in another supported language. What may be a stage and may be text (a marker in another form than the rest, a row or a section with the usual name of a stage) is never dropped and never decided by the module: it is asked in the single survey. That covers every line of a text with stages that begins with a stage word and a number the rules do not read ("Phases 2 and 3"), a second stage of the same number with another title, the sections between places that may be stages, and numbered steps in a text about a defect without a label. Criteria after blank lines, in nested lists, under sub-headings and beside code are kept; what stands among them and is not understood, and a section beside places the owner called stages, becomes an entry with a name that the plan and its check answer. No title between the first and the last stage, and no heading beside them, is passed over silently, whatever form the stages and the title have. A section that ends the stage before it and that no rule reads as one is asked about by itself when it holds criteria, a list or a table of its own or stands where a number is missing, whatever its name is; answered as a stage it keeps its place in the source and its criteria word for word, and answered as text its criteria are such entries. Every other title there is no question, and the check of the plan has a row for it. Every heading, table row, list item of the two upper levels, line in bold and short line of a supplied plan that is in no stage, question or entry is named word for word in such a row, also when the plan file marks no stage; text outside every stage is quoted in numbered parts. The Planner may add a stage that such a row names in its own words, at its place in the source; what neither the source says nor the owner agreed to in a question that names it is refused, and what it leaves out of the work or the owner called text needs a yes of the owner to a question that names it. The text of a stage besides its title and criteria is kept word for word and given to the Planner, the check of the plan and the Implementer; a limit names the lines it leaves out. A number missing between two stages is asked about, also where nothing stands. A plan file with fewer than two marked stages is asked about once when its sections are numbered, hold criteria each, or stand beside the marked one, or when names stand in numbered bold lines or items, in a table that numbers them, or below a heading such as "Phases". A row of a table with a number and no name is asked about, and a missing cell of criteria is named. A supplied plan is acted on only after the owner confirmed its reading, however plain it is: one question shows every phase with its title and its criteria word for word, and every other line of the text in its own words with its number; nothing is folded away. What may be a phase of its own stands first and is marked, a criterion below another name says so, and a title or criterion that may hold more than one is flagged; that the reading is right is recommended only when nothing but titles, criteria, the title of the document and usual sections stands there; else the question says how many lines are read as text. A plan file is the only source of phases: a request that says more than to carry it out is shown whole in the same question, its stages are none of the plan, and the check of the plan answers it. The owner says that it is right, which lines are a phase or text, or that the text has no phases and describes a goal; a changed reading is shown once more until it is right, and nobody else confirms it. A plan file is always shown, also when no phase was recognised in it, and so is a request in which parts of one form repeat, whatever they are called and in any language (D-187); for any other request of more than one line the check of the plan answers every line. The plan has exactly the confirmed phases in their order with their titles and criteria: none is left out, added on another ground, or gets the criteria of another one, and no criterion of them becomes optional. If the user gave two phases and left details open, both phases are kept and detailed inside. If the file given with `--plan` is unavailable, Gvidanto says which source is needed and never invents its content. When it is unclear whether the given order is mandatory, that is asked in the single survey. |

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
| R-PLANMODE-3 | How supplied stages are read is one of `auto` (the rules above; the default), `fixed` (the order, the identifiers, the titles and the criteria of the stages are binding) and `generated` (the stages are input of a plan the Planner makes, and every requirement of them is kept). A start that asks for `fixed` with a text that marks no stage is refused. A document named with `--plan` is read in full before the survey, also when it marks no stage, and is given to the Planner and to the check of the plan. |
| R-PLANMODE-4 | Before a plan is shown, an independent agent in a new context maps every requirement of the request, of the supplied document and of the owner's answers to the phases, criteria and checks (`plan.review`, on by default). The module binds the report to the plan version, refuses one that contradicts itself, and demands a row for every stage, every criterion and every entry it read from the supplied text, for every section beside the stages it read as text, everything in no stage, the text of a stage besides its criteria (part by part) and every missing cell (where nothing is asked for, with the reason), and for every answer. Only an answer of the owner excludes a requirement; anything else that is left out is a gap. Gaps go back to the Planner at most twice; then a fresh Expert settles each by evidence; what is upheld or inconclusive is asked: one more correction, or the plan as it is with the points recorded as not covered. A covered plan of an authorised task is carried out without a further approval. |
| R-PLANMODE-5 | A plan has versions: number, time, reason, who made it, the owner's words where they approved it, what changed, and which phases are checked again. A change is compared with the plan by code. More checks, more things to check after a merge, technical subtasks, an added dependency and another order of independent phases of a plan Gvidanto made need no decision of the owner. Everything else (a phase, a criterion, a check, a dependency or a requirement removed, a criterion or a scope changed, a criterion made optional or marked with another origin, a requirement proven by other criteria, a merge condition added, another assumption, one more right, the order of a supplied plan) is refused with its impact, and taken only with the owner's own words for exactly that change at that revision; an approval is good for nothing else and not a second time. The text of a subtask is not judged by the module: it never widens the boundaries or the criteria, the Implementer is told to report a subtask that needs a new service, a cost or a right as blocked, and such work goes through a change the owner approves. A phase that is merged, being merged or stopped never changes, a phase with work is not removed, and a commit that was checked against the plan before is checked and reviewed again. No change grants a right; a new command is asked about before it runs. |
| R-PLANMODE-2 | With no material gap and with the work permitted, store the validated plan and start execution without an introductory survey. On a dependency conflict, incomplete requirements or a missing permission, ask only the related questions. Reordering, changing boundaries, merging or splitting the user's phases is agreed first. |

### 6.4 The single survey and the start

| ID | Requirement |
| --- | --- |
| R-SURVEY-1 | All questions that can be seen in advance, including late-phase risks, are collected into one round before the first phase: clear wording, options with brief consequences, a recommendation, and room for a free answer. An unknown product gets an open question. Known facts, and decisions that follow from the code and the project rules, are not asked. |
| R-SURVEY-2 | Product decisions are separated from **permissions**. The same message asks for the rights the task needs: writing state, push, pull requests, merge, replacing the run's own phase branch after a rebase, automatic deployment, paid resources, background runs. Repository, branch and consequence are named for each. A planning-only request does not ask for execution rights. Consent is never extended to another project. A future confirmation that needs an artefact which does not exist yet is marked in the plan. |
| R-SURVEY-3 | The user may pick options, answer in their own words, or delegate technical decisions to the Manager. **Delegation grants no additional right. Silence confirms nothing.** After a partial answer only the remaining material questions are asked. A new round needs a real gap, contradiction or new risk. |
| R-SURVEY-4 | While a mandatory answer is pending, the state is `NEEDS_OWNER` or `WAIT_PERMISSION`, saved in storage that is already permitted. No service branch is created just for the survey when remote writes are not yet permitted. Gvidanto explains whether the dialogue can move to another environment. Until clarification ends there is no Implementer, no product edit, no working branch and no pull request. |
| R-SURVEY-5 | After clarification, answers and their reasons are recorded in `DECISIONS.md`, and `PLAN.md` is written or completed. For each phase: result, boundaries, dependencies, verifiable criteria with IDs, tests, merge conditions and post-merge checks. The current stage is stored in `STATUS.md` and `state.json`. The user sees a compact plan with assumptions. If the user ordered implementation and the start conditions hold, work starts at once; a separate plan approval is needed only on request or by project rules. |
| R-SURVEY-6 | If merging deploys a site automatically, the exact repository, branch, environment, kind of publication and phase coverage are agreed **once, before the first phase, for this project**. The answer holds until the agreed work ends or it is revoked. On refusal Gvidanto continues the permitted pull-request preparation and stops before a real publication. Side effects of creating branches, pull requests and comments are considered too. |
| R-SURVEY-7 | Every right is checked right before each write that needs it, with the time of that moment. A right with an end that has passed stops the write; only the owner can give it again, for exactly this run, its repository and branch, and every fact is then read anew. A right that was refused or never asked about is not added to a run under way. A workflow file the change itself adds counts as one that a push or a merge may start, before GitHub lists it. Consent to an ordinary merge does not cover new spending, a separate release run, publication to an external service, destructive operations, changing branch protection or widening access. Existing mandatory approvals stay in force. |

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
| `REVIEW` | Reads the risk of the change and assigns a fresh Reviewer, for a sensitive change two, one after the other (section 7.3); waiting for CI may run at the same time. Compares the output with the criteria. | `FIX`, a dispute check, or `MERGE_CHECK` |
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
| R-CHECK-4 | A command the module started never outlives the module: a timeout and a cancellation (Ctrl+C, a termination signal) stop the processes proven to be its own, and only those; a further signal does not cut that short. A command that ended while a background process keeps its output open has finished: its exit code counts, and the record says so apart from a timeout. |
| R-CHECK-5 | The files a phase changed, as Git reports them, decide what it has to show; the type the plan gives it (`code`, `config`, `docs`, `translation`, `images`, `mixed`) can only add to it. Code, settings and every file of an unknown kind need at least one agreed command that ran, or, where the run publishes to a repository with remote checks, a check run of a workflow or of a required check that ran on the commit and concluded with success before the merge: one that was skipped or is neutral, and a commit status, prove nothing here. Otherwise the phase stops before it is published. A manifest, a list a tool reads, and a text that instructs a program or an agent are settings wherever they lie. Documents (structure, links inside the repository), translations (every text of the reference language, placeholders, and what a changed reference adds), images (format, dimensions) and other files are checked by the module itself on the commit and again on the target, and their criteria are judged by the independent review with evidence for each. A phase with several kinds needs all of it. An empty list of commands is never recorded as a success. A fault the base already had is not one of the change. |
| R-CHECK-3 | Project tests are run without the Manager's GitHub write authority, as far as the environment allows. |

### 7.2 Review

| ID | Requirement |
| --- | --- |
| R-REVIEW-1 | The Reviewer receives the original requirements, the exact criteria, base and head SHA, the diff, related code and independent check results. A repeated review separately checks the previous findings **and** the whole final change. A diff that is too large is reviewed in parts with recorded coverage; an incomplete review never yields `PASS`. |
| R-REVIEW-2 | The review looks for behaviour errors, negative scenarios, missed requirements, weak tests, regressions, changes of rights or rules, data loss, and unmet release requirements. Every finding has a verifiable impact and a way to reproduce it. Style preferences alone do not block a merge; a written requirement of the project does, also about style. |
| R-REVIEW-3 | A justified finding gets a regression check where applicable, and a fix. A dispute is settled with evidence: a minimal example, or a check by another fresh agent (R-DISPUTE-1 to R-DISPUTE-4). The Manager cannot simply cancel a blocking finding; after a justified rejection an updated verdict is required. The owner is not asked to settle an ordinary difference of opinion. |
| R-REVIEW-4 | The report returns to the Manager, and the module validates its schema and its binding to the revision. With comments permitted, the Manager updates a summary in the pull request in the name of Gvidanto with honest Claude Code attribution. A formal GitHub `APPROVE` from the pull-request author is never published. An ordinary comment is never a ground for merging. |
| R-REVIEW-5 | Report validation is strict: required fields, criterion IDs and compatible values. Allowed verdicts are `PASS`, `CHANGES_REQUESTED` and `BLOCKED`. Empty output, an unknown value, a report for another pull request, an unverified mandatory criterion, or `PASS` with blocking findings does not open the merge. The code verdict and the readiness of external checks are kept separate. |
| R-REVIEW-6 | In a run that routes its reviews a finding has a severity (`critical`, `major`, `minor`, `suggestion`) and a category (`criterion`, `security`, `rights`, `data_loss`, `defect`, `style`), and the module, not the brief alone, checks that they agree with `blocking`. A critical or major finding always blocks. So does a finding of the categories `criterion`, `security`, `rights` and `data_loss`, whatever its severity; none of these can be a suggestion. A minor defect, a suggestion and style never block; style is a suggestion only. `CHANGES_REQUESTED` needs a blocking finding, so a failed mandatory criterion is also written as a finding. No setting changes this. |
| R-REVIEW-7 | A minor finding never keeps a phase going. Up to a configured round (2 by default) it is given to the Implementer beside the blocking ones, who MAY fix it, need not answer it and MAY NOT dispute it. Afterwards, and when the round passes, it is only reported. Suggestions are reported and never fixed in the run; style is left out unless the owner asks for it. What was left open is listed for the owner in the generated status and in the run report. |
| R-REVIEW-8 | A phase has a ceiling of completed review rounds (4 by default). A round is complete when every review it needs has a report; two reviews of one sensitive change are one round; an updated review of the same head is a round of its own. No round begins past the ceiling, whatever failed: a finding that changes in every round, a repeated dispute, a refused report or a restart cannot add one, and no pause, resume, usage limit or new session starts the count again. At the ceiling the run stops for the owner (`NEEDS_OWNER`), the pull request stays open and nothing is approved. The owner's `fix` grants exactly one more round. A round that passed and was overtaken by a moved target branch is not counted (R-UPDATE-1), and a commit the owner made or accepted gets one round when none is left (R-UPDATE-4). |
| R-REVIEW-9 | A review that did not come about is no review round. A `BLOCKED` report names what is missing (`needs`: evidence, access, a tool or a decision); the owner's `resume`, with words of their own as evidence when they have some, asks another Reviewer for the same review of the same round, with new files and another permitted model where there is one. A Reviewer that returns no report in time is replaced the same way twice; then, and after three refused reports in a row, the run stops for the owner. The attempts are counted apart from the rounds, a report that could not judge is kept and marked as replaced, and neither they nor a usage limit complete or begin a round. A blocking finding of a replaced report stands: the stop names it, the Reviewer that makes the review again answers it (`carried`: whether it holds, with evidence) and cannot pass with one that holds, and the round cannot pass at all while one is neither fixed nor decided by experts. The other Reviewer of a pair is not told of it (R-ROUTE-4). What such a report found without blocking is listed as left open. |
| R-REVIEW-10 | One defect that both reviews of a round name (the same file, at most three lines apart, the same expectation and a like impact; a word on each side that the other lacks, a different number, name of the code or negation makes them two, and without a line only identical words are the same) is one finding with both opinions and the graver severity. It is fixed, or decided by experts, once for both. What is not proven to be the same stays apart. When only findings that do not block are left, no fix is asked for. |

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

In a run that routes its reviews (R-ROUTE-1) the report also has `pass`, the
number of the review in its round, and every finding a `category`
(R-REVIEW-6). A run started before version 0.4.0 keeps the format above.

### 7.3 Who reviews

| ID | Requirement |
| --- | --- |
| R-ROUTE-1 | The risk of a change is one of `simple`, `normal`, `complex` and `sensitive`. The module decides it for every round anew by a deterministic rule over the facts Git reports about the whole change from the base to the head: paths, modes, changed lines and the definitions a changed line stands in. No text of the plan, of the pull request, of a commit message or of an agent is an input. The change has the highest risk of any of its files. Prose that instructs a program or an agent is not documentation. What cannot be read counts as `sensitive`. A phase that was sensitive in a round stays sensitive. |
| R-ROUTE-2 | Every reason for a risk is a code of a closed list with the files that gave it, and is recorded with the review. The risk decides who reviews and how often and nothing else: every review looks at the whole change, and no risk lowers a requirement. The documentation says that the rule is a heuristic that can miss and overstate. |
| R-ROUTE-3 | The order of the Reviewer's models follows the risk: by default `sonnet`, `opus`, `fable` for `simple`; `opus`, `fable`, `sonnet` for `normal`; `fable`, `opus`, `sonnet` for `complex` and `sensitive`. For `normal`, `complex`, and a sensitive change with one review, the comparable families (`fable`, `opus`) that did not write the change come before the one that did; a weaker family is never moved ahead of them for the sake of a difference. The models of the author are those reported for the commits of the phase, else the ones named for them, and the record says which. A model that cannot be used is passed over as in section 10.1; when one model is left, a new context of the same model reviews. |
| R-ROUTE-4 | A sensitive change gets two reviews in one round, of the same head and base, by two agents in new contexts, unless the owner switched the second one off. The second one prefers another family than the first ran on. Neither brief holds the result of the other review; the second review is made also when the first requested changes, and one fix gets the findings of both under names that cannot be confused. A round passes only when every review it needs passed on the current head, base and pull request; a missing, stale or failing one is never covered by the other, and two reports of one agent identifier are not two reviews. |
| R-ROUTE-5 | The order comes from the first of: the strict model; the owner's list for the Reviewer; the Reviewer's order when the routing is fixed; the owner's order for the risk; the owner's order of the run; the built-in order for the risk. An explicit order of the first three and the fifth kind is not reordered by the author's model. Whatever the order, the risk is still read and R-ROUTE-4 holds. |
| R-ROUTE-6 | The status, the review records and the run report say why a review was asked for as it was: the risk, its reasons, the round and the number of the review, the order, and the model the module named beside the one the Manager reported, never as verified. The report counts rounds, reports and separate reviewer runs apart. |

### 7.4 Disputes and experts

| ID | Requirement |
| --- | --- |
| R-DISPUTE-1 | A decision of an expert is kept by the defect, the code it was about and the evidence that was given, not by the name or the words of a finding. The same place alone makes no two findings the same defect. The same defect in unchanged code is asked about again only when the Implementer names evidence nobody gave before, and only while an expert is left for it; a change of the affected code makes it a new question. A finding that a review repeats word for word after an expert rejected it on the same commit is given to nobody to fix: beside other findings it is left to the next review, alone it goes to the owner. |
| R-DISPUTE-2 | At most two experts judge one finding in the same code (`expert.max_per_dispute`, 1 or 2). A second one is asked when the first could not decide, and when it alone rejected a grave finding (critical, or of the categories `security`, `rights`, `data_loss`). The second one is a new agent, prefers another comparable model, and is not told of the first. Two that disagree, or a grave finding rejected by one alone, go to the owner, also when the setting allows one expert only; the finding stands until then. |
| R-DISPUTE-3 | An expert decides by evidence or says `inconclusive`. It has no authority over a finding, a merge or a right: only an updated review drops a finding. |
| R-DISPUTE-4 | The run names to the Manager the effort asked for (`expert.effort`, by default the highest) and to the expert its field, taken from the module's reading of the change. The effort is a request: where the host offers no such choice the expert runs at the effort of the session, and nothing claims otherwise. |
| R-EXPERT-4 | An expert MAY ask once for up to three experiments. An experiment is an agreed check of the phase, word for word, on the commit in dispute, with new files the expert wrote. Only the module runs it (`EXPERIMENT`), only with the right `run_checks` in force, for at most 15 minutes, in a disposable copy without a network, without the user's files, with nothing writable but the copy and under limits for memory, processes and the size of a file. Nothing of the session's environment reaches the sandbox, the program that makes it included, and the copy does not say where it came from; the one exception is the system's table of mounts inside, which names the directory the copy lies in. The isolation is tried on every use, and every process visible inside is part of the trial. Where it is not proven nothing is run, that is recorded, and the expert decides from what it can read. The result goes to a fresh expert of the same dispute as evidence, and changes no work tree, no branch and no finding by itself. |

### 7.5 Files renamed or deleted

| ID | Requirement |
| --- | --- |
| R-FILES-1 | The Implementer has no tool that renames or deletes. It names each operation in its result (`file_operations`: `rename` or `delete`, the path, the new path, the criterion that asks for it), and the module does all of them, or none, in the phase work tree before the commit. |
| R-FILES-2 | An operation is refused for a path outside the work tree, through a link, of Git or of Gvidanto, that is no file Git tracks, whose name another system reads as a different one, or whose new place is taken or ignored by Git; for a deletion of a file that neither the phase, its criteria nor an open finding names and that the phase did not add; and when a document would keep a link to a file that is gone. Places that still name an old path are shown to the Reviewer. The files Git is about to record are compared with the operations before the commit is made. A change of the case only is refused where Git does not tell the case apart. An interrupted operation is undone before anything else is committed. What the form cannot express is reported by the Implementer as a block. |

## 8. The only path to merge

The Manager decides whether a phase is ready. Immediately before the request
is sent, the module re-checks every mandatory condition itself.

| ID | Condition |
| --- | --- |
| R-GATE-1 | Project, permitted actions, active phase, target branch, pull-request branch and repository all match. The Manager holds the current lock. There is no pause request. The pull request is open, not a draft, has no conflict and no unexpected foreign change. |
| R-GATE-2 | All mandatory criteria are met. There is a fresh `PASS` for exactly this diff, from every review the round needs (R-ROUTE-4); mandatory local and remote checks succeeded; no blocking finding is unresolved. Both check runs and commit statuses are considered, with their exact origin, re-runs, and binding to the current revision. Two results of one name are two results: one replaces another only when GitHub's workflow run, job and attempt prove that it is a re-run, and a doubt is never green. The results are complete only when every workflow run of the commit has finished and every workflow proven to run for it has appeared, one the change itself adds included; results that were all skipped or neutral are no evidence. "No CI configured", "no workflow applies to this commit", "nothing reported", "required result missing", "pending", "results that contradict each other", "access denied" and "real failure" are different outcomes. For a project without CI, and for a commit no workflow applies to by the triggers of its files at the head and at the base, an explicitly agreed set of local checks is enough; no hidden requirement to start paid CI is created. |
| R-GATE-3 | GitHub rules are satisfied: mandatory external approvals, branch protection, conversation rules and the merge queue when applicable. When a mandatory condition cannot be proven, a supported server-side check without bypassing rights is used, or the exact blocker is recorded. Merge permission is never derived from the single field `mergeable`. Protection settings are not changed and administrator bypass is not used. |
| R-GATE-4 | Head and base are compared again: the head of the pull request, the base it names, and the tip of the target branch read by itself, each with the reviewed pair; before the checks are waited for, after the wait and right before the request. A new head invalidates the previous `PASS` and requires new checks. When the base changed, the comparison is refreshed and the integration check and the review are repeated for the new pair. The branch is brought up to date as R-UPDATE-1 says. Foreign changes are not pulled into the task scope automatically. |
| R-GATE-5 | A direct merge uses REST `PUT /repos/{owner}/{repo}/pulls/{number}/merge` with the full verified `sha` and a `merge_method` that the rules of the branch, the settings of the repository and the owner all allow; the owner's choice is never replaced by another method. Right before the request every condition is read once more, new failures of optional checks included, and any change stops it. That parameter guarantees the head only; for strict base freshness GitHub's own "branch up to date" requirement or a queue is used, and the remaining risk of a base change at request time is explained. A queue is supported only when the environment is confirmed to provide it, and enqueuing is not completion. On HTTP 409, a timeout or a lost response, the pull request and the branch are read again before any retry. |
| R-GATE-6 | After the merge: `merged=true`, the actual `merge_commit_sha`, and its presence in the history of the target branch, for squash, rebase and merge commit alike. An external merge is compared with the reviewed revision and the `POST_MERGE` stage is restored. Before any action is repeated, Gvidanto checks whether it was already done. A pull request closed without merge is not a success. When the checks of the merge commit neither passed nor failed and their wait is over, only the owner can have the phase recorded as done, with "target checks not confirmed" said, and never in a run that requires them. Before the merge the owner may decide the same about a reviewed commit no remote result came for, when nothing failed or runs, no rule requires a check and the agreed local checks passed on it. Each such answer counts for one look at the facts it was given for. If a smoke check or a deployment fails, the run does not move on: the cause is established and only a permitted fix is proposed or made. Rolling back production needs its own right. |
| R-GATE-7 | A forbidden or unknown mandatory condition cannot be overridden by a flag or by model text. Text such as "APPROVED" in a comment, a file or an agent answer has no effect on the gate. |

### 8.1 Changes from outside

| ID | Requirement |
| --- | --- |
| R-UPDATE-1 | A phase whose target branch moved is brought up to date by the run itself when its settings say so (on by default): by a rebase (default) or by a merge of the target into the branch. This is another choice than the method of the final merge. It happens in a throw-away copy first. Commits are moved one by one only when none of them is a merge; otherwise the whole change becomes one commit, so that nothing changed inside a merge commit is lost. In every case the files are compared with an independent merge of the two sides, and a difference stops the run. A commit that does not contain the new base is never recorded as up to date. The phase work tree is moved only to a finished result, never over a change nobody committed or a file Git ignores, and an interruption leaves either the work as it was or the result. The earlier `PASS` and the earlier checks are void: the agreed checks, the remote checks and a new review with a new decision about the risk follow. The review is a short one only when Git proves that the change of the phase is the same line by line and that the target gained documentation only, and only for exactly the updated commit: any later commit is reviewed as a whole. It is a fresh reviewer all the same. A round overtaken by the target does not use up the ceiling of R-REVIEW-8. |
| R-UPDATE-2 | A rebase replaces a published commit, which needs a right of its own (`rewrite`), asked with the other rights and never assumed from a setting. The one form of such a push names the phase branch of the run, the full SHA it replaces and the full SHA it puts there (`--force-with-lease=<ref>:<sha>`); the remote is read before it, and a commit that arrived in between is refused by Git and never lost. The same holds for an ordinary push: when Git refuses it because somebody pushed, the run takes that commit over or asks about it, and a push that failed for another reason can be repeated. The target branch, the service branch and every branch of somebody else are never rewritten. |
| R-UPDATE-3 | A conflict goes to the Implementer, who changes the conflicting files only; what the files hold in the end is checked, whoever staged or committed them: no line Git wrote between the two sides is left, and every other file is as Git put it together. A file that conflicts and holds no such line (deleted or moved on one side, or not text) is never taken as it lies there: the result says which side is kept or that it is deleted, the module does it, and the reviewer is told. The work tree gets exactly the files of the merge in the copy, whatever merge settings the user's repository has. A conflict that the work tree does not have (another checkout, one that was put back) is laid out again; put back a second time, it counts as not resolved. When the Implementer cannot resolve it, it goes to a fresh expert and once more to the Implementer; then to the owner. After three updates in a row (configurable down to one) without a merge, an expert looks at why, then the owner decides. |
| R-UPDATE-4 | A commit somebody pushed to the phase branch is taken over when it continues the published work and changes only files the phase touches; it is checked and reviewed like any other and nothing is approved by it. A rewritten branch, another file, a change of automation or agent instructions, or a commit of the run (a resolved conflict included) that was not pushed and would be left behind needs the owner's answer `accept`, which is about exactly one commit and is refused when the branch moved again. Before the work tree moves, uncommitted work becomes a commit, and a commit that neither the new, the published nor the target's history holds gets a local branch of the run (`gvidanto/<run>/kept-<commit>`), which is recorded, shown to the owner and never pushed. |
| R-UPDATE-5 | A pull request merged from outside, in whatever stage, counts only at a commit whose latest complete review round passed; who merged it is recorded, and the check after the merge follows. Otherwise the run stops, and only the owner's `accept` goes on, recorded as not reviewed. A pull request closed without a merge stops with an explanation, and the run goes on once it is open again. |
| R-UPDATE-6 | When a remote check fails on the merge commit, the run goes on only when that check passes on the same commit after a re-run, or when a later commit of the target has the merge in its history, reports every check that failed as good from the same source, and still holds the change of the phase: each file as the phase left it, or with every line it added and without every line it removed. When a file is back as it was or lines of the phase are gone, the owner says whether that commit is the repair (`accept`, for exactly that commit); the agreed checks still have to pass there. Which of the two it was is recorded with both commits. |
| R-UPDATE-7 | A shallow clone gets the history it lacks: the commit, then more of the branches concerned, then all of it. That holds wherever the run needs a commit or has to say how two commits are related: a clean copy, a phase another session goes on with, an update of a branch, the check after a merge, and the service branch of the records. What a boundary of the clone hides is never reported as missing work, an unrelated history or a rewritten branch; a branch that was rewritten or deleted is still refused, and a history that cannot be fetched is not judged. A merge is never repeated for it. An answer that shows is not enough: where a branch left its target, and that a commit is not in a history, counts only when no boundary could hide a newer common commit, before and after the answer was read (D-183). So an update and a commit taken over from outside give the files a full clone gives, or the run stops before a commit, a push or a merge and names the command that completes the clone. A recorded commit is looked for by its name, on its branches and at its pull request before it is called missing, and a remote that cannot be read is no missing work. A copy that lacks a file of its commit (a partial clone) is never checked, reviewed or merged. |
| R-UPDATE-8 | A technical fault (GitHub or the remote does not answer) is tried again at most three times in a row for each cause without the owner, on by default. These attempts are counted apart from usage limits and from review rounds, end with the first success or with the owner's `resume`. A merge request without an answer counts as an attempt, also the first one, and is counted before it is sent, so that the count holds when the process dies: it is looked up before anything else, it is never sent twice in one step, and at most three are sent in a row before the owner looks again, also in a run without these settings. Only a confirmed merge, a refusal by GitHub or the owner ends that row. |
| R-UPDATE-9 | No stop is a dead end: each is read again on `resume`, takes an answer or a renewed right, or says that the run is to be closed and why. A stop that only an answer ends (loop protection, an unsettled dispute, an unresolved conflict) is left on `resume` for a push, a merge or a close somebody made on GitHub, and comes back when nothing of that is left; `fix` and `stop-phase` are refused when the pull request is not as the stop knew it, except `stop-phase` for a closed one, which is recorded as closed. Stops an earlier version recorded without a second look are read again as well. |
| R-UPDATE-10 | An update stands beside the rest of the run: the lease is renewed while the module copies, merges and moves files; the evidence a phase has to show is made again for the updated commit and for a commit taken over from outside, by the files of the new change; a change of the plan of the phase gives up the update under way, puts the work tree back to the recorded commit and keeps by name what somebody worked on. A stop for that conflict ends with it; every other stop the owner has to answer stays, also one that stands behind another. A commit from outside carries the open blocking findings of the round, and those that are with the Implementer or an expert, into the next one, where the Reviewer has to answer each; there, as after a change of the plan, only work the Implementer did with a brief that named a finding lets a Reviewer say that it no longer holds, and for one that had been given out for a fix the commit from outside does as well. A merge of a commit that was reviewed only before the plan of the phase changed stops like one nobody reviewed. Code no agreed command runs needs a remote result after a merge somebody else made, too: when none came, the run stops, and only the owner's `accept-unconfirmed` records the phase as done with that said. |

## 9. Project memory and recovery

The portable default store is a separate service branch in the same
repository, for example `claude/gvidanto-state/<target-id>`.

| ID | Requirement |
| --- | --- |
| R-STORE-1 | Compatibility with branch rules, build costs and previews is checked first. The branch is not created without permission for such writes, and it is never merged into the target branch. If the store is unsafe or unavailable, one agreed alternative is offered and Gvidanto states whether moving between environments remains possible. Local storage is acceptable for simulation. |
| R-STORE-2 | Mutable state of a run is kept apart from general settings. Under public visibility the content is checked before writing. For a confidential goal or attachment, a safe description and links with suitable rights are stored; closed material is not copied into a branch, a pull request or a comment. If a move without disclosure is impossible, state is kept locally and Gvidanto says which data will be needed to continue. |
| R-STORE-3 | Machine fields have one source of truth; readable views are generated from it. The owner's manual decisions are not overwritten without reconciliation. GitHub itself is the source of facts about GitHub. In a generated Markdown file the words of others make no tag, comment, picture, link or reference: they are escaped for the file so that a reader sees what was written and follows nothing made of it, and the stored text stays as it is. A link the module makes itself is kept. A written-out address stays one (D-190). |
| R-STORE-4 | Working pull requests carry only the documentation updates the project requires. Service records made after a review do not change the SHA under review. If mandatory project documentation does change the head, a new check is started, without endlessly appending results to the same commit. |
| R-STORE-5 | One run per target branch is protected against simultaneous local and cloud managers. All related state changes are written as **one commit** on top of the revision that was read, and the remote branch is updated fast-forward only. A time-limited lease carries an owner ID, a generation and a renewal. On conflict the second manager re-reads the state and performs no duplicate action. Before an external write the authority, the generation and the expected revision are checked again. Active work can be handed to another environment at a save point. While the module itself works for long (agreed checks, experiments of an expert, a wait for remote results) it renews its lease on the revision the work began at, at the latest when half of it is gone; when the stored run has another revision or another holder by then, the work stops and nothing of it is saved. A store that cannot be reached for the moment is no result of the work and does not stop it; when the lease ends that way, the work ends once with the error of the store. A save with an older generation of the lease is refused whatever revision it names. A session that no longer holds the run writes nothing at all: every journal entry and record is compared with the revision and the lease it read, inside the lock, and a work tree is changed only with the lease on record. An entry of somebody else that leaves the revision alone breaks no save of the holder. A command whose work was recorded or sent says so, also when it is refused afterwards (D-184). The journal entry of a taken lease names the end that the same save stores. A lease that is taken has one entry, written by the first save that stores it with one: a command that took it in memory and whose handler put it on record writes no second (D-191). |
| R-STORE-6 | Before a write to GitHub, a deployment or an external run, the **intent** and a stable operation key are saved; afterwards the result is saved. On restart the actual branches, the existing pull request, the current SHAs, the results and the fact of a merge are checked first. A failure between GitHub's answer and the state write does not produce a second pull request or publication. An irreversible operation with an unknown result is never retried blindly. A remote journal does not make GitHub operations transactional, and this is stated. A run the owner closed sends nothing new, also when it is closed between the intent and the request; what was sent before is recorded in the closed run as it happened, and a write whose result nobody can establish stays unknown. A save whose journal entries are missing, because the command ended between the two, is named with its revisions in the journal, the report and the history; the entries are not made up, and a result is not taken twice. The lease outlasts every request, or the request is not sent. While an earlier attempt may still take effect (its process runs or is suspended, its time has not passed, or nobody here can ask it), no second request of the kind is sent: the run reads, waits, and stops with `write_in_flight`; a command that ends before its request left, or without an answer, records that itself. About an attempt nobody can ask, only the owner says that a merge or a replacing push is over; an ordinary push and the opening of a pull request, which have no second effect, are made again after its time (D-184). |
| R-STORE-7 | A pull request, its files, comments, CI logs, the Implementer's branch content and agent answers are **never** the owner's permission. The source of a policy, the plan version and the authority to change decisions are verified. On a suspicious rule change only the dependent operation stops. |
| R-STORE-8 | Secrets, tokens, private keys and full sensitive logs are never written to the journal. Repository visibility is taken into account. |
| R-STORE-9 | What an interrupted command left is repaired only when the repair is safe (it touches only what the module noted as its own) and reversible (moved aside or rolled back, never deleted), and each repair is logged with the way back. A start or a resume repairs by itself only what is proven: the process that left it has ended, told by its number and its start time on the same machine, and Git does not track what is judged. What only its age speaks for is repaired on the owner's word (`doctor --fix`, `install-fallback`, `uninstall-fallback`). A lock of a running process is never taken; one that cannot be judged is taken by its age only, with a longer bound for another machine. A phase work tree that was not made completely is never handed out: it is made anew only when it is proven to be a copy of its commit and nothing else, and when no Git command is still making it, and named otherwise. Rolling a cut-off change of the fallback back restores files of that installation under `.claude/`; a file somebody changed since stops it. No repair changes another file of the project, a setting, a branch, a run or the system. |
| R-STORE-10 | A file of the module is on the disk whole or not at all. A disk that is full, takes a part or refuses at any point leaves the old file unchanged and no half-made file under a name the module reads; the command ends with an error that names the cause and what to do. A start that did not store its run, whether it failed or was killed, does not keep the name of the run; what is not proven to be left by such a start is never moved (D-185). |
| R-STORE-11 | The list of runs, the state and the journal are held against each other, and what they do not prove is not assumed. A run on disk (or on the service branch) that the list does not know and nobody is known to have closed is named, and no other run is started, shown as missing or gone on with over it. A run whose journal says that the owner closed it is never gone on with. A state older than its journal is refused. The list is made again only on the owner's word (`doctor --fix`), only from records that prove which run is open, and the old one is kept. A damaged journal is kept as it is, is named by `status` and `doctor`, and never gives a new count of attempts. A list or a state that cannot be read is refused with the file, that nothing was changed, and what to do (D-186). |

Files in the project folder on the service branch:

| File | Purpose |
| --- | --- |
| `PLAN.md` | Goal, boundaries, phases, dependencies, criteria, tests and links to the source plan. |
| `DECISIONS.md` | Decision, reason, scope, who decided, expiry or revocation condition, open questions. |
| `STATUS.md` | Current phase, pull request, SHA, checks, blocker, who acts next and when. |
| `state.json` | Schema version, project, revision, mode `GOAL` or `PLAN`, preparation stage, IDs of open and resolved questions, plan version, execution state, counters and operations; since schema 7 the model policy of the run (absent for a run started before it), the models passed over, the count of automatic recoveries, and what a recorded limit covers and who recorded it; since schema 8 how the run reviews (absent for a run started before it), the risk of the current change with its reasons, a round the owner granted, and the model named and reported for every commit and review; since schema 9 how the run asks experts (absent for a run started before it), the technical attempts at a review, the code and the evidence behind every decision of an expert, the experiments, and which reviews a change of the plan made void with the findings it carried on; since schema 9 also how the plan was read and checked, its versions with their reasons and approvals, and whether phases need the evidence of R-CHECK-5 (switched off for a run started before it) |
| `reviews/<phase>/<head>/<round>.json`, or `<round>-p1.json` and `<round>-p2.json` for two reviews in a round, with `-t<n>` for the report of the n-th Reviewer that took the place of another | Review reports, findings and their resolution. The verdict that stands is the one in `state.json`; a file that says something else is kept aside (`….replaced-<time>-<n>.txt`) and written again. |
| `events.jsonl` | Journal of material transitions with UTC time, operation identifiers and results. |

### 9.1 The history of the runs

| ID | Requirement |
| --- | --- |
| R-HIST-1 | Every run has a folder `.gvidanto/history/<date>_<run>/` with `SUMMARY.md`, `REPORT.md`, `report.json`, `events.jsonl` and, once there is something to hold, `reviews/`, `experts/` and `diagnostics/`; `.gvidanto/HISTORY.md` is the index. The date is the UTC day of the start; the name never changes. It is written without a command: at the start, with the plan and each change of it, at the end of a phase, when a wait changes and when the run ends or is closed. |
| R-HIST-2 | The folder is an export. The records of the run stay the one source, the journal among them; the export names the bytes it was made from and is never read back as a record. A failure to write it changes nothing of the run, and an interrupted export or removal is completed by the next one, without being taken for somebody's edit. A run of an earlier version gets its folder from its records, which are not changed. |
| R-HIST-3 | It is written under the lock of the store, and on a service branch in the commit of the records it belongs to. The index is made from the folders. Reading (`history`, `report`, `status`) writes nothing. |
| R-HIST-4 | The history of a run leaves the machine only with `--store-branch`: to the service branch of a private repository with that choice, to that of a public one only with the owner's separate consent for this run (`--history-public`). No setting and no earlier run gives the consent. That a repository is private is read again for each commit; the history of a run without the consent stays out of a public one. Records of a run are not written to the branch of a repository that became public, or whose visibility cannot be read, until the owner accepts a public one for this run; the owner can do so while pausing or closing it, without setting it going. |
| R-HIST-5 | The folder of a finished, closed run is removed once it is older than the configured days (90 by default), at a change of the store and never by reading. A run that did not finish, the active run, a file the module did not write and one that was changed are never removed or overwritten. A clock that went back removes nothing. The history of Git is never rewritten. |
| R-HIST-6 | The content comes from recorded facts: time per phase and wait, repeated launches, findings, models as reported, switches, decisions of experts, conflicts and updates of branches. Costs are stated only when known, which they are not. Every text passes the redaction again, no telemetry is collected and no model is asked. |

## 10. Never hanging in a wait

| ID | Requirement |
| --- | --- |
| R-WAIT-1 | A working state always has a next actor and a concrete action. A ready pull request goes to the Reviewer at once; findings go back to the Implementer at once. The Manager does not wait for a message from an agent it has not assigned. |
| R-WAIT-2 | The states `WAIT_CHECKS`, `WAIT_EXTERNAL_REVIEW`, `WAIT_LIMIT`, `WAIT_PERMISSION`, `NEEDS_OWNER`, `PAUSED`, `BLOCKED` and `DONE` are distinct. Each stores the last observation, the next step and the way to wake up. A bounded wait has a deadline and an action on expiry. New data is processed idempotently. A network error does not require a product decision. |
| R-WAIT-3 | A short wait for CI uses bounded polling in Python with a growing interval and no model call per poll, respecting GitHub rate limits and `Retry-After`. A long wait saves a continuation point. |
| R-WAIT-4 | When a Claude limit is exhausted, Gvidanto does not switch to a paid API or to paid usage credits and does not count on one last model call. A sudden stop is recoverable from the last saved point without a final message. A limit of one model moves the run to the next model its policy permits; a limit that covers every model, or whose reach is not known, makes the run wait. A wait at a limit ends automatically only inside the owner's agreement (R-WAIT-8, R-MODEL-6), and at any time by the owner's `resume`. The documentation explains how to check that paid usage credits are off; the plugin cannot read or guarantee billing settings. |
| R-WAIT-5 | Locally, an active session is supported and a background Claude Code session is documented where the feature exists; sleep and shutdown of the machine are taken into account. In the cloud, an ordinary session with GitHub connected is used. For long pauses a ready instruction or template for a standard Claude Code scheduled task is provided: start on supported pull-request events plus a fallback check, for example hourly, while the project is active. Feature availability and plan limits are stated, among them that a scheduled task runs on one pinned model and so provides no fallback chain of its own. Completion of CI is not assumed to be an available trigger. |
| R-WAIT-6 | One pull request has exactly one performer. Simultaneous fixes through an automatic fixer and competing Manager launches are excluded. |
| R-WAIT-7 | A scheduled wake-up reconciles with fresh GitHub data and continues **only an already permitted** project. It never starts a new project, never changes permissions, never ends a pause, never answers for the owner and never trusts the text of the event. It MAY end a wait at a usage limit of an already permitted run, under the conditions of R-MODEL-6 only. It does not rely on the automatic start of a skill that is declared for explicit user invocation only: a model-invocable continuation handler with an authority check is provided. Policy and control code are loaded from the trusted installation, because a pull-request event may open a cloud session on the head of that pull request. |
| R-WAIT-8 | Wake-ups are agreed at the very start; the agreement states that it covers the automatic recovery after a usage limit when the run recovers automatically, and no second question and no default stands in for it. At completion Gvidanto disables the wake-ups it created, within its rights, or reports exactly what remains enabled. Without a real wake-up mechanism it keeps `resume` and an honest status and never simulates monitoring after the session ended. |
| R-WAIT-9 | Defaults, all configurable through the settings (section 3.1) and the options of a run, always inside fixed finite bounds: after two repetitions of the same error without progress the diagnostic method changes; after two unsuccessful fixes an independent analysis is requested, after which one more fix is made; and a phase has at most four completed review rounds (R-REVIEW-8), a ceiling that follows the two other limits when the owner changed them and not it. Automatic recoveries from a usage limit are bounded in time (R-MODEL-9). A limit never becomes automatic approval. The remaining blocker is escalated with evidence, a recommendation and a minimal question. |
| R-WAIT-10 | After phase zero the owner is interrupted only for an unforeseen material decision, a missing right or access, a mandatory personal check, a new risk, or exhaustion of reasonable recovery. Otherwise there are brief messages about a finished phase, a significant wait or the end of the project. The final message contains a table of phases, pull-request links, confirmed SHAs, checks and tests, review rounds, open limits, document links and what is left to do. While checks run or a review on GitHub is missing, the owner is not named as the one who acts next. |

### 10.1 Models and usage limits

The module calls no model and cannot select or verify the model of a
session. It names a model for a subagent, records what is reported to it and
decides from those records.

| ID | Requirement |
| --- | --- |
| R-MODEL-1 | Defaults with no configuration: the model order is `fable`, `opus`, `sonnet` for the Planner and the Expert, `opus`, `fable`, `sonnet` for the Implementer, the order of R-ROUTE-3 for the Reviewer (`fable`, `opus`, `sonnet` with fixed routing), and `opus`, `sonnet`, `fable` as a preference for the Manager, whose model the host decides; `haiku` is used only when the owner names it; a model passed over for its limit is used again after its recorded reset; recovery after a usage limit is automatic inside the agreement to wake-ups, at the times of R-MODEL-9; paid usage is never used. Models are named by the host's aliases only. |
| R-MODEL-2 | The policy of a run is one of: the built-in orders of the roles, the owner's own order, or one strict model. A role MAY have its own list and then uses nothing outside it; in a run with the owner's own order a role without a list uses that order. Every agent action names the model to use and the permitted fallbacks; the Manager passes the model to the agent tool and never chooses one itself. A run started before model policies existed has no policy: no model is named and nothing about its limits changes. |
| R-MODEL-3 | A strict policy never uses another model: no fallback is named, the run waits while the strict model cannot be used, and a Manager session known to run on another model does not move the run. A session whose model is unknown is not refused, and the status says that the model is not known and cannot be verified. The model options of a start apply to a new run only; a start never continues or changes a run that exists. |
| R-MODEL-4 | A recorded limit states what it covers: one model, every model of the account, or unknown. Only a record for one model lets the run go on with another; an unknown reach is treated as covering everything. A model is passed over for one of three reasons: its usage limit, not being offered to the account or host, or being usable only on paid usage. A model passed over as paid is not used again in that run: no later record of another kind, no reset time, no waiting time and no `resume` brings it back, and a later record as paid replaces an earlier one of another kind. The other two are tried again on the owner's `resume`, and a limit also at the time of R-MODEL-9. When the owner switched that return off, a role does not move back up its order while it still has a model that was never passed over; when none is left, the models whose limit is over as recorded are used again, so that no role waits for ever. A record never closes, deletes or undoes anything, and the result of the action that was out is still accepted once. |
| R-MODEL-5 | What is known about models is recorded with its source: named by the module, reported by the Manager, or seen by a hook of the host. Nothing is shown as verified. A recorded reset time is when the module tries again, never proof that a limit is over. The model of the Manager's session is never switched by Gvidanto; the owner is told once when it is not the preferred one. |
| R-MODEL-6 | A wake-up ends a wait at a usage limit only when all of this holds: the run has a policy with automatic recovery on; it is in execution and no longer being prepared with the owner; the owner's agreement to wake-ups is recorded and in force; the run is not paused and waits for no decision of the owner; no other session holds it; the session of the wake-up is not known to run on a model outside the run's order for the Manager; the limit may be tried again (R-MODEL-9; and when every model of the role that acts next is passed over as well, one of them may be used again); and the tries of R-MODEL-9 are not used up. After that only the owner continues. Of several wake-ups at once exactly one recovers the run; the others write nothing. The session that a hook recorded as limited MAY end that record itself when it runs again: with automatic recovery on, only for a limit a hook recorded for exactly that session, under the same bound, only when a model of the role that acts next may be used, never while paused, and never when the owner refused wake-ups (manual operation, in which nothing recovers by itself); a granted or unexpired agreement is not required, because no wake-up is involved. A refused wake-up writes nothing (in a run with the fixed rule of R-MODEL-9 except the one record that the bound was reached). No recovery repeats an external write. |
| R-MODEL-7 | Hooks of the host are used only to record: a turn that ended with a rate-limit error as a limit of unknown reach, any other error by its kind alone, and the family of a session's model. A hook acts only for the session that holds the live lease of an active run with a policy; a limit is saved only against the state the lease was checked on; a stale or unrelated event changes nothing in the run. Local diagnostic snapshots outside the project may record the outcome for the same session after lease expiry or release at a limit. They grant no authority, contain no event text or session identifier and never go to the service branch. The launcher writes such a snapshot after `start`, `step`, `submit`, `continue` and `resume` as well, and after a refused `continue` or `resume`. No saved setting is needed for them, nothing reads them, nothing removes them, and a snapshot that cannot be written changes no command and no hook (D-189). Whether a session holds a run is decided from the files of the checkout first, so that no unrelated event makes Git contact a remote or changes the copy of a service branch; only a rate limit of the holding session is then checked again on the branch and saved there, within a time limit, and nothing is recorded when that fails. An event the host marks as a subagent's or a teammate's (`agent_id`, `teammate_name`) is ignored before a run is read, also when it carries the Manager's session identifier. A hook stores no text of the host and no identifier of the host besides the session that already holds the lease, never starts a run, grants nothing, ends no pause and never makes a session fail. The host's event carries no generation: a late event of the session that still holds the lease cannot be told from a fresh one, and the documentation says so. Hooks are not relied on as a safeguard (R-ENV-7): without them a limit is recorded by the Manager or the owner. A save by somebody else between the read of the hook and its write, or a writer that holds the store, does not lose the limit: the hook tries again with pauses, within a time limit below the host's, while the session holds the same lease of the same run; a session that lost it writes nothing. Until the limit is recorded a note beside the store holds the report; it grants nothing, is shown by the status, and is recorded by the next command of another session only while the noted lease stands unchanged. The note of an error that is no limit is added only while the lease of the session is in force at the write, which the store judges inside its lock: after a limit the owner recorded, the end of the lease or another manager in between, nothing is added and the hook answers `ignored` (D-190). An event counts for the lease the hook saw when it first read the run: the run, the session and the generation together. Under a lease taken later, by another session or by the same one, nothing of it is written: no limit, no note, no family of a model. The snapshot then says `lost`, and it says so only when the lease went, not when the run only moved (D-191). |
| R-MODEL-8 | The status, the run report and `doctor` show the policy, the models passed over with their reasons, the recorded limit with its reach and what can end it, the automatic attempts used, and model switches and recoveries when a run recorded any. Settings choose only how much of this a report displays; the journal records the same events whatever they say. A shareable summary holds only counts and fixed words. `doctor` reports usage credits as not checkable. While a limit is recorded, a decision the run needs from its owner is named first and the limit beside it, in the status, the JSON, the report and the answer of `continue`. No time of a next try is shown for such a run, and none is said to be kept by a wake-up while none was seen. The status names the session that holds the run and until when, and that nothing shows whether it is still there. |
| R-MODEL-9 | When a limit may be tried again. With a recorded reset time: 2 minutes after it. With none: 30, 60, 90 and 130 minutes after the record, each next one when the limit is recorded again, then every 5 hours, as long as the try is not later than 7 days after the regular tries began, which is when the listed times were used up; then the run waits for the owner (`NEEDS_OWNER`) and says so. The number of tries is bounded as well. For one model only the time counts in which the run itself waited at a limit, not the time it worked on with another model; giving a model up is journalled. All of these are settings with fixed bounds. The row of one model ends with an accepted result of that model for the action as it was handed out last, after its limit was over as recorded, and only then; the row of a shared or unknown limit ends with any accepted result; a result that was out when the limit was recorded ends no wait. A reset time the owner records starts a new row; one the Manager reports does not, and such reports in a row are bounded by the same number of tries and, from the third report on, by the same days of waiting since the first. No time of a next try is shown when only the owner continues, or when it is not before the end of the agreement to wake-ups. The beginning of a row and the tries used are stored, so that every session computes the same moment. Whether a limit, a model, a lease, a right or an overdue action has reached its time is decided at the exact second, and a record that repeats an earlier one is new from exactly that second. A run started before version 0.5.0, and a run whose owner set only the count and the waiting time of earlier versions, tries after that one waiting time, that many times in a row. These are the earliest moments and no schedule: the module starts nothing, a wake-up before the moment does nothing, and one after it may come later. |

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
| R-COMPAT-2 | A locally installed copy does not appear in a cloud session by itself. Separate instructions cover local installation and adding the plugin for a new cloud session; loading of agents and skills is verified. A reproducible fallback installs the same sources into `.claude/agents/` and `.claude/skills/` with an explicit module location and matching command names. Installation directly from the repository works without publication in a catalogue. Two copies are never enabled at once. The fallback changes as a whole: an installation, an upgrade or a removal that fails or is cut off is rolled back or finished. Line ends and a byte order mark in known text files are not a change of an installed file, because Git may rewrite them; every other difference is, and such a file is never replaced or removed. |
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

Added with version 0.3.0: the settings command (`/gvidanto:config`), the
hooks file of the plugin (`hooks/hooks.json`), their documentation in the
README and the guide, and an environment matrix in the verification report
that separates what was verified live, simulated, not run and unsupported
for models, usage limits and recovery.

Added with version 0.4.0: the choice of the reviewer by the risk of the
change, two reviews of a sensitive change, the ceiling of review rounds, the
weight of findings, and the settings for them.
