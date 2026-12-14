# Art within a day trip of London

A free, self-updating listings page for **cardinalinsights.co.uk/art**. Once a week a GitHub Action
checks about 47 gallery websites, finds current exhibitions and those opening in the next 12 months,
and publishes them as a page with two image grids: *On now* and *Coming up*.

```
galleries.yaml            the galleries to scan: edit by hand
overrides.yaml            manual fixes: hide an item, correct a date or artist, remove an image, add a show
scraper/                  Python scraper (run.py is the entry point)
docs/                     the web page (index.html, app.js, style.css); this is what gets published
docs/data/exhibitions.json   output of the scan, read by the page
data/state.json           scraper memory: page cache, first-seen dates, per-gallery health
data/alerts.md            written only when galleries keep failing (also raised as a GitHub Issue)
.github/workflows/weekly.yml  the schedule (Mondays 05:17 UTC), plus a "Run workflow" button
```

## Setup (about 15 minutes)

### 1. Create the repository
1. On GitHub, create a new **public** repository called **`art`** (public keeps Actions free).
2. Upload the contents of this folder, including the hidden `.github` folder. Uploading through the
   website can skip hidden folders, so the easiest route is:
   ```bash
   cd art
   git init -b main && git add . && git commit -m "Initial commit"
   git remote add origin https://github.com/<your-account>/art.git
   git push -u origin main
   ```

### 2. Turn on Pages and Actions
1. **Settings → Pages → Build and deployment → Source: GitHub Actions.**
2. **Settings → Actions → General → Workflow permissions: Read and write permissions**, then save.
3. Optional: **Settings → Secrets and variables → Actions → Variables → New variable**:
   `CONTACT_EMAIL` = `dan@cardinalinsights.co.uk` (added to the crawler's User-Agent, which is polite).
4. **Actions → Weekly exhibition scan → Run workflow** to do the first scan now. A full scan takes
   roughly 10–20 minutes.

### 3. Getting it to appear at cardinalinsights.co.uk/art
This depends on how the main site is hosted:

- **The main site is a GitHub Pages site on the same GitHub account, with cardinalinsights.co.uk as
  its custom domain.** Nothing to do: GitHub automatically serves a repository called `art` at
  `cardinalinsights.co.uk/art/`. Don't set a custom domain on this repo.
- **The main site is hosted somewhere else** (Netlify, a web host, a site builder). Copy
  `docs/index.html`, `docs/app.js` and `docs/style.css` into an `art/` folder on the main site, and
  in that copy of `index.html` change
  `data-src="data/exhibitions.json"` to
  `data-src="https://<your-account>.github.io/art/data/exhibitions.json"`.
  The page then picks up each week's data straight from GitHub, so you only copy the files once.
  (Netlify and Cloudflare can also proxy `/art/*` to the GitHub Pages URL, which avoids even that.)

The header links to `/logo.png`, `/index.html`, `/commentary.html`, `/experts.html` and `/reading.html`
on the main site. Colours and fonts are CSS variables at the top of `docs/style.css`, so you can
match the rest of the site.

## How the scan works

For each gallery it tries, in order:

1. **Structured data.** Many gallery sites include machine-readable event data (schema.org
   `ExhibitionEvent`). Where it's present, titles, dates and images come straight from it.
2. **Claude (optional).** If an `ANTHROPIC_API_KEY` secret is set, the listings page text is sent to
   Claude Haiku, which returns the exhibitions as JSON. This is the most accurate method: it
   separates exhibitions from talks and events, names the artist, and converts dates like
   "Spring 2027". Results are cached, so a gallery is only sent again when its listings page changes.
3. **Link-following (free fallback).** Without a key, the scraper follows links on the listings page
   that look like exhibition pages, then reads each page's title, image (`og:image`) and dates from
   the text. This works on most sites, but expect some misses, some stray events, and fewer artist names.

Each exhibition's own page is cached for 4 weeks, so after the first run most weeks fetch very few
pages. The crawler checks `robots.txt`, waits 1.5 seconds between requests to the same site, and
identifies itself. If a gallery fails or returns nothing for **2 weeks in a row**, the workflow opens
(or adds to) a GitHub Issue labelled `scraper-alert`, and GitHub emails you. Until then, last week's
listings for that gallery are kept, so one bad run doesn't empty the page.

### Turning on Claude extraction (recommended, costs pennies)
1. Create an API key at console.anthropic.com and add some credit.
2. **Settings → Secrets and variables → Actions → New repository secret:** `ANTHROPIC_API_KEY`.
3. Optional: a variable `ANTHROPIC_MODEL` to override the default model (`claude-haiku-5-5`).

After the first full run, the weekly cost should be very small (expect pennies), because only
listings pages that changed are sent. Each run's token count appears in the Actions run summary.
Set a monthly spend limit in the Anthropic console to be safe.

## Day-to-day editing (all possible in GitHub's web editor)

- **Add or remove a gallery:** edit `galleries.yaml`. Set `active: false` to pause one. Saving
  triggers a new scan.
- **A gallery picks up junk links:** add a `link_pattern` regex (examples in `galleries.yaml` for Tate
  and the National Gallery), or set `method: llm` once a key is set.
- **Wrong date or artist, a talk that slipped through, or a request to remove an image:** use `overrides.yaml`.
- **Change the day-trip limit:** the travel filter on the page uses `travel_mins`. Galleries over
  120 minutes are listed but only appear under "Any distance".
- **Scan one gallery to test a change:** Actions → Run workflow → enter its id, e.g. `turner-contemporary`.

## Running locally
```bash
pip install -r scraper/requirements.txt
python scraper/run.py --only tate-modern ashmolean     # or no flags for everything
python -m http.server -d docs 8000                      # then open http://localhost:8000
```

## Notes
- **Images:** the page loads each exhibition's press image (`og:image`) directly from the gallery's
  website. Nothing is copied into this repository. Every card links to the gallery's own page, and
  the footer explains how to request removal. Use `overrides.yaml` → `edit` → `image: ""` to remove one.
- **Listing URLs** in `galleries.yaml` were compiled by hand. Any that have moved will appear in the
  first `scraper-alert` issue.
- Commercial galleries (White Cube, Hauser & Wirth, Gagosian) are included but switched off. Their
  listings mix every city they operate in, so they need Claude extraction (with `city_filter: London`)
  to work properly.
