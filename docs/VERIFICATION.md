# Verification report

What was checked for phase P4 (P4-AC8), in three separate tables: checks that
ran for real, checks that ran against simulations, and scenarios that were not
run, with the exact steps to run them. A simulation is never counted as a live
check, and a scenario that was not run is `NOT_RUN`, never `PASS`. The
per-environment summary is in [CAPABILITIES.md](CAPABILITIES.md), the state of
every criterion in [STATUS.md](STATUS.md).

## Environment

| | |
| --- | --- |
| Operating system | Windows 11 (build 26300), one developer workstation |
| Python | 3.12.10, 3.13.12, 3.14.3, 3.15.0rc2 (from the Windows launcher `py`) |
| Git | 2.39.2 (Git for Windows) |
| Claude Code | 2.1.351 |
| Not available | Python 3.11, macOS, Linux, a cloud session (Claude Code on the web) |

Paths below are placeholders: `<scratch>` is a temporary directory of the
machine, `<config>` a temporary Claude configuration directory, `<project>` a
throw-away Git repository.

## 1. Live checks

Real programs on this machine, a real Claude Code, and in the earlier phases
the real GitHub repository of this project.

| Check | What ran | Result |
| --- | --- | --- |
| Installation and removal from a local marketplace | Claude Code 2.1.351 with `CLAUDE_CONFIG_DIR=<config>`, a new temporary directory whose path has a space and a non-ASCII letter, so the user's own configuration was never read or written. The package of this tree was unpacked into a folder whose path has a space and non-ASCII letters, and from its parent: `claude plugin marketplace add ./gvidanto`; `claude plugin marketplace list`; `claude plugin install gvidanto@gvidanto`; `claude plugin list`; `claude plugin details gvidanto`; `claude plugin disable gvidanto@gvidanto`; `claude plugin uninstall gvidanto@gvidanto`; `claude plugin marketplace remove gvidanto` | PASS. "Successfully added marketplace: gvidanto (declared in user settings)", source a folder; "Successfully installed plugin: gvidanto@gvidanto (scope: user)"; listed as `gvidanto@gvidanto` 0.1.0, user scope, enabled; details: skills (6) `continue`, `doctor`, `pause`, `resume`, `start`, `status`, agents (4) `expert`, `implementer`, `planner`, `reviewer`; disabled, then uninstalled, then the marketplace removed, each confirmed by the list commands. Afterwards `settings.json` holds `{"enabledPlugins": {}, "extraKnownMarketplaces": {}}`, `plugins/installed_plugins.json` no plugin and `plugins/known_marketplaces.json` no marketplace. Left behind by Claude Code, not by Gvidanto: the cached copy under `plugins/cache/gvidanto/gvidanto/0.1.0/`, marked with an `.orphaned_at` file for Claude Code's own clean-up, and the entry `gvidanto@gvidanto` in the list `declinedPlugins` of `<config>/.claude.json` |
| The user's own Claude configuration untouched | SHA-256 of `settings.json`, `plugins/installed_plugins.json` and `plugins/known_marketplaces.json` of the real configuration, taken before the first `claude` command of this part and again after the last one | Unchanged, all three files |
| Manifest and marketplace validation | `claude plugin validate .`, `claude plugin validate .claude-plugin/marketplace.json`, `claude plugin validate .claude-plugin/plugin.json` | PASS. `.`: "Validation passed with warnings": the root `CLAUDE.md` is not plugin context (expected; it is a development note), and the catalogue check reports that no icon is set. The marketplace file: "Validation passed". The licence warning of part A is gone (`LICENSE`, MIT) |
| The fallback as a directory of Claude Code definitions | `install-fallback` into a temporary project whose path has a space and a non-ASCII letter, then `claude plugin validate` on its `.claude`, `.claude/skills` and `.claude/agents` | PASS, "Validation passed". Then, from the installed copy: `doctor --offline` (`plugin.copies` PASS), `status`, `start --simulate` (the guide names the launcher inside `.claude/gvidanto/`), `continue` (`NOT_CONTINUED`), and `uninstall-fallback`, after which only the project's own files were left |
| The package from a path with spaces | `package` twice from the same commit into two folders; the zip unpacked into a folder with a space and non-ASCII letters; `python <unpacked>/scripts/gvidanto.py --help` and `demo` run from another directory | PASS. Both builds: 59 files, the same bytes, SHA-256 `15fa9ab18f8ae891d2ff0c0a43a11642cea919d59fad0fe33ce3f9351412a403` (the packaged files as of commit `255ba9b`; the later commits of this part change no packaged file). `--help` exit 0; the demo ends "Result: OK" with both squash merges on the target of its local origin |
| The plugin loaded with `--plugin-dir` | Phase P0 and P1: a separate Claude Code session ran `/gvidanto:doctor` against a fresh clone, and a session on a small model ran `/gvidanto:start --simulate` with the three roles as real subagents | PASS, recorded in [CAPABILITIES.md](CAPABILITIES.md). Not repeated in this part |
| REST reads of this repository | Phases P0 to P2: `doctor` and `observe` read the repository, its rules, pull requests, checks, workflows and deployments through `gh api` | PASS, recorded in [CAPABILITIES.md](CAPABILITIES.md) ("Live reads of this repository") |
| REST writes of this repository | Phase P2: a pull request and a comment created through the module's `RestGitHub` | PASS, recorded in [CAPABILITIES.md](CAPABILITIES.md) ("Live writes") |
| Development merges of this repository | Each phase's pull request was merged by the owner's reviewed fast-forward push (D-019) | Done for P0 to P3. **This does not show the module's merge**: no merge request of the module (`PUT …/pulls/{n}/merge`) was sent to GitHub |

## 2. Simulations

The real module against scripted roles, local bare repositories as origins,
the pull-request simulator, recorded REST answers and a fake clock. They show
the module, not an agent, GitHub or a cloud.

| Check | How | Result |
| --- | --- | --- |
| Whole suite | `py -3.12 -m unittest discover -s tests` and `py -3.15 -m unittest discover -s tests` | 1533 tests, OK on both (no test skipped), at the commit that added this report |
| Offline acceptance | `python scripts/gvidanto.py acceptance` with the network guard: the scenarios `unit` (the suite), `demo`, `handover` and `package` | "Result: OK (4 of 4 scenarios passed)", no network attempt recorded; the `package` scenario gave the SHA-256 above twice |
| Two-phase demo | `python scripts/gvidanto.py demo`: a review finding fixed with a regression test in the same simulated pull request, a second review on the new commit, a squash merge into a local origin, a check after the merge, the second phase from the updated target | "Result: OK"; `tests/test_demo.py` (`SequenceTest`, `ClaimsTest`) |
| Handover to a fresh clone | `python scripts/gvidanto.py demo --handover`: the run's state on a service branch of a local origin, the first checkout deleted, a new session in a fresh clone finishes the second phase | "Result: OK"; `tests/test_handover.py` (`HandoverTest`) |
| R-ACC-1 free goal | Survey, answers, plan, implementation in that order; different answers give different criteria; a ready plan keeps its IDs and criteria; a right of the last phase is asked first | `tests/test_engine.py` `GoalOrderTest`, `AnswersShapeThePlanTest`, `PlanModeTest` (`test_a_right_of_the_last_phase_is_asked_before_the_first_phase`); `tests/test_demo.py` `AnswersTest`; `tests/test_plan.py` `GoalPlanTest`, `SuppliedPlanTest` |
| R-ACC-2 two phases | The finding, the regression test in the same pull request, a new review run on the new head, the second phase from the updated base, an honest first-time pass | `tests/test_demo.py` `SequenceTest`; `tests/test_engine.py` `ExecutionTest`, `AfterMergeTest`, `GateTest` |
| R-ACC-3 no premature merge | A new commit after `PASS`, a base change, a conflict, a missing result, a CI failure, a stale check, an unavailable endpoint, fake `APPROVED` text; a permitted project without remote CI passes | `tests/test_gate.py` `DecideTest`, `FakeTextTest`; `tests/test_engine.py` `GateTest`, `StaleGateDecisionTest` |
| R-ACC-4 no duplicates | Two managers at once, a crash after the pull request was created, a lost merge answer, a new session, a pause not lifted by an event, a foreign pull request or one closed without a merge | `tests/test_engine.py` `LeaseTest`, `RecoveryTest`, `UnconfirmedMergeTest`, `PauseMergeTest`, `ContinueTest`, `ForeignPullTest`, `ExternalMergeTest`; `tests/test_branchstore.py` `TwoCheckoutsTest`; `tests/test_handover.py` `HandoverTest` |
| R-ACC-5 rights and archived runs | An archived run with an appointed reviewer does not delay a new run; a mandatory approval, an unapproved deployment, paid CI and an expired right stop their action; a second run inherits no right | `tests/test_engine.py` `LeaseTest` (`test_an_archived_run_with_an_appointed_reviewer_does_not_delay_a_new_one`), `GateTest`, `BackendTest`, `LanguageAndSeparationTest` (`test_a_second_run_inherits_no_question_grant_or_agreed_check`); `tests/test_gate.py` `PermitTest` |
| R-ACC-6 recoverable stops | An error after a merge, a long idle time, a usage limit, a disputed finding, a repeating error, an impossible wake-up | `tests/test_engine.py` `AfterMergeTest`, `IdleTest`, `LimitTest`, `DisputeTest`, `LoopProtectionTest`, `NoWakeUpTest`, `OwnerAnswerTest` |
| R-ACC-7 local and cloud, move between environments | The move by state on a service branch, without the old session | `tests/test_handover.py` `HandoverTest` (local origin). The cloud half is in the third table |
| R-ACC-8 survey and inputs | Partial answers and a new session, silence, a wake-up and delegation grant nothing, a plan-only run, a language switch, a specification without phases in a file, a numbered list, a supplied plan with given stages, a new run of another user | `tests/test_engine.py` `AskTest`, `PauseTest` (`test_a_pause_while_asking_keeps_the_questions`), `PersistenceTest`, `LanguageAndSeparationTest`, `PlanModeTest`; `tests/test_survey.py` `ApplyAnswersTest`, `StoredQuestionsTest`; `tests/test_intake.py` `ModeTest`, `StageTest`, `LoadPlanFileTest`; `tests/test_plan.py` `SuppliedPlanTest` |
| Fallback installation | Install, removal, a repeated install, an interrupted one, foreign files, an enabled plugin in each settings scope, the launcher of the copy | `tests/test_fallback.py` |
| Documentation against the code | Every launcher command and option, every skill and agent named in `README.md` and `docs/GUIDE.md`, in both directions | `tests/test_docs.py` |
| Skills only the owner starts | `start`, `pause` and `resume` carry `disable-model-invocation: true` | `tests/test_definitions.py` (`test_only_the_owner_starts_pauses_or_resumes_a_run`) |
| Python 3.11 grammar | Every source parsed with `ast.parse(..., feature_version=(3, 11))` and an f-string scan | `tests/test_package.py`; a parse, not a run |

## 3. Not run

Each scenario below needs something this development did not have or did not
do. The steps are the ones to run.

| Scenario | Why not run | Exact steps |
| --- | --- | --- |
| Installation from the GitHub repository | The branch of this part is not pushed or merged; nothing is published from it | 1. After the merge, in a terminal with a new configuration directory: `claude plugin marketplace add George2012/gvidanto`, then `claude plugin install gvidanto@gvidanto`. 2. `claude plugin list` shows `gvidanto@gvidanto` enabled; `claude plugin details gvidanto` lists six skills and four agents. 3. In a new session in a repository: `/gvidanto:doctor`, ending "Nothing was changed." 4. `claude plugin uninstall gvidanto@gvidanto` and `claude plugin marketplace remove gvidanto`; the list is empty again |
| Cloud session (Claude Code on the web) | Not available to this development | 1. On claude.ai/customize/plugins add the marketplace `George2012/gvidanto` and turn on `gvidanto`. 2. Start a new cloud session on a repository of yours. 3. Run `/gvidanto:doctor`: expected session kind `cloud`, `env.graphql` `UNSUPPORTED`, `github.repo` and `github.target` `PASS`. 4. For the fallback route instead: commit the result of `install-fallback` to the repository, start a new cloud session, and `/gvidanto-doctor` should be listed and run |
| Live merge by the module | No run of the module reached the merge on GitHub; the development merges follow D-019 | 1. A throw-away repository on GitHub without workflows, deployments or required approvals. 2. `/gvidanto:start <a small goal>` with the rights to push, open a pull request and merge granted in the answers. 3. Expected: one pull request, one `PUT …/pulls/{n}/merge` with the reviewed head SHA, the merge commit on the target, the check after the merge on it, and the journal `.gvidanto/projects/<run>/events.jsonl` showing each external write once |
| A real Claude usage limit | No session of this development reached one | 1. During a run in a session close to its limit, let the limit stop it. 2. `python <plugin>/scripts/gvidanto.py limit --until <the reset time>`. 3. `/gvidanto:status` shows the limit and its time; after the reset `/gvidanto:resume` takes the result issued before the limit once |
| A real wake-up by a scheduled task | No scheduled task was created (D-077) | 1. Create a scheduled task from `templates/scheduled-task.md` for a repository with a run waiting on CI. 2. At its next run the task calls `/gvidanto:continue`. 3. Expected: a run held by no session continues; a paused, limited or archived run is answered `NOT_CONTINUED` and nothing changes |
| `disable-model-invocation` in a session | The validator does not check frontmatter keys | 1. In a session with the plugin, ask in words "start a Gvidanto run for X". 2. Expected: Claude does not invoke `start` itself and points to `/gvidanto:start`; `/gvidanto:doctor` and `/gvidanto:continue` may still be invoked in words |
| The fallback loaded by a live session | Only validated as a directory and run through its launcher | 1. `install-fallback --project <project>`. 2. Start Claude Code in `<project>` without the plugin. 3. `/gvidanto-doctor` is offered and reports `plugin.copies` PASS |
| macOS and Linux | No such machine | `python3 -m unittest discover -s tests`, `python3 scripts/gvidanto.py acceptance`, then the installation steps of the first table |
| Python 3.11 itself | Not installed | `python3.11 -m unittest discover -s tests` and `python3.11 scripts/gvidanto.py acceptance` |
