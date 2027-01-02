# Gvidanto

**An autonomous multi-agent development manager for Claude Code.** Give it
one task, or a development plan you already have. Gvidanto splits the work
into phases and coordinates specialised agents through implementation,
tests, a pull request, an independent code review, fixes and a merge you
control. It comes back to you when a decision is yours, or when it has to
wait for something outside the run.

Free and open source (MIT). It runs inside your own Claude Code session, on
the plan you already have: no API key, no server, no extra service. It
needs no configuration: a run names a model for each agent from a default
order per role, picks the reviewer by the risk of the change, and goes on
with the next model when one reaches its usage limit; a
run that has to wait at a limit can be continued by a schedule you create,
inside the agreement you gave and where the host offers one. The optional
`/gvidanto:config` only changes preferences for the next run.

[Quick start](https://github.com/George2012/gvidanto#the-first-five-minutes) ·
[How a run works](https://github.com/George2012/gvidanto#how-a-run-works) ·
[Autonomy and cost](https://github.com/George2012/gvidanto#how-autonomous-it-is-and-what-it-costs) ·
[Models and usage limits](https://github.com/George2012/gvidanto#models-and-usage-limits-the-defaults) ·
[Examples](https://github.com/George2012/gvidanto#three-examples) ·
[Commands](https://github.com/George2012/gvidanto#commands) ·
[Privacy](https://github.com/George2012/gvidanto/blob/main/docs/PRIVACY.md) ·
[User guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md)

> **Version 0.5.0 (candidate).** Install it straight from this repository; there is
> no tag and no GitHub release. A submission to the official Claude plugin
> directory is prepared, but needs the owner's fresh approval (D-112, which
> withdraws the authorisation of D-090); whether the plugin is listed is
> shown by the directory itself, not by this file. What was
> verified for real, what was simulated and what was not run is listed in
> [docs/VERIFICATION.md](https://github.com/George2012/gvidanto/blob/main/docs/VERIFICATION.md);
> the state of every criterion is in
> [docs/STATUS.md](https://github.com/George2012/gvidanto/blob/main/docs/STATUS.md).
> New in 0.5.0: a merge only on results that are proven to be complete, a
> pull request that is brought up to date when the target moves, every phase
> of your plan kept and the plan checked by a separate agent, longer patience
> at a usage limit, a blocked reviewer replaced, `/gvidanto:history`, and
> `doctor --fix`. All of it, like the reviews by risk of 0.4.0 and the model
> fallback of 0.3.0, was checked against simulations only: no live run used
> it (verification report, sections 12 to 14). A run saved by 0.5.0 is not
> read by 0.4.0 and earlier ("Update, roll back, remove").

## The first five minutes

1. Install the plugin. You need Python 3.11 or newer, Git 2.32 or newer
   and, for real runs, the GitHub CLI signed in. In Claude Code:

   ```
   /plugin marketplace add George2012/gvidanto
   /plugin install gvidanto@gvidanto
   ```

2. Start a **new** session in a Git repository of yours and run
   `/gvidanto:doctor`. It only reads. It prints one line per check (`PASS`,
   `FAIL`, `NOT_RUN` or `UNSUPPORTED`) and says what blocks a run; the usual
   one is a GitHub CLI that is not signed in (`gh auth login`). A missing
   GitHub remote or sign-in blocks only a real run, not the trial run below
   or the demo.
3. Run `/gvidanto:version`. It names the version the session runs.
4. Try a run that cannot publish anything:
   `/gvidanto:start --simulate Add a goodbye command, with a test`.
   Nothing is pushed and no pull request is opened on GitHub. It builds on
   the target branch as last fetched, or on your local branch when there is
   no remote, and never on uncommitted work.
5. When that looks right, start a real run with `/gvidanto:start` and your
   goal. The trial run of step 4 is still this project's run, and a project
   has one run at a time. `start` never continues a run that exists: the
   Manager says that the trial run is a simulation and your request is not
   (the refusal `RUN_CONFLICT`), and starts nothing. Say that the trial run
   is to be closed (closing deletes nothing); your goal is started after
   that.
   Pushing and opening pull requests are always asked about; merging
   is asked about when the Planner finds that the task needs it. Not asked
   or refused, the result is the same: the run stops at a reviewed pull
   request, and the merge is yours. That is a good choice for a first real
   task. The plan is shown but not waited on; to approve a plan before
   anything is implemented, start with `--plan-only`.

That is the whole setup. There is no configuration file to write, no setup
wizard and no question about models: a run uses the defaults listed under
["Models and usage limits"](https://github.com/George2012/gvidanto#models-and-usage-limits-the-defaults),
and `/gvidanto:config` is there only if you want other ones.

## The problem it solves

A larger change is rarely one prompt. You plan it, split it into steps, ask
for an implementation, run the tests, open a pull request, ask a second
session for a review, carry its findings back, check the fixes, merge, and
tell Claude to go on with the next step, often across several sessions. You
are the one who keeps the thread and relays the messages between agents.

Gvidanto does that coordination. You give one task to one session, the
Manager. A control module written in plain Python decides every step from a
saved state, so the process does not depend on what a conversation happens to
remember, and no phase branch is pushed and nothing is merged without a right
you gave.

## What you get

- **One task in, reviewed pull requests out.** Start from a goal in a
  sentence, or from a plan you already wrote (`--plan FILE`): your phases,
  their order and their acceptance criteria are kept. Before anything is
  implemented a second agent compares the plan with everything you asked for.
- **A team of agents, coordinated for you.** A Planner, an Implementer, a
  Reviewer and an Expert, each launched when its step comes. You talk to the
  Manager only and never relay a message between agents.
- **Work in verified phases.** Every phase has acceptance criteria, a branch
  of its own and a pull request of its own. The checks you agreed to (your
  tests) run on the exact commit in a clean copy, and the next phase starts
  only after the previous one is merged and checked again.
- **An independent review of every commit.** A fresh Reviewer with a new
  context, which can only read, reviews each new head of a pull request. It
  is not the agent that wrote the change, and its brief holds the commit,
  the diff and the criteria, not the Implementer's conversation. A change
  that looks sensitive (access, payments, stored data, pipelines) gets two
  such reviews of the same commit, and both have to pass.
- **Fix and re-review rounds with limits.** Blocking findings go back to the
  Implementer, the fix lands in the same pull request, and the new commit is
  reviewed again, at most four rounds a phase by default. A disputed finding
  or a repeated failure goes to the Expert (a grave one to two), and a phase that does not
  converge comes to you with its pull request open. Small findings that need
  not block are fixed along at first and then only reported.
- **Pull requests and merges you control.** Pushing, opening a pull request
  and merging each need a right you give once per run. A merge gate reads the
  facts again and merges only the commit that was reviewed. Without the right
  to merge, the run stops at a ready pull request and you merge it yourself.
- **Progress that survives.** The state is saved after every step, and a
  new session in the same checkout continues where the last one stopped.
  Only one session moves a run at a time; a second one is refused. What a
  session can reach (GitHub, the network, scheduled tasks) is decided by
  your Claude Code environment, local or cloud, not by the plugin.
  Started with `--store-branch`, a run can also be continued from a fresh
  clone or a cloud session, and by a schedule you create while you are
  away. That option is refused where the repository has an active workflow
  or a sign of a deployment, where a rule governs the service branch or its
  rules cannot be read, and in a checkout that already holds runs in the
  local store, a trial run with `--simulate` included: start a run that
  must move in a fresh clone. Each task asks for the branch itself: nothing
  is uploaded because an earlier task was, and a checkout that holds the
  runs of a service branch takes no local task, a simulation included. The
  [guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#crash-recovery-and-moving-between-sessions)
  lists the cases.
- **It asks only when it must.** Everything it can foresee is asked in one
  message at the start; a further round comes only when the plan shows a
  real gap or needs a right not yet asked, and always before the first
  phase. Later it stops only for what is yours to decide or for something
  it must wait for outside the run (checks, a reviewer, GitHub itself), and
  says why and what comes next.
- **Nothing more to buy or host.** No Gvidanto account, no API key, no
  server, no CI workflow, no telemetry. The agents run on your Claude Code
  access and count toward its usage limits.

## How a run works

```mermaid
flowchart TD
    A["Your goal or your plan"] --> B["Survey: questions and rights, in one message"]
    B --> C["Plan in phases with acceptance criteria"]
    C --> D["Implement one phase in its own work tree"]
    D --> E["Run the agreed checks on the exact commit"]
    E -->|"a check fails"| D
    E -->|"limit of fix rounds"| S["Wait, or stop for you with the reason"]
    E -->|"the checks pass"| F["Push the branch, open or update the pull request"]
    F --> G["Independent review in a fresh context, two for a sensitive change"]
    G -->|"blocking findings"| D
    G -->|"limit, or an unsettled dispute"| S
    G -->|"pass"| H{"Merge gate"}
    H -->|"allowed, and you gave the right to merge"| I["Merge the reviewed commit"]
    H -->|"no right to merge"| J["Stop: you merge the pull request, then /gvidanto:resume"]
    H -->|"anything else unmet"| S
    I --> M["Check the target branch after the merge"]
    J --> M
    M -->|"a check fails"| S
    M --> K{"More phases?"}
    K -->|"yes"| D
    K -->|"no"| L["Done: read the run report"]
```

In words: a survey, a plan, and then for every phase the implementation, the
checks, a pull request, the review, fixes and a new review while findings
block, the merge gate, the merge, and a check of the target branch. Where a
loop reaches its limit, a dispute stays unsettled, the gate finds something
unmet or a check fails after the merge, the run waits or stops for you and
says why. With a plan of your own, the plan is checked first and the
questions come after.

- **One partner.** You talk to the Manager, your main Claude Code session.
  It runs the control module (`gvidanto/`, Python), which decides every step;
  the Manager passes results between you, the module and four agents.
- **Four roles.** The Planner asks the questions and builds the phases, the
  Implementer changes code in a separate work tree, the Reviewer reviews every
  new commit in a new context, and an Expert settles disputes and analyses
  repeated failures. Planner, Reviewer and Expert can only read.
- **Evidence, not narrative.** Checks run on the exact commit in a clean
  checkout; a review counts only for the head it saw; the merge gate reads
  every fact again before a merge.
- **Your rights stay yours.** Push, pull request, merge, deployment and paid
  services each need your explicit answer. Delegating technical decisions
  grants none of them, and neither do silence, a wake-up or a text in a pull
  request.

The [user guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md) explains all of
this in detail.

## How autonomous it is, and what it costs

**Autonomy.** After your answers at the start, a run that goes well needs no
further message from you: in the live checks, runs went from a goal to a
merged and re-checked pull request on one message of answers. The limits are
these:

- The Manager is your Claude Code session, so a run moves while a session is
  open. When the session ends, the run waits; `/gvidanto:resume` continues it
  from the saved state. A run continues without you only through a schedule
  that you create yourself and may switch off at any time, and only inside
  the agreement to wake-ups you gave at the start.
- It stops and waits for you when a decision is yours: a right it does not
  have, a question only you can answer, a review loop that reached its limit,
  a check that fails after a merge, or anything it cannot verify. It does not
  guess, and it does not widen its own rights.
- Nothing watches a run. Remote checks are polled for about four minutes;
  when they still run, or a person's approval is missing, the run saves a
  wait and goes on only when you type `/gvidanto:resume` or a wake-up you
  agreed to reads the facts again. The same holds at a usage limit: the
  plugin's hook or the Manager records it, and a wake-up you agreed to tries
  again once it is over as recorded, at most three times in a row by
  default; without the agreement only `/gvidanto:resume` continues.
- Claude Code's own permission prompts stay as you set them: in the default
  mode it asks you to approve the file edits of the Manager and the
  Implementer. Gvidanto pre-approves only commands of its own launcher, a
  fixed list for each skill. The launcher
  is what runs Git, the GitHub CLI and your agreed checks, so those run
  without a prompt of their own; what holds them back is the rights you
  gave. The Implementer is kept to its work tree by instruction, not by a
  sandbox. The headless sessions of the live checks of version 0.2.0, made
  before the fixes of 0.1.5 were taken in, were started with file edits
  accepted for the session (verification report, section 11).
- It was shown live with the real agents for plans, phases, checks, reviews,
  pull requests, merges by the module (in a private repository without
  branch rules) and recovery by a cloud schedule. **Not yet seen live:** a
  fix and re-review round. In the runs against GitHub every review passed
  in its first round; in one earlier `--simulate` run with the real agents
  (of a version before the Expert role existed) the Reviewer raised a
  blocking finding, the Implementer disputed it, and the run stopped for
  the owner, so no fix followed. That loop is exercised
  by the scripted demo and the test suite. Hosted CI checks, required
  approvals and merge queues were not met live either. Nor were the Expert
  (a dispute, an analysis of repeated failures), the loop limits, or your
  answer to such a stop: these run in the test suite with scripted roles
  only. Runs in several phases and the schedule's recovery were seen with
  earlier versions (0.1.0 to 0.1.3) and, with a commit of version 0.2.0
  made before the fixes of 0.1.5 were taken in, a run of one phase that
  ended in a merge; the verification report says which. The
  [verification report](https://github.com/George2012/gvidanto/blob/main/docs/VERIFICATION.md)
  separates what ran for real from what was simulated.

**Cost.** Gvidanto is free, and it needs nothing you have to pay for besides
the Claude Code access you already use. If your Claude Code is billed by
usage (an API key, a cloud provider account, or extra usage switched on for
your plan), the agents' tokens are billed there; Gvidanto cannot see or cap
that.

- Every agent it launches runs in your Claude Code session and counts toward
  the usage limits of your plan. A phase needs at least an Implementer and a
  Reviewer, and each fix round needs both again, so a run in several phases
  uses clearly more than making the same change in one conversation. That is
  the price of the independent review. A sensitive change is reviewed by two
  agents in every round, so its reviews cost about twice as much; at the
  default limits a phase takes at most four review rounds, which is up to
  eight reviewer runs, not counting a refused or repeated one.
  `/gvidanto:report` shows the rounds and the reviewer runs apart. One measured example: a live run of
  one phase on a small project (survey, plan, implementation, review and
  merge, four agent launches, a mid-size model) took about three minutes
  and produced about 22,000 output tokens over its two headless sessions
  and their agents; what they read (input, usually the larger part of what
  counts toward a limit) is not in that figure. Larger tasks, more phases
  and fix rounds scale that up.
- Installed, the plugin adds about 1,100 tokens to the context of every
  session (the estimate of `claude plugin details`); a skill or an agent
  costs more only when it runs.
- The module does not see your usage. When one model reaches its limit
  and the host says so, the agents go on with the next model of the run's
  order. When your limit is reached for every model, or its reach is not
  known, the run keeps its saved state and waits; the action that was cut
  off is issued again after `/gvidanto:resume`, or after a wake-up you
  agreed to once the limit is over as recorded (simulated only: the
  plugin has met no real limit yet). Gvidanto never enables or spends paid
  usage credits to get past a limit.
- `--plan-only` and `--simulate` start agents too, but write nothing to
  GitHub (a plan-only run started with `--store-branch` does push its
  records). The offline demo starts no agent and costs nothing.
- Your checks run on your own machine or cloud session. Where the module
  can read a sign that a push or a merge in your repository starts paid
  builds or a deployment, it asks for a separate right first; a service
  behind a webhook is not visible to it.

## Requirements

- Claude Code with plugin support (verified with 2.1.351 and 2.1.358)
- Python 3.11 or newer, standard library only (the suite ran on 3.11 to 3.13
  on Linux with version 0.1.4, and on 3.12 to 3.14 and 3.15.0rc2 on Windows
  on a commit of version 0.2.0 made before the fixes of 0.1.5 were taken
  in; for versions 0.3.0 and 0.4.0 on 3.13 on Linux, for 0.5.0 on 3.11, 3.12 and
  3.13 on Linux; see the verification report)
- Git 2.32 or newer
- GitHub CLI (`gh`), signed in for the host of your repository, for runs
  against GitHub (the demo, a simulated run and the fallback do not need it)

No API key, no third-party AI service, no server and no CI workflow is needed.

## Where it was verified

| Surface | State |
| --- | --- |
| Claude Code in local sessions on Windows 11 | Verified: installation from this repository on GitHub with version 0.1.0; and, on commits of version 0.2.0 made before the fixes of 0.1.5 were taken in, installation from a clone and from the package, runs with the real agents, and a merge by the module in a private sandbox repository (merges in several phases with earlier versions) |
| Claude Code on the web (cloud sessions, Linux) | Verified with earlier versions (0.1.1 to 0.1.3), not repeated with this one: the plugin added to the account, runs started and finished there, and a stopped run continued by a session an hourly schedule started |
| Linux outside a cloud session | Not tried separately. With earlier versions (up to 0.1.4; verification report, sections 4 and 10) the test suite, the demo and the offline diagnostics ran on Ubuntu inside cloud sessions; for version 0.2.0 no such run is recorded in the report. The test suites of versions 0.3.0 to 0.5.0 ran on Ubuntu inside a cloud session (sections 12 to 14) |
| macOS | Not run |

GitHub is the only host the module was tried with (github.com). The
verification report says for every check whether it ran live or against a
simulation.

## Three examples

Each of them was run live while version 0.2.0 was prepared; the verification
report (section 11) records how, on which commit, and what was not repeated
after the fixes of 0.1.5 were taken in. They were not run again with
versions 0.3.0 to 0.5.0. Examples 2 and 3 start a run: when the
project still holds an earlier one, close it first, because `start` never
continues a run and refuses a request of another kind (real or simulated,
plan only or implementation).

### 1. Check the environment

```
/gvidanto:doctor
```

Expected: the verdict first (blocking problems, or none) with the counts of
`PASS`, `FAIL`, `NOT_RUN` and `UNSUPPORTED`; then the checks of the
environment, the plugin, the project and GitHub, each with its status and
what was found; the session's own look at the agent tool and the four agents;
and the limits to agree on before a run. It ends with "Nothing was changed":
nothing is created or edited, and no right is asked. Run it first in every new
repository and after every update.

### 2. Turn a goal into a plan

```
/gvidanto:start --plan-only Add CSV export of the report, with tests and documentation
```

The Manager first asks everything it can foresee, in one message, for example:

> 1. Who needs the export? I suggest everyone who can already view the report.
> 2. Which rows? I suggest all rows matching the current filters, on all pages.
> 3. CSV, XLSX or both? CSV is simpler for integrations.

You answer in your own words ("Everyone with access. All pages. CSV only").
Expected: the plan is shown, with its phases, the acceptance criteria of each,
what is not included and the assumptions made, and the run stops there: it
says that implementation starts only after your explicit order. Different
answers give different criteria. No right to
push, to open a pull request or to merge is asked, and nothing is written to
GitHub. On your machine the run writes its records in `.gvidanto/` of your
project, one line in `.git/info/exclude`, and what Git fetches of the target
branch.

### 3. Follow your own plan in a sandbox

Give the plan as a file in your project, with its stages marked, for example
`docs/EXPORT_PLAN.md`:

```markdown
## Phase 1: CSV generation
Acceptance criteria:
- The header is kept for an empty result
- Rows the user may not see are excluded

## Phase 2: Download
Acceptance criteria:
- The downloaded file equals the filtered data
```

```
/gvidanto:start --plan docs/EXPORT_PLAN.md --simulate
```

Expected: the stages, their order and their criteria are kept as you wrote
them. You are first shown how the plan was read, every line of it, and confirm or
correct that. After that you are asked only about material gaps, for your agreement to the
commands that check the work (your tests), whether scheduled sessions may
continue the run, and possibly where the records of the run are kept. The
Implementer changes files in a work tree
under `.gvidanto/work/`, the checks run on the exact commit, the Reviewer
reviews it in a fresh context, and the run stops at the merge gate of its
first phase and says that the simulation ends there. The change itself is
a commit on a local branch named `gvidanto/<run>/<phase>`, which
`git branch` lists; merge it yourself if you want to keep it. With
`--simulate` nothing is pushed: the pull request exists
only in `.gvidanto/sim/`, and GitHub is not written to.

Without `--simulate` and `--plan-only` the same run goes on to GitHub. It
builds on the target branch as the remote has it, never on work that is
only in your checkout, so push what it should build on first and make sure
the project's tests pass there. On GitHub every write waits for a right:

| What happens | What it needs from you |
| --- | --- |
| Reading the repository and GitHub (`doctor`, `status`, `report`, the survey) | Nothing: these only read |
| Records, work trees and local branches under `.gvidanto/` and `gvidanto/...` | Starting a run |
| Running a check command of your project | Your agreement to that exact command |
| Pushing the branch of a phase | The right to push |
| Replacing that branch by a rebased one when the target moved | A right of its own; without it you update the branch |
| Opening and updating the pull request of a phase | The right to open pull requests |
| Merging it into the target branch | The right to merge, a passed review and a passed merge gate |
| A push or merge that may start paid builds or a deployment | A separate right for each, asked when the signs are found |
| Keeping the run on a branch of your repository | Starting with `--store-branch` |
| Letting scheduled sessions continue the run | Your agreement to wake-ups, asked at the start |

A right you did not answer counts as refused. A run without the right to merge
stops when the pull request is ready, and you merge it yourself.

## What it runs, sends and stores

- **Runs.** A Python program on your machine (or in your cloud session),
  which starts `git`, the GitHub CLI `gh`, and the check commands you agreed
  to. Those checks are your project's own code: they run without the usual
  credential variables, but not in a sandbox. Git runs the hooks your
  repository has for a commit when a phase is committed, in the same reduced
  environment; for everything else the hooks folder is switched off. Git
  also starts what your own Git configuration names, such as a content
  filter (Git LFS), a signing program or a hook defined in the configuration
  itself; the privacy page says where these get the reduced environment and
  where that of your session. `/gvidanto:doctor` also asks `gh` and `claude`
  for their versions; on Windows `taskkill` ends a program that ran past its
  time limit; the commands `demo` and `acceptance` start further Python
  processes. The plugin also has two hooks, which Claude Code runs when a
  session starts and when a turn ends with an API error: each starts the
  same Python program once. Only the session holding a run can change it.
- **Sends.** Nothing to the publisher: no telemetry, no analytics, no update
  check. `git` and `gh` talk to the remote of your repository and its GitHub
  host with your own sign-in. Claude, in your own session, reads your request,
  files of your project, diffs and check output while it plans, implements
  and reviews.
- **Stores.** The records of a run in `.gvidanto/` of your project: your
  request and answers, the plan, the reviews, check results, and copies of the
  source and the diffs for the agents. With `--store-branch` the state of the
  run is also pushed to the branch `gvidanto/_state/<target>` of your
  repository, where everybody with access to the repository can read it.
  In a public repository the pull requests of a run are public as well.
  Settings, only if you save any with `/gvidanto:config`, are kept in a
  private directory of your user account outside the project: a few fixed
  words, the identity of the project and the path of its checkout. They are
  never committed and never sent. The same location holds local recovery
  diagnostics in `recovery/`, even if you have saved no settings.
- **Keeps no credentials.** It asks for no key and stores no token.
- **Deletes nothing for you.** Records, branches and pull requests stay until
  you remove them.

The full description, with the limits of each protection, is in
[docs/PRIVACY.md](https://github.com/George2012/gvidanto/blob/main/docs/PRIVACY.md).

## Install

The repository is its own plugin marketplace, named `gvidanto`, with one
plugin, `gvidanto`. Install one copy only: never the plugin and the fallback
for the same project.

### From the GitHub repository

In Claude Code:

```
/plugin marketplace add George2012/gvidanto
/plugin install gvidanto@gvidanto
```

or in a terminal:

```
claude plugin marketplace add George2012/gvidanto
claude plugin install gvidanto@gvidanto
```

Start a new session, then run `/gvidanto:doctor` in a repository of yours.

### From a local clone or a package

```
git clone https://github.com/George2012/gvidanto.git
claude plugin marketplace add ./gvidanto
claude plugin install gvidanto@gvidanto
```

For one session only, without installing: `claude --plugin-dir ./gvidanto`.

The package is the same plugin as a reproducible zip, built from the commit you
have checked out; unpack it and add its folder as a marketplace in the same way:

```
python gvidanto/scripts/gvidanto.py package --out dist
```

### Claude Code on the web

A copy installed on your computer does not appear in a cloud session. Add the
plugin to your claude.ai account instead: on
[claude.ai/customize/plugins](https://claude.ai/customize/plugins) add the
marketplace `George2012/gvidanto`, then install `gvidanto` from that
marketplace's list (adding the marketplace alone installs nothing), start a
**new** cloud session on your repository and run `/gvidanto:doctor`. The
[guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#claude-code-on-the-web)
says how to check that the skills and agents were loaded and what a cloud
session cannot read. The plugin loaded this way in an interactive and in a
scheduled cloud session, and a run started there was continued and finished
by a session an hourly schedule started (verification report, section 7).

### Fallback: inside the project

Where the plugin system is not an option, the same sources can be installed
into the project's own `.claude/` directory:

```
python "<path to a clone>/scripts/gvidanto.py" install-fallback --project "<path to your project>"
python "<path to a clone>/scripts/gvidanto.py" uninstall-fallback --project "<path to your project>"
```

The module goes to `.claude/gvidanto/`, the skills to
`.claude/skills/gvidanto-<name>/` and the agents to
`.claude/agents/gvidanto-<role>.md`; the commands are then `/gvidanto-start`,
`/gvidanto-status` and so on. From a Git clone it installs the files of the
commit `HEAD` names, never uncommitted ones. The installation never overwrites
a file it did not write and refuses while the plugin is enabled for the
project; the removal deletes exactly what was installed. Committed to the repository, the fallback
is meant to load in a cloud session as well (documented by Claude Code, not
run here). Wake-ups need the plugin: the continuation handler refuses to run
from a copy inside the project. Details:
[guide, "Fallback installation"](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#fallback-installation).

## Update, roll back, remove

**Update.** A new version does not arrive by itself:

```
claude plugin marketplace update gvidanto
claude plugin update gvidanto@gvidanto
```

Start a new session and check with `/gvidanto:version`. For cloud sessions,
update the plugin at
[claude.ai/customize/plugins](https://claude.ai/customize/plugins) and start
a new cloud session. A run that is under way is kept: the new version reads
its records.

**Roll back.** There are no tags; an earlier version is a commit of this
repository. Uninstall the plugin, remove its marketplace, and install from a
clone that has that commit checked out; the guide has the commands. An older
version cannot read a run
that a newer one saved with a later state schema: version 0.5.0 saves runs
with schema 9, which 0.4.0 (schema 8) and earlier refuse, and an earlier run
that 0.5.0 has continued is brought forward and no longer readable by them.
Such a run keeps the reviews, the order of models and the limits it was
started with. Finish or close your runs before you go back to an earlier
version, and reset the settings the older one does not know: those new in
0.5.0 for 0.4.0, and the `review.*` settings as well for 0.3.0. The
[guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#rolling-back)
says which versions share a schema and what the refusal looks like.

**Remove.**

```
claude plugin uninstall gvidanto@gvidanto
claude plugin marketplace remove gvidanto
```

Uninstalling leaves the records, branches and pull requests of your runs
where they are. The guide lists what a run leaves behind and how to delete
it:
[disabling and removal](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#disabling-and-removal).

## Models and usage limits: the defaults

What a run uses when you configure nothing:

| What | Default |
| --- | --- |
| Model order for the agents | One for each role, in the next table. `haiku` is used only when you name it |
| Who reviews | Chosen by the risk of the change ("Who reviews, and how often") |
| The Manager's own model | The model your session runs on. Gvidanto cannot switch or verify it; when the session says it runs on another model than the preferred one, you are told once, and you can change it with `/model` |
| One model reaches its own usage limit, or is not offered to your account | That model is passed over and the next one of the order is used. After its recorded reset the preferred model is used again |
| A usage limit that covers every model, or whose reach is not known | The run saves its state and waits |
| Recovery after a usage limit | Automatic, and only inside the agreement to wake-ups you gave at the start: a wake-up of a scheduled task you created continues it 2 minutes after a recorded reset time. When none is known it is tried again after 30, 60, 90 and 130 minutes in turn, then every 5 hours for at most 7 days more; then you decide. The agreement to wake-ups ends after 7 days unless you name a later end. Gvidanto keeps no timer: a try happens at the first wake-up after that moment. If you refused wake-ups, nothing recovers by itself. Always possible: `/gvidanto:resume` |
| Costs | Plan usage only. Gvidanto never enables or spends paid usage credits and never switches to API credentials; a model that could only run on paid credits is passed over for the rest of the run and never tried again |
| Merge method | The first of squash, merge and rebase that the repository allows |
| Loop protection | At most 4 completed review rounds a phase; another diagnostic method after the same error twice, an independent analysis after 2 unsuccessful fixes, then 1 more fix |
| Report detail | `standard` |

| Role | Order | Why it starts there |
| --- | --- | --- |
| Manager | `opus`, `sonnet`, `fable` | A preference only: the Manager is your own session, and you switch it |
| Planner | `fable`, `opus`, `sonnet` | The plan decides everything after it |
| Implementer | `opus`, `fable`, `sonnet` | |
| Reviewer | `fable`, `opus`, `sonnet` | Used as it is only without the routing by risk |
| Expert | `fable`, `opus`, `sonnet` | Disputes and failures that keep coming back |

The first model of an order that can be used is named. An order of your own
(`--models`, `models.priority`) replaces these lists for every role you gave
no list, the Reviewer included; a strict model replaces all of them.

The module names a model for each agent it asks the Manager to launch; the
host decides what really runs. What a run records about models is what the
session reported or what a hook of the plugin saw, never a verified fact.
If a session stops at a limit, check the
[recovery logs](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#recovery-logs)
before discarding the machine. They distinguish an ignored hook, a recorded
limit, a wake-up, a manual resume and a return of the same session. The
plugin keeps these diagnostic snapshots locally
([privacy page](https://github.com/George2012/gvidanto/blob/main/docs/PRIVACY.md#local-recovery-diagnostics)),
whether or not you saved a setting, and removes none of them by itself.
The
[guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#models-usage-limits-and-recovery)
has every rule.

### Who reviews, and how often

Before each review round the module reads the changed files and lines from
Git and gives the change the highest risk any of its files has. No text of
the plan, the pull request or an agent takes part in it.

| Risk | What it is, in short | Reviewer's order |
| --- | --- | --- |
| `simple` | Documentation only | `sonnet`, `opus`, `fable` |
| `normal` | Ordinary code, tests, settings, and prose an agent follows (`CLAUDE.md`, a skill, a prompt) | `opus`, `fable`, `sonnet` |
| `complex` | More than 400 changed lines or 12 files (documentation not counted), dependencies, interfaces, the build, work in parallel | `fable`, `opus`, `sonnet` |
| `sensitive` | Paths or lines about access, secrets, payments, deleting stored data, starting programs; pipelines, infrastructure; a change that cannot be read | `fable`, `opus`, `sonnet`, and **two** reviews |

- **Another model than the author's.** For `normal` and `complex` code, Opus
  reviews what Fable wrote, and Fable what Opus or Sonnet wrote. When the
  other one is at its limit, a fresh context of the same model reviews
  rather than a weaker model. Never the agent that wrote the change.
- **Two reviews of a sensitive change.** Two new agents judge the same head
  and base commit; neither is given the other's result. The second one
  prefers another model than the first. Both have to pass, and a phase that
  was sensitive once stays sensitive.
- **Every review reads the whole change**, whatever its risk. The risk is a
  rule of thumb over words and paths: it can overstate and it can miss.

The rounds of a phase, with the defaults:

1. the first review;
2. a fix and a review, and once more a fix and a review;
3. when that third review still asks for changes: an analysis by the
   Expert, one last fix and the last review;
4. when that one does not pass either: the phase stops and waits for you.
   Its pull request stays open, nothing is approved and nothing is merged.
   Your answer `fix` gives exactly one more round, `stop-phase` ends the
   phase.

A fix whose checks fail counts as an unsuccessful fix as well, and a review
of the same commit again counts as a round. A finding the Implementer
disputes goes to the Expert at once.

**What blocks.** A critical or major finding always does, and so does one
about a required criterion, security, rights or lost data, whatever its
severity. The module refuses a report that says otherwise. A minor finding
goes along with the other fixes in rounds 1 and 2 and is only reported
afterwards; suggestions are only reported, and matters of style are left
out.

To change any of it for the next run (examples, each for itself):

```
/gvidanto:config set roles.implementer fable,opus,sonnet
/gvidanto:config set review.normal fable,opus
/gvidanto:config set review.second_pass off --project
/gvidanto:config set review.minor_rounds 0
/gvidanto:config set limits.fix_rounds 3
/gvidanto:config set review.routing fixed
/gvidanto:config 7
```

A list you save for `roles.reviewer` is used as it is for every risk.
`limits.fix_rounds 3` raises the ceiling to five rounds with it, unless you
set `review.max_rounds` yourself. No setting lets a blocking finding pass.
The
[guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#reviews-who-reviews-how-often-and-what-blocks)
has every rule and key.

### An overnight run

1. Start the run with its state on a service branch, so that another session
   can find it: `/gvidanto:start --store-branch Add CSV export of the report`.
   Where the start answers that it cannot read whether a push may deploy, as
   in a cloud session, it names `--store-deploy-unknown`; the guide says what
   that option accepts.
2. When the Manager asks, with the other rights, whether a scheduled or
   background session may continue the run, agree. The agreement ends at the
   time you name, or after 7 days. Stay until the plan is shown and the first
   phase has started: a wake-up continues a run that is being carried out, not
   one that is still being prepared with you.
3. Create **one** scheduled task yourself from
   [templates/scheduled-task.md](templates/scheduled-task.md), with a check
   every hour. A task runs on one model that you pin: choose one from the
   Manager's order. With the defaults `sonnet` is a good choice, because the
   agents start with `fable` or `opus` for all but simple reviews, so the
   wake-ups still work when one of those is at its limit. Gvidanto
   never creates, changes or deletes a scheduled task.
4. What happens at a usage limit: when one model reaches its own limit, the
   agents go on with the next model of the order. When the limit covers every
   model, or its reach is not known, the run saves a checkpoint and waits; the
   next wake-up that comes after the recorded reset (or, with none known,
   after a waiting time that grows) continues it, for a bounded time. The module cannot see your usage:
   it acts on what the session or a hook recorded. A task pinned to a model
   that is itself at its limit cannot wake anything until that limit is over.
5. In the morning: `/gvidanto:status` says where the run stands and what it
   waits for; `/gvidanto:report` says what it did, including model switches
   and recoveries. The report separates the recovery setting from what
   a scheduled wake-up can do now. Without your agreement, recovery by
   schedule stays manual even when the setting is `auto`.
6. To stop: `/gvidanto:pause` keeps every wake-up from continuing the run
   until you type `/gvidanto:resume`, also after a limit has reset. Disable
   the scheduled task when the run is done.

This sequence was exercised with a simulated clock and scripted sessions
only. A real schedule finished a stopped run in the cloud with an earlier
version (verification report, section 7); the recovery of a run from a usage
limit by a schedule was not run live.

### Check that paid usage credits are off

Gvidanto cannot read, change or guarantee the billing settings of your
account. It never enables paid usage credits, never accepts a prompt to
spend them and never switches to API credentials. Whether your account
bills extra usage by itself is decided in your account alone:

- In Claude Code, `/usage-credits` opens Settings > Usage on claude.ai. In a
  team or enterprise organisation the administrator's usage settings decide.
- If extra usage is switched on there, so that the account goes on at a cost
  without asking when the plan's limit is reached, switch it off there before
  you leave a run unattended. A session that keeps working on paid credits
  never shows Gvidanto a limit, so nothing in the plugin can stop it.

## Optional configuration

Nothing here is needed for a run. `/gvidanto:config` shows what the next run
would use and where each value comes from, with a short numbered menu. Every
setting can also be changed directly:

```
/gvidanto:config set models.priority opus,sonnet
/gvidanto:config set models.strict opus --project
/gvidanto:config set review.max_rounds 3
/gvidanto:config set recovery.auto off
/gvidanto:config reset models.priority
```

Options of a run win over your override for the project, which wins over
your preference for every project, which wins over the built-in defaults;
the policies of your Claude account and organisation always apply. The
settings live in a private directory of your user account, outside the
project and outside the plugin, so they are never committed and survive an
update of the plugin. A change applies to the **next** run: a run under way
keeps what it started with. A setting is one word of a closed vocabulary and
never grants a right. Only `/gvidanto:config`, which runs only when you type
it, changes one; the files are ordinary files of your account, so a session
you allowed to run arbitrary shell commands could edit them too.

Settings saved on one device do not configure a cloud session: it runs on
another machine and finds no settings file. Give the choice with the run
there instead: `/gvidanto:start --models opus,sonnet …`,
`--strict-model opus` or `--recovery manual`. These options are for a new
run; they never change a run that exists. The
[guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#settings-gvidantoconfig)
lists every key.

## Commands

| Skill | What it does |
| --- | --- |
| `/gvidanto:doctor` | Read-only diagnostics of the environment and the repository; changes nothing. With `--fix`, typed by you, it first moves aside what interrupted commands left, and logs it |
| `/gvidanto:start` | Start a run from a goal or a plan. Where the project already holds a run it shows that run, or says why the request does not match it; it never continues it |
| `/gvidanto:status` | Read-only: where the run stands, what it waits for, what comes next |
| `/gvidanto:pause` | Pause before the next external action; closes and deletes nothing |
| `/gvidanto:resume` | Continue the run from the stored state, with the rights it was given, also in a new session; in a fresh clone only for a run started with `--store-branch` |
| `/gvidanto:continue` | The continuation handler for wake-ups: continues only a run you already started and permitted |
| `/gvidanto:version` | Read-only: the version of the plugin this session runs and the state schema it reads and writes |
| `/gvidanto:report` | Read-only: what a run did - phases merged and checked, review rounds and findings, fix rounds, waits, owner interventions, recovery. `--last N` compares up to 10 runs; `--share` prints a summary of counts, codes, the version and the kind of system that you may share |
| `/gvidanto:history` | Read-only: the runs of this project with their outcome; `--last N` (10 without it), `--run ID` shows one in full. Each run also has a readable folder under `.gvidanto/history/` |
| `/gvidanto:config` | Optional: show the settings the next run would use, or change one. Never starts, pauses or resumes a run and never grants a right |

`start`, `pause`, `resume` and `config` run only when you type them; Claude
never invokes them on its own. The other six may also be asked for in words,
such as "run the Gvidanto doctor".

Options of `/gvidanto:start`: `--plan FILE`, `--target BRANCH`, `--plan-only`,
`--simulate` (no push; stops at the merge gate), `--plan-mode
auto|fixed|generated` (how binding the phases of your plan are), `--store-branch`,
`--store-public`, `--history-public` and `--store-deploy-unknown` (keep the
run on a service branch), `--timezone NAME`, `--merge-method
merge|squash|rebase`, `--target-checks required` (wait for the remote checks
of every merge commit on the target branch), the loop counters `--same-error N`, `--fix-rounds N`
and `--after-analysis N`, and the model choice of a new run: `--models
LIST` (an order of `fable`, `opus`, `sonnet`, `haiku`), `--strict-model
ALIAS` (only that model, never another) and `--recovery auto|manual`.

The launcher `scripts/gvidanto.py` has more commands for use by hand, among
them `answer` (your answer to a stop that needs you), `limit` (a Claude
usage limit was reached, for every model or for one), `config`, `observe` (a
read-only look at a pull request), `package`, `acceptance` and the fallback
commands. The
[command reference](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#command-reference)
lists them all.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| The `/gvidanto:...` commands are not offered | Start a new session: a plugin is loaded when a session starts. `claude plugin list` shows whether it is installed and enabled |
| `/gvidanto:doctor` reports `FAIL` for the GitHub CLI or the account | Install `gh` and sign in with `gh auth login` for the host of your repository, then run the doctor again |
| A cloud session runs an old version, or has no Gvidanto at all | The plugin of your computer is not used there. Add or update it at claude.ai/customize/plugins and start a new cloud session |
| "the state was saved by a later version of Gvidanto" | This copy is older than the one that saved the run. Update it and start a new session |
| The run stopped and waits for you | `/gvidanto:status` says why and what comes next. Answer what it asks, then `/gvidanto:resume` |
| `/gvidanto:resume` answers that another session holds the run | The session that ended while an agent worked keeps the run for at most two hours after its last save; the message names the time. Resume then, or in the old session |
| The run says that a request of another command may still be on its way | Another session was about to push, open the pull request or merge. Let it finish or end it, then resume; the run reads GitHub first and sends nothing twice |
| The run stopped after its last review round | The limit of rounds is reached, and reaching it approves nothing. Read the open findings with `/gvidanto:status`, then answer `fix` for one more round or `stop-phase` |
| The run says that the target branch moved, that somebody changed the phase branch, or that the pull request was merged or closed | The run goes on by itself where it can. Otherwise the stop names the commit and what you can answer: see "When something changes outside the run" in the [guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md) |
| The pull request is ready but the run has no right to merge | A right you did not give is never added to a run under way. Merge the pull request yourself on GitHub at the reviewed commit, then `/gvidanto:resume`. A right that you gave and that ended you can give again: `/gvidanto:resume` shows the stop, and you say so |
| A start is refused: "the default branch of origin could not be read" | The remote did not answer or names no default branch. Name the branch: `/gvidanto:start --target main` and your goal |
| A start shows a run that already exists, or is refused with `RUN_CONFLICT` | `start` never continues a run. The message names the run and, for the refusal, what differs (real or simulated, plan only or implementation). Say that the run is to be closed, or continue it with `/gvidanto:resume` |
| Every command answers `RUN_UNLISTED` or `STATE_BEHIND`, or says that `gvidanto.json` or `state.json` is damaged | A file of the run's memory was lost, damaged or replaced by an older copy, and nothing was changed. `/gvidanto:doctor` names it; `/gvidanto:doctor --fix` makes the list of runs again where the records prove it. Put the newest copy of a state back yourself (guide, "What an interrupted command leaves") |
| A start is refused because the checkout holds the runs of a service branch | Where a task is kept is decided by its own request. Start it with `--store-branch` to keep it on that branch too, or use a separate clone for a local task or a simulation |
| `status`, `pause`, `resume`, `report` or the closing of a run asks for `--target` | Several service branches of the repository hold an active run. Say which target branch you mean |
| On Windows, a command typed in Git Bash turns `/gvidanto-status` into a path | Use PowerShell or `cmd`, or set `MSYS_NO_PATHCONV=1` |

More cases, with the exact messages, are in the guide under
[crash recovery](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#crash-recovery-and-moving-between-sessions)
and
[known limitations](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#known-limitations).

## Without a project: the offline demo

From a clone of this repository:

```
python scripts/gvidanto.py demo
```

Where the interpreter has another name, use `python3`, or `py -3` on
Windows. It builds a fictional project with a local origin and carries two phases
through review, a fix in the same pull request, a second review, the merge and
the check after the merge, with scripted roles. It ends with `Result: OK` only
when the local origin holds both merges. Nothing leaves the machine; no agent
is started, so it shows the module, not an agent.

## Questions people ask

**Does it need an API key or a paid service?** No. The agents run in your
own Claude Code session, and the module uses Python, Git and the GitHub CLI
on your machine.

**Will it merge without asking me?** Only in a run to which you gave the
right to merge, and then only a commit that passed its checks, its review
and the merge gate. Refuse that right and every pull request waits for you.

**Why did my small change get two reviews?** A file name or a changed line
matched a word of the sensitive group, such as `login` or `password`.
`/gvidanto:status` names the reason and the files. `review.second_pass off`
keeps one review.

**Can it follow a plan I already have?** Yes: `/gvidanto:start --plan FILE`.
The phases and criteria of the file are kept, and you are asked only about
material gaps.

**What happens when my session ends or the computer restarts?** The run
waits. `/gvidanto:resume` continues it from the saved state, also in a new
session; in a fresh clone or a cloud session only for a run started with
`--store-branch`. A session that ended while an agent worked keeps the run
for at most two hours; the refusal names the time.

**What happens at a Claude usage limit?** When the host says that one
model is at its limit, the agents go on with the next model of the run's
order. When the limit covers everything, or its reach is not known, the run
saves its state and waits. `/gvidanto:resume` continues it at any time; a
scheduled task you created continues it once the limit is over as recorded,
a bounded number of times, if you agreed to wake-ups at the start. Gvidanto
never spends paid usage credits to go on, and none of this was run against
a real limit yet.

**Which projects does it work with?** A Git repository on GitHub. The
module is not tied to a language: it runs the check commands you agree to.
A check runs without a shell, in a clean copy of the commit, with a time
limit: what your tests need beyond the committed files (installed
dependencies in the project folder, generated files) is not there, and the
program must be on `PATH`, not a relative path such as `./gradlew`. The
live runs so far were on small Python projects.

**Does it work with my CI and branch rules?** Required checks and required
approvals are read and obeyed: the run polls for about four minutes, then
stops and waits for `/gvidanto:resume` or an agreed wake-up. This was
tested against a simulation and not met in a live repository yet. The gate
refuses, and leaves the merge to you, where the target branch uses a merge
queue, requires a code-owner review, an approval of the last push,
resolved conversations, signed commits or a deployment, restricts who may
update it, or has rules your account cannot read. There, keep the merge to
yourself for the first runs.

**Is my code sent anywhere?** Not by Gvidanto: it has no network code of
its own and sends nothing to its publisher. Claude reads your project in
your own session, as in any Claude Code work, and `git` and `gh` talk to
your own remote.

## Checks

From the repository root:

```
python -m unittest discover -s tests
claude plugin validate .
python scripts/gvidanto.py doctor --allow-self
python scripts/gvidanto.py demo
```

These are the checks before a pull request
([.claude/CLAUDE.md](https://github.com/George2012/gvidanto/blob/main/.claude/CLAUDE.md) explains them).
Before a release candidate also run `python scripts/gvidanto.py acceptance`:
it runs the whole suite once more, the demo, the handover scenario
and the package check with the module's network guard on (it refuses to start
`gh`, all but `gh --version`, and Git commands that name a network address):
no key, no real pull request, no spending.

## Support, privacy, security

- **Support and questions:** the
  [issue tracker](https://github.com/George2012/gvidanto/issues). Include
  the output of `/gvidanto:version`, your operating system, the step you
  tried, what you expected and what happened; the summary that
  `/gvidanto:report` prints with `--share` helps, and names no project,
  branch, path or text. The tracker is public: use a small fictional
  example, leave out credentials and private code, and replace local paths,
  user, repository and account names in any other output you include.
- **Privacy and data handling:**
  [docs/PRIVACY.md](https://github.com/George2012/gvidanto/blob/main/docs/PRIVACY.md).
- **Reporting a vulnerability:**
  [SECURITY.md](https://github.com/George2012/gvidanto/blob/main/SECURITY.md).

## Contributing

Bug reports, ideas and pull requests are welcome:
[CONTRIBUTING.md](https://github.com/George2012/gvidanto/blob/main/CONTRIBUTING.md)
says how to report a problem, which checks to run and what must stay out
of a public repository.

## Documents

| Document | Content |
| --- | --- |
| [docs/GUIDE.md](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md) | The user guide: both input modes, the first survey, architecture, permissions, recovery, waits, models and usage limits, reviews, settings, limitations, removal |
| [docs/PRIVACY.md](https://github.com/George2012/gvidanto/blob/main/docs/PRIVACY.md) | What the plugin runs, sends and stores, and how to remove it |
| [docs/VERIFICATION.md](https://github.com/George2012/gvidanto/blob/main/docs/VERIFICATION.md) | Live checks, simulations and scenarios that were not run, separately |
| [docs/SPEC.md](https://github.com/George2012/gvidanto/blob/main/docs/SPEC.md) | What the plugin must do, with requirement IDs |
| [docs/PLAN.md](https://github.com/George2012/gvidanto/blob/main/docs/PLAN.md) | The development phases and their acceptance criteria |
| [docs/STATUS.md](https://github.com/George2012/gvidanto/blob/main/docs/STATUS.md) | What is implemented and verified now |
| [docs/DECISIONS.md](https://github.com/George2012/gvidanto/blob/main/docs/DECISIONS.md) | Technical decisions and their reasons |
| [docs/CAPABILITIES.md](https://github.com/George2012/gvidanto/blob/main/docs/CAPABILITIES.md) | What was verified in local and cloud sessions |
| [.claude/CLAUDE.md](https://github.com/George2012/gvidanto/blob/main/.claude/CLAUDE.md) | Navigation and check commands for working on this repository |

## What is not done

- No tag, no GitHub release and no public package. A submission to the
  official Claude plugin directory, and every publication, needs the owner's
  fresh explicit approval (D-112, replacing the authorisation of D-090);
  whether the plugin is listed is the directory's to show.
- A fix and re-review round was not yet seen in a live run: the reviews of
  the runs against GitHub passed in their first round, and the one live
  review that asked for changes ended in a dispute that stopped for the
  owner. The scripted demo and the test suite exercise the loop, and the
  Expert and the loop limits ran with scripted roles only.
- Everything new in 0.5.0 ran against simulations only, and none of it on
  Windows or macOS: the rules for results, workflows and outside changes were
  read from the documentation of GitHub, not tried on it, and no real usage
  limit was reached.
- Everything new in 0.4.0 ran against simulations only: the risk of a
  change, the choice of the reviewer, two reviews in a round, the limit of
  rounds and the weight of findings. Whether real agents fill in the new
  report format, and what two reviews cost, was not seen.
- The risk is read from words and paths. It can miss a sensitive change,
  which then gets one review instead of two, and it can see one where there
  is none. That two reviews are independent rests on new contexts and on
  what each brief holds, not on a technical barrier between them.
- The hooks of 0.4.0 ignore a run of 0.5.0 without a word, so a session that still
  has 0.4.0 loaded records no usage limit for it. Restart your sessions after an update.
- Not yet run for real: a real Claude usage limit and the recovery from it, wake-ups by
  pull-request events, a local scheduled task, a hosted CI system on a commit
  of a run, required approvals, and macOS. The verification
  report says what ran and what did not. The module's merge on GitHub ran
  for real only in a private repository without branch rules: merge
  queues, a required linear history and signed merge commits were not met
  live.
- No comment is written into a pull request: the review stays in the records
  of the run.
- Everything about models and usage limits since 0.3.0 ran against simulations
  only: the model named for an agent, the fallback to the next model, the
  wait at a shared limit, the recovery by a wake-up, the hooks and the
  session that goes on by itself. The plugin met no real limit, no hook was fired by a host,
  no scheduled task was created for it, and the settings paths ran on Linux only.
- The module cannot see your usage or select a model. A limit is recorded
  by the Manager when the host reports one for a model, by the plugin's hook
  when a turn ends with a rate-limit error, or by you with `limit`. The
  host's hook event carries no time of its own, so a late event of the
  session that still holds the run is recorded like a fresh one; that
  session, a wake-up or `/gvidanto:resume` ends the record. Which model an agent
  or the Manager really ran on is recorded as reported, never verified.
- No unattended operation is guaranteed. Recovery needs a scheduled task
  that you create and that Gvidanto cannot see; a task has one pinned model,
  so it is no fallback chain of its own; the Manager's own model is yours to
  switch (`/model`). A local-store run is invisible to a cloud task.
- The fallback installation has no hooks, and hooks need `python3` on
  `PATH`; without them a limit is recorded by the Manager or by you.
- Billing is outside the plugin: it cannot see whether paid usage credits
  are on (see "Check that paid usage credits are off").

The known limitations are listed in the
[guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#known-limitations).

## License

MIT, see [LICENSE](LICENSE). Copyright (c) 2026 George2012.
