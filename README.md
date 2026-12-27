# Gvidanto — Autonomous Development Manager for Claude Code

**Gvidanto is a free, open-source Claude Code plugin that takes a development
task through planning, implementation, tests, a pull request, an independent
review, fixes and a permission-controlled merge, phase by phase, from one
session.** It acts on its own only within the rights you give it. MIT
licensed.

[Quick start](https://github.com/George2012/gvidanto#quick-start) ·
[Offline demo](https://github.com/George2012/gvidanto#try-it-offline-the-demo) ·
[Commands](https://github.com/George2012/gvidanto#commands) ·
[Permissions and privacy](https://github.com/George2012/gvidanto#permissions-and-privacy) ·
[Known limitations](https://github.com/George2012/gvidanto#known-limitations) ·
[User guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md)

> **Status: version 0.1.4.** There is no tag and no GitHub release; you can
> always install it straight from this repository. A submission to the
> official Claude plugin directory is prepared, but needs the owner's fresh
> approval (D-112, which withdraws the authorisation of D-090); whether the
> plugin is listed is shown by the directory itself, not by this file. What was verified
> for real, what was simulated and what was not run is listed in
> [docs/VERIFICATION.md](https://github.com/George2012/gvidanto/blob/main/docs/VERIFICATION.md);
> the state of every criterion is in
> [docs/STATUS.md](https://github.com/George2012/gvidanto/blob/main/docs/STATUS.md).

## The problem it solves

A larger change is rarely one prompt. You plan it, split it into steps, ask
for an implementation, run the tests, open a pull request, ask another session
to review it, carry the findings back, check the fixes, merge, and start the
next step, often across several sessions. You keep the thread and relay the
messages between agents yourself.

Gvidanto does that coordination. You give one task to one Manager session. A
control module written in plain Python decides every step from a saved state,
so the process does not depend on what a conversation happens to remember, and
nothing is pushed or merged without a right you gave.

## What you get

- **One conversation.** You talk to the Manager. It asks what it can foresee
  in one message, shows the plan, and reports each result. You do not relay
  messages between agents.
- **Work in phases.** Every phase has acceptance criteria, a branch of its own
  and a pull request of its own. The next phase starts only after the previous
  one is merged and checked.
- **Checks on the exact commit.** The checks you agreed to (your project's
  tests) run on the committed work in a clean checkout before it is pushed.
- **An independent review of every pull request.** A fresh Reviewer with a new
  context reviews each new commit. Fixes land in the same pull request and are
  reviewed again.
- **A guarded merge.** A merge gate reads the facts again before a merge and
  merges only when you gave the right to merge.
- **Recovery.** The state is saved after every step, so a new session
  continues where the last one stopped.
- **Free and open source.** No Gvidanto account, subscription or API key, and
  no telemetry. Live runs use your own Claude Code access and count toward its
  usage limits.

## How a run works

```mermaid
flowchart TD
    A["Your goal or your plan"] --> B["Survey: questions and rights, in one message"]
    B --> C["Plan in phases with acceptance criteria"]
    C --> D["Implement one phase in its own work tree"]
    D --> E["Run the agreed checks on the exact commit"]
    E -->|"a check fails"| D
    E -->|"the checks pass"| F["Push the branch, open or update the pull request"]
    F --> G["Independent review in a fresh context"]
    G -->|"blocking findings"| D
    G -->|"pass"| H{"Merge gate"}
    H -->|"allowed, and you gave the right to merge"| I["Merge"]
    H -->|"no right to merge"| J["Stop: you merge the pull request yourself, then /gvidanto:resume"]
    H -->|"refused, or checks and reviews still pending"| W["Stop or wait: the status says why"]
    I --> M["Check the target branch"]
    J --> M
    M --> K{"More phases?"}
    K -->|"yes"| D
    K -->|"no"| L["Done: read the run report"]
```

The Manager is your main Claude Code session. It runs the control module
(`gvidanto/`, Python), which decides every step, and it launches four agents:
the Planner asks the questions and builds the phases, the Implementer changes
code in a separate work tree, the Reviewer reviews every new commit in a new
context, and an Expert settles disputes and analyses repeated failures.
Planner, Reviewer and Expert can only read.

The [user guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md) explains all of
this in detail.

## Requirements

- Claude Code with plugin support (verified with 2.1.351 and 2.1.358)
- Python 3.11 or newer, standard library only (the suite runs on 3.11 to 3.13
  on Linux and on 3.12 to 3.14 and 3.15.0rc2 on Windows, see the verification
  report)
- Git
- GitHub CLI (`gh`), signed in for the host of your repository, for runs
  against GitHub (the demo, a simulated run and the fallback do not need it)

No API key, no third-party AI service, no server and no CI workflow is needed.

## Quick start

### Install

In Claude Code:

```
/plugin marketplace add George2012/gvidanto
/plugin install gvidanto@gvidanto
```

Then start a **new** session in a Git repository of yours: a plugin is loaded
when a session starts. Installing from a terminal, from a clone, in Claude
Code on the web or without the plugin system is described under
[Installation options](https://github.com/George2012/gvidanto#installation-options).

### The first five minutes

1. Run `/gvidanto:doctor`. It only reads, and says what your environment and
   repository allow and what would block a run, for example a GitHub CLI that
   is not signed in (`gh auth login`). A missing GitHub remote or sign-in
   blocks only a real run, not the trial run below or the demo.
2. Run `/gvidanto:version` to see which version the session runs.
3. Outside Claude Code, the
   [offline demo](https://github.com/George2012/gvidanto#try-it-offline-the-demo)
   shows a whole run in about a minute.

### A trial run that publishes nothing

```
/gvidanto:start --simulate Add a goodbye command, with a test
```

The agents work for real, so this uses your Claude Code access, but nothing is
pushed and no pull request is opened on GitHub: the pull request is kept in a
simulator in your checkout, and the run stops at the merge gate. It builds on
the target branch as last fetched, or on your local branch when there is no
remote, and never on uncommitted work. `/gvidanto:status` says at any time
what a run waits for, and `/gvidanto:report` what it did.

The change itself is a commit on a local branch named
`gvidanto/<run>/<phase>`, which `git branch` lists; merge it yourself if you
want to keep it. The stop at the merge gate is worded for a real run and tells
you to merge the pull request on GitHub: a trial run has none.

A project has one run at a time, and a stopped or finished run stays until you
close it. Before the next run, type `/gvidanto:start` with your next request.
`start` never continues the existing run: the Manager shows it, or says why
the request does not match it (real or simulated, plan only or
implementation). Say that the old run is to be closed, and the new request is
started after that. `/gvidanto:resume` continues the old run instead, with the
rights it was given.
Closing deletes nothing: the guide says under
[Disabling and removal](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#disabling-and-removal)
how to remove what a run left behind.

## Try it offline: the demo

To see the workflow without Claude Code, a GitHub account or a project of your
own, clone the repository and run the demo. It needs only Git and Python:

```
git clone https://github.com/George2012/gvidanto.git
cd gvidanto
python scripts/gvidanto.py demo
```

Where the interpreter has another name, use `python3`, or `py -3` on Windows.
The demo builds a fictional project with a local origin and carries two phases
through review, a fix in the same pull request, a second review, the merge and
the check after the merge. It ends with `Result: OK` only when the local
origin holds both merges.

The demo uses **scripted roles**: no agent and no model is started, so it uses
no Claude usage, and nothing leaves the machine. It shows how the control
module drives a run. It does not show how well an agent plans, implements or
reviews.

## A first real task

A real run needs a GitHub repository as the `origin` of your project and a
signed-in GitHub CLI. The run builds on the target branch as the remote has
it, so push what it should build on first, and make sure the project's tests
pass there. If the project still holds an earlier run, close it first.

### A goal in your own words

```
/gvidanto:doctor
/gvidanto:start Add CSV export of the report, with tests and documentation
```

The Manager first asks everything it can foresee, in one message, for example:

> 1. Who needs the export? I suggest everyone who can already view the report.
> 2. Which rows? I suggest all rows matching the current filters, on all pages.
> 3. CSV, XLSX or both? CSV is simpler for integrations.
> 4. May I push branches, open pull requests and merge them into `main`?

You answer in your own words ("Everyone with access. All pages. CSV only. Yes
to branches and pull requests, but I merge myself"). Only then is the plan
built, shown and carried out phase by phase. Different answers give different
criteria.

With that answer the run implements the first phase, runs the checks, opens
the pull request, has it reviewed and fixes what the review finds. When the
pull request has passed, the run stops and tells you so. You merge it on
GitHub at the reviewed commit and type `/gvidanto:resume`; the run then checks
the merge and goes on to the next phase.

### A ready plan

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
/gvidanto:start --plan docs/EXPORT_PLAN.md
```

The stages, their order and their criteria are kept as you wrote them; only
material gaps and the rights are asked.

## Independent review

The Reviewer is a separate agent that starts with a new context for every
round. It gets a prepared snapshot of the diff and of the files of the commit
under review. It does not get the Implementer's conversation or an expected
verdict, and it can only read.

A review counts only for the commit it saw. When a blocking finding is fixed,
the fix is a new commit in the same pull request, and a fresh Reviewer reviews
that commit. When the Implementer disputes a finding, a fresh Expert settles
it from the evidence. When fixes keep failing, an Expert analyses the
failures; if the phase still does not pass, the run stops and asks you instead
of repeating itself. No limit ever approves a change.

## Guarded merge

Before a merge, the merge gate reads everything again: the head and the base
of the pull request, conflicts, branch rules, remote checks and statuses,
approvals, and your rights. It refuses when a commit was added after the
passing review, when the base changed, when a check failed, or when a rule
cannot be read. While a required check still runs or has not reported yet,
the run waits instead of merging.

- **Merging needs your explicit right to merge**, given in your own words when
  the run starts. Silence, "decide the technical details yourself", a comment
  or an "APPROVED" written by anybody is not consent.
- **Without that right the run never merges.** It stops when the pull request
  is ready, and you merge it yourself.
- **GitHub's own rules stay in force.** Required checks, approvals and branch
  rules are obeyed, never bypassed.
- **After a merge** the module reads the checks of the merge commit and runs
  the agreed checks on the target branch before the next phase starts.

## Recovery across sessions

- The state of a run is saved after every step, and every action can be
  repeated after an interruption without a second branch, commit, pull request
  or merge.
- A new session in the same checkout continues with `/gvidanto:resume`. It
  compares the stored state with GitHub, shows the next step, and does not ask
  again what you already answered.
- By default the run lives in `.gvidanto/` of your checkout and stays on that
  machine. Started with `--store-branch`, it is kept on a service branch of
  your repository, so a fresh clone or a cloud session can continue it. The
  [guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#crash-recovery-and-moving-between-sessions)
  says when that option is refused. Each new task asks for the branch itself:
  nothing is uploaded because an earlier task was. A checkout that already holds runs
  in `.gvidanto/`, the trial run above for example, refuses it too: use a
  fresh clone for such a run.
- Only one session moves a run at a time; a second one is refused.

**Continuing in the background has prerequisites.** Nothing in Gvidanto
watches a run by itself. A scheduled session can continue a run only when all
of these hold: you agreed to wake-ups when the run started, you created the
scheduled task yourself from
[templates/scheduled-task.md](templates/scheduled-task.md) (Gvidanto never
creates, changes or deletes one), the plugin itself is installed (not the
fallback), and, for a cloud session, the run is kept on a service branch. A
wake-up continues only a run you already started and permitted. It never
continues a paused run or a run stopped at a usage limit, and it grants no
right. Details:
[guide, "Waiting states and wake-ups"](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#waiting-states-and-wake-ups).

## Commands

| Skill | What it does |
| --- | --- |
| `/gvidanto:doctor` | Read-only diagnostics of the environment and the repository; changes nothing |
| `/gvidanto:start` | Start a run from a goal or a plan, or show the next step of the active one |
| `/gvidanto:status` | Read-only: where the run stands, what it waits for, what comes next |
| `/gvidanto:pause` | Pause before the next external action; closes and deletes nothing |
| `/gvidanto:resume` | Continue from the stored state, also in a new session or a fresh clone |
| `/gvidanto:continue` | The continuation handler for wake-ups: continues only a run you already started and permitted |
| `/gvidanto:version` | Read-only: the version of the plugin this session runs and the state schema it reads and writes |
| `/gvidanto:report` | Read-only: what a run did - phases merged and checked, review rounds and findings, fix rounds, waits, owner interventions, recovery. `--last N` compares up to 10 runs; `--share` prints a summary of counts and codes that you may share |

`start`, `pause` and `resume` run only when you type them; Claude never
invokes them on its own. The other five may also be asked for in words, such
as "run the Gvidanto doctor".

Options of `/gvidanto:start`: `--plan FILE`, `--target BRANCH`, `--plan-only`,
`--simulate` (no push; stops at the merge gate), `--store-branch`,
`--store-public` and `--store-deploy-unknown` (keep the run on a service
branch), `--merge-method
merge|squash|rebase`, `--target-checks required` (wait for the remote checks
of every merge commit on the target branch), and the loop counters `--same-error N`, `--fix-rounds N`
and `--after-analysis N`.

The launcher `scripts/gvidanto.py` has more commands for use by hand, among
them `answer` (your answer to a stop that needs you), `limit` (the Claude
usage limit was reached), `observe` (a read-only look at a pull request),
`package`, `acceptance` and the fallback commands. The
[command reference](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#command-reference)
lists them all.

## Permissions and privacy

**How far a run goes on its own depends on you and on where it runs.**

- Every remote write needs a right you gave in your own words: push, pull
  request, merge, a comment, a deployment, paid CI minutes, background work.
  Each right is bound to the project, the repository and the target branch,
  and is checked again right before each write. A right is never added to a
  run under way.
- Gvidanto changes no setting of Claude Code, and the permission prompts stay
  as you configured them. The skills pre-approve one thing, the plugin's own
  launcher. The launcher is what runs Git, the GitHub CLI and your agreed
  checks, so those run without a prompt of their own; what holds them back is
  the rights you gave.
- The Planner, the Reviewer and the Expert have read-only tools. The
  Implementer can edit files but has no shell. Your own checkout and branch
  are never changed: every phase works in a separate work tree.
- The checks of your project are your project's own code. The module removes
  the GitHub token variables from their environment, but they do not run in a
  sandbox: they can read whatever you can read.
- What a session can reach (GitHub, the network, scheduled tasks) is decided
  by your Claude Code environment, local or cloud, not by the plugin.

**What it stores and sends.**

- Gvidanto has no server, no account and no telemetry. Its Python module
  opens no network connection of its own: it reaches your Git remote and
  GitHub only through `git` and the GitHub CLI, with your own sign-in.
- The records of a run (your request and answers, the plan, the reviews, the
  check results) are kept in `.gvidanto/` of your project, which is kept out
  of Git. With `--store-branch` the state is also pushed to a service branch
  of your repository, where everybody with access to the repository can read
  it. In a public repository the pull requests and comments of a run are
  public as well.
- The agents are Claude Code agents in your own session. What they read (your
  request, files of your project, diffs, check output) is handled by Claude
  Code under your own account and its terms.
- It asks for no API key and no token. GitHub access goes through the GitHub
  CLI's own sign-in.
- `/gvidanto:report` with `--share` prints a summary that holds only counts,
  fixed codes, the plugin version, the kind of system and duration buckets. It
  is printed, never sent.

The [guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#the-permission-model)
describes the permission model in full.

## Known limitations

- No tag, no GitHub release and no public package. A submission to the
  official Claude plugin directory, and every publication, needs the owner's
  fresh explicit approval (D-112, replacing the authorisation of D-090).
- Not yet run for real: a real Claude usage limit, wake-ups by
  pull-request events, a local scheduled task, and macOS. The verification
  report says what ran and what did not. The module's merge on GitHub ran
  for real only in a private repository without branch rules: merge
  queues, a required linear history and signed merge commits were not met
  live.
- Shown only against the simulator or with scripted roles, never in a live
  run: a review finding followed by a fix and a second review, the Expert (a
  dispute, an analysis of repeated failures) and your answer to such a stop,
  and a repository with hosted checks or required approvals. The live runs in
  the verification report used versions up to 0.1.3.
- The usage limit is not noticed by the module; you record it with `limit`.
- The Implementer is kept to its work tree by instruction, not by a sandbox.

More are listed in the
[guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#known-limitations);
the full list is under "Known gaps" in
[docs/STATUS.md](https://github.com/George2012/gvidanto/blob/main/docs/STATUS.md#known-gaps).

## Installation options

The repository is its own plugin marketplace, named `gvidanto`, with one
plugin, `gvidanto`. Install one copy only: never the plugin and the fallback
for the same project.

### From a terminal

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
After an update, check the version a new session runs with
`/gvidanto:doctor`; the guide says what to do when it is an old one.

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

### Remove it

```
claude plugin uninstall gvidanto@gvidanto
claude plugin marketplace remove gvidanto
```

The guide lists everything else a run may leave behind:
[disabling and removal](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#disabling-and-removal).

## Development and checks

From the repository root:

```
python -m unittest discover -s tests
claude plugin validate .
python scripts/gvidanto.py doctor --allow-self
python scripts/gvidanto.py demo
python scripts/gvidanto.py acceptance
```

The first four are run before every pull request. `acceptance` is for a
release candidate: it runs the whole suite once more, the demo, the handover
scenario and the package check with the network switched off: no key, no real
pull request, no spending.

Contributions are welcome. Read
[CONTRIBUTING.md](https://github.com/George2012/gvidanto/blob/main/CONTRIBUTING.md)
first: it says which checks to run and how to keep personal data out of
commits.

## Documentation

| Document | Content |
| --- | --- |
| [docs/GUIDE.md](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md) | The user guide: both input modes, the first survey, architecture, permissions, recovery, waits, limitations, removal |
| [docs/VERIFICATION.md](https://github.com/George2012/gvidanto/blob/main/docs/VERIFICATION.md) | Live checks, simulations and scenarios that were not run, separately |
| [docs/SPEC.md](https://github.com/George2012/gvidanto/blob/main/docs/SPEC.md) | What the plugin must do, with requirement IDs |
| [docs/PLAN.md](https://github.com/George2012/gvidanto/blob/main/docs/PLAN.md) | The development phases and their acceptance criteria |
| [docs/STATUS.md](https://github.com/George2012/gvidanto/blob/main/docs/STATUS.md) | What is implemented and verified now |
| [docs/DECISIONS.md](https://github.com/George2012/gvidanto/blob/main/docs/DECISIONS.md) | Technical decisions and their reasons |
| [docs/CAPABILITIES.md](https://github.com/George2012/gvidanto/blob/main/docs/CAPABILITIES.md) | What was verified in local and cloud sessions |
| [CONTRIBUTING.md](https://github.com/George2012/gvidanto/blob/main/CONTRIBUTING.md) | How to contribute: checks, commit identity, privacy |
| [.claude/CLAUDE.md](https://github.com/George2012/gvidanto/blob/main/.claude/CLAUDE.md) | Navigation and check commands for working on this repository |

## Feedback and issues

Questions, bug reports and ideas are welcome in the
[issue tracker](https://github.com/George2012/gvidanto/issues). For a bug,
include the output of `/gvidanto:version`, your operating system, the step you
tried, what you expected and what happened. The summary that
`/gvidanto:report` prints with `--share` helps: it names no project, branch,
path or text. The tracker is public: use a small fictional example, leave out
credentials and private code, and replace local paths, user, repository and
account names in any other output you include.

## License

MIT, see [LICENSE](LICENSE). Copyright (c) 2026 George2012.
