# PromptedAI

A mobile-friendly directory for discovering AI tools, with user accounts and a protected admin area. The directory supports search and category filters and links to each provider’s website. Browsing the directory needs no AI key. The hosted Prompt Generator and AI Project Builder use OpenAI.

Each tool has a public comments page. Signed-in users can post comments; comments are stored in the configured database and shown to all visitors.

The public **Feed** at `/feed` lets signed-in users post funny prompts, optionally tagged to a directory tool. Guests see blurred previews. Only signed-in users see Feed prompt text, including copies on profiles and in shared projects. Authors can remove their own posts and admins can remove any post from the dashboard.

Community prompts have categories, can be filtered by category, and can be rated from one to five stars by other signed-in users. The homepage highlights the highest-rated prompts. Signed-in users can create private prompt folders at `/saved-prompts` and save any community prompt into them from the Feed. Basic accounts can create one folder; active Premium accounts can create ten.

Signed-in users can suggest AI tools through the **Suggest a tool** form. Free accounts get one suggestion; Premium subscribers can send unlimited suggestions. Requests and subscription state are stored alongside accounts. Stripe Checkout handles the $10 USD/month subscription; signed Stripe webhooks activate or remove Premium access.

## Run locally

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Visit <http://127.0.0.1:5001>. Set `PORT` to use another port, for example `PORT=5002 python app.py`.

## Code layout

- `app.py` starts the application.
- `siteapp/__init__.py` configures Flask and connects the pieces.
- `siteapp/db.py` manages local SQLite or hosted PostgreSQL storage.
- `siteapp/security.py` contains CSRF, rate-limit, and admin-access helpers.
- `siteapp/mailer.py` sends verification and sign-in emails.
- `siteapp/routes_auth.py` handles registration, password login, and magic links.
- `siteapp/routes_site.py` handles the landing page, account, and settings.
- `siteapp/routes_admin.py` handles admin sign-in and user management.
- `siteapp/routes_tools.py` serves the AI directory API.
- `siteapp/routes_billing.py` handles Stripe Checkout, billing portal, and signed webhooks.
- `siteapp/tools_catalog.py` contains the curated AI tool listings.
- `templates/` and `static/` contain the HTML pages, styles, and directory behavior.

## Accounts and administration

Users can register, sign in, update account settings, and manage their subscription page. Passwords are stored as Werkzeug password hashes. Email verification and magic-link login require a Resend API key. The admin dashboard shows each member’s email verification status, project count and saved prompt total. The total includes prompts created in projects, Feed saves and Planner entries. Each save counts once, even when the same Feed prompt appears in multiple projects. Empty folders count as projects. The dashboard excludes demo accounts and the admin workspace from member totals.

After signing in at `/admin`, choose **Open Premium workspace** to use Premium features without Stripe billing. The admin login owns a dedicated workspace shared by sessions using that login. It has the same project limits as Premium members. Use the admin password to edit the workspace profile. Signing out of the app also signs out of the dashboard.

## Email verification and magic links

Set `RESEND_API_KEY` in the private `.env` file and restart the app. Shell environment variables take precedence. On Render, configure RESEND_API_KEY, RESEND_FROM and BASE_URL on the web service. Render uses the Resend HTTPS API. Local development uses SMTP with STARTTLS on port 587. Without a key the app cannot send or issue email links.

The default sender `onboarding@resend.dev` can send to your Resend account email or [Resend’s test addresses](https://resend.com/docs/dashboard/emails/send-test-emails). To reach other inboxes, [verify your domain](https://resend.com/docs/dashboard/domains/introduction) and set `RESEND_FROM` to an address on that domain.

New accounts receive an email verification link and must verify within 24 hours or the account is deleted. Expired unverified accounts are cleaned up during site activity, at most once per minute per app worker. Once verified, users can request passwordless sign-in from **Email me a link** on the login page. Each link expires after 15 minutes and can be used once. Email addresses must be verified before magic-link sign-in or Premium checkout is available. A local URL such as `http://127.0.0.1:5001` only works when the user opens the link on the same computer running Flask.

For deployment, set a long, persistent random `SECRET_KEY`, set `BASE_URL` to the public HTTPS origin, and keep `.env` private. Magic links, sign-in redirects and billing return URLs use this origin. If `BASE_URL` is blank or unset, the app uses `PUBLIC_BASE_URL` for compatibility. HTTPS automatically enables secure session cookies; session cookies are HTTP-only and use `SameSite=Lax`.

## Google AdSense

The site includes the AdSense Auto ads script on the homepage, Feed, and tool discussion pages when `ADSENSE_CLIENT_ID` is set. Add and get approval for the deployed public website in AdSense, enable Auto ads, then put the account ID in `.env` as `ADSENSE_CLIENT_ID=ca-pub-1234567890123456`. The site exposes the matching `ads.txt` line at `/ads.txt`. AdSense code and Auto ads setup are described in [Google's guide](https://support.google.com/adsense/answer/9274019?hl=en-GB); ads won't appear on localhost or until AdSense marks the site ready. The AdSense pages use a nonce-based Content Security Policy so Google's ad scripts can load.

The account portal includes a public profile page with a bio and up to three featured AI prompts, plus recent Feed posts. The Feed has a Projects tab where users can browse published prompt collections by prompt category. Project owners can add, edit, delete, and reorder their own prompts alongside saved Feed prompts, categorize projects, and publish them from Saved Projects; existing folders stay private unless the owner opts in. Basic accounts can have one project with up to 10 prompts and post once per day; Premium includes unlimited Feed posts and up to 10 project folders with 20 prompts each. Email, password, and billing information are never shown on public profiles.

To configure admin access, generate a password hash in the activated virtual environment. The command prompts for the password without echoing it:

```sh
python -c 'from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass()))'
```

Set the generated hash and a secret key in the same terminal before starting Flask:

```sh
export ADMIN_PASSWORD_HASH='paste-the-generated-hash-here'
export SECRET_KEY='paste-a-random-secret-key-here'
python app.py
```

Open <http://127.0.0.1:5001/admin> and sign in using the original password. Admin sign-in has no failed-attempt limit; user sign-in and registration attempts are throttled.

The local SQLite database remains at `instance/guestbook.sqlite3` to preserve existing accounts. On startup the app removes the old guestbook notes and movie favorites tables. SQLite is included with Python.

## Hosted PostgreSQL database

For a public deployment, set `DATABASE_URL` in the hosting provider’s private environment settings to the connection URL for a managed PostgreSQL database. The app uses PostgreSQL whenever this variable is set and requires SSL for remote database hosts. Leave it unset for local SQLite development. Do not commit a database URL or paste it into chat. The app creates its schema and indexes at startup; foreign keys and case-insensitive uniqueness rules protect account and project relationships.

To copy an existing local database into a **new, empty** PostgreSQL database, configure `DATABASE_URL` locally without committing it, then run:

```sh
python -m siteapp.migrate_database
```

The migration copies the existing app tables and preserves numeric IDs. It stops if the PostgreSQL database already contains users, so it won’t merge accounts into a database that’s already in use. Keep a private backup of the SQLite database until you’ve confirmed the migrated accounts work.

## Prompt Generator and planner

Basic accounts get three successful AI generations per day, resetting at midnight Eastern time. Each generation produces five cards. Template fallbacks do not count. Premium removes the daily try limit. Each account has a shared $1 weekly limit across the Prompt Generator and AI Project Builder. The budget resets Monday at midnight Eastern time. Usage belongs to the week the request started. External tools and on-device generation are excluded.

Usage starts when the token ledger is deployed. The app stores token counts and integer billionths of a US dollar, using the standard GPT-5.4 mini text rates in siteapp/ai_usage.py. Review the rates against OpenAI pricing before changing the model or service tier. Models with unknown rates are blocked. Requests reserve a conservative input estimate plus maximum output before sending. An unconfirmed response leaves a hold (NULL input_tokens). Reconcile holds against provider records before releasing them. The meter converts the weekly allowance to 1,000,000 weighted PromptedAI tokens. One displayed token represents 1,000 billionths of a dollar of estimated API cost. These units are separate from provider token counts.

On Render, run `gunicorn app:app` from the repository root. The included `gunicorn.conf.py` allows 90 seconds for workers so the 65-second OpenAI timeout can return a message and release a reserved try. Check Render logs for `OpenAI generation failed` if requests fail.

At `/prompt-generator`, signed-in users can generate prompts with OpenAI when `OPENAI_API_KEY` is configured. The default model is `gpt-5.4-mini`. Override it with `OPENAI_MODEL` if needed. Without a key, the server tries Apple Intelligence on Apple Silicon Macs running macOS 26 or later with Swift and the on-device model installed. Start Flask from a terminal with access to the model service. The first Swift run can take longer while the compiler builds its cache. Sign-in is required even when the generator falls back to a template.

Signed-in users on any plan can use the private tool planner at `/planner`, with separate **Notes** and **Saved prompts** tabs. Notes and prompts are organized under the selected directory tool and stored per account; users can create, edit, and delete their own entries. In the Saved prompts tab, click a prompt card to copy its text, then open the selected tool and paste it.

For deployment, use private `ADMIN_PASSWORD_HASH` and `SECRET_KEY` values, enable `SESSION_COOKIE_SECURE=1` behind HTTPS, and use persistent storage for the `instance/` directory. Do not expose Flask's built-in development server directly to the internet.

## Stripe Premium billing

In Stripe, create a **Premium** product with a recurring price of **$10 USD monthly**. Use that recurring Price ID (it starts with `price_`) as `STRIPE_PREMIUM_PRICE_ID`. Keep Stripe in test mode until you are ready to accept real charges. Enable invoice history and payment method updates in the Stripe Customer Portal for each Stripe mode you use. Use the standard billing.stripe.com domain. Under Account → Subscription & billing, users can open the portal or confirm cancellation directly in the app. The app sets cancel_at_period_end on the connected subscription without requiring portal cancellation permissions. If you also enable cancellation in the portal, select end of billing period. Stripe’s subscription webhooks keep Premium active through the paid period and remove it when the subscription ends.

Set `ADMIN_NOTIFICATION_EMAIL` to the admin inbox. The Stripe webhook endpoint must include `invoice.paid`; each positive-amount paid subscription invoice sends one email notification to the admin. If delivery fails, the webhook responds with a retryable error so Stripe can retry.

Set these environment variables before starting the app:

```sh
export STRIPE_SECRET_KEY='sk_test_...'
export STRIPE_PREMIUM_PRICE_ID='price_...'
export STRIPE_WEBHOOK_SECRET='whsec_...'
export BASE_URL='https://your-domain.example'
```

In Stripe Workbench, add a webhook endpoint at `https://your-domain.example/stripe/webhook` and subscribe it to `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`, and `customer.subscription.deleted`. Copy its signing secret into `STRIPE_WEBHOOK_SECRET`. For local development, Stripe CLI can forward those events to `http://127.0.0.1:5001/stripe/webhook`. Configure the Stripe customer portal in Stripe Dashboard if subscribers should manage or cancel their plans. Never put secret keys in source code or commit them.

## Privacy pages

Review /privacy, /data-usage and /your-data before launch. Set PRIVACY_CONTACT_EMAIL to a monitored, public-facing mailbox for privacy requests. The site never substitutes the private admin notification address. Review the notices when changing service providers, data retention, or advertising settings.
