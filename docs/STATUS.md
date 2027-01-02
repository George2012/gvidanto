# Status

What is implemented and verified. This file is updated by the pull request of
each phase, so it describes the tree it is part of. Facts that only exist
after a merge (merge commits, post-merge checks) are recorded on the branch
`claude/gvidanto-state/build`, so that recording them never changes a reviewed
commit.

What ran for real, what ran against simulations and what was not run is
listed separately in the [verification report](VERIFICATION.md).

## Phases

| Phase | State | Content |
| --- | --- | --- |
| P0 Environment check | Merged | Documents, manifest, action schema, read-only REST adapter, `doctor` |
| P1 Working minimum | Merged | Engine, three roles, both input modes, survey and planning, one phase with verification and review, generated documents, pause and resume, offline demo |
| P2 GitHub and storage | Merged | GitHub interface with REST and simulator implementations, merge gate, CI waiting, rights with scope and expiry, journal of external writes, lease, store on a service branch, `observe` |
| P3 Full cycle | Merged | Merge through the GitHub interface, check after the merge, the next phase from the updated target, pause before every write, foreign pull requests, two-phase demo; loop protection, disputes settled by a fresh expert, the wait states of an idle or limited run |
| P4 Cloud and local release | Merged (review round 5 passed; follow-ups: the icon, D-088, and the icon and packaging tests) | Part A: the owner's answer to a stop, continuation in a fresh checkout with a new session, the wake-up template and the continuation handler, the reproducible package, the offline acceptance command; the last review of P3 answered. Part B: the repository as a marketplace, the fallback into a project's `.claude/`, a clean installation and removal checked with an isolated configuration, the MIT licence, `start`, `pause` and `resume` for the owner only, the English README and user guide, the verification report |
| P5 Live installation and records | Merged | Records brought in line with the merged history, the notes of the last P4 review closed, rules a private repository's plan does not offer (D-089), installation from GitHub and the fallback exercised live |
| P5A Run report | Merged | The read-only run report (`/gvidanto:report`) and numbered journal entries (D-091); merged after P5 |
| P6 Supervised pilot on GitHub | Merged | The installed plugin ran a synthetic two-phase project in a private sandbox repository and merged both phases itself; a refused right, a merge outside the run, a head changed after the review and a failing check, live; the outcome line names merges outside the run; two gaps found and listed |
| P7A Cloud session fixes | Merged | What the first start in a cloud session found (D-092): the default target of a clone without `origin/HEAD`, environments and deployments that cannot be read there, a request the cloud proxy refuses; version 0.1.1 (D-093) |
| P7 Scheduled recovery in the cloud | Recovery by a real schedule done (run A, version 0.1.1); the remaining live refusals, the manual recovery in a fresh clone and the shutdown of the schedule done with version 0.1.3 (`docs/VERIFICATION.md`, section 9); Linux on the commit of version 0.1.4 (section 10) | A run started and stopped by the owner in a cloud session was taken over by a session the hourly schedule started, in a fresh checkout, and finished with every write made once (`docs/VERIFICATION.md`, section 7); what the cloud runs showed is fixed or listed; version 0.1.2 |
| P8 Hardening | Implemented, with regressions; the live re-check of the affected P6 and P7 scenarios made with version 0.1.3 (section 9, with what it did not show); the Linux run made on the commit of version 0.1.4 (section 10) | Waits for checks and for a review with deadlines, the owner's decision about wake-ups at the start, the checks of the merge commit, the Planner on the target as fetched, refused results and a blocked Implementer recorded, a usage limit that ends the lease, two stops that name the ways on, state schema 6; version 0.1.3. Version 0.1.4 adds the skill `version` and three corrections of the waits (D-104) |
| P9 Release and directory submission | Release part implemented (version 0.2.0, on top of the fixes of version 0.1.5). The submission to the directory has not been made: it needs the owner's fresh, explicit approval (D-112) | The source passes the local checks of the plugin directory in the strict profile; the listing data, the privacy and the security page; the README as the listing with three examples run live, and version 0.2.0 with the upgrade and the roll-back checked, both on commits of the phase made before its rebase onto version 0.1.5; the texts and the one stop that said something untrue corrected (D-109); the acceptance and the verdicts, on the tree before the rebase (`docs/VERIFICATION.md`, section 11) |
| P10 Model recovery and configuration (version 0.3.0) | Implemented, simulated; live checks not run (`docs/VERIFICATION.md`, section 12) | A model policy per run with the default order `fable`, `opus`, `sonnet`, a model named for every agent action, limits recorded by their reach, a wait only when no permitted model is left, automatic recovery by a wake-up inside the owner's agreement and bounded, hooks that record a rate limit and the session's model, optional settings with `/gvidanto:config`, state schema 7 |
| P11 Adaptive reviews and bounded rounds (version 0.4.0) | Implemented, simulated; live checks not run (`docs/VERIFICATION.md`, section 13) | A default model order per role, the risk of a change read from Git, a reviewer chosen by that risk and by who wrote the change, two independent reviews of a sensitive change, at most four completed review rounds with an expert after two unsuccessful fixes, findings weighed by the module, eleven `review.*` settings, state schema 8 |
| P12 Corrections and continuity (version 0.5.0) | Candidate: implemented, simulated; live checks and Windows not run (`docs/VERIFICATION.md`, section 14) | The findings F01 to F43 and the requirements ordered with them, one row each in [COVERAGE-0.5.0.md](COVERAGE-0.5.0.md): merging on proven facts, going on after changes from outside, plans that are kept, checked and versioned, tries after a usage limit, replaced reviewers and second experts, repairs, reports and the history of runs, state schema 9 |

## P0 criteria

| ID | State | Evidence |
| --- | --- | --- |
| P0-AC1 | Done | `README.md`, `.claude/CLAUDE.md` (at the root until version 0.1.5, D-106 and D-114), `docs/SPEC.md`, `docs/PLAN.md`, `docs/STATUS.md`, `docs/DECISIONS.md`; `tests/test_package.py` checks presence and cross-references |
| P0-AC2 | Done | `claude plugin validate .` passes; since P4 it also validates the marketplace file; since D-088 the icon is set and the validator no longer warns about it; since version 0.1.5 the notes for working on this repository are `.claude/CLAUDE.md` (D-114; D-106 records the same move in P9), so the one warning it gave until then, about a `CLAUDE.md` at the plugin root, is gone and `--profile directory --strict` passes too |
| P0-AC3 | Done | A separate Claude Code session started with `--plugin-dir` ran `/gvidanto:doctor` against a fresh clone; see `docs/CAPABILITIES.md` |
| P0-AC4 | Done | `tests/test_doctor.py` (`NoMutationTest` compares every Git call with an explicit list of expected commands), `tests/test_gitio.py` (argument forms that write or execute are refused, also against a real repository), `tests/test_ghapi.py` (`ReaderTest`) |
| P0-AC5 | Done | `gvidanto/actions.py`, `tests/test_actions.py`; a test compares the code with the table in `docs/SPEC.md` |
| P0-AC6 | Done | `gvidanto/ghapi.py`, `tests/test_ghapi.py` (including paths that try to leave the repository), `tests/test_proc.py` (program lookup, process tree on timeout) |
| P0-AC7 | Done | `gvidanto/doctor.py`, `tests/test_doctor.py` (`UnansweredRequestTest`: an unanswered request is `NOT_RUN`), `docs/CAPABILITIES.md` |
| P0-AC8 | Done | `tests/test_cli.py` (own directory refused with exit code 1, decoy tools in the project not executed), `tests/test_proc.py`, `tests/test_gitio.py` |
| P0-AC9 | Done | Commands in `.claude/CLAUDE.md`; suite run on Python 3.12, 3.13, 3.14 and 3.15.0rc2; grammar test for 3.11 plus a tokenizer check for f-string syntax newer than 3.11 |

## P1 criteria

| ID | State | Evidence |
| --- | --- | --- |
| P1-AC1 | Done | `skills/`, `agents/`; `tests/test_definitions.py` (tool lists of the roles, the one pre-approved command of every skill) |
| P1-AC2 | Done | `gvidanto/intake.py`, `tests/test_intake.py` |
| P1-AC3 | Done | `tests/test_engine_prepare.py` (`GoalOrderTest`, `NextActionTest`) |
| P1-AC4 | Done | `tests/test_engine_prepare.py` (`AnswersShapeThePlanTest`), `tests/test_demo.py` (`AnswersTest`) |
| P1-AC5 | Done | `tests/test_engine_prepare.py` (`PlanModeTest`; `SecretsTest`: a plan and its criteria are stored word for word or refused), `tests/test_plan.py`, `tests/test_textutil.py` |
| P1-AC6 | Done | `tests/test_engine_prepare.py` (`AskTest`), `tests/test_survey.py` |
| P1-AC7 | Done | `gvidanto/review.py`, `tests/test_review.py`; `tests/test_engine_execute.py` (`ExecutionTest`: a report counts only for its head) |
| P1-AC8 | Done | `gvidanto/verify.py`, `tests/test_verify.py` (exact commit, recorded fields, environment of a real child process, cleanup); `tests/test_workspace.py` (`CommitAllTest`: a real hook of the work tree sees no credential) |
| P1-AC9 | Done | `python scripts/gvidanto.py demo`; `tests/test_demo.py` (two review runs on two commits of one pull request; the regression test fails before the fix and passes after it) |
| P1-AC10 | Done | `gvidanto/render.py`, `tests/test_render.py`; `tests/test_engine_prepare.py` (`PersistenceTest`, including a child process through the launcher) |
| P1-AC11 | Done for a local session | A live session with real agents in all three roles, described in `docs/CAPABILITIES.md` ("Manager launches the plugin's subagents"). It ended at a dispute for the owner, before a second review round. Cloud sessions with real agents in the three roles ran a complete run in P7 (`docs/VERIFICATION.md`, section 7) |
| P1-AC12 | Done | `tests/test_engine_prepare.py` (`LanguageAndSeparationTest`, including a change of language recorded on `resume`), `tests/test_cli.py` (`RunCommandTest`) |
| P1-AC13 | Done | `tests/test_engine_*.py` (`RejectionTest`, `RecoveryTest`, `PauseTest`: a paused run takes one result; `ExecutionTest`: a moved pull request stops the run and `resume` checks again), `tests/test_cli.py` (`RunCommandTest`), `tests/test_store.py` |

## P2 criteria

| ID | State | Evidence |
| --- | --- | --- |
| P2-AC1 | Done | `gvidanto/github.py` (the interface), `gvidanto/ghrest.py`, `gvidanto/sim.py`; `tests/test_ghrest.py` (`InterfaceTest`: both implementations offer the same methods; `WriteTest`), `tests/test_sim.py`; `tests/test_engine_execute.py` (`RestPathTest`: the pull request and its lookups of a run against GitHub go through the interface; the push goes through Git from the user's checkout, D-044) |
| P2-AC2 | Done | `gvidanto/branchstore.py`; `tests/test_branchstore.py` (`ChangeSetTest`, `TwoCheckoutsTest`: a writer that was not first gets a conflict and reads again; `RefusalsTest`: a rewritten or deleted branch, a refused tree leaves no file behind; `HooksTest`; a report reads without changing a file), `tests/test_ghrest.py` (`RulesTest`: a branch that does not exist yet), `tests/test_engine_store.py` (`BranchStoreTest`) |
| P2-AC3 | Done | `gvidanto/lease.py`; `tests/test_journal.py` (`LeaseTest`), `tests/test_branchstore.py` (two managers started at once: exactly one proceeds), `tests/test_engine_store.py` (`LeaseTest`: the lease lasts while an agent works, a free lease is taken before an agent's action is handed out, the order to execute is refused to a second manager), `tests/test_cli.py` (`--session`) |
| P2-AC4 | Done | `gvidanto/journal.py`; `tests/test_journal.py`, `tests/test_engine_execute.py` (`RecoveryTest`: a crash after the pull request was created and before the save, the restart finds it; closed since, or closed right after its creation, no second one is opened; `RestPathTest`: a push whose answer was lost is not sent again) |
| P2-AC5 | Done | `tests/test_engine_execute.py` (`ExecutionTest`: `reviews/<phase>/<head>/<round>.json`, the events of the run), `tests/test_store.py`; a credential in a report is refused (D-039) |
| P2-AC6 | Done | `gvidanto/ciwait.py`; `tests/test_ciwait.py` (`ClassifyTest`, `WaitTest`: growing interval, bound, `Retry-After`, a success of statuses alone before the workflows report, names quoted as data), `tests/test_engine_merge.py` (`GateTest`: the time GitHub names is kept in the stop) |
| P2-AC7 | Done | `gvidanto/gate.py`; `tests/test_gate.py` (`DecideTest`, `FakeTextTest`, `ObserveTest`), `tests/test_engine_merge.py` (`GateTest`: a permitted project without remote CI passes, a new commit after the pass is refused) |
| P2-AC8 | Done | `gvidanto/grants.py`; `tests/test_gate.py` (`PermitTest`, `FakeTextTest`), `tests/test_engine_merge.py` (`GateTest`: an "APPROVED" comment and review grant nothing), `tests/test_survey.py` (an expiry only for a granted right) |
| P2-AC9 | Done | `tests/test_gate.py` (mandatory approval, deployment, paid CI, expired right), `tests/test_engine_*.py` (`GateTest`; `RecoveryTest`: nothing is published where a push may start paid workflows; `BackendTest`: the rights `paid` and `deploy` are asked when the repository shows the signs; `RecoveryTest`: a right that ended after the phase started stops the publication, a push that may start a deployment is not made; `RestPathTest`: the push goes only to the run's repository; `BranchStoreTest`: no service branch where a push could deploy; `LeaseTest`: an archived run with an appointed reviewer does not delay a new one) |
| P2-AC10 | Done | `observe` against this repository; see "Live reads of this repository" in `docs/CAPABILITIES.md` |

## P3 criteria

| ID | State | Evidence |
| --- | --- | --- |
| P3-AC1 | Done (simulator and recorded REST answers) | `gvidanto/github.py` (`merge_pull`, `MergeResult`, allowed methods of `RepoFacts`), `gvidanto/ghrest.py` (`PUT …/pulls/{n}/merge` with `sha` and `merge_method`), `gvidanto/sim.py`; `tests/test_ghrest.py` (`MergeTest`: the request and its answer, 405 and 409, a malformed answer), `tests/test_sim.py` (`MergeTest`: each method on a real history, a moved head, a lost answer), `tests/test_engine_merge.py` (`GateTest`: an allowed gate merges once; `MergeTest`: the method follows the repository, the owner's request before the plan and `PLAN.md` shows it, no allowed method, merge settings GitHub does not report (the owner's or the plan's method is sent, a 405 goes back to the gate and is never sent again on that decision, without a named method the run stops and a merge by hand is taken over), the right to merge checked when merging, a lost answer looked up and not sent again, a timeout looked up before a new attempt, 405 and 409 back to the gate, a head that moved after the gate; `UnconfirmedMergeTest`: after a pause between the intent and the request, or a lost answer, a failing check, a moved base or a new required approval stops the merge, with nothing changed the merge follows a new gate decision, a merge that arrived before the process died is recorded and not sent again, a lost request that GitHub completes late, after the attempt was closed, is recorded as the run's own merge with its method, whether the next request gets a 405 or the gate finds the merge first; `StaleGateDecisionTest`: a merge is sent only on a gate decision made in the same step, so after a read failure before the intent, a refusal followed by failed reads, or a pause, a usage limit or a death right after the gate's save, a moved base, a failing check or a new required approval stops the merge at a second gate decision, and with nothing changed the merge follows that fresh decision). A live merge on GitHub is `NOT_RUN` |
| P3-AC2 | Done (simulator) | `tests/test_engine_merge.py` (`AfterMergeTest`: a failing check on the target stops the run and the next phase, a merge commit missing from the target is not success; `UncheckedAfterMergeTest`: items to check after the merge that no agreed check covered stop for the owner once, and `STATUS.md` lists them as not checked; `ExternalMergeTest`: a merge by somebody else at the reviewed head is taken over without a request, at another head it stops, a pull request closed without a merge is never a success), `tests/test_render.py` and `GateTest` (the merge in `STATUS.md`) |
| P3-AC3 | Done | `tests/test_engine_merge.py` (`AfterMergeTest`: the second phase's base is the first merge commit and its branch contains it), `tests/test_demo.py` (`SequenceTest`) |
| P3-AC4 | Done | `tests/test_engine_merge.py` (`AfterMergeTest`: two phases without a manual continue; every save of a two-phase run dies once and the run ends with two pull requests, two merges, one attempt each and the same files on the target) |
| P3-AC5 | Done | `tests/test_engine_*.py` (`EarlierPauseTest`: a run that P2 paused while an agent worked takes that result once after the upgrade; `PauseMergeTest`: a pause after the gate, a pause between the intent and the request, a manager that lost the lease sends no merge; step, status, pause and a submission leave the run paused, only `resume` merges; nothing is closed or deleted; `StaleGateDecisionTest`: a pause or a usage limit recorded right after the gate's save sends the phase back to the gate on resume), `PauseTest` |
| P3-AC6 | Done | `gvidanto/loop.py`, `gvidanto/textutil.py` (`normalize_output`, `fingerprint`), `gvidanto/verify.py` (`failure_fingerprint`), `gvidanto/review.py` (`finding_fingerprint`, `errors_of`); `tests/test_loop.py` (`NormalizeTest`, `FingerprintTest`: a new test does not change the fingerprint of the same failure; `LoopTest`: the first implementation is not a fix round, the same error on a new head changes the method, a repeat on the same head is not counted unless it follows a rejected dispute, more failures never lead away from a stop under any limits; `LimitsTest`); `tests/test_engine_loop.py` (`LoopProtectionTest`: failing checks change the method, then get an analysis by an expert, then stop for the owner with the history and one question; repeated review findings reach the owner and never pass; a fix round is counted once when its save is interrupted; `LoopProtectionTest.test_what_the_reviewer_wrote_reaches_the_expert_and_the_owner_only_as_data`: a finding's expected text reaches the Manager's stop only labelled and quoted, and the analysis brief only inside data blocks; `ExecutionTest.test_fix_rounds_are_limited_and_the_limit_approves_nothing`, `ValidatorTest.test_the_loop_limits_of_a_request`, `NextActionTest.test_a_stop_that_needs_the_owner_is_not_a_question`), `tests/test_state.py` (schema 4 and its upgrade), `tests/test_briefs.py` (`ExpertBriefTest`), `tests/test_definitions.py` (`test_start_can_pass_every_option_of_a_request`: the start skill fills in the loop counters, the merge method and `store_public`) |
| P3-AC7 | Done | `gvidanto/expert.py`, `agents/expert.md`, the `DISPUTE` and `ANALYZE` actions; `tests/test_loop.py` (`DisputeReportTest`: a rejection needs an example or a check the module ran, a quote of a check is a whole line or at least 20 characters, the Reviewer or the Implementer cannot settle their own dispute, a report for another head, round or dispute is refused; `AnalysisReportTest`); `tests/test_engine_loop.py` (`DisputeTest`: a rejected finding goes to an updated review of the same head; an upheld finding must be fixed and disputing it again asks the owner; a review that keeps changes after a rejection is an unsuccessful round; a reworded finding disputed again on the same head asks the owner; a dispute on a new head goes to a fresh expert; two inconclusive reports ask the owner; `ExpertTextIsDataTest`: what an expert wrote reaches the Implementer's and the Reviewer's briefs only inside data blocks and the Manager's stop inputs only as quoted, labelled data; `EarlierDisputeStopTest`: a run that P2 stopped at a dispute goes on after the upgrade, `resume` asks the Implementer again and a dispute goes to an expert; `ExecutionTest.test_a_disputed_finding_commits_nothing`), `tests/test_state.py` (the upgrade turns that stop into one `resume` ends), `tests/test_briefs.py` (`ExpertBriefTest`: the Implementer's note is data, its summary is not shown), `tests/test_definitions.py` (the expert can only read and is launched fresh for every action) |
| P3-AC8 | Done | `tests/test_engine_merge.py` (`GateTest`: a first review without findings is merged), `tests/test_demo.py` (`SequenceTest`: phase P2 passes its first review and is merged) |
| P3-AC9 | Done (simulated: no real usage limit; a real scheduled wake-up ran in P7, `docs/VERIFICATION.md`, section 7) | `gvidanto/render.py` (`waiting`, the `Waiting` section of `STATUS.md`), `gvidanto/engine.py` (`action_key`, `limit`), the command `limit`; `tests/test_engine_*.py` (`IdleTest`: an overdue action is issued again with the same id and answered once; a sudden stop is continued from the last save with the same action; `LimitTest`: a limit without a time says it is unknown, the result issued before the limit is taken once, also when a pause follows the limit or precedes it, and when the limit is recorded again with or without its reset time in any order with a pause, a pause stays distinct from a limit; `NoWakeUpTest`: a gate that cannot decide says nothing watches it and `resume` continues; `NextActionTest`: a recorded limit issues nothing, the identifier of an agent action follows the work), `tests/test_render.py` (`DistinctWaitTest`), `tests/test_cli.py` (`RunCommandTest.test_the_usage_limit_is_recorded_and_only_resume_continues`) |
| P3-AC10 | Done | `python scripts/gvidanto.py demo` prints every action, the module's included, and reconciles the simulated origin; `tests/test_demo.py` (`SequenceTest`, `ClaimsTest`: every broken claim and every difference of the origin is named and fails the run) |
| P3-AC11 | Done | `gvidanto/gate.py` (the author is part of the identity), `tests/test_gate.py`, `tests/test_engine_merge.py` (`ForeignPullTest`: another author or a fork at the gate, merged or not; another pull request of the branch; at the merge; after the merge) |

## P4 criteria

| ID | State | Evidence |
| --- | --- | --- |
| P4-AC1 | Done where the environment exists | Local: the repository as a marketplace (`.claude-plugin/marketplace.json`, D-081), installed and removed with Claude Code 2.1.351 under an isolated configuration (`docs/VERIFICATION.md`, live checks); `tests/test_package.py` (`test_the_repository_is_a_marketplace_of_this_plugin_alone`). The fallback: `install-fallback` and `uninstall-fallback` (D-083), `tests/test_fallback.py`, and a live trial in a temporary project whose `.claude` passed `claude plugin validate`. Documented in `README.md` and `docs/GUIDE.md`. The fallback loaded by a live local session: its six skills and four agents listed by Claude Code 2.1.351 (`docs/VERIFICATION.md`). A fallback command run in a live session was `NOT_RUN` in P4 (review round 2, note 3: the shell rewrote `/gvidanto-status` into a path) and ran in P5: `/gvidanto-status` and `/gvidanto-continue` from the copy, in live local sessions (`docs/VERIFICATION.md`, section 4). At the time of P4, installation from GitHub, the cloud route and the fallback in a cloud session were `NOT_RUN`, with the exact steps in `docs/VERIFICATION.md`; since then the installation from GitHub ran in P5 and the cloud route in P7 (sections 4, 6 and 7). The fallback in a cloud session is still `NOT_RUN` |
| P4-AC2 | Done (Windows) | The package runs from a folder with a space and non-ASCII letters and has no dependency outside itself (`tests/test_packaging.py`, `UnpackedTest`; the `package` scenario of `acceptance`; `--help` and the demo run by hand from such a folder). Clean installation and removal: marketplace add, install, disable, uninstall and marketplace remove with `CLAUDE_CONFIG_DIR` in a temporary folder whose path has a space and a non-ASCII letter; afterwards no plugin is installed, enabled or known as a marketplace, and the user's own configuration files had the same SHA-256 before and after (`docs/VERIFICATION.md`). Claude Code keeps its cached copy marked as orphaned, and the fallback's removal deletes exactly what it wrote, and from a Git checkout it installs only the files of `HEAD` (`tests/test_fallback.py`) |
| P4-AC3 | Done (local origin and simulator) | `gvidanto/handover.py`, `python scripts/gvidanto.py demo --handover`: a goal run on a service branch of a local origin; after phase P1 the first checkout is deleted, a fresh clone and a new session (`resume`) finish P2 from the service branch alone, and what was carried over is printed; no push, pull request or merge is repeated. `tests/test_handover.py`, `tests/test_workspace.py` (`RestorePhaseTest`: the branch and work tree come back from the pushed commit, a commit that is nowhere is not guessed). Against GitHub and in a cloud session: P7 (`docs/VERIFICATION.md`, section 7) |
| P4-AC4 | Done; since P8 the owner's decision about wake-ups is recorded at the start and a wake-up obeys it (D-098; the scheduled task itself stays invisible to the module, see Known gaps); offline, and with a real schedule in P7 (`docs/VERIFICATION.md`, section 7) | `templates/scheduled-task.md`, `skills/continue/SKILL.md`, the command `continue`; `tests/test_engine_store.py` (`ContinueTest`: no run, an archived run, a run in preparation, a paused, limited or held run, another repository, a plugin inside the project are refused and change nothing; a free run goes on and a stop that waits for an outside fact is read again; a pull-request text with instructions changes nothing and the handler cannot start a run; a run waiting for the owner is `NOT_CONTINUED` with the answer it needs and journals nothing; `continued` is journalled only with a save; a run directory that Git tracks is never read), `TrackedRunDirectoryTest` (every command refuses a tracked `.gvidanto/`, staged or in another letter case, and an untracked one still works; where Git cannot list what it tracks, for a failing `ls-files` or a corrupted index, every command refuses with `STATE_TRACKED` naming Git's error and `continue` with `NOT_CONTINUED`, D-086), `TwoCopiesTest`, `BranchStoreTest` (`status` and `pause` find the run from a fresh checkout; the branch, not the local copy, is read), `tests/test_cli.py` (`NOT_CONTINUED`, no extra argument), `tests/test_definitions.py` (the skill approves only `continue`, `submit` and `step`), `tests/test_render.py` (a finished run asks to disable the task). No scheduled task was created in P4; the owner created one in P7 |
| P4-AC5 | Done | `README.md` and `docs/GUIDE.md`, both in English (owner decision D-084, which amends the criterion); `tests/test_docs.py` checks every documented command, option, skill and agent against the launcher, `skills/` and `agents/` in both directions, the guide's sections and that no guide in another language is promised |
| P4-AC6 | Done | `gvidanto/package.py`, the command `package`; `tests/test_packaging.py` (two builds byte for byte the same, only the plugin's files, fixed time and modes, uncommitted changes named and left out, the same package from Git and from disk, an incomplete plugin builds nothing, no packaged folder or anything inside one is a target) |
| P4-AC7 | Done | `gvidanto/acceptance.py`, the command `acceptance`, the network guard in `gvidanto/proc.py`; `tests/test_acceptance.py` (each scenario reported, a recorded network attempt fails a scenario that claims success, a broken scenario does not stop the others, exit codes), `tests/test_proc.py` (`NetworkGuardTest`: named remotes, also with `/` in the name, `ls-remote` without a name, `remote update`, `fetch --all`, `pull --all`, `push --all`, `remote show`, `prune` and `set-head --auto`, `archive --remote`, `remote add -f`) |
| P4-AC8 | Done | `docs/VERIFICATION.md`: live checks, simulations (R-ACC-1 to R-ACC-8 with the test names) and the scenarios not run with their exact steps, in three separate tables, with the environment; linked from `README.md` and from this file |
| P4-AC9 | Done | The command `answer`; `tests/test_engine_*.py` (`OwnerAnswerTest`: `fix` grants exactly one round, and when that round fails the run stops for the owner again with `loop` (D-073, `owner_since`), `stop-phase` ends the phase and leaves the pull request open, an answer whose save dies changes nothing and the next one is taken once, an unsettled dispute answered with `fix` goes back to the owner on a new dispute; a `fix` keeps what an expert of the unfinished dispute decided, also in the report that ended it undecided (a rejected finding is not fixed, an upheld one is fixed as upheld); the owner's round is exactly one round whatever stopped the run: after an unsettled dispute (default limits, no unsuccessful round yet) a failing round or a review that still requests changes stops for the owner again, a second `fix` works the same, a successful round goes on to the merge gate; `NextActionTest`: only such a stop takes an answer), `tests/test_loop.py` (the owner's round is one round and its failure stops, whatever the limits say), `tests/test_guide.py` (each command is named only for a real message of the user), `tests/test_cli.py` (refusals and usage), `tests/test_state.py` (schema 5 and its upgrade) |

## P5 criteria

| ID | State | Evidence |
| --- | --- | --- |
| P5-AC1 | Done | This file, `docs/CAPABILITIES.md`, `docs/VERIFICATION.md`, `docs/GUIDE.md` and `README.md`; the results of P4 are kept in their own section of `docs/VERIFICATION.md` with the commit they ran on, the results of P5 in a section of their own |
| P5-AC2 | Done | F1: `gvidanto/proc.py` recognises a remote by the list `git remote` gives, by the keys `remote.<name>.url` and `remote.<name>.pushurl` of the configuration (also outside a repository) and by the old files `remotes/<name>` and `branches/<name>`, so any spelling Git accepts and remotes from `-c` or the user's configuration, with all their addresses, are checked (`tests/test_proc.py`, `test_a_remote_whose_name_no_pattern_lists_is_checked` and `test_a_remote_git_lists_nowhere_or_cannot_name_is_checked`, each failing with the earlier code for the forms it adds, `test_a_configured_remote_is_checked_outside_a_repository` and `test_a_git_batch_file_gets_no_lookup_with_an_argument_it_would_parse`); D-079 amended. F2: `docs/CAPABILITIES.md` marks four rows `PASS (offline simulation)` and defines that status (`tests/test_docs.py`, `CapabilityStatusTest`). F3: the docstring of `state.upgrade` and P4-AC9 above describe `owner_since` (`tests/test_docs.py`, `RetiredWordingTest`) |
| P5-AC3 | Done (Windows, live), with one exception | `docs/VERIFICATION.md`, section 4: installed from the GitHub repository (commit `ae42d38`, version 0.1.0) in a fresh configuration directory, every installed file byte-identical with the 106 files of the default branch, `/gvidanto:doctor` in a new session in a synthetic project, the four roles and the skills offered, removal complete; `settings.json` and the plugin files of the user's configuration unchanged. The exception: `.claude.json` of the user's configuration changed and cannot be attributed (other sessions write it), so it is not claimed as unchanged |
| P5-AC4 | Done (Windows, live) | `docs/VERIFICATION.md`, section 4: the fallback installed and removed from PowerShell; `/gvidanto-status` and `/gvidanto-continue` run in live sessions from the copy (the second refuses); a repeated installation writes nothing; a changed file stops the removal and is kept; the user's own files stay; with the plugin enabled the fallback is refused |
| P5-AC5 | Done | `docs/VERIFICATION.md`, section 4: the full suite on the default branch before the phase (`ae42d38`) on Python 3.12, 3.13, 3.14 and 3.15.0rc2, and on Linux at `b4f48c3` on 3.11, 3.12 and 3.13; the results on the head of the phase (the suite on every installed Python, the 3.11 grammar check, `claude plugin validate .`, `doctor --allow-self`, `demo`) are recorded in the Local Test Evidence of the pull request of P5 for the commit that is merged, before it is merged; recording them here would change that commit |
| P5-AC6 | Done | D-090 (its authorisation since withdrawn by D-112) in `docs/DECISIONS.md` (D-013 and D-080 kept as they were; D-081 and MIT unchanged); `README.md`, `docs/GUIDE.md` and the notes of the repository (`CLAUDE.md` then, `.claude/CLAUDE.md` since D-106 and D-114) named the then authorised listing and the route from GitHub; `tests/test_docs.py` (`test_distribution_is_described_truthfully`) replaces the assertion that required "no submission to a plugin catalogue" |

## P5A criteria

| ID | State | Evidence |
| --- | --- | --- |
| P5A-AC1 | Done | `gvidanto/report.py`, `report` in `gvidanto/cli.py`, `skills/report/SKILL.md`; `tests/test_report.py` (`SeveralRunsTest`: newest first, classes apart; `RecordsTest`: the shareable summary holds only counts, codes and buckets), `tests/test_definitions.py` |
| P5A-AC2 | Done | `LocalStore.read_only_run`, `BranchStore.read_only_run`, `Engine.run_records`; `tests/test_report.py` (`ReadOnlyTest`: no file of the run directory changes, no branch or tag moves, the same records and time give the same output, no network call of its own for a local store; `SnapshotTest`: a held lock or a journal that grows while it is read makes the snapshot inconsistent), `BranchStore.read_only_pinned` (the index and every run from one commit), `tests/test_store.py`, `tests/test_branchstore.py` (`ReadOnlyRunTest`) |
| P5A-AC3 | Done | `tests/test_report.py` (`TheTwoScenariosTest`: the demo 2/2 merged and checked, first review passed in 1 of 2 phases, 3 review rounds, 1 fix round, 1 commit with passing checks where the review requested changes; the handover 1 work tree restored and 1 action reissued under its identifier, 2 pull requests merged once each; `RecordsTest`: a stop in the middle, an unconfirmed write, a pull request merged twice) |
| P5A-AC4 | Done | `gvidanto/store.py` (`EVENT_KEYS`, `transitions`, `_append`); `tests/test_store.py` (`EventTest`: numbers and revisions, keys only the store sets, a cut-off last line, the wait and the action that is out journalled with the change); `tests/test_report.py` (`RecordsTest`: an older journal, duplicates, a gap, a damaged line, a cut-off tail, a missing journal, unreadable records) |
| P5A-AC5 | Done | `tests/test_report.py` (`test_no_recorded_text_reaches_the_report_or_the_summary`), `gvidanto/render.py` and `tests/test_render.py` (the outcome line of a finished run) |

## P6 criteria

| ID | State | Evidence |
| --- | --- | --- |
| P6-AC1 | Done | `docs/VERIFICATION.md`, section 5: the sandbox, created for this pilot alone and disposable, checked as private with no workflow, deployment, environment, webhook or pull request before any write; a synthetic baseline; the plan's two phases with their expected outputs written down before the run |
| P6-AC2 | Done | Section 5, run 1: only the owner started the run and answered; the installed plugin drove it; both phases merged by the module through REST with the reviewed `sha` (squash); phase 2 started from the merge commit of phase 1 |
| P6-AC3 | Done | Section 5: a clean clone of the sandbox; the command gives the plan's exact output, error lines and exit codes |
| P6-AC4 | Done (three cases live; a fix round and a lost answer as labelled regressions) | Section 5: the refused right live (the gate refused, nothing merged), followed by a merge outside the run that the module recorded and checked without sending anything; a head changed after the review live (run 3: the gate refused with `head_moved` and `local_checks_stale`, the earlier review and checks no longer counted, nothing merged); a failing check live (run 4: the first commit of a phase failed the agreed check on a branch with a failing test of a real defect, the phase went back to the Implementer, nothing was pushed and no pull request was opened; the correction came through a new run with a changed task, run 5, which passed its check and a fresh review and stopped at the gate, not through a fix inside run 4). A fix round that produces a new head and a lost answer after a successful write were not attempted live; both are covered by the controlled regressions named there. The pilot's one defect (the outcome line did not name a merge outside the run) is fixed with a regression test (`tests/test_render.py`), and a test of `doctor` that read the configuration of whoever runs the suite is isolated (`tests/test_doctor.py`); its two gaps (the Planner reads the checkout as it is, not the target; an Implementer cannot say that a failure is outside the plan) are under Known gaps |
| P6-AC5 | Done | Section 5: two merges by the module, `67ed10e` (head `7fab744`, base `d1c9e8c`) and `ffeb5cd` (head `671ace3`, base `67ed10e`); every write journalled once and confirmed once, none repeated; the run report agrees. The third merge, `a745e76`, is the owner's and is labelled assisted |

## P7A criteria

| ID | State | Evidence |
| --- | --- | --- |
| P7A-AC1 | Done (regressions; seen live in P7, `docs/VERIFICATION.md`, section 7, rows "The version in a new cloud session" and "The start") | `gvidanto/gitio.py` (`remote_default_branch`), `gvidanto/engine.py` (`_target`); `tests/test_gitio.py` (`test_remote_default_branch_reads_the_head_of_the_remote`, and against a real repository), `tests/test_engine_prepare.py` (`test_the_target_branch`: no `origin/HEAD`, a recorded one, a named target, a remote that does not answer, no remote; `test_a_default_branch_that_was_not_fetched_is_named_not_replaced`; `test_the_advice_for_a_target_that_was_not_fetched_works_in_a_clone_of_one_branch`: the advice is followed in a clone of a single branch and the start then succeeds); a remote that hangs is read as one that did not answer (`tests/test_gitio.py`) |
| P7A-AC2 | Done (regressions; seen live in P7, `docs/VERIFICATION.md`, section 7, rows "The version in a new cloud session" and "The start") | `gvidanto/github.py` (`Automation.unreadable`, `may_deploy`), `gvidanto/ghrest.py` (`automation`), `gvidanto/gate.py`, `gvidanto/engine.py`; `tests/test_ghrest.py` (`test_environments_and_deployments_that_may_not_be_read_are_a_fact`, `test_only_a_refusal_makes_a_sign_unreadable`), `tests/test_gate.py` (`test_a_deployment_and_paid_ci_need_their_own_right`), `tests/test_engine_*.py` (`test_nothing_is_published_where_the_signs_of_a_deployment_cannot_be_read`; `test_signs_of_a_deployment_that_cannot_be_read_are_asked_about_and_then_allow_the_run`: the right is asked with the others and the merge is then allowed with a note; `test_nothing_is_published_from_a_repository_with_github_pages_without_the_right`), `tests/test_ghrest.py` (`RepoFacts.pages` only for `has_pages: true`) |
| P7A-AC3 | Done (regressions; seen live in P7, `docs/VERIFICATION.md`, section 7, rows "The version in a new cloud session" and "The start") | `gvidanto/engine.py` (`_use_branch_store`), `gvidanto/cli.py`, `skills/start/SKILL.md`; `tests/test_engine_store.py` (`BranchStoreTest`: `test_signs_that_cannot_be_read_need_the_owner_to_accept_the_unknown`, `test_accepting_the_unknown_never_sets_aside_a_sign_that_was_read`, `test_github_pages_is_a_sign_that_was_read`, `test_a_failed_read_of_the_automation_is_named_as_such`, `test_store_deploy_unknown_is_a_yes_or_no`), `tests/test_definitions.py`, `tests/test_cli.py` (`test_accepting_unread_signs_of_a_deployment_is_part_of_the_request`) |
| P7A-AC4 | Done (regressions; seen live in P7, `docs/VERIFICATION.md`, section 7, rows "The version in a new cloud session" and "The start") | `gvidanto/ghapi.py` (`list_matching_refs`, `_checked_path`); `tests/test_ghapi.py` (`test_matching_refs_never_asks_with_a_trailing_slash`: also a path with a slash at its end is refused before it is sent), `tests/test_doctor.py` |

## P7 criteria

| ID | State | Evidence |
| --- | --- | --- |
| P7-AC1 | Done (live, a wake-up by the schedule itself) | `docs/VERIFICATION.md`, section 7, run A: the run kept its state on `gvidanto/_state/main` of the sandbox; the owner stopped session A after the Implementer was launched; while its lease was in force two scheduled sessions did nothing; the scheduled session of 13:55 UTC took the run over in a fresh checkout and did, each once, the commit, the check, the push, the pull request, the review, the merge and the check after the merge. Regression: `tests/test_engine_store.py` (`test_a_fresh_clone_takes_over_a_run_stopped_in_the_first_implementation`) |
| P7-AC2 | Done. Live: no run, a held lease, a finished run (section 7); a stop that waits for the owner (the case of a missing right), a pause, a usage limit recorded by hand with `limit --until`, the owner's resume in a fresh clone (section 9, version 0.1.3). Regressions: every case. Not live: a limit the provider reported, and two wake-ups at the same moment | Live, section 9: "waits for the owner" (scheduled), "is paused" and "waits for the Claude usage limit to reset" (manual), the owner's `/gvidanto:resume` in a new clone, which took the run over and stopped at the same stop. Live, section 7: "there is no active run" (scheduled, twice), "another session holds the run" (scheduled, twice), "the run is finished" (manual and scheduled). Two presses of "Run now" two seconds apart started one session, so no two wake-ups reached the module at once: wake-ups at the same moment are covered by regressions only, and those at the level of the store and the lease (no test races two `continue` commands). Regressions: `tests/test_engine_store.py`, `ContinueTest` (no run, an archived run, a run in preparation, a held, paused or limited run, a run that waits for the owner, a tracked run directory, another repository, a plugin inside the project, the text of the event) and `LeaseTest` (a second manager is refused while the first holds the run); a missing right: `test_a_refused_right_of_every_phase_stops_before_the_first_branch` (`tests/test_engine_prepare.py`), `test_a_right_that_ended_after_the_phase_started_stops_the_publication` (`tests/test_engine_execute.py`), `test_an_expired_right_stops_the_merge` (`tests/test_engine_merge.py`); an interruption, in `tests/test_engine_execute.py`: `test_interrupted_after_the_commit_and_before_the_save`, `test_interrupted_while_the_checks_run`, `test_interrupted_after_the_push_and_before_the_pull_request`, `test_interrupted_after_the_pull_request_and_before_the_save`, and in `tests/test_engine_merge.py` `test_an_interruption_at_every_save_leaves_the_same_end`; `LimitTest` (`tests/test_engine_execute.py`). Also `tests/test_handover.py` (nothing is done twice), `tests/test_branchstore.py` (two managers start at once and exactly one proceeds; a writer that read an older revision gets a conflict), `tests/test_gate.py` (`FakeTextTest`: text of a pull request is no permission). No duplicate commit, push, pull request or merge was seen live or in a test |
| P7-AC3 | Done (live) | Section 9: the owner switched the hourly task off on 2026-12-26 at 09:51 UTC, just under 25 hours after its creation and inside the 48 hours agreed; it was read back as disabled, and the next two hour marks passed without a session. The task is kept, not deleted. The module created no schedule and removes none; its answer to a wake-up of the finished run asks the owner to disable the task |
| P7-AC4 | Done (investigated from GitHub's documentation, not live) | Section 7, "Repositories with active CI workflows": the refusal of the service branch stays the default (D-047), and the local store is the supported way |
| P7-AC5 | Done (Linux in a cloud session; macOS not available) | Cloud sessions on Linux ran the plugin, a complete run and its agreed check (section 7). The suite itself ran on Linux on commit `72a5a11` (version 0.1.4) with Python 3.11.18, 3.12.3 and 3.13.18: 1811 tests each, none failed, and its tests of real symbolic links ran and passed (`docs/VERIFICATION.md`, section 10) |

## P8 criteria

Every row is fixture-based unless it says otherwise: the simulator of GitHub,
bare repositories on this machine as origins, real Git, and a fake clock. No
hosted CI system ran against a commit of a run, no live repository required
a check or an approval, and no usage limit was reached
(`docs/VERIFICATION.md`, section 8).

| ID | State | Evidence |
| --- | --- | --- |
| P8-AC1 | Done (fixtures) | D-097, D-099, D-103, D-104. `gvidanto/state.py` (schema 6: `actor` and `deadline` of a wait, the phase record `waiting`), `gvidanto/engine.py` (`_wait_kind`, `_outside_wait`, the stops `checks_wait`, `review_wait`, `wait_expired`), `gvidanto/render.py`; `tests/test_engine_merge.py` (`OutsideWaitTest`: GitHub's own "blocked" beside a required check that runs or a missing approval is the same wait, a required check that passes while the gate waits for it is merged after one more look, alone and still there after that look it is a refusal, and an approval does not merge while GitHub still reports "blocked"; an outage neither ends nor restarts a wait, with or without "blocked" beside it: not on a branch that requires a check and an approval, and not when the rules themselves cannot be read; the time GitHub names for any read is kept in that stop, and a wait kept that way still ends at its deadline, at the gate and after the merge; checks that passed end the wait for them whatever else was not read, and a failed check ends it whatever was not read; and the observation, the actor, the action, the deadline and the wake mechanism of each wait; the start and the deadline survive rechecks, reloads and wake-ups; a wait past its deadline is a stop for the owner; a wait, a refusal, a pause and a usage limit are told apart; a service that does not answer is no wait; a run saved at the earlier stop becomes a wait), `tests/test_state.py` (`WaitTest`, `PhaseWaitTest`, the upgrade from schema 5), `tests/test_engine_store.py` (`EarlierSchemaTest`: a run and a stop of schema 5 reload and go on), `tests/test_render.py` (`OutsideWaitLineTest`, `DistinctWaitTest`) |
| P8-AC2 | Done (fixtures). Live with version 0.1.3 (section 9): the question at the start, the agreement recorded with its end, and four wake-ups (one scheduled, three started on request) that such a run refused, each for another reason than the agreement. Not seen live: a wake-up that continues the run and is then counted | D-098. `gvidanto/survey.py` (the question `G-background`, `grant_expiry`), `gvidanto/engine.py` (`wakeup_agreement`, `continue_run`), `gvidanto/render.py` (`wakeups_line`); `tests/test_engine_store.py` (`ContinueTest`: the question is asked with the rights and the answer recorded with scope and end; an end the owner named is kept; manual operation is continued by no wake-up; an ended agreement continues nothing and an observed wake-up is counted apart from the agreement; a run started before the question existed is continued as before), `tests/test_render.py` (`WakeupsLineTest`: agreed, manual, ended, no decision, observed count, how to switch off), `tests/test_state.py` (`WakeupsTest`). Polling is bounded and a named time to stay away is honoured: `tests/test_ciwait.py` (`WaitTest`), `tests/test_engine_merge.py` (`test_unreadable_results_stop_with_what_was_not_read`). D-077 and D-082 are unchanged: `tests/test_definitions.py` |
| P8-AC3 | Done (fixtures only: no hosted CI ran against a merge commit) | D-100. `gvidanto/engine.py` (`_post_merge`, `_target_results`), the option `--target-checks`; `tests/test_engine_merge.py` (`TargetChecksTest`: an outage keeps the wait for the checks of the target and names the service as the one that acts; a green result of the merge commit advances once; green checks of the pull request do not count for the merge commit; a cancelled check stops and a re-run that passes advances exactly once; running checks are a wait that a restart and a wake-up take up again; a wait that ran out is a stop; unreadable or missing results stop with what was not read; a target that moved on does not change which commit is read; nothing reported goes on by default and says so; `required` never takes silence for a result; an unknown value is refused). Projects without CI: `tests/test_demo.py`, `tests/test_acceptance.py` |
| P8-AC4 | Done | D-047 is unchanged. `tests/test_engine_store.py` (`BranchStoreTest`: `test_rules_that_cannot_be_read_prevent_the_write_whatever_was_accepted` and the refusals for an active workflow, a sign of a deployment and a governed branch); the guide, "When the service branch is refused", gives the local recovery path |
| P8-AC5 | Regressions done; the live repetition made with version 0.1.3 (section 9): the start over a finished run, the stop for a missing right followed by a merge outside the run, a recorded usage limit followed by a resume in a new session. Not repeated with this version: a takeover in the middle of an implementation (seen with 0.1.1, section 7); a merge by the module, a second phase that starts from it, a head changed after the review and a failing check (seen live with earlier versions, sections 5 and 7, and covered for this version by regressions only) | `tests/test_engine_merge.py` (`NewRunTest`: the next run has none of the agreement, the waits and the wake-ups of the one before; a right that ran out and a withdrawn agreement stop their action and nothing else; `StaleGateDecisionTest` and `GateTest`: a head changed after the review; `MissingRightTest`, D-102), `tests/test_engine_prepare.py` (`GoalOrderTest`, `PlanModeTest`: both input modes and the owner's order between the plan and its execution; `test_step_resume_and_a_repeated_start_carry_no_answer`), `tests/test_engine_store.py` (`ContinueTest`: a held, paused or limited run is left alone, a wake-up is journalled only with a save; `LeaseTest`) |
| P8-AC6 | Done: Windows, and Linux in a cloud session on the commit of version 0.1.4 (section 10) | Windows 11: the suite passes on four Python versions; its four tests of real symbolic links (`tests/test_packaging.py`, `RemoveTreeTest`) are skipped there because the account may not create links. Linux: these tests ran and passed in the cloud session of P5 on an earlier commit and again on commit `72a5a11` (section 10), where the whole suite passed on Python 3.11, 3.12 and 3.13. The guide explains each wait ("Waiting states and wake-ups"), each recovery path ("Crash recovery and moving between sessions", "When the service branch is refused") and the limitations ("Known limitations") |
| P8-AC7 | Done | D-094, D-096. `tests/test_engine_prepare.py` (`TargetReadTest`, `LocalTargetReadTest`: a checkout behind its remote or on another branch is not what the Planner reads), `tests/test_workspace.py` (`TargetCommitTest`), `tests/test_briefs.py`; `tests/test_engine_execute.py` (`RefusedResultTest`: an empty result is journalled, the third refusal in a row stops the run, the Planner is not asked without end either; `OutsidePlanTest`: a check that already fails on the base ends in a stop that names it); the Manager's guide names the bound (`tests/test_guide.py`) |

Beyond the criteria: a recorded usage limit ends the lease whoever holds it
(D-095, `tests/test_engine_store.py`, `LeaseTest`); the run report measures a
finished run to its end and never counts a merge outside the run as a phase
without rescue (D-101, `tests/test_report.py`, `AfterTheEndTest`); a commit
that never left its session is named as lost, with the ways on
(`tests/test_engine_store.py`,
`test_a_commit_that_never_left_its_session_is_named_as_lost_with_the_ways_on`).

Added in 0.1.4 (D-104): the skill `version` (`skills/version/SKILL.md`,
`version --json` in `gvidanto/cli.py`; `tests/test_cli.py`,
`test_version_as_json_names_the_version_and_the_state_schema_and_reads_no_project`;
`tests/test_definitions.py`,
`test_the_version_skill_reads_nothing_and_promises_nothing_about_other_versions`),
tried in a live cloud session (`docs/VERIFICATION.md`, section 10); the missing right to merge, or the missing
consent, that is left alone after the one more look
(`tests/test_engine_merge.py`,
`test_a_check_that_passes_while_the_gate_waits_leaves_only_the_missing_right`,
`test_a_missing_consent_does_not_keep_a_blocked_that_is_gone`); and a `start`
that finds a run on the service branch kept its copy out of Git. That was
the answer of 0.1.4 to what was seen live with 0.1.3, where such a `start`
wrote the copy into the clone and left it untracked and not ignored. Since
version 0.1.5 (D-113) a `start` that finds a run only reads and writes no
copy at all; the `resume` that follows takes the run over and makes the
copy, ignored by Git (`tests/test_engine_store.py`,
`test_a_start_that_finds_a_run_on_the_branch_leaves_the_clone_alone`, which
replaces the test of 0.1.4). What 0.1.4 and 0.1.5 do here is covered by
tests, not by a live run.

## P9 criteria

The evidence is `docs/VERIFICATION.md`, section 11, which names the commit
of each check. Those commits (`fdaa34f`, `2d031c1`) belong to the phase
branch as it stood before it was rebased onto version 0.1.5 (D-112 to
D-116); they are not ancestors of the commit that is merged, and section 11
says what was not repeated on the rebased tree. The rows say what a commit
can say about itself; the suite on the merged head,
the run on Linux on that head and the installation from GitHub after the
merge are to be recorded with the pull request and on the build-notes
branch.

| ID | State | Evidence |
| --- | --- | --- |
| P9-AC1 | Done | `claude plugin validate . --profile directory --strict` passes (it failed on the root `CLAUDE.md` until that file moved, D-106 and D-114). The checklist of the directory read against the tree: file count, sizes, kinds, links, licence, front matter, icon. The listing data in `plugin.json` (D-105). No attribute that rewrites file contents (D-107). `tests/test_package.py` (`test_the_listing_fields_point_into_this_repository`, `test_no_attribute_rewrites_file_contents`, `test_text_files_are_committed_with_lf`, `test_the_notes_for_working_on_this_repository_are_not_at_the_plugin_root`, `test_no_file_reaches_256_kib`). Not done here, because only the portal does it: the directory's own validation, scan and review |
| P9-AC2 | Done | `README.md` as the listing, positioned as the owner asked (D-111): what the plugin is and whom it is for, the first five minutes, the problem it solves, what you get, how a run works, how autonomous it is and what it costs (with a measured example), requirements, where it was verified, three examples with their expected outcome and the right each write needs, what it runs, sends and stores, installation, update, roll-back, removal, troubleshooting, support. `docs/PRIVACY.md` and `SECURITY.md`, written from the code (D-105). `tests/test_docs.py` (`DataHandlingTest`: no network code in the module, the links of the listing, the sections of the listing, the limits the privacy page must name). The three examples ran live on commits of this phase made before the rebase onto version 0.1.5 (section 11); the first run after a trial, which `start` now refuses with `RUN_CONFLICT` until the trial is closed (D-113), is described from the code and its tests and was not run live. Found on the way and corrected: texts of the module, of `doctor` and of the guide, and one stop, that said something untrue (D-109) |
| P9-AC3 | Done on the tree before the rebase; for the release revision the suite on the release head is to be recorded outside this commit | Every criterion of P0 to P8 has its row above (84 rows for the 84 criteria of `docs/PLAN.md`), each with the kind of its evidence: the rows backed by tests held on the tree before the rebase, where the suite passed on `fdaa34f` (four Python versions) and on `2d031c1` (Python 3.13, in the acceptance), both commits of the branch before its rebase onto version 0.1.5; for the release revision, which holds the tests of both lines, they rest on the run of the suite on the release head, which is to be recorded with the pull request; the rows backed by a live check name the version it was made with, and "Known gaps" lists what was not repeated. One version, 0.2.0, in `plugin.json`, `gvidanto/__init__.py`, the README and the name of the package (`tests/test_package.py`, `test_name_and_version`); state schema 6 as in 0.1.3, 0.1.4 and 0.1.5 (D-108). Installation, update, roll-back and removal are in the README and the guide ("Updating", "Rolling back", "Disabling and removal"); recovery in the guide ("Crash recovery and moving between sessions"). Checked before the rebase: installation of the package, the upgrade from 0.1.4 and the roll-back to it (section 11); an upgrade from 0.1.5 was not tried |
| P9-AC4 | Done on Windows on `fdaa34f` (four Python versions) and on `2d031c1` (Python 3.13, in the acceptance), commits of the branch before its rebase onto version 0.1.5; the suite on the rebased release head, Linux and GitHub are to be recorded outside this commit | Section 11: the suite on Python 3.12, 3.13, 3.14 and 3.15.0rc2, the packaging tests, `demo --handover`, `acceptance` with its four scenarios, the package built twice with identical bytes and its contents read, the package installed in a clean profile and compared with a clone's installation. To be recorded with the pull request and on the build-notes branch, because they follow the last commit: the same commands on the merged head, the run on Linux, and the installation from GitHub compared with the package |
| P9-AC5 | Done | Section 11, "Verdicts": supervised local use GO; unattended merges GO for a repository without branch rules, as in the trials, NO-GO beyond; scheduled recovery GO for the scope of the trial; CI handling NO-GO as proven behaviour; readiness for the directory GO for the submission, which needs the owner's fresh, explicit approval (D-112) |

## P10 criteria

**Every row is simulated**: scripted roles, a fake clock, synthetic hook
events, the simulator of GitHub and local origins, on Linux in the cloud
session that developed the version. The plugin met no usage limit, no host
fired a hook, no scheduled task was created for it, the plugin of this
version drove no run, and nothing ran in a terminal, desktop or background
session or on Windows or macOS (`docs/VERIFICATION.md`, section 12, with the
steps for each live check).

| ID | State | Evidence |
| --- | --- | --- |
| P10-AC1 | Done (simulated) | D-117. `gvidanto/models.py`, `gvidanto/recovery.py` (`_choice`, `_model_inputs`, `_apply_manager`, `_strict_problem`), `gvidanto/guide.py` (`_model`), the options `--models`, `--strict-model`, `--manager-model` and `submit --model`; `tests/test_models.py`, `tests/test_engine_recovery.py` (`ModelDirectiveTest`, `ManagerModelTest`), `tests/test_guide.py`, `tests/test_definitions.py`. Not shown: that a host accepts the alias, or which model ran |
| P10-AC2 | Done (simulated) | D-118. `gvidanto/state.py` (schema 7: `policy`, `recovery`, the scope, source and session of `limit`), `gvidanto/recovery.py` (`limit`, `model_report`, `_limit_model`, `models_ready`, `record_hold`); `tests/test_engine_recovery.py` (`ModelDirectiveTest`, `ModelReportTest`: only the session, revision, action and model that are out; `HeldResultTest`, `EarlierRunTest`), `tests/test_state.py`, `tests/test_cli.py` |
| P10-AC3 | Done (simulated: the wake-up is the test calling `continue`; no schedule existed) | D-119. `gvidanto/engine.py` (`continue_run`), `gvidanto/recovery.py` (`_recovery_allowed`, `_recovery_due`, `limit_retry`, `_recover`), `gvidanto/survey.py` (the question about wake-ups says what it covers), `gvidanto/render.py`; `tests/test_engine_recovery.py` (`WakeUpRecoveryTest`, `RaceTest`, `FreshCloneTest`, `StageTest`), `tests/test_survey.py`, `tests/test_render.py` |
| P10-AC4 | Done (simulated with synthetic events: no host fired a hook) | D-120. `hooks/hooks.json`, `gvidanto/hooks.py`, the command `hook`, `gvidanto/recovery.py` (`hook_stop_failure`, `hook_session_start`, `_native_recovery`); `tests/test_hooks.py`. A limit is saved only on the state the lease was checked on; for a run on a service branch an unrelated event reaches no remote and changes no file (`ServiceBranchTest`); an event marked as a subagent's or a teammate's is ignored (`test_an_event_of_a_subagent_or_teammate_never_writes_for_the_manager`); a late event of the session that still holds the run cannot be told from a new one, which is a limit of the host's event and is documented (`test_a_late_event_of_the_session_that_still_holds_the_run_cannot_be_told_from_a_new_one`) |
| P10-AC5 | Done (Linux; the Windows and macOS locations were not run; the skill was not invoked in a session) | D-121. `gvidanto/config.py`, `gvidanto/configcli.py`, `skills/config/SKILL.md`; `tests/test_config.py`, `tests/test_configcli.py`, `tests/test_engine_recovery.py` (`StartSettingsTest`), `tests/test_definitions.py`; `tests/_support.py` sets `GVIDANTO_CONFIG_HOME`, so no test reads the developer's own settings. Only the skill `config` approves the command `config`: the skills `start` and `resume` approve `start`, `step`, `submit`, `resume`, `answer`, `order`, `archive`, `model-report` and `status`, the skill `continue` approves `continue`, `submit`, `step` and `model-report`. Not prevented, and said so in the guide: a session the owner allowed to run arbitrary shell commands, or any process under the owner's account, can edit the settings files |
| P10-AC6 | Done (simulated; the documents) | D-122, D-123. `gvidanto/report.py`, `gvidanto/doctor.py`, `gvidanto/render.py` (`model_lines`); `tests/test_report.py`, `tests/test_doctor.py`, `tests/test_render.py`, `tests/test_engine_recovery.py` (`NoPaidContinuationTest`); `README.md`, `docs/GUIDE.md` ("Models, usage limits and recovery", "Settings"), `templates/scheduled-task.md`, `docs/VERIFICATION.md` (section 12), checked by `tests/test_docs.py` |

## P11 criteria

**Every row is simulated**: scripted roles, a fake clock, the simulator of
GitHub and local origins. No run of this version was driven by a real
Manager, no real agent wrote a report in the new format in a run, and no
host was given two models for one round (`docs/VERIFICATION.md`, section 13,
with the steps for each live check). The number of tests and the result on
the final commit: 2358 tests, OK, 3 skipped (section 13).

| ID | State | Evidence |
| --- | --- | --- |
| P11-AC1 | Done (simulated) | D-124. `gvidanto/models.py` (`ROLE_DEFAULTS`), `gvidanto/config.py` (`_derive`, `policy`); `tests/test_models.py`, `tests/test_config.py`, `tests/test_engine_recovery.py`. Not shown: which model a host really ran |
| P11-AC2 | Done (simulated) | D-124. `gvidanto/risk.py`, `gvidanto/rounds.py` (`_begin_round`); `tests/test_risk.py`. The rule is a heuristic over words: it can miss and overstate |
| P11-AC3 | Done (simulated) | D-124. `gvidanto/routing.py` (`reviewer_order`, `explain`), `gvidanto/config.py` (`tier_orders`), `gvidanto/render.py`, `gvidanto/report.py`; `tests/test_routing.py`, `tests/test_config.py`, `tests/test_engine_review.py` |
| P11-AC4 | Done (simulated) | D-125. `gvidanto/rounds.py` (`_on_review`), `gvidanto/review.py` (`combine`), `gvidanto/routing.py` (`passing_review`); `tests/test_routing.py`, `tests/test_engine_review.py`. That the Manager launches two agents rests on the skills' instruction |
| P11-AC5 | Done (simulated) | D-126. `gvidanto/routing.py` (`completed_rounds`, `round_limit`), `gvidanto/rounds.py` (`_failed`, `_loop_stop`), `gvidanto/engine.py` (`answer`), `gvidanto/loop.py`; `tests/test_engine_review.py`, `tests/test_engine_loop.py`, `tests/test_loop.py` |
| P11-AC6 | Done (simulated) | D-126. `gvidanto/review.py` (`validate_report`, `to_fix`, `left_open`), `gvidanto/briefs.py`, `gvidanto/submissions.py`; `tests/test_review.py`, `tests/test_engine_review.py`, `tests/test_briefs.py` |
| P11-AC7 | Done (Linux; the skill was not invoked in a session) | D-127. `gvidanto/config.py` (`REVIEW_KEYS`, `coherence`), `gvidanto/configcli.py`, `skills/config/SKILL.md`; `tests/test_config.py`, `tests/test_configcli.py`, `tests/test_definitions.py`; the examples of the guide were run by hand with the launcher (section 13) |
| P11-AC8 | Done (simulated) | D-127. `gvidanto/state.py` (schema 8, `upgrade`); `tests/test_state.py`, `tests/test_engine_review.py`, `tests/test_engine_store.py` |
| P11-AC9 | Done (the documents) | `README.md`, `docs/GUIDE.md` ("Reviews: who reviews, how often, and what blocks", "Settings", "Rolling back"), `docs/SPEC.md` (section 7.3), `docs/PRIVACY.md`, `docs/VERIFICATION.md` (section 13); `tests/test_docs.py` |

## P12 criteria

**Every row about the behaviour of a run is simulated**: scripted roles, a
fake clock, the simulator of GitHub, recorded shapes of its answers and local
origins. Processes, locks, Git and the sandbox of experiments ran for real on
Linux. Windows and macOS were not run for this version. The tests and the
evidence of every finding are in [COVERAGE-0.5.0.md](COVERAGE-0.5.0.md).

| ID | State | Evidence |
| --- | --- | --- |
| P12-AC1 | Done (simulated) | Coverage, section 1: F01, F02, F03, F14, F15, F25 and the closed run. D-128 to D-133 |
| P12-AC2 | Done (simulated, with real local Git) | Coverage, section 2: F04, F05, F09, F24. D-134 to D-139; corrected after the owner's retest: D-183 |
| P12-AC3 | Done (simulated), corrected after the owner's retest of `253707f` failed it | Coverage, sections 2 (F06), 3 and 8 (RT-1): every supplied plan is shown to the owner in one question before the plan, with every line that is neither title nor criterion, and the plan has to equal the reading the owner confirmed. What a phase says besides its criteria reaches the Planner, the check and the Implementer, and the check answers it part by part. The row of F07 names what is assumed. What makes a request a possible plan is its form and no word (RT-7). D-140 to D-146, D-182, D-187 |
| P12-AC4 | Done (simulated) | Coverage, section 4: F16, F23, F29, F43 and the waits. D-147 to D-152; corrected after the owner's retest: D-184; after the review of `4ab6c26`: D-189 and D-190 (1), (2): the snapshots for the diagnosis of a recovery, and a hook's note only under a lease in force at its write; after the QA of `b193401`: D-191, an event of a hook counts for the lease it first read, and a lease has one entry |
| P12-AC5 | Done (roles simulated; the sandbox ran for real on Linux) | Coverage, section 5: F08, F13, F41, F42 and the Expert. D-153 to D-158 |
| P12-AC6 | Done (Linux) | Coverage, section 6: F17 to F21, F38 to F40 and the doctor. D-161 to D-167; corrected after the owner's retest: D-185, D-186 |
| P12-AC7 | Done (simulated) | Coverage, section 7: F22, F26, F27, F30 to F37 and the history. D-168 to D-176; after the review of `4ab6c26`: D-190 (3): no link of others in a generated Markdown file |
| P12-AC8 | Done on Linux for `6e753b7`; the owner's retest of `253707f`, independent reviews of `c3fbbda` and `4ab6c26` and a clean QA of `b193401` found faults that are answered; a new QA and review, Windows and every live check are open | `docs/VERIFICATION.md`, section 14; coverage, sections 8 to 11 |

## Known gaps

- macOS was not available. Linux and Python 3.11 ran in one cloud session
  of P5 (the suite, the demo and `doctor --offline`) and in one of version
  0.1.4 (`docs/VERIFICATION.md`, section 10); Python 3.14 and 3.15 ran on
  Windows only. In P7 the plugin was
  installed through claude.ai, and a run was completed in cloud sessions on
  Linux with Python 3.13 (`docs/VERIFICATION.md`, section 7).
- In a cloud session the environments and deployments of a repository cannot
  be read (D-092). The module asks for the right `deploy` and, for a service
  branch, for `--store-deploy-unknown`; it cannot tell the owner whether a
  deployment exists. The owner checks the repository's settings.
- A run against GitHub pushes its phase branch with Git from the user's
  checkout (D-044) and opens its pull request through the REST
  implementation. The end-to-end path of a whole run was
  exercised with the simulator behind the same interface, and live in a
  private sandbox repository in P6 (`docs/VERIFICATION.md`, section 5); the
  live writes of this development are listed in `docs/CAPABILITIES.md`.
- The merge through GitHub (`PUT …/pulls/{n}/merge`) ran live in P6: the
  module squashed two pull requests of a private sandbox repository on the
  free plan, which has no branch rules (`docs/VERIFICATION.md`, section 5).
  GitHub's own rules (merge queues, required linear history, signed merge
  commits) were not met live; against them the merge is tested with
  recorded answers and the simulator only, whose merge is a real Git merge,
  squash or rebase but does not apply those rules.
- The agreed checks are not run on the base before a phase starts, so a
  check that fails there already shows only after the first commit of the
  phase. The Implementer can then report that the failure is outside the
  phase, and the module runs the failed checks on the base and stops the
  run with the result (D-094). Run the project's tests on the target before
  you start a run.
- The check after a merge reads the remote checks of the merge commit itself
  (running ones are waited for, a failed one stops the run, D-100) and then
  runs the agreed checks of the phase on the target as fetched. When nothing
  was reported for the merge commit the phase goes on, unless the run was
  started with `--target-checks required`. This was exercised with the
  simulator only: no hosted CI system ran against a merge commit of a run. The items
  a plan names for after the merge are not run by the module: when no agreed
  check ran on the target, the run stops once and lists them, and the
  owner's `resume` records the phase as done with them marked as not checked
  (D-058).
- A base change at the moment of the merge request: the request names the
  head SHA, which guards the head only. The gate refuses a base that moved
  since the review and a branch GitHub reports as behind where its rules
  require it to be up to date, but the base can still move between the
  gate's read and GitHub's merge; GitHub then merges onto the new base
  unless the target's rule "require branches to be up to date before
  merging" is on. Merge queues are refused, not used. The check after the
  merge runs on the target as it is after the merge (D-057).
- A pull request found open on the run's branch after a lost answer of its
  creation is adopted when its head is the verified commit; its author is
  recorded from GitHub's answer and is not compared with the authenticated
  account (D-061).
- `WAIT_CHECKS` and `WAIT_EXTERNAL_REVIEW` are set since P8 (D-099, D-100):
  checks that still run and a review somebody owes on GitHub are waits with a
  deadline, not refusals. The evidence is fixture-based: no live repository
  with hosted checks or required approvals was used.
- A merge the owner made by hand at the reviewed head is taken over; a
  pull request that somebody re-opened after the run's merge is not looked at
  again.
- The Claude usage limit is not observed by the module: it is recorded with
  `gvidanto limit` by the owner, for the model of an agent action
  by the Manager with `gvidanto model-report` (the skills `start`, `resume` and
  `continue` approve that one and not `limit`), or by the plugin's hook after a turn
  that ended with a rate-limit error. Its reset time is known only when one
  was given: the host documents none that a program can read. A real usage
  limit was not exercised; the tests simulate the clock
  (`docs/CAPABILITIES.md`).
- Models (0.3.0): the module names an alias for a subagent and cannot select
  or verify any model. Which model an agent or the Manager ran on is recorded
  as reported or as seen by a hook. Where an organisation blocks a model the
  host may use another one without the module knowing. The Manager's own
  model is switched only by the owner.
- The risk of a change (0.4.0) is read from words of paths and lines. A
  sensitive change that uses none of them gets one review; a harmless one
  that uses one gets two. The rule was not measured against real projects.
- Reviews (0.4.0): that a comparable model reviews better than the author's
  is an assumption of the default order, not a measurement. Who wrote a
  change is the model the Manager reported or, without a report, the one the
  module named; both are shown as what they are. Two reviews are independent
  as far as their contexts and briefs go: the records of the run lie in the
  project folder, where an agent with reading tools could open them against
  its instructions, and the module cannot see whether two agents ran.
- The ceiling of review rounds (0.4.0) counts completed rounds. An agent
  whose result is refused, or that is issued again, costs usage without
  completing one; refusals are bounded by the stop after the third in a
  row. Runs started before 0.4.0 have no ceiling beyond their loop limits.
- Automatic recovery (0.3.0) depends on a scheduled task the owner creates
  and the module cannot see; a task has one pinned model. Recovery from a
  usage limit by a real schedule, the hooks fired by a host, and a session
  that goes on by itself at the reset were not run live.
- The hooks exist only in the plugin: not in the fallback installation
  (no `hooks/` directory is copied; `doctor` reports `recovery.hooks` as
  `UNSUPPORTED` there), and not where `python3` is not on `PATH`.
- The host's hook event carries no generation and no time: a late
  `StopFailure` of the session that still holds the lease is recorded like a
  fresh one, as a limit of unknown reach that the session ends at its next
  module call within the bound on attempts, or that a wake-up or `resume`
  ends. `prompt_id` is not used: Claude Code does not state that it
  identifies one delivery. An event marked as a subagent's or a teammate's
  is ignored, so a limit that stops only a subagent is recorded by the
  Manager or the action is issued again. Whether the host fires
  `StopFailure` inside subagents, or delivers an event late or twice, is
  not stated in its documentation; no host event was observed.
- Settings (0.3.0) are files of the user's account: a session the owner
  allowed to run arbitrary shell commands, or any process under that
  account, can edit them. The identity of a project is the `origin` URL of
  the local checkout, not verified against GitHub; a moved directory that is
  recognised by its path, and a renamed repository cloned anew, lose their
  override without a message. They do not
  travel to a cloud session. Their locations on Windows and macOS were not
  run.
- Billing is outside the plugin: it cannot read whether paid usage credits
  are on, and `doctor` reports the item as `NOT_RUN`.
- The expert's independence is checked by identifiers: the module refuses a
  report from the Reviewer or the Implementer of the phase, but that the
  Manager really launched a new subagent rests on the skills' instruction.
  No live session has run a `DISPUTE` or an `ANALYZE` action yet.
- Branch rules that cannot be read (for example classic protection without
  administrator rights) make the gate refuse; it never assumes there are none.
- The store on a service branch is offered only where no workflow is active
  in the repository, no environment or deployment exists, no rule governs
  the branch and its rules can be read (D-047, D-054), because a push to any
  branch could start automation. In a public repository it needs
  `store_public: true` in the request, because the branch publishes the
  request, the plan and the reviews; a visibility that cannot be read is
  refused. The store's pushes go only where the run's repository is (D-053).
- Everybody who can push to the repository can push to the service branch:
  grants, answers and agreed checks read from it are only as trustworthy as
  the repository's writers (D-047). The local store is the default.
- A session that dies while its agent works keeps the run for at most two
  hours, the length of the lease during an agent action (D-046).
- The credentialed pushes run with the hooks folder switched off, but other settings of the shared
  `.git/config` still apply to them: `core.sshCommand`, `credential.helper`
  and similar keys. The push URL is checked against the run's repository
  (D-053); the rest relies on the Implementer keeping to its work tree, which
  is enforced by instruction only.
- The skills pass `--session "${CLAUDE_SESSION_ID}"`. In the P6 pilot the
  installed plugin's skills passed each session's own identifier: the lease
  of the runs went to one session, and after a restart to the new one
  (`docs/VERIFICATION.md`, section 5). An empty value is refused, so two
  sessions are never merged silently.
- The checks of a project, and the hooks that run on the module's commit and
  push, run without the session's credentials, but not in a sandbox: they can
  read whatever the user can read.
- The Implementer's file tools are limited to the work tree of the phase by
  instruction only. The state of the run, the simulator file and the user's
  own checkout lie in the same project directory, and the local store does
  not protect the state against a role.
- The credential shapes that are recognised are a GitHub token by its
  prefix, a value after the word "bearer" or "token", a value in an
  authorization header, and a credential inside a URL. Other kinds, such as
  a password assignment, a private key block or the key of another service,
  are neither refused nor masked.
- Not confirmed: whether `gh` can still read a token from the keyring of the
  operating system in the reduced environment of a check or a hook.
- A commit that has to be signed through the SSH agent cannot be made by the
  module: the agent is not passed on, Git refuses the commit, and the run
  stops there.
- The tool versions recorded for a check are those of Git and of the
  interpreter that runs Gvidanto, which need not be the one the project
  uses. A check whose program is a relative path (`./gradlew`) is refused as
  not found; name a program that is on `PATH`.
- Test counts are read from the last summary a check prints. A check that
  runs two suites reports the counts of the second; its exit code decides.
  For the fingerprint of a failure the summary, count and progress lines of
  `unittest` and `pytest` are left out; other runners' count lines are not
  recognised and still count.
- The simulator accepts a pull request whose head is behind its base, where
  GitHub would refuse it.
- A stop for the owner after loop protection or an unsettled dispute takes
  the owner's answer with `gvidanto answer` (D-072, D-073): one more fix
  round, or the phase stops. A stopped phase leaves its pull request open;
  the module never closes it, and the owner archives the run and starts a new
  one. No live session has answered such a stop yet.
- A wake-up by a real schedule ran in P7 with an hourly task in Claude Code
  on the web (`docs/VERIFICATION.md`, section 7). Which pull-request events a
  scheduled task offers depends on the owner's plan and was not checked, and
  a local scheduled task was not run (D-077).
- A phase commit lives in the checkout of the session that made it until the
  module pushes it, after the agreed checks. A cloud session that ends in
  between takes the commit with it: the next session stops with
  `missing_work`, says that the commit is neither in the checkout nor on the
  remote, and names the two ways on (continue in the first checkout when it
  still exists, or close the run and start a new one; P8). The lost phase is
  not implemented again inside the same run. Run A of
  P7 was stopped before its first commit, so nothing was lost there. A run
  started on a workstation without the question about `deploy` and continued
  in a cloud session stops there for that right.
- The times in the state of a run and in its journal are taken at different
  moments of one command and differ by a few seconds (seen in P7).
- A run kept in the local store lives in its checkout and cannot be handed
  over to a fresh clone; a handover needs the store on a service branch
  (D-075). The handover by the owner (`/gvidanto:resume` in a fresh clone)
  ran against GitHub with version 0.1.3, for a run at a stop
  (`docs/VERIFICATION.md`, section 9); a scheduled cloud session took a
  run over in a fresh checkout of a GitHub repository in P7 (section 7).
- The network guard of `acceptance` covers the programs the module starts
  and Git's transports; it is not a sandbox (D-079). The full `unit`
  scenario runs the whole suite and takes as long as the suite.
- A run started with `--simulate` (on the command line or with the start
  skill) pushes nothing, so it cannot merge: its first phase stops at the
  merge gate (`simulation_end`, D-109; `merge_without_push` when the request
  itself carried the right to merge), and `resume` keeps that stop. Only the
  offline demo pushes and merges, into a local origin it creates for itself;
  no command offers that to a run of a real project.
- GitHub reports a repository's merge settings only to callers who may
  change them. When they are missing, the module tries only a method the
  owner (`--merge-method`) or the plan named, and GitHub's answer decides: a
  refusal (405) sends the phase back to the gate, and every new allowed
  decision tries the same method again. Without a named method the run stops
  with `merge_method`; a merge by hand at the reviewed head is then taken
  over (D-056). Whether GitHub really leaves the fields out for a caller
  with write access only was not seen live.
- A run is closed with `archive` on the owner's word; its branches and work
  trees stay and are not cleaned up by the module.
- A request file may carry rights that were decided beforehand (`grants`).
  The start skill never writes that field: in a session every right comes
  from an answer of the owner.
- The local store writes the state first and the generated documents after
  it. When the process is stopped between the two, the next change keeps the
  older generated document as if it had been edited by hand: one extra copy
  and a `manual_edit_preserved` entry in the journal. Nothing is lost.
- The scripted roles know one fictional project. They show the module, not
  an agent.
- The icon is `.claude-plugin/icon.png` (D-088). The licence is MIT (D-080).
  No tag and no GitHub release is made. P9 prepares a submission to the
  official Claude plugin directory; submitting and publishing need the
  owner's fresh explicit approval (D-112; D-090 no longer authorises them).
- No comment is written into a pull request. R-REVIEW-4 asks for a review
  summary there when the owner permits comments; that part is not
  implemented, the right `comment` is recorded and gates nothing, and its
  question says so (D-109). The right `state_write` gates nothing either:
  where a run is kept is decided by the start option `--store-branch`.
- The directory's own validation, safety scan and policy review were not
  run: only its portal runs them, and nothing was submitted yet. Private
  vulnerability reporting was off in the settings of the repository when
  `SECURITY.md` was written; `SECURITY.md` names the way that works
  without it.
- Switching the hooks folder off does not reach the programs that the
  user's own Git configuration names: a hook defined in configuration
  (Git 2.54 and newer), a file-system monitor, a filter, a signing
  program, a credential helper, an SSH command. Git starts them where it
  would for the user, with the environment `docs/PRIVACY.md` names place
  by place (D-110). The suite runs on Git 2.39.2, which knows no hook
  defined in configuration, so no test covers one. Git LFS was not tried.
  The minimum, Git 2.32, was not itself run, and only the doctor checks
  the version of Git: a run does not.
- With version 0.2.0 no cloud session was started in P9: the plugin of an
  account is updated by its owner. The scheduled recovery was shown with
  0.1.1 and 0.1.3 (`docs/VERIFICATION.md`, sections 7 and 9).
- The installation from the GitHub repository was checked in P5 on
  Windows, in a fresh configuration directory with a new session. The cloud
  route ran in P7: the plugin was installed through claude.ai in the owner's
  account, not in a fresh one (`docs/VERIFICATION.md`, section 6).
- After `claude plugin uninstall`, Claude Code keeps the cached copy of the
  plugin, marked as orphaned for its own clean-up, and records the plugin in
  `declinedPlugins` of `.claude.json`. Neither is written by Gvidanto.
- `disable-model-invocation: true` on `start`, `pause` and `resume` (D-082)
  is a documented field that `claude plugin validate` does not check. In a
  live session Claude Code refused the model's Skill call of `start`; the
  same for `pause` and `resume` was not observed (the `init` event does not
  show it). In the scheduled cloud sessions of P7 the fixed prompt
  `/gvidanto:continue` led each session to run the skill `continue`
  (`docs/VERIFICATION.md`, section 7); a model that invokes `continue`
  without that prompt was not observed.
- The fallback (D-083, D-087) cannot see a plugin loaded with `--plugin-dir`
  or enabled by managed settings; it refuses only where user, project or local
  settings enable the plugin, or where it runs from a plugin. The plugin
  refuses `start`, `resume` and `continue` in a project that holds the
  fallback. Messages of the
  module printed from the copy may still name `/gvidanto:` commands. Live
  local sessions listed the copied skills and agents and ran
  `/gvidanto-status` and `/gvidanto-continue` from the copy (P5,
  `docs/VERIFICATION.md`, section 4); the fallback in a cloud session was not
  run.

- R-WAIT-8, agreed wake-ups: the run records the owner's decision (manual
  operation, or wake-ups with their scope and end, D-098) and counts the
  wake-ups that continued it. It does not record the scheduled task itself
  (its triggers, its interval, whether it exists): Gvidanto cannot see one.
  The status of a finished run asks to disable any task created from the
  template, without knowing whether one exists. An agreement that ended is
  not renewed inside the run: the owner continues with `/gvidanto:resume`.
- A scheduled wake-up in the cloud starts in a fresh checkout and finds only a
  run kept on a service branch; a run in the local store is continued only on
  its own machine (template, guide). Local wake-ups depend on the machine
  being awake; a missed one is not repeated.
- A run directory that Git tracks is refused as a whole (D-086); Gvidanto
  does not repair it. The owner removes it from Git. Where Git cannot say
  what it tracks there, the directory is refused the same way; the owner
  repairs the repository.
- The network guard of `acceptance` reads the address of every remote a Git
  command may reach: the remotes it names (any name that `git remote` lists,
  a key `remote.<name>.url` or `remote.<name>.pushurl` of the configuration
  gives, also outside a repository, or a file `remotes/<name>` or
  `branches/<name>` of the Git directory defines), `origin` when it names none, and every remote for
  `remote update` (also `remote -v update`), `fetch --all` and `pull --all`;
  the remotes that `remote show`, `remote prune`, `remote set-head --auto`
  and `archive --remote` name. `remote add -f` is refused with a network
  address. Left to `GIT_ALLOW_PROTOCOL=file`, which refuses every transport
  but a local path without a record: a group named to `fetch --multiple`, a
  path (also the address of `remote add -f`) that `insteadOf` rewrites into
  an address, an address `host:path` without a user, a remote other than
  `origin` that Git takes from `branch.<name>.remote`,
  `branch.<name>.pushRemote` or `remote.pushDefault`, a `git submodule`
  command that reaches the addresses of `.gitmodules` or one relative to a
  remote, and every Git command the guard does not look at (such as
  `fetch-pack`, `send-pack`, `request-pull`, `maintenance run
  --task=prefetch`); since P5 also a `pushInsteadOf` rewrite for a remote
  outside the repository's own configuration, the old files with Git before
  2.31, and the implicit `origin` of a command that gives an option its
  value as a separate argument (`fetch --depth 1`). These are the known
  cases; any remote Git reaches in a way the guard does not read is left to
  `GIT_ALLOW_PROTOCOL=file` too. A refspec named like a remote with a
  network address is refused as that remote. `send-email` and `imap-send`
  are covered by neither (D-079).
- Two wordings seen in the live run of version 0.1.3 are open
  (`docs/VERIFICATION.md`, section 9). A right the owner refuses in words
  before the module asks for it is recorded as "not decided", not as
  refused; the stop is the same. And the text of a `resume` that takes over
  a merge made outside the run does not say that it did; the outcome line
  of the run does.
- Not repeated with version 0.1.3 or later: a scheduled session that takes
  over a run stopped in the middle of an implementation (seen with 0.1.1,
  section 7); a second phase that starts from a merge by the module, a
  head changed after the review and a failing check (seen live with
  earlier versions, sections 5 and 7; regressions only since). A merge by
  the module was repeated with version 0.2.0, on a commit of the phase made
  before its rebase onto version 0.1.5, in a run of one phase (section 11).
  Not seen
  live at all: a wake-up that continues a run under a
  recorded agreement and is then counted by the status (D-098; fixtures
  only).
- After a refused read, the time GitHub names may be the reset of its
  primary limit although a secondary limit refused the read, and a results
  read can name "0 s". A definite stop after a merge leaves a wait that has
  already run out in place. Where the plugin lies outside the project,
  `/gvidanto:version` may ask for a permission to read the README of its
  copy when the user asks how to update. These are notes of the reviews of
  0.1.4, left as they are.
- A wake-up opened on the head of a pull request may also load that head's own
  project configuration (`.claude/settings.json` with its hooks, `.claude/`
  skills, `CLAUDE.md`), as Claude Code does for any session; Gvidanto takes its
  own rules only from the installed plugin but cannot stop Claude Code from
  loading the rest. Not checked in a cloud session.

## Next step

Version 0.5.0 (P12) is a candidate. Next are the owner's: an independent
retest and review of the whole tree, then the Windows procedure of
`docs/VERIFICATION.md`, section 14, then the live checks listed there.
Nothing is submitted, released or tagged (D-112).

Version 0.4.0 (P11) adds adaptive reviews and the ceiling of review rounds;
its evidence is simulated, and its live checks are listed in
`docs/VERIFICATION.md`, section 13, for the owner to run or to leave. The
first worth running is one supervised run whose change is sensitive.

Version 0.3.0 (P10) adds the model policy, recovery after a usage limit and
the optional settings; its evidence is simulated, and its live checks are
listed in `docs/VERIFICATION.md`, section 12, for the owner to run or to
leave. P8 and its follow-up are merged (0.1.4). The live checks that were open in
P7 and the live re-check of P8 were made in one supervised run with version
0.1.3, the owner disabled the schedule at its end, and the suite ran on
Linux on the commit of 0.1.4, where `/gvidanto:version` was tried in a live
session (`docs/VERIFICATION.md`, sections 9 and 10; section 9 lists what
that run did not show).

A review of the public documents found that a second `start` could carry a
real run on when the request asked for a simulation or a plan only; D-113
closes it, `tests/test_engine_modes.py` covers it. The authorisation to
publish of D-090 is withdrawn (D-112).

Version 0.1.5 carries both fixes, and D-115: a new task is kept where its own
request says, so a checkout that held a run of a service branch sends no later
task there unasked (`tests/test_engine_storage.py`). The state schema is
unchanged, and runs saved by 0.1.4 are resumed as they are.

The release part of P9 is in this tree (0.2.0), rebased onto version 0.1.5
so that it holds those fixes. Next, in this order: the run on Linux on the
release head, to be recorded with the pull request, and the installation
from GitHub after the merge, to be recorded on the build-notes branch; then,
on the owner's fresh, explicit approval and not before (D-112), the
submission through the directory's portal, with
the owner's own answers and acknowledgements there. Whether the plugin is
submitted, approved or listed is a fact of the portal and is recorded on the
build-notes branch, never claimed here.
