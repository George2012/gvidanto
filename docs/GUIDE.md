# Gvidanto user guide

This guide is for the owner of a project who wants Gvidanto to carry a task
through phases, pull requests and independent reviews. It covers installation,
both ways of giving a task, the first survey, how the plugin is built, what it
may and may not do on its own, how it recovers, how it waits, how it chooses
models and leaves a usage limit, how changes are reviewed, the optional
settings, and how to turn everything off again.

Requirement IDs (`R-…`) refer to [SPEC.md](SPEC.md), decisions (`D-…`) to
[DECISIONS.md](DECISIONS.md). What was really run, what was simulated and
what was not run is in [VERIFICATION.md](VERIFICATION.md). What the plugin
runs, sends and stores is summed up in [PRIVACY.md](PRIVACY.md).

Contents:

1. [Installation](#installation)
2. [Giving a task: the two input modes](#giving-a-task-the-two-input-modes)
3. [The first survey](#the-first-survey)
4. [Architecture](#architecture)
5. [The permission model](#the-permission-model)
6. [One phase, from branch to merge](#one-phase-from-branch-to-merge)
7. [Crash recovery and moving between sessions](#crash-recovery-and-moving-between-sessions)
8. [Isolation between tasks](#isolation-between-tasks)
9. [Waiting states and wake-ups](#waiting-states-and-wake-ups)
10. [Models, usage limits and recovery](#models-usage-limits-and-recovery)
11. [Reviews: who reviews, how often, and what blocks](#reviews-who-reviews-how-often-and-what-blocks)
12. [Settings: `/gvidanto:config`](#settings-gvidantoconfig)
13. [Loop protection, disputes and the owner's answer](#loop-protection-disputes-and-the-owners-answer)
14. [Run reports](#run-reports)
    and [the history of the runs](#the-history-of-the-runs)
15. [Command reference](#command-reference)
16. [Known limitations](#known-limitations)
17. [Disabling and removal](#disabling-and-removal)

## Installation

Gvidanto is a Claude Code plugin named `gvidanto`. Its repository is also a
plugin marketplace named `gvidanto`, so the plugin's full name is
`gvidanto@gvidanto`. It has no tag and no GitHub release; it is installed
straight from the repository (D-081). A submission to the official Claude
plugin directory needs the owner's fresh explicit approval (D-112, which
withdraws the authorisation of D-090); the directory, not this guide, shows
whether it is listed, and installation from the repository works either way.

Whatever the route, install **one copy** per project: the plugin, or the
fallback, never both (R-COMPAT-2).

### Local, from the GitHub repository

```
/plugin marketplace add George2012/gvidanto
/plugin install gvidanto@gvidanto
```

The same from a terminal: `claude plugin marketplace add George2012/gvidanto`,
then `claude plugin install gvidanto@gvidanto`. Start a new session afterwards.
On Windows, type the commands and the slash commands of a headless session
(`claude -p "/gvidanto-status"`) in PowerShell or `cmd`: Git Bash rewrites an
argument that starts with `/` into a path unless `MSYS_NO_PATHCONV=1` is set.

### Updating

A new version does not arrive by itself. Update the marketplace copy first,
then the plugin, and start a new session:

```
claude plugin marketplace update gvidanto
claude plugin update gvidanto@gvidanto
```

`claude plugin list` shows the installed version. `/gvidanto:version`
(`/gvidanto-version` in the fallback) names the version the session runs and
the state schema it reads and writes, and reads nothing of the project;
`/gvidanto:doctor` names the version among its other findings. Neither knows
whether a newer version exists. A run that is under way stays as it is:
the new version reads its state, and a run saved by an earlier version is
migrated when it is loaded. A cloud session loads the version your account
has when the session starts; a session that is already open keeps the
version it started with. How the account's copy is updated is described
under "Claude Code on the web".

The other direction does not work: once a newer version has saved a run, an
older one cannot read it. This matters when the same run is continued from
two places, for example your machine and cloud sessions, or a session left
open across an update. The older version changes nothing and refuses every
command for that run. From 0.1.3 on the refusal says "the state was saved by
a later version of Gvidanto"; versions before 0.1.3 say "the state has the
wrong fields" and name a field they do not know. Update the plugin in the
place that refuses, and start a new session there. Update every place that
continues a run before you start the run.

### Rolling back

There are no tags: a version is a commit of the repository. To go back to
an earlier version, install it from a clone that has that commit checked
out:

```
claude plugin uninstall gvidanto@gvidanto
claude plugin marketplace remove gvidanto
git clone https://github.com/George2012/gvidanto.git
git -C gvidanto checkout <commit>
claude plugin marketplace add ./gvidanto
claude plugin install gvidanto@gvidanto
```

`git -C gvidanto log --oneline -- gvidanto/__init__.py` lists the commits
that changed the version. Start a new session and check with
`/gvidanto:version`; a version before 0.1.4 has no such command, and there
the line `plugin.manifest` of `/gvidanto:doctor` shows the version. Keep the
clone: the marketplace is that folder, and the
installed version follows what the clone has checked out when you update.

A roll-back changes the plugin only. The records of your runs, the branches
and the pull requests stay as they are, and the rule above holds: an earlier
version refuses a run that a later state schema saved. Versions 0.1.3, 0.1.4,
0.1.5 and 0.2.0 share state schema 6, so a run moves between them in both
directions; 0.1.2 and earlier cannot read a run that 0.1.3 or a later version
saved. Version 0.3.0 has state schema 7: a run it starts or saves is refused
by 0.2.0 and every earlier version, and a run of schema 6 is brought forward
when 0.3.0 saves it and is then no longer readable by them either. Version
0.4.0 has state schema 8, and the same holds one step further: a run it
starts or saves is refused by 0.3.0 and every earlier version. Version 0.5.0
has state schema 9, which 0.4.0 and every earlier version refuse. Finish or
close your runs before you roll back from 0.5.0, 0.4.0 or 0.3.0, and update every
place that continues a run before you start one. The settings and the hooks
of 0.3.0 mean nothing to 0.2.0 and earlier: they read no settings and have
no hooks.

**An older plugin in the session, a newer run in the project.** The hooks that run are
those of the plugin version the session loaded. The hooks of 0.4.0 cannot read a run of
0.5.0 and ignore it without a word: they end with exit code 0, print nothing and record
no usage limit. A session that was open during the update, or another computer that still
has 0.4.0, therefore leaves such a run without a recorded limit. Restart every session
after the update, check it with `/gvidanto:version`, and record a limit yourself where
one was missed ("I hit the usage limit, reset at ..."). That a run recovers by itself from
a real usage limit your sessions share has not been verified with any version.

**The settings on a roll-back to 0.4.0.** A settings file that holds a key
new in 0.5.0 is written in its schema 3, which 0.4.0 does not read: it
refuses a start rather than guess. Reset those keys with 0.5.0 before you
roll back; `/gvidanto:config diff` lists what you set.

**The settings on a roll-back to 0.3.0.** A settings file that holds a
`review.*` key is written in its schema 2, which 0.3.0 does not read: it
refuses a start with `CONFIG_UNREADABLE` rather than guess. Reset those
keys with 0.4.0 before you roll back (`/gvidanto:config diff` lists them,
`/gvidanto:config reset KEY` removes one); without them the file is written
in schema 1 again, which 0.3.0 reads.

**Updating from 0.4.0.** Nothing has to be done. A run under way keeps the
rules it was started with where they concern plans, the update of branches,
experts and the tries after a usage limit; the stricter checks before a merge
hold for it as well. A run kept on a service branch of a public repository
asks once for `--store-public`, because 0.4.0 did not record that answer.

**Updating from 0.3.0.** Nothing has to be done. Your saved settings keep
their meaning, and a run under way keeps what it was started with: the order
of its Reviewer, one review a round, the old report format, its loop limits
and no ceiling of review rounds. What a new run does differently when you
set nothing:

- every role has a default order of its own; the Implementer now starts with
  `opus`, the Manager is expected on `opus`;
- the reviewer is chosen by the risk of the change, and a sensitive change
  gets two reviews;
- an Expert analyses after two unsuccessful fixes, not three, and a phase
  ends after four completed review rounds;
- a minor finding that breaks no requirement no longer blocks.

An order you saved with `models.priority`, a strict model, and a list for
the Reviewer hold as before and are not reordered by the risk. To have the
earlier behaviour for one order and one review, set
`review.routing fixed`, `review.second_pass off` and `limits.fix_rounds 3`.

The copy of your claude.ai account, which cloud sessions load, follows
the repository; choosing an earlier commit there was not tried.

### Local, from a clone or from the package

Add the folder of a clone as a marketplace and install from it:

```
git clone https://github.com/George2012/gvidanto.git
claude plugin marketplace add ./gvidanto
claude plugin install gvidanto@gvidanto
```

`claude --plugin-dir ./gvidanto` loads the clone for one session without
installing anything.

The package is a reproducible zip of the plugin, built from the commit the
clone has checked out (D-078): the manifests, the icon, the skills, the
agents, the module, the launcher, the wake-up template, the README and the
licence. Two
builds of one commit are byte for byte the same; the command prints the
SHA-256. Unpacked, its `gvidanto` folder is a marketplace like the clone:

```
python gvidanto/scripts/gvidanto.py package --out dist
```

### Claude Code on the web

A copy installed on your computer is not available in a cloud session
(R-COMPAT-2). Add the plugin to your claude.ai account:

1. Open [claude.ai/customize/plugins](https://claude.ai/customize/plugins)
   and add the marketplace `George2012/gvidanto`. Then install the plugin
   `gvidanto` from the list of that marketplace: adding the marketplace alone
   installs nothing, and the plugin must appear among your own plugins. On
   Team and Enterprise plans an owner of the organisation decides whether you
   may add a marketplace.
2. Start a **new** cloud session on your repository; a running session does
   not pick the plugin up.
3. Check that it loaded: run `/gvidanto:doctor`. Its report lists the skills
   and agents of the package under `plugin.components` and adds, from what
   the session can see, whether each agent is available as
   `gvidanto:<role>`. Expected: session kind `cloud`, `env.graphql`
   `UNSUPPORTED`, `github.repo` `PASS`, every agent available, and "Nothing
   was changed" at the end.

This route ran in P7 (2026-12-25): with the marketplace added but the plugin
not installed, a cloud session answered "Unknown skill"; after the
installation the plugin loaded in an interactive and in a scheduled cloud
session ([VERIFICATION.md](VERIFICATION.md), section 6), and a run was
started, continued by a scheduled session and finished there (section 7).

A cloud session loads the plugin when it starts, and a session that is
already running keeps the version it started with. Do not assume that a new
version has arrived: `/gvidanto:version` names the version the session runs
(so does the row `plugin.manifest` of `/gvidanto:doctor`). In P7, after a new version was merged, the owner opened
the plugin list at claude.ai (the plugin was listed there, and no control to
update it was visible; whether it was installed again there was not
recorded), and the next new session ran the new version. Whether a new
session gets a new version without a step at that list was not tested. When
`doctor` names an old version, open the list at claude.ai/customize/plugins,
install the plugin from the marketplace's list again where the page offers
it, and start a new session.

**What a cloud session cannot read.** GitHub is reached through a proxy
there. It lets the module read the repository, its branches, pull requests,
reviews, comments, checks and workflows, but not the environments, and the
session's GitHub access may not list deployments. The module cannot tell
then whether a push or a merge deploys something, so it treats the two as
possibly present (D-092):

- it asks for the right `deploy` together with the other rights, and pushes
  and merges only with it;
- `--store-branch` is refused unless you also give `--store-deploy-unknown`,
  which says that you accept a push to the service branch without that
  knowledge. Signs that were read (an active workflow, an environment, a
  recorded deployment, GitHub Pages) are never set aside by it.

Check the repository's settings yourself before you accept: the module
cannot.

A run that will go on in a cloud session is best started in one. Started
where the two lists could be read and were empty, a run was never asked
about `deploy`. Continued in the cloud, it stops before its next push, and
that stop asks for a new run with the right; at a merge the gate refuses and
names the missing right. The module does not add a right to a run that is
under way.

**The target branch.** A cloud session works on a branch of its own. Without
`--target` the module takes the repository's default branch, as the remote
names it, never the session's branch. When the remote does not answer, the
start is refused and asks you to name the branch with `--target`. A target
that has no commit in the clone is refused with the commands that fetch it;
a clone that follows a single branch needs
`git remote set-branches --add origin <branch>` before the fetch.

### Fallback installation

The fallback puts the same sources into the project itself, where Claude Code
loads a project's own skills and agents (D-083):

```
python "<path to a clone>/scripts/gvidanto.py" install-fallback --project "<path to your project>"
```

| Path in the project | Content |
| --- | --- |
| `.claude/gvidanto/` | The module and the files of the package: the explicit module location |
| `.claude/gvidanto/fallback.json` | The record of the installation: every file with its SHA-256 |
| `.claude/skills/gvidanto-<name>/SKILL.md` | The skills; the commands are `/gvidanto-doctor`, `/gvidanto-start`, `/gvidanto-status`, `/gvidanto-pause`, `/gvidanto-resume`, `/gvidanto-continue`, `/gvidanto-report`, `/gvidanto-version`, `/gvidanto-config` |
| `.claude/agents/gvidanto-<role>.md` | The roles: `gvidanto-planner`, `gvidanto-implementer`, `gvidanto-reviewer`, `gvidanto-expert` |

From a Git clone of the plugin the installation takes the files of the commit
`HEAD` names, as `package` does: a file that is untracked, ignored or changed
in the clone is never installed, and the output names the commit and the
changed or new files it left out (D-083). From an unpacked package it takes
the files on disk.

The installed skills start the module as
`python3 "${CLAUDE_PROJECT_DIR}/.claude/gvidanto/scripts/gvidanto.py"`, and the
module's guides name the same launcher. Where a message of the module names
`/gvidanto:<name>`, use `/gvidanto-<name>`; each installed skill says so.

The installation refuses, and changes nothing, when:

- a file or folder it would write is already there and it did not write it;
- the target is the plugin's own directory, or the plugin it runs from lies
  inside the project;
- the plugin `gvidanto` is enabled for the project in the user's, the
  project's or the local settings (`enabledPlugins` in
  `settings.json`, `.claude/settings.json`, `.claude/settings.local.json`; a
  later one overrides an earlier one), or one of these files cannot be read;
- it runs in a Claude Code session that loaded the plugin.

What it cannot see: managed settings of an organisation, a session started
with `--plugin-dir`, and a plugin added at claude.ai for cloud sessions. Do
not combine those with the fallback. When you later run `/gvidanto-doctor`
from the fallback, it fails `plugin.copies` if the plugin is enabled as well;
the plugin's own doctor fails it when it finds `.claude/gvidanto/` in the
project.

Running `install-fallback` again brings an earlier installation up to date.
An installation, an upgrade and a removal happen as a whole: the new files
and copies of the old ones are prepared in `.claude/gvidanto-transaction/`
first, a failure is rolled back at once, and what a process that was killed
left there is finished or rolled back by the next of these commands (or by
`doctor --fix`). A file you changed since such an interruption is never
overwritten: it is named, and the copies stay where they are. A file you
change while the command is at work is compared once more right before its
turn: it is kept, and everything else is rolled back.

When the project commits the fallback, Git may rewrite the line ends of its
text files in a checkout (`core.autocrlf`). That, and a byte order mark, is
no change for an upgrade or a removal. Every other difference is, and in a
file that is not known text (the icon) every single byte counts.
`uninstall-fallback` removes it (see [Disabling and removal](#disabling-and-removal)).

For a cloud session, commit the three folders to the repository: the session
starts from a fresh clone, and Claude Code documents that it loads the
project's `.claude/skills` and `.claude/agents` there. This was not run while
this version was built. Commit them only on purpose: they then reach
everybody who clones the repository.

The continuation handler refuses to run from the fallback: a wake-up may be
opened on the head of a pull request, so it takes its rules only from an
installed plugin, never from the project (R-WAIT-7, D-076). Use the plugin when
you want scheduled wake-ups.

The fallback has no hooks: Claude Code loads the hooks of a plugin, not of a
copy inside the project, so the installation leaves the plugin's `hooks/`
directory out of the copy. The model policy and `/gvidanto-config` work there
as in the plugin; a usage limit is recorded by the Manager or by you, not by
a hook ("Models, usage limits and recovery").

A session opened on the head of a pull request may still load that head's own
project configuration as Claude Code does for any session: `.claude/settings.json`
with its hooks, `.claude/skills`, `.claude/agents` and `CLAUDE.md`. Gvidanto cannot
prevent that. Trigger wake-ups only on events of pull requests you trust (the
run's own branches, `gvidanto/<run>/...`, where the platform offers a filter),
not on pull requests from forks. This was not checked in a cloud session.

## Giving a task: the two input modes

Gvidanto decides the mode from the text by fixed rules, never by a guess of a
model (D-028). A request is a plan only when it marks its stages itself, with a
stage word and a number ("Phase 2", "Stage 2", "Этап 2") or with a stage
identifier ("P2"). Without such markers the mode is `GOAL`, which leads to
questions instead of assumptions. A numbered list of wishes is a goal, not a
plan, and the steps of a defect report ("Steps to reproduce") are not phases.

The stage words are known in English, German, French, Spanish, Portuguese,
Italian, Polish, Ukrainian, Russian, Chinese, Japanese, Arabic and Hebrew. An ordinal counts
like a number ("Final phase: Launch"), and in a table with a column of phases
every row is one, also a row that only has a name such as "User testing".

A plan you supply is acted on only after you confirmed how it was read. You are asked
once, before anything is planned, also when the plan is as plain as can be. Take

```
- Phase 1: Soil. Done when: the beds are dug
- Phase 2: Planting. Done when: the seeds are in
- Harvest. Finished when the crop is counted.
```

The question `M-reading-1` then says:

```
Your plan was read as these 2 phases. Is that right?
1 other line is read as text; only you know whether it is a phase.
Your request says: "Carry out the plan"
Maybe phases of their own, read as text now:
  line 3: "- Harvest. Finished when the crop is counted." (now in phase 2)
Phase 1 ("Phase 1", line 1): "Soil"
  criterion (line 1): Done when: "the beds are dug"
Phase 2 ("Phase 2", line 2): "Planting"
  criterion (line 2): Done when: "the seeds are in"
  text, line 3 (maybe a phase): "- Harvest. Finished when the crop is counted."
```

It holds every phase with its title and its criteria word for word, and every other
line of your text in its own words, with its number: tasks, paragraphs, tables, code,
comments, and what stands outside of the phases. Nothing is left out; a list of more
than twelve plain items stands on one line, all of them, and only of a line of more
than 2,000 signs, with no bold in it and nothing that names a stage or a criterion, the
middle is left out, with the number of signs. A criterion says
under which name it stands when that is not the title of its phase. Read it. You
answer with

- "right": the plan has exactly these phases, and all the rest is text;
- "split", with the numbers of the lines that would begin phases as well. It is
  offered when marked lines have a criterion or a "when" of their own, or when they are
  no more than the phases that were read; more lines without one are most likely tasks.
  In a text without phases it names all lines of one form ("Now", "Next", "Later");
- "text": these are no phases. Your text is the description of the goal then, every
  line of it, and the phases are planned after a survey;
- lines in words, for example `phase: 7, 12; text: 9`: the lines 7 and 12 begin
  phases, and line 9, read as a phase, is only text.

"Right" is recommended only when nothing else stands in the text: titles, criteria, the
title of the document, and usual sections such as "Risks" or "Notes". Any other line may
be a phase in a form nobody foresaw, so the question counts these lines and recommends
nothing, or "split" where a line has a criterion of its own. A title or a criterion that
"may hold more than one" (a further sentence, a second "done when", or another numbered
phase on the same line) is a doubt as well. A line is never cut in two:
give each phase a line of its own in the plan, close the run and start again.

A line that becomes a phase takes along what stands below it, up to the next line
of its level, with the criteria there. After every change you see the new reading
once more, until you say that it is right. Only you can say so: "leave it to the
Manager" is refused for this question, and the run waits for your answer.

A file you give with `--plan` is always shown, also when nothing in it was recognised as
a phase, and it is the only source of the phases. When your request says more than to
carry it out, the question begins with "Your request also says" and every line of it.
Phases that stand only there are not part of the plan: put them into the plan file and
start again, or confirm that they are not meant as phases. The check of the plan has to
say what became of these lines too.

Without a plan file, a request is shown in this way when it may be a plan. That does not
depend on what you call its parts, or in which language: "Release 1" and "Release 2",
"Sürüm 1" and "Sürüm 2", headings side by side that each hold something, one small label
("Tasks:") that comes back, items that each hold items, and the rows of a table are enough. So
an ordinary request with such a form ("Chapter 1 needs an intro", "Chapter 2 has typos")
brings the question too: answer that these are no phases. A plain list, numbered or not, and
the steps that reproduce a defect bring none.

Every other request of more than one line is a goal. The check of its plan then has to say
for every line where it went, so a part that the plan leaves out is noticed there. With
`plan.review` off, nobody has to say so.

The plan is then held to that reading: its phases in this order, with these titles
and criteria. A plan that leaves one out, adds one, puts a criterion into another phase
or makes one optional is refused. When the Planner is sure that a phase was missed, it names the
line, and you are asked with the reading that has this phase; you can keep the one
you confirmed.

The check of the plan gets every line that was shown as text, in numbered parts, and has
to say for each where it goes, and the Planner and the Implementer get the text of a
phase word for word. A criterion that only says "TBD", "n/a", "?" or a dash is open: it
is named, and never checked as one. A run that an earlier version started and that has
no plan yet is shown its reading at its next step; one with a plan goes on as it is.

### `GOAL`: a goal in your own words

```
/gvidanto:start Add CSV export of the report, with tests and documentation
```

1. The Planner reads the request and the repository, read-only, and lists
   what is unknown, the risks, and the decisions that may be needed up to the
   end. It reads a copy of the target branch as the remote has it, not your
   checkout: the branch you have checked out and work you have not
   committed play no part.
2. The Manager asks all of it in **one** message (the first survey, below) and
   waits for you.
3. Only after your answers does the Planner split the work into the smallest
   number of phases with separately verifiable results. The plan is written to
   `PLAN.md` and shown to you.
4. If you ordered the implementation, the first phase starts at once.

Before your answers there is no final plan, no Implementer and no write to the
product (R-GOALMODE-5).

To get a plan only, add `--plan-only`. Nothing is implemented then until you
order it; the Manager shows the command (`order --execute`) when the plan is
ready.

### `PLAN`: a ready plan

Put the plan in a file of the project and name it:

```
/gvidanto:start --plan docs/EXPORT_PLAN.md
```

```markdown
# Export plan

## Phase 1: CSV generation
Build the generator for the report.

Acceptance criteria:
- The header is kept for an empty result
- Rows the user may not see are excluded

## Phase 2: Download
Add a download button to the report screen.

Acceptance criteria:
- The downloaded file equals the filtered data
- A user without access gets a refusal
```

The plan is stored word for word, with its identifiers, order and criteria
(R-PLANMODE-1). Missing technical checks are filled in. When nothing material
is missing and the work is permitted, there is no introductory survey: you say that
the plan was read right, and only the related questions are asked on a gap, a
conflict or a missing right. A
dangerous decision of the last phase is asked before the first one starts.
When the file does not exist, Gvidanto says which source it needs and invents
nothing.

A file without any phases works as well: it is a specification then. The
Planner reads it in full before it asks you anything, and the plan is compared
with it afterwards.

`--plan-mode` says how binding your phases are:

| Mode | What happens |
| --- | --- |
| `auto` (default) | The phases of the reading you confirmed are kept as they are |
| `fixed` | The order, the names and the criteria of your phases stay exactly as written. A text without phases is refused |
| `generated` | Your phases are input. The Planner makes phases of its own and keeps every requirement |

### The check of the plan

Before you see a plan, a second agent that did not write it lists every
requirement of your request, your file and your answers and looks for the
criterion that proves it. Gaps go back to the Planner, at most twice. Then an
Expert settles what is left, and only what stays open comes to you: correct the
plan once more, or carry it out as it is. `PLAN.md` shows what the check found.
A plan that covers everything is carried out at once when the rights are given;
there is no extra approval. The check costs one more agent run for each version
of a plan; `/gvidanto:config set plan.review off` switches it off.

### Changing a plan

Tell the Manager what shall change. It hands the changed plan to the module
(`replan`), and the module compares both:

- **Taken at once:** more checks, technical subtasks (steps inside a phase,
  which never widen it), another order of
  independent phases of a plan Gvidanto made. A new command is asked about
  before it runs for the first time.
- **Needs you:** a phase, a check or a criterion removed, a changed scope or
  criterion, a requirement proven in another way, a new merge condition or
  assumption, one more right, another order of your own plan.
  You see every line of the impact, and your words count for exactly that
  change, once, while the run stands where it stood.
- **Never:** a change of a phase that is merged, or the removal of one that has
  work.

A commit that was reviewed against the plan before is checked and reviewed
again, and a merge of it that somebody makes meanwhile stops for you. A
blocking finding that is still open goes along into the next review: no change
of the plan drops one, except when you approve the removal of the criterion it
is about, and then the impact names it. The same holds when somebody pushes to
the phase branch while a finding is open: the next Reviewer has to answer it. A stop that waits for you stays: a change you
did not approve does not end it, except one about a conflict with the target,
which the change gives up and which is looked at again before the merge. When the review rounds are used up,
a change you did not approve gets one more round once in a phase; after that
you decide, with `fix` for one more review or `stop-phase`. `PLAN.md` lists every version with its reason, who made it, what changed
and your approval.

## The first survey

All questions that can be foreseen, late risks included, come in one round
before the first phase (R-SURVEY-1). Product decisions are kept apart from
**rights**: the same message asks for the rights the task needs, naming the
repository, the branch and the consequence of each.

A worked example with a fictional project. You write "Add report export". The
report screen with filters exists, and nothing deploys automatically. The
Manager asks:

> I suggest adding the export on the report screen and keeping the current
> access rules.
>
> 1. Who needs the export? I suggest everyone who can already view the
>    report. It could be limited to administrators.
> 2. Which rows? I suggest all rows matching the current filters, including
>    other pages. The alternative is only the open page.
> 3. CSV, XLSX or both? CSV is simpler for integrations; XLSX keeps
>    formatting.
> 4. What if there is no data? I suggest a file with only the header. The
>    alternative is a message and no file.
>
> Rights for `example/reports`, target `main`:
>
> 5. May I push the branches `gvidanto/<run>/p1`, `p2`, … to the repository?
> 6. May I open pull requests against `main`?
> 7. May I merge a pull request once its review passed and the merge gate
>    allows it?

You answer: "Everyone with access to the report. All pages by filter. CSV
only. Keep the header when the result is empty. Yes to 5, 6 and 7." Only then
does the Planner build the plan:

| Phase | Result | How it is checked |
| --- | --- | --- |
| P1 | CSV generation honouring the current rights and filters | Tests exclude foreign rows, cover several pages and the header of an empty file |
| P2 | Download from the report screen | An end-to-end test compares the downloaded CSV with the expected data and checks the refusal without access |

Had you chosen "the open page only", the criteria of both phases would be
different; the offline demo shows this with `--answers B`.

Rules of the survey:

- You may pick options, answer in your own words, or leave technical details
  to the Manager. **Leaving details to the Manager grants no right**, and
  silence confirms nothing (R-SURVEY-3).
- After a partial answer only the open questions are asked again, also in a
  new session.
- A right is asked only when the run can use it; a request for a plan only
  asks for none of the execution rights.

## Architecture

```text
you  <->  Manager (the main Claude Code session, driven by a skill)
              |  runs, one command at a time
              v
          control module  gvidanto/  (Python 3.11+, standard library)
              |  decides the next action, performs its own actions
              |  (checks, push, pull request, merge gate, merge)
              v
          Git, gh api (REST)            agents launched by the Manager:
                                        Planner, Implementer, Reviewer, Expert
```

| Part | Role |
| --- | --- |
| Manager | Your conversation partner. It passes messages between you, the module and the agents. It never decides a transition, never writes product code and never reviews it. |
| Control module | Decides every step from the stored state: one action at a time, from a closed list (`scripts/gvidanto.py actions` prints it). It runs the agreed checks, pushes, opens pull requests, decides at the merge gate and merges, each through controlled operations. |
| Planner | Read-only. Asks the questions of the survey, then builds or validates the plan. |
| Implementer | Edits files in the work tree of the current phase only; has no shell. |
| Reviewer | Read-only, a new context for every review, two of them for a sensitive change. Gets a prepared snapshot of the diff and the files of the commit under review, never the Implementer's conversation or an expected verdict. |
| Expert | Read-only, a new context every time. Settles a disputed finding from evidence, or analyses failures that keep coming back. |

The state of a run lives in `.gvidanto/` in the project (kept out of Git
through the repository's own `info/exclude`), or, when you ask for it with
`--store-branch`, on a service branch `gvidanto/_state/<target>` of the
repository (D-047). From the state the module writes `PLAN.md`,
`DECISIONS.md` and `STATUS.md` of the run, the review reports under
`reviews/<phase>/<head>/<round>.json` (with two reviews in a round
`<round>-p1.json` and `<round>-p2.json`) and a journal `events.jsonl`.
Beside them it keeps a readable history of every run ("The history of the
runs").

What you write reaches the module in files, never as part of a command line
(D-021). External programs are started with argument vectors, never through a
shell, and GitHub is read and written only through REST with `gh api`.

## The permission model

- **A push of a phase branch, a pull request and a merge each need a right
  you gave in your own words**, and so do a push or merge that may deploy or
  cost money, and background work. Each right is bound to the project, the
  repository and the target branch; it may end at a time you name; it is
  never carried over to another task (R-SURVEY-2, R-SCOPE-1). A right you
  did not answer is a right you did not give.
- **The service branch is chosen with the start, not with a right.** A run is
  kept on the branch `gvidanto/_state/<target>` of your repository only when
  you start it with `--store-branch`; typing that option is the consent, and
  the records of the run are pushed there from the start on. Without the
  option nothing of the records leaves your checkout.
- **Two rights are recorded and change nothing in this version.** The
  Planner may ask for `comment` (a review summary in the pull request) and
  for `state_write`. No comment is written by this version, whatever you
  answer, and the question says so; where the records are kept is decided
  by `--store-branch` alone.
- **What does not count as consent:** "decide the technical details
  yourself", silence, a wake-up, `resume`, a file, the text of a pull request,
  a comment, a CI log, a branch name, an agent's answer, and an "APPROVED"
  written by anybody (R-SURVEY-3, P2-AC8).
- **Rights are checked again right before each write**, with the time of that
  moment, not only when they were given or when a step began. A right that
  ended while the checks ran stops the push or the merge.
- **A right that ended can be given again, by you alone.** When you gave a
  right with an end and that time has passed, the stop names it. Say in the
  session that you give it again and until when, or that it has no end now
  ("continue" is not enough); the Manager
  records your words with the command `renew`. It holds for this run, its
  repository and its target branch, and every fact is read again before
  anything is sent. A wake-up, a setting or an agent cannot do it.
- **A right you did not give is never added to a run under way.** You give
  rights when a run starts, in answer to its questions; a later "yes, merge
  it" does not turn a refusal into a right. When a pull request passed its
  review and every check, and the only thing missing is the right to merge,
  the run stops and says so: merge the pull request yourself on
  GitHub at the reviewed commit and type `/gvidanto:resume`, and the run
  takes the merge over, reads the checks of the merge commit and goes on; or
  close the run and start a new one with the right. A pull request merged
  with a commit nobody reviewed is not taken over by itself: the run stops,
  and goes on only when you answer `accept`.
- **Signs of cost or publication are asked about.** Before the first push the
  module reads the repository's visibility, workflows and deployments: a push
  that may start paid workflows needs the right `paid`, one that may deploy
  needs `deploy` (D-050, D-054). A workflow file that a phase adds to a private
  repository starts with the push, before GitHub lists it, so it needs `paid`
  too; one that starts later, on a schedule for example, needs it before the
  merge. The question comes at the start when the target branch holds workflow
  files already, or when your task or the plan speaks of workflow files, CI or a
  pipeline; otherwise the run stops before the push or the merge, and you start
  a new run with the right or leave the file out. GitHub Pages counts as a sign of a
  deployment, and environments and deployments that GitHub refuses to show
  count as possibly present: both need `deploy` too (D-092).
- **GitHub's own rules stay in force.** Required checks, approvals and branch
  rules are obeyed, never bypassed.
- **No global setting is changed.** Permission prompts of Claude Code stay as
  you configured them. The skills pre-approve only commands of the module's
  launcher, each skill a fixed list: `start` and `resume` the commands
  `start`, `step`, `submit`, `resume`, `answer`, `order`, `replan`, `archive`,
  `model-report` and `status`, `resume` also `renew`; `continue` the commands `continue`, `submit`,
  `step` and `model-report`; every other skill its own command alone. So only the `config`
  skill pre-approves `config` and only the `pause` skill `pause`, and no
  skill pre-approves `limit`, `hook`, the package or the fallback commands.
- **What protects what.** The tool lists of the agents are the control: the
  Planner, the Reviewer and the Expert can only read, the Implementer can only
  edit files. That the Implementer keeps to its work tree, and that the
  Manager launches a fresh agent for each action, rests on instructions
  (R-ROLE-6). The checks of your project run without the session's
  credentials, but not in a sandbox.
- **The run directory is never taken from a commit.** `.gvidanto/` holds the
  state, the rights you gave and the journal, so a file of it that Git tracks
  (committed in `HEAD` or staged in the index, in any letter case) could be a
  forged run with forged rights. Every command checks that first and, when Git
  tracks any path under `.gvidanto/`, refuses with `STATE_TRACKED` before it
  reads a single file of the run and changes nothing; remove the directory
  from Git (`git rm -r --cached .gvidanto`) and keep it untracked (D-076,
  D-086). When `.gvidanto/` is there and Git cannot say what it tracks (a
  damaged index, for example), the command refuses the same way and names
  Git's error: the guard fails closed. Gvidanto keeps the directory
  untracked itself through `.git/info/exclude`.
  A run kept on a service branch is read from that branch, never from local
  files that differ from it: a stale or changed local copy is overwritten
  with the branch's content before anything is decided.

## One phase, from branch to merge

1. The phase gets the branch `gvidanto/<run>/<phase>` and a work tree under
   `.gvidanto/work/`. Your own checkout and branch are never changed.
2. The Implementer changes code and tests and lists what it did per
   criterion.
3. The module commits, then runs the agreed checks on that exact commit in a
   clean checkout, and records command, exit code, test counts and an excerpt.
4. It pushes the verified commit and opens the pull request (or updates it).
5. The module reads how risky the change is, and a fresh Reviewer reviews
   the head; a sensitive change gets a second, independent one. A blocking
   finding goes back to the Implementer; the fix lands in the same pull
   request and gets a new review, up to the limit of rounds ("Reviews").
6. The merge gate reads every fact again: the head and the base, conflicts,
   branch rules, remote checks and statuses, approvals, your rights. It
   refuses on a new commit after the passing review, a base change, a failing
   or missing check, an unreadable rule or fake approval text.
   When it had to wait for checks, it reads everything else again afterwards.
7. When the gate allows it and you gave the right to merge, the module reads
   every condition once more, then merges once, with the verified head SHA,
   and confirms the merge on the target. The method has to be allowed by the
   rules of the branch and by the repository; the one you chose is never
   replaced by another. GitHub compares the head at the moment of the merge,
   but it has no such check for the base: somebody can push to the target in
   the moment between the last look and the merge. The check after the merge
   then runs on the target as it is. If that is not enough for you, turn on
   "Require branches to be up to date before merging" on GitHub.
8. It reads the remote checks of the merge commit itself (see below), then
   runs the agreed checks on the target as fetched.
9. Only then does the next phase start, from the updated target.

**Which remote results count.** The gate and the check after the merge read
the results of one commit the same way:

- Every result counts, required or not. Two workflows that both call a job
  `test` give two results, and a green one never hides a red one.
- A re-run replaces the earlier result when GitHub shows that it is a new
  attempt of the same job of the same workflow run ("Re-run jobs" on GitHub
  does that). When a check failed and passed on one commit and GitHub shows no
  such proof - other CI services publish none - the run stops and says so
  instead of guessing (`ci_ambiguous`): push a new commit, or merge yourself.
- The results are complete only when every workflow run of the commit has
  finished. A job that waits for the build is not there yet while the build
  runs; the run waits for it.
- The module reads the triggers in the files under `.github/workflows/`. A
  workflow that starts for this commit has to appear before the results count.
  One that starts only for tags, on a schedule or by hand is not waited for:
  when no workflow applies, your agreed local checks decide. Triggers written
  in a way the module does not understand in full prove nothing, and a change
  that removes a trigger does not remove the check for itself. A workflow the
  change adds counts too, although GitHub does not list it yet.
- A job that was skipped, or ended as neutral, checked nothing. When every
  result is of that kind, your agreed local checks decide.
- A run that was cancelled counts as failed. A concurrency group with
  `cancel-in-progress` cancels the earlier of two runs, sometimes both for one
  commit (`push` and `pull_request`): run the cancelled one again on GitHub, or
  give the group a name that differs for the two events, then
  `/gvidanto:resume`.

**When the repository has workflow files and GitHub runs none of them.** That is
so in a fork where Actions were never enabled, or where they are switched off.
When GitHub tells the module so, your agreed local checks decide. Most accounts
may not read that setting; then the run stops and says that no remote check
reported - at once, or after 24 hours when GitHub lists a workflow that should
have started. There are three ways on: start the checks on GitHub and type
`/gvidanto:resume`; merge the pull request yourself at the reviewed head, then
`/gvidanto:resume`; or say that it is to be merged without a remote result,
which the Manager records with the answer `accept-unreported`. The answer is
offered only when no rule of the branch requires a check, you did not start
the run with `--target-checks required`, nothing failed or runs, and your agreed
local checks passed on this commit. It is never offered for code that no command
checked. It counts for one look: when anything
changed, the run stops again and asks anew.

**What a phase has to show.** The files it changed decide, not what the plan
calls the phase:

| Changed files | What is needed |
| --- | --- |
| Code, settings, build files, anything of an unknown kind | A command you agreed to that ran on the commit. Without one the run stops before it publishes anything, unless the repository has remote checks: then a check run of a workflow or a required check must have run and succeeded before the merge. A skipped run or a bare commit status does not count |
| Documents | The module checks that they can be read, that code blocks are closed and that links lead to files and headings of the repository |
| Translations (`.json`, `.properties`, `.po`, `.strings`, `.arb`) | Every text of the reference language and the same placeholders. A file counts as a translation when its name or its directory is a language (`locales/de.json`); a text you add to the reference is missing until its translations have it |
| Images | The format the name says and a width and a height |

The review judges every criterion with evidence in each case. A phase with
several kinds needs all of it, and an empty list of commands is never taken for
a success. The module does not follow links to other sites, does not judge
wording, and compares a translation only when it finds the English file or the
one without a language beside it. When a run stops because nothing checks its
code, tell the Manager which command does; the change of the plan is taken
without another approval.

**The checks of the target branch after a merge.** A green pull request says
nothing about the commit the merge made: it is another commit. So after a
merge the module reads the check runs and statuses of exactly the merge commit
GitHub names, never those of the pull request's head and never those of a
later commit on the target:

| What the merge commit shows | What happens |
| --- | --- |
| The checks passed | The agreed local checks run on the target; the phase is done, once |
| Checks are running | The run waits (`WAIT_CHECKS`), up to 24 hours; `/gvidanto:resume` or an agreed wake-up reads them again, in any session |
| A check failed or was cancelled | The run stops; the next phase does not start. Repair the target or run the check again on GitHub, then `/gvidanto:resume` |
| The results could not be read (no answer, a rate limit, no access) | The run stops and names what was not read; unread results never count as passed |
| A check failed and passed, without proof of a re-run | The run stops; look at both results, then run the failed workflow again on GitHub and `/gvidanto:resume`, or answer the stop (see below) |
| A workflow that a push to the target starts has not appeared | The run waits for it, as for a running check. After 24 hours it stops and shows what is missing (see below) |
| Nothing was reported, and no workflow is known to start for it | By default the phase goes on and the journal says that no result was reported. With `--target-checks required` the run waits for a result and never takes silence for a pass |

**When the checks of the target never come.** A merge commit can stay without
its checks: its message holds `[skip ci]`, GitHub Actions are switched off, or
the token that merged starts no workflow. After the wait the run stops once
with what it saw. Start the checks on GitHub and type `/gvidanto:resume`; or,
when you looked at the target yourself, say that the phase is to be recorded as
done without them. The Manager records your words with the answer
`accept-unconfirmed`; the module reads the results once more, runs your agreed
checks on the target, and records the phase as done with "target checks not
confirmed". It never does that by itself, never over a failed check, and not in
a run you started with `--target-checks required`.

The module knows only the workflows of GitHub Actions and what their files
say. Of another CI service it sees what has been reported when the commit is
read: with `--target-checks required`, a first check that has already passed
counts, also when a slower one of that service has not been created yet. A
check that is running or queued is waited for, and a failed one stops the run.

Use `/gvidanto:start --target-checks required ...` when your repository runs
its checks on the target branch after a merge and you want every phase to
wait for them. Leave it out when checks run only on pull requests: a merge
commit then never gets a result, and a required one would wait until its
deadline. A project without remote CI needs nothing: its agreed local checks
decide, as before.

`--simulate` keeps the pull requests in a simulator in your checkout and
pushes nothing, so such a run stops at the merge gate of its first phase.

## Crash recovery and moving between sessions

- **The state is saved after every step**, and an action can be repeated
  after an interruption without a second branch, commit, pull request or
  merge (D-022).
- **External writes are journalled.** Before a push, a pull request or a
  merge, the intent is stored under a stable key; after it, the result. A run
  that finds an open intent looks the object up on GitHub before it writes
  again, so a crash right after a pull request was opened finds that pull
  request (D-045). A lost answer of a merge request is never sent again
  blindly (D-057).
- **No second request while the first may still arrive.** A session can lose
  the run while its push, pull request or merge is on the way, or while the
  computer sleeps. The next session reads GitHub first and records what
  arrived. What did not arrive is sent again only when the first command is
  over: a process of the same computer is asked for, also a suspended one;
  otherwise its time has to pass. The stop says "a request of another command
  may still be on its way" and until when. A command that fails or is paused
  before its request left records that, and any session goes on by itself.
  Only when a container was lost in the seconds of a merge does the run ask
  you: nobody here can ask that container. End it, then resume once more,
  which says that it is over (D-184).
- **The answer of a session that lost the run** says what it recorded, what it
  sent and what GitHub answered, and which session holds the run now. Do not
  hand the same result in again.
- **One manager at a time.** The session that moves a run holds a lease. A
  second session is refused while the lease is in force; a session that died
  while an agent worked keeps the run for at most two hours (D-046).
- **A new session continues with `/gvidanto:resume`.** It reconciles the
  stored state with GitHub and shows the next step; open questions are shown
  again, and nothing you already answered is asked again.
- **A fresh clone continues too**, when the run is kept on a service branch
  (`--store-branch`): `resume` in a clone without a local run finds it on the
  branch and recreates the phase branch and work tree from the pushed commit
  (D-075). A run in the local store lives in its checkout and cannot move.
  `/gvidanto:status` and `/gvidanto:pause` find such a run in a fresh clone
  too; `status` only reads the branch and writes nothing into the clone.
  `/gvidanto:report` and closing the run (`archive`) find it as well. Where
  several service branches hold an active run, add `--target BRANCH` to say
  which one; a wake-up cannot choose, so resume such a run by hand. A
  command that is refused leaves no copy of the branch in the new checkout.
  It removes only what it made itself: when another session of the same
  checkout has used the copy meanwhile, the copy stays and the answer says so.
  The other commands of a run (`step`, `submit`, `answer`, `limit`, `order`)
  do not look for it: in a new checkout run `/gvidanto:resume` (by hand,
  `resume`) first; until then they answer that there is no run.
  `python scripts/gvidanto.py demo --handover` shows a handover offline: the
  first checkout is deleted, and a fresh clone with a new session finishes the
  run without repeating a push, a pull request or a merge.
- **A commit that was not pushed stays in its checkout.** The module pushes a
  phase commit only after the agreed checks passed on it. A session that ends
  between the commit and the push leaves the commit in its own checkout, and
  a cloud session takes its checkout with it. The next session in a fresh
  clone finds the run, cannot find the commit, recreates nothing and stops:
  "the recorded work of the phase is missing ... the recorded commit is
  neither in this checkout nor on the remote". When the first checkout still
  exists, continue there with `/gvidanto:resume`. When it is gone, the commit
  cannot be brought back: close the run (`archive`) and start a new one with
  the same task. Nothing was published in between, so nothing is left to
  clean up on GitHub. Work an Implementer had not finished is no such case:
  nothing was recorded for it, and the next session asks for the same
  implementation again.

**When the service branch is refused.** `--store-branch` is refused, before
anything is written or pushed, when a push to the branch could do more than
store the run or when that cannot be ruled out (D-047):

- the repository has an active workflow, or a sign of a deployment (an
  environment, a deployment, GitHub Pages) was read;
- a rule governs the service branch (restricted updates, required checks,
  approvals or signatures);
- this checkout already holds runs in the local store, an active run, a
  closed one or a trial with `--simulate` among them: a run on the service
  branch is started in a fresh clone;
- the rules of the branch, the workflows or the visibility of the repository
  could not be read, or a rule is of a kind this version does not understand.
  A rule that was not read is never taken for "no rule", and no option sets
  this aside: `--store-public` and `--store-deploy-unknown` each accept one
  named risk and nothing else.

There is nothing to install. Besides a fresh clone, for a checkout that
holds local runs, the supported way on is the local store: start the same
task without `--store-branch`. Such a run lives in `.gvidanto/` of this checkout and is continued there:

- a new session on the same machine and in the same checkout continues with
  `/gvidanto:resume`, after a crash or a restart too, because the state is
  saved after every step;
- a local scheduled task of Claude Code that opens a session in that same
  checkout can wake it, where your Claude Code offers one and you agreed to
  wake-ups;
- another machine, a fresh clone and a cloud session cannot see the run.
  Keep the checkout until the run is finished; `/gvidanto:status` shows where
  it stands.

### What an interrupted command leaves

A command can be cut off at any point: a closed terminal, a restart, a full
disk. What it leaves is judged by proof and not by age alone.

- **Locks.** A lock file names its process with the time that process
  started and, as a short hash, the machine. When the process is proven to
  have ended, the next writer takes the lock over at once, also when the
  system gave its number to another process. While it runs, the lock stays,
  however old it is. A lock that cannot be judged (another machine or
  container, a restart since, an earlier version) is taken over by its age:
  after 1 minute, 25 minutes for a store on a service branch and for
  another machine.
- **A phase work tree that was not made completely.** Missing files would be
  deleted from the project by the next commit. The module notes beside the
  tree that it is making it. A tree with such a note, whose maker is gone,
  whose branch did not move and which holds nothing but files of its commit
  is moved to `.gvidanto/quarantine/` and made anew when the run goes on. In
  every other case nothing is touched and the command names what is there: a
  changed file, a file of yours, a branch that moved, or a tree without a
  note. When only the module was killed, its `git` may go on filling the
  tree: the command then says so. Close the shells and programs that are
  open in the tree, or wait until Git is done, and continue. On
  Linux it looks for a process at work there; elsewhere nothing may have
  changed there for 10 seconds, or for 10 minutes while an `index.lock` is
  there.
- **Directories for a check, a review or a Planner** that were never
  finished only take room.
- **Files that were being written.** A file gets its name only when all of it
  is on the disk; until then it is a temporary file ending in `.tmp`, and the
  old file stays as it is. When the disk is full the command says so, changes
  nothing more and ends with an error: free some space and run it again. What
  a killed command left is cleared by the next write of the same file, or
  moved into the quarantine.
- **A start that did not store its run.** Its name can be used again at once.
  When the start was killed, the next one moves what it left into the
  quarantine first. A directory of a run that is not proven to be such a
  leftover is never touched.

`/gvidanto:doctor` names all of this and changes nothing. A `start` and a
`resume` repair by themselves what can be undone and was left by a process
that is proven to have ended. What only its age speaks for (left by another
machine, or without a note of its process) is repaired when you ask for it
with `/gvidanto:doctor --fix`. A repair moves a leftover into the
quarantine, adds the line that keeps `.gvidanto/` out of Git, or rolls a
cut-off installation of the fallback back. The last one restores the files
of that installation under `.claude/`, also when you committed them; a file
you changed since stops it. With `--fix` it can also make the list of runs
again (below). A repair deletes nothing, changes no other
file of your project, no setting, no branch and no run, and writes a line
with the way back into `.gvidanto/repairs.jsonl` (for the lock of the
settings: `repairs.jsonl` in the settings directory). You may delete
`.gvidanto/quarantine/` when you do not need it.

**Records that were damaged, lost or put back** (D-186). Every command names
the file, says that nothing was changed, and says what to do:

- `gvidanto.json`, the list of the runs of this checkout, is missing,
  damaged or older than the runs. When it names no active run but there is
  one you did not close, no command goes on and no other run is started
  (`RUN_UNLISTED`). `/gvidanto:doctor --fix` moves the old list aside and
  makes it again when the records prove which run is open. It does not guess:
  with two open runs, a damaged state or a journal that may have lost your
  order to close the run, it only says so. Put a good copy of the file back
  then, or move the directory of a run you closed out of
  `.gvidanto/projects/`. On a service branch, put the file back with a commit.
- `state.json` cannot be read, or is older than the journal beside it
  (`STATE_BEHIND`): somebody put a backup back, and what was accepted since
  would be done twice. Put the newest state back. Without one, a run in this
  checkout can only be closed; its branches and pull requests stay, so look at
  them before you start the task again.
- `events.jsonl` has lines that cannot be read. The run goes on from its
  state, `status` and the doctor name the damage, and it is kept as it is. The
  stop after three refused results in a row holds all the same.
- A copy `PLAN.manual-<time>.md` beside a view is what somebody wrote into it.
  When the save before was cut off and the records do not say what it left,
  the journal calls it `view_preserved`: it may be an older view of the
  module instead.

## Isolation between tasks

- One active run per project. A second `start` never continues the active run
  (D-113): when the request matches it (real or simulated, plan only or
  implementation) it shows the run and changes nothing, and when it does not
  match it is refused with `RUN_CONFLICT`. So a `--simulate` or `--plan-only`
  request never pushes, opens a pull request or merges on behalf of a real run.
  To continue the run, use `/gvidanto:resume`: a real run then acts with the
  rights it was given. To start something new, close the active run with
  `/gvidanto:start` and say in your own words that it is to be closed; the
  Manager then runs `archive`. Closing deletes nothing. It takes effect at
  once, also while another session works on the run: nothing new is pushed,
  opened or merged. A write that was already sent cannot be called back; the
  records of the closed run say what became of it, or that it is not known.
- Each task says itself where it is kept (D-115). A checkout that holds the
  runs of a service branch takes a new task only with `--store-branch`, and
  refuses a local one, a simulation included, before writing anything: start
  that one in a separate clone.
- Decisions, rights and appointed reviewers of a finished or archived task are
  history: a new task inherits none of them (R-SCOPE-1).
- Every phase works in a work tree of its own, on a branch of its own; your
  checkout stays as it was.
- Every review round and every expert action is a new agent with only the
  brief the module wrote. Agents never see each other's conversations.
- A pull request that is not the run's own (another author, a fork, another
  branch) never moves a phase on (D-061).

## Waiting states and wake-ups

`/gvidanto:status` (read-only) always says what the run waits for, since when,
what was observed last, what comes next, and whether anything will wake it up.

| State | What it means | What continues it |
| --- | --- | --- |
| An agent is working | An agent action was issued and its result is expected | The Manager hands in the result |
| `IDLE` | The result of an issued agent action is overdue | `/gvidanto:resume` issues the same action again |
| `NEEDS_OWNER` | A question, a plan to show, or a stop that needs your decision | Your answer in a real message |
| `WAIT_LIMIT` | A Claude usage limit was recorded for the whole run, or no model of the run's policy can be used for the next step | `/gvidanto:resume` at any time, unless only models that need paid credits are left; a wake-up you agreed to, once the limit is over as recorded, when the run recovers automatically ("Models, usage limits and recovery") |
| `WAIT_CHECKS` | Checks of the pull request, or of the merge commit on the target branch, have not finished, or a required check has not reported | `/gvidanto:resume`, or a wake-up you agreed to; after 24 hours you decide |
| `WAIT_EXTERNAL_REVIEW` | A rule of the target branch asks for a person's approval on GitHub, or a reviewer requested changes there | `/gvidanto:resume`, or a wake-up you agreed to; after 7 days you decide |
| `NO_WAKEUP` | A stop that waits for another outside fact: GitHub did not answer, unknown costs, an unknown merge state | `/gvidanto:resume`, or a wake-up you agreed to |
| `PAUSED` | You paused the run | Only `/gvidanto:resume` |
| `DONE` | The run is finished | Nothing; disable the wake-ups you created |

Four situations are easily taken for each other, and the status and the
reports keep them apart: **paused** (you asked for it), **stopped** (you ended
a phase without a merge), **blocked** (the run cannot go on until something
is done or changes) and **failed** (what was merged does not pass on the
target branch). While checks run or a review on GitHub is missing, the one who
acts next is named as such, and not as you.

Times are shown with their date and their offset from UTC, in the zone you
gave at the start (`--timezone Europe/Berlin`), else as `reports.timezone`
says, else in the zone of the computer, else in UTC. Windows has no zone data
for Python without an extra package: a name it does not know falls back to
the zone of the computer, and the first answer of the run says so. The files of a run are always written in UTC, but
for a history whose run has a named zone.

A time is shown only when a process really runs or a time was recorded.
Otherwise the status says plainly that nothing will wake the run, and gives
the command to continue it (R-CMD-8).

**Waits outside the run.** When the merge gate finds only checks that still
run, or a review that only a person on GitHub can give, the run does not stop
with a refusal: it waits (`WAIT_CHECKS`, `WAIT_EXTERNAL_REVIEW`). The status
then shows, from the saved state alone:

- the last observation, with the reason code of the gate (`ci_pending`,
  `ci_required_missing`, `approval_required`, `changes_requested`). GitHub
  itself reports "blocked" while a required check or a required review is
  missing; beside one of these codes `github_blocked` is part of the same
  wait. Alone, with no check and no review the gate could read as missing,
  the gate looks once more after ten seconds (a check may have passed while
  the gate waited for it, and GitHub may clear the state a moment late); when
  it is still "blocked" alone, it is a refusal you decide about: nobody knows
  what to wait for;
- who acts next: the checks of the repository, or a reviewer on GitHub. An
  approval is given on GitHub, never in the conversation;
- the action: nothing is to be decided, and the gate reads every fact again;
- the deadline: 24 hours for checks and 7 days for a review, counted from the
  first look and kept however often the facts are read again, in whatever
  session;
- what reads the facts again: `/gvidanto:resume`, and a wake-up when you
  agreed to wake-ups. Gvidanto itself watches nothing. In manual operation the
  status says that nothing watches the run.

Past the deadline the wait becomes a stop for you ("a wait outside the run
reached its deadline"), with what was seen last. A wake-up leaves that stop
alone; your `/gvidanto:resume` reads the facts again and, when nothing
changed, starts a new wait. While GitHub does not answer what a running wait
is about (the pull request and the rules of the branch; the results for a
wait for checks, the reviews for a wait for a review), the wait is neither
ended nor started anew: the stop says that the service did not answer, with
the time GitHub asks to stay away when it names one, and the wait keeps its
deadline.

These waits are not the other three ways a run stands still. A **refusal** of
the gate (a failed check, a moved branch) is a stop that names what to fix
and waits for you; a gate that lacks nothing but your right to merge is a
stop of its own, with the two ways on ("The permission model"). A **pause** is your own instruction and
ends only with `/gvidanto:resume`; a paused run keeps its wait and its
deadline. A **usage limit** is a record, made by you, by the Manager or by a
hook of the plugin; a wake-up ends it only for a run that recovers
automatically, inside your agreement to wake-ups, and never while the run is
paused. A run saved by an earlier version at "the merge gate cannot decide
yet" is read again as before and then recorded as one of the waits above.

**The usage limit.** The module cannot see your Claude usage. A limit
reaches it as a record: the Manager records what the host reports about one
model, a hook of the plugin records a turn that ended with a rate-limit
error, and you can record one yourself, optionally with the reset time in
UTC:

```
python "<plugin>/scripts/gvidanto.py" limit --repo "<project>" --until 2030-01-31T18:00:00Z
```

A limit of one model only moves the run to the next model of its policy; a
limit that covers every model, or whose reach is not known, makes the run
wait. The record of the whole run also ends the lease of the session that
was stopped, which cannot give it back itself. `/gvidanto:resume` continues
at any time, in that session or in a new one: the action that was out is
issued again. Once another session has taken the run over, whatever the
stopped one still hands in is refused. A wake-up ends a recorded limit only
for a run that recovers automatically and whose owner agreed to wake-ups,
once the limit may be tried again as recorded, a bounded number of times;
for every other run, and for a run started with an earlier version, only
`resume` continues it. The next section has the rules.

Gvidanto never switches to a paid API or to paid usage credits and does not
count on one last model call; a sudden stop is continued from the last save.
Whether paid usage credits are turned on for your account is a setting of
your Claude account that the plugin cannot see. Claude Code's
`/usage-credits` opens Settings > Usage on claude.ai (in a team or
enterprise organisation, the administrator's usage settings): check it
there, and switch it off before you leave a run unattended if your account
would otherwise go on at a cost without asking.

**Scheduled wake-ups.** Nothing in the module watches a run by itself. For
long waits you can create one standard Claude Code scheduled task from the
template [templates/scheduled-task.md](../templates/scheduled-task.md): it
starts on pull-request events where your plan offers them and checks once an
hour as a fallback, and its fixed prompt only invokes `/gvidanto:continue`.
Claude Code documents scheduled tasks under
[routines](https://code.claude.com/docs/en/routines). A task runs on the one
model you pin for it; the template says how to choose it. Gvidanto never
creates, changes or deletes a scheduled task (D-077).

**Manual operation or wake-ups: your decision at the start.** With the other
rights, every run that can execute asks whether a scheduled or background
session may continue it (`G-background`, D-098):

- **Refuse** for manual operation. The run continues only when you type
  `/gvidanto:resume`; a wake-up changes nothing and says that you chose manual
  operation. No scheduled task is needed.
- **Grant** to agree to wake-ups. The agreement is recorded with its scope
  (this run, this repository, this target branch) and its end: the time you
  name in your answer, or 7 days after it when you name none. After the end a
  wake-up continues nothing and says so; you continue with
  `/gvidanto:resume`. A run under way takes no new agreement: the next run
  asks again.

To switch wake-ups off, disable the scheduled task you created; that is the
only switch, because Gvidanto cannot see the task. `/gvidanto:pause` keeps a
wake-up from continuing the run at once, until you type `/gvidanto:resume`.

An agreement is not a schedule. The status line `Wake-ups:` shows what you
decided and, apart from it, how many wake-ups really continued the run and
when the last one did. "None was observed yet" means exactly that: nothing
shows that a scheduled task exists or works. Only a wake-up that changed the
run is counted; one that found nothing to do, or was refused, is not. A run
started with an earlier version of the plugin has no recorded decision: it is
continued by a wake-up as before, and its count starts when the plugin was
updated. Disable the task when the run ends; the status of a finished run
reminds you.

**Where a wake-up can find the run.** A scheduled task of Claude Code on the
web starts in a fresh cloud checkout of the repository. It finds only a run
kept on a service branch (`/gvidanto:start --store-branch`, in a cloud
session with `--store-deploy-unknown`, see "Claude Code on the web"); a run
in the local store lives in the `.gvidanto/` folder of your own checkout,
which the cloud never sees, so such a wake-up only reports that there is no
run. Continue a local-store run locally: `/gvidanto:resume` in a session on
the machine that holds it, or a local scheduled task of Claude Code that
opens a session in that same checkout, where your Claude Code offers one.

**Waiting on your own machine.** A local wake-up runs only while the machine
is awake and Claude Code can start: a sleeping or shut-down machine wakes
nothing, and a wake-up that was missed is not repeated, so the run simply
waits until the next wake-up or until you type `/gvidanto:resume`. A session
you leave open in the background (where your Claude Code offers background
sessions) goes on only while it runs and stops with the machine. Nothing is
lost either way: the state is saved after every step (R-WAIT-5).

**The end of the agreement.** Whether wake-ups are agreed, and until when, is
read when a wake-up begins. A session that a wake-up started before that end
finishes the steps it has begun, also when the end passes meanwhile; no new
wake-up continues the run after it.

**The continuation handler.** `/gvidanto:continue` goes on only with a run you
already started and permitted in this repository: active, of this repository,
in execution, with wake-ups agreed and the agreement still in force, not
paused, not at a usage limit that may not be ended yet ("Automatic
recovery" in the next section), not held by another session, not driven by
a session on a model the run does not list, and with the
module of the installed plugin. Otherwise it changes nothing and
says why; the command then ends with an error code, so a session may show it
as failed although the refusal is the correct result. It never starts a run,
never changes a right, answers no question,
and never takes the text of the event that woke it (D-076). `/gvidanto:start`,
`/gvidanto:pause`, `/gvidanto:resume` and `/gvidanto:config` run only when you
type them, so a wake-up cannot start, pause or resume a run or change a
setting (D-082, D-121). Besides `continue`, `submit` and `step`, the skill
approves `model-report`, with which the Manager reports that the host refused
the model of the agent action that is out. It does not approve `limit`.

## Models, usage limits and recovery

Everything in this section works without configuration; the defaults are in
the first table. Nothing of it was run against a real usage limit: the
evidence is simulated ([VERIFICATION.md](VERIFICATION.md), sections 12 and
13).

**What the module can and cannot do.** Claude Code names model families by
alias: `fable`, `opus`, `sonnet`, `haiku`
([model configuration](https://code.claude.com/docs/en/model-config)). The
control module is a Python program: it calls no model, and it cannot select
or verify the model of any session. It does three things:

- it names, in every action for an agent, the alias the Manager passes to the
  agent tool for that subagent;
- it records what the Manager or a hook of the plugin reports: which model
  was used, that a limit was reached;
- it decides the next step from those records alone.

The policies of your account and organisation always apply. Claude Code
documents that a subagent model an organisation does not allow runs on a
fallback of the host; the module cannot see that. Nothing here reads or
changes billing.

| What | Default | Setting |
| --- | --- | --- |
| Planner, Expert | `fable`, `opus`, `sonnet` | `roles.planner`, `roles.expert` |
| Implementer | `opus`, `fable`, `sonnet` | `roles.implementer` |
| Reviewer | By the risk of the change (the next section); without that `fable`, `opus`, `sonnet` | `review.*`, `roles.reviewer` |
| Manager, as a preference only | `opus`, `sonnet`, `fable` | `roles.manager` |
| `haiku` | Only when you name it | |
| Back to the preferred model after a recorded reset | on | `models.return_preferred` |
| Recovery after a usage limit | automatic, inside the agreement to wake-ups | `recovery.auto` |
| A limit with a recorded reset time is tried again | 2 minutes after it | `recovery.reset_margin_minutes` (0 to 60) |
| A limit without one is tried again | after 30, 60, 90 and 130 minutes in turn, then every 5 hours, for at most 7 days | `recovery.intervals`, `recovery.long_interval_minutes`, `recovery.max_wait_days` |

**The policy of a run.** A run takes its model policy when it starts and
keeps it to its end; a later change of the settings is for the next run.
There are three modes:

- *automatic* (the default): every role has its built-in order (the table
  above). `haiku` is never selected unless you name it;
- *custom*: your own order (`--models opus,sonnet` at the start, or the
  setting `models.priority`) for every role you gave no list of its own;
- *strict*: one model and never another (`--strict-model opus`, or
  `models.strict`). See "Strict mode" below.

A role (`planner`, `implementer`, `reviewer`, `expert`) may have a list of
its own (`roles.<role>`); without one it uses its built-in order, or in the
mode *custom* the order of the run. A role with a list uses nothing outside
it. A strict policy overrides every
role list. `/gvidanto:status` shows the policy, the models passed over and
what the run knows about the Manager's model.

**What the Manager is told.** Every action for an agent names the model to
use (`inputs.model`), the models the module would fall back to, and one
ready command for each thing that can go wrong with a model. The Manager's
instructions are fixed:

- pass the named model as the `model` parameter of the agent tool, and never
  pick a model itself;
- when the host refuses that model for the account or organisation, or says
  that its usage limit is reached: run the command the action names for that
  case (`model-report`) and follow the answer, which names the next model or says that the
  run waits;
- never accept a prompt to enable or spend paid usage credits;
- hand the result in with `--model ALIAS` when it can tell which model the
  subagent ran on, and without it otherwise; never guess.

The guide the module prints with every action says where an option may be
added to a command, and the skills refer to it: for a run with a policy,
`--manager-model` on the commands the Manager runs; for the result of an
agent action that named a model, `--model` as well. Nothing else is added
to a command the guide names.

**A report is bound to what was handed out.** `model-report` is the one record
about a model a session makes without you, also a session a wake-up started.
The module takes it only when all of this fits, checked on the state it saves
against: the session holds the lease of the run; the run stands at the revision
the action was issued at; it waits for exactly that agent action and is neither
paused nor at a limit; and the model is the one that action was issued with. A
report of another session, a second or late copy of one, and a report about
any other model are refused and change nothing. When the run was only saved in
between, as by a session start that a hook noted, or the lease of the session
ran out, the guide has the Manager ask for the step once more and report with
the command of that answer. What the report says about the
host is the Manager's word and is not verified; a reset time is added only
when the host's message states one. `limit` is a separate command, yours: it
can be recorded from any session or terminal, and no skill pre-approves it. A
limit of the whole run ends the lease of whoever holds it (D-095);
`limit --model`
ends it only when the role that acts next is left without a model, because the
run then waits. From a session that does not hold the run it only records and
shows the status: it starts no agent and performs no step. A model reported as
`paid` stays passed over for the whole run (D-123): when that was wrong, close
the run and start a new one.

**The Manager's own model** is the model of your session. The module cannot
switch it. The skills pass what the host states about it
(`--manager-model`), and a hook of the plugin may see it when a session
starts. When it is not the model the run prefers for the Manager (`opus` by
default), you are told once, and the run continues; you can switch with `/model` in an
interactive session. `roles.manager` only changes which model that notice
and the check of a wake-up compare against: it switches nothing.

**Reported, seen by a hook, never verified.**

| Fact | Where it comes from | How the status and the report name it |
| --- | --- | --- |
| The model named for an agent | The module, from the policy | The policy and the switches (`fallback`, `returned`) |
| The model an agent ran on | The Manager, with `submit --model` | reported |
| The Manager's model | The skill, with `--manager-model`, or the `SessionStart` hook | "reported by the session" or "seen by a hook"; a hook's observation of the same session outranks the report, until you type `/gvidanto:resume` and the session states its model anew |
| A usage limit | You, with `limit`; the Manager for the model of an agent action, with `model-report`; or the `StopFailure` hook | recorded by the owner's side, or by a hook |

None of these is a verified fact about what the host ran. A recorded reset
time is when Gvidanto tries again, never proof that the limit is over.

**The three scopes of a limit.** A limit is recorded with what it covers:

| Scope | Recorded by | What happens |
| --- | --- | --- |
| One model | The Manager, with the `model-report` command an action names, or you, with `limit --model ALIAS` | Only that model is passed over. The run goes on with the next model of its policy, and waits (`WAIT_LIMIT`) only when the role that acts next has no model left; a step that needs no model goes on |
| Every model of the account ("shared") | `limit --shared` | The whole run waits |
| Not known | `limit` alone, or the hook after a turn that ended with a rate-limit error | The whole run waits: a refused request does not say which quota was used up |

```
python "<plugin>/scripts/gvidanto.py" limit --repo "<project>" --model fable --until 2030-01-31T18:00:00Z
python "<plugin>/scripts/gvidanto.py" limit --repo "<project>" --shared --until 2030-01-31T18:00:00Z
python "<plugin>/scripts/gvidanto.py" limit --repo "<project>"
```

`--until` is the reset time with its time zone, when the host names one:
`2030-01-31T18:00:00Z`, `2030-1-31T19:00+01:00` and `2030-01-31 18:00 UTC`
are the same moment, and it is stored as the first of them. A time without a
zone is refused, because a guess could be wrong by hours. Leave it out when
it is unknown. With `--model`, `--reason` says why the model is passed
over: `limit` (its usage limit, the default), `unavailable` (not offered to
this account, organisation or host) or `paid` (usable only on paid usage
credits). A record of the whole run also ends the lease of the session that
was stopped, which cannot give it back itself (D-095). The result of the
action that was out when a limit or a model was recorded is still accepted
once.

**Return to the preferred model.** A model passed over for its usage limit
is used again 2 minutes after its recorded reset time; without a recorded
time, after the waiting times below, for as long as they last when it is
recorded as limited again each time. A result of that model that the run
accepts ends its row: the next limit of the same model starts at the first
waiting time again. A result of another model does not. With `models.return_preferred off` a role does
not move back up its order: a model that was passed over stays so while the
role still has a model that was never passed over. Only when none of those
is left are the models whose limit is over as recorded used again, so that a
role is not left without any model; a wait for models can therefore end by a
wake-up in this mode too. `/gvidanto:resume` clears the records at any time.

A switch is written to the journal (`model_switched`, as `fallback` or
`returned`) when the next action of the role is issued with the other model,
not when the limit of a model is recorded. The action that was out keeps
the model it was issued with, so the result that still comes for it is
recorded with what it was asked to run on (`model_used`, `requested`).

**Paid and unavailable models.** A model recorded as `unavailable` or `paid`
never comes back by itself. `/gvidanto:resume` clears the records for a
limit and for `unavailable`, so those models are tried again; a model
recorded as `paid` stays passed over for the whole run. That record is
final: a later record of the same model as limited or unavailable changes
nothing, a reset time or a waiting time never applies to it, and `resume` does
not clear it. The other way round, a model first recorded as limited or
unavailable and later as `paid` becomes `paid` and stays so. Gvidanto never
enables or spends paid usage credits and never switches to API credentials.

**Strict mode never downgrades.** With a strict policy no fallback is named
for any agent; when the strict model cannot be used, the run waits. A
Manager session whose model is known and is another one is refused: a new
run is not started, `/gvidanto:resume` and every later command of the run
answer with what to do (switch the session with `/model` and type `/gvidanto:resume`, or start a run
with another policy), and a wake-up continues nothing. The model stated with
your `/gvidanto:resume` replaces what a hook saw earlier in that session,
because a switch need not start the session again. When the session does not state its
model there, resume in a new session. A session whose
model is not known is not refused: the module cannot verify it, and the
status says that the Manager's model is not known and cannot be verified.

The model options of `/gvidanto:start` belong to a new run. A `start` in a
project that already holds a run never continues or changes that run
(D-113), whatever options it carries: the policy of a run is the one it
took when it started.

**When a limit is tried again.** The module cannot see a limit or its end:
it only decides from which moment the run may be tried again.

| What is recorded | Tried again |
| --- | --- |
| A reset time | 2 minutes after it (`recovery.reset_margin_minutes`) |
| No reset time | 30 minutes after the record; when the limit is recorded again without an accepted result in between, 60, then 90, then 130 minutes after that record (`recovery.intervals`), then every 5 hours (`recovery.long_interval_minutes`) |
| No reset time, and the next try would be later than 7 days after the 5-hour tries began (`recovery.max_wait_days`) | Not by itself: the run waits for you (`NEEDS_OWNER`), and `/gvidanto:resume` continues it |

These are the earliest moments, not appointments. Gvidanto creates no
schedule and watches nothing, so the try happens at the first wake-up of
your scheduled task after the moment, or when you type `/gvidanto:resume`: with an
hourly task up to an hour later. A wake-up that comes too early does nothing
and changes nothing. The agreement to wake-ups lasts 7 days unless you named
another end, counted from your answer, so it ends before the tries do unless
you name a later end; then only you continue. The status names no next try
that would come after it. A limit that covers every model or whose reach is not
known, and the limit of one model, count their tries apart. The count, its
beginning and the settings are stored with the run: a restart or another
session finds the same moments. A reset time you record starts a new row. For
one model only the time counts in which the run itself waited at a limit:
while it works on with another model the days stand still, and only the
number of tries (37 with the defaults) ends the row. Reset times the Manager
reports again and again without a result in between are bounded the same
way; each is waited for however far away it is, and from the third in a row
on the days count. When a model is given up, the journal says so and
`/gvidanto:resume` brings it back.

Settings of an earlier version keep their meaning: when you set
`recovery.max_attempts` or `recovery.cooldown_minutes`, an unknown reset is
tried after that one waiting time, that many times in a row, as before
0.5.0. `recovery.intervals`, `recovery.long_interval_minutes` or
`recovery.max_wait_days` in the same or a higher layer (user, project, the
run) comes first. A run that was started before 0.5.0 goes on with the rule
it was started with.

**Automatic recovery.** A wake-up you agreed to (`/gvidanto:continue`, from
the scheduled task you created) ends a recorded usage limit only when all of
this holds:

- the run was started with version 0.3.0 or later, so it has a model policy;
- the run is being carried out: while it is still prepared with you (survey,
  questions, plan), a wake-up continues nothing, and after a limit there you
  type `/gvidanto:resume`;
- recovery is automatic for the run (`recovery.auto`, the default; off with
  `--recovery manual` or the setting);
- your agreement to wake-ups is recorded and still in force ("Manual
  operation or wake-ups" in the section before);
- the run is not paused, and behind the limit it does not wait for a
  decision of yours;
- no other session holds the run;
- the session of the wake-up is not known to run on a model outside the
  run's order for the Manager (for a strict run: on another model than the strict one);
- the limit may be tried again as the table above says, and a model of the
  role that acts next can be used, or used again;
- the tries are not used up.

Otherwise the wake-up changes nothing and says exactly why. Each automatic
recovery counts as one attempt; a result the run accepts afterwards starts
the count again. When the tries are used up without an accepted result,
that is journalled once (`recovery_exhausted`), the run waits for you, and
only `/gvidanto:resume` continues. A refused wake-up writes nothing: it
leaves the run byte for byte as it was (in a run with the earlier rule it
writes that one entry). Two wake-ups at the same moment recover the run
once: the second one finds it changed or held and does nothing.
`/gvidanto:resume` works at any time, whatever the limit says (only a wait for
models that all need paid credits stays, see above), and resets
the count.

The question about wake-ups at the start says all this in a sentence, so
that the agreement covers it: there is no second question, and no default is
read as a permission. Without the agreement nothing recovers by itself. A
run started with an earlier version behaves exactly as before: no model is
named, and a wake-up never ends its limit.

**A session that goes on by itself (native continuation).** Claude Code
documents that an interactive session signed in with a claude.ai
subscription waits in the open session and continues the task after the
limit resets, by default
([interactive mode](https://code.claude.com/docs/en/interactive-mode)). When
the plugin's hook recorded the limit for exactly that session and the same
session calls the module again, its model evidently answers: the module ends
that limit when all of this holds: recovery is automatic for the run
(`recovery.auto`), the limit was recorded by the hook for exactly this
session, the run is not paused, the tries are not used up, a model of the role that acts next can be
used, and you did not refuse wake-ups at the start. A refusal is manual operation, and in manual operation nothing
recovers by itself, this path included. No wake-up is involved, so the
agreement does not have to be granted or still in force: a run whose
agreement has ended, or that was never asked, goes on this way. It counts
as one automatic attempt, and no other session can use it.

**A limit does not hide what you have to decide.** When a limit is recorded
while the run waits for your answers or your decision, the status says
`NEEDS_OWNER`, names that decision first and the limit beside it. The end of
the limit does not help there, so no time of a next try is shown and a
wake-up answers that the run waits for you. Answers to questions that were
already shown are still taken once; otherwise type `/gvidanto:resume` first,
then answer.

**A session that ended without a word.** While an agent is at work its
session holds the run for up to two hours. When that session dies (a crash, a
closed terminal), nothing on disk shows it, so the module does not guess: the
status and every refused command name the session and the time until which it
holds the run. It can go on by itself; at that time the run is free for
`/gvidanto:resume` or a wake-up. When it stopped at a usage limit that no hook
recorded or noted, your record of that limit (`limit`, above) gives the run free at
once. What the old session still hands in after another one took the run is
refused.

**A pause survives everything.** `/gvidanto:pause` is your instruction. A
paused run is not continued by a wake-up, by a hook or by a session going on
by itself, before or after a reset; a limit and a pause recorded in either
order both stay until you type `/gvidanto:resume`.

**What a wake-up can never do.** It never starts a run, never changes or
adds a right, never ends a pause, never answers a question or a stop of
yours, never uses a model outside the policy of the run, never spends paid
usage, never changes a setting, and never takes the text of the event that
woke it.

### Recovery logs

If Claude stops at a limit, look in `recovery/` under the Gvidanto settings
directory on that machine. On Linux this is usually `~/.config/gvidanto/recovery/`,
on macOS `~/Library/Application Support/gvidanto/recovery/` and on Windows
`%APPDATA%\gvidanto\recovery\`. The same overrides as for settings apply.
Save the files before the cloud machine disappears. No setting needs to be enabled.

1. Group the JSON files by their checkout prefix. Compare the `run` digest,
   version, UTC times and revisions with the latest `start`, `step` or
   `submit` result. Each file holds the latest observation of its kind.
   An older run may still have entries under the same prefix.
2. Check `stop-failure` for `kind`, `outcome` and the lease at the time of
   the check. For example, `rate_limit` with `expired` and `ignored` means
   the event reached the plugin after the lease ended. `lost` with `ignored`
   means that the lease the hook saw when it first read the run was not the
   session's any more when it wanted to write: a limit you recorded, the end
   of the lease or another session came in between, and nothing was written.
   That is said for a limit, for another error and for a session start, and
   also when the same session holds the run again under a later lease; the
   generation in the file is the one the event was about. `held` with
   `ignored` or `error` says that the lease was not the reason: the run only
   moved, its store was busy, or there was nothing for this hook to record.
   A later ignored
   event has a separate file so it cannot erase a recorded limit.
3. Compare `session-start` with `native`, `continue` (wake-up) and
   `resume` (owner command). A session start alone proves no progress.
   A `native` result of `recovered` follows the save that ended the limit.
   Its counters and lease describe the state **before** the save. Check
   the run journal and the next action for actual progress.

A missing entry is inconclusive. A different session, a hook that never
ran or could not identify the run, a failed write or a new machine can
all leave no trace. Gvidanto cannot wake a stopped host on its own.
See [privacy](PRIVACY.md#local-recovery-diagnostics) for the fields and retention.

### The hooks

The plugin ships two hooks ([hooks](https://code.claude.com/docs/en/hooks)
in the Claude Code documentation), declared in `hooks/hooks.json`. Each
runs `python3 "<plugin>/scripts/gvidanto.py" hook <event>`:

| Event of the host | What the hook does |
| --- | --- |
| `StopFailure` (a turn ended with an API error) | For the error kind `rate_limit`: records a usage limit of unknown scope for the run. For any other kind: writes only the kind into the journal; it is no usage limit and changes nothing else |
| `SessionStart` | Keeps the family of the session's model (`fable`, `opus`, `sonnet`, `haiku` or "other") for the status; not for a run on a service branch |

Claude Code runs a plugin's hooks for every session, so a hook changes no run
unless all of this fits: the event names a session and a directory inside a
project with a run, that run is active and has a model policy, and its lease
is in force and held by exactly the session of the event. An event counts
for the lease the hook saw when it first read the run: this run, this
session and this generation of the lease. A limit is saved only on a state
on which that lease stands, and after another save in between the hook reads
the run again and tries once more; the family of a model is saved on the
state that was read or not at all. For the note of another
error the run is read again just before, and the lease is compared once more
inside the lock of the store when the line is added. After a limit you
recorded, the end of the lease or another session in between, nothing is
written and the hook answers `ignored`, also when the same session holds the
run again by then, under a later lease. The note of another error is not
waited for: while another writer holds the lock of the store it is dropped,
and the recovery log says `error`. A hook of another session, of a
session whose lease ended or was taken over, or of another project changes
nothing in the run. See the recovery logs above for expired leases. An event the host marks as coming from a subagent or an in-process
teammate (a non-empty `agent_id` or `teammate_name`) is ignored before
anything of a run is read: such an agent shares the Manager's session
identifier, and its failed turn or its start is not the Manager's.
`agent_type` alone is no such mark, because Claude Code documents that a
main session started with `--agent` carries it too. Of the event only the
session, the directory, these two marks, the kind of the error and the
family of the model are used; no text of the host and no identifier other
than the session's is stored
(the [privacy page](PRIVACY.md#the-hooks) lists what is discarded). A hook
never starts a run, grants nothing and ends no pause, and the command always
ends with exit code 0, so a hook can never break a session. With `--json`
the command says what it did: `stop-failure` answers `limit_recorded`,
`limit_noted` (it could not be saved and is kept as a note),
`limit_not_recorded` (not even the note could be written),
`interruption_recorded` or `ignored`, `session-start` answers
`manager_recorded`, `unchanged` or `ignored`.

**A run kept on a service branch.** Whether the session holds the run is read
first from the copy in the checkout, without contacting the remote and without
changing a file. A session that does not hold it, an event of an agent, an
error that is no rate limit and every session start end there. Only a rate
limit of the session that holds the run goes on: the branch is fetched, the
lease is checked again on what it holds, and the limit is saved and pushed.
When the branch moves in between, or another command holds the store, the
hook tries again for up to 30 seconds. When another session holds the run on
the branch by then, nothing is recorded. When the remote does not answer, the
report stays as a note in this checkout (next paragraph); another checkout
cannot see it. Then, and wherever the host fires no
hook, the way back is the same as without hooks: the lease ends by itself (up
to two hours after an agent action was issued), and an agreed wake-up or
`/gvidanto:resume` issues the same action again; or record the limit
yourself with `limit`, which ends the lease at once.

**A late event cannot be told from a fresh one.** The host's hook input
carries no time and no generation of its own. Claude Code documents a
`prompt_id`, the identifier of the user prompt being processed, absent
until the first user input; it does not state whether that identifier is
stable across a retry, a second delivery or a session that goes on after a
limit, and one prompt can meet more than one real limit. So it cannot
safely identify a generation, and the module reads it nowhere. Whether the
host ever delivers an event late or twice is not stated in its
documentation either. What the module checks is the
run, that the lease is in force, and that its owner is exactly the session
of the event, on the very state it saves against (the revision is checked).
When somebody else saves in between, for example your pause, or holds the
store, the hook waits and records the limit on what stands then, as long as
the session still holds the same lease of the same run. When it cannot within
30 seconds, or is ended in the middle, a note of it stays in
`.gvidanto/run/`: the status says so, and the next command of another session
(`/gvidanto:resume`, or a wake-up) records it with the time of the note,
which gives the run free. A
command of the session itself drops the note, because it goes on. An event of a session that lost the lease - it expired, or another session
took the run over, which moves the generation of the lease - is ignored. A
late `StopFailure` of the session that still holds the lease is therefore
recorded as a limit of unknown reach, like a fresh one. That session ends
the record itself at its next call of the module (counted as an automatic
attempt, inside the same bound), or a wake-up or
`/gvidanto:resume` does (`tests/test_hooks.py`; no host event was observed).

**A limit that stops only a subagent is not recorded by a hook.** That
follows from the rule about marked events. The Manager reports it with the
`model-report` command its action names, or the action is issued again
when its result is overdue. Whether the host runs `StopFailure` inside a
subagent at all is not stated in its documentation.

Where there are no hooks:

- **The fallback installation** has none: Claude Code loads a plugin's
  hooks, not a copy inside the project, so no `hooks/` directory is copied,
  and `/gvidanto-doctor` reports the row `recovery.hooks` as `UNSUPPORTED`
  there.
- **Where `python3` is not on `PATH`** (the skills then use `python` or
  `py -3`, a hook has only the one command), the hook fails and the host
  ignores it.

Without a hook nothing is lost but the automatic record: the Manager reports
what the host says about the model of an agent, and you can record a limit
with `limit`.
A session that simply stops leaves the run where it was saved; its lease
ends by itself, and `/gvidanto:resume` or an agreed wake-up issues the same
action again.

### Recovery by hand, by host

Where the switch cannot be automatic, this is what you do. None of these
paths was run live for this version.

| Where the run is driven | What is automatic | What is yours |
| --- | --- | --- |
| An interactive session (terminal or desktop application) | The model of each subagent, by the policy. The record of a limit by the hook, and the session going on at the reset where the host continues it | The Manager's own model: switch it with `/model <alias>`, then `/gvidanto:resume`. After a limit that nothing recovers: `/gvidanto:resume` |
| A background session on your machine | The same, while the machine is awake and the session runs | The same; a machine that sleeps or shuts down continues nothing |
| A cloud session (Claude Code on the web) | The model of each subagent, as far as the host accepts the alias | Give the model choice with `/gvidanto:start`, because settings saved on a device are not there. When the session stops at a limit, a new session and `/gvidanto:resume`, or a scheduled task |
| A scheduled task in the cloud | A wake-up ends an eligible limit of a run on a service branch | You create the task and pin its one model. A task is not a fallback chain: while its pinned model is at its own limit, no wake-up of that task works. Pin a model of the run's order for the Manager (a wake-up on another one is refused; a strict run needs the strict model), and change the task's model yourself when needed |
| A local scheduled task | The same for a run in that checkout, while the machine is awake | The same. A run in the local store is invisible to a cloud task |

## Reviews: who reviews, how often, and what blocks

New in version 0.4.0, on by default, and simulated so far: no live run used
it ([VERIFICATION.md](VERIFICATION.md), section 13). A run that an earlier
version started reviews as it did.

**The risk of a change.** When a review round begins, the module reads the
whole change between the base and the head from Git: the changed files,
their modes and the added and removed lines. Every file gets a risk, and the
change has the highest one, so a harmless file never hides a sensitive one.
Nothing an agent says and no text of the plan, the pull request or a commit
message takes part.

| Risk | What gives it |
| --- | --- |
| `simple` | Only documentation changed: Markdown and similar texts; a readme, licence or changelog without a suffix at the top or in a documentation folder; pictures there. A file that can be started is never documentation, whatever its name |
| `normal` | Any other code, tests or settings. Prose that instructs a program or an agent counts here and not as documentation: `CLAUDE.md`, `AGENTS.md`, `SKILL.md`, and files in folders such as `agents/`, `skills/`, `commands/`, `prompts/` or `templates/` |
| `complex` | More than 400 changed lines or more than 12 files, documentation not counted; a file of dependencies; the description of an interface (OpenAPI, GraphQL and similar); a build file; a link, a submodule or a file made executable; code for work in parallel |
| `sensitive` | A path or a changed line that names access, secrets or security, payments, or a deletion, migration or backup of data; lines that start programs or run text as code; a pipeline of the repository, infrastructure, a file that usually holds secrets; a change that cannot be read as text. For access and payments the functions and classes a changed line stands in count too, read from the whole file by its indentation |

A phase that was sensitive in one round stays sensitive. The rule looks at
words, so it can see a risk where there is none (the file `tokens.py` of a
text parser) and it can miss one. That is why it only chooses who
reviews and how often: **every review reads the whole change**, whatever its
risk. `/gvidanto:status` says which risk was found, from which files, and
which order follows from it.

**Which model reviews.**

| Risk | Order |
| --- | --- |
| `simple` | `sonnet`, `opus`, `fable` |
| `normal` | `opus`, `fable`, `sonnet` |
| `complex`, `sensitive` | `fable`, `opus`, `sonnet` |

With `review.prefer_different` on (the default) the author of the change
moves this order for `normal` and `complex`, and for `sensitive` when it
gets one review only. Fable and Opus count as comparable, and the one that
did not write the change comes first:

| Written by | The review of ordinary or complex code starts with |
| --- | --- |
| Opus | `fable`, then `opus`, then `sonnet` |
| Fable | `opus`, then `fable`, then `sonnet` |
| Sonnet | `fable`, then `opus`, then `sonnet` |
| Both Opus and Fable | The one of the two that did not make the latest commit |
| Not known | The order of the risk |

Sonnet is never moved ahead of the two only to get another model: when Fable
is at its limit and Opus wrote the change, a fresh Opus reviews it. The
author is every model that made a commit of the phase, as the Manager
reported it, or else as the module named it; the status says which of the two
it is, because a named model is an assumption. A model that is at its limit
or not offered is passed over as in the section before, and a strict run
uses its one model for every review. Whatever the model, a review is a new
agent with a new context, never the one that wrote the change.

**Where the order comes from.** The first of these that applies decides:

1. a strict model (`--strict-model`, `models.strict`);
2. your list for the Reviewer (`roles.reviewer`), used as it is for every
   risk;
3. `review.routing fixed`: the Reviewer's order for every risk, which is your
   `models.priority` when you set one, else `fable`, `opus`, `sonnet`;
4. your order for the risk (`review.simple`, `review.normal`,
   `review.complex`, `review.sensitive`);
5. your order of the run (`--models`, `models.priority`);
6. the built-in order of the risk.

The model of the author reorders only the cases 4 and 6. (The second review
of a sensitive change moves the model of the first one to the end of
whatever order applies; see below.) In your own order it
moves only Fable and Opus among the places they have, and it adds no model
you did not list. In every case the risk is still read, and a sensitive
change still gets two reviews. `/gvidanto:config` shows the order of every
risk with its origin and names a setting that has no effect beside another.

**Two reviews of a sensitive change.** With `review.second_pass` on (the
default) two new agents review the same head and base commit, one after the
other, in one round. The second one prefers another model than the first ran
on (as long as `review.prefer_different` is on); when only one can be used,
it is a fresh context of the same model. Its brief says that there is another
reviewer and that it judges alone, and never what the other one found. Both
reviews are made even when the first one asks for changes, so that one fix
gets the findings of both, named `P1-R1`, `P2-R1` and so on. A defect that
both of them name (the same place, expectation and impact) is one finding
with both opinions and the graver severity; in doubt it stays two. The exception is
a first review that could not judge the change at all (`BLOCKED`): the run
then stops for you ("When a review does not come about" below). The merge gate needs both to pass on the current head and
base; one passing review never covers a missing or a failing one.

Independence rests on new contexts and on what the briefs hold. The module
gives the two reviews different identifiers and refuses one report for both,
but it cannot see whether the Manager really launched a second agent, and
the records of the run lie in the project folder, where an agent with
reading tools could open them against its instructions.

**When a review does not come about.** A Reviewer that cannot judge the
change says what it needs (evidence, access, a tool or a decision), and the
run stops with that (`review_blocked`). Provide it and say
`/gvidanto:resume`; what you know yourself you can simply write, and the
Manager hands your words in as evidence, which the next Reviewer reads as
data. Another Reviewer, on another permitted model where there is one, then
makes the same review of the same round with new files. A Reviewer that does
not answer in time is replaced by itself, twice; after that the run stops
(`reviewer_unavailable`), and resuming asks once more. None of this, and no
usage limit, uses up a review round. A blocking finding of the Reviewer that
was replaced is not lost: the stop names it, the next Reviewer has to answer
it, and it stands (as `E1-R1`) until it is fixed or experts reject it.

**What it costs.** A sensitive round starts two reviewers instead of one, on
your plan's usage. With the defaults a phase takes at most four rounds, so at
most eight reviews, or four when the change is not sensitive; an agent whose
result was refused, or that was issued again, comes on top. The run report
counts rounds, reports and separate reviewer runs apart.
`review.second_pass off` keeps one review for a sensitive change, on the
order `review.sensitive`.

**How many rounds.** A round is complete when all its reviews are in. Two
reviews of a sensitive change are one round, and a further review of the same
commit, after a dispute for example, is a round of its own. With the
defaults:

| Step | What happens | Completed rounds |
| --- | --- | --- |
| 1 | The first review asks for changes | 1 |
| 2 | First fix, then a review that still asks for changes | 2 |
| 3 | Second fix, then a review that still asks for changes | 3 |
| 4 | A fresh Expert analyses why the fixes fail | 3 |
| 5 | The last fix with that analysis, then the last review | 4 |
| 6 | It passes: the merge gate decides. It does not: the run stops for you | |

At the ceiling the run stops with `NEEDS_OWNER`. The pull request stays open,
nothing is approved and nothing is merged. You answer `fix` for exactly one
more fix and one more review, or `stop-phase` (the section "Loop
protection"). A pause, `/gvidanto:resume`, a usage limit or a new session
does not start the count again.

The steps differ where a check fails: a fix whose checks fail is an
unsuccessful fix without a review, so the Expert can come after fewer
reviews. A finding the Implementer disputes goes to an Expert at once,
whatever the round. A finding the Expert upholds is then fixed, and that
alone is no unsuccessful fix. When the Expert rejects it and another finding
still has to be fixed, that one is fixed first and the next review gets the
Expert's evidence. When nothing else is open, the same commit is reviewed
again, which is a round, and an unsuccessful one when the review still asks
for changes.

Three settings make up the sequence: `limits.fix_rounds` (2: the unsuccessful
fixes before the Expert), `limits.after_analysis` (1: the fixes after it) and
`review.max_rounds` (4: the ceiling). When you set one of the first two and
not the ceiling, the ceiling follows them (the first review plus both
numbers, shown as `[derived]`). When you set the ceiling lower, it ends the
phase first; `/gvidanto:config` says so in a note.

**What blocks.** In a new run a finding has a severity (`critical`, `major`,
`minor`, `suggestion`) and a category, and the module refuses a report in
which they do not fit together:

| Finding | Blocks |
| --- | --- |
| `critical` or `major`, of any category | Always |
| Category `criterion` (a required criterion or a written requirement of the project is not met), `security`, `rights` or `data_loss`, of any severity | Always |
| `minor`, category `defect` | Never |
| `suggestion` (an idea) | Never |
| Category `style` | Never; it can only be a suggestion. Style that breaks a written requirement is a `criterion` |

A report that asks for changes must hold a blocking finding, and a report
that passes must hold none and no required criterion that failed or was not
checked. No setting changes this table.

**Minor findings.** In rounds 1 and 2 a minor finding goes to the
Implementer beside the blocking ones, who may fix it where that is small and
safe. It starts no round by itself: when nothing blocks, the round passes.
From round 3 on, and in a round that passes, minor findings are only reported
("Left open" in `STATUS.md` and in the run report). One of an earlier round
that the Implementer did not answer as fixed and that no later review named
(a suggestion as well) stays in that list as "not confirmed as fixed". `review.minor_rounds`
sets the last such round, and 0 only reports them. A minor finding cannot be
disputed, because nobody has to fix it. Suggestions are reported
(`review.suggestions ignore` leaves them out), style is left out
(`review.style report` shows it as suggestions).

## Settings: `/gvidanto:config`

Settings are optional. A run started with no settings file at all uses the
built-in defaults, and reading the settings never creates a file or a
directory. `/gvidanto:config` (`/gvidanto-config` in the fallback) shows
what the next run of the project would use and where each value comes from,
or changes one setting.

```
/gvidanto:config
/gvidanto:config show
/gvidanto:config diff
/gvidanto:config validate
/gvidanto:config set recovery.auto off
/gvidanto:config set models.strict opus --project
/gvidanto:config reset models.strict --project
/gvidanto:config reset --user
```

`show` prints the settings without the menu, `diff` only what differs from
the defaults, `validate` checks the files. By hand the same words follow
`config` of the launcher: `python "<plugin>/scripts/gvidanto.py" config set recovery.auto off`.

**The keys.** A setting is one key of a closed list with a value of a closed
vocabulary: model aliases, `on` or `off`, a word of a short list, or a whole
number inside fixed bounds. No setting holds a command, a path, an address,
a credential or free text, so nothing stored there can be executed or
followed.

| Key | Values | Default |
| --- | --- | --- |
| `models.mode` | `auto`, `strict`, `custom` | `auto` |
| `models.priority` | A list of `fable`, `opus`, `sonnet`, `haiku`, written `opus,sonnet`; setting it selects the mode `custom`, and every role without a list of its own then uses it | not set by you: every role has its built-in order |
| `models.strict` | One alias; setting it selects the mode `strict` | not set |
| `models.return_preferred` | `on`, `off` | `on` |
| `roles.manager` | A list of aliases. A preference only: nothing switches the model of your session | `opus,sonnet,fable` |
| `roles.planner`, `roles.expert` | A list of aliases | `fable,opus,sonnet` |
| `roles.implementer` | A list of aliases | `opus,fable,sonnet` |
| `roles.reviewer` | A list of aliases; once you set it, it is used as it is for every risk | `fable,opus,sonnet` |
| `recovery.auto` | `on`, `off` | `on` |
| `recovery.intervals` | 1 to 12 whole numbers from 15 to 1440, written `30,60,90,130`: the minutes before each next try of a limit without a reset time | `30,60,90,130` |
| `recovery.long_interval_minutes` | 15 to 1440: the minutes between the tries after those | 300 |
| `recovery.max_wait_days` | 1 to 14: after that many days of the regular tries without an accepted result you decide | 7 |
| `recovery.reset_margin_minutes` | 0 to 60: the minutes a try waits after a recorded reset time | 2 |
| `recovery.max_attempts` | 1 to 10. The rule before 0.5.0: once you set this or the next one, it takes the place of the three intervals above | not in use |
| `recovery.cooldown_minutes` | 15 to 1440. See the line above | not in use |
| `workflow.merge_method` | `auto`, `merge`, `squash`, `rebase` | `auto`: the first of squash, merge, rebase that the rules of the branch and the repository allow. A method you name is never replaced: when it is not allowed, the run stops |
| `plan.mode` | `auto`, `fixed`, `generated` | `auto` |
| `plan.review` | `on`, `off` | `on` |
| `workflow.target_checks` | `auto`, `required` | `auto` |
| `workflow.auto_update` | `on`, `off`: bring a phase up to date when the target branch moved | `on` |
| `workflow.update_method` | `rebase`, `merge`: how a phase gets the changes of the target. Not the method of the final merge | `rebase` |
| `workflow.max_updates` | 1 to 3: updates in a row before an expert looks | 3 |
| `workflow.auto_recover` | `on`, `off`: try a technical fault again without you | `on` |
| `workflow.max_recoveries` | 1 to 3: such attempts in a row for one cause | 3 |
| `limits.same_error` | 2 to 10 | 2 |
| `limits.fix_rounds` | 1 to 20: unsuccessful fixes before the Expert analyses | 2 |
| `limits.after_analysis` | 0 to 10: fixes after that analysis | 1 |
| `review.routing` | `adaptive` (the order follows the risk of the change), `fixed` (the Reviewer's order for every risk) | `adaptive` |
| `review.prefer_different` | `on`, `off`: prefer another model than the author's, and than the first of two reviews | `on` |
| `review.second_pass` | `on`, `off`: a second independent review of a sensitive change | `on` |
| `review.simple` | A list of aliases | `sonnet,opus,fable` |
| `review.normal` | A list of aliases | `opus,fable,sonnet` |
| `review.complex` | A list of aliases | `fable,opus,sonnet` |
| `review.sensitive` | A list of aliases | `fable,opus,sonnet` |
| `review.max_rounds` | 1 to 31: completed review rounds of a phase | 4; follows the two limits above when you set one of them and not this one |
| `review.minor_rounds` | 0 to 31: the last round whose minor findings go along with a fix | 2 |
| `review.suggestions` | `report`, `ignore` | `report` |
| `review.style` | `ignore`, `report` | `ignore` |
| `expert.effort` | `inherit`, `low`, `medium`, `high`, `xhigh`, `max`: a request, passed on where the host lets the Manager choose the effort of a subagent | `max` |
| `expert.specialization` | `auto`, `off`: whether an expert is told which field the change belongs to | `auto` |
| `expert.prefer_different` | `on`, `off`: another comparable model than the author's, and than the first expert's | `on` |
| `expert.max_per_dispute` | 1 or 2 experts for one finding in the same code; with 1, a critical finding or one about security, rights or lost data that the expert rejects goes to you | 2 |
| `expert.experiments` | `on`, `off`: whether an expert may ask for an experiment | `on` |
| `expert.experiment_minutes` | 1 to 15 | 15 |
| `reports.detail` | `brief`, `standard`, `detailed` | `standard` |
| `reports.model_switches` | `on`, `off` | `on` |
| `reports.recovery_time` | `on`, `off` | `on` |
| `reports.timezone` | `auto` (the zone given at the start, else the one of the computer, else UTC), `utc`, `local` | `auto` |
| `history.retention_days` | 1 to 3650: how long the history of a finished run is kept | 90 |
| `history.detail` | `standard`, `full` | `standard` |

The keys for reviews are explained in the section before. They are reached
like every other one, or through entry 7 of the menu:

```
/gvidanto:config set review.normal fable,opus
/gvidanto:config set review.second_pass off --project
/gvidanto:config set review.max_rounds 3
/gvidanto:config set review.minor_rounds 0
/gvidanto:config 7 review.style report
/gvidanto:config reset review.max_rounds
```

A combination in which one setting leaves another without effect is valid and
is named: by `set` when you make it, and by `validate` at any time. With the
limits at their defaults, for example:

```text
review.max_rounds: not set -> 3
Scope: user layer (your preference for every project)
Takes effect: next run. An active run keeps what it started with.
Note: review.max_rounds 3 ends a phase before the expert's analysis, which comes after 2 unsuccessful fixes that were reviewed: raise it to 4 or more, or lower limits.fix_rounds
```

`models.mode auto` restores the built-in order of every role. `models.mode strict` or
`custom` alone is refused with the command to use instead, because the mode
needs its models. A value is one word of letters, digits, `_` and commas; a
list has no spaces. There is no setting for a schedule: Gvidanto creates and
controls none.

**Layers and precedence.** From the lowest to the highest:

1. the built-in defaults;
2. your preferences for every project (`--user`, the default layer of `set`
   and `reset`);
3. your override for one project (`--project`);
4. the options of one run, given to `/gvidanto:start`: `--models`,
   `--strict-model`, `--recovery`, `--merge-method`, `--target-checks`,
   `--same-error`, `--fix-rounds`, `--after-analysis`. The `review.*` keys
   have no option of a run: save them for the project.

The policies of the host, of your account and of your organisation apply on
top of all of them. The model choice (`models.mode` with `models.priority`
or `models.strict`) is one unit: the highest layer that makes a choice
decides all three keys, and they are never mixed across layers.
A list saved for a role is a setting of its own: `--models` of a run replaces
the order and not that list (a strict model overrides every list). The same
holds for an order you saved for a risk (`review.normal` and the others).

**Next run only.** A run takes a snapshot of the resolved settings when it
starts. Changing a setting never changes a run under way;
`/gvidanto:pause` is what stops a run at once. While the checkout holds an
active run, the display compares it with what a new run would get: every
setting of the snapshot that differs is listed as "this run" and "next
run" (the models, the role lists, the reviews, the recovery, the merge
method, the target checks, the loop limits and the report settings), or one line says
that the run uses what a new run would get. A setting never grants a
right (push, pull request, merge, deployment, spending, unattended
execution) and never weakens a rule of the repository or of the host.

**Where the settings live.** In a private directory of your user account,
outside every project and outside the plugin, so they are never committed,
never packaged and not lost by an update of the plugin:

- the directory named by the environment variable `GVIDANTO_CONFIG_HOME`,
  when it is set (an absolute path);
- else on Windows `%APPDATA%\gvidanto`, on macOS
  `~/Library/Application Support/gvidanto`, and elsewhere
  `$XDG_CONFIG_HOME/gvidanto` or `~/.config/gvidanto`.

`config.json` there holds your preferences, `projects/<digest>.json` the
override of one project. On POSIX systems the directory is created for your
user only and the files are readable by you only. A directory inside the
project or inside the plugin is refused for writing. The files hold the
keys and values above, a revision and a time; the file of a project also
holds the identity of that project and the path of the checkout it was last
saved from. That path stays in this private file: it is not put into a run,
a report or a journal. Nothing is sent anywhere. Only the Linux
paths were exercised; the Windows and macOS branches were not run.

**Not in a cloud session.** A cloud session runs on another machine and
finds no settings of yours, so it starts from the defaults. Give the choice
with the run there: `--models`, `--strict-model` and `--recovery` of
`/gvidanto:start`. The `review.*` settings cannot be given there: the run
takes their defaults.

**The identity of a project.** A repository whose `origin` is on GitHub is
recognised by host, owner and name, so every clone of it on your machine
shares the project override. Any other Git repository is recognised by the
real path of its top level. A directory outside Git has no project layer.
The `origin` is the URL Git reports for the checkout; it is not checked
against GitHub. So any checkout under your user account that names the same
origin shares the override, whatever it really holds.

When the identity changes, the override of the old identity would no longer
apply. Where that can be seen it is never passed over in silence: if you add
or change the `origin` of a checkout from which an override was saved, the
display, `config validate` (not valid) and `/gvidanto:doctor` (`FAIL`)
report an override "saved under an earlier identity", and a start is refused
until you end it with `config reset --project` (preview, then
confirmation) and set it again. When the override was saved for a repository
on GitHub, other clones of it may use the same file: the reset then ends
only the reference of this checkout and leaves the file with its settings.
A start is also refused for a project file that names another project, for
example a copied one; it is not applied, and the reset removes it. Two cases cannot be seen and lose the override without a
message: a directory recognised by its path that was moved or renamed, and a
renamed repository that is cloned anew somewhere else. Check
`/gvidanto:config` after such a change.

**Resetting.** `reset KEY` removes one key of one layer, so that the layer
below decides it again. The three keys of the model choice are reset
together: resetting any of them removes the whole choice of that layer.
`reset` without a key, for a whole layer, first shows a preview of what
would be removed and a token; only `reset --user --confirm TOKEN` (or with
`--project`) with the token of that preview removes the file, and a layer
that changed since the preview refuses the token. The token is the start of
a digest of the file: it guards against removing content other than the
content shown, and it is not a secret - it proves which content is removed,
not who asks. It removes the overrides
of that one layer and nothing else: no run, no schedule and not the other
layer. The Manager adds `--confirm` only after your own message that
confirms the preview.

**Damaged files.** A file that is not valid JSON, holds an unknown key or
value, was written by a later version, or is reached through a symbolic link
is not used, and the defaults are **not** taken in its place: a start is
refused with `CONFIG_UNREADABLE` before anything is written, because the
defaults could quietly widen a strict or a manual policy. `config show` and
`config validate` name the problem and what to do about it. A damaged file
is corrected by hand or removed with the reset above, which works on a
damaged file as well. The reset does not remove what it does not read: a
symbolic link, a file that is too large or cannot be opened is removed by
hand, and the message says so. A settings directory that is not an absolute
path, or that lies inside the project, is corrected through
`GVIDANTO_CONFIG_HOME` (an absolute directory outside the project and the
plugin, or unset). A `config` command that changes nothing or is refused creates no
directory and no file; the recovery logs of a run are written there
independently of it ("Recovery logs"). Two writers at
once are kept apart by a lock; the second waits up to 15 seconds and then
fails with `CONFIG_CONFLICT` without changing anything.

**From any directory.** Your preferences for every project (`--user`, or
`--global`, which is the same) can be shown and changed in the home
directory and in any other directory that is no Git repository; only a
project override needs a repository. Where the home directory itself is a
Git repository, the settings would lie inside a project: run the command
from another directory.

**The first screen.** `/gvidanto:config` without arguments, in a repository
with no settings and no run (the paths are shortened here):

```text
Gvidanto settings - what the next run of this project would use
(in brackets where a value comes from. The first of these that sets it decides: run = an option of the start,
 project = your override here, user = your preference for every project, default = built in)

Models           automatic: every role has an order of its own [default]; return to the preferred model: on [default]
                 roles.manager: opus > sonnet > fable [default]
                 roles.planner: fable > opus > sonnet [default]
                 roles.implementer: opus > fable > sonnet [default]
                 roles.reviewer: fable > opus > sonnet [default]
                 roles.expert: fable > opus > sonnet [default]
Recovery         automatic after a usage limit: on [default]
Workflow         merge method: auto [default]; target checks: auto [default]
Loop protection  same error 2, fix rounds 2, after analysis 1 [default]
Reviews          adaptive: the order follows the risk of the change [default]; another model than the author's: on [default]; second review of a sensitive change: on [default]
                 simple: sonnet > opus > fable [default]
                 normal: opus > fable > sonnet [default]
                 complex: fable > opus > sonnet [default]
                 sensitive: fable > opus > sonnet [default]
                 at most 4 completed review rounds a phase [default]; minor findings go along with a fix up to round 2 [default]; suggestions: report [default]; style: ignore [default]
Reports          detail: standard [default]
History          a finished run is kept 90 days [default]; detail: standard [default]

Built-in orders: manager opus > sonnet > fable; planner fable > opus > sonnet; implementer opus > fable > sonnet; reviewer fable > opus > sonnet; expert fable > opus > sonnet. haiku is used only when you name it.
The risk of a change is read from the changed files and lines, never from what an agent says. It chooses who reviews; every review reads the whole change. No setting lets a critical, major, security, rights, data-loss or required-criterion finding pass, and reaching a limit never approves anything.

Active run: no run visible in this checkout

Menu - /gvidanto:config N [VALUE]; add --project to keep the choice for this project only
  1  Automatic model order                   no value: every role has its built-in order
  2  Your own model order                    VALUE: aliases in order, such as opus,sonnet
  3  One model only (strict)                 VALUE: fable | opus | sonnet | haiku
  4  Automatic recovery after a usage limit  VALUE: on | off
  5  Merge method                            VALUE: auto | merge | squash | rebase
  6  Report detail                           VALUE: brief | standard | detailed
  7  Advanced                                KEY VALUE; without them the list of the other settings
  8  Reset                                   KEY; without it what can be reset
  Advanced holds: roles.<role> (manager, planner, implementer, reviewer, expert), models.return_preferred, recovery.intervals, recovery.long_interval_minutes, recovery.max_wait_days, recovery.reset_margin_minutes, recovery.max_attempts, recovery.cooldown_minutes, plan.mode, plan.review, workflow.target_checks, workflow.auto_update, workflow.update_method, workflow.max_updates, workflow.auto_recover, workflow.max_recoveries, limits.same_error, limits.fix_rounds, limits.after_analysis, review.routing, review.prefer_different, review.second_pass, review.simple, review.normal, review.complex, review.sensitive, review.max_rounds, review.minor_rounds, review.suggestions, review.style, expert.effort, expert.specialization, expert.prefer_different, expert.max_per_dispute, expert.experiments, expert.experiment_minutes, reports.model_switches, reports.recovery_time, reports.timezone, history.retention_days, history.detail

Files (private to you, outside the project):
  user: <settings directory>/config.json (not created yet)
  project: <settings directory>/projects/<digest>.json (not created yet)
Settings take effect for the next run. An active run keeps the snapshot taken at its start; /gvidanto:pause stops a run at once.
A preference never grants a right (push, pull request, merge, deployment, spending, unattended execution) and never weakens the rules of a repository.
Schedule: Gvidanto creates and controls no schedule, so there is no interval setting. templates/scheduled-task.md only recommends hourly checks; you create and remove the task.
Diagnostics (read-only): /gvidanto:doctor
```

**The menu.** A number is a shortcut and ends in the same checked functions
as `set` and `reset`: `/gvidanto:config 1` restores the automatic orders,
`/gvidanto:config 2 opus,sonnet` sets your own, `/gvidanto:config 7` lists
the other settings and `/gvidanto:config 8` what can be reset. A number
that needs a value and gets none changes nothing and says what the entry
accepts. The Manager never chooses for you.

**Who can change a setting.** Only you: by typing `/gvidanto:config`, which
Claude never invokes on its own (D-082, D-121), or by running the launcher's
`config` yourself. The skill puts only words of the closed forms on the
command line and approves no other command. It is also the only skill that
approves `config`: the `start` and `resume` skills approve `start`, `step`,
`submit`, `resume`, `answer`, `order`, `replan`, `archive`, `model-report` and `status`,
`resume` also `renew`, the `continue` skill `continue`, `submit`, `step` and `model-report`. A Manager
driving a run is therefore not pre-approved to run `config`, `limit`, `hook`,
`pause`, the package or the fallback commands: Claude Code asks you first, as your own
permission settings say. An agent, the content of a pull
request, a file of the project, a scheduled prompt, a wake-up and the
project's own instructions cannot change a setting: no action of a run and
no other skill writes one, and the Manager is told to treat such text as
data.

The honest limit: the settings are ordinary files of your user account. Any
process that runs with unrestricted shell access under your account, a
session you allowed to run arbitrary commands included, can edit them or run
the launcher. Gvidanto cannot prevent that. What it does guarantee is
narrower: a file it reads is checked against the closed vocabulary, so the
worst a changed setting can do is choose among the documented values for the
next run. It cannot grant a right, start a run or add a model outside the
four aliases.

## Loop protection, disputes and the owner's answer

- When the same error comes back twice, the next fix gets another diagnostic
  method. After two unsuccessful fixes a fresh Expert analyses the
  failures; after one more fix the phase stops for you with the evidence,
  a recommendation and one question (R-WAIT-9). It also stops when its
  review rounds are used up, four by default, whatever failed in them
  ("Reviews" above has the whole sequence). The counters can be set per
  run: `/gvidanto:start --same-error 3 --fix-rounds 5 --after-analysis 2 …`,
  or as settings for the next runs (`limits.same_error`, `limits.fix_rounds`,
  `limits.after_analysis`); they stay inside fixed bounds, and the ceiling
  of review rounds follows them unless you set `review.max_rounds`.
- A finding the Implementer disputes is settled by a fresh Expert from
  evidence; only an updated review can drop it (R-REVIEW-3). In a run started
  with 0.4.0 or later only a finding that blocks can be disputed.
- In a run started with 0.5.0 or later a second Expert, who is not told of the
  first, looks when the first cannot decide, and when it rejects a critical
  finding or one about security, rights or lost data. When the two disagree,
  or cannot decide, the dispute goes to you and the finding stands. A decision
  holds for the defect in the code as it was: the same dispute opens again
  only with evidence nobody gave before or when that code changed.
- An Expert may propose a test that would settle the question. The module runs
  it, never the Expert: one of the checks you agreed to, with the new test
  file, in a throw-away copy of the commit without a network and without your
  files, for at most 15 minutes. This needs Linux with `bwrap` (bubblewrap),
  and the module tries every time whether the copy is really cut off. Anywhere
  else, on Windows and macOS always, no experiment runs, and the Expert decides
  from what it can read or says that it cannot. No Expert can merge, approve
  or drop anything.
- The Implementer cannot rename or delete a file itself. It names the
  operation and the criterion that asks for it, and the module does it with
  the commit after checking paths, links and whether the plan speaks of the
  file; a deletion the plan does not name is refused, and so is a rename that only
  changes the case of letters where Git does not tell the case apart (usual
  on Windows and macOS).
- No limit ever approves a change.
- A result of an agent that the module refuses (not the JSON object the
  brief asks for, an unknown field, an Implementer that changed nothing) is
  written to the journal with its reason, and the Manager launches a new
  agent with the same brief. The third refusal in a row for the same action
  stops the run for you (`results_refused`) with the last reason.
  `/gvidanto:resume` asks once more; when the task cannot be carried out as
  written, close the run and start a new one with a corrected task.
- An Implementer that cannot do the work inside its phase says so instead of
  changing something: an agreed check fails for a reason the phase may not
  touch, for example a test that already fails on the target branch, or the
  plan names something that does not exist. Nothing is committed. Where the
  fix was for failed checks, the module runs exactly those checks on the
  commit the phase started from, and the stop (`outside_plan`) says which of
  them fail there as well and which were broken by the phase, next to the
  Implementer's own words, shown as data. The ways on: fix the target branch,
  close the run (`archive`) and start a new one, because a phase keeps the
  base it started from; or close the run and start again with a corrected
  task; or `/gvidanto:resume` to ask a new Implementer once more.

**The owner's answer.** Such a stop (`loop`, `dispute_unsettled` or
`update_conflict`) takes your answer. The Manager shows the choices and, only after your real message,
records your words and runs `answer`:

| Choice | What happens |
| --- | --- |
| `fix` | Exactly one more fix round for the open findings or the failed checks, as the Reviewer described them; the Implementer may not dispute in it. The findings stay open until a review passes. If that round fails as well (a check fails, the review still requests changes, or the Implementer disputes), the run stops for you again, whatever the limits say, and you answer again. When the review rounds are used up, the answer adds exactly one. |
| `stop-phase` | The phase stops; the run merges nothing of it, and its pull request stays as it is. Archive the run and start a new one when you want to go on. |
| `accept` | Only for a commit somebody else made (`head_unexpected`, `merged_unreviewed`, `successor_unclear`): the run goes on from exactly the commit the stop names. On the phase branch it is checked and reviewed like any other. A merge nobody reviewed is recorded as accepted by you without a review, and the target branch is checked. |

By hand: `python "<plugin>/scripts/gvidanto.py" answer fix --repo "<project>"
--revision N --note "your words"`, with the revision the stop shows. An answer
that does not fit the stop is refused and changes nothing (P4-AC9, D-072,
D-073).

`fix` may lead back to the same stop when an expert upheld a finding that is
wrong, because the Implementer then has nothing to change. From the second time
on the stop names what does end it: a commit of your own, after which the next
Reviewer has to answer the finding anew; a merge of your own that you `accept`;
or `stop-phase`. A change of the plan does not end it.

You can also act on GitHub at such a stop. Push your own fix to the phase
branch, or merge or close the pull request, then `/gvidanto:resume`: the run
reads the pull request and goes on from what it finds, as the next section
says. An answer given after such a change is refused with what changed, because
it was about the state before. When nothing is left of the change (the branch
is put back, the pull request opened again), the stop comes back.

## When something changes outside the run

Other people and other tools work on the same repository. After each of these
the run goes on from fresh facts, by itself where it can, else on
`/gvidanto:resume`:

- **The target branch moved.** The run brings the phase up to date, checks it
  again and asks for a new review: the old one was about other commits. By
  default it rebases, which replaces its own published branch
  `gvidanto/<run>/<phase>`. That needs the right `rewrite`, which is asked
  with the other rights at the start (and not on its own when you gave every
  other right with the request). The branch is replaced only from
  exactly the commit that was read there, so nobody's commit is overwritten;
  your target branch is never rewritten. With
  `/gvidanto:config set workflow.update_method merge` the target is merged
  into the branch instead and nothing is replaced. Without the right, press
  "Update branch" on the pull request and resume.
- **The two sides conflict.** The Implementer resolves the conflict in the
  files that conflict; if it cannot, an expert looks, then you decide with
  `fix` or `stop-phase`. For a file that cannot show both sides, such as an
  image or one that a side deleted, it names the side to keep, and the
  reviewer is told. A file your `.gitignore` hides is not overwritten by a
  new file of the target: the run stops and names it; move it and resume.
- **The target keeps moving.** After three updates in a row an expert looks at
  why, and the run stops with the recommendation; `resume` allows as many
  again.
- **You pushed a fix to the phase branch yourself.** It is taken over, checked
  and reviewed when it goes on from the published commit and stays inside the
  files of the phase. For anything else the run asks: `accept` is about
  exactly the commit named. Work of yours in the phase work tree that is
  committed nowhere else is kept on a local branch
  `gvidanto/<run>/kept-<commit>`; the stop and the status name it, it is
  never pushed, and you delete it when you no longer need it.
- **You merged or closed the pull request.** A merge of the reviewed commit is
  taken over with who made it. A merge of a commit nobody reviewed stops the
  run until you `accept` it. A closed pull request stops it until it is open
  again.
- **A check was run again.** `resume` reads the results again. After a merge a
  failed check also counts as repaired when a later commit of the target
  contains the merge, still holds the whole change and passes that check.
  When part of the change is gone there, the run asks you whether that commit
  is the repair (`accept`).
- **GitHub or the network did not answer.** A step tries once more after ten
  seconds and wake-ups try again, three times in a row for one cause; then
  only your `resume` does. A merge whose answer was lost is looked up first
  and sent at most three times in a row.
- **Your clone is shallow.** What a run needs of the missing history is
  fetched: for a clean copy, an update of a branch, a phase another session
  began, the check after a merge, or the records on the service branch. This
  adds history to the clone and changes no branch and no file of yours. The
  clone may no longer be shallow afterwards, and that holds for all of its
  branches, not only for those of the run. When the missing part is needed
  and the remote does not give it, or another program keeps running
  `git fetch --depth` in the same clone, the run stops before it merges,
  commits or pushes anything. Run `git fetch --unshallow origin`, or use a
  full clone, then `/gvidanto:resume`.
- **Your clone was made with `--filter`.** Git fetches the files it left out
  when they are needed. When a copy still lacks one, the run stops; a clone
  that is shallow as well may stop this way. Use a clone without `--filter`.

A race remains: the target can move between the last look and the merge, and
GitHub's request names only the head. The check after the merge finds that.

## Run reports

`/gvidanto:report` (`/gvidanto-report` in the fallback) says what a run did:
which phases were merged and checked after the merge, what the first checks
and the independent reviews found, how many fix rounds there were, how long
the run waited and for what, when you stepped in, and what was recovered
after a restart. It works on the active run, on a run that stopped in the
middle, and on the most recent archived run.

- For a plan-only run, both the report and `/gvidanto:history` show
  `planned` when you have seen the plan and execution awaits your order.
  During preparation they show the current state, such as `in_progress`
  or `paused`.
- `--last N` (1 to 10) compares the newest N runs of the project. Live runs,
  simulations, plan-only runs and unfinished runs are shown apart, with their
  number, and are never added together.
- `--share` prints a summary for troubleshooting that holds only counts,
  fixed codes, the version, the kind of system and duration buckets: no
  project, phase, branch, commit, pull request, path, time, text of a
  review, quote or log. It is printed, never sent; sharing it is your choice.
- When a run is over, the report and the last status end with a **final
  table**: for each phase the pull request as a link, the reviewed head, the
  merge commit, the commit of the target the checks ran on, the tests and the
  review rounds; then the limitations, the documents and what is left to do.
  A run whose repository has no name on GitHub shows numbers without links.
- `--json` gives the same report as data; `--at TIME` measures an open run to
  a given time, so that the same records give the same report.

What it counts:

- A phase counts as merged only when the module merged it and the checks
  after the merge passed on the target branch fetched after the merge,
  which holds the merge commit. A merge somebody made outside
  the run is counted apart; a result that is not recorded stays unknown.
- A review that requested changes on a commit whose checks had passed is
  counted: that is the review doing its work.
- Review rounds, the reports in them and the separate reviewer runs are three
  numbers: a sensitive round has two reports, and a run whose result was
  refused or that was issued again cost usage as well. For every review the
  report says why it was asked for as it was: the risk with its reasons, the
  model the module named and the one the Manager reported.
- Agents: launches asked for, repeated launches (no result in time, or a
  refused one), accepted results, refused results and review rounds are five
  numbers. A run started before version 0.5.0 did not record accepted
  results; the report says "unknown" and not zero.
- A command of the module that is cancelled (Ctrl+C, a stopped session) stops
  the programs it had started, and nothing else. A check that ended while a
  process it left in the background kept its output open counts with its own
  exit code and is no timeout: the record says `output_pipe_open`. That process
  is stopped when it is proven to be the check's own: seen below it while it
  ran, or in its process group. Anything else goes on, a service of yours
  that was handed the output included, and so does a process that detached
  itself at once. On Windows every process that outlives its check goes on.
- What the reviews of a phase left open on purpose (minor findings,
  suggestions) is listed with the file and the Reviewer's words. It waits for
  nobody. The summary of `--share` holds only the number.
- A finding the reviews raised on more than one commit is counted as a
  finding that came back after a fix.
- Your interventions after the intake (answers to a stop, and pauses: a
  pause and its resume count once) are counted apart from the approvals the
  intake and an order expect. A phase counts as "completed without rescue"
  only when you answered no stop of it and the module itself merged it: a
  merge you made outside the run may have been your plan or your rescue, and
  the records cannot tell which.
- Time is elapsed time between records, divided by the wait state the run
  was in. A finished run ends when it was done: closing it later, or looking
  at it, adds no time. A time with no wait is not agent working time: nobody may have run
  the plugin then. The longest time without a record is shown, and in a run
  that is not finished the time since its last record counts as well and is
  named; the report never claims tokens, cost or agent effort.
- Recovery: actions issued and reissued under the same identifier, work
  trees restored, retried writes, and writes whose result was never
  confirmed. The report never retries anything.
- Models and recovery: a block of its own, shown at the standard detail only
  when the run recorded something about them: a model switch, a model passed
  over, a usage limit, a recovery or an interruption. `reports.detail brief`
  shortens it and `detailed` shows more; `reports.model_switches` and
  `reports.recovery_time` switch those parts off; a run is shown in the
  detail it took at its start. The settings choose only what is displayed: the journal of a run records the same events whatever
  they say. The models are named as reported or as seen by a hook, never as
  verified. For an active run, `models.policy.recovery` in the JSON report
  is the saved setting. `models.scheduled_recovery` gives the current mode
  and reason from `status`. Even with `auto` configured, a scheduled task
  cannot recover a run without a current agreement. An automatic mode
  does not confirm that a task exists. The summary of `--share` gets only
  counts and fixed words for this block.

How it reads: from the records the run already keeps (`state.json`,
`events.jsonl`, the stored reviews and verification results), as one
snapshot, with no lease, no network call to an analytics service, and no
model. A run on a service branch is read from one commit of that branch:
Git asks the origin for its head (`ls-remote`) and may fetch it, which
updates `FETCH_HEAD` and the remote-tracking reference of that branch, as
`status` does; no branch or tag of yours changes. Nothing is written,
uploaded or added to a pull request. Every journal entry carries its number
(`seq`) and the revision of the state stored with it, so gaps, duplicates
and a cut-off last line are found and reported; a journal written before this
version has no numbers, and the report says what it cannot tell from it. When a
command was killed after it had stored the state and before it wrote the
journal, the report names how many saves have no entry and between which
revisions; the run goes on from the state, and nothing is made up. The
stored review and verification records are counted, not read. A run started
by an older version and resumed by this one counts its repeated findings and
disputes only from the version that recorded them, so those two numbers are
the least that happened.

## The history of the runs

`/gvidanto:history` (`/gvidanto-history` in the fallback) lists the runs of
the project, newest first, with their outcome: ten of them, or `--last N` (1
to 100). `--run ID` shows one run in full. It reads the records of the runs
and changes nothing.

So that a run can be read without Gvidanto, the module also writes it down:

```text
.gvidanto/HISTORY.md                     the index
.gvidanto/history/<date>_<run>/
    SUMMARY.md                           one page, in your language where the module speaks it
    REPORT.md, report.json               the run report, for reading and as data
    events.jsonl                         a copy of the journal
    reviews/, experts/                   the reports of the Reviewers, a replaced one and the check of the
                                         plan too, and of the Expert: decisions, second opinions,
                                         analyses, experiments
    diagnostics/                         results of the checks, versions of the plan, stops, retried writes
```

- The date is the UTC day the run was started. It and the folder never change.
- A folder is written when the run starts, when its plan is recorded or changed, when a
  phase is done, whenever what the run waits for changes, and when it ends or
  is closed; a folder for reviews or experts exists once there is one. In between it can be behind: `/gvidanto:status`,
  `/gvidanto:report` and `/gvidanto:history` read the records themselves.
- It is an export. The records under `.gvidanto/projects/` stay the only
  source; nothing is read back from the folder, and `report.json` names the
  journal it was made from by its checksum. The copy of the journal passes the
  masking of credentials once more; `report.json` says in how many lines that
  changed something. A folder that is a link, or holds one, is passed over and
  named in the index. When writing it fails, the run
  goes on and the next change writes it again. Runs of earlier versions get
  their folder when the next run starts or is closed.
- `SUMMARY.md` is written in English, German, French, Portuguese, Russian or
  Spanish, after the language of the run, else in English. Codes, names and
  what people and agents wrote are not translated.
- It says how long each phase took and waited, what was retried, the findings,
  the models that were reported and switched, what the Expert decided, and
  updates and conflicts of branches. Costs are "not known": the plugin sees no
  bill and no token count.
- **A finished run is kept for 90 days** after its end
  (`history.retention_days`, 1 to 3650; the setting of the run that writes
  counts for all). Then its folder is removed when the next run starts or is
  closed, never by reading. A run that did not finish is kept until you
  remove it. So is every file you added or changed: an edited file is never
  overwritten or removed, and a new version is written beside a copy of
  yours (`SUMMARY.manual-<time>.md`). The records under
  `.gvidanto/projects/` are not removed at all.
- `history.detail full` adds the command lines and directories of the checks
  and of experiments, and what an experiment printed,
  which may name places on your computer; `standard`, the default, leaves
  them out and writes `<project>`, `<home>` and `<path>` for the places that
  stand in other texts.

**On the service branch.** A run with the local store writes its history in
this checkout and nowhere else. With `--store-branch` the history goes into
the same commits as the records, as `HISTORY.md` and `history/` of the
service branch, when the repository is private. In a **public** repository it
stays in this checkout, also with `--store-public`, unless you add
`--history-public`: publishing a readable history is a consent of its own,
given for one run. The days are applied there by a new commit. Git keeps the
earlier commits, so what was published once can still be read from them;
Gvidanto never rewrites the history of a branch.

**When a private repository is made public** during a run, no further history
is published without `--history-public`, and no further records without your
word: a command that would save something says so and changes nothing. Make
the repository private again, or give `--store-public` with the command you
mean: `/gvidanto:pause --store-public` pauses the run, closing it takes the
same option, and `/gvidanto:resume --store-public` goes on with it. When
GitHub does not say whether the repository is private, the command is refused
as well; run it again later. What
was pushed while it was private is public from then on. A run of version
0.4.0 in a public repository asks this once, because that version did not
record your answer.

## Command reference

The skills are the normal way to work. The launcher `scripts/gvidanto.py` of
the plugin takes the same commands by hand; every command of a run takes
`--repo PATH` and `--json`. With `--json` a refusal is one JSON object,
`{"ok": false, "error": {...}}`, with exit code 1, also when the disk is full
or read-only (`FILE_SYSTEM`). The exception is a wrong command line: it ends
with exit code 2 and a line of text.

| Command | What it does |
| --- | --- |
| `scripts/gvidanto.py doctor` | Read-only diagnostics (`--repo`, `--target`, `--offline`, `--host`, `--allow-self`). `doctor --fix`, with the option right after the word, first repairs what interrupted commands left (see "What an interrupted command leaves"). It also shows the saved settings and their problems, the model policy the next run would take, whether the plugin's hooks are in place, and a row for usage credits that is always `NOT_RUN`: the plugin cannot read billing |
| `scripts/gvidanto.py actions` | Print the closed list of actions and who performs each |
| `scripts/gvidanto.py version` | Print the version; with `--json` also the state schema this version reads and writes |
| `scripts/gvidanto.py observe` | A read-only look at one pull request as the merge gate sees it (`--pr N`) |
| `scripts/gvidanto.py start` | Start a run (`--text` or `--request-json`, `--plan`, `--target`, `--plan-only`, `--simulate`, `--store`, `--store-public`, `--history-public`, `--store-deploy-unknown`, `--plan-mode`, `--merge-method`, `--target-checks`, `--timezone`; the model choice of the new run: `--models`, `--strict-model`, `--recovery`; `--manager-model`). It never continues or changes a run that exists |
| `scripts/gvidanto.py step` | Perform the module's own actions and print the next one (`--manager-model`) |
| `scripts/gvidanto.py submit` | Hand in the result of the pending action (`--action`, `--revision`, `--result-file` or `--empty`; `--model` with the alias the agent ran on, as the Manager reports it; `--manager-model`) |
| `scripts/gvidanto.py status` | Where the run stands; changes nothing (`--target`) |
| `scripts/gvidanto.py pause` | Pause before the next external action (`--target`, `--store-public` as for `resume`) |
| `scripts/gvidanto.py limit` | Record a Claude usage limit: of unknown reach by default, `--shared` for every model, `--model` for one model with `--reason` (`limit`, `unavailable`, `paid`); `--until` with the reset time. The owner's record, taken from any session; no skill pre-approves it |
| `scripts/gvidanto.py model-report` | For the Manager, as an agent action names it: the host refused the model that action was issued with (`--action`, `--revision`, `--model`, `--reason`, `--until`, `--session`). Refused unless the session, the revision, the action and the model are the ones that are out |
| `scripts/gvidanto.py resume` | Continue from the stored state; `--store-public` accepts that the records of a run on a service branch are in a repository that is public now; clears a recorded limit and the models passed over for a limit or as unavailable, never one recorded as `paid` (`--target`, `--manager-model`) |
| `scripts/gvidanto.py continue` | The continuation handler of a wake-up (`--manager-model`) |
| `scripts/gvidanto.py config` | Show the settings, or change one: `show`, `diff`, `validate`, `set KEY VALUE`, `reset KEY`, `reset`, `menu N` (`--project`, `--user` or `--global`, `--confirm`). Needs no run and takes effect for the next one |
| `scripts/gvidanto.py hook` | For the plugin's hooks: takes one event of the host from standard input (`stop-failure` or `session-start`), prints nothing without `--json` and always ends with exit code 0. A stale or unrelated event answers `ignored` and changes nothing |
| `scripts/gvidanto.py answer` | Your answer to a stop that needs you: `fix` or `stop-phase` for loop protection, an unsettled dispute or an unresolved conflict; `accept` for a commit or a merge somebody else made (or `stop-phase`); `accept-unreported` for a reviewed commit no remote check reported on, or `accept-unconfirmed` for a merged phase whose checks of the target never came (`--revision`, `--result-file` or `--note`) |
| `scripts/gvidanto.py renew` | You give a right again that ended: `push`, `pull_request`, `merge`, `deploy`, `paid` or another one this run had (`--revision`, `--result-file`, or `--note` with `--until TIME` or `--until none`). A right that was refused or never asked about is not added |
| `scripts/gvidanto.py order` | Your order to carry out a plan that was made for a plan only (`--execute`, `--result-file`) |
| `scripts/gvidanto.py replan` | Show the plan with its revision (`--show`), or hand in a changed one with its reason (`--revision`, `--result-file`). What needs you is refused with its impact until your own words approve exactly that change |
| `scripts/gvidanto.py archive` | Close the active run on your word (`--result-file`, `--target`, `--store-public` as for `resume`); deletes nothing |
| `scripts/gvidanto.py report` | What the runs did; changes nothing (`--last N`, `--share`, `--at`, `--target`) |
| `scripts/gvidanto.py history` | The runs of the project, newest first; changes nothing (`--last N`, `--run ID`, `--target`) |
| `scripts/gvidanto.py demo` | The offline demo of two phases (`--keep`, `--answers A or B`, `--handover`) |
| `scripts/gvidanto.py package` | Build the reproducible zip (`--out`) |
| `scripts/gvidanto.py acceptance` | Run the offline acceptance suite with the network switched off (`--only`, `--fast`) |
| `scripts/gvidanto.py install-fallback` | Install the fallback into a project (`--project`) |
| `scripts/gvidanto.py uninstall-fallback` | Remove the fallback from a project (`--project`) |

`--manager-model` takes the model of the session as the host names it; the
skills pass it only when it is stated, and the module records it as
reported. `python scripts/gvidanto.py <command> --help` describes each one. In a new
checkout of a run kept on a service branch, run `resume` before `step`,
`submit`, `answer`, `limit` or `order`: only `status`, `pause`, `resume`,
`continue`, `report`, `history` and `archive` find such a run by themselves. All of
them but `continue`, which a wake-up runs, take `--target BRANCH`
where several service branches of the repository hold an active run.

## Known limitations

The full list is in [STATUS.md](STATUS.md#known-gaps); the ones you are most
likely to meet:

- A repository that uses Git LFS was not tried. Gvidanto pushes a phase
  branch with the hooks folder of your checkout switched off, and Git LFS
  uploads its files from a push hook, so a phase that adds or changes an LFS
  file would reach GitHub without that file's content.
- Switching the hooks folder off does not reach what your Git configuration
  names itself: a content filter, a file-system monitor, and with Git 2.54
  or newer a hook defined in the configuration (`hook.<name>.command`).
  Those run as in your own use of Git; the
  [privacy page](PRIVACY.md#credentials) says with which environment, and
  names the case to avoid.
- Git must be 2.32 or newer; `/gvidanto:doctor` fails on an older one whose
  version it can read.
- The Planner plans from the target branch as fetched, so work that is
  only in your checkout (another branch, uncommitted files) is not part of
  the project it reads. Push what the run should build on to the target
  first. When the target cannot be fetched, a start is refused with the
  reason, and a run under way stops until `/gvidanto:resume` can fetch it.
- Run the project's tests (the checks you expect the run to use) on the
  target before you start. The module does not run the agreed checks on
  the base before a phase starts, so a check that fails there already shows
  only after the first commit of the phase. The Implementer can then report
  that the failure is outside the phase; the module runs the failed checks
  on the base and stops the run with the result ("Loop protection"). Repair
  the target, or close the run and start again with a corrected task.
- Not run for real yet: a real usage limit, wake-ups by pull-request
  events, a local scheduled task, and macOS
  ([VERIFICATION.md](VERIFICATION.md)). The module's merge on GitHub ran for
  real only in a private repository without branch rules: merge queues, a
  required linear history and signed merge commits were not met live. The
  installation from the GitHub repository was checked on Windows only;
  Linux and Python 3.11 ran the suite in a cloud session.
- No comment is written into a pull request. The review reports stay in
  the records of the run; the text of the pull request names the checks and
  their exit codes.
- Everything about models and usage limits is simulated so far: the model
  named for an agent, the fallback, the wait at a shared limit, the recovery
  by a wake-up, the hooks and the session that goes on by itself. The plugin
  met no real limit, no host fired a hook, and no schedule was created for
  it. The settings paths ran on Linux only.
- Everything about reviews that is new in 0.4.0 is simulated so far: the
  risk, the choice of the reviewer, two reviews in a round, the ceiling of
  rounds and the weight of findings. No real agent wrote a report in the new
  format in a run, and no cost of a second review was measured.
- The risk of a change is read from words of paths and lines. It can miss a
  sensitive change, which then gets one review, and it can overstate one.
  Give a project that needs it `review.normal fable,opus`, or read what
  `/gvidanto:status` found.
- Whether two reviews are really two agents rests on the Manager's
  instructions, as for every agent of a run; the module sees only results.
- The module cannot see your usage, select a model or verify one. A limit is
  a record made by the Manager, a hook or you; the model of an agent and of
  the Manager is what was reported. Where an organisation blocks a model, the
  host may run a subagent on another one without telling the module.
- The Manager's own model is yours to switch. When the Manager's session is
  itself at its limit, nothing inside that session can act; recovery then
  needs the session to go on at the reset, a wake-up, or you.
- A scheduled task has one pinned model and is no fallback chain. Gvidanto
  cannot see whether a task exists, which model it has or how often it runs.
- The host's hook event carries no time or number of its own, so the
  module cannot tell a late `StopFailure` of the session that still holds
  the run from a fresh one: it is recorded as a limit of unknown reach,
  which that session ends at its next call of the module, within the bound
  on automatic attempts, or which a wake-up or `/gvidanto:resume` ends. An
  event of a session that lost the lease is ignored ("The hooks"). The
  host's `prompt_id` is not used: its documentation does not state that it
  identifies one delivery.
- An event marked as a subagent's or a teammate's is ignored by the hooks,
  so a rate limit that stops only a subagent is reported by the Manager, as
  its action says, or the action is issued again when overdue.
- The hooks record only a turn that ended with a rate-limit error, with
  unknown reach; they are absent in the fallback and where `python3` is not
  on `PATH`. A limit the host shows only as a message, with no failed turn,
  is reported by the Manager or recorded by you. For a run on a service
  branch a hook needs the remote to answer in time; otherwise nothing is
  recorded and the lease has to end first.
- No reset time is read from the host. A time is recorded only when the
  Manager or you give one; without it the module tries again after waiting
  times of its own, for a bounded time. None of these times was compared with
  a real limit: every limit and reset in the tests is made by the test.
- Settings stay on the device that saved them: a cloud session starts from
  the defaults unless the options of `/gvidanto:start` say otherwise. Any
  process with unrestricted shell access under your account, a session you
  allowed to run arbitrary commands included, can edit the settings files
  ("Settings"). The identity of a project is the `origin` URL of the local
  checkout and is not checked against GitHub; an override is lost without a
  message when a directory recognised by its path is moved, or a renamed
  repository is cloned anew.
- Billing is outside the plugin. It cannot see whether paid usage credits
  are on and cannot stop a session that the host continues at a cost.
- A run in the local store cannot be handed over to a fresh clone; use
  `--store-branch` when you expect to move.
- The service branch is offered only where no workflow is active, no sign
  of a deployment was read and its rules can be read; where the signs of a
  deployment cannot be read, only with `--store-deploy-unknown` (D-092).
  Everybody who can push to the repository can also push to it.
- On GitHub's free plan a private repository has no rulesets and no branch
  protection: GitHub refuses to show them ("Upgrade to GitHub Pro or make
  this repository public …") and enforces none. Gvidanto reads that answer as
  "no such rules" for a private repository only, notes it at the merge gate,
  and `doctor` names it (D-089). Every other refused read of rules still
  stops a merge.
- The Implementer is kept to its work tree by instruction, and the checks of
  your project run without credentials but not in a sandbox.
- The merge request names the head SHA, which guards the head only: the base
  can still move between the gate's read and GitHub's merge unless the branch
  rule "require branches to be up to date" is on. Merge queues are refused.
- In the fallback, the module's messages name `/gvidanto:<name>` where the
  command is `/gvidanto-<name>`, and wake-ups are refused.
- Two copies are refused where they can be seen: the plugin refuses to start,
  resume or continue a run in a project that holds the fallback, and the
  fallback refuses when it finds the plugin enabled in the project's or your
  user settings (D-087). The fallback cannot see managed settings,
  `--plugin-dir` sessions or a plugin added at claude.ai; keeping a single copy
  there is up to you.
- A scheduled wake-up in the cloud finds only a run on a service branch; a
  run in the local store is continued on its own machine.

## Disabling and removal

Nothing below is done by Gvidanto for you; each step is yours.

**The plugin.**

```
claude plugin disable gvidanto@gvidanto
claude plugin uninstall gvidanto@gvidanto
claude plugin marketplace remove gvidanto
```

`/plugin` inside Claude Code does the same. For cloud sessions, turn the
plugin off or remove it at
[claude.ai/customize/plugins](https://claude.ai/customize/plugins).

**The fallback.**

```
python "<path to a clone>/scripts/gvidanto.py" uninstall-fallback --project "<path to your project>"
```

It deletes exactly the files the installation recorded and the folders it
created, so the project is as it was before; your own files in `.claude/` stay.
When a recorded file was changed, or a file it does not know lies in its
folders, it refuses and deletes nothing. If you committed the fallback,
commit its removal as well.

**Wake-ups.** Disable or delete the scheduled task you created from the
template, with `/schedule` or on the scheduled tasks page. Gvidanto cannot see
or disable it.

**The settings.** Removing the plugin leaves your settings where they are.
`/gvidanto:config reset --user` and, in a project,
`/gvidanto:config reset --project` each show a preview and then remove one
file; or delete the settings directory yourself ("Where the settings
live"). No run needs it.

**The recovery logs.** The folder `recovery/` in the settings directory
("Recovery logs") is written without any setting and removed by nothing but
you: no reset, repair, update or removal of the plugin touches it. Delete it
whenever you like; the next command of a run or the next hook writes new
files.

**A run and what it leaves.** Pausing and archiving delete nothing, and
neither does uninstalling the plugin. To remove the traces of a run, in this
order:

- Close it first: `/gvidanto:pause`, then `/gvidanto:start` and say that the
  active run is to be closed (the Manager runs `archive`).
- The work trees: `git worktree list`, then `git worktree remove <path>` for
  each one under `.gvidanto/work/`.
- The phase branches: `git branch -D gvidanto/<run>/<phase>`, and on GitHub
  `git push origin --delete gvidanto/<run>/<phase>` for those that were pushed.
  Close open pull requests on GitHub if you no longer want them.
- The local state: delete the folder `.gvidanto/` in the project, and the line
  `/.gvidanto/` from `.git/info/exclude`.
- **The service branch**, when the run used `--store-branch`:
  `git push origin --delete gvidanto/_state/<target>`. It holds the memory of
  every run for that target: delete it only when no run of that target is
  active. Other clones keep the copy they fetched until they prune it
  (`git fetch --prune`).

Remove the work trees before the folder `.gvidanto/`: deleting the folder
first leaves their records in Git, and `git worktree prune` then clears
them. What stays in any case is ordinary history: the commits merged into
your target branch, and the closed or merged pull requests on GitHub with
their text. Folders you asked for yourself are yours to delete as well: the
output of `package --out`, and a demo kept with `demo --keep`.
