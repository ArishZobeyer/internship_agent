"""Job sources: the SimplifyJobs internship list + public Greenhouse / Lever / Ashby boards,
plus a description fetcher that knows each ATS's public JSON endpoint."""
from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

UA = "Mozilla/5.0 (internship-agent; personal job search)"
SIMPLIFY_URL = ("https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/"
                "dev/.github/scripts/listings.json")
CACHE_TTL = 60 * 60  # 1h


# ---------------------------------------------------------------- http helpers
def _get(url: str, timeout: int = 20, as_json: bool = True):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode("utf-8", "replace")
    return json.loads(body) if as_json else body


def _post_json(url: str, payload: dict, timeout: int = 20):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"User-Agent": UA, "Content-Type": "application/json",
                                          "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def html_to_text(s: str) -> str:
    s = html.unescape(s or "")
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<li[^>]*>", "\n• ", s)
    s = re.sub(r"(?i)<br\s*/?>|</(p|div|h\d|li|ul|ol|tr)>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


# ---------------------------------------------------------------- classification
_TRACKS = [
    ("ml", r"machine learning|\bml\b|\bai\b|artificial intelligence|deep learning|\bnlp\b|computer vision|"
           r"\bllm|applied scien|research (engineer|scientist)|perception|generative"),
    ("data", r"\bdata\b|analytics|analyst|business intelligence|\bbi\b|statistic"),
    ("swe", r"software|developer|engineer|engineering|backend|back-end|frontend|front-end|full[ -]?stack|"
            r"platform|infrastructure|devops|\bsre\b|mobile|\bios\b|android|\bweb\b|security|cloud"),
]
_INTERN = re.compile(r"\bintern(ship)?s?\b|co-?op\b|\bstudent\b|summer analyst", re.I)


def classify_track(title: str) -> str | None:
    t = title.lower()
    for name, pat in _TRACKS:
        if re.search(pat, t):
            return name
    return None


# ---------------------------------------------------------------- SimplifyJobs
def _simplify_raw(cache_dir: Path, force: bool = False) -> list[dict]:
    cache = cache_dir / "simplify.json"
    if not force and cache.exists() and time.time() - cache.stat().st_mtime < CACHE_TTL:
        return json.loads(cache.read_text())
    data = _get(SIMPLIFY_URL, timeout=60)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(data))
    return data


def _clean_url(u: str) -> str:
    p = urllib.parse.urlsplit(u)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query)
         if not k.lower().startswith("utm_") and k.lower() not in ("ref", "source", "gh_src")]
    return urllib.parse.urlunsplit(p._replace(query=urllib.parse.urlencode(q)))


def simplify_jobs(cfg: dict, cache_dir: Path, force: bool = False) -> list[dict]:
    out = []
    for x in _simplify_raw(cache_dir, force):
        if not (x.get("active") and x.get("is_visible", True)):
            continue
        if cfg["term"] not in x.get("terms", []):
            continue
        if x.get("category") not in cfg["categories"]:
            continue
        out.append({
            "id": "sj:" + x["id"],
            "source": "simplify",
            "company": x["company_name"].strip(),
            "title": x["title"].strip(),
            "url": _clean_url(x["url"]),
            "locations": x.get("locations", []),
            "category": x.get("category"),
            "track": classify_track(x["title"]) or {"AI/ML/Data": "ml"}.get(x["category"], "swe"),
            "degrees": x.get("degrees", []),
            "date_posted": x.get("date_posted"),
        })
    return out


BOARD_NAMES: dict[str, str] = {}   # "ashby:cohere" -> "Cohere" (learned from SimplifyJobs data)


def auto_watchlist(cfg: dict, cache_dir: Path, size: int) -> list[str]:
    """Companies that have historically posted Canadian SWE/ML/Data internships on a
    Greenhouse/Lever/Ashby board — scanning those boards directly catches new postings early."""
    if size <= 0:
        return []
    c: Counter = Counter()
    for x in _simplify_raw(cache_dir):
        if x.get("category") not in cfg["categories"]:
            continue
        if not location_ok(x.get("locations", []), cfg):
            continue
        u = x["url"]
        m = (re.match(r"https://(?:job-boards|boards)\.greenhouse\.io/([^/?#]+)", u)
             or re.match(r"https://jobs\.lever\.co/([^/?#]+)", u)
             or re.match(r"https://jobs\.ashbyhq\.com/([^/?#]+)", u))
        if m:
            ats = "greenhouse" if "greenhouse" in u else "lever" if "lever" in u else "ashby"
            key = f"{ats}:{m.group(1)}"
            c[key] += 1
            BOARD_NAMES.setdefault(key, x["company_name"].strip())
    return [k for k, _ in c.most_common(size)]


# ---------------------------------------------------------------- ATS boards
def _greenhouse(slug: str) -> list[dict]:
    d = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    company = (d.get("meta") or {}).get("name") or slug
    return [{
        "id": f"gh:{slug}:{j['id']}", "source": "greenhouse", "company": j.get("company_name") or company,
        "title": j["title"], "url": j["absolute_url"],
        "locations": [(j.get("location") or {}).get("name", "")],
        "description": html_to_text(j.get("content", "")),
        "date_posted": _ts(j.get("first_published") or j.get("updated_at")),
    } for j in d.get("jobs", [])]


def _lever(slug: str) -> list[dict]:
    d = _get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    out = []
    for j in d:
        cats = j.get("categories") or {}
        locs = cats.get("allLocations") or [cats.get("location", "")]
        desc = "\n\n".join([j.get("descriptionPlain", "")] +
                           [f"{l.get('text', '')}\n{html_to_text(l.get('content', ''))}" for l in j.get("lists", [])] +
                           [j.get("additionalPlain", "")])
        out.append({
            "id": f"lv:{slug}:{j['id']}", "source": "lever", "company": slug.replace("-", " ").title(),
            "title": j["text"], "url": j["hostedUrl"], "locations": locs,
            "description": desc.strip(), "date_posted": (j.get("createdAt") or 0) // 1000,
        })
    return out


def _ashby(slug: str) -> list[dict]:
    d = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    out = []
    for j in d.get("jobs", []):
        locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations", []) or []]
        if j.get("isRemote"):
            locs.append("Remote")
        out.append({
            "id": f"ab:{slug}:{j['id']}", "source": "ashby", "company": slug.replace("-", " ").title(),
            "title": j["title"], "url": j.get("jobUrl") or j.get("applyUrl"), "locations": locs,
            "description": j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
            "date_posted": _ts(j.get("publishedAt")),
        })
    return out


_ATS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby}


def _ts(s) -> int | None:
    if not s:
        return None
    try:
        from datetime import datetime
        return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def ats_jobs(boards: list[str], cfg: dict) -> tuple[list[dict], list[str]]:
    """Scan boards in parallel; keep only internship postings for the target term."""
    term = cfg["term"].lower()                      # "summer 2027"
    season, year = term.split()
    other_terms = re.compile(r"\b(fall|autumn|winter|spring)\s+20\d\d\b|\bsummer\s+(?!%s)20\d\d\b" % year, re.I)
    errors: list[str] = []

    def one(b: str):
        ats, slug = b.split(":", 1)
        try:
            res = _ATS[ats](slug)
            if b in BOARD_NAMES:
                for j in res:
                    j["company"] = BOARD_NAMES[b]
            return res
        except (urllib.error.URLError, ValueError, KeyError, TimeoutError) as e:
            errors.append(f"{b}: {getattr(e, 'code', '') or type(e).__name__}")
            return []

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(one, boards))

    out = []
    for jobs in results:
        for j in jobs:
            title = j["title"]
            if not _INTERN.search(title):
                continue
            track = classify_track(title)
            if not track:
                continue
            blob = f"{title}\n{(j.get('description') or '')[:3000]}".lower()
            mentions_target = f"{season} {year}" in blob or year in title
            if not mentions_target and other_terms.search(blob):
                continue                     # explicitly a different term
            j["track"] = track
            j["category"] = {"ml": "AI/ML/Data", "data": "AI/ML/Data"}.get(track, "Software")
            j["term_confirmed"] = mentions_target
            out.append(j)
    return out, errors


# ---------------------------------------------------------------- filtering
def location_ok(locations: list[str], cfg: dict) -> bool:
    pats = [p.lower() for p in cfg["locations"]]
    return any(p in (loc or "").lower() for loc in locations for p in pats)


def passes_filters(j: dict, cfg: dict) -> bool:
    if not location_ok(j.get("locations", []), cfg):
        return False
    t = j["title"].lower()
    if any(re.search(r"\b" + re.escape(k.lower()) + r"\b", t) for k in cfg.get("exclude_title_keywords", [])):
        return False
    degs = j.get("degrees") or []
    excl = set(cfg.get("exclude_degree_only", []))
    if degs and set(degs) <= excl:
        return False
    return True


# ---------------------------------------------------------------- descriptions
def fetch_description(url: str) -> tuple[str, str]:
    """Return (text, method). Uses the ATS's public JSON API when the URL is recognisable."""
    u = url.split("#")[0]
    try:
        m = re.match(r"https://(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/([^/]+)/jobs/(\d+)", u)
        if m:
            d = _get(f"https://boards-api.greenhouse.io/v1/boards/{m[1]}/jobs/{m[2]}")
            return html_to_text(d.get("content", "")), "greenhouse-api"
        m = re.match(r"https://jobs\.lever\.co/([^/]+)/([0-9a-f-]{36})", u)
        if m:
            j = _get(f"https://api.lever.co/v0/postings/{m[1]}/{m[2]}")
            parts = [j.get("descriptionPlain", "")] + \
                    [f"{l['text']}\n{html_to_text(l['content'])}" for l in j.get("lists", [])] + \
                    [j.get("additionalPlain", "")]
            return "\n\n".join(parts).strip(), "lever-api"
        m = re.match(r"https://jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36})", u)
        if m:
            d = _get(f"https://api.ashbyhq.com/posting-api/job-board/{m[1]}")
            for j in d.get("jobs", []):
                if j["id"] == m[2]:
                    return j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")), "ashby-api"
        m = re.match(r"https://([^.]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/]+)/(job/.+)", u)
        if m:
            tenant, wd, site, path = m.groups()
            d = _get(f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/{path.split('?')[0]}")
            return html_to_text(d["jobPostingInfo"]["jobDescription"]), "workday-api"
        text = html_to_text(_get(u, as_json=False))
        # JS-rendered pages come back nearly empty
        if len(text) < 600:
            return "", "html-too-short (JS-rendered page)"
        return text[:20000], "html"
    except (urllib.error.URLError, ValueError, KeyError, TimeoutError) as e:
        return "", f"error: {getattr(e, 'code', '') or type(e).__name__}"
