# internship-agent

An MCP server (13 tools) that runs an internship application pipeline for **Summer 2027, 4-month SWE / ML / Data roles** (term, locations and categories are configurable). It finds postings, scores fit, tailors the resume, drafts answers and tracks applications. You click Submit yourself.

```
find_jobs → score_jobs → tailor_resume → get_application_kit → (you submit) → update_application
```

| Tool | What it does |
|---|---|
| `find_jobs` | Pulls new postings from the [SimplifyJobs Summer 2027 list](https://github.com/SimplifyJobs/Summer2027-Internships). It also scans the Greenhouse, Lever and Ashby boards of ~40 companies that have hired interns in Canada before, so it catches postings before they get listed. Filters by location, category, degree level and title. |
| `score_jobs` | Fetches each full job description (Greenhouse, Lever, Ashby and Workday APIs, with HTML as a fallback). Returns a 0–100 fit score with reasons, the skills you match or are missing, and eligibility flags: co-op required, citizenship or clearance, a graduation-year window that excludes 2029, terms of 8+ months, French, or grad-students-only. |
| `add_job` | Tracks a job you found yourself (paste a link or the description) and scores it. |
| `get_master_resume` / `tailor_resume` | Tailors your resume for one job: swaps in the most relevant projects and alternate bullets from your master file, reorders and re-bolds bullets, rewords them to the posting's vocabulary, and surfaces relevant skills. Renders a one-page PDF (Carlito/Calibri, Jake's-template layout). **Any rewrite that adds numbers or tools not already in `resume.yaml` is rejected.** Output goes to `output/<Company>_<Title>/`. |
| `write_cover_letter` | Renders a matching one-page cover letter. Numbers not backed by your resume or the posting are rejected. |
| `get_application_kit` / `save_answers` | Bundles form facts, the job description, the fit analysis and past answers so Claude can draft custom-question answers and prefill the form. |
| `update_application` / `list_applications` / `export_tracker` | SQLite pipeline (applied, OA, interview and so on). Sets a follow-up reminder 14 days after you apply. Exports to CSV. |
| prompt `apply_session` | Starts a full session in one click. |

## Setup (about 5 min)

1. **Install [uv](https://docs.astral.sh/uv/)**. Optionally install **[tectonic](https://tectonic-typesetting.github.io)** or XeLaTeX for exact LaTeX typesetting. Without them, a close ReportLab version is used (with Calibri on Windows, Carlito on Linux). The `.tex` source is always saved too, for Overleaf.
2. **Copy `data/resume.example.yaml` → `data/resume.yaml` and `data/profile.example.yaml` → `data/profile.yaml`**, then put in your real resume and fill the `TODO`s in `data/profile.yaml`: phone, work authorization, co-op enrolment and GPA. Claude won't guess these.
3. **Connect it to Claude**. Local MCP servers run in **Claude Desktop** or **Claude Code**, not in the claude.ai web chat.
   - Claude Desktop: Settings → Developer → Edit Config, then add:
     ```json
     {
       "mcpServers": {
         "internship-agent": {
           "command": "uv",
           "args": ["--directory", "/ABSOLUTE/PATH/TO/internship-agent", "run", "internship-agent"]
         }
       }
     }
     ```
     Restart Claude Desktop.
   - Claude Code: `claude mcp add internship-agent -- uv --directory /ABSOLUTE/PATH/TO/internship-agent run internship-agent`
4. To have forms prefilled, also enable **Claude in Chrome**. Claude fills the fields and stops before Submit.

Then say: *"Run my internship pipeline"*, or pick the `apply_session` prompt.

## Editing

- `data/resume.yaml` is your master resume. Wrap text in `**bold**` to bold it. Put everything true in it: projects you don't usually show (`include: false`), alternate bullets (`bullet_bank`) and extra skills (`skills_bank`). The tailor picks from all of it per job.
- `data/cover_letter_example.md` (optional, gitignored): one of your own letters, used as the voice and structure reference.
- `data/config.yaml` controls term, locations (US is commented out), categories (Quant is commented out), the minimum fit score and extra boards.
- `data/tracker.db` is your pipeline. Run `export_tracker` for a CSV.

## Limits

- It never auto-submits. Workday, account walls and CAPTCHAs make blind submission unreliable, and spray-applying with generic answers hurts more than it helps.
- Some career sites (Eightfold, Oracle, custom pages) render with JavaScript, so their descriptions can't be fetched. In that case Claude reads the page in the browser and calls `set_job_description`.
- Fit scores are keyword-based and transparent on purpose. Treat them as triage, not truth.
