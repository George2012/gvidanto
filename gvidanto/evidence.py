"""What a phase has to show before it is reviewed: the part of the engine that decides which checks its files need.

:class:`Evidence` is mixed into :class:`gvidanto.engine.Engine`. The files
Git reports for the phase decide (:mod:`gvidanto.material`), not the type the
plan names: code and settings need a command the owner agreed to, or, where
the repository reports remote results, a successful one before the merge.
Other files are checked by the module and judged by the review. A phase with
several kinds needs all of it. An empty list of commands is never a success.
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path
from typing import Any

from gvidanto import material, proc, verify, workspace
from gvidanto.errors import GitHubError
from gvidanto.state import phase_plan
from gvidanto.textutil import quoted_names, redact


class Evidence:
    """What :class:`gvidanto.engine.Engine` does about the checks of a phase (see the module text)."""

    def _phase_checks(
        self, state: dict[str, Any], phase_id: str, sha: str
    ) -> tuple[verify.Verification, material.Change | None]:
        """The agreed commands and the module's own checks on ``sha``, as one verification.

        The kinds of the changed files come with it; ``None`` for a run that
        started before phases had them, whose checks stay as they were.
        The caller keeps the lease around it (:meth:`gvidanto.holding.Holding._held`):
        the commands and every file the module reads give the beat.
        """
        record = state["execution"]["phases"][phase_id]
        planned = phase_plan(state, phase_id)["checks"]
        agreed = [check for check in planned if check["argv"] in state["agreed_checks"]]
        workdir = self.store.run_dir(state["project_id"]) / "verify"
        ran = verify.run_checks(self.project, sha, agreed, agreed=state["agreed_checks"], workdir=workdir,
                                runner=self.runner, clock=self.clock)
        if not state["planning"]["evidence"]:
            return ran, None
        change = material.read_change(
            workspace.raw_changes(self.project, record["base_sha"], record["head_sha"], runner=self.runner)
        )
        own = self._module_checks(change, record["base_sha"], sha, workdir)
        if not own:
            return ran, change
        checks = [*ran.checks, *own]
        failed = [check["id"] for check in checks if check["exit_code"] != 0]
        status = verify.STATUS_FAIL if failed else verify.STATUS_PASS
        return verify.Verification(status, sha, checks, "failed check(s): " + ", ".join(failed) if failed else None), change

    def _module_checks(self, change: material.Change, base: str, sha: str, workdir: Path) -> list[dict[str, Any]]:
        """The results of :func:`gvidanto.material.run` in the form of every other check."""
        if not any(kind not in material.AUTOMATED for kind in change.kinds()):
            return []
        workdir.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix="material-", dir=workdir))
        started, begin = self.clock(), time.monotonic()
        try:
            tree = workspace.clean_checkout(self.project, sha, temporary / "tree", keep_git=False, runner=self.runner)
            before = workspace.clean_checkout(self.project, base, temporary / "base", keep_git=False, runner=self.runner)
            found = material.run(change, Path(tree), Path(before), proc.keep_alive)
        finally:
            workspace.remove_tree(temporary)
        records = []
        for item in found:
            faults = [redact(line) for line in item["faults"]]
            more = [f"and {len(faults) - material.SHOWN} more"] if len(faults) > material.SHOWN else []
            shown = [*faults[: material.SHOWN], *more, *item["notes"][: material.SHOWN]]
            records.append({
                "id": item["id"], "title": item["title"], "argv": item["argv"], "cwd": ".", "sha": sha,
                "exit_code": 1 if faults else 0, "timed_out": False, "error": None,
                "duration_s": round(time.monotonic() - begin, 3), "started_at": started, "tools": {},
                "counts": None,
                "excerpt": "\n".join([f"{item['count']} changed file(s), {len(faults)} fault(s)", *shown])[:4000],
            })
        return records

    def _unchecked_code(
        self, state: dict[str, Any], change: material.Change | None, verification: verify.Verification
    ) -> tuple[bool, str | None]:
        """Whether code of this change waits for a remote result, and why the phase stops because nothing checks it.

        Remote results count only where the run publishes to a repository
        that has workflows or requires a check; the gate then demands one that
        succeeded.
        """
        if change is None or not change.automated() or any(
            check["argv"][:1] != [material.MODULE_CHECK] for check in verification.checks
        ):
            return False, None
        files = quoted_names(change.automated())
        if state["repo"]["push"]:
            hub = self._hub(state)
            try:
                if hub.automation().workflows or hub.branch_rules(state["repo"]["target"]).required_checks:
                    return True, None
            except GitHubError as error:
                return False, f"changed files {files}; whether remote checks exist could not be read: {error.message}"
        return False, f"changed files {files}"


def awaits_remote(record: dict[str, Any]) -> bool:
    """Whether the newest verification left the code of the phase to the remote checks."""
    checked = record["verifications"][-1] if record["verifications"] else {}
    return bool(checked.get("remote_needed"))


__all__ = ["Evidence", "awaits_remote"]
