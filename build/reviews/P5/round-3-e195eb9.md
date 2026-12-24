# P5 review, round 3

Head `e195eb916fed7a5cdc4a47496e3341eb29e3b62b`, base `ae42d3828efad55ae2d247b1f704dc0f9c5a26e1`, pull request #8. A new read-only reviewer each round.

**Verdict: CHANGES_REQUESTED** (1 minor, 4 notes).

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| F1 | minor | `gvidanto/proc.py` | Outside a repository `git remote` fails, so remotes of `-c` and the user's configuration reached by `ls-remote` and `archive --remote` were not recorded (a regression since round 2 only). |
| N2-N5 | note | `proc.py`, tests, STATUS | Leading spaces in names; Git before 2.31; tests reading the developer's configuration; tense of P5-AC5. |

All findings were answered in the same pull request and checked by a new reviewer on the new head.
