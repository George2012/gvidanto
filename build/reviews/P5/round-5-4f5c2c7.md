# P5 review, round 5

Head `4f5c2c7c5b27ce0195219ed3190ff9faa1db712d`, base `ae42d3828efad55ae2d247b1f704dc0f9c5a26e1`, pull request #8. A new read-only reviewer each round.

**Verdict: PASS** (3 notes).

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| N1 | note | `proc.py` | An address spelled like a remote name is resolved as that remote (a refusal in the safe direction). |
| N2 | note | tests | Tests that inject a user configuration need Git 2.32. |
| N3 | note | `proc.py` | A name made only of whitespace is not matched; covered by D-079's catch-all. |

The verdict is `PASS` for the exact head. The notes need no change: each case is covered by D-079's catch-all and `GIT_ALLOW_PROTOCOL=file`.
