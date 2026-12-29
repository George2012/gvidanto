"""Tests of the offline demo and of the scripted roles (P1-AC9, P1-AC4, P3-AC8, P3-AC10).

The demo is run twice for the whole module, once for each fictional owner,
in directories whose names hold a space and non-ASCII letters. Every test
reads what these two runs left behind: the Git history of the sandbox, the
simulated pull requests and the stored state.
"""

from __future__ import annotations

import contextlib
import copy
import io
import itertools
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Iterator, Sequence
from unittest import mock

import _support  # noqa: F401
from _support import FakeClock, real_git, run_launcher

from gvidanto import cli, demo, proc, review, scripted, workspace
from gvidanto.errors import NotPermitted, ProjectError, UsageError

SEQUENCE = [
    "SURVEY", "ASK_OWNER", "PLAN", "PLAN_REVIEW", "SHOW_PLAN", "IMPLEMENT", "REVIEW", "REVIEW", "IMPLEMENT", "REVIEW", "REVIEW",
    "IMPLEMENT", "REVIEW", "REVIEW", "NONE",
]
#: Both owners decide who may export which rows: the changes are about access, so every round has two reviews.
SEQUENCES = {"A": SEQUENCE, "B": SEQUENCE}
BRANCH = "gvidanto/demo/p1"
BRANCH_2 = "gvidanto/demo/p2"
REGRESSION = {"A": "test_empty_result_keeps_header", "B": "test_empty_result_gives_message"}
HEAD = "c" * 40

#: answer set -> (result, transcript, sandbox directory)
RUNS: dict[str, tuple[demo.DemoResult, str, Path]] = {}


@contextlib.contextmanager
def owner_settings(home: Path) -> Iterator[None]:
    """Settings of an owner that would refuse every start if they were read (F21); they stay as they are."""
    home.mkdir()
    (home / "config.json").write_text("{ damaged", encoding="utf-8")
    with mock.patch.dict(os.environ, {"GVIDANTO_CONFIG_HOME": str(home)}):
        yield
    if [path.name for path in home.iterdir()] != ["config.json"]:
        raise AssertionError("the demo wrote into the settings of the owner")


def setUpModule() -> None:
    top = Path(tempfile.mkdtemp(prefix="gvidanto демо é ")).resolve()
    unittest.addModuleCleanup(workspace.remove_tree, top)
    for answers in ("A", "B"):
        out = io.StringIO()
        counter = itertools.count(1)

        def ids(counter: Any = counter) -> str:
            return f"review-{next(counter):04d}"

        box = top / f"box {answers}"
        with owner_settings(top / f"settings {answers}"):
            result = demo.run(box, answers=answers, out=out, clock=FakeClock(), ids=ids)
        RUNS[answers] = (result, out.getvalue(), box)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def criteria_for(answers: str) -> list[dict[str, Any]]:
    """The criteria of the first phase as the scripted Planner writes them for one owner."""
    given = [{"id": name, "choice": choice} for name, (choice, _) in scripted.ANSWER_SETS[answers].items()]
    return scripted.plan({"answers": given})["phases"][0]["criteria"]


def first_two_rounds(result: demo.DemoResult) -> list[dict[str, Any]]:
    """The first report of each of the two review rounds of P1."""
    return [next(item for item in result.reviews if (item["phase_id"], item["round"]) == ("P1", number))
            for number in (1, 2)]


class DemoCase(unittest.TestCase):
    answers = "A"

    def setUp(self) -> None:
        self.result, self.transcript, self.box = RUNS[self.answers]
        self.project = self.box / "project"
        self.origin = self.box / "origin.git"
        # The first report of each round of P1, and both of the one round of P2.
        self.first, _, self.second, _, self.third, self.fourth = self.result.reviews
        phases = self.result.state["execution"]["phases"]
        self.one, self.two = phases["P1"], phases["P2"]

    def git(self, *args: str) -> str:
        return real_git(self.project, *args)

    def origin_git(self, *args: str) -> str:
        return real_git(self.box, f"--git-dir={self.origin}", *args)

    def show(self, sha: str, path: str) -> str:
        return self.git("show", f"{sha}:{path}")


class SequenceTest(DemoCase):
    """Two phases from the request to their merges (P1-AC9, P3-AC8)."""

    def test_the_run_goes_from_the_request_to_both_merges(self) -> None:
        for answers in ("A", "B"):
            result = RUNS[answers][0]
            self.assertEqual(result.problems, [])
            self.assertTrue(result.ok)
            self.assertEqual([item["action"] for item in result.actions], SEQUENCES[answers])
            self.assertEqual([item["n"] for item in result.actions], list(range(1, len(SEQUENCES[answers]) + 1)))
            last = result.actions[-1]
            self.assertEqual((last["actor"], last["phase_id"], last["reason"]), ("none", None, "every phase is done"))
            revisions = [item["revision"] for item in result.actions]
            self.assertEqual(revisions, sorted(revisions))
            phases = result.state["execution"]["phases"]
            self.assertEqual([(phases[name]["stage"], phases[name]["post_merge"]["status"]) for name in ("P1", "P2")],
                             [("DONE", "PASS"), ("DONE", "PASS")])
            # Nobody continued the run by hand between the phases: no stop, no owner, no resume.
            self.assertNotIn("ESCALATE", [item["action"] for item in result.actions])
            self.assertEqual(len(result.reconciled), 2)

    def test_the_second_phase_passes_its_first_review_and_is_merged(self) -> None:
        """P3-AC10: a first review without findings is a pass, and the pull request is merged."""
        self.assertEqual((self.third["phase_id"], self.third["round"], self.third["verdict"], self.third["findings"]),
                         ("P2", 1, "PASS", []))
        self.assertEqual((self.third["pr"], self.two["pr"]), (2, 2))
        self.assertEqual(self.two["reviews"][-1]["head_sha"], self.two["merge"]["head"])
        # The change of P2 is about who may download, so its round has two reviews of the same commits by two runs.
        self.assertEqual([(item["risk"], item["pass"], item["passes"]) for item in self.result.reviews],
                         [("sensitive", 1, 2), ("sensitive", 2, 2)] * 3)
        for key in ("phase_id", "round", "verdict", "findings", "pr", "head_sha", "base_sha"):
            self.assertEqual(self.fourth[key], self.third[key], key)
        self.assertNotEqual(self.fourth["review_run"], self.third["review_run"])
        directory = self.project / ".gvidanto" / "projects" / demo.PROJECT_ID / "reviews" / "P2"
        self.assertEqual(sorted(path.name for path in (directory / self.third["head_sha"]).iterdir()),
                         ["1-p1.json", "1-p2.json"])
        # P2 began on the target that already held the merge of P1.
        self.assertEqual(self.two["base_sha"], self.one["merge"]["merge_sha"])
        self.assertEqual(self.third["base_sha"], self.one["merge"]["merge_sha"])
        self.origin_git("merge-base", "--is-ancestor", self.one["merge"]["merge_sha"], f"refs/heads/{BRANCH_2}")
        download = self.origin_git("show", "main:tests/test_download.py")
        self.assertIn("def test_the_file_equals_the_expected_data(self):", download)
        self.assertIn("def test_empty_result_keeps_header(self):", self.origin_git("show", "main:tests/test_export.py"))

    def test_the_second_review_is_another_run_on_another_commit_of_the_same_pull_request(self) -> None:
        self.assertEqual((self.first["round"], self.second["round"]), (1, 2))
        self.assertEqual((self.first["review_run"], self.second["review_run"]), ("review-0001", "review-0003"))
        self.assertEqual((self.first["verdict"], self.second["verdict"]), ("CHANGES_REQUESTED", "PASS"))
        self.assertEqual((self.first["findings"], self.second["findings"]), (["R1"], []))
        self.assertNotEqual(self.first["head_sha"], self.second["head_sha"])
        self.assertEqual((self.first["pr"], self.second["pr"]), (1, 1))
        self.assertEqual(self.first["base_sha"], self.second["base_sha"])
        # The history agrees: two commits on the phase branch, the second on top of the first.
        self.assertEqual(self.git("rev-parse", f"{BRANCH}~1").strip(), self.first["head_sha"])
        self.assertEqual(self.git("rev-parse", BRANCH).strip(), self.second["head_sha"])
        self.assertEqual(self.git("rev-parse", f"{BRANCH}~2").strip(), self.first["base_sha"])
        # One pull request for each phase, both merged, read from the file of the simulator itself.
        stored = json.loads((self.project / ".gvidanto" / "sim" / "pulls.json").read_text(encoding="utf-8"))
        self.assertEqual(
            [(item["number"], item["head_ref"], item["base_ref"], item["state"], item["merged"])
             for item in stored["pulls"]],
            [(1, BRANCH, "main", "closed", True), (2, BRANCH_2, "main", "closed", True)],
        )
        self.assertEqual(self.result.pulls, stored["pulls"])
        # Both reports are stored under the commit they are about.
        directory = self.project / ".gvidanto" / "projects" / demo.PROJECT_ID / "reviews" / "P1"
        for review_made, number in ((self.first, 1), (self.second, 2)):
            report = json.loads((directory / review_made["head_sha"] / f"{number}-p1.json").read_text(encoding="utf-8"))
            self.assertEqual((report["head_sha"], report["verdict"]), (review_made["head_sha"], review_made["verdict"]))

    def test_the_fix_commit_adds_the_regression_test(self) -> None:
        for answers in ("A", "B"):
            result, _, box = RUNS[answers]
            first, second = first_two_rounds(result)
            name = REGRESSION[answers]
            self.assertEqual(result.regression_test, f"tests/test_export.py::{name}")
            changed = real_git(box / "project", "diff", "--name-only", first["head_sha"], second["head_sha"])
            self.assertEqual(sorted(changed.split()), ["reports/export.py", "tests/test_export.py"])
            before = real_git(box / "project", "show", f"{first['head_sha']}:tests/test_export.py")
            after = real_git(box / "project", "show", f"{second['head_sha']}:tests/test_export.py")
            self.assertNotIn(name, before)
            self.assertIn(f"    def {name}(self):", after)

    def run_test(self, directory: Path, name: str) -> proc.Completed:
        return proc.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-k", name],
            cwd=str(directory),
            env=proc.base_env({"PYTHONDONTWRITEBYTECODE": "1"}),
        )

    def test_the_regression_test_fails_before_the_fix_and_passes_after_it(self) -> None:
        for answers in ("A", "B"):
            result, _, box = RUNS[answers]
            first, second = first_two_rounds(result)
            name = REGRESSION[answers]
            for label, code_from, passes in (("before", first, False), ("after", second, True)):
                with self.subTest(answers=answers, code=label):
                    with tempfile.TemporaryDirectory(prefix="gvidanto regression ") as tmp:
                        work = Path(tmp)
                        project = box / "project"
                        write(work / "reports" / "__init__.py", "")
                        # The test of the fix commit, against the export of one of the two commits.
                        write(
                            work / "reports" / "export.py",
                            real_git(project, "show", f"{code_from['head_sha']}:reports/export.py"),
                        )
                        write(
                            work / "tests" / "test_export.py",
                            real_git(project, "show", f"{second['head_sha']}:tests/test_export.py"),
                        )
                        done = self.run_test(work, name)
                    self.assertIn("Ran 1 test", done.stderr)
                    self.assertEqual(done.returncode == 0, passes, done.stderr)
                    self.assertIn("OK" if passes else "FAILED (", done.stderr)

    def test_the_checks_ran_on_both_commits(self) -> None:
        record = self.result.state["execution"]["phases"]["P1"]
        directory = self.project / ".gvidanto" / "projects" / demo.PROJECT_ID
        seen = []
        for item in record["verifications"]:
            stored = json.loads((directory / item["file"]).read_text(encoding="utf-8"))
            seen.append((item["sha"], item["status"], stored["checks"][0]["counts"]["passed"]))
        # One test of the screen, three of the export, and the regression test in the second commit.
        self.assertEqual(seen, [(self.first["head_sha"], "PASS", 4), (self.second["head_sha"], "PASS", 5)])
        # After each merge the same checks ran on the target; P2 adds the two tests of the download.
        after = [(record["post_merge"]["target_sha"], record["post_merge"]["status"],
                  record["post_merge"]["checks"][0]["counts"]["passed"]) for record in (self.one, self.two)]
        self.assertEqual(after, [(self.one["merge"]["merge_sha"], "PASS", 5), (self.two["merge"]["merge_sha"], "PASS", 7)])
        self.assertEqual([(item["sha"], item["status"]) for item in self.two["verifications"]],
                         [(self.third["head_sha"], "PASS")])

    def test_the_target_holds_both_merges_and_the_users_files_are_left_alone(self) -> None:
        base = self.first["base_sha"]
        merges = [self.two["merge"]["merge_sha"], self.one["merge"]["merge_sha"]]
        # The origin's target gained exactly the two merges, in the order of the phases, and nothing twice.
        self.assertEqual(self.origin_git("rev-list", "--first-parent", f"{base}..main").split(), merges)
        self.assertEqual(self.origin_git("rev-parse", "main").strip(), merges[0])
        # The user's own checkout of the target is not moved: only the remote-tracking branch follows.
        self.assertEqual(self.git("rev-parse", "refs/heads/main").strip(), base)
        self.assertEqual(self.git("rev-parse", "refs/remotes/origin/main").strip(), merges[0])
        self.assertEqual(self.origin_git("rev-parse", f"refs/heads/{BRANCH}").strip(), self.second["head_sha"])
        self.assertEqual(self.origin_git("rev-parse", f"refs/heads/{BRANCH_2}").strip(), self.third["head_sha"])
        self.assertEqual(
            sorted(self.origin_git("for-each-ref", "--format=%(refname)", "refs/heads").split()),
            [f"refs/heads/{BRANCH}", f"refs/heads/{BRANCH_2}", "refs/heads/main"],
        )
        # The work was done in the phase work tree: the project directory still shows the first commit.
        self.assertFalse((self.project / "reports" / "export.py").exists())
        self.assertEqual(self.git("status", "--porcelain").strip(), "")
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD").strip(), "main")
        self.assertEqual(self.git("log", "-1", "--format=%an <%ae>", BRANCH).strip(), "Demo Author <demo@example.invalid>")

    def test_the_documents_of_the_run_are_written(self) -> None:
        directory = self.project / ".gvidanto" / "projects" / demo.PROJECT_ID
        plan = (directory / "PLAN.md").read_text(encoding="utf-8")
        decisions = (directory / "DECISIONS.md").read_text(encoding="utf-8")
        status = (directory / "STATUS.md").read_text(encoding="utf-8")
        for criterion in self.result.criteria:
            self.assertIn(criterion["text"], plan)
        self.assertIn("Keep the headers when the result is empty.", decisions)
        self.assertIn("All 2 phases done", status)
        for record in (self.one, self.two):
            self.assertIn(record["merge"]["merge_sha"], status)

    def test_the_transcript_names_the_roles_as_scripted(self) -> None:
        lines = self.transcript.splitlines()
        self.assertEqual(lines[0], "Offline demo with scripted roles, answer set A. Nothing leaves this machine.")
        numbered = [line for line in lines if line[:2].strip().isdigit() and line[2:4] == ". "]
        for number, name in enumerate(SEQUENCE, start=1):
            self.assertTrue(numbered[number - 1].startswith(f"{number:>2}. {name} "), numbered[number - 1])
        # The module's own actions are printed in between, in the order they happened.
        module = [line.split()[2] for line in lines if line.startswith("      module ")]
        one_phase = ["VERIFY", "OPEN_PR", "MERGE_CHECK", "MERGE", "POST_MERGE"]
        self.assertEqual(
            module,
            ["PREPARE_PHASE", "VERIFY", "OPEN_PR", "VERIFY", "OPEN_PR", "MERGE_CHECK", "MERGE", "POST_MERGE",
             "PREPARE_PHASE", *one_phase],
        )
        merged = [line for line in lines if " MERGE " in line]
        self.assertTrue(merged[0].endswith(f"merge commit {self.one['merge']['merge_sha'][:12]}"), merged[0])
        self.assertIn("Summary (scripted roles: no agent was started, nothing left this machine)", lines)
        self.assertIn(f"  P1 review 1:    1 of 2 (sensitive change), CHANGES_REQUESTED on "
                      f"{self.first['head_sha'][:12]} by run review-0001, findings: R1", lines)
        self.assertIn(f"  P1 review 2:    2 of 2 (sensitive change), PASS on {self.second['head_sha'][:12]} by run "
                      "review-0004", lines)
        self.assertIn(f"  P2 review 1:    1 of 2 (sensitive change), PASS on {self.third['head_sha'][:12]} by run "
                      "review-0005", lines)
        self.assertIn(f"  P2 review 1:    2 of 2 (sensitive change), PASS on {self.third['head_sha'][:12]} by run "
                      "review-0006", lines)
        for phase_id, record in (("P1", self.one), ("P2", self.two)):
            self.assertIn(f"  origin:           {phase_id}: squash merge {record['merge']['merge_sha'][:12]} is on "
                          "main of the origin", lines)
        self.assertEqual(lines[-1], "Result: OK")
        summary = self.result.to_dict()
        self.assertEqual((summary["ok"], summary["scripted"], summary["roles"]), (True, True, "scripted"))
        self.assertEqual(summary["stopped_at"]["action"], "NONE")
        self.assertEqual([(item["phase"], item["method"], item["after_merge"]) for item in summary["merges"]],
                         [("P1", "squash", "PASS"), ("P2", "squash", "PASS")])
        self.assertGreater(summary["commands"], 20)
        json.dumps(summary)


class ClaimsTest(DemoCase):
    """The demo reports a failure when a run does not show what it claims."""

    def doctored(self, **changes: Any) -> list[str]:
        result = copy.deepcopy(self.result)
        result.problems = []
        for name, change in changes.items():
            change(getattr(result, name))
        demo.check_claims(result, self.project)
        return result.problems

    def test_the_real_run_has_no_problem(self) -> None:
        self.assertEqual(self.doctored(), [])

    def test_every_broken_claim_is_named(self) -> None:
        same_run = self.doctored(reviews=lambda reviews: reviews[2].update(review_run=reviews[0]["review_run"]))
        self.assertEqual(same_run, ["two reviews came from the same review run"])
        swapped = self.doctored(reviews=lambda reviews: [item.update(verdict="CHANGES_REQUESTED")
                                                         for item in reviews[2:4]])
        self.assertEqual(swapped, ["expected a finding and then a pass, saw CHANGES_REQUESTED and CHANGES_REQUESTED"])
        other_pull = self.doctored(reviews=lambda reviews: [item.update(pr=2) for item in reviews[2:4]])
        self.assertEqual(other_pull, ["the fix did not stay in the one pull request of the phase"])
        two_pulls = self.doctored(pulls=lambda pulls: pulls.append(dict(pulls[0])))
        self.assertEqual(two_pulls[0], "the fix did not stay in the one pull request of the phase")
        self.assertTrue(two_pulls[1].startswith("expected exactly the two pull requests of the phases, both merged"))
        rounds = "[('P1', 1), ('P1', 2), ('P2', 1)]"
        one_review = self.doctored(reviews=lambda reviews: reviews.pop())
        self.assertEqual(one_review, ["expected three review rounds, two of P1 and one of P2; saw 6 review actions "
                                      f"and 5 reports in the rounds {rounds}"])
        no_second_phase = self.doctored(reviews=lambda reviews: reviews.__delitem__(slice(4, 6)))
        self.assertEqual(no_second_phase, ["expected three review rounds, two of P1 and one of P2; saw 6 review "
                                           "actions and 4 reports in the rounds [('P1', 1), ('P1', 2)]"])
        not_at_end = self.doctored(actions=lambda actions: actions[-1].update(action="REVIEW"))
        self.assertEqual(not_at_end, ["expected three review rounds, two of P1 and one of P2; saw 7 review actions "
                                      f"and 6 reports in the rounds {rounds}"])
        # Two reviews of one round are two runs that look at the same commits, one after the other.
        self.assertEqual(self.doctored(reviews=lambda reviews: reviews[5].update(review_run=reviews[4]["review_run"])),
                         ["two reviews came from the same review run"])
        self.assertEqual(self.doctored(reviews=lambda reviews: reviews[5].update(head_sha=reviews[0]["head_sha"])),
                         ["the reviews of round 1 of P2 looked at different commits",
                          f"the checks did not pass on the reviewed commit {self.first['head_sha'][:12]}"])
        self.assertEqual(self.doctored(reviews=lambda reviews: reviews[5].update({"pass": 1})),
                         ["round 1 of P2 did not get its 2 review(s)"])
        self.assertEqual(self.doctored(reviews=lambda reviews: reviews[5].update(verdict="CHANGES_REQUESTED")),
                         ["the scripted reviews of round 1 of P2 do not agree"])

        def both_fail(reviews: list[dict[str, Any]]) -> None:
            for item in reviews[4:]:
                item.update(verdict="CHANGES_REQUESTED")

        failed_first = self.doctored(reviews=both_fail)
        self.assertEqual(failed_first, ["expected the second phase to pass its first review, saw CHANGES_REQUESTED"])
        unchecked = self.doctored(
            state=lambda state: state["execution"]["phases"]["P1"]["verifications"][1].update(status="FAIL")
        )
        self.assertEqual(
            unchecked, [f"the checks did not pass on the reviewed commit {self.second['head_sha'][:12]}"] * 2
        )

    def test_a_second_review_of_the_same_commit_shows_no_fix(self) -> None:
        def same_commit(reviews: list[dict[str, Any]]) -> None:
            for item in reviews[2:4]:
                item.update(head_sha=reviews[0]["head_sha"], snapshot_dir=reviews[0]["snapshot_dir"])

        problems = self.doctored(reviews=same_commit)
        self.assertEqual(
            problems,
            [
                "the second review did not get a new commit",
                "the fix commit did not add the regression test test_empty_result_keeps_header",
            ],
        )

    def test_a_run_that_stops_elsewhere_is_a_problem(self) -> None:
        def stops_early(actions: list[dict[str, Any]]) -> None:
            actions.append(dict(actions[-1], action="IMPLEMENT"))

        self.assertEqual(self.doctored(actions=stops_early),
                         ["the run did not end with every phase merged but stopped at IMPLEMENT"])

    def test_the_origin_is_reconciled_with_the_run(self) -> None:
        """P3-AC8: the end state of the simulated origin is read, not assumed."""

        def phase(name: str, change: Any) -> Any:
            return lambda state: change(state["execution"]["phases"][name])

        cases = [
            (phase("P2", lambda record: record["merge"].update(merge_sha=self.one["merge"]["merge_sha"])),
             "the target branch of the origin does not end with the merge of P1 and then of P2"),
            (phase("P2", lambda record: record.update(base_sha=self.first["base_sha"])),
             "phase P2 did not start from the target with the merge of P1 on it"),
            (phase("P2", lambda record: record.update(branch=BRANCH)),
             "the origin has other branches than the target and the two phase branches"),
            (phase("P1", lambda record: record["post_merge"].update(status="FAIL")),
             "phase P1 is not merged and checked on the target"),
            (lambda state: state["operations"].append(dict(
                next(entry for entry in state["operations"] if entry["kind"] == "merge"), attempts=2)),
             "the journal does not show one merge request for each phase"),
        ]
        for change, problem in cases:
            with self.subTest(problem=problem):
                found = self.doctored(state=change)
                self.assertTrue(any(item.startswith(problem) for item in found), found)
        unmerged = self.doctored(pulls=lambda pulls: pulls[1].update(merged=False, state="open"))
        self.assertTrue(unmerged[0].startswith("expected exactly the two pull requests of the phases, both merged"))
        # A branch the run does not know about on the origin is found too.
        extra = "refs/heads/stray"
        self.origin_git("update-ref", extra, self.first["base_sha"])
        try:
            self.assertTrue(self.doctored()[0].startswith("the origin has other branches"))
        finally:
            self.origin_git("update-ref", "-d", extra)
        self.assertEqual(self.doctored(), [])


class AnswersTest(unittest.TestCase):
    """Two owners, two plans (P1-AC4)."""

    def test_two_owners_get_different_criteria(self) -> None:
        a, b = RUNS["A"][0], RUNS["B"][0]
        texts_a = {item["id"]: item["text"] for item in a.criteria}
        texts_b = {item["id"]: item["text"] for item in b.criteria}
        self.assertEqual(sorted(texts_a), ["P1-AC1", "P1-AC2", "P1-AC3", "P1-AC4"])
        self.assertEqual(sorted(texts_b), sorted(texts_a))
        differing = sorted(name for name in texts_a if texts_a[name] != texts_b[name])
        self.assertEqual(differing, ["P1-AC1", "P1-AC2", "P1-AC4"])
        self.assertEqual(texts_a["P1-AC4"], "An empty result gives a file that holds only the header row.")
        self.assertEqual(texts_b["P1-AC4"], "An empty result gives no file: the export answers 'No data to export'.")
        # The later phase follows the answers too, and so does the stored plan.
        later_a = [item["text"] for item in a.state["plan"]["phases"][1]["criteria"]]
        later_b = [item["text"] for item in b.state["plan"]["phases"][1]["criteria"]]
        self.assertNotEqual(later_a, later_b)
        self.assertEqual([phase["id"] for phase in a.state["plan"]["phases"]], ["P1", "P2"])
        stored = {item["id"]: item["text"] for item in a.state["plan"]["phases"][0]["criteria"]}
        self.assertEqual(stored, texts_a)

    def test_the_answers_are_recorded_with_the_owners_words(self) -> None:
        for answers in ("A", "B"):
            state = RUNS[answers][0].state
            product = {item["id"]: item for item in state["questions"] if item["kind"] == "product"}
            for name, (choice, words) in scripted.ANSWER_SETS[answers].items():
                self.assertEqual((product[name]["answer"]["choice"], product[name]["answer"]["quote"]), (choice, words))
                self.assertEqual(product[name]["status"], "resolved")
            rights = sorted(item["permission"] for item in state["questions"] if item["kind"] == "permission")
            self.assertEqual(rights, ["background", "merge", "pull_request", "push", "rewrite", "run_checks"])
            # The scripted owner runs the demonstration in one go: manual operation, in so many words (D-098).
            decided = {item["kind"]: (item["decision"], item["expires_at"]) for item in state["grants"]}
            self.assertEqual(decided["background"], ("refused", None))
            self.assertEqual(decided["merge"][0], "granted")

    def test_an_unknown_owner_is_refused_before_anything_is_built(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto demo ") as tmp:
            target = Path(tmp) / "box"
            with self.assertRaises(UsageError):
                demo.run(target, answers="C", out=io.StringIO())
            self.assertFalse(target.exists())

    def test_a_directory_that_is_in_use_is_refused(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto demo ") as tmp:
            write(Path(tmp) / "kept.txt", "something of the user\n")
            with self.assertRaises(ProjectError):
                demo.run(tmp, out=io.StringIO())
            self.assertEqual(sorted(os.listdir(tmp)), ["kept.txt"])


class Recorder:
    """An inner runner that only records what reaches it."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, argv: Sequence[str], **options: Any) -> proc.Completed:
        self.calls.append((list(argv), options))
        return proc.Completed(tuple(argv), 0, "", "")


class LocalOnlyTest(unittest.TestCase):
    """Nothing of the demo can leave the machine."""

    def test_the_github_cli_and_remote_addresses_never_run(self) -> None:
        inner = Recorder()
        guard = demo.LocalOnly(inner)
        refused = [
            ["gh", "api", "user"],
            ["gh.exe", "auth", "status"],
            [os.path.join("somewhere", "GH.EXE"), "api", "user"],
            ["git", "fetch", "https://example.invalid/example/reports.git"],
            ["git", "clone", "http://example.invalid/example/reports.git", "copy"],
            ["git", "push", "ssh://example.invalid/example/reports.git", "main"],
            ["git", "remote", "add", "origin", "git@example.invalid:example/reports.git"],
            ["git", "-c", "url.https://example.invalid/.insteadOf=x", "status"],
        ]
        for argv in refused:
            with self.subTest(argv=argv):
                with self.assertRaises(NotPermitted):
                    guard(argv)
        self.assertEqual((inner.calls, guard.calls), ([], 0))

    def test_a_local_command_runs_without_the_users_git_configuration(self) -> None:
        inner = Recorder()
        guard = demo.LocalOnly(inner)
        guard(["git", "status"], cwd="here")
        own = {"ONLY": "this"}
        guard(["git", "status"], env=own)
        self.assertEqual(guard.calls, 2)
        (first_argv, first), (_, second) = inner.calls
        self.assertEqual(first_argv, ["git", "status"])
        self.assertEqual(first["cwd"], "here")
        self.assertEqual(first["env"]["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(first["env"]["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(first["env"]["GIT_TERMINAL_PROMPT"], "0")
        # An environment the module made itself (the one of a check or of a hook)
        # keeps its values and gets the same isolation.
        self.assertEqual(second["env"]["ONLY"], "this")
        self.assertEqual(second["env"]["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(second["env"]["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(own, {"ONLY": "this"})


class SnapshotCase(unittest.TestCase):
    def snapshot(self, answers: str, *, fixed: bool, tests_fixed: bool | None = None, checks: Any = "PASS") -> dict[str, Any]:
        """A snapshot as the engine lays it out, written by hand."""
        tmp = tempfile.TemporaryDirectory(prefix="gvidanto snapshot é ")
        self.addCleanup(tmp.cleanup)
        top = Path(tmp.name)
        chosen = {name: choice for name, (choice, _) in scripted.ANSWER_SETS[answers].items()}
        write(top / "tree" / "reports" / "export.py", scripted.export_source(chosen, fixed=fixed))
        write(
            top / "tree" / "tests" / "test_export.py",
            scripted.test_source(chosen, fixed=fixed if tests_fixed is None else tests_fixed),
        )
        if checks is not None:
            content = checks if isinstance(checks, dict) else {"status": checks, "sha": HEAD}
            write(top / "checks.json", json.dumps(content))
        return {
            "snapshot_dir": str(top),
            "pr": 7,
            "base_sha": "b" * 40,
            "head_sha": HEAD,
            "round": 1,
            "pass": 1,
            "review_run": "run-1",
        }

    def review(self, answers: str, inputs: dict[str, Any]) -> dict[str, Any]:
        criteria = criteria_for(answers)
        report = scripted.Reviewer(inputs["review_run"]).review(inputs, criteria)
        # Whatever the stand-in says must be a report the module accepts for exactly this request.
        review.validate_report(
            report,
            phase_id="P1",
            pr=inputs["pr"],
            base_sha=inputs["base_sha"],
            head_sha=inputs["head_sha"],
            round=inputs["round"],
            criteria=criteria,
            review_pass=inputs["pass"],
        )
        return report


class ScriptedReviewerTest(SnapshotCase):
    """The verdict follows the files of the snapshot, not the number of the round."""

    def test_the_planted_defect_is_found_where_it_is(self) -> None:
        for answers in ("A", "B"):
            with self.subTest(answers=answers):
                inputs = self.snapshot(answers, fixed=False)
                report = self.review(answers, inputs)
                self.assertEqual(report["verdict"], "CHANGES_REQUESTED")
                source = (Path(inputs["snapshot_dir"]) / "tree" / "reports" / "export.py").read_text(encoding="utf-8")
                line = source.splitlines().index('        return ""') + 1
                (finding,) = report["findings"]
                self.assertEqual(
                    (finding["id"], finding["severity"], finding["blocking"], finding["path"], finding["line"]),
                    ("R1", "major", True, "reports/export.py", line),
                )
                self.assertIn(REGRESSION[answers], finding["expected"])
                results = {item["id"]: item["result"] for item in report["criteria"]}
                self.assertEqual(
                    results, {"P1-AC1": "PASS", "P1-AC2": "PASS", "P1-AC3": "PASS", "P1-AC4": "FAIL"}
                )

    def test_the_same_files_get_the_same_verdict_in_any_round(self) -> None:
        for round_number in (1, 2, 5):
            broken = self.snapshot("A", fixed=False)
            broken["round"] = round_number
            self.assertEqual(self.review("A", broken)["verdict"], "CHANGES_REQUESTED")
            fixed = self.snapshot("A", fixed=True)
            fixed["round"] = round_number
            report = self.review("A", fixed)
            self.assertEqual((report["verdict"], report["findings"], report["unverified"]), ("PASS", [], []))
            self.assertEqual({item["result"] for item in report["criteria"]}, {"PASS"})

    def test_a_fix_without_its_test_is_not_enough(self) -> None:
        report = self.review("A", self.snapshot("A", fixed=True, tests_fixed=False))
        self.assertEqual(report["verdict"], "CHANGES_REQUESTED")
        (finding,) = report["findings"]
        self.assertEqual((finding["path"], finding["line"]), ("tests/test_export.py", 1))
        self.assertIn("test_empty_result_keeps_header", finding["reproduce"])

    def test_a_test_without_the_fix_is_not_enough(self) -> None:
        report = self.review("A", self.snapshot("A", fixed=False, tests_fixed=True))
        self.assertEqual(report["verdict"], "CHANGES_REQUESTED")
        self.assertEqual(report["findings"][0]["path"], "reports/export.py")

    def test_a_plan_for_the_other_owner_is_reviewed_against_its_own_criteria(self) -> None:
        # The files of owner A do not meet what owner B asked for.
        inputs = self.snapshot("A", fixed=True)
        report = scripted.Reviewer("run-1").review(inputs, criteria_for("B"))
        self.assertEqual(report["verdict"], "CHANGES_REQUESTED")
        failed = sorted(item["id"] for item in report["criteria"] if item["result"] == "FAIL")
        self.assertEqual(failed, ["P1-AC1", "P1-AC2", "P1-AC4"])
        self.assertEqual([item["id"] for item in report["findings"]], ["R1", "R2", "R3"])

    def test_without_passing_checks_of_this_commit_nothing_is_approved(self) -> None:
        for checks in ("FAIL", "ABSENT", None, {"status": "PASS", "sha": "d" * 40}, {"status": "PASS"}, "not json"):
            with self.subTest(checks=checks):
                inputs = self.snapshot("A", fixed=True, checks=None if checks == "not json" else checks)
                if checks == "not json":
                    write(Path(inputs["snapshot_dir"]) / "checks.json", "{ not json")
                report = self.review("A", inputs)
                self.assertEqual(report["verdict"], "BLOCKED")
                self.assertEqual({item["result"] for item in report["criteria"]}, {"UNVERIFIED"})
                self.assertEqual(report["findings"], [])
                self.assertEqual(len(report["unverified"]), 1)


class ScriptedDownloadReviewTest(unittest.TestCase):
    """The scripted Reviewer of phase P2 reads the files too: no test, or the wrong data, is a finding."""

    def review(self, answers: str, files: dict[str, str]) -> dict[str, Any]:
        tmp = tempfile.TemporaryDirectory(prefix="gvidanto snapshot é ")
        self.addCleanup(tmp.cleanup)
        top = Path(tmp.name)
        for name, text in files.items():
            write(top / "tree" / name, text)
        write(top / "checks.json", json.dumps({"status": "PASS", "sha": HEAD}))
        given = [{"id": name, "choice": choice} for name, (choice, _) in scripted.ANSWER_SETS[answers].items()]
        criteria = scripted.plan({"answers": given})["phases"][1]["criteria"]
        inputs = {"snapshot_dir": str(top), "pr": 8, "base_sha": "b" * 40, "head_sha": HEAD, "round": 1, "pass": 2}
        report = scripted.Reviewer("run-1").review(inputs, criteria)
        review.validate_report(report, phase_id="P2", pr=8, base_sha="b" * 40, head_sha=HEAD, round=1,
                               criteria=criteria, review_pass=2)
        return report

    def files(self, answers: str) -> dict[str, str]:
        chosen = {name: choice for name, (choice, _) in scripted.ANSWER_SETS[answers].items()}
        return {scripted.DOWNLOAD_FILE: scripted._DOWNLOAD,
                scripted.DOWNLOAD_TEST_FILE: scripted.download_test_source(chosen)}

    def test_the_work_of_the_phase_passes(self) -> None:
        for answers in ("A", "B"):
            report = self.review(answers, self.files(answers))
            self.assertEqual((report["phase_id"], report["verdict"], report["findings"]), ("P2", "PASS", []))

    def test_a_missing_test_or_the_data_of_the_other_owner_is_a_finding(self) -> None:
        missing = self.files("A")
        missing[scripted.DOWNLOAD_TEST_FILE] = missing[scripted.DOWNLOAD_TEST_FILE].replace(
            "test_the_download_refuses_a_user", "helper")
        report = self.review("A", missing)
        self.assertEqual((report["verdict"], [item["result"] for item in report["criteria"]]),
                         ("CHANGES_REQUESTED", ["PASS", "FAIL"]))
        report = self.review("A", self.files("B"))
        self.assertEqual([item["result"] for item in report["criteria"]], ["FAIL", "PASS"])
        report = self.review("A", {scripted.DOWNLOAD_TEST_FILE: self.files("A")[scripted.DOWNLOAD_TEST_FILE]})
        self.assertEqual([item["result"] for item in report["criteria"]], ["FAIL", "FAIL"])


class ScriptedRolesTest(unittest.TestCase):
    def test_the_owner_answers_what_is_asked_and_grants_in_words(self) -> None:
        questions = [
            {"id": "Q4", "kind": "product"},
            {"id": "G-push", "kind": "permission", "permission": "push"},
        ]
        self.assertEqual(
            scripted.owner_answers(questions, "B"),
            {
                "answers": [
                    {"id": "Q4", "choice": "message", "quote": "Show a message, do not make a file."},
                    {"id": "G-push", "choice": "grant", "quote": "Yes, push is allowed in this sandbox."},
                ]
            },
        )
        with self.assertRaises(UsageError):
            scripted.owner_answers([{"id": "Q9", "kind": "product"}], "A")
        with self.assertRaises(UsageError):
            scripted.owner_answers(questions, "C")

    def test_the_planner_refuses_an_answer_it_has_no_plan_for(self) -> None:
        given = [{"id": name, "choice": choice} for name, (choice, _) in scripted.ANSWER_SETS["A"].items()]
        self.assertEqual([phase["id"] for phase in scripted.plan({"answers": given})["phases"]], ["P1", "P2"])
        for wrong in ({"id": "Q3", "choice": "xlsx"}, {"id": "Q3", "text": "PDF"}, {"id": "Q3", "delegated": True}):
            other = [item for item in given if item["id"] != "Q3"] + [wrong]
            with self.assertRaises(UsageError) as caught:
                scripted.plan({"answers": other})
            self.assertIn("Q3", caught.exception.message)
        with self.assertRaises(UsageError):
            scripted.plan({"answers": given[:3]})

    def test_the_first_pass_differs_from_the_fix_only_in_the_empty_result(self) -> None:
        for answers, mark in (("A", ""), ("B", "    if not rows:\n        raise NoData(NO_DATA)\n")):
            chosen = {name: choice for name, (choice, _) in scripted.ANSWER_SETS[answers].items()}
            first = scripted.export_source(chosen, fixed=False)
            fixed = scripted.export_source(chosen, fixed=True)
            self.assertEqual(first.replace('    if not rows:\n        return ""\n', mark), fixed)
            self.assertNotEqual(first, fixed)
            names_first = [line for line in scripted.test_source(chosen, fixed=False).splitlines() if "def test" in line]
            names_fixed = [line for line in scripted.test_source(chosen, fixed=True).splitlines() if "def test" in line]
            self.assertEqual(len(names_first), 3)
            self.assertEqual(names_fixed, names_first + [f"    def {REGRESSION[answers]}(self):"])

    def test_the_roles_refuse_a_phase_they_have_no_script_for(self) -> None:
        with self.assertRaises(UsageError):
            scripted.choices_of([{"id": "P2-AC1", "text": "The download refuses a user without access."}])
        with self.assertRaises(UsageError):
            scripted.download_choices([{"id": "P2-AC1", "text": "The download refuses a user without access."}])
        with self.assertRaises(UsageError):
            scripted.phase_of([{"id": "P3-AC1", "text": "Something else."}])

    def test_the_second_phase_follows_the_answers_too(self) -> None:
        for answers in ("A", "B"):
            given = [{"id": name, "choice": choice} for name, (choice, _) in scripted.ANSWER_SETS[answers].items()]
            criteria = scripted.plan({"answers": given})["phases"][1]["criteria"]
            chosen = scripted.download_choices(criteria)
            self.assertEqual(chosen, {name: scripted.ANSWER_SETS[answers][name][0] for name in ("Q1", "Q2")})
            self.assertEqual(scripted.phase_of(criteria), "P2")
        expected = {
            ("everyone", "all_pages"): b"id,owner,amount\n1,ada,10\n3,ada,30\n4,ada,40\n",
            ("everyone", "current_page"): b"id,owner,amount\n4,ada,40\n",
            ("admins", "all_pages"): b"id,owner,amount\n1,ada,10\n2,bob,20\n3,ada,30\n4,ada,40\n",
            ("admins", "current_page"): b"id,owner,amount\n3,ada,30\n4,ada,40\n",
        }
        for (who, rows), data in expected.items():
            with self.subTest(who=who, rows=rows):
                self.assertEqual(scripted.expected_download({"Q1": who, "Q2": rows}), data)


class FailureTest(unittest.TestCase):
    """A run that does not show what it claims ends as a failure, also for the caller."""

    def test_a_broken_claim_fails_the_run(self) -> None:
        def planted(result: demo.DemoResult, project: Path, runner: Any = None) -> None:
            self.assertTrue((Path(project) / ".gvidanto" / "sim" / "pulls.json").is_file())
            result.problems.append("planted for the test")

        out = io.StringIO()
        with mock.patch.object(demo, "check_claims", planted):
            result = demo.run(answers="A", out=out)
        self.assertEqual((result.ok, result.problems), (False, ["planted for the test"]))
        lines = out.getvalue().splitlines()
        self.assertIn("  PROBLEM:          planted for the test", lines)
        self.assertEqual(lines[-1], "Result: FAILED")
        self.assertIs(result.to_dict()["ok"], False)
        self.assertFalse(result.sandbox.exists())

    def test_the_command_reports_a_failed_run_with_exit_code_1(self) -> None:
        failed = demo.DemoResult(answers="A", sandbox=Path("nowhere"), kept=False, problems=["planted for the test"])
        passed = demo.DemoResult(answers="A", sandbox=Path("nowhere"), kept=False)
        for arguments in (["demo"], ["demo", "--json"]):
            for result, code in ((failed, 1), (passed, 0)):
                with self.subTest(arguments=arguments, code=code):
                    out = io.StringIO()
                    with mock.patch.object(demo, "run", return_value=result) as run:
                        with contextlib.redirect_stdout(out):
                            self.assertEqual(cli.main(arguments), code)
                    self.assertEqual(run.call_count, 1)
                    if "--json" in arguments:
                        self.assertEqual(json.loads(out.getvalue())["ok"], code == 0)

    def test_the_command_passes_its_options_on(self) -> None:
        passed = demo.DemoResult(answers="B", sandbox=Path("nowhere"), kept=True)
        with mock.patch.object(demo, "run", return_value=passed) as run:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["demo", "--answers", "B", "--keep", "some directory"]), 0)
        self.assertEqual(run.call_args.args, ("some directory",))
        self.assertEqual(run.call_args.kwargs["answers"], "B")


class CommandTest(unittest.TestCase):
    """``gvidanto demo`` in a child process, as a user starts it."""

    def test_one_command_runs_the_demo_and_removes_its_sandbox(self) -> None:
        done = run_launcher("demo", "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        summary = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual((summary["ok"], summary["scripted"], summary["answers"], summary["kept"]), (True, True, "A", False))
        self.assertEqual([item["action"] for item in summary["actions"]], SEQUENCE)
        self.assertEqual([item["verdict"] for item in summary["reviews"]], ["CHANGES_REQUESTED"] * 2 + ["PASS"] * 4)
        self.assertEqual([item["merged"] for item in summary["pull_requests"]], [True, True])
        self.assertEqual(summary["problems"], [])
        self.assertFalse(os.path.exists(summary["sandbox"]))

    def test_wrong_usage_and_a_directory_in_use(self) -> None:
        self.assertEqual(run_launcher("demo", "--answers", "C").returncode, 2)
        self.assertEqual(run_launcher("demo", "--unknown").returncode, 2)
        with tempfile.TemporaryDirectory(prefix="gvidanto demo ") as tmp:
            write(Path(tmp) / "kept.txt", "something of the user\n")
            done = run_launcher("demo", "--keep", tmp)
            self.assertEqual(done.returncode, 1)
            self.assertIn("new or empty directory", done.stderr.decode("utf-8"))
            self.assertEqual(sorted(os.listdir(tmp)), ["kept.txt"])


if __name__ == "__main__":
    unittest.main()
