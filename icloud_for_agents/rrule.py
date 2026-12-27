"""Small RRULE expander (RFC 5545 subset), standard library only.

Supports FREQ=DAILY/WEEKLY/MONTHLY/YEARLY with INTERVAL, COUNT, UNTIL,
BYDAY (plain days for WEEKLY; plain or ordinal like 2MO / -1FR for MONTHLY and
YEARLY), BYMONTHDAY, BYMONTH and BYSETPOS is not supported. Unsupported parts
make `expand` raise UnsupportedRule so callers can fall back to the master.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterator, List, Optional, Tuple, Union

DateLike = Union[date, datetime]
DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
MAX_STEPS = 20000


class UnsupportedRule(ValueError):
    pass


def parse_rule(value: str) -> Dict[str, str]:
    parts = {}
    for item in value.strip().split(";"):
        if "=" in item:
            k, v = item.split("=", 1)
            parts[k.strip().upper()] = v.strip().upper()
    return parts


def _parse_until(value: str, like: DateLike) -> DateLike:
    m = re.fullmatch(r"(\d{8})(?:T(\d{6})(Z?))?", value)
    if not m:
        raise UnsupportedRule("bad UNTIL %r" % value)
    d = datetime.strptime(m.group(1), "%Y%m%d")
    if m.group(2):
        d = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
        if m.group(3) == "Z":
            d = d.replace(tzinfo=timezone.utc)
    if isinstance(like, datetime):
        if not m.group(2):
            d = d.replace(hour=23, minute=59, second=59)
        if d.tzinfo is None and like.tzinfo is not None:
            d = d.replace(tzinfo=like.tzinfo)
        if d.tzinfo is not None and like.tzinfo is None:
            d = d.replace(tzinfo=None)
        return d
    return d.date()


def _byday(value: str) -> List[Tuple[Optional[int], int]]:
    out = []
    for tok in value.split(","):
        m = re.fullmatch(r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)", tok.strip())
        if not m:
            raise UnsupportedRule("bad BYDAY %r" % tok)
        out.append((int(m.group(1)) if m.group(1) else None, DAYS.index(m.group(2))))
    return out


def _with_date(start: DateLike, d: date) -> DateLike:
    if isinstance(start, datetime):
        return start.replace(year=d.year, month=d.month, day=d.day)
    return d


def _month_days(year: int, month: int, rule: Dict[str, str], start: date) -> List[date]:
    ndays = calendar.monthrange(year, month)[1]
    days: List[date] = []
    if "BYDAY" in rule:
        for ordinal, wd in _byday(rule["BYDAY"]):
            matches = [date(year, month, d) for d in range(1, ndays + 1)
                       if date(year, month, d).weekday() == wd]
            if ordinal is None:
                days.extend(matches)
            elif 1 <= abs(ordinal) <= len(matches):
                days.append(matches[ordinal - 1] if ordinal > 0 else matches[ordinal])
    elif "BYMONTHDAY" in rule:
        for tok in rule["BYMONTHDAY"].split(","):
            n = int(tok)
            d = n if n > 0 else ndays + n + 1
            if 1 <= d <= ndays:
                days.append(date(year, month, d))
    else:
        if start.day <= ndays:  # RFC 5545: invalid dates (Feb 30) are skipped
            days.append(date(year, month, start.day))
    if "BYMONTHDAY" in rule and "BYDAY" in rule:
        keep = set()
        for tok in rule["BYMONTHDAY"].split(","):
            n = int(tok)
            keep.add(n if n > 0 else ndays + n + 1)
        days = [d for d in days if d.day in keep]
    return sorted(set(days))


def _candidates(start: DateLike, rule: Dict[str, str]) -> Iterator[DateLike]:
    for key in ("BYSETPOS", "BYWEEKNO", "BYYEARDAY", "BYHOUR", "BYMINUTE", "BYSECOND"):
        if key in rule:
            raise UnsupportedRule("%s is not supported" % key)
    freq = rule.get("FREQ")
    interval = int(rule.get("INTERVAL", "1") or 1)
    sd = start.date() if isinstance(start, datetime) else start
    months = [int(m) for m in rule["BYMONTH"].split(",")] if "BYMONTH" in rule else None
    if freq == "DAILY":
        step = 0
        while True:
            d = sd + timedelta(days=step * interval)
            if months is None or d.month in months:
                yield _with_date(start, d)
            step += 1
    elif freq == "WEEKLY":
        wdays = sorted({wd for _o, wd in _byday(rule["BYDAY"])}) if "BYDAY" in rule else [sd.weekday()]
        week0 = sd - timedelta(days=sd.weekday())
        step = 0
        while True:
            week = week0 + timedelta(weeks=step * interval)
            for wd in wdays:
                d = week + timedelta(days=wd)
                if d >= sd and (months is None or d.month in months):
                    yield _with_date(start, d)
            step += 1
    elif freq == "MONTHLY":
        step = 0
        while True:
            total = sd.month - 1 + step * interval
            y, m = sd.year + total // 12, total % 12 + 1
            if months is None or m in months:
                for d in _month_days(y, m, rule, sd):
                    if d >= sd:
                        yield _with_date(start, d)
            step += 1
    elif freq == "YEARLY":
        step = 0
        while True:
            y = sd.year + step * interval
            for m in (months or [sd.month]):
                sub = dict(rule)
                if "BYDAY" not in rule and "BYMONTHDAY" not in rule:
                    sub["BYMONTHDAY"] = str(sd.day)
                for d in _month_days(y, m, sub, sd):
                    if d >= sd:
                        yield _with_date(start, d)
            step += 1
    else:
        raise UnsupportedRule("FREQ=%s is not supported" % freq)


def _cmp(a: DateLike, b: DateLike) -> Tuple[DateLike, DateLike]:
    """Make two values comparable (date vs datetime, aware vs naive)."""
    if isinstance(a, datetime) != isinstance(b, datetime):
        a = a.date() if isinstance(a, datetime) else a
        b = b.date() if isinstance(b, datetime) else b
        return a, b
    if isinstance(a, datetime) and (a.tzinfo is None) != (b.tzinfo is None):
        return a.replace(tzinfo=None), b.replace(tzinfo=None)
    return a, b


def expand(start: DateLike, rule_text: str, window_start: DateLike, window_end: DateLike,
           exdates: Optional[List[DateLike]] = None, limit: int = 1000) -> List[DateLike]:
    """Occurrence starts of `rule_text` from `start` that fall in [window_start, window_end)."""
    rule = parse_rule(rule_text)
    count = int(rule["COUNT"]) if "COUNT" in rule else None
    until = _parse_until(rule["UNTIL"], start) if "UNTIL" in rule else None
    ex = set()
    for e in exdates or []:
        ex.add(e.date() if isinstance(e, datetime) and not isinstance(start, datetime) else e)
    out: List[DateLike] = []
    seen = 0
    for i, occ in enumerate(_candidates(start, rule)):
        if i > MAX_STEPS:
            break
        if until is not None:
            a, b = _cmp(occ, until)
            if a > b:
                break
        seen += 1
        if count is not None and seen > count:
            break
        a, b = _cmp(occ, window_end)
        if a >= b:
            break
        if occ in ex:
            continue
        a, b = _cmp(occ, window_start)
        if a >= b:
            out.append(occ)
            if len(out) >= limit:
                break
    return out
