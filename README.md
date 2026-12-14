# Bloomtrace

[Public demo and waitlist](https://bloomtrace-two.vercel.app) · [Join the waitlist](https://bloomtrace-two.vercel.app/#cta)

Bloomtrace checks customer support promises against return windows. The public demo uses synthetic Neem & Thread records. The local application adds CSV imports, saved audits and human review.

## Public release

Install the Python dependencies below, then run `python build_public.py` from the repository root to generate `site/public`. Run `vercel deploy --prod` from `site` after linking the project and connecting a private Vercel Blob store with BLOB_READ_WRITE_TOKEN. Deploy only the site directory. The generated files are intentionally ignored by Git. Rebuild and redeploy after changes.

Production email signups are private JSON objects under `waitlist/` in Vercel Blob, one per normalized email address. View them in the project's Storage tab. No emails are sent automatically. Local FastAPI signups stay in a separate SQLite table. Never commit the database or environment files.

## Local development

Run the local app from this folder with Python 3.14.

```powershell
python -m pip install -r requirements.txt
python -m uvicorn backend:app --host 127.0.0.1 --port 8765
```

Visit [the Decision Garden](http://127.0.0.1:8765/#garden) or [the interactive API docs](http://127.0.0.1:8765/docs). Opening index.html directly keeps the standalone preview without storage.

1. Choose a delivery age and the window Iris quoted. Select **Save run**.
2. Inspect the stored steps in **Run history**. The list shows the latest 20 matching runs. Counts cover all saved runs.
3. Select **Awaiting review only** to find mismatches. Correct the quote to 15 days to record a review. The original result stays unchanged.

The local API checks structured inputs against a 15-day return policy. Day 15 is eligible. A correct quote can still apply to an ineligible return. The replay describes the rule evaluation and does not record live model calls. The other landing-page examples use sample data.

## Return-window audits

Open [the three checks](http://127.0.0.1:8765/#problems). Enter the store's confirmed return window in calendar days from delivery and save it. Each change creates a new revision. The Decision Garden remains a separate 15-day practice scenario.

- **Before launch** accepts a UTF-8 CSV with exactly the headers `delivery_age,decision`. Each row contains a nonnegative integer age and your bot's recorded `accept` or `decline` decision. Day zero is delivery day. Only include ordinary orders under one rule. The alternate Garden source audits original quotes, not live bot responses.
- **Store policy** compares English text from the written policy and FAQ. Paste just the return clauses. This is a numeric day-count check, not a semantic interpretation of exemptions, dates or eligibility. Review unclear results manually.
- **App sync** accepts `campaign_id,return_days` with unique IDs and integer day counts. Use IDs starting with a letter or digit, followed by letters, digits, dots, underscores or hyphens (64 characters maximum). Include only campaigns subject to this rule. Download the corrected CSV, review it, then import it into your campaign tool. Recheck a fresh export to confirm. No external system is updated automatically.

Use up to 1,000 rows per import and files up to 100 KB. Reports contain the observed values and expected results. The latest report per check is shown for the active revision. Old reports remain available via `/api/checks/{id}/csv`. Corrected campaign exports require the current revision. Raw documents are not persisted.

This is a single-user development server without accounts. Keep it on loopback and use anonymized data without personal details or credentials. SQLite writes to bloomtrace.sqlite3 beside backend.py, which may be synced by OneDrive. Stop the server with Ctrl+C in the terminal where you started it.

Run the tests with `python -m pytest -q test_backend.py`. They use separate temporary databases.
