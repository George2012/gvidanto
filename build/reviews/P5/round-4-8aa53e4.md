# P5 review, round 4

Head `8aa53e4b6240909eb0a6eb2df3bff74fd27cc453`, base `ae42d3828efad55ae2d247b1f704dc0f9c5a26e1`, pull request #8. A new read-only reviewer each round.

**Verdict: CHANGES_REQUESTED** (2 minor (documents), 4 notes; expert review of the guard's whole design).

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| F1 | minor | D-079 | An option value given as a separate argument hides the implicit `origin` (since P4); not in the list of what is left to `GIT_ALLOW_PROTOCOL=file`. |
| F2 | minor | `docs/STATUS.md` | The known-gaps bullet on the guard was not updated in P5. |
| N3-N6 | note | `proc.py`, tests | Line splitting at U+2028; `ls-remote --get-url --`; refspecs named like a network remote; Git before 2.32 in tests. |
| Design | note | guard | Sound as a best-effort check backed by `GIT_ALLOW_PROTOCOL=file`; stop extending the emulation of Git and state a catch-all in D-079. |

All findings were answered in the same pull request and checked by a new reviewer on the new head.
