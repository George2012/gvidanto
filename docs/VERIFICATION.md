# Verification report

What was checked for phase P4 (P4-AC8), in three separate tables, for
phase P5 in its own section (section 4), for the pilot of phase P6 in
section 5, for the first cloud sessions of phase P7 in section 6, for
the scheduled recovery of phase P7 in section 7, for the hardening of
phase P8 in section 8, for the supervised live run of version 0.1.3 in
section 9, for Linux on the commit of version 0.1.4 in section 10 and for
phase P9 (version 0.2.0, on the tree before its rebase onto version
0.1.5) in section 11, for the models, usage limits and settings of
version 0.3.0 in section 12, for the reviews of version 0.4.0 in
section 13 and for version 0.5.0 in section 14, with a procedure for
Windows. The P4
tables are checks that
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
| Claude Code | 2.1.351; 2.1.358 for phase P9 (section 11) |
| Not available | macOS. Python 3.11 and Linux only in cloud sessions: P5 (section 4) and version 0.1.4 (section 10) |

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
| Manifest and marketplace validation | `claude plugin validate .`, `claude plugin validate .claude-plugin/marketplace.json`, `claude plugin validate .claude-plugin/plugin.json` | PASS. `.`: "Validation passed with warnings": the root `CLAUDE.md` is not plugin context (expected; it is a development note). Since D-088 the catalogue check finds the icon and reports nothing. The marketplace file: "Validation passed". The licence warning of part A is gone (`LICENSE`, MIT) |
| The fallback as a directory of Claude Code definitions | `install-fallback` into a temporary project whose path has a space and a non-ASCII letter, then `claude plugin validate` on its `.claude`, `.claude/skills` and `.claude/agents` | PASS, "Validation passed". Then, from the installed copy: `doctor --offline` (`plugin.copies` PASS), `status`, `start --simulate` (the guide names the launcher inside `.claude/gvidanto/`), `continue` (`NOT_CONTINUED`), and `uninstall-fallback`, after which only the project's own files were left |
| The package from a path with spaces | `package` twice from the same commit into two folders; the zip unpacked into a folder with a space and non-ASCII letters; `python <unpacked>/scripts/gvidanto.py --help` and `demo` run from another directory (the `package` scenario of `acceptance`) | PASS. Both builds from commit `47d381f` ("Phase 4: answer review round 4"), once with Python 3.12 and once with 3.15 into folders with a space and a non-ASCII letter in their names, and twice more inside `acceptance`: 59 files, the same bytes, SHA-256 `de0c43589801edb4cc0d7f47dba9259033e8bc5e0c177aa27849cd019a764b91`. The only later commit records these results and changes `docs/VERIFICATION.md` and `docs/STATUS.md` alone, which the package does not contain. Since the icon (D-088, commit `567ce53`) the package has 60 files; built from `567ce53` once with Python 3.12 and once with 3.15 into a folder with `ü`: the same bytes, SHA-256 `781a505c1aed2ac27733bf52d1f7cacf44c32f93a976105d20761f74ee857213`, the icon stored unchanged as `gvidanto/.claude-plugin/icon.png`. `--help` exit 0; the demo ends "Result: OK" with both squash merges on the target of its local origin |
| The fallback loaded by a live session | Review round 1 of P4, finding 8. `install-fallback --project "<scratch>/f8 fallback project"` (a new Git repository whose path has a space), then in that folder `claude -p --model haiku --output-format stream-json --verbose --max-turns 1 "Reply OK."` with the user's own Claude Code 2.1.351 and no permission bypass; the first `system`/`init` event read; then `uninstall-fallback` | PASS. The `init` event lists the slash commands and skills `gvidanto-continue`, `gvidanto-doctor`, `gvidanto-pause`, `gvidanto-resume`, `gvidanto-start`, `gvidanto-status` and the agents `gvidanto-expert`, `gvidanto-implementer`, `gvidanto-planner`, `gvidanto-reviewer`; the answer was "OK" (`result` `success`). `uninstall-fallback` removed 92 files and directories; the project held only its `.git` afterwards. No trust dialog was asked for |
| `disable-model-invocation` in a session | Review round 1 of P4, finding 8. The package of a local build of this answer made before its last change (an unpushed commit later amended into `8b60d28`; the two packages differ only in `gvidanto/proc.py`, the guard of finding 6, not in a skill, an agent or the manifest) unpacked into `<scratch>/f8 unpacked plugin`; in a new empty Git repository `<scratch>/f8 empty project`: `claude -p --model haiku --plugin-dir "<unpacked>" --output-format stream-json --verbose --max-turns 2 "Use the Skill tool to invoke the skill gvidanto:start with the argument 'test'. If you cannot, say exactly why."` | PASS for `start`: the model called the Skill tool with `gvidanto:start`, and Claude Code refused it: "Skill gvidanto:start cannot be used with Skill tool due to disable-model-invocation. Ask the user to run /gvidanto:start themselves". The model answered that it could not invoke it and asked the user to type `/gvidanto:start test`; nothing was started. The `init` event loaded the plugin (`gvidanto@inline` 0.1.0) and lists all six skills `gvidanto:continue`, `doctor`, `pause`, `resume`, `start`, `status` in both `skills` and `slash_commands`; it carries no field that tells a model-invocable skill from a user-only one, so that `continue` stays model-invocable while `pause` and `resume` are user-only is **not shown by the event** (their frontmatter is checked by `tests/test_definitions.py`; a run that invokes them was not made, to keep to the few runs the review allowed) |
| The user's own Claude configuration untouched by these runs | SHA-256 of `settings.json`, `plugins/installed_plugins.json` and `plugins/known_marketplaces.json` of the real configuration, taken before the first `claude -p` run of finding 8 and again after the last one; their contents were not printed | Unchanged, all three files |
| A fallback command in a live session | Review round 2 of P4, note 3. `install-fallback --project "<scratch>/n3 fallback project"` (a new Git repository whose path has a space; installed from commit `1d81f0c`, 69 files), then in that folder `claude -p --model haiku --max-turns 3 "/gvidanto-status"` with the user's own Claude Code 2.1.351 and no permission bypass; one retry with `--max-turns 5 --output-format stream-json --verbose` to see what stopped the first; then `uninstall-fallback` | **NOT_RUN: the command did not reach Claude Code.** The first run ended "Error: Reached max turns (3)". The retry showed why: both were started from Git Bash, whose path conversion turned the argument `/gvidanto-status` into a Windows path below the Git installation, so the session received a path, not a slash command. The `init` event of the retry lists the fallback's six skills and slash commands (`gvidanto-continue` … `gvidanto-status`), permission mode `default`. The model then tried to read that path (refused: outside the working directories) and invoked the Skill tool with `gvidanto-status`, which Claude Code refused without asking in `-p` mode: "Execute skill: gvidanto-status. The user can add the allow rule Skill(gvidanto-status) to .claude/settings.local.json". The module was never started and nothing was written into the project. The allowed runs were used up, so the corrected command was not run (third table). `uninstall-fallback` removed 92 files and directories; only `.git` was left |
| The user's own Claude configuration untouched by the runs of note 3 | SHA-256 of `settings.json`, `plugins/installed_plugins.json` and `plugins/known_marketplaces.json` of the real configuration, before the install and after the removal; contents not printed | Unchanged, all three files |
| The plugin loaded with `--plugin-dir` | Phase P0 and P1: a separate Claude Code session ran `/gvidanto:doctor` against a fresh clone, and a session on a small model ran `/gvidanto:start --simulate` with the three roles as real subagents | PASS, recorded in [CAPABILITIES.md](CAPABILITIES.md). Not repeated in this part |
| REST reads of this repository | Phases P0 to P2: `doctor` and `observe` read the repository, its rules, pull requests, checks, workflows and deployments through `gh api` | PASS, recorded in [CAPABILITIES.md](CAPABILITIES.md) ("Live reads of this repository") |
| REST writes of this repository | Phase P2: a pull request and a comment created through the module's `RestGitHub` | PASS, recorded in [CAPABILITIES.md](CAPABILITIES.md) ("Live writes") |
| Development merges of this repository | Each phase's pull request was merged by the owner's reviewed fast-forward push (D-019) | Done for P0 to P3. **This does not show the module's merge**: until phase P6 no merge request of the module (`PUT …/pulls/{n}/merge`) was sent to GitHub; section 5 has the module's live merges |

## 2. Simulations

The real module against scripted roles, local bare repositories as origins,
the pull-request simulator, recorded REST answers and a fake clock. They show
the module, not an agent, GitHub or a cloud.

| Check | How | Result |
| --- | --- | --- |
| Whole suite | `py -3.X -m unittest discover -s tests` with `PYTHONUTF8` and `PYTHONIOENCODING` unset (so in the Windows code page cp1252, not in UTF-8 mode), Windows 11 | 1565 tests, OK (0 failed, 0 skipped) on Python 3.12.10 and 3.15.0rc2, at commit `47d381f`. Python 3.13.12 and 3.14.3 were not run again in review round 4; they last ran the suite at `874cf11` (1559 tests, OK). The commit after `47d381f` changes only `docs/VERIFICATION.md` and `docs/STATUS.md`. At `c201097` the suite had 1559 tests. Review round 4 added 6 (F1: 3 in `OwnerAnswerTest`, F2: 1, F3: 1, the fingerprint of a temporary name: 1) and rewrote the 2 tests of the owner's round in `tests/test_loop.py` for `owner_since`. Run against `c201097` (only the changed test files copied into a throwaway work tree): the two F1 tests of a failing owner's round fail (the run goes on with `IMPLEMENT` instead of stopping with `NEEDS_OWNER`), the F2 test fails for every packaged folder but `gvidanto/` and `skills/`, the F3 test fails for every form it names, both rewritten loop tests fail; the third F1 test (a successful owner's round goes on to the merge gate) passes there as well, as it should. The new `NormalizeTest` case gives 4 different texts instead of 1 with the `textutil.py` of `c201097` |
| Offline acceptance | `py -3.12 scripts/gvidanto.py acceptance` with the network guard, `PYTHONUTF8` and `PYTHONIOENCODING` unset: the scenarios `unit` (the suite), `demo`, `handover` and `package` | At commit `47d381f`: "Result: OK (4 of 4 scenarios passed)"; `unit` ran 1565 tests, OK; `demo` and `handover` exit 0; no network attempt recorded; the `package` scenario gave the 59-file SHA-256 above (`de0c4358…`) twice, 59 files, built from `47d381f`. A first full run at the commit before the fingerprint fix failed with one error (`LoopProtectionTest`: no diagnostic method was assigned, because a temporary copy got an all-hexadecimal name and the same failing check another fingerprint); that cause is fixed in `47d381f` (`textutil.normalize_output` removes directories before hashes and times) |
| Two-phase demo | `python scripts/gvidanto.py demo`: a review finding fixed with a regression test in the same simulated pull request, a second review on the new commit, a squash merge into a local origin, a check after the merge, the second phase from the updated target | "Result: OK"; `tests/test_demo.py` (`SequenceTest`, `ClaimsTest`) |
| Handover to a fresh clone | `python scripts/gvidanto.py demo --handover`: the run's state on a service branch of a local origin, the first checkout deleted, a new session in a fresh clone finishes the second phase | "Result: OK"; `tests/test_handover.py` (`HandoverTest`) |
| R-ACC-1 free goal | Survey, answers, plan, implementation in that order; different answers give different criteria; a ready plan keeps its IDs and criteria; a right of the last phase is asked first | `tests/test_engine_prepare.py` `GoalOrderTest`, `AnswersShapeThePlanTest`, `PlanModeTest` (`test_a_right_of_the_last_phase_is_asked_before_the_first_phase`); `tests/test_demo.py` `AnswersTest`; `tests/test_plan.py` `GoalPlanTest`, `SuppliedPlanTest` |
| R-ACC-2 two phases | The finding, the regression test in the same pull request, a new review run on the new head, the second phase from the updated base, an honest first-time pass | `tests/test_demo.py` `SequenceTest`; `tests/test_engine_*.py` `ExecutionTest`, `AfterMergeTest`, `GateTest` |
| R-ACC-3 no premature merge | A new commit after `PASS`, a base change, a conflict, a missing result, a CI failure, a stale check, an unavailable endpoint, fake `APPROVED` text; a permitted project without remote CI passes | `tests/test_gate.py` `DecideTest`, `FakeTextTest`; `tests/test_engine_merge.py` `GateTest`, `StaleGateDecisionTest` |
| R-ACC-4 no duplicates | Two managers at once, a crash after the pull request was created, a lost merge answer, a new session, a pause not lifted by an event, a foreign pull request or one closed without a merge | `tests/test_engine_*.py` `LeaseTest`, `RecoveryTest`, `UnconfirmedMergeTest`, `PauseMergeTest`, `ContinueTest`, `ForeignPullTest`, `ExternalMergeTest`; `tests/test_branchstore.py` `TwoCheckoutsTest`; `tests/test_handover.py` `HandoverTest` |
| R-ACC-5 rights and archived runs | An archived run with an appointed reviewer does not delay a new run; a mandatory approval, an unapproved deployment, paid CI and an expired right stop their action; a second run inherits no right | `tests/test_engine_*.py` `LeaseTest` (`test_an_archived_run_with_an_appointed_reviewer_does_not_delay_a_new_one`), `GateTest`, `BackendTest`, `LanguageAndSeparationTest` (`test_a_second_run_inherits_no_question_grant_or_agreed_check`); `tests/test_gate.py` `PermitTest` |
| R-ACC-6 recoverable stops | An error after a merge, a long idle time, a usage limit, a disputed finding, a repeating error, an impossible wake-up | `tests/test_engine_*.py` `AfterMergeTest`, `IdleTest`, `LimitTest`, `DisputeTest`, `LoopProtectionTest`, `NoWakeUpTest`, `OwnerAnswerTest` |
| R-ACC-7 local and cloud, move between environments | The move by state on a service branch, without the old session | `tests/test_handover.py` `HandoverTest` (local origin). The cloud half is in the third table |
| R-ACC-8 survey and inputs | Partial answers and a new session, silence, a wake-up and delegation grant nothing, a plan-only run, a language switch, a specification without phases in a file, a numbered list, a supplied plan with given stages, a new run of another user | `tests/test_engine_*.py` `AskTest`, `PauseTest` (`test_a_pause_while_asking_keeps_the_questions`), `PersistenceTest`, `LanguageAndSeparationTest`, `PlanModeTest`; `tests/test_survey.py` `ApplyAnswersTest`, `StoredQuestionsTest`; `tests/test_intake.py` `ModeTest`, `StageTest`, `LoadPlanFileTest`; `tests/test_plan.py` `SuppliedPlanTest` |
| Fallback installation | Install, removal, a repeated install, an interrupted one, foreign files, an enabled plugin in each settings scope, the launcher of the copy; from a Git checkout only the files of `HEAD`, never an untracked, ignored or changed one (review round 2, N2) | `tests/test_fallback.py` (`test_untracked_ignored_and_changed_files_of_the_plugins_checkout_are_not_installed`) |
| A run directory Git cannot list | `ls-files` failing in the runner, a corrupted index under a committed run directory, a run directory in another letter case: every command refuses with `STATE_TRACKED` naming Git's error, `continue` with `NOT_CONTINUED`, and no file of the run is read (review round 2, F2) | `tests/test_engine_store.py` `TrackedRunDirectoryTest` |
| A decision in the report that ends a dispute | R1 and R2 disputed; the first expert decides neither; the second rejects (or upholds) R1 and cannot decide R2; the owner answers `fix`: R1 is contested and the fix covers R2 only (or both are fixed, R1 as upheld) (review round 2, F1) | `tests/test_engine_loop.py` `OwnerAnswerTest` |
| Network guard forms | `ls-remote` without a name, `remote update`, `fetch --all`, `pull --all`, `push --all` through a remote with a network address are refused and recorded; with local remotes they run (review round 2, N1) | `tests/test_proc.py` `NetworkGuardTest` |
| The owner's round is one round | Default limits; an unsettled dispute stops before any unsuccessful round; the owner answers `fix`; the round's commit fails its checks, or its review still requests changes: the run stops for the owner again (`loop`, `NEEDS_OWNER`) with no analysis first; a second `fix` gives exactly one more round; a successful round goes on to the merge gate (review round 4, F1) | `tests/test_engine_loop.py` `OwnerAnswerTest`; `tests/test_loop.py` `LoopTest`; `tests/test_state.py` (schema 5 with `owner_since`) |
| No package inside a packaged folder | `package --out` into each of `.claude-plugin/`, `agents/`, `gvidanto/`, `scripts/`, `skills/`, `templates/` and below them, from a Git checkout and from an unpacked copy: refused, nothing written (review round 4, F2) | `tests/test_packaging.py` `BuildTest` |
| Network guard forms of review round 4 | A remote named `up/stream` reached by `fetch`, `pull`, `push`, `--repo=`, `ls-remote`, `remote show`, `remote prune`, `remote set-head --auto` and `archive --remote`; `remote add -f`/`--fetch` (also `-ft`) with a network address: refused and recorded; local names with `/`, `remote add` without a fetch and `--no-fetch` run (review round 4, F3) | `tests/test_proc.py` `NetworkGuardTest` |
| One failing check, one fingerprint | A temporary copy whose name looks like a hash or a time (`verify-a1b2c3d4`) gives the same normalised text as any other name | `tests/test_loop.py` `NormalizeTest` |
| Documentation against the code | Every launcher command and option, every skill and agent named in `README.md` and `docs/GUIDE.md`, in both directions | `tests/test_docs.py` |
| Skills only the owner starts | `start`, `pause` and `resume` carry `disable-model-invocation: true` | `tests/test_definitions.py` (`test_only_the_owner_starts_pauses_or_resumes_a_run`) |
| Python 3.11 grammar | Every source parsed with `ast.parse(..., feature_version=(3, 11))` and an f-string scan | `tests/test_package.py`; a parse, not a run |

## 3. Not run

Each scenario below needs something this development did not have or did not
do. The steps are the ones to run. This table is the record of P4 and is kept
as it was; section 4 has what phase P5 ran of it: Linux with Python 3.11, 3.12
and 3.13 in a cloud session, and the fallback commands typed in live sessions
from PowerShell. macOS was still not available. Section 5 has the live merges
of phase P6. Section 7 has the wake-ups by a real schedule, a complete run in
cloud sessions and `continue` invoked by the model of a scheduled session.

| Scenario | Why not run | Exact steps |
| --- | --- | --- |
| Cloud session (Claude Code on the web) | Not available to this development when P4 was built. Since run in part: section 6 has the plugin loaded in cloud sessions and `doctor` there; a complete run had not been made at that time, and section 7 has one | 1. On claude.ai/customize/plugins add the marketplace `George2012/gvidanto`, then install `gvidanto` from that marketplace's list. 2. Start a new cloud session on a repository of yours. 3. Run `/gvidanto:doctor`: expected session kind `cloud`, `env.graphql` `UNSUPPORTED`, `github.repo` and `github.target` `PASS`. 4. For the fallback route instead: commit the result of `install-fallback` to the repository, start a new cloud session, and `/gvidanto-doctor` should be listed and run |
| Live merge by the module | No run of the module reached the merge on GitHub; the development merges follow D-019 | 1. A throw-away repository on GitHub without workflows, deployments or required approvals. 2. `/gvidanto:start <a small goal>` with the rights to push, open a pull request and merge granted in the answers. 3. Expected: one pull request, one `PUT …/pulls/{n}/merge` with the reviewed head SHA, the merge commit on the target, the check after the merge on it, and the journal `.gvidanto/projects/<run>/events.jsonl` showing each external write once |
| A real Claude usage limit | No session of this development reached one | 1. During a run in a session close to its limit, let the limit stop it. 2. `python <plugin>/scripts/gvidanto.py limit --until <the reset time>`. 3. `/gvidanto:status` shows the limit and its time; after the reset `/gvidanto:resume` takes the result issued before the limit once |
| A real wake-up by a scheduled task | No scheduled task was created in this phase (D-077); section 7 records the run with a real schedule. Since P8 the run records the owner's decision about wake-ups at its start (D-098); the scheduled task itself stays invisible to the module, see `STATUS.md` | 1. Create a scheduled task from `templates/scheduled-task.md` for a repository with a run waiting on CI. 2. At its next run the task calls `/gvidanto:continue`. 3. Expected: a run held by no session continues; a paused, limited or archived run is answered `NOT_CONTINUED` and nothing changes |
| `pause`, `resume` refused and `continue` invoked by the model in a session | The `init` event does not say which skills the model may invoke, and only `start` was tried (finding 8 allowed a few runs) | 1. In a session with the plugin (`--plugin-dir <unpacked>`), ask the model to invoke `gvidanto:pause`, then `gvidanto:resume`, with the Skill tool. 2. Expected: both refused "due to disable-model-invocation". 3. Ask it to invoke `gvidanto:continue`: the Skill tool runs it, and in a project without a run it answers `NOT_CONTINUED` |
| A fallback command typed in a live session | Review round 2, note 3: both allowed runs were started from Git Bash, which rewrote `/gvidanto-status` into a path (first table) | 1. `python scripts/gvidanto.py install-fallback --project "<project>"` into a new Git repository. 2. In that folder, from PowerShell or `cmd` (or Git Bash with `MSYS_NO_PATHCONV=1`): `claude -p --model haiku --max-turns 3 "/gvidanto-status"`, no permission bypass. 3. Expected: the skill runs `python3 "${CLAUDE_PROJECT_DIR}/.claude/gvidanto/scripts/gvidanto.py" status …` under its own allow rule and reports that there is no run; if Claude Code asks for a permission instead, record which. 4. `uninstall-fallback` |
| macOS and Linux | No such machine | `python3 -m unittest discover -s tests`, `python3 scripts/gvidanto.py acceptance`, then the installation steps of the first table |
| Python 3.11 itself | Not installed | `python3.11 -m unittest discover -s tests` and `python3.11 scripts/gvidanto.py acceptance` |

## 4. Phase P5

Checks of phase P5 on the same workstation (Claude Code 2.1.351, Windows 11),
kept apart from the P4 results above. Dates are UTC.

| Check | What ran | Result |
| --- | --- | --- |
| Full suite on the default branch before the phase (P5-AC5) | `python -m unittest discover -s tests` with `PYTHONUTF8` and `PYTHONIOENCODING` unset, on commit `ae42d38`, 2026-12-24 | PASS on Python 3.12.10, 3.13.12, 3.14.3 and 3.15.0rc2: 1586 tests each, 4 skipped (the symbolic-link tests this Windows account cannot run) |
| Installation from the GitHub repository (P5-AC3) | 2026-12-24, PowerShell, `CLAUDE_CONFIG_DIR=<config>` (a new directory whose path has a space and a non-ASCII letter). `claude plugin marketplace add George2012/gvidanto`, `claude plugin install gvidanto@gvidanto`, `list`, `details`; a new interactive session (`claude --model opus`) in a synthetic Git repository with no remote ran `/gvidanto:doctor` and listed what it could see; then `claude plugin uninstall gvidanto@gvidanto` and `claude plugin marketplace remove gvidanto` | PASS. The marketplace was cloned over HTTPS; the plugin was installed as version 0.1.0 from commit `ae42d38`, the default branch at that time. `details`: skills `continue`, `doctor`, `pause`, `resume`, `start`, `status`; agents `expert`, `implementer`, `planner`, `reviewer`. `/gvidanto:doctor`: 12 PASS, 1 FAIL, 3 NOT_RUN; the one FAIL is `project.remote`, as expected in a repository without `origin`; `plugin.manifest` found the installed copy in the plugin cache, `plugin.components` the six skills and four agents. The session offered the four roles as agent types and the three skills the model may invoke (`continue`, `doctor`, `status`); `start`, `pause` and `resume` are the owner's commands and are hidden from the model (D-082). After the removal `claude plugin list` shows no Gvidanto plugin and the marketplace list no Gvidanto marketplace. Before the removal the SHA-256 of every file of the installed copy in the plugin cache was taken: the 106 files are exactly the 106 files Git tracks at `ae42d38`, each byte-identical, with no file missing and none extra |
| The user's own Claude configuration during that check | SHA-256 of `.claude.json`, `settings.json`, `plugins/installed_plugins.json` and `plugins/known_marketplaces.json` of the real configuration before and after | `settings.json` and both plugin files unchanged. `.claude.json` changed; other Claude Code sessions of the user were running at the same time and write that file, and the check's own `claude` commands used the temporary configuration directory, so the change cannot be attributed to the check and is not claimed as unchanged |
| The fallback from a native terminal (P5-AC4) | PowerShell, a disposable Git repository whose path has a space and a non-ASCII letter, the module of commit `730eb04`: `install-fallback --project`, the same again, live sessions running `/gvidanto-status` and `/gvidanto-continue` from the copy, `uninstall-fallback` after a change of one installed file, `uninstall-fallback` after restoring it, and `install-fallback` into a project where the plugin is enabled | PASS. 70 files written, then 0 on the second run; `/gvidanto-status` answered that the project has no run; `/gvidanto-continue` was refused by the copy's continuation handler, which runs only from an installed plugin, and the session stopped there; the launcher it ran got `--session` set to the session's own identifier, the UUID the session reported, not the placeholder `${CLAUDE_SESSION_ID}`; the removal with a changed file was refused and named the file; the removal then removed 91 files and directories and left `.gvidanto/` as it was; the second copy was refused because the plugin is enabled |
| Linux, Python 3.11 and symbolic links (P5) | 2026-12-24, a cloud session (Claude Code on the web) started by the owner on this repository, read-only: the branch of P5 at `b4f48c3` checked out detached; Ubuntu 24.04.5, Git 2.43.0, Python 3.11.18, 3.12.3 and 3.13.18 (3.14 and 3.15 not installed there); for each Python `python -m unittest discover -s tests` with `PYTHONUTF8` and `PYTHONIOENCODING` unset; `scripts/gvidanto.py demo`; `scripts/gvidanto.py doctor --offline --allow-self` | PASS. 1600 tests on each Python, no failure and no error; skipped: on 3.11 three (two Windows-only tests of program lookup, and the check of f-string syntax newer than 3.11), on 3.12 and 3.13 the two Windows-only tests. The eight tests of links (removing file and folder links without touching their targets, broken links beside read-only Git objects, never changing the mode of a link, the exclude file of a linked work tree, and the links of the README) ran and passed on every Python, none skipped. The demo ended OK; `doctor`: 13 PASS, 0 FAIL, 2 NOT_RUN, 1 UNSUPPORTED (`env.graphql`). The checkout was unchanged afterwards. The plugin itself was not installed in the cloud session |
| `doctor` on a private repository on GitHub's free plan (D-089) | 2026-12-24 11:45, the module of commit `0271fdf` (`scripts/gvidanto.py doctor --repo .`, without `--offline`) in a clone of a private sandbox repository on a free plan, signed in with the GitHub CLI; the state of the clone (`git status --porcelain --ignored`) taken before and after | PASS. 23 PASS, 0 FAIL, 5 NOT_RUN, 0 UNSUPPORTED. Both `github.protection` and `github.rules` answered HTTP 403 with "Upgrade to GitHub Pro or make this repository public to enable this feature." and are `NOT_RUN`, unverified, with the text of D-089 ("not offered for a private repository on its owner's plan"); the other three `NOT_RUN` are the subagent settings, GraphQL and the rights to write, which `doctor` never checks by writing. The clone was unchanged. Whether the merge gate then allows a live merge is not shown by this run; it is checked in P6 |

## 5. Phase P6: supervised pilot on GitHub

The installed plugin ran a synthetic project in a private sandbox repository
on GitHub's free plan, on the same workstation (Windows 11, Claude Code
2.1.358, Python 3.12.10 for the agreed checks, Git 2.39.2). The sandbox was
verified first: private, default branch `main`, no workflow, deployment,
environment, webhook or open pull request, one collaborator (the owner), and
a synthetic baseline holding only a package stub, one test, a README, Git
settings and the plan; it was created for this pilot alone and is disposable.
The plan has two phases with their expected outputs written down before the
run: a standard-library CSV parser
that sums whole-number amounts per category (quoted fields, invalid rows, empty
input), and a command `python -m ledger totals FILE` with sorted output, exact
error lines, exit codes 0/1/2, documentation and end-to-end tests. The plugin
was installed from the GitHub marketplace in the owner's configuration
(`claude plugin marketplace add George2012/gvidanto`, `claude plugin install
gvidanto@gvidanto`; a clean installation of the same kind installs commit
`8ab8367`). Only the owner typed `/gvidanto:start` and `/gvidanto:resume` and
answered the plugin's questions (D-082); the session ran on Opus. Dates are
2026-12-24 and 2026-12-25, UTC; commits are those of the sandbox.

| Check | What ran | Result |
| --- | --- | --- |
| `doctor` before the run | The module of commit `8ab8367` in a fresh clone of the sandbox | 23 PASS, 0 FAIL, 5 NOT_RUN: protection and rulesets unverified with HTTP 403 (D-089), the rights to write unexercised, as `doctor` never writes |
| Run 1: the two phases (P6-AC2, P6-AC5) | `/gvidanto:start --plan docs/PILOT.md --target main`; the owner granted push, pull requests, merge, the checks and state writes | PASS, 10 minutes 27 seconds from start to finish, 4 minutes 7 seconds of them waiting for the owner's rights. Phase 1: base `d1c9e8c`, head `7fab744` checked (12 tests), pull request #1, a fresh reviewer `PASS` on that head, the gate allowed it (no remote CI, the agreed local checks; rulesets not offered, D-089), merged by the module through REST with that `sha` as a squash, merge commit `67ed10e`, the checks run again on the target after the merge (`PASS`). Phase 2 was prepared from `67ed10e`, the merge of phase 1: head `671ace3` checked (26 tests), pull request #2, a fresh reviewer `PASS`, gate allowed, squash `ffeb5cd`, the check after the merge `PASS`. Each phase in a work tree of its own. Every write (push, pull request, merge) was journalled as an intent once and confirmed once; none was repeated |
| The final command in a clean clone (P6-AC3) | A new clone of `main` at `ffeb5cd`: the suite, then `python -m ledger totals` on the plan's sample, an empty file, standard input, a missing file, a wrong header, no arguments, and categories that only code-point order sorts | PASS. 26 tests OK. The sample gives exactly `food\t7\nrent, flat\t500\n` on standard output and `line 5: amount is not an integer\nline 6: empty category\n` on standard error, exit code 1; standard input gives the same; an empty file gives nothing and 0; a missing file, a wrong header and a usage error give one line and 2; `Beta` sorts before `alpha` before `zeta` before `École`; the README documents the command and its exit codes |
| What the Manager told the owner | The last message of run 1 in the owner's session | It named a departure from an assumption of the run's plan (a tab or line break inside a category is printed escaped, where the plan assumed it unchanged), two minor open review findings and that the checks ran on Python 3.12 only, not on 3.11 |
| Run report on a live run (P5A) | `scripts/gvidanto.py report --repo .` in the sandbox clone after run 1, with a hash of every file of `.gvidanto/` before and after | PASS. Live, successful, 2 of 2 phases merged by the module and checked after the merge, 2 review rounds with the first review passing in both phases, 0 fix rounds, 0 write retries, 0 writes without a confirmed result, 0 pull requests with more than one merge record; the pull requests, reviewed heads and merge commits are the ones GitHub shows. The store was unchanged |
| Run 2: a refused right (P6-AC4) | The owner closed run 1 and started a run of one phase (a `count` subcommand), granting push, pull requests, the checks and state writes and refusing merge | PASS. The phase was carried out: head `f6fe5f9` checked (36 tests), pull request #3, a fresh reviewer `PASS`. The gate refused with `right_missing` ("merging: merge: the owner refused it") and the run stopped `BLOCKED` with the module's text "Fix what a reason names, then continue with resume"; the Manager added, in its own words, that the owner could merge the reviewed head on GitHub. No merge intent was journalled and no merge was sent; `main` stayed at `ffeb5cd` |
| A merge outside the run (assisted) | The owner merged pull request #3 on GitHub (squash) without changing it, then ran `/gvidanto:resume` | PASS. The module read the pull request again, recorded the merge `a745e76` at the reviewed head `f6fe5f9` as made outside the run (D-059), ran the checks on the target after it (36 tests, `PASS`) and finished the run; it sent nothing. This merge is the owner's, not the module's |
| Run 3: a head changed after the review (P6-AC4) | The owner closed run 2 and started a run of one phase (a `--version` option), refusing the right to merge again. When the run stopped at the gate, a commit was added to the pull request's branch with an ordinary push, not by the run. The workstation was then restarted, and the owner ran `/gvidanto:resume` in a new session | PASS. Before the push: head `f115ad4` checked (40 tests), pull request #4, a fresh reviewer `PASS`, the gate refused with `right_missing`. After the push the pull request pointed at `b23d80b`. The resume, in a new session (the lease went to that session's own identifier), read every fact again and refused with `head_moved` ("the head is b23d80b…, the review passed f115ad4…") and `local_checks_stale` ("the agreed local checks ran on another commit"), beside `right_missing` and `mergeability_unknown` (GitHub had not computed it yet); the review and the checks of `f115ad4` no longer counted, and the run stopped `BLOCKED`. No merge intent was journalled and `main` stayed at `a745e76`. The pull request stays open |
| Defect found by the pilot | The outcome line of run 2 read "0 of 1 phases merged and checked after the merge" | Fixed in this phase: a merge outside the run is now named in that line ("0 of 1 phases merged by the module and checked after the merge; 1 merged outside the run and checked after the merge"). The Manager had read the old line as possibly "not merged" and told the owner it could not confirm the merge. Regression test: `tests/test_render.py`, `test_a_merge_outside_the_run_is_named_in_the_outcome`, which fails with the earlier code |
| Test defect found during the pilot | The suite on the workstation after the plugin was installed in the owner's configuration for the pilot | Fixed in this phase. One test of `doctor` (`tests/test_doctor.py`, `test_running_from_the_copy_inside_the_project_is_one_copy`) read the Claude configuration of whoever runs the suite and failed where the plugin is enabled there: `doctor` rightly reported two copies. The fixture of the `doctor` tests now points `CLAUDE_CONFIG_DIR` at an empty folder, so no such test reads the user's own configuration; the refusal itself stays tested with a configuration of the test's own (`tests/test_fallback.py`) |
| Run 4: a failing check (P6-AC4) | A side branch of the sandbox was made from `main` (`a745e76`) with one more commit, `37fc924`: a test of a real defect of the pilot's code, which refuses a file that starts with a UTF-8 byte order mark as a wrong header (37 tests, 1 failing). The owner closed run 3 and started a run of one phase with that branch as its target (a `categories` subcommand), refusing the right to merge | PASS for the failing check; the run itself was closed unfinished. The first start was refused, as the clone had no commit of the target branch yet ("the target branch … has no commit in this repository"); no run was started, and after a fetch the same command worked. The first commit `dedf12b` was checked in a clean copy: `FAIL`, 46 passed and 1 failed, the byte order mark test. The module recorded the failure and sent the phase back to the Implementer (stage `FIX`). It pushed nothing and opened no pull request: the sandbox has no branch of this run. The second Implementer changed nothing and said why: the plan excluded accepting a byte order mark and kept `totals` unchanged, and the failing test demands exactly that. The module refused the empty result ("the Implementer changed nothing"); the Manager stopped and asked the owner instead of launching a third Implementer with the same brief. The owner closed the run |
| Run 5: the task corrected (P6-AC4) | The owner switched the clone to the target branch and started a run with the request extended by the byte order mark, refusing the right to merge again | PASS. One phase from base `37fc924`: head `0fe7b26` checked (50 tests, `PASS`), pushed, pull request #5 against the side branch, a fresh reviewer `PASS` on that head (9 criteria, no findings), the gate refused with `right_missing`, and the run stopped `BLOCKED`. No merge intent was journalled and the side branch stayed at `37fc924`. The pull request stays open |
| Gaps found by run 4 | The plan of run 4 and the stop after its failing check | Not fixed in this phase; both are listed under Known gaps in `docs/STATUS.md`. First, the Planner is given the checkout as it is, not the target branch as GitHub has it. In run 4 the clone was on `main`, so the plan said that the files of the target could not be read, was built on the work tree of an earlier run and excluded the very change the failing test needed. The same happened, without consequence, in runs 2 and 3: the clone was on `main` but still at the baseline, behind the merges, because the module fetches the target and does not update the checkout; both plans say that the code was read in a work tree an earlier run had left. Only runs 1 and 5 started with the clone at the head of their target. Second, an Implementer has no answer for "this cannot be fixed inside the plan": the module refuses an empty result without a journal entry, so the count of unsuccessful rounds did not move and no stop was recorded. The module's guide tells the Manager to launch a new Implementer with the same brief after a refused result, and nothing counts these launches. The Manager stopped on its own judgement instead, and the way taken was to close the run and start again with a corrected task |
| Cases not exercised live (P6-AC4) | A fix round that ends in a passing check; a lost answer after a successful write | Not attempted live; the regressions named here were chosen instead. No run had a fix round that produced a new head: every review passed in its first round, the failing check of run 4 could not be fixed inside that run's plan, and the correction came through a new run with a changed task (run 5), not through a fix inside the run; the first commit of run 5 passed. One more run whose plan permits the fix might have shown a fix round, or its agent might have fixed the defect in its first commit. A lost answer needs a request interrupted on purpose between GitHub's write and its answer, which was not set up in the sandbox. The live cases above are covered by regressions as well. Controlled, isolated regressions that run in the suite against the simulator and local origins: a fix round gives a new head and a fresh review (`tests/test_engine_*.py`, `test_one_phase_with_a_fix_round_ends_at_the_merge_gate`); a failing check sends the phase back and opens no pull request (`test_a_failing_check_sends_the_phase_back_and_opens_no_pull_request`), on the target it stops the run (`test_a_failing_check_on_the_target_stops_the_run`); a head that moved after the gate is not merged and a merge GitHub refuses for a moved head is not sent again (`test_a_head_that_moved_after_the_gate_is_not_merged`, `test_a_merge_that_github_refuses_for_a_moved_head_is_not_resent`); a review counts only while the pull request points at its head (`test_a_report_counts_only_while_the_pull_request_points_at_its_head`); a lost answer of a merge is looked up and not sent again (`test_a_lost_answer_is_looked_up_and_not_sent_again`), of a push likewise (`test_a_push_whose_answer_was_lost_is_not_sent_again`), and a lost pull request is not opened twice (`test_a_lost_pull_request_closed_since_is_not_opened_a_second_time`) |

## 6. Phase P7: first cloud sessions (P7A)

The first part of P7, on 2026-12-25 (UTC), in Claude Code on the web under
the owner's account, against the private sandbox repository of P6 (no
workflow, no hosted check). The plugin was version 0.1.0 as merged after P6
(commit `d984739`). Everything in the interactive cloud session was typed by
the owner; the scheduled sessions ran the fixed prompt alone. The scheduled
task was created in the owner's browser at the owner's instruction, with the
fixed prompt of `templates/scheduled-task.md`, hourly, for that repository
alone and with no connector. The three runs of the task
below were started with its "Run now" button: they are manual triggers, not
wake-ups by the schedule. No run of Gvidanto existed in the repository at
that time. The fixes are in this phase (P7A, D-092), which raises the version
to 0.1.1 (D-093); none of them had run in the cloud at that time, and section 7
has what ran there later.

| Check | What ran | Result |
| --- | --- | --- |
| The plugin in a scheduled cloud session, marketplace added but plugin not installed | The task was run by hand twice | Not loaded, as it should be: "Unknown skill: gvidanto:continue". The plugins installed on the account were loaded, Gvidanto was not; the session did nothing else and changed nothing in the repository. Adding a marketplace at claude.ai does not install its plugin; the guide said "turn on" and now says so. |
| The plugin in a scheduled cloud session, installed | After the owner installed the plugin from the marketplace's list, the task was run by hand once more | PASS (manual trigger). The skill ran the module's `continue`, which answered `NOT_CONTINUED`: "there is no active Gvidanto run in this repository; a wake-up never starts one. Disable the scheduled task if it is no longer needed". The session reported that and stopped. The branches of the repository were the same before and after (read from the workstation): no branch, pull request or file was written. |
| `doctor` in an interactive cloud session | `/gvidanto:doctor` in a new cloud session on the sandbox | 21 `PASS`, 0 `FAIL`, 6 `NOT_RUN`, 1 `UNSUPPORTED` (GraphQL). Session kind cloud; Python 3.13.18, Git 2.43.0, GitHub CLI 2.89.0, Claude Code 2.1.358; manifest 0.1.0 with 7 skills and 4 agents, each agent listed for the session; the account, the repository, the default branch, its checks, pull requests, merge methods and workflows were read. Rules and protection: not offered by the plan (D-089). `github.deploy`: `NOT_RUN`, environments and deployments answered HTTP 403. Defect: `github.state_branch` was `NOT_RUN`, because the request for the refs ended in a slash and got HTTP 400 "Request path could not be canonicalized". |
| `/gvidanto:start --store-branch` in that session | The owner started a run from a high-level goal | Refused by the module, correctly, before anything was written: "the rules of gvidanto/_state/<the session's own branch> could not be read (Access to this GitHub API path is not permitted through this proxy.); start without store=branch to keep the run in this checkout; the request file was removed". Two defects: the target was the session's working branch, because the clone has no `origin/HEAD`; and the refused request was the list of environments, which the same read would refuse for every target. With this version a cloud session could not have pushed either: the same read comes before the first push. |
| What the cloud proxy lets through | In the same session, read-only requests, and four write requests aimed at a pull request and a branch that do not exist | `git/matching-refs/<prefix>/` HTTP 400, the same without the slash 200; rulesets of four branch names 403 with the plan's message; a branch that does not exist 404, one that exists 200; `environments` 403 from the proxy ("not permitted through this proxy"); `deployments` 403 from GitHub ("Resource not accessible by integration"); a pull request, its reviews, its comments and a comparison 200. A merge, a comment and an edit of pull request 999999 each got GitHub's 404, and a pull request from a branch that does not exist got GitHub's 422: write requests reach GitHub, which says nothing yet about the right to make them. `git symbolic-ref refs/remotes/origin/HEAD` failed; `git ls-remote --symref origin HEAD` named `main`. |

What ran after these fixes were merged, and what of P7 is still open, is in
section 7.

## 7. Phase P7: scheduled recovery in the cloud

On 2026-12-25 (UTC), against the private sandbox repository of P6 (no
workflow, no hosted check). The plugin was at version 0.1.1 (commit
`f22d3cf`, the fixes of section 6) from the row "The version in a new cloud
session" on; the two scheduled sessions before it, at 09:55 and 10:55, ran
version 0.1.0, because the fixes were merged at 10:57. Every start and answer
was typed by the owner; the scheduled sessions ran the fixed prompt of
`templates/scheduled-task.md` alone. The hourly task of section 6 was the only
schedule; its interval and its end were agreed with the owner in the build
conversation, because the module of that version asked no question about
wake-ups at intake (R-WAIT-8; the question was added in P8, D-098).

Each wake-up below is labelled with what started it:

- **scheduled**: the provider's schedule started the session, on the hour
  mark of the task. Nobody pressed anything.
- **manual**: the task's "Run now" button was pressed, by the development
  session, in the owner's browser.
- **simulated**: a test of the suite, with a fake clock and local origins.

An agreed schedule is not an observed wake-up: only the rows marked
*scheduled* are wake-ups by the schedule itself.

### Run A: started and stopped in the cloud, continued by the schedule

| Check | Trigger | What ran | Result |
| --- | --- | --- | --- |
| The version in a new cloud session | The owner | `/gvidanto:doctor` in a new interactive cloud session, after the merge of P7A. Before it the owner opened the plugin list at claude.ai, where the plugin was listed and no control to update it was visible; whether the owner installed the plugin again there was not recorded | Manifest 0.1.1. Whether a new session gets a new version without a step at that list was not tested. 22 `PASS`, 0 `FAIL`, 5 `NOT_RUN`, 1 `UNSUPPORTED` (GraphQL). `github.state_branch` is `PASS` (section 6: `NOT_RUN` with HTTP 400); the unreadable signs of a deployment are named as a limit to agree on. P7A-AC4 holds live. |
| A wake-up with no run | scheduled, 09:55 and 10:55 | The fixed prompt, with version 0.1.0 (both ran before the fixes of section 6 were merged) | `NOT_CONTINUED`: "there is no active Gvidanto run in this repository; a wake-up never starts one. Disable the scheduled task if it is no longer needed". Nothing in the repository changed. These are the first two sessions the schedule itself started. |
| The start | The owner, 11:45 | `/gvidanto:start --store-branch --store-deploy-unknown` with a goal in one sentence (a new command with a test and a README text) in an interactive cloud session | Accepted. The target was the default branch although the clone has no `origin/HEAD` and the session works on a branch of its own (P7A-AC1 live). The branch `gvidanto/_state/main` was created with a plain push through the cloud proxy (P7A-AC3 live). Among the nine questions was the right `deploy`, asked because "deployment signs could not be read here" (P7A-AC2 live). The owner answered three product questions and granted six rights; the plan had one phase. Six state commits, one per save, each on the one before. |
| Session A stops | The owner, 11:49 | The owner stopped the session right after the Implementer of the phase was launched | Last save 11:49:21: stage `IMPLEMENT`, no commit of the phase, no phase branch on GitHub, no pull request. Lease generation 1, held for the agent until 13:49:21. The session did nothing after that. |
| A wake-up while the lease is held | scheduled, 11:55 and 12:55 | The fixed prompt, each in a fresh checkout | `NOT_CONTINUED`: "another session holds the run … until 2026-12-25T13:49:21Z; this wake-up did nothing". The service branch stayed at the commit of 11:49:21 from the stop until 13:55:39, watched from the workstation. |
| The takeover | scheduled, 13:55 | The fixed prompt, in a fresh checkout with no file of session A | **PASS.** At 13:55:39 the session found the run on the service branch, took the lease as generation 2, restored the work tree at the base commit and got the same action again (`IMPLEMENT`, the same identifier, count 2). Then, each exactly once: the commit of the phase (13:56:33), the agreed check (45 passed, Linux, Python 3.13.18), the push, the pull request (13:56:51), a fresh review of that head (`PASS`, no finding), the merge gate (allowed, with the notes of D-089 and D-092), the squash merge with the reviewed head (13:57:59), the check after the merge on the merge commit (`PASS`) and the end of the run (13:58). The journal holds one intent each for the push, the pull request and the merge, each with attempt 1 and a confirmed result. On GitHub: one new pull request, merged once; the two older open pull requests and the other branch untouched; the session's own working branch was never pushed. No question was asked and no right changed: the grants are the six of 11:48. Nobody typed anything between the stop and the end. |
| The result | The workstation | A fresh clone of the sandbox after the merge | The agreed check passes (45 tests, Windows, Python 3.13); the new command prints the totals as one JSON object with sorted keys that `json.loads` reads back, the invalid rows on standard error and exit code 1, as the plan says; the old commands print what they printed; the README describes the command. |
| The run report | The workstation | `python scripts/gvidanto.py report` on that fresh clone | Read from the service branch: 1 of 1 phases merged by the module and checked after the merge, 0 merged outside; 4 agent actions issued, 1 reissued, 1 work tree restored, 0 write retries, 0 writes without a confirmed result, 1 pull request merged, 0 with more than one merge record; completed without rescue 1/1; journal 33 entries, none damaged, duplicated or missing. It matches GitHub. The clone was unchanged afterwards. |
| A wake-up after the end | manual, 14:02; scheduled, 14:55 | "Run now", then the next hour mark of the schedule | Both `NOT_CONTINUED`: "the run … is finished; nothing was continued. Disable the scheduled task: Gvidanto created none and does not remove one". Nothing changed. |
| Two presses at once | manual, 14:05 | "Run now" twice, two seconds apart | The provider started one session, not two, and it answered as the row above. Two sessions of one task at the same moment were not obtained this way. |

### Open in this phase

Not run when this phase was merged. The first three were run on 2026-12-26
with version 0.1.3 and are recorded in section 9; they are kept here as they
stood:

- **Live refusals of a wake-up**: a paused run, a run at a stop that waits
  for the owner, and a run at a usage limit recorded with
  `limit --until <UTC>`. Each is covered by a regression
  (`tests/test_engine_store.py`, `ContinueTest`; `tests/test_engine_execute.py`,
  `LimitTest`) and none was observed
  in a cloud session.
- **Manual recovery in a fresh clone**: the owner's `/gvidanto:resume` in a
  new clone on the workstation, for a run on the service branch. The offline
  handover (`demo --handover`, `tests/test_handover.py`) is a simulation and
  is recorded as one.
- **The schedule**: still enabled, by agreement with the owner, until these
  checks are made; agreed for at most 48 hours from 2026-12-25, 08:55 UTC.
  Its shutdown by the owner is recorded when it happens (P7-AC3).
- **Linux**: the suite on the final commit in a cloud session (P7-AC5).
  Since run on the commit of version 0.1.4: section 10.

### Repositories with active CI workflows (P7-AC4)

Investigated from GitHub's documentation, not live: the sandbox has no
workflow by design, and no hosted minute was spent. The question was whether
the refusal of the service branch in a repository with an active workflow
(D-047) could be lifted safely.

| Question | What the documentation says | Consequence |
| --- | --- | --- |
| Does a push to the service branch start a workflow of the default branch? | A `push` run belongs to the tip commit that was pushed, and `push` "includes workflows that are not merged into the default branch"; a `create` run belongs to the last commit of the created branch ([Events that trigger workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)). The page does not say in so many words that only the workflow files of that commit are used. | The service branch shares no history with the project and holds only the files of the store, so its commits have no workflow file. Read this way, its creation and its pushes start no run of GitHub Actions. This is a reading of the documentation, not an observation. |
| Which events use the default branch's workflows instead? | `delete` runs on the last commit of the default branch, and only a workflow file that is on the default branch is started by it. | The module never deletes the service branch. An owner who deletes it later may start a workflow of the default branch that listens to `delete`. |
| What reacts to a push without a workflow file? | Webhooks and installed applications: external CI services, deployment services that build every pushed branch, mirrors. Reading them needs administration rights the module does not ask for, and an application's own configuration is outside GitHub. | This is the part that cannot be read. A repository with an active workflow is more likely to have such listeners, and the module has no way to tell. |

Result: the refusal stays the default (D-047), and no option to set it aside
was added. What the documentation says about workflow files would have to be
shown by a live trial in a repository with workflows, at the cost of hosted
minutes, and the listeners outside GitHub Actions stay unreadable in any
case. The supported way for such a repository is the local store: the run is
continued by `/gvidanto:resume` in the checkout that holds it, or by a local
scheduled task that opens a session there (guide, "Scheduled wake-ups"). A
cloud wake-up cannot find such a run and says so.

## 8. Phase P8: hardening

**Everything in this section is fixture-based.** The checks ran the real
module against the simulator of GitHub (`gvidanto/sim.py`), bare repositories
on this machine as origins, real Git and a fake clock, on Windows 11. They
show what the module does with a given answer of GitHub. They do not show
GitHub, a hosted CI system or a cloud session: no hosted check ran against a
commit of a run, no live repository required a check or an approval, no usage
limit was reached, and no scheduled task woke a run of this version. Where a
live observation of an earlier phase is the reason for a change, the row says
so; that observation is not evidence for the new behaviour.

| Check | Kind | What ran | Result |
| --- | --- | --- | --- |
| A wait for checks and a wait for a review (P8-AC1) | simulated | `tests/test_engine_merge.py`, `OutsideWaitTest`: the simulator reports running checks, a required check that has not reported, a missing approval and requested changes | The run records `WAIT_CHECKS` or `WAIT_EXTERNAL_REVIEW` with the last observation, who acts next, the action, a deadline (24 hours, 7 days) and what reads the facts again. The start and the deadline stay the same through rechecks, a reload and a wake-up. Past the deadline the run stops for the owner, and `resume` starts a new wait. A refused gate, a pause and a usage limit stay what they were |
| Runs saved by the earlier version (P8-AC1) | simulated | `tests/test_state.py` (upgrade 5 to 6), `tests/test_engine_store.py` (`EarlierSchemaTest`), `tests/test_engine_merge.py` (a run saved at "the merge gate cannot decide yet") | A run of schema 5 loads, names who acts on its wait, goes on with the same action, and its earlier stop for running checks becomes a wait for checks when it is read again |
| The owner's decision about wake-ups (P8-AC2) | simulated | `tests/test_engine_store.py` (`ContinueTest`), `tests/test_render.py` (`WakeupsLineTest`), `tests/test_cli.py`, `tests/test_demo.py` | The question is asked with the other rights. A grant is recorded with its scope and its end (the named time, or 7 days); a refusal is manual operation. A wake-up continues nothing in manual operation or after the end, and says why. The status shows the decision and, apart from it, the wake-ups that really continued the run: an agreement is never counted as a wake-up |
| Bounded polling and rate limits (P8-AC2) | simulated | `tests/test_ciwait.py` (`WaitTest`), `tests/test_engine_merge.py` (`GateTest`, `TargetChecksTest`) | A read waits at most the set bound with a growing interval and stops for a time GitHub names; the stop names that time |
| The checks of the merge commit (P8-AC3) | simulated: **fixture-based CI evidence, no hosted CI** | `tests/test_engine_merge.py`, `TargetChecksTest`: the simulator reports check runs and statuses for the merge commit, for the head of the pull request and for a later commit of the target | Only the results of the merge commit count. Passed: the phase is done once. Running: a wait that a restart and a wake-up take up again. Failed or cancelled: a stop, and a re-run that passes advances exactly once. Not read or denied: a stop that names what was not read. A target that moved on does not change the commit that is read. Nothing reported: the phase goes on and the journal says so, unless the run was started with `--target-checks required` |
| A project without CI | simulated, offline | `python scripts/gvidanto.py demo`, `acceptance`; `tests/test_demo.py`, `tests/test_acceptance.py` | Two phases are merged and checked as before; nothing waits for a result that no system reports |
| The service branch stays refused where it is unsafe (P8-AC4) | simulated | `tests/test_engine_store.py`, `BranchStoreTest` | An active workflow, a sign of a deployment, a governed branch and rules that cannot be read each refuse the branch before anything is written, whatever the owner accepted |
| Nothing leaks into a new run (P8-AC5) | simulated | `tests/test_engine_merge.py` (`NewRunTest`), `tests/test_engine_prepare.py` (`GoalOrderTest`, `PlanModeTest`), `tests/test_engine_store.py` (`ContinueTest`, `LeaseTest`) | A new run starts with no right, no reviewer decision, no wait and no count of wake-ups of the run before. A right that ran out and an ended agreement stop their own action and nothing else. Both input modes, the order between a plan and its execution, a head changed after the review, a repeated wake-up and a repeated resume behave as documented |
| A gate that lacks only the right to merge | simulated; the stop it replaces was seen live in P6 and P7 | `tests/test_engine_merge.py`, `MissingRightTest` | The stop says that the pull request is ready, that a right is never added to a run under way, and names the two ways on. A merge the owner then makes at the reviewed commit is taken over by `resume` |
| A commit that never left its session | simulated, with two real checkouts of one origin; the gap was found in P7 | `tests/test_engine_store.py`, `test_a_commit_that_never_left_its_session_is_named_as_lost_with_the_ways_on` | A fresh checkout finds the run on the service branch, cannot find the commit, recreates nothing, publishes nothing and stops: the commit is neither in the checkout nor on the remote, with the two ways on. The owner's `resume` there says the same |
| The Planner reads the target as fetched (P8-AC7) | simulated, real Git | `tests/test_engine_prepare.py` (`TargetReadTest`, `LocalTargetReadTest`), `tests/test_workspace.py` (`TargetCommitTest`) | A checkout behind its remote or on another branch is not what the Planner is given: it reads a clean copy of the commit a phase would start from, and the journal names that commit |
| Refused results and a blocked Implementer (P8-AC7) | simulated | `tests/test_engine_execute.py` (`RefusedResultTest`, `OutsidePlanTest`) | A refused result is journalled and leaves the state as it is; the third in a row stops the run. An Implementer's block commits nothing, and the failed checks are run on the base of the phase: the stop says which fail there as well |
| A usage limit ends the lease (D-095) | simulated; the delay it removes was seen live in P7 | `tests/test_engine_store.py`, `LeaseTest` | After `limit`, recorded from another session or a terminal, no session holds the run; after the reset any session resumes, and a late write of the stopped session is refused |
| GitHub's own "blocked" beside a missing check or review (D-103) | simulated: the simulator reports "blocked" while a rule it can judge is unmet, as GitHub's documentation describes that state; not observed against GitHub | `tests/test_engine_merge.py`, `OutsideWaitTest` (the tests named "blocked", and `test_a_required_check_that_passes_while_the_gate_waits_for_it_is_merged_by_the_same_look`) | Beside a required check that runs, or a missing approval, the run waits with its deadline and an agreed wake-up reads the facts again. A required check that passes while the gate waits for it is merged by the same command, after one more look. Alone and still there after that look, "blocked" is a refusal for the owner. An approval the gate reads does not merge while the state stays "blocked" |
| An outage during a wait (D-099, D-100) | simulated | `tests/test_engine_merge.py`: `test_an_outage_neither_ends_nor_restarts_a_wait_at_the_gate`, `test_an_outage_beside_githubs_blocked_neither_ends_nor_restarts_the_wait` (a required check, a required approval), `test_an_outage_neither_ends_nor_restarts_the_wait_for_the_checks_of_the_target` | The start and the deadline of the wait are the same after the service answers again; the stop in between names the service as the one that acts |
| A consent to a deployment that ended or was never given (D-103) | simulated | `tests/test_engine_merge.py`: `test_an_ended_consent_to_a_deployment_is_not_answered_with_merge_it_yourself`, `test_a_consent_to_deploy_that_was_never_given_is_not_answered_with_merge_it_yourself` | The gate stays refused and does not advise a merge by hand |
| A state of a later schema, and a damaged one of schema 5 (D-103) | unit | `tests/test_state.py` | A later state is refused with "saved by a later version" and the remedy; a damaged wait is refused by the validation, with no traceback |
| The run report | simulated | `tests/test_report.py`, `AfterTheEndTest` | Closing a finished run later adds no time; a phase merged outside the run is not counted as completed without rescue |
| Symbolic links | Windows: skipped; Linux: section 10 | `tests/test_packaging.py`, `RemoveTreeTest` | On the Windows workstation the four tests of real symbolic links are skipped, because the account may not create links. They ran and passed on Linux in P5 (section 4) on an earlier commit; the run on the final commit was open when this phase was merged and is in section 10 |

Not run when this phase was merged:

- The live repetition of the affected scenarios of P6 and P7 with this
  version: a start that asks about wake-ups, a scheduled wake-up that the
  status then counts, the stop for a missing right to merge followed by the
  owner's merge, a recorded usage limit followed by a resume in a new
  session. It needs the merged version in the owner's sessions. Since made
  in part (section 9, which lists what it did not show): no wake-up
  continued the run, so none was counted, and the merge was made by the
  development session at the owner's instruction.
- The suite on Linux on the final commit (since run, section 10).
- A repository with hosted checks or required approvals: a wait for checks
  or for a review, and the checks of a merge commit, against GitHub itself.
  This includes the merge state GitHub reports there: that it is "blocked"
  while a required check or review is missing is taken from GitHub's
  documentation, and the module was not run against such a repository.

## 9. Phase P8: the supervised live run of version 0.1.3

On 2026-12-26 (UTC), against the private sandbox repository of P6 and P7 (no
workflow, no hosted check), with version 0.1.3 (commit `b3c53bc`) in the
cloud sessions and on the workstation. One run with one phase (a new command
with a test and a README text) was taken through the stops that sections 7
and 8 list as open. The hourly task of section 6 was still the only schedule.

Who did what is part of the record:

- **the owner**: typed by the owner in a session of their own, in the cloud
  or on the workstation.
- **the development session**: done by the session that develops this plugin,
  at the owner's instruction given in the build conversation and with the
  owner's sign-in. Two steps of the run were made this way and are marked:
  the merge of the pull request outside the run, and `/gvidanto:resume` sent
  in a new cloud session. The owner typed neither.
- A wake-up is **scheduled** (the provider's schedule started the session on
  the hour mark; nobody pressed anything) or **manual** (the development
  session started the task on request through the provider's interface), as
  in section 7.

No hosted check ran, no rule of the repository required a check or an
approval, and no usage limit was reached: the limit below is a record made by
hand, and no quota was used to make it.

| Check | Who or what started it | What ran | Result |
| --- | --- | --- | --- |
| The version in a new cloud session | the owner, 07:55 | `/gvidanto:doctor` in a new interactive cloud session | Manifest 0.1.3. How the account's copy of the plugin came to that version was not recorded. |
| A start over a finished run | the owner, 07:56 and 08:24 | `/gvidanto:start --store-branch --store-deploy-unknown` with a goal in one sentence | Not started at first: the repository still held the finished run of section 7 (1 of 1 phases merged), and the skill asked whether to close it and start the new request. The owner said yes at 08:24: the finished run was archived on the service branch and the new run started. **Finding, fixed in 0.1.4:** `start` had written its copy of the finished run into the checkout untracked and not ignored, and a hook of that cloud environment then asked the session to commit it; the session refused. Since D-104 `start` keeps the run directory out of Git first (`tests/test_engine_store.py`); this was not tried live with 0.1.4. |
| The owner's decision about wake-ups (P8-AC2) | the owner | The questions of the start | The question about wake-ups came with the rights (D-098) and the owner agreed. The status of the run names the agreement with its end, seven days later, and apart from it says of the wake-ups seen: "None was observed yet: an agreement does not show that a schedule exists." |
| The run up to the stop for a missing right (D-102) | the owner's cloud session, 08:25 to 08:32 | The session ran on. A stop at the launch of the Implementer was planned, as in section 7, and was not made in time | A plan of one phase, the commit, the agreed check (56 tests passed, Linux, Python 3.13.18), the push, one pull request, review round 1 (`PASS`, no finding), then the merge gate: the run stopped with "the pull request is ready to merge, and this run has no right to merge it" and the question whether the owner merges it themselves. Nothing was merged. **Finding, open (wording):** the owner had refused the merge in words; the module never asked for that answer, so its record of the right reads "the owner has not decided about it", not a refusal. The stop is the same either way. |
| A wake-up at a stop that waits for the owner | scheduled, 08:55 | The fixed prompt of `templates/scheduled-task.md`, in a fresh checkout | `NOT_CONTINUED`: "the run … waits for the owner (the pull request is ready to merge, and this run has no right to merge it); it needs the owner's decision (Do you want to merge the pull request yourself?), then /gvidanto:resume. A wake-up answers nothing for the owner: nothing was continued". The service branch did not move. A wake-up that is refused saves nothing, so the status went on saying that no wake-up was observed, as the guide says. |
| The owner's resume in a fresh clone | the owner, 09:05, on the workstation (Windows) | `/gvidanto:resume` in a new clone of the sandbox that had never held the run | The run was found on the service branch and taken over from the cloud session that had ended (two saves at 09:06); the gate was read again and the run stopped at the same stop, with the same two ways on. The clone was clean afterwards: the run directory is ignored. |
| A pause, and a wake-up of a paused run | the owner, 09:07; manual, 09:07 | `/gvidanto:pause` on the workstation, then the task | "The run is paused"; the pull request was not touched. The wake-up: `NOT_CONTINUED`, "the run … is paused; only the owner continues it, with /gvidanto:resume". |
| A usage limit recorded by hand, and a wake-up at it | the owner, 09:09; manual, 09:09 | `/gvidanto:resume`, then in a terminal `python scripts/gvidanto.py limit --repo <clone> --until 2026-12-26T09:22:00Z`, then the task | The status: waiting for the usage limit since 09:09, reset at 09:22 "as recorded", the owner acts next. The wake-up: `NOT_CONTINUED`, "the run … waits for the Claude usage limit to reset; the owner continues it with /gvidanto:resume". **A manual record, not a limit the provider reported.** |
| The merge outside the run | the development session, at the owner's instruction, 09:22:30 | A squash merge of the pull request with the GitHub CLI, bound to the reviewed head commit, under the owner's GitHub account, after the recorded reset time | One merge. The module merged nothing, and the rights of the run did not change. The branch of the phase was kept. |
| The resume after the limit, in a new cloud session (D-095, D-102) | the development session, at the owner's instruction, 09:24 | `/gvidanto:resume`, sent in a new interactive cloud session in the owner's browser | One command: the new session took the run although the session of the workstation had been its last holder (the limit record had ended that lease), found the pull request merged at the reviewed commit, took the merge over as one made outside the run, checked the target after the merge and ended the run at 09:24:14, in three saves. The module's outcome: "0 of 1 phases merged by the module and checked after the merge; 1 merged outside the run and checked after the merge, after 1 review round(s)". **Finding, open (wording):** the session summed this up as a finished run with nothing to resume; the text of a `resume` that takes a merge over does not say that it did. |
| A wake-up after the end | manual, 09:25 | The task | `NOT_CONTINUED`: "the run … is finished; nothing was continued. Disable the scheduled task: Gvidanto created none and does not remove one". Nothing changed. |
| The schedule switched off (P7-AC3) | the owner, 09:51 | The owner paused the task in the provider's list of tasks; the task was kept, not deleted | Read back by the development session through the provider's interface: disabled, last started at 09:25. At about 11:10 the newest session of the task was still that one: the hour marks 09:55 and 10:55 had passed without a session. The task had been enabled for just under 25 hours (it was created on 2026-12-25 at 08:55), inside the 48 hours agreed. One field of the task still named 09:55 as its next run after the pause; no run followed. The module created no schedule and removed none. |
| GitHub at the end | the workstation | The pull requests and branches of the sandbox | One new pull request, merged once. The two older open pull requests and the other branches were untouched. The service branch holds the finished run. |

Not shown by this run, and not counted:

- **A takeover in the middle of an implementation with this version.** A
  stop at the launch of the Implementer was planned, but the session had
  already run on to the merge gate, so no scheduled session had work to
  take over. That was seen with version 0.1.1 (section 7, run A) and not
  again.
- **A merge by the module with this version.** The right to merge was
  withheld on purpose, so the gate never allowed a merge, and the run had
  one phase. The module's own merge, a second phase that starts from it, a
  head changed after the review and a failing check were not repeated.
  They were seen live with earlier versions (sections 5 and 7) and are
  covered for this version by regressions only.
- **A wake-up that continues a run and is then counted by the status.** All
  four wake-ups of this run (one scheduled, three started on request) found
  a run they must not continue and were refused, which is what they were
  for. The count of observed wake-ups
  stayed at zero.
- **A usage limit reported by the provider**, **hosted checks** and
  **required approvals**: as in section 8.
- **Version 0.1.4 in a run.** The corrections of D-104 are shown by
  fixtures only.

## 10. Version 0.1.4: Linux, and `/gvidanto:version` live

On 2026-12-26 (UTC), in one interactive cloud session (Claude Code on the
web) that the owner started on this repository, with the plugin of the
owner's account at version 0.1.4. The owner sent both messages of the
session: the first typed, the second a prompt the development session had
prepared. The development session read the results from the log of that
session and from the answer the owner copied. The session was told to change
nothing; its work tree was clean at the end, and it made no commit, no push
and no write on GitHub.

| Check | What ran | Result |
| --- | --- | --- |
| `/gvidanto:version` in a live session (D-104) | The first message of the session, typed by the owner. The skill ran `version --json` of the account's copy of the plugin with `python3`, the first launcher it tries | The module's text: "Gvidanto 0.1.4. It reads and writes runs of state schema 6 and brings runs of an earlier schema forward when it loads them; a run saved by a later version is refused." The session saw no request for a permission; it cannot see what the owner's application showed, and the owner did not mention one. The question how to update, for which the skill reads the README of the copy, was not asked. |
| The suite on Linux on the commit of version 0.1.4 (P7-AC5, P8-AC6) | Commit `72a5a11` (version 0.1.4, the head of the default branch that day) checked out detached; Ubuntu 24.04.5, Git 2.43.0; for each Python `python -m unittest discover -s tests -v` with `PYTHONUTF8` and `PYTHONIOENCODING` unset, one run after another | PASS on Python 3.11.18, 3.12.3 and 3.13.18: 1811 tests each, no failure and no error. Skipped on all three: three tests of Windows batch files and drive letters (`tests/test_proc.py`). Skipped on 3.11 alone: the check of f-string syntax newer than 3.11 (`tests/test_package.py`). Python 3.14 and 3.15 are not installed there. |
| Symbolic links and linked work trees | The same three runs | The five tests of `RemoveTreeTest` with file and folder links (`tests/test_packaging.py`), the four that the Windows workstation skips among them, and the test of a linked work tree (`tests/test_workspace.py`, `EnsureExcludedTest`) ran and passed on each Python; none was skipped. The session ran as root. |
| The demo, the doctor and the version from the checkout | `python3 scripts/gvidanto.py demo`, `doctor --offline --allow-self` and `version --json`, with Python 3.13.18 | Exit code 0 each. The demo: "Result: OK", 261 commands. The doctor: 13 `PASS`, 0 `FAIL`, 2 `NOT_RUN` (subagents; the GitHub checks, which an offline run leaves out), 1 `UNSUPPORTED` (GraphQL). The version: 0.1.4, state schema 6. |

Not run there: macOS, Python 3.14 and 3.15 on Linux, `acceptance`, and a run
of the plugin with version 0.1.4.

## 11. Phase P9: version 0.2.0, on the tree before its rebase

On 2026-12-26 and 2026-12-27 (UTC), on the workstation of the "Environment" table, with
Claude Code 2.1.358 and GitHub CLI 2.95.0. The checks ran on commit `fdaa34f`,
the last commit of the phase branch, before its rebase, that changed the
module or its tests of behaviour. The three commits after it, up to
`2d031c1`, change the README, the
description and the keywords of the two manifests, documents and the tests
that read documents (D-111), and add one test of a refusal that existed
before; none of them changes the module. The package and the installations
below are of `2d031c1`, and the commit of that branch that added this section
(`10b59fc`) changed no file the package held.
**The commits named in this section are of the phase branch before its
rebase.** After these checks the default branch received version 0.1.5:
`start` never continues a run (D-113), a task is kept where its own request
says (D-115), a failed command removes only what it made (D-116), the
instructions of the repository moved to `.claude/CLAUDE.md` there too
(D-114), and every publication needs a fresh approval (D-112). The phase
branch was then rebased onto it, reconciled with it, and its commits were
folded into one, so that every commit of the default branch that names
version 0.2.0 holds the whole of it. `fdaa34f` and `2d031c1` name commits of
the branch as it stood before: they are not ancestors of the commit that is
merged and are named only in the earlier history of the pull request, and the
tree these checks ran on held the `start` and the stores of version 0.1.4.
"The base of this phase" below is the default branch before
version 0.1.5. Everything in this section is kept as it was recorded and
holds for that earlier tree; its figures (118 tracked files, the size of
`gvidanto/engine.py`, 1832 and 1834 tests, the size and the SHA-256 of the
package, the projected cost of about 765 tokens a session) are of that tree
as well, and the rebased tree, with the module and the tests of version
0.1.5 added, has other counts, sizes and digests. The cost was measured a
second time under other conditions: for an installation from a clone of
the rebased tree, before the last corrections of its documents, on
Linux with Claude Code 2.1.358, `claude plugin details` estimated about
1,090 tokens, against 765 for the unpacked package on Windows with the same
Claude Code. The descriptions of the skills and agents, which are what a
session always carries, differ between the two trees in one sentence only,
so the tree does not explain the difference, and its cause was not
established. The README gives the larger figure, rounded. Not repeated on the
rebased tree: the suite on Windows and its four Python versions, the
installations, the upgrade and the roll-back (they started from 0.1.4; an
upgrade from 0.1.5 was not tried), the live examples and the live run. The
changes of version 0.1.5 were not run live in this phase; the suite covers
them (`tests/test_engine_modes.py`, `tests/test_engine_storage.py`,
`tests/test_engine_concurrency.py`). What runs on the rebased head is to be
recorded with the pull request, as the next paragraph says.

What a commit cannot say about itself is to be recorded with the pull
request and on the branch `claude/gvidanto-state/build`: the suite on the
head that is merged, the run on Linux on that head, and the installation
from GitHub after the merge. Until it is there, it was not run.

`<package>` is the folder the package was unpacked into, `<config>` a
temporary Claude configuration directory, `<project>` a throw-away Git
repository.

### The source the directory reads (P9-AC1)

| Check | What ran | Result |
| --- | --- | --- |
| The local checks of the plugin directory | `claude plugin validate . --profile directory --strict` with a temporary `<config>` | PASS: "These checks found nothing to report", "Validation passed". On the base of this phase the same command failed on one warning, the `CLAUDE.md` at the plugin root (D-106). The command says itself that the directory also runs a safety scan and a policy review that it does not run |
| The checklist of the directory, read against the tree | The tracked files, their modes, sizes and kinds | 118 tracked files (the hold starts above 512); no symbolic link, submodule or LFS pointer; the largest file that is no image is `gvidanto/engine.py` with 243,994 bytes (a file of 262,144 bytes or more is held; `tests/test_package.py` keeps the limit); the icon is the only binary, a PNG of 1024 by 1024 pixels and 187,295 bytes; a `LICENSE` file and `license: MIT`; front matter with a description in the eight skills and the four agents (`tests/test_package.py`, `tests/test_definitions.py`) |
| The listing data | `plugin.json` read by the validator and by `tests/test_package.py` (`test_the_listing_fields_point_into_this_repository`) | The author, the icon by its path, and three `https://` links into this repository: support (the issue tracker), documentation (the guide), privacy (`docs/PRIVACY.md`); no e-mail address in a manifest (D-105). A wrong icon path and a link that is not `https://` were tried once and the validator warned about both (`ICON_INVALID`, `LISTING_URL_SCHEME`) |
| Attributes that rewrite file contents | `.gitattributes` holds one rule, `* -text` (D-107) | The local validator does not read the file: with a `filter` rule added for a trial it still passed. So a test is the guard (`test_no_attribute_rewrites_file_contents`, `test_text_files_are_committed_with_lf`). A fresh clone with `core.autocrlf=true` checked every file out with LF |

### The acceptance commands (P9-AC4)

The suite, the packaging tests and the handover in a fresh clone of commit
`fdaa34f`; the offline acceptance, which runs the whole suite once more, and
the package in a fresh clone of commit `2d031c1`. Each with a clean work tree,
`PYTHONUTF8` and `PYTHONIOENCODING` unset.

| Check | What ran | Result |
| --- | --- | --- |
| The suite on every installed Python | `py -3.X -m unittest discover -s tests`, two interpreters at a time | On commit `fdaa34f`, Python 3.12.10, 3.13.12, 3.14.3 and 3.15.0rc2: 1832 tests each, `OK (skipped=4)`, in 2,474, 2,244, 2,183 and 2,634 seconds. The four skipped tests make symbolic links, which this Windows account may not create; they run on Linux |
| The packaging tests | `python -m unittest discover -s tests -p "test_packag*.py" -v` | On commit `fdaa34f`, Python 3.13: 57 tests, `OK (skipped=4)`, the same four |
| The handover | `python scripts/gvidanto.py demo --handover` | On commit `fdaa34f`, Python 3.13: exit code 0, `Result: OK`. Both pull requests merged once each on the origin of the sandbox, the first session's checkout deleted and the second session in a fresh clone, 1191 commands, all on the machine |
| The offline acceptance | On commit `2d031c1`: `python scripts/gvidanto.py acceptance`, all four scenarios (no `--fast`) | Python 3.13, exit code 0, `Result: OK (4 of 4 scenarios passed)`: `unit` (1834 tests, `OK (skipped=4)`, 1,788 seconds; the two tests more than on `fdaa34f` are the ones added after it), `demo` (two squash merges, each checked after the merge), `handover` (a new session in another checkout continued from the service branch at the stage `FIX` of the first phase) and `package` (the same SHA-256 twice, 63 files, the unpacked package answered `--help` and ran the demo from a folder with spaces and non-ASCII letters in its name) |
| The package, twice | In a fresh clone of commit `2d031c1`: `python scripts/gvidanto.py package --out <a>` with Python 3.13 and `--out <b>` with Python 3.14, two fresh folders outside the checkout | The two archives are the same bytes (`cmp`), 1,373,238 bytes, SHA-256 `45fd104d2ca83d450deb9797754ce14dd847327b4200b47c228a1cc61d0eeb65`. 63 files under one folder `gvidanto/`: the two manifests and the icon, `LICENSE`, `README.md`, the four agents, the eight skills, the launcher, the wake-up template and the 44 files of the module. No document of `docs/`, no test, no notes of the repository, no run state, no compiled file. Against the package of `fdaa34f` it differs in three files only: the README and the two manifests |

### Installation, upgrade and roll-back (P9-AC3, P9-AC4)

Every `claude plugin` command ran with a temporary `<config>`.

| Check | What ran | Result |
| --- | --- | --- |
| The unpacked package in a clean profile | `claude plugin marketplace add <package>`, `claude plugin install gvidanto@gvidanto`, `claude plugin list`, `claude plugin details gvidanto@gvidanto` | Installed: version 0.2.0, enabled. Eight skills, four agents, no hook, no MCP server; the projected cost that is always on is about 765 tokens a session |
| The package against an installation from a clone | The files of the copy installed from the package compared with the copy installed from a clone of the same commit | The 63 files of the package are byte for byte the files of the clone's copy. The clone's copy holds 55 more: `docs/`, `tests/`, `.claude/CLAUDE.md`, `CONTRIBUTING.md`, `SECURITY.md`, `.gitattributes`, `.gitignore`. An installation from GitHub is a clone, so it carries those too |
| The upgrade of an earlier installation | A clone at the commit of version 0.1.4 added as a marketplace and installed (0.1.4); the clone moved to the release commit; `claude plugin marketplace update gvidanto`, `claude plugin update gvidanto@gvidanto` | "Plugin "gvidanto" updated from 0.1.4 to 0.2.0". The cache keeps the folder of 0.1.4 beside the new one, as Claude Code does after every update; the new one is the installed one |
| The roll-back, as the guide says | Uninstall, `claude plugin marketplace remove gvidanto`, the clone checked out at the commit of 0.1.4, added and installed again | Version 0.1.4 installed. Both versions read and write state schema 6 |
| An installation from a folder | `claude plugin list` after each of the installations above | For a marketplace that is a folder, Claude Code names that folder as the place the plugin is read from, and keeps a copy per version in its cache. The comparison above read the copies of the cache |
| The upgrade from GitHub | Version 0.1.4 installed from the default branch into a clean profile before the merge, kept for the update after it | To be recorded after the merge, on the build-notes branch |

### The examples of the README, live (P9-AC2)

In separate headless sessions of the workstation (`claude -p`), started for
these checks, with the plugin loaded for the session from the unpacked
package (`--plugin-dir <package>`), a mid-size model, and file edits
accepted for the session; no session reported a refused permission. The
profile of the workstation has an older copy installed (0.1.3): the sessions
ran the copy they were given, as the version skill and the doctor's line
`plugin.manifest` showed. The owner's part in a run (the answers and the
rights) was played by the development session. The rows describe the
sessions with the package of commit `fdaa34f` (the version skill and the doctor
were repeated with the package of `2d031c1`, with the same result; that package
differs from the one of `fdaa34f` in the README and the two manifests only); the examples had been run before
with the packages of earlier commits of the phase, which is how the wrong
stop of a simulation (D-109) was found.

| Check | What ran | Result |
| --- | --- | --- |
| The version skill | `/gvidanto:version` | "Gvidanto 0.2.0. It reads and writes runs of state schema 6 and brings runs of an earlier schema forward when it loads them; a run saved by a later version is refused." |
| Example 1, the doctor | `/gvidanto:doctor` in a fresh clone of the private sandbox repository on GitHub | "No blocking problems": 23 `PASS`, 0 `FAIL`, 5 `NOT_RUN`, 0 `UNSUPPORTED`; the checks with status and detail; the agent tool and the four agents found by the session; "Nothing was changed", and the work tree was clean afterwards. The rules of the private repository were not readable on its plan and are reported as such (D-089) |
| Example 2, a goal into a plan | `/gvidanto:start --plan-only` with a goal in one sentence, in `<project>` with a bare repository of the machine as its origin | One message with one product question and its three options (the Planner had found a plan document in the project that the goal did not mention), then the plan: one phase, three acceptance criteria, what is not included, the assumptions, the two rights the plan would need named as not yet decided, and that nothing was implemented because only a plan was requested. No right was asked. In the session with the package of an earlier commit the same goal drew three questions in one message, the storing of the run's state among them, and a plan with four criteria: the questions are the Planner's and differ from run to run. Written: `.gvidanto/` in the project and its line in `.git/info/exclude`; the origin unchanged. In the first trial of this example, with an earlier package, the start was refused, correctly: the origin of the trial named a default branch it did not have ("the default branch of origin could not be read … name the target branch with --target; the request file was removed"); that message is a row of the README's troubleshooting table |
| Example 3, a supplied plan in a sandbox | `/gvidanto:start --plan <file> --simulate` in a second clone of that origin; the plan file has two phases with their criteria | The phases and criteria of the file were kept. Asked: the storing of the state, the wake-ups, and the commands of the check. Phase 1: the Implementer worked in the work tree under `.gvidanto/work/`, the check passed on the exact commit (2 tests), a fresh Reviewer passed it in round 1, and the pull request existed only in the simulator. The run stopped at the merge gate with "the phase is ready, and this run is a simulation, so nothing is merged" and the advice to merge the phase branch by hand or to start a run without `--simulate` (the wording of that tree; since the rebase the stop says to close the run first, because `start` never continues or replaces a run, D-113); nothing reached the origin, which held only its `main` |
| The stop of a simulation (D-109) | The same example with the package of the commit before that fix | The stop named the missing right to merge and advised merging the pull request on GitHub, where there is none. This is how the defect was found; the row above is the run after the fix |
| The hooks folder at the work tree of a phase (D-110) | In the clones of example 3 and of the run below, control hooks in the hooks folder of the repository (`post-checkout`, `reference-transaction`, and for the run below `pre-commit` and `pre-push`), each writing its name, its folder and the value of `GH_TOKEN` to a file outside; a made-up token in the environment of the session of example 3 | The control, a work tree made with plain Git, ran the hooks. In the runs: no `post-checkout`, no `pre-push`, and nothing from the folder of the project. From the work tree of the phase, at the commit: `pre-commit` and `reference-transaction`, and both saw no token. Not shown live, and kept by tests: a clean filter at the reads of the work tree sees no credential of the session, and no hook of a template folder reaches the sandbox of the demo (`tests/test_workspace.py`, `tests/test_engine_execute.py`). Not switched off, and said so on the privacy page: what the user's own Git configuration names, a hook defined in configuration (Git 2.54 and newer) and a file-system monitor among them. The Git of the workstation is 2.39.2, which knows no hook defined in configuration; an independent reviewer of this phase saw one run on Git 2.56 |
| A complete run with a merge by the module | `/gvidanto:start --target <branch>` with a small goal in a fresh clone of the private sandbox repository, on a target branch made for these checks; granted: push, pull requests, merge, the check command, the storing of the state; refused: wake-ups | One product question and the six rights in one message. Then without a further question: the phase branch pushed, one pull request opened against the target branch, the check passed (72 tests), the review passed in round 1, the merge gate allowed, the module merged through GitHub at the reviewed commit, and the check after the merge passed. The run report: "1 of 1 done, 1 merged by the module and checked after the merge", 2 minutes 56 seconds from start to finish. The records of the two headless sessions count four agent launches and 21,906 output tokens of the mid-size model (5,664 and 16,242); what the sessions read is not in that figure. The text of the pull request ends with the corrected sentence about merging (D-109), and no comment was written. The default branch of the sandbox and its open pull requests were not touched. The same run was made twice before, with the packages of two earlier commits of the phase, with the same result (61 and 66 tests then) |

### Not run, and open

- Linux on this version: a cloud session, to be recorded with the pull
  request and on the build-notes branch; not run when this section was
  written. macOS: no
  machine.
- The directory's own validation, safety scan and policy review. Only its
  portal runs them, and nothing was submitted in this phase: the submission
  needs the owner's fresh, explicit approval (D-112).
- The first run after a trial as the README now describes it: since
  version 0.1.5 a real `start` in a project that still holds a simulated
  run is refused with `RUN_CONFLICT` until that run is closed (D-113).
  Covered by the suite, not run live. The same holds for the refusal of a
  local task in a checkout that holds the runs of a service branch (D-115).
- A fix and re-review round with the real agents. No live run had one: in
  the runs against GitHub every review passed in its first round, and the
  one live review that asked for changes, in an early simulated run
  (criterion P1-AC11), ended in a dispute that stopped for the owner. The Expert and the loop limits
  ran with scripted roles only. The loop is covered by the scripted demo
  and the suite (section 2), and the README says so.
- A hosted CI system on a commit of a run, a required approval, a merge
  queue, a real usage limit, a wake-up by a pull-request event, a local
  scheduled task: as in the sections above, covered by fixtures only.
- The live run of this section merged in a private repository without branch
  rules. A cloud session with version 0.2.0 was not started in this phase;
  the scheduled recovery was shown with versions 0.1.1 and 0.1.3 (sections 7
  and 9).
- The minimum version of Git, 2.32, was not itself run: the suites ran on
  Git 2.39.2 (Windows) and, for earlier revisions, 2.43.0 (Linux). Only the
  doctor checks the version; a run does not.
- Private vulnerability reporting was switched off in the settings of the
  repository when `SECURITY.md` was written; switching it on is the owner's
  step, and `SECURITY.md` names the way that works without it.

### Verdicts (P9-AC5)

`GO` is given only for what was shown; each verdict names its scope. The
verdicts were given on the tree before the rebase onto version 0.1.5, as
the start of this section says. Until a run on the rebased head is recorded
with the pull request, they hold for that earlier tree only; that run is
what carries them over.

| Scope | Verdict | Reasons |
| --- | --- | --- |
| Supervised local use: the owner starts a run, answers its questions and its stops | GO | Shown live on Windows with the real Planner, Implementer and Reviewer: the two-phase pilot (section 5), the supervised run of version 0.1.3 (section 9), and with version 0.2.0 the three examples and a complete run with a merge (this section). The suite passed on four Python versions on Windows before the rebase onto version 0.1.5 and, for 0.1.4, on three on Linux; the suite on the rebased revision, on Linux, is to be recorded with the pull request and on the build-notes branch. Not shown: macOS, a fix and re-review round with the real agents, the Expert, and the owner's answer to a stop of a loop or of a dispute |
| Unattended merges on GitHub: the module merges with the right to merge, without a question per merge | GO for a repository without branch rules, as in the trials (private, the caller its administrator). NO-GO beyond that | Shown live in a private repository without branch rules: with version 0.2.0 here, earlier in sections 5 and 7. The merge request names the reviewed commit, and the gate reads every fact again. Required checks, required approvals and the waits for them ran against fixtures only (section 8), and merge queues are refused; there the owner should merge, or watch the first runs |
| Scheduled recovery in the cloud | GO for the scope of the trial: an hourly schedule the owner creates, with an agreement that ends, and a run kept on a service branch. NO-GO as a general promise | Shown live: a session started by the schedule took a stopped run over and finished it without a second pull request or a second merge (version 0.1.1, section 7); four wake-ups that had to refuse did refuse, and the owner switched the schedule off (version 0.1.3, section 9). Not shown live: a wake-up that continues a run and is counted with version 0.1.3 or later, two wake-ups at the same moment, and any cloud session with version 0.2.0 |
| CI handling: waiting for checks, required checks, the checks of a merge commit | NO-GO as proven behaviour | Implemented and covered by regressions (D-099, D-100, D-103), but no hosted CI system ever ran against a commit of a run, and no live repository required a check (section 8). Use it supervised, and read the first waits yourself |
| Readiness for the directory | GO for the submission, which needs the owner's fresh, explicit approval (D-112) | The local checks of the directory pass in the strict profile, the checklist was read against the tree, the README is the listing, says what the plugin is for with the limits beside the promises (D-111), and names what the plugin runs, sends and stores; the privacy, support and security pages exist. Open and outside this repository: the directory's own scan and review; the owner's answers and acknowledgements in the portal; private vulnerability reporting in the repository's settings |

## 12. Version 0.3.0: models, usage limits, recovery and settings

**Almost everything in this section is simulated.** Version 0.3.0 was
developed on 2026-12-27 (UTC) in one cloud session (Claude Code on the web,
Claude Code 2.1.358) on Ubuntu 24.04.5 with Python 3.11.18, 3.12.3 and
3.13.18 and Git 2.43.0, on a checkout of this repository, and was then
brought onto version 0.2.0 (P9), also in a cloud session. The plugin under
development was not installed in a session and drove no run, so it met no
usage limit. A limit of one model did end a subagent of the development
session itself; it was not caused on purpose, and what it showed about the
host is in the table "LIVE VERIFIED". No host fired a hook of the plugin. No
scheduled task was created. No session ran in a terminal, in the desktop
application or in the background for this change, and nothing ran on Windows
or macOS.

The four words below are used exactly so:

- **LIVE VERIFIED**: the behaviour was observed with a real host, service or
  session.
- **SIMULATED**: the real module ran, against scripted roles, a fake clock,
  synthetic hook events, the simulator of GitHub or local origins. It shows
  what the module does with a given input and nothing about the host.
- **NOT RUN**: not exercised; the note says what is known from documentation.
- **UNSUPPORTED**: the environment or the design does not offer it.

### Environment matrix

Rows are where a run is driven; columns are the behaviours of 0.3.0. The
first row is the module under its test suite, which is the only place where
most of this ran; every other row is a real environment.

| Environment | Model directive to subagents | Model-specific fallback | Shared-limit wait | Automatic recovery by a wake-up | Native continuation | Hook recording | Config command |
| --- | --- | --- | --- | --- | --- | --- | --- |
| The module under the test suite (Linux, the cloud development session) | SIMULATED | SIMULATED | SIMULATED | SIMULATED | SIMULATED | SIMULATED | SIMULATED (the launcher ran against temporary directories; see "Run by hand") |
| Interactive CLI (terminal) | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| Desktop application | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| Background session on a local machine | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| Cloud session (Claude Code on the web) | LIVE VERIFIED for the host's side and the alias `sonnet` only (table below); NOT RUN with the plugin: no run of this version named a model to a Manager there | NOT RUN | NOT RUN for 0.3.0 (a plain recorded limit and the owner's resume ran live with 0.1.3, section 9) | NOT RUN | NOT RUN | NOT RUN | NOT RUN as a skill; settings of another device are not there by design |
| Scheduled task in the cloud | NOT RUN | NOT RUN | NOT RUN | NOT RUN (a schedule finished a stopped run with 0.1.1, section 7; never from a usage limit) | UNSUPPORTED: every wake-up is a new session, and only the limited session itself can go on | NOT RUN | UNSUPPORTED by design: the skill runs only when the owner types it; that a scheduled prompt cannot invoke it was not observed |
| Local scheduled task | NOT RUN | NOT RUN | NOT RUN | NOT RUN | UNSUPPORTED, as above | NOT RUN | UNSUPPORTED by design, as above; not observed |
| Plugin hooks fired by a host, on any surface | not applicable | not applicable | not applicable | not applicable | NOT RUN | NOT RUN | not applicable |
| The fallback installation | NOT RUN | NOT RUN | NOT RUN | UNSUPPORTED: wake-ups need the plugin (D-076) | UNSUPPORTED: it has no hooks | UNSUPPORTED: it has no hooks | NOT RUN |

### LIVE VERIFIED

| Check | What ran | Result |
| --- | --- | --- |
| The suite on Linux on the commit of this version | `python -m unittest discover -s tests` on Linux with Python 3.13, on the final commit of the pull request of this version | The run and its counts follow the last commit, so they are quoted in the pull request and not here; no count is written into this file. Python 3.12 is run by the owner separately; no other version and no other system is claimed for this version |
| The manifest, the marketplace file and the hooks file | `claude plugin validate .`, also with `--profile directory --strict`, with `CLAUDE_CONFIG_DIR` in a temporary directory, on the final commit of the pull request | The results are quoted in the pull request, for the same reason. The command checks the files; it fires no hook and submits nothing (D-112) |
| A model alias given to the agent tool, Cloud session | The agent tool of the cloud development session was given a `model` alias for a subagent | In the cloud session that built this version, the agent tool accepted the alias `sonnet` for a subagent, and that subagent's own system prompt named a Sonnet model; the module took no part in this, and no alias other than `sonnet` was tried. This shows that the host took one alias in one session; it does not show the module's directive reaching a Manager, a fallback, or which model a run would get |
| What the host shows at a usage limit of one model, Cloud session, 2026-12-28 | Nothing was started for this: a subagent of the development session, which ran on the Fable model, reached that model's limit while it worked | The host ended the subagent with an error of the type `rate_limit` (HTTP 429) whose text named the model ("You've hit your Fable limit"), a reset time with its time zone, and the advice to switch to another model. The session itself went on after its owner switched the model. So in this one case the model and the reset stood only in a text, and the error type alone did not say which quota it was, as the module assumes. The plugin was not installed: no hook of it ran, the module recorded nothing, and this shows neither a fallback nor a recovery by Gvidanto |

The suite passing is a live fact about the module on Linux, not about any
host behaviour: its content is the simulations below. Nothing else of this
version was verified live. The offline demo, `doctor --allow-self`, the
offline acceptance and the two package builds of the final commit are run
by the integrator and recorded in the pull request as well; none of them
meets a host, a usage limit or a hook.

### Run by hand

In the development session, in a shell, with `GVIDANTO_CONFIG_HOME` pointing
at a directory that did not exist and a new temporary Git repository with a
synthetic GitHub origin as `<project>`:

| Check | What ran | Result |
| --- | --- | --- |
| The read-only forms of `config` | `python3 scripts/gvidanto.py config --repo <project>`, then `config validate`, `config diff` and `config menu 7` with the same `--repo` | Each printed its text; the first screen is the one shown in the guide ("Settings"), with the paths shortened there. `validate` answered "Result: valid" for two empty layers. Afterwards the settings directory still did not exist: reading created nothing |

This is the launcher on Linux, not the skill in a session. Changing a
setting was exercised only by the tests.

### SIMULATED

| Behaviour | What ran | What it shows, and what it does not |
| --- | --- | --- |
| The model directive (D-117) | `tests/test_engine_recovery.py` (`ModelDirectiveTest`, `ManagerModelTest`), `tests/test_models.py`, `tests/test_guide.py`, `tests/test_definitions.py` | Every agent action names the model, the fallbacks and the commands for a refusal; the guide tells the Manager to pass the model and never to choose one; a strict run names no fallback and refuses a session known to be on another model. The roles are scripted: no host was given an alias, and which model would run is not shown |
| Fallback to the next model and back (D-118) | `ModelDirectiveTest`, with a fake clock | `fable`, then `opus`, then `sonnet`, and `fable` again after the recorded reset; with the return switched off a role stays on the models that were never passed over and does not move back up, and only when none of those is left are the models whose limit is over as recorded used again; an unavailable or paid model does not come back by itself, and a model recorded as paid stays so whatever is recorded later and is not cleared by `resume`; a role whose own list is used up waits. The limits are records typed into the module, not limits of an account |
| The result that is out when a model or a limit is recorded | `HeldResultTest`, `tests/test_state.py` | It is accepted once, for the revision it was issued at, and refused after a later save |
| The wait at a shared or unknown limit, and recovery by a wake-up (D-119) | `WakeUpRecoveryTest`, `RaceTest`, `FreshCloneTest`, `StageTest`, `EarlierRunTest`; `tests/test_survey.py`, `tests/test_render.py` | A wake-up ends an eligible limit and nothing else: not before the recorded reset or the cooldown, not without the agreement, not in manual recovery, not while paused, not behind a decision of the owner, not past the bound on attempts; two wake-ups at once recover once; a session in a fresh clone recovers a run on a service branch; a limit at each stage of a phase is recovered without a second push, pull request or merge; a run of schema 6 is left as it was. The clock is fake, GitHub is the simulator, the origin is local, and the "wake-up" is the test calling `continue`: no schedule existed |
| Native continuation and the hooks (D-120) | `tests/test_hooks.py` | A synthetic `StopFailure` event with `rate_limit` for the lease holder's session records a limit once; other error kinds are no limit; a hook of another session, a stale one or another project changes nothing, and a limit is saved only on the state the lease was checked on; for a run on a service branch an unrelated event, an agent's, another error and a session start reach no remote and change no file, the holder's rate limit is checked again on the branch, a copy that is behind the branch is not believed, and a remote that does not answer leaves no record and no lock (`ServiceBranchTest`, with a local origin); an event marked as a subagent's or a teammate's (`agent_id`, `teammate_name`) writes nothing although it carries the Manager's session identifier (`test_an_event_of_a_subagent_or_teammate_never_writes_for_the_manager`); the family of the model is kept; the limited session ends its own limit when it calls the module again, bounded, not while paused and not when the owner refused wake-ups; the command never fails. A late copy of an event of the session that still holds the run is recorded like a new one, because the host's event carries no generation (`test_a_late_event_of_the_session_that_still_holds_the_run_cannot_be_told_from_a_new_one`): SIMULATED, and no host event was observed, so whether a host ever delivers an event late or twice, or fires `StopFailure` inside a subagent, is not known and not stated in its documentation. **A synthetic event proves only the module's side of the path**: that a host sends such an event for a plugin hook, in which sessions, with which fields, and that an interactive session really continues at the reset, is taken from the Claude Code documentation and was not observed |
| Settings (D-121) | `tests/test_config.py`, `tests/test_configcli.py`, `StartSettingsTest`, `tests/test_cli.py` | The closed vocabulary, the layers, the model choice as one unit, the project identity, a foreign and a damaged file, the lock, the reset with its token, the menu, untrusted words refused, a start that stores the resolved values or refuses unreadable settings before anything is written. Real files in temporary directories on Linux; `tests/_support.py` sets `GVIDANTO_CONFIG_HOME`, so no test reads the developer's own settings. The Windows and macOS locations are computed in code that never ran on those systems |
| No paid usage (D-123) | `NoPaidContinuationTest` | No source of the module sets, reads or spends paid usage, and the guide tells the Manager never to accept it. This is a check of the sources, not of an account |
| The report and the doctor (D-122) | `tests/test_report.py`, `tests/test_doctor.py` | The block "Models and recovery" from stored records, and the doctor's rows for the settings, the policy of the next run, the hooks and usage credits (always `NOT_RUN`) |

### NOT RUN, and why

| Scenario | Why it was not run | How to run it |
| --- | --- | --- |
| A real usage limit, of one model or of the account | Reaching one means using up a subscription on purpose, and where extra usage is on it can cost money. Neither is done without the owner | In a throw-away project, start a run and work until the host reports a limit; note what the host shows, whether the hook recorded it (`/gvidanto:status`), and what continues the run |
| A hook fired by a host | It needs the plugin of this version installed in a session and a turn that ends with an API error | Install this version, start a run in an interactive session, and compare the journal of the run with what the session showed after such a turn |
| Recovery from a limit by a real scheduled task | No schedule is created without the owner's approval, and it needs a real limit | A run on a service branch with wake-ups agreed, one task from `templates/scheduled-task.md`, a recorded limit with `--until` a few minutes ahead, then the next firing of the task |
| Native continuation in a terminal or desktop session | It needs a real limit in an interactive session | As the first row, in an interactive session that is left open until the reset |
| A scheduled task pinned to another model than the run's first | No schedule was created | The same as the third row, with the task pinned to a model of the run's order, and once to a model outside it (expected: refused) |
| `/gvidanto:config` typed in a session, and Claude not invoking it on its own | The plugin of this version was not installed in a session | Install it, type `/gvidanto:config`, then ask for a setting change in words without the command (expected: nothing is changed) |
| The settings locations on Windows and macOS | No such machine was used | `python scripts/gvidanto.py config` on each, then `config set recovery.auto off` and `config reset recovery.auto`, and look at the path it names |
| Interactive CLI, desktop application and background sessions | None was started for this change | A run with `--simulate` in each, as in "How to check the Manager and the subagents yourself" of `CAPABILITIES.md` |
| The whole suite on Windows for this version | The workstation of the earlier sections was not used | `py -3.12 -m unittest discover -s tests` and the other installed versions |

### UNSUPPORTED

- Reading or guaranteeing the billing settings of an account, usage credits
  included: the plugin has no access to them.
- Selecting or verifying the model of the Manager's session: no variable or
  substitution of the host names it, and only the owner switches it.
- A fallback chain inside one scheduled task: a task runs on the one model
  pinned for it.
- A cloud task continuing a run kept in the local store of a machine.
- Hooks in the fallback installation.
- Telling a late hook event of the session that still holds the lease from
  a fresh one: the host's event carries no generation and no time, and
  Claude Code does not state that `prompt_id` identifies one delivery, so
  the module does not use it.
- Recording, by a hook, a rate limit that stops only a subagent: an event
  marked as a subagent's is ignored; the Manager reports such a limit with
  `model-report`.
- Recording, by a hook, a rate limit of a run on a service branch when the
  remote does not answer in time: nothing is recorded; the lease ends by
  itself or by the owner's `limit`, and a wake-up or `/gvidanto:resume` goes on.

## 13. Version 0.4.0: adaptive reviews and bounded review rounds

**Everything about the behaviour of a run in this section is simulated.**
Version 0.4.0 was developed on 2026-12-28 (UTC) in a cloud session (Claude
Code on the web) on Linux with Python 3.13. The plugin under development was
not installed in a session and drove no run: no real Reviewer wrote a report
in the new format for it, no host was asked for a model by it, and no second
review was made by a real agent. The four words mean what section 12 says.

### Checks of the final commit

These ran for real, on Linux with Python 3.13.18, in a clean clone from
GitHub at commit `fa3d3ac`, the last one that changes the module, its tests
or anything in the package; what follows it changes documents only. They say
something about the module and its files, not about a host or an agent.

| Check | Result |
| --- | --- |
| `python -m unittest discover -s tests` | 2358 tests, OK, 3 skipped |
| `claude plugin validate .`, also with `--profile directory --strict`, with `CLAUDE_CONFIG_DIR` in a temporary directory | Passed, both, without a warning |
| `python scripts/gvidanto.py doctor --allow-self` | 32 PASS, 0 FAIL, 5 NOT_RUN, 1 UNSUPPORTED; exit code 0 |
| `python scripts/gvidanto.py demo`, also with `--handover` | OK, both (scripted roles) |
| `python scripts/gvidanto.py acceptance` | OK, 4 of 4 scenarios |
| `python scripts/gvidanto.py package --out <dir>`, twice, compared byte for byte | 75 files, the same bytes both times |

Python 3.12 is run by the owner separately; no other version and no other
system is claimed for this version.

### Run by hand

With the launcher on Linux, `GVIDANTO_CONFIG_HOME` pointing at a temporary
directory and a temporary Git repository with a synthetic GitHub origin as
`<project>`:

| Check | What ran | Result |
| --- | --- | --- |
| The first screen and the list of the other settings | `python3 scripts/gvidanto.py config --repo <project>`, then `config menu 7` | The defaults of every role, the order of every risk, the limits and their origins, as printed in the guide; the settings directory still did not exist |
| The examples of the README and the guide | `config set` with `roles.implementer`, `review.normal`, `review.second_pass`, `review.max_rounds`, `review.minor_rounds`, `limits.fix_rounds`, `review.routing`, `review.style`; then `config validate`, `config diff`, `config reset` | Each was taken and shown with its layer. `review.max_rounds 3` beside the default limits, and an order for a risk beside `review.routing fixed`, were taken with a note; `review.max_rounds 99` and `review.style on` were refused and changed nothing |
| The schema of the settings file | `config.json` read with a `review.*` key in it and after the last one was reset | Schema 2, then schema 1 |

This is the launcher, not the skill in a session, and no version 0.3.0 was
started on such a file.

### SIMULATED

| Behaviour | What ran | What it shows, and what it does not |
| --- | --- | --- |
| The risk of a change (D-124) | `tests/test_risk.py` | The risk and its reasons for given Git output, the highest of mixed files, prose for agents, unreadable input. It does not show how often the rule is right for real projects |
| The choice of the reviewer (D-124) | `tests/test_routing.py`, `tests/test_config.py`, `tests/test_engine_review.py` | The order for every risk, author and setting, with models passed over and with a strict model. It shows which model is named, not which one ran, nor that the default order finds more faults |
| Two reviews in a round (D-125) | `tests/test_routing.py`, `tests/test_engine_review.py` | Two actions with identifiers of their own, both needed on the current head and base, no result of the first in the brief of the second, the findings of both in one fix. The reviewers are scripted: their independence is not shown |
| The ceiling of rounds (D-126) | `tests/test_engine_review.py`, `tests/test_engine_loop.py`, `tests/test_loop.py` | The sequence with the expert, the stop with an open pull request, the one round of the owner's `fix`, for findings that vary, disputes, refused reports and restarts |
| The weight of findings (D-126) | `tests/test_review.py`, `tests/test_engine_review.py`, `tests/test_briefs.py` | A report whose severity, category and `blocking` disagree is refused; minor findings go along early and are reported later. Whether a real Reviewer picks the right category is not shown |
| Settings and earlier runs (D-127) | `tests/test_config.py`, `tests/test_configcli.py`, `tests/test_state.py`, `tests/test_engine_store.py` | Bounds, layers, origins and notes; a run of schema 7 goes on by its own rules |

### NOT RUN, and why

None of these was run: the plugin of this version was not installed in a
session, and a live run uses the plan of its owner.

| Scenario | How to run it |
| --- | --- |
| Real reviewers in the new format, with the order by risk | In a throw-away project: `/gvidanto:start --simulate` with a small change of ordinary code; `/gvidanto:status` during the review. Expected: `Review: risk normal`, `fable` named when `opus` wrote it, and a report the module takes at the first hand-in |
| Two reviews of a sensitive change | The same with a change of a file such as `auth.py`. Expected: two separate subagents, "review 1 of 2" and "review 2 of 2", another model named for the second, two files under `reviews/`, and the merge gate only after both |
| Documentation only | The same with a change of `README.md` alone. Expected: `risk simple`, `sonnet` named first |
| A fix and a second round | A task whose criterion the first implementation is likely to miss. Expected: a finding with its category, a fix in the same pull request, and round 2 on the whole change |
| The ceiling and the owner's answer | The same with `review.max_rounds 1` saved for the project and a review that asks for changes. Expected: a stop for you, an open pull request, and after `fix` exactly one more fix and review |
| Fallback of a reviewer at a real limit | Needs a real usage limit (section 12). Expected: the next model of the order, never a review by the agent that wrote the change |
| `/gvidanto:config` with a `review.*` key, typed in a session | Install this version, type the examples of the guide |
| A run of 0.3.0 continued by 0.4.0 in a session | Start a run with 0.3.0, update the plugin, `/gvidanto:resume` in a new session. Expected: one review a round, in the old format |
| The usage of a second review | Compare the usage your account shows before and after such a round; the module cannot see it |
| Windows, macOS, and other versions of Python | `python -m unittest discover -s tests` on each |

## 14. Version 0.5.0: corrections and continuity

**Everything about the behaviour of a run in this section is simulated.**
Version 0.5.0 was developed on 2026-12-28 and 2026-12-29 (UTC) in a cloud
session (Claude Code on the web) on Linux. The plugin under development was
not installed in a session and drove no run: no real agent planned, wrote,
reviewed or decided anything through it, nothing was merged, pushed or read
on GitHub by it, and no usage limit was reached by a run. The answers of
GitHub in the tests have the shape its documentation gives; they were written,
not recorded. The four words mean what section 12 says.

The findings, their tests and their evidence are in
[COVERAGE-0.5.0.md](COVERAGE-0.5.0.md), one row each.

### Independent reviews

Every part was reviewed by separate agents in new contexts, each time until
no critical or major finding was open; the reviewers reproduced what they
reported with the real engine and local repositories. What they found was
fixed with a test that fails without the fix, where the table of the coverage
does not say otherwise.

| Part | Rounds, each by a new agent | What the last one said |
| --- | --- | --- |
| 1 Merge safety | 3, then both reviews of the whole tree | One major in the third round, corrected and tried again with the script of the reviewer; none in the whole tree |
| 2 Changes from outside | 3 | Pass on its own points; its stops were corrected again with the whole tree |
| 3 Plans | 3, then 7 checks of F07 | Pass on `af61412`, with five minor points; those about a phase only the owner's yes admits are named in the row of F07 |
| 4 Models, limits, lease, time | 3 | Pass |
| 5 Reviews and disputes | 2 | Pass |
| 6 Workspace, installation, settings | 2 | One major (two writers of one lock), corrected; a stress run of 23,049 acquisitions without an overlap |
| 7 Reports and history | 3 | One major (a credential behind a written escape), corrected and tried again |
| The whole tree | 2: what may be written and merged; data, privacy, use and documents with runs of 0.4.0 continued in 21 places in both stores | Four majors, all where parts meet, corrected and checked by a further agent |
| The corrections after the owner's QA | 2 | No major after the hook was corrected a second time |
| The branch at `4ab6c26`, with the recovery snapshots | 1, arranged by the owner | Failed on two findings about documents, with four smaller ones; answered in `afb85ad` |
| The branch at `b193401` | A clean QA, arranged by the owner | Three findings, one more case and five smaller notes; answered in `6e753b7`, which no further agent has reviewed |

The corrections of the last round of a part were tried again with the scripts
of its reviewer; they were not reviewed by a further agent unless the table
says so. The reviewers are agents of the same kind as the ones that wrote the
code: their reports are no replacement for the owner's own retest.

### The owner's clean retest of `253707f` failed

The commit `253707f` was handed over as a candidate with the reviews above,
F01 to F43 `DONE` and the checks of the next heading passed. The owner's
retest in a clean checkout found a supplied phase lost without a word, a
reverted line brought back from a shallow clone, commits called missing or
rewritten that were not, two merge requests where a lease ended, settings
replaced by half a file, and records whose damage switched a limit off or hid
a run. All of it was reproduced on `253707f`, except that blank and wrapped
table rows were read right and that no decision used the stale review file.
The rows RT-1 to RT-6 of the coverage name each finding with its state, its
tests and what stays open.

Why the reviews had missed it: the test of F07 asked whether every line of a
plan was *somewhere*, and a phase swallowed by the one before it was; the
tests of the histories started from clones in which Git showed no common
commit, not a wrong one; the races were tried up to the answer of the module
and not counted as requests; and a write was believed without counting bytes.

| Correction | Independent checks, each by an agent that did not write it |
| --- | --- |
| F07 (D-182) | Five, of which four asked for changes: forms outside the author's generator; two ways around the new question; a request beside a plan file and a criterion made optional; then pass, with two minor points (a slow look at plans of hundreds of phases, work below "Next steps") that are corrected |
| Shallow histories (D-183) | Pass, three minor points, two corrected in `5b393b0` and the third was this document. A criss-cross history that lost a file was found while the correction was merged and is part of it |
| Races and requests (D-184) | One major (an attempt known not to have left stopped a new container for the owner), corrected in `ae28990`; then pass, and the one guard without a test has one |
| Writes, failed starts, damaged records (D-185, D-186) | Checked together with the races: no major; an uncounted refusal at a busy store and a missing advice corrected |

Installed from a local marketplace into a temporary configuration with Claude
Code 2.1.358: version 0.4.0, the update to 0.5.0, the listing, both hooks run
by their command from the directory of a project with an event on standard
input (exit code 0, no output, no file in the project), the removal and an
empty listing. No session ran the plugin. Claude Code left its cached copies
of the two versions on the disk.

### The clean QA of `b193401` and the checks after it

The owner's clean QA of `b193401` named three findings, one more case of the
second and five smaller notes. Each was reproduced on the module of `b193401`
before anything was changed, and they are answered in `6e753b7` (D-191; coverage,
section 11).

| Finding of the QA | What was reproduced on `b193401` | Now |
| --- | --- | --- |
| 1. A sentence about the evidence was false for two rows | This report and the coverage said that the tests of RT-13 to RT-18 fail on `4ab6c26`. Run against the module of `4ab6c26`, the four tests of RT-13 pass and nine of the ten of RT-18; the tenth is the test of RT-14. Those of RT-14 to RT-17 fail there | Both sentences say exactly that, and the rows RT-13 and RT-18 say what their tests hold |
| 2. `lost` was documented for more than it was set for | A rate limit that a limit of the owner or another manager overtook wrote `ignored` with `held`: the mark was set for the note of another error only | `lost` on every path where the lease the hook first saw went: a limit, another error, a session start. `held` where the run only moved or its store was busy |
| 2, one more case: the same session under a later lease | Another manager took the run and the first session took it again, right after the first read of the hook. The event of the first lease acted on the third: a rate limit was recorded, ended that lease and made the run wait; another error was noted there | Nothing is written, no note stays, the third lease stands, and the snapshot says `lost` with the generation the event was about. A session start wrote nothing before either; its snapshot said `error` with `held` |
| 3. Two `lease_taken` for one lease | An Implementer's result handed in after the lease had ended: `submit` took the lease, its handler saved it with an entry, and the save at the end wrote a second entry of the same generation. Its end differed from the lease that save stored: by 3 seconds with the clock of the tests, by 93 when the commit took 90 | One entry, by the save that stores the lease first, with the end it stores. A lease that ended and is taken again has an entry of its own |
| Found while reproducing 3 | Such a result, when it was refused after its handler had saved the lease, was counted nowhere: the refusal was written on the run as it was read before that save, which the store refuses without a word. Three refusals in a row were two | Counted on the run as it is stored then, and the third stops the run |
| Smaller: an exclamation mark before a link of the module | `!` and the exact link to a pull request made a picture of that address, at the level of the function | The mark gets a backslash; the link stays |
| Smaller: a refused `continue` from a directory inside the checkout | Its snapshot was named by the hash of that directory | By the hash of the checkout, as every other file of it; a directory with no run at or above it names itself |
| Smaller: the note of another error under a busy lock | Dropped, and the snapshot says `error` | Unchanged on purpose: no wait was added. The guide and the privacy page say it, and a test holds it |
| Smaller: a rate limit when the lease ends between the check of the hook and its save | Recorded | Unchanged: the documents allow it |
| Smaller: a stray word on the privacy page | "a" at the end of a line | Removed |

What the new tests show, measured by running the tests of `6e753b7` against the
module of `b193401`: six fail there and pass now
(`test_an_event_counts_for_the_lease_the_hook_first_saw_and_for_no_later_one`,
`test_lost_is_said_of_a_lease_that_went_and_of_nothing_else`,
`test_a_refused_command_from_a_directory_of_the_checkout_is_named_like_the_others`,
`test_a_lease_is_entered_once_by_the_save_that_stores_it_first`,
`test_a_result_refused_after_its_handler_saved_the_lease_is_counted`,
`test_an_exclamation_mark_of_others_makes_no_picture_of_a_link_of_the_module`).
Three pass on both, because they hold what was not to change
(`test_a_save_that_leaves_the_lease_alone_takes_nothing_from_the_event`,
`test_a_note_of_another_error_is_not_waited_for_and_the_file_says_so`,
`test_a_lease_taken_again_by_the_next_command_has_an_entry_of_its_own`).
Each of them puts its act at an exact place between two steps of one process;
none is a race of two processes.

The checks below ran for real at commit `6e753b7`, in clean clones on Linux
(Python 3.13.18 and Git 2.43.0 unless a row says otherwise). `6e753b7` is the
last commit that changes the module, its tests or a file of the package; the
commit that adds this part changes `docs/VERIFICATION.md`, `docs/STATUS.md`
and `docs/COVERAGE-0.5.0.md` only, and the package built from it has the same
bytes. The output is sanitized.

| Check | Result |
| --- | --- |
| The suite on Python 3.13.18, 3.12.3 and 3.11.18, test classes in parallel processes, `bwrap` 0.9.0 on `PATH` | 3335 tests on each, 0 failed; 7, 7 and 8 skipped |
| `python scripts/gvidanto.py acceptance` (network off), without `bwrap` on `PATH`, as on a machine that has none | OK, 4 of 4 scenarios; its `unit` is the whole suite from the root in one process: 3335 tests, OK, 15 skipped |
| `claude plugin validate .`, also with `--profile directory --strict`, with `CLAUDE_CONFIG_DIR` in a temporary directory, Claude Code 2.1.358 | Passed, both, without a warning |
| `python scripts/gvidanto.py doctor --allow-self --offline`, in the checkout of the session | 25 PASS, 0 FAIL, 6 NOT_RUN, 2 UNSUPPORTED; exit code 0. Without `--offline`: 37 PASS, 0 FAIL. In a clean clone made from that checkout, whose `origin` is a directory: 24 PASS, 1 FAIL (`project.remote`), exit code 1, as such a clone has no remote on GitHub |
| `python scripts/gvidanto.py demo`, also with `--handover` | OK, both (scripted roles); neither wrote into the settings directory |
| `python scripts/gvidanto.py package --out <dir>`, twice, compared byte for byte | 108 files, the same bytes: SHA-256 `9157ce0149507d8d748c7eb4762a1f95c2149082cd9225c0a4c6967e3a7849a6`. Another package than the one of `afb85ad`: modules changed |
| Install of 0.4.0, update to 0.5.0, both hooks run by their command from the directory of a project, removal, in a temporary configuration | Exit code 0 each, no output of a hook, no file in the project |
| Runs that 0.4.0 and `253707f` started, in 21 states and both stores each, continued by `6e753b7` with scripted roles | 84 runs, as in the checks of `a264b9b`: 78 finished, four had been closed and are refused, two of 0.4.0 stop for the owner at a target that moved. No crash |

The skipped tests with `bwrap`: three need Windows (batch files, drive
letters), two more the file of a lock held open on Windows, two compare
something only the local store has; on 3.11 one more needs the tokens of a
newer Python. Without `bwrap` the eight tests of the real sandbox are skipped
as well.

What these checks do not show. The corrections of `6e753b7` were not reviewed by
a further agent: the owner arranges that review. **Windows and macOS: NOT
RUN.** **A real shared usage limit and the recovery from it: NOT PROVEN.** No
host ran a hook of this version. A lease that a save in the middle of a
command stores first without an entry (a renewal during long work, the intent
of a request) is entered by the save at the end of that command, and by none
when the command is cut off before (D-191). GitHub's own renderer of Markdown
was not used. No listing of the plugin is claimed anywhere.

### The independent review of `4ab6c26` and the checks after it

**What this part says about checks holds for `afb85ad` and is kept as it was
reported then: `6e753b7` changed the module afterwards, so the number of tests
and the hash in its table are superseded by the part above.**

Commit `4ab6c26` added local snapshots for the diagnosis of a recovery
(`gvidanto/recoverylog.py`, D-189). The owner's clean QA of that commit is
reported here as the owner gave it; it was not run in this session: the
acceptance suite on Linux 4 of 4; the suite with 3310 tests on Python 3.13
(15 skipped), 3.12 (15) and 3.11 (16); the strict validation passed; the
package twice, 108 files, SHA-256
`bf402796ae18eac6316033cb813bc21a42387e6b2cc2c098e29fddaaebca17cc`. An
independent review of the same commit then failed it on its first two
findings and named four smaller ones. All six were reproduced and are
answered in `afb85ad`; the rows RT-12 to RT-18 of the coverage name the tests.
Run against the module of `4ab6c26`, the tests of RT-14 to RT-17 fail, and
with them one of the ten of RT-18, which is the test of RT-14. The four of
RT-13 and the other nine of RT-18 pass there as well: they hold what the
documents say of a behaviour `4ab6c26` already had. (An earlier form of this
paragraph said that all of them fail there; the clean QA of `b193401` found
that false.)

| Finding of the review | What was wrong | Now |
| --- | --- | --- |
| 1. Evidence in the documents | The table of checks for `a264b9b` below read as the state of the branch. No decision, module map or coverage row named `recoverylog.py`. `gvidanto.SCHEMA_VERSION` said 1. How a refused result is journalled and what the hooks cannot do stood in no current place | That table is scoped to its commit. D-189 and D-190, the module map and section 10 of the coverage say it |
| 2. The privacy page | It said that only saved settings are stored outside the project, while the snapshots are written without any | `docs/PRIVACY.md` names every trigger, field, place, permission, the retention and the removal; the guide, the README, the security page and the specification agree with it; tests hold the triggers |
| 3. The note of a hook after the lease was given back (low) | Reproduced with three things between the last read of the hook and its write: after a limit the owner recorded and after the end of the lease the line was still added; after another manager took the run nothing was added and the hook and its snapshot still said `interruption_recorded` | The lease is compared inside the lock of the store at the write. Nothing is added, the hook answers `ignored`, the snapshot says `lost` |
| 4. The end of a taken lease (low) | Reproduced: the entry `lease_taken` said 15 minutes, the lease stored by the same save two hours | The entry names what the save stores |
| 5. Links in generated Markdown (low) | Reproduced: 24 of 33 hostile texts left a link or a picture in what a Markdown reader made of them | None of the 33; the stored text is unchanged |
| 6. `SCHEMA_VERSION` (nit) | 1 beside `state.SCHEMA`, which is 9; nothing read it | One value: the one of `state.py` |

The checks below ran for real at commit `afb85ad`, the last change of the module,
its tests and the documents that are packaged, in clean clones on Linux
(Python 3.13.18 and Git 2.43.0 unless a row says otherwise). What follows
that commit changes documents that are not packaged. The output is sanitized.

| Check | Result |
| --- | --- |
| The suite on Python 3.13.18, 3.12.3 and 3.11.18, test classes in parallel processes, `bwrap` 0.9.0 on `PATH` | 3326 tests on each, 0 failed; 7, 7 and 8 skipped |
| `python scripts/gvidanto.py acceptance` (network off), without `bwrap` on `PATH`, as on a machine that has none | OK, 4 of 4 scenarios; its `unit` is the whole suite from the root in one process: 3326 tests, OK, 15 skipped |
| `claude plugin validate .`, also with `--profile directory --strict`, with `CLAUDE_CONFIG_DIR` in a temporary directory, Claude Code 2.1.358 | Passed, both, without a warning |
| `python scripts/gvidanto.py doctor --allow-self --offline`, in the checkout of the session | 25 PASS, 0 FAIL, 6 NOT_RUN, 2 UNSUPPORTED; exit code 0. Without `--offline`: 37 PASS, 0 FAIL |
| `python scripts/gvidanto.py demo`, also with `--handover` | OK, both (scripted roles); neither wrote into the settings directory |
| `python scripts/gvidanto.py package --out <dir>`, twice, compared byte for byte | 108 files, the same bytes: SHA-256 `cc55fc9f5973c182be4d738c8c341a55fc590943dc2ae81941b1d3c6b0c51b7b`. It is another package than the one of `4ab6c26`: modules and the README changed |
| Install of 0.4.0, update to 0.5.0, both hooks run by their command from the directory of a project, removal, in a temporary configuration | Exit code 0 each, no output of a hook, no file in the project |
| The Markdown of finding 5, by hand with pandoc 3.1.3 as a CommonMark and as a GFM reader | 33 hostile texts, each in four places of a line: no link and no picture made of the syntax. The GFM reader links a written-out address by itself |

The skipped tests with `bwrap`: three need Windows (batch files, drive
letters), two more the file of a lock held open on Windows (`WindowsTest`),
two compare something only the local store has; on 3.11 one more needs the
tokens of a newer Python. Without `bwrap` the eight tests of the real sandbox
are skipped as well.

What these checks do not show. The corrections of `afb85ad` were not reviewed by
a further agent at that time; the clean QA of `b193401`, which holds them, is
the part above. **Windows and macOS:
NOT RUN.** **A real shared usage limit and the recovery from it: NOT
PROVEN.** No host ran a hook of this version or wrote a snapshot through it:
whether a host lets the launcher write into the settings directory is known
for this Linux session's shell only. GitHub's own renderer of Markdown was
not used. No listing of the plugin is claimed anywhere.

### The independent review of `c3fbbda` and the checks after it

**What this part says about checks holds for `a264b9b` and is kept as it was
reported then. It is not the state of the branch: `4ab6c26` and `afb85ad` changed
the module afterwards, so the number of tests, the number of packaged files
and the hash in its table are superseded by the part above.**

An independent review of `c3fbbda` failed as well. A pasted plan whose stages
are called "Release 1" to "Release 3" was a goal, because the word stands in
no list, and a plan of the first stage alone was taken without a question. A
pause that was stored was reported as failed when its lock could not be
removed. Two messages named an option the launcher refuses, and a help text
contradicted an answer. All of it was reproduced on `c3fbbda`; the rows RT-7
to RT-11 of the coverage have the tests and what stays open. The tests of
RT-7, RT-8, RT-9 and RT-10 fail on `c3fbbda` and pass at `a264b9b`. These
corrections were not reviewed by a further agent at that time; the independent
review of `4ab6c26`, which holds them, is the part above.

The suites, the acceptance suite, the validation and the package ran for real
at commit `a264b9b`, the last change of the tests, and the other rows at
`967d5cb`, the last change of the module; the two differ in one test file, and
what follows them changes documents only. They ran in a clean clone unless a
row says otherwise, on Linux with Python 3.13.18 and Git 2.43.0 unless a row
says otherwise. A first run at `967d5cb` had one failure: that test replaced a
helper of the module that had moved. The output is sanitized.

| Check | Result |
| --- | --- |
| The suite on Python 3.13.18, 3.12.3 and 3.11.18, test classes in parallel processes, `bwrap` 0.9.0 on `PATH` | 3305 tests on each, 0 failed; 7, 7 and 8 skipped: the ones named below for the earlier version and the two of `WindowsTest` |
| `python scripts/gvidanto.py acceptance` (network off) | OK, 4 of 4 scenarios; its `unit` is the whole suite from the root in one process: 3305 tests, OK, 7 skipped |
| `claude plugin validate .`, also with `--profile directory --strict`, with `CLAUDE_CONFIG_DIR` in a temporary directory, Claude Code 2.1.358 | Passed, both, without a warning |
| `python scripts/gvidanto.py doctor --allow-self`, in the checkout of the session | 37 PASS, 0 FAIL, 6 NOT_RUN, 2 UNSUPPORTED; exit code 0 (without `bwrap`) |
| `python scripts/gvidanto.py demo`, also with `--handover` | OK, both (scripted roles) |
| `python scripts/gvidanto.py package --out <dir>`, twice, compared byte for byte | 107 files, the same bytes: SHA-256 `8d01a7d4f5658fb84c131ed9582adf65f4a4d0ec6e1db5a9e31f4fe065fe5bc3` |
| Install of 0.4.0, update to 0.5.0, both hooks from the directory of a project, removal, in a temporary configuration | As described above |
| 84 runs made by the code of 0.4.0 and of `253707f`, continued | 78 finished, four had been closed, two of 0.4.0 stop at a target that moved |

**Windows: NOT RUN.** The refused removal of a lock was simulated on Linux,
which is no proof for Windows. `tests/test_lock_release.py` has the test with
a file another process really holds open; the procedure below runs it. **A
real shared usage limit and the recovery from it: NOT PROVEN.**

### Checks of `c3fbbda`, before that review

These ran for real at commit `931cf7a`, the last change of the module and its
tests, in a clean clone unless a row says otherwise; what follows it changes
documents only. Linux, Python 3.13.18 and Git 2.43.0 unless a row says
otherwise. They say something about the module and its files, not about a host
or an agent. The output is sanitized.

| Check | Result |
| --- | --- |
| The suite on Python 3.13.18, 3.12.3 and 3.11.18, test classes in parallel processes, `bwrap` 0.9.0 on `PATH` | 3284 tests on each, 0 failed; 5, 5 and 6 skipped, for the reasons named below for the earlier version |
| `python scripts/gvidanto.py acceptance` (network off) | OK, 4 of 4 scenarios; its `unit` is `python -m unittest discover -s tests` from the root in one process: 3284 tests, OK, 5 skipped |
| `claude plugin validate .`, also with `--profile directory --strict`, with `CLAUDE_CONFIG_DIR` in a temporary directory, Claude Code 2.1.358 | Passed, both, without a warning |
| `python scripts/gvidanto.py doctor --allow-self`, in the checkout of the session | 37 PASS, 0 FAIL, 6 NOT_RUN, 2 UNSUPPORTED; exit code 0 (without `bwrap`) |
| `python scripts/gvidanto.py demo`, also with `--handover` | OK, both (scripted roles) |
| `python scripts/gvidanto.py package --out <dir>`, twice, compared byte for byte | 106 files, the same bytes: SHA-256 `c9c49c502ebab25b34d1acbc46886f9dbbdf3998fcf7d42de51a215cfca9fdc3`. This document, the coverage, the status and the plan are not part of the package, so a commit that changes only them gives the same one |
| Runs made by the code of 0.4.0 and of `253707f`, stopped at 21 stages, in the local store and on a service branch, continued by the new version (84 runs) | No crash and no loss. 78 finished; four had been closed; two of 0.4.0 whose target had moved stop, because that run has no right to replace its branch |

### Checks of `253707f`, before it failed the retest

These ran for real, on Linux with Python 3.13.18 and Git 2.43.0 unless a row
says otherwise, in a clean clone at commit `cbfa49b`. The last change of the
module and its tests was `af61412`; what followed up to `253707f` changed
documents only. They are kept as they were reported.

| Check | Result |
| --- | --- |
| The suite on Python 3.13.18, 3.12.3 and 3.11.18, at commit `1ebb6d9`, test classes in parallel processes, `bwrap` 0.9.0 on `PATH` | 3107 tests on each, 0 failed; 5, 5 and 6 skipped |
| `python scripts/gvidanto.py acceptance` (network off) | OK, 4 of 4 scenarios; its `unit` is `python -m unittest discover -s tests` in one process: 3107 tests, OK, 5 skipped |
| `claude plugin validate .`, also with `--profile directory --strict`, with `CLAUDE_CONFIG_DIR` in a temporary directory, Claude Code 2.1.358 | Passed, both, without a warning |
| `python scripts/gvidanto.py doctor --allow-self` | 36 PASS, 0 FAIL, 6 NOT_RUN, 2 UNSUPPORTED; exit code 0 (without `bwrap`) |
| `python scripts/gvidanto.py demo`, also with `--handover` | OK, both (scripted roles) |
| `python scripts/gvidanto.py package --out <dir>`, twice, compared byte for byte | 100 files, the same bytes: SHA-256 `ccdc72c972fd60f735a4bb6245ff6e80437b4ac44b141b2e3297a3f3e653b696` for `cbfa49b`, and the same for `253707f`: the documents changed in between are not part of the package. An earlier version of this table said that a commit of documents changes it, which was wrong |
| Runs of 0.4.0 continued by the new version at 21 stages, in the local store and on a service branch, at commit `98a87ef` | No crash and no loss; every open run finished but the one whose target had moved, which names what to do |

The skipped tests: three need Windows (batch files, drive letters); two compare
something only the local store has, in the class that repeats the others on a
service branch; on 3.11 one more needs the tokens of a newer Python. Without
`bwrap` on `PATH` the tests of the real sandbox are skipped as well (8).

### Findings of the owner's preliminary QA

The owner tested an earlier state of this branch, commit `07f6c05`. Each
finding was tried first on the combined tree of that time, `99b513a`, with
disposable local repositories, then fixed where it was confirmed. The findings
F01 to F43 have their rows in the coverage document.

| Finding | Disposition | Commit | Tests |
| --- | --- | --- | --- |
| A start in a clone of depth 1 whose target was fetched later: `reference is not a tree` | Confirmed on `07f6c05`, also for a full clone after a fetch of depth 1; already covered on `99b513a` (D-138). 40 combinations of clone and fetch finish two phases, a full clone gives the same result | before the triage; pinned by `6609113` | `test_engine_shallow.py` (`test_a_start_reads_a_target_that_was_fetched_after_the_clone`) |
| A fetch with a depth makes the service branch look rewritten | Confirmed, fixed: the history is completed before it is judged | `6609113` | `test_a_fetch_with_a_depth_is_not_taken_for_a_rewritten_branch` |
| A branch that was really rewritten or deleted | Held before and holds: refused, also from a shallow clone | - | `test_a_branch_that_was_rewritten_or_deleted_is_refused_from_every_clone` |
| Two phases, each merge once, with an interruption and a resume | No defect found: the process ended after each merge request, in the local store and on a service branch; every merge was sent once | - | `test_two_phases_with_a_death_after_each_merge_request_send_each_merge_once` |
| Found beside them: another session in a shallow clone after the target moved, an update and a phase branch after a fetch that cut the history, a copy of a commit older than the clone | Confirmed, fixed | `6609113` | `test_engine_shallow.py` |
| A save between the read and the write of a rate limit in the hook | Confirmed, fixed: the limit was lost without a word; the hook tries again for up to 30 seconds while its session holds the same lease of the same run, and leaves a note that the next command records when it cannot. The first correction, `3b6cb7a`, had no pause between its tries: an independent check with a second process that held the lock lost 14 of 15 limits in the local store and 4 of 4 on a service branch, and a late event could limit the next run of the same session. A second check found three minor points in the note: the wait counted from its take-up, a note that no longer stood was never removed, and a deeply nested one broke commands | `3b6cb7a`, corrected by `84e65c1` and `0c00fc0` | `test_hooks.py` (`InterleavedTest`, `ServiceBranchTest`) |
| The same with another manager in between | Held before and holds: nothing is written on an authority that ended | - | `InterleavedTest` |
| A crash during the takeover of a lease: a run held for two hours | Confirmed. Named, not shortened: status, JSON and the refusal give the session and the time and say that nothing shows whether it lives. To end it sooner would weaken the fence | `3b6cb7a` | `test_hooks.py` (`OwnerFirstTest`), `test_engine_waits.py` |
| The first PASS, and exactly one second review, after a limit, a pause and a crash | Holds on the corrected code; the combination was not run on the older code | `3b6cb7a` | `test_engine_waits.py` (`PendingPassTest`) |
| `WAIT_LIMIT` hides a decision of the owner, or the other way round | Confirmed, fixed: both are named, the decision first | `3b6cb7a` | `OwnerFirstTest` |
| A next try is promised that cannot happen | Confirmed, fixed | `3b6cb7a` | `OwnerFirstTest` |
| A command killed between the state and the journal: the report says 0 gaps | Confirmed, fixed: the saves without an entry are counted and named, and nothing is made up or replayed. A result handed in twice was refused before, too | `68c20ed` | `test_engine_records.py` (`CutOffJournalTest`, `CutOffBranchTest`) |
| The copy of a supplied plan is lost on a service branch | Confirmed, fixed: it is part of the first commit of the run | `68c20ed` | `SuppliedPlanOnABranchTest` |
| `--json` on a full or read-only disk | Confirmed, fixed: one JSON object, exit code 1, no path | `68c20ed` | `test_cli.py` |
| `test_many_short_programs_give_a_beat_between_them` on fast interpreters | Confirmed on Python 3.11, a fault of the test: it measures by the clock now | `0d13385` | the test itself, on 3.11, 3.12 and 3.13 |

**NOT PROVEN: a real usage limit.** No shared five-hour limit was refused,
waited for or recovered from by a run of this version; every limit, reset and
wake-up in the tests is made by the test, and no load was made to reach one.
What can still be lost: a limit whose hook ends before it wrote its note, or
finds a disk it cannot write to. A limit noted while the service branch did
not answer, or whose hook was ended, is known in that checkout only. The run
then waits for its lease to end, or for your record of the limit.

### What ran for real on Linux

| Behaviour | What ran | What it does not show |
| --- | --- | --- |
| Locks and leftovers (D-161, D-162) | Processes that were really ended, eight writers at one lock, a checkout cut off in the middle, a Git that went on after only the module was ended | Windows and macOS, whose way of reading the start of a process is written and not run |
| The fallback installation as a whole change (D-163, D-164) | A stop at every step, real Git with `core.autocrlf` true and false | Windows |
| Ending what a command started (D-172) | Children that ignore the signal, a helper in a session of its own, foreign programs that hold the output and stay | Windows, where a process that outlives its finished check is not ended |
| The sandbox of experiments (D-158) | `bwrap` 0.9.0 with controls that show the probe notices a shared network, a visible file, a visible process and a visible variable | Another kernel or version; an experiment is refused where the probe fails |
| Updates of a branch (D-134 to D-139) | Real Git against local origins, with a death before and after each writing command | The rules of a hosted repository about a replaced branch |

### NOT RUN, and why

None of these was run: the plugin of this version was not installed in a
session, no Windows or macOS machine was available, and a live run uses the
plan and the repositories of its owner.

| Scenario | How to run it |
| --- | --- |
| Windows | The procedure below |
| macOS, and Python 3.14 and later | `python3 -m unittest discover -s tests` on each |
| A merge with hosted CI | A private throw-away repository with one short workflow on `pull_request` and `push`: `/gvidanto:start` with a small change. Expected: the merge waits until the workflow has finished on the head, and the phase is done after it finished on the merge commit. Then run the workflow again by hand on a failed commit, and `/gvidanto:resume` |
| A target that moves | During the review push another commit to the target. With the right `rewrite` granted: the pull request is rebased, checked and reviewed again. Without it: a stop that says so |
| Two reviewers, a second expert, a replaced reviewer | A sensitive change as in section 13; deny the Reviewer a file it needs, then `/gvidanto:resume` with the evidence |
| An experiment in a session | Linux with `bwrap` installed, a disputed finding. Expected: `doctor` names the sandbox; the record of the experiment is in the history |
| A real usage limit | Section 12; the times are now 30, 60, 90 and 130 minutes, then every five hours |
| The history on a service branch | A private throw-away repository without workflows, `/gvidanto:start` with `--store-branch`; then a public one, first without and then with `--history-public` |

### The Windows procedure

For PowerShell, in a folder where nothing else lies. It changes no
configuration of yours: every command gets temporary directories, and the
last step removes them. Use a clone of the commit under test, not your
working copy. Close other Claude Code sessions that use the clone.

```powershell
$Commit = "<sha of the candidate>"
$Root = Join-Path $env:TEMP ("gvidanto test " + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Path $Root | Out-Null
git clone https://github.com/George2012/gvidanto.git "$Root\src"
git -C "$Root\src" checkout --detach $Commit
$env:GVIDANTO_CONFIG_HOME = "$Root\settings"
$env:CLAUDE_CONFIG_DIR = "$Root\claude"
Remove-Item Env:PYTHONUTF8, Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
Set-Location "$Root\src"
```

```powershell
git rev-parse HEAD; git --version; git config --show-origin core.autocrlf; py -0p
```

The suite, once for every installed Python from 3.11 up (half an hour and
more each):

```powershell
foreach ($V in "3.11", "3.12", "3.13", "3.14") {
  py "-$V" -c "import sys" 2>$null
  if ($LASTEXITCODE -ne 0) { "Python ${V}: NOT_RUN, not installed"; continue }
  py "-$V" -W ignore -m unittest discover -s tests 2> "$Root\suite-$V.txt"
  "Python ${V}: exit $LASTEXITCODE"; Get-Content "$Root\suite-$V.txt" -Tail 4
  Select-String -Path "$Root\suite-$V.txt" -Pattern "^(FAIL|ERROR):"
}
```

```powershell
claude plugin validate .
claude plugin validate . --profile directory --strict
py scripts\gvidanto.py doctor --allow-self --offline
py scripts\gvidanto.py demo
py scripts\gvidanto.py demo --handover
py scripts\gvidanto.py acceptance
```

Two packages from the clone, into new folders, have to be the same bytes:

```powershell
py scripts\gvidanto.py package --out "$Root\one"
py scripts\gvidanto.py package --out "$Root\two"
Get-FileHash "$Root\one\*.zip", "$Root\two\*.zip" | Format-Table Hash, Path
```

The fallback with converted line ends (F19, F20). Expected: the second
installation writes nothing, the removal is clean, and the last `git status`, which
leaves out the removed files, shows nothing:

```powershell
foreach ($Crlf in "true", "false") {
  $P = "$Root\project $Crlf"; git init -q "$P"
  git -C $P config core.autocrlf $Crlf
  git -C $P config user.name tester; git -C $P config user.email "none"
  py scripts\gvidanto.py install-fallback --project "$P"
  git -C $P add -A; git -C $P commit -q -m "fallback"
  Remove-Item -Recurse -Force "$P\.claude"; git -C $P checkout -q -- .
  py scripts\gvidanto.py install-fallback --project "$P"
  py scripts\gvidanto.py uninstall-fallback --project "$P"
  git -C $P status --short | Select-String -NotMatch "^ D"
  "autocrlf ${Crlf}: exit $LASTEXITCODE"
}
```

The settings from the home directory (F39) and the Python commands (F40):

```powershell
Push-Location $HOME
py "$Root\src\scripts\gvidanto.py" config set reports.detail brief --global
py "$Root\src\scripts\gvidanto.py" config
Pop-Location
py scripts\gvidanto.py doctor --allow-self --offline --json | Select-String "python"
```

A check that is cancelled (F26): start the suite of one module, press Ctrl+C
after a few seconds, then look for what stayed. Expected: no `python` process
that was started after `$Began`:

```powershell
$Began = Get-Date
py -m unittest discover -s tests -p "test_proc.py"
Get-Process python*, py* -ErrorAction SilentlyContinue | Where-Object StartTime -gt $Began
```

A rename that changes only the case (F13): `git config core.ignorecase` is
`true` in the clone. The module refuses such a rename with a reason of its own
and leaves the file as it was; `tests\test_fileops.py` holds the case.

```powershell
git config core.ignorecase
py -m unittest discover -s tests -p "test_fileops.py"
```

A lock that another program has open (D-188). Expected: no test is skipped,
and all pass. This has not run on any Windows machine yet:

```powershell
py -m unittest discover -v -s tests -p "test_lock_release.py"
```

Tests that make symbolic links are skipped where the account may not create
them (Developer Mode off), and those of the sandbox and of `/proc` are skipped
on Windows. Report the number of skipped tests with their reasons
(`-v` names them), the versions, the exit codes and the hashes, with every
local path and name replaced. Clean up:

```powershell
Set-Location $HOME
Remove-Item Env:GVIDANTO_CONFIG_HOME, Env:CLAUDE_CONFIG_DIR
Remove-Item -Recurse -Force $Root
```
