# Ledgerline — USDT Selling Platform

Flask + PostgreSQL backend for a sell-only USDT→INR exchange, with a working
admin panel. One published rate, applied identically to every order — there
is no per-order, per-source, or "fund type" pricing anywhere in this code.

## What's included

- Real signup/login (password hashing, sessions via Flask-Login)
- Sell flow that writes actual `Order` rows to Postgres
- `/transactions` and `/profile` reading real per-user data
- `/admin` dashboard (protected) to approve/reject orders and change the
  published rate
- `render.yaml` for one-click deploy to Render, with a managed Postgres DB

## Project layout

```
ledgerline-backend/
  app.py                  # routes, models, admin logic
  requirements.txt
  render.yaml             # Render blueprint (web service + Postgres)
  Procfile                # fallback start command
  templates/               # Jinja2 templates (all pages)
  static/style.css         # shared design system
```

## Run locally

```bash
cd ledgerline-backend
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

export SECRET_KEY="something-random"
export ADMIN_EMAILS="you@yourdomain.com"
# DATABASE_URL not set -> falls back to local SQLite (ledgerline.db)

python app.py
```

Visit `http://localhost:5000`. Sign up with the email you put in
`ADMIN_EMAILS` to get admin access at `/admin`.

## Deploy to Render

**Option A — Blueprint (recommended, one click)**

1. Push this folder to a GitHub repo.
2. In Render: **New → Blueprint**, point it at the repo. Render reads
   `render.yaml` and provisions the web service *and* a free Postgres
   database automatically, wiring `DATABASE_URL` for you.
3. Set the `ADMIN_EMAILS` env var on the service to your real email
   (comma-separate multiple admins).
4. Deploy. First boot runs `db.create_all()` automatically (see bottom of
   `app.py`), so no manual migration step is needed for this MVP schema.

**Option B — Manual web service**

1. **New → Web Service**, connect the repo.
2. Build command: `pip install -r requirements.txt`
   Start command: `gunicorn app:app`
3. **New → PostgreSQL**, create a free database, copy its **Internal
   Connection String**.
4. On the web service, add env vars:
   - `DATABASE_URL` = the Postgres connection string
   - `SECRET_KEY` = any random string
   - `ADMIN_EMAILS` = your email
5. Deploy.

## Admin access

Any signed-up user whose email is in the `ADMIN_EMAILS` env var
(comma-separated) sees an **Admin dashboard** link on their Profile page,
and can visit `/admin` directly to:

- Approve / reject pending orders
- See total users, order counts, and completed INR volume
- Update the single published rate (`live_rate` in the `setting` table) —
  this is the *only* place the rate can change, and it always applies to
  every order equally.

## Notes / next steps for a real launch

- File uploads for payment proof are currently stored as a **filename
  string only** (no actual file storage) — wire up S3/Cloudinary/Render
  Disks before going live.
- No real payout automation — admin approval is manual. Integrate a UPI
  payout API (Razorpay X, Cashfree Payouts, etc.) if you want this
  automatic.
- No rate-limiting / CAPTCHA on signup or login — add before public launch.
- Swap the on-boot `db.create_all()` for a real migration tool
  (Flask-Migrate/Alembic) once the schema needs to evolve safely.
