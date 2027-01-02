"""Times as they are read, stored and compared."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone, tzinfo

import _support  # noqa: F401

from gvidanto import clock


class Summer(tzinfo):
    """A fictional zone: UTC+1, and UTC+2 from 2030-03-31 02:00 to 2030-10-27 03:00 local time."""

    def utcoffset(self, moment: datetime | None) -> timedelta:
        assert moment is not None
        plain = moment.replace(tzinfo=None, fold=0)
        begins, ends = datetime(2030, 3, 31, 2), datetime(2030, 10, 27, 3)
        summer = begins <= plain < ends
        if begins <= plain < begins + timedelta(hours=1):
            summer = bool(moment.fold)  # the hour that does not exist
        if ends - timedelta(hours=1) <= plain < ends:
            summer = not moment.fold  # the hour that comes twice
        return timedelta(hours=2 if summer else 1)

    def dst(self, moment: datetime | None) -> timedelta:
        return self.utcoffset(moment) - timedelta(hours=1)


class ReadTimeTest(unittest.TestCase):
    def test_every_spelling_of_a_moment_is_stored_alike(self) -> None:
        for given in (
            "2030-01-05T05:03:00Z", "2030-1-5T5:3Z", "2030-1-5T7:03+02:00", "2030-1-5 7:03 +2", "2030-01-05t05:03:00z",
            "2030-01-05 05:03 UTC", "2030-01-04T21:03:00-0800", " 2030-01-05T05:03:00.250Z ", "2030-01-05T10:48+05:45",
        ):
            self.assertEqual(clock.read_time(given), "2030-01-05T05:03:00Z", given)

    def test_the_offset_moves_the_date_over_a_day_a_month_and_a_year(self) -> None:
        for given, stored in (
            ("2030-01-01T00:30+02:00", "2029-12-31T22:30:00Z"),
            ("2029-12-31T23:30-01:00", "2030-01-01T00:30:00Z"),
            ("2030-03-01T00:00+00:30", "2030-02-28T23:30:00Z"),
            ("2028-03-01T00:00+01:00", "2028-02-29T23:00:00Z"),
            ("2030-01-01T00:00:00Z", "2030-01-01T00:00:00Z"),
            ("2030-01-01T00:00:00-00:00", "2030-01-01T00:00:00Z"),
        ):
            self.assertEqual(clock.read_time(given), stored, given)

    def test_what_names_no_moment_is_refused(self) -> None:
        for given in (
            None, 5, "", "soon", "2030-01-05", "05:03Z", "2030-02-30T00:00Z", "2030-01-05T24:00Z", "2030-01-05T5Z",
            "2030-01-05T05:60Z", "2030-13-05T05:00Z", "2030-01-05T05:03+15:00", "2030-01-05T05:03+14:30",
            "2030-01-05T05:03 Europe/Paris", "2030-01-05T05:03Z; rm", "2030-01-05T05:03Z\n2030", "0001-01-01T00:00+14:00",
            "9999-12-31T23:59-01:00", "9999-12-31T00:00Z", "0999-01-01T00:00Z", "0001-01-01T00:00Z", "1999-12-31T23:59Z",
            "2200-01-01T00:00Z", "\u0662030-01-05T05:03Z",
        ):
            with self.subTest(given=given), self.assertRaises(ValueError):
                clock.read_time(given)

    def test_a_time_without_a_zone_needs_the_zone_of_the_owner(self) -> None:
        with self.assertRaises(ValueError) as caught:
            clock.read_time("2030-1-5T7:03")
        self.assertIn("names no time zone", str(caught.exception))
        self.assertEqual(clock.read_time("2030-1-5T7:03", timezone(timedelta(hours=2))), "2030-01-05T05:03:00Z")
        zone = Summer()
        self.assertEqual(clock.read_time("2030-01-15T12:00", zone), "2030-01-15T11:00:00Z")
        self.assertEqual(clock.read_time("2030-07-15T00:30", zone), "2030-07-14T22:30:00Z")
        for given in ("2030-03-31T02:30", "2030-10-27T02:30"):
            with self.assertRaises(ValueError) as caught:
                clock.read_time(given, zone)
            self.assertIn("a clock change skips or repeats", str(caught.exception))
        # An offset that was written decides, whatever the zone of the owner is.
        self.assertEqual(clock.read_time("2030-10-27T02:30+01:00", zone), "2030-10-27T01:30:00Z")

    def test_a_moment_has_come_at_its_second(self) -> None:
        moment = "2030-01-01T00:00:00Z"
        for now, come in (("2029-12-31T23:59:59Z", False), (moment, True), ("2030-01-01T00:00:01Z", True)):
            self.assertEqual(clock.reached(moment, now), come)
        self.assertTrue(clock.is_time(clock.read_time("2030-1-5T5:3Z")))


if __name__ == "__main__":
    unittest.main()
