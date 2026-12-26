# P8 review, round 3

Head `b3c53bc`, pull request #13. A new read-only reviewer with the findings of rounds 1 and 2.

**Verdict: PASS** (no blocker, no major; 3 minor, 2 notes). S1, S2 and S3 of round 2 are fixed. The second look of
the gate runs at most once per evaluation, is a complete check on fresh reads, and merged nothing in any probe where
the facts changed during its pause (a moved head, a failed check, a pause by another session, a failed read).

| ID | Severity | Where | Finding | Answer |
| --- | --- | --- | --- | --- |
| T1 | minor | `gvidanto/engine.py` `_wait_kind` | With a required check and a required approval on the same branch, an outage of the check results turns the wait for checks into a wait for a review, and the wait for checks starts anew when the service answers. Fails closed; the run still waits. | Follow-up pull request. |
| T2 | minor | `gvidanto/engine.py` `_merge_check` | The time GitHub names to stay away is not shown when a rate limit comes beside "blocked". | Follow-up pull request. |
| T3 | minor | `gvidanto/engine.py` `_merge_check` | The one more look is not taken when a missing right to merge stands beside a lone "blocked", so a pull request that became ready is reported as refused, not as ready and lacking the right. An owner stop either way. | Follow-up pull request. |
| T4 | note | `gvidanto/engine.py` | The new constant sits between another constant and its comment. | Follow-up pull request. |
| T5 | note | `gvidanto/engine.py`, D-048 | With a check that starts again between the two looks, one evaluation can wait about twice the limit plus ten seconds, still below the lease. | Follow-up pull request: said in D-103, or the second look gets the remaining time. |

The reviewer did not run the full suites, Linux or GitHub itself; whether ten seconds is enough for GitHub to clear
"blocked" is not verified.
