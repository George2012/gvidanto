# P7A review, round 1

Head `7ff098c57488d6d093e04f65839e759070648f6b`, pull request #11. A new read-only reviewer.

**Verdict: PASS** (10 minor; no blocker, no major). The head was not merged: the findings were answered first.

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| F1 | minor | `gvidanto/engine.py` (`_target`), `docs/GUIDE.md` | When the remote did not answer, the target fell back to the branch that is checked out, without a word; the guide said "never the session's branch". |
| F2 | minor | `README.md`, `docs/GUIDE.md`, `docs/VERIFICATION.md`, `docs/CAPABILITIES.md` | Statements this phase made stale: "the plugin in a cloud session" as not run, "turn the plugin on" at claude.ai, an introduction of the verification report without its new section. |
| F3 | minor | `gvidanto/engine.py` (`BLOCKS`) | The explanation of the stop before a push said the repository has environments or deployments, also where they could only not be read. |
| F4 | minor | `gvidanto/survey.py` | The question about the right `deploy` did not say that the signs may be unreadable, nor that a refusal stops before the push. |
| F5 | minor | `gvidanto/doctor.py` | The limit `deploy.unknown` was named after any failed read, while a run accepts the unknown only after a refusal (HTTP 403). |
| F6 | minor | `gvidanto/engine.py` (`_target`) | "The target branch has no commit in this repository" gave no way on (fetch it, or name another branch). |
| F7 | minor | `gvidanto/ghapi.py` (`_checked_path`) | A comment still allowed a path that ends in a slash, and nothing refused one. |
| F8 | minor | `gvidanto/engine.py` (`_use_branch_store`) | A failed read of workflows and deployments was reported as "the rules of the branch could not be read". |
| F9 | minor | tests | No test for a remote that does not answer, for a default branch that was not fetched, for the option on the command line, or for a rate limit (HTTP 403) on the two lists. |
| F10 | minor | `docs/VERIFICATION.md` | "Everything in a cloud session was typed by the owner" also covered the scheduled sessions, which ran the fixed prompt alone. |

All ten were answered in `72a2777`, which also raises the version to 0.1.1 (D-093).
