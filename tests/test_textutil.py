"""Tests for the shared text, file and time helpers."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import _support
from gvidanto import clock, textutil

from _support import FakeClock


class RedactTest(unittest.TestCase):
    SECRETS = (
        "ghp_" + "a1B2" * 9,
        "gho_" + "Z9y8" * 9,
        "ghs_" + "0123456789abcdef" * 2,
        "github_pat_" + "11AAAA_bbbb" * 4,
    )

    def test_token_like_strings_are_masked(self):
        for secret in self.SECRETS:
            with self.subTest(secret=secret[:6]):
                text = textutil.redact(f"before {secret} after")
                self.assertNotIn(secret, text)
                self.assertEqual(text, f"before {textutil.MASK} after")

    def test_bearer_and_authorization_values_are_masked(self):
        value = "abcDEF0123456789abcDEF"
        self.assertNotIn(value, textutil.redact(f"Authorization: Bearer {value}"))
        self.assertNotIn(value, textutil.redact(f"sent bearer {value} to the server"))
        self.assertNotIn(value, textutil.redact(f"authorization={value}"))

    def test_after_the_bare_word_only_a_strong_shape_counts(self):
        """People write "token" and "bearer" before the name of a setting; that is not a value."""
        prose = (
            "Rename the token refreshTokenExpiresInSeconds to ttl",
            "Use Bearer authentication/v2/login-endpoint-2024 for the export",
            "Add a per-user token rate_limit_per_minute_2 to the settings",
            "the token expiration_timestamp_in_seconds is stored",
        )
        for text in prose:
            with self.subTest(text=text):
                self.assertEqual(textutil.redact(text), text)
                self.assertFalse(textutil.looks_secret(text))
        values = (
            "abcDEF0123456789abcDEF",  # a digit with small and capital letters
            "3f786850e387550fdab836ed7e6dc881de23001b",  # six digits or more
            "dGhpcyBpcyBhIHNlY3JldCB2YWx1ZQ==",  # the padding of an encoded value
        )
        for value in values:
            for word in ("token", "Bearer"):
                with self.subTest(value=value[:6], word=word):
                    self.assertEqual(textutil.redact(f"sent {word} {value} on"), f"sent {word} {textutil.MASK} on")

    def test_credentials_inside_a_url_are_masked(self):
        text = textutil.redact("fetch https://x-access-token:s3cretvalue@example.invalid/a/b.git done")
        self.assertNotIn("s3cretvalue", text)
        self.assertIn("example.invalid/a/b.git", text)
        text = textutil.redact("https://abcdefgh12345678@example.invalid/a/b.git")
        self.assertNotIn("abcdefgh12345678", text)

    def test_ordinary_text_is_untouched(self):
        for text in (
            "Ran 12 tests in 0.5s",
            "git@example.invalid:team/project.git",
            "https://example.invalid/team/project/pull/3",
            "commit 0123456789abcdef0123456789abcdef01234567",
            "the token bucket has 5 tokens",
            # Words that name a credential are not a credential: a criterion keeps its meaning.
            "Authorization: only admins may call bye",
            "Authorization: Basic Authentication is required for every call",
            "A token expiration_timestamp is stored with every session",
            "authorization = role_based_access_control",
            "the bearer of the certificate signs it",
            "https://organisation@dev.example.invalid/team/project",
        ):
            with self.subTest(text=text):
                self.assertEqual(textutil.redact(text), text)
                self.assertFalse(textutil.looks_secret(text))
                self.assertEqual(textutil.secret_excerpt(text), "")

    def test_a_scheme_and_its_value_are_told_apart(self):
        value = "abcDEF0123456789abcDEF"
        for text, expected in (
            (f"Authorization: Bearer {value}", "Authorization: Bearer " + textutil.MASK),
            ("authorization: basic dXNlcjpwYXNz", "authorization: basic " + textutil.MASK),
            (f"Authorization: token {value} was sent", "Authorization: token " + textutil.MASK + " was sent"),
            (f"authorization={value}", "authorization=" + textutil.MASK),
        ):
            with self.subTest(text=text):
                self.assertEqual(textutil.redact(text), expected)
                self.assertTrue(textutil.looks_secret(text))

    def test_a_secret_that_something_unseen_divides_or_precedes_is_masked(self):
        """What a person reads as a token is one, whatever stands before it or inside it."""
        secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        for text in (
            "\x1b[33m" + secret + "\x1b[0m", secret[:12] + "\x1b[0m" + secret[12:], "a\u200b" + secret,
            secret[:7] + "\u200d" + secret[7:], secret[:7] + "\xad" + secret[7:], secret[:3] + "\u202e" + secret[3:],
            secret[:9] + "\x9b1m" + secret[9:], "\x1b]0;" + secret + "\x07", "9" + secret,
            secret[:9] + "\x1b[K\r" + secret[9:], '{"a": "\\u001b[31m' + secret[:9] + "\\u001b[0m" + secret[9:] + '"}',
            "\x1b[31m" + secret + "\x1b[0m\x1b[32m" + secret[:10] + "\x07" + secret[10:],
            secret[:5] + "\x00" + secret[5:], secret[:5] + "\U000e0041" + secret[5:],
        ):
            with self.subTest(text=text):
                self.assertTrue(textutil.looks_secret(text))
                self.assertIn(textutil.MASK, textutil.redact(text))
                for shown in (textutil.redact(text), textutil.visible(textutil.redact(text))):
                    self.assertNotIn(secret[12:], shown)
                self.assertEqual(textutil.redact(textutil.redact(text)), textutil.redact(text))
        value = secret[4:]
        for text in ("bea\u200brer " + value, "\x1b[1mbearer\x1b[0m " + value, "Authorization:\x1b[0m Basic " + value,
                     "https://user\u200b:" + value + "@example.invalid"):
            with self.subTest(text=text):
                self.assertNotIn(value, textutil.redact(text))
        # Colours alone are no secret, and nothing of such a text is changed.
        plain = "\x1b[32m12 passed\x1b[0m in 3 s \u200f"
        self.assertEqual(textutil.redact(plain), plain)

    def test_names_and_lists_of_programs_are_no_secrets(self):
        for text in (
            "highs_aggregationfunctionvalues = 1", "test_laughs_internationalisation", "a\x00b",
            "https://example.com:8080\x00me@example.com\x00", "\x1b[32mhighs_\x1b[0maggregationfunctionvalues",
        ):
            with self.subTest(text=text):
                self.assertEqual(textutil.redact(text), text)

    def test_a_token_right_after_something_written_out_is_masked(self):
        """``\\n`` ends with a letter: that made the token after it look like the end of a name."""
        body = "Ab1" * 12
        for token in ("ghp_" + body, "github_pat_" + body):
            for before in ("\\n", "\\t", "\\x0b", "%2F", "%0A", "\\r\\n", "\\u000a", "x", "KEY", "9", "_", " ", ""):
                with self.subTest(before=before, prefix=token[:5]):
                    self.assertEqual(textutil.redact(before + token + '"'), before + textutil.MASK + '"')
        # One case and no digit is still a token where nothing stands before it.
        self.assertEqual(textutil.redact("ghp_" + "a" * 20), textutil.MASK)

    def test_what_is_hidden_is_seen_where_it_is_written_out(self):
        secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        for hidden in ("\\u200b", "\\u200D", "\\u00ad", "\\xad", "\\x00", "\\ufeff", "\\U0000200b", "\\U000e0041",
                       "\\udb40\\udc41", "\\u001b[0m", "\\x1b[1;31m", "\\u001b", "\\u202e", "\\ufe0f"):
            with self.subTest(hidden=hidden):
                text = "a " + secret[:9] + hidden + secret[9:]
                self.assertEqual(textutil.redact(text), "a " + textutil.MASK)

    def test_the_names_of_this_repository_are_no_secrets(self):
        import re

        names = set()
        for folder, pattern in (("gvidanto", "*.py"), ("tests", "*.py"), ("docs", "*.md"), ("skills", "*/SKILL.md")):
            for path in (_support.ROOT / folder).glob(pattern):
                names |= set(re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", path.read_text(encoding="utf-8")))
        ordinary = {name for name in names if not name.startswith(("ghp_", "ghs_", "gho_", "ghu_", "ghr_", "github_pat_"))
                    and not re.search(r"gh[pousr]_[A-Za-z0-9]*[0-9]", name)}
        self.assertGreater(len(ordinary), 10_000)
        words = [name for name in ordinary if name.isalpha() and name.islower() and len(name) >= 16]
        self.assertGreater(len(words), 5)
        for name in [*ordinary, *(before + word for before in ("highs_", "laughs_", "sighs_") for word in words)]:
            if textutil.redact(name) != name:
                self.fail(f"masked: {name}")

    def test_a_long_output_costs_little_more_than_itself(self):
        """The places of what is hidden are kept, not one number for every character (measured with tracemalloc)."""
        import tracemalloc

        secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        line = "\x1b[32mok\x1b[0m test_name passed in 3 ms\n"
        text = line * 60_000 + secret[:9] + "\x1b[0m" + secret[9:] + "\n" + "plain line\n" * 200_000
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        masked = textutil.redact(text)
        peak = tracemalloc.get_traced_memory()[1]
        self.assertLess(peak, 3 * len(text))
        self.assertIn(textutil.MASK, masked)
        self.assertNotIn(secret[9:], masked)
        self.assertEqual(len(masked), len(text) - len(secret) - 4 + len(textutil.MASK))

    def test_a_secret_across_the_border_of_two_blocks_is_masked(self):
        secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        for before in range(textutil._BLOCK - 40, textutil._BLOCK + 40, 7):
            text = "\x1b[0m" + "x " * (before // 2) + secret[:15] + "\u200b" + secret[15:] + " " + "y" * 200_000
            self.assertNotIn(secret[15:], textutil.redact(text), before)

    def test_many_sequences_without_an_end_are_read_once(self):
        import time

        for text in ("\x9d" * 100_000, "\x1b]" * 100_000, "\x9da" * 100_000, "\x1b" + " " * 100_000, "://a1a1" * 50_000):
            started = time.monotonic()
            textutil.visible(textutil.redact(text))
            self.assertLess(time.monotonic() - started, 10.0)  # it took minutes when each looked for its end

    def test_the_ending_of_a_text_starts_with_a_line(self):
        self.assertEqual(textutil.ending("one\ntwo\nthree", 8), "three")
        self.assertEqual(textutil.ending("one\ntwo", 80), "one\ntwo")
        self.assertEqual(textutil.ending("x" * 20, 5), "xxxxx")
        self.assertEqual(textutil.ending("aaaa\n", 3), "aa\n")

    def test_a_sequence_without_its_end_takes_no_text_along(self):
        self.assertEqual(textutil.visible("a\x1b]0;title\x07b"), "ab")
        self.assertEqual(textutil.visible("a \x9d is wrong.\nSecond line: critical\nthird"),
                         "a   is wrong.\nSecond line: critical\nthird")
        self.assertEqual(textutil.visible("a\x1b]0;no end\nthe rest\x07"), "a0;no end\nthe rest ")
        self.assertEqual(textutil.escaped_json('"\u202e\x9b"'), '"\\u202e\\u009b"')

    def test_the_excerpt_shows_the_place_and_not_the_secret(self):
        secret = "ghp_" + "a1B2" * 9
        text = "x" * 100 + f" use the key {secret} for the upload " + "y" * 100
        excerpt = textutil.secret_excerpt(text)
        self.assertIn(f"use the key {textutil.MASK} for the upload", excerpt)
        self.assertNotIn(secret, excerpt)
        self.assertLess(len(excerpt), 90)


class TextHelpersTest(unittest.TestCase):
    def test_squeeze_makes_copies_comparable(self):
        self.assertEqual(textutil.squeeze("  a\tb\n\n c  "), "a b c")

    def test_tail_limits_lines_and_characters(self):
        text = "\n".join(f"line {number}" for number in range(100))
        kept = textutil.tail(text, lines=3)
        self.assertEqual(kept.splitlines(), ["line 97", "line 98", "line 99"])
        self.assertEqual(len(textutil.tail("x" * 50, limit=10)), 10)

    def test_hashes_are_sha256(self):
        self.assertEqual(
            textutil.sha256_text(""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        )


class FileHelpersTest(unittest.TestCase):
    def test_atomic_write_keeps_utf8_and_unix_newlines(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "dir with space" / "файл.md"
            textutil.write_text_atomic(target, "первая\nвторая\n")
            self.assertEqual(target.read_bytes(), "первая\nвторая\n".encode("utf-8"))
            self.assertEqual([item.name for item in target.parent.iterdir()], ["файл.md"])

    def test_json_round_trip_is_stable(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "value.json"
            value = {"b": [1, 2], "a": "текст"}
            textutil.write_json_atomic(target, value)
            first = target.read_bytes()
            self.assertEqual(textutil.read_json(target), value)
            textutil.write_json_atomic(target, {"a": "текст", "b": [1, 2]})
            self.assertEqual(target.read_bytes(), first)
            self.assertIn("текст".encode("utf-8"), first)


class ClockTest(unittest.TestCase):
    def test_times_round_trip(self):
        text = "2030-02-03T04:05:06Z"
        self.assertEqual(clock.format_time(clock.parse_time(text)), text)
        self.assertTrue(clock.is_time(text))
        for bad in ("2030-02-03", "2030-02-03T04:05:06+00:00", "", None, 5):
            with self.subTest(bad=bad):
                self.assertFalse(clock.is_time(bad))

    def test_now_has_the_stored_form(self):
        self.assertTrue(clock.is_time(clock.utc_now()))

    def test_arithmetic(self):
        self.assertEqual(clock.shifted("2030-01-01T00:00:00Z", 90), "2030-01-01T00:01:30Z")
        self.assertEqual(clock.seconds_between("2030-01-01T00:00:00Z", "2030-01-01T00:01:30Z"), 90)
        self.assertEqual(clock.compact("2030-01-01T00:01:30Z"), "20300101T000130Z")

    def test_fake_clock_advances(self):
        fake = FakeClock("2030-01-01T00:00:00Z")
        self.assertEqual([fake(), fake()], ["2030-01-01T00:00:00Z", "2030-01-01T00:00:01Z"])
        fake.advance(60)
        self.assertEqual(fake(), "2030-01-01T00:01:02Z")


if __name__ == "__main__":
    unittest.main()


class QuotedNamesTest(unittest.TestCase):
    def test_names_are_quoted_cleaned_shortened_and_counted(self) -> None:
        from gvidanto.textutil import quoted_names

        self.assertEqual(quoted_names(["tests", "lint"]), '"tests", "lint"')
        self.assertEqual(quoted_names(['a"b\nc']), '"a?b?c"')
        self.assertEqual(quoted_names(["Полевые испытания: 2 < 3", "温室 试验", "prova\u202egpj.exe", "a`b\\”c"]),
                         '"Полевые испытания: 2 < 3", "温室 试验", "prova?gpj.exe", "a?b??c"')
        self.assertEqual(quoted_names(["x" * 80]), '"' + "x" * 60 + '"')
        self.assertEqual(quoted_names([str(number) for number in range(7)], limit=2), '"0", "1" and 5 more')
        self.assertEqual(quoted_names([]), "")


class ReplaceTest(unittest.TestCase):
    def test_a_target_that_is_briefly_in_use_is_replaced_after_a_retry(self) -> None:
        import tempfile
        from pathlib import Path
        from unittest import mock

        with tempfile.TemporaryDirectory() as name:
            source, target = Path(name) / "a.tmp", Path(name) / "a"
            source.write_text("new", encoding="utf-8")
            real = os.replace
            refusals = [PermissionError(13, "in use")]

            def flaky(src: str, dst: str) -> None:
                if refusals:
                    raise refusals.pop()
                real(src, dst)

            with mock.patch.object(textutil.os, "replace", flaky), mock.patch.object(textutil.time, "sleep"), \
                    mock.patch.object(textutil.os, "name", "nt"):
                textutil.replace_file(source, target)
            self.assertEqual(target.read_text(encoding="utf-8"), "new")

    def test_a_refusal_that_lasts_is_raised(self) -> None:
        from unittest import mock

        def refuse(src: str, dst: str) -> None:
            raise PermissionError(13, "in use")

        with mock.patch.object(textutil.os, "replace", refuse), mock.patch.object(textutil.time, "sleep"), \
                mock.patch.object(textutil.os, "name", "nt"):
            with self.assertRaises(PermissionError):
                textutil.replace_file("a", "b")
