# Gvidanto

A Claude Code plugin. The repository root is the plugin root.

## Map

| Path | What it is |
| --- | --- |
| `.claude-plugin/plugin.json` | Plugin manifest. Its version equals `gvidanto.__version__`; it names the author, the icon and the links of the listing (D-105). |
| `.claude-plugin/marketplace.json` | The repository as a marketplace named `gvidanto` with the one plugin (D-081). |
| `.claude-plugin/icon.png` | Plugin icon (D-088), named by the manifest (D-105). |
| `skills/<name>/SKILL.md` | User commands, invoked as `/gvidanto:<name>`. `start`, `pause`, `resume` and `config` run only when the user types them. Each skill pre-approves a fixed list of launcher commands, never the whole launcher; only `config` approves `config` (D-121), and a test pins the lists. |
| `hooks/hooks.json` | The plugin's hooks: `StopFailure` and `SessionStart`, each running `gvidanto hook` (D-120). They only record, for the session that holds a run and for the lease they first read (D-191), and ignore an event of a subagent or teammate. Beside the run they write a local snapshot outside the project (D-189). They are no safeguard: a host may not run them, and the hooks of 0.4.0 ignore a run of 0.5.0. `docs/PRIVACY.md` lists the fields they use; it changes with them. |
| `agents/<name>.md` | Role definitions, launched as `gvidanto:<name>`: `planner`, `implementer`, `reviewer`, and `expert` for disputes and analyses. |
| `gvidanto/` | Control module: Python 3.11+, standard library only. `gvidanto.SCHEMA_VERSION` is `state.SCHEMA` (9), which `state.py` alone sets. |
| `scripts/gvidanto.py` | Launcher. Skills call it through `${CLAUDE_PLUGIN_ROOT}`. |
| `templates/scheduled-task.md` | The wake-up template; the owner creates the scheduled task, Gvidanto never does. |
| `tests/` | `unittest` suite. `_support.py` holds the fakes; `_plan_forms.py` writes plans in every form with one phase that lost its marker, and knows what has to be read of them; `plan_corpus.json` holds whole plans and what `intake.py` reads of them. |
| `README.md`, `docs/GUIDE.md` | The public documents, in English (D-084). The README is also the text prepared for the listing (D-105, D-111). `tests/test_docs.py` checks every command, option, skill and agent they name. |
| `docs/PRIVACY.md`, `SECURITY.md` | What the plugin runs, sends and stores, and how to report a vulnerability (D-105). They change with the behaviour they describe. |
| `CONTRIBUTING.md` | The short version of this file for contributors: how to report a problem, checks, commit identity, privacy. |
| `.claude/CLAUDE.md` | This file: the instructions for working on the repository. It is not at the root, where the directory's validation fails on it, and it is not packaged (D-106, D-114). |
| `docs/SPEC.md` | Requirements with IDs (`R-…`). Read before changing behaviour. |
| `docs/PLAN.md` | The phases and their acceptance criteria (`P<n>-AC<m>`). |
| `docs/STATUS.md` | What is implemented and verified. |
| `docs/DECISIONS.md` | Decisions and their reasons. |
| `docs/COVERAGE-0.5.0.md` | The requirements of the 0.5.0 candidate (F01 to F43 and the rest) with their state, tests and evidence. |
| `docs/CAPABILITIES.md` | Verified capabilities, Local and Cloud. |
| `docs/VERIFICATION.md` | The verification report: live checks, simulations and scenarios not run of P4 in separate tables, and a section for each later phase. |

## Modules of `gvidanto/`

| Module | Role |
| --- | --- |
| `cli.py` | Commands: `doctor`, `actions`, `version`, `start`, `step`, `submit`, `status`, `pause`, `limit`, `model-report`, `resume`, `continue`, `answer`, `renew`, `order`, `replan`, `archive`, `report`, `history`, `demo`, `observe`, `package`, `acceptance`, `install-fallback`, `uninstall-fallback`, `config`, `hook`. `start` takes `--merge-method`, `--store-public`, `--history-public`, `--store-deploy-unknown`, `--timezone`, `--models`, `--strict-model` and `--recovery` among its options; `limit` takes `--until`, `--shared`, `--model` and `--reason`; `submit` takes `--model`; `start`, `step`, `submit`, `resume` and `continue` take `--manager-model`; `demo --handover` runs the handover scenario. |
| `engine.py` | The pure rule `next_action`, the handlers of submissions (a refused result is an entry of the journal, `result_refused`, counted from the journal alone: it changes no state, a busy store counts nothing and says so, the third in a row stops the run), the module's own actions (push, pull request, merge gate, merge, check after the merge), the lease, pause, the usage limit, the identifiers of issued actions and recovery. |
| `merging.py` | The part of the engine around the merge: the gate on fresh facts, the one merge request, waits outside the run, the check after the merge (mixed into `Engine`). |
| `closing.py` | What happens when the owner closes a run whose action is under way: nothing new is sent, what was sent is recorded (mixed into `Engine`, D-133). |
| `renewing.py` | The owner gives a right again that ended (`renew`): for the same run, repository and branch only (mixed into `Engine`, D-131). |
| `updating.py`, `gitupdate.py` | The part of the engine for what changes outside a run: updates of a phase branch, conflicts, commits and merges by somebody else, repaired checks after a merge, bounded technical attempts (mixed into `Engine`); the Git side of it. An answer from the history of a clone (a common commit, an ancestor) is read through `workspace.settled` and what is built on it, never from `merge-base` directly (D-183). |
| `planflow.py`, `planreview.py`, `planchange.py` | The part of the engine around the plan: how supplied stages are read, the independent check of a plan with its corrections, and a change of a plan with its approval (mixed into `Engine`); validation of the reports of that check; the comparison of two plans by a closed list of codes (D-140 to D-144). |
| `evidence.py`, `material.py` | What a phase has to show before its review (mixed into `Engine`); the kinds of changed files and the module's own checks of documents, translations and images (D-145). A file of an unknown kind is code. |
| `submissions.py`, `blocks.py` | The validators of a start request and of the Implementer's result; the stops of a run with their texts. Both moved out of `engine.py` to keep it under the size limit. |
| `rounds.py` | The part of the engine that takes reviews, disputes and analyses, begins a review round and decides what follows a failure (mixed into `Engine`). |
| `risk.py`, `routing.py` | Pure rules: how risky a change is, from what Git reports and from nothing an agent wrote; who reviews it, how many reviews a round needs, when a round passed and when the rounds of a phase are used up (D-124 to D-126). A new reason is a code in `risk.REASONS`. |
| `models.py`, `recovery.py`, `hooks.py` | The model policy of a run as pure rules (aliases, the built-in orders of the roles and risks, modes, when a passed-over model is used again); the part of the engine that names a model for an agent action, records limits by scope and recovers from them (mixed into `Engine`); what a hook of the host tells the module. The module never selects or verifies a model and never touches billing (D-117 to D-120, D-123). |
| `limitnote.py` | The note a hook leaves of a usage limit it could not save yet, and when it may be taken up (D-179). |
| `recoverylog.py` | Local snapshots for the diagnosis of a recovery, under `recovery/` of the settings directory: written after `start`, `step`, `submit`, `continue` and `resume` and by the hooks, read by nothing (D-189). No text, path or session identifier goes into one. `docs/PRIVACY.md` lists every trigger and field; it changes with them. |
| `holding.py`, `outbound.py` | Keeping the lease while the module works for long, through the beat of `proc.heartbeat`; the fence of every write beside the state (`_journal(..., holding=True)` for an entry only the holder of a lease in force may add, D-190), the one `lease_taken` of a lease that a handler puts on record in the middle of a command (D-191), the frame around each external request, and the answer of a command that lost the run (mixed into `Engine`, D-151, D-184); whether an earlier request may still take effect. A new write of the store takes `held=self._fence(state)`; a new external write goes through `_intend`, `_before_send` and `_request`. |
| `config.py`, `configcli.py` | The owner's settings: the closed list of keys and values, the layers (defaults, user, project, run options), the private store outside the project and the plugin, and the snapshot a start takes; the `config` command (D-121, D-127). |
| `defects.py` | Pure rules: when a disputed defect was decided before, by the defect, the code and the evidence, and what opens it again (D-156). |
| `experiments.py` | The proof of isolation and the run of an expert's experiment: an agreed check in `bwrap`, or nothing (D-158). |
| `fileops.py` | Renaming and deleting files for the Implementer: checks, all or none, undone after an interruption (D-154). |
| `loop.py`, `expert.py` | Loop protection: failures with their fingerprints, diagnostic methods, the counters and what follows them; validation of the expert's dispute and analysis reports. |
| `actions.py` | The closed list of actions and who performs each. |
| `state.py`, `store.py`, `branchstore.py`, `render.py` | State schema (9 since 0.5.0); the local store under `<project>/.gvidanto/`; the store on a service branch; the generated `PLAN.md`, `DECISIONS.md`, `STATUS.md`. |
| `stagewords.py` | The closed word lists by which `intake.py` knows a stage, in many languages. |
| `criterion.py` | Where a line names its own criterion ("Harvest. Done when: …"): its name and the criterion taken apart, and what only says that something is open (D-182). |
| `reading.py` | How a supplied plan was read, shown whole for the owner: every line that is neither a title nor a criterion in its own words, what is marked and recommended, the corrections by line, and the entries for the check of the plan (D-182). |
| `structure.py` | Whether a text repeats a form, without knowing a word of it: what makes a request a possible plan (D-187). No word list belongs here. |
| `intake.py`, `survey.py`, `plan.py`, `review.py`, `agentio.py` | Mode detection; questions, answers and rights; plan and review-report validation; reading an agent's result. |
| `briefs.py`, `guide.py` | Texts for the agents and for the Manager. |
| `workspace.py`, `verify.py` | The allowed Git writes, the phase work tree, clean checkouts; running the agreed checks. |
| `github.py`, `ghrest.py`, `sim.py`, `ghapi.py` | The GitHub interface, its REST implementation through `gh api`, its simulator (which merges for real into its local origin, in a clone of its own), the REST transport and read-only reader. |
| `triggers.py` | Which workflows can report on a commit, from the triggers in their files; what is not understood in full proves nothing (D-129). |
| `gate.py`, `ciwait.py`, `grants.py`, `journal.py`, `lease.py`, `observe.py` | The merge gate, waiting for remote results, rights with scope and expiry, the journal of external writes, the lease of a run, the read-only look at a pull request. |
| `gitio.py`, `proc.py`, `paths.py` | Read-only Git, starting programs, locating the plugin and the project. |
| `scripted.py`, `demo.py`, `handover.py` | Scripted stand-ins for the roles, the offline demo of two merged phases, and the handover of a run to a fresh clone and a new session. |
| `package.py`, `acceptance.py` | The reproducible zip of the plugin; the offline acceptance scenarios with the network guard of `proc.py` on. |
| `runindex.py` | Pure rules: whether the list of runs, the states and the journals agree, which run is provably open or closed, damaged journal lines, a state older than its journal, and the texts that say what to do (D-186). |
| `locks.py` | Who holds a lock file: a running, an ended, a remote or an unknown process (D-161); giving a lock back, only with its own token, also when the file cannot be removed (D-188). |
| `quarantine.py`, `partial.py`, `repair.py` | Leftovers of interrupted commands: directories noted while they are made and moved aside; a phase work tree whose creation was cut off; the scan and the repairs of `doctor --fix` and of a start or resume (D-162, D-166). |
| `beginning.py` | The directory of a run while its start stores it, and what a start left that was cut off (D-185). |
| `writing.py` | The one way a file reaches the disk: every byte counted, whole or not at all, and what a killed process left (D-185). A test refuses a write that goes past it. |
| `transaction.py` | One change of the files of an installation as a whole, with a journal and a roll-back, and when two files count as the same (D-163, D-164). |
| `report.py` | The read-only run report (`report`, `/gvidanto:report`) and its shareable summary, built from an allowlist (D-091). |
| `history.py` | The history of the runs: the texts and files of the export under `.gvidanto/history/`, its index, its retention, the intent of an export under way, and the read-only `history` command (D-168 to D-171). The store decides when it is written and whether it may go to a service branch. |
| `zones.py` | The time zone in which times are shown to a person. Stored times and files are UTC. |
| `fallback.py` | The fallback installation into a project's `.claude/` (`install-fallback`, `uninstall-fallback`) and the check that the plugin is not enabled as well. |
| `doctor.py`, `clock.py`, `textutil.py`, `errors.py` | Diagnostics and small shared helpers. |

## Checks

Run all of them from the repository root before opening or updating a pull
request, and report the real results in the pull request, sanitized as
"Commit identity and privacy" describes.

```
python -m unittest discover -s tests
claude plugin validate .
python scripts/gvidanto.py doctor --allow-self
python scripts/gvidanto.py demo
```

Before a release candidate, also run the offline acceptance suite (it runs
the whole suite once more, the demo, the handover and the package check with
the network switched off) and build the package twice:

```
python scripts/gvidanto.py acceptance
python scripts/gvidanto.py package --out <dir>
```

`claude plugin validate .` checks the manifest and the marketplace file and
passes without a warning, also with `--profile directory --strict`, which
adds the checks of the plugin directory that can run locally and fails on any
warning: these instructions live in `.claude/` and not at the plugin root
(D-106, D-114). Run the strict form too before a release candidate. Run `claude
plugin ...` commands only with `CLAUDE_CONFIG_DIR` pointing at a temporary
directory, so that your own configuration is never changed.

Run the suite on every installed Python from 3.11 up (for example
`py -3.12 -m unittest discover -s tests`). Never report a test that was not
run as passed. The suite needs Git 2.32 or newer on `PATH` and nothing else:
no network, no GitHub CLI, no account. It builds real temporary repositories
and takes several minutes on Linux and half an hour and more on Windows;
while working on one module run its own tests
(`python -m unittest discover -s tests -p "test_gate.py"`) and the whole
suite before a pull request. The tests of the engine are split by behaviour
into `tests/test_engine_prepare.py`, `test_engine_execute.py`,
`test_engine_merge.py`, `test_engine_store.py` and `test_engine_loop.py`,
with `test_engine_modes.py`, `test_engine_storage.py` and
`test_engine_concurrency.py` for what a second `start` may do, where a task
is kept and what two sessions of one checkout leave to each other,
`test_engine_recovery.py` for models, limits and recovery,
`test_engine_races.py` for two sessions as two processes and the requests they send,
`test_engine_waits.py` for the times a limit is tried again and the lease
during long work, and
`test_engine_review.py` for the choice of the reviewer, two reviews in a
round and the ceiling of rounds, `test_engine_plan.py` for the check and the change of a
plan and for what a phase has to show, `test_engine_replan.py` for a change of the
plan during a review, `test_engine_sections.py` for a phase of a supplied plan no rule reads, `test_engine_updates.py` for a moved target,
conflicts and what somebody else does to a pull request, `test_engine_shallow.py`
for a clone that lacks part of the history or of the files, `tests/test_reading.py` for the reading the owner confirms, `tests/test_structure.py` for parts with invented labels, `test_engine_records.py` for a journal
that was cut off and the copy of a supplied plan, `test_engine_damage.py` for a
damaged journal, a lost list of runs, a state that was put back, a stale review file and records that cannot be read (`-p "test_engine_*.py"`
runs all of them);
their scenarios and doubles are in `tests/_engine_support.py`. The model
rules are tested in `tests/test_models.py`, the risk of a change in `tests/test_risk.py`, the
rules of review rounds in `tests/test_routing.py`, disputes, replaced reviewers
and file operations in `tests/test_engine_disputes.py`, `tests/test_defects.py`,
`tests/test_experiments.py` and `tests/test_fileops.py`, the settings in
`tests/test_config.py` and `tests/test_configcli.py`, the hooks in
`tests/test_hooks.py` (with the snapshots of `recoverylog.py` and what is saved between the read and the write of a hook), the release of locks in `tests/test_lock_release.py`, the writer in `tests/test_writing.py` and real processes on a full disk or killed in the
middle in `tests/test_full_disk.py`. A new engine
test goes into the module of its behaviour, and no source file reaches 256 KiB: the plugin directory flags
such a file for review, and a test keeps the limit.

## Rules of this repository

- Standard library only. A dependency needs an entry in `docs/DECISIONS.md`.
- External programs are started through `gvidanto/proc.py` with an argument
  vector. No shell, no command built from strings. Programs are found through
  absolute `PATH` entries only, never in the current directory.
- Git is read through `gvidanto/gitio.py`. Its read-only list names every
  allowed option; a new read needs a new entry and a test, not a wider rule.
- Git is changed only through `GitWrite` in `gvidanto/workspace.py`. Its list
  names every allowed command form; the user's checkout is never changed. The
  target branch changes only through the merge of a pull request, sent
  through the GitHub interface (D-057); the simulator's merge runs in a clone
  of its own (D-062).
- What a user wrote travels in files. A command line holds only values the
  module made itself.
- Settings are a closed vocabulary (`gvidanto/config.py`), stored outside the
  repository and the plugin. No test may read the developer's own settings:
  `tests/_support.py` sets `GVIDANTO_CONFIG_HOME` to a temporary directory.
- Every handler of the engine works on a copy and saves once; a refused
  submission changes no byte of the run. Every module action can be repeated
  after an interruption.
- The scripted roles are for the demo and for tests. A run with them is never
  reported as a check of an agent.
- GitHub is reached only through REST with `gh api`: explicit method, host and
  repository, explicit pagination, checked status and structure. No GraphQL,
  `gh pr` or `gh issue`. Paths are built with `RepoRef.api()`, which refuses
  dot segments.
- No top-level `bin/` directory: claude.ai refuses such a plugin.
- `.gitattributes` holds no attribute that rewrites file contents (D-107):
  nothing converts line endings, so commit text files with LF. A test reads
  every source file for a carriage return.
- A public text says what the code does. When behaviour changes, change
  `README.md`, `docs/GUIDE.md` and `docs/PRIVACY.md` in the same pull request.
- The module finds its own files relative to itself and receives the user's
  project as a separate, validated path.
- Code, identifiers, commit messages and pull requests are in English.
- One phase, one branch, one pull request. Fixes go into the same pull request.
  Every review round uses a new context. A new head needs a new review.
- No workflow files are added. **Nothing is published without the owner's
  fresh, explicit approval for that action** (D-112, which withdraws the
  authorisation of D-090): no submission to the official Claude plugin
  directory, no upload of submission material, no publication, no GitHub
  release, no release tag and no external announcement. Development, testing,
  documentation, preparation, local packaging and readiness checks need no
  further approval. No document claims a listing. The licence is MIT
  (`LICENSE`, D-080).
- Nothing private goes into the repository, see "Commit identity and privacy"
  below. Examples are synthetic.
- The action list in `gvidanto/actions.py` and the table in `docs/SPEC.md`
  section 5 change together; a test compares them.

## Commit identity and privacy

The repository is public, and so are its branches, its pull requests and the
metadata of every commit. Public history must not carry a personal address
(D-012). A commit that was pushed stays reachable on GitHub after its branch
is rewritten or deleted, so the check comes before the push, every time.

1. Before the first commit in a clone, set the identity for this clone only.
   Never change the global configuration.

   ```
   git config --local user.name "<GitHub login>"
   git config --local user.email "<ID>+<login>@users.noreply.github.com"
   ```

   The maintainer's commits use
   `George2012 <1042464+George2012@users.noreply.github.com>`. Every other
   contributor uses the noreply address of their own GitHub account (GitHub:
   Settings, Emails).
2. Check what Git will really use. The variables `GIT_AUTHOR_NAME`,
   `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME` and `GIT_COMMITTER_EMAIL`, an
   option `git -c` and `--author` all override the configuration. Both lines
   must show the noreply address:

   ```
   git var GIT_AUTHOR_IDENT
   git var GIT_COMMITTER_IDENT
   ```

3. Before every push, list every commit the push would add, not only `HEAD`:

   ```
   git fetch origin
   git log HEAD --not --remotes=origin --format="%h %an <%ae> | %cn <%ce>"
   git log HEAD --not --remotes=origin --format="%ae%n%ce" | sort -u
   git log HEAD --not --remotes=origin --format=%B | grep "@"
   ```

   The first `git log` shows the author and the committer of each commit of
   the checked-out branch that the remote does not hold, the second each
   address once, the third the addresses in messages and trailers such as
   `Co-Authored-By`. To push another branch, name it in place of `HEAD`. The
   last two commands need a POSIX shell, on Windows Git Bash. Every address
   must end in `@users.noreply.github.com`.
   The only others allowed are `noreply@github.com` as the committer of a
   commit GitHub made and `noreply@anthropic.com` in a trailer. When any other
   address shows, do not push: make the commits again first. For your own
   commits that is
   `git rebase <base> --exec "git commit --amend --no-edit --reset-author"`.
   It resets the author and the committer only: an address in a message or a
   trailer needs the message written again (`git commit --amend`, or
   `git rebase -i <base>` with `reword`). Run the three commands again
   afterwards, and once more after any later amend.
4. Do not create commits through an interface that sets the identity itself (a
   web editor, a merge button, an API call, an integration with its own
   configuration) unless you checked that it uses the noreply address. On
   GitHub, "Keep my email addresses private" and "Block command line pushes
   that expose my email" (Settings, Emails) are the account settings for this.

The same holds for everything else that is published: files, commit messages,
pull requests, issues and comments.

- No tokens, keys, passwords or other credentials, and no output that
  contains them.
- Evidence is sanitized before it is published. `doctor`, a test failure, a
  traceback and Git print local paths, user and machine names, repository
  names, account names and addresses: replace each with a placeholder such as
  `<path>`, `<user>` or `<owner/repository>`. Keep what proves the result: the
  command, the versions, the counts, the statuses, the error codes and the
  SHAs of this repository. Never change a result while sanitizing it, and say
  that the output was sanitized. The output of the identity commands above is
  read, not published.
- No personal addresses, real names that were not published on purpose,
  telephone numbers, local paths or machine names, and no account identifiers
  other than a GitHub login and its noreply address.
- No material from other projects and no private notes: what is not about how
  the plugin works stays outside the repository.
- Examples are synthetic: fictional projects and repositories, and addresses
  under `example.com` or `.invalid`.

## Continuing in a new session

Follow "Continuing in a new session" at the end of `docs/PLAN.md`. Progress
notes live on the branch `claude/gvidanto-state/build`. GitHub is the source
of truth for branches, pull requests and merges.
