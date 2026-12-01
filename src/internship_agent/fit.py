"""Fit scoring: skill overlap with the master resume + eligibility red flags pulled from the JD.

Deliberately transparent (no embeddings): every point comes with a reason, so Claude can
override the number with judgment and you can see why something ranked where it did.
"""
from __future__ import annotations

import re

# canonical term -> regex. Kept to things that actually show up in SWE/ML/Data intern JDs.
TECH: dict[str, str] = {
    "Python": r"\bpython\b", "Java": r"\bjava\b(?!script)", "JavaScript": r"\bjavascript\b|\bjs\b",
    "TypeScript": r"\btypescript\b|\bts\b", "C++": r"c\+\+|\bcpp\b", "C": r"(?<![\w-])C(?![+#\w-])(?=,|/| or | and |\))", "C#": r"c#|\.net\b",
    "Go": r"\bgolang\b|\bGo(?=,|/| or | and |\))",
    "Rust": r"\brust\b", "Kotlin": r"\bkotlin\b", "Swift": r"\bswift\b", "Scala": r"\bscala\b",
    "Ruby": r"\bruby\b|\brails\b", "PHP": r"\bphp\b", "R": r"(?<![\w-])R(?=,|/| or | and |\))", "SQL": r"\bsql\b",
    "HTML/CSS": r"\bhtml\b|\bcss\b", "Bash": r"\bbash\b|shell script",
    "React": r"\breact\b(?! native)", "React Native": r"react native", "Next.js": r"next\.?js",
    "Node.js": r"node\.?js|\bnode\b", "Vue": r"\bvue\b", "Angular": r"\bangular(?:js)?\b(?!\s+(?:separation|distance|velocity|momentum))",
    "Flask": r"\bflask\b", "Django": r"\bdjango\b", "FastAPI": r"\bfastapi\b", "Spring": r"\bspring( boot)?\b",
    "GraphQL": r"\bgraphql\b", "REST APIs": r"\brest(ful)?\s*apis?\b|\brestful\b|\bapis?\b",
    "PyTorch": r"\bpytorch\b|\btorch\b", "TensorFlow": r"\btensorflow\b|\bkeras\b", "JAX": r"\bjax\b",
    "scikit-learn": r"scikit|sklearn", "XGBoost": r"xgboost|lightgbm", "Hugging Face": r"hugging ?face|transformers library",
    "NumPy": r"\bnumpy\b", "Pandas": r"\bpandas\b", "Matplotlib": r"matplotlib", "Seaborn": r"seaborn",
    "Plotly": r"plotly", "Jupyter Notebook": r"jupyter", "Spark": r"\bspark\b|pyspark", "Airflow": r"\bairflow\b",
    "dbt": r"\bdbt\b", "Kafka": r"\bkafka\b", "Snowflake": r"snowflake", "BigQuery": r"bigquery",
    "Tableau": r"tableau", "Power BI": r"power ?bi", "Excel": r"\bexcel\b",
    "PostgreSQL": r"postgres", "MySQL": r"mysql", "MongoDB": r"mongo", "Redis": r"\bredis\b",
    "AWS": r"\baws\b|amazon web services", "GCP": r"\bgcp\b|google cloud", "Azure": r"\bazure\b",
    "Docker": r"\bdocker\b|container", "Kubernetes": r"kubernetes|\bk8s\b", "Terraform": r"terraform",
    "Linux": r"\blinux\b|\bunix\b", "Git": r"\bgit\b|github|version control", "CI/CD": r"ci/cd|continuous integration",
    "Render": r"\brender\.com\b", "Vercel": r"\bvercel\b",
    "LLMs": r"\bllms?\b|large language model", "RAG": r"\brag\b|retrieval[- ]augmented", "LLM Evaluation": r"\bevals?\b|llm evaluation|evaluation (framework|harness)",
    "Prompt Engineering": r"prompt engineering|prompting", "NLP": r"\bnlp\b|natural language", "Computer Vision": r"computer vision|\bcv\b(?= )|image (classification|segmentation)",
    "Reinforcement Learning": r"reinforcement learning|\brl\b", "Deep Learning": r"deep learning|neural net",
    "Machine Learning": r"machine learning|\bml\b", "Statistics": r"statistic|hypothesis test|a/b test",
    "Data Visualization": r"visuali[sz]ation|dashboards?", "ETL": r"\betl\b|data pipelines?",
    "Agents": r"\bagents?\b|agentic", "MCP": r"\bmcp\b|model context protocol", "Fine-tuning": r"fine-?tun", "Unit Testing": r"unit[- ]test|testing",
    "Distributed Systems": r"distributed systems", "Data Structures & Algorithms": r"data structures|algorithms",
}
# Conceptual terms (not specific tools): a rewrite may use these on any entry as long as the
# master resume as a whole supports them. Specific tools must already appear in that entry.
CONCEPTS = {"Machine Learning", "Deep Learning", "NLP", "LLMs", "LLM Evaluation", "RAG", "Prompt Engineering",
            "Statistics", "Data Visualization", "ETL", "Agents", "Unit Testing", "Data Structures & Algorithms",
            "Reinforcement Learning", "Fine-tuning", "REST APIs", "Computer Vision", "Distributed Systems"}

_CASE_SENSITIVE = {"C", "R", "Go"}   # single-letter / common-word languages
_TECH_RE = {k: re.compile(v, 0 if k in _CASE_SENSITIVE else re.I) for k, v in TECH.items()}

# Things in the resume that imply a canonical term even if not literally present.
_IMPLIED = {
    "LLM Evaluation": ["LLMs"], "RAG": ["LLMs", "NLP"], "TextBlob": ["NLP"], "NLTK": ["NLP"],
    "Random Forest": ["Machine Learning"], "PyTorch": ["Deep Learning", "Machine Learning"],
    "scikit-learn": ["Machine Learning"], "Dijkstra": ["Data Structures & Algorithms"],
    "Matplotlib": ["Data Visualization"], "Plotly": ["Data Visualization"],
    "unit-test": ["Unit Testing"], "test coverage": ["Unit Testing"], "reinforcement learning": ["Reinforcement Learning"],
    "fine-tuning": ["Fine-tuning"], "agentic": ["Agents"], "LDA topic modeling": ["Statistics"],
}


def terms_in(text: str) -> set[str]:
    return {k for k, rx in _TECH_RE.items() if rx.search(text or "")}


def resume_terms(resume_text: str) -> set[str]:
    found = terms_in(resume_text)
    low = resume_text.lower()
    for trigger, implied in _IMPLIED.items():
        if trigger.lower() in low:
            found.update(implied)
    return found


# ---------------------------------------------------------------- red flags
def _snip(text: str, m: re.Match, w: int = 110) -> str:
    a, b = max(0, m.start() - w), min(len(text), m.end() + w)
    return ("…" if a else "") + re.sub(r"\s+", " ", text[a:b]).strip() + ("…" if b < len(text) else "")


def red_flags(jd: str, grad_year: int = 2029, duration_months: int = 4) -> list[dict]:
    flags: list[dict] = []
    if not jd:
        return flags

    def add(kind, severity, m, why):
        flags.append({"type": kind, "severity": severity, "why": why, "evidence": _snip(jd, m)})

    m = re.search(r"(must|required to|need to|should) be (currently )?(enrolled|registered) in (a |an )?"
                  r"(recognized |accredited |formal |university |post-?secondary )*co-?op|co-?op students only|"
                  r"co-?op (program )?(enrollment|requirement)|through (your|a) (school'?s )?co-?op", jd, re.I)
    if m:
        add("coop_required", "high", m, "Requires enrolment in a co-op program. UofT St. George CS has PEY, not "
            "standard 4-month co-op — check whether you qualify before applying.")

    m = re.search(r"u\.?s\.? citizen(ship)?|security clearance|clearance (is )?required|"
                  r"itar|export control|canadian citizens? only|must be a canadian citizen", jd, re.I)
    if m:
        add("citizenship_or_clearance", "high", m, "Citizenship / clearance requirement.")

    m = re.search(r"(will not|unable to|cannot|does not|do not) (provide |offer )?(visa )?sponsor", jd, re.I)
    if m:
        add("no_sponsorship", "medium", m, "No visa sponsorship — matters for US roles or if you'd need a work permit.")

    m = re.search(r"\bph\.?d\b[^.]{0,60}(required|candidate|student|program)|"
                  r"(currently )?(pursuing|enrolled in) (a )?(master'?s|ph\.?d|graduate)( degree)?\b(?![^.]{0,40}\bor\b)", jd, re.I)
    if m:
        add("grad_degree", "high", m, "Appears to target grad students.")

    for sent in re.split(r"(?<=[.\n•;])", jd):
        if not re.search(r"graduat", sent, re.I):
            continue
        years = [int(y) for y in re.findall(r"\b(20[2-3]\d)\b", sent)]
        if not years:
            continue
        open_ended = re.search(r"or (later|after|beyond)|and (later|beyond)|\+", sent, re.I)
        if (open_ended and min(years) > grad_year) or (not open_ended and max(years) < grad_year):
            m = re.search(re.escape(sent.strip()[:60]), jd)
            if m:
                add("grad_year", "high", m, f"Graduation window excludes your {grad_year} date.")
            break

    m = re.search(r"final[- ]year|graduating (this|next) year|rising senior|penultimate year|"
                  r"returning interns? only|previous(ly)? interned with us", jd, re.I)
    if m:
        add("year_of_study", "medium", m, "Targets a specific year of study / returning interns.")

    for m in re.finditer(r"\b(\d{1,2})(?:\s*(?:-|–|to)\s*(\d{1,2}))?[- ]months?\b", jd, re.I):
        lo = int(m[1])
        if lo > duration_months and lo <= 24:
            add("duration", "medium", m, f"Term length looks longer than {duration_months} months.")
            break

    m = re.search(r"(fluent|fluency|proficien\w*|bilingual)[^.]{0,40}french|french[^.]{0,30}(required|essential|mandatory)", jd, re.I)
    if m:
        add("french", "medium", m, "French required.")

    m = re.search(r"\b(on-?site|in office|in-office)\b[^.]{0,60}\b(5|five|4|four) days", jd, re.I)
    if m:
        add("onsite", "info", m, "In-office most days — check the city.")
    return flags


# Title words that line up with Arish's actual background vs. ones that usually need skills he lacks.
_TITLE_GOOD = [r"machine learning", r"\bml\b", r"\bai\b", r"\bllm", r"\bnlp\b", r"applied", r"\bdata scien",
               r"full[ -]?stack", r"software (development )?(engineer|developer)", r"\bsde\b", r"\bswe\b", r"developer", r"\bdata\b(?! center)", r"research"]
_TITLE_OFF = [r"\bdsp\b", r"compiler", r"embedded", r"firmware", r"silicon", r"\brf\b", r"circuit", r"mechanical",
              r"electrical", r"economics", r"energy analyst", r"actuar", r"\bsap\b", r"salesforce", r"mainframe",
              r"\bqa\b", r"test(ing)? engineer", r"methodolog", r"it support", r"help ?desk", r"network engineer"]

def _label(rx: str) -> str:
    return re.sub(r"\\b|\(\?!.*?\)|[()?\[\]]", "", rx).split("|")[0]


_PENALTY = {"high": 35, "medium": 12, "info": 0}


def score(job: dict, resume_text: str, cfg: dict, grad_year: int = 2029) -> dict:
    jd = job.get("description") or ""
    have = resume_terms(resume_text)
    reasons: list[str] = []
    s = 50.0

    track = job.get("track")
    if track in ("ml", "data"):
        s += 8; reasons.append(f"+8 {track} track: 2 ML/data internships + publication")
    elif track == "swe":
        s += 5; reasons.append("+5 SWE track: shipped full-stack app + TypeScript work at Noverse")

    title = job.get("title", "").lower()
    good = [k for k in _TITLE_GOOD if re.search(k, title)]
    bad = [k for k in _TITLE_OFF if re.search(k, title)]
    if good:
        s += 6; reasons.append("+6 title matches your strengths (" + ", ".join(_label(g) for g in good[:3]) + ")")
    if bad:
        s -= 15; reasons.append("-15 title leans off-profile (" + ", ".join(_label(b) for b in bad[:3]) + ")")
    if re.search(r"co-?op", title) and not jd:
        reasons.append("'co-op' in title — check whether co-op enrolment is required")

    locs = " | ".join(job.get("locations") or []).lower()
    if any(k in locs for k in ("toronto", "gta", "mississauga", "markham", "waterloo")):
        s += 7; reasons.append("+7 GTA/Waterloo location")
    elif "remote" in locs:
        s += 5; reasons.append("+5 remote")

    matched, missing = [], []
    if jd:
        want = terms_in(jd)
        matched = sorted(want & have)
        missing = sorted(want - have)
        if want:
            ratio = len(matched) / len(want)
            pts = round(35 * ratio - 10)
            s += pts; reasons.append(f"{pts:+d} skill overlap {len(matched)}/{len(want)}")
    else:
        reasons.append("title-only score (no description fetched yet)")

    flags = red_flags(jd, grad_year, cfg.get("duration_months", 4))
    for f in flags:
        p = _PENALTY[f["severity"]]
        if p:
            s -= p; reasons.append(f"-{p} {f['type']}")

    if not job.get("term_confirmed", True):
        reasons.append("term not stated in posting — confirm it's Summer 2027")

    return {
        "score": max(0, min(100, round(s))),
        "matched_skills": matched,
        "missing_skills": missing,
        "flags": flags,
        "reasons": reasons,
        "scored_with_description": bool(jd),
    }
