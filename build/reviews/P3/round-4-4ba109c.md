# P3 review round 4 at 4ba109c

**Verdict: PASS.** All criteria P3-AC1 to P3-AC11 met. The merge path is sound: at most one merge request per allowed gate decision on every traced path, including hidden merge settings (the owner's or plan's method is sent once; a 405 is recorded as failed and the phase returns to the gate). Round-3 findings: 6 of 7 settled, F7 partly (one labelling path). No round-1 or round-2 finding came back. Full suite on 3.12 / Windows: 1462 OK. Demo: `Result: OK` (two squash merges, 218 local commands). Sources parse with the 3.10 grammar. Hygiene: only a synthetic `C:\Temp` path in a test fixture; noreply author.

Remaining (carried to P4):
- F1 minor (engine.py ~2350): `_merge`'s own "already merged" path does not use `unconfirmed_methods`; a late merge from the run's own lost request, arriving between a new gate decision and the merge, is recorded as external with no method (labels only; nothing wrong is merged). Reproduced.
- F2 note: after a 405 with hidden settings, the `merge_refused` advice does not mention a merge by hand; each resume tries the same refused method once.
- F3 note: `_merge_method` ignores a linear-history rule the gate already reads (`merge` may be chosen and refused).
- F4 note: Reviewer-written `unverified` text (from P2) reaches the Manager unlabelled.
- F5 note: an upgraded P2 run parked at P2's "merging is not part of this version" stop keeps the old message until resume.

Not checked: 3.11 itself and the full suite on 3.13-3.15 (the reviewer ran 3.12 only; the author ran all four); POSIX/macOS; any live GitHub call (incl. hidden `allow_*_merge` and the linear-history refusal); live agents, a real limit or wake-up; upgrade of a real stored schema-2/3 run; agent prompt-injection resistance beyond labelling.
