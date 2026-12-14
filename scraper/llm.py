"""Optional AI extraction using the Anthropic API (only used when ANTHROPIC_API_KEY is set)."""
from __future__ import annotations

import json
import os
import re

import requests

API_URL = "https://api.anthropic.com/v1/messages"
# The workflow passes an empty string when the ANTHROPIC_MODEL variable isn't set, so use `or`.
MODEL = (os.environ.get("ANTHROPIC_MODEL") or "").strip() or "claude-haiku-5-5"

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


# Set when the API refuses us in a way that won't fix itself mid-run (bad key, no credit,
# unknown model). Once set, AI extraction is skipped for the rest of the run and the
# reason is reported in the run summary and the alert issue.
disabled_reason: str | None = None
errors = 0


class LLMError(RuntimeError):
    pass


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY")) and disabled_reason is None


def _call(prompt: str, max_tokens: int = 4000) -> str | None:
    global disabled_reason, errors
    if disabled_reason:
        raise LLMError(disabled_reason)
    try:
        r = requests.post(
            API_URL,
            headers={
                "x-api-key": os.environ["ANTHROPIC_API_KEY"].strip(),
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={"model": MODEL, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]},
            timeout=120,
        )
    except requests.RequestException as e:
        errors += 1
        raise LLMError(f"network error: {e}") from e
    if r.status_code >= 400:
        errors += 1
        try:
            msg = r.json().get("error", {}).get("message") or r.text[:300]
        except ValueError:
            msg = r.text[:300]
        msg = f"Anthropic API {r.status_code}: {msg}"
        if r.status_code in (400, 401, 403, 404):
            disabled_reason = msg
        raise LLMError(msg)
    data = r.json()
    usage = data.get("usage", {})
    _tokens[0] += usage.get("input_tokens", 0)
    _tokens[1] += usage.get("output_tokens", 0)
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


_tokens = [0, 0]


def usage() -> tuple[int, int]:
    return _tokens[0], _tokens[1]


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


# ------------------------------------------------------------------ categories
PERIODS = ["21st century", "20th century", "Before 1900"]
MEDIUMS = ["Painting", "Sculpture", "Photography", "Drawing & print", "Craft & design",
           "Film & installation", "History & antiquities"]

CLASSIFY_PROMPT = """Tag each art exhibition below for a gallery-listings website. Use your knowledge of the
artists and of art history; the descriptions may be short.

period: when the works on show were made (1-2 values): {periods}
  Use "21st century" for living artists working now. A show pairing old and new work gets both.
medium: the main kinds of work on show (1-2 values): {mediums}
  "Drawing & print" = drawings, prints, works on paper, illustration.
  "Craft & design" = ceramics, textiles, glass, furniture, fashion, wallpaper, architecture, design.
  "Film & installation" = video, film, installation, sound, performance, digital or immersive work.
  "History & antiquities" = archaeology, ancient or historical objects, social history.
  A broad mixed or group show takes the two most prominent.

Return ONLY a JSON object mapping each id to {{"period": [...], "medium": [...]}}, using only the values above.

EXHIBITIONS:
{items}"""


def classify(batch: list[dict]) -> dict:
    """batch: [{id, title, artist, gallery, description}] -> {id: {period: [...], medium: [...]}}"""
    lines = []
    for b in batch:
        bits = [f'id={b["id"]}', f'title="{b["title"]}"']
        if b.get("artist"):
            bits.append(f'artist="{b["artist"]}"')
        bits.append(f'gallery="{b["gallery"]}"')
        if b.get("description"):
            bits.append(f'about="{b["description"][:300]}"')
        lines.append("- " + "; ".join(bits))
    out = _json(_call(CLASSIFY_PROMPT.format(periods=", ".join(PERIODS), mediums=", ".join(MEDIUMS),
                                             items="\n".join(lines)), max_tokens=3000))
    if not isinstance(out, dict):
        return {}
    clean = {}
    for k, v in out.items():
        if isinstance(v, dict):
            clean[k] = {"period": [p for p in v.get("period") or [] if p in PERIODS][:2],
                        "medium": [m for m in v.get("medium") or [] if m in MEDIUMS][:2]}
    return clean
