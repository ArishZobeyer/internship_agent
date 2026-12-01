"""internship-agent MCP server.

Pipeline: find_jobs → score_jobs → tailor_resume → get_application_kit → (you submit) → update_application
"""
from __future__ import annotations

import csv
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import yaml

try:                                    # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:                     # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from . import fit, jobs, tailor
from .store import STATUSES, Store

HOME = Path(os.environ.get("INTERNSHIP_AGENT_HOME", Path(__file__).resolve().parents[2]))
DATA = HOME / "data"
store = Store(DATA / "tracker.db")


def _yaml(name: str) -> dict:
    return yaml.safe_load((DATA / name).read_text(encoding="utf-8"))


def _cfg() -> dict:
    return _yaml("config.yaml")


def _resume() -> dict:
    return _yaml("resume.yaml")


def _grad_year() -> int:
    m = re.search(r"(20\d\d)\s*$", _resume()["education"][0]["dates"])
    return int(m[1]) if m else 2029


def _brief(j: dict) -> dict:
    f = j.get("fit") or {}
    return {
        "id": j["id"], "company": j["company"], "title": j["title"],
        "locations": (j.get("locations") or [])[:3], "track": j.get("track"),
        "posted": datetime.fromtimestamp(j["date_posted"]).strftime("%Y-%m-%d") if j.get("date_posted") else None,
        "fit": j.get("fit_score"), "flags": [x["type"] for x in f.get("flags", [])],
        "status": j.get("status"), "url": j["url"],
    }


INSTRUCTIONS = """You are running Arish's internship application pipeline (Summer 2027, 4-month SWE / ML / Data).

Workflow:
1. find_jobs → new postings, ranked. 2. score_jobs on the promising ones (fetches JDs, real fit + eligibility flags).
3. Present a shortlist; Arish picks. Mark the rest 'skipped' only if he says so.
4. For each pick: get_master_resume, then tailor_resume with a plan (only when the job actually warrants it —
   if the default resume already fits, call tailor_resume with an empty plan to get a clean copy).
5. get_application_kit → draft answers to the form's custom questions, save_answers.
   If the posting asks for a cover letter (or Arish asks), write_cover_letter in his voice — see the kit's
   cover_letter_guide and data/cover_letter_example.md.
6. If a browser tool is available, open the posting and fill the form from the kit. NEVER click the final
   Submit/Apply button — Arish reviews and submits himself. Then update_application(status='applied').

Hard rules:
- Never invent experience, numbers, skills, or dates (resume AND cover letter). Rewrites may only rephrase what's in resume.yaml;
  the server rejects new numbers/technologies. If a job needs something he doesn't have, say so.
- Never guess profile facts (work authorization, GPA, phone, co-op enrolment). If profile.yaml has TODO, ask.
- Voluntary self-identification (EEO) questions: 'decline to answer' unless profile.yaml says otherwise.
- Surface every high-severity flag (co-op required, citizenship, grad-year window) before tailoring.
"""

mcp = _Server("internship-agent", instructions=INSTRUCTIONS)


# ---------------------------------------------------------------- discovery
@mcp.tool()
def find_jobs(refresh: bool = False, include_seen: bool = False, track: str | None = None,
              scan_ats_boards: bool = True, limit: int = 40) -> dict:
    """Pull Summer 2027 SWE/ML/Data internships matching config.yaml (location, category, degree level)
    from the SimplifyJobs list plus Greenhouse/Lever/Ashby boards of companies that hire in Canada.

    Returns NEW postings since the last run (include_seen=True to see all open 'new' ones), ranked by a
    quick title-level fit score. track: 'swe' | 'ml' | 'data' to filter. Run score_jobs next for real scores.
    """
    cfg = _cfg()
    cache = DATA / "cache"
    found = [j for j in jobs.simplify_jobs(cfg, cache, force=refresh) if jobs.passes_filters(j, cfg)]
    errors: list[str] = []
    n_ats = 0
    if scan_ats_boards:
        boards = list(dict.fromkeys(cfg.get("extra_ats_boards", []) +
                                    jobs.auto_watchlist(cfg, cache, cfg.get("auto_watchlist_size", 40))))
        ats, errors = jobs.ats_jobs(boards, cfg)
        ats = [j for j in ats if jobs.passes_filters(j, cfg)]
        n_ats = len(ats)
        found += ats

    new_ids = store.upsert(found)
    resume_text = tailor.flat_text(_resume())
    for j in store.unscored_or_new(new_ids):
        f = fit.score(j, resume_text, cfg, _grad_year())
        store.set_fit(j["id"], f["score"], f)

    rows = store.open_new(1000) if include_seen else store.unscored_or_new(new_ids)
    if track:
        rows = [r for r in rows if r.get("track") == track]
    rows = [r for r in rows if (r.get("fit_score") or 0) >= cfg.get("min_fit_score", 0)]
    rows.sort(key=lambda r: (-(r.get("fit_score") or 0), -(r.get("date_posted") or 0)))
    return {
        "matched_filters": len(found), "from_ats_boards": n_ats, "new_since_last_run": len(new_ids),
        "showing": min(limit, len(rows)), "jobs": [_brief(r) for r in rows[:limit]],
        "board_errors": errors[:10] or None,
        "pipeline": store.counts(),
    }


@mcp.tool()
def score_jobs(job_ids: list[str]) -> dict:
    """Fetch the full job description for each id (in parallel) and compute a real fit score:
    skill overlap with the resume, plus eligibility flags (co-op required, citizenship/clearance,
    graduation-year window, 8+ month terms, French, grad-degree-only). Ranked best first."""
    cfg = _cfg()
    resume_text = tailor.flat_text(_resume())

    def one(jid):
        j = store.get(jid)
        if not j:
            return {"id": jid, "error": "unknown id"}
        method = "cached"
        if not j.get("description"):
            text, method = jobs.fetch_description(j["url"])
            if text:
                store.set_description(jid, text)
                j["description"] = text
        f = fit.score(j, resume_text, cfg, _grad_year())
        store.set_fit(jid, f["score"], f)
        return {**_brief({**j, "fit_score": f["score"], "fit": f}), "matched_skills": f["matched_skills"],
                "missing_skills": f["missing_skills"], "flags": f["flags"], "reasons": f["reasons"],
                "description_source": method,
                "note": None if j.get("description") else
                "Couldn't fetch the description (JS page). Open the URL with a browser/web tool and call "
                "set_job_description, or judge from the title."}

    with ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(one, job_ids))
    res.sort(key=lambda r: -(r.get("fit") or 0))
    return {"results": res}


@mcp.tool()
def set_job_description(job_id: str, description: str) -> dict:
    """Store a description you fetched yourself (for pages the server can't read) and re-score."""
    store.set_description(job_id, description)
    return score_jobs([job_id])["results"][0]


@mcp.tool()
def add_job(company: str, title: str, url: str = "", description: str = "",
            locations: list[str] | None = None) -> dict:
    """Track a job that find_jobs didn't surface (e.g. Arish pastes a link or a JD from LinkedIn).
    If description is empty and url is given, the server tries to fetch it. Returns the job with its fit score."""
    import hashlib
    jid = "manual:" + hashlib.sha1(f"{company}|{title}|{url}".lower().encode()).hexdigest()[:12]
    if not store.get(jid):
        store.upsert([{"id": jid, "source": "manual", "company": company, "title": title, "url": url,
                       "locations": locations or [], "track": jobs.classify_track(title) or "swe",
                       "category": None, "degrees": [], "date_posted": int(time.time()),
                       "description": description or None}])
        if not store.get(jid):        # same company+title already tracked
            hit = store.find(title)
            return {"note": "already tracked", "matches": [_brief(h) for h in hit if h["company"].lower() == company.lower()]}
    if description:
        store.set_description(jid, description)
    return score_jobs([jid])["results"][0]


@mcp.tool()
def get_job(job_id_or_search: str, include_description: bool = True) -> dict:
    """Look up a tracked job by id, or search by company/title text."""
    j = store.get(job_id_or_search)
    if j:
        if not include_description:
            j.pop("description", None)
        return j
    hits = store.find(job_id_or_search)
    return {"matches": [_brief(h) for h in hits]}


# ---------------------------------------------------------------- resume tailoring
@mcp.tool()
def get_master_resume() -> dict:
    """The master resume as an outline with entry/bullet ids — plan a tailor_resume call against this.
    **double asterisks** mark bold phrases."""
    return {
        "outline": tailor.outline(_resume()),
        "plan_format": {
            "experience": "[ entry_id | {id, bullets: [bullet_id | {id, text}]} ] — order = PDF order; omitted entries are dropped",
            "projects": "same as experience",
            "skills": "[{label, items}] — reorder/regroup/drop; items must already exist",
            "section_order": "e.g. ['education','experience','projects','skills','publications']",
            "include_publications": "bool",
        },
        "tailoring_guidance": [
            "Only tailor when it changes something. Levers, in order of value: (1) swap the 3 projects for the most "
            "relevant ones, including include_by_default=false projects (e.g. internship-agent for AI/agents/LLM "
            "tooling roles, rl-agent for ML research, yt-sentiment for data/NLP); (2) swap in bullet_bank variants "
            "that fit the JD better; (3) reorder bullets so the JD's core skills come first; (4) re-bold the JD's "
            "keywords; (5) reorder skills so the JD's stack leads, adding skills_bank items the JD asks for.",
            "Rephrasing may mirror the JD's vocabulary for things he actually did. No new numbers, tools or claims "
            "— the server rejects them.",
            "House style: exactly bullets_per_entry (3) bullets per role and project; Skills directly under "
            "Education; company name only; keep experience reverse-chronological; Google XYZ bullets "
            "(accomplished X, measured by Y, by doing Z) with bolded keywords.",
            "Must stay one page. ~200 plain chars ≈ 2 lines at this size. Shorter beats cramming.",
            "If his real experience doesn't cover a core JD requirement, say so rather than stretching.",
        ],
    }


@mcp.tool()
def tailor_resume(job_id: str, plan: dict | None = None) -> dict:
    """Build a one-page PDF resume for this job from a plan (see get_master_resume). An empty plan gives
    the default resume. Rejects any rewrite that adds numbers or technologies not in the master resume.
    Saves to output/<Company>_<Title>/Arish_Zobeyer_Resume.pdf (+ .tex) and marks the job 'tailored'."""
    j = store.get(job_id)
    if not j:
        return {"error": f"unknown job id {job_id}"}
    master = _resume()
    try:
        r, changes, warnings = tailor.apply_plan(master, plan or {})
    except tailor.PlanError as e:
        return {"ok": False, "errors": str(e).splitlines(),
                "hint": "Fix these and call again. Nothing was written."}
    slug = re.sub(r"[^A-Za-z0-9]+", "_", f"{j['company']}_{j['title']}").strip("_")[:70]
    out_dir = HOME / _cfg().get("output_dir", "output") / slug
    fname = re.sub(r"\s+", "_", master["name"]) + "_Resume.pdf"
    pdf, pages, engine = tailor.render(r, out_dir / fname)
    (out_dir / "plan.json").write_text(json.dumps(plan or {}, indent=2))
    if pages > 1:
        return {"ok": False, "pdf": str(pdf), "pages": pages, "changes": changes,
                "errors": [f"Resume is {pages} pages. Drop or shorten bullets and retry."]}
    store.update(job_id, status="tailored", resume_path=str(pdf))
    return {"ok": True, "pdf": str(pdf), "pages": pages, "renderer": engine,
            "changes": changes or ["none — default resume"], "warnings": warnings}


# ---------------------------------------------------------------- applying
@mcp.tool()
def get_application_kit(job_id: str) -> dict:
    """Everything needed to fill this job's application: profile facts (form fields), resume PDF path,
    JD, fit analysis, and previously saved answers to reuse. Lists any profile TODOs to ask Arish about."""
    j = store.get(job_id)
    if not j:
        return {"error": f"unknown job id {job_id}"}
    profile = _yaml("profile.yaml")
    todos = [k for k, v in _walk(profile) if isinstance(v, str) and v.strip().upper().startswith("TODO")]
    prior = sorted((HOME / _cfg().get("output_dir", "output")).glob("*/answers.md"),
                   key=lambda p: p.stat().st_mtime, reverse=True)[:3]
    return {
        "job": {k: j.get(k) for k in ("id", "company", "title", "url", "locations", "status")},
        "resume_pdf": j.get("resume_path") or "not tailored yet — call tailor_resume first",
        "profile": profile,
        "profile_todos": todos,
        "fit": j.get("fit"),
        "description": (j.get("description") or "")[:12000],
        "recent_saved_answers": {p.parent.name: p.read_text()[:3000] for p in prior},
        "cover_letter_example": (DATA / "cover_letter_example.md").read_text(encoding="utf-8")
        if (DATA / "cover_letter_example.md").exists() else None,
        "cover_letter_guide": [
            "Structure (from his KPMG letter): 1) who he is + the exact role + one-line hook; 2) a bold '## ' "
            "heading naming the single most relevant project/experience, then 2–3 short paragraphs with italic "
            "lead-ins (*What I built.* / *My contribution.* / *What I learned.*); 3) one paragraph tying in his "
            "other relevant work; 4) why this company/team specifically, and what he'd bring; 5) thanks + GitHub "
            "link + ask for interview.",
            "Pick the anchor project for the role: internship-agent for AI/agents/tooling, Noverse/TMI for LLM "
            "evaluation & benchmarking, Hero for ML research/RAG, EPL predictor for SWE/full-stack/ML.",
            "Plain, specific, honest. Bold only company names/key systems. 380–480 words; one page.",
            "Be candid about Claude Code use on the internship agent (he designed, reviewed and tested it).",
        ],
        "drafting_rules": [
            "Answer in Arish's voice: direct, specific, no fluff. 80–150 words for 'why us' unless a limit is given.",
            "Tie one concrete thing he did (from resume) to one concrete thing about the company/team.",
            "Never claim experience he doesn't have. Ask if unsure.",
            "Do not click the final submit button.",
        ],
    }


def _walk(d, prefix=""):
    for k, v in (d or {}).items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            yield from _walk(v, key + ".")
        else:
            yield key, v


@mcp.tool()
def save_answers(job_id: str, answers: dict[str, str]) -> dict:
    """Save drafted answers ({question: answer}) next to the tailored resume for reuse and records."""
    j = store.get(job_id)
    if not j:
        return {"error": f"unknown job id {job_id}"}
    folder = _job_folder(j)
    folder.mkdir(parents=True, exist_ok=True)
    md = f"# {j['company']} — {j['title']}\n{j['url']}\n\n" + \
         "\n\n".join(f"## {q}\n{a}" for q, a in answers.items())
    (folder / "answers.md").write_text(md, encoding="utf-8")
    return {"saved": str(folder / "answers.md")}


@mcp.tool()
def write_cover_letter(job_id: str, re_line: str, paragraphs: list[str], recipient: list[str] | None = None,
                       salutation: str = "Dear Hiring Team,", date: str | None = None) -> dict:
    """Render a one-page cover letter in Arish's house style (matches his KPMG letter).

    paragraphs: body paragraphs in order. Markup: **bold**, *italic* (use for lead-ins like
    '*What I built.*'), [text](url). A paragraph starting with '## ' becomes a bold sub-heading line.
    recipient: lines under the date, e.g. ['KPMG in Canada – AI Lab, Toronto'].
    re_line: e.g. 'AI Builder Intern/Co-op (May – August 2027)'.
    Any number in the body that isn't in his resume or the job posting is rejected.
    """
    j = store.get(job_id)
    if not j:
        return {"error": f"unknown job id {job_id}"}
    master = _resume()
    body = " ".join(paragraphs)
    known = tailor.flat_text(master) + " " + (j.get("description") or "") + " " + j["title"] + " " + re_line
    known_nums = tailor._nums(known)
    bad = sorted(n for n in tailor._nums(tailor.plain(body)) - known_nums
                 if not re.fullmatch(r"20\d\d", n))
    if bad:
        return {"ok": False, "errors": [f"numbers not backed by resume or posting: {bad}"],
                "hint": "Remove or correct them. Nothing was written."}
    now = datetime.now()
    L = {"date": date or f"{now:%B} {now.day}, {now.year}",
         "recipient": recipient or [j["company"]], "re": re_line,
         "salutation": salutation, "paragraphs": paragraphs, "closing": "Sincerely,"}
    folder = _job_folder(j)
    fname = re.sub(r"\s+", "_", master["name"]) + "_Cover_Letter.pdf"
    pdf, pages, engine = tailor.render_letter(master, L, folder / fname)
    if pages > 1:
        return {"ok": False, "pdf": str(pdf), "pages": pages,
                "errors": [f"Letter is {pages} pages — cut ~{(pages - 1) * 150} words and retry."]}
    (folder / "cover_letter.md").write_text("\n\n".join(paragraphs), encoding="utf-8")
    return {"ok": True, "pdf": str(pdf), "pages": 1, "renderer": engine, "words": len(tailor.plain(body).split())}


def _job_folder(j: dict) -> Path:
    if j.get("resume_path"):
        return Path(j["resume_path"]).parent
    slug = re.sub(r"[^A-Za-z0-9]+", "_", f"{j['company']}_{j['title']}").strip("_")[:70]
    return HOME / _cfg().get("output_dir", "output") / slug


# ---------------------------------------------------------------- tracking
@mcp.tool()
def update_application(job_id: str, status: str | None = None, notes: str | None = None,
                       follow_up: str | None = None) -> dict:
    """Move a job through the pipeline. status: new, shortlisted, skipped, tailored, applied, oa,
    interview, rejected, offer, withdrawn.
    follow_up: YYYY-MM-DD reminder date. notes are appended with a date stamp."""
    fields = {k: v for k, v in {"status": status, "notes": notes, "follow_up": follow_up}.items() if v}
    if status == "applied" and not follow_up:
        fields["follow_up"] = datetime.fromtimestamp(time.time() + 14 * 86400).strftime("%Y-%m-%d")
    try:
        return _brief(store.update(job_id, **fields)) | {"follow_up": fields.get("follow_up")}
    except (KeyError, ValueError) as e:
        return {"error": str(e)}


@mcp.tool()
def list_applications(statuses: list[str] | None = None) -> dict:
    """Pipeline view. Default: everything past 'new'. Also returns counts and follow-ups due."""
    rows = store.by_status(statuses)
    today = datetime.now().strftime("%Y-%m-%d")
    due = [_brief(r) | {"follow_up": r["follow_up"]} for r in rows
           if r.get("follow_up") and r["follow_up"] <= today and r["status"] in ("applied", "oa", "interview")]
    return {"counts": store.counts(), "follow_ups_due": due,
            "applications": [_brief(r) | {"applied": datetime.fromtimestamp(r["applied_at"]).strftime("%Y-%m-%d")
                                          if r.get("applied_at") else None, "notes": r.get("notes")} for r in rows]}


@mcp.tool()
def export_tracker() -> dict:
    """Write tracker.csv (everything past 'new') to the project folder."""
    rows = store.by_status(None, limit=5000)
    path = HOME / "tracker.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["company", "title", "status", "fit", "applied", "follow_up", "url", "resume", "notes"])
        for r in rows:
            w.writerow([r["company"], r["title"], r["status"], r.get("fit_score"),
                        datetime.fromtimestamp(r["applied_at"]).strftime("%Y-%m-%d") if r.get("applied_at") else "",
                        r.get("follow_up") or "", r["url"], r.get("resume_path") or "", r.get("notes") or ""])
    return {"csv": str(path), "rows": len(rows)}


@mcp.prompt()
def apply_session(count: int = 5, track: str = "any") -> str:
    """Kick off an application session."""
    return (f"Run my internship pipeline. find_jobs (track: {track}), score_jobs on the top ~15, then show me "
            f"the best {count} with fit, flags and one line on why each fits. Wait for me to pick, then for each "
            f"pick: tailor the resume if it's worth it, draft answers, and prefill the application in the browser "
            f"if you can — I'll hit submit myself.")


def main():
    mcp.run()


if __name__ == "__main__":
    main()
