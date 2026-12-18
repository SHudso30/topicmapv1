"""Read keyword performance exports from any common SEO tool.

Accepts CSV, TSV, UTF-16 exports (Ahrefs, Google Keyword Planner), Excel (.xlsx) and the Search Console
.zip download. Columns are detected by name, so a plain spreadsheet with a "keyword" column works too.
Files are parsed in memory and never stored.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
from collections import defaultdict
from urllib.parse import urlparse

MAX_ROWS = 200_000

# field -> (exact header names, substrings); checked in order, first match wins
FIELDS = {
    "keyword": ({"keyword", "keywords", "query", "queries", "top queries", "search term", "search terms",
                 "search query", "search keyword", "term"}, ("keyword", "query")),
    "url": ({"page", "pages", "top pages", "url", "current url", "landing page", "landing pages", "ranking url",
             "address", "position url", "target url"}, ("url", "landing page")),
    "date": ({"date", "day", "week", "month"}, ()),
    "prev_clicks": (set(), ("previous clicks", "previous period clicks")),
    "clicks": ({"clicks", "url clicks"}, ("clicks",)),
    "prev_impressions": (set(), ("previous impressions",)),
    "impressions": ({"impressions", "impr.", "impr"}, ("impressions",)),
    "ctr": ({"ctr", "url ctr"}, ("ctr",)),
    "prev_position": ({"previous position", "previous pos", "prev. position"}, ("previous position",)),
    "position": ({"position", "current position", "pos", "rank", "ranking", "ranking position", "avg. position",
                  "average position", "google position"}, ("position",)),
    "volume": ({"volume", "search volume", "avg. monthly searches", "monthly searches", "sv", "monthly volume",
                "msv", "global volume"}, ("volume", "monthly searches")),
    "kd": ({"kd", "kd%", "difficulty", "keyword difficulty", "kd %", "seo difficulty"}, ("difficulty",)),
    "prev_traffic": (set(), ("previous traffic", "previous organic traffic")),
    "traffic": ({"traffic", "organic traffic", "current traffic", "est. traffic", "estimated traffic"}, ("traffic",)),
}
EXCLUDE = re.compile(r"(%|cost|share|change|diff|delta|count|value|potential|cpc)", re.I)


def _norm_header(h: str) -> str:
    h = str(h or "").strip().strip('"').lower()
    h = re.sub(r"\s+", " ", h)
    # GSC comparison exports: "Last 3 months Clicks" / "Previous 3 months Clicks"
    h = re.sub(r"^(last|current) [\w ]*?(days|weeks|months|period|year)s? ", "", h)
    h = re.sub(r"^previous [\w ]*?(days|weeks|months|period|year)s? ", "previous ", h)
    return h


def map_columns(headers: list[str]) -> dict[str, int]:
    norm = [_norm_header(h) for h in headers]
    used, out = set(), {}
    for field, (exact, subs) in FIELDS.items():
        for i, h in enumerate(norm):
            if i in used:
                continue
            is_prev = h.startswith("previous") or h.startswith("prev.")
            if field.startswith("prev_") != is_prev:
                continue
            if h in exact or (any(s in h for s in subs) and not (field not in ("keyword", "url") and EXCLUDE.search(h))):
                if field == "url" and ("previous" in h or "count" in h):
                    continue
                if field == "keyword" and any(x in h for x in ("difficulty", "intent", "count", "position")):
                    continue
                out[field] = i
                used.add(i)
                break
    return out


def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("\u00a0", "").replace(" ", "")
    if s in ("", "-", "—", "n/a", "N/A", "null", "None"):
        return None
    pct = s.endswith("%")
    s = s.rstrip("%").lstrip("<>~")
    if re.match(r"^\d{1,3}(\.\d{3})+(,\d+)?$", s):  # 1.234,5 (EU)
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    m = re.match(r"^(-?\d+(\.\d+)?)([kKmM])?", s)
    if not m:
        return None
    x = float(m.group(1)) * {"k": 1e3, "m": 1e6}.get((m.group(3) or "").lower(), 1)
    return x / 100 if pct else x


def _date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


# ---------------------------------------------------------------- readers
def _decode(b: bytes) -> str:
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16")
    if len(b) > 3 and b[1:2] == b"\x00" and b[3:4] == b"\x00":
        return b.decode("utf-16-le")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "ignore")


def _text_tables(b: bytes) -> list[list[list]]:
    text = _decode(b)
    sample = "\n".join(text.splitlines()[:10])
    delim = max(["\t", ",", ";"], key=lambda d: sample.count(d))
    return [list(csv.reader(io.StringIO(text), delimiter=delim))]


def _xlsx_tables(b: bytes) -> list[list[list]]:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(b), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        rows = []
        for i, r in enumerate(ws.iter_rows(values_only=True)):
            if i > MAX_ROWS:
                break
            rows.append(list(r))
        out.append(rows)
    return out


def _tables(name: str, b: bytes) -> list[tuple[str, list[list]]]:
    n = name.lower()
    if n.endswith(".zip") or b[:2] == b"PK" and not n.endswith(".xlsx"):
        out = []
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            for info in z.infolist()[:20]:
                if info.file_size > 50_000_000 or info.is_dir():
                    continue
                if re.search(r"\.(csv|tsv|txt|xlsx)$", info.filename, re.I):
                    out += _tables(info.filename, z.read(info))
        return out
    if n.endswith(".xlsx") or b[:2] == b"PK":
        return [(name, t) for t in _xlsx_tables(b)]
    return [(name, t) for t in _text_tables(b)]


def _source(headers: list[str], name: str) -> str:
    h = " ".join(_norm_header(x) for x in headers)
    if "top queries" in h or "top pages" in h or ("impressions" in h and "ctr" in h):
        return "Google Search Console"
    if "avg. monthly searches" in h:
        return "Google Keyword Planner"
    if "kd" in h.split() or "current url" in h or "organic traffic" in h:
        return "Ahrefs"
    if "keyword difficulty" in h and "previous position" in h:
        return "Semrush"
    if "ranking position" in h:
        return "Moz"
    return f"Spreadsheet ({name})"


# ---------------------------------------------------------------- main entry
def parse_files(files: list[tuple[str, bytes]]) -> dict:
    """Returns {'rows': [...], 'pages': [...], 'summary': {...}} or raises ValueError."""
    kw_rows, page_rows, sources, fields_seen, skipped = [], [], [], set(), []
    for fname, b in files:
        try:
            tables = _tables(fname, b)
        except Exception:
            skipped.append(fname)
            continue
        for tname, rows in tables:
            rows = [r for r in rows if r and any(str(c or "").strip() for c in r)]
            if not rows:
                continue
            # header = first row (of the first 6) that has a keyword or url column
            hdr_i, cols = None, {}
            for i, r in enumerate(rows[:6]):
                if sum(1 for x in r if str(x or "").strip()) < 2:
                    continue
                c = map_columns([str(x or "") for x in r])
                if "keyword" in c or "url" in c:
                    hdr_i, cols = i, c
                    break
            if hdr_i is None:
                continue
            base = tname.rsplit("/", 1)[-1].lower()
            if re.match(r"(chart|filters|countries|devices|search appearance|dates)\b", base):
                continue
            src = _source([str(x or "") for x in rows[hdr_i]], tname.rsplit("/", 1)[-1])
            sources.append(src)
            fields_seen |= set(cols)
            for r in rows[hdr_i + 1: hdr_i + 1 + MAX_ROWS]:
                def g(f):
                    i = cols.get(f)
                    return r[i] if i is not None and i < len(r) else None
                rec = {f: _num(g(f)) for f in cols if f not in ("keyword", "url", "date")}
                if "date" in cols:
                    rec["date"] = _date(g("date"))
                url = str(g("url") or "").strip()
                rec["url"] = url if url.startswith("http") else ""
                if "keyword" in cols:
                    k = re.sub(r"\s+", " ", str(g("keyword") or "").lower()).strip()
                    if k and len(k) < 120:
                        rec["keyword"] = k
                        kw_rows.append(rec)
                elif rec["url"]:
                    page_rows.append(rec)
    if not kw_rows and not page_rows:
        msg = "Couldn't find a keyword or URL column in that file."
        if skipped:
            msg = "Couldn't read " + ", ".join(skipped) + ". Upload CSV, Excel or the Search Console .zip."
        raise ValueError(msg)

    kw_rows, days, split = _split_periods(kw_rows)
    page_rows, pdays, psplit = _split_periods(page_rows)
    fields = sorted(f for f in fields_seen if f not in ("date",))
    return {
        "rows": _aggregate(kw_rows, ("keyword", "url")),
        "pages": _aggregate(page_rows, ("url",)),
        "summary": {"sources": sorted(set(sources)), "keywords": len({r["keyword"] for r in kw_rows}),
                    "pages": len({r["url"] for r in page_rows if r.get("url")} | {r["url"] for r in kw_rows if r.get("url")}),
                    "fields": fields, "days": days or pdays,
                    "has_history": any(f.startswith("prev_") for f in fields) or split or psplit},
    }


def _split_periods(rows):
    """If rows are dated, label the later half as current and the earlier half as previous."""
    dates = sorted({r["date"] for r in rows if r.get("date")})
    if len(dates) < 2:
        for r in rows:
            r.pop("date", None)
        return rows, None, False
    days = (dates[-1] - dates[0]).days + 1
    if days < 14:
        for r in rows:
            r.pop("date", None)
        return rows, days, False
    mid = dates[0] + dt.timedelta(days=days // 2)
    out = []
    for r in rows:
        d = r.pop("date", None)
        if d is None:  # undated rows (from other files) count as the current period
            out.append(r)
            continue
        if d < mid:
            out.append({"keyword": r.get("keyword"), "url": r.get("url", ""),
                        "prev_clicks": r.get("clicks"), "prev_impressions": r.get("impressions"),
                        "prev_position": r.get("position"), "_prev_only": True})
        else:
            out.append(r)
    return out, days, True


def _aggregate(rows, keys):
    acc = defaultdict(lambda: defaultdict(float))
    posw = defaultdict(lambda: [0.0, 0.0])
    pposw = defaultdict(lambda: [0.0, 0.0])
    present = defaultdict(set)
    for r in rows:
        k = tuple(r.get(x) or "" for x in keys)
        a = acc[k]
        for f in ("clicks", "impressions", "traffic", "prev_clicks", "prev_impressions", "prev_traffic"):
            if r.get(f) is not None:
                a[f] += r[f]
                present[k].add(f)
        for f in ("volume", "kd"):
            if r.get(f) is not None:
                a[f] = max(a[f], r[f])
                present[k].add(f)
        w = r.get("impressions") or 1.0
        if r.get("position") is not None and not r.get("_prev_only"):
            posw[k][0] += r["position"] * w
            posw[k][1] += w
        pw = r.get("prev_impressions") or 1.0
        if r.get("prev_position") is not None:
            pposw[k][0] += r["prev_position"] * pw
            pposw[k][1] += pw
    out = []
    for k, a in acc.items():
        rec = dict(zip(keys, k))
        for f in present[k]:
            rec[f] = round(a[f], 2)
        if posw[k][1]:
            rec["position"] = round(posw[k][0] / posw[k][1], 1)
        if pposw[k][1]:
            rec["prev_position"] = round(pposw[k][0] / pposw[k][1], 1)
        if rec.get("impressions") and rec.get("clicks") is not None:
            rec["ctr"] = rec["clicks"] / rec["impressions"]
        out.append(rec)
    # keyword rows with prev-only data still count (they show decay); drop rows with nothing useful
    return [r for r in out if len(r) > len(keys)]


def same_site(url: str, site_host: str) -> bool:
    h = (urlparse(url).hostname or "").lower().removeprefix("www.")
    return bool(h) and (h == site_host or h.endswith("." + site_host))


def url_key(u: str) -> str:
    """Compare URLs ignoring scheme, www, trailing slash and query."""
    p = urlparse(u or "")
    return (p.hostname or "").lower().removeprefix("www.") + (p.path.rstrip("/") or "/")
