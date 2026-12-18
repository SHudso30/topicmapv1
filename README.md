# TopicMap

A web app where anyone enters a **website + keyword** and gets back a **topic cluster map, topical coverage score, and a prioritized blog/content plan**. It's text only: no graphics, no AI costs.

## What it does
0. **US only.** All keyword data is US English. Searches from job seekers (salary, jobs, careers…), in other languages, or about places outside the US are filtered out and listed under "Left out of your plan" (rules in `app/themes.py`).
1. **Reads the site.** It uses robots.txt and the sitemap first, then falls back to following links (up to 120 pages). It pulls each page's title, H1, H2s and body text and skips noindex pages.
2. **Finds real searches.** It runs about 50 Google Autocomplete queries (A–Z, questions, "best", "vs", "cost", "near me"…). Users can also paste their own keywords from Search Console, Ahrefs or Semrush.
3. **Clusters.** Articles are first grouped into clear themes (Pricing & Cost, Locations, Comparisons, Learning, How-To, Basics). Everything else is split into balanced groups by meaning. Locations become location landing pages. Internal links are capped at 8 per page.
   Semantic embeddings (model2vec `potion-base-8M`, small and CPU-only) group the keywords into **articles**. The articles are then grouped into **topic hubs** under one **pillar**.
4. **Gap analysis.** Each article is matched to at most one existing page and marked **Covered**, **Partial** (optimize it) or **Gap** (write it). If several pages compete for the same topic, it flags them as cannibalization.
5. **Plan.** You get search intent, content format, URL slug, internal links (article → hub → pillar, plus sibling articles), publish order, and a list of existing pages that should link to the pillar.
6. **Sharpen with your data (optional).** After the first plan, users can upload up to 5 keyword exports from Search Console, Ahrefs, Semrush, Moz, SE Ranking, Keyword Planner, or any CSV/Excel file with a keyword column. Columns are detected automatically, and files are read in memory and never stored. The data adds:
   - **Real demand.** Search volume, impressions and traffic replace the autocomplete estimates for prioritizing.
   - **Real rankings.** A topic ranking top 10 counts as Covered. Ranking 11–30, or existing but not on page 1, counts as Partial (improve it).
   - **Quick wins.** Keywords ranking #4–20, plus top-3 rankings with weak click-through.
   - **Losing traffic.** Pages whose clicks dropped by 30% or more, and keywords that fell 3+ positions. This uses comparison exports, "previous" columns, or daily data with a date column (split into two periods).
   - **Real cannibalization.** Several of your URLs ranking for the same keyword.
   - **New topics from the export.** Relevant keywords are added to the clusters, and unrelated ones (other parts of the site) are filtered out.
7. **Exports.** CSV and Markdown downloads, plus a copy-to-clipboard button.

## Using a Lovable frontend
Lovable can't run this Python engine, so split it in two:
1. **Engine on Render.** Deploy this folder (see "Deploy" below). You get a URL like `https://topicmap-xxxx.onrender.com`.
2. **Website in Lovable.** Create a new Lovable project, open `LOVABLE_PROMPT.md`, replace `YOUR-API` with your Render URL and paste it in.
3. **Custom domain.** If you put the Lovable site on your own domain, add it to the `ALLOWED_ORIGINS` env var on Render (e.g. `https://topicmap.com`). `*.lovable.app` preview URLs are already allowed.

The engine keeps its own simple page at `/` as a backup and for testing.

## Run locally
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
# open http://localhost:8000
```

## Deploy (Render, about 10 minutes)
1. Push this folder to a GitHub repo.
2. On render.com: **New → Blueprint**, pick the repo. It reads `render.yaml` and builds the Dockerfile.
3. Optional: add your domain under Settings → Custom Domains.

The Dockerfile also works on Railway, Fly.io, Google Cloud Run or any VPS. Use at least **1 GB RAM**.

## Settings (environment variables)
| Variable | Default | Purpose |
|---|---|---|
| `RATE_LIMIT_PER_HOUR` | 10 | Analyses per visitor IP per hour |
| `MAX_PAGES` | 120 | Pages crawled per site |
| `CACHE_HOURS` | 24 | Same site + keyword returns the cached report |
| `WORKERS` | 2 | Analyses running at once |
| `MAX_UPLOAD_MB` | 20 | Size limit per uploaded file |
| `ALLOWED_ORIGINS` | (none) | Extra sites allowed to call the API, comma-separated (your custom domain) |
| `SEM_COVERED` / `SEM_PARTIAL` | 0.62 / 0.47 | Similarity cut-offs for Covered / Partial. Tune these after testing a few real sites. |

## Safety built in
- Blocks private, internal and cloud-metadata addresses, including on every redirect (SSRF protection).
- 3 MB cap per page, timeouts, per-IP rate limit, and length caps on input.
- All results are inserted as text, never HTML.

## Before launching to the public
- **Google Autocomplete** is an unofficial endpoint. At high volume Google may throttle it. For scale, swap `google_suggest()` in `app/engine.py` for a paid keyword API (DataForSEO, SerpApi, Semrush API). That adds real search volumes too.
- Uploaded data is never cached or shared between users. Only plain URL + keyword reports are cached.
- Jobs and the cache live in memory. They reset on restart and don't share across multiple servers. Move them to Redis when you scale past one instance.
- To charge users, put a login and payment (e.g. Stripe Checkout) in front of `/api/analyze`.

## Files
- `app/engine.py`: all the analysis (crawl, keywords, clustering, scoring, exports)
- `app/data.py`: reads keyword exports from any tool (CSV, TSV, UTF-16, Excel, Search Console .zip)
- `app/main.py`: API (`POST /api/analyze`, `POST /api/jobs/{id}/sharpen`, `GET /api/jobs/{id}`, CSV and Markdown downloads)
- `app/static/index.html`: the consumer page
