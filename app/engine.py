"""Topic cluster & topical authority engine.

Pipeline: crawl site -> expand keywords (Google Autocomplete) -> embed -> cluster keywords into
articles and articles into hubs -> match existing pages -> score coverage -> build a prioritized plan.
"""
from __future__ import annotations

import collections
import gzip
import ipaddress
import os
import re
import socket
import string
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse

import numpy as np
import requests
from bs4 import BeautifulSoup
from sklearn.cluster import AgglomerativeClustering, KMeans

from . import data, themes

UA = "Mozilla/5.0 (compatible; TopicMapBot/1.0; +https://github.com/)"
MAX_BYTES = 3_000_000
SKIP_EXT = re.compile(r"\.(jpe?g|png|gif|webp|svg|pdf|zip|mp4|mp3|css|js|ico|woff2?|xml|json|txt)($|\?)", re.I)
SKIP_PATH = re.compile(r"/(tag|tags|author|page|feed|wp-json|cart|checkout|my-account|login|wp-admin|search)(/|$)", re.I)
STOP = set("""a an and are as at be by can do does for from how i in is it my of on or the to vs what when where which
who why with without no not your you best top near me get make use like 2024 2025 2026 2027""".split())
QUESTION_PREFIX = ("how", "what", "why", "when", "where", "which", "can", "is", "best", "types of")
MODIFIERS = ["how", "what", "why", "when", "where", "which", "can", "is", "best", "vs", "for", "near me", "cost",
             "price", "ideas", "examples", "tips", "guide", "without", "with", "types of", "benefits"]

EMBED_MODEL = os.getenv("EMBED_MODEL", "minishlab/potion-base-8M")
SEM_COVERED = float(os.getenv("SEM_COVERED", "0.62"))
SEM_PARTIAL = float(os.getenv("SEM_PARTIAL", "0.47"))


class UnsafeURL(ValueError):
    pass


# ---------------------------------------------------------------- safe fetching
def _public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            return False
    return True


def check_url(url: str) -> str:
    """Normalize a user-supplied site URL and refuse private/internal targets."""
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise UnsafeURL("Enter a valid website address.")
    if not _public_host(p.hostname):
        raise UnsafeURL("That address can't be reached or isn't a public website.")
    return f"{p.scheme}://{p.netloc}{p.path or '/'}"


def fetch(url: str, timeout: int = 12, max_redirects: int = 4):
    """GET with SSRF checks on every redirect hop and a size cap."""
    for _ in range(max_redirects + 1):
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname or not _public_host(p.hostname):
            return None
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout, allow_redirects=False, stream=True)
        except requests.RequestException:
            return None
        if r.is_redirect and "location" in r.headers:
            url = urljoin(url, r.headers["location"])
            r.close()
            continue
        if r.status_code != 200:
            r.close()
            return None
        body = b""
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > MAX_BYTES:
                break
        r.close()
        r._content = body
        r.url_final = url
        return r
    return None


def _host(u: str) -> str:
    return (urlparse(u).hostname or "").lower().removeprefix("www.")


def _ok_url(u: str, host: str) -> bool:
    return _host(u) == host and not SKIP_EXT.search(u) and not SKIP_PATH.search(urlparse(u).path)


# ---------------------------------------------------------------- crawling
def sitemap_urls(site: str, limit: int) -> list[str]:
    p = urlparse(site)
    base, host = f"{p.scheme}://{p.netloc}", _host(site)
    queue = []
    r = fetch(base + "/robots.txt")
    if r:
        queue += re.findall(r"(?im)^\s*sitemap:\s*(\S+)", r.text)
    queue += [base + "/sitemap.xml", base + "/sitemap_index.xml", base + "/wp-sitemap.xml"]
    seen, urls = set(), []
    while queue and len(urls) < limit * 3 and len(seen) < 25:
        sm = queue.pop(0)
        if sm in seen:
            continue
        seen.add(sm)
        r = fetch(sm)
        if not r:
            continue
        body = r.content
        if sm.endswith(".gz"):
            try:
                body = gzip.decompress(body)
            except OSError:
                pass
        for loc in re.findall(r"<loc>\s*(.*?)\s*</loc>", body.decode("utf-8", "ignore"), re.S):
            loc = loc.replace("&amp;", "&").strip()
            if re.search(r"\.xml(\.gz)?($|\?)", loc, re.I):
                queue.append(loc)
            elif _ok_url(loc, host):
                urls.append(loc)
    return list(dict.fromkeys(urls))


def crawl_links(site: str, limit: int) -> list[str]:
    host, queue, seen, found = _host(site), [site], set(), []
    while queue and len(found) < limit and len(seen) < limit * 2:
        u = queue.pop(0).split("#")[0]
        if u in seen:
            continue
        seen.add(u)
        r = fetch(u)
        if not r or "html" not in r.headers.get("content-type", ""):
            continue
        found.append(u)
        for a in BeautifulSoup(r.text, "lxml").find_all("a", href=True):
            nu = urljoin(u, a["href"]).split("#")[0].split("?")[0]
            if _ok_url(nu, host) and nu not in seen:
                queue.append(nu)
    return found


def parse_html(url: str, html: str) -> dict | None:
    s = BeautifulSoup(html, "lxml")
    robots = s.find("meta", attrs={"name": "robots"})
    if robots and "noindex" in (robots.get("content") or "").lower():
        return None
    title = s.title.get_text(" ", strip=True) if s.title else ""
    md = s.find("meta", attrs={"name": "description"})
    h1 = " | ".join(h.get_text(" ", strip=True) for h in s.find_all("h1"))
    h2 = " | ".join(h.get_text(" ", strip=True) for h in s.find_all("h2")[:15])
    for t in s(["script", "style", "nav", "footer", "header", "aside", "form", "noscript"]):
        t.decompose()
    root = s.find("main") or s.find("article") or s.body or s
    text = re.sub(r"\s+", " ", root.get_text(" ", strip=True))
    words = text.split()
    return {"url": url, "title": title, "meta_description": (md.get("content") or "") if md else "",
            "h1": h1, "h2": h2, "word_count": len(words), "text": " ".join(words[:400])}


def parse_page(url: str) -> dict | None:
    r = fetch(url)
    if not r or "html" not in r.headers.get("content-type", "text/html"):
        return None
    return parse_html(url, r.text)


# ---------------------------------------------------------------- keywords
def google_suggest(q: str, lang: str, country: str) -> list[str]:
    try:
        r = requests.get("https://suggestqueries.google.com/complete/search",
                         params={"client": "firefox", "q": q, "hl": lang, "gl": country},
                         headers={"User-Agent": UA}, timeout=8)
        return [s for s in r.json()[1] if isinstance(s, str)]
    except Exception:
        return []


def expand_keywords(seed: str, lang: str, country: str, extra: str = "", suggest=google_suggest) -> collections.Counter:
    pop: collections.Counter = collections.Counter()
    queries = [seed] + [f"{seed} {c}" for c in string.ascii_lowercase]
    queries += [f"{m} {seed}" if m in QUESTION_PREFIX else f"{seed} {m}" for m in MODIFIERS]
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(lambda q: suggest(q, lang, country), queries))
    for lst in results:
        for i, k in enumerate(lst):
            k = re.sub(r"\s+", " ", k.lower()).strip()
            if k and len(k) < 90:
                pop[k] += max(1, 10 - i)  # higher in the dropdown = more popular
    for k in re.split(r"[\n,;]+", extra or ""):
        k = re.sub(r"\s+", " ", k.lower()).strip()
        if k and len(k) < 90:
            pop[k] += 5
    pop[seed] += 50
    return pop


# ---------------------------------------------------------------- embeddings
_MODEL: dict = {"m": None, "kind": None}


def embed(texts: list[str]) -> np.ndarray:
    """Normalized embeddings. Uses a small static model (model2vec); falls back to TF-IDF."""
    if _MODEL["kind"] != "tfidf":
        try:
            if _MODEL["m"] is None:
                from model2vec import StaticModel
                _MODEL["m"] = StaticModel.from_pretrained(EMBED_MODEL)
                _MODEL["kind"] = "semantic"
            e = np.asarray(_MODEL["m"].encode(list(texts)), dtype=np.float32)
            return e / np.clip(np.linalg.norm(e, axis=1, keepdims=True), 1e-9, None)
        except Exception:
            _MODEL["kind"] = "tfidf"
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.preprocessing import normalize
    v = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
    return normalize(v.fit_transform(list(texts))).toarray().astype(np.float32)


def thresholds() -> tuple[float, float]:
    return (SEM_COVERED, SEM_PARTIAL) if _MODEL["kind"] == "semantic" else (0.40, 0.25)


# ---------------------------------------------------------------- helpers
def strip_seed(k: str, seed: str) -> str:
    if not seed:
        return k
    rest = re.sub(r"\b" + re.escape(seed) + r"\b", " ", k)
    rest = re.sub(r"\s+", " ", rest).strip()
    return rest if len(rest) > 2 else k


def intent_and_format(k: str) -> tuple[str, str]:
    w = f" {k} "
    if re.search(r" (buy|price|prices|cost|costs|cheap|deal|discount|coupon|for sale|near me|hire|order|quote|services?|company|companies) ", w):
        return "Transactional", "Service / landing page"
    if re.search(r" (vs|versus|compared?|comparison) ", w):
        return "Commercial", "Comparison"
    if re.search(r" (best|top|reviews?|alternatives?|brands?) ", w):
        return "Commercial", "Roundup / review"
    if w.startswith(" how ") or " how to " in w:
        return "Informational", "How-to guide"
    if re.search(r" (ideas|examples|tips|ways|types|benefits|mistakes) ", w):
        return "Informational", "Listicle"
    if re.match(r" (what|why|is|does|can|when|where|which|who) ", w) or re.search(r" (meaning|definition) ", w):
        return "Informational", "Explainer / FAQ"
    return "Informational", "Guide"


def slugify(k: str) -> str:
    return "/" + re.sub(r"[^a-z0-9]+", "-", k.lower()).strip("-") + "/"


def _stem(t: str) -> str:
    return re.sub(r"(ies|es|s|ing|ed)$", "", t)[:7]


def hub_name(keywords: list[str], seed: str, avoid: set | None = None) -> str:
    seed_toks = {_stem(t) for t in seed.split()} | {_stem(t) for t in (avoid or ())}
    c = collections.Counter(t for k in keywords for t in re.findall(r"[a-z0-9]+", k)
                            if t not in STOP and _stem(t) not in seed_toks and len(t) > 2)
    top = [t for t, n in c.most_common(2) if n >= 2]  # only words shared by several searches
    if len(top) == 2 and (c[top[1]] < 0.8 * c[top[0]] or c[top[1]] < 3):
        top = top[:1]
    if top:
        return " ".join(top).title()
    last = seed.split()[-1]
    if sum(1 for k in keywords if _stem(last) in {_stem(t) for t in k.split()}) >= 0.6 * len(keywords) \
            and f"{last.title()} Types" not in (avoid or ()):
        return f"{last.title()} Types"  # e.g. "technical consultant", "sales consultant" -> "Consultant Types"
    first = " ".join(t for t in keywords[0].split() if _stem(t) not in seed_toks and t not in STOP)
    return first.title() if first else "More Topics"


# ---------------------------------------------------------------- main analysis
def analyze(site: str, seed: str, *, country: str = "us", lang: str = "en", extra: str = "",
            max_pages: int = 120, grouping: float = 0.30, max_hubs: int = 8,
            progress=lambda msg: None, suggest=google_suggest, page_loader=None,
            pages: list | None = None, pop: dict | None = None, perf: dict | None = None) -> dict:
    """pages/pop: reuse an earlier crawl and keyword set. perf: output of data.parse_files()."""
    seed = re.sub(r"\s+", " ", (seed or "").lower()).strip()
    if not seed and not perf:
        raise ValueError("Upload your keyword data, or enter a keyword.")

    # 1. Pages
    if pages is not None:
        pass
    elif page_loader:
        progress("Finding your pages")
        pages = page_loader()
    else:
        progress("Finding your pages")
        urls = sitemap_urls(site, max_pages) or crawl_links(site, max_pages)
        urls = urls[:max_pages]
        progress(f"Reading {len(urls)} pages")
        with ThreadPoolExecutor(8) as ex:
            pages = list(ex.map(parse_page, urls))
    pages = [p for p in pages if p and p["word_count"] > 50]
    # Drop duplicate titles (pagination, variants)
    seen_t, uniq = set(), []
    for p in pages:
        key = (p["title"], p["h1"])
        if key not in seen_t:
            seen_t.add(key)
            uniq.append(p)
    pages = uniq

    # 2. Keywords
    if pop is None:
        if seed:
            progress("Collecting real searches")
            pop = expand_keywords(seed, lang, country, extra, suggest)
        else:
            pop = collections.Counter()
    pop = collections.Counter(pop)
    raw_pages, raw_pop = pages, dict(pop)

    # 2b. The user's own performance data (optional)
    site_host = _host(site)
    by_kw: dict[str, list] = collections.defaultdict(list)
    days = (perf or {}).get("summary", {}).get("days")
    data_kept = 0
    if perf:
        progress("Adding your keyword data")
        for r in perf["rows"]:
            by_kw[r["keyword"]].append(r)
        cands = [k for k in by_kw if k not in pop]
        if cands and not seed:  # all-topics mode: every keyword in the data counts
            cands.sort(key=lambda k: -kw_demand(by_kw[k], days))
            for k in cands[:1500]:
                pop[k] += 1
            data_kept = len(cands[:1500])
            # Google suggestions only to find new topics around the biggest themes in the data
            heads = [k for k in cands if len(k.split()) <= 3][:5]
            if heads:
                progress("Looking for topics you don't cover yet")
                qs = [q for h in heads for q in (h, f"how to {h}", f"best {h}", f"{h} vs", f"{h} cost")]
                with ThreadPoolExecutor(4) as ex:
                    for lst in ex.map(lambda q: suggest(q, lang, country), qs):
                        for i, k in enumerate(lst):
                            k = re.sub(r"\s+", " ", k.lower()).strip()
                            if k and len(k) < 90:
                                pop[k] += max(1, 10 - i)
        elif cands:
            seed_toks = {t[:5] for t in re.findall(r"[a-z0-9]+", seed) if t not in STOP and len(t) > 2}
            need = min(2, len(seed_toks)) or 1
            keep = []
            for i in range(0, len(cands), 2000):
                chunk = cands[i:i + 2000]
                Ec = embed([seed] + chunk)
                rel = Ec[1:] @ Ec[0]
                cut = 0.45 if _MODEL["kind"] == "semantic" else 0.2
                for k, sim in zip(chunk, rel):
                    toks = {t[:5] for t in re.findall(r"[a-z0-9]+", k)}
                    if sim >= cut or len(seed_toks & toks) >= need:
                        keep.append(k)
            keep.sort(key=lambda k: -kw_demand(by_kw[k], days))
            for k in keep[:1500]:
                pop[k] += 1
            data_kept = len(keep[:1500])
        data_kept += sum(1 for k in raw_pop if k in by_kw)

    # Demand weight: real volume / impressions / traffic where known, autocomplete rank otherwise
    known = {k: kw_demand(by_kw[k], days) for k in pop if k in by_kw}
    known = {k: v for k, v in known.items() if v > 0}
    if known:
        med_d = float(np.median(list(known.values())))
        med_p = float(np.median(list(pop.values()))) or 1.0
        weight = {k: known.get(k, med_d * pop[k] / med_p * 0.5) for k in pop}
    else:
        weight = {k: float(v) for k, v in pop.items()}

    # Keep the plan on-audience: drop job-seeker, other-language and non-US searches
    excluded: dict[str, list] = collections.defaultdict(list)
    brand = (site_host.split(".")[0] if site_host else "").replace("-", "")
    for k in list(pop):
        why = themes.exclusion_reason(k, seed)
        if not why and len(brand) >= 4 and brand in k.replace(" ", "").replace("-", "") and brand not in seed.replace(" ", ""):
            why = "Your brand name (you already own these)"
        if why:
            excluded[why].append((k, weight[k]))
            del pop[k]
    kws = list(pop)
    if len(kws) < 4:
        raise ValueError("Not enough search data for that keyword. Try a broader keyword.")

    # 3. Embeddings in one shared space
    progress("Grouping topics")
    page_txt = [f"{p['title']}. {p['h1']}. {p['h2']}. {p['text']}" for p in pages]
    E = embed([strip_seed(k, seed) for k in kws] + kws + page_txt + [seed])
    n, m = len(kws), len(pages)
    E_strip, E_full, E_pages, E_seed = E[:n], E[n:2 * n], E[2 * n:2 * n + m], E[-1]

    # Drop searches that never mention the topic's specific word, unless they're clearly about the same thing
    rescue = 0.62 if _MODEL["kind"] == "semantic" else 0.45
    keep = [i for i in range(n) if not themes.lacks_topic(kws[i], seed) or float(E_full[i] @ E_seed) >= rescue]
    if len(keep) < n:
        for i in sorted(set(range(n)) - set(keep)):
            excluded["Too general for this topic"].append((kws[i], weight[kws[i]]))
            pop.pop(kws[i], None)
        kws = [kws[i] for i in keep]
        E_strip, E_full = E_strip[keep], E_full[keep]
        n = len(kws)

    # Level 1: keywords -> articles
    art_lab = AgglomerativeClustering(n_clusters=None, distance_threshold=grouping,
                                      metric="cosine", linkage="average").fit_predict(E_strip)
    arts = []
    for a in sorted(set(art_lab)):
        idx = sorted((i for i in range(n) if art_lab[i] == a), key=lambda i: -weight[kws[i]])
        vec = E_full[idx].mean(0)
        vec = vec / (np.linalg.norm(vec) or 1)
        arts.append({"primary": kws[idx[0]], "keywords": [kws[i] for i in idx],
                     "popularity": int(round(sum(weight[kws[i]] for i in idx))), "vec": vec})
    pillar = next((a for a in arts if seed and seed in a["keywords"]), None)
    if pillar:
        pillar["primary"] = seed
    # The pillar keeps only the seed and close variants ("hubspot consultants", "consultant hubspot").
    # Anything else that landed in its group is a separate topic and becomes its own article(s).
    seed_set = {_stem(t) for t in seed.split() if t not in STOP}
    def variant(k):
        return {_stem(t) for t in re.findall(r"[a-z0-9]+", k) if t not in STOP} == seed_set
    spill = [k for k in pillar["keywords"] if not variant(k)] if pillar else []
    if spill:
        pillar["keywords"] = [k for k in pillar["keywords"] if variant(k)]
        idx_of = {k: i for i, k in enumerate(kws)}
        si = [idx_of[k] for k in spill]
        lab2 = (AgglomerativeClustering(n_clusters=None, distance_threshold=grouping * 0.5, metric="cosine",
                                        linkage="average").fit_predict(E_strip[si]) if len(si) > 1 else [0])
        for c in sorted(set(lab2)):
            idx = sorted((si[j] for j in range(len(si)) if lab2[j] == c), key=lambda i: -weight[kws[i]])
            vec = E_full[idx].mean(0)
            vec = vec / (np.linalg.norm(vec) or 1)
            arts.append({"primary": kws[idx[0]], "keywords": [kws[i] for i in idx],
                         "popularity": int(round(sum(weight[kws[i]] for i in idx))), "vec": vec})
        pillar["popularity"] = int(round(sum(weight[k] for k in pillar["keywords"])))
        pv = E_full[[idx_of[k] for k in pillar["keywords"]]].mean(0)
        pillar["vec"] = pv / (np.linalg.norm(pv) or 1)
    others = [a for a in arts if a is not pillar]
    MAX_ARTICLES = 60  # a plan people can act on; the rest is listed as "maybe later"
    if len(others) > MAX_ARTICLES:
        # rank by demand AND fit with what the site is about, so a B2B site isn't handed consumer-app topics
        if m:
            P = E_pages / np.clip(np.linalg.norm(E_pages, axis=1, keepdims=True), 1e-9, None)
            for a in others:
                fit = float(np.sort(P @ a["vec"])[-3:].mean())  # avg of its 3 closest pages
                a["_rank"] = a["popularity"] * (0.25 + max(0.0, fit)) ** 2
        else:
            for a in others:
                a["_rank"] = a["popularity"]
        others.sort(key=lambda a: -a["_rank"])
        for a in others[MAX_ARTICLES:]:
            excluded["Low demand (maybe later)"].append((a["primary"], a["popularity"]))
        others = others[:MAX_ARTICLES]
        arts = ([pillar] if pillar else []) + others

    # Level 2: articles -> hubs. Clear themes first (pricing, locations, ...), then balanced groups for the rest.
    for a in arts:
        a["theme"] = themes.theme_of(a["primary"], seed)
        if a["theme"] is None:
            votes = collections.Counter(t for t in (themes.theme_of(k, seed) for k in a["keywords"]) if t)
            if votes and votes.most_common(1)[0][1] * 2 > len(a["keywords"]):
                a["theme"] = votes.most_common(1)[0][0]
    theme_count = collections.Counter(a["theme"] for a in others if a["theme"])
    theme_names = list(theme_count)  # a clear theme is useful even with one article
    hub_titles: dict[int, str] = {}
    for i, t in enumerate(theme_names):
        hub_titles[1000 + i] = t
    pool = []
    for a in others:
        if a["theme"] in theme_names:
            a["hub_id"] = 1000 + theme_names.index(a["theme"])
        else:
            pool.append(a)
    if pool:
        k = max(1, min(8, round(len(pool) / 7)))  # leftovers get their own budget: ~7 articles per group
        if len(pool) > k > 1:
            V = np.array([a["vec"] for a in pool])
            lab = KMeans(n_clusters=k, n_init=10, random_state=0).fit_predict(V)
            # fold groups of one into the nearest bigger group
            sizes = collections.Counter(lab)
            cents = {c: V[lab == c].mean(0) for c in sizes}
            big = [c for c in sizes if sizes[c] >= 3]
            if big:  # fold groups of 1–2 into the nearest real group
                lab = [c if sizes[c] >= 3 else max(big, key=lambda b: float(V[i] @ cents[b]))
                       for i, c in enumerate(lab)]
        else:
            lab = [0] * len(pool)
        for a, c in zip(pool, lab):
            a["hub_id"] = int(c)
        if len(set(lab)) == 1:
            hub_titles[int(lab[0])] = "More Topics"  # one mixed group: don't pretend it's a theme

    # 4. Match existing pages
    progress("Checking what you already cover")
    cov, part = thresholds()
    S = np.array([a["vec"] for a in arts]) @ E_pages.T if m else np.zeros((len(arts), 0))
    # Each page can serve only one article: assign greedily, strongest matches first.
    owner: dict[int, int] = {}
    taken: set[int] = set()
    if m and pillar:
        pi_idx = arts.index(pillar)
        best_p = int(np.argmax(S[pi_idx]))
        if S[pi_idx, best_p] >= part:  # the pillar gets first pick of your pages
            owner[pi_idx] = best_p
            taken.add(best_p)
        for flat in np.argsort(-S, axis=None):
            ai, pi = divmod(int(flat), m)
            if S[ai, pi] < part:
                break
            if ai not in owner and pi not in taken:
                owner[ai] = pi
                taken.add(pi)
    for ai, a in enumerate(arts):
        if ai in owner:
            pi = owner[ai]
            a["best_sim"], a["best_url"] = float(S[ai, pi]), pages[pi]["url"]
            a["status"] = "Covered" if a["best_sim"] >= cov else "Partial"
        else:
            j = int(np.argmax(S[ai])) if m else -1
            a["best_sim"] = float(S[ai, j]) if m else 0.0
            a["best_url"] = pages[j]["url"] if m and a["best_sim"] >= part else ""
            a["status"] = "Gap"
        strong = [pages[i]["url"] for i in np.argsort(-S[ai])[:5] if S[ai, i] >= cov] if m else []
        a["cannibalization"] = strong if len(strong) > 1 else []
        a["intent"], a["format"] = intent_and_format(a["primary"])
        if themes.is_location(a["primary"], seed):
            a["intent"], a["format"] = "Transactional", "Location landing page"
        elif a.get("theme") == "Pricing & Cost":
            a["intent"], a["format"] = "Commercial", "Pricing guide"
        elif a.get("theme") == "Services & Providers":
            a["intent"], a["format"] = "Commercial", "Service page"

    # 4b. Override with real rankings where the user's data has them
    for a in arts:
        a["data"] = None
        rws = [r for k in a["keywords"] for r in by_kw.get(k, [])]
        if not rws:
            continue
        site_rws = [r for r in rws if r.get("position") and (not r.get("url") or data.same_site(r["url"], site_host))]
        d = {"position": None, "url": "", "clicks": _sum(rws, "clicks"), "impressions": _sum(rws, "impressions"),
             "traffic": _sum(rws, "traffic"), "volume": _max(rws, "volume"), "kd": _max(rws, "kd")}
        if site_rws:
            best = min(site_rws, key=lambda r: (r["position"], -(r.get("clicks") or r.get("traffic") or 0)))
            d["position"], d["url"] = best["position"], best.get("url") or ""
            if best["position"] <= 10:
                a["status"] = "Covered"
            elif best["position"] <= 30 or a["status"] == "Covered":
                a["status"] = "Partial"  # exists but not on page 1 -> improve it
            if d["url"] and best["position"] <= 30:
                a["best_url"] = d["url"]
            urls = {}
            for r in site_rws:
                if r.get("url") and r["position"] <= 30:
                    urls.setdefault(data.url_key(r["url"]), r["url"])
            for u in a["cannibalization"]:
                urls.setdefault(data.url_key(u), u)
            a["cannibalization"] = list(urls.values()) if len(urls) > 1 else []
        a["data"] = {k: v for k, v in d.items() if v not in (None, "", 0)} or None

    # 5. Hubs + scoring
    weight = {"Covered": 1.0, "Partial": 0.5, "Gap": 0.0}
    hubs = []
    for h in sorted(set(a["hub_id"] for a in others)):
        members = sorted((a for a in others if a["hub_id"] == h), key=lambda a: -a["popularity"])
        w = sum(a["popularity"] for a in members)
        got = sum(a["popularity"] * weight[a["status"]] for a in members)
        name = hub_titles.get(h) or hub_name([k for a in members for k in a["keywords"]], seed)
        hubs.append({"name": name, "articles": members,
                     "coverage": round(100 * got / w) if w else 0, "popularity": w})
    hubs.sort(key=lambda h: -h["popularity"])
    used: set[str] = set()
    for h in hubs:  # keep hub names unique: name a repeat by its next most shared word
        if h["name"] in used:
            avoid = {w for n in used for w in n.lower().split()}
            alt = hub_name([k for a in h["articles"] for k in a["keywords"]], seed, avoid)
            h["name"] = alt if alt not in used and alt != "More Topics" else f"{h['name']} (more)"
        used.add(h["name"])
    total_w = sum(h["popularity"] for h in hubs) or 1
    score = sum(h["coverage"] * h["popularity"] for h in hubs) / total_w
    if pillar:
        score = score * (1.0 if pillar["status"] == "Covered" else 0.9 if pillar["status"] == "Partial" else 0.8)
    score = round(score)

    pillar_url = (pillar["best_url"] if pillar["status"] == "Covered" else slugify(seed)) if pillar else None
    hub_page_kw = {"Pricing & Cost": f"{seed} pricing guide", "Locations": f"{seed} locations",
                   "Comparisons & Alternatives": f"best {seed} options compared",
                   "Learning & Training": f"{seed} training",
                   "How-To & Setup": f"{seed} setup guide", "Basics & FAQs": f"{seed} faq",
                   "Services & Providers": f"{seed} services"}
    for h in hubs:
        if not pillar:  # all-topics mode: name hub pages after the cluster's own main word ("coffee faq")
            words = collections.Counter(t for a in h["articles"] for k in a["keywords"] for t in re.findall(r"[a-z0-9]+", k)
                                        if t not in STOP and len(t) > 2)
            t = words.most_common(1)[0][0] if words else ""
            hub_page_kw = {"Pricing & Cost": f"{t} pricing guide", "Locations": f"{t} locations",
                           "Comparisons & Alternatives": f"best {t} options compared", "Learning & Training": f"{t} training",
                           "How-To & Setup": f"{t} setup guide", "Basics & FAQs": f"{t} faq",
                           "Services & Providers": f"{t} services"}
        extra = " ".join(w for w in h["name"].lower().split() if _stem(w) not in {_stem(t) for t in seed.split()})
        h["page_kw"] = re.sub(r"\s+", " ", hub_page_kw.get(h["name"], f"{seed} {extra}")).strip()
        themed = h["name"] in hub_page_kw
        big = len(h["articles"]) >= (3 if not pillar else 4 if themed else 6)
        h["page"] = slugify(h["page_kw"]) if big and h["name"] != "More Topics" else None

    # 6. Plan rows
    action_for = {"Covered": "Keep & link", "Partial": "Optimize existing", "Gap": "Create"}

    def target(a):
        return a["best_url"] if a["status"] != "Gap" else slugify(a["primary"])

    rows = [{"hub": "Pillar", "role": "Pillar page", "keyword": seed, "status": pillar["status"],
             "action": action_for[pillar["status"]], "url": pillar_url, "existing_match": pillar["best_url"],
             "match": round(pillar["best_sim"], 2), "intent": "Informational", "format": "Complete guide (pillar)",
             "related": pillar["keywords"][1:10], "popularity": pillar["popularity"],
             "links": [h["page"] or slugify(h["articles"][0]["primary"]) for h in hubs],
             "cannibalization": pillar["cannibalization"], "data": pillar["data"]}] if pillar else []
    for h in hubs:
        if h["page"]:
            rows.append({"hub": h["name"], "role": "Hub page", "keyword": h["page_kw"],
                         "status": "Gap", "action": "Create", "url": h["page"], "existing_match": "", "match": None,
                         "intent": "Informational", "format": "Hub guide", "related": [],
                         "popularity": h["popularity"], "links": [pillar_url] + [target(a) for a in h["articles"]],
                         "cannibalization": [], "data": None})
        for a in h["articles"]:
            sibs = sorted((b for b in h["articles"] if b is not a), key=lambda b: -float(a["vec"] @ b["vec"]))[:2]
            links = ([h["page"]] if h["page"] else []) + [pillar_url] + [target(b) for b in sibs]
            rows.append({"hub": h["name"], "role": "Article", "keyword": a["primary"], "status": a["status"],
                         "action": action_for[a["status"]], "url": target(a), "existing_match": a["best_url"],
                         "match": round(a["best_sim"], 2), "intent": a["intent"], "format": a["format"],
                         "related": a["keywords"][1:10], "popularity": a["popularity"], "links": links,
                         "cannibalization": a["cannibalization"], "data": a["data"]})

    for r in rows:  # dedupe links, no self-links, max 8 per page
        r["links"] = [u for u in dict.fromkeys(r["links"]) if u and u != r["url"]][:8]
    gaps = [r for r in rows if r["status"] == "Gap" and r["existing_match"]]
    common = collections.Counter(r["existing_match"] for r in gaps)
    for r in gaps:  # a page that is "closest" to everything tells the user nothing
        if r["existing_match"] == pillar_url or common[r["existing_match"]] >= max(3, 0.3 * len(gaps)):
            r["existing_match"] = ""

    hub_cov = {h["name"]: h["coverage"] for h in hubs}
    for r in rows:
        if r["action"] == "Keep & link":
            r["priority"] = 0.0
            continue
        base = r["popularity"] * (1.0 if r["action"] == "Create" else 0.7)
        bonus = 3 if r["role"] == "Pillar page" else 1.5 if r["role"] == "Hub page" else 1
        pos = (r["data"] or {}).get("position")
        if pos and 10 < pos <= 20:
            bonus *= 1.6  # page 2: fastest wins
        r["priority"] = round(base * bonus * (1 + (100 - hub_cov.get(r["hub"], 0)) / 100), 1)
    order = sorted((r for r in rows if r["priority"] > 0), key=lambda r: -r["priority"])
    for i, r in enumerate(order, 1):
        r["order"] = i
    for r in rows:
        r.setdefault("order", None)

    linkers = []
    if m and pillar:
        rel = E_pages @ E_seed
        linked = {r["existing_match"] for r in rows if r["status"] == "Covered"}
        for i in np.argsort(-rel)[:40]:
            if rel[i] >= part and pages[i]["url"] != pillar_url and pages[i]["url"] not in linked:
                linkers.append({"url": pages[i]["url"], "title": pages[i]["title"], "relevance": round(float(rel[i]), 2)})

    articles = [r for r in rows if r["role"] == "Article"]
    quick, decay = (quick_wins(by_kw, pop, site_host, days), find_decay(perf, by_kw, pop, site_host)) if perf else ([], [])
    return {
        "data": ({**perf["summary"], "relevant_keywords": data_kept} if perf else None),
        "quick_wins": quick, "decay": decay,
        "excluded": [{"reason": why, "count": len(v),
                      "keywords": [k for k, _ in sorted(v, key=lambda x: -x[1])[:40]]}
                     for why, v in sorted(excluded.items(), key=lambda kv: -len(kv[1]))],
        "_pages": raw_pages, "_pop": raw_pop,
        "site": site, "seed": seed, "score": score, "mode": _MODEL["kind"],
        "stats": {"pages": m, "keywords": n, "articles": len(articles),
                  "covered": sum(r["status"] == "Covered" for r in articles),
                  "partial": sum(r["status"] == "Partial" for r in articles),
                  "gaps": sum(r["status"] == "Gap" for r in articles)},
        "hubs": [{"name": h["name"], "coverage": h["coverage"], "articles": len(h["articles"]), "page": h["page"]} for h in hubs],
        "plan": rows,
        "link_to_pillar": linkers[:15],
        "pages": [{"url": p["url"], "title": p["title"], "words": p["word_count"]} for p in pages],
    }


# ---------------------------------------------------------------- performance data helpers
EXPECTED_CTR = {1: 0.27, 2: 0.15, 3: 0.10}


def _sum(rows, f):
    vals = [r[f] for r in rows if r.get(f) is not None]
    return round(sum(vals)) if vals else None


def _max(rows, f):
    vals = [r[f] for r in rows if r.get(f) is not None]
    return round(max(vals)) if vals else None


def kw_demand(rows: list, days) -> float:
    """Monthly demand estimate from whatever the export has."""
    vol = max([r.get("volume") or 0 for r in rows] or [0])
    imp = sum(r.get("impressions") or 0 for r in rows) * 30 / (days or 90)
    trf = sum(r.get("traffic") or 0 for r in rows)
    return float(max(vol, imp, trf))


def quick_wins(by_kw, pop, site_host, days, limit=25):
    out = []
    for k, rws in by_kw.items():
        if k not in pop:
            continue
        for r in rws:
            pos = r.get("position")
            if not pos or (r.get("url") and not data.same_site(r["url"], site_host)):
                continue
            if 4 <= pos <= 10:
                tip = "Almost top 3: sharpen the title, add depth, FAQs and internal links"
            elif 10 < pos <= 20:
                tip = "On page 2: expand the content and link to it from your pillar and hub pages"
            elif pos < 4 and (r.get("impressions") or 0) >= 200 and r.get("ctr") is not None \
                    and r["ctr"] < EXPECTED_CTR[max(1, round(pos))] / 2:
                tip = "Ranks well but few clicks: rewrite the title and meta description"
            else:
                continue
            out.append({"keyword": k, "url": r.get("url") or "", "position": pos,
                        "demand": round(kw_demand([r], days)), "clicks": r.get("clicks"), "tip": tip})
    out.sort(key=lambda x: -x["demand"] / (1 + max(0, x["position"] - 4) * 0.15))
    seen, uniq = set(), []
    for x in out:
        if x["keyword"] not in seen:
            seen.add(x["keyword"])
            uniq.append(x)
    return uniq[:limit]


def find_decay(perf, by_kw, pop, site_host, limit=20):
    out, per_url = [], collections.defaultdict(lambda: [0.0, 0.0])
    for r in perf["pages"] + [r for rws in by_kw.values() for r in rws]:
        u = r.get("url")
        if not u or not data.same_site(u, site_host):
            continue
        cur = r.get("clicks") if r.get("prev_clicks") is not None else r.get("traffic")
        prev = r.get("prev_clicks") if r.get("prev_clicks") is not None else r.get("prev_traffic")
        if prev is not None:
            per_url[(data.url_key(u), u)][0] += cur or 0
            per_url[(data.url_key(u), u)][1] += prev
    merged = {}
    for (key, u), (cur, prev) in per_url.items():
        m = merged.setdefault(key, [u, 0.0, 0.0])
        m[1] += cur
        m[2] += prev
    for u, cur, prev in merged.values():
        if prev >= 10 and cur <= prev * 0.7:
            out.append({"type": "page", "url": u, "keyword": "", "now": round(cur), "before": round(prev),
                        "change": f"-{round(100 * (1 - cur / prev))}% clicks",
                        "tip": "Refresh: update facts, add new sections, re-check search intent"})
    for k, rws in by_kw.items():
        if k not in pop:
            continue
        for r in rws:
            p, pp = r.get("position"), r.get("prev_position")
            if p and pp and pp <= 20 and p - pp >= 3 and (not r.get("url") or data.same_site(r["url"], site_host)):
                out.append({"type": "keyword", "url": r.get("url") or "", "keyword": k, "now": p, "before": pp,
                            "change": f"#{pp:g} → #{p:g}",
                            "tip": "Lost rankings: compare with the pages now outranking you and update"})
    out.sort(key=lambda x: -(x["before"] - x["now"]) if x["type"] == "page" else -(x["now"] - x["before"]) * 10)
    return out[:limit]


# ---------------------------------------------------------------- exports
def to_csv(result: dict) -> str:
    import csv
    import io
    buf = io.StringIO()
    cols = ["order", "hub", "role", "keyword", "status", "action", "url", "existing_match", "match",
            "intent", "format", "related", "links", "cannibalization", "popularity"]
    dcols = ["position", "clicks", "impressions", "traffic", "volume", "kd"]
    w = csv.writer(buf)
    w.writerow(cols + dcols)
    for r in result["plan"]:
        d = r.get("data") or {}
        w.writerow([("; ".join(r[c]) if isinstance(r[c], list) else ("" if r[c] is None else r[c])) for c in cols]
                   + [d.get(c, "") for c in dcols])
    return buf.getvalue()


def to_markdown(result: dict) -> str:
    s, plan = result["stats"], result["plan"]
    L = [f"# Topic cluster plan: {result['seed'] or 'all topics'}", f"Site: {result['site']}", "",
         f"**Topical coverage score: {result['score']}/100**", "",
         f"{s['articles']} articles mapped: {s['covered']} covered, {s['partial']} partial, {s['gaps']} gaps.", ""]
    if plan and plan[0]["role"] == "Pillar page":
        p = plan[0]
        L += ["## Pillar page", f"- **{p['keyword']}** → `{p['url']}` ({p['action']})",
              f"- Related: {', '.join(p['related'])}", ""]
    L += ["## Topic hubs", "", "| Hub | Articles | Coverage |", "|---|---|---|"]
    L += [f"| {h['name']} | {h['articles']} | {h['coverage']}% |" for h in result["hubs"]]
    L.append("")
    for h in result["hubs"]:
        L.append(f"### {h['name']}")
        for r in (r for r in plan if r["hub"] == h["name"]):
            L.append(f"- [{r['status']}] **{r['keyword']}** ({r['role']}, {r['format']}, {r['intent']}) → `{r['url']}` — {r['action']}")
            if r["related"]:
                L.append(f"  - Related keywords: {', '.join(r['related'])}")
            L.append(f"  - Link to: {', '.join(r['links'])}")
            if r["cannibalization"]:
                L.append(f"  - Possible cannibalization: {', '.join(r['cannibalization'])}")
        L.append("")
    if result.get("quick_wins"):
        L += ["## Quick wins (from your data)"]
        L += [f"- **{q['keyword']}**: position {q['position']:g}, {q['url'] or 'your site'}. {q['tip']}" for q in result["quick_wins"]]
        L.append("")
    if result.get("decay"):
        L += ["## Losing traffic"]
        L += [f"- {x['keyword'] or x['url']} ({x['change']}). {x['tip']}" for x in result["decay"]]
        L.append("")
    L.append("## Publishing order")
    for r in sorted((r for r in plan if r["order"]), key=lambda r: r["order"])[:30]:
        L.append(f"{r['order']}. {r['action']}: **{r['keyword']}** → `{r['url']}` ({r['hub']})")
    if result["link_to_pillar"]:
        L += ["", "## Existing pages that should link to the pillar"]
        L += [f"- {x['url']}" for x in result["link_to_pillar"]]
    return "\n".join(L) + "\n"
