"""Optional AI extraction using the Anthropic API (only used when ANTHROPIC_API_KEY is set)."""
from __future__ import annotations

import json
import os
import re

import requests

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")

LISTING_PROMPT = """You are extracting ART EXHIBITIONS from a gallery website's listings page.
Gallery: {gallery} ({town}). Today's date: {today}.{city_rule}

Return ONLY a JSON array. One object per exhibition (not talks, tours, workshops, courses,
family activities, films, performances, shop items or past/closed exhibitions):
  {{"title": str, "artist": str|null, "start": "YYYY-MM-DD"|null, "end": "YYYY-MM-DD"|null,
    "precision": "day"|"month"|"season", "date_text": str|null, "url": str|null, "image": str|null}}
- artist: the main artist(s) if the show is about named artists, else null (group/thematic shows).
- start/end: convert whatever the page says. "Spring 2027" -> start 2027-03-01, end 2027-05-31, precision "season".
  "Until 7 June 2027" -> start null, end 2027-06-07. "Opens 3 March 2027" -> start 2027-03-03, end null.
- url: the exhibition's own page, copied exactly from the links shown as [text](url).
- image: an image URL shown as (img: url) next to that exhibition, if any.
If there are none, return [].

PAGE:
{page}"""

DETAIL_PROMPT = """This is the web page for one item at {gallery} ({town}). Today's date: {today}.
Return ONLY a JSON object:
  {{"is_exhibition": bool, "title": str, "artist": str|null, "start": "YYYY-MM-DD"|null,
    "end": "YYYY-MM-DD"|null, "precision": "day"|"month"|"season", "date_text": str|null}}
is_exhibition is false for talks, tours, workshops, courses, events, films, shop pages, or index pages.
artist: the main artist(s) if the show is about named artists, else null.

PAGE:
{page}"""


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _call(prompt: str, max_tokens: int = 4000) -> str | None:
    r = requests.post(
        API_URL,
        headers={
            "x-api-key": os.environ["ANTHROPIC_API_KEY"],
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={"model": MODEL, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]},
        timeout=120,
    )
    r.raise_for_status()
    data = r.json()
    usage = data.get("usage", {})
    _call.tokens_in += usage.get("input_tokens", 0)
    _call.tokens_out += usage.get("output_tokens", 0)
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


_call.tokens_in = 0
_call.tokens_out = 0


def usage() -> tuple[int, int]:
    return _call.tokens_in, _call.tokens_out


def _json(text: str | None):
    if not text:
        return None
    m = re.search(r"(\[.*\]|\{.*\})", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


def extract_listing(page: str, gallery: dict, today: str) -> list[dict]:
    city = gallery.get("city_filter")
    city_rule = f"\nThis gallery has venues in several cities: include ONLY exhibitions in {city}." if city else ""
    out = _json(_call(LISTING_PROMPT.format(
        gallery=gallery["name"], town=gallery["town"], today=today, city_rule=city_rule, page=page)))
    return [x for x in out if isinstance(x, dict) and x.get("title")] if isinstance(out, list) else []


def extract_detail(page: str, gallery: dict, today: str) -> dict | None:
    out = _json(_call(DETAIL_PROMPT.format(
        gallery=gallery["name"], town=gallery["town"], today=today, page=page[:12000]), max_tokens=600))
    return out if isinstance(out, dict) else None
