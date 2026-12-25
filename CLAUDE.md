# Gvidanto

A Claude Code plugin. The repository root is the plugin root.

## Map

| Path | What it is |
| --- | --- |
| `.claude-plugin/plugin.json` | Plugin manifest. Its version equals `gvidanto.__version__`. |
| `.claude-plugin/marketplace.json` | The repository as a marketplace named `gvidanto` with the one plugin (D-081). |
| `.claude-plugin/icon.png` | Plugin icon, found by the validator without a manifest entry (D-088). |
| `skills/<name>/SKILL.md` | User commands, invoked as `/gvidanto:<name>`. |
| `agents/<name>.md` | Role definitions, launched as `gvidanto:<name>`: `planner`, `implementer`, `reviewer`, and `expert` for disputes and analyses. |
| `gvidanto/` | Control module: Python 3.11+, standard library only. |
| `scripts/gvidanto.py` | Launcher. Skills call it through `${CLAUDE_PLUGIN_ROOT}`. |
| `templates/scheduled-task.md` | The wake-up template; the owner creates the scheduled task, Gvidanto never does. |
| `tests/` | `unittest` suite. `_support.py` holds the fakes. |
| `README.md`, `docs/GUIDE.md` | The public documents, in English (D-084). `tests/test_docs.py` checks every command, option, skill and agent they name. |
| `docs/SPEC.md` | Requirements with IDs (`R-…`). Read before changing behaviour. |
| `docs/PLAN.md` | The phases and their acceptance criteria (`P<n>-AC<m>`). |
| `docs/STATUS.md` | What is implemented and verified. |
| `docs/DECISIONS.md` | Decisions and their reasons. |
| `docs/CAPABILITIES.md` | Verified capabilities, Local and Cloud. |
| `docs/VERIFICATION.md` | The verification report: live checks, simulations and scenarios not run of P4 in separate tables, and a section for each later phase. |

## Modules of `gvidanto/`

| Module | Role |
| --- | --- |
| `cli.py` | Commands: `doctor`, `actions`, `start`, `step`, `submit`, `status`, `pause`, `limit`, `resume`, `continue`, `answer`, `order`, `archive`, `report`, `demo`, `observe`, `package`, `acceptance`, `install-fallback`, `uninstall-fallback`. `start` takes `--merge-method`, `--store-public` and `--store-deploy-unknown` among its options; `limit` takes `--until`; `demo --handover` runs the handover scenario. |
| `engine.py` | The pure rule `next_action`, the handlers of submissions, the module's own actions (push, pull request, merge gate, merge, check after the merge), the lease, pause, the usage limit, the identifiers of issued actions and recovery. |
| `loop.py`, `expert.py` | Loop protection: failures with their fingerprints, diagnostic methods, the counters and what follows them; validation of the expert's dispute and analysis reports. |
| `actions.py` | The closed list of actions and who performs each. |
| `state.py`, `store.py`, `branchstore.py`, `render.py` | State schema; the local store under `<project>/.gvidanto/`; the store on a service branch; the generated `PLAN.md`, `DECISIONS.md`, `STATUS.md`. |
| `intake.py`, `survey.py`, `plan.py`, `review.py`, `agentio.py` | Mode detection; questions, answers and rights; plan and review-report validation; reading an agent's result. |
| `briefs.py`, `guide.py` | Texts for the agents and for the Manager. |
| `workspace.py`, `verify.py` | The allowed Git writes, the phase work tree, clean checkouts; running the agreed checks. |
| `github.py`, `ghrest.py`, `sim.py`, `ghapi.py` | The GitHub interface, its REST implementation through `gh api`, its simulator (which merges for real into its local origin, in a clone of its own), the REST transport and read-only reader. |
| `gate.py`, `ciwait.py`, `grants.py`, `journal.py`, `lease.py`, `observe.py` | The merge gate, waiting for remote results, rights with scope and expiry, the journal of external writes, the lease of a run, the read-only look at a pull request. |
| `gitio.py`, `proc.py`, `paths.py` | Read-only Git, starting programs, locating the plugin and the project. |
| `scripted.py`, `demo.py`, `handover.py` | Scripted stand-ins for the roles, the offline demo of two merged phases, and the handover of a run to a fresh clone and a new session. |
| `package.py`, `acceptance.py` | The reproducible zip of the plugin; the offline acceptance scenarios with the network guard of `proc.py` on. |
| `report.py` | The read-only run report (`report`, `/gvidanto:report`) and its shareable summary, built from an allowlist (D-091). |
| `fallback.py` | The fallback installation into a project's `.claude/` (`install-fallback`, `uninstall-fallback`) and the check that the plugin is not enabled as well. |
| `doctor.py`, `clock.py`, `textutil.py`, `errors.py` | Diagnostics and small shared helpers. |

## Checks

Run all of them from the repository root before opening or updating a pull
request, and quote the real output in the pull request.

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
passes with one expected warning: this file sits at the plugin root and is not
loaded as plugin context, which is intended. Run `claude
plugin ...` commands only with `CLAUDE_CONFIG_DIR` pointing at a temporary
directory, so that your own configuration is never changed.

Run the suite on every installed Python from 3.11 up (for example
`py -3.12 -m unittest discover -s tests`). Never report a test that was not
run as passed. The suite needs Git on `PATH` and nothing else: no network, no
GitHub CLI, no account. It builds real temporary repositories and takes a few
minutes; while working on one module run its own tests
(`python -m unittest discover -s tests -p "test_gate.py"`) and the whole
suite before a pull request. The tests of the engine are split by behaviour
into `tests/test_engine_prepare.py`, `test_engine_execute.py`,
`test_engine_merge.py`, `test_engine_store.py` and `test_engine_loop.py`
(`-p "test_engine_*.py"` runs all five); their scenarios and doubles are in
`tests/_engine_support.py`. A new engine test goes into the module of its
behaviour, and no source file reaches 256 KiB: the plugin directory flags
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
- The module finds its own files relative to itself and receives the user's
  project as a separate, validated path.
- Code, identifiers, commit messages and pull requests are in English.
- One phase, one branch, one pull request. Fixes go into the same pull request.
  Every review round uses a new context. A new head needs a new review.
- No workflow files, tags or GitHub releases are added. Submission to the
  official Claude plugin directory and publication of a version happen only
  by an owner decision (D-090), never automatically; no document claims a
  listing. The licence is MIT (`LICENSE`, D-080).
- Nothing private goes into the repository: no tokens, local paths, personal
  addresses or material from other projects. Examples are synthetic.
- The action list in `gvidanto/actions.py` and the table in `docs/SPEC.md`
  section 5 change together; a test compares them.

## Continuing in a new session

Follow "Continuing in a new session" at the end of `docs/PLAN.md`. Progress
notes live on the branch `claude/gvidanto-state/build`. GitHub is the source
of truth for branches, pull requests and merges.
