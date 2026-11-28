# PEP Brands – Purchase Order Tool

**Admission number:** 22JE1106 · **Name:** Yash Wardhan Singh Thakur

This internal web app replaces the inbox-and-spreadsheet PO process. A creator uploads a PO PDF, and the app reads it, checks the numbers and blocks duplicates. A different person then approves or rejects it. The server enforces every rule, every action is recorded, and the original PDF is kept in private storage.

| | |
|---|---|
| **Live URL** | https://pep-po-tool.onrender.com (free tier: the first request after an idle spell can take 30–60 s) |
| **Health check** | https://pep-po-tool.onrender.com/health shows database, storage and OCR status |
| **API docs** | https://pep-po-tool.onrender.com/api/docs |

**Test logins.** All four use the password `PepDemo@2026`.

| User | Role | Purpose |
|---|---|---|
| `creator1` | Creator | Raises POs |
| `creator2` | Creator | Shows that creators can't see each other's POs |
| `approver1` | Approver | Approves or rejects POs |
| `lead1` | Creator + Approver | Shows that nobody can approve their own PO |

## What works

| Part | Status |
|---|---|
| **Core A**: login, roles, approval workflow, action history | ✅ Every rule is enforced on the server (tests in `tests/test_api_rules.py`) |
| **Core B**: public URL, hosted DB, object storage, `/health`, errors and logs, secrets | ✅ |
| **Part 1 L1**: digital PDF → header, total, all checks, editable review form, extraction method saved and shown | ✅ |
| **Part 1 L2**: line items in an editable table (wrapped descriptions are joined back together) | ✅ |
| **Optional OCR challenge** | ✅ Live on the site: sample 4 is read with Tesseract |

No sample data is preloaded. The database starts with only the four users. To try the app, upload the sample PDFs from `tests/fixtures/`:

| File | What you should see |
|---|---|
| `sample_1_digital.pdf` | PO-2026-001: header filled in, all 5 lines, totals match, "All checks pass" |
| `sample_2_mismatch.pdf` | PO total highlighted: "Line items add up to ₹1,24,500.00, but the PO total says ₹1,42,500.00" |
| `sample_3_resent.pdf` | "PO number PO-2026-001 already exists" (once sample 1 is saved); saving is refused |
| `sample_4_garbled.pdf` | Garbled text layer detected, read with OCR: PO-2026-005, 4 lines, ₹1,91,400.00 (takes about 10 s) |

## Architecture and request journey

```mermaid
flowchart LR
  B[Browser<br/>HTML + vanilla JS] -- HTTPS, cookie session --> R[Render web service, Singapore<br/>Dockerfile: FastAPI + Tesseract]
  R -- PDF in a worker process, 60 s limit --> W[pdfplumber / OCR]
  R -- SQL over TLS --> D[(Supabase Postgres<br/>POs, line items, append-only action log)]
  R -- REST + service key --> S[(Supabase Storage<br/>private bucket po-pdfs)]
  B -. signed link, 5 min .-> S
```

**What happens when a creator clicks "Upload":**
1. **Browser → backend.** The PDF is POSTed to `/api/uploads`. The server checks the login (401) and the creator role (403), then rejects files over 5 MB (413) and non-PDFs (400).
2. **Reading.** A worker process reads the PDF's text layer with pdfplumber. If the text is garbled, OCR is tried. If reading takes more than 60 s, the worker is stopped and the user fills in the form by hand.
3. **Storage.** The PDF is saved to a private Supabase bucket under a key the server generates.
4. **Database.** An upload record is saved with the storage key and the extraction result. The checks run, including the duplicate PO-number lookup.
5. **Response.** The extracted fields come back with any problems tagged to their form fields, so the UI can highlight them. "Save draft" inserts the PO, and the database's unique constraint blocks duplicates. "Submit" re-runs every check on the stored data before changing the status.

The step-by-step version is in [docs/DESIGN.md](docs/DESIGN.md).

## Readable vs unreadable PDFs, and OCR

`app/extraction/quality.py` checks whether the text **makes sense**, not just how much text there is. A text layer is used only if all three hold:
- at least 30 characters;
- at least 90% ordinary printable characters;
- at least 3 purchase-order words such as *order, total, qty, vendor*.

Sample 4 has plenty of characters, but they are symbols like `×¸÷ ¿«°`, so it fails. Nothing from a failed text layer is put in the form.

**How OCR works:** the page is rendered at 300 dpi, and Tesseract (`--psm 4`) returns words with their positions. The same parser and checks then run as for a digital PDF. The parser finds values next to their label (samples 1–3) or under it within the same column (sample 4's boxed grid). It reads table rows from the right, as qty, rate and amount.

**Where OCR fails:**
- It confuses `0`/`O`, `1`/`l` and `5`/`S`, and commas with decimal points.
- It struggles with tilted or faint scans and with the `₹` sign.

The checks catch most of these. A misread number usually breaks *qty × rate = amount* or the PO total, so it gets highlighted. A number OCR couldn't read is left **empty, never guessed**, and flagged as required. OCR results carry a "verify every value" banner. More detail is in [docs/DESIGN.md](docs/DESIGN.md).

## Access control: status codes and where each check lives

Every rule is in **`app/permissions.py`**, and every route calls it first. `app/workflow.py` repeats the status and "not your own PO" conditions inside the SQL `UPDATE`, so the rules hold even for direct API calls.

| Situation | Code | Where |
|---|---|---|
| No login, or an expired login | **401** | `security.current_user` (on every `/api` route except login) |
| A non-approver approves or rejects | **403** | `permissions.ensure_approver_role` (checked before the PO is loaded) |
| Approving or rejecting **your own** PO (e.g. `lead1`) | **403** | `permissions.ensure_can_decide`, plus `created_by <> :me` in the SQL |
| An approver edits contents, or an approver-only user creates a PO | **403** | `permissions.ensure_can_edit` / `ensure_creator_role` |
| Opening, editing or downloading **someone else's** PO | **404** | `permissions.get_visible_po` |
| Editing a SUBMITTED or APPROVED PO, approving a non-SUBMITTED PO, a second approve | **409** | `permissions.ensure_can_*` and the conditional `UPDATE … WHERE status='SUBMITTED'` |
| Rejecting without a reason | **400** | `routes/pos.reject_po` |
| Submitting while checks fail | **422** | `routes/pos.submit_po` |
| Duplicate PO number | **409** | The database's `UNIQUE(po_number)`. The message doesn't say whose PO it is |

**Why 404 rather than 403 for other people's POs:** a 403 would confirm the PO exists, which lets someone probe IDs. A 404 reveals nothing.

**Who sees what:** creators see their own POs. Approvers also see every PO that has left DRAFT.

**Action history:** every create, edit, submit, approve, reject and resubmit records who did it, a database-server timestamp, and the remark. It can't be edited or deleted: there's no API for it, and a Postgres trigger blocks changes.

**Approvals are atomic:** two clicks can never both succeed.

## Run locally

Needs Python 3.12. The commands are for Windows PowerShell; on macOS/Linux use `source .venv/bin/activate` and `cp`.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env
```

Put these values in `.env` for local development:

```
APP_ENV=development
DATABASE_URL=sqlite:///./dev.db
STORAGE_BACKEND=local
JWT_SECRET=<output of: python -c "import secrets;print(secrets.token_urlsafe(48))">
SEED_USER_PASSWORD=<any password for the 4 test users>
```

```powershell
uvicorn app.main:app --reload     # http://localhost:8000; the 4 users are created on startup
```

SQLite and local storage are for development only; production refuses to start with them. OCR is optional locally. Without it, scanned PDFs go to manual entry. To enable it, install [Tesseract](https://github.com/UB-Mannheim/tesseract/releases) and add `C:\Program Files\Tesseract-OCR` to `PATH`.

Deploying from scratch (Supabase, Render, keep-alive) is covered in [docs/DEPLOY.md](docs/DEPLOY.md).

## Testing

| What | Command | Covers |
|---|---|---|
| **Automated tests** (71) | `python -m pytest -q -rs`, or the Testing panel in VS Code | Parsing, every check, the 4 samples, every 401/403/404/409 rule over HTTP, double approve, CSRF, storage, the PDF time limit, security headers |
| **With OCR** | `$env:OCR_ENABLED="true"; python -m pytest -q -rs` | Also reads sample 4 with OCR (needs Tesseract) |
| **GitHub CI** | Runs on every push | The same tests on Linux, plus real Postgres and the production Docker image |
| **Live smoke test** | `python scripts/smoke_test.py https://pep-po-tool.onrender.com PepDemo@2026` | 26 checks against the live site: the access rules, all 4 samples, and saving and reopening a PDF from storage |

## Key decisions and libraries

- **Backend:** FastAPI (Python 3.12), SQLAlchemy 2 and psycopg 3.
- **UI:** plain HTML, CSS and JS served by the same app, so there's one deployable unit and no build step. The look follows the HYPHEN brand site. **No starter template or UI library was used.**
- **Hosting:**
  - Supabase provides both Postgres (through its session pooler) and private file storage.
  - Render (free plan) runs the app from the `Dockerfile`, because the server needs Tesseract installed.
  - The app and database are both in Singapore.
- **Login:** bcrypt passwords and a signed session token in an HttpOnly cookie, with CSRF protection.
- **Data:** money is stored as integer paise, never floats. Dates are stored as ISO and shown as DD-MM-YYYY, assuming day-month-year.
- **PDF reading:** pdfplumber reads the text layer, and pypdfium2 with Tesseract handles OCR. No third-party AI service is used, so supplier documents never leave our own systems.
- **Safety:**
  - Untrusted PDFs are read in a separate process with a 60 s limit.
  - Security headers (CSP, no framing, HSTS) are set on every response.
  - Secrets are only in environment variables; `.env.example` lists the names.
- **Ops:** logs carry a timestamp and request id, users never see a stack trace, and `/health` returns 503 when the database is down.

More on these choices is in [docs/DESIGN.md](docs/DESIGN.md). If something breaks, [docs/RUNBOOK.md](docs/RUNBOOK.md) explains how to debug it.

## Known limitations and next steps

- Parsing relies on labels and layout, so a very different PO template may need new label patterns. Fields it can't find are left blank, not guessed.
- OCR has no deskewing yet, reads only the first 3 pages, and is English only.
- There's no login rate limiting or password reset, and sessions (8 h) can't be revoked early.
- The schema is created with `create_all`; Alembic migrations would come next. The PO list has no pagination (it shows up to 500 rows).
- Uploads that are never saved as a PO stay in storage; a cleanup job would remove them.
- Next features: a read-only auditor role, a CSV audit export, amount-based approval limits, and email alerts to approvers.
