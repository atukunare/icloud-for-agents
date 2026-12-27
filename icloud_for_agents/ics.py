"""Minimal iCalendar (RFC 5545) parsing for VEVENT and VTODO.

Deliberately small: summary, start, end, location, all-day, status, and
whether the event repeats. ``expand_events`` expands RRULE (see rrule.py)
with EXDATE and RECURRENCE-ID overrides; RDATE is not expanded.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Dict, List, Optional, Tuple, Union

from . import sanitize

try:  # zoneinfo is stdlib on 3.9+, but tz data may be missing (e.g. Windows)
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore
    ZoneInfoNotFoundError = Exception  # type: ignore

DESCRIPTION_LIMIT = 2000


def get_tz(name: Optional[str]) -> Optional[tzinfo]:
    if not name:
        return None
    if name.upper() in ("UTC", "Z", "GMT", "ETC/UTC"):
        return timezone.utc
    if ZoneInfo is None:
        return None
    candidate = name.strip().strip('"')
    # Some producers prefix TZIDs, e.g. "/mozilla.org/20050126_1/Europe/Paris".
    for attempt in (candidate, candidate.lstrip("/"), "/".join(candidate.split("/")[-2:])):
        try:
            return ZoneInfo(attempt)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            continue
    return None


def unfold(text: str) -> List[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n[ \t]", "", text)
    return [line for line in text.split("\n") if line.strip()]


def parse_content_line(line: str) -> Tuple[str, Dict[str, str], str]:
    in_quote = False
    colon = -1
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
        elif ch == ":" and not in_quote:
            colon = i
            break
    if colon == -1:
        return line.strip().upper(), {}, ""
    head, value = line[:colon], line[colon + 1:]
    parts: List[str] = []
    buf = ""
    in_quote = False
    for ch in head:
        if ch == '"':
            in_quote = not in_quote
            buf += ch
        elif ch == ";" and not in_quote:
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    parts.append(buf)
    name = parts[0].strip().upper()
    params: Dict[str, str] = {}
    for p in parts[1:]:
        k, _, v = p.partition("=")
        params[k.strip().upper()] = v.strip().strip('"')
    return name, params, value


def unescape_text(value: str) -> str:
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value)


class Component:
    def __init__(self, name: str) -> None:
        self.name = name
        self.props: List[Tuple[str, Dict[str, str], str]] = []
        self.children: List["Component"] = []

    def get(self, name: str) -> Optional[Tuple[Dict[str, str], str]]:
        for n, params, value in self.props:
            if n == name:
                return params, value
        return None

    def get_all(self, name: str) -> List[Tuple[Dict[str, str], str]]:
        return [(params, value) for n, params, value in self.props if n == name]

    def has(self, name: str) -> bool:
        return any(n == name for n, _, _ in self.props)

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


def parse_components(text: str) -> List[Component]:
    roots: List[Component] = []
    stack: List[Component] = []
    for line in unfold(text):
        name, params, value = parse_content_line(line)
        if name == "BEGIN":
            comp = Component(value.strip().upper())
            if stack:
                stack[-1].children.append(comp)
            else:
                roots.append(comp)
            stack.append(comp)
        elif name == "END":
            if stack:
                stack.pop()
        elif stack:
            stack[-1].props.append((name, params, value))
    return roots


DateLike = Union[date, datetime]


def parse_datetime(value: str, params: Dict[str, str],
                   floating_tz: Optional[tzinfo] = None) -> Tuple[Optional[DateLike], bool, Optional[str]]:
    """Return (value, all_day, warning)."""
    v = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", v):
        try:
            return datetime.strptime(v[:8], "%Y%m%d").date(), True, None
        except ValueError:
            return None, True, "bad date %r" % v
    m = re.fullmatch(r"(\d{8}T\d{4,6})(Z?)", v)
    if not m:
        return None, False, "bad date-time %r" % v
    stamp = m.group(1)
    fmt = "%Y%m%dT%H%M%S" if len(stamp) == 15 else "%Y%m%dT%H%M"
    try:
        dt = datetime.strptime(stamp, fmt)
    except ValueError:
        return None, False, "bad date-time %r" % v
    if m.group(2) == "Z":
        return dt.replace(tzinfo=timezone.utc), False, None
    tzid = params.get("TZID")
    if tzid:
        tz = get_tz(tzid)
        if tz is None:
            return dt, False, "unknown TZID %r; time shown as local wall time" % tzid
        return dt.replace(tzinfo=tz), False, None
    if floating_tz is not None:
        return dt.replace(tzinfo=floating_tz), False, None
    return dt, False, None


_DURATION_RE = re.compile(
    r"^([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def parse_duration(value: str) -> Optional[timedelta]:
    m = _DURATION_RE.match(value.strip())
    if not m or value.strip() in ("P", "PT"):
        return None
    sign, w, d, h, mi, s = m.groups()
    td = timedelta(weeks=int(w or 0), days=int(d or 0), hours=int(h or 0),
                   minutes=int(mi or 0), seconds=int(s or 0))
    return -td if sign == "-" else td


def to_iso(value: Optional[DateLike], display_tz: Optional[tzinfo]) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None and display_tz is not None:
            value = value.astimezone(display_tz)
        return value.isoformat()
    return value.isoformat()


def _text(comp: Component, name: str, limit: Optional[int] = None) -> Optional[str]:
    got = comp.get(name)
    if not got:
        return None
    text = sanitize.clean(unescape_text(got[1]))
    if limit is not None and len(text) > limit:
        text = text[:limit] + "..."
    return text


def event_from_component(comp: Component, display_tz: Optional[tzinfo] = None) -> dict:
    warnings: List[str] = []
    start = end = None
    all_day = False
    got = comp.get("DTSTART")
    if got:
        start, all_day, warn = parse_datetime(got[1], got[0], display_tz)
        if warn:
            warnings.append(warn)
    got = comp.get("DTEND")
    if got:
        end, _, warn = parse_datetime(got[1], got[0], display_tz)
        if warn:
            warnings.append(warn)
    elif comp.get("DURATION") and start is not None:
        dur = parse_duration(comp.get("DURATION")[1])
        if dur is not None:
            end = start + dur
    elif start is not None and all_day:
        end = start + timedelta(days=1)
    return {
        "uid": _text(comp, "UID"),
        "summary": _text(comp, "SUMMARY") or "",
        "start": to_iso(start, display_tz),
        "end": to_iso(end, display_tz),
        "all_day": all_day,
        "location": _text(comp, "LOCATION"),
        "description": _text(comp, "DESCRIPTION", DESCRIPTION_LIMIT),
        "status": _text(comp, "STATUS"),
        "recurring": comp.has("RRULE") or comp.has("RDATE"),
        "recurrence_id": (comp.get("RECURRENCE-ID") or ({}, None))[1],
        "warnings": warnings,
        "_sort": _sort_key(start),
    }


def todo_from_component(comp: Component, display_tz: Optional[tzinfo] = None) -> dict:
    due = None
    due_all_day = False
    got = comp.get("DUE")
    if got:
        due, due_all_day, _ = parse_datetime(got[1], got[0], display_tz)
    status = (_text(comp, "STATUS") or "").upper()
    completed_at = None
    got = comp.get("COMPLETED")
    if got:
        completed_at, _, _ = parse_datetime(got[1], got[0], display_tz)
    priority = None
    got = comp.get("PRIORITY")
    if got and got[1].strip().isdigit():
        priority = int(got[1].strip())
    return {
        "uid": _text(comp, "UID"),
        "summary": _text(comp, "SUMMARY") or "",
        "due": to_iso(due, display_tz),
        "due_all_day": due_all_day,
        "completed": status == "COMPLETED" or completed_at is not None,
        "completed_at": to_iso(completed_at, display_tz),
        "priority": priority,
        "notes": _text(comp, "DESCRIPTION", DESCRIPTION_LIMIT),
        "_sort": _sort_key(due),
    }


def _sort_key(value: Optional[DateLike]) -> str:
    if value is None:
        return "9999"
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S")
        return value.strftime("%Y%m%dT%H%M%S")
    return value.strftime("%Y%m%dT000000")


def parse_events(ics_text: str, display_tz: Optional[tzinfo] = None) -> List[dict]:
    events = []
    for root in parse_components(ics_text):
        for comp in root.walk():
            if comp.name == "VEVENT":
                events.append(event_from_component(comp, display_tz))
    return events


def parse_todos(ics_text: str, display_tz: Optional[tzinfo] = None) -> List[dict]:
    todos = []
    for root in parse_components(ics_text):
        for comp in root.walk():
            if comp.name == "VTODO":
                todos.append(todo_from_component(comp, display_tz))
    return todos


def strip_sort(items: List[dict]) -> List[dict]:
    items.sort(key=lambda x: x.get("_sort", ""))
    for item in items:
        item.pop("_sort", None)
    return items


def _component_start(comp: Component, display_tz: Optional[tzinfo]) -> Optional[DateLike]:
    got = comp.get("DTSTART")
    if not got:
        return None
    value, _all_day, _warn = parse_datetime(got[1], got[0], display_tz)
    return value


def _exdates(comp: Component, display_tz: Optional[tzinfo]) -> List[DateLike]:
    out: List[DateLike] = []
    for params, value in comp.get_all("EXDATE"):
        for part in value.split(","):
            v, _a, _w = parse_datetime(part, params, display_tz)
            if v is not None:
                out.append(v)
    return out


def _shift(ev: dict, start: DateLike, master_start: DateLike, display_tz: Optional[tzinfo]) -> dict:
    occ = dict(ev)
    delta = start - master_start if type(start) is type(master_start) else timedelta(0)
    occ["start"] = to_iso(start, display_tz)
    if ev.get("_end_value") is not None:
        occ["end"] = to_iso(ev["_end_value"] + delta, display_tz)
    occ["_sort"] = _sort_key(start)
    occ["recurrence_id"] = to_iso(start, display_tz)
    return occ


def expand_events(ics_text: str, display_tz: Optional[tzinfo], window_start: datetime,
                  window_end: datetime) -> List[dict]:
    """Events in the window, with recurring events expanded into occurrences."""
    from . import rrule
    masters, overrides, singles = [], {}, []
    for root in parse_components(ics_text):
        for comp in root.walk():
            if comp.name != "VEVENT":
                continue
            ev = event_from_component(comp, display_tz)
            if comp.has("RECURRENCE-ID"):
                rid = comp.get("RECURRENCE-ID")
                rv, _a, _w = parse_datetime(rid[1], rid[0], display_tz)
                overrides[(ev["uid"], _sort_key(rv))] = ev
            elif comp.has("RRULE"):
                masters.append((comp, ev))
            else:
                singles.append(ev)
    out = list(singles)
    for comp, ev in masters:
        start = _component_start(comp, display_tz)
        end_got = comp.get("DTEND")
        end_value = parse_datetime(end_got[1], end_got[0], display_tz)[0] if end_got else None
        if end_value is None and start is not None:
            dur = parse_duration(comp.get("DURATION")[1]) if comp.get("DURATION") else None
            end_value = start + dur if dur else (start + timedelta(days=1) if not isinstance(start, datetime) else start)
        duration = (end_value - start) if (start is not None and end_value is not None
                                           and type(end_value) is type(start)) else timedelta(0)
        ev["_end_value"] = end_value
        try:
            ws = window_start - duration if isinstance(start, datetime) else (window_start.date() - duration)
            we = window_end if isinstance(start, datetime) else window_end.date()
            occs = rrule.expand(start, comp.get("RRULE")[1], ws, we, _exdates(comp, display_tz))
        except (rrule.UnsupportedRule, TypeError, ValueError) as exc:
            ev.pop("_end_value", None)
            ev["warnings"] = ev["warnings"] + ["recurrence not expanded: %s" % exc]
            out.append(ev)
            continue
        for occ_start in occs:
            key = (ev["uid"], _sort_key(occ_start))
            if key in overrides:
                out.append(overrides.pop(key))
            else:
                occ = _shift(ev, occ_start, start, display_tz)
                occ.pop("_end_value", None)
                out.append(occ)
    lo, hi = _sort_key(window_start), _sort_key(window_end)
    out.extend(ev for ev in overrides.values() if lo <= ev.get("_sort", "") < hi)
    return out
