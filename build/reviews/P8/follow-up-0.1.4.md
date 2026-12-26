# P8 follow-up (0.1.4, D-104): reviews

Branch `phase-8/follow-up` on top of `b3c53bc`. Each round was a read-only reviewer working from an export of
the exact head and its diff; none ran the full suites, Linux or GitHub itself. Rounds 1 to 3 were new reviewers;
round 5 was the reviewer of round 4 checking the answers to its own findings; round 6 read only the change after round 5.

| Round | Head | Verdict | Findings | Answer |
| --- | --- | --- | --- | --- |
| 1 | `1d66505` | PASS | 4 minor, 2 notes: a wait was kept on any outage, not only while its own fact was unread; the stop that keeps a wait did not name the time GitHub asks for, and a kept wait did not end at its deadline; unreadable rules ended a wait for a required check that had not reported; the one more look was not taken beside a missing consent; the version skill pointed to the guide by a path the fallback copy does not have. | Fixed in `fe52634`, with regressions. |
| 2 | `fe52634` | PASS | 5 minor (N1 to N5): the pull request was not among the facts a wait is about; a wait whose fact was read and names nothing was carried on past its reason; unreadable rules ended a wait in a repository without workflows; the time GitHub names was kept only for the results of the head commit; the wait for the checks of the target did not end at its deadline while GitHub did not answer. | Fixed in `aedd91c`, with regressions. |
| 3 | `aedd91c` | PASS | 3 minor, 2 notes: an expired wait after a merge was kept when the pull request, the merge commit or the target could not be read; a limit that names only its reset lost its time in the gate; the time was dropped from a stop that is itself a wait; the guide did not name the pull request among what a wait is about; no test for silence beside unreadable signs of automation. | Fixed in `4b005d6`, with regressions. |
| 4 | `4b005d6` | PASS | 2 minor, 4 notes: the stop after a merge did not name the time when the read of the pull request was refused with one, and three sentences said "every reader"; the regression for the expired wait after a merge covered one of three unread facts. | Fixed in `0ae6c7f`. Notes left as they are: the reset of a primary window may be named for a secondary limit; a results read can name "0 s"; definite stops after a merge leave an expired wait in place. |
| 5 | `0ae6c7f` | PASS | None. Four single-line mutations each failed exactly the matching subtest. | No change asked for. The first full suites on this head then failed one test on Python 3.12, 3.13 and 3.14 (1811 tests, 1 failure, 4 skipped each): the source rule of the package refuses the name of an owner in a skill, and the version skill carried a link to the guide with it (added in `fe52634`). No review round had run the suite. Fixed in `72a5a11`. |
| 6 | `72a5a11` | PASS | None; 2 notes: reading the README of the copy may ask for permission where the plugin lies outside the project (only when the user asks how to update); the README still names the doctor as the way to check a version after an update. | Head for the pull request. The notes are left as they are. |

Seen in the live run of 0.1.3 and fixed on this branch (`fe52634`): `start` that finds a run on the service branch
left its copy untracked and not ignored.

Merged 2026-12-26 as pull request #14, a fast-forward of the reviewed head `72a5a11` (D-019). The whole suite passed
on that commit on Python 3.12.10, 3.13.12, 3.14.3 and 3.15.0rc2 (1811 tests, 4 skipped) before the merge; the merged
commit is the tested commit. Linux and a live `/gvidanto:version` are open.
