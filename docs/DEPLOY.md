# Deploying (free tiers, no credit card)

The setup has three parts: **Supabase** for the Postgres database and file storage, **Render** to run the Docker web service, and **GitHub Actions** for the tests and keep-alive.

## 1. Supabase (database + storage)
1. Go to https://supabase.com, choose **New project** (free plan), and pick **Southeast Asia (Singapore)**. That's the region `render.yaml` uses for the app, so database queries stay inside one region. If you pick another region, change `region:` in `render.yaml` to the nearest Render region. Save the database password it asks you for.
2. **Database URL.** Click **Connect** at the top of the project, then **Direct → Session pooler → URI**. Copy the URI and replace `[YOUR-PASSWORD]`, brackets included, with the database password. It looks like
   `postgresql://postgres.<ref>:<db-password>@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres`
   Use the *pooler* string because Render's free tier can't reach Supabase's IPv6-only direct host. If the password contains `@ : / ? # [ ] %`, either percent-encode those characters or reset the password to letters and digits.
3. **API keys.** Go to **Project Settings → API Keys** and copy the **service_role** key (or a new-style *secret* key). This key stays on the server only. The **Project URL** is `https://<ref>.supabase.co`. If you copy it from the Data API page, which shows `…/rest/v1/`, the app strips that path automatically.
4. **Storage.** You don't need to do anything. On first start the app creates a **private** bucket called `po-pdfs`. You can also create it yourself under Storage → New bucket, with Public switched **off**.

## 2. Render (the app)
1. Push this repo to GitHub.
2. Go to https://render.com and choose **New → Blueprint**, then pick the repo. Render reads `render.yaml`, which sets up a free web service built from the `Dockerfile` (the image includes Tesseract for OCR), in Singapore, with `healthCheckPath: /health` and a generated `JWT_SECRET`.
   (Alternatively: **New → Web Service**, runtime **Docker**, plan **Free**, health check path `/health`.)
3. Fill in the secret environment variables when Render asks:

   | Name | Value |
   |---|---|
   | `DATABASE_URL` | The Supabase session-pooler URI |
   | `SUPABASE_URL` | `https://<ref>.supabase.co` |
   | `SUPABASE_SERVICE_KEY` | The service_role or secret key |
   | `SEED_USER_PASSWORD` | The password for creator1, creator2, approver1 and lead1 (put it in the README) |

   `APP_ENV=production`, `STORAGE_BACKEND=supabase` and `OCR_ENABLED=true` are already set in `render.yaml`. Optional: `EXTRACTION_TIMEOUT_SECONDS` (default 60).
4. Deploy. The first build takes about 5 minutes because it installs Tesseract. In the logs you should see `database ready (dialect=postgresql)` and `seeded users: creator1, creator2, approver1, lead1`. After that, every push to `main` redeploys automatically.
5. Check that it works:
   - `https://<app>.onrender.com/health` should return `"status":"ok","database":"ok","storage":"ok","ocr":"available"`. If `storage` shows an error, it quotes Supabase's message; a wrong `SUPABASE_URL` or key is the usual cause.
   - `python scripts/smoke_test.py https://<app>.onrender.com <password>` should print `ALL PASSED`
   - Log in as `creator1`, upload `sample_1_digital.pdf`, and click **Open original PDF**. It should open from a `supabase.co/storage/v1/object/sign/...` link.

## 3. GitHub Actions
- **`tests.yml`** runs on every push, in 3 jobs: the test suite with Tesseract OCR, the same suite against a real Postgres 16, and a build of the production `Dockerfile` with OCR tested inside the image.
- **`keepalive.yml`** pings `/health` every 10 minutes, so the Render free instance doesn't sleep (one service uses about 730 of the 750 free hours a month) and Supabase never sees a week of inactivity. Under **Settings → Secrets and variables → Actions → Variables**, add `HEALTH_URL` = `https://<app>.onrender.com/health`.

## If Supabase pauses the project
Free projects pause after about a week with no activity. In the Supabase dashboard, open the project and click **Restore project**. It takes a few minutes and keeps all data. Until then `/health` returns 503 `database: unreachable`.

## Secrets checklist
- `.env` is in `.gitignore`. Before pushing, run `git ls-files | findstr .env`; it should list only `.env.example`.
- No key or password is in the code. `config.py` reads everything from the environment and refuses to start in production without it.
