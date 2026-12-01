"""Resume tailoring: apply a per-job plan (select / reorder / rephrase) to the master resume,
and check it for fabrication. Rendering lives in render.py."""
from __future__ import annotations

import copy
import re

from .fit import CONCEPTS, resume_terms, terms_in
from .render import plain, render_letter, render_resume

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
    parts += r.get("skills_bank", []) or []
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
        "bullets_per_entry": r.get("bullets_per_entry"),
        "education": r.get("education"),
        "skills": r.get("skills"),
        "skills_bank (may be added if the job wants them)": r.get("skills_bank", []),
        "experience": entries("experience"),
        "projects": entries("projects"),
        "publications": [{"id": p["id"], "title": p["title"], "include_by_default": p.get("include", True)}
                         for p in r.get("publications", [])],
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
        omitted = [e["id"] for e in master[sec]
                   if e.get("include", True) and e["id"] not in {x["id"] for x in new_entries}]
        added = [e["id"] for e in new_entries if not by_id[e["id"]].get("include", True)]
        if added:
            changes.append(f"{sec}: swapped in {', '.join(added)}")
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
        allowed = {i for s in master["skills"] for i in s["items"]} | set(master.get("skills_bank") or [])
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

    pubs = plan.get("include_publications")
    r["publications"] = [p for p in master.get("publications", []) or []
                         if (p.get("include", True) if pubs is None else pubs)]
    if r["publications"] and "publications" not in r["section_order"]:
        r["section_order"] = r["section_order"] + ["publications"]
    if pubs is not None:
        changes.append("publications " + ("shown" if pubs else "hidden"))

    # house-style checks (warnings, not errors)
    n = master.get("bullets_per_entry")
    if n:
        uneven = [f"{e['id']}={len(e['bullets'])}" for sec in ("experience", "projects")
                  for e in r[sec] if len(e["bullets"]) != n]
        if uneven:
            warnings.append(f"house style is {n} bullets per role/project; these differ: {', '.join(uneven)}")
    so = r["section_order"]
    if "skills" in so and "education" in so and so.index("skills") != so.index("education") + 1:
        warnings.append("house style puts Skills directly below Education")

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




render = render_resume
