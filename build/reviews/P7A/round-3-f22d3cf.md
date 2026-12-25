# P7A review, round 3

Head `f22d3cf657b275d66611d69794256ddfcf92e258`, pull request #11. A new read-only reviewer.

**Verdict: PASS** (4 minor, 3 notes; no blocker, no major). Six of the seven findings of round 2 are fully fixed;
the fourth is fixed for the push and stated too widely for the merge (F1 below).

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| F1 | minor, may follow | `docs/GUIDE.md` ("What a cloud session cannot read") | "Stops before its next push or merge, and the stop asks for a new run with that right" holds for the push only: a merge refused for the missing right `deploy` ends in the gate's stop, whose text asks to fix the reasons and resume. |
| F2 | minor, may follow | `gvidanto/gate.py`, `gvidanto/observe.py` | A merge refused because of GitHub Pages does not name Pages; the journalled gate record holds the automation but not the repository's Pages flag, and the text for a person leaves it out. |
| F3 | minor, may follow | `tests/test_engine.py` | Since the fixture records `origin/HEAD`, the two tests of a target that was not fetched no longer pass through the question to the remote; the combination "one branch and no `origin/HEAD`" is checked by hand only. |
| F4 | minor, may follow | `gvidanto/engine.py` (`_publishing_rights`), tests | No test fails if Pages stops being a reason to ask for the right `deploy`. |
| F5 | note | `gvidanto/gate.py` | With one sign read and the lists unreadable, the gate does not name what could not be read. |
| F6 | note | `docs/GUIDE.md` | The list of signs that are asked about does not mention GitHub Pages. |
| F7 | note | `gvidanto/engine.py` | Pages is checked for a service branch only when a run starts; a run started by 0.1.0 keeps its branch. No worse than the other signs. |

The verdict is `PASS` for the exact head. The reviewer ran the affected test files on exports of the commit, followed
the fetch advice in a real clone of a single branch without `origin/HEAD` (refused, refused again after a plain
fetch, started after the two commands), logged every question to a remote during the tests (all to directories on
the machine), compared the consent each path needs with the base, and searched the added lines for private
information. F1 to F7 change no decision of the module for the worse and follow in the next pull request (P7).
