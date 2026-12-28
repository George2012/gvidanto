"""Keeping the lease of a run while the module itself works for long. A part of the engine.

:class:`Holding` is mixed into :class:`gvidanto.engine.Engine`. A module
action holds a changed copy of the state and saves it once, at its end. The
agreed checks of a phase and a wait for remote results can take longer than
the lease lasts, so the lease alone is saved in between: on top of the
revision the work began at, by the one thread that works. When the stored run
is not that revision any more (a pause, a usage limit, another manager, a
closed run), the work stops there and nothing of it is saved.
"""

from __future__ import annotations

import contextlib
import copy
from typing import Any, Callable, Iterator

from gvidanto import actions, proc
from gvidanto import lease as leases
from gvidanto.clock import seconds_between
from gvidanto.errors import StoreConflict
from gvidanto.recovery import record_hold


class Holding:
    """What :class:`gvidanto.engine.Engine` does to keep its lease (see the module text).

    The engine supplies the rest: ``store``, ``clock``, ``owner``,
    ``lease_seconds``, ``next_action`` and ``_sleep``.
    """

    #: The lease as the run that is worked on was read, set where a module action or a result is taken up.
    _stored_lease: dict[str, Any] | None = None
    #: The beat of the work under way, for the pauses between two programs.
    _beat: Callable[[], None] | None = None

    @contextlib.contextmanager
    def _held(self, state: dict[str, Any]) -> Iterator[None]:
        """Keep the lease while the block works on ``state``, the changed copy of the run as it is saved.

        The programs the block starts and the pauses of ``_awake`` give the
        beat (:func:`gvidanto.proc.heartbeat`); no second thread writes. The
        block must not use the store itself: a beat inside a save would wait
        for the lock that save holds.
        """
        # What is on record counts, not the lease in ``state``, which may be taken and not saved yet.
        saved = {"lease": copy.deepcopy(self._stored_lease)}

        def beat() -> None:
            self._renew(state, saved)

        self._beat = beat
        try:
            with proc.heartbeat(beat):
                yield
        finally:
            self._beat = None

    def _awake(self, seconds: float) -> None:
        """Sleep, as every wait for remote results does, and keep the lease of the work under way."""
        self._sleep(seconds)
        if self._beat is not None:
            self._beat()

    def _renew(self, state: dict[str, Any], saved: dict[str, Any]) -> None:
        """Save the lease alone when less than half of it is left; ``state`` follows to the new revision.

        :class:`StoreConflict` when the stored run moved since the work
        began, and :class:`LeaseHeld` when another manager holds it: the
        caller stops, and what it computed is not saved.
        """
        now = self.clock()
        held = {"lease": saved["lease"]}
        if (
            leases.status(held, self.owner, now) == leases.MINE
            and seconds_between(now, saved["lease"]["expires_at"]) >= self.lease_seconds / 2
        ):
            return
        fresh = self.store.load(state["project_id"])
        if fresh["revision"] != state["revision"] or self.store.active_project() != state["project_id"]:
            raise StoreConflict(
                "the run changed while the module worked on it; the work is not recorded and is done again on the "
                "run as it is now",
                detail={"stored": fresh["revision"], "expected": state["revision"]},
            )
        new = copy.deepcopy(fresh)
        leases.acquire(new, self.owner, now, seconds=self.lease_seconds)
        if actions.spec_for(self.next_action(new, ignore_pause=True).name).actor == actions.ACTOR_AGENT:
            record_hold(new, fresh)  # the result that is being taken is still the one of its action
        self.store.save(new, expected_revision=fresh["revision"])
        saved["lease"] = copy.deepcopy(new["lease"])
        for key in ("revision", "updated_at", "views"):
            state[key] = copy.deepcopy(new[key])
        state["lease"] = copy.deepcopy(new["lease"])


__all__ = ["Holding"]
