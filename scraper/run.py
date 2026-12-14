#!/usr/bin/env python3
"""Weekly scan: read galleries.yaml, find current and upcoming exhibitions, write docs/data/exhibitions.json.

Usage:  python scraper/run.py [--only gallery-id ...] [--no-llm] [--max-age-days 28]
Env:    ANTHROPIC_API_KEY   optional; enables AI extraction (better artist names and dates)
        ANTHROPIC_MODEL     optional; defaults to claude-haiku-5-5
        CONTACT_EMAIL       optional; included in the crawler's User-Agent
        FIXTURE_DIR         testing only; serve pages from local files instead of the web
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
import yaml

sys.path.insert(0, str(Path(__file__).parent))
import extract  # noqa: E402
import llm  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "exhibitions.json"
STATE = ROOT / "data" / "state.json"
ALERTS = ROOT / "data" / "alerts.md"

TODAY = date.today()
HORIZON = TODAY + timedelta(days=365)
DELAY = 1.5          # seconds between requests to the same site
MAX_DETAIL = 30      # exhibition pages fetched per gallery per run
ALERT_AFTER = 2      # consecutive empty/failed runs before a gallery is flagged

UA = "CardinalInsights-ArtListings/1.0 (+https://cardinalinsights.co.uk/art{})".format(
    "; " + os.environ["CONTACT_EMAIL"] if os.environ.get("CONTACT_EMAIL") else "")


# ------------------------------------------------------------------ fetching
FALLBACK_STATUS = {403, 405, 406, 429, 503}


class Browser:
    """Headless Chromium, used when a site refuses plain requests or builds its listings with JavaScript."""

    def __init__(self):
        self.pw = self.browser = self.ctx = None
        self.unavailable: str | None = None

    def get(self, url: str) -> str:
        if self.unavailable:
            raise RuntimeError(self.unavailable)
        if self.ctx is None:
            try:
                from playwright.sync_api import sync_playwright
                self.pw = sync_playwright().start()
                self.browser = self.pw.chromium.launch()
                self.ctx = self.browser.new_context(locale="en-GB", viewport={"width": 1280, "height": 1600})
            except Exception as e:  # noqa: BLE001
                first = (str(e).strip().splitlines() or [""])[0][:200]
                self.unavailable = f"browser not available ({e.__class__.__name__}: {first})"
                raise RuntimeError(self.unavailable) from e
        page = self.ctx.new_page()
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:  # noqa: BLE001  (busy pages never go idle; what we have is fine)
                pass
            status = resp.status if resp else 0
            if status >= 400:
                raise RuntimeError(f"{status} even in a browser")
            return page.content()
        finally:
            page.close()

    def close(self):
        try:
            if self.browser:
                self.browser.close()
            if self.pw:
                self.pw.stop()
        except Exception:  # noqa: BLE001
            pass


class Fetcher:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.8",
                               "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"})
        self.last: dict[str, float] = {}
        self.robots: dict[str, RobotFileParser | None] = {}
        self.browser = Browser()
        self.browser_hosts: set[str] = set()   # hosts that only work via the browser
        fx = os.environ.get("FIXTURE_DIR")
        self.fixtures = json.loads((Path(fx) / "index.json").read_text()) if fx else None
        self.fixture_dir = Path(fx) if fx else None
        self.count = 0
        self.browser_count = 0

    def _allowed(self, url: str) -> bool:
        host = urlparse(url).scheme + "://" + urlparse(url).netloc
        if host not in self.robots:
            rp = RobotFileParser()
            try:
                r = self.s.get(host + "/robots.txt", timeout=15)
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
                self.robots[host] = rp
            except requests.RequestException:
                self.robots[host] = None
        rp = self.robots[host]
        return rp is None or rp.can_fetch(UA, url)

    def _pause(self, host: str):
        wait = DELAY - (time.time() - self.last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        self.last[host] = time.time()

    def _via_browser(self, url: str, why: str) -> str:
        try:
            html = self.browser.get(url)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"{why}; browser retry failed: {e}") from e
        self.browser_count += 1
        self.browser_hosts.add(urlparse(url).netloc)
        return html

    def get(self, url: str, browser: bool = False) -> str:
        self.count += 1
        if self.fixtures is not None:
            if url not in self.fixtures:
                raise RuntimeError(f"no fixture for {url}")
            return (self.fixture_dir / self.fixtures[url]).read_text()
        if not self._allowed(url):
            raise RuntimeError("blocked by robots.txt")
        host = urlparse(url).netloc
        self._pause(host)
        if browser or host in self.browser_hosts:
            return self._via_browser(url, "browser requested")
        try:
            r = self.s.get(url, timeout=30)
        except requests.exceptions.SSLError:
            return self._via_browser(url, "certificate problem")
        except requests.RequestException as e:
            raise RuntimeError(str(e)) from e
        if r.status_code in FALLBACK_STATUS:
            return self._via_browser(url, f"HTTP {r.status_code}")
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code} (check the address)")
        ctype = r.headers.get("content-type", "")
        if "html" not in ctype and "xml" not in ctype:
            raise RuntimeError(f"not a web page ({ctype})")
        return r.text


# ------------------------------------------------------------------ helpers
def load_yaml(p: Path, default):
    if not p.exists():
        return default
    return yaml.safe_load(p.read_text()) or default


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def guess_artist(title: str | None) -> str | None:
    """'Tracey Emin: A Second Life' -> 'Tracey Emin'. Conservative: returns None when unsure."""
    if not title or ":" not in title:
        return None
    head = title.split(":", 1)[0].strip()
    words = head.split()
    if 1 < len(words) <= 4 and not re.search(r"\d", head) and all(w[0].isupper() or w.lower() in {"de", "van", "von", "la", "le", "da", "del", "di", "and", "&"} for w in words):
        return head
    return None


def as_iso(v) -> str | None:
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, str) and re.match(r"^\d{4}-\d{2}-\d{2}$", v.strip()):
        return v.strip()
    return None


def in_window(ex: dict) -> bool:
    s, e = ex.get("start"), ex.get("end")
    if not s and not e:
        return False
    if e and e < TODAY.isoformat():
        return False
    if s and s > HORIZON.isoformat():
        return False
    return True


# ------------------------------------------------------------------ per gallery
def find_items(html: str, g: dict, state: dict, use_llm: bool) -> tuple[list[dict], str]:
    """Candidate exhibitions from a listings page, and which method found them."""
    gid, method = g["id"], g.get("method", "auto")
    soup = extract.soup_of(html)

    items = [i for i in extract.jsonld_events(soup, g["listings_url"])
             if i.get("title") and (i.get("start") or i.get("end"))]
    items = [i for i in items if extract.is_probably_exhibition(i)]
    if items and method in ("auto", "jsonld"):
        return items, "jsonld"

    if method in ("auto", "llm") and use_llm and llm.available():
        page = extract.link_text_dump(soup, g["listings_url"])
        h = hashlib.sha1((llm.MODEL + page).encode()).hexdigest()
        cache = state.setdefault("listing_cache", {}).get(gid)
        if cache and cache.get("hash") == h:
            return cache["items"], "ai"
        try:
            found = llm.extract_listing(page, g, TODAY.isoformat())
            for i in found:
                i["source"] = "ai"
            state["listing_cache"][gid] = {"hash": h, "items": found}
            if found:
                return found, "ai"
        except llm.LLMError as e:
            print(f"    ! AI extraction failed: {e}", flush=True)

    links = extract.candidate_links(soup, g["listings_url"], g.get("link_pattern"), MAX_DETAIL)
    return [{"url": c["url"], "title": None, "anchor": c["anchor"], "source": "links"} for c in links], "links"


def scan_gallery(g: dict, f: Fetcher, state: dict, use_llm: bool, max_age: int) -> tuple[list[dict], str | None, str]:
    """Returns (exhibitions, error, method_used)."""
    force_browser = g.get("fetch") == "browser"
    try:
        html = f.get(g["listings_url"], browser=force_browser)
    except Exception as e:  # noqa: BLE001
        return [], f"listings page: {e}", "-"
    items, used = find_items(html, g, state, use_llm)
    # Nothing usable? The listings may be drawn by JavaScript: try once more in a real browser.
    if not items and not force_browser and f.fixtures is None:
        try:
            items, used = find_items(f.get(g["listings_url"], browser=True), g, state, use_llm)
            used += "+browser"
        except Exception as e:  # noqa: BLE001
            print(f"    ! browser retry: {e}", flush=True)

    # Enrich each item from its own page (cached between runs).
    pages = state.setdefault("pages", {})
    out, fetched = [], 0
    for it in items:
        url = it.get("url")
        if (it.get("start") or it.get("end")) and not in_window({"start": as_iso(it.get("start")), "end": as_iso(it.get("end"))}):
            continue  # already known to be past or too far ahead: don't fetch its page
        det = {}
        if url:
            c = pages.get(url)
            if c and (TODAY - date.fromisoformat(c["fetched"])).days < max_age:
                det = c
            elif fetched < MAX_DETAIL:
                try:
                    det = extract.page_details(f.get(url, browser=force_browser), url, g["name"])
                    det["fetched"] = TODAY.isoformat()
                    fetched += 1
                except Exception as e:  # noqa: BLE001
                    print(f"    ! {url}: {e}", flush=True)
                    det = c or {}
                # AI check of the page itself: only for pages found by link-following, or still undated.
                need_ai = it.get("source") == "links" or not any(x.get(k) for x in (it, det) for k in ("start", "end"))
                if det.get("text") and need_ai and use_llm and llm.available():
                    try:
                        ai = llm.extract_detail(det["text"], g, TODAY.isoformat())
                        if ai:
                            det["ai"] = ai
                    except llm.LLMError as e:
                        print(f"    ! AI page check failed: {e}", flush=True)
                if det.get("fetched") == TODAY.isoformat():
                    det.pop("text", None)
                    pages[url] = det
        ai = det.get("ai") or {}
        if ai.get("is_exhibition") is False:
            continue

        def pick(*vals):
            for v in vals:
                if v:
                    return v
            return None

        has_dates = lambda x: bool(x.get("start") or x.get("end"))  # noqa: E731
        title = extract.clean(pick(it.get("title"), ai.get("title"), det.get("title"), it.get("anchor")))
        ex = {
            "gallery": g["id"],
            "title": title,
            # Only guess an artist from the title when no AI has looked at it (AI may have decided "none").
            "artist": extract.clean(pick(it.get("artist"), ai.get("artist"), det.get("artist"),
                                         guess_artist(title) if it.get("source") != "ai" and not ai else None)),
            "start": as_iso(pick(it.get("start"), ai.get("start"), det.get("start"))),
            "end": as_iso(pick(it.get("end"), ai.get("end"), det.get("end"))),
            "precision": pick(it.get("precision") if has_dates(it) else None,
                              ai.get("precision") if has_dates(ai) else None,
                              det.get("precision"), "day"),
            "date_text": pick(it.get("date_text"), ai.get("date_text"), det.get("date_text")),
            "url": det.get("canonical") or url or g["listings_url"],
            "image": pick(det.get("image"), it.get("image")),
            "source": it.get("source", used),
            "kind": it.get("kind"),
            "_desc": det.get("description"),
        }
        if (ex["artist"] or "").lower() in ("organization", "organisation", "person"):
            ex["artist"] = None
        if ex["title"] and extract.is_probably_exhibition(ex):
            ex.pop("kind", None)
            out.append(ex)
    return out, None, used


# ------------------------------------------------------------------ categories
def _as_list(v) -> list:
    if not v:
        return []
    return [v] if isinstance(v, str) else list(v)


def categorise(final: list[dict], state: dict, use_llm: bool, galleries: list[dict]) -> None:
    """Give each exhibition 'period' and 'medium' tags. AI results are cached for good;
    keyword guesses are redone (and upgraded to AI) on later runs."""
    cats = state.setdefault("categories", {})
    names = {g["id"]: g["name"] for g in galleries}
    todo = [e for e in final if not (e.get("period") or e.get("medium"))      # overrides win
            and cats.get(e["id"], {}).get("by") != "ai"]
    if todo and use_llm and llm.available():
        for i in range(0, len(todo), 25):
            batch = todo[i:i + 25]
            try:
                res = llm.classify([{"id": e["id"], "title": e["title"], "artist": e.get("artist"),
                                     "gallery": names.get(e["gallery"], e["gallery"]),
                                     "description": e.get("_desc")} for e in batch])
            except llm.LLMError as err:
                print(f"    ! AI categories failed: {err}", flush=True)
                break
            for e in batch:
                r = res.get(e["id"])
                if r and (r["period"] or r["medium"]):
                    cats[e["id"]] = {**r, "by": "ai"}
    for e in final:
        if e.get("period") or e.get("medium"):           # set by overrides.yaml
            e["period"], e["medium"] = _as_list(e.get("period")), _as_list(e.get("medium"))
            continue
        c = cats.get(e["id"])
        if not c:
            c = {**extract.guess_categories(e), "by": "keywords"}
            cats[e["id"]] = c
        e["period"], e["medium"] = c["period"], c["medium"]
    # Forget categories for exhibitions that have gone.
    live = {e["id"] for e in final}
    state["categories"] = {k: v for k, v in cats.items() if k in live}


# ------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="scan only these gallery ids")
    ap.add_argument("--no-llm", action="store_true", help="don't use the Anthropic API even if a key is set")
    ap.add_argument("--max-age-days", type=int, default=28, help="re-fetch exhibition pages older than this")
    args = ap.parse_args()

    galleries = [g for g in load_yaml(ROOT / "galleries.yaml", []) if g.get("active", True)]
    overrides = load_yaml(ROOT / "overrides.yaml", {})
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    previous = json.loads(OUT.read_text()) if OUT.exists() else {"exhibitions": []}
    prev_by_gallery: dict[str, list] = {}
    for ex in previous.get("exhibitions", []):
        prev_by_gallery.setdefault(ex["gallery"], []).append(ex)

    use_llm = llm.available() and not args.no_llm
    print(f"Scanning {len(galleries)} galleries · AI extraction {'ON (' + llm.MODEL + ')' if use_llm else 'off'}", flush=True)

    f = Fetcher()
    health = state.setdefault("health", {})
    first_seen = state.setdefault("first_seen", {})
    all_ex, report = [], []
    for g in galleries:
        gid = g["id"]
        if args.only and gid not in args.only:
            all_ex.extend(prev_by_gallery.get(gid, []))
            continue
        print(f"- {g['name']}", flush=True)
        exs, err, used = scan_gallery(g, f, state, use_llm, args.max_age_days)
        found = len(exs)
        exs = [e for e in exs if in_window(e)]
        h = health.setdefault(gid, {"consecutive_failures": 0})
        if err or not exs:
            h["consecutive_failures"] += 1
            h["last_error"] = err or f"no current/upcoming exhibitions found ({found} items before date filter, method={used})"
            # Keep last week's listings for this gallery rather than blanking it.
            exs = [e for e in prev_by_gallery.get(gid, []) if in_window(e) and extract.is_probably_exhibition(e)]
            print(f"    ! {h['last_error']} — keeping {len(exs)} from last run", flush=True)
        else:
            h.update({"consecutive_failures": 0, "last_ok": TODAY.isoformat(), "last_error": None})
        h["last_count"] = len(exs)
        h["method"] = used
        report.append((g, len(exs), used, err or (h["last_error"] if h["consecutive_failures"] else None)))
        all_ex.extend(exs)

    f.browser.close()

    # Overrides
    hide = overrides.get("hide") or []
    edits = overrides.get("edit") or {}
    all_ex = [e for e in all_ex if not any(h in e["url"] for h in hide)]
    for e in all_ex:
        for k, v in (edits.get(e["url"]) or {}).items():
            e[k] = as_iso(v) if k in ("start", "end") else v
    gids = {g["id"] for g in galleries}
    for a in overrides.get("add") or []:
        if a.get("gallery") in gids and a.get("title"):
            all_ex.append({"gallery": a["gallery"], "title": a["title"], "artist": a.get("artist"),
                           "start": as_iso(a.get("start")), "end": as_iso(a.get("end")), "precision": "day",
                           "date_text": None, "url": a.get("url") or "", "image": a.get("image"), "source": "manual",
                           "period": _as_list(a.get("period")), "medium": _as_list(a.get("medium"))})

    # De-duplicate: by URL, then by gallery + title; prefer the record with more information.
    def score(e):
        return sum(bool(e.get(k)) for k in ("start", "end", "artist", "image"))
    best: dict[tuple, dict] = {}
    for e in all_ex:
        if not in_window(e):
            continue
        key = (e["gallery"], norm_title(e["title"]))
        if key not in best or score(e) > score(best[key]):
            best[key] = e
    by_url: dict[str, dict] = {}
    for e in best.values():
        k = e["url"] or id(e)
        if k not in by_url or score(e) > score(by_url[k]):
            by_url[k] = e
    final = list(by_url.values())
    for e in final:
        e["id"] = hashlib.sha1((e["url"] or e["title"]).encode()).hexdigest()[:12]
        first_seen.setdefault(e["id"], TODAY.isoformat())
        e["first_seen"] = first_seen[e["id"]]
    final.sort(key=lambda e: (e.get("start") or "0000", e["title"]))
    categorise(final, state, use_llm, galleries)
    for e in final:
        e.pop("_desc", None)

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "galleries": [{k: g.get(k) for k in ("id", "name", "town", "region", "url", "travel_mins")} for g in galleries],
        "exhibitions": final,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=1, ensure_ascii=False))
    # Drop cached pages nobody links to any more (keeps the repo small).
    live_urls = {e["url"] for e in final}
    state["pages"] = {u: d for u, d in state.get("pages", {}).items()
                      if u in live_urls or (TODAY - date.fromisoformat(d["fetched"])).days < 60}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False, sort_keys=True))

    # Alerts for galleries that have failed repeatedly
    flagged = [(g, health[g["id"]]) for g in galleries if health.get(g["id"], {}).get("consecutive_failures", 0) >= ALERT_AFTER]
    ai_problem = llm.disabled_reason or (f"{llm.errors} AI requests failed" if llm.errors else None)
    if flagged or ai_problem:
        lines = []
        if ai_problem:
            lines.append(f"**AI extraction problem:** {ai_problem}\n\nCheck the `ANTHROPIC_API_KEY` secret and "
                         "that the Anthropic account has credit. The scan still ran using the free methods.\n")
        if flagged:
            lines += [f"Weekly scan {TODAY.isoformat()}: these galleries have returned nothing for "
                 f"{ALERT_AFTER}+ runs in a row. Check the `listings_url` in `galleries.yaml`, "
                 "add a `link_pattern`, or set `active: false`.\n"]
        for g, h in flagged:
            lines.append(f"- **{g['name']}** (`{g['id']}`) — {h['consecutive_failures']} runs — "
                         f"[listings page]({g['listings_url']}) — {h.get('last_error')}")
        ALERTS.write_text("\n".join(lines) + "\n")
    elif ALERTS.exists():
        ALERTS.unlink()

    # Summary
    cur = sum(1 for e in final if (e.get("start") or "0") <= TODAY.isoformat())
    summary = [f"## Exhibition scan {TODAY.isoformat()}",
               f"{len(final)} exhibitions ({cur} on now, {len(final) - cur} upcoming) from {len(galleries)} galleries; "
               f"{f.count} pages fetched ({f.browser_count} via browser)."]
    if use_llm:
        ti, to = llm.usage()
        summary.append(f"AI extraction ON ({llm.MODEL}). Tokens: {ti:,} in / {to:,} out.")
        if ai_problem:
            summary.append(f"**AI problem:** {ai_problem}")
    else:
        summary.append("AI extraction off (no ANTHROPIC_API_KEY secret).")
    summary.append("\n| Gallery | Shows | Method | Problem |\n|---|---|---|---|")
    for g, n, used, err in report:
        summary.append(f"| {g['name']} | {n} | {used} | {err or ''} |")
    text = "\n".join(summary)
    print("\n" + text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
            fh.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
