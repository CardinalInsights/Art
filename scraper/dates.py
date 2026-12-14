"""Find exhibition date ranges in free text, UK style ("12 March – 7 June 2027")."""
from __future__ import annotations

import re
from datetime import date

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
SEASONS = {"spring": (3, 5), "summer": (6, 8), "autumn": (9, 11), "fall": (9, 11), "winter": (12, 2)}

M = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
D = r"(\d{1,2})(?:st|nd|rd|th)?"
Y = r"(\d{4})"
DASH = r"\s*(?:-|–|—|to|until|till)\s*"
WD = r"(?:(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)[a-z]*,?\s+)?"

# Ordered most specific first.
PATTERNS = [
    # 12 March 2026 – 7 June 2027
    ("dmy-dmy", re.compile(WD + D + r"\s+" + M + r",?\s+" + Y + DASH + WD + D + r"\s+" + M + r",?\s+" + Y, re.I)),
    # 12 March – 7 June 2027
    ("dm-dmy", re.compile(WD + D + r"\s+" + M + DASH + WD + D + r"\s+" + M + r",?\s+" + Y, re.I)),
    # 12 – 28 March 2027
    ("d-dmy", re.compile(WD + D + DASH + WD + D + r"\s+" + M + r",?\s+" + Y, re.I)),
    # March 12, 2026 – June 7, 2027 (US style, used by some international sites)
    ("mdy-mdy", re.compile(M + r"\s+" + D + r",?\s+" + Y + DASH + M + r"\s+" + D + r",?\s+" + Y, re.I)),
    # March 2026 – June 2027
    ("my-my", re.compile(M + r"\s+" + Y + DASH + M + r"\s+" + Y, re.I)),
    # Until / ends / closes 7 June 2027
    ("until", re.compile(r"\b(?:until|ends?|closes?|closing|runs? until|on (?:display|view|show) until)\s+" + WD + D + r"\s+" + M + r",?\s+" + Y, re.I)),
    # From / opens 12 March 2027
    ("from", re.compile(r"\b(?:from|opens?|opening|starts?|launch(?:es)?)\s+(?:on\s+)?" + WD + D + r"\s+" + M + r",?\s+" + Y, re.I)),
    # Spring 2027
    ("season", re.compile(r"\b(spring|summer|autumn|fall|winter)\s+" + Y, re.I)),
]


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _month(s: str) -> int:
    key = s.lower().rstrip(".")
    return MONTHS.get(key) or MONTHS[key[:3]]


def _end_of_month(y: int, m: int) -> date:
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def parse_range(text: str) -> dict | None:
    """Return {'start','end','precision','date_text'} for the first date range found, else None.

    start/end are ISO strings or None. precision is 'day', 'month' or 'season'.
    """
    if not text:
        return None
    t = re.sub(r"\s+", " ", text)
    best = None
    for kind, rx in PATTERNS:
        m = rx.search(t)
        if not m:
            continue
        # Prefer the earliest match among the most specific kinds: a full range beats an
        # "until" that happens to appear earlier, but among ranges take the first in the text.
        res = _build(kind, m.groups())
        if res is None:
            continue
        res["date_text"] = m.group(0).strip()
        res["_pos"] = m.start()
        if best is None:
            best = res
            # Full ranges are decisive; stop at the first kind that matches.
            if kind in ("dmy-dmy", "dm-dmy", "d-dmy", "mdy-mdy", "my-my"):
                break
        elif res["_pos"] < best["_pos"] and best["precision"] == res["precision"]:
            best = res
    if best:
        best.pop("_pos", None)
    return best


def _build(kind: str, g: tuple) -> dict | None:
    s = e = None
    precision = "day"
    if kind == "dmy-dmy":
        s = _mk(int(g[2]), _month(g[1]), int(g[0]))
        e = _mk(int(g[5]), _month(g[4]), int(g[3]))
    elif kind == "dm-dmy":
        ey, em, ed = int(g[4]), _month(g[3]), int(g[2])
        sm = _month(g[1])
        sy = ey - 1 if sm > em else ey
        s, e = _mk(sy, sm, int(g[0])), _mk(ey, em, ed)
    elif kind == "d-dmy":
        y, m = int(g[3]), _month(g[2])
        s, e = _mk(y, m, int(g[0])), _mk(y, m, int(g[1]))
    elif kind == "mdy-mdy":
        s = _mk(int(g[2]), _month(g[0]), int(g[1]))
        e = _mk(int(g[5]), _month(g[3]), int(g[4]))
    elif kind == "my-my":
        s = date(int(g[1]), _month(g[0]), 1)
        e = _end_of_month(int(g[3]), _month(g[2]))
        precision = "month"
    elif kind == "until":
        e = _mk(int(g[2]), _month(g[1]), int(g[0]))
    elif kind == "from":
        s = _mk(int(g[2]), _month(g[1]), int(g[0]))
    elif kind == "season":
        a, b = SEASONS[g[0].lower()]
        y = int(g[1])
        s = date(y, a, 1)
        e = _end_of_month(y + (b < a), b)
        precision = "season"
    if s is None and e is None:
        return None
    if s and e and e < s:
        return None
    return {"start": s.isoformat() if s else None, "end": e.isoformat() if e else None, "precision": precision}


def parse_iso(value) -> str | None:
    """Normalise a JSON-LD style date ('2027-03-12', '2027-03-12T10:00:00+00:00') to YYYY-MM-DD."""
    if not value or not isinstance(value, str):
        return None
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", value.strip())
    if m and _mk(int(m.group(1)), int(m.group(2)), int(m.group(3))):
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    r = parse_range(value)
    if r:
        return r["start"] or r["end"]
    return None
