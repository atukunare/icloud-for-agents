"""Read-only CalDAV client for iCloud (stdlib urllib + ElementTree).

Discovery follows RFC 6764/4791: PROPFIND current-user-principal on the
base URL, then calendar-home-set on the principal, then a Depth: 1 PROPFIND
on the home to list calendars. Events come from a REPORT calendar-query
with a time-range filter.
"""

from __future__ import annotations

import base64
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from . import __version__, sanitize

NS = {
    "d": "DAV:",
    "c": "urn:ietf:params:xml:ns:caldav",
    "cs": "http://calendarserver.org/ns/",
    "ic": "http://apple.com/ns/ical/",
}

D = "{DAV:}"
C = "{urn:ietf:params:xml:ns:caldav}"
IC = "{http://apple.com/ns/ical/}"

MAX_REDIRECTS = 5
TIMEOUT = 30


class CalDAVError(Exception):
    pass


class CalDAVAuthError(CalDAVError):
    pass


# -------------------------------------------------------------- XML
PROPFIND_PRINCIPAL = b"""<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:"><d:prop><d:current-user-principal/></d:prop></d:propfind>"""

PROPFIND_HOME = b"""<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:prop><c:calendar-home-set/></d:prop></d:propfind>"""

PROPFIND_CALENDARS = b"""<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"
 xmlns:cs="http://calendarserver.org/ns/" xmlns:ic="http://apple.com/ns/ical/">
<d:prop><d:displayname/><d:resourcetype/><c:supported-calendar-component-set/>
<cs:getctag/><ic:calendar-color/></d:prop></d:propfind>"""


def calendar_query(component: str, start: Optional[str] = None, end: Optional[str] = None) -> bytes:
    time_range = ""
    if start and end:
        time_range = '<c:time-range start="%s" end="%s"/>' % (start, end)
    return ("""<?xml version="1.0" encoding="utf-8"?>
<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:prop><d:getetag/><c:calendar-data/></d:prop>
<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="%s">%s</c:comp-filter>
</c:comp-filter></c:filter></c:calendar-query>""" % (component, time_range)).encode("utf-8")


def caldav_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def parse_multistatus(body: bytes) -> List[dict]:
    """Return [{href, props: {clark_tag: Element}}] for 200 propstats."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise CalDAVError("invalid XML from CalDAV server: %s" % exc)
    out = []
    for resp in root.findall("d:response", NS):
        href = (resp.findtext("d:href", default="", namespaces=NS) or "").strip()
        props: Dict[str, ET.Element] = {}
        for propstat in resp.findall("d:propstat", NS):
            status = propstat.findtext("d:status", default="", namespaces=NS) or ""
            if not re.search(r"\s2\d\d(\s|$)", status):
                continue
            prop = propstat.find("d:prop", NS)
            if prop is None:
                continue
            for child in prop:
                props[child.tag] = child
        out.append({"href": href, "props": props})
    return out


def _first_href(el: Optional[ET.Element]) -> Optional[str]:
    if el is None:
        return None
    href = el.find("d:href", NS)
    if href is None or not (href.text or "").strip():
        return None
    return href.text.strip()


def calendars_from_multistatus(responses: List[dict], base_url: str) -> List[dict]:
    calendars = []
    for r in responses:
        props = r["props"]
        rtype = props.get(D + "resourcetype")
        if rtype is None or rtype.find(C + "calendar") is None:
            continue
        comps_el = props.get(C + "supported-calendar-component-set")
        comps = []
        if comps_el is not None:
            comps = [c.get("name", "").upper() for c in comps_el.findall(C + "comp")]
        name_el = props.get(D + "displayname")
        color_el = props.get(IC + "calendar-color")
        calendars.append({
            "name": sanitize.clean((name_el.text or "").strip()) if name_el is not None else "",
            "url": urllib.parse.urljoin(base_url, r["href"]),
            "components": comps or ["VEVENT"],
            "color": (color_el.text or "").strip() if color_el is not None else None,
        })
    return calendars


def calendar_data_from_multistatus(responses: List[dict]) -> List[Tuple[str, str]]:
    out = []
    for r in responses:
        el = r["props"].get(C + "calendar-data")
        if el is not None and el.text:
            out.append((r["href"], el.text))
    return out


# ------------------------------------------------------------ client
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None  # we follow redirects ourselves, with a host check


def _registrable(host: str) -> str:
    parts = (host or "").lower().split(".")
    return ".".join(parts[-2:])


class CalDAVClient:
    def __init__(self, base_url: str, username: str, password: str, opener=None) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self.username = username
        self._auth = "Basic " + base64.b64encode(
            ("%s:%s" % (username, password)).encode("utf-8")).decode("ascii")
        self._opener = opener or urllib.request.build_opener(_NoRedirect())
        self._allowed_domain = _registrable(urllib.parse.urlparse(self.base_url).hostname or "")
        self._home: Optional[str] = None

    def _request(self, method: str, url: str, body: bytes, depth: str) -> Tuple[int, bytes, str]:
        for _ in range(MAX_REDIRECTS + 1):
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme != "https" or _registrable(parsed.hostname or "") != self._allowed_domain:
                raise CalDAVError("refusing to send credentials to %s" % parsed.netloc)
            req = urllib.request.Request(url, data=body, method=method, headers={
                "Authorization": self._auth,
                "Depth": depth,
                "Content-Type": "application/xml; charset=utf-8",
                "User-Agent": "icloud-for-agents/%s" % __version__,
            })
            try:
                with self._opener.open(req, timeout=TIMEOUT) as resp:
                    return resp.status, resp.read(), url
            except urllib.error.HTTPError as exc:
                if exc.code in (301, 302, 307, 308) and exc.headers.get("Location"):
                    url = urllib.parse.urljoin(url, exc.headers["Location"])
                    continue
                if exc.code in (401, 403):
                    raise CalDAVAuthError(
                        "CalDAV authentication failed (HTTP %d). Check ICLOUD_USERNAME and the "
                        "app-specific password." % exc.code)
                raise CalDAVError("CalDAV %s failed: HTTP %d" % (method, exc.code))
            except urllib.error.URLError as exc:
                raise CalDAVError("cannot reach CalDAV server: %s" % sanitize.scrub(str(exc.reason)))
        raise CalDAVError("too many redirects")

    def _propfind(self, url: str, body: bytes, depth: str) -> Tuple[List[dict], str]:
        status, data, final = self._request("PROPFIND", url, body, depth)
        return parse_multistatus(data), final

    def calendar_home(self) -> str:
        if self._home:
            return self._home
        responses, final = self._propfind(self.base_url, PROPFIND_PRINCIPAL, "0")
        principal = None
        for r in responses:
            principal = _first_href(r["props"].get(D + "current-user-principal"))
            if principal:
                break
        if not principal:
            raise CalDAVError("CalDAV server returned no current-user-principal")
        principal_url = urllib.parse.urljoin(final, principal)
        responses, final = self._propfind(principal_url, PROPFIND_HOME, "0")
        home = None
        for r in responses:
            home = _first_href(r["props"].get(C + "calendar-home-set"))
            if home:
                break
        if not home:
            raise CalDAVError("CalDAV server returned no calendar-home-set")
        self._home = urllib.parse.urljoin(final, home)
        return self._home

    def list_calendars(self) -> List[dict]:
        home = self.calendar_home()
        responses, final = self._propfind(home, PROPFIND_CALENDARS, "1")
        return calendars_from_multistatus(responses, final)

    def query(self, calendar_url: str, component: str,
              start: Optional[datetime] = None, end: Optional[datetime] = None) -> List[Tuple[str, str]]:
        body = calendar_query(component, caldav_utc(start) if start else None,
                              caldav_utc(end) if end else None)
        status, data, _ = self._request("REPORT", calendar_url, body, "1")
        return calendar_data_from_multistatus(parse_multistatus(data))
