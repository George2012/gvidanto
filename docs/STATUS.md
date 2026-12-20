# Status

What is implemented and verified. This file is updated by the pull request of
each phase, so it describes the tree it is part of. Facts that only exist
after a merge (merge commits, post-merge checks) are recorded on the branch
`claude/gvidanto-state/build`, so that recording them never changes a reviewed
commit.

## Phases

| Phase | State | Content |
| --- | --- | --- |
| P0 Environment check | Merged | Documents, manifest, action schema, read-only REST adapter, `doctor` |
| P1 Working minimum | In review | Engine, three roles, both input modes, survey and planning, one phase with verification and review, generated documents, pause and resume, offline demo |
| P2 GitHub and storage | Not started | |
| P3 Full cycle | Not started | |
| P4 Cloud and local release | Not started | |

## P0 criteria

| ID | State | Evidence |
| --- | --- | --- |
| P0-AC1 | Done | `README.md`, `CLAUDE.md`, `docs/SPEC.md`, `docs/PLAN.md`, `docs/STATUS.md`, `docs/DECISIONS.md`; `tests/test_package.py` checks presence and cross-references |
| P0-AC2 | Done | `claude plugin validate .` passes with one expected warning: the root `CLAUDE.md` is a note for working on this repository and is not shipped as plugin context |
| P0-AC3 | Done | A separate Claude Code session started with `--plugin-dir` ran `/gvidanto:doctor` against a fresh clone; see `docs/CAPABILITIES.md` |
| P0-AC4 | Done | `tests/test_doctor.py` (`NoMutationTest` compares every Git call with an explicit list of expected commands), `tests/test_gitio.py` (argument forms that write or execute are refused, also against a real repository), `tests/test_ghapi.py` (`ReaderTest`) |
| P0-AC5 | Done | `gvidanto/actions.py`, `tests/test_actions.py`; a test compares the code with the table in `docs/SPEC.md` |
| P0-AC6 | Done | `gvidanto/ghapi.py`, `tests/test_ghapi.py` (including paths that try to leave the repository), `tests/test_proc.py` (program lookup, process tree on timeout) |
| P0-AC7 | Done | `gvidanto/doctor.py`, `tests/test_doctor.py` (`UnansweredRequestTest`: an unanswered request is `NOT_RUN`), `docs/CAPABILITIES.md` |
| P0-AC8 | Done | `tests/test_cli.py` (own directory refused with exit code 1, decoy tools in the project not executed), `tests/test_proc.py`, `tests/test_gitio.py` |
| P0-AC9 | Done | Commands in `CLAUDE.md`; suite run on Python 3.12, 3.13, 3.14 and 3.15rc2; grammar test for 3.11 plus a tokenizer check for f-string syntax newer than 3.11 |

## P1 criteria

| ID | State | Evidence |
| --- | --- | --- |
| P1-AC1 | Done | `skills/`, `agents/`; `tests/test_definitions.py` (tool lists of the roles, the one pre-approved command of every skill) |
| P1-AC2 | Done | `gvidanto/intake.py`, `tests/test_intake.py` |
| P1-AC3 | Done | `tests/test_engine.py` (`GoalOrderTest`, `NextActionTest`) |
| P1-AC4 | Done | `tests/test_engine.py` (`AnswersShapeThePlanTest`), `tests/test_demo.py` (`AnswersTest`) |
| P1-AC5 | Done | `tests/test_engine.py` (`PlanModeTest`), `tests/test_plan.py` |
| P1-AC6 | Done | `tests/test_engine.py` (`AskTest`), `tests/test_survey.py` |
| P1-AC7 | Done | `gvidanto/review.py`, `tests/test_review.py`; `tests/test_engine.py` (`ExecutionTest`: a report counts only for its head) |
| P1-AC8 | Done | `gvidanto/verify.py`, `tests/test_verify.py` (exact commit, recorded fields, environment of a real child process, cleanup) |
| P1-AC9 | Done | `python scripts/gvidanto.py demo`; `tests/test_demo.py` (two review runs on two commits of one pull request; the regression test fails before the fix and passes after it) |
| P1-AC10 | Done | `gvidanto/render.py`, `tests/test_render.py`; `tests/test_engine.py` (`PersistenceTest`, including a child process through the launcher) |
| P1-AC11 | Done for a local session | A live session with real agents in all three roles, described in `docs/CAPABILITIES.md` ("Manager launches the plugin's subagents"). It ended at a dispute for the owner, before a second review round. A cloud session is `NOT_RUN` |
| P1-AC12 | Done | `tests/test_engine.py` (`LanguageAndSeparationTest`) |
| P1-AC13 | Done | `tests/test_engine.py` (`RejectionTest`, `RecoveryTest`), `tests/test_cli.py` (`RunCommandTest`), `tests/test_store.py` |

## Known gaps

- Python 3.11 itself, macOS, Linux and a cloud session were not available;
  the corresponding rows in `docs/CAPABILITIES.md` are `NOT_RUN`.
- The module cannot write to GitHub yet. That is intended until P2. Pull
  requests exist in a simulator, and only in a run started with `--simulate`;
  a run without it stops once its plan is shown, before the first phase
  starts. From the command line a
  simulated run pushes nowhere; only the demo and the tests push, to a remote
  that is a directory on the same machine.
- Every run ends at the merge gate with a question to the owner. Merge,
  post-merge check and the next phase arrive with P3.
- The checks of a project run without the session's credentials, but not in a
  sandbox: a check can read whatever the user can read.
- Test counts are read from the last summary a check prints. A check that
  runs two suites reports the counts of the second; its exit code decides.
- The simulator accepts a pull request whose head is behind its base, where
  GitHub would refuse it.
- When the Implementer disputes a review finding, the run stops and asks the
  owner. The module cannot yet record the owner's ruling and continue.
- A run is closed with `archive` on the owner's word; its branches and work
  trees stay and are not cleaned up by the module.
- The scripted roles know one fictional project. They show the module, not
  an agent.
- The validator's catalogue checks report that a plugin directory submission
  needs a license and an icon. Neither has been chosen, and no submission is
  planned. Loading from a directory and from a repository does not need them.

## Next step

P2 GitHub and storage, started from the default branch after the P1 pull
request is merged and verified.
