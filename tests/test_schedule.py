import json
import unittest
from datetime import datetime, timedelta, timezone

from schedule import configure, defaults, due, mark_sent, parse_time


class TestSchedule(unittest.TestCase):
    morning = datetime(2026, 12, 31, 9, 0, tzinfo=timezone(timedelta(hours=3)))
    ten = morning.replace(hour=10)

    def test_time(self):
        self.assertEqual(parse_time(" 9:30 "), "09:30")
        for value in ("00:00", "09:30", "23:59"):
            self.assertEqual(parse_time(value), value)
        for value in ("", "24:00", "09:60", "9:3", "12", "9:00:00", "-1:45", None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "09:30"):
                parse_time(value)

    def test_window(self):
        settings = defaults(self.morning)
        self.assertEqual(settings["role"], "manager")
        self.assertEqual(settings["time"], "10:00")
        for seconds, expected in ((-1, False), (0, True), (3599, True), (3600, False)):
            self.assertEqual(due(settings, self.ten + timedelta(seconds=seconds)), expected)

    def test_first_start_and_past_time(self):
        now = self.ten.replace(minute=5, second=59)
        self.assertTrue(due(defaults(self.ten.replace(second=59)), self.ten))
        for settings in (defaults(now), configure(defaults(self.morning), now, at="9:59")):
            self.assertFalse(due(settings, now))
            self.assertTrue(due(settings, now + timedelta(days=1)))
        self.assertTrue(due(configure(defaults(now), now, at="10:05"), now))

    def test_disable_and_reenable(self):
        original = defaults(self.morning)
        off = configure(original, self.morning, enabled=False)
        self.assertTrue(due(original, self.ten))
        self.assertFalse(due(off, self.ten))
        self.assertTrue(due(configure(off, self.ten, enabled=True), self.ten))
        late = self.ten.replace(minute=2)
        self.assertFalse(due(configure(off, late, enabled=True), late))

    def test_no_repeat_on_restart_or_reconfiguration(self):
        original = defaults(self.morning)
        saved = json.loads(json.dumps(mark_sent(original, self.ten)))
        self.assertEqual(original["last_sent"], "")
        self.assertFalse(due(saved, self.ten))
        later = self.ten.replace(hour=16)
        updated = configure(saved, self.ten, role="owner", at="16:00")
        self.assertEqual(updated["role"], "owner")
        self.assertFalse(due(updated, later))
        self.assertTrue(due(updated, later + timedelta(days=1)))
        with self.assertRaises(ValueError):
            configure(saved, self.ten, role="unknown")

    def test_no_catchup_after_midnight(self):
        next_day = self.ten.replace(hour=0) + timedelta(days=1)
        settings = configure(defaults(self.morning), self.morning, at="23:55")
        self.assertFalse(due(settings, next_day))
        midnight = configure(settings, self.morning, at="00:00")
        self.assertTrue(due(midnight, next_day))
        self.assertTrue(due(midnight, next_day + timedelta(days=4)))
