# Gvidanto

**A free, open-source Claude Code plugin for multi-phase development and
independent GitHub pull request review.** MIT licensed.

Give Gvidanto a goal or an existing plan. One Claude Code session coordinates
implementation, tests, review and fixes for each phase. If a fix changes the
commit, a fresh reviewer checks it again in the same pull request. You decide
whether Gvidanto may push, open pull requests or merge.

[Install](https://github.com/George2012/gvidanto#install) · [Quick start](https://github.com/George2012/gvidanto#quick-start) · [Commands](https://github.com/George2012/gvidanto#commands) · [Known limitations](https://github.com/George2012/gvidanto#what-is-not-done)

## Try the workflow offline

With Git and Python 3.11 or newer, run this in a terminal:

```sh
git clone https://github.com/George2012/gvidanto.git
cd gvidanto
python scripts/gvidanto.py demo
```

After cloning, the demo runs locally with scripted roles. Watch two phases
go through review, including a fix and a second review. Look for
`Result: OK` after both merges reach the local test repository. The demo
uses no Claude quota and writes nothing to GitHub.

## Use it in Claude Code

Install from GitHub in a Claude Code session:

```
/plugin marketplace add George2012/gvidanto
/plugin install gvidanto@gvidanto
```

Start a new session in a test project. Run `/gvidanto:doctor` for a read-only
check. For example, in a project with a report, try:

```
/gvidanto:start Add CSV export of the report, with tests and documentation
```

For a first run, tell the Manager to leave the pull request open for you to
merge. Use `/gvidanto:status` to see what happens next and
`/gvidanto:report` to review the run.

Gvidanto charges no fee. Live agents use your Claude Code access and count
toward its usage limits. See [Requirements](https://github.com/George2012/gvidanto#requirements) for GitHub setup.

> **Status: version 0.1.4.** There is no tag and no GitHub release; you can
> always install it straight from this repository. A listing in the official
> Claude plugin directory is authorised by the owner (D-090); whether it is
> listed is shown by the directory itself, not by this file. What was verified for real, what was simulated and what was not
> run is listed in
> [docs/VERIFICATION.md](https://github.com/George2012/gvidanto/blob/main/docs/VERIFICATION.md);
> the state of every criterion is in
> [docs/STATUS.md](https://github.com/George2012/gvidanto/blob/main/docs/STATUS.md).

## How it works

- **One partner.** You talk to the Manager, the main session. It runs the
  control module (`gvidanto/`, Python), which decides every step; the Manager
  passes results between you, the module and four agents.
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

## Requirements

- Claude Code with plugin support (verified with 2.1.351)
- Python 3.11 or newer, standard library only (the suite runs on 3.11 to 3.13
  on Linux and on 3.12 to 3.15 on Windows, see the verification report)
- Git
- GitHub CLI (`gh`), signed in for the host of your repository, for runs
  against GitHub (the demo, a simulated run and the fallback do not need it)

No API key, no third-party AI service, no server and no CI workflow is needed.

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

## Quick start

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
to branches and pull requests, merge too"). Only then is the plan built, shown
and carried out phase by phase. Different answers give different criteria.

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

## Checks

From the repository root:

```
python -m unittest discover -s tests
claude plugin validate .
python scripts/gvidanto.py demo
python scripts/gvidanto.py acceptance
```

`acceptance` runs the whole suite once more, the demo, the handover scenario
and the package check with the network switched off: no key, no real pull
request, no spending.

## Documents

| Document | Content |
| --- | --- |
| [docs/GUIDE.md](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md) | The user guide: both input modes, the first survey, architecture, permissions, recovery, waits, limitations, removal |
| [docs/VERIFICATION.md](https://github.com/George2012/gvidanto/blob/main/docs/VERIFICATION.md) | Live checks, simulations and scenarios that were not run, separately |
| [docs/SPEC.md](https://github.com/George2012/gvidanto/blob/main/docs/SPEC.md) | What the plugin must do, with requirement IDs |
| [docs/PLAN.md](https://github.com/George2012/gvidanto/blob/main/docs/PLAN.md) | The development phases and their acceptance criteria |
| [docs/STATUS.md](https://github.com/George2012/gvidanto/blob/main/docs/STATUS.md) | What is implemented and verified now |
| [docs/DECISIONS.md](https://github.com/George2012/gvidanto/blob/main/docs/DECISIONS.md) | Technical decisions and their reasons |
| [docs/CAPABILITIES.md](https://github.com/George2012/gvidanto/blob/main/docs/CAPABILITIES.md) | What was verified in local and cloud sessions |
| [CLAUDE.md](https://github.com/George2012/gvidanto/blob/main/CLAUDE.md) | Navigation and check commands for working on this repository |

## What is not done

- No tag, no GitHub release and no public package. A listing in the official
  Claude plugin directory is authorised (D-090); its state is the directory's,
  and every later version is published only by an explicit owner decision.
- Not yet run for real: a real Claude usage limit, wake-ups by
  pull-request events, a local scheduled task, and macOS. The verification
  report says what ran and what did not. The module's merge on GitHub ran
  for real only in a private repository without branch rules: merge
  queues, a required linear history and signed merge commits were not met
  live.
- The usage limit is not noticed by the module; you record it with `limit`.

The known limitations are listed in the
[guide](https://github.com/George2012/gvidanto/blob/main/docs/GUIDE.md#known-limitations).

## Feedback

[Open a GitHub issue](https://github.com/George2012/gvidanto/issues/new)
with the plugin version, operating system, the step you tried, what you
expected and what happened. Use a small fictional example. Remove repository
names, credentials and private code from any excerpts.

## License

MIT, see [LICENSE](LICENSE). Copyright (c) 2026 George2012.
