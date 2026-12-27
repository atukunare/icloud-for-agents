import unittest
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from icloud_for_agents import ics, rrule

TZ = ZoneInfo("Asia/Shanghai")


def cal(*events):
    return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + "".join(events) + "END:VCALENDAR\r\n"


def vevent(lines):
    return "BEGIN:VEVENT\r\n" + "\r\n".join(lines) + "\r\nEND:VEVENT\r\n"


W0 = datetime(2026, 11, 1, tzinfo=TZ)
W1 = datetime(2027, 2, 1, tzinfo=TZ)


class RruleTest(unittest.TestCase):
    def test_yearly_all_day(self):
        text = cal(vevent(["UID:a", "SUMMARY:Anniversary", "DTSTART;VALUE=DATE:20241206",
                           "DTEND;VALUE=DATE:20241207", "RRULE:FREQ=YEARLY"]))
        evs = ics.expand_events(text, TZ, W0, W1)
        self.assertEqual([e["start"] for e in evs], ["2026-12-06"])
        self.assertEqual(evs[0]["end"], "2026-12-07")
        self.assertTrue(evs[0]["recurring"])

    def test_monthly_bymonthday(self):
        text = cal(vevent(["UID:p", "SUMMARY:Payday", "DTSTART;VALUE=DATE:20260412",
                           "RRULE:FREQ=MONTHLY;BYMONTHDAY=12"]))
        evs = ics.expand_events(text, TZ, W0, W1)
        self.assertEqual([e["start"] for e in evs], ["2026-11-12", "2026-12-12", "2027-01-12"])

    def test_weekly_byday_count_and_exdate_and_override(self):
        text = cal(
            vevent(["UID:w", "SUMMARY:Standup", "DTSTART;TZID=Asia/Shanghai:20261102T090000",
                    "DTEND;TZID=Asia/Shanghai:20261102T093000",
                    "RRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=4",
                    "EXDATE;TZID=Asia/Shanghai:20261104T090000"]),
            vevent(["UID:w", "SUMMARY:Standup moved", "RECURRENCE-ID;TZID=Asia/Shanghai:20261109T090000",
                    "DTSTART;TZID=Asia/Shanghai:20261109T100000",
                    "DTEND;TZID=Asia/Shanghai:20261109T103000"]))
        evs = ics.strip_sort(ics.expand_events(text, TZ, W0, W1))
        self.assertEqual([(e["summary"], e["start"][:16]) for e in evs],
                         [("Standup", "2026-11-02T09:00"), ("Standup moved", "2026-11-09T10:00"),
                          ("Standup", "2026-11-11T09:00")])
        self.assertEqual(evs[0]["end"][:16], "2026-11-02T09:30")

    def test_until_and_ordinal_byday(self):
        occ = rrule.expand(date(2026, 1, 1), "FREQ=MONTHLY;BYDAY=-1FR;UNTIL=20261231",
                           date(2026, 11, 1), date(2027, 3, 1))
        self.assertEqual(occ, [date(2026, 11, 27), date(2026, 12, 25)])

    def test_multiday_occurrence_overlapping_window_start(self):
        text = cal(vevent(["UID:m", "SUMMARY:Trip", "DTSTART;VALUE=DATE:20251030",
                           "DTEND;VALUE=DATE:20251103", "RRULE:FREQ=YEARLY"]))
        evs = ics.expand_events(text, TZ, W0, W1)
        self.assertEqual([e["start"] for e in evs], ["2026-10-30"])

    def test_unsupported_falls_back(self):
        text = cal(vevent(["UID:u", "SUMMARY:X", "DTSTART;VALUE=DATE:20260101",
                           "RRULE:FREQ=MONTHLY;BYDAY=MO;BYSETPOS=1"]))
        evs = ics.expand_events(text, TZ, W0, W1)
        self.assertEqual(len(evs), 1)
        self.assertTrue(evs[0]["warnings"][0].startswith("recurrence not expanded"))

    def test_feb_30_skipped(self):
        occ = rrule.expand(date(2026, 1, 30), "FREQ=MONTHLY", date(2026, 1, 1), date(2026, 4, 1))
        self.assertEqual(occ, [date(2026, 1, 30), date(2026, 3, 30)])


if __name__ == "__main__":
    unittest.main()
