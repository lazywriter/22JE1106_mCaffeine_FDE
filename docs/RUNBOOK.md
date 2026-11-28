# Runbook: "The Approve button is failing and 12 POs need clearing by noon"

Work from the outside in. Each step either finds the problem or rules out a whole layer.

**1. Reproduce it, and get the reference.** Ask the Finance Manager for a screenshot. Every error toast or response includes a reference (`request_id`), and the `X-Request-ID` response header carries the same value. Note the time and the PO number.

**2. `GET /health`** (it takes 1 second and splits the problem in half):
- **503 `database: unreachable`.** The app is up but can't reach Postgres. The usual cause is that the Supabase free project was **paused** after a week of inactivity: open the Supabase dashboard and click **Restore**. Other causes: the DB password was rotated (update `DATABASE_URL` on Render), or a Supabase incident (check status.supabase.com).
- **No response, or a 30–60 s wait.** The Render free instance was asleep or is restarting. Check the Render **Events** tab for a failed deploy or an out-of-memory restart (512 MB limit).
- **200 OK but `storage` shows an error.** Approving doesn't touch storage, but uploads and "Open original PDF" do. The message is Supabase's own. During this project's deploy, `error 404: Invalid path specified in request URL` meant `SUPABASE_URL` had `/rest/v1/` appended (the app now strips it). A 401 or 403 means a wrong or rotated `SUPABASE_SERVICE_KEY`.
- **200 OK and `storage: ok`.** Infrastructure is fine, so the problem is in the request itself. Go to step 3.

**3. Render → Logs, search for the reference** (`req=<id>`) or for `approve`. Each request logs one line: `POST /api/pos/57/approve -> 409 (12 ms)`. The status code tells you which branch to follow:

| Status | Meaning | Fix |
|---|---|---|
| **401** | The session expired (8 h) or `JWT_SECRET` changed in a redeploy, which logs everyone out | Log in again |
| **403** "cannot approve a PO you created" | The approver is `lead1` deciding their own PO. **This is the control working as intended** | Another approver must decide |
| **403** "Only Approvers…" | The account doesn't have the approver role | Check the `users.is_approver` flag |
| **403** "missing X-Requested-With" | A cached old copy of the UI, or a browser extension stripping headers | Hard refresh |
| **404** | The PO is still a DRAFT that hasn't been submitted, so approvers can't see it yet | The creator must submit it |
| **409** | It was already approved or rejected (a double click, or someone else got there first) | Refresh. History on the PO page shows who did it and when |
| **500** | A real bug. The traceback is in the log line with that `req=` id | Fix, redeploy, then use `scripts/smoke_test.py` to confirm |

**4. Check the config if it's a 500 or startup issue.** Look at the env vars in the Render dashboard. A `ConfigError` at startup names the exact missing variable. Also check whether a deploy happened that morning (the Events tab, and `version` in `/health`) and whether rolling back fixes it.

**5. Clear the backlog.** Once it's fixed, the **Waiting for my decision** tab lists every SUBMITTED PO. Approvals are atomic, so a retry can never approve something twice.

**6. Follow up.** Add an alert on `/health` (the GitHub keep-alive job already fails when it gets a 503), and write a test for whatever broke.
