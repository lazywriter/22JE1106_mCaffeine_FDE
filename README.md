# PEP Brands – Purchase Order Tool

**Admission number:** 22JE1106 · **Name:** Yash Wardhan Singh Thakur

This internal web app replaces the old inbox-and-spreadsheet PO process. A creator uploads a PO PDF, and the app reads it, checks the numbers and blocks duplicates. A different person (an approver) then approves or rejects it. The server enforces every rule, the app records every action, and it stores the original PDF in private object storage.

| | |
|---|---|
| **Live URL** | https://pep-po-tool.onrender.com (free tier: the first request after it has been idle can take 30–60 s) |
| **Health check** | https://pep-po-tool.onrender.com/health (reports database, storage and OCR status, and the deployed commit) |
| **API docs** | https://pep-po-tool.onrender.com/api/docs |

**Test logins.** All four use the password `PepDemo@2026`:

| User | Role | Why it exists |
|---|---|---|
| `creator1` | Creator | Raises POs |
| `creator2` | Creator | Shows that creators can't see each other's POs |
| `approver1` | Approver | Decides POs |
| `lead1` | Creator + Approver | Shows that nobody can approve their own PO |

## What works

| Part | Status |
|---|---|
| **Core A**: login, roles, approval workflow, action history | ✅ Done. Every rule is enforced on the server, and the tests and `scripts/smoke_test.py` check each one |
| **Core B**: deployment, hosted DB, object storage, `/health`, errors and logs, secrets | ✅ Done |
| **Part 1 L1**: digital PDF → header, total, checks, editable review form, extraction method saved and shown | ✅ Done |
| **Part 1 L2**: line items (SKU, description, qty, unit price, line total) in an editable table | ✅ Done. Descriptions that wrap onto a second line are joined back together |
| **Optional OCR** (`sample_4_garbled.pdf`) | ✅ Done on the live site: Render runs the app from our `Dockerfile`, which installs Tesseract. On a machine without Tesseract, the app says the PDF "can't be read automatically" and offers manual entry |

Results on the sample files:

| File | Result |
|---|---|
| `sample_1_digital.pdf` | All 5 lines and header fields read, totals match |
| `sample_2_mismatch.pdf` | PO total highlighted: "Line items add up to ₹1,24,500.00, but the PO total says ₹1,42,500.00" |
| `sample_3_resent.pdf` | "PO number PO-2026-001 already exists". Saving is refused (409) by the database's unique constraint |
| `sample_4_garbled.pdf` | Text layer detected as garbled, so it is read with OCR (PO-2026-005, 4 lines, ₹1,91,400.00, all checks pass), or falls back to manual entry if OCR is unavailable |

No seed POs are needed. The database starts with only the four users, and you create POs by uploading the sample PDFs.

## Architecture and request journey

```mermaid
flowchart LR
  B[Browser<br/>HTML + vanilla JS] -- HTTPS, cookie session --> R[Render web service, Singapore<br/>Dockerfile: FastAPI + Tesseract]
  R -- PDF in a worker process, 60 s limit --> W[pdfplumber / OCR]
  R -- SQL over TLS --> D[(Supabase Postgres, Singapore<br/>users, POs, line items,<br/>append-only action log)]
  R -- REST + service key --> S[(Supabase Storage<br/>PRIVATE bucket po-pdfs)]
  B -. signed link, 5 min .-> S
  G[GitHub] -- push: CI tests + auto-deploy --> R
```

The app and the database are in the same region (Singapore), so each database query is a short hop. Every push to `main` runs CI and redeploys Render automatically.

**What happens when a creator clicks "Upload":**
1. **Browser.** `app.js` POSTs the file as `multipart/form-data` to `/api/uploads`. The session cookie goes with it, plus an `X-Requested-With` header for CSRF protection.
2. **Backend authentication** (`security.current_user`). It checks the signed session token and returns 401 if it is missing or expired. Then `permissions.ensure_creator_role` checks the role and returns 403 if the user is not a creator.
3. **Validation.** Files over 5 MB get 413. Files that don't start with `%PDF-` get 400. Broken or password-protected PDFs get 400 with a plain-English message.
4. **Extraction** runs in a separate worker process with a 60-second limit (`extraction/sandbox.py`). If the limit passes or the worker crashes, the worker is stopped and the user gets the manual-entry form. Inside the worker (`extraction/service.py`):
   1. Read the text layer (pdfplumber words with their positions).
   2. Run the sense check (`quality.py`).
   3. If the text is readable, parse it. If not, run OCR. If OCR also fails, return empty fields.
5. **Storage.** The PDF goes to Supabase Storage under a server-generated key (`po-pdfs/2026/11/<uuid>.pdf`). If storage fails, the user gets 502 "could not store the PDF, try again" and the error is logged.
6. **Database.** An `uploads` row is saved with the storage key, SHA-256, extraction method and extraction result.
7. **Checks** (`checks.run_checks`). These run on the extracted data, including a duplicate PO-number lookup.
8. **Response.** The API returns the extracted fields (the same shape as the brief's JSON), the extraction message, and every issue tagged with its form field. The UI fills the review form and highlights the failing fields. As the user edits, `/api/checks` re-runs the checks live.
9. **Save draft.** `POST /api/pos` inserts the PO. The **database's** `UNIQUE(po_number)` constraint is the real duplicate guard (409). It also writes a `CREATE` entry to the action history.
10. **Submit.** `POST /api/pos/{id}/submit` runs the checks again **on the stored data** and returns 422 if anything blocks. Then it runs a conditional `UPDATE … WHERE status IN ('DRAFT','REJECTED') AND created_by = :me` and writes a history entry, in one transaction.

## Telling a readable PDF from an unreadable one

`app/extraction/quality.py` checks whether the text **makes sense**, not just how much text there is. Sample 4 has hundreds of characters, but they are symbols like `×¸÷ ¿«°`. A text layer passes only if all three hold:

- it has at least 30 non-space characters (a pure scan has none),
- at least 90% of its characters are ordinary printable characters,
- at least 3 purchase-order words appear (*purchase, order, total, qty, vendor, amount…*).

If the text fails, nothing is filled in ("don't fill the form with garbage"), and OCR is tried next.

**How OCR works** (`extraction/ocr.py`):
1. pdfium renders each page (up to 3 pages) at 300 dpi in greyscale.
2. Tesseract (`--psm 4`) returns word boxes with confidence scores. Mode 4 was chosen after testing: mode 6 lost sample 4's white-on-grey table header and one quantity.
3. The boxes are scaled back to PDF points.
4. The same sense check and the **same parser** run on the result.

If OCR still loses the table header, rows are picked up by their leading SKU. If a number is missing from a row, the remaining numbers are placed in their columns by x-position, learned from the complete rows. The missing value is left **empty**, never guessed, so the "required" check flags it.

The parser works on positioned words. It finds header values either on the same line as their label (samples 1–3) or **under** the label within that label's column (sample 4's boxed grid). That is how "Purchase Order No." and "Order Date" are read without picking up the neighbouring box. Table rows are read from the right: the last three numbers are qty, rate and amount, and an optional "Sr." number is dropped. A line with text but no numbers is the wrapped second half of the previous description.

**Where OCR fails, and how the checks catch it.** OCR misreads `0`↔`O`, `1`↔`l`, `5`↔`S`, and commas versus decimal points. It also struggles with tilted, faint or phone-photo scans and with the `₹` sign. An unreadable number becomes an empty field, which is flagged as required. A misread number almost always breaks *qty × rate = amount* or *Σ lines = total* (checked within ₹1), so it gets highlighted. The UI shows OCR results with an amber "verify every value" banner, and the creator still reviews everything before submitting. Next steps would be deskewing and denoising before OCR, and highlighting individual words with low confidence.

## Access control: 401 / 403 / 404 / 409, and where each check lives

All rules live in **`app/permissions.py`**. Every route in `app/routes/pos.py` calls it before doing anything. `app/workflow.py` repeats the status and "not your own PO" conditions inside the SQL `UPDATE`, so even a buggy route can't bypass them.

| Situation | Code | Where |
|---|---|---|
| No token, or a bad or expired one | **401** | `security.current_user` (a dependency of every `/api` route except login) |
| Someone who is not an approver tries to approve or reject (any PO id) | **403** | `permissions.ensure_approver_role`, checked *before* the PO is loaded |
| An approver tries to approve or reject their **own** PO (for example `lead1`) | **403** | `permissions.ensure_can_decide`, plus `created_by <> :me` in `workflow.approve/reject` |
| An approver tries to edit contents, or an approver-only user tries to create a PO | **403** | `permissions.ensure_can_edit` / `ensure_creator_role` |
| Opening, editing, submitting or downloading **someone else's** PO you can't see | **404** | `permissions.get_visible_po` |
| Editing a SUBMITTED or APPROVED PO, approving a PO that isn't SUBMITTED, a second approve, a lost race | **409** | `permissions.ensure_can_*` + the conditional `UPDATE … WHERE status='SUBMITTED'` |
| Rejecting with an empty or whitespace-only reason | **400** | `routes/pos.reject_po` |
| Submitting while checks fail, or form values that can't be read | **422** | `routes/pos.submit_po` / `schemas.parse_po_input` |
| Duplicate PO number | **409** | DB `UNIQUE(po_number)`. The message never says whose PO it is or what it contains |

**Why 404 and not 403 for other people's POs.** A 403 would confirm that PO #57 exists and belongs to someone else, which lets a creator probe IDs. A 404 reveals nothing.

**Visibility.** Creators see only their own POs. Approvers also see every PO that has left DRAFT (submitted, approved or rejected) so they can decide and audit. Other people's drafts stay private.

**Action history.** Every submit, approve, reject and resubmit is recorded. Create and edit (with the list of changed fields) are recorded too. Each entry has the actor, the server timestamp (`DEFAULT now()` in the database) and the remark or reason. There is no API to edit or delete entries, and on Postgres a trigger rejects `UPDATE`/`DELETE` on `po_action_log`.

**Approvals are atomic.** `UPDATE purchase_orders SET status='APPROVED' … WHERE id=:id AND status='SUBMITTED' AND created_by<>:me`. If two clicks arrive together, only one matches a row and the other gets 409.

## Run locally

Requires Python 3.12. The commands are for Windows PowerShell; on macOS/Linux use `source .venv/bin/activate` and `cp`.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env
```

Fill in `.env`. For local development, SQLite and local-disk storage are enough:

```
APP_ENV=development
DATABASE_URL=sqlite:///./dev.db
STORAGE_BACKEND=local
JWT_SECRET=<output of: python -c "import secrets;print(secrets.token_urlsafe(48))">
SEED_USER_PASSWORD=<any password for the 4 test users>
```

```powershell
uvicorn app.main:app --reload       # http://localhost:8000; the 4 users are created on startup
```

SQLite and local-disk storage are for development only. With `APP_ENV=production` the app refuses to start with either.

**OCR on your own machine (optional).** Without Tesseract the app still works; scanned PDFs just go to manual entry. To try OCR on Windows, install Tesseract from the [UB-Mannheim build](https://github.com/UB-Mannheim/tesseract/releases), which goes to `C:\Program Files\Tesseract-OCR`, and put that folder on `PATH` before starting the app. On macOS use `brew install tesseract`; on Debian/Ubuntu use `apt install tesseract-ocr`.

## Testing

| What | How | Covers |
|---|---|---|
| **Automated tests** (71) | `python -m pytest -q -rs`, or the **Testing** panel in VS Code (pytest, `.venv` interpreter) | Money and date parsing, every PO check, all 4 sample PDFs, every 401/403/404/409 rule through the HTTP API, the atomic double approve, CSRF, the storage client, the PDF time limit, the security headers |
| **With OCR** | `$env:OCR_ENABLED="true"; python -m pytest -q -rs` (with Tesseract on `PATH`) | Additionally reads sample 4 with OCR |
| **GitHub CI** (`.github/workflows/tests.yml`, on every push) | 3 jobs: SQLite + Tesseract OCR, **real Postgres 16** (including the append-only history trigger), and a build of the production `Dockerfile` with OCR tested inside it | The same suite, on Linux, as it runs on Render |
| **Live smoke test** | `python scripts/smoke_test.py https://pep-po-tool.onrender.com <password>` | 26 checks against a running deployment: the 15 access rules plus uploading the 4 samples, saving a PO, and reopening its PDF from Supabase through a signed link |

Two tests are always skipped locally: the Postgres-only trigger test, which CI runs against Postgres, and one of the two sample-4 tests (the OCR one or the "unreadable" one, depending on whether Tesseract is installed).

Deployment steps (Supabase, Render, keep-alive) are in [docs/DEPLOY.md](docs/DEPLOY.md). The "Approve button is failing on Monday" walkthrough is in [docs/RUNBOOK.md](docs/RUNBOOK.md).

## Key decisions and libraries

- **FastAPI** (Python 3.12) with **SQLAlchemy 2** and **psycopg 3**. The UI is plain **HTML, CSS and JavaScript** served by the same app: no build step, no CORS, and one deployable unit. No starter template or UI library was used. The visual style (colours, Lexend Exa and Assistant fonts, square buttons) follows the HYPHEN brand website; the logo is not used.
- **Supabase**: one free account provides both **Postgres** and **Storage** (a private bucket, opened through 5-minute signed links that are issued only after the PO permission check). The app connects through Supabase's session pooler, because Render's free tier can't reach Supabase's IPv6-only direct host.
- **Render** (free plan, Singapore) builds and runs the app from the `Dockerfile`. Docker is used instead of a plain Python runtime because the server needs the Tesseract OCR program installed. `render.yaml` describes the service (health check, region, which env vars are secret), so the deployment is reproducible.
- **Auth:** custom login with **bcrypt** (cost 12). The session is an HS256 **JWT** in an HttpOnly, SameSite=Lax cookie, Secure in production. Bearer tokens also work, for curl. Cookie requests that change data must carry `X-Requested-With` (CSRF protection). Unknown usernames take the same time as wrong passwords.
- **Money** is stored as integer **paise** (`BIGINT`) and travels in the API as decimal strings (`"124500.00"`), never as floats. **Dates** are stored as `DATE` (ISO) and shown as DD-MM-YYYY. The day-month-year reading of `15-11-2026`, `15/11/2026`, `15.11.2026` and `15 Nov 2026` is assumed.
- **PDF reading:** **pdfplumber** (text layer with word positions), **pypdfium2** (renders pages for OCR), **pytesseract** with **Tesseract 5**. No third-party AI model is used, so supplier documents never leave our own infrastructure.
- **Errors and logs:** each request gets an id. Logs go to stdout with UTC timestamps (`2026-11-27T10:15:02.123Z ERROR … [req=3f9c…] …`), which is what Render's log viewer shows. Users see a friendly message with a reference id, never a stack trace. Config is validated at startup, and missing secrets stop the deploy with a clear log line. `/health` returns 503 when the database is unreachable. It also reports storage problems (for example a wrong Supabase URL or key) without restarting the app, since a restart wouldn't fix a configuration problem.
- **Secrets** are only in environment variables. `.env` is git-ignored, and `.env.example` has names only.
- **Untrusted PDFs are read in a separate process with a time limit** (`extraction/sandbox.py`, 60 s by default). A broken or hostile PDF can't tie up the server, because Python threads can't be stopped but a process can be killed. When that happens, the file is still stored and the user gets the manual-entry form. At most 2 PDFs are processed at once, to stay within the 512 MB free tier.
- **Browser security headers** (`main.apply_security_headers`):
  - a Content-Security-Policy (scripts only from our own origin, no inline scripts or `eval`, no framing);
  - `X-Frame-Options: DENY`, `nosniff`, and a strict Referrer-Policy and Permissions-Policy;
  - HSTS in production;
  - `Cache-Control: no-store` on API responses, so PO data isn't cached.

## Known limitations and next steps

- Parsing relies on labels and layout, so a very different PO template may need a new label pattern. Unknown fields are left blank for the user rather than guessed.
- OCR: no deskewing or denoising yet, only the first 3 pages, and English only. A low-confidence word should be highlighted on its own.
- A PO with no line items can be submitted. It shows the "Line items not checked" warning instead of passing silently.
- An uploaded PDF that is never saved as a PO stays in storage. A nightly cleanup job would remove these.
- There is no rate limiting on login (a per-user and per-IP lockout would be next) and no password reset. Users are seeded, and there is no admin screen.
- Sessions are signed tokens that last up to 8 h. Logout clears the cookie, but a copied token can't be revoked early. A per-user token version would fix this.
- The schema is created with SQLAlchemy `create_all`. Before the schema changes, the next step is Alembic migrations.
- The PO list shows up to 500 rows, with no pagination yet.
- Each approval has a single step. Next steps: amount-based approval limits, email notifications to approvers, and an audit export to CSV.
- The free tiers sleep when idle. A GitHub Action pings `/health` to keep the app and database warm (see docs/DEPLOY.md).

## AI usage

The whole project was built in one Claude Code session. The unedited export is in [`ai-session/`](ai-session/). No inline autocomplete was used.
