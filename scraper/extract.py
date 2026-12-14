"""Pull exhibition data out of gallery HTML without any paid services."""
from __future__ import annotations

import html as htmllib
import json
import re
from datetime import date
from urllib.parse import urljoin, urlparse, urldefrag

from bs4 import BeautifulSoup

from dates import parse_iso, parse_range

EVENT_TYPES = {"event", "exhibitionevent", "visualartsevent", "festival"}

# Paths that look like exhibition pages, and words that suggest they aren't.
EXHIBITION_HINTS = re.compile(r"(exhibition|whats-on|whatson|what-s-on|programme|on-now|display)", re.I)
NOT_EXHIBITION_WORDS = {
    "talk", "talks", "tour", "tours", "workshop", "workshops", "course", "courses", "class", "classes",
    "family", "families", "kids", "children", "school", "schools", "film", "films", "screening",
    "late", "lates", "member", "members", "membership", "shop", "ticket", "tickets", "basket", "donate",
    "support", "hire", "learning", "calendar", "category", "categories", "tag", "tags", "page", "past",
    "archive", "previous", "press", "jobs", "careers", "newsletter", "podcast", "blog", "news", "login",
    "account", "search", "online", "digital", "walk", "walks", "yoga", "wellbeing", "cafe", "restaurant",
    "events", "event", "visit", "about", "contact", "accessibility", "faq", "faqs", "gift", "vouchers",
    "concert", "concerts", "music", "performance", "performances", "festival", "festivals", "symposium",
    "seminar", "lecture", "lectures", "conference", "trail", "game", "games", "lunch", "dinner",
}


def looks_like_non_exhibition(path: str) -> bool:
    tokens = set(re.split(r"[/\-_.]+", path.lower()))
    return bool(tokens & NOT_EXHIBITION_WORDS)


def soup_of(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def _as_list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _image_url(img, base):
    for v in _as_list(img):
        if isinstance(v, str):
            return urljoin(base, v)
        if isinstance(v, dict):
            u = v.get("url") or v.get("contentUrl")
            if isinstance(u, str):
                return urljoin(base, u)
    return None


def _performer(ev):
    names = []
    for key in ("performer", "workFeatured", "creator", "contributor"):
        for p in _as_list(ev.get(key)):
            if isinstance(p, dict):
                if str(p.get("@type", "")).lower() in ("organization", "place", "localbusiness", "museum"):
                    continue
                n = p.get("name")
                if isinstance(n, str):
                    names.append(n)
            elif isinstance(p, str) and p.lower() not in ("organization", "person", "performer"):
                names.append(p)
        if names:
            break
    return ", ".join(dict.fromkeys(names)) or None


def _walk_jsonld(node):
    if isinstance(node, list):
        for n in node:
            yield from _walk_jsonld(n)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "itemListElement", "subEvent", "item", "mainEntity"):
            if key in node:
                yield from _walk_jsonld(node[key])


def jsonld_events(soup: BeautifulSoup, base: str) -> list[dict]:
    """schema.org Event / ExhibitionEvent blocks found in the page."""
    out = []
    for tag in soup.find_all("script", type=re.compile("ld\\+json", re.I)):
        raw = tag.string or tag.get_text() or ""
        try:
            data = json.loads(raw.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        for node in _walk_jsonld(data):
            types = {t.lower() for t in _as_list(node.get("@type")) if isinstance(t, str)}
            if not types & EVENT_TYPES:
                continue
            name = node.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            url = node.get("url") or node.get("@id")
            out.append({
                "title": clean(name),
                "artist": _performer(node),
                "start": parse_iso(node.get("startDate")),
                "end": parse_iso(node.get("endDate")),
                "precision": "day",
                "url": urljoin(base, url) if isinstance(url, str) and not url.startswith("_:") else None,
                "image": _image_url(node.get("image"), base),
                "source": "jsonld",
                "kind": "exhibition" if types & {"exhibitionevent", "visualartsevent"} else "event",
            })
    return out


def meta(soup: BeautifulSoup, *names: str) -> str | None:
    for n in names:
        tag = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
        if tag and tag.get("content"):
            return tag["content"].strip()
    return None


def clean(s: str | None) -> str | None:
    if not s:
        return s
    s = re.sub(r"\s+", " ", htmllib.unescape(s)).strip()
    return s or None


def strip_site_suffix(title: str | None, gallery_name: str) -> str | None:
    """'Monet in London | Exhibitions | Tate' -> 'Monet in London'."""
    if not title:
        return title
    first = re.split(r"\s+[|–—·]\s+|\s+-\s+", title)[0].strip()
    return first if len(first) >= 3 else title


def main_text(soup: BeautifulSoup, limit: int = 6000) -> str:
    """Visible text with nav/header/footer removed; roughly the page's main content."""
    s = BeautifulSoup(str(soup), "html.parser")
    for t in s(["script", "style", "noscript", "svg", "nav", "header", "footer", "form", "iframe"]):
        t.decompose()
    root = s.find("main") or s.find(attrs={"role": "main"}) or s.find("article") or s.body or s
    text = root.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text)[:limit]


def page_details(html: str, url: str, gallery_name: str) -> dict:
    """Everything we can learn from an exhibition's own page, for free."""
    soup = soup_of(html)
    canonical = soup.find("link", rel="canonical")
    d = {
        "title": strip_site_suffix(clean(meta(soup, "og:title", "twitter:title") or (soup.title.string if soup.title else None)), gallery_name),
        "image": meta(soup, "og:image", "og:image:url", "twitter:image", "twitter:image:src"),
        "description": clean(meta(soup, "og:description", "description")),
        "canonical": urljoin(url, canonical["href"]) if canonical and canonical.get("href") else None,
        "start": None, "end": None, "precision": None, "date_text": None, "artist": None,
    }
    if d["image"]:
        d["image"] = urljoin(url, d["image"])
    h1 = soup.find("h1")
    if h1 and clean(h1.get_text(" ")) and len(clean(h1.get_text(" "))) < 160:
        d["title"] = clean(h1.get_text(" "))

    evs = [e for e in jsonld_events(soup, url) if e["start"] or e["end"]]
    if evs:
        ev = evs[0]
        d.update({k: ev[k] for k in ("start", "end", "precision") if ev.get(k)})
        d["artist"] = ev.get("artist")
        d["image"] = d["image"] or ev.get("image")
    if not (d["start"] or d["end"]):
        text = main_text(soup)
        # Look near the top of the main content first: that's where exhibition dates live.
        r = parse_range(text[:1500]) or parse_range(text)
        if r:
            d.update(r)
    d["text"] = main_text(soup, 4000)
    return d


def candidate_links(soup: BeautifulSoup, base: str, pattern: str | None = None, cap: int = 30) -> list[dict]:
    """Links on a listings page that probably point at individual exhibitions."""
    host = urlparse(base).netloc.replace("www.", "")
    base_path = urlparse(base).path.rstrip("/")
    rx = re.compile(pattern) if pattern else None
    seen, out = set(), []
    for a in soup.find_all("a", href=True):
        href = urldefrag(urljoin(base, a["href"]))[0]
        p = urlparse(href)
        if p.scheme not in ("http", "https") or p.netloc.replace("www.", "") != host:
            continue
        path = p.path.rstrip("/")
        if not path or path == base_path or href in seen:
            continue
        if "?" in a["href"]:
            continue
        if rx:
            if not rx.search(p.path):
                continue
        else:
            under_listing = bool(base_path) and path.startswith(base_path + "/")
            if not (under_listing or EXHIBITION_HINTS.search(path)):
                continue
            if looks_like_non_exhibition(path):
                continue
            if len([seg for seg in path.split("/") if seg]) < 2:
                continue
        seen.add(href)
        text = clean(a.get_text(" ")) or clean(a.get("aria-label")) or clean(a.get("title"))
        out.append({"url": href, "anchor": text})
        if len(out) >= cap:
            break
    return out


def link_text_dump(soup: BeautifulSoup, base: str, limit: int = 24000) -> str:
    """Compact text of a listings page with links inline, for the AI extraction step."""
    s = BeautifulSoup(str(soup), "html.parser")
    for t in s(["script", "style", "noscript", "svg", "footer", "form", "iframe"]):
        t.decompose()
    for a in s.find_all("a", href=True):
        label = clean(a.get_text(" ")) or ""
        a.replace_with(f" [{label}]({urljoin(base, a['href'])}) ")
    for img in s.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        if src and not src.startswith("data:"):
            img.replace_with(f" (img: {urljoin(base, src)}) ")
    root = s.find("main") or s.body or s
    text = re.sub(r"\s+", " ", root.get_text(" ", strip=True))
    return text[:limit]


# Titles that are almost never exhibitions. Matched as whole words, case-insensitive.
NON_EXHIBITION_TITLE = re.compile(
    r"\b(concert|recital|ensemble|quartet|orchestra|piano|choir|gig|life drawing|masterclass|workshops?|"
    r"talks?|lecture|panel|discussion|in conversation|tours?|guided|courses?|class(es)?|family|families|"
    r"baby|babies|toddlers?|kids|admission|offer|two for one|2 for 1|half price|lates?|after hours|"
    r"screening|film night|yoga|meditation|fully booked|sold out|book now|competition|symposium|"
    r"conference|seminar|study day|webinar|walk|trail|half[- ]term|storytime|story time|quiz|party|"
    r"dinner|lunch(time)?|breakfast|brunch|members'? (evening|morning|event)|private view|"
    r"reading group|book club|craft session|drop[- ]in|open studios?|christmas market|wreath)\b",
    re.I,
)


def is_probably_exhibition(ex: dict) -> bool:
    """Exhibitions run for weeks and have exhibition-like titles; events don't."""
    if ex.get("kind") == "exhibition":
        return True
    title = ex.get("title") or ""
    if NON_EXHIBITION_TITLE.search(title):
        return False
    s, e = ex.get("start"), ex.get("end")
    if s and e and ex.get("precision", "day") == "day":
        try:
            if (date.fromisoformat(e) - date.fromisoformat(s)).days < 10:
                return False
        except ValueError:
            pass
    return True


# Free fallback for categories when the AI step isn't available: keyword matches only.
MEDIUM_WORDS = [
    ("Photography", r"photograph|photo|camera|lens"),
    ("Sculpture", r"sculpt|bronze|carving|carved"),
    ("Drawing & print", r"drawing|drawn|print|etching|woodcut|engraving|illustrat|works on paper|watercolou?r"),
    ("Craft & design", r"design|ceramic|pottery|textile|tapestr|fashion|wallpaper|furniture|glass|craft|architect|enamel|jewel"),
    ("Film & installation", r"\bfilm|video|installation|moving image|sound|immersive|digital"),
    ("Painting", r"paint"),
    ("History & antiquities", r"ancient|antiquit|archaeolog|empire|roman|egypt|medieval|museum's story"),
]


def guess_categories(ex: dict) -> dict:
    text = " ".join(filter(None, [ex.get("title"), ex.get("_desc")])).lower()
    medium = [m for m, rx in MEDIUM_WORDS if re.search(rx, text)][:2]
    period = []
    for y in re.findall(r"\b(1[0-9]{3}|20[0-9]{2})s?\b", text):
        y = int(y)
        p = "21st century" if y >= 2000 else "20th century" if y >= 1900 else "Before 1900"
        if p not in period:
            period.append(p)
    return {"period": period[:2], "medium": medium}
