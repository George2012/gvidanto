## Independent review, round 1

- Phase: P0, pull request #1
- Base `90b38871aee2853d6d5e53a3d2dbd50e5a2b2940`, head `54eb162267814938c366d6a9d63acc63d16c2609`
- Reviewer: a separate Claude Code agent started in a new context with the specification, the P0 criteria, both SHAs and the diff. It was given no expected verdict.
- Verdict: **CHANGES_REQUESTED**

This is a summary of the reviewer's structured report, written by the session that develops the pull request. It is a record, not an approval.

### Criteria

| ID | Result | Reviewer's evidence (short) |
| --- | --- | --- |
| P0-AC1 | PASS | Documents exist, are in English and agree; one wording nit (D-004 said `python`, the skill says `python3`). |
| P0-AC2 | PASS | `claude plugin validate .` passes with warnings, exit 0; `--strict` exits 1 as documented. |
| P0-AC3 | UNVERIFIED | Nested Claude sessions were not allowed for the reviewer. The skill's command, with both variables substituted by hand, was reproduced: exit 0, 25 PASS / 3 NOT_RUN, clone byte-identical. |
| P0-AC4 | FAIL | The code issues only `GET` and read-style Git arguments, but the test's oracle for Git was the module's own allowlist, which accepted mutating forms (R1). |
| P0-AC5 | PASS | Closed list of 17 actions, strict validation, comparison with the specification table. |
| P0-AC6 | FAIL | The repository was not pinned: dot segments passed through the path builder (R3); on Windows a batch file from the current directory could be started (R2). |
| P0-AC7 | PASS | Only the four statuses are emitted; write rights stay unverified; some statuses overstated what was read (R7, non-blocking). |
| P0-AC8 | FAIL | The plugin's own directory was only warned about, not refused (R4); see also R2. |
| P0-AC9 | PASS | 149 tests reproduced on Python 3.12, 3.13, 3.14 and 3.15rc2; the 3.11 grammar test is weaker than it sounds (R10). |

### Findings

| ID | Severity | Blocking | Where | Finding |
| --- | --- | --- | --- | --- |
| R1 | major | yes | `gvidanto/gitio.py` | The read-only list checked the subcommand only: `symbolic-ref HEAD <ref>` moves `HEAD`, `log --output=<file>` writes a file, `ls-remote --upload-pack=<cmd>` runs a command. A doctor that moved `HEAD` passed the suite. |
| R2 | major | yes | `gvidanto/proc.py` | On Windows the program lookup searched the current directory first, so `gh.cmd`, `git.bat` or `claude.cmd` in a project could run instead of the real tool. |
| R3 | major | yes | `gvidanto/ghapi.py` | `RepoRef.api()` accepted `.` and `..` segments; `--target ../../…` made `doctor` report another repository's branch as this project's target. |
| R4 | minor | yes | `gvidanto/doctor.py` | Running on the plugin's own directory without `--allow-self` produced a non-blocking `FAIL`, exit code 0, and all reads were still performed. |
| R5 | minor | no | `gvidanto/ghapi.py` | A remote URL with a bad port or host raised `ValueError`: internal error, no report. |
| R6 | minor | no | `gvidanto/doctor.py` | A target without a usable identifier discarded the whole report at the last check. |
| R7 | minor | no | `gvidanto/doctor.py` | Statuses that overstate: `github.deploy` was `PASS` when both reads were refused; "no hosted build" was stated without the unverified mark; a rate limit or server error produced `FAIL`. |
| R8 | minor | no | `gvidanto/proc.py` | A timeout did not bound the wait when a helper process kept the pipes open. |
| R9 | minor | no | `tests/test_cli.py` | Two launcher tests needed a real GitHub CLI on the machine. |
| R10 | minor | no | `tests/` | 12 of 34 hand-made mutants survived (transport check never asserted, pull-request query, SHA used for checks, 3xx, quota header, rename handling, nested paths, child environment); the 3.11 grammar test accepts 3.12-only f-strings. |
| R11 | minor | no | `gvidanto/ghapi.py` | `GitHubReader.request()` dropped `query`; the transport accepted `graphql`, an absolute URL and `{owner}` placeholders. |
| R12 | minor | no | `gvidanto/doctor.py` | An explicitly empty `--repo ""` silently fell back to the current directory. |

### Not verified by the reviewer

The live `--plugin-dir` session (nested sessions were not allowed); Python 3.11 itself; macOS, Linux and a cloud session.
