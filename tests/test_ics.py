import unittest
from datetime import timezone

from icloud_for_agents import caldav, ics

try:
    from zoneinfo import ZoneInfo
    SEOUL = ZoneInfo("Asia/Seoul")
except Exception:  # tz database missing
    SEOUL = None

CAL = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Apple Inc.//iCloud//EN\r\n"
    "BEGIN:VTIMEZONE\r\nTZID:Asia/Seoul\r\nEND:VTIMEZONE\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:ev-1\r\n"
    "DTSTART;TZID=Asia/Seoul:20261228T090000\r\n"
    "DTEND;TZID=Asia/Seoul:20261228T100000\r\n"
    "SUMMARY:Team sync\\, weekly\r\n"
    "LOCATION:Room \"A\"\\; 3F\r\n"
    "DESCRIPTION:Line one\\nLine two that is folded\r\n"
    "  across lines\u200b\r\n"
    "RRULE:FREQ=WEEKLY;BYDAY=MO\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:ev-2\r\n"
    "DTSTART;VALUE=DATE:20261231\r\n"
    "SUMMARY:New Year's Eve\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:ev-3\r\n"
    "DTSTART:20261229T010000Z\r\n"
    "DURATION:PT1H30M\r\n"
    "SUMMARY:UTC call\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)

TODOS = (
    "BEGIN:VCALENDAR\nBEGIN:VTODO\nUID:t1\nSUMMARY:Buy milk\nDUE;VALUE=DATE:20261230\n"
    "PRIORITY:1\nEND:VTODO\nBEGIN:VTODO\nUID:t2\nSUMMARY:Done thing\nSTATUS:COMPLETED\n"
    "COMPLETED:20261201T120000Z\nEND:VTODO\nEND:VCALENDAR\n"
)


class ICSTest(unittest.TestCase):
    def test_content_line_with_quoted_colon(self):
        name, params, value = ics.parse_content_line(
            'ATTENDEE;CN="Doe: John";ROLE=REQ-PARTICIPANT:mailto:j@example.com')
        self.assertEqual(name, "ATTENDEE")
        self.assertEqual(params["CN"], "Doe: John")
        self.assertEqual(value, "mailto:j@example.com")

    def test_unfold(self):
        self.assertEqual(ics.unfold("A:one\r\n two\r\nB:x\r\n"), ["A:onetwo", "B:x"])

    @unittest.skipIf(SEOUL is None, "tz database not available")
    def test_events(self):
        events = ics.strip_sort(ics.parse_events(CAL, SEOUL))
        self.assertEqual([e["uid"] for e in events], ["ev-1", "ev-3", "ev-2"])
        team, utc_call, nye = events
        self.assertEqual(team["summary"], "Team sync, weekly")
        self.assertEqual(team["location"], 'Room "A"; 3F')
        self.assertEqual(team["description"], "Line one\nLine two that is folded across lines")
        self.assertEqual(team["start"], "2026-12-28T09:00:00+09:00")
        self.assertEqual(team["end"], "2026-12-28T10:00:00+09:00")
        self.assertTrue(team["recurring"])
        self.assertFalse(team["all_day"])
        self.assertEqual(nye["start"], "2026-12-31")
        self.assertEqual(nye["end"], "2027-01-01")
        self.assertTrue(nye["all_day"])
        self.assertEqual(utc_call["start"], "2026-12-29T10:00:00+09:00")
        self.assertEqual(utc_call["end"], "2026-12-29T11:30:00+09:00")
        self.assertNotIn("_sort", team)

    def test_events_utc_display(self):
        events = ics.parse_events(CAL, timezone.utc)
        utc_call = [e for e in events if e["uid"] == "ev-3"][0]
        self.assertEqual(utc_call["start"], "2026-12-29T01:00:00+00:00")

    def test_unknown_tzid_warns(self):
        text = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART;TZID=Not/AZone:20261228T090000\nEND:VEVENT\nEND:VCALENDAR\n"
        ev = ics.parse_events(text, timezone.utc)[0]
        self.assertEqual(ev["start"], "2026-12-28T09:00:00")
        self.assertTrue(ev["warnings"])

    def test_duration(self):
        self.assertEqual(ics.parse_duration("P1DT2H").total_seconds(), 26 * 3600)
        self.assertEqual(ics.parse_duration("-PT15M").total_seconds(), -900)
        self.assertIsNone(ics.parse_duration("bogus"))

    def test_todos(self):
        todos = ics.strip_sort(ics.parse_todos(TODOS, timezone.utc))
        # sorted by due date; items without a due date go last
        self.assertEqual(todos[1]["summary"], "Done thing")
        self.assertTrue(todos[1]["completed"])
        self.assertEqual(todos[1]["completed_at"], "2026-12-01T12:00:00+00:00")
        milk = todos[0]
        self.assertEqual((milk["due"], milk["priority"], milk["completed"]), ("2026-12-30", 1, False))


MULTISTATUS_PRINCIPAL = b"""<?xml version="1.0"?>
<multistatus xmlns="DAV:"><response><href>/</href><propstat><prop>
<current-user-principal><href>/123456/principal/</href></current-user-principal>
</prop><status>HTTP/1.1 200 OK</status></propstat></response></multistatus>"""

MULTISTATUS_CALS = b"""<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:ic="http://apple.com/ns/ical/">
<d:response><d:href>/123456/calendars/</d:href><d:propstat><d:prop>
<d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>
<d:response><d:href>/123456/calendars/home/</d:href><d:propstat><d:prop>
<d:displayname>Home</d:displayname><d:resourcetype><d:collection/><c:calendar/></d:resourcetype>
<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>
<ic:calendar-color>#FF2968</ic:calendar-color></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>
<d:propstat><d:prop><d:getctag/></d:prop><d:status>HTTP/1.1 404 Not Found</d:status></d:propstat></d:response>
<d:response><d:href>/123456/calendars/tasks/</d:href><d:propstat><d:prop>
<d:displayname>Tasks</d:displayname><d:resourcetype><d:collection/><c:calendar/></d:resourcetype>
<c:supported-calendar-component-set><c:comp name="VTODO"/></c:supported-calendar-component-set>
</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>
</d:multistatus>"""


class FakeResponse:
    def __init__(self, status, body):
        self.status, self._body = status, body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    def __init__(self, routes):
        self.routes = routes
        self.requests = []

    def open(self, req, timeout=None):
        import urllib.error
        self.requests.append((req.get_method(), req.full_url, req.headers.get("Depth")))
        route = self.routes[(req.get_method(), req.full_url)]
        if isinstance(route, str):  # redirect
            raise urllib.error.HTTPError(req.full_url, 301, "Moved", {"Location": route}, None)
        return FakeResponse(207, route)


class CalDAVTest(unittest.TestCase):
    def test_parse_multistatus_and_calendars(self):
        responses = caldav.parse_multistatus(MULTISTATUS_CALS)
        self.assertEqual(len(responses), 3)
        cals = caldav.calendars_from_multistatus(responses, "https://p42-caldav.icloud.com/")
        self.assertEqual([c["name"] for c in cals], ["Home", "Tasks"])
        self.assertEqual(cals[0]["url"], "https://p42-caldav.icloud.com/123456/calendars/home/")
        self.assertEqual(cals[1]["components"], ["VTODO"])
        self.assertEqual(cals[0]["color"], "#FF2968")

    def test_discovery_follows_redirect_and_joins_urls(self):
        home = (b'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
                b'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response><d:href>/123456/principal/</d:href>'
                b'<d:propstat><d:prop><c:calendar-home-set><d:href>https://p42-caldav.icloud.com:443/123456/calendars/'
                b'</d:href></c:calendar-home-set></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>'
                b'</d:response></d:multistatus>')
        opener = FakeOpener({
            ("PROPFIND", "https://caldav.icloud.com/"): "https://p42-caldav.icloud.com/",
            ("PROPFIND", "https://p42-caldav.icloud.com/"): MULTISTATUS_PRINCIPAL,
            ("PROPFIND", "https://p42-caldav.icloud.com/123456/principal/"): home,
            ("PROPFIND", "https://p42-caldav.icloud.com:443/123456/calendars/"): MULTISTATUS_CALS,
        })
        client = caldav.CalDAVClient("https://caldav.icloud.com", "me@icloud.com", "secret", opener=opener)
        cals = client.list_calendars()
        self.assertEqual(len(cals), 2)
        self.assertEqual(client.calendar_home(), "https://p42-caldav.icloud.com:443/123456/calendars/")
        self.assertEqual(opener.requests[-1][2], "1")

    def test_refuses_redirect_off_icloud(self):
        opener = FakeOpener({("PROPFIND", "https://caldav.icloud.com/"): "https://evil.example.com/"})
        client = caldav.CalDAVClient("https://caldav.icloud.com", "me@icloud.com", "secret", opener=opener)
        with self.assertRaises(caldav.CalDAVError) as cm:
            client.calendar_home()
        self.assertNotIn("secret", str(cm.exception))

    def test_calendar_query_body(self):
        body = caldav.calendar_query("VEVENT", "20261227T000000Z", "20270103T000000Z").decode()
        self.assertIn('<c:comp-filter name="VEVENT"><c:time-range start="20261227T000000Z" '
                      'end="20270103T000000Z"/>', body)
        import xml.etree.ElementTree as ET
        ET.fromstring(body.encode())  # well-formed


if __name__ == "__main__":
    unittest.main()
