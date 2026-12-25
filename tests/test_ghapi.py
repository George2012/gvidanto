"""The REST adapter over ``gh api`` (P0-AC6)."""

from __future__ import annotations

import json
import unittest

import _support  # noqa: F401
from _support import FakeRunner, Reply, gh_method, gh_path, gh_query, gh_reply, is_gh_api

from gvidanto import errors
from gvidanto.ghapi import GhTransport, GitHubReader, RepoRef, is_ssh_remote, redact_url

REPO = RepoRef("github.com", "octo", "demo")


def _reader(runner: FakeRunner) -> GitHubReader:
    return GitHubReader(REPO, GhTransport("github.com", runner=runner))


class RepoRefTest(unittest.TestCase):
    def test_parses_common_forms(self) -> None:
        cases = {
            "octo/demo": ("github.com", "octo", "demo"),
            "https://github.com/octo/demo": ("github.com", "octo", "demo"),
            "https://github.com/octo/demo.git": ("github.com", "octo", "demo"),
            "https://github.com/octo/demo/": ("github.com", "octo", "demo"),
            "https://user:secret@github.com/octo/demo.git": ("github.com", "octo", "demo"),
            "git@github.com:octo/demo.git": ("github.com", "octo", "demo"),
            "ssh://git@github.com/octo/demo.git": ("github.com", "octo", "demo"),
            "ssh://git@github.com:22/octo/demo.git": ("github.com", "octo", "demo"),
            "https://ghe.example.com:8443/team/tool.git": ("ghe.example.com:8443", "team", "tool"),
            "git@ghe.example.com:team/my.tool": ("ghe.example.com", "team", "my.tool"),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                ref = RepoRef.parse(text)
                self.assertEqual((ref.host, ref.owner, ref.name), expected)

    def test_rejects_unusable_input(self) -> None:
        cases = [
            "",
            "   ",
            "demo",
            "a/b/c",
            "octo/demo; rm -rf x",
            "octo/de mo",
            "$(whoami)/demo",
            "../demo",
            "octo/..",
            "C:/work/demo",
            "C:\\work\\demo",
            "/srv/git/demo.git",
            "/srv/demo.git",
            "./octo/demo",
            "~/octo/demo",
            "..\\octo\\demo",
            "file:///srv/octo/demo.git",
            "https://github.com/octo",
            "https:///octo/demo",
        ]
        for text in cases:
            with self.subTest(text=text), self.assertRaises(errors.UsageError):
                RepoRef.parse(text)

    def test_error_text_does_not_leak_credentials(self) -> None:
        with self.assertRaises(errors.UsageError) as caught:
            RepoRef.parse("https://user:s3cr3t@github.com/only-one-part")
        self.assertNotIn("s3cr3t", caught.exception.message)

    def test_redact_url(self) -> None:
        self.assertEqual(redact_url("https://u:tok@github.com/o/r.git"), "https://github.com/o/r.git")
        self.assertEqual(redact_url("https://github.com/o/r.git"), "https://github.com/o/r.git")
        self.assertEqual(redact_url("git@github.com:o/r.git"), "git@github.com:o/r.git")

    def test_api_path_quotes_each_part(self) -> None:
        self.assertEqual(REPO.api(), "repos/octo/demo")
        self.assertEqual(REPO.api("branches", "feature/x"), "repos/octo/demo/branches/feature/x")
        self.assertEqual(REPO.api("branches", "a b?c#d"), "repos/octo/demo/branches/a%20b%3Fc%23d")
        self.assertEqual(REPO.api("branches", "ветка"), "repos/octo/demo/branches/%D0%B2%D0%B5%D1%82%D0%BA%D0%B0")

    def test_api_path_cannot_leave_the_repository(self) -> None:
        for parts in (
            ("branches", "../../../../repos/octo/other/branches/main"),
            ("branches", ".."),
            ("branches", "."),
            ("branches", "a/../b"),
            ("branches", "a//b"),
            ("branches", "/absolute"),
            ("branches", "trailing/"),
            ("..",),
            ("commits", "x\ny", "status"),
        ):
            with self.subTest(parts=parts), self.assertRaises(errors.UsageError):
                REPO.api(*parts)

    def test_api_path_quotes_placeholders_and_separators(self) -> None:
        self.assertEqual(REPO.api("branches", "{owner}"), "repos/octo/demo/branches/%7Bowner%7D")
        self.assertEqual(REPO.api("branches", "%2e%2e"), "repos/octo/demo/branches/%252e%252e")

    def test_unparseable_port_or_host_is_a_usage_error(self) -> None:
        for text in ("https://github.com:abc/octo/demo.git", "https://[::1/octo/demo.git", "https://github.com:99999999/o/n"):
            with self.subTest(text=text), self.assertRaises(errors.UsageError):
                RepoRef.parse(text)

    def test_slug(self) -> None:
        self.assertEqual(REPO.slug, "octo/demo")


class RemoteUrlTest(unittest.TestCase):
    """The URL of a remote is read more strictly than a reference typed by a user."""

    def test_remote_urls_are_accepted(self) -> None:
        table = {
            "https://github.com/octo/demo.git": ("github.com", "octo/demo"),
            "https://ghe.example.com/octo/demo": ("ghe.example.com", "octo/demo"),
            "ssh://git@github.com/octo/demo.git": ("github.com", "octo/demo"),
            "git@github.com:octo/demo.git": ("github.com", "octo/demo"),
            "github-work:octo/demo.git": ("github-work", "octo/demo"),
        }
        for url, (host, slug) in table.items():
            with self.subTest(url=url):
                repo = RepoRef.from_remote(url)
                self.assertEqual((repo.host, repo.slug), (host, slug))

    def test_a_local_path_is_never_read_as_a_repository_on_the_default_host(self) -> None:
        for url in (
            "backup/mirror.git",
            "some/dir",
            "./backup/mirror",
            "../backup/mirror",
            "/srv/git/demo.git",
            "~/git/demo.git",
            "C:/git/demo.git",
            "C:\\git\\demo.git",
            "..\\backup\\mirror",
            "demo.git",
            "",
        ):
            with self.subTest(url=url):
                with self.assertRaises(errors.UsageError):
                    RepoRef.from_remote(url)

    def test_a_reference_typed_by_a_user_may_still_be_short(self) -> None:
        repo = RepoRef.parse("octo/demo")
        self.assertEqual((repo.host, repo.slug), ("github.com", "octo/demo"))

    def test_the_ssh_endpoint_on_port_443_maps_to_the_api_host(self) -> None:
        for url in ("ssh://git@ssh.github.com:443/octo/demo.git", "git@ssh.github.com:octo/demo.git"):
            with self.subTest(url=url):
                self.assertEqual(RepoRef.from_remote(url).host, "github.com")

    def test_ssh_remotes_are_recognised(self) -> None:
        table = {
            "ssh://git@github.com/octo/demo.git": True,
            "SSH://git@github.com/octo/demo.git": True,
            "git@github.com:octo/demo.git": True,
            "github-work:octo/demo.git": True,
            "https://github.com/octo/demo.git": False,
            "git://github.com/octo/demo.git": False,
            "C:/git/demo.git": False,
            "backup/mirror.git": False,
            "/srv/git/demo.git": False,
            "": False,
        }
        for url, expected in table.items():
            with self.subTest(url=url):
                self.assertEqual(is_ssh_remote(url), expected)


class TransportRequestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.runner = FakeRunner().on(is_gh_api, gh_reply(200, {"ok": True}))
        self.transport = GhTransport("github.com", runner=self.runner)

    def test_get_states_method_host_and_path_explicitly(self) -> None:
        self.transport.request("GET", "repos/octo/demo/pulls", query={"state": "open", "base": "main", "head": None})
        argv = self.runner.calls[0].argv
        self.assertEqual(argv[:2], ("gh", "api"))
        self.assertEqual(argv[argv.index("--hostname") + 1], "github.com")
        self.assertEqual(gh_method(argv), "GET")
        self.assertIn("--include", argv)
        self.assertEqual(gh_path(argv), "repos/octo/demo/pulls")
        self.assertEqual(gh_query(argv), {"state": "open", "base": "main"})
        self.assertIsNone(self.runner.calls[0].input)

    def test_query_values_are_encoded_not_interpreted(self) -> None:
        self.transport.request("GET", "repos/octo/demo/pulls", query={"head": "octo:feat/a b&state=closed"})
        argv = self.runner.calls[0].argv
        self.assertEqual(gh_query(argv), {"head": "octo:feat/a b&state=closed"})
        self.assertNotIn(" ", argv[-1])

    def test_leading_slash_is_removed(self) -> None:
        self.transport.request("GET", "/user")
        self.assertEqual(self.runner.calls[0].argv[-1], "user")

    def test_body_goes_to_standard_input_as_json(self) -> None:
        self.transport.request("POST", "repos/octo/demo/pulls", body={"title": "Тест -f evil=1", "draft": False})
        call = self.runner.calls[0]
        self.assertEqual(gh_method(call.argv), "POST")
        self.assertIn("--input", call.argv)
        self.assertEqual(json.loads(call.input), {"title": "Тест -f evil=1", "draft": False})
        self.assertFalse(any("evil" in part for part in call.argv))

    def test_rejects_bad_requests_before_running_anything(self) -> None:
        bad = [
            ("TRACE", "user", None),
            ("GET", "", None),
            ("GET", "--paginate", None),
            ("GET", "repos/o/r with space", None),
            ("GET", "repos/o/r\n--method DELETE", None),
            ("GET", "user", {"x": 1}),
            ("POST", "graphql", {"query": "{}"}),
            ("GET", "/graphql", None),
            ("GET", "https://example.invalid/repos/o/r", None),
            ("GET", "repos/{owner}/{repo}/pulls", None),
            ("GET", "repos/o/r/pulls?state=closed", None),
            ("GET", "repos/o/r#fragment", None),
            ("GET", "repos/o/r/branches/../../../user", None),
            ("GET", "repos/o/r/./pulls", None),
            ("GET", "repos/o//pulls", None),
            ("GET", "repos/o/r/branches/%2e%2e/x", None),
            ("GET", "repos\\o\\r", None),
        ]
        for method, path, body in bad:
            with self.subTest(method=method, path=path), self.assertRaises(errors.UsageError):
                self.transport.request(method, path, body=body)
        self.assertEqual(self.runner.calls, [])

    def test_rejects_invalid_host(self) -> None:
        with self.assertRaises(errors.UsageError):
            GhTransport("github.com --flag", runner=self.runner)


class TransportResponseTest(unittest.TestCase):
    def _request(self, reply: object) -> object:
        runner = FakeRunner().on(is_gh_api, reply)
        return GhTransport("github.com", runner=runner).request("GET", "repos/octo/demo")

    def test_success_returns_status_headers_and_data(self) -> None:
        response = self._request(gh_reply(200, {"full_name": "octo/demo"}, {"X-RateLimit-Remaining": "4999"}))
        self.assertEqual(response.status, 200)
        self.assertEqual(response.data, {"full_name": "octo/demo"})
        self.assertEqual(response.headers["x-ratelimit-remaining"], "4999")

    def test_no_content(self) -> None:
        response = self._request(gh_reply(204))
        self.assertEqual(response.status, 204)
        self.assertIsNone(response.data)

    def test_http_errors_are_classified(self) -> None:
        cases = [
            (401, {}, errors.Unauthorized),
            (403, {}, errors.Forbidden),
            (404, {}, errors.NotFound),
            (409, {}, errors.Conflict),
            (422, {}, errors.Unprocessable),
            (500, {}, errors.ServerError),
            (503, {}, errors.ServerError),
            (418, {}, errors.GitHubError),
        ]
        for status, headers, expected in cases:
            with self.subTest(status=status), self.assertRaises(expected) as caught:
                self._request(gh_reply(status, {"message": "Nope"}, headers))
            self.assertIs(type(caught.exception), expected)
            self.assertEqual(caught.exception.status, status)
            self.assertEqual(caught.exception.message, "Nope")
            self.assertEqual(caught.exception.path, "repos/octo/demo")

    def test_rate_limits_are_not_reported_as_missing_rights(self) -> None:
        cases = [
            (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000000"}, "API rate limit exceeded", None, 1700000000),
            (403, {"Retry-After": "60"}, "You have exceeded a secondary rate limit", 60, None),
            (429, {"Retry-After": "7"}, "Too many requests", 7, None),
            (403, {}, "API rate limit exceeded for user", None, None),
        ]
        for status, headers, message, retry_after, reset_at in cases:
            with self.subTest(status=status, headers=headers), self.assertRaises(errors.RateLimited) as caught:
                self._request(gh_reply(status, {"message": message}, headers))
            self.assertEqual(caught.exception.retry_after, retry_after)
            self.assertEqual(caught.exception.reset_at, reset_at)

    def test_exhausted_quota_alone_means_rate_limited(self) -> None:
        with self.assertRaises(errors.RateLimited):
            self._request(gh_reply(403, {"message": "Forbidden"}, {"X-RateLimit-Remaining": "0"}))

    def test_redirect_and_not_modified_are_not_successes(self) -> None:
        for status in (301, 302, 304, 307):
            with self.subTest(status=status), self.assertRaises(errors.GitHubError) as caught:
                self._request(gh_reply(status, {"message": "Moved"}))
            self.assertEqual(caught.exception.status, status)

    def test_plain_403_with_quota_left_is_forbidden(self) -> None:
        with self.assertRaises(errors.Forbidden):
            self._request(gh_reply(403, {"message": "Resource not accessible"}, {"X-RateLimit-Remaining": "4000"}))

    def test_no_http_response_is_a_transport_error(self) -> None:
        with self.assertRaises(errors.TransportError) as caught:
            self._request(Reply(1, "", "error connecting to api.github.com\ncheck your internet connection\n"))
        self.assertIn("error connecting", caught.exception.message)
        self.assertIsNone(caught.exception.status)

    def test_missing_tool_and_timeout_are_transport_errors(self) -> None:
        for failure in (errors.ToolMissing("no gh"), errors.ToolTimeout("slow")):
            with self.subTest(failure=type(failure).__name__), self.assertRaises(errors.TransportError):
                self._request(failure)

    def test_invalid_json_in_a_success_is_malformed(self) -> None:
        with self.assertRaises(errors.MalformedResponse):
            self._request(Reply(0, "HTTP/2.0 200 OK\r\nContent-Type: application/json\r\n\r\n<html>oops</html>\n", ""))

    def test_error_without_json_body_still_classified(self) -> None:
        with self.assertRaises(errors.ServerError) as caught:
            self._request(Reply(1, "HTTP/2.0 502 Bad Gateway\r\n\r\n<html>bad gateway</html>\n", "gh: HTTP 502\n"))
        self.assertEqual(caught.exception.status, 502)


class ReaderTest(unittest.TestCase):
    def test_reader_refuses_everything_but_get(self) -> None:
        runner = FakeRunner().on(is_gh_api, gh_reply(200, {}))
        reader = _reader(runner)
        for method in ("POST", "PUT", "PATCH", "DELETE", "post"):
            with self.subTest(method=method), self.assertRaises(errors.ReadOnlyViolation):
                reader.request(method, "repos/octo/demo/pulls")
        self.assertEqual(runner.calls, [])

    def test_reader_request_forwards_the_query_and_refuses_a_body(self) -> None:
        runner = FakeRunner().on(is_gh_api, gh_reply(200, []))
        reader = _reader(runner)
        reader.request("GET", "repos/octo/demo/pulls", query={"state": "closed"})
        self.assertEqual(gh_query(runner.calls[-1].argv), {"state": "closed"})
        with self.assertRaises(errors.ReadOnlyViolation):
            reader.request("GET", "repos/octo/demo/pulls", body={"title": "x"})
        with self.assertRaises(TypeError):
            reader.request("GET", "repos/octo/demo/pulls", unknown=True)  # type: ignore[call-arg]
        self.assertEqual(len(runner.calls), 1)

    def test_matching_refs_never_asks_with_a_trailing_slash(self) -> None:
        """P7, cloud session: a proxy in front of GitHub answers 400 to a path that ends in a slash."""
        found = [{"ref": "refs/heads/gvidanto/_state/main"}, {"ref": "refs/heads/gvidanto/_stateful"},
                 {"ref": "refs/heads/gvidanto/_state"}, "not an object"]
        runner = FakeRunner().on(is_gh_api, gh_reply(200, found))
        reader = _reader(runner)
        listing = reader.list_matching_refs("heads/gvidanto/_state/")
        self.assertEqual(gh_path(runner.calls[-1].argv), "repos/octo/demo/git/matching-refs/heads/gvidanto/_state")
        # GitHub matched the prefix without its slash; only names below the whole prefix are kept.
        self.assertEqual(listing.items, [{"ref": "refs/heads/gvidanto/_state/main"}])
        self.assertTrue(listing.complete)
        listing = reader.list_matching_refs("heads/gvidanto/_state")
        self.assertEqual(gh_path(runner.calls[-1].argv), "repos/octo/demo/git/matching-refs/heads/gvidanto/_state")
        self.assertEqual(listing.items, found)
        with self.assertRaises(errors.UsageError):
            reader.list_matching_refs("heads/../../x/")
        # No request may end in a slash, whoever builds the path.
        before = len(runner.calls)
        for path in ("repos/octo/demo/git/matching-refs/heads/x/", "repos/octo/demo/pulls/"):
            with self.subTest(path=path), self.assertRaises(errors.UsageError):
                reader.request("GET", path)
        self.assertEqual(len(runner.calls), before)

    def test_branch_reads_cannot_be_pointed_at_another_repository(self) -> None:
        runner = FakeRunner().on(is_gh_api, gh_reply(200, {"name": "main", "commit": {"sha": "a" * 40}}))
        reader = _reader(runner)
        for call in (reader.get_branch, reader.get_branch_protection, reader.list_branch_rules):
            with self.subTest(call=call.__name__), self.assertRaises(errors.UsageError):
                call("../../../../repos/octo/other/branches/main")
        self.assertEqual(runner.calls, [])

    def test_every_reader_call_is_a_get(self) -> None:
        routes = {
            "user": gh_reply(200, {"login": "someone"}),
            "repos/octo/demo": gh_reply(200, {"full_name": "octo/demo", "default_branch": "main"}),
            "repos/octo/demo/branches/main": gh_reply(200, {"name": "main", "commit": {"sha": "a" * 40}}),
            "repos/octo/demo/branches/main/protection": gh_reply(200, {}),
            "repos/octo/demo/rules/branches/main": gh_reply(200, []),
            "repos/octo/demo/git/matching-refs/heads/x": gh_reply(200, []),
            "repos/octo/demo/pulls": gh_reply(200, []),
            "repos/octo/demo/pulls/3": gh_reply(200, {"number": 3, "state": "open", "head": {}, "base": {}}),
            "repos/octo/demo/commits/" + "a" * 40 + "/check-runs": gh_reply(200, {"total_count": 0, "check_runs": []}),
            "repos/octo/demo/commits/" + "a" * 40 + "/status": gh_reply(200, {"state": "pending", "statuses": []}),
            "repos/octo/demo/actions/workflows": gh_reply(200, {"total_count": 0, "workflows": []}),
            "repos/octo/demo/deployments": gh_reply(200, []),
            "repos/octo/demo/environments": gh_reply(200, {"total_count": 0, "environments": []}),
        }
        runner = FakeRunner().on(is_gh_api, _support.route_gh(routes))
        reader = _reader(runner)
        reader.get_user()
        reader.get_repo()
        reader.get_branch("main")
        reader.get_branch_protection("main")
        reader.list_branch_rules("main")
        reader.list_matching_refs("heads/x/")
        reader.list_pulls()
        reader.get_pull(3)
        reader.list_check_runs("a" * 40)
        reader.get_combined_status("a" * 40)
        reader.list_workflows()
        reader.list_deployments()
        reader.list_environments()
        self.assertEqual(len(runner.calls), len(routes))
        for call in runner.calls:
            self.assertEqual(gh_method(call.argv), "GET")
            self.assertIsNone(call.input)

    def test_host_must_match(self) -> None:
        with self.assertRaises(errors.UsageError):
            GitHubReader(REPO, GhTransport("ghe.example.com", runner=FakeRunner()))

    def test_pagination_is_an_explicit_loop(self) -> None:
        pages = {"1": [{"n": i} for i in range(100)], "2": [{"n": i} for i in range(100, 130)]}
        runner = FakeRunner().on(is_gh_api, lambda argv: gh_reply(200, pages[gh_query(argv)["page"]]))
        listing = _reader(runner).list_pulls(state="all")
        self.assertEqual(len(listing.items), 130)
        self.assertTrue(listing.complete)
        self.assertEqual([gh_query(call.argv)["page"] for call in runner.calls], ["1", "2"])
        self.assertTrue(all(gh_query(call.argv)["per_page"] == "100" for call in runner.calls))
        self.assertTrue(all(gh_query(call.argv)["state"] == "all" for call in runner.calls))

    def test_exact_page_multiple_needs_one_more_request(self) -> None:
        pages = {"1": [{"n": i} for i in range(100)], "2": []}
        runner = FakeRunner().on(is_gh_api, lambda argv: gh_reply(200, pages[gh_query(argv)["page"]]))
        listing = _reader(runner).list_pulls()
        self.assertEqual(len(listing.items), 100)
        self.assertTrue(listing.complete)
        self.assertEqual(len(runner.calls), 2)

    def test_page_limit_marks_the_listing_incomplete(self) -> None:
        runner = FakeRunner().on(is_gh_api, lambda argv: gh_reply(200, [{"n": 1}] * 5))
        listing = _reader(runner).paginate("repos/octo/demo/pulls", per_page=5, max_pages=3)
        self.assertEqual(len(listing.items), 15)
        self.assertFalse(listing.complete)
        self.assertEqual(len(runner.calls), 3)

    def test_object_listing_with_items_key(self) -> None:
        body = {"total_count": 2, "check_runs": [{"id": 1}, {"id": 2}]}
        runner = FakeRunner().on(is_gh_api, gh_reply(200, body))
        listing = _reader(runner).list_check_runs("abc")
        self.assertEqual([item["id"] for item in listing.items], [1, 2])
        self.assertEqual(listing.total_count, 2)
        self.assertTrue(listing.complete)

    def test_unexpected_structures_are_malformed(self) -> None:
        cases = [
            (lambda r: r.list_pulls(), {"not": "a list"}),
            (lambda r: r.list_check_runs("abc"), {"total_count": 1}),
            (lambda r: r.list_check_runs("abc"), {"check_runs": "many"}),
            (lambda r: r.list_check_runs("abc"), []),
            (lambda r: r.get_repo(), {"full_name": "octo/demo"}),
            (lambda r: r.get_repo(), []),
            (lambda r: r.get_branch("main"), {"name": "main", "commit": {}}),
            (lambda r: r.get_branch("main"), {"name": "main", "commit": "abc"}),
            (lambda r: r.get_combined_status("abc"), {"state": "success"}),
            (lambda r: r.get_user(), {"id": 1}),
        ]
        for index, (call, body) in enumerate(cases):
            runner = FakeRunner().on(is_gh_api, gh_reply(200, body))
            with self.subTest(case=index), self.assertRaises(errors.MalformedResponse):
                call(_reader(runner))

    def test_invalid_arguments(self) -> None:
        reader = _reader(FakeRunner())
        for number in (0, -1, True, "3", 1.0):
            with self.subTest(number=number), self.assertRaises(errors.UsageError):
                reader.get_pull(number)
        with self.assertRaises(errors.UsageError):
            reader.list_pulls(state="merged")

    def test_branch_names_with_slashes_reach_the_right_path(self) -> None:
        runner = FakeRunner().on(is_gh_api, gh_reply(200, {"name": "release/1.x", "commit": {"sha": "b" * 40}}))
        _reader(runner).get_branch("release/1.x")
        self.assertEqual(gh_path(runner.calls[0].argv), "repos/octo/demo/branches/release/1.x")


if __name__ == "__main__":
    unittest.main()
