"""SQLite tracker: every job seen, its fit score, and where it is in the pipeline."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

STATUSES = [
    "new", "shortlisted", "skipped", "tailored", "applied",
    "oa", "interview", "rejected", "offer", "withdrawn",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id           TEXT PRIMARY KEY,
    source       TEXT,
    company      TEXT,
    title        TEXT,
    url          TEXT,
    locations    TEXT,
    category     TEXT,
    track        TEXT,
    degrees      TEXT,
    date_posted  INTEGER,
    first_seen   INTEGER,
    description  TEXT,
    fit_score    INTEGER,
    fit          TEXT,
    status       TEXT DEFAULT 'new',
    applied_at   INTEGER,
    resume_path  TEXT,
    follow_up    TEXT,
    notes        TEXT DEFAULT '',
    updated_at   INTEGER
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS jobs_company_title ON jobs(company, title);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---- jobs -------------------------------------------------------------
    def upsert(self, jobs: list[dict]) -> set[str]:
        """Insert unseen jobs; returns the ids that were new.

        The same role is often listed by SimplifyJobs *and* found on the ATS board, so a
        (company, title) duplicate of an existing row counts as already seen.
        """
        now = int(time.time())
        new: set[str] = set()
        for j in jobs:
            if self.db.execute("SELECT 1 FROM jobs WHERE id=?", (j["id"],)).fetchone():
                continue
            dup = self.db.execute(
                "SELECT 1 FROM jobs WHERE lower(company)=lower(?) AND lower(title)=lower(?)",
                (j["company"], j["title"]),
            ).fetchone()
            if dup:
                continue
            self.db.execute(
                """INSERT INTO jobs (id, source, company, title, url, locations, category, track,
                   degrees, date_posted, first_seen, description, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (j["id"], j["source"], j["company"], j["title"], j["url"],
                 json.dumps(j.get("locations", [])), j.get("category"), j.get("track"),
                 json.dumps(j.get("degrees", [])), j.get("date_posted"), now,
                 j.get("description"), now),
            )
            new.add(j["id"])
        self.db.commit()
        return new

    def get(self, job_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return _row(row) if row else None

    def find(self, query: str) -> list[dict]:
        q = f"%{query.lower()}%"
        rows = self.db.execute(
            "SELECT * FROM jobs WHERE lower(company) LIKE ? OR lower(title) LIKE ? OR id=? "
            "ORDER BY date_posted DESC LIMIT 20", (q, q, query)).fetchall()
        return [_row(r) for r in rows]

    def set_description(self, job_id: str, text: str) -> None:
        self.db.execute("UPDATE jobs SET description=?, updated_at=? WHERE id=?",
                        (text, int(time.time()), job_id))
        self.db.commit()

    def set_fit(self, job_id: str, score: int, fit: dict) -> None:
        self.db.execute("UPDATE jobs SET fit_score=?, fit=?, updated_at=? WHERE id=?",
                        (score, json.dumps(fit), int(time.time()), job_id))
        self.db.commit()

    def update(self, job_id: str, **fields) -> dict:
        if "status" in fields and fields["status"] not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        if fields.get("status") == "applied" and "applied_at" not in fields:
            fields["applied_at"] = int(time.time())
        if "notes" in fields and fields["notes"]:
            old = (self.get(job_id) or {}).get("notes") or ""
            stamp = time.strftime("%Y-%m-%d")
            fields["notes"] = (old + f"\n[{stamp}] " + fields["notes"]).strip()
        fields["updated_at"] = int(time.time())
        cols = ", ".join(f"{k}=?" for k in fields)
        cur = self.db.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))
        self.db.commit()
        if cur.rowcount == 0:
            raise KeyError(f"no job with id {job_id}")
        return self.get(job_id)

    def by_status(self, statuses: list[str] | None, limit: int = 200) -> list[dict]:
        if statuses:
            marks = ",".join("?" * len(statuses))
            rows = self.db.execute(
                f"SELECT * FROM jobs WHERE status IN ({marks}) ORDER BY updated_at DESC LIMIT ?",
                (*statuses, limit)).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM jobs WHERE status != 'new' ORDER BY updated_at DESC LIMIT ?",
                (limit,)).fetchall()
        return [_row(r) for r in rows]

    def counts(self) -> dict:
        return {r[0]: r[1] for r in
                self.db.execute("SELECT status, count(*) FROM jobs GROUP BY status")}

    def unscored_or_new(self, ids: set[str]) -> list[dict]:
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        return [_row(r) for r in self.db.execute(
            f"SELECT * FROM jobs WHERE id IN ({marks})", tuple(ids))]

    def open_new(self, limit: int = 500) -> list[dict]:
        return [_row(r) for r in self.db.execute(
            "SELECT * FROM jobs WHERE status='new' ORDER BY date_posted DESC LIMIT ?", (limit,))]


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in ("locations", "degrees", "fit"):
        if d.get(k):
            d[k] = json.loads(d[k])
    return d
