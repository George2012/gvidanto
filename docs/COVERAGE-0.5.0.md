# Coverage of version 0.5.0

Every approved finding and requirement of the 0.5.0 candidate, with its state and
evidence. The rows without an F number are requirements of the same order that
have none. A state is one of `OPEN`, `IN PROGRESS`, `DONE` (implemented, with the
tests named, run and passed) and `PARTIAL` (the evidence says what is missing).
Evidence is simulated (a local Git remote, the simulator, recorded answers)
unless a row says otherwise: nothing here ran against a live GitHub repository,
a real usage limit or Windows.

## 1. Merge safety

| ID | Requirement | State | Tests | Evidence |
| --- | --- | --- | --- | --- |
| F01 | Independent check runs of one app with one name on one commit are all counted; only a proven re-run (workflow, run, job, attempt) replaces an earlier result; ambiguity fails closed; real adapter fixtures, the simulator and the check after the merge | OPEN | - | - |
| F02 | The actual tip of the target is compared apart from the base the pull request names, and the pair of head and base with the reviewed pair, before CI, after CI and right before the request; CI (new optional failures too), approvals, rules, ownership, pause and the active state are read again; a stale PASS is void; the head is bound; the remaining race on the base is documented | OPEN | - | - |
| F03 | Every right a write needs (push, pull request, deployment, paid CI, merge) is checked again right before that write; an expiry during CI stops; a renewal is scoped and followed by a new check | OPEN | - | - |
| F14 | Workflows that run on tags only, missing required checks, unreported and unreadable results are told apart; CI proven not to apply passes with agreed local verification | OPEN | - | - |
| F15 | A pending workflow and the delayed jobs that follow a build are awaited before the results count as green | OPEN | - | - |
| F25 | The merge method is chosen from the intersection of ruleset, repository and owner; no setting switches a mandatory protection off | OPEN | - | - |
| ARCH | A run archived while an action is under way: nothing new is sent, what was sent is reconciled as it happened | OPEN | - | - |

## 2. Continuing after outside changes

| ID | Requirement | State | Tests | Evidence |
| --- | --- | --- | --- | --- |
| F04 | `resume` goes on from fresh facts after a moved base, an owner's fix to the head, a resolved conflict and a CI re-run; no stop absorbs the run; repeated `resume` is idempotent; unexpected scope goes to the owner; the module's own pull-request branches are brought up to date (rebase by default, merge as an option) with an exact lease; conflicts go to the Implementer, the Expert, then the owner | OPEN | - | - |
| F05 | A shallow clone after a merge is completed by fetching the commit, deepening, then unshallowing; the merge is never repeated | OPEN | - | - |
| F06 | The checks of a phase follow its type; code and critical configuration need automated checks, other material an independent review with evidence for each criterion; an empty command list is never an implicit success | OPEN | - | - |
| F09 | A CI failure after the merge: a re-run of the same commit and a verified successor fix are told apart, with ancestry and result proven | OPEN | - | - |
| F24 | A merge from outside during the review is reconciled with the reviewed commit and its actor, or stops; a pull request closed without a merge is explained; at most three technical recoveries in a row for each cause | OPEN | - | - |

## 3. Plans

| ID | Requirement | State | Tests | Evidence |
| --- | --- | --- | --- | --- |
| F07 | Every supplied phase is kept: tables (Discovery, Design, User testing, Launch), `Final phase: Launch`, headings in other languages, and ambiguity is asked | OPEN | - | - |
| F10 | Plans have versions with reason, actor, approval, impact and the dependent checks; an explicitly approved change is possible | OPEN | - | - |
| F11 | Reproduction steps 1 to 3 are not phases | OPEN | - | - |
| F12 | The file of `--plan`, an unmarked specification too, is read before the survey | OPEN | - | - |
| F28 | Criteria after blank lines and in nested lists are kept | OPEN | - | - |
| PLANS | Plan modes `auto`, `fixed` and `generated` by setting and start option; an independent review of plan coverage with two corrections, then the Expert, then the owner; automatic start when clear and authorised; what needs the owner | OPEN | - | - |

## 4. Models, limits, lease and time

| ID | Requirement | State | Tests | Evidence |
| --- | --- | --- | --- | --- |
| F16 | The count of retries in a row starts again after an accepted success, for that model only; four separate unknown-reset events, shared and known controls | OPEN | - | - |
| F23 | The lease is renewed during checks longer than 15 minutes; one winner of a concurrent recovery; a stale writer is fenced | OPEN | - | - |
| F29 | Times are normalised to UTC; input without leading zeros; date boundaries | OPEN | - | - |
| F43 | Eligibility of a retry and de-duplication agree at the exact second (tested one second before and after) | OPEN | - | - |
| LIMITS | Role fallback, return to the preferred model, known reset plus two minutes, unknown intervals 30, 60, 90, 130 minutes, then every 5 hours for 7 days, then the owner; configurable; no phantom schedule; host billing warned about | OPEN | - | - |

## 5. Reviews and disputes

| ID | Requirement | State | Tests | Evidence |
| --- | --- | --- | --- | --- |
| F08 | A `BLOCKED` review recovers once the missing evidence or access is there; an unavailable reviewer is replaced, and escalated after two failed technical retries; technical and limit retries use up no review round | DONE | `test_engine_disputes.py` (`TechnicalReviewTest`), `test_review.py` (`test_what_a_blocked_review_needs`) | Reproduced: `resume` left a `BLOCKED` review stopped for ever; its blocking findings are carried into the round up to the merge. Simulated roles; no live Reviewer was replaced. D-153 |
| F13 | Structured rename and delete inside the scope of the phase, made by the engine with checks of paths, links and data, or a stated capability stop | DONE | `test_fileops.py`, `test_engine_disputes.py` (`FileOperationTest`) | Real Git repositories, a crash after every move and around the commit, a move into an ignored place, links and names that collide. Directories, links and untracked files are a stated block. For the Windows test procedure: a rename that changes the case only (`core.ignorecase` true) has to be refused with its own reason and leave the work tree as it was; here that is shown with a list of file names only. D-154 |
| F41 | One proven defect named by two reviewers is one finding with both opinions and the highest severity until one verdict; only optional rest forces no fix | DONE | `test_review.py` (`CombinedRoundTest`), `test_engine_review.py` (`test_one_defect_of_both_reviews_is_one_question_with_both_opinions`), `test_engine_disputes.py` (`test_when_only_optional_findings_are_left_nothing_has_to_be_fixed`) | Reproduced: two findings with two severities reached the Implementer. A word rule, careful on purpose, with the pairs that must stay two in `test_two_faults_at_one_place_are_two`: the same defect in quite different words stays two. D-155 |
| F42 | Distinct outcomes are kept by issue, code and evidence; reopened only by new evidence or changed code; a second independent expert for a justified critical disagreement; unresolved goes to the owner | DONE | `test_defects.py`, `test_engine_disputes.py` (`OutcomeTest`) | Reproduced: another defect on the same commit could not be disputed. Simulated experts. D-156 |
| EXPERT | Expert settings: strongest supported reasoning with an honest fallback, specialisation, a comparable different model, evidence or inconclusive, two experts a dispute, 15 minutes an experiment; experiments only through the engine in a proven isolated copy; no authority to merge | DONE | `test_experiments.py`, `test_engine_disputes.py` (`ExpertBriefTest`, `ExperimentTest`), `test_config.py` | The sandbox ran for real on Linux with `bwrap` 0.9.0, with controls that show the probe notices a shared network, a visible file and a visible process; refused elsewhere. Experiments exist for disputes, not for an analysis. Whether a host honours the effort is not known to the module. D-157, D-158 |

## 6. Workspace, installation and settings

| ID | Requirement | State | Tests | Evidence |
| --- | --- | --- | --- | --- |
| F17 | A partial work tree after an interrupted checkout is detected with and without `index.lock`; only a proven, owned, incomplete copy without user edits is rebuilt | DONE | `tests/test_partial.py`, `tests/test_repair.py` (`StartTest`), `tests/test_workspace.py` (the new form) | D-162. A checkout really killed in the middle (Linux), and each later place of an interruption built by hand; edited, new and foreign files, a moved branch and a running maker leave everything as it is; a Git that goes on after only the module was killed is left alone (real processes, Linux); the rule for systems where processes cannot be seen is simulated |
| F18 | Dead, live and remote locks are told apart, also when a process number was used again | DONE | `tests/test_locks.py`, `tests/test_branchstore.py` (`SharedLockTest`), `tests/test_store.py`, `tests/test_config.py` | D-161. Real processes on Linux; a used-again number and another machine are simulated through the fields of the lock. The Windows and macOS ways of reading a start time were not run |
| F19 | The upgrade of the fallback installation is a transaction with a roll-back, tested with crashes | DONE | `tests/test_transaction.py`, `tests/test_fallback.py` (`InstallTest`) | D-163. A stop at every step of a change, at every step of the clean-up after each of them, an error at every step, and processes really ended at three steps; an edit made while the change is applied, and a second process that begins a change after the look, are covered |
| F20 | LF and CRLF are treated alike for known text only, with a byte order mark; binary files exactly; clean upgrade and removal with `core.autocrlf` true and false; real edits are protected | DONE | `tests/test_fallback.py` (`LineEndsTest`), `tests/test_transaction.py` (`SameTest`) | D-164. Real Git with `core.autocrlf` true and false on Linux: commit, clone, upgrade, removal; not run on Windows |
| F21 | The demo does not read the owner's settings | DONE | `tests/test_demo.py` and `tests/test_handover.py` (`setUpModule` with damaged settings), `tests/test_acceptance.py` | D-165 |
| F38 | The reset of an orphaned override leaves the one of another clone intact | DONE | `tests/test_config.py` (`test_the_reset_in_one_clone_leaves_the_override_of_the_other_clone`) | D-165. Reproduced first: the reset removed the file both clones use |
| F39 | The global settings can be used from the home directory | DONE | `tests/test_config.py` (`test_the_owners_preferences_are_used_from_the_home_directory_and_any_other_one`), `tests/test_configcli.py` | D-165. A home directory that is itself a Git repository is still refused, with the way around |
| F40 | The check of the Python command really runs it | DONE | `tests/test_doctor.py` (`PythonCommandTest`) | D-167. The stand-in of the Microsoft Store is simulated by its exit code and text; not run on Windows; the settings that keep the launchers from installing a Python are checked in the environment only |
| DOCTOR | The effective source of a setting is shown; `doctor` reads only; `doctor --fix` and the start repair only safe, proven, reversible issues and log them | DONE | `tests/test_repair.py`, `tests/test_doctor.py` (`NoMutationTest`), `tests/test_definitions.py`, `tests/test_config.py` (`test_the_run_shows_where_its_settings_came_from`) | D-165, D-166, D-167; age alone repairs nothing at a start or resume |

## 7. Reports and history

| ID | Requirement | State | Tests | Evidence |
| --- | --- | --- | --- | --- |
| F22 | The report counts a silence that is still going on | DONE | `tests/test_report.py` (`StandingTest.test_a_silence_that_still_goes_on_counts`) | `report._time`: `ongoing_silence_seconds`; reproduced before the fix: only gaps between two records counted |
| F26 | The process tree the module started is ended on cancellation | DONE | `tests/test_proc.py` (`TimeoutTest.test_cancelling_the_module_ends_the_whole_tree_it_started`, `test_the_handlers_of_the_caller_come_back`), `test_a_second_signal_does_not_save_the_tree`, `test_a_signal_while_a_program_is_started_or_stopped_waits_until_it_is_known_or_gone` | D-172. Real processes on Linux: a child that ignores SIGTERM, a helper, and one in a session of its own end; a foreign process goes on. Windows and macOS not run |
| F27 | A background process that keeps the output pipe open is told apart from a command that ran out of time | DONE | `tests/test_proc.py` (`test_a_background_process_that_keeps_the_output_open_is_no_timeout`, `test_a_command_that_closed_its_output_still_runs_out_of_its_own_time`), `tests/test_verify.py` (`test_a_check_that_leaves_a_background_process_finished_and_is_recorded_so`), `tests/test_proc.py` (`test_a_detached_process_seen_below_the_command_is_stopped`, `test_a_service_of_somebody_else_that_was_given_the_output_goes_on`) | D-172. Real processes on Linux. On Windows the leftover process is not stopped (documented); a process that detached itself at once goes on |
| F30 | Agent launches, repeated launches, accepted results and rounds are counted apart | DONE | `tests/test_report.py` (`StandingTest.test_launches_results_and_rounds_are_counted_apart`, `test_a_run_from_before_accepted_results_were_recorded_does_not_say_zero`) | `agents` of a run and of each phase; the journal has `result_accepted` |
| F31 | Stopped, paused, blocked and failed are different outcomes | DONE | `tests/test_report.py` (`StandingTest.test_five_ends_that_look_alike_have_five_names`), `tests/test_render.py` (`WhoActsNextTest.test_stopped_paused_blocked_and_failed_are_four_things`) | D-174 |
| F32 | Control characters are removed and output is escaped | DONE | `tests/test_render.py` (`HostileTextTest`), `tests/test_history.py` (`ExportTest.test_the_reviews_the_experts_and_the_checks_have_files_and_no_secret`), `tests/test_cli.py` (`test_nothing_that_is_printed_reaches_the_terminal_as_a_command`), `tests/test_textutil.py` | `textutil.visible`, `markdown`, `table_cell`; D-176 for credentials that something unseen divides |
| F33 | Who acts next is right while CI runs | DONE | `tests/test_render.py` (`WhoActsNextTest`), `tests/test_report.py` (`StandingTest.test_while_the_checks_run_the_checks_act_next`), `tests/test_guide.py` | D-174; status, report, JSON, the line of the launcher and the guide of the Manager |
| F34 | The final table of phases: pull request links, verified SHAs, tests, rounds, limitations, documents, next actions | DONE | `tests/test_render.py` (`FinalTableTest`), `tests/test_report.py` (`StandingTest.test_the_final_table_and_a_run_without_a_repository_name`) | D-173. The table is part of the last answer; the action `REPORT` stays unissued |
| F35 | Times in the user's time zone, else local, then UTC; the date is shown when it changes | DONE | `tests/test_render.py` (`ZoneTest`), `tests/test_history.py` (`ExportTest.test_a_named_time_zone_is_used_and_the_day_can_differ`), `tests/test_engine_prepare.py` (`ValidatorTest.test_a_time_zone_is_a_name`) | D-175, `gvidanto/zones.py`. Zone data of Windows not tried |
| F36 | The help of `--models` names the defaults | DONE | `tests/test_cli.py` (`RunCommandTest.test_the_help_of_models_names_the_default_of_every_role`) | The text is made from `models.ROLE_DEFAULTS` |
| F37 | A missing repository name is handled | DONE | `tests/test_render.py` (`FinalTableTest.test_without_a_repository_name_there_is_a_number_and_no_link`, `test_an_agreement_to_wake_ups_without_a_repository_name_says_local_repository`), `tests/test_report.py` (`StandingTest`) | Reproduced: the wake-up line read `for , branch main` |
| HISTORY | `/gvidanto:history` with `--last` and `--run`; `.gvidanto/HISTORY.md` and `history/<date>_<run-id>/`; the service branch only with `--store-branch` and with consent for a public repository; atomic index, migration, no write on a read, 90 days for completed runs only | DONE | `tests/test_history.py`, `tests/test_engine_store.py` (`test_a_public_history_needs_a_consent_of_its_own` and the two after it), `tests/test_definitions.py`, `tests/test_history.py` (`CutOffTest`), `tests/test_engine_store.py` (`test_a_repository_that_became_public_gets_no_more_records_until_the_owner_accepts_it`) | D-168 to D-171. Two writers are two real processes; the service branch is a local bare repository; the clock is a fake one; a change of the visibility is simulated |
