import unittest
from datetime import datetime, timedelta, timezone

from icloud_for_agents.backends import BackendUnavailable
from icloud_for_agents.config import Config
from icloud_for_agents.mail import MailError
from icloud_for_agents.tools import Context, call_tool


def ics_event(uid, start, summary):
    return ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:%s\r\nDTSTART:%s\r\nDTEND:%s\r\n"
            "SUMMARY:%s\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
            % (uid, start.strftime("%Y%m%dT%H%M%SZ"), (start + timedelta(hours=1)).strftime("%Y%m%dT%H%M%SZ"),
               summary))


class FakeCalDAV:
    def __init__(self, events):
        self.events = events

    def list_calendars(self):
        return [{"name": "Home", "url": "/cal/home/", "components": ["VEVENT"]}]

    def query(self, url, comp, start=None, end=None):
        return [("/e%d.ics" % i, e) for i, e in enumerate(self.events)]


class FakeMailbox:
    def search(self, **kw):
        assert kw["unread"] is True and kw["folder"] == "INBOX"
        return {"total_matches": 37, "messages": [{"uid": 9, "subject": "Hi"}]}

    def close(self):
        pass


class BrokenMailbox(FakeMailbox):
    def search(self, **kw):
        raise MailError("IMAP down")


class FakeReminders:
    def __init__(self, items):
        self.items = items

    def list_reminders(self, **kw):
        return {"reminders": self.items}


class BriefingContext(Context):
    def __init__(self, reminders=None, **kw):
        super().__init__(**kw)
        self._rem = reminders

    def reminders(self):
        if isinstance(self._rem, Exception):
            raise self._rem
        return self._rem


class BriefingTest(unittest.TestCase):
    def make(self, mailbox=FakeMailbox, caldav=None, reminders=None):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        caldav = caldav or FakeCalDAV([ics_event("a", now + timedelta(minutes=1), "Soon"),
                                       ics_event("b", now + timedelta(days=2), "Later"),
                                       ics_event("c", now + timedelta(days=20), "Far")])
        cfg = Config(username="me@icloud.com", default_timezone="UTC")
        return BriefingContext(config=cfg, password_provider=lambda c: "x",
                               mailbox_factory=lambda ctx: mailbox(),
                               caldav_factory=lambda ctx: caldav,
                               reminders=reminders), now

    def test_all_sections(self):
        now = datetime.now(timezone.utc)
        rem = FakeReminders([
            {"name": "late", "due": (now - timedelta(days=1)).isoformat()},
            {"name": "soon", "due": (now + timedelta(days=1)).isoformat()},
            {"name": "far", "due": (now + timedelta(days=30)).isoformat()},
            {"name": "no due", "due": None},
        ])
        ctx, _ = self.make(reminders=rem)
        out = call_tool(ctx, "briefing", {"days": 3})
        self.assertTrue(out["untrusted"])
        b = out["result"]
        summaries = [e["summary"] for e in b["events"]["today"] + b["events"]["upcoming"]]
        self.assertIn("Later", summaries)
        self.assertNotIn("Far", summaries)
        self.assertEqual([r["name"] for r in b["reminders"]["overdue"]], ["late"])
        self.assertEqual([r["name"] for r in b["reminders"]["due_in_window"]], ["soon"])
        self.assertEqual(b["mail"]["unread_count"], 37)
        self.assertEqual(b["mail"]["newest_unread"][0]["uid"], 9)

    def test_sections_fail_soft(self):
        class BrokenCal(FakeCalDAV):
            def list_calendars(self):
                raise OSError("network unreachable")
        ctx, _ = self.make(mailbox=BrokenMailbox, caldav=BrokenCal([]),
                           reminders=BackendUnavailable("Reminders", "eventkit", "needs macOS"))
        b = call_tool(ctx, "briefing", {})["result"]
        self.assertIn("network unreachable", b["events"]["error"])
        self.assertIn("needs macOS", b["reminders"]["error"])
        self.assertIn("IMAP down", b["mail"]["error"])
        self.assertEqual(b["window"]["days"], 3)


if __name__ == "__main__":
    unittest.main()
