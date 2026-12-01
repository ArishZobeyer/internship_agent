"""PDF rendering for the resume and cover letter, matching Arish's current house style:
Jake's-template layout in Carlito/Calibri, Skills under Education, bold project stack on the right,
and a matching cover letter. XeLaTeX (tectonic or xelatex) when available, else ReportLab.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

# ================================================================ shared
def plain(s: str) -> str:
    return re.sub(r"\*\*|(?<!\*)\*(?!\*)", "", s or "")


def latex_engine() -> list[str] | None:
    if shutil.which("tectonic"):
        return ["tectonic", "--keep-logs", "--chatter", "minimal"]
    if shutil.which("xelatex"):
        return ["xelatex", "-interaction=nonstopmode", "-halt-on-error"]
    return None


_TEX_SPECIAL = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
                "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
                "±": r"$\pm$"}
_TEX_RX = re.compile("|".join(re.escape(k) for k in _TEX_SPECIAL))


def _esc(s: str) -> str:
    return _TEX_RX.sub(lambda m: _TEX_SPECIAL[m.group()], s or "")


_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


def tex(s: str) -> str:
    """Escape for XeLaTeX. **bold**, *italic*, [text](url). Unicode passes through."""
    parts = _LINK.split(s or "")
    if len(parts) > 1:
        out = []
        for i in range(0, len(parts), 3):
            out.append(_tex_inline(parts[i]))
            if i + 2 < len(parts):
                out.append(r"\href{" + parts[i + 2].replace("%", r"\%").replace("#", r"\#") +
                           r"}{\underline{" + _esc(parts[i + 1]) + "}}")
        return "".join(out)
    return _tex_inline(s)


def _tex_inline(s: str) -> str:
    out = []
    for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", s or "")):
        if i % 2:
            out.append(r"\textbf{" + _esc(part) + "}")
        else:
            sub = re.split(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", part)
            out.append("".join(r"\textit{" + _esc(p) + "}" if j % 2 else _esc(p) for j, p in enumerate(sub)))
    return "".join(out)


FONT_SETUP = r"""\usepackage{fontspec}
\defaultfontfeatures{Ligatures=TeX}
\IfFontExistsTF{Carlito}{\setmainfont{Carlito}}{%
  \IfFontExistsTF{Carlito-Regular.ttf}{\setmainfont{Carlito}[Extension=.ttf,UprightFont=*-Regular,%
    BoldFont=*-Bold,ItalicFont=*-Italic,BoldItalicFont=*-BoldItalic]}{%
    \IfFontExistsTF{Calibri}{\setmainfont{Calibri}}{}}}
"""


def _header_tex(r: dict, contact_size: str) -> list[str]:
    contact = []
    for c in r["contact"]:
        if isinstance(c, str):
            contact.append(_esc(c))
        else:
            contact.append(r"\href{" + c["url"] + r"}{\underline{" + _esc(c["text"]) + "}}")
    return [r"\begin{center}",
            r"{\huge\bfseries " + _esc(r["name"]) + r"} \\ \vspace{2pt}",
            contact_size + " " + r" $|$ ".join(contact),
            r"\end{center}"]


def _compile(src: str, out_pdf: Path) -> None:
    eng = latex_engine()
    out_pdf.with_suffix(".tex").write_text(src, encoding="utf-8")
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "doc.tex").write_text(src, encoding="utf-8")
        p = subprocess.run(eng + ["doc.tex"], cwd=d, capture_output=True, text=True, timeout=180)
        pdf = Path(d) / "doc.pdf"
        if not pdf.exists():
            log = (Path(d) / "doc.log").read_text(errors="replace") if (Path(d) / "doc.log").exists() else ""
            raise RuntimeError("LaTeX failed:\n" + (p.stdout or "")[-800:] + (p.stderr or "")[-800:] + log[-800:])
        shutil.copy(pdf, out_pdf)


def _pages(pdf: Path) -> int:
    from pypdf import PdfReader
    return len(PdfReader(str(pdf)).pages)


# ================================================================ resume — LaTeX
RESUME_PREAMBLE = r"""\documentclass[letterpaper,10pt]{article}
\usepackage[empty]{fullpage}
\usepackage{titlesec}
\usepackage[usenames,dvipsnames]{color}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\usepackage{fancyhdr}
\usepackage{tabularx}
""" + FONT_SETUP + r"""
\pagestyle{fancy}\fancyhf{}\fancyfoot{}
\renewcommand{\headrulewidth}{0pt}\renewcommand{\footrulewidth}{0pt}
\addtolength{\oddsidemargin}{-0.5in}\addtolength{\evensidemargin}{-0.5in}
\addtolength{\textwidth}{1in}\addtolength{\topmargin}{-.5in}\addtolength{\textheight}{1.1in}
\urlstyle{same}\raggedbottom\raggedright\setlength{\tabcolsep}{0in}
\titleformat{\section}{\vspace{-4pt}\raggedright\large}{}{0em}{}[\color{black}\titlerule\vspace{-5pt}]
\titlespacing*{\section}{0pt}{9pt}{5pt}
\newcommand{\resumeItem}[1]{\item\small{#1}}
\newcommand{\resumeSubheading}[4]{\item
  \begin{tabular*}{\textwidth}[t]{l@{\extracolsep{\fill}}r}
    \textbf{#1} & #2 \\ \textit{\small #3} & \textit{\small #4} \\
  \end{tabular*}\vspace{-2pt}}
\newcommand{\resumeProjectHeading}[2]{\item
  \begin{tabular*}{\textwidth}[t]{l@{\extracolsep{\fill}}r}
    \textbf{#1} & \textbf{\small #2} \\
  \end{tabular*}\vspace{-2pt}}
\newcommand{\resumeSubHeadingListStart}{\begin{itemize}[leftmargin=0.15in, label={}, itemsep=0pt, topsep=0pt, parsep=0pt, partopsep=0pt]}
\newcommand{\resumeSubHeadingListEnd}{\end{itemize}\vspace{7pt}}
\newcommand{\resumeItemListStart}{\begin{itemize}[leftmargin=0.19in, itemsep=0pt, topsep=0pt, parsep=0pt, label=\textbullet]}
\newcommand{\resumeItemListEnd}{\end{itemize}\vspace{-6pt}}
"""


def resume_latex(r: dict) -> str:
    out = [RESUME_PREAMBLE, r"\begin{document}"] + _header_tex(r, r"\small")

    def bullets(bs):
        if not bs:
            return []
        return [r"\resumeItemListStart"] + [r"\resumeItem{" + tex(b["text"]) + "}" for b in bs] + [r"\resumeItemListEnd"]

    for sec in r["section_order"]:
        if sec == "education" and r.get("education"):
            out += [r"\section{Education}", r"\resumeSubHeadingListStart"]
            for e in r["education"]:
                out.append(r"\resumeSubheading{%s}{%s}{%s}{%s}" % (
                    _esc(e["school"]), _esc(e.get("dates", "")), _esc(e["degree"]), _esc(e.get("location", ""))))
                out += bullets(e.get("bullets"))
            out.append(r"\resumeSubHeadingListEnd")
        elif sec == "skills" and r.get("skills"):
            out += [r"\section{Technical Skills}",
                    r"\vspace{3pt}\begin{itemize}[leftmargin=0.15in, label={}, topsep=0pt, partopsep=0pt]\small{\item{"]
            out.append(r" \\ ".join(r"\textbf{%s}: %s" % (_esc(s["label"]), _esc(", ".join(s["items"])))
                                   for s in r["skills"]))
            out += [r"}}\end{itemize}"]
        elif sec == "experience" and r.get("experience"):
            out += [r"\section{Experience}", r"\resumeSubHeadingListStart"]
            for e in r["experience"]:
                out.append(r"\resumeSubheading{%s}{%s}{%s}{%s}" % (
                    _esc(e["heading"]), _esc(e["dates"]), _esc(e.get("subheading", "")), _esc(e.get("location", ""))))
                out += bullets(e["bullets"])
            out.append(r"\resumeSubHeadingListEnd")
        elif sec == "projects" and r.get("projects"):
            out += [r"\section{Projects}", r"\resumeSubHeadingListStart"]
            for p in r["projects"]:
                out.append(r"\resumeProjectHeading{%s}{%s}" % (_esc(p["name"]), _esc(p.get("stack", ""))))
                out += bullets(p["bullets"])
            out.append(r"\resumeSubHeadingListEnd")
        elif sec == "publications" and r.get("publications"):
            out += [r"\section{Publications}", r"\resumeSubHeadingListStart"]
            for p in r["publications"]:
                out.append(r"\resumeSubheading{%s}{%s}{%s}{}" % (_esc(p["title"]), _esc(p["dates"]), _esc(p["authors"])))
            out.append(r"\resumeSubHeadingListEnd")
    out.append(r"\end{document}")
    return "\n".join(out)


# ================================================================ ReportLab fallback
_FONT_CANDIDATES = [
    # (regular, bold, italic, bold-italic)
    [os.path.expandvars(r"%WINDIR%\Fonts\calibri.ttf"), os.path.expandvars(r"%WINDIR%\Fonts\calibrib.ttf"),
     os.path.expandvars(r"%WINDIR%\Fonts\calibrii.ttf"), os.path.expandvars(r"%WINDIR%\Fonts\calibriz.ttf")],
    [r"C:\Windows\Fonts\calibri.ttf", r"C:\Windows\Fonts\calibrib.ttf",
     r"C:\Windows\Fonts\calibrii.ttf", r"C:\Windows\Fonts\calibriz.ttf"],
    ["/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf", "/usr/share/fonts/truetype/crosextra/Carlito-Bold.ttf",
     "/usr/share/fonts/truetype/crosextra/Carlito-Italic.ttf", "/usr/share/fonts/truetype/crosextra/Carlito-BoldItalic.ttf"],
    ["/Library/Fonts/Microsoft/Calibri.ttf", "/Library/Fonts/Microsoft/Calibri Bold.ttf",
     "/Library/Fonts/Microsoft/Calibri Italic.ttf", "/Library/Fonts/Microsoft/Calibri Bold Italic.ttf"],
]


def _rl_fonts() -> tuple[str, str, str]:
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for paths in _FONT_CANDIDATES:
        if all(Path(p).exists() for p in paths):
            names = ["HS", "HS-Bold", "HS-Italic", "HS-BoldItalic"]
            for n, p in zip(names, paths):
                if n not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont(n, p))
            addMapping("HS", 0, 0, "HS"); addMapping("HS", 1, 0, "HS-Bold")
            addMapping("HS", 0, 1, "HS-Italic"); addMapping("HS", 1, 1, "HS-BoldItalic")
            return "HS", "HS-Bold", "HS-Italic"
    return "Helvetica", "Helvetica-Bold", "Helvetica-Oblique"


def _rl_rich(t: str) -> str:
    from xml.sax.saxutils import escape as x
    parts = _LINK.split(t or "")
    if len(parts) > 1:
        out = []
        for i in range(0, len(parts), 3):
            out.append(_rl_inline(parts[i]))
            if i + 2 < len(parts):
                out.append(f'<a href="{x(parts[i + 2])}"><u>{x(parts[i + 1])}</u></a>')
        return "".join(out)
    return _rl_inline(t)


def _rl_inline(t: str) -> str:
    from xml.sax.saxutils import escape as x
    out = []
    for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", t or "")):
        if i % 2:
            out.append(f"<b>{x(part)}</b>")
        else:
            sub = re.split(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", part)
            out.append("".join(f"<i>{x(p)}</i>" if j % 2 else x(p) for j, p in enumerate(sub)))
    return "".join(out)


def _rl_header(r: dict, F: str, FB: str, contact_size: float):
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph
    from xml.sax.saxutils import escape as x
    name = ParagraphStyle("n", fontName=FB, fontSize=20.7, alignment=TA_CENTER, leading=23)
    small_c = ParagraphStyle("c", fontName=F, fontSize=contact_size, alignment=TA_CENTER, leading=contact_size + 2)
    parts = []
    for c in r["contact"]:
        if isinstance(c, str):
            parts.append(x(c))
        else:
            parts.append(f'<a href="{x(c["url"])}"><u>{x(c["text"])}</u></a>')
    return [Paragraph(x(r["name"]), name), Paragraph(" | ".join(parts), small_c)]


def resume_reportlab(r: dict, out_pdf: Path) -> None:
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape as x

    F, FB, FI = _rl_fonts()
    sec = ParagraphStyle("s", fontName=F, fontSize=12, leading=13, spaceBefore=4)
    body = ParagraphStyle("b", fontName=F, fontSize=9, leading=10.5)
    item = ParagraphStyle("i", parent=body, leftIndent=17, bulletIndent=7, bulletFontSize=8)
    W = letter[0] - 1.0 * inch

    from reportlab.pdfbase.pdfmetrics import stringWidth

    def row(left, right, lf, rf, size):
        rw = min(W * 0.55, stringWidth(right or "", rf, size) + 4) if right else 1
        t = Table([[Paragraph(f'<font name="{lf}" size="{size}">{x(left)}</font>', body),
                    Paragraph(f'<para align="right"><font name="{rf}" size="{size}">{x(right)}</font></para>', body)]],
                  colWidths=[W - 7 - rw, rw])
        t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0.5)]))
        t.hAlign = "RIGHT"
        return t

    def bl(bs):
        return [Paragraph(_rl_rich(b["text"]), item, bulletText="•") for b in bs or []]

    def header(t):
        return [Paragraph(x(t), sec), HRFlowable(width="100%", thickness=0.5, spaceBefore=0, spaceAfter=3)]

    story = _rl_header(r, F, FB, 9) + [Spacer(1, 2)]
    for s in r["section_order"]:
        if s == "education":
            story += header("Education")
            for e in r["education"]:
                story += [row(e["school"], e.get("dates", ""), FB, F, 10),
                          row(e["degree"], e.get("location", ""), FI, FI, 9), *bl(e.get("bullets"))]
        elif s == "skills":
            story += header("Technical Skills")
            for sk in r["skills"]:
                story.append(Paragraph(f'<b>{x(sk["label"])}</b>: {x(", ".join(sk["items"]))}',
                                       ParagraphStyle("k", parent=body, leftIndent=7)))
        elif s == "experience":
            story += header("Experience")
            for e in r["experience"]:
                story += [row(e["heading"], e["dates"], FB, F, 10),
                          row(e.get("subheading", ""), e.get("location", ""), FI, FI, 9), *bl(e["bullets"]), Spacer(1, 3)]
        elif s == "projects":
            story += header("Projects")
            for p in r["projects"]:
                story += [row(p["name"], p.get("stack", ""), FB, FB, 10), *bl(p["bullets"]), Spacer(1, 3)]
        elif s == "publications" and r.get("publications"):
            story += header("Publications")
            for p in r["publications"]:
                story += [row(p["title"], p["dates"], FB, F, 10), row(p["authors"], "", FI, FI, 9)]
    SimpleDocTemplate(str(out_pdf), pagesize=letter, leftMargin=0.5 * inch, rightMargin=0.5 * inch,
                      topMargin=0.45 * inch, bottomMargin=0.35 * inch,
                      title=f"{r['name']} – Resume", author=r["name"]).build(story)


def render_resume(r: dict, out_pdf: Path) -> tuple[Path, int, str]:
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    engine = "latex"
    if latex_engine():
        try:
            _compile(resume_latex(r), out_pdf)
        except (RuntimeError, subprocess.TimeoutExpired):
            engine = "reportlab (LaTeX failed)"
            resume_reportlab(r, out_pdf)
    else:
        engine = "reportlab"
        out_pdf.with_suffix(".tex").write_text(resume_latex(r), encoding="utf-8")   # for Overleaf
        resume_reportlab(r, out_pdf)
    return out_pdf, _pages(out_pdf), engine


# ================================================================ cover letter
LETTER_PREAMBLE = r"""\documentclass[letterpaper,11pt]{article}
\usepackage[margin=0.75in,top=0.6in]{geometry}
\usepackage[hidelinks]{hyperref}
""" + FONT_SETUP + r"""
\pagestyle{empty}
\setlength{\parindent}{0pt}
\setlength{\parskip}{8pt}
\urlstyle{same}
"""


def letter_latex(r: dict, L: dict) -> str:
    out = [LETTER_PREAMBLE, r"\begin{document}"] + _header_tex(r, r"\small")
    out += [r"\vspace{6pt}\hrule\vspace{10pt}", ""]
    out.append(_esc(L["date"]))
    out.append(r" \\ ".join(_esc(x) for x in L.get("recipient", [])) or "")
    if L.get("re"):
        out.append(r"\textbf{Re: " + _esc(L["re"]) + "}")
    out.append(_esc(L.get("salutation", "Dear Hiring Team,")))
    for p in L["paragraphs"]:
        if p.startswith("## "):
            out.append(r"\textbf{" + tex(p[3:]) + "}")
        else:
            out.append(tex(p))
    out.append(_esc(L.get("closing", "Sincerely,")) + r" \\ " + _esc(r["name"]))
    out.append(r"\end{document}")
    return "\n\n".join(out)


def letter_reportlab(r: dict, L: dict, out_pdf: Path) -> None:
    from reportlab.lib.enums import TA_JUSTIFY
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer
    from xml.sax.saxutils import escape as x

    F, FB, FI = _rl_fonts()
    body = ParagraphStyle("b", fontName=F, fontSize=10.9, leading=13.5, spaceAfter=8)
    just = ParagraphStyle("j", parent=body, alignment=TA_JUSTIFY)
    story = _rl_header(r, F, FB, 10) + [Spacer(1, 8), HRFlowable(width="100%", thickness=0.6), Spacer(1, 10)]
    story.append(Paragraph(x(L["date"]), body))
    if L.get("recipient"):
        story.append(Paragraph("<br/>".join(x(v) for v in L["recipient"]), body))
    if L.get("re"):
        story.append(Paragraph(f"<b>Re: {x(L['re'])}</b>", body))
    story.append(Paragraph(x(L.get("salutation", "Dear Hiring Team,")), body))
    for p in L["paragraphs"]:
        story.append(Paragraph(f"<b>{_rl_rich(p[3:])}</b>", body) if p.startswith("## ")
                     else Paragraph(_rl_rich(p), just))
    story.append(Paragraph(x(L.get("closing", "Sincerely,")) + "<br/>" + x(r["name"]), body))
    SimpleDocTemplate(str(out_pdf), pagesize=letter, leftMargin=0.75 * inch, rightMargin=0.75 * inch,
                      topMargin=0.6 * inch, bottomMargin=0.75 * inch,
                      title=f"{r['name']} – Cover Letter", author=r["name"]).build(story)


def render_letter(r: dict, L: dict, out_pdf: Path) -> tuple[Path, int, str]:
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    engine = "latex"
    if latex_engine():
        try:
            _compile(letter_latex(r, L), out_pdf)
        except (RuntimeError, subprocess.TimeoutExpired):
            engine = "reportlab (LaTeX failed)"
            letter_reportlab(r, L, out_pdf)
    else:
        engine = "reportlab"
        letter_reportlab(r, L, out_pdf)
    return out_pdf, _pages(out_pdf), engine
