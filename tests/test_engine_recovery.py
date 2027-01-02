"""The action engine and the models of a run: the policy, models passed over, usage limits and recovery.

The scenarios and their doubles are in ``_engine_support``. The settings of
a start come from ``FakeSettings`` there: the module that reads saved
preferences is not part of these tests.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Callable
from unittest import mock

from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    APP,
    BYE,
    FIXED_RULE,
    FakeSettings,
    MergeScenario,
    Scenario,
    before_schema_7,
    plan_payload,
    report,
    setUpModule,
    survey_payload,
    two_phase_plan,
    write,
)
from _support import ROOT, real_git

from gvidanto import engine as engine_module
from gvidanto import guide, models, render
from gvidanto import lease as leases_module
from gvidanto import recovery as recovery_module
from gvidanto.engine import Engine
from gvidanto.errors import (
    ActionMismatch,
    GvidantoError,
    LeaseHeld,
    NotContinued,
    StaleRevision,
    StateError,
    UsageError,
    ValidationError,
)

T5 = "2030-01-01T05:00:00Z"
HOUR = 3600
WAKE = "wake-up-session"
MODEL_KEYS = {"model", "model_fallbacks", "model_policy", "model_preferred", "model_report_args"}


class Runs(Scenario):
    """What the scenarios below share: wake-ups, limits and a look at what was issued."""

    settings = FakeSettings(FIXED_RULE)

    def wake(self, session: str = WAKE, **options: Any) -> Any:
        return self.note(self.engine(session=session, **options).continue_run())

    def refused_wake(self, *parts: str, session: str = WAKE, **options: Any) -> None:
        self.assert_refused(NotContinued, lambda: self.engine(session=session, **options).continue_run(), *parts)

    def limit(self, *args: Any, **options: Any) -> Any:
        return self.note(self.engine().limit(*args, **options))

    def names(self, name: str) -> list[dict[str, Any]]:
        """The journal entries ``name`` without what the store adds to each."""
        return [{key: value for key, value in item.items() if key not in ("seq", "at", "revision", "v", "event")}
                for item in self.events(name)]

    def models_of(self, result: Any) -> tuple[Any, Any]:
        inputs = result.action["inputs"]
        return inputs.get("model"), inputs.get("model_fallbacks")

    def recovery(self) -> dict[str, Any]:
        return self.state()["recovery"]


class ModelDirectiveTest(Runs):
    """An agent action names its model, the fallbacks and the commands that record a refusal of the host."""

    def test_an_agent_action_names_the_model_its_fallbacks_and_how_to_record_a_refusal(self) -> None:
        result = self.start()
        inputs = result.action["inputs"]
        self.assertEqual((inputs["model"], inputs["model_fallbacks"], inputs["model_policy"], inputs["model_preferred"]),
                         ("fable", ["opus", "sonnet"], "auto", "fable"))
        self.assertEqual(sorted(inputs["model_report_args"]), ["limit", "paid", "unavailable"])
        for reason, args in inputs["model_report_args"].items():
            # Bound to what was handed out: the action, its revision and the model it was issued with.
            self.assertEqual(args, ["model-report", "--action", "SURVEY", "--revision", "0", "--model", "fable",
                                    "--reason", reason, "--json"])
            self.assertTrue(all(re.match(r"^[A-Za-z0-9._/-]+\Z", arg) for arg in args))
        self.assertIn(guide.REPORT_OWNER, result.guide)  # this call named no session, so it may report nothing
        text = "\n".join(guide.for_action(result.action, session="session-one", manager_option=True))
        for part in ("Pass `inputs.model` (fable) as the `model` parameter of the agent tool",
                     "do not pick a model yourself", "do not try it again", "model-report --repo", "--model fable --reason limit",
                     "--model fable --reason unavailable", "--model fable --reason paid", guide.NO_PAID_USAGE,
                     "falls back in this order when a model is recorded: opus, sonnet",
                     "`--model <alias>`", "Leave `--model` out when you cannot tell", guide.MANAGER_OPTION,
                     "Only two things may be added at its end"):
            self.assertIn(part, text)
        self.assertNotIn("Run exactly this command and nothing else", text)  # the guide names what may be added
        # The command that hands the result in is the one of every run; the model is added by the Manager.
        self.assertEqual(inputs["submit_args"][:5], ["submit", "--action", "SURVEY", "--revision", "0"])
        self.assertNotIn("--model", inputs["submit_args"])
        self.assertEqual(self.names("policy_recorded"), [{"mode": "auto", "recovery": "auto", "origins": {}}])
        self.assertEqual(self.recovery()["last_models"], {"planner": "fable"})
        # The same action again: the same revision, the same model, nothing saved.
        again = self.step()
        self.assertEqual((again.action["expected_revision"], again.action["inputs"]), (0, inputs))

    def test_opus_then_fable_then_sonnet_and_back_to_opus_after_the_recorded_reset(self) -> None:
        result = self.to_implement()
        action_id = result.action["inputs"]["action_id"]
        self.assertEqual(self.models_of(result), ("opus", ["fable", "sonnet"]))
        revision = result.action["expected_revision"]

        on_fable = self.limit(T5, model="opus")
        self.assertEqual((on_fable.action["action"], on_fable.action["inputs"]["action_id"]), ("IMPLEMENT", action_id))
        self.assertEqual(self.models_of(on_fable), ("fable", ["sonnet"]))
        # Two saves: the record of the model, and the action issued with the next one (the switch).
        self.assertEqual(on_fable.action["expected_revision"], revision + 2)
        self.assertIsNone(on_fable.state["wait"])
        self.assertEqual(on_fable.action["inputs"]["model_report_args"]["limit"][:7],
                         ["model-report", "--action", "IMPLEMENT", "--revision", str(revision + 2), "--model", "fable"])

        on_sonnet = self.limit(model="fable", reason="unavailable")
        self.assertEqual(self.models_of(on_sonnet), ("sonnet", []))
        self.assertIn("No other model of the policy can be used now", "\n".join(on_sonnet.guide))
        self.assertEqual(self.names("model_skipped"), [
            {"model": "opus", "reason": "limit", "until": T5, "tries": 0, "by": "owner"},
            {"model": "fable", "reason": "unavailable", "until": None, "tries": 0, "by": "owner"},
        ])
        self.assertEqual(self.names("model_switched"), [
            {"role": "implementer", "from": "opus", "to": "fable", "reason": "fallback"},
            {"role": "implementer", "from": "fable", "to": "sonnet", "reason": "fallback"},
        ])
        self.assertEqual(self.names("limit_recorded"), [])  # the run never waited
        status = self.engine().status().text
        self.assertIn("Models: automatic, an order for each role: manager opus, sonnet, fable; planner fable, opus, "
                      "sonnet; implementer opus, fable, sonnet;", status)
        # The clock of the tests goes on a second with every look at it: the second record is in the minute after.
        self.assertIn("Passed over: fable (not available here; recorded 2030-01-01 00:01 UTC); opus (usage limit, "
                      "reset 2030-01-01 05:00 UTC as recorded; recorded 2030-01-01 00:00 UTC).", status)

        # The recorded reset of opus passed: it is issued again, journalled as a return. Nothing proves
        # that it answers; the record only says when to try.
        self.clock.advance(5 * HOUR)
        back = self.step()
        self.assertEqual(self.models_of(back), ("opus", ["sonnet"]))
        self.assertEqual(back.action["inputs"]["action_id"], action_id)
        self.assertEqual(self.names("model_switched")[-1],
                         {"role": "implementer", "from": "sonnet", "to": "opus", "reason": "returned"})
        self.assertEqual(self.step().action["expected_revision"], back.action["expected_revision"])
        done = self.note(self.engine().submit("IMPLEMENT", back.action["expected_revision"],
                                              self.implemented(back), model="opus"))
        self.assertEqual(done.action["action"], "REVIEW")
        self.assertEqual(self.names("model_used"), [
            {"id": action_id, "action": "IMPLEMENT", "role": "implementer", "requested": "opus", "model": "opus",
             "source": "reported"},
        ])
        # Opus wrote the change, so the Reviewer is preferred on fable. It is passed over: opus reviews in a
        # fresh context, and the fallback is journalled.
        self.assertEqual(self.models_of(done), ("opus", ["sonnet"]))
        self.assertEqual(self.names("model_switched")[-1],
                         {"role": "reviewer", "from": "fable", "to": "opus", "reason": "fallback"})

    def implemented(self, result: Any) -> str:
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        return json.dumps({"summary": "bye was added"})

    def test_with_return_preferred_off_the_fallback_stays(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "models.return_preferred": False})
        result = self.to_implement()
        self.assertEqual(self.names("policy_recorded")[0]["origins"], {"models.return_preferred": "user"})
        on_fable = self.limit(T5, model="opus")
        self.assertEqual(self.models_of(on_fable), ("fable", ["sonnet"]))
        self.clock.advance(48 * HOUR)
        later = self.step()
        self.assertEqual(self.models_of(later), ("fable", ["sonnet"]))
        self.assertEqual(len(self.names("model_switched")), 1)
        # The owner's resume says: try again.
        self.assertEqual(self.models_of(self.note(self.engine().resume())), ("opus", ["fable", "sonnet"]))
        self.assertEqual(self.names("skips_cleared"), [{"models": ["opus"]}])
        self.assertEqual(result.action["inputs"]["action_id"], later.action["inputs"]["action_id"])

    def test_with_return_preferred_off_a_strict_run_recovers_at_the_recorded_reset(self) -> None:
        """A wait for models must be able to end: off stops returning up the order, not recovering at all."""
        self.settings = FakeSettings({**FIXED_RULE, "models.strict": "opus", "models.return_preferred": False})
        result = self.to_implement()
        waiting = self.limit(T5, model="opus")
        self.assertEqual((waiting.state["wait"], self.state()["limit"]["until"]), ("WAIT_LIMIT", T5))
        self.assertIn("a wake-up of a scheduled task, if you created one (none was seen in this run yet) once the recorded time has passed", waiting.text)
        self.assertIn(render.LIMIT_WAKEUP, waiting.text)
        self.refused_wake("it is tried again from 2030-01-01T05:00:00Z")
        self.clock.advance(30 * HOUR)
        woken = self.wake()
        self.assertEqual((woken.action["action"], self.models_of(woken)), ("IMPLEMENT", ("opus", [])))
        self.assertEqual(woken.action["inputs"]["action_id"], result.action["inputs"]["action_id"])
        self.assertEqual([item["path"] for item in self.names("limit_recovered")], ["wake-up"])

    def test_with_return_preferred_off_every_model_at_its_limit_recovers_and_a_fallback_that_remains_is_kept(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "models.return_preferred": False})
        self.to_implement()
        self.limit(T5, model="opus")
        on_sonnet = self.limit("2030-01-01T07:00:00Z", model="fable")
        self.assertEqual(self.models_of(on_sonnet), ("sonnet", []))
        # A fallback remains: the run stays on it whatever resets, and nothing waits.
        self.clock.advance(30 * HOUR)
        self.assertEqual(self.models_of(self.step()), ("sonnet", []))
        self.assertEqual(len(self.names("model_switched")), 2)
        # The last one goes as well. Opus and fable are past their recorded resets: with nothing else left
        # they count again, so the run goes on at once instead of waiting for ever.
        back = self.limit(model="sonnet")
        self.assertEqual((back.action["action"], self.models_of(back)), ("IMPLEMENT", ("opus", ["fable"])))
        self.assertEqual(self.names("model_switched")[-1],
                         {"role": "implementer", "from": "sonnet", "to": "opus", "reason": "returned"})
        self.assertEqual(self.names("limit_recorded"), [])
        # All three at their limit until the same time: the run waits, and a wake-up after it recovers.
        self.setUp()
        self.settings = FakeSettings({**FIXED_RULE, "models.return_preferred": False})
        result = self.to_implement()
        for name in ("opus", "fable", "sonnet"):
            waiting = self.limit(T5, model=name)
        self.assertEqual((waiting.action["action"], waiting.state["wait"]), ("NONE", "WAIT_LIMIT"))
        self.assertEqual((self.state()["limit"]["scope"], self.state()["limit"]["until"]), ("model", T5))
        self.assertIn("a wake-up of a scheduled task, if you created one (none was seen in this run yet) once the recorded time has passed", waiting.text)
        self.refused_wake("it is tried again from 2030-01-01T05:00:00Z")
        self.clock.advance(30 * HOUR)
        woken = self.wake()
        self.assertEqual((woken.action["inputs"]["action_id"], self.models_of(woken)),
                         (result.action["inputs"]["action_id"], ("opus", ["fable", "sonnet"])))

    def test_a_wait_for_models_that_nothing_on_record_can_end_names_only_resume(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "models.strict": "opus"})
        self.to_implement()
        waiting = self.limit(model="opus", reason="unavailable")
        self.assertEqual((waiting.state["wait"], self.state()["limit"]["until"]), ("WAIT_LIMIT", None))
        self.assertIn("It can end by: /gvidanto:resume at any time.", waiting.text)
        self.assertIn("Recovery after a usage limit: manual (no model the next step may use has a time at which it is "
                      "tried again); only /gvidanto:resume continues.", waiting.text)
        self.assertIn(render.NO_WAKEUP, waiting.text)
        self.assertNotIn("a wake-up of a scheduled task, if you created one (none was seen in this run yet)", waiting.text.split("Wake-ups:")[0])
        self.assertEqual(waiting.state["waiting"]["recovery"]["mode"], "manual")
        self.clock.advance(30 * HOUR)
        self.refused_wake("no time is recorded at which it could be tried again")
        self.assertEqual(self.models_of(self.note(self.engine().resume())), ("opus", []))

    def test_a_model_that_needs_paid_credits_stays_passed_over_whatever_is_recorded_later(self) -> None:
        self.to_implement()
        self.limit(model="fable", reason="paid")
        paid = dict(self.recovery()["skipped"]["fable"])
        revision = self.state()["revision"]
        for options in ({"reason": "limit"}, {"reason": "unavailable"}, {}):
            again = self.limit(model="fable", **options)
            self.assertEqual(self.models_of(again), ("opus", ["sonnet"]))
        self.assert_refused(ValidationError, lambda: self.engine().limit(T5, model="fable", reason="paid"))
        self.limit(T5, model="fable")  # a reset time changes nothing either
        self.assertEqual((self.recovery()["skipped"]["fable"], len(self.names("model_skipped"))), (paid, 1))
        self.assertEqual(self.state()["revision"], revision)  # none of those records saved anything
        # Neither the cooldown nor the recorded time nor the owner's resume brings it back.
        self.clock.advance(6 * HOUR)
        self.assertEqual(self.models_of(self.step()), ("opus", ["sonnet"]))
        self.assertEqual(self.models_of(self.note(self.engine().resume())), ("opus", ["sonnet"]))
        self.assertEqual((self.recovery()["skipped"]["fable"], self.names("skips_cleared")), (paid, []))
        # The other way round a record does become paid, and then stays.
        self.limit("2030-01-02T00:00:00Z", model="opus")
        self.limit(model="opus", reason="paid")
        self.assertEqual((self.recovery()["skipped"]["opus"]["reason"], self.recovery()["skipped"]["opus"]["until"]),
                         ("paid", None))
        self.clock.advance(48 * HOUR)
        self.assertEqual(self.models_of(self.note(self.engine().resume())), ("sonnet", []))
        self.assertEqual(sorted(self.recovery()["skipped"]), ["fable", "opus"])

    def test_the_journal_names_the_model_an_action_was_issued_with_not_the_one_chosen_later(self) -> None:
        """A model passed over while the agent works: its result names the model it ran on, and no switch is claimed."""
        result = self.note(self.engine(session="session-one").start({"text": "Add bye", "simulate": True,
                                                                     "project": "demo-1"}))
        self.assertEqual(result.action["inputs"]["model"], "fable")
        self.note(self.engine(session="a-terminal").limit(model="fable", reason="unavailable"))
        self.assertEqual((self.recovery()["last_models"], self.names("model_switched")), ({"planner": "fable"}, []))
        self.note(self.engine(session="session-one").submit(
            "SURVEY", result.action["expected_revision"], json.dumps(survey_payload()), model="fable"))
        self.assertEqual([(item["requested"], item["model"]) for item in self.names("model_used")], [("fable", "fable")])
        self.assertEqual(self.names("model_switched"), [])  # nothing ran on another model yet
        # The next action of that role is issued with the model that can be used, and that is the switch.
        asked = self.note(self.engine(session="session-one").step())
        answers = []
        for question in asked.action["inputs"]["questions"]:
            choice = "grant" if question["kind"] == "permission" else "short"
            answers.append({"id": question["id"], "choice": choice, "quote": f"I say {choice}"})
        plan = self.note(self.engine(session="session-one").submit(
            "ASK_OWNER", asked.action["expected_revision"], json.dumps({"answers": answers})))
        self.assertEqual((plan.action["action"], plan.action["inputs"]["model"]), ("PLAN", "opus"))
        self.assertEqual(self.names("model_switched"),
                         [{"role": "planner", "from": "fable", "to": "opus", "reason": "fallback"}])

    def test_a_strict_model_waits_and_no_other_model_is_ever_issued(self) -> None:
        self.settings = None  # the real settings: a strict option sets the mode as well
        result = self.to_implement_with(model_strict="opus")
        self.assertEqual(self.names("policy_recorded"),
                         [{"mode": "strict", "recovery": "auto", "origins": {"models.mode": "run", "models.priority": "run", "models.strict": "run"}}])
        inputs = result.action["inputs"]
        self.assertEqual((inputs["model"], inputs["model_fallbacks"], inputs["model_policy"]), ("opus", [], "strict"))
        self.assertIn("opus", inputs["model_report_args"]["limit"])
        self.assertIn("The policy of this run is strict: only opus is used and there is no fallback",
                      "\n".join(result.guide))
        # A record about a model the run does not use changes nothing for it.
        self.assertEqual(self.models_of(self.limit(model="fable")), ("opus", []))

        waiting = self.limit(T5, model="opus")
        self.assertEqual((waiting.action["action"], waiting.state["wait"]), ("NONE", "WAIT_LIMIT"))
        state = self.state()
        self.assertEqual((state["limit"]["scope"], state["limit"]["until"], state["limit"]["source"]),
                         ("model", T5, "owner"))
        self.assertIn("the policy is strict: no other model is used", state["wait"]["observation"])
        self.assertIn("opus (its usage limit was reached, reset at 2030-01-01T05:00:00Z as recorded)",
                      state["wait"]["observation"])
        self.assertIsNone(state["lease"]["owner"])  # nobody can move the run: the lease is given back
        self.assertIn("The limit covers: the models of this run's policy.", waiting.text)
        self.assertIn("Models: strict: opus; no other model is used.", waiting.text)
        self.assertEqual(self.step().action["action"], "NONE")
        self.refused_wake("waits at a Claude usage limit", "it is tried again from 2030-01-01T05:02:00Z",
                          "not proof that the limit is over")
        self.clock.advance(5 * HOUR + 2 * 60)
        woken = self.wake()
        self.assertEqual((woken.action["action"], self.models_of(woken)), ("IMPLEMENT", ("opus", [])))
        self.assertEqual(woken.action["inputs"]["action_id"], inputs["action_id"])
        self.assertEqual(self.names("limit_recovered"), [
            {"path": "wake-up", "attempt": 1, "scope": "model", "source": "owner",
             "waited_seconds": self.names("limit_recovered")[0]["waited_seconds"], "until_recorded": True},
        ])
        # Whatever was issued in this run named opus and nothing else.
        self.assertEqual(self.names("model_switched"), [])
        self.assertEqual(set(self.recovery()["last_models"].values()), {"opus"})

    def to_implement_with(self, **request: Any) -> Any:
        result = self.submit(self.start(**request), survey_payload())
        result = self.submit(self.submit(self.answer(result), plan_payload()), {})
        self.assertEqual(result.action["action"], "IMPLEMENT", result.action)
        return result

    def test_a_role_has_its_own_list_and_a_strict_policy_overrides_it(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "roles.reviewer": ["opus", "haiku"], "roles.planner": ["sonnet"]}, "project")
        result = self.start()
        self.assertEqual(self.models_of(result), ("sonnet", []))
        self.assertEqual(self.names("policy_recorded")[0]["origins"],
                         {"roles.planner": "project", "roles.reviewer": "project"})
        result = self.submit(self.submit(self.answer(self.submit(result, survey_payload())), plan_payload()), {})
        self.assertEqual(self.models_of(result), ("opus", ["fable", "sonnet"]))  # the Implementer: its built-in order
        review = self.implement(result, {"app.py": APP + BYE})
        self.assertEqual(self.models_of(review), ("opus", ["haiku"]))
        self.assertIn("planner sonnet; implementer opus, fable, sonnet; reviewer opus, haiku;", review.text)
        # The owner's list for the Reviewer is used as it is, though opus wrote the change.
        self.assertIn("from your list for the Reviewer, which the risk does not reorder", review.text)
        self.assertEqual(self.recovery()["last_models"],
                         {"planner": "sonnet", "implementer": "opus", "reviewer": "opus"})
        # The same saved lists under a strict run: only the strict model, for every role.
        self.setUp()
        self.settings = FakeSettings({**FIXED_RULE, "roles.reviewer": ["opus", "haiku"], "roles.planner": ["sonnet"]}, "project")
        result = self.start(model_strict="fable")
        self.assertEqual(self.models_of(result), ("fable", []))
        self.assertEqual(self.state()["policy"]["models"], {"mode": "strict", "priority": ["fable"],
                                                            "return_preferred": True})
        self.assertNotIn("Own lists", result.text)

    def test_a_role_whose_own_list_is_passed_over_waits_while_the_run_order_still_has_a_model(self) -> None:
        """Conflicting choices: the owner gave the Reviewer one model; the run never reviews on another one."""
        self.settings = FakeSettings({**FIXED_RULE, "roles.reviewer": ["opus"], "plan.review": False})
        result = self.to_implement()
        # Opus is recorded while the Implementer works on fable: the run goes on, nothing waits.
        same = self.limit(model="opus", reason="unavailable")
        self.assertEqual((same.action["action"], self.models_of(same)), ("IMPLEMENT", ("fable", ["sonnet"])))
        review = self.implement(same, {"app.py": APP + BYE})
        # The review is next and its only model is passed over: the run waits; no review is issued.
        self.assertEqual((review.action["action"], review.state["wait"]), ("NONE", "WAIT_LIMIT"))
        state = self.state()
        self.assertEqual((state["limit"]["scope"], state["limit"]["until"]), ("model", None))
        self.assertIn("the policy of the run names no other one for it", state["wait"]["observation"])
        self.assertEqual(self.names("limit_recorded"),
                         [{"until": None, "scope": "model", "source": "owner", "derived": True}])
        self.assertNotIn("reviewer", self.recovery()["last_models"])
        # An unavailable model is never tried again by itself, whatever time passes.
        self.clock.advance(30 * 24 * HOUR)
        self.assertEqual(self.step().action["action"], "NONE")
        # The owner's resume tries it again.
        resumed = self.note(self.engine().resume())
        self.assertEqual((resumed.action["action"], self.models_of(resumed)), ("REVIEW", ("opus", [])))
        self.assertEqual(result.action["phase_id"], resumed.action["phase_id"])

    def test_every_model_at_its_limit_waits_for_the_earliest_recorded_reset(self) -> None:
        """Shared exhaustion, recorded model by model: the run waits until one of them may be tried again."""
        result = self.to_implement()
        self.limit("2030-01-01T08:00:00Z", model="fable")
        self.limit(T5, model="opus")
        waiting = self.limit("2030-01-01T09:00:00Z", model="sonnet")
        self.assertEqual((waiting.action["action"], waiting.state["wait"]), ("NONE", "WAIT_LIMIT"))
        self.assertEqual((self.state()["limit"]["scope"], self.state()["limit"]["until"]), ("model", T5))
        self.assertEqual(waiting.state["waiting"]["limit_scope"], "model")
        self.refused_wake("it is tried again from 2030-01-01T05:00:00Z")
        self.clock.advance(5 * HOUR)
        woken = self.wake()
        self.assertEqual((woken.action["action"], self.models_of(woken)), ("IMPLEMENT", ("opus", [])))
        self.assertEqual(woken.action["inputs"]["action_id"], result.action["inputs"]["action_id"])
        # The same recorded as one limit of the whole account.
        self.setUp()
        self.to_implement()
        shared = self.limit(T5, shared=True)
        self.assertEqual((self.state()["limit"]["scope"], shared.state["waiting"]["limit_scope"]), ("shared", "shared"))
        self.assertIn("The limit covers: every model of the account.", shared.text)
        self.assertEqual(self.names("limit_recorded"), [{"until": T5, "scope": "shared", "source": "owner"}])

    def test_an_unavailable_model_is_never_retried_and_a_paid_one_stays_passed_over_for_the_run(self) -> None:
        result = self.to_implement()
        self.limit(model="fable", reason="paid")
        on_sonnet = self.limit(model="opus", reason="unavailable")
        self.assertEqual(self.models_of(on_sonnet), ("sonnet", []))
        self.clock.advance(90 * 24 * HOUR)
        self.note(self.engine().resume())  # the agreement to wake-ups has ended; the owner continues
        resumed = self.step()
        # Resume tries the unavailable model again; the one that needs paid credits stays out.
        self.assertEqual(self.models_of(resumed), ("opus", ["sonnet"]))
        self.assertEqual(self.names("skips_cleared"), [{"models": ["opus"]}])
        self.assertEqual(sorted(self.recovery()["skipped"]), ["fable"])
        self.assertEqual(self.recovery()["skipped"]["fable"]["reason"], "paid")
        self.assertIn("fable (only on paid usage credits, which Gvidanto never spends", resumed.text)
        # With nothing but paid models left the run waits again, also right after a resume.
        self.limit(model="opus", reason="paid")
        waiting = self.limit(model="sonnet", reason="paid")
        self.assertEqual(waiting.state["wait"], "WAIT_LIMIT")
        again = self.note(self.engine().resume())
        self.assertEqual((again.action["action"], again.state["wait"]), ("NONE", "WAIT_LIMIT"))
        self.assertEqual(sorted(self.recovery()["skipped"]), ["fable", "opus", "sonnet"])
        self.assertIn("usable only on paid usage credits, which Gvidanto never spends",
                      self.state()["wait"]["observation"])
        self.assertEqual(result.action["inputs"]["action_id"], "P1-implement-0")
        for item in self.store().events("demo-1"):
            self.assertNotIn(item["event"], ("limit_recovered",))  # nothing recovered by itself

    def test_what_a_record_of_a_model_takes_and_refuses(self) -> None:
        self.to_implement()
        refuse = lambda error, *parts, **options: self.assert_refused(  # noqa: E731
            error, lambda: self.engine().limit(options.pop("until", None), **options), *parts)
        refuse(ValidationError, "model:", model="gpt")
        refuse(ValidationError, "reason:", model="opus", reason="tired")
        refuse(ValidationError, "reason:", reason="limit")
        refuse(ValidationError, "only a usage limit has a reset time", model="opus", reason="paid", until=T5)
        refuse(ValidationError, "has passed", model="opus", until="2029-01-01T00:00:00Z")
        refuse(ValidationError, "not both", model="opus", shared=True)
        first = self.limit(T5, model="opus")
        revision = self.state()["revision"]
        # The same record again changes nothing; a time added later is one more record.
        self.assertEqual(self.limit(T5, model="opus").action["expected_revision"], first.action["expected_revision"])
        self.assertEqual(self.state()["revision"], revision)
        self.limit("2030-01-01T06:00:00Z", model="opus")
        self.assertEqual(self.recovery()["skipped"]["opus"],
                         {"reason": "limit", "at": first.state["waiting"]["models"]["skipped"]["opus"]["at"],
                          "until": "2030-01-01T06:00:00Z", "tries": 0,
                          "resets": 0, "began": 0, "regular": None, "waited": 0})
        # A model tried again after its reset that still does not answer counts one more try.
        self.clock.advance(7 * HOUR)
        self.limit(model="opus")
        self.assertEqual((self.recovery()["skipped"]["opus"]["tries"], self.recovery()["skipped"]["opus"]["until"]),
                         (1, None))
        self.assertEqual([item["tries"] for item in self.names("model_skipped")], [0, 0, 1])

    def test_the_model_the_manager_reports_is_checked_and_journalled_as_reported(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "roles.implementer": ["opus", "sonnet"]})
        result = self.to_implement()
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        payload = json.dumps({"summary": "bye was added"})
        submit = lambda **options: self.engine().submit(  # noqa: E731
            "IMPLEMENT", result.action["expected_revision"], payload, **options)
        self.assert_refused(ValidationError, lambda: submit(model="gpt"), "not a supported alias")
        self.assert_refused(ValidationError, lambda: submit(model="fable"), "not one this run issues for the implementer",
                            "opus, sonnet")
        self.assertEqual(self.events("result_refused"), [])  # the agent's result was not judged at all
        done = self.note(submit(model="sonnet"))
        self.assertEqual(done.action["action"], "REVIEW")
        self.assertEqual(self.names("model_used"), [
            {"id": "P1-implement-0", "action": "IMPLEMENT", "role": "implementer", "requested": "opus",
             "model": "sonnet", "source": "reported"},
        ])
        # Without the option nothing is journalled: unknown stays unknown.
        self.submit(done, report(done.action["inputs"], "PASS"))
        self.assertEqual(len(self.names("model_used")), 1)
        # Only an agent's result names a model.
        self.setUp()
        shown = self.to_show()
        self.assert_refused(ValidationError, lambda: self.engine().submit(
            "SHOW_PLAN", shown.action["expected_revision"], {}, model="opus"), "only with the result of an agent")


class HeldResultTest(Runs):
    """A record that leaves the work alone moves the revision; the result of the agent that is out is taken once."""

    def submit_at(self, revision: int) -> Any:
        return self.note(self.engine().submit("SURVEY", revision, json.dumps(survey_payload())))

    def test_a_model_recorded_while_an_agent_is_out_keeps_its_result(self) -> None:
        sequences: tuple[tuple[Callable[[Engine], Any], ...], ...] = (
            (lambda engine: engine.limit(model="opus", reason="unavailable"),),
            (lambda engine: engine.limit(model="opus"), lambda engine: engine.limit(T5, model="sonnet")),
            (lambda engine: engine.limit(model="opus"), lambda engine: engine.pause()),
            (lambda engine: engine.pause(), lambda engine: engine.limit(model="opus")),
            (lambda engine: engine.limit(model="haiku"), lambda engine: engine.limit(), lambda engine: engine.pause()),
        )
        for number, sequence in enumerate(sequences):
            with self.subTest(sequence=number):
                self.setUp()
                result = self.start()
                issued = result.action["expected_revision"]
                for record in sequence:
                    record(self.engine())
                self.assertEqual(self.state()["revision"], issued + len(sequence))
                self.assertEqual(self.state()["counters"]["held_from"], issued)
                self.submit_at(issued)
                self.assertEqual(self.state()["prep"], "ASK")
                self.assertEqual(len(self.events("survey_recorded")), 1)
                # Once only.
                self.assert_refused(StaleRevision, lambda: self.submit_at(issued))

    def test_the_result_is_taken_for_the_old_or_the_new_revision_but_once(self) -> None:
        result = self.start()
        issued = result.action["expected_revision"]
        shown = self.limit(model="opus")
        self.assertEqual(shown.action["expected_revision"], issued + 1)
        self.submit_at(issued + 1)
        self.assert_refused(StaleRevision, lambda: self.submit_at(issued))
        self.assert_refused(StaleRevision, lambda: self.submit_at(issued + 1))

    def test_after_a_fallback_the_result_of_the_agent_at_work_survives_every_record(self) -> None:
        """The action was issued again with the next model: that revision is answered, once, whatever is recorded."""
        one = "session-one"

        def paid() -> None:
            for name in ("sonnet", "opus"):
                self.engine(session="a-terminal").limit(model=name, reason="paid")

        def hook_then_native() -> None:
            self.engine(session=one).hook_stop_failure("rate_limit")
            self.engine(session=one).step()

        records = {
            "nothing": lambda: None,
            "pause": lambda: self.engine(session="a-terminal").pause(),
            "limit": lambda: self.engine(session="a-terminal").limit(),
            "another model": lambda: self.engine(session="a-terminal").limit(model="sonnet"),
            "hook": lambda: self.engine(session=one).hook_stop_failure("rate_limit"),
            "session start": lambda: self.engine(session=one).hook_session_start("claude-opus-5-6"),
            "hook, then the session goes on": hook_then_native,
            "every other model paid": paid,
            "pause and limit": lambda: (records["pause"](), records["limit"]()),
        }
        for steps in (0, 1, 2):  # no fallback, one, two
            for name, record in records.items():
                with self.subTest(fallbacks=steps, record=name):
                    self.setUp()
                    result = self.note(self.engine(session=one).start(
                        {"text": "Add a farewell function", "simulate": True, "project": "demo-1"}))
                    for _ in range(steps):
                        result = self.note(self.engine(session=one).model_report(
                            "SURVEY", result.action["expected_revision"], result.action["inputs"]["model"],
                            "paid" if "paid" in name else "unavailable"))
                    record()
                    if steps and "paid" in name:  # no model of the policy is left
                        self.assertIn("is still accepted and may end this wait", self.engine(session=one).status().text)
                    hand_in = lambda: self.engine(session=one).submit(  # noqa: E731
                        "SURVEY", result.action["expected_revision"], json.dumps(survey_payload()))
                    hand_in()
                    self.assertEqual(self.state()["prep"], "ASK")
                    before = self.state()
                    with self.assertRaises(GvidantoError):
                        hand_in()
                    self.assertEqual(self.state(), before)

    def test_a_resume_of_the_manager_at_work_keeps_the_result_that_is_out(self) -> None:
        one, wake = "session-one", {"text": "Add a farewell function", "simulate": True, "project": "demo-1"}

        def states_its_model() -> None:
            self.engine(session=one, manager_model="opus").resume()

        def follows_the_strict_remedy() -> None:
            self.engine(session=one).hook_session_start("claude-fable-5-2")
            with self.assertRaises(StateError):
                self.engine(session=one).submit("SURVEY", 0, json.dumps(survey_payload()))
            states_its_model()

        def after_a_model_was_recorded() -> None:
            self.engine(session="a-terminal").limit(model="fable")
            self.engine(session=one).resume()

        for name, request, then in (("states its model", {}, states_its_model),
                                    ("strict remedy", {"model_strict": "opus"}, follows_the_strict_remedy),
                                    ("a model recorded", {}, after_a_model_was_recorded),
                                    ("nothing new", {}, lambda: self.engine(session=one).resume())):
            with self.subTest(case=name):
                self.setUp()
                first = self.note(self.engine(session=one).start({**wake, **request}))
                self.assertEqual(first.action["expected_revision"], 0)
                then()
                done = self.engine(session=one).submit("SURVEY", 0, json.dumps(survey_payload()))
                self.assertEqual(done.action["action"], "ASK_OWNER")
                with self.assertRaises(GvidantoError):
                    self.engine(session=one).submit("SURVEY", 0, json.dumps(survey_payload()))

    def test_the_waiting_time_counts_from_the_record_that_has_no_reset_time(self) -> None:
        """An older record of the model, for another reason or with a time, does not make the wait over at once."""
        for name, first in (("unavailable", ((), {"model": "opus", "reason": "unavailable"})),
                            ("another time", (("2030-01-02T00:00:00Z",), {"model": "opus"}))):
            with self.subTest(before=name):
                self.setUp()
                self.to_implement()
                self.limit(*first[0], **first[1])
                self.clock.advance(HOUR + 600)  # past the waiting time of the older record, inside the lease
                self.assertEqual(self.models_of(self.limit(model="opus"))[0], "fable")
                self.assertEqual(self.models_of(self.step())[0], "fable")
                self.clock.advance(HOUR + 60)
                self.assertEqual(self.models_of(self.step())[0], "opus")
        # The same record again after its waiting time, in a run that does not return by itself: it counts anew.
        self.setUp()
        self.settings = FakeSettings({**FIXED_RULE, "models.return_preferred": False})
        self.to_implement()
        self.limit(model="opus")
        self.clock.advance(2 * HOUR)
        self.limit(model="opus")
        self.assertEqual(self.recovery()["skipped"]["opus"]["tries"], 1)
        for other in ("fable", "sonnet"):
            waits = self.limit(model=other, reason="unavailable")
        self.assertEqual(waits.state["wait"], "WAIT_LIMIT")
        self.refused_wake("no reset time is known")

    def test_a_limit_of_the_run_without_a_reset_time_counts_from_its_own_record(self) -> None:
        for name, records in (("corrected", [(("2030-01-01T09:00:00Z",), {})]),
                              ("after a wait for models", [((), {"model": m}) for m in ("fable", "opus", "sonnet")]),
                              ("the same again", [((), {})])):
            with self.subTest(before=name):
                self.setUp()
                self.to_implement()
                for args, kwargs in records:
                    self.limit(*args, **kwargs)
                self.clock.advance(2 * HOUR)
                self.limit()
                self.refused_wake("no reset time is known")
                self.clock.advance(HOUR + 60)
                self.assertEqual(self.engine(session=WAKE).continue_run().action["action"], "IMPLEMENT")
                self.assertGreaterEqual(self.names("limit_recovered")[-1]["waited_seconds"], 3 * HOUR)

    def test_a_wake_up_under_a_limit_of_the_run_waits_for_the_models_as_well(self) -> None:
        """It would end that limit only to wait for a model, use up an attempt and give up the result that is out."""
        names = ("fable", "opus", "sonnet")
        for name, args, reason, words in (("reset", (T5,), "limit", "as recorded"),
                                          ("unavailable", (), "unavailable", "no time is recorded")):
            for first in ("models", "limit"):
                with self.subTest(models=name, first=first):
                    self.setUp()
                    self.settings = FakeSettings({**FIXED_RULE, "recovery.max_attempts": 1})
                    out = self.to_implement()
                    if first == "limit":
                        self.limit()
                    for alias in names:
                        self.limit(*args, model=alias, reason=reason)
                    if first == "models":
                        self.limit()
                    self.clock.advance(HOUR + 60)
                    shown = self.engine().status()
                    self.assertEqual("only /gvidanto:resume continues" in shown.text, name == "unavailable", shown.text)
                    self.assertNotIn("minutes apart", shown.text)
                    if name == "reset":
                        self.assertIn("The usage limit resets: 2030-01-01 05:00 UTC (as recorded)", shown.text)
                    self.refused_wake(words)
                    self.assertEqual(self.recovery()["attempts"], 0)
                    if name == "reset":
                        self.clock.advance(5 * HOUR)
                        self.assertEqual(self.engine(session=WAKE).continue_run().action["action"], "IMPLEMENT")
                    else:
                        write(Path(out.action["inputs"]["worktree"]) / "app.py", APP + BYE)
                        self.engine().submit("IMPLEMENT", out.action["expected_revision"], json.dumps({"summary": "x"}))

    def test_the_limited_session_goes_on_only_when_a_model_can_be_used(self) -> None:
        """Before that its step changes nothing and uses up no attempt, and the status names the time."""
        one, by_itself = "session-one", "the session that reached it, when it goes on by itself"
        for name, args, reason in (("sooner than the cooldown", ("2030-01-01T00:30:00Z",), "limit"),
                                   ("later", (T5,), "limit"), ("never", (), "unavailable")):
            with self.subTest(model=name):
                self.setUp()
                self.note(self.engine(session=one).start(
                    {"text": "Add a farewell function", "simulate": True, "project": "demo-1",
                     "model_priority": ["opus", "sonnet"]}))
                self.engine(session="a-terminal").limit(*args, model="sonnet", reason=reason)
                self.engine(session=one).hook_stop_failure("rate_limit")
                self.engine(session="a-terminal").limit(*args, model="opus", reason=reason)
                before = self.state()
                shown = self.engine(session=one).status().text
                self.assertEqual(by_itself in shown, name != "never", shown)
                if name != "never":
                    self.assertIn(f"{by_itself} from 2030-01-01 0", shown)
                self.assertEqual(self.engine(session=one).step().state["wait"], "WAIT_LIMIT")
                self.assertEqual(self.state(), before)
                self.clock.advance(6 * HOUR)
                later = self.engine(session=one).step()
                self.assertEqual(later.action["action"], "NONE" if name == "never" else "SURVEY")
                self.assertEqual(self.state()["recovery"]["attempts"], 0 if name == "never" else 1)

    def test_a_native_step_into_a_wait_for_models_keeps_the_result_that_is_out(self) -> None:
        one = "session-one"
        first = self.note(self.engine(session=one).start(
            {"text": "Add a farewell function", "simulate": True, "project": "demo-1", "model_strict": "opus"}))
        self.engine(session=one).hook_stop_failure("rate_limit")
        self.engine(session="a-terminal").limit(model="opus")
        self.assertEqual(self.engine(session=one).step().state["wait"], "WAIT_LIMIT")
        done = self.engine(session=one).submit("SURVEY", first.action["expected_revision"], json.dumps(survey_payload()))
        self.assertEqual(done.action["action"], "ASK_OWNER")

    def test_a_result_that_comes_after_a_later_save_is_stale(self) -> None:
        result = self.start()
        issued = result.action["expected_revision"]
        self.limit("2030-01-01T00:30:00Z", model="fable")  # the action is shown again, with opus
        self.clock.advance(31 * 60)  # ... and after the reset with fable again: one more save
        again = self.step()
        # Three saves, each a record that left the work alone: the model passed over, the action issued
        # with opus, the action issued with fable again.
        self.assertEqual((again.action["expected_revision"], self.models_of(again)[0]), (issued + 3, "fable"))
        # The chain of records is unbroken (a record, then the model that came back): the first result counts.
        self.submit_at(issued)
        self.assert_refused(StaleRevision, lambda: self.submit_at(issued + 3))
        # A save that is no such record ends it: an overdue action issued again.
        self.setUp()
        result = self.start()
        issued = result.action["expected_revision"]
        self.limit(model="opus")
        self.clock.advance(leases_module.AGENT_SECONDS + 60)
        again = self.step()
        self.assertEqual(self.events("action_reissued")[0]["count"], 2)
        self.assert_refused(StaleRevision, lambda: self.submit_at(issued), "revision")
        self.submit_at(again.action["expected_revision"])

    def test_a_record_of_another_session_leaves_the_lease_and_shows_the_status(self) -> None:
        result = self.note(self.engine(session="session-one").start({"text": "Add bye", "simulate": True,
                                                                     "project": "demo-1"}))
        lease = self.state()["lease"]
        shown = self.note(self.engine(session="a-terminal").limit(model="opus", reason="unavailable"))
        self.assertTrue(shown.action["inputs"]["read_only"])  # the status: another session holds the run
        self.assertEqual(self.state()["lease"], lease)
        again = self.note(self.engine(session="session-one").step())
        self.assertEqual(self.models_of(again), ("fable", ["sonnet"]))
        self.assertEqual(again.action["expected_revision"], result.action["expected_revision"] + 1)


class ManagerModelTest(Runs):
    """The model of the Manager's session: recorded as reported, said once, and binding only for a strict run."""

    def test_the_model_is_recorded_once_and_the_notice_is_not_repeated(self) -> None:
        result = self.note(self.engine(session="session-one", manager_model="claude-fable-5-2").start(
            {"text": "Add bye", "simulate": True, "project": "demo-1"}))
        self.assertEqual(result.action["inputs"]["model_notice"],
                         "This session runs on fable; the run prefers opus for the Manager. Gvidanto cannot switch "
                         "the model of a session: the owner can, with /model opus. The run continues on fable.")
        self.assertIn("Tell the user what `inputs.model_notice` says, once.", result.guide[0])
        manager = self.recovery()["manager"]
        self.assertEqual((manager["model"], manager["source"], manager["session"]), ("fable", "reported", "session-one"))
        self.assertEqual(self.names("manager_model"),
                         [{"model": "fable", "source": "reported", "preferred": "opus", "applied": False}])
        revision = self.state()["revision"]
        again = self.note(self.engine(session="session-one", manager_model="fable[1m]").step())
        self.assertNotIn("model_notice", again.action["inputs"])
        self.assertEqual((self.state()["revision"], len(self.names("manager_model"))), (revision, 1))
        self.assertIn("The Manager's model: fable, reported by the session, not verified.", again.text)
        # The session changes its model: one more record, and no notice for the preferred one.
        changed = self.note(self.engine(session="session-one", manager_model="claude-opus-5-6").step())
        self.assertNotIn("model_notice", changed.action["inputs"])
        self.assertEqual(self.names("manager_model")[-1],
                         {"model": "opus", "source": "reported", "preferred": "opus", "applied": True})
        # The result that was out when the record moved the revision is still taken.
        self.note(self.engine(session="session-one").submit(
            "SURVEY", result.action["expected_revision"], json.dumps(survey_payload())))
        self.assertEqual(self.state()["prep"], "ASK")
        # A session that says nothing leaves the record as it is; the status says what is known.
        self.assertEqual(self.recovery()["manager"]["model"], "opus")

    def test_what_is_not_an_identifier_of_a_model_is_refused_and_an_unknown_one_is_other(self) -> None:
        for bad in ("", "opus; rm -rf", "a" * 81, "the big model", "$(model)"):
            with self.subTest(bad=bad), self.assertRaises(UsageError):
                self.engine(manager_model=bad)
        result = self.note(self.engine(session="session-one", manager_model="some-other-model").start(
            {"text": "Add bye", "simulate": True, "project": "demo-1"}))
        self.assertIn("a model outside the supported families", result.action["inputs"]["model_notice"])
        self.assertEqual(self.recovery()["manager"]["model"], "other")
        self.assertIn("The Manager's model: outside the supported families", result.text)

    def test_a_strict_run_refuses_a_session_on_another_model_and_an_unknown_one_is_not_refused(self) -> None:
        request = {"text": "Add bye", "simulate": True, "project": "demo-1", "model_strict": "opus"}
        with self.assertRaises(StateError) as caught:
            self.engine(session="session-one", manager_model="sonnet").start(request)
        for part in ("only the model opus is used", "this session runs on sonnet", "nothing was started",
                     "/model opus"):
            self.assertIn(part, str(caught.exception))
        self.assertFalse((self.root / "projects").exists())
        result = self.note(self.engine(session="session-one", manager_model="opus").start(request))
        self.assertNotIn("model_notice", result.action["inputs"])
        revision = result.action["expected_revision"]
        payload = json.dumps(survey_payload())
        other = lambda: self.engine(session="session-one", manager_model="claude-sonnet-5-6")  # noqa: E731
        # A second start only reads the run (D-113), so it has nothing to refuse.
        for call in (lambda: other().step(), lambda: other().resume(), lambda: other().submit("SURVEY", revision, payload)):
            self.assert_refused(StateError, call, "the policy of this run is strict", "this session runs on sonnet",
                                "/model opus", "/gvidanto:resume", "another model policy")
        # The owner can still pause or record a limit from such a session, and sees the status.
        paused = self.note(other().pause())
        self.assertEqual(paused.state["wait"], "PAUSED")
        self.note(self.engine(session="session-one", manager_model="opus").resume())
        # A session whose model is not known is not refused, and the status says that nothing is verified.
        unknown = self.note(self.engine(session="session-two").status())
        self.assertIn("Models: strict: opus; no other model is used.", unknown.text)
        fresh = self.note(self.engine(session="session-one").step())
        self.assertEqual(fresh.action["action"], "SURVEY")
        # What was recorded for this session stays known when the option is left out.
        self.assertIn("The Manager's model: opus, reported by the session, not verified.", fresh.text)

    def test_every_command_that_moves_a_strict_run_is_refused_before_it_writes(self) -> None:
        """The refusal says that nothing was changed, so it comes before the first save, whatever the command."""
        self.settings = FakeSettings({**FIXED_RULE, "models.strict": "opus", "plan.review": False})
        one = "session-one"
        result = self.note(self.engine(session=one).start(
            {"text": "Add a farewell function", "simulate": True, "project": "demo-1", "plan_only": True}))
        for payload in (survey_payload(), None, plan_payload(), {}):
            if payload is None:
                payload = {"answers": [{"id": item["id"], "choice": "grant" if item["kind"] == "permission" else "short",
                                        "quote": "yes"} for item in result.action["inputs"]["questions"]]}
            result = self.note(self.engine(session=one).submit(
                result.action["action"], result.action["expected_revision"], json.dumps(payload)))
        self.assertEqual(self.state()["prep"], "ORDER")
        self.assertEqual(self.engine(session=one).hook_session_start("claude-sonnet-5-6"), "manager_recorded")
        revision = self.state()["revision"]
        quote = json.dumps({"quote": "go"})
        for name, call in {
            "order": lambda: self.engine(session=one).order_execute(quote),
            "answer": lambda: self.engine(session=one).answer("fix", revision, quote),
            "step": lambda: self.engine(session=one).step(),
            "submit": lambda: self.engine(session=one).submit("SURVEY", revision, survey_payload()),
            "resume": lambda: self.engine(session=one).resume(),
        }.items():
            with self.subTest(command=name):
                self.assert_refused(StateError, call, "nothing was changed", "/model opus", "in a new session")
        self.assertEqual(self.state()["prep"], "ORDER")
        # The remedy works for the order as well: resume with the model stated anew, then order.
        self.engine(session=one, manager_model="opus").resume()
        self.engine(session=one).order_execute(quote)
        self.assertNotEqual(self.state()["prep"], "ORDER")

    def test_a_wake_up_on_a_model_the_run_does_not_list_continues_nothing(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "models.priority": ["opus", "sonnet"]})
        result = self.to_implement()
        self.clock.advance(leases_module.AGENT_SECONDS + 1)
        self.refused_wake("runs on haiku, which is not among the models of the run", "opus, sonnet",
                          "Pin the scheduled task", manager_model="claude-haiku-5-5")
        self.refused_wake("a model outside the supported families", manager_model="gpt-9")
        woken = self.wake(manager_model="sonnet")
        self.assertEqual(woken.action["inputs"]["action_id"], result.action["inputs"]["action_id"])
        self.assertIn("the run prefers opus for the Manager", woken.action["inputs"]["model_notice"])
        self.assertEqual(self.recovery()["manager"]["session"], WAKE)
        # The owner's own resume is the owner's choice: it is not refused, and it is told once.
        self.clock.advance(leases_module.AGENT_SECONDS + 1)
        resumed = self.note(self.engine(session="owner-session", manager_model="haiku").resume())
        self.assertEqual(resumed.action["action"], "IMPLEMENT")
        self.assertIn("This session runs on haiku", resumed.action["inputs"]["model_notice"])

    def test_a_strict_run_is_not_continued_by_a_wake_up_on_another_model(self) -> None:
        self.to_implement_strict()
        self.clock.advance(leases_module.AGENT_SECONDS + 1)
        self.refused_wake("nothing was continued", "the policy of this run is strict", "this session runs on sonnet",
                          manager_model="sonnet")
        self.assertEqual(self.wake(manager_model="claude-opus-5-6").action["action"], "IMPLEMENT")

    def to_implement_strict(self) -> Any:
        result = self.submit(self.start(model_strict="opus"), survey_payload())
        return self.submit(self.submit(self.answer(result), plan_payload()), {})


class ModelNotNeededTest(MergeScenario):
    """The run waits for a model only when the role that acts next has none: other steps need no model."""

    def merged_by_a_wake_up(self, record: dict[str, Any], **request: Any) -> None:
        """The review passed and an approval on GitHub is awaited; then a model is recorded and approval comes."""
        self.to_gate(hold=self.needs_approval, **request)
        self.approve()
        self.engine(session="a-terminal").limit(**record)
        self.assertIsNone(self.state()["limit"])
        self.clock.advance(5 * HOUR)
        self.engine(session=WAKE).continue_run()
        self.assertEqual(len(self.merges()), 1)

    def test_a_model_only_another_role_uses_does_not_hold_up_the_merge(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "roles.expert": ["haiku"]})
        self.merged_by_a_wake_up({"model": "haiku", "reason": "unavailable"})

    def test_a_strict_model_at_its_limit_does_not_hold_up_the_merge(self) -> None:
        self.merged_by_a_wake_up({"model": "opus", "until": "2030-01-05T00:00:00Z"}, model_strict="opus")


class ResultDuringModelWaitTest(Runs):
    """A model is recorded while its agent works: the result still comes, and the wait is judged by what is next."""

    def to_review(self, **request: Any) -> Any:
        result = self.note(self.engine(session="session-one").start(
            {"text": "Add a farewell function", "simulate": True, "project": "demo-1", **request}))
        result = self.hand_in(result, survey_payload())
        answers = [{"id": item["id"], "choice": "grant" if item["kind"] == "permission" else "short", "quote": "yes"}
                   for item in result.action["inputs"]["questions"]]
        result = self.hand_in(self.hand_in(self.hand_in(result, {"answers": answers}), plan_payload()), {})
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        result = self.hand_in(result, {"summary": "bye was added"})
        self.assertEqual(result.action["action"], "REVIEW")
        return result

    def hand_in(self, result: Any, payload: dict[str, Any]) -> Any:
        return self.plan_checked(self.note(self.engine(session="session-one").submit(
            result.action["action"], result.action["expected_revision"], json.dumps(payload))), self.hand_in)

    def test_the_review_that_was_out_ends_the_wait_and_the_gate_is_reached(self) -> None:
        for record in ({"reason": "unavailable"}, {"until": T5}):
            with self.subTest(**record):
                self.setUp()
                review = self.to_review(model_strict="opus")
                self.engine(session="a-terminal").limit(model="opus", **record)
                self.assertEqual((self.state()["wait"]["state"], self.state()["lease"]["owner"]), ("WAIT_LIMIT", None))
                after = self.hand_in(review, report(review.action["inputs"]))
                self.assertIsNone(self.state()["limit"])
                self.assertNotEqual(after.state["wait"], "WAIT_LIMIT")  # the gate gave its answer (a simulation)
                self.assertEqual(self.names("model_wait_ended"), [{}])
                self.assertEqual(self.recovery()["attempts"], 0)
                self.assertIn("opus", self.recovery()["skipped"])  # still passed over for the next agent action

    def test_the_survey_that_was_out_brings_the_questions_to_the_owner(self) -> None:
        first = self.note(self.engine(session="session-one").start(
            {"text": "Add a farewell function", "simulate": True, "project": "demo-1", "model_strict": "opus"}))
        self.engine(session="a-terminal").limit(model="opus")
        self.assertEqual(self.hand_in(first, survey_payload()).action["action"], "ASK_OWNER")

    def test_the_wait_goes_on_for_the_role_that_is_next_with_its_own_time(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "roles.reviewer": ["sonnet"]})
        result = self.to_implement()
        self.engine(session="a-terminal").limit("2030-01-01T09:00:00Z", model="sonnet")
        for name in ("fable", "opus"):
            self.engine(session="a-terminal").limit(T5, model=name)
        self.assertEqual(self.state()["limit"]["until"], T5)  # the Implementer has a model again first at T5
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        state = self.state()
        done = self.note(self.engine().submit("IMPLEMENT", state["counters"]["held_from"],
                                              json.dumps({"summary": "bye was added"})))
        # The checks and the pull request need no model and were made; the review needs sonnet and waits for it.
        self.assertEqual((done.action["action"], done.state["wait"]), ("NONE", "WAIT_LIMIT"))
        self.assertEqual(self.state()["limit"]["until"], "2030-01-01T09:00:00Z")
        self.assertEqual(self.state()["execution"]["phases"]["P1"]["stage"], "REVIEW")

    def test_a_paid_wait_offers_the_result_still_out_exactly_while_it_is_accepted(self) -> None:
        """After the record it is, also under a limit of the whole run, past a wake-up and after a resume,
        which could issue nothing in its place."""
        def shared_then_woken() -> None:
            self.clock.advance(6 * HOUR)
            with self.assertRaises(NotContinued):  # it could only lead into the same wait, and lose the result
                self.engine(session=WAKE).continue_run()

        def paused_and_resumed() -> None:
            self.engine(session="a-terminal").pause()
            self.engine(session="session-one").resume()

        def resumed_twice() -> None:
            self.engine(session="session-one").resume()
            self.engine(session="session-one").resume()

        for name, shared, then in (("recorded", False, lambda: None),
                                   ("resumed", False, lambda: self.engine(session="session-one").resume()),
                                   ("a limit on top", False, lambda: self.engine(session="a-terminal").limit()),
                                   ("paused and resumed", False, paused_and_resumed),
                                   ("resumed twice", False, resumed_twice),
                                   ("woken", True, shared_then_woken)):
            with self.subTest(after=name):
                self.setUp()
                review = self.to_review(model_strict="opus")
                if shared:
                    self.engine(session="a-terminal").limit(T5, shared=True)
                self.engine(session="a-terminal").limit(model="opus", reason="paid")
                then()
                shown = self.engine(session="a-terminal").status()
                views = (self.root / "projects" / "demo-1" / "STATUS.md").read_text(encoding="utf-8")
                self.assertEqual(shown.state["wait"], "WAIT_LIMIT")
                self.assertIn(render.PAID_WAIT[1:], shown.text)
                self.assertIn("close this run and start another one", shown.text)
                self.assertIn("is still accepted and may end this wait", shown.text)
                self.assertIn("is still accepted and may end this wait", views)
                self.assertNotIn("issued again", shown.text)
                late = lambda: self.engine(session="session-one").submit(  # noqa: E731
                    "REVIEW", review.action["expected_revision"], json.dumps(report(review.action["inputs"])))
                late()
                self.assertEqual(self.state()["recovery"]["attempts"], 0)
                # A limit of the whole run stays recorded.
                self.assertEqual(self.state()["limit"] is None, name not in ("a limit on top", "woken"))
                self.assert_refused(StaleRevision, late)

    def test_a_paid_wait_with_nothing_out_offers_only_to_close_the_run(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "roles.reviewer": ["sonnet"]})
        original = self.hand_in

        def hand_in(result: Any, payload: dict[str, Any]) -> Any:
            if result.action["action"] == "IMPLEMENT":
                self.engine(session="a-terminal").limit(model="sonnet", reason="paid")
            return original(result, payload)

        with mock.patch.object(self, "hand_in", hand_in), self.assertRaises(AssertionError):
            self.to_review()  # the review it expects is never issued
        shown = self.engine(session="session-one").status()
        self.assertEqual(shown.state["wait"], "WAIT_LIMIT")
        self.assertIn("Next: close this run and start another one", shown.text)
        self.assertNotIn("still accepted", shown.text)

    def test_a_paused_run_with_only_paid_models_left_is_continued_by_resume(self) -> None:
        self.to_review(model_strict="opus")
        self.engine(session="a-terminal").limit(model="opus", reason="paid")
        self.engine(session="a-terminal").pause()
        paused = self.engine(session="a-terminal").status()
        self.assertEqual((paused.state["wait"], paused.state["waiting"]["continue_with"]),
                         ("PAUSED", "/gvidanto:resume"))
        self.assertNotIn("ends this wait", paused.text)

    def test_a_limit_of_the_account_and_a_pause_stay(self) -> None:
        review = self.to_review(model_strict="opus")
        self.engine(session="a-terminal").limit(shared=True)
        self.hand_in(review, report(review.action["inputs"]))
        self.assertEqual(self.state()["limit"]["scope"], "shared")
        self.setUp()
        review = self.to_review(model_strict="opus")
        self.engine(session="a-terminal").limit(model="opus")
        self.engine(session="a-terminal").pause()
        paused = self.hand_in(review, report(review.action["inputs"]))
        self.assertEqual((paused.state["wait"], self.state()["pause_requested"]), ("PAUSED", True))


class ModelWaitTextTest(Runs):
    """What the status says of a wait for models: recorded facts, and the same ways out that really work."""

    def test_the_time_between_attempts_is_never_shown_or_journalled_as_a_reset(self) -> None:
        self.to_implement()
        for name in ("fable", "opus", "sonnet"):
            self.limit(model=name)
        self.assertIsNone(self.state()["limit"]["until"])
        status = self.engine().status()
        self.assertIn("The usage limit resets: unknown; a wake-up may try again from 2030-01-01 01:00 UTC, which is a "
                      "waiting time and no reset time.", status.text)
        self.assertNotIn("earliest recorded reset", status.text)
        self.assertNotIn("(as recorded)", status.text)
        self.assertIsNone(status.state["waiting"]["limit_until"])
        views = (self.root / "projects" / "demo-1" / "STATUS.md").read_text(encoding="utf-8")
        self.assertIn("no reset time", views)
        self.clock.advance(HOUR + 60)
        self.assertEqual(self.wake().action["action"], "IMPLEMENT")
        self.assertEqual([item["until"] for item in self.names("limit_recorded")], [None])
        self.assertEqual([item["until_recorded"] for item in self.names("limit_recovered")], [False])

    def test_a_record_made_after_a_reset_passed_does_not_hide_that_a_wake_up_goes_on(self) -> None:
        self.to_implement()
        for name in ("opus", "fable", "sonnet"):
            self.limit(T5, model=name)
        self.clock.advance(6 * HOUR)
        self.limit(model="sonnet", reason="unavailable")
        text = self.engine().status().text
        self.assertIn("Recovery after a usage limit: automatic within the wake-up agreement.", text)
        self.assertIn("The usage limit resets: 2030-01-01 05:00 UTC (as recorded).", text)
        self.assertEqual(self.models_of(self.wake())[0], "opus")

    def test_an_agreement_that_ends_takes_the_time_of_the_next_try_with_it(self) -> None:
        self.to_implement()
        for name in ("fable", "opus", "sonnet"):
            self.limit(model=name)
        self.assertIn("a wake-up may try again from", self.engine().status().text)
        self.clock.advance(8 * 24 * HOUR)
        text = self.engine().status().text
        self.assertIn("The usage limit resets: unknown; run /gvidanto:resume when the limit resets.", text)
        self.assertNotIn("try again", text)

    def test_a_report_that_leaves_no_model_tells_the_manager_to_stop_for_the_wait(self) -> None:
        first = self.note(self.engine(session="session-one").start(
            {"text": "Add a farewell function", "simulate": True, "project": "demo-1", "model_strict": "opus"}))
        waits = self.engine(session="session-one").model_report(
            "SURVEY", first.action["expected_revision"], "opus", "limit")
        self.assertEqual(waits.guide, guide.for_wait())
        self.assertNotIn("read-only look", " ".join(waits.guide))

    def test_only_the_models_the_next_step_may_use_are_named_as_its_reason(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "roles.implementer": ["opus"]})
        self.to_implement()
        self.limit(T5, model="fable")
        self.limit(model="opus", reason="paid")
        observation = self.state()["wait"]["observation"]
        self.assertIn("opus", observation)
        self.assertNotIn("fable", observation)
        self.assertNotIn(T5, observation)

    def test_what_the_status_says_of_a_wake_up_is_what_the_wake_up_does(self) -> None:
        """Every way the text can call a wait automatic or manual, against the continuation handler itself."""
        def at_stage(stage: str, granted: bool, auto: bool) -> None:
            self.settings = FakeSettings(FIXED_RULE if auto else {**FIXED_RULE, "recovery.auto": False})
            self.wakeups = "grant" if granted else "refuse"
            if stage == "SURVEY":
                grant = {"kind": "background", "decision": "granted" if granted else "refused", "quote": "yes"}
                self.start(grants=[grant])
            else:
                (self.to_plan if stage == "PLAN" else self.to_implement)()

        records: dict[str, list[tuple[tuple[Any, ...], dict[str, Any]]]] = {
            "unknown": [((), {})],
            "shared until": [((T5,), {"shared": True})],
            "models until": [((T5,), {"model": name}) for name in ("fable", "opus", "sonnet")],
            "models no time": [((), {"model": name}) for name in ("fable", "opus", "sonnet")],
            "unavailable": [((), {"model": name, "reason": "unavailable"}) for name in ("fable", "opus", "sonnet")],
            "paid": [((), {"model": name, "reason": "paid"}) for name in ("fable", "opus", "sonnet")],
        }
        records["paid, then a limit"] = [*records["paid"], ((), {})]
        records["paid, then a shared limit"] = [*records["paid"], ((T5,), {"shared": True})]
        records["a limit, then paid"] = [((), {}), *records["paid"]]
        records["two paid, then a limit"] = [*records["paid"][:2], ((), {})]
        for stage in ("SURVEY", "PLAN", "EXEC"):
            for granted, auto, paused, used in ((True, True, False, 0), (False, True, False, 0), (True, False, False, 0),
                                                (True, True, True, 0), (True, True, False, 3), (True, True, False, 2)):
                for name, made in records.items():
                    with self.subTest(stage=stage, granted=granted, auto=auto, paused=paused, used=used, record=name):
                        self.setUp()
                        at_stage(stage, granted, auto)
                        for args, options in made:
                            self.limit(*args, **options)
                        if paused:
                            self.engine().pause()
                        if used:
                            path = self.root / "projects" / "demo-1" / "state.json"
                            stored = json.loads(path.read_text(encoding="utf-8"))
                            stored["recovery"]["attempts"] = used
                            path.write_text(json.dumps(stored), encoding="utf-8")
                        self.clock.advance(6 * HOUR)
                        shown = self.engine().status()
                        promised = shown.state["waiting"]["recovery"]["mode"] == "automatic"
                        self.assertEqual("a wake-up of a scheduled task, if you created one (none was seen in this run yet)" in shown.text, promised)
                        # Whatever words a promise uses, it stands only where the wake-up goes on.
                        # What is stored outlives the agreement, so it never promises anything.
                        for words in ("a wake-up may try again", "tried again from", "tries again from",
                                      "tries again once"):
                            self.assertFalse(words in shown.text and not promised, (words, shown.text))
                            self.assertNotIn(words, self.state()["wait"]["observation"])
                        try:
                            self.engine(session=WAKE).continue_run()
                            went_on = True
                        except NotContinued:
                            went_on = False
                        self.assertEqual(went_on, promised, shown.text)
                        final = name.startswith("paid") or name.endswith("then paid")
                        self.assertEqual(render.PAID_WAIT[1:] in shown.text, final and not paused, shown.text)
                        if not promised and not final:
                            self.engine(session="session-nine").resume()  # the way out the text names works
                            self.assertIsNone(self.state()["limit"])

    def test_a_wait_for_paid_models_alone_names_the_one_way_out(self) -> None:
        first = self.start(model_strict="opus")
        self.limit(model="opus", reason="paid")
        for _ in range(2):  # resume changes nothing about it, as the text says
            shown = self.note(self.engine().resume())
            self.assertEqual((shown.action["action"], shown.state["wait"]), ("NONE", "WAIT_LIMIT"))
            self.assertIn(render.PAID_WAIT, shown.text)
            for wrong in ("/gvidanto:resume at any time", "only /gvidanto:resume continues",
                          "when the limit resets", "To continue, run /gvidanto:resume"):
                self.assertNotIn(wrong, shown.text)
            self.assertIsNone(shown.state["waiting"]["continue_with"])
        self.assertIn("close this run", (self.root / "projects" / "demo-1" / "STATUS.md").read_text(encoding="utf-8"))
        self.assertEqual(first.action["action"], "SURVEY")
        # With one model that is only unavailable, resume does help, and the text says so.
        self.setUp()
        self.start(model_priority=["opus", "sonnet"])
        self.limit(model="opus", reason="paid")
        self.limit(model="sonnet", reason="unavailable")
        self.assertIn("/gvidanto:resume at any time", self.engine().status().text)
        self.assertEqual(self.models_of(self.note(self.engine().resume()))[0], "sonnet")


class ModelReportTest(Runs):
    """`model-report`: the Manager says that the host refused the model of the action that is out, and nothing else."""

    def report(self, result: Any, session: str | None = "session-one", **changes: Any) -> Any:
        given = {"action": result.action["action"], "revision": result.action["expected_revision"],
                 "model": result.action["inputs"]["model"], "reason": "limit", "until": None, **changes}
        return self.engine(session=session).model_report(
            given["action"], given["revision"], given["model"], given["reason"], given["until"])

    def started_as(self, session: str = "session-one", **request: Any) -> Any:
        return self.note(self.engine(session=session).start(
            {"text": "Add a farewell function", "simulate": True, "project": "demo-1", **request}))

    def test_the_session_that_holds_the_run_falls_back_model_by_model_and_then_waits(self) -> None:
        first = self.started_as()
        on_opus = self.note(self.report(first, until=T5))
        self.assertEqual((on_opus.action["action"], on_opus.action["inputs"]["model"]), ("SURVEY", "opus"))
        self.assertEqual(on_opus.action["inputs"]["action_id"], first.action["inputs"]["action_id"])
        self.assertEqual(self.state()["lease"]["owner"], "session-one")
        on_sonnet = self.note(self.report(on_opus, reason="unavailable"))
        self.assertEqual(on_sonnet.action["inputs"]["model"], "sonnet")
        self.assertEqual([(item["model"], item["reason"], item["until"], item["by"])
                          for item in self.names("model_skipped")],
                         [("fable", "limit", T5, "manager"), ("opus", "unavailable", None, "manager")])
        waiting = self.note(self.report(on_sonnet, reason="paid"))
        self.assertEqual((waiting.action["action"], waiting.state["wait"]), ("NONE", "WAIT_LIMIT"))
        # The wait follows from the reports: it does not count as a record the owner made by hand.
        self.assertEqual([item.get("derived") for item in self.names("limit_recorded")], [True])

    def test_a_session_a_wake_up_started_can_report_once_it_holds_the_run(self) -> None:
        self.to_implement()
        self.clock.advance(3 * 3600)  # the lease of the first session ends
        woken = self.note(self.engine(session="wake-up-session").continue_run())
        self.assertEqual(woken.action["action"], "IMPLEMENT")
        after = self.note(self.report(woken, session="wake-up-session"))
        self.assertEqual((after.action["action"], after.action["inputs"]["model"]), ("IMPLEMENT", "fable"))

    def test_everything_that_does_not_fit_what_is_out_is_refused_and_changes_no_byte(self) -> None:
        first = self.started_as()
        cases = (
            (LeaseHeld, {"session": "session-two"}),
            (UsageError, {"session": None}),
            (StaleRevision, {"revision": first.action["expected_revision"] + 1}),
            (ValidationError, {"revision": -1}),
            (ActionMismatch, {"action": "IMPLEMENT"}),
            (ActionMismatch, {"action": "MERGE"}),
            (ValidationError, {"model": "opus"}),  # a fallback of the policy, but not what this action was issued with
            (ValidationError, {"model": "haiku"}),
            (ValidationError, {"model": "gpt"}),
            (ValidationError, {"reason": "tired"}),
            (ValidationError, {"reason": "paid", "until": T5}),
            (ValidationError, {"until": "soon"}),
        )
        for error, changes in cases:
            with self.subTest(**changes):
                self.assert_refused(error, lambda: self.report(first, **changes))

    def test_a_report_that_comes_twice_or_late_is_refused(self) -> None:
        first = self.started_as()
        on_opus = self.note(self.report(first))
        # The same report again, and one that names the new model but the old revision.
        self.assert_refused(StaleRevision, lambda: self.report(first))
        self.assert_refused(StaleRevision, lambda: self.report(first, model="opus"))
        self.assertEqual(sorted(self.recovery()["skipped"]), ["fable"])
        # Paused, and at a limit: nothing is out.
        self.engine(session="a-terminal").pause()
        self.assert_refused(ActionMismatch, lambda: self.report(on_opus, revision=self.state()["revision"]))
        self.note(self.engine(session="session-one").resume())
        self.engine(session="a-terminal").limit()
        self.assert_refused(LeaseHeld, lambda: self.report(on_opus, revision=self.state()["revision"]))
        # The lease ran out or another session took the run over.
        self.note(self.engine(session="session-two").resume())
        self.assert_refused(LeaseHeld, lambda: self.report(on_opus, revision=self.state()["revision"]))
        self.assertEqual(self.state()["lease"]["owner"], "session-two")

    def test_after_a_save_in_between_one_step_names_the_command_that_is_valid(self) -> None:
        first = self.started_as()
        self.assertEqual(self.engine(session="session-one").hook_session_start("claude-opus-5-6"), "manager_recorded")
        self.assert_refused(StaleRevision, lambda: self.report(first))
        self.assertIn(guide.REPORT_STALE, "\n".join(first.guide))
        again = self.note(self.engine(session="session-one").step())
        self.assertEqual(again.action["inputs"]["model"], "fable")
        self.assertEqual(self.note(self.report(again)).action["inputs"]["model"], "opus")

    def test_the_owner_s_record_of_a_model_moves_no_run_that_nobody_holds(self) -> None:
        """`limit --model` from a terminal: no lease, no agent, no step of the module; resume goes on afterwards."""
        self.started_as()
        self.clock.advance(3 * HOUR)  # the Manager is gone and its lease is over
        shown = self.engine(session="a-terminal").limit(model="fable")
        self.assertIn("read-only", " ".join(shown.guide))
        self.assertNotEqual(leases_module.holder(self.state(), self.clock()), "a-terminal")
        self.assertEqual(self.recovery()["skipped"]["fable"]["reason"], "limit")
        self.assertEqual(self.names("model_switched"), [])
        # The same record again says the same and moves nothing either.
        self.engine(session="a-terminal").limit(model="fable")
        resumed = self.note(self.engine(session="session-two").resume())
        self.assertEqual((resumed.action["action"], self.state()["lease"]["owner"]), ("SURVEY", "session-two"))

    def test_the_owner_s_record_performs_no_pending_step_of_the_module(self) -> None:
        result = self.to_implement()
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        engine = self.engine()
        engine._perform = lambda *args: (_ for _ in ()).throw(KeyboardInterrupt())  # type: ignore[method-assign]
        with self.assertRaises(KeyboardInterrupt):  # killed once the result was saved, before the checks ran
            engine.submit("IMPLEMENT", result.action["expected_revision"], json.dumps({"summary": "bye was added"}))
        self.clock.advance(3 * HOUR)
        stage = self.state()["execution"]["phases"]["P1"]["stage"]
        self.engine(session="a-terminal").limit(model="fable")
        state = self.state()
        self.assertEqual((state["execution"]["phases"]["P1"]["stage"], state["operations"]), (stage, []))

    def test_the_owner_s_answers_need_no_model_and_the_agent_after_them_does(self) -> None:
        first = self.started_as(model_strict="opus")
        asked = self.note(self.engine(session="session-one").submit(
            "SURVEY", first.action["expected_revision"], json.dumps(survey_payload())))
        self.assertEqual(asked.action["action"], "ASK_OWNER")
        still = self.note(self.engine(session="session-one").limit(model="opus"))
        self.assertEqual((still.action["action"], self.state()["limit"]), ("ASK_OWNER", None))
        answers = [{"id": item["id"], "choice": "grant" if item["kind"] == "permission" else "short",
                    "quote": "yes"} for item in still.action["inputs"]["questions"]]
        planned = self.note(self.engine(session="session-one").submit(
            "ASK_OWNER", still.action["expected_revision"], json.dumps({"answers": answers})))
        # The Planner is due now, and the one model of the strict policy is passed over: here the run waits.
        self.assertEqual((planned.action["action"], planned.state["wait"]), ("NONE", "WAIT_LIMIT"))
        self.assertEqual(self.names("model_switched"), [])

    def test_a_save_that_slips_in_after_the_check_wins(self) -> None:
        first = self.started_as()
        engine = self.engine(session="session-one")
        real, raced = engine.store.save, []

        def save(new: dict[str, Any], **options: Any) -> Any:
            if not raced:
                raced.append(1)
                self.engine(session="a-terminal").pause()
            return real(new, **options)

        engine.store.save = save  # type: ignore[method-assign]
        with self.assertRaises(StateError):
            engine.model_report("SURVEY", first.action["expected_revision"], "fable", "paid")
        self.assertEqual((self.recovery()["skipped"], self.state()["pause_requested"]), ({}, True))

    def test_a_strict_run_waits_after_the_report_of_its_one_model(self) -> None:
        strict = self.started_as(model_strict="opus")
        waiting = self.note(self.report(strict))
        self.assertEqual(waiting.state["wait"], "WAIT_LIMIT")
        self.assertEqual(self.names("model_switched"), [])


class EarlierRunTest(Runs):
    """A run started before model policies (schema 6): it names no model and only resume ends its limit."""

    def downgrade(self) -> None:
        path = self.root / "projects" / "demo-1" / "state.json"
        stored = before_schema_7(json.loads(path.read_text(encoding="utf-8")))
        stored["schema"] = 6
        path.write_text(json.dumps(stored), encoding="utf-8")

    def test_a_run_of_schema_6_names_no_model_and_recovers_from_no_limit_by_itself(self) -> None:
        with_policy = self.to_implement()
        self.downgrade()
        result = self.step()
        state = self.state()
        self.assertEqual((state["schema"], state["policy"], state["recovery"]), (9, None, models.new_recovery()))
        inputs = result.action["inputs"]
        self.assertEqual(MODEL_KEYS & set(inputs), set())
        self.assertEqual(set(with_policy.action["inputs"]) - set(inputs), MODEL_KEYS)
        self.assertEqual({key: inputs[key] for key in inputs},
                         {key: with_policy.action["inputs"][key] for key in inputs})
        # The guide of such a run is the guide of every earlier version, sentence for sentence.
        bare = guide.for_action(result.action, launcher_hint=guide.launcher_for(ROOT))
        self.assertEqual(result.guide, bare)
        text = "\n".join(result.guide)
        self.assertNotIn("model", text)
        self.assertIn("Run exactly this command and nothing else: ", text)
        for line in ("Models:", "Recovery after a usage limit", "The Manager's model"):
            self.assertNotIn(line, result.text)
        self.assertNotIn("models", result.state["waiting"])
        # A model cannot be recorded for it, a named Manager model changes nothing, and a limit is the old one.
        self.assert_refused(StateError, lambda: self.engine().limit(model="opus"),
                            "started before model policies", "without --model")
        self.assert_refused(ValidationError, lambda: self.engine().submit(
            "IMPLEMENT", result.action["expected_revision"], json.dumps({"summary": "x"}), model="opus"),
            "only with the result of an agent action of a run that has a model policy")
        named = self.note(self.engine(manager_model="sonnet").step())
        self.assertEqual((named.action["expected_revision"], self.state()["recovery"]["manager"]),
                         (result.action["expected_revision"], None))
        self.assertNotIn("model_notice", named.action["inputs"])
        limited = self.limit(T5)
        self.assertIn(render.NO_WAKEUP, limited.text)
        self.assertNotIn("The limit covers", limited.text)
        self.assertEqual(self.state()["limit"], {"at": self.state()["limit"]["at"], "until": T5,
                                                  "revision": result.action["expected_revision"], "scope": "unknown",
                                                  "source": "owner", "session": None})
        self.clock.advance(48 * HOUR)
        self.refused_wake("waits for the Claude usage limit to reset; the owner continues it with /gvidanto:resume")
        resumed = self.note(self.engine().resume())
        self.assertEqual((resumed.action["action"], resumed.action["inputs"]["action_id"]),
                         ("IMPLEMENT", with_policy.action["inputs"]["action_id"]))
        state = self.state()
        self.assertEqual((state["policy"], state["recovery"]), (None, models.new_recovery()))
        for name in ("limit_recovered", "skips_cleared", "model_switched", "manager_model"):
            self.assertEqual(self.events(name), [])


class StartSettingsTest(Runs):
    """A start takes the saved settings under its own options, and a settings file that cannot be read refuses it."""

    def test_the_options_of_the_run_win_and_the_resolved_values_are_stored(self) -> None:
        self.settings = FakeSettings({
            **FIXED_RULE,
            "models.priority": ["sonnet", "opus"], "recovery.auto": False, "recovery.max_attempts": 2,
            "workflow.merge_method": "rebase", "workflow.target_checks": "required", "limits.fix_rounds": 7,
            "limits.same_error": 4,
        })
        result = self.start(model_priority="opus, haiku", recovery="auto", merge_method="squash",
                            loop={"fix_rounds": 2})
        (project, explicit), = self.settings.calls
        self.assertEqual(project, self.project)
        self.assertEqual(explicit, {"models.priority": ["opus", "haiku"], "recovery.auto": True,
                                    "workflow.merge_method": "squash", "limits.fix_rounds": 2})
        state = self.state()
        self.assertEqual(state["policy"]["models"], {"mode": "custom", "priority": ["opus", "haiku"],
                                                     "return_preferred": True})
        self.assertEqual(state["policy"]["recovery"], {
            "auto": True, "max_attempts": 2, "cooldown_minutes": 60, "intervals": None, "long_interval_minutes": 300,
            "max_wait_days": 7, "reset_margin_minutes": 0})
        self.assertEqual((state["request"]["merge_method"], state["request"]["target_checks"]), ("squash", "required"))
        self.assertEqual(state["loop_limits"], {"same_error": 4, "fix_rounds": 2, "after_analysis": 1})
        self.assertEqual(self.models_of(result), ("opus", ["haiku"]))
        self.assertEqual(self.names("policy_recorded"), [{
            "mode": "custom", "recovery": "auto",
            "origins": {"limits.fix_rounds": "run", "limits.same_error": "user", "models.priority": "run",
                        "recovery.auto": "run", "recovery.max_attempts": "user", "workflow.merge_method": "run",
                        "workflow.target_checks": "user"},
        }])
        self.assertIn("Models: custom order opus, haiku.", result.text)

    def test_without_an_option_the_saved_setting_is_used_and_no_file_is_needed(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "workflow.target_checks": "required", "workflow.merge_method": "auto"})
        self.start()
        self.assertEqual(self.settings.calls[0][1], {})
        self.assertEqual(self.state()["request"]["target_checks"], "required")
        self.assertIsNone(self.state()["request"]["merge_method"])
        # The built-in defaults, with nothing saved anywhere.
        self.setUp()
        self.settings = None
        self.start()
        state = self.state()
        self.assertEqual((state["policy"], state["request"]["target_checks"], state["loop_limits"]),
                         (models.default_policy(), "auto", {"same_error": 2, "fix_rounds": 2, "after_analysis": 1}))

    def test_settings_that_cannot_be_read_refuse_the_start_before_anything_is_written(self) -> None:
        class Unreadable(GvidantoError):
            code = "CONFIG_UNREADABLE"

        self.remember()
        self.settings = FakeSettings(error=Unreadable("the saved settings cannot be read; see config show"))
        with self.assertRaises(Unreadable):
            self.start()
        self.assertFalse(self.root.exists())
        self.assert_untouched()
        # A policy that is not valid is refused as well, whoever resolved it.
        self.settings = FakeSettings({**FIXED_RULE, "models.priority": ["opus", "gpt"]})
        with self.assertRaises(ValidationError) as caught:
            self.start()
        self.assertIn("policy.models.priority", " ".join(caught.exception.problems))
        self.assertFalse(self.root.exists())
        self.settings = FakeSettings({**FIXED_RULE, "workflow.target_checks": "sometimes", "workflow.merge_method": "fast-forward",
                                      "limits.fix_rounds": 0})
        with self.assertRaises(ValidationError) as caught:
            self.start()
        for part in ("workflow.merge_method", "workflow.target_checks", "limits.fix_rounds"):
            self.assertIn(part, " ".join(caught.exception.problems))
        self.assertFalse(self.root.exists())
        # An active run is shown again whatever the settings are now: nothing is resolved for it.
        self.settings = None
        self.start()
        self.settings = FakeSettings(error=Unreadable("still unreadable"))
        self.assertTrue(self.start().action["inputs"]["resumed_existing"])


class WakeUpRecoveryTest(Runs):
    """A wake-up the owner agreed to ends a recorded limit when it may, a bounded number of times."""

    def test_an_unknown_reset_is_retried_after_the_cooldown_and_gives_up_after_the_attempts(self) -> None:
        """Unknown quota, repeated resets: bounded retries, then only the owner continues."""
        result = self.to_implement()
        action_id = result.action["inputs"]["action_id"]
        limited = self.limit()
        self.assertIn("Recovery after a usage limit: automatic within the wake-up agreement.", limited.text)
        self.assertIn("It can end by: /gvidanto:resume at any time; or a wake-up of a scheduled task, if you created one (none was seen in this run yet), "
                      "tried at most 3 times, 60 minutes apart.", limited.text)
        self.clock.advance(30 * 60)
        self.refused_wake("waits at a Claude usage limit", "it is tried again from", "nothing was continued")
        self.assertEqual(self.recovery()["attempts"], 0)
        for attempt in (1, 2, 3):
            self.clock.advance(HOUR)
            woken = self.wake()
            self.assertEqual((woken.action["action"], woken.action["inputs"]["action_id"]), ("IMPLEMENT", action_id))
            self.assertEqual((self.recovery()["attempts"], self.state()["limit"]), (attempt, None))
            self.assertEqual(self.state()["lease"]["owner"], WAKE)
            self.assertIn(f"automatic attempts used: {attempt} of 3", woken.text)
            # The session is limited again at once: the episode goes on with the attempts it has used.
            self.note(self.engine(session=WAKE).limit())
            self.refused_wake("it is tried again from")  # the cooldown counts from the new record
        self.assertEqual([(item["path"], item["attempt"], item["scope"], item["source"], item["until_recorded"])
                          for item in self.names("limit_recovered")],
                         [("wake-up", n, "unknown", "owner", False) for n in (1, 2, 3)])
        self.assertTrue(all(item["waited_seconds"] >= HOUR for item in self.names("limit_recovered")))
        self.clock.advance(HOUR)
        # The fourth eligible wake-up records once that recovery gave up, and continues nothing.
        with self.assertRaises(NotContinued) as caught:
            self.engine(session=WAKE).continue_run()
        self.assertIn("automatic recovery was tried 3 times", str(caught.exception))
        self.assertIn("only the owner continues the run", str(caught.exception))
        state = self.state()
        self.assertEqual((state["recovery"]["exhausted"], state["recovery"]["attempts"], state["wait"]["state"]),
                         (True, 3, "WAIT_LIMIT"))
        self.assertEqual(self.names("recovery_exhausted"), [{"attempts": 3}])
        self.assertEqual(state["wakeups"]["observed"], 3)  # the refused wake-up is not counted as one that continued
        self.clock.advance(48 * HOUR)
        self.refused_wake("automatic recovery was tried 3 times", "it is not tried again")
        self.assertEqual(len(self.names("recovery_exhausted")), 1)
        status = self.engine().status()
        self.assertIn("Recovery after a usage limit: manual (automatic recovery was tried 3 times without a result); "
                      "only /gvidanto:resume continues; automatic attempts used: 3 of 3.", status.text)
        self.assertEqual(status.state["waiting"]["recovery"],
                         {"mode": "manual", "reason": "automatic recovery was tried 3 times without a result",
                          "attempts": 3, "max_attempts": 3, "exhausted": True,
                          "next_try_at": None, "gives_up_at": None, "wakeups_seen": 3})
        self.assertIn(render.NO_WAKEUP, status.text)
        # The owner's resume continues and starts a new row.
        resumed = self.note(self.engine().resume())
        self.assertEqual((resumed.action["action"], resumed.action["inputs"]["action_id"]), ("IMPLEMENT", action_id))
        recovery = self.recovery()
        self.assertEqual((recovery["attempts"], recovery["exhausted"], recovery["last_attempt_at"]), (0, False, None))
        self.assertEqual(len(self.names("limit_cleared")), 1)

    def test_an_accepted_result_starts_a_new_row_of_attempts(self) -> None:
        result = self.to_implement()
        self.limit()
        self.clock.advance(HOUR + 60)
        woken = self.wake()
        self.assertEqual(self.recovery()["attempts"], 1)
        review = self.note(self.engine(session=WAKE).submit(
            "IMPLEMENT", woken.action["expected_revision"], self.implemented(woken)))
        self.assertEqual(review.action["action"], "REVIEW")
        self.assertEqual((self.recovery()["attempts"], self.recovery()["exhausted"]), (0, False))
        self.assertEqual(result.action["inputs"]["action_id"], woken.action["inputs"]["action_id"])

    def implemented(self, result: Any) -> str:
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        return json.dumps({"summary": "bye was added"})

    def test_a_recorded_reset_time_is_when_a_wake_up_tries_again(self) -> None:
        result = self.to_implement()
        limited = self.limit(T5)
        self.assertIn("a wake-up of a scheduled task, if you created one (none was seen in this run yet) once the recorded time has passed", limited.text)
        self.clock.advance(4 * HOUR)
        self.refused_wake("it is tried again from 2030-01-01T05:00:00Z, as recorded",
                          "a recorded time is when Gvidanto tries again, not proof that the limit is over")
        self.clock.advance(HOUR)
        woken = self.wake()
        self.assertEqual(woken.action["inputs"]["action_id"], result.action["inputs"]["action_id"])
        (event,) = self.names("limit_recovered")
        self.assertEqual((event["path"], event["attempt"], event["until_recorded"]), ("wake-up", 1, True))
        self.assertEqual([item["session"] for item in self.events("continued")], [WAKE])
        self.assertEqual(self.state()["wakeups"]["observed"], 1)

    def test_manual_recovery_is_left_to_the_owner(self) -> None:
        result = self.submit(self.start(recovery="manual"), survey_payload())
        result = self.submit(self.submit(self.answer(result), plan_payload()), {})
        self.assertEqual(self.names("policy_recorded")[0]["recovery"], "manual")
        limited = self.limit(T5)
        self.assertIn("Recovery after a usage limit: manual (it is switched off for this run); only /gvidanto:resume "
                      "continues.", limited.text)
        self.assertIn(render.NO_WAKEUP, limited.text)
        self.assertIn("It can end by: /gvidanto:resume at any time.", limited.text)
        self.clock.advance(6 * HOUR)
        self.refused_wake("recovery is manual for this run", "/gvidanto:resume")
        # A wake-up still continues such a run where no limit is in the way.
        self.note(self.engine().resume())
        self.clock.advance(leases_module.AGENT_SECONDS + 1)
        self.assertEqual(self.wake().action["inputs"]["action_id"], result.action["inputs"]["action_id"])

    def test_an_agreement_that_ended_recovers_nothing(self) -> None:
        self.to_implement()
        self.limit(T5)
        self.clock.advance(8 * 24 * HOUR)
        self.refused_wake("the agreement to wake-ups", "ended at", "/gvidanto:resume")
        status = self.engine().status()
        self.assertIn("Recovery after a usage limit: manual (the agreement to wake-ups ended)", status.text)
        self.assertEqual(self.names("limit_recovered"), [])
        self.assertEqual(self.note(self.engine().resume()).action["action"], "IMPLEMENT")

    def test_without_a_recorded_agreement_nothing_recovers_by_itself(self) -> None:
        """Permission is never read from a default: a run nobody agreed wake-ups for stays with its owner."""
        self.to_implement()
        self.limit(T5)
        # The run as one that was never asked about wake-ups: the decision is not on record.
        store = self.store()
        state = store.load("demo-1")
        bare = copy.deepcopy(state)
        bare["grants"] = [item for item in bare["grants"] if item["kind"] != "background"]
        store.save(bare, expected_revision=state["revision"])
        self.clock.advance(6 * HOUR)
        self.refused_wake("no agreement to wake-ups is recorded", "automatic recovery needs that agreement")
        self.assertIn("manual (no agreement to wake-ups is recorded)", self.engine().status().text)

    def test_a_pause_and_a_limit_in_either_order_stay_with_the_owner(self) -> None:
        for first, second in (("pause", "limit"), ("limit", "pause")):
            with self.subTest(first=first):
                self.setUp()
                result = self.to_implement()
                for name in (first, second):
                    self.engine().pause() if name == "pause" else self.engine().limit(T5)
                self.clock.advance(6 * HOUR)
                # The limit is over as recorded; the pause is the owner's and survives it.
                self.refused_wake("is paused", "only the owner continues it")
                state = self.state()
                self.assertEqual((state["pause_requested"], state["limit"]["until"]), (True, T5))
                self.assertEqual(self.names("limit_recovered"), [])
                resumed = self.note(self.engine().resume())
                self.assertEqual(resumed.action["inputs"]["action_id"], result.action["inputs"]["action_id"])
                self.assertEqual((self.state()["pause_requested"], self.state()["limit"]), (False, None))

    def test_a_decision_of_the_owner_behind_the_limit_is_not_answered_by_a_wake_up(self) -> None:
        self.to_implement()
        store = self.store()
        state = store.load("demo-1")
        stopped = copy.deepcopy(state)
        engine_module._block(stopped, "review_blocked", now=self.clock())
        store.save(stopped, expected_revision=state["revision"])
        self.limit(T5)
        self.clock.advance(6 * HOUR)
        self.refused_wake("waits for the owner", engine_module.BLOCKS["review_blocked"].reason)
        self.assertEqual((self.state()["limit"]["until"], self.names("limit_recovered")), (T5, []))

    def test_the_late_result_of_the_agent_issued_before_the_limit_is_taken_at_most_once(self) -> None:
        result = self.to_implement()
        before = result.action["expected_revision"]
        self.limit(T5)
        self.clock.advance(6 * HOUR)
        woken = self.wake()
        self.assertEqual(woken.action["inputs"]["action_id"], result.action["inputs"]["action_id"])
        self.assertGreater(woken.action["expected_revision"], before)
        payload = self.implemented(woken)
        # The agent of the stopped session answers after all: its revision is gone, and so is its lease.
        self.assert_refused(StaleRevision, lambda: self.engine().submit("IMPLEMENT", before, payload))
        done = self.note(self.engine(session=WAKE).submit("IMPLEMENT", woken.action["expected_revision"], payload))
        self.assertEqual(done.action["action"], "REVIEW")
        self.assert_refused(StaleRevision, lambda: self.engine(session=WAKE).submit(
            "IMPLEMENT", woken.action["expected_revision"], payload))
        self.assertEqual(len(self.state()["execution"]["phases"]["P1"]["commits"]), 1)

    def test_the_result_that_came_in_during_the_limit_is_kept_and_the_run_goes_on_after_it(self) -> None:
        result = self.to_implement()
        self.limit(T5)
        taken = self.note(self.engine().submit("IMPLEMENT", result.action["expected_revision"],
                                               self.implemented(result)))
        self.assertEqual((taken.action["action"], taken.state["wait"]), ("NONE", "WAIT_LIMIT"))
        self.clock.advance(6 * HOUR)
        woken = self.wake()
        self.assertEqual(woken.action["action"], "REVIEW")
        self.assertEqual(len(self.state()["execution"]["phases"]["P1"]["commits"]), 1)


class RaceTest(Runs):
    """Two sessions that try at once: one of them saves, the other changes nothing."""

    def racing(self, first: Engine, second: Callable[[], Any]) -> None:
        """``second`` runs to its end right before the first save of ``first``."""
        real_save = first.store.save
        done: list[Any] = []

        def save(state: dict[str, Any], **options: Any) -> dict[str, Any]:
            if not done:
                done.append(second())
            return real_save(state, **options)

        first.store.save = save  # type: ignore[method-assign]

    def limited(self) -> Any:
        result = self.to_implement()
        self.limit(T5)
        self.clock.advance(6 * HOUR)
        return result

    def test_two_wake_ups_at_once_recover_the_limit_once(self) -> None:
        result = self.limited()
        first = self.engine(session="wake-up-one")
        self.racing(first, lambda: self.note(self.engine(session="wake-up-two").continue_run()))
        with self.assertRaises(NotContinued) as caught:
            first.continue_run()
        self.assertIn("was changed by another session while this wake-up read it", str(caught.exception))
        self.assertEqual(len(self.names("limit_recovered")), 1)
        state = self.state()
        self.assertEqual((state["lease"]["owner"], state["recovery"]["attempts"], state["wakeups"]["observed"]),
                         ("wake-up-two", 1, 1))
        self.assertEqual([item["session"] for item in self.events("continued")], ["wake-up-two"])
        self.assertEqual(state["issued"]["id"], result.action["inputs"]["action_id"])
        # A third one finds the run held.
        self.refused_wake("another session holds the run", session="wake-up-three")

    def test_a_wake_up_and_the_owner_s_resume_at_once(self) -> None:
        self.limited()
        first = self.engine(session=WAKE)
        self.racing(first, lambda: self.note(self.engine(session="owner-session").resume()))
        with self.assertRaises(NotContinued):
            first.continue_run()
        self.assertEqual((len(self.names("limit_cleared")), self.names("limit_recovered")), (1, []))
        self.assertEqual((self.state()["lease"]["owner"], self.recovery()["attempts"]), ("owner-session", 0))
        # The other way round: the wake-up saved first, and the owner's resume is refused while it holds the run.
        self.setUp()
        self.limited()
        owner = self.engine(session="owner-session")
        self.racing(owner, lambda: self.note(self.engine(session=WAKE).continue_run()))
        with self.assertRaises(GvidantoError):
            owner.resume()
        self.assertEqual((self.names("limit_cleared"), len(self.names("limit_recovered"))), ([], 1))

    def test_conflicting_leases_leave_a_limited_run_alone(self) -> None:
        self.limited()
        # Somebody resumed and works: the limit is gone, the run is theirs.
        self.note(self.engine(session="owner-session").resume())
        self.refused_wake("another session holds the run")
        self.assert_refused(LeaseHeld, lambda: self.engine(session=WAKE).step())
        self.assertEqual(self.names("limit_recovered"), [])


class FreshCloneTest(Runs):
    """A run kept on a service branch is recovered from a fresh clone, by another session on another model."""

    push = True

    def clone(self) -> Path:
        clone = self.base / "fresh clone"
        real_git(self.base, "clone", "--quiet", str(self.origin), str(clone))
        for key in ("user.name", "user.email"):
            real_git(clone, "config", key, real_git(self.project, "config", "--get", key).strip())
        return clone

    def clone_engine(self, clone: Path, **options: Any) -> Engine:
        options.setdefault("runner", self.runner)
        return Engine(clone, clock=self.clock, ids=self.ids, plugin_root=ROOT, wait_limit=0.0,
                      sleep=lambda seconds: None, **options)

    def test_a_scheduled_session_in_a_fresh_clone_recovers_the_limit_and_sends_nothing_twice(self) -> None:
        """Cross-device recovery: the first checkout is gone for the run, the wake-up is pinned to sonnet."""
        result = self.start(store="branch")
        result = self.submit(self.answer(self.submit(result, survey_payload())), plan_payload())
        result = self.implement(self.submit(result, {}), {"app.py": APP + BYE})
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        project_id = result.state["project_id"]
        store_branch = "gvidanto/_state/main"
        pushed = self.engine().store.load(project_id)
        operations = [(entry["kind"], entry["status"], entry["attempts"]) for entry in pushed["operations"]]
        self.assertEqual(operations, [("push", "done", 1), ("pull_request", "done", 1)])
        self.limit(T5)
        head = self.sha(store_branch, self.origin)
        clone = self.clone()
        # GitHub is one service for every checkout; its simulator keeps the pull requests in a file of
        # the checkout, so the clone gets the same file.
        write(clone / ".gvidanto" / "sim" / "pulls.json",
              (self.root / "sim" / "pulls.json").read_text(encoding="utf-8"))
        wake = lambda **options: self.clone_engine(clone, session="cloud-session", **options)  # noqa: E731
        # Too early, or on a model the run does not list: nothing is written anywhere.
        for options, part in (({"manager_model": "sonnet"}, "it is tried again from 2030-01-01T05:00:00Z"),):
            with self.assertRaises(NotContinued) as caught:
                wake(**options).continue_run()
            self.assertIn(part, str(caught.exception))
        self.clock.advance(6 * HOUR)
        with self.assertRaises(NotContinued) as caught:
            wake(manager_model="claude-haiku-5-5").continue_run()
        self.assertIn("runs on haiku, which is not among the models of the run", str(caught.exception))
        self.assertEqual(self.sha(store_branch, self.origin), head)
        self.assertFalse((clone / ".gvidanto" / "projects").exists())

        woken = self.note(wake(manager_model="sonnet").continue_run())
        self.assertEqual((woken.action["action"], woken.action["inputs"]["action_id"]),
                         ("REVIEW", result.action["inputs"]["action_id"]))
        self.assertIn("This session runs on sonnet; the run prefers opus for the Manager.",
                      woken.action["inputs"]["model_notice"])
        self.assertEqual(woken.action["inputs"]["model"], "fable")  # the Reviewer's model follows the policy
        stored = self.engine().store.load(project_id)
        self.assertEqual((stored["limit"], stored["lease"]["owner"], stored["recovery"]["attempts"]),
                         (None, "cloud-session", 1))
        manager = stored["recovery"]["manager"]
        self.assertEqual((manager["model"], manager["source"], manager["session"]),
                         ("sonnet", "reported", "cloud-session"))
        events = self.clone_engine(clone).store.events(project_id)
        recovered = [item for item in events if item["event"] == "limit_recovered"]
        self.assertEqual([(item["path"], item["attempt"], item["until_recorded"]) for item in recovered],
                         [("wake-up", 1, True)])
        self.assertEqual([item["event"] for item in events if item["event"] in ("work_restored", "continued")],
                         ["work_restored", "continued"])
        # Nothing of the phase was sent a second time: the same push, the same pull request.
        self.assertEqual([(entry["kind"], entry["status"], entry["attempts"]) for entry in stored["operations"]],
                         operations)
        self.assertEqual(len([item for item in events if item["event"] == "write_intended"]), 2)
        # The first checkout comes back: its session does not hold the run any more.
        self.assert_refused(LeaseHeld, lambda: self.engine().step())
        # The review goes in from the clone, and a second wake-up of another session finds the run held.
        done = self.note(wake(manager_model="sonnet").submit(
            "REVIEW", woken.action["expected_revision"], json.dumps(report(woken.action["inputs"], "PASS")),
            model="fable"))
        self.assertIn(done.action["action"], ("NONE", "ESCALATE"), done.action)
        with self.assertRaises(NotContinued):
            self.clone_engine(clone, session="another-cloud").continue_run()
        after = self.engine().store.load(project_id)
        self.assertEqual([(entry["kind"], entry["status"], entry["attempts"]) for entry in after["operations"]
                          if entry["kind"] in ("push", "pull_request")], operations)
        self.assertEqual(after["recovery"]["attempts"], 0)


class StageTest(MergeScenario):
    """A limit at each stage of a phase, then recovery by a wake-up: one push, one pull request, one merge."""

    #: Where the limit is recorded: before an action of phase P1 is performed or issued (so: before and
    #: after the implementation, the verification, the pull request, the review, the gate, the merge and the
    #: check after it), right before the intent of one of its external writes is stored (after the push and
    #: before the pull request is created, between the gate's decision and the merge request), and after the
    #: phase is done.
    STAGES = ("PREPARE_PHASE", "IMPLEMENT", "VERIFY", "OPEN_PR", "INTENT:push", "INTENT:pull_request", "REVIEW",
              "MERGE_CHECK", "MERGE", "INTENT:merge", "POST_MERGE", "END")

    def run_with_a_limit_before(self, stage: str) -> None:
        hit: list[str] = []
        real_issue, real_perform, real_intend = Engine._issue, Engine._perform, Engine._intend

        def intend(engine: Engine, state: dict[str, Any], key: str, kind: str, phase_id: str, intent: Any,
                   now: str) -> None:
            if stage == f"INTENT:{kind}" and phase_id == "P1" and not hit:
                hit.append(stage)
                self.engine(session="a-terminal").limit(T5)
            # The intent is saved on the revision that was read: after the record of the limit it is
            # refused, and nothing is sent.
            return real_intend(engine, state, key, kind, phase_id, intent, now)

        def limit_once(engine: Engine, name: str, phase: Any) -> bool:
            wanted = (name == stage and phase == "P1") or (stage == "END" and name == "PREPARE_PHASE" and phase == "P2")
            if hit or not wanted:
                return False
            hit.append(name)
            self.engine(session="a-terminal").limit(T5)
            return True

        def perform(engine: Engine, state: dict[str, Any], pending: Any) -> None:
            if limit_once(engine, pending.name, pending.phase_id):
                return None  # nothing of the action was done: the loop reads the limited run next
            return real_perform(engine, state, pending)

        def issue(engine: Engine, state: dict[str, Any], pending: Any, extra: dict[str, Any],
                  choice: Any = None) -> Any:
            if limit_once(engine, pending.name, pending.phase_id):
                return engine._step(extra)
            return real_issue(engine, state, pending, extra, choice)

        session = ["session-one"]
        flaky = lambda: self.engine(session=session[0])  # noqa: E731
        with mock.patch.object(Engine, "_perform", perform), mock.patch.object(Engine, "_issue", issue), \
                mock.patch.object(Engine, "_intend", intend):
            result = self.note(flaky().start({"text": "Add bye", "simulate": True, "project": "demo-1"},
                                             local_remote_push=True))
            result = self.note(flaky().submit("SURVEY", result.action["expected_revision"],
                                              json.dumps(survey_payload(permissions=self.rights))))
            result = self.answer_as(flaky(), result)
            result = self.note(flaky().submit("PLAN", result.action["expected_revision"],
                                              json.dumps(two_phase_plan())))
            result = self.drive(result, flaky=flaky)
            self.assertEqual(hit, ["PREPARE_PHASE" if stage == "END" else stage])
            self.sent_before = [(entry["kind"], entry["status"]) for entry in self.state()["operations"]]
            self.assertEqual((result.action["action"], result.state["wait"]), ("NONE", "WAIT_LIMIT"), stage)
            limited = self.state()
            self.assertEqual((limited["limit"]["until"], limited["lease"]["owner"]), (T5, None))
            self.clock.advance(6 * HOUR)
            session[0] = WAKE
            result = self.drive(self.note(self.engine(session=WAKE).continue_run()), flaky=flaky)
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON), stage)

    def answer_as(self, engine: Engine, result: Any) -> Any:
        answers = []
        for question in result.action["inputs"]["questions"]:
            if question["kind"] == "permission":
                answers.append({"id": question["id"], "choice": "grant", "quote": f"I grant {question['permission']}"})
            else:
                answers.append({"id": question["id"], "choice": "short", "quote": "Take short"})
        return self.note(engine.submit("ASK_OWNER", result.action["expected_revision"],
                                       json.dumps({"answers": answers})))

    def test_a_limit_at_each_stage_of_a_phase_is_recovered_without_a_second_push_pull_request_or_merge(self) -> None:
        for stage in self.STAGES:
            with self.subTest(stage=stage):
                self.setUp()
                self.run_with_a_limit_before(stage)
                state = self.state()
                self.assertEqual({key: item["stage"] for key, item in state["execution"]["phases"].items()},
                                 {"P1": "DONE", "P2": "DONE"})
                # The journal of external writes: each one intended once, sent once and done.
                operations = [(entry["kind"], entry["phase_id"], entry["status"], entry["attempts"])
                              for entry in state["operations"]]
                # One entry for each write. A limit between the push and the pull request finds the push sent
                # and its result not yet saved: the same commit is pushed to the same branch once more, which
                # changes nothing on the remote. No other write is ever sent twice.
                again = 2 if stage == "INTENT:pull_request" else 1
                self.assertEqual(operations, [
                    ("push", "P1", "done", again), ("pull_request", "P1", "done", 1), ("merge", "P1", "done", 1),
                    ("push", "P2", "done", 1), ("pull_request", "P2", "done", 1), ("merge", "P2", "done", 1),
                ])
                one = state["execution"]["phases"]["P1"]
                self.assertEqual(self.sha(one["branch"], self.origin), one["head_sha"])
                self.assertEqual(len(one["commits"]), 1)
                intents = [item["key"] for item in self.events("write_intended")]
                self.assertEqual((len(set(intents)), len(intents)), (6, 5 + again))
                self.assertEqual([(item["number"], item["merged"]) for item in self.pulls()], [(1, True), (2, True)])
                self.assertEqual(len(self.first_parents()), 2)  # two merges on the target, no more
                self.assertEqual(len(self.events("limit_recovered")), 1)
                self.assertEqual(self.git(self.origin, "show", "main:app.py"), APP + BYE)


class NoPaidContinuationTest(Runs):
    """Gvidanto never continues on paid usage: no code path sets or reads a billing or credit setting."""

    #: What a setting of paid usage would be named; none of these may appear as an identifier of the module.
    FORBIDDEN = re.compile(
        r"usage[-_ ]?credits?\b|extra[-_ ]?usage|\bbilling|\boverage|ANTHROPIC_API_KEY", re.IGNORECASE)

    def test_no_source_sets_reads_or_spends_paid_usage(self) -> None:
        allowed = {
            # The kind of a hook's error is a closed word that is journalled, never acted on.
            "billing_error",
        }
        for path in sorted((ROOT / "gvidanto").glob("*.py")):
            code = self.code_only(path.read_text(encoding="utf-8"))
            for match in self.FORBIDDEN.finditer(code):
                line = code[code.rfind("\n", 0, match.start()) + 1:code.find("\n", match.end())]
                if any(word in line for word in allowed):
                    continue
                self.fail(f"{path.name} names a setting of paid usage outside a sentence for a person: {line.strip()}")

    @staticmethod
    def code_only(source: str) -> str:
        """The source without its strings, docstrings and comments: only names the program acts on."""
        import io
        import tokenize

        kept = []
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type in (tokenize.COMMENT, tokenize.STRING) or token.type == getattr(tokenize, "FSTRING_MIDDLE", -1):
                kept.append(" ")
            else:
                kept.append(token.string)
            if token.type in (tokenize.NEWLINE, tokenize.NL):
                kept.append("\n")
        return " ".join(kept)

    def test_the_guide_tells_the_manager_never_to_accept_paid_usage(self) -> None:
        result = self.to_implement()
        self.assertIn(guide.NO_PAID_USAGE, result.guide)
        self.assertIn("Never accept a prompt to enable or to spend paid usage credits", guide.NO_PAID_USAGE)
        # A model that would need paid credits is recorded and passed over, and nothing ever brings it back.
        on_opus = self.limit(model="fable", reason="paid")
        self.assertEqual(self.models_of(on_opus), ("opus", ["sonnet"]))
        self.assertIn(guide.NO_PAID_USAGE, on_opus.guide)
        self.clock.advance(365 * 24 * HOUR)
        self.assertEqual(self.models_of(self.note(self.engine().resume())), ("opus", ["sonnet"]))
        self.assertEqual(self.recovery()["skipped"]["fable"]["reason"], "paid")
        # The right "paid" of a run is about paid builds of the repository and is not touched by any of this.
        self.assertEqual([item for item in self.state()["grants"] if item["kind"] == "paid"], [])

    def test_the_only_settings_of_recovery_are_the_documented_ones(self) -> None:
        self.assertEqual(sorted(models.default_policy()["recovery"]),
                         ["auto", "cooldown_minutes", "intervals", "long_interval_minutes", "max_attempts",
                          "max_wait_days", "reset_margin_minutes"])
        self.assertEqual(sorted(models.new_recovery()),
                         ["attempts", "exhausted", "issue", "last_attempt_at", "last_models", "manager", "since", "skipped",
                          "step", "waited"])
        self.assertEqual(recovery_module.INTERRUPTION_KINDS.count("billing_error"), 1)
