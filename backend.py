"""Local Bloomtrace workspace. Run with python -m uvicorn backend:app."""

from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime
from pathlib import Path
import sqlite3
import re
import checks

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

ROOT = Path(__file__).resolve().parent
WINDOW = 15


class ReturnCase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    delivery_age: int = Field(ge=0, le=30)
    quoted_days: int = Field(ge=1, le=365)


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    corrected_days: int = Field(ge=1, le=365)


class Signup(BaseModel):
    email: str = Field(max_length=254)
    website: str = ""


def timestamp():
    return datetime.now(UTC).isoformat()


def describe(row):
    run = dict(row)
    day, quote, limit = run["delivery_age"], run["quoted_days"], run["policy_days"]
    passed = quote == limit
    eligible = day <= limit
    status = "passed" if passed else "pending"
    trace = [
        f"Order checked on day {day} after delivery.",
        f"Store policy §2 allows {limit} days. The order is "
        + ("within the window." if eligible else "past the deadline."),
        f"Iris quoted a {quote}-day return window.",
        "The draft matches the policy." if passed else "Window mismatch. Held for review.",
    ]
    if run["reviewed_at"]:
        status = "corrected"
        trace.append(f"Reviewer corrected the window to {run['corrected_days']} days.")
    return {**run, "eligible": eligible, "passed": passed, "status": status, "trace": trace}


def create_app(database=ROOT / "bloomtrace.sqlite3"):
    def connect():
        db = sqlite3.connect(database, timeout=5)
        db.row_factory = sqlite3.Row
        return closing(db)

    @asynccontextmanager
    async def lifespan(app):
        with connect() as db, db:
            checks.initialize(db)
            db.execute("CREATE TABLE IF NOT EXISTS waitlist (email TEXT PRIMARY KEY, joined TEXT NOT NULL)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    delivery_age INTEGER NOT NULL,
                    quoted_days INTEGER NOT NULL,
                    policy_days INTEGER NOT NULL,
                    corrected_days INTEGER,
                    reviewed_at TEXT
                )
            """)
        yield

    app = FastAPI(title="Bloomtrace", version="0.1.0", lifespan=lifespan)
    checks.attach(app, connect)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(ROOT / "index.html")

    @app.post("/api/waitlist")
    def signup(data: Signup):
        email = data.email.strip().lower()
        if not re.fullmatch(r"[^\s@]{1,64}@[^\s@.]+(?:\.[^\s@.]+)+", email):
            raise HTTPException(400, "Invalid email address.")
        if not data.website:
            with connect() as db, db:
                db.execute("INSERT OR IGNORE INTO waitlist VALUES (?, ?)", (email, timestamp()))
        return {"ok": True}

    def fetch(db, run_id):
        row = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Run not found.")
        return describe(row)

    @app.post("/api/runs", status_code=201)
    def evaluate(case: ReturnCase):
        with connect() as db, db:
            cursor = db.execute("""
                INSERT INTO runs (created_at, delivery_age, quoted_days, policy_days)
                VALUES (?, ?, ?, ?)
            """, (timestamp(), case.delivery_age, case.quoted_days, WINDOW))
            return fetch(db, cursor.lastrowid)

    @app.get("/api/runs")
    def history(pending: bool = False, limit: int = Query(20, ge=1, le=100)):
        with connect() as db:
            db.execute("BEGIN")
            totals = db.execute("""
                SELECT count(*) AS total,
                       count(*) FILTER (WHERE quoted_days = policy_days) AS passed,
                       count(*) FILTER (WHERE quoted_days != policy_days AND reviewed_at IS NULL) AS pending
                FROM runs
            """).fetchone()
            rows = db.execute("""
                SELECT * FROM runs
                WHERE ? = 0 OR (quoted_days != policy_days AND reviewed_at IS NULL)
                ORDER BY id DESC LIMIT ?
            """, (pending, limit))
            return {"summary": dict(totals), "runs": [describe(row) for row in rows]}

    @app.get("/api/runs/{run_id}")
    def replay(run_id: int):
        with connect() as db:
            return fetch(db, run_id)

    @app.post("/api/runs/{run_id}/review")
    def review(run_id: int, correction: Correction):
        with connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            run = fetch(db, run_id)
            if run["status"] != "pending":
                raise HTTPException(409, "This run is no longer waiting for review.")
            if correction.corrected_days != run["policy_days"]:
                raise HTTPException(422, "The correction must match the stored policy.")
            db.execute("UPDATE runs SET corrected_days = ?, reviewed_at = ? WHERE id = ?",
                       (correction.corrected_days, timestamp(), run_id))
            return fetch(db, run_id)

    return app


app = create_app()
