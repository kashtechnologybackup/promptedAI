"""Public pages, accounts, and settings routes."""

import math
import re
import sqlite3
import time
from datetime import datetime, timezone

import stripe
from flask import Response, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .ai_usage import BASIC_DAILY_TRIES, daily_window, remaining_tries
from .constants import USERNAME_PATTERN
from .avatars import AVATAR_OPTIONS, DEFAULT_AVATAR
from .db import get_db
from .prompt_validation import prompt_error
from .mailer import create_email_link, verification_error
from .prompt_queries import top_rated_prompts
from .routes_billing import premium_period_end
from .routes_tools import tool_slug
from .tools_catalog import TOOLS
from .security import client_ip_key, count_recent_attempts, record_attempt


def payment_history(customer_id, key, after):
    params = {"customer": customer_id, "status": "paid", "limit": 10}
    if after:
        params["starting_after"] = after
    page = stripe.Invoice.list(api_key=key, **params)
    payments = []
    for invoice in page["data"]:
        paid_at = (invoice.get("status_transitions") or {}).get("paid_at")
        url = invoice.get("hosted_invoice_url") or ""
        payments.append({
            "date": datetime.fromtimestamp(paid_at or invoice["created"], timezone.utc).strftime("%b %d, %Y"),
            "amount": f'{invoice["amount_paid"] / 100:,.2f} {invoice["currency"].upper()}',
            "url": url if url.startswith("https://invoice.stripe.com/") else None,
        })
    cursor = page["data"][-1]["id"] if payments and page["has_more"] else None
    return payments, cursor


def register_site_routes(app):
    tools_by_slug = {tool_slug(tool): tool for tool in TOOLS}

    def profile_for_user(user_id):
        row = get_db().execute(
            "SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row is None:
            return {
                "bio": "",
                "prompts": [{"title": "", "text": ""} for _ in range(3)],
            }
        return {
            "bio": row["bio"],
            "prompts": [
                {"title": row[f"prompt{index}_title"], "text": row[f"prompt{index}_text"]}
                for index in range(1, 4)
            ],
        }

    @app.get("/")
    def home():
        return render_template(
            "index.html", top_prompts=top_rated_prompts(get_db()),
            tools_by_slug=tools_by_slug,
        )

    @app.get("/project-guide")
    def project_guide():
        return render_template("project_guide.html", tools_by_slug=tools_by_slug)

    @app.get("/subscription-terms")
    def subscription_terms():
        return render_template("legal.html", title="Subscription Terms")

    @app.get("/privacy")
    def privacy():
        return render_template("legal.html", title="Privacy Policy")

    @app.get("/data-usage")
    def data_usage():
        return render_template("legal.html", title="Data Usage Policy")

    @app.get("/your-data")
    def your_data():
        return render_template("legal.html", title="Your Data")

    @app.get("/ads.txt")
    def ads_txt():
        client_id = app.config.get("ADSENSE_CLIENT_ID", "")
        if not client_id:
            return Response("AdSense is not configured.\n", status=404, mimetype="text/plain")
        publisher_id = client_id.removeprefix("ca-")
        return Response(
            f"google.com, {publisher_id}, DIRECT, f08c47fec0942fa0\n",
            mimetype="text/plain",
        )

    @app.get("/account")
    def account():
        if g.user is None:
            return redirect(url_for("login"))
        return render_template("account.html", profile=profile_for_user(g.user["id"]))

    @app.get("/users/<username>")
    def public_profile(username):
        database = get_db()
        viewed_user = database.execute(
            """SELECT id, username, avatar_id, created_at
               FROM users WHERE username = ? COLLATE NOCASE""",
            (username,),
        ).fetchone()
        if viewed_user is None:
            abort(404)
        posts = database.execute(
            """SELECT id, title, prompt_text, category, tool_slug, created_at
               FROM community_prompts WHERE user_id = ?
               ORDER BY created_at DESC, id DESC LIMIT 50""",
            (viewed_user["id"],),
        ).fetchall()
        projects = [dict(row) for row in database.execute(
            """SELECT f.id, f.name, f.category AS project_category, f.created_at,
                      f.sort_order AS folder_sort_order, s.sort_order,
                      p.id AS prompt_id, p.title, p.prompt_text, p.category AS category, p.tool_slug,
                      p.created_at AS prompt_created_at
               FROM prompt_folders AS f
               LEFT JOIN saved_community_prompts AS s ON s.folder_id = f.id
               LEFT JOIN community_prompts AS p ON p.id = s.prompt_id
               WHERE f.user_id = ? AND f.is_public = 1
               ORDER BY f.sort_order, f.name COLLATE NOCASE, s.saved_at DESC, p.id DESC""",
            (viewed_user["id"],),
        ).fetchall()]
        own_project_prompts = database.execute(
            """SELECT f.id, f.name, f.category AS project_category, f.created_at,
                      f.sort_order AS folder_sort_order,
                      pp.id AS prompt_id, pp.title, pp.prompt_text,
                      pp.tool_slug, f.category AS category,
                      pp.created_at AS prompt_created_at, pp.sort_order, 1 AS is_owner_prompt
               FROM prompt_folders AS f
               JOIN project_prompts AS pp ON pp.folder_id = f.id
               WHERE f.user_id = ? AND f.is_public = 1
               ORDER BY f.sort_order, pp.updated_at DESC, pp.id DESC""",
            (viewed_user["id"],),
        ).fetchall()
        projects.extend(dict(row) for row in own_project_prompts)
        projects.sort(key=lambda item: (
            item.get("folder_sort_order", 0), item["id"],
            item.get("sort_order") if item.get("sort_order") is not None else -1,
        ))
        return render_template(
            "public_profile.html", viewed_user=viewed_user,
            profile=profile_for_user(viewed_user["id"]), posts=posts, projects=projects,
            active_tab="projects" if request.args.get("tab") == "projects" else "overview",
            tools_by_slug=tools_by_slug,
        )

    @app.route("/settings", methods=["GET", "POST"])
    def settings():
        if g.user is None:
            return redirect(url_for("login"))
        database = get_db()
        if request.method == "POST":
            action = request.form.get("action")
            account_row = database.execute(
                "SELECT password_hash, session_version FROM users WHERE id = ?",
                (g.user["id"],),
            ).fetchone()
            current_password = request.form.get("current_password", "")
            password_hash = account_row["password_hash"]
            if session.get("is_admin"):
                if action not in {"profile", "username"}:
                    return redirect(url_for("settings"))
                password_hash = app.config["ADMIN_PASSWORD_HASH"]
            if not password_hash or len(current_password) > 128 or not check_password_hash(
                password_hash, current_password
            ):
                flash("Your current password was not correct.", "error")
            elif action == "username":
                username = request.form.get("username", "").strip()
                if not USERNAME_PATTERN.fullmatch(username):
                    flash("Use 3–32 letters, numbers, dots, dashes, or underscores for your username.", "error")
                else:
                    try:
                        database.execute(
                            "UPDATE users SET username = ? WHERE id = ?",
                            (username, g.user["id"]),
                        )
                        database.commit()
                        flash("Your username has been updated.", "success")
                    except sqlite3.IntegrityError:
                        database.rollback()
                        flash("That username is unavailable.", "error")
            elif action == "profile":
                bio = request.form.get("bio", "").strip()
                avatar_id = request.form.get("avatar_id", DEFAULT_AVATAR)
                prompts = [
                    (request.form.get(f"prompt{index}_title", "").strip(),
                     request.form.get(f"prompt{index}_text", "").strip())
                    for index in range(1, 4)
                ]
                if avatar_id not in AVATAR_OPTIONS:
                    flash("Choose one of the available profile pictures.", "error")
                elif len(bio) > 500:
                    flash("Your bio can be up to 500 characters.", "error")
                elif any(len(title) > 80 or len(text) > 2000 for title, text in prompts):
                    flash("Prompt titles can be 80 characters and prompt text can be 2,000 characters.", "error")
                elif problem := prompt_error(*(value for pair in prompts for value in pair)):
                    flash(problem, "error")
                elif any(bool(title) != bool(text) for title, text in prompts):
                    flash("For each featured prompt, fill in both its title and prompt text, or leave both blank.", "error")
                else:
                    database.execute(
                        "UPDATE users SET avatar_id = ? WHERE id = ?",
                        (avatar_id, g.user["id"]),
                    )
                    database.execute(
                        """INSERT INTO user_profiles (
                              user_id, bio, prompt1_title, prompt1_text,
                              prompt2_title, prompt2_text, prompt3_title, prompt3_text
                           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                           ON CONFLICT(user_id) DO UPDATE SET
                              bio = excluded.bio,
                              prompt1_title = excluded.prompt1_title, prompt1_text = excluded.prompt1_text,
                              prompt2_title = excluded.prompt2_title, prompt2_text = excluded.prompt2_text,
                              prompt3_title = excluded.prompt3_title, prompt3_text = excluded.prompt3_text,
                              updated_at = CURRENT_TIMESTAMP""",
                        (g.user["id"], bio, prompts[0][0], prompts[0][1],
                         prompts[1][0], prompts[1][1], prompts[2][0], prompts[2][1]),
                    )
                    database.commit()
                    flash("Your profile has been updated.", "success")
            elif action == "password":
                new_password = request.form.get("new_password", "")
                confirm_password = request.form.get("confirm_password", "")
                if len(new_password) < 12 or len(new_password) > 128:
                    flash("Use a new password between 12 and 128 characters.", "error")
                elif new_password != confirm_password:
                    flash("The new passwords do not match.", "error")
                elif check_password_hash(account_row["password_hash"], new_password):
                    flash("Choose a password different from your current one.", "error")
                else:
                    new_version = account_row["session_version"] + 1
                    database.execute(
                        "UPDATE users SET password_hash = ?, session_version = ? WHERE id = ?",
                        (generate_password_hash(new_password), new_version, g.user["id"]),
                    )
                    database.commit()
                    session["session_version"] = new_version
                    flash("Your password has been changed.", "success")
            elif action == "email":
                email = request.form.get("email", "").strip()
                now = time.time()
                ip_key = client_ip_key()
                if count_recent_attempts("magic_link_attempts", ip_key, now) >= 5:
                    flash("Too many email requests. Wait 15 minutes before trying again.", "error")
                elif len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                    flash("Enter a valid email address.", "error")
                elif g.user["email_verified"] and email.casefold() == (g.user["email"] or "").casefold():
                    flash("This email address is already verified.", "success")
                else:
                    record_attempt("magic_link_attempts", ip_key, now)
                    try:
                        if email != g.user["email"]:
                            database.execute(
                                "UPDATE users SET email = ?, email_verified = 0, email_verification_expires_at = ? WHERE id = ?",
                                (email, now + 86400, g.user["id"]),
                            )
                            database.execute("DELETE FROM magic_link_tokens WHERE user_id = ?", (g.user["id"],))
                        # create_email_link commits the address and link together on success.
                        sent = create_email_link(g.user["id"], email, "verify_email")
                    except sqlite3.IntegrityError:
                        database.rollback()
                        flash("That email address is already connected to an account.", "error")
                    else:
                        if sent:
                            flash("Check your inbox for the email verification link.", "success")
                        else:
                            flash("Your email address is unchanged. " + verification_error(), "error")
            else:
                flash("That settings action is not available.", "error")
            return redirect(url_for("settings"))
        return render_template("settings.html", profile=profile_for_user(g.user["id"]))

    @app.get("/subscription")
    def subscription():
        if g.user is None:
            return redirect(url_for("login"))
        if session.get("is_admin"):
            return render_template("subscription.html")
        if request.args.get("checkout") == "success":
            session_id = request.args.get("session_id", "")
            stripe_key = app.config.get("STRIPE_SECRET_KEY")
            if not session_id or not stripe_key:
                flash("Stripe returned from checkout. Premium will appear once payment confirmation arrives.", "success")
            else:
                stripe.api_key = stripe_key
                try:
                    checkout = stripe.checkout.Session.retrieve(session_id)
                    metadata = checkout.get("metadata") or {}
                    owner_id = checkout.get("client_reference_id") or metadata.get("user_id")
                    if checkout.get("mode") != "subscription" or str(owner_id) != str(g.user["id"]):
                        flash("We couldn’t verify that checkout for this account.", "error")
                    else:
                        subscription_id = checkout.get("subscription")
                        if isinstance(subscription_id, dict):
                            subscription_id = subscription_id.get("id")
                        if not subscription_id:
                            flash("Stripe is still processing this checkout. Refresh this page in a moment.", "success")
                        else:
                            subscription = stripe.Subscription.retrieve(subscription_id)
                            status = subscription.get("status", "")
                            if status in {"active", "trialing"}:
                                customer_id = subscription.get("customer") or checkout.get("customer")
                                if isinstance(customer_id, dict):
                                    customer_id = customer_id.get("id")
                                database = get_db()
                                database.execute("BEGIN IMMEDIATE")
                                database.execute(
                                    "UPDATE users SET stripe_customer_id = COALESCE(?, stripe_customer_id), "
                                    "stripe_subscription_id = ?, subscription_plan = 'premium', "
                                    "subscription_status = ?, stripe_cancel_at_period_end = ?, "
                                    "stripe_current_period_end = ? WHERE id = ?",
                                    (customer_id, subscription_id, status,
                                     int(bool(subscription.get("cancel_at_period_end"))),
                                     premium_period_end(subscription), g.user["id"]),
                                )
                                database.commit()
                                g.user = database.execute(
                                    "SELECT id, username, created_at, session_version, subscription_plan, "
                                    "subscription_status, email, email_verified, avatar_id, "
                                    "stripe_cancel_at_period_end, stripe_current_period_end "
                                    "FROM users WHERE id = ?",
                                    (g.user["id"],),
                                ).fetchone()
                                flash("Payment confirmed. Premium is active on your account.", "success")
                            else:
                                flash("Stripe is still processing payment confirmation. Refresh this page in a moment.", "success")
                except stripe.StripeError as exc:
                    app.logger.warning("Could not verify returning Stripe Checkout session: %s", exc)
                    flash("We couldn’t confirm the payment with Stripe yet. Refresh this page in a moment.", "error")
        elif request.args.get("checkout") == "cancelled":
            flash("Checkout was canceled. You have not been charged.", "error")
        request_count = get_db().execute(
            "SELECT COUNT(*) AS count FROM tool_requests WHERE user_id = ?",
            (g.user["id"],),
        ).fetchone()["count"]
        stripe_customer = get_db().execute(
            "SELECT stripe_customer_id, stripe_subscription_id, stripe_cancel_at_period_end "
            "FROM users WHERE id = ?", (g.user["id"],)
        ).fetchone()
        ready = all(app.config.get(key) for key in (
            "STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "STRIPE_PREMIUM_PRICE_ID"
        ))
        period_end = g.user["stripe_current_period_end"]
        seconds_left = (period_end or 0) - time.time()
        days_left = end_date = None
        if seconds_left > 0:
            days_left = math.ceil(seconds_left / 86400)
            end_date = datetime.fromtimestamp(period_end, timezone.utc).strftime("%b %d, %Y at %H:%M UTC")

        payments, cursor = None, None
        key = app.config.get("STRIPE_SECRET_KEY")
        if request.args.get("history") and stripe_customer["stripe_customer_id"] and key:
            try:
                payments, cursor = payment_history(
                    stripe_customer["stripe_customer_id"], key, request.args.get("after")
                )
            except stripe.StripeError:
                app.logger.warning("Unable to load Stripe payment history")
        return render_template(
            "subscription.html", payments=payments, cursor=cursor, request_count=request_count,
            daily_limit=BASIC_DAILY_TRIES, remaining=remaining_tries(g.user["id"], daily_window()[0]),
            days_left=days_left, end_date=end_date,
            billing_ready=ready, has_stripe_customer=bool(stripe_customer["stripe_customer_id"]),
            has_stripe_subscription=bool(stripe_customer["stripe_subscription_id"]),
        )

    @app.post("/logout")
    def logout():
        session.clear()
        flash("You have signed out.", "success")
        return redirect(url_for("home"))
