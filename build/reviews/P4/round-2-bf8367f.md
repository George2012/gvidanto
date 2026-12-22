## Independent review, round 2

Fresh context, read-only, Opus. Head reviewed: `bf8367f`.

**Verdict: PASS.** No blocker, no major finding. Reviewer's runs at the head: full suite on 3.12 with UTF-8 variables unset, 1549 OK; `acceptance --fast` 4/4 with no network attempt; `package` twice, identical, SHA-256 `d37ea11d…0024`, 59 files; `claude plugin validate .` passed with the two expected warnings.

Round-1 findings: F1, F2, F3, F5, F8, F9, F10, F11 settled; F4 partly (new F1); F6 mostly (N1); F7 documentation settled, R-WAIT-8 only named (new F3).

Criteria: P4-AC1, AC2, AC3, AC5, AC6, AC7, AC8 met; AC4 (F2, F3) and AC9 (F1) with gaps.

| ID | Severity | File | Finding | Suggestion |
|---|---|---|---|---|
| F1 | minor | gvidanto/engine.py:3489 | A decision in the expert report that ends a dispute (second inconclusive report) is not added to the dispute's decided list, so an owner `fix` asks the Implementer to fix a finding that expert rejected (against D-073). Reproduced. | Record the report's decided results before the `twice` check; OwnerAnswerTest case. |
| F2 | minor | gvidanto/workspace.py:642 | The tracked-run-directory guard (D-086) fails open: when `git ls-files` fails it returns [] and a committed `.gvidanto/` is read. Reproduced with a corrupted index (`status` read the committed run). | Fail closed with STATE_TRACKED / NOT_CONTINUED naming the Git error; test. |
| F3 | minor | templates/scheduled-task.md:85 | R-WAIT-8 (agreed wake-ups recorded at start) is only advice and a named gap, while STATUS marks P4-AC4 Done. | Record agreed wake-ups, or mark P4-AC4 done with a gap. |
| N1 | note | gvidanto/proc.py:117 | `ls-remote` without a name, `remote update`, `--all`, insteadOf-rewritten paths are blocked by Git but not recorded by the guard. | Default ls-remote to origin, cover `remote update`, or list the forms in D-079. |
| N2 | note | gvidanto/fallback.py:143 | `install-fallback` copies from disk, so untracked or ignored files of a clone are installed. | Take files from HEAD as `package` does. |
| N3 | note | README.md:35 | The packaged README links documents the package does not contain; no fallback skill was run through a live session. | Absolute links; run `/gvidanto-status` from the fallback once or mark NOT_RUN. |
