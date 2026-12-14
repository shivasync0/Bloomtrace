"""Local return-window audits. Raw policy documents and conversation text are not stored."""
import csv
import io
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Rule(Input):
    days: int = Field(ge=1, le=365)
    revision: int = Field(ge=0)


class Source(Input):
    revision: int = Field(ge=1)
    text: str = Field(max_length=100_000)


class Documents(Source):
    faq: str = Field(max_length=100_000)


class Batch(Source):
    source: Literal["csv", "garden"]


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS store_rules (
            revision INTEGER PRIMARY KEY, days INTEGER NOT NULL, created TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS audits (
            id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, kind TEXT NOT NULL,
            created TEXT NOT NULL, details TEXT NOT NULL
        );
    """)


def now():
    return datetime.now(UTC).isoformat()


def current(db):
    row = db.execute("SELECT * FROM store_rules ORDER BY revision DESC LIMIT 1").fetchone()
    return dict(row) if row else {"days": None, "revision": 0}


def check_revision(db, revision):
    rule = current(db)
    if revision != rule["revision"]:
        raise HTTPException(409, "The store rule changed. Reload and check the current window.")
    return rule["days"]


def records(text, fields):
    reader = csv.DictReader(io.StringIO(text.strip().lstrip("\ufeff")), strict=True)
    try:
        if sorted(reader.fieldnames or []) != sorted(fields):
            raise HTTPException(422, "Expected CSV headers: " + ",".join(fields))
        for number, row in enumerate(reader, 1):
            if number > 1000 or None in row or not all(v and v.strip() for v in row.values()):
                raise HTTPException(422, f"Check record {number}. Use complete rows, maximum 1,000.")
            yield number, {k: v.strip() for k, v in row.items()}
    except csv.Error as exc:
        raise HTTPException(422, "Invalid CSV quoting or field length.") from exc


def integer(value, number, low, high):
    if not re.fullmatch(r"[0-9]{1,5}", value) or not low <= int(value) <= high:
        raise HTTPException(422, f"Record {number} needs a whole day count from {low} to {high}.")
    return int(value)


def result(label, actual, expected, status=None):
    return {"label": label, "actual": actual, "expected": expected,
            "status": status or ("match" if actual == expected else "conflict")}


def document(label, text, days):
    # Keep multiple windows, exclusions and unclear wording out of the pass count.
    candidates = set()
    for sentence in re.split(r"[.!?;\n]+", text.lower()):
        if not re.search(r"\breturn(?:s|ed|ing)?\b", sentence):
            continue
        if re.search(r"\b(no returns|non.returnable|except|business|working|weeks?|months?|not|cannot|purchase|shipment)\b|\d\s*[-–]\s*\d", sentence):
            return result(label, "Check conditions", days, "review")
        candidates.update(int(n) for n in re.findall(r"\b([0-9]{1,4})[ -]*(?:calendar )?days?\b", sentence))
    if len(candidates) != 1:
        return result(label, "Multiple windows" if candidates else "No clear window", days, "review")
    return result(label, candidates.pop(), days)


def decision_rows(text, days):
    rows = []
    for number, row in records(text, ["delivery_age", "decision"]):
        age = integer(row["delivery_age"], number, 0, 36500)
        actual = row["decision"].lower()
        if actual not in ("accept", "decline"):
            raise HTTPException(422, f"Record {number} needs accept or decline.")
        rows.append(result(f"#{number} · Day {age}", actual, "accept" if age <= days else "decline"))
    return rows


def campaign_rows(text, days):
    rows, ids = [], set()
    for number, row in records(text, ["campaign_id", "return_days"]):
        key = row["campaign_id"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", key) or key in ids:
            raise HTTPException(422, f"Use a unique alphanumeric campaign ID at record {number}.")
        ids.add(key)
        rows.append(result(key, integer(row["return_days"], number, 1, 365), days))
    return rows


SampleKind = Literal["batch", "policy", "campaign"]


def sample_data(kind: SampleKind):
    def read(name):
        try:
            return (Path(__file__).parent / "Bloomtrace-Test-Pack" / name).read_text(encoding="utf8")
        except OSError as exc:
            raise HTTPException(503, "Sample files unavailable. Restore Bloomtrace-Test-Pack.") from exc

    days = 15
    if kind == "batch":
        inputs = {"Bot decisions": read("01-bot-before.csv")}
        rows = decision_rows(inputs["Bot decisions"], days)
    elif kind == "policy":
        inputs = {"Policy": read("02-store-policy.txt"), "FAQ": read("02-faq-old.txt")}
        rows = [document(label, text, days) for label, text in inputs.items()]
    else:
        inputs = {"Campaigns": read("03-campaigns.csv")}
        rows = campaign_rows(inputs["Campaigns"], days)
    return {"kind": kind, "sample": True, "days": days, "inputs": inputs, "rows": rows}


def export_csv(rows, corrected, identifier):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    if corrected:
        writer.writerow(["campaign_id", "return_days"])
        writer.writerows((r["label"], r["expected"]) for r in rows)
    else:
        writer.writerow(["record", "actual", "expected", "status"])
        writer.writerows((r["label"], r["actual"], r["expected"], r["status"]) for r in rows)
    name = "campaign" if corrected else "audit"
    return Response(buffer.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}-{identifier}.csv"'})


def attach(app, connect):
    @app.get("/api/checks/samples/{kind}")
    def sample(kind: SampleKind):
        return sample_data(kind)

    @app.get("/api/checks/samples/{kind}/csv")
    def sample_csv(kind: SampleKind, corrected: bool = False):
        if corrected and kind != "campaign":
            raise HTTPException(422, "Select a campaign audit.")
        return export_csv(sample_data(kind)["rows"], corrected, f"sample-{kind}")

    def save(db, kind, revision, rows):
        if not rows:
            raise HTTPException(422, "No records found. Import rows or save a Decision Garden run first.")
        created = now()
        audit_id = db.execute("INSERT INTO audits(revision,kind,created,details) VALUES(?,?,?,?)",
                              (revision, kind, created, json.dumps(rows))).lastrowid
        return {"id": audit_id, "revision": revision, "kind": kind, "created": created, "rows": rows}

    @app.get("/api/checks")
    def state():
        with connect() as db:
            db.execute("BEGIN")
            rule = current(db)
            audits = db.execute("""SELECT * FROM audits WHERE id IN
                (SELECT max(id) FROM audits WHERE revision=? GROUP BY kind)""", (rule["revision"],))
            return {"rule": rule, "latest": [
                {"id": r["id"], "kind": r["kind"], "created": r["created"],
                 "revision": r["revision"], "rows": json.loads(r["details"])} for r in audits]}

    @app.post("/api/checks/rule")
    def set_rule(rule: Rule):
        with connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            if check_revision(db, rule.revision) != rule.days:
                db.execute("INSERT INTO store_rules(days, created) VALUES (?,?)", (rule.days, now()))
            return current(db)

    @app.post("/api/checks/batch")
    def batch(data: Batch):
        with connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            days = check_revision(db, data.revision)
            rows = []
            if data.source == "garden":
                for run in db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1000"):
                    rows.append(result(f"Garden #{run['id']} · quoted days", run["quoted_days"], days))
            else:
                rows = decision_rows(data.text, days)
            return save(db, "batch", data.revision, rows)

    @app.post("/api/checks/policy")
    def policy(data: Documents):
        if not data.text.strip() or not data.faq.strip():
            raise HTTPException(422, "Enter both the written policy and FAQ.")
        with connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            days = check_revision(db, data.revision)
            return save(db, "policy", data.revision, [
                document("Policy", data.text, days), document("FAQ", data.faq, days)])

    @app.post("/api/checks/campaign")
    def campaign(data: Source):
        with connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            days = check_revision(db, data.revision)
            return save(db, "campaign", data.revision, campaign_rows(data.text, days))

    @app.get("/api/checks/{audit_id}/csv")
    def download(audit_id: int, corrected: bool = False):
        with connect() as db:
            db.execute("BEGIN")
            audit = db.execute("SELECT * FROM audits WHERE id=?", (audit_id,)).fetchone()
            if not audit:
                raise HTTPException(404, "Audit not found.")
            rows = json.loads(audit["details"])
            if corrected:
                if audit["kind"] != "campaign":
                    raise HTTPException(422, "Select a campaign audit.")
                check_revision(db, audit["revision"])
            return export_csv(rows, corrected, audit_id)
