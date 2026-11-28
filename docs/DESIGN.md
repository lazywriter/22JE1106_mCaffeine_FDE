# Design notes

The README is the short version. This file has the full reasoning behind it.

## Request journey: what happens when a creator clicks "Upload"
1. **Browser.** `app.js` POSTs the file as `multipart/form-data` to `/api/uploads`. The session cookie goes with it, plus an `X-Requested-With` header for CSRF protection.
2. **Authentication** (`security.current_user`). It checks the signed session token and returns 401 if the token is missing or expired. Then `permissions.ensure_creator_role` returns 403 if the user isn't a creator.
3. **Validation.** Files over 5 MB get 413. Files that don't start with `%PDF-` get 400. Broken or password-protected PDFs get 400 with a plain-English message.
4. **Extraction** runs in a separate worker process with a 60-second limit (`extraction/sandbox.py`). If the limit passes or the worker crashes, the worker is killed and the user gets the manual-entry form. Inside the worker (`extraction/service.py`):
   1. Read the text layer (pdfplumber words with their positions).
   2. Run the sense check (`quality.py`).
   3. If the text is readable, parse it. If not, run OCR. If OCR also fails, return empty fields.
5. **Storage.** The PDF goes to Supabase Storage under a key the server generates (`po-pdfs/2026/11/<uuid>.pdf`). If storage fails, the user gets 502 "could not store the PDF, try again" and the error is logged.
6. **Database.** An `uploads` row is saved with the storage key, SHA-256, extraction method and extraction result.
7. **Checks** (`checks.run_checks`) run on the extracted data, including a lookup for duplicate PO numbers.
8. **Response.** The API returns the extracted fields (the same shape as the brief's JSON), the extraction message, and each issue tagged with its form field. The UI fills the review form and highlights the failing fields. As the user edits, `/api/checks` re-runs the checks live.
9. **Save draft.** `POST /api/pos` inserts the PO. The database's `UNIQUE(po_number)` constraint is the real duplicate guard (409). A `CREATE` entry goes into the action history.
10. **Submit.** `POST /api/pos/{id}/submit` re-runs the checks **on the stored data** and returns 422 if anything blocks. Then it runs a conditional `UPDATE … WHERE status IN ('DRAFT','REJECTED') AND created_by = :me` and writes a history entry, in one transaction.

## PDF reading in detail
**The sense check** (`extraction/quality.py`) passes a text layer only if all three hold:
- at least 30 non-space characters;
- at least 90% ordinary printable characters;
- at least 3 purchase-order words.

Sample 4 fails the second rule. Its text is symbols like `×¸÷ ¿«°`.

**The parser** (`extraction/parser.py`) works on words with positions, from either the text layer or OCR:
- **Header values** are found next to their label on the same line (samples 1–3), or **under** the label within that label's column. That handles sample 4's boxed grid without picking up the neighbouring box.
- **Table rows** are read from the right: the last three numbers are qty, rate and amount. An optional "Sr." number is dropped, and the SKU comes first.
- **A text-only line** is the wrapped second half of the previous description.

**OCR** (`extraction/ocr.py`):
1. pdfium renders up to 3 pages at 300 dpi in greyscale.
2. Tesseract runs with `--psm 4`, returning word boxes. Mode 4 was chosen after testing: mode 6 lost sample 4's white-on-grey table header and one quantity.
3. The boxes are scaled back to PDF points.
4. The same sense check and parser run on the result.

If the header row is still lost, rows are found by their leading SKU. If a row is missing a number, the numbers it has are placed in columns by x-position, learned from the complete rows. The missing value is left **empty, never guessed**, so the "required" check flags it.

**Where OCR fails:**
- It confuses `0`/`O`, `1`/`l`, `5`/`S`, and commas with decimal points.
- It struggles with tilted, faint or phone-photo scans.
- It often misreads `₹`.

The checks catch most of these. An unreadable number becomes a required-field error, and a misread one usually breaks *qty × rate = amount* or *Σ lines = total*. OCR results also show an amber "verify every value" banner.

**Next steps for OCR:** deskew and denoise before OCR, and highlight individual low-confidence words.

## Access control
- All rules are in `app/permissions.py`, and every route calls them first.
- `app/workflow.py` repeats the status and "not your own PO" conditions **inside the SQL `UPDATE`**, so even a buggy route can't bypass them.
- **Visibility:** creators see only their own POs. Approvers also see every PO that has left DRAFT, to decide and audit.
- **Action history:** every create, edit (listing the changed fields), submit, approve, reject and resubmit records the actor, a database-server timestamp, and the remark or reason. There is no API to change it, and a Postgres trigger rejects `UPDATE`/`DELETE` on `po_action_log`.
- **Atomic approval:** `UPDATE … SET status='APPROVED' WHERE id=:id AND status='SUBMITTED' AND created_by<>:me`. If two clicks arrive together, only one matches a row and the other gets 409.

## Security hardening
- **Passwords and login:** bcrypt passwords (cost 12). The session is an HS256 JWT in an HttpOnly, SameSite=Lax cookie, Secure in production. Bearer tokens also work, for curl. Cookie requests that change data must send `X-Requested-With` (CSRF protection). Unknown usernames take as long as wrong passwords.
- **Untrusted PDFs** are read in a killable worker process with a 60 s limit (`EXTRACTION_TIMEOUT_SECONDS`). At most 2 are read at once, to stay inside 512 MB.
- **Security headers** (`main.apply_security_headers`):
  - a CSP: scripts only from our own origin, no inline scripts or `eval`, fonts from Google Fonts only, no framing;
  - `X-Frame-Options: DENY`, `nosniff`, and strict Referrer-Policy and Permissions-Policy;
  - HSTS in production;
  - `Cache-Control: no-store` on the API.
- **Files:** the bucket is private, and links are signed and expire after 5 minutes. Storage keys are generated by the server, so a user's filename never becomes a path.
- **Config:** production refuses to start with SQLite, local storage or a weak `JWT_SECRET`. The container runs as a non-root user.

## Operations
- **Logs** go to stdout with UTC timestamps and a request id (`[req=3f9c…]`). Every error shown to a user includes that id.
- **`/health`** returns 503 if the database is unreachable. It reports storage and OCR status and the deployed commit.
- **The keep-alive GitHub Action** pings `/health` every 10 minutes. That stops the Render free tier from sleeping and the Supabase project from pausing.
- For incidents, see [RUNBOOK.md](RUNBOOK.md); for setup from scratch, see [DEPLOY.md](DEPLOY.md).
