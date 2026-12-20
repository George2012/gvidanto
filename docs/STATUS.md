# Status

What is implemented and verified. This file is updated by the pull request of
each phase, so it describes the tree it is part of. Facts that only exist
after a merge (merge commits, post-merge checks) are recorded on the branch
`claude/gvidanto-state/build`, so that recording them never changes a reviewed
commit.

## Phases

| Phase | State | Content |
| --- | --- | --- |
| P0 Environment check | In review | Documents, manifest, action schema, read-only REST adapter, `doctor` |
| P1 Working minimum | Not started | |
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

## Known gaps

- Python 3.11 itself, macOS, Linux and a cloud session were not available;
  the corresponding rows in `docs/CAPABILITIES.md` are `NOT_RUN`.
- The plugin has one command so far: `/gvidanto:doctor`. `start`, `status`,
  `pause` and `resume` arrive with P1.
- The module cannot write to GitHub yet. That is intended until P2.
- The validator's catalogue checks report that a plugin directory submission
  needs a license and an icon. Neither has been chosen, and no submission is
  planned. Loading from a directory and from a repository does not need them.

## Next step

P1 Working minimum, started from the default branch after the P0 pull request
is merged and verified.
