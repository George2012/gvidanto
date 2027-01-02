"""The lease of a run while the module works and sends: keeping it, and doing nothing without it. A part of the engine.

:class:`Holding` is mixed into :class:`gvidanto.engine.Engine`. A module
action holds a changed copy of the state and saves it once, at its end. The
agreed checks of a phase and a wait for remote results can take longer than
the lease lasts, so the lease alone is saved in between: on top of the
revision the work began at, by the one thread that works. When the stored run
is not that revision any more (a pause, a usage limit, another manager, a
closed run), the work stops there and nothing of it is saved.

A session that lost the run writes nothing beside the state either
(:meth:`Holding._fence`), changes no work tree without a lease on record
(:meth:`Holding._claimed`), sends nothing the lease does not outlast, and
nothing while an earlier attempt may still take effect (D-184).
"""

from __future__ import annotations

import contextlib
import copy
from pathlib import Path
from typing import Any, Callable, Iterator

from gvidanto import actions, guide, journal, outbound, proc
from gvidanto import lease as leases
from gvidanto.blocks import _block
from gvidanto.clock import seconds_between
from gvidanto.errors import GitHubError, GvidantoError, LeaseHeld, StoreConflict, WorkHalted, WorkStopped
from gvidanto.recovery import held_from, record_hold


class Holding:
    """What :class:`gvidanto.engine.Engine` does to keep its lease (see the module text).

    The engine supplies the rest: ``store``, ``clock``, ``owner``,
    ``lease_seconds``, ``next_action`` and ``_sleep``.
    """

    #: The lease as the run that is worked on was read, set where a module action or a result is taken up.
    _stored_lease: dict[str, Any] | None = None
    #: The journal entry of the lease this command took, until the save that stores both.
    _lease_event: dict[str, Any] | None = None
    #: The leases, as owner and generation, that a save in the middle of a command stored with their entry.
    _entered: tuple[tuple[str, int], ...] = ()
    #: The beat of the work under way, for the pauses between two programs.
    _beat: Callable[[], None] | None = None
    #: What this command sent, by the key of the write, in words; the attempts it began; what it was handed.
    _outgoing: dict[str, str] = {}
    _attempts: tuple[str, ...] = ()
    #: What became of the requests that left: the time their program ended, or ``None`` when GitHub refused them.
    _ends: dict[str, str | None] = {}
    #: Whether this command counted a merge request of its own (:meth:`_count_request`).
    _request_counted = False
    _handed: str | None = None
    #: The save the caller was told about already.
    _told: tuple[str, int] | None = None

    # -- writes beside the state ------------------------------------------------------

    def _fence(self, state: dict[str, Any]) -> leases.Fence:
        """What every write beside the state is compared with, inside the lock of the store."""
        return leases.fence(state, self.owner)

    def _journal(self, state: dict[str, Any], event: dict[str, Any], *, holding: bool = False) -> bool:
        """Add an entry about what this session did, unless the run went on without it; whether it was written.

        A pause or another record in between leaves the lease where it is:
        the entry is then written on top of it. Another manager's run gets none.
        With ``holding`` neither does a run whose lease this session gave up,
        lost to a limit the owner recorded, or let end: that is judged inside
        the lock of the store at every try, never on what was read before it.
        A store that stays busy is a :class:`StoreConflict`: no entry is lost without a word.
        """
        for left in (2, 1, 0):
            try:
                self.store.append_event(state["project_id"], event, held=self._fence(state), holding=holding)
                return True
            except LeaseHeld:
                return False
            except StoreConflict:
                fresh = self.store.load(state["project_id"])
                if leases.generation(fresh) != leases.generation(state):
                    return False
                if fresh["revision"] == state["revision"] or not left:
                    raise
                state = fresh
        return False

    def _on_record(self, state: dict[str, Any], now: str) -> bool:
        """Whether this manager holds the lease of the stored ``state`` for at least half of its time."""
        return leases.status(state, self.owner, now) == leases.MINE and (
            seconds_between(now, state["lease"]["expires_at"]) >= self.lease_seconds / 2)

    def _claimed(self, state: dict[str, Any], now: str) -> dict[str, Any]:
        """The run with the lease of this manager on record, before its checkout is changed for it.

        Two sessions that go on at once both see a free lease. One of them
        saves, and the other one is refused here, with nothing done.
        """
        if self._on_record(state, now):
            return state
        taken = copy.deepcopy(state)
        events = self._take_lease(taken, now)
        if actions.spec_for(self.next_action(taken, ignore_pause=True).name).actor == actions.ACTOR_AGENT:
            record_hold(taken, state)  # the result of the agent that is out is still taken once
        self.store.save(taken, expected_revision=state["revision"], events=events)
        if events:
            # The lease is on record with its entry, which names the end this save stores. A command that took
            # the same lease in memory before holds an entry of it as well: that one is not written (D-191).
            self._entered = (*self._entered, (taken["lease"]["owner"], taken["lease"]["generation"]))
            self._lease_event = None
        return taken

    def _unrecorded(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """``events`` for the save at the end of a command, without the entry of a lease that is on record with one.

        A lease is taken once, whatever number of saves a command makes: the
        save that first stores it with an entry is the one that says so.
        """
        return [item for item in events if item.get("event") != "lease_taken"
                or (item.get("owner"), item.get("generation")) not in self._entered]

    def _as_stored(self, state: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
        """The run as it is stored, for a result whose handler saved the lease and then refused the result.

        ``state`` is what the command read and ``new`` the changed copy, which
        follows every save of its own. Anything else than that very save
        leaves ``state``: a run that moved otherwise is judged where the
        refusal is written.
        """
        if new["revision"] == state["revision"]:
            return state
        with contextlib.suppress(GvidantoError, OSError):
            stored = self.store.load(state["project_id"])
            if stored["revision"] == new["revision"]:
                return stored
        return state

    def _claim(self, state: dict[str, Any]) -> None:
        """The same in the middle of a handler: ``state`` is its changed copy and follows the save of the lease."""
        now = self.clock()
        if self._on_record({"lease": self._stored_lease}, now):
            return
        fresh = self.store.load(state["project_id"])
        leases.pass_fence(fresh, self._fence(state), now)
        self._follow(state, {}, self._claimed(fresh, now))

    # -- external writes ---------------------------------------------------------------

    def _sending_dir(self, state: dict[str, Any]) -> Path:
        return Path(self.store.run_dir(state["project_id"]) / "sending")

    def _begin_attempt(self, state: dict[str, Any], intent: dict[str, Any], kind: str, now: str) -> dict[str, Any]:
        """The intent of a write with the name of this attempt and the time by which its request has ended.

        The lease is renewed with it, so that it lasts for the request.
        """
        leases.acquire(state, self.owner, now, seconds=max(self.lease_seconds, outbound.SEND_SECONDS[kind] * 2))
        known = [str(item["intent"].get("sender")) for item in state["operations"]]
        token = outbound.begin(self._sending_dir(state), known)
        self._attempts = (*self._attempts, token)
        return {**intent, "sender": token, "until": state["lease"]["expires_at"]}

    def _outlasts(self, state: dict[str, Any], kind: str) -> bool:
        """Whether the lease, as it is on record, lasts for a request of this kind from now on."""
        return seconds_between(self.clock(), state["lease"]["expires_at"]) >= outbound.SEND_SECONDS[kind]

    def _lengthen(self, state: dict[str, Any], key: str) -> None:
        """Save the lease once more, for the request that follows: the reads before it took their time."""
        entry = journal.find(state, key)
        now = self.clock()
        leases.acquire(state, self.owner, now, seconds=max(self.lease_seconds, outbound.SEND_SECONDS[entry["kind"]] * 2))
        entry["intent"] = {**entry["intent"], "until": state["lease"]["expires_at"]}
        self.store.save(state, expected_revision=state["revision"])

    @contextlib.contextmanager
    def _request(self, state: dict[str, Any], key: str, what: str) -> Iterator[Callable[[str], None]]:
        """Around the one request of the write ``key``: noted before it leaves and after its program ended.

        The block says with the function it gets what was answered. The
        clock is asked once more: nothing leaves that the lease does not
        outlast.
        """
        from gvidanto.engine import _NotSent

        entry = journal.find(state, key)
        if not self._outlasts(state, entry["kind"]):
            raise _NotSent("the lock of the run ends before the request would", key)
        place, token = self._sending_dir(state), entry["intent"]["sender"]
        outbound.sending(place, token)
        self._ends = {**self._ends, token: ""}  # it leaves now, and has no end yet
        self._outgoing = {**self._outgoing, key: f"{what} was sent, and no answer to it was read"}

        def said(answer: str) -> None:
            self._outgoing = {**self._outgoing, key: f"{what} was sent, and {answer}"}

        definite = False
        try:
            yield said
        except GitHubError as error:
            definite = error.status is not None and 400 <= error.status < 500
            raise
        finally:
            now = self.clock()
            self._ends = {**self._ends, token: None if definite else now}
            if definite:
                outbound.refused(place, token)
            else:
                outbound.ended(place, token, now)

    def _settle_attempts(self, state: dict[str, Any], why: str = "the command ended before the request") -> list[str]:
        """Say in ``state`` what this command knows about the attempts it began and gave no result; their keys.

        An attempt whose request never left, or was refused for good, did not
        happen. One whose program ended without an answer is unknown, and its
        time is over soon. Only this command can know either: its notes stay
        in this checkout, and the run may go on somewhere else.
        """
        settled = []
        for entry in journal.open_operations(state):
            token = entry["intent"].get("sender")
            if token not in self._attempts or entry["status"] != journal.INTENDED or self._ends.get(token) == "":
                continue
            ended = self._ends.get(token)
            if ended is not None:
                journal.lose(state, entry["key"], error="it was sent, and its result was not stored", now=ended)
            else:
                journal.fail(state, entry["key"], now=self.clock(),
                             error="GitHub refused it" if token in self._ends else f"not sent: {why}")
                if entry["kind"] == "merge" and self._request_counted:
                    self._uncount_request(state)
            settled.append(entry["key"])
        return settled

    def _record_attempts(self, state: dict[str, Any], why: str) -> None:
        """Store that, after an action that failed or was stopped, on the run as it is now.

        A pause in between leaves the run to this session, and the record is
        made on top of it. A run another manager took is left alone. What
        cannot be saved stays an open intent, which is judged by its time.
        """
        if not self._attempts:
            return
        project_id = state["project_id"]
        for _ in range(3):
            try:
                stored = self.store.load(project_id)
                now = self.clock()
                if leases.status(stored, self.owner, now) == leases.OTHER or self.store.active_project() != project_id or (
                    leases.generation(stored) > leases.generation(state)
                ):
                    return
                fresh = copy.deepcopy(stored)
                settled = self._settle_attempts(fresh, why)
                if not settled:
                    return
                if held_from(stored) is not None or stored["pause_requested"] or stored["limit"] is not None:
                    record_hold(fresh, stored)
                self.store.save(fresh, expected_revision=stored["revision"],
                                events=[{"event": "write_settled", "operations": settled}])
                return
            except StoreConflict:
                continue
            except (GvidantoError, OSError):
                return

    def _still_out(self, state: dict[str, Any], key: str) -> outbound.Out | None:
        """Why an earlier attempt of the write ``key`` may still take effect, after a short wait where time ends it."""
        entry = journal.find(state, key)
        for _ in range(2):
            now = self.clock()
            found = outbound.still_out(self._sending_dir(state), entry, now)
            if found is None or found.until is None:
                return found
            left = seconds_between(now, found.until)
            if not 0 < left <= min(self.wait_limit, outbound.SETTLE_SECONDS):
                return found
            self._sleep(left)
        return found

    def _in_flight(self, state: dict[str, Any], key: str, what: str, out: outbound.Out, now: str) -> dict[str, Any]:
        """The stop for a write that may still be on its way: nothing of the kind is sent beside it."""
        detail = f"{what}: {out.why}"
        if out.until is not None:
            detail += f"; it may be on its way until {out.until}"
        advice = ""
        if out.ask:
            entry = journal.find(state, key)
            entry["intent"] = {**entry["intent"], "asked": True}
            advice = ("Look whether the session that ran it (another computer or container) still runs, and end it. "
                      "Then resume once more: that says it is over, and the run goes on from what GitHub shows then.")
        return _block(state, "write_in_flight", now=now, detail=detail, recheck=True, advice=advice)

    @staticmethod
    def _owner_judged(state: dict[str, Any]) -> None:
        """The owner resumes after a stop that asked about an attempt nobody here can ask: it counts as over."""
        for entry in journal.open_operations(state):
            if entry["intent"].get("asked"):
                entry["intent"] = {**entry["intent"], "released": True}

    # -- the answer of a command whose run went on without it ----------------------------

    def _what_stands(self, error: BaseException) -> Any:
        """The answer when this command did something and was then refused; ``None`` when it did nothing.

        What was saved counts and what was sent was sent, whoever holds the
        run now. "Nothing was changed" would be false, and the Manager would
        hand the same result in again.
        """
        from gvidanto.engine import Result, _EMPTY_SUMMARY, _summary

        recorded = getattr(self.store, "recorded", None)
        if recorded == self._told and not self._outgoing:
            return None
        lines, inputs = [], {}
        if recorded is not None and recorded != self._told:
            what = f"{self._handed} and what followed from it" if self._handed else "what this command did"
            lines.append(f"Recorded: {what}, up to revision {recorded[1]} of the run {recorded[0]!r}. It counts; do not "
                         "hand it in again.")
            inputs["recorded_revision"] = recorded[1]
        if self._outgoing:
            lines += [f"Sent by this session: {line}." for line in self._outgoing.values()]
            inputs["sent"] = list(self._outgoing.values())
        detail = getattr(error, "detail", None) or {}
        held = isinstance(error, LeaseHeld)
        if held:
            lines.append(
                f"Another session ({detail.get('owner')}) holds the run now, until {detail.get('expires_at')}. This one "
                "does nothing more. What was sent and is not recorded yet is read on GitHub by the session that holds "
                "the run, and recorded there."
            )
        else:
            lines.append("Another writer was at the records of the run then, so this command ended here. Ask for the "
                         "next step again; it goes on from what is recorded.")
        try:
            state = self.store.load(self._active())
            summary = _summary(state, self.clock())
        except (GvidantoError, OSError):
            state, summary = None, dict(_EMPTY_SUMMARY)
        self._told, self._outgoing = recorded, {}
        action = actions.make_action(
            "NONE", "what this command did stands, and " + ("another session holds the run" if held else
                                                            "another writer came in between"),
            phase_id=state["execution"]["current"] if state is not None else None,
            expected_revision=state["revision"] if state is not None else None, inputs=inputs,
        )
        return Result(action, actions.ACTOR_NONE, None, guide.for_recorded(held), "\n".join(lines) + "\n", summary)

    # -- the lease during long work -------------------------------------------------------

    @contextlib.contextmanager
    def _held(self, state: dict[str, Any]) -> Iterator[None]:
        """Keep the lease while the block works on ``state``, the changed copy of the run as it is saved.

        The programs the block starts and the pauses of ``_awake`` give the
        beat (:func:`gvidanto.proc.heartbeat`); no second thread writes. The
        block must not use the store itself: a beat inside a save would wait
        for the lock that save holds.
        """
        # What is on record counts, not the lease in ``state``, which may be taken and not saved yet.
        saved: dict[str, Any] = {"lease": copy.deepcopy(self._stored_lease), "tried": None}

        def beat() -> None:
            self._renew(state, saved)

        self._beat = beat
        try:
            with proc.heartbeat(beat):
                yield
        finally:
            self._beat = None
        if saved["tried"] is not None:
            # The last save of the lease was not confirmed and no beat came after it. When it arrived, the
            # result is saved on top of it; when that cannot be read now, the save of the result finds out.
            with contextlib.suppress(GvidantoError, OSError):
                self._arrived(state, saved, self.store.load(state["project_id"]))

    def _awake(self, seconds: float) -> None:
        """Sleep, as every wait for remote results does, and keep the lease of the work under way."""
        self._sleep(seconds)
        if self._beat is not None:
            self._beat()

    def _renew(self, state: dict[str, Any], saved: dict[str, Any]) -> None:
        """Save the lease alone when less than half of it is left; ``state`` follows to the new revision.

        :class:`WorkHalted`, with :class:`WorkStopped` when the stored run
        moved since the work began and with :class:`LeaseHeld` when another
        manager holds it: the engine stops, and what it computed is not
        saved. A store that cannot be
        read or written now (a remote that does not answer, a busy lock)
        says neither: the lease is not renewed yet, and the next beat tries
        again for as long as it is in force. When the lease ends meanwhile,
        the last error of the store is carried to the engine the same way:
        on its own it would be taken for one of the program that is running.
        """
        now = self.clock()
        held = {"lease": saved["lease"]}
        if (
            leases.status(held, self.owner, now) == leases.MINE
            and seconds_between(now, saved["lease"]["expires_at"]) >= self.lease_seconds / 2
        ):
            return
        try:
            self._save_lease(state, saved, now)
        except (WorkStopped, LeaseHeld) as error:
            raise WorkHalted(error) from error
        except (GvidantoError, OSError) as error:
            # The lease on record decides; one that was taken for this work and is not on record yet, as it was taken.
            on_record = saved["lease"] or {}
            last = on_record if on_record.get("generation") == leases.generation(state) else state["lease"]
            if leases.status({"lease": last}, self.owner, self.clock()) != leases.MINE:
                # Going on would record nothing and doing the work again would end here again.
                raise WorkHalted(error) from error

    def _save_lease(self, state: dict[str, Any], saved: dict[str, Any], now: str) -> None:
        fresh = self.store.load(state["project_id"])
        if self._arrived(state, saved, fresh):
            return
        if fresh["revision"] != state["revision"] or self.store.active_project() != state["project_id"]:
            raise WorkStopped(
                "the run changed while the module worked on it; the work is not recorded and is done again on the "
                "run as it is now",
                detail={"stored": fresh["revision"], "expected": state["revision"]},
            )
        new = copy.deepcopy(fresh)
        leases.acquire(new, self.owner, now, seconds=self.lease_seconds)
        if actions.spec_for(self.next_action(new, ignore_pause=True).name).actor == actions.ACTOR_AGENT:
            record_hold(new, fresh)  # the result that is being taken is still the one of its action
        saved["tried"] = copy.deepcopy(new)
        self.store.save(new, expected_revision=fresh["revision"])
        self._follow(state, saved, new)

    def _arrived(self, state: dict[str, Any], saved: dict[str, Any], fresh: dict[str, Any]) -> bool:
        """Whether ``fresh`` is the save of the lease whose answer was lost; ``state`` then follows it."""
        if saved["tried"] is None or fresh["revision"] != state["revision"] + 1 or (
            _content(fresh) != _content(saved["tried"])
        ):
            return False
        self._follow(state, saved, fresh)
        return True

    def _follow(self, state: dict[str, Any], saved: dict[str, Any], new: dict[str, Any]) -> None:
        saved.update(lease=copy.deepcopy(new["lease"]), tried=None)
        self._stored_lease = copy.deepcopy(new["lease"])  # for the next block of the same work
        for key in ("revision", "updated_at", "views", "views_before"):
            state[key] = copy.deepcopy(new[key])
        state["lease"] = copy.deepcopy(new["lease"])


def _content(state: dict[str, Any]) -> dict[str, Any]:
    """A state without what the store sets with a save."""
    return {key: value for key, value in state.items() if key not in ("revision", "updated_at", "views", "views_before")}


__all__ = ["Holding"]
