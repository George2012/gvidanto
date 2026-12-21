# P2 review, round 1

- Pull request: [#3](https://github.com/George2012/gvidanto/pull/3)
- Base `9eec234684a99fd2d0c06d9dd6ec18c0363b3f41`, head `f3bc3fa1fa29163679a6215d4be939caa912bb77`
- Reviewer: an independent agent in a new context, read-only, on its own checkout of the head; no expected verdict.
- **Verdict: CHANGES_REQUESTED**: 4 major, 6 minor, 4 notes. Suite run by the reviewer: 1280 tests OK on 3.12.

| ID | Severity | Finding |
| --- | --- | --- |
| F1 | major | `store=branch` could not start on GitHub: a branch that does not exist yet was read as unreadable rules. |
| F2 | major | Push and pull request were made in a private repository with workflows without the right for paid resources. |
| F3 | major | The 15-minute lease lapsed during a long agent action; a second manager was shown the same action. |
| F4 | major | The service-branch store wrote files before it had checked the whole tree. |
| F5 | minor | The order to execute did not check the lease. |
| F6 | minor | The trust boundary of the service branch was not named. |
| F7 | minor | The store's push and fetch kept hooks and inherited Git settings. |
| F8 | minor | A capabilities row overstated the live evidence of the gate. |
| F9 | minor | `status` was not read-only with a service branch. |
| F10 | minor | A closed pull request of a lost attempt led to a second one. |
| F11-F14 | note | Status wording; a re-push without lookup; unquoted check names; status-only success and retry time. |

All were answered in `82724e0`; each fix has a test that fails on `f3bc3fa`.
