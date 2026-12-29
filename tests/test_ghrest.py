"""The GitHub interface over REST (P2-AC1): typed facts in, a fixed list of writes out."""

from __future__ import annotations

import json
import unittest
from typing import Any, Sequence

import _support  # noqa: F401
from _support import FakeRunner, gh_method, gh_path, gh_query, gh_reply, is_gh_api

from gvidanto import errors
from gvidanto.ghapi import GhTransport, RepoRef
from gvidanto.ghrest import MAX_BODY, RestGitHub
from gvidanto.github import GitHub, RequiredCheck

REPO = RepoRef("github.com", "octo", "demo")
BASE = "repos/octo/demo"
HEAD_SHA = "a" * 40
BASE_SHA = "b" * 40
OTHER_SHA = "c" * 40


def pull_json(number: int = 7, **changes: Any) -> dict[str, Any]:
    """A pull request as the REST API returns it, reduced to the fields that matter."""
    data: dict[str, Any] = {
        "number": number,
        "state": "open",
        "draft": False,
        "merged": False,
        "mergeable": None,
        "mergeable_state": "unknown",
        "merge_commit_sha": None,
        "title": "Add the export",
        "body": "What changed.",
        "html_url": f"https://github.com/octo/demo/pull/{number}",
        "user": {"login": "octo-dev"},
        "head": {"ref": "gvidanto/p-1/ph-1", "sha": HEAD_SHA, "repo": {"full_name": "octo/demo"}},
        "base": {"ref": "main", "sha": BASE_SHA, "repo": {"full_name": "octo/demo"}},
    }
    data.update(changes)
    return data


class Server:
    """Answers ``gh api`` calls from a table of ``(method, path)``."""

    def __init__(self) -> None:
        self.runner = FakeRunner()
        self.routes: dict[tuple[str, str], Any] = {}
        self.runner.on(is_gh_api, self._reply)
        # Most callers may not read whether Actions are switched on.
        self.add("GET", "actions/permissions", gh_reply(403, {"message": "Resource not accessible by integration"}))

    def add(self, method: str, path: str, reply: Any) -> "Server":
        self.routes[(method, f"{BASE}/{path}" if path else BASE)] = reply
        return self

    def _reply(self, argv: Sequence[str]) -> Any:
        key = (gh_method(argv), gh_path(argv))
        if key not in self.routes:
            raise AssertionError(f"unexpected request: {key}")
        reply = self.routes[key]
        return reply(argv) if callable(reply) else reply

    @property
    def github(self) -> RestGitHub:
        return RestGitHub(REPO, GhTransport("github.com", runner=self.runner))

    def requests(self) -> list[tuple[str, str]]:
        return [(gh_method(call.argv), gh_path(call.argv)) for call in self.runner.calls]


class InterfaceTest(unittest.TestCase):
    def test_the_adapter_is_an_implementation_of_the_interface(self) -> None:
        self.assertIsInstance(Server().github, GitHub)

    def test_both_implementations_offer_every_operation_with_the_same_parameters(self) -> None:
        import inspect

        from gvidanto.sim import SimGitHub

        operations = [name for name, value in vars(GitHub).items() if callable(value) and not name.startswith("_")]
        self.assertGreaterEqual(len(operations), 14)
        for name in operations:
            wanted = list(inspect.signature(getattr(GitHub, name)).parameters)
            for implementation in (RestGitHub, SimGitHub):
                with self.subTest(operation=name, implementation=implementation.__name__):
                    found = list(inspect.signature(getattr(implementation, name)).parameters)
                    self.assertEqual(found, wanted)


class PullTest(unittest.TestCase):
    def test_an_open_pull_request_becomes_typed_facts(self) -> None:
        server = Server().add("GET", "pulls/7", gh_reply(200, pull_json()))
        pull = server.github.get_pull(7)
        self.assertEqual(
            (pull.number, pull.state, pull.draft, pull.merged, pull.head_ref, pull.head_sha, pull.base_ref, pull.base_sha),
            (7, "open", False, False, "gvidanto/p-1/ph-1", HEAD_SHA, "main", BASE_SHA),
        )
        # "Not computed yet" is not "mergeable".
        self.assertIsNone(pull.mergeable)
        self.assertEqual((pull.mergeable_state, pull.head_repo, pull.base_repo, pull.author),
                         ("unknown", "octo/demo", "octo/demo", "octo-dev"))

    def test_who_merged_a_pull_request_is_read_from_it(self) -> None:
        for said, wanted in (({"login": "maria"}, "maria"), (None, None)):
            merged = pull_json(state="closed", merged=True, merge_commit_sha=OTHER_SHA, merged_by=said)
            server = Server().add("GET", "pulls/7", gh_reply(200, merged))
            self.assertEqual(server.github.get_pull(7).merged_by, wanted)

    def test_a_merged_pull_request_and_a_deleted_head_repository(self) -> None:
        merged = pull_json(state="closed", merged=True, merge_commit_sha=OTHER_SHA, mergeable_state="unknown")
        merged["head"]["repo"] = None
        pull = Server().add("GET", "pulls/7", gh_reply(200, merged)).github.get_pull(7)
        self.assertEqual((pull.state, pull.merged, pull.merge_commit_sha, pull.head_repo), ("closed", True, OTHER_SHA, None))

    def test_a_list_item_has_no_merged_field_and_the_time_of_the_merge_decides(self) -> None:
        item = pull_json(state="closed", merged_at="2030-01-01T00:00:00Z")
        del item["merged"]
        pull = Server().add("GET", "pulls/7", gh_reply(200, item)).github.get_pull(7)
        self.assertTrue(pull.merged)

    def test_an_answer_with_an_unexpected_shape_is_never_read_as_a_fact(self) -> None:
        cases = {
            "unknown state": pull_json(state="merged"),
            "short sha": pull_json(head={"ref": "x", "sha": "abc", "repo": {"full_name": "octo/demo"}}),
            "no base": {key: value for key, value in pull_json().items() if key != "base"} | {"base": None},
            "another repository": pull_json(base={"ref": "main", "sha": BASE_SHA, "repo": {"full_name": "evil/demo"}}),
            "number as text": pull_json(number="7"),  # type: ignore[arg-type]
        }
        for name, body in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(errors.MalformedResponse):
                    Server().add("GET", "pulls/7", gh_reply(200, body)).github.get_pull(7)

    def test_a_number_that_is_not_a_number_sends_nothing(self) -> None:
        server = Server()
        for bad in (0, -1, True, "7", 1.5, None):
            with self.subTest(bad=bad), self.assertRaises(errors.UsageError):
                server.github.get_pull(bad)  # type: ignore[arg-type]
        self.assertEqual(server.requests(), [])


class FindTest(unittest.TestCase):
    def test_the_filter_is_sent_and_every_field_is_compared_again(self) -> None:
        fork = pull_json(3)
        fork["head"]["repo"] = {"full_name": "stranger/demo"}
        other_base = pull_json(4)
        other_base["base"]["ref"] = "release"
        closed = pull_json(5, state="closed")
        server = Server()
        server.add("GET", "pulls", gh_reply(200, [fork, other_base, closed, pull_json(9), pull_json(8)]))
        server.add("GET", "pulls/8", gh_reply(200, pull_json(8, mergeable=True, mergeable_state="clean")))
        pull = server.github.find_pull("gvidanto/p-1/ph-1", "main")
        assert pull is not None
        self.assertEqual((pull.number, pull.mergeable), (8, True))
        query = gh_query(server.runner.calls[0].argv)
        self.assertEqual((query["state"], query["head"], query["base"]), ("open", "octo:gvidanto/p-1/ph-1", "main"))
        self.assertEqual({method for method, _ in server.requests()}, {"GET"})

    def test_closed_ones_are_found_only_when_asked_and_an_open_one_comes_first(self) -> None:
        older, newer = pull_json(5, state="closed"), pull_json(7, state="closed")
        server = Server()
        server.add("GET", "pulls", gh_reply(200, [older, newer]))
        server.add("GET", "pulls/7", gh_reply(200, pull_json(7, state="closed")))
        pull = server.github.find_pull("gvidanto/p-1/ph-1", "main", closed=True)
        assert pull is not None
        self.assertEqual((pull.number, pull.state), (7, "closed"))
        self.assertEqual(gh_query(server.runner.calls[0].argv)["state"], "all")
        server = Server()
        server.add("GET", "pulls", gh_reply(200, [newer, pull_json(9)]))
        server.add("GET", "pulls/9", gh_reply(200, pull_json(9)))
        self.assertEqual(server.github.find_pull("gvidanto/p-1/ph-1", "main", closed=True).number, 9)  # type: ignore[union-attr]
        server = Server().add("GET", "pulls", gh_reply(200, [older]))
        self.assertIsNone(server.github.find_pull("gvidanto/p-1/ph-1", "main"))

    def test_no_pull_request_of_this_repository_is_none(self) -> None:
        fork = pull_json(3)
        fork["head"]["repo"] = {"full_name": "stranger/demo"}
        server = Server().add("GET", "pulls", gh_reply(200, [fork]))
        self.assertIsNone(server.github.find_pull("gvidanto/p-1/ph-1", "main"))

    def test_a_name_that_is_not_a_branch_sends_nothing(self) -> None:
        server = Server()
        for head, base in (("--upload-pack=x", "main"), ("a..b", "main"), ("ok", "main?x=1"), ("", "main")):
            with self.subTest(head=head, base=base), self.assertRaises(errors.UsageError):
                server.github.find_pull(head, base)
        self.assertEqual(server.requests(), [])


class WriteTest(unittest.TestCase):
    def test_a_pull_request_is_created_with_its_text_on_standard_input(self) -> None:
        title = "Fix `$(rm -rf ~)` --force; echo"
        body = "line one\n--input=/etc/passwd\n{owner} \"quoted\""
        server = Server().add("POST", "pulls", gh_reply(201, pull_json(11, title=title, body=body)))
        pull = server.github.create_pull("gvidanto/p-1/ph-1", "main", title, body)
        self.assertEqual((pull.number, pull.title, pull.body), (11, title, body))
        (call,) = server.runner.calls
        self.assertEqual(
            json.loads(call.input or ""),
            {"title": title, "head": "gvidanto/p-1/ph-1", "base": "main", "body": body, "draft": False},
        )
        # Nothing a person wrote is an argument of the command.
        self.assertFalse([part for part in call.argv if "rm -rf" in part or "passwd" in part or "{owner}" in part])
        self.assertIn("--input", call.argv)

    def test_an_existing_pull_request_is_a_conflict_and_other_refusals_stay_what_they_are(self) -> None:
        exists = {"message": "Validation Failed", "errors": [
            {"resource": "PullRequest", "code": "custom", "message": "A pull request already exists for octo:gvidanto/p-1/ph-1."}
        ]}
        server = Server().add("POST", "pulls", gh_reply(422, exists))
        with self.assertRaises(errors.Conflict):
            server.github.create_pull("gvidanto/p-1/ph-1", "main", "T", "B")
        nothing = {"message": "Validation Failed", "errors": [
            {"resource": "PullRequest", "code": "custom", "message": "No commits between main and gvidanto/p-1/ph-1"}
        ]}
        server = Server().add("POST", "pulls", gh_reply(422, nothing))
        with self.assertRaises(errors.Unprocessable) as caught:
            server.github.create_pull("gvidanto/p-1/ph-1", "main", "T", "B")
        self.assertNotIsInstance(caught.exception, errors.Conflict)
        self.assertEqual(caught.exception.detail, ["PullRequest custom No commits between main and gvidanto/p-1/ph-1"])

    def test_what_cannot_be_a_pull_request_sends_nothing(self) -> None:
        server = Server()
        cases = [
            ("-x", "main", "T", "B"),
            ("ok", "ma in", "T", "B"),
            ("ok", "main", "   ", "B"),
            ("ok", "main", "T" * 300, "B"),
            ("ok", "main", "T", "B" * (MAX_BODY + 1)),
            ("ok", "main", "T", None),
        ]
        for head, base, title, body in cases:
            with self.subTest(head=head, title=title[:5]), self.assertRaises(errors.UsageError):
                server.github.create_pull(head, base, title, body)  # type: ignore[arg-type]
        self.assertEqual(server.requests(), [])

    def test_an_update_sends_only_the_fields_that_change(self) -> None:
        server = Server()
        server.add("PATCH", "pulls/7", gh_reply(200, pull_json(body="new")))
        server.add("GET", "pulls/7", gh_reply(200, pull_json()))
        self.assertEqual(server.github.update_pull(7, body="new").body, "new")
        self.assertEqual(json.loads(server.runner.calls[0].input or ""), {"body": "new"})
        server.github.update_pull(7)
        self.assertEqual(server.requests(), [("PATCH", f"{BASE}/pulls/7"), ("GET", f"{BASE}/pulls/7")])
        with self.assertRaises(errors.UsageError):
            server.github.update_pull(7, title=" ")

    def test_a_comment_is_posted_to_the_conversation(self) -> None:
        reply = {"id": 501, "body": "Checked.", "user": {"login": "octo-dev"}, "created_at": "2030-01-01T00:00:00Z"}
        server = Server().add("POST", "issues/7/comments", gh_reply(201, reply))
        comment = server.github.create_comment(7, "Checked.")
        self.assertEqual((comment.id, comment.body, comment.user), (501, "Checked.", "octo-dev"))
        self.assertEqual(json.loads(server.runner.calls[0].input or ""), {"body": "Checked."})
        for bad in ("", "   ", None, "x" * (MAX_BODY + 1)):
            with self.subTest(bad=str(bad)[:3]), self.assertRaises(errors.UsageError):
                server.github.create_comment(7, bad)  # type: ignore[arg-type]
        self.assertEqual(len(server.runner.calls), 1)

    def test_no_other_write_can_be_sent(self) -> None:
        server = Server()
        github = server.github
        refused = [
            ("PUT", ("pulls", "7", "update-branch")),
            ("PUT", ("pulls", "7", "merge", "x")),
            ("POST", ("pulls", "7", "merge")),
            ("DELETE", ("pulls", "7")),
            ("DELETE", ("git", "refs", "heads", "main")),
            ("PATCH", ("git", "refs", "heads", "main")),
            ("POST", ("git", "refs")),
            ("POST", ("pulls", "7", "reviews")),
            ("PUT", ("branches", "main", "protection")),
            ("PATCH", ()),
            ("POST", ("issues", "7", "comments", "x")),
        ]
        for method, parts in refused:
            with self.subTest(method=method, parts=parts), self.assertRaises(errors.UsageError):
                github._write(method, parts, {})
        self.assertEqual(server.requests(), [])


class MergeTest(unittest.TestCase):
    """P3-AC1: the one merge write, with the reviewed head and a named method, on standard input."""

    MERGED = "d" * 40

    def test_a_merge_sends_the_reviewed_head_and_the_method(self) -> None:
        for method in ("merge", "squash", "rebase"):
            with self.subTest(method=method):
                server = Server().add("PUT", "pulls/7/merge", gh_reply(200, {
                    "sha": self.MERGED, "merged": True, "message": "Pull Request successfully merged"}))
                result = server.github.merge_pull(7, sha=HEAD_SHA, method=method)
                self.assertEqual((result.sha, result.merged), (self.MERGED, True))
                (call,) = server.runner.calls
                self.assertEqual(json.loads(call.input or ""), {"sha": HEAD_SHA, "merge_method": method})
                self.assertEqual(server.requests(), [("PUT", f"{BASE}/pulls/7/merge")])
                self.assertIn("--input", call.argv)

    def test_github_s_refusals_keep_their_meaning(self) -> None:
        cases = [
            (405, {"message": "Pull Request is not mergeable"}, errors.NotMergeable),
            (409, {"message": "Head branch was modified. Review and try the merge again."}, errors.Conflict),
            (403, {"message": "Resource not accessible by integration"}, errors.Forbidden),
            (422, {"message": "Validation Failed", "errors": []}, errors.Unprocessable),
            (502, {"message": "Server Error"}, errors.ServerError),
        ]
        for status, body, kind in cases:
            with self.subTest(status=status):
                server = Server().add("PUT", "pulls/7/merge", gh_reply(status, body))
                with self.assertRaises(kind) as caught:
                    server.github.merge_pull(7, sha=HEAD_SHA, method="squash")
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(len(server.runner.calls), 1)

    def test_an_answer_that_is_not_a_merge_is_never_read_as_one(self) -> None:
        for reply in ({"merged": True}, {"sha": "abc", "merged": True}, {"sha": self.MERGED}, ["merged"]):
            with self.subTest(reply=reply):
                server = Server().add("PUT", "pulls/7/merge", gh_reply(200, reply))
                with self.assertRaises(errors.MalformedResponse):
                    server.github.merge_pull(7, sha=HEAD_SHA, method="merge")

    def test_what_cannot_be_merged_sends_nothing(self) -> None:
        server = Server()
        for number, sha, method in ((0, HEAD_SHA, "merge"), (7, "main", "merge"), (7, HEAD_SHA[:12], "merge"),
                                    (7, HEAD_SHA, "fast-forward"), (7, HEAD_SHA, None), (True, HEAD_SHA, "merge")):
            with self.subTest(number=number, sha=str(sha)[:6], method=method), self.assertRaises(errors.UsageError):
                server.github.merge_pull(number, sha=sha, method=method)  # type: ignore[arg-type]
        self.assertEqual(server.requests(), [])


class ConversationTest(unittest.TestCase):
    def test_reviews_and_comments_are_listed_as_text_and_state(self) -> None:
        server = Server()
        server.add("GET", "pulls/7/reviews", gh_reply(200, [
            {"id": 1, "state": "COMMENTED", "user": {"login": "a"}, "commit_id": HEAD_SHA, "submitted_at": "2030-01-01T00:00:00Z"},
            {"id": 2, "state": "APPROVED", "user": None, "commit_id": OTHER_SHA},
        ]))
        server.add("GET", "issues/7/comments", gh_reply(200, [{"id": 9, "body": "APPROVED", "user": {"login": "b"}}]))
        reviews = server.github.list_reviews(7)
        self.assertEqual([(r.id, r.state, r.user, r.commit_id) for r in reviews],
                         [(1, "COMMENTED", "a", HEAD_SHA), (2, "APPROVED", None, OTHER_SHA)])
        self.assertEqual([(c.id, c.body, c.user) for c in server.github.list_comments(7)], [(9, "APPROVED", "b")])

    def test_a_review_with_an_unknown_state_is_refused(self) -> None:
        server = Server().add("GET", "pulls/7/reviews", gh_reply(200, [{"id": 1, "state": "LGTM"}]))
        with self.assertRaises(errors.MalformedResponse):
            server.github.list_reviews(7)


def run_json(run_id: int, name: str, status: str = "completed", conclusion: str | None = "success", sha: str = HEAD_SHA,
             app: int = 15368) -> dict[str, Any]:
    return {"id": run_id, "name": name, "head_sha": sha, "status": status, "conclusion": conclusion,
            "app": {"id": app, "slug": "github-actions"}, "started_at": "2030-01-01T00:00:00Z", "completed_at": None}


class MovingListTest(unittest.TestCase):
    def test_a_list_that_changed_between_its_pages_is_not_read_as_whole(self) -> None:
        """A failed run that comes up after the first page moves one entry to the second: it is read twice."""
        before = [run_json(number, f"job {number}") for number in range(100, 0, -1)]
        after = [run_json(101, "job 101", conclusion="failure"), *before]

        def pages(argv: Sequence[str]) -> Any:
            page = int(gh_query(argv)["page"])
            listed = before if page == 1 else after
            return gh_reply(200, {"total_count": len(listed), "check_runs": listed[(page - 1) * 100:page * 100]})

        server = Server().add("GET", f"commits/{HEAD_SHA}/check-runs", pages)
        with self.assertRaises(errors.MalformedResponse):
            server.github.list_check_runs(HEAD_SHA)
        self.assertEqual(len(server.runner.calls), 2)

    def test_a_workflow_that_was_switched_off_is_known_by_its_path(self) -> None:
        listed = [{"id": 1, "name": "CI", "path": ".github/workflows/ci.yml", "state": "active"},
                  {"id": 2, "name": "Old", "path": ".github/workflows/old.yml", "state": "disabled_manually"},
                  {"id": 3, "name": "Gone", "path": ".github/workflows/gone.yml", "state": "deleted"}]
        server = Server().add("GET", "actions/workflows", gh_reply(200, {"total_count": 3, "workflows": listed}))
        server.add("GET", "environments", gh_reply(200, {"total_count": 0, "environments": []}))
        server.add("GET", "deployments", gh_reply(200, []))
        for reply, enabled in ((gh_reply(200, {"enabled": False}), False), (gh_reply(200, {"enabled": True}), True),
                               (gh_reply(403, {"message": "Resource not accessible"}), None),
                               (gh_reply(404, {"message": "Not Found"}), None)):
            server.add("GET", "actions/permissions", reply)
            self.assertIs(server.github.automation().actions_enabled, enabled)
        found = server.github.automation()
        self.assertEqual((found.workflows, found.workflow_paths, found.disabled_paths),
                         (("CI",), (".github/workflows/ci.yml",), (".github/workflows/old.yml",)))


class ResultsTest(unittest.TestCase):
    def test_every_run_of_a_check_is_a_result_of_its_own(self) -> None:
        runs = [run_json(10, "tests", conclusion="failure"), run_json(12, "tests"), run_json(11, "lint", status="in_progress", conclusion=None),
                run_json(13, "tests", conclusion="failure", app=99)]
        server = Server().add("GET", f"commits/{HEAD_SHA}/check-runs", gh_reply(200, {"total_count": 4, "check_runs": runs}))
        found = server.github.list_check_runs(HEAD_SHA)
        self.assertEqual([(run.name, run.id, run.status, run.conclusion, run.app_id) for run in found], [
            ("lint", 11, "in_progress", None, 15368), ("tests", 10, "completed", "failure", 15368), ("tests", 12, "completed", "success", 15368),
            ("tests", 13, "completed", "failure", 99),
        ])
        # Without the filter GitHub leaves out runs it takes for replaced.
        self.assertEqual(gh_query(server.runner.calls[0].argv)["filter"], "all")

    def test_a_run_of_another_commit_or_a_short_list_is_not_a_result(self) -> None:
        cases = {
            "another commit": {"total_count": 1, "check_runs": [run_json(1, "tests", sha=OTHER_SHA)]},
            "more than was returned": {"total_count": 3, "check_runs": [run_json(1, "tests")]},
            "no status": {"total_count": 1, "check_runs": [{"id": 1, "name": "tests", "head_sha": HEAD_SHA}]},
        }
        for name, body in cases.items():
            with self.subTest(name=name):
                server = Server().add("GET", f"commits/{HEAD_SHA}/check-runs", gh_reply(200, body))
                with self.assertRaises(errors.MalformedResponse):
                    server.github.list_check_runs(HEAD_SHA)

    def test_no_run_at_all_is_an_empty_list_and_a_branch_name_is_not_a_commit(self) -> None:
        server = Server().add("GET", f"commits/{HEAD_SHA}/check-runs", gh_reply(200, {"total_count": 0, "check_runs": []}))
        self.assertEqual(server.github.list_check_runs(HEAD_SHA), [])
        for bad in ("main", "abc123", HEAD_SHA.upper(), ""):
            with self.subTest(bad=bad), self.assertRaises(errors.UsageError):
                server.github.list_check_runs(bad)

    def test_statuses_are_the_latest_of_each_context(self) -> None:
        body = {"state": "pending", "total_count": 2, "sha": HEAD_SHA, "statuses": [
            {"context": "ci/build", "state": "success", "created_at": "2030-01-01T00:00:00Z", "creator": {"login": "bot"}},
            {"context": "ci/deploy", "state": "pending"},
        ]}
        server = Server().add("GET", f"commits/{HEAD_SHA}/status", gh_reply(200, body))
        self.assertEqual([(s.context, s.state, s.creator) for s in server.github.list_statuses(HEAD_SHA)],
                         [("ci/build", "success", "bot"), ("ci/deploy", "pending", None)])

    def test_no_status_is_an_empty_list_although_github_calls_the_whole_pending(self) -> None:
        body = {"state": "pending", "total_count": 0, "sha": HEAD_SHA, "statuses": []}
        server = Server().add("GET", f"commits/{HEAD_SHA}/status", gh_reply(200, body))
        self.assertEqual(server.github.list_statuses(HEAD_SHA), [])

    def test_a_status_with_an_unknown_state_is_refused(self) -> None:
        body = {"state": "success", "total_count": 1, "statuses": [{"context": "ci", "state": "approved"}]}
        server = Server().add("GET", f"commits/{HEAD_SHA}/status", gh_reply(200, body))
        with self.assertRaises(errors.MalformedResponse):
            server.github.list_statuses(HEAD_SHA)

    def test_an_unanswered_request_is_an_error_and_never_an_empty_result(self) -> None:
        replies = {
            errors.Forbidden: gh_reply(403, {"message": "Resource not accessible by integration"}),
            errors.RateLimited: gh_reply(403, {"message": "API rate limit exceeded"}, {"Retry-After": "30"}),
            errors.ServerError: gh_reply(502, {"message": "Server Error"}),
            errors.NotFound: gh_reply(404, {"message": "Not Found"}),
        }
        for kind, reply in replies.items():
            with self.subTest(kind=kind.__name__):
                server = Server().add("GET", f"commits/{HEAD_SHA}/check-runs", reply)
                with self.assertRaises(kind) as caught:
                    server.github.list_check_runs(HEAD_SHA)
                if kind is errors.RateLimited:
                    self.assertEqual(caught.exception.retry_after, 30)


def branch_json(protected: Any) -> dict[str, Any]:
    return {"name": "main", "commit": {"sha": BASE_SHA}, "protected": protected}


class MergeMethodRulesTest(unittest.TestCase):
    def methods(self, *named: Any) -> Any:
        rules = [{"type": "pull_request", "parameters": {"required_approving_review_count": 0, **(
            {} if item is None else {"allowed_merge_methods": item})}} for item in named]
        server = Server().add("GET", "rules/branches/main", gh_reply(200, rules))
        server.add("GET", "branches/main", gh_reply(200, branch_json(False)))
        return server.github.branch_rules("main").merge_methods

    def test_every_rule_that_applies_has_to_allow_a_method(self) -> None:
        """F25: ``allowed_merge_methods`` of the rulesets, as GitHub documents the parameter."""
        self.assertIsNone(self.methods(None))
        self.assertEqual(self.methods(["squash", "rebase"]), ("squash", "rebase"))
        self.assertEqual(self.methods(["merge", "squash", "rebase"], None, ["merge", "squash"]), ("merge", "squash"))
        self.assertEqual(self.methods(["squash"], ["rebase"]), ())
        with self.assertRaises(errors.MalformedResponse):
            self.methods("squash")


class RulesTest(unittest.TestCase):
    def rules(self, rule_list: list[Any], protected: Any = False, protection: Any = None) -> Any:
        server = Server()
        server.add("GET", "rules/branches/main", gh_reply(200, rule_list))
        server.add("GET", "branches/main", gh_reply(200, branch_json(protected)))
        if protection is not None:
            server.add("GET", "branches/main/protection", protection)
        rules = server.github.branch_rules("main")
        self.assertEqual({method for method, _ in server.requests()}, {"GET"})
        return rules

    def test_a_branch_without_rules_is_complete_and_demands_nothing(self) -> None:
        rules = self.rules([])
        self.assertTrue(rules.complete)
        self.assertEqual((rules.required_checks, rules.required_approvals, rules.merge_queue), ((), 0, False))

    def test_a_branch_that_does_not_exist_yet_has_its_rulesets_and_no_classic_protection(self) -> None:
        server = Server()
        server.add("GET", "rules/branches/gvidanto/_state/main", gh_reply(200, [{"type": "required_signatures"}]))
        server.add("GET", "branches/gvidanto/_state/main", gh_reply(404, {"message": "Branch not found"}))
        rules = server.github.branch_rules("gvidanto/_state/main")
        self.assertTrue(rules.complete)
        self.assertIs(rules.required_signatures, True)
        self.assertEqual({method for method, _ in server.requests()}, {"GET"})

    def test_a_branch_that_cannot_be_read_is_not_taken_as_unprotected(self) -> None:
        server = Server()
        server.add("GET", "rules/branches/main", gh_reply(200, []))
        server.add("GET", "branches/main", gh_reply(403, {"message": "Resource not accessible"}))
        with self.assertRaises(errors.GitHubError):
            server.github.branch_rules("main")

    def test_ruleset_rules_are_read(self) -> None:
        rules = self.rules([
            {"type": "deletion"},
            {"type": "non_fast_forward"},
            {"type": "pull_request", "parameters": {"required_approving_review_count": 2, "require_code_owner_review": True,
                                                    "require_last_push_approval": False, "required_review_thread_resolution": True}},
            {"type": "pull_request", "parameters": {"required_approving_review_count": 1}},
            {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": True, "required_status_checks": [
                {"context": "tests", "integration_id": 15368}, {"context": "lint"}]}},
            {"type": "required_deployments", "parameters": {"required_deployment_environments": ["staging"]}},
            {"type": "required_signatures"},
            {"type": "required_linear_history"},
        ])
        self.assertTrue(rules.complete)
        self.assertEqual(rules.required_checks, (RequiredCheck("lint", None), RequiredCheck("tests", 15368)))
        self.assertEqual(
            (rules.required_approvals, rules.code_owner_review, rules.conversation_resolution, rules.strict,
             rules.required_deployments, rules.required_signatures, rules.linear_history, rules.merge_queue),
            (2, True, True, True, ("staging",), True, True, False),
        )

    def test_a_queue_a_restriction_and_a_rule_nobody_understands(self) -> None:
        rules = self.rules([{"type": "merge_queue", "parameters": {}}, {"type": "update"}, {"type": "code_scanning"},
                            {"type": "workflows", "parameters": {}}])
        self.assertEqual((rules.merge_queue, rules.restricted_updates, rules.unknown), (True, True, ("code_scanning", "workflows")))
        self.assertFalse(rules.complete)

    def test_classic_protection_is_read_when_the_branch_says_it_is_protected(self) -> None:
        protection = gh_reply(200, {
            "required_status_checks": {"strict": True, "contexts": ["tests", "lint"],
                                       "checks": [{"context": "tests", "app_id": 15368}, {"context": "lint", "app_id": -1}]},
            "required_pull_request_reviews": {"required_approving_review_count": 1, "require_code_owner_reviews": True},
            "required_conversation_resolution": {"enabled": True},
            "required_signatures": {"enabled": False},
            "lock_branch": {"enabled": False},
            "restrictions": None,
        })
        rules = self.rules([], protected=True, protection=protection)
        self.assertTrue(rules.complete)
        self.assertEqual(rules.required_checks, (RequiredCheck("lint", None), RequiredCheck("tests", 15368)))
        self.assertEqual((rules.strict, rules.required_approvals, rules.code_owner_review, rules.conversation_resolution,
                          rules.required_signatures, rules.restricted_updates), (True, 1, True, True, False, False))

    def test_contexts_count_when_no_check_names_its_app(self) -> None:
        protection = gh_reply(200, {"required_status_checks": {"strict": False, "contexts": ["build"], "checks": []},
                                    "restrictions": {"users": []}})
        rules = self.rules([], protected=True, protection=protection)
        self.assertEqual((rules.required_checks, rules.restricted_updates), ((RequiredCheck("build", None),), True))

    def test_protection_that_cannot_be_read_is_named_and_never_read_as_none(self) -> None:
        cases = {
            "forbidden": (gh_reply(403, {"message": "Resource not accessible by integration"}), False),
            "hidden": (gh_reply(404, {"message": "Not Found"}), False),
            "rulesets only": (gh_reply(404, {"message": "Branch not protected"}), True),
        }
        for name, (reply, complete) in cases.items():
            with self.subTest(name=name):
                rules = self.rules([], protected=True, protection=reply)
                self.assertEqual(rules.complete, complete)
                self.assertEqual(bool(rules.unreadable), not complete)

    def test_a_branch_that_does_not_say_whether_it_is_protected_is_incomplete(self) -> None:
        self.assertFalse(self.rules([], protected=None).complete)

    def test_a_rule_without_a_type_is_refused(self) -> None:
        with self.assertRaises(errors.MalformedResponse):
            self.rules([{"parameters": {}}])
        with self.assertRaises(errors.MalformedResponse):
            self.rules([{"type": "pull_request", "parameters": {}}])


class PlanUnavailableTest(unittest.TestCase):
    """D-089: a private repository whose owner's plan offers no branch rules has none to obey."""

    PLAN = {"message": "Upgrade to GitHub Pro or make this repository public to enable this feature.",
            "documentation_url": "https://docs.github.com/rest/repos/rules#get-rules-for-a-branch", "status": "403"}

    def server(self, *, private: Any = True, rules: Any = None, protected: bool = False,
               protection: Any = None) -> Server:
        server = Server()
        server.add("GET", "rules/branches/main", rules if rules is not None else gh_reply(403, self.PLAN))
        server.add("GET", "branches/main", gh_reply(200, branch_json(protected)))
        if protection is not None:
            server.add("GET", "branches/main/protection", protection)
        repo = {"full_name": "o/r", "default_branch": "main", "private": private, "archived": False,
                "permissions": {"pull": True, "push": True}}
        server.add("GET", "", gh_reply(200, repo) if private is not None else gh_reply(500, {"message": "boom"}))
        return server

    def test_rulesets_the_plan_does_not_offer_leave_the_rules_complete_and_are_named(self) -> None:
        server = self.server()
        rules = server.github.branch_rules("main")
        self.assertTrue(rules.complete)
        self.assertEqual(rules.unreadable, ())
        self.assertEqual(len(rules.unavailable), 1)
        self.assertIn("rulesets", rules.unavailable[0])
        self.assertEqual((rules.required_checks, rules.required_approvals), ((), 0))
        self.assertEqual({method for method, _ in server.requests()}, {"GET"})

    def test_classic_protection_the_plan_does_not_offer_is_named_not_unreadable(self) -> None:
        server = self.server(rules=gh_reply(200, []), protected=True, protection=gh_reply(403, self.PLAN))
        rules = server.github.branch_rules("main")
        self.assertTrue(rules.complete)
        self.assertEqual(len(rules.unavailable), 1)
        self.assertIn("classic branch protection", rules.unavailable[0])

    def test_the_same_answer_for_a_public_repository_or_unknown_visibility_is_not_taken_as_no_rules(self) -> None:
        for private in (False, None):
            with self.subTest(private=private):
                with self.assertRaises(errors.Forbidden):
                    self.server(private=private).github.branch_rules("main")
                rules = self.server(private=private, rules=gh_reply(200, []), protected=True,
                                    protection=gh_reply(403, self.PLAN)).github.branch_rules("main")
                self.assertFalse(rules.complete)
                self.assertEqual(rules.unavailable, ())

    def test_any_other_refusal_still_refuses(self) -> None:
        other = gh_reply(403, {"message": "Resource not accessible by integration"})
        with self.assertRaises(errors.Forbidden):
            self.server(rules=other).github.branch_rules("main")
        rules = self.server(rules=gh_reply(200, []), protected=True, protection=other).github.branch_rules("main")
        self.assertFalse(rules.complete)
        self.assertEqual(rules.unavailable, ())

    def test_only_the_exact_wording_counts(self) -> None:
        near = gh_reply(403, {"message": "Upgrade to GitHub Pro to enable this feature."})
        with self.assertRaises(errors.Forbidden):
            self.server(rules=near).github.branch_rules("main")


class FactsTest(unittest.TestCase):
    def test_the_repository_and_a_branch(self) -> None:
        server = Server()
        server.add("GET", "", gh_reply(200, {"full_name": "octo/demo", "default_branch": "main", "private": True,
                                             "archived": False, "permissions": {"push": True, "admin": False, "x": "y"}}))
        server.add("GET", "branches/main", gh_reply(200, branch_json(False)))
        server.add("GET", "branches/gone", gh_reply(404, {"message": "Branch not found"}))
        facts = server.github.repo_facts()
        self.assertEqual((facts.full_name, facts.default_branch, facts.private, facts.permissions),
                         ("octo/demo", "main", True, {"push": True, "admin": False}))
        self.assertEqual(server.github.branch_sha("main"), BASE_SHA)
        self.assertIsNone(server.github.branch_sha("gone"))
        # GitHub Pages is a sign of a deployment only when GitHub says "true".
        self.assertIs(facts.pages, False)
        for value, expected in ((True, True), (False, False), ("yes", False)):
            server = Server().add("GET", "", gh_reply(200, {"full_name": "octo/demo", "default_branch": "main",
                                                            "private": True, "has_pages": value}))
            self.assertIs(server.github.repo_facts().pages, expected)

    def test_the_merge_methods_are_allowed_only_when_github_says_so(self) -> None:
        server = Server()
        server.add("GET", "", gh_reply(200, {"full_name": "octo/demo", "default_branch": "main", "private": False,
                                             "allow_merge_commit": False, "allow_squash_merge": True,
                                             "allow_rebase_merge": "yes"}))
        facts = server.github.repo_facts()
        self.assertEqual((facts.allow_merge_commit, facts.allow_squash_merge, facts.allow_rebase_merge),
                         (False, True, False))
        self.assertEqual(facts.allowed_merge_methods(), ("squash",))
        self.assertIs(facts.merge_settings_readable, True)
        # A caller without the right to change the settings is told nothing: nothing is allowed, and the
        # settings are known to be unread (review round 3 of P3, F2).
        server = Server().add("GET", "", gh_reply(200, {"full_name": "octo/demo", "default_branch": "main",
                                                        "private": True}))
        hidden = server.github.repo_facts()
        self.assertEqual((hidden.allowed_merge_methods(), hidden.merge_settings_readable), ((), False))

    def test_a_repository_without_visibility_is_refused(self) -> None:
        server = Server().add("GET", "", gh_reply(200, {"full_name": "octo/demo", "default_branch": "main"}))
        with self.assertRaises(errors.MalformedResponse):
            server.github.repo_facts()

    def test_a_comparison_takes_commits_only(self) -> None:
        server = Server().add("GET", f"compare/{BASE_SHA}...{HEAD_SHA}", gh_reply(200, {
            "status": "diverged", "ahead_by": 2, "behind_by": 1, "merge_base_commit": {"sha": OTHER_SHA}}))
        found = server.github.compare(BASE_SHA, HEAD_SHA)
        self.assertEqual((found.status, found.ahead_by, found.behind_by, found.merge_base_sha), ("diverged", 2, 1, OTHER_SHA))
        for base, head in (("main", HEAD_SHA), (BASE_SHA, "feature"), (BASE_SHA, "../../other/repo")):
            with self.subTest(base=base, head=head), self.assertRaises(errors.UsageError):
                server.github.compare(base, head)
        self.assertEqual(len(server.runner.calls), 1)

    def test_signs_of_automation(self) -> None:
        server = Server()
        server.add("GET", "actions/workflows", gh_reply(200, {"total_count": 2, "workflows": [
            {"id": 1, "name": "CI", "path": ".github/workflows/ci.yml", "state": "active"},
            {"id": 2, "name": "Old", "path": ".github/workflows/old.yml", "state": "disabled_manually"}]}))
        server.add("GET", "environments", gh_reply(200, {"total_count": 1, "environments": [{"name": "production"}]}))
        server.add("GET", "deployments", gh_reply(200, [{"id": 5}]))
        found = server.github.automation()
        self.assertEqual((found.workflows, found.environments, found.deployments), (("CI",), ("production",), True))

    def test_no_automation(self) -> None:
        server = Server()
        server.add("GET", "actions/workflows", gh_reply(200, {"total_count": 0, "workflows": []}))
        server.add("GET", "environments", gh_reply(200, {"total_count": 0, "environments": []}))
        server.add("GET", "deployments", gh_reply(200, []))
        found = server.github.automation()
        self.assertEqual((found.workflows, found.environments, found.deployments), ((), (), False))
        self.assertEqual((found.unreadable, found.may_deploy), ((), False))

    def test_environments_and_deployments_that_may_not_be_read_are_a_fact(self) -> None:
        """P7, cloud session (D-092): a refused read is recorded and means "may exist"."""
        proxy = gh_reply(403, {"message": "Access to this GitHub API path is not permitted through this proxy."})
        app = gh_reply(403, {"message": "Resource not accessible by integration"})
        empty = {"environments": gh_reply(200, {"total_count": 0, "environments": []}), "deployments": gh_reply(200, [])}
        for refused, want in (
            ({"environments": proxy, "deployments": app}, ("environments", "deployments")),
            ({"environments": proxy}, ("environments",)),
            ({"deployments": app}, ("deployments",)),
        ):
            with self.subTest(refused=sorted(refused)):
                server = Server()
                server.add("GET", "actions/workflows", gh_reply(200, {"total_count": 0, "workflows": []}))
                for name in ("environments", "deployments"):
                    server.add("GET", name, refused.get(name, empty[name]))
                found = server.github.automation()
                self.assertEqual((found.workflows, found.environments, found.deployments), ((), (), False))
                self.assertEqual(found.unreadable, want)
                self.assertTrue(found.may_deploy)
                self.assertEqual(found.to_dict()["unreadable"], want)

    def test_only_a_refusal_makes_a_sign_unreadable(self) -> None:
        """Workflows that cannot be read, and every failure other than a refusal, stay failures."""
        workflows = gh_reply(200, {"total_count": 0, "workflows": []})
        refused = gh_reply(403, {"message": "Resource not accessible by integration"})
        cases = (
            ({"actions/workflows": refused}, errors.Forbidden),
            ({"actions/workflows": workflows, "environments": gh_reply(502, {"message": "Bad gateway"})},
             errors.ServerError),
            ({"actions/workflows": workflows, "environments": gh_reply(404, {"message": "Not Found"})}, errors.NotFound),
            ({"actions/workflows": workflows,
              "environments": gh_reply(403, {"message": "API rate limit exceeded"}, {"X-RateLimit-Remaining": "0"})},
             errors.RateLimited),
            ({"actions/workflows": workflows, "environments": gh_reply(200, {"total_count": 0, "environments": []}),
              "deployments": gh_reply(403, {"message": "You have exceeded a secondary rate limit"},
                                      {"Retry-After": "60"})}, errors.RateLimited),
            ({"actions/workflows": workflows, "environments": gh_reply(200, {"total_count": 0, "environments": []}),
              "deployments": gh_reply(404, {"message": "Not Found"})}, errors.NotFound),
        )
        for routes, error in cases:
            with self.subTest(routes=sorted(routes), error=error.__name__):
                server = Server()
                for path, reply in routes.items():
                    server.add("GET", path, reply)
                with self.assertRaises(error):
                    server.github.automation()


if __name__ == "__main__":
    unittest.main()
