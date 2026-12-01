"""Resume tailoring: apply a per-job plan (select / reorder / rephrase) to the master resume,
check it for fabrication, and render a one-page PDF (LaTeX if available, else ReportLab)."""
from __future__ import annotations

import copy
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .fit import CONCEPTS, resume_terms, terms_in

# ---------------------------------------------------------------- master resume helpers
def flat_text(r: dict) -> str:
    parts = []
    for sec in ("experience", "projects"):
        for e in r.get(sec, []):
            parts += [e.get("heading", ""), e.get("subheading", ""), e.get("name", ""), e.get("stack", "")]
            parts += [plain(b["text"]) for b in e.get("bullets", [])]
    parts += [plain(b["text"]) for b in r.get("bullet_bank", []) or []]
    for s in r.get("skills", []):
        parts += s["items"]
    for p in r.get("publications", []):
        parts.append(p["title"])
    return "\n".join(parts)


def outline(r: dict) -> dict:
    """Compact view of the master resume with ids — what Claude plans against."""
    def entries(sec):
        out = []
        for e in r.get(sec, []):
            bank = [b for b in r.get("bullet_bank", []) or [] if b.get("parent") == e["id"]]
            out.append({
                "id": e["id"],
                "heading": e.get("heading") or e.get("name"),
                "stack": e.get("stack"),
                "tags": e.get("tags", []),
                "include_by_default": e.get("include", True),
                "bullets": [{"id": b["id"], "text": b["text"], "chars": len(plain(b["text"]))}
                            for b in e["bullets"] + bank],
            })
        return out
    return {
        "section_order": r.get("section_order"),
        "experience": entries("experience"),
        "projects": entries("projects"),
        "skills": r.get("skills"),
        "publications": [p["title"] for p in r.get("publications", [])],
    }


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?%?\+?")


def _nums(s: str) -> set[str]:
    return {n.rstrip("+").replace(",", "") for n in _NUM.findall(s)}


# ---------------------------------------------------------------- applying a plan
class PlanError(ValueError):
    pass


def apply_plan(master: dict, plan: dict) -> tuple[dict, list[str], list[str]]:
    """Returns (tailored_resume, changes, warnings). Raises PlanError listing every problem."""
    r = copy.deepcopy(master)
    errors: list[str] = []
    warnings: list[str] = []
    changes: list[str] = []
    bank = {b["id"]: b for b in master.get("bullet_bank", []) or []}
    master_terms = resume_terms(flat_text(master))

    for sec in ("experience", "projects"):
        if sec not in plan:
            r[sec] = [e for e in r[sec] if e.get("include", True)]
            continue
        by_id = {e["id"]: e for e in master[sec]}
        new_entries = []
        for item in plan[sec]:
            eid = item["id"] if isinstance(item, dict) else item
            if eid not in by_id:
                errors.append(f"{sec}: unknown entry id '{eid}'")
                continue
            entry = copy.deepcopy(by_id[eid])
            src = {b["id"]: b for b in entry["bullets"]}
            src.update({k: v for k, v in bank.items() if v.get("parent") == eid})
            if isinstance(item, dict) and "bullets" in item:
                bullets = []
                for b in item["bullets"]:
                    bid = b if isinstance(b, str) else b.get("id")
                    if bid not in src:
                        errors.append(f"{eid}: unknown bullet id '{bid}' (valid: {sorted(src)})")
                        continue
                    orig = src[bid]["text"]
                    text = orig if isinstance(b, str) else (b.get("text") or orig)
                    if plain(text) != plain(orig):
                        errors += _check_rewrite(eid, bid, plain(orig), plain(text), entry, master_terms)
                        changes.append(f"reworded {bid}")
                    elif text != orig:
                        changes.append(f"re-bolded {bid}")
                    if len(plain(text)) > max(235, len(plain(orig))):
                        warnings.append(f"{bid} is {len(plain(text))} chars — likely wraps to 3 lines")
                    bullets.append({"id": bid, "text": text})
                dropped = [b for b in src if b not in {x["id"] for x in bullets} and b not in bank]
                if dropped:
                    changes.append(f"{eid}: dropped {', '.join(dropped)}")
                entry["bullets"] = bullets
            new_entries.append(entry)
        omitted = [e["id"] for e in master[sec] if e["id"] not in {x["id"] for x in new_entries}]
        if omitted:
            changes.append(f"{sec}: omitted {', '.join(omitted)}")
        order = [e["id"] for e in new_entries]
        default = [e["id"] for e in master[sec] if e.get("include", True)]
        if order != [i for i in default if i in order]:
            changes.append(f"{sec}: reordered → {', '.join(order)}")
            if sec == "experience":
                warnings.append("experience is no longer reverse-chronological — recruiters notice; "
                                "prefer reordering bullets or moving Projects up instead")
        r[sec] = new_entries

    if "skills" in plan:
        allowed = {i for s in master["skills"] for i in s["items"]}
        for s in plan["skills"]:
            bad = [i for i in s["items"] if i not in allowed]
            if bad:
                errors.append(f"skills: {bad} are not in your master resume — add them to resume.yaml "
                              f"first if they're true")
        r["skills"] = plan["skills"]
        changes.append("skills reordered/regrouped")

    if "section_order" in plan:
        valid = {"education", "experience", "projects", "skills", "publications"}
        if not set(plan["section_order"]) <= valid:
            errors.append(f"section_order may only use {sorted(valid)}")
        r["section_order"] = plan["section_order"]
        if plan["section_order"] != master["section_order"]:
            changes.append(f"sections → {', '.join(plan['section_order'])}")

    if plan.get("include_publications") is False:
        r["section_order"] = [s for s in r["section_order"] if s != "publications"]
        changes.append("publications hidden")

    if errors:
        raise PlanError("\n".join(errors))
    return r, changes, warnings


def _check_rewrite(eid: str, bid: str, orig: str, new: str, entry: dict, master_terms: set[str]) -> list[str]:
    """No new numbers, no technologies that this entry didn't already use."""
    errs = []
    extra_nums = _nums(new) - _nums(orig)
    if extra_nums:
        errs.append(f"{bid}: rewrite introduces numbers not in the original: {sorted(extra_nums)}")
    context = orig + " " + entry.get("stack", "") + " " + entry.get("heading", "") + " " + entry.get("name", "")
    extra_tech = terms_in(new) - resume_terms(context)   # umbrella terms OK if implied (PyTorch → Deep Learning)
    extra_tech -= CONCEPTS & master_terms                 # concepts OK if the resume backs them somewhere
    if extra_tech:
        errs.append(f"{bid}: rewrite claims {sorted(extra_tech)} which this {eid} entry never mentions")
    return errs


# ---------------------------------------------------------------- LaTeX renderer
_TEX_MAP = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
    "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
    "→": r"$\rightarrow$", "±": r"$\pm$", "×": r"$\times$", "≈": r"$\approx$", "≥": r"$\geq$", "≤": r"$\leq$",
    "–": "--", "—": "---", "’": "'", "‘": "`", "“": "``", "”": "''", "…": r"\ldots{}",
}
_TEX_RX = re.compile("|".join(re.escape(k) for k in _TEX_MAP))


def _esc(s: str) -> str:
    return _TEX_RX.sub(lambda m: _TEX_MAP[m.group()], s or "")


def tex(s: str) -> str:
    """Escape for LaTeX; **bold** spans become \\textbf{}."""
    parts = re.split(r"\*\*(.+?)\*\*", s or "")
    return "".join(r"\textbf{" + _esc(p) + "}" if i % 2 else _esc(p) for i, p in enumerate(parts))


def plain(s: str) -> str:
    return (s or "").replace("**", "")


PREAMBLE = r"""\documentclass[letterpaper,10pt]{article}
\usepackage{latexsym}
\usepackage[empty]{fullpage}
\usepackage{titlesec}
\usepackage{marvosym}
\usepackage[usenames,dvipsnames]{color}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\usepackage{fancyhdr}
\usepackage[english]{babel}
\usepackage{tabularx}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\pagestyle{fancy}\fancyhf{}\fancyfoot{}
\renewcommand{\headrulewidth}{0pt}\renewcommand{\footrulewidth}{0pt}
\addtolength{\oddsidemargin}{-0.5in}\addtolength{\evensidemargin}{-0.5in}
\addtolength{\textwidth}{1in}\addtolength{\topmargin}{-.6in}\addtolength{\textheight}{1.2in}
\urlstyle{same}\raggedbottom\raggedright\setlength{\tabcolsep}{0in}
\titleformat{\section}{\vspace{-4pt}\scshape\raggedright\large}{}{0em}{}[\color{black}\titlerule \vspace{-5pt}]
\titlespacing*{\section}{0pt}{7pt}{9pt}
\pdfgentounicode=1
\newcommand{\resumeItem}[1]{\item\small{{#1}}}
\newcommand{\resumeSubheading}[4]{\vspace{-2pt}\item
  \begin{tabular*}{0.97\textwidth}[t]{l@{\extracolsep{\fill}}r}
    \textbf{#1} & #2 \\ \textit{\small#3} & \textit{\small #4} \\
  \end{tabular*}\vspace{-7pt}}
\newcommand{\resumeOneLine}[2]{\vspace{-2pt}\item
  \begin{tabular*}{0.97\textwidth}[t]{l@{\extracolsep{\fill}}r}
    \textbf{#1} & #2 \\
  \end{tabular*}\vspace{-7pt}}
\renewcommand\labelitemii{$\vcenter{\hbox{\tiny$\bullet$}}$}
\newcommand{\resumeSubHeadingListStart}{\begin{itemize}[leftmargin=0.15in, label={}]}
\newcommand{\resumeSubHeadingListEnd}{\end{itemize}}
\newcommand{\resumeItemListStart}{\begin{itemize}[itemsep=0pt,topsep=1pt,parsep=0pt]}
\newcommand{\resumeItemListEnd}{\end{itemize}\vspace{-5pt}}
"""


def to_latex(r: dict) -> str:
    out = [PREAMBLE, r"\begin{document}", r"\begin{center}",
           r"\textbf{\Huge \scshape " + tex(r["name"]) + r"} \\ \vspace{1pt}", r"\small "]
    contact = []
    for c in r["contact"]:
        if isinstance(c, str):
            contact.append(tex(c))
        else:
            contact.append(r"\href{" + c["url"] + r"}{\underline{" + tex(c["text"]) + "}}")
    out += [" $|$ ".join(contact), r"\end{center}"]

    def bullets(bs):
        if not bs:
            return []
        return [r"\resumeItemListStart"] + [r"\resumeItem{" + tex(b["text"]) + "}" for b in bs] + [r"\resumeItemListEnd"]

    for sec in r["section_order"]:
        if sec == "education" and r.get("education"):
            out += [r"\section{Education}", r"\resumeSubHeadingListStart"]
            for e in r["education"]:
                out.append(r"\resumeSubheading{%s}{%s}{%s}{%s}" % (
                    tex(e["school"]), tex(e.get("location", "")), tex(e["degree"]), tex(e["dates"])))
                out += bullets(e.get("bullets"))
            out.append(r"\resumeSubHeadingListEnd")
        elif sec == "experience" and r.get("experience"):
            title = r.get("experience_title", "Research \\& Work Experience")
            out += [r"\section{%s}" % title, r"\resumeSubHeadingListStart"]
            for e in r["experience"]:
                out.append(r"\resumeSubheading{%s}{%s}{%s}{%s}" % (
                    tex(e["heading"]), tex(e["dates"]), tex(e.get("subheading", "")), tex(e.get("location", ""))))
                out += bullets(e["bullets"])
            out.append(r"\resumeSubHeadingListEnd")
        elif sec == "projects" and r.get("projects"):
            out += [r"\section{Projects}", r"\resumeSubHeadingListStart"]
            for p in r["projects"]:
                out.append(r"\resumeSubheading{%s}{%s}{%s}{}" % (
                    tex(p["name"]), tex(p.get("right", "")), tex(p.get("stack", ""))))
                out += bullets(p["bullets"])
            out.append(r"\resumeSubHeadingListEnd")
        elif sec == "skills" and r.get("skills"):
            out += [r"\section{Technical Skills}",
                    r"\begin{itemize}[leftmargin=0.15in, label={}]\small{\item{"]
            out.append(r" \\ ".join(r"\textbf{%s}{: %s}" % (tex(s["label"]), tex(", ".join(s["items"])))
                                   for s in r["skills"]))
            out += [r"}}\end{itemize}"]
        elif sec == "publications" and r.get("publications"):
            out += [r"\section{Publications}", r"\resumeSubHeadingListStart"]
            for p in r["publications"]:
                out.append(r"\resumeSubheading{%s}{%s}{%s}{}" % (tex(p["title"]), tex(p["dates"]), tex(p["authors"])))
            out.append(r"\resumeSubHeadingListEnd")
    out.append(r"\end{document}")
    return "\n".join(out)


def _latex_engine() -> list[str] | None:
    if shutil.which("pdflatex"):
        return ["pdflatex", "-interaction=nonstopmode", "-halt-on-error"]
    if shutil.which("tectonic"):
        return ["tectonic", "--keep-logs"]
    return None


def render_latex(r: dict, out_pdf: Path) -> Path:
    eng = _latex_engine()
    src = to_latex(r)
    out_pdf.with_suffix(".tex").write_text(src, encoding="utf-8")
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "resume.tex").write_text(src, encoding="utf-8")
        p = subprocess.run(eng + ["resume.tex"], cwd=d, capture_output=True, text=True, timeout=120)
        pdf = Path(d) / "resume.pdf"
        if not pdf.exists():
            tail = (p.stdout or "")[-1500:] + (p.stderr or "")[-500:]
            raise RuntimeError("LaTeX failed:\n" + tail)
        shutil.copy(pdf, out_pdf)
    return out_pdf


# ---------------------------------------------------------------- ReportLab fallback
def render_reportlab(r: dict, out_pdf: Path) -> Path:
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import (HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)
    from xml.sax.saxutils import escape as x

    F, FB, FI = "Times-Roman", "Times-Bold", "Times-Italic"
    name = ParagraphStyle("n", fontName=FB, fontSize=22, alignment=TA_CENTER, leading=24)
    small_c = ParagraphStyle("c", fontName=F, fontSize=9.5, alignment=TA_CENTER, leading=12)
    sec = ParagraphStyle("s", fontName=F, fontSize=12, leading=13, spaceBefore=3)
    body = ParagraphStyle("b", fontName=F, fontSize=9.3, leading=10.6)
    item = ParagraphStyle("i", parent=body, leftIndent=22, bulletIndent=12, bulletFontSize=7)
    W = letter[0] - 1.0 * inch

    def row(left, right, lf=FB, rf=F, size=10):
        t = Table([[Paragraph(f'<font name="{lf}" size="{size}">{x(left)}</font>', body),
                    Paragraph(f'<para align="right"><font name="{rf}" size="{size}">{x(right)}</font></para>', body)]],
                  colWidths=[W * 0.75, W * 0.25])
        t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
        return t

    def rich(t):
        parts = re.split(r"\*\*(.+?)\*\*", t)
        return "".join(f'<font name="{FB}">{x(p)}</font>' if i % 2 else x(p) for i, p in enumerate(parts))

    def bl(bs):
        return [Paragraph(rich(b["text"]), item, bulletText="•") for b in bs]

    def header(t):
        return [Paragraph(t.upper()[0] + t[1:], sec), HRFlowable(width="100%", thickness=0.6, spaceBefore=0, spaceAfter=2)]

    contact = " | ".join(c if isinstance(c, str) else c["text"] for c in r["contact"])
    story = [Paragraph(x(r["name"]), name), Paragraph(x(contact), small_c), Spacer(1, 4)]
    for s in r["section_order"]:
        if s == "education":
            story += header("Education")
            for e in r["education"]:
                story += [row(e["school"], e.get("location", "")), row(e["degree"], e["dates"], FI, FI, 9)]
                story += bl(e.get("bullets") or [])
        elif s == "experience":
            story += header("Research & Work Experience")
            for e in r["experience"]:
                story += [row(e["heading"], e["dates"]), row(e.get("subheading", ""), e.get("location", ""), FI, FI, 9),
                          *bl(e["bullets"]), Spacer(1, 2)]
        elif s == "projects":
            story += header("Projects")
            for p in r["projects"]:
                story += [row(p["name"], p.get("right", "")), row(p.get("stack", ""), "", FI, FI, 9),
                          *bl(p["bullets"]), Spacer(1, 2)]
        elif s == "skills":
            story += header("Technical Skills")
            for sk in r["skills"]:
                story.append(Paragraph(f'<font name="{FB}">{x(sk["label"])}</font>: {x(", ".join(sk["items"]))}', body))
        elif s == "publications" and r.get("publications"):
            story += header("Publications")
            for p in r["publications"]:
                story += [row(p["title"], p["dates"]), row(p["authors"], "", FI, FI, 9)]
    SimpleDocTemplate(str(out_pdf), pagesize=letter, leftMargin=0.5 * inch, rightMargin=0.5 * inch,
                      topMargin=0.4 * inch, bottomMargin=0.4 * inch,
                      title=f"{r['name']} – Resume", author=r["name"]).build(story)
    return out_pdf


def render(r: dict, out_pdf: Path) -> tuple[Path, int, str]:
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    engine = "latex" if _latex_engine() else "reportlab"
    if engine == "latex":
        try:
            render_latex(r, out_pdf)
        except (RuntimeError, subprocess.TimeoutExpired):
            engine = "reportlab"
            render_reportlab(r, out_pdf)
    else:
        render_reportlab(r, out_pdf)
    from pypdf import PdfReader
    pages = len(PdfReader(str(out_pdf)).pages)
    return out_pdf, pages, engine
